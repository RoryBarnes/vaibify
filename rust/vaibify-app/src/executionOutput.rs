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
