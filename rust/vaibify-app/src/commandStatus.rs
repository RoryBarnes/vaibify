//! Command display events around an independently owned execution.
#![forbid(unsafe_code)]

use std::future::Future;
use std::io;
use std::time::{Duration, SystemTime};
use serde_json::{Value, json};
use vaibify_domain::stepExitExplanation::fsExplainExitCode;
use vaibify_runtime::workflowPlanning::{flistCreateTestCommandGroups, fsResolveWorkflowVariables};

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

/// Run a prepared ordinary step. The caller owns the command lists, the
/// success recorder and the separate test result. Reruns need their own ledger.
pub(crate) async fn ftRunOrdinaryStepSections<F, G, H, J>(
    sRunMode: &str, bPlotOnly: bool, bHasTestCommands: bool,
    mut genericRunSection: F, mut genericRecord: G, genericTest: H, genericDeliver: J,
) -> io::Result<(i64, Option<f64>)>
where
    F: AsyncFnMut(&str) -> io::Result<(i64, Option<f64>)>,
    G: AsyncFnMut(&str) -> io::Result<()>,
    H: AsyncFnOnce() -> io::Result<i64>,
    J: AsyncFnOnce(Value) -> io::Result<()>,
{
    if !matches!(sRunMode, "full" | "dataOnly" | "plotsOnly") {
        return Err(io::Error::new(io::ErrorKind::InvalidInput, "Expected an ordinary step run mode"));
    }
    let mut optionaldTotal = Some(0.0);
    if sRunMode != "plotsOnly" && !bPlotOnly {
        let (iExitCode, optionaldData) = genericRunSection("data").await?;
        if iExitCode != 0 { return Ok((iExitCode, optionaldData)); }
        optionaldTotal = optionaldData;
        genericRecord("data").await?;
    }
    if sRunMode != "dataOnly" {
        let (iExitCode, optionaldPlot) = genericRunSection("plot").await?;
        optionaldTotal = optionaldTotal.zip(optionaldPlot).map(|(dData, dPlot)| dData + dPlot);
        if iExitCode != 0 {
            if sRunMode != "plotsOnly" && bHasTestCommands {
                genericDeliver(json!({"sType":"output","sLine":"Tests not run: the plot commands failed."})).await?;
            }
            return Ok((iExitCode, optionaldTotal));
        }
        genericRecord("plot").await?;
    }
    if sRunMode != "plotsOnly" && bHasTestCommands {
        let _ = genericTest().await?;
    }
    Ok((0, optionaldTotal))
}

