//! Command display events around an independently owned execution.
#![forbid(unsafe_code)]

use std::future::Future;
use std::io;
use std::time::{Duration, SystemTime};
use serde_json::{Value, json};
use vaibify_domain::stepExitExplanation::fsExplainExitCode;
use vaibify_runtime::workflowPlanning::fsResolveWorkflowVariables;

const RECORD_HEARTBEAT_INTERVAL: Duration = Duration::from_secs(15);

async fn fgenericAwaitWithHeartbeat<T, F, G>(
    futureCompletion: impl Future<Output = T>, genericDeliver: &F, mut genericReport: G, recordInterval: Duration,
) -> T
where
    F: AsyncFn(Value) -> io::Result<()>,
    G: FnMut(io::Error),
{
    let futureHeartbeat = async {
        loop {
            tokio::time::sleep(recordInterval).await;
            let dEpoch = match SystemTime::now().duration_since(SystemTime::UNIX_EPOCH) {
                Ok(recordElapsed) => recordElapsed.as_secs_f64(),
                Err(errorOffset) => -errorOffset.duration().as_secs_f64(),
            };
            if let Err(errorDelivery) = genericDeliver(json!({"sType":"wsHeartbeat", "fEpoch":dEpoch})).await {
                genericReport(errorDelivery);
            }
        }
    };
    tokio::select! {
        biased;
        genericResult = futureCompletion => genericResult,
        genericResult = futureHeartbeat => genericResult,
    }
}

/// The caller supplies a completion that includes its final output drain.
/// Failure of a header prevents the run. A failure event follows only a
/// confirmed nonzero exit. The heartbeat callback must tolerate being
/// dropped when completion wins. The execution owner retains its work.
pub(crate) async fn ftReportCommandStatus<F, G, H>(
    sOriginal: &str, sResolved: &str, sDirectory: &str, bHostProject: bool,
    genericDeliver: F, genericReport: G, genericRun: H,
) -> io::Result<(i64, Option<f64>)>
where
    F: AsyncFn(Value) -> io::Result<()>,
    G: FnMut(io::Error),
    H: AsyncFnOnce() -> io::Result<(i64, Option<f64>)>,
{
    genericDeliver(json!({"sType":"output", "sLine":format!("$ {sOriginal}")})).await?;
    if sOriginal != sResolved {
        genericDeliver(json!({"sType":"output", "sLine":format!("  => {sResolved}")})).await?;
    }
    let (iExitCode, optionaldCpuSeconds) = fgenericAwaitWithHeartbeat(
        genericRun(), &genericDeliver, genericReport, RECORD_HEARTBEAT_INTERVAL,
    ).await?;
    if iExitCode != 0 {
        genericDeliver(json!({
            "sType":"commandFailed", "sCommand":sResolved, "sDirectory":sDirectory, "iExitCode":iExitCode,
            "sExitExplanation":fsExplainExitCode(iExitCode, sResolved, bHostProject),
        })).await?;
    }
    Ok((iExitCode, optionaldCpuSeconds))
}

