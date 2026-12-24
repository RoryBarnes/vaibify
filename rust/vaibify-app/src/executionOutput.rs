//! Line delivery from binary host pipes and demultiplexed Docker output.
//! The caller supplies a raw byte budget per unfinished line.
#![forbid(unsafe_code)]

use std::io;
use bollard::container::LogOutput;
use futures_util::{Stream, StreamExt};
use tokio::io::{AsyncRead, AsyncReadExt};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum OutputStream { Stdout, Stderr }

/// The host reap supplies CPU time. Only a wrapped command has timing records.
pub(crate) struct CommandTiming {
    bHostProject: bool,
    dContainerSeconds: f64,
}

impl CommandTiming {
    pub(crate) fn frecordBegin(bHostProject: bool) -> Self {
        Self { bHostProject, dContainerSeconds: 0.0 }
    }

    pub(crate) fn foptionalsReadOutput<'line, F>(
        &mut self, sLine: &'line str, genericReadRecord: F,
    ) -> Option<&'line str>
    where F: FnOnce(&'line str) -> Option<(&'line str, f64)> {
        if self.bHostProject { return Some(sLine); }
        let Some((sBefore, dSeconds)) = genericReadRecord(sLine) else { return Some(sLine); };
        self.dContainerSeconds = dSeconds;
        (!sBefore.is_empty()).then_some(sBefore)
    }

    pub(crate) fn foptionaldReadCpuSeconds(&self, optionaldHostSeconds: Option<f64>) -> Option<f64> {
        if self.bHostProject { optionaldHostSeconds } else { Some(self.dContainerSeconds) }
    }
}

const I_BATCH_MAX_LINES: usize = 50;
const RECORD_BATCH_INTERVAL: std::time::Duration = std::time::Duration::from_millis(100);

/// The readers account for CPU before sending lines. Keep draining their
/// bounded channel if the status callback fails so the command can finish.
pub(crate) async fn fnDeliverOutputBatches<F, G>(
    mut recordLines: tokio::sync::mpsc::Receiver<String>, mut genericDeliver: F, genericReport: G,
) where
    F: AsyncFnMut(serde_json::Value) -> io::Result<()>,
    G: FnOnce(io::Error),
{
    while let Some(sFirst) = recordLines.recv().await {
        let recordDeadline = tokio::time::Instant::now() + RECORD_BATCH_INTERVAL;
        let mut listLines = vec![serde_json::Value::String(sFirst)];
        while listLines.len() < I_BATCH_MAX_LINES {
            match tokio::time::timeout_at(recordDeadline, recordLines.recv()).await {
                Ok(Some(sLine)) => listLines.push(serde_json::Value::String(sLine)),
                Ok(None) | Err(_) => break,
            }
            if tokio::time::Instant::now() >= recordDeadline { break; }
        }
        let jsonBatch = serde_json::Value::Object(serde_json::Map::from_iter([
            ("sType".to_owned(), serde_json::Value::String("outputBatch".to_owned())),
            ("listLines".to_owned(), serde_json::Value::Array(listLines)),
        ]));
        if let Err(errorDelivery) = genericDeliver(jsonBatch).await {
            genericReport(errorDelivery);
            while recordLines.recv().await.is_some() {}
            return;
        }
    }
}

async fn fnQueueOutputLine(recordSend: &tokio::sync::mpsc::Sender<String>, sLine: &str) -> io::Result<()> {
    recordSend.send(sLine.to_owned()).await
        .map_err(|_| io::Error::new(io::ErrorKind::BrokenPipe, "Command output channel closed"))
}

/// Stream the two pipes of a pipeline command. On a read error, return both
/// pipes to their owner, which still has to settle the command. Only the
/// host process result supplies its CPU reading.
pub(crate) async fn fnDeliverHostCommandOutput<R, E, F, G>(
    genericStdout: &mut R, genericStderr: &mut E, iMaximumLineBytes: usize,
    genericDeliver: F, genericReport: G,
) -> io::Result<()>
where
    R: AsyncRead + Unpin,
    E: AsyncRead + Unpin,
    F: AsyncFnMut(serde_json::Value) -> io::Result<()>,
    G: FnOnce(io::Error),
{
    let (recordSend, recordLines) = tokio::sync::mpsc::channel(1);
    let futureRead = async move {
        let fnSend = async |_, sLine: &str| fnQueueOutputLine(&recordSend, sLine).await;
        tokio::try_join!(
            fnDrainHostOutput(genericStdout, OutputStream::Stdout, iMaximumLineBytes, &fnSend),
            fnDrainHostOutput(genericStderr, OutputStream::Stderr, iMaximumLineBytes, &fnSend),
        )
    };
    let (resultRead, ()) = tokio::join!(futureRead, fnDeliverOutputBatches(recordLines, genericDeliver, genericReport));
    resultRead.map(|_| ())
}