/// Run the resolved categories of an ordinary step. The supplied handlers
/// own execution and saving the log. An empty plan emits no verdict.
pub(crate) async fn fiReportStepTests<F, G, H>(
    jsonStep: &Value, iStepNumber: usize, sStepLabel: &str,
    mut genericRun: F, genericSave: G, mut genericDeliver: H,
) -> io::Result<i64>
where
    F: AsyncFnMut(&str, &[String]) -> io::Result<(i64, String)>,
    G: AsyncFnOnce(usize, Vec<String>) -> io::Result<()>,
    H: AsyncFnMut(Value) -> io::Result<()>,
{
    let listGroups = flistCreateTestCommandGroups(jsonStep)
        .map_err(|sReason| io::Error::new(io::ErrorKind::InvalidInput, sReason))?;
    if listGroups.is_empty() { return Ok(0); }
    genericDeliver(json!({"sType":"output", "sLine":"--- Running unit tests ---"})).await?;
    let mut jsonDetails = json!({});
    let mut saOutputs = Vec::new();
    let mut saLog = Vec::new();
    let mut bPassed = true;
    for (sKey, saCommands) in listGroups {
        let sSection = match sKey.as_str() {
            "dictIntegrity" => "integrity", "dictQualitative" => "qualitative",
            "dictQuantitative" => "quantitative", "legacy" => "legacy",
            _ => return Err(io::Error::other("Unknown test category")),
        };
        let sScope = if sStepLabel.is_empty() { String::new() } else { format!("{sStepLabel}.{sSection}") };
        let (iExitCode, sOutput) = genericRun(&sScope, &saCommands).await?;
        bPassed &= iExitCode == 0;
        let sStatus = if iExitCode == 0 { "passed" } else { "failed" };
        jsonDetails[&sKey] = json!({"sStatus":sStatus, "sOutput":sOutput});
        if !sOutput.is_empty() { saLog.extend(sOutput.split('\n').map(str::to_owned)); }
        saOutputs.push(sOutput);
    }
    genericSave(iStepNumber, saLog).await?;
    let sResult = if bPassed { "passed" } else { "failed" };
    genericDeliver(json!({
        "sType":"testResult", "iStepNumber":iStepNumber, "sResult":sResult,
        "sOutput":saOutputs.join("\n"), "dictCategoryResults":jsonDetails,
    })).await?;
    Ok(i64::from(!bPassed))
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

    #[tokio::test]
    async fn fnRecordEachSuccessfulSectionBeforeTheNextAndKeepTheTestExitSeparate() {
        let recordOrder = RefCell::new(Vec::new());
        let saData = ["measure {input}".to_string()];
        let saPlots = ["draw".to_string()];
        let tResult = ftRunOrdinaryStepSections("full", false, true,
            async |sSection| {
                let saCommands = if sSection == "data" { &saData } else { &saPlots };
                ftReportCommandList(saCommands, &json!({"input":"source"}), "work", true,
                    async |_| Ok(()), |error| panic!("{error}"), async |sCommand: &str| {
                        recordOrder.borrow_mut().push(sCommand.to_owned());
                        Ok((0, Some(if sCommand == "draw" { 2.0 } else { 0.25 })))
                    }).await
            },
            async |sSection| { recordOrder.borrow_mut().push(format!("record {sSection}")); Ok(()) },
            async || { recordOrder.borrow_mut().push("test".to_owned()); Ok(17) },
            async |_| panic!("unexpected skip"),
        ).await.unwrap();
        assert_eq!(recordOrder.into_inner(), ["measure source", "record data", "draw", "record plot", "test"]);
        assert_eq!(tResult, (0, Some(2.25)));
    }

    #[tokio::test]
    async fn fnKeepTheFirstFailureAndExplainOnlyTestsSkippedByAPlotFailure() {
        for (sMode, bTests, sFailed, bExplain) in [
            ("full", true, "data", false), ("full", true, "plot", true),
            ("plotsOnly", true, "plot", false), ("full", false, "plot", false),
        ] {
            let mut saRuns = Vec::new();
            let mut saRecorded = Vec::new();
            let mut listEvents = Vec::new();
            let tResult = ftRunOrdinaryStepSections(sMode, false, bTests,
                async |sSection: &str| {
                    saRuns.push(sSection.to_owned());
                    Ok((if sSection == sFailed { 23 } else { 0 }, Some(0.5)))
                },
                async |sSection: &str| { saRecorded.push(sSection.to_owned()); Ok(()) },
                async || panic!("unexpected tests"),
                async |jsonEvent| { listEvents.push(jsonEvent); Ok(()) },
            ).await.unwrap();
            if sFailed == "data" || sMode == "plotsOnly" {
                assert_eq!(saRuns, [sFailed]);
                assert!(saRecorded.is_empty());
                assert_eq!(tResult, (23, Some(0.5)));
            } else {
                assert_eq!(saRuns, ["data", "plot"]);
                assert_eq!(saRecorded, ["data"]);
                assert_eq!(tResult, (23, Some(1.0)));
            }
            let listExpected = if bExplain {
                vec![json!({"sType":"output","sLine":"Tests not run: the plot commands failed."})]
            } else { Vec::new() };
            assert_eq!(listEvents, listExpected);
        }
    }

    #[tokio::test]
    async fn fnRespectModeAndPlotOnlyWithoutReportingPartialCpuTime() {
        for (sMode, bPlotOnly, saExpected, bTests) in [
            ("full", true, vec!["plot"], true), ("dataOnly", true, vec![], true),
            ("dataOnly", false, vec!["data"], true), ("plotsOnly", false, vec!["plot"], false),
            ("full", false, vec!["data", "plot"], true),
        ] {
            for sMissing in ["data", "plot"] {
                let mut saRecorded = Vec::new();
                let mut bTested = false;
                let tResult = ftRunOrdinaryStepSections(sMode, bPlotOnly, true,
                    async |sSection| Ok((0, (sSection != sMissing).then_some(0.75))),
                    async |sSection: &str| { saRecorded.push(sSection.to_owned()); Ok(()) },
                    async || { bTested = true; Ok(0) }, async |_| panic!("unexpected message"),
                ).await.unwrap();
                assert_eq!(saRecorded, saExpected);
                assert_eq!(bTested, bTests);
                let optionaldTotal = (!saExpected.contains(&sMissing)).then_some(0.75 * saExpected.len() as f64);
                assert_eq!(tResult, (0, optionaldTotal));
            }
        }
    }

    #[tokio::test]
    async fn fnRefuseNonordinaryModesAndPropagateFailedSectionRecording() {
        for sMode in ["rerun", "other"] {
            assert_eq!(ftRunOrdinaryStepSections(sMode, false, true, async |_| panic!("unexpected section"),
                async |_| panic!("unexpected record"), async || panic!("unexpected tests"),
                async |_| panic!("unexpected message")).await.unwrap_err().kind(), io::ErrorKind::InvalidInput);
        }
        let tResult = ftRunOrdinaryStepSections("full", false, false,
            async |_| Ok((0, Some(0.0))), async |_| Ok(()),
            async || panic!("unexpected tests"), async |_| panic!("unexpected message"),
        ).await.unwrap();
        assert_eq!(tResult, (0, Some(0.0)));
        let errorRecord = ftRunOrdinaryStepSections("full", false, true,
            async |sSection| { assert_eq!(sSection, "data"); Ok((0, Some(1.0))) },
            async |_| Err(io::Error::other("record failed")), async || panic!("unexpected tests"),
            async |_| panic!("unexpected message"),
        ).await.unwrap_err();
        assert_eq!(errorRecord.to_string(), "record failed");
    }

    #[tokio::test]
    async fn fnCollectAllCategoriesInOrderAndSaveTheLogBeforeReportingFailure() {
        let jsonStep = json!({"dictTests":{
            "dictQuantitative":{"saCommands":["compare"]},
            "dictIntegrity":{"saCommands":["check"]},
            "dictQualitative":{"saCommands":["view"]}
        }, "saTestCommands":["check","manual","compare","view"]});
        let recordTrace = RefCell::new(Vec::new());
        let iExit = fiReportStepTests(&jsonStep, 9, "A04",
            async |sScope: &str, saCommands: &[String]| {
                recordTrace.borrow_mut().push(json!([sScope, saCommands]));
                let (iCode, sOutput) = match sScope {
                    "A04.integrity" => (0, "left\n"), "A04.qualitative" => (-9, ""),
                    "A04.quantitative" => (17, "line\r\nend"), "A04.legacy" => (0, "ok"),
                    _ => panic!("unexpected scope"),
                };
                Ok((iCode, sOutput.to_owned()))
            },
            async |iStep, saLines| { recordTrace.borrow_mut().push(json!(["save",iStep,saLines])); Ok(()) },
            async |jsonEvent| { recordTrace.borrow_mut().push(jsonEvent); Ok(()) },
        ).await.unwrap();
        assert_eq!(iExit, 1);
        assert_eq!(recordTrace.into_inner(), vec![
            json!({"sType":"output","sLine":"--- Running unit tests ---"}),
            json!(["A04.integrity",["check"]]), json!(["A04.qualitative",["view"]]),
            json!(["A04.quantitative",["compare"]]), json!(["A04.legacy",["manual"]]),
            json!(["save",9,["left","","line\r","end","ok"]]),
            json!({"sType":"testResult","iStepNumber":9,"sResult":"failed","sOutput":"left\n\n\nline\r\nend\nok",
                "dictCategoryResults":{
                    "dictIntegrity":{"sStatus":"passed","sOutput":"left\n"},
                    "dictQualitative":{"sStatus":"failed","sOutput":""},
                    "dictQuantitative":{"sStatus":"failed","sOutput":"line\r\nend"},
                    "legacy":{"sStatus":"passed","sOutput":"ok"}
                }}),
        ]);
    }

    #[tokio::test]
    async fn fnDistinguishAnEmptyTestPlanFromPassingTestsWithNoOutput() {
        for jsonStep in [json!({}), json!({"saTestCommands":[]}), json!({"saTestCommands":[1]})] {
            let resultRun = fiReportStepTests(&jsonStep, 0, "", async |_, _| panic!("unexpected command"),
                async |_, _| panic!("unexpected log"), async |_| panic!("unexpected verdict")).await;
            if jsonStep["saTestCommands"] == json!([1]) {
                assert_eq!(resultRun.unwrap_err().kind(), io::ErrorKind::InvalidInput);
            } else { assert_eq!(resultRun.unwrap(), 0); }
        }
        let mut listEvents = Vec::new();
        let mut bSaved = false;
        let iExit = fiReportStepTests(&json!({"saTestCommands":["silent"]}), 7, "",
            async |sScope: &str, _| { assert!(sScope.is_empty()); Ok((0, String::new())) },
            async |iStep, saLines: Vec<String>| {
                assert_eq!(iStep, 7);
                assert!(saLines.is_empty());
                bSaved = true;
                Ok(())
            },
            async |jsonEvent| { listEvents.push(jsonEvent); Ok(()) },
        ).await.unwrap();
        assert!(bSaved);
        assert_eq!(iExit, 0);
        assert_eq!(listEvents.len(), 2);
        assert_eq!(listEvents[1], json!({"sType":"testResult","iStepNumber":7,"sResult":"passed","sOutput":"",
            "dictCategoryResults":{"legacy":{"sStatus":"passed","sOutput":""}}}));
    }

    #[tokio::test]
    async fn fnPropagateTestHandlerErrorsWithoutInventingAVerdict() {
        for sFailure in ["announce", "run", "save", "deliver"] {
            let mut iDelivered = 0;
            let errorRun = fiReportStepTests(&json!({"saTestCommands":["check"]}), 1, "A01",
                async |_, _| {
                    if sFailure == "run" { return Err(io::Error::other("run")); }
                    Ok((0, "done".to_owned()))
                },
                async |_, _| if sFailure == "save" { Err(io::Error::other("save")) } else { Ok(()) },
                async |_| {
                    iDelivered += 1;
                    let sStage = if iDelivered == 1 { "announce" } else { "deliver" };
                    if sStage == sFailure { return Err(io::Error::other(sStage)); }
                    Ok(())
                },
            ).await.unwrap_err();
            assert_eq!(errorRun.to_string(), sFailure);
            assert_eq!(iDelivered, if sFailure == "deliver" { 2 } else { 1 });
        }
    }
}