/// Report an ordinary command list using normalized string variables.
/// The caller owns execution, its environment and each final output drain.
/// This excludes attestation reruns, which require per-invocation evidence.
pub(crate) async fn ftReportCommandList<F, G, H>(
    saCommands: &[String], jsonVariables: &Value, sDirectory: &str, bHostProject: bool,
    genericDeliver: F, mut genericReport: G, mut genericRun: H,
) -> io::Result<(i64, Option<f64>)>
where
    F: AsyncFn(Value) -> io::Result<()>,
    G: FnMut(io::Error),
    H: AsyncFnMut(&str) -> io::Result<(i64, Option<f64>)>,
{
    let mut optionaldTotal = Some(0.0);
    for sOriginal in saCommands {
        let sResolved = fsResolveWorkflowVariables(sOriginal, jsonVariables)
            .map_err(|sReason| io::Error::new(io::ErrorKind::InvalidInput, sReason))?;
        let (iExitCode, optionaldSeconds) = ftReportCommandStatus(
            sOriginal, &sResolved, sDirectory, bHostProject, &genericDeliver, &mut genericReport,
            async || genericRun(&sResolved).await,
        ).await?;
        optionaldTotal = optionaldTotal.zip(optionaldSeconds).map(|(dTotal, dSeconds)| dTotal + dSeconds);
        if iExitCode != 0 { return Ok((iExitCode, optionaldTotal)); }
    }
    Ok((0, optionaldTotal))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::{Cell, RefCell};
    use tokio::sync::Notify;

    #[tokio::test]
    async fn fnReportAnEmptyCommandListWithoutRunningOrEmittingAnything() {
        let tResult = ftReportCommandList(&[], &json!({}), "work", false,
            async |_| panic!("unexpected header"), |errorDelivery| panic!("{errorDelivery}"),
            async |_: &str| panic!("unexpected command")).await.unwrap();
        assert_eq!(tResult, (0, Some(0.0)));
    }

    #[tokio::test]
    async fn fnStopTheCommandListAfterCountingTheFirstFailedCommand() {
        let recordEvents = RefCell::new(Vec::new());
        let fnDeliver = async |jsonEvent| { recordEvents.borrow_mut().push(jsonEvent); Ok(()) };
        let saCommands = ["read {step:src.input}".into(), "check".into(), "unused".into()];
        let tResult = ftReportCommandList(&saCommands, &json!({"step:src.input":"file α"}), "work dir", true,
            &fnDeliver, |errorDelivery| panic!("{errorDelivery}"), async |sCommand: &str| {
                let mut baOutput = sCommand.as_bytes();
                let mut baError = &b""[..];
                crate::executionOutput::fnDeliverHostCommandOutput(&mut baOutput, &mut baError, 32,
                    &fnDeliver, |errorDelivery| panic!("{errorDelivery}")).await?;
                match sCommand {
                    "read file α" => Ok((0, Some(1.25))),
                    "check" => Ok((42, Some(0.5))),
                    _ => panic!("unexpected command"),
                }
            }).await.unwrap();
        assert_eq!(tResult, (42, Some(1.75)));
        assert_eq!(recordEvents.into_inner(), [
            json!({"sType":"output", "sLine":"$ read {step:src.input}"}),
            json!({"sType":"output", "sLine":"  => read file α"}),
            json!({"sType":"outputBatch", "listLines":["read file α"]}),
            json!({"sType":"output", "sLine":"$ check"}),
            json!({"sType":"outputBatch", "listLines":["check"]}),
            json!({"sType":"commandFailed", "sCommand":"check", "sDirectory":"work dir",
                   "iExitCode":42, "sExitExplanation":""}),
        ]);
    }

    #[tokio::test]
    async fn fnKeepMissingCpuReadingsAbsentThroughoutTheCommandList() {
        for iMissing in 0..=3 {
            let mut iRuns = 0;
            let tResult = ftReportCommandList(&["".into(), " ".into(), "last".into()], &json!({}), "work", true,
                async |_| Ok(()), |errorDelivery| panic!("{errorDelivery}"), async |sCommand: &str| {
                    assert_eq!(sCommand, ["", " ", "last"][iRuns]);
                    let optionaldSeconds = (iRuns != iMissing).then_some([0.0, 0.25, 1.5][iRuns]);
                    iRuns += 1;
                    Ok((0, optionaldSeconds))
                }).await.unwrap();
            assert_eq!(iRuns, 3);
            assert_eq!(tResult, (0, if iMissing < 3 { None } else { Some(1.75) }));
        }
    }

    #[tokio::test]
    async fn fnKeepTheContainerExplanationAndTheMissingReadingOnFailure() {
        let recordEvents = RefCell::new(Vec::new());
        let tResult = ftReportCommandList(&["one".into(), "{program} --check".into()],
            &json!({"program":"absent"}), "work", false,
            async |jsonEvent| { recordEvents.borrow_mut().push(jsonEvent); Ok(()) },
            |errorDelivery| panic!("{errorDelivery}"), async |sCommand: &str| {
                if sCommand == "one" { return Ok((0, Some(2.0))); }
                Ok((127, None))
            }).await.unwrap();
        assert_eq!(tResult, (127, None));
        let listEvents = recordEvents.into_inner();
        assert_eq!(listEvents.len(), 4);
        assert_eq!(listEvents[3]["sCommand"], "absent --check");
        assert!(listEvents[3]["sExitExplanation"].as_str().unwrap().contains("in the container"));
    }

    #[tokio::test]
    async fn fnRefuseUnnormalizedCommandVariablesBeforeAnyHeaderOrRun() {
        let errorInput = ftReportCommandList(&["{label}".into()], &json!({"label":3}), "work", false,
            async |_| panic!("unexpected header"), |errorDelivery| panic!("{errorDelivery}"),
            async |_: &str| panic!("unexpected command")).await.unwrap_err();
        assert_eq!(errorInput.kind(), io::ErrorKind::InvalidInput);
    }

    #[tokio::test]
    async fn fnPropagateACommandListErrorWithoutReportingAnExitOrStartingTheNextCommand() {
        let recordEvents = RefCell::new(Vec::new());
        let mut iRuns = 0;
        let resultWork = ftReportCommandList(&["one".into(), "two".into(), "three".into()],
            &json!({}), "work", false, async |jsonEvent| { recordEvents.borrow_mut().push(jsonEvent); Ok(()) },
            |errorDelivery| panic!("{errorDelivery}"), async |sCommand: &str| {
                iRuns += 1;
                if sCommand == "two" { return Err(io::Error::other("incomplete output")); }
                Ok((0, Some(1.0)))
            }).await;
        assert_eq!(resultWork.unwrap_err().to_string(), "incomplete output");
        assert_eq!(iRuns, 2);
        assert_eq!(recordEvents.into_inner(), [
            json!({"sType":"output", "sLine":"$ one"}),
            json!({"sType":"output", "sLine":"$ two"}),
        ]);
    }

    #[tokio::test]
    async fn fnEmitOneOriginalHeaderAndReturnTheExactSuccessReading() {
        let recordEvents = RefCell::new(Vec::new());
        let tResult = ftReportCommandStatus("program", "program", "work", false,
            async |jsonEvent| { recordEvents.borrow_mut().push(jsonEvent); Ok(()) },
            |errorDelivery| panic!("{errorDelivery}"), async || Ok((0, Some(0.25)))).await.unwrap();
        assert_eq!(tResult, (0, Some(0.25)));
        assert_eq!(recordEvents.into_inner(), [json!({"sType":"output", "sLine":"$ program"})]);
    }

    #[tokio::test]
    async fn fnSendTheFailureOnlyAfterTheLastHostBatch() {
        let recordEvents = RefCell::new(Vec::new());
        let fnDeliver = async |jsonEvent| { recordEvents.borrow_mut().push(jsonEvent); Ok(()) };
        let tResult = ftReportCommandStatus("original", "missing tool", "work", true,
            &fnDeliver, |errorDelivery| panic!("{errorDelivery}"), async || {
                assert_eq!(recordEvents.borrow().len(), 2);
                let mut baOutput = &b"last line"[..];
                let mut baError = &b""[..];
                crate::executionOutput::fnDeliverHostCommandOutput(&mut baOutput, &mut baError, 32,
                    &fnDeliver, |errorDelivery| panic!("{errorDelivery}")).await?;
                Ok((127, None))
            }).await.unwrap();
        assert_eq!(tResult, (127, None));
        let sExplanation = fsExplainExitCode(127, "missing tool", true);
        assert!(sExplanation.contains("missing on this machine"));
        assert_eq!(*recordEvents.borrow(), [
            json!({"sType":"output", "sLine":"$ original"}),
            json!({"sType":"output", "sLine":"  => missing tool"}),
            json!({"sType":"outputBatch", "listLines":["last line"]}),
            json!({"sType":"commandFailed", "sCommand":"missing tool", "sDirectory":"work",
                   "iExitCode":127, "sExitExplanation":sExplanation}),
        ]);
    }

    #[tokio::test]
    async fn fnReportTheContainerExplanationOrAnEmptyOneForUnknownExit() {
        for iExitCode in [127, 42] {
            let recordEvents = RefCell::new(Vec::new());
            let tResult = ftReportCommandStatus("program", "program", "some directory", false,
                async |jsonEvent| { recordEvents.borrow_mut().push(jsonEvent); Ok(()) },
                |errorDelivery| panic!("{errorDelivery}"), async || Ok((iExitCode, Some(0.0)))).await.unwrap();
            assert_eq!(tResult, (iExitCode, Some(0.0)));
            let listEvents = recordEvents.into_inner();
            assert_eq!(listEvents.len(), 2);
            assert_eq!(listEvents[1]["iExitCode"], iExitCode);
            if iExitCode == 127 {
                assert!(listEvents[1]["sExitExplanation"].as_str().unwrap().contains("in the container"));
            } else {
                assert_eq!(listEvents[1]["sExitExplanation"], "");
            }
        }
    }

    #[tokio::test]
    async fn fnPropagateEachHeaderAndFinalStatusErrorWithoutRepeatingTheRun() {
        for iRejected in 1..=3 {
            let recordCalls = Cell::new(0);
            let recordRuns = Cell::new(0);
            let resultRun = ftReportCommandStatus("original", "resolved", "work", false,
                async |_| {
                    recordCalls.set(recordCalls.get() + 1);
                    if recordCalls.get() == iRejected { return Err(io::Error::other("callback failed")); }
                    Ok(())
                }, |errorDelivery| panic!("{errorDelivery}"), async || {
                    recordRuns.set(recordRuns.get() + 1);
                    Ok((42, None))
                }).await;
            assert_eq!(resultRun.unwrap_err().to_string(), "callback failed");
            assert_eq!(recordCalls.get(), iRejected);
            assert_eq!(recordRuns.get(), i32::from(iRejected == 3));
        }
    }

    #[tokio::test]
    async fn fnKeepAnExecutionErrorDistinctFromAConfirmedExit() {
        let recordEvents = RefCell::new(Vec::new());
        let resultRun = ftReportCommandStatus("run", "run", "work", true,
            async |jsonEvent| { recordEvents.borrow_mut().push(jsonEvent); Ok(()) },
            |errorDelivery| panic!("{errorDelivery}"), async || Err(io::Error::other("read failed"))).await;
        assert_eq!(resultRun.unwrap_err().to_string(), "read failed");
        assert_eq!(recordEvents.into_inner(), [json!({"sType":"output", "sLine":"$ run"})]);
    }

    #[tokio::test]
    async fn fnRetryAfterTwoHeartbeatFailuresAndStopOnCompletion() {
        assert_eq!(RECORD_HEARTBEAT_INTERVAL, Duration::from_secs(15));
        let recordFinish = Notify::new();
        let recordEvents = RefCell::new(Vec::new());
        let mut listErrors = Vec::new();
        let fnDeliver = async |jsonEvent| {
            let mut listEvents = recordEvents.borrow_mut();
            listEvents.push(jsonEvent);
            if listEvents.len() < 3 { return Err(io::Error::other("missed beat")); }
            recordFinish.notify_one();
            Ok(())
        };
        let futureRun = fgenericAwaitWithHeartbeat(recordFinish.notified(), &fnDeliver,
            |errorDelivery| listErrors.push(errorDelivery.to_string()), Duration::from_millis(5));
        let recordStart = SystemTime::now().duration_since(SystemTime::UNIX_EPOCH).unwrap();
        tokio::time::timeout(Duration::from_secs(4), futureRun).await.unwrap();
        let recordEnd = SystemTime::now().duration_since(SystemTime::UNIX_EPOCH).unwrap();
        assert_eq!(listErrors, ["missed beat", "missed beat"]);
        assert_eq!(recordEvents.borrow().len(), 3);
        for jsonEvent in recordEvents.borrow().iter() {
            assert_eq!(jsonEvent.as_object().unwrap().len(), 2);
            assert_eq!(jsonEvent["sType"], "wsHeartbeat");
            let dTime = jsonEvent["fEpoch"].as_f64().unwrap();
            assert!((recordStart.as_secs_f64()..=recordEnd.as_secs_f64()).contains(&dTime));
        }
    }

    #[tokio::test]
    async fn fnKeepSendingHeartbeatsUntilTheLastBatchPrecedesTheFailure() {
        let recordEvents = RefCell::new(Vec::new());
        let recordHeartbeat = Notify::new();
        let fnDeliver = async |jsonEvent: Value| {
            if jsonEvent["sType"] == "wsHeartbeat" { recordHeartbeat.notify_one(); }
            recordEvents.borrow_mut().push(jsonEvent);
            Ok(())
        };
        let recordStart = tokio::time::Instant::now();
        let futureRun = ftReportCommandStatus("program", "program", "work", true,
            &fnDeliver, |errorDelivery| panic!("{errorDelivery}"), async || {
                recordHeartbeat.notified().await;
                fnDeliver(json!({"sType":"outputBatch", "listLines":["last"]})).await?;
                Ok((42, None))
            });
        let tResult = tokio::time::timeout(Duration::from_secs(40), futureRun).await.unwrap().unwrap();
        assert_eq!(tResult, (42, None));
        assert!(recordStart.elapsed() >= Duration::from_secs(15));
        let listEvents = recordEvents.into_inner();
        let listKinds: Vec<_> = listEvents.iter().map(|jsonEvent| jsonEvent["sType"].as_str().unwrap()).collect();
        assert_eq!(listKinds, ["output", "wsHeartbeat", "outputBatch", "commandFailed"]);
    }

    #[tokio::test]
    async fn fnFinishWhileTheHeartbeatCallbackIsPending() {
        let recordStarted = Notify::new();
        let fnDeliver = async |_| {
            recordStarted.notify_one();
            std::future::pending::<io::Result<()>>().await
        };
        let futureRun = fgenericAwaitWithHeartbeat(recordStarted.notified(), &fnDeliver,
            |errorDelivery| panic!("{errorDelivery}"), Duration::from_millis(5));
        tokio::time::timeout(Duration::from_secs(4), futureRun).await.unwrap();
    }
}