/// The wrapper supplies recognition of its own timing records. A clean EOF
/// here cannot establish the exit status of the attached command.
pub(crate) async fn frecordDeliverWrappedCommandOutput<S, T, F, G>(
    genericFrames: &mut S, iMaximumLineBytes: usize, mut genericReadRecord: T,
    genericDeliver: F, genericReport: G,
) -> io::Result<CommandTiming>
where
    S: Stream<Item = Result<LogOutput, bollard::errors::Error>> + Unpin,
    T: for<'line> FnMut(&'line str) -> Option<(&'line str, f64)>,
    F: AsyncFnMut(serde_json::Value) -> io::Result<()>,
    G: FnOnce(io::Error),
{
    let (recordSend, recordLines) = tokio::sync::mpsc::channel(1);
    let futureRead = async move {
        let mut recordTiming = CommandTiming::frecordBegin(false);
        fnDrainDockerOutput(genericFrames, iMaximumLineBytes, async |_, sLine: &str| {
            if let Some(sOutput) = recordTiming.foptionalsReadOutput(sLine, &mut genericReadRecord) {
                fnQueueOutputLine(&recordSend, sOutput).await?;
            }
            Ok(())
        }).await?;
        Ok(recordTiming)
    };
    let (resultRead, ()) = tokio::join!(futureRead, fnDeliverOutputBatches(recordLines, genericDeliver, genericReport));
    resultRead
}

struct OutputLineBuffer {
    recordStream: OutputStream,
    iMaximumLineBytes: usize,
    baPending: Vec<u8>,
}

impl OutputLineBuffer {
    fn frecordCreate(recordStream: OutputStream, iMaximumLineBytes: usize) -> Self {
        Self { recordStream, iMaximumLineBytes, baPending: Vec::new() }
    }

    async fn fnDeliverLine<F>(&mut self, genericEmit: &mut F) -> io::Result<()>
    where F: AsyncFnMut(OutputStream, &str) -> io::Result<()> {
        genericEmit(self.recordStream, &String::from_utf8_lossy(&self.baPending)).await?;
        self.baPending.clear();
        Ok(())
    }

    async fn fnAcceptBytes<F>(&mut self, baChunk: &[u8], genericEmit: &mut F) -> io::Result<()>
    where F: AsyncFnMut(OutputStream, &str) -> io::Result<()> {
        for baSegment in baChunk.split_inclusive(|&iByte| iByte == b'\n') {
            let optionalbaLine = baSegment.strip_suffix(b"\n");
            let baText = optionalbaLine.unwrap_or(baSegment);
            if baText.len() > self.iMaximumLineBytes - self.baPending.len() {
                return Err(io::Error::new(io::ErrorKind::InvalidData,
                    format!("{:?} line exceeded {} bytes", self.recordStream, self.iMaximumLineBytes)));
            }
            self.baPending.extend_from_slice(baText);
            if optionalbaLine.is_some() {
                self.fnDeliverLine(genericEmit).await?;
            }
        }
        Ok(())
    }

    async fn fnFinish<F>(mut self, genericEmit: &mut F) -> io::Result<()>
    where F: AsyncFnMut(OutputStream, &str) -> io::Result<()> {
        if !self.baPending.is_empty() { self.fnDeliverLine(genericEmit).await?; }
        Ok(())
    }
}

/// Drain one pipe. The owner drives both drains through EOF or a reported IO error.
pub(crate) async fn fnDrainHostOutput<R, F>(
    genericReader: &mut R, recordStream: OutputStream, iMaximumLineBytes: usize, mut genericEmit: F,
) -> io::Result<()>
where
    R: AsyncRead + Unpin,
    F: AsyncFnMut(OutputStream, &str) -> io::Result<()>,
{
    let mut recordLines = OutputLineBuffer::frecordCreate(recordStream, iMaximumLineBytes);
    let mut baChunk = [0_u8; 8192];
    loop {
        let iRead = genericReader.read(&mut baChunk).await?;
        if iRead == 0 { return recordLines.fnFinish(&mut genericEmit).await; }
        recordLines.fnAcceptBytes(&baChunk[..iRead], &mut genericEmit).await?;
    }
}

/// Only for attached non-TTY streams. Flush tails on clean stream completion.
/// The caller retains the transport and resolves the actual exit separately.
pub(crate) async fn fnDrainDockerOutput<S, F>(
    genericFrames: &mut S, iMaximumLineBytes: usize, mut genericEmit: F,
) -> io::Result<()>
where
    S: Stream<Item = Result<LogOutput, bollard::errors::Error>> + Unpin,
    F: AsyncFnMut(OutputStream, &str) -> io::Result<()>,
{
    let mut recordStdout = OutputLineBuffer::frecordCreate(OutputStream::Stdout, iMaximumLineBytes);
    let mut recordStderr = OutputLineBuffer::frecordCreate(OutputStream::Stderr, iMaximumLineBytes);
    while let Some(resultFrame) = genericFrames.next().await {
        match resultFrame.map_err(|_| io::Error::other("Docker output could not be read"))? {
            LogOutput::StdOut { message: baBytes } => recordStdout.fnAcceptBytes(&baBytes, &mut genericEmit).await?,
            LogOutput::StdErr { message: baBytes } => recordStderr.fnAcceptBytes(&baBytes, &mut genericEmit).await?,
            _ => return Err(io::Error::new(io::ErrorKind::InvalidData, "Expected separate stdout and stderr frames")),
        }
    }
    recordStdout.fnFinish(&mut genericEmit).await?;
    recordStderr.fnFinish(&mut genericEmit).await
}

#[cfg(test)]
mod tests {
    use super::*;
    use OutputStream::{Stderr, Stdout};
    use futures_util::stream;
    use tokio::io::AsyncWriteExt;

    #[tokio::test]
    async fn fnDeliverBothHostPipesBeforeTheirIndependentEof() {
        let (mut recordWriteOutput, mut recordStdout) = tokio::net::unix::pipe::pipe().unwrap();
        let (mut recordWriteError, mut recordStderr) = tokio::net::unix::pipe::pipe().unwrap();
        let (recordReport, mut recordEvents) = tokio::sync::mpsc::channel(4);
        let futureDelivery = fnDeliverHostCommandOutput(&mut recordStdout, &mut recordStderr, 64,
            async |jsonBatch| {
                recordReport.send(jsonBatch).await.unwrap();
                Ok(())
            }, |errorDelivery| panic!("{errorDelivery}"));
        let futureProducer = async {
            recordWriteOutput.write_all(b"__VAIBIFY_CPU__ 2 3\nleft").await.unwrap();
            assert_eq!(recordEvents.recv().await.unwrap(), serde_json::json!({
                "sType": "outputBatch", "listLines": ["__VAIBIFY_CPU__ 2 3"]
            }));
            recordWriteError.write_all(b"error\nright").await.unwrap();
            assert_eq!(recordEvents.recv().await.unwrap(), serde_json::json!({
                "sType": "outputBatch", "listLines": ["error"]
            }));
            drop(recordWriteOutput);
            assert_eq!(recordEvents.recv().await.unwrap()["listLines"], serde_json::json!(["left"]));
            recordWriteError.write_all(b"-tail").await.unwrap();
            drop(recordWriteError);
        };
        let (resultRead, ()) = tokio::time::timeout(std::time::Duration::from_secs(6), async {
            tokio::join!(futureDelivery, futureProducer)
        }).await.unwrap();
        resultRead.unwrap();
        assert_eq!(recordEvents.try_recv().unwrap()["listLines"], serde_json::json!(["right-tail"]));
        assert!(recordEvents.is_empty());
    }

    #[tokio::test]
    async fn fnReturnHostReadFailureWhileTheOtherPipeIsHeldOpen() {
        let (recordHold, mut recordReader) = tokio::net::unix::pipe::pipe().unwrap();
        let mut baOutput = &b"ok\noversized\n"[..];
        let mut listBatches = Vec::new();
        let futureDelivery = fnDeliverHostCommandOutput(&mut baOutput, &mut recordReader, 3,
            async |jsonBatch| {
                listBatches.push(jsonBatch);
                Ok(())
            }, |errorDelivery| panic!("{errorDelivery}"));
        let errorRead = tokio::time::timeout(std::time::Duration::from_secs(3), futureDelivery)
            .await.unwrap().unwrap_err();
        assert_eq!(errorRead.kind(), io::ErrorKind::InvalidData);
        assert!(errorRead.to_string().contains("Stdout"));
        assert_eq!(listBatches, [serde_json::json!({"sType": "outputBatch", "listLines": ["ok"]})]);
        drop(recordHold);
    }

    #[tokio::test]
    async fn fnRecognizeOnlyTheSuppliedWrappedRecordAcrossFrames() {
        let mut iterFrames = stream::iter([
            Ok(LogOutput::StdOut { message: "first\n__VAIBIFY_CPU__ 2 3\ntail".into() }),
            Ok(LogOutput::StdErr { message: "part".into() }),
            Ok(LogOutput::StdOut { message: "[tim".into() }),
            Ok(LogOutput::StdOut { message: "ing]\n".into() }),
        ]);
        let mut listBatches = Vec::new();
        let recordTiming = frecordDeliverWrappedCommandOutput(&mut iterFrames, 64,
            |sLine| sLine.strip_suffix("[timing]").map(|sBefore| (sBefore, 1.75)),
            async |jsonBatch| {
                listBatches.push(jsonBatch);
                Ok(())
            }, |errorDelivery| panic!("{errorDelivery}")).await.unwrap();
        assert_eq!(listBatches, [serde_json::json!({
            "sType": "outputBatch", "listLines": ["first", "__VAIBIFY_CPU__ 2 3", "tail", "part"]
        })]);
        assert_eq!(recordTiming.foptionaldReadCpuSeconds(None), Some(1.75));
    }

    #[tokio::test]
    async fn fnReadLaterTimingAfterAStatusFailureOnTheActualFramePath() {
        let mut iterFrames = stream::iter([
            Ok(LogOutput::StdOut { message: "output\n".repeat(108).into() }),
            Ok(LogOutput::StdErr { message: "[timing]".into() }),
        ]);
        let mut listErrors = Vec::new();
        let recordTiming = frecordDeliverWrappedCommandOutput(&mut iterFrames, 16,
            |sLine| sLine.strip_suffix("[timing]").map(|sBefore| (sBefore, 4.25)),
            async |_| Err(io::Error::other("status unavailable")),
            |errorDelivery| listErrors.push(errorDelivery.to_string())).await.unwrap();
        assert_eq!(listErrors, ["status unavailable"]);
        assert_eq!(recordTiming.foptionaldReadCpuSeconds(None), Some(4.25));
    }

    #[tokio::test]
    async fn fnKeepTransportFailureDistinctFromDisplayFailure() {
        let mut iterFrames = stream::iter([
            Ok(LogOutput::StdErr { message: "complete\npartial".into() }),
            Err(bollard::errors::Error::IOError { err: io::Error::other("test transport error") }),
        ]);
        let mut listErrors = Vec::new();
        let resultRead = frecordDeliverWrappedCommandOutput(&mut iterFrames, 32, |_| None,
            async |jsonBatch| {
                assert_eq!(jsonBatch, serde_json::json!({"sType": "outputBatch", "listLines": ["complete"]}));
                Err(io::Error::other("delivery failed"))
            }, |errorDelivery| listErrors.push(errorDelivery.to_string())).await;
        assert!(matches!(resultRead, Err(errorRead) if errorRead.to_string().contains("Docker output")));
        assert_eq!(listErrors, ["delivery failed"]);
    }

    #[tokio::test]
    async fn fnFlushFiftyLinesAndKeepThePartialBatchUntilTeardown() {
        let (recordSend, recordReceive) = tokio::sync::mpsc::channel(53);
        let listExpected: Vec<_> = (0..50).map(|iLine| iLine.to_string()).collect();
        for sLine in &listExpected { recordSend.try_send(sLine.clone()).unwrap(); }
        let (recordReport, mut recordEvents) = tokio::sync::mpsc::channel(2);
        let mut futureDelivery = std::pin::pin!(fnDeliverOutputBatches(recordReceive,
            async |jsonBatch| {
                recordReport.try_send(jsonBatch).unwrap();
                Ok(())
            }, |errorDelivery| panic!("{errorDelivery}")));
        assert!(futures_util::poll!(&mut futureDelivery).is_pending());
        assert_eq!(recordEvents.try_recv().unwrap(), serde_json::json!({
            "sType": "outputBatch", "listLines": listExpected
        }));
        for sLine in ["", "left\r", "__VAIBIFY_CPU__ 2 3"] {
            recordSend.try_send(sLine.to_owned()).unwrap();
        }
        assert!(futures_util::poll!(&mut futureDelivery).is_pending());
        assert!(recordEvents.is_empty());
        drop(recordSend);
        futureDelivery.await;
        assert_eq!(recordEvents.try_recv().unwrap(), serde_json::json!({
            "sType": "outputBatch", "listLines": ["", "left\r", "__VAIBIFY_CPU__ 2 3"]
        }));
        assert!(recordEvents.is_empty());
    }

    #[tokio::test]
    async fn fnFlushAnIdleLineWithoutWaitingForTheReaderToClose() {
        let (recordSend, recordReceive) = tokio::sync::mpsc::channel(1);
        let (recordReport, mut recordEvents) = tokio::sync::mpsc::channel(1);
        let futureDelivery = fnDeliverOutputBatches(recordReceive, async |jsonBatch| {
            recordReport.try_send(jsonBatch).unwrap();
            Ok(())
        }, |errorDelivery| panic!("{errorDelivery}"));
        let futureCheck = async {
            for sLine in ["first", "second"] {
                let recordStart = tokio::time::Instant::now();
                recordSend.send(sLine.to_owned()).await.unwrap();
                let jsonEvent = recordEvents.recv().await.unwrap();
                assert!(recordStart.elapsed() >= std::time::Duration::from_millis(100));
                assert_eq!(jsonEvent, serde_json::json!({"sType": "outputBatch", "listLines": [sLine]}));
            }
            drop(recordSend);
        };
        assert_eq!(RECORD_BATCH_INTERVAL, std::time::Duration::from_millis(100));
        tokio::time::timeout(std::time::Duration::from_secs(5), async {
            tokio::join!(futureDelivery, futureCheck);
        }).await.unwrap();
        assert!(recordEvents.is_empty());
    }

    #[tokio::test]
    async fn fnWaitForDeliveryBeforeReadingAnotherBatch() {
        let (recordSend, recordReceive) = tokio::sync::mpsc::channel(51);
        for iLine in 0..51 { recordSend.try_send(iLine.to_string()).unwrap(); }
        let recordPermit = tokio::sync::Semaphore::new(0);
        let mut listBatches = Vec::new();
        {
            let mut futureDelivery = std::pin::pin!(fnDeliverOutputBatches(recordReceive,
                async |jsonBatch: serde_json::Value| {
                    listBatches.push(jsonBatch["listLines"].as_array().unwrap().len());
                    recordPermit.acquire().await.unwrap().forget();
                    Ok(())
                }, |errorDelivery| panic!("{errorDelivery}")));
            assert!(futures_util::poll!(&mut futureDelivery).is_pending());
            assert_eq!(recordSend.capacity(), 50);
            drop(recordSend);
            recordPermit.add_permits(2);
            futureDelivery.await;
        }
        assert_eq!(listBatches, [50, 1]);
    }

    #[tokio::test]
    async fn fnReportOneDeliveryErrorAndDrainThroughTheLastCpuReading() {
        let (recordSend, recordReceive) = tokio::sync::mpsc::channel(1);
        let mut iSent = 0;
        let mut listErrors = Vec::new();
        let mut recordTiming = CommandTiming::frecordBegin(false);
        let futureDelivery = fnDeliverOutputBatches(recordReceive, async |_| {
            iSent += 1;
            Err(io::Error::other("callback closed"))
        }, |errorDelivery| listErrors.push(errorDelivery.to_string()));
        let futureReader = async {
            for iLine in 0..105 {
                recordSend.send(iLine.to_string()).await.unwrap();
            }
            assert_eq!(recordTiming.foptionalsReadOutput("__VAIBIFY_CPU__ 2 3", |_| Some(("", 5.0))), None);
            drop(recordSend);
        };
        tokio::time::timeout(std::time::Duration::from_secs(5), async {
            tokio::join!(futureDelivery, futureReader);
        }).await.unwrap();
        assert_eq!(iSent, 1);
        assert_eq!(listErrors, ["callback closed"]);
        assert_eq!(recordTiming.foptionaldReadCpuSeconds(None), Some(5.0));
    }

    #[tokio::test]
    async fn fnCarryHostPipeTextIntoTheFinalBatchWithoutReadingTimingRecords() {
        let (recordSend, recordReceive) = tokio::sync::mpsc::channel(1);
        let mut listEvents = Vec::new();
        let futureDelivery = fnDeliverOutputBatches(recordReceive, async |jsonBatch| {
            listEvents.push(jsonBatch);
            Ok(())
        }, |errorDelivery| panic!("{errorDelivery}"));
        let futureReader = async {
            let mut recordTiming = CommandTiming::frecordBegin(true);
            let mut baInput = &b"alpha\n__VAIBIFY_CPU__ 2 3\n\ntail"[..];
            fnDrainHostOutput(&mut baInput, Stdout, 32, async |_, sLine: &str| {
                let sOutput = recordTiming.foptionalsReadOutput(sLine, |_| panic!("unexpected host parser")).unwrap();
                recordSend.send(sOutput.to_owned()).await.unwrap();
                Ok(())
            }).await.unwrap();
            drop(recordSend);
            assert_eq!(recordTiming.foptionaldReadCpuSeconds(None), None);
        };
        tokio::join!(futureDelivery, futureReader);
        assert_eq!(listEvents, [serde_json::json!({
            "sType": "outputBatch", "listLines": ["alpha", "__VAIBIFY_CPU__ 2 3", "", "tail"]
        })]);
    }

    #[tokio::test]
    async fn fnIgnoreAnEmptyStreamAndReportAFailedFinalDelivery() {
        for iCount in [0, 1] {
            let (recordSend, recordReceive) = tokio::sync::mpsc::channel(1);
            if iCount == 1 { recordSend.try_send(String::new()).unwrap(); }
            drop(recordSend);
            let mut listErrors = Vec::new();
            fnDeliverOutputBatches(recordReceive, async |jsonBatch| {
                assert_eq!(jsonBatch, serde_json::json!({"sType": "outputBatch", "listLines": [""]}));
                Err(io::Error::other("final callback failed"))
            }, |errorDelivery| listErrors.push(errorDelivery.to_string())).await;
            assert_eq!(listErrors, vec!["final callback failed"; iCount]);
        }
    }

    #[tokio::test]
    async fn fnPreserveTimingTextFromBothHostPipesAndUseOnlyTheReapForCpu() {
        let mut recordTiming = CommandTiming::frecordBegin(true);
        let mut listEvents = Vec::new();
        for recordStream in [Stdout, Stderr] {
            let mut baInput = &b"item __VAIBIFY_CPU__ units\n__VAIBIFY_CPU__ 2 3\n\ndetail__VAIBIFY_CPU__ 1.25 0.50"[..];
            fnDrainHostOutput(&mut baInput, recordStream, 80, async |recordSource, sLine: &str| {
                if let Some(sOutput) = recordTiming.foptionalsReadOutput(sLine, |sText| {
                    sText.split_once("__VAIBIFY_CPU__ ").map(|(sBefore, _)| (sBefore, 5.0))
                }) {
                    listEvents.push((recordSource, sOutput.to_owned()));
                }
                Ok(())
            }).await.unwrap();
            assert_eq!(listEvents, vec![
                (recordStream, "item __VAIBIFY_CPU__ units".to_owned()),
                (recordStream, "__VAIBIFY_CPU__ 2 3".to_owned()),
                (recordStream, String::new()),
                (recordStream, "detail__VAIBIFY_CPU__ 1.25 0.50".to_owned()),
            ]);
            listEvents.clear();
        }
        assert_eq!(recordTiming.foptionaldReadCpuSeconds(None), None);
        assert_eq!(recordTiming.foptionaldReadCpuSeconds(Some(1.5)), Some(1.5));
    }

    #[test]
    fn fnReadAContainerTimingRecordAfterTheLastPartialLine() {
        let mut recordTiming = CommandTiming::frecordBegin(false);
        assert_eq!(recordTiming.foptionalsReadOutput("", |_| None), Some(""));
        assert_eq!(recordTiming.foptionalsReadOutput("final__VAIBIFY_CPU__ 1.25 0.50", |sLine| {
            sLine.strip_suffix("__VAIBIFY_CPU__ 1.25 0.50").map(|sBefore| (sBefore, 1.75))
        }), Some("final"));
        assert_eq!(recordTiming.foptionaldReadCpuSeconds(None), Some(1.75));
        assert_eq!(recordTiming.foptionalsReadOutput("__VAIBIFY_CPU__ 2 3", |sLine| {
            sLine.strip_suffix("__VAIBIFY_CPU__ 2 3").map(|sBefore| (sBefore, 5.0))
        }), None);
        assert_eq!(recordTiming.foptionaldReadCpuSeconds(Some(1.5)), Some(5.0));
    }

    #[tokio::test]
    async fn fnKeepPartialBytesSeparateAndFlushDockerTailsInStreamOrder() {
        let mut iterFrames = stream::iter([
            Ok(LogOutput::StdOut { message: b"\npart:\xf0\x9f".to_vec().into() }),
            Ok(LogOutput::StdErr { message: b"\x98\x80\r\nerr".to_vec().into() }),
            Ok(LogOutput::StdOut { message: b"\x98\x80\0\nfinal:\xe2".to_vec().into() }),
            Ok(LogOutput::StdErr { message: "-tail".into() }),
        ]);
        let mut listEvents = Vec::new();
        fnDrainDockerOutput(&mut iterFrames, 10, async |recordStream, sLine: &str| {
            listEvents.push((recordStream, sLine.to_owned()));
            Ok(())
        }).await.unwrap();
        assert_eq!(listEvents, vec![
            (Stdout, String::new()), (Stderr, "��\r".into()), (Stdout, "part:😀\0".into()),
            (Stdout, "final:�".into()), (Stderr, "err-tail".into()),
        ]);
    }

    #[tokio::test]
    async fn fnDeliverCompleteHostLinesBeforeThePipeCloses() {
        let (mut recordWriter, mut recordReader) = tokio::net::unix::pipe::pipe().unwrap();
        let (recordSend, mut recordLines) = tokio::sync::mpsc::channel(1);
        let futureDrain = fnDrainHostOutput(&mut recordReader, Stderr, 12, async move |recordStream, sLine: &str| {
            recordSend.send((recordStream, sLine.to_owned())).await.unwrap();
            Ok(())
        });
        let futureProduce = async move {
            recordWriter.write_all(b"\nA\r\n\xf0\x9f").await.unwrap();
            assert_eq!(recordLines.recv().await, Some((Stderr, String::new())));
            assert_eq!(recordLines.recv().await, Some((Stderr, "A\r".into())));
            assert!(recordLines.try_recv().is_err());
            recordWriter.write_all(b"\x98\x80\0\xff").await.unwrap();
            drop(recordWriter);
            assert_eq!(recordLines.recv().await, Some((Stderr, "😀\0�".into())));
            assert_eq!(recordLines.recv().await, None);
        };
        let (resultDrain, _) = tokio::time::timeout(std::time::Duration::from_secs(5),
            async { tokio::join!(futureDrain, futureProduce) }).await.unwrap();
        resultDrain.unwrap();
    }

    #[tokio::test]
    async fn fnRejectAPipeReadErrorWithoutDeliveringAPartialLine() {
        let fileWriteOnly = tokio::fs::File::options().write(true).open("/dev/null").await.unwrap();
        let mut genericReader = (&b"ready\npartial"[..]).chain(fileWriteOnly);
        let mut listEvents = Vec::new();
        let resultDrain = fnDrainHostOutput(&mut genericReader, Stdout, 12, async |recordStream, sLine: &str| {
            listEvents.push((recordStream, sLine.to_owned()));
            Ok(())
        }).await;
        assert_eq!(resultDrain.unwrap_err().raw_os_error(), Some(libc::EBADF));
        assert_eq!(listEvents, vec![(Stdout, "ready".into())]);
    }

    #[tokio::test]
    async fn fnReleaseEmptyDockerTailsWithoutInventingABlankLine() {
        let mut iterFrames = stream::iter([Ok(LogOutput::StdOut { message: "done\n".into() })]);
        let mut listEvents = Vec::new();
        fnDrainDockerOutput(&mut iterFrames, 4, async |recordStream, sLine: &str| {
            listEvents.push((recordStream, sLine.to_owned()));
            Ok(())
        }).await.unwrap();
        assert_eq!(listEvents, vec![(Stdout, "done".into())]);
    }

    #[tokio::test]
    async fn fnPermitBlankLinesAtZeroLimitAndCheckEachDockerStream() {
        for recordOverflow in [LogOutput::StdOut { message: "a".into() }, LogOutput::StdErr { message: "b".into() }] {
            let mut iterFrames = stream::iter([
                Ok(LogOutput::StdOut { message: "\n".into() }), Ok(LogOutput::StdErr { message: "\n".into() }),
                Ok(recordOverflow),
            ]);
            let mut listEvents = Vec::new();
            let resultDrain = fnDrainDockerOutput(&mut iterFrames, 0, async |recordStream, sLine: &str| {
                listEvents.push((recordStream, sLine.to_owned()));
                Ok(())
            }).await;
            assert_eq!(resultDrain.unwrap_err().kind(), io::ErrorKind::InvalidData);
            assert_eq!(listEvents, vec![(Stdout, String::new()), (Stderr, String::new())]);
        }
    }

    #[tokio::test]
    async fn fnCountOnlyUnfinishedLineBytesAndRejectOverflowBeforeEmission() {
        let mut listEvents = Vec::new();
        let mut genericEmit = async |recordStream, sLine: &str| {
            listEvents.push((recordStream, sLine.to_owned()));
            Ok(())
        };
        let mut recordLines = OutputLineBuffer::frecordCreate(Stdout, 4);
        let baChunk = b"1234\n".repeat(2048);
        recordLines.fnAcceptBytes(&baChunk, &mut genericEmit).await.unwrap();
        assert!(recordLines.baPending.is_empty());
        recordLines.fnAcceptBytes(b"\xf0\x9f", &mut genericEmit).await.unwrap();
        recordLines.fnAcceptBytes(b"\x98\x80", &mut genericEmit).await.unwrap();
        let errorRead = recordLines.fnAcceptBytes(b"!\nnext\n", &mut genericEmit).await.unwrap_err();
        assert_eq!(errorRead.kind(), io::ErrorKind::InvalidData);
        assert_eq!(recordLines.baPending, "😀".as_bytes());
        assert_eq!(listEvents.len(), 2048);
        assert!(listEvents.iter().all(|(recordStream, sLine)| *recordStream == Stdout && sLine == "1234"));
    }

    #[tokio::test]
    async fn fnWithholdDockerTailsOnAmbiguousFramesOrReadFailure() {
        for resultLast in [
            Ok(LogOutput::Console { message: "uncertain".into() }),
            Ok(LogOutput::StdIn { message: "input".into() }),
            Err(bollard::errors::Error::DockerStreamError { error: "synthetic failure".into() }),
        ] {
            let mut listEvents = Vec::new();
            let mut iterFrames = stream::iter([
                Ok(LogOutput::StdOut { message: "ready\npartial".into() }), resultLast,
            ]);
            let resultDrain = fnDrainDockerOutput(&mut iterFrames, 32, async |recordStream, sLine: &str| {
                listEvents.push((recordStream, sLine.to_owned()));
                Ok(())
            }).await;
            assert!(resultDrain.is_err());
            assert_eq!(listEvents, vec![(Stdout, "ready".into())]);
        }
    }

    #[tokio::test]
    async fn fnWaitForTheEmitterBeforeReadingAnyMoreFrames() {
        let recordPermit = tokio::sync::Semaphore::new(0);
        let iRead = std::cell::Cell::new(0);
        let mut iterFrames = stream::iter(["first\n", "second\n"].into_iter().map(|sFrame| {
            iRead.set(iRead.get() + 1);
            Ok(LogOutput::StdErr { message: sFrame.into() })
        }));
        let mut futureDrain = std::pin::pin!(fnDrainDockerOutput(&mut iterFrames, 12,
            async |recordStream, sLine: &str| {
                assert_eq!(recordStream, Stderr);
                assert_eq!(sLine, "first");
                recordPermit.acquire().await.unwrap().forget();
                Err(io::Error::other("output receiver closed"))
            }));
        assert!(futures_util::poll!(&mut futureDrain).is_pending());
        assert_eq!(iRead.get(), 1);
        recordPermit.add_permits(1);
        assert_eq!(futureDrain.await.unwrap_err().to_string(), "output receiver closed");
        assert_eq!(iRead.get(), 1);
    }
}
