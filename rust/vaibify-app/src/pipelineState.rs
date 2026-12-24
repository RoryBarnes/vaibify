//! In-memory runner state and partial updates for the pipeline state writer.
#![forbid(unsafe_code)]

use serde_json::{Value, json};
use vaibify_domain::operationJournal::{DecodedJournalObject, DecodedJournalValue};
use vaibify_runtime::ownershipRegistry::PipelineRun;

const I_MAX_OUTPUT_LINES: usize = 500;

/// Both timestamps are sampled in UTC. A missing clock value cannot
/// establish a fresh heartbeat.
pub(crate) fn foptionaljsonBuildInitialState<F>(
    recordRun: &PipelineRun, sAction: &str, sLogPath: &str, iStepCount: usize, iRunnerPid: u32, mut genericReadIso: F,
) -> Option<Value>
where F: FnMut() -> Option<String>,
{
    let sStartTime = genericReadIso()?;
    let sLastHeartbeat = genericReadIso()?;
    Some(json!({
        "bRunning": true,
        "sAction": sAction,
        "sLogPath": sLogPath,
        "sWorkflowPath": recordRun.sWorkflowPath,
        "sProjectRepoPath": recordRun.sProjectRepoPath,
        "sPhase": "running",
        "sStartTime": sStartTime,
        "sEndTime": "",
        "iExitCode": -1,
        "iActiveStep": -1,
        "iStepCount": iStepCount,
        "dictStepResults": {},
        "listRecentOutput": [],
        "iRunnerPid": iRunnerPid,
        "sLastHeartbeat": sLastHeartbeat,
        "sFailureReason": "",
        "sActiveStepStartedIso": "",
        "fActiveStepBudgetSeconds": 0.0,
    }))
}

pub(crate) fn fjsonBuildHeartbeatUpdate(sNowIso: &str) -> Value {
    json!({"sLastHeartbeat": sNowIso})
}

/// Drive the run owner through finalization, then drain the writer separately.
/// Enqueue and diagnostic callbacks must be nonblocking. Neither a poll nor a
/// socket connection owns this loop.
pub(crate) async fn fgenericRunWithStateHeartbeat<T, F, G>(
    futureRun: impl std::future::Future<Output = T>, mut genericEnqueue: F, mut genericReport: G,
) -> T
where
    F: FnMut(Value) -> std::io::Result<()>,
    G: FnMut(std::io::Error),
{
    tokio::pin!(futureRun);
    loop {
        tokio::select! {
            biased;
            genericResult = &mut futureRun => return genericResult,
            _ = tokio::time::sleep(std::time::Duration::from_secs(5)) => {}
        }
        let resultUpdate = match crate::ownedChild::foptionalsReadCurrentClaimIso() {
            Some(sNow) => genericEnqueue(fjsonBuildHeartbeatUpdate(&sNow)),
            None => Err(std::io::Error::other("Could not read the pipeline heartbeat clock")),
        };
        if let Err(errorUpdate) = resultUpdate { genericReport(errorUpdate); }
    }
}

fn fdReadPositiveBudget(optionaljsonValue: Option<&DecodedJournalValue>) -> Result<f64, &'static str> {
    use crate::pythonCharacters::{foptionalsNormalizePythonNumber, foptionalsReadUnicode};
    let dBudget = match optionaljsonValue {
        Some(DecodedJournalValue::Boolean(true)) => 1.0,
        Some(DecodedJournalValue::Integer(iValue)) => iValue.fsBorrowCanonicalDecimal().parse::<f64>().ok()
            .filter(|dValue| dValue.is_finite()).ok_or("Step budget integer is too large")?,
        Some(DecodedJournalValue::Float(dValue)) => *dValue,
        Some(DecodedJournalValue::String(sText)) => foptionalsReadUnicode(sText)
            .and_then(|sValue| foptionalsNormalizePythonNumber(sValue.trim()))
            .and_then(|sNumber| sNumber.parse::<f64>().ok()).unwrap_or(0.0),
        _ => 0.0,
    };
    Ok(if dBudget > 0.0 { dBudget } else { 0.0 })
}

pub(crate) fn fdictReadAutomaticStep(
    dictWorkflow: &DecodedJournalObject, iIndex: usize,
) -> Result<&DecodedJournalObject, &'static str> {
    let Some(DecodedJournalValue::Array(listSteps)) = dictWorkflow.foptionaljsonFind("listSteps") else {
        return Err("Missing workflow steps");
    };
    let Some(jsonStep @ DecodedJournalValue::Object(dictStep)) = listSteps.get(iIndex) else {
        return Err("Missing or invalid workflow step");
    };
    if vaibify_domain::stepLabels::fbClassifyDecodedStep(jsonStep) {
        return Err("Expected an automatic step");
    }
    Ok(dictStep)
}

/// Resolve the budget before dependency checks. Emit this event only after they pass.
pub(crate) fn fjsonBuildAutomaticStepEvent(
    dictWorkflow: &DecodedJournalObject, iIndex: usize,
) -> Result<Value, &'static str> {
    let dictStep = fdictReadAutomaticStep(dictWorkflow, iIndex)?;
    let mut dBudget = fdReadPositiveBudget(dictStep.foptionaljsonFind("fWallClockBudgetSeconds"))?;
    if dBudget == 0.0 {
        dBudget = fdReadPositiveBudget(dictWorkflow.foptionaljsonFind("fDefaultWallClockBudgetSeconds"))?;
    }
    if !dBudget.is_finite() { return Err("Step budget cannot be represented in JSON"); }
    Ok(json!({"sType": "stepStarted", "iStepNumber": iIndex + 1, "fWallClockBudgetSeconds": dBudget}))
}

// Scaling the binary value before rounding can move it onto a decimal tie.
fn fdRoundRunSeconds(dSeconds: f64) -> Result<f64, &'static str> {
    if !dSeconds.is_finite() { return Err("Expected finite run seconds"); }
    format!("{dSeconds:.1}").parse().map_err(|_| "Could not round run seconds")
}

/// Wall duration and the UTC finish stamp use separate samples, as in the runner.
pub(crate) fn fjsonBuildStepStats(
    iStepNumber: usize, dStartedEpoch: f64, dEndedEpoch: f64, iFinishedUnixNanoseconds: i128,
    optionaldCpuTime: Option<f64>, optionaliExitCode: Option<i64>, optionalbDeterminismApplied: Option<bool>,
) -> Result<Value, &'static str> {
    let (sClock, _) = crate::calendarClock::foptionaltFormatUtcClock(iFinishedUnixNanoseconds)
        .ok_or("Step finish time is outside the UTC calendar")?;
    let mut jsonStats = json!({
        "fWallClock": fdRoundRunSeconds(dEndedEpoch - dStartedEpoch)?,
        "sFinishedUtc": format!("{sClock}Z"),
    });
    if let Some(dCpuTime) = optionaldCpuTime { jsonStats["fCpuTime"] = json!(fdRoundRunSeconds(dCpuTime)?); }
    if let Some(iExitCode) = optionaliExitCode { jsonStats["iExitCode"] = json!(iExitCode); }
    if let Some(bApplied) = optionalbDeterminismApplied { jsonStats["bDeterminismEnvApplied"] = json!(bApplied); }
    Ok(json!({"sType":"stepStats", "iStepNumber":iStepNumber, "dictRunStats":jsonStats}))
}

/// Stamp the timer when the writer receives the event.
pub(crate) fn fjsonBuildStepUpdateFromEvent(jsonEvent: &Value, sNowIso: &str) -> Result<Value, &'static str> {
    if jsonEvent["sType"] != "stepStarted" { return Err("Expected a stepStarted event"); }
    let iStepNumber = jsonEvent["iStepNumber"].as_u64().and_then(|iNumber| usize::try_from(iNumber).ok())
        .ok_or("Missing or invalid step number")?;
    let dBudget = match jsonEvent.get("fWallClockBudgetSeconds") {
        Some(jsonValue) => jsonValue.as_f64().ok_or("Expected a resolved numeric step budget")?,
        None => 0.0,
    };
    fjsonBuildStepStarted(iStepNumber, dBudget, sNowIso)
}

pub(crate) fn fjsonBuildStepStarted(
    iStepNumber: usize, dBudgetSeconds: f64, sNowIso: &str,
) -> Result<Value, &'static str> {
    if !dBudgetSeconds.is_finite() { return Err("Step budget cannot be represented in JSON"); }
    Ok(json!({
        "iActiveStep": iStepNumber,
        "sActiveStepStartedIso": sNowIso,
        "fActiveStepBudgetSeconds": if dBudgetSeconds == 0.0 { 0.0 } else { dBudgetSeconds },
    }))
}

pub(crate) fn fjsonBuildInteractivePause(iStepNumber: usize, sStepName: &str) -> Value {
    json!({
        "bRunning": true,
        "bInteractivePause": true,
        "iActiveStep": iStepNumber,
        "sActiveStepName": sStepName,
        "sActiveStepStartedIso": "",
        "fActiveStepBudgetSeconds": 0.0,
    })
}

/// A pending metadata commit leaves the run active.
pub(crate) fn fjsonBuildFinalizingState() -> Value {
    json!({"sPhase": "finalizing"})
}

pub(crate) fn fjsonBuildCompletedState(iExitCode: i32, sNowIso: &str) -> Value {
    json!({
        "bRunning": false,
        "bInteractivePause": false,
        "sPhase": "terminal",
        "iActiveStep": -1,
        "iExitCode": iExitCode,
        "sEndTime": sNowIso,
        "sActiveStepStartedIso": "",
        "fActiveStepBudgetSeconds": 0.0,
    })
}

pub(crate) fn fnAppendOutput(listRecentOutput: &mut Vec<Value>, sLine: String) {
    listRecentOutput.push(Value::String(sLine));
    let iExcess = listRecentOutput.len().saturating_sub(I_MAX_OUTPUT_LINES);
    if iExcess != 0 { drop(listRecentOutput.drain(..iExcess)); }
}

const D_STALE_HEARTBEAT_SECONDS: f64 = 60.0;

/// Read the offset-bearing ISO stamps written by the runner.
fn foptionaldReadRunnerEpoch(sTime: &str) -> Option<f64> {
    use crate::calendarClock::{I_MICROSECONDS_PER_SECOND, I_UNIX_EPOCH_MICROSECONDS, foptionaliReadUtcMicroseconds};
    let iMicroseconds = foptionaliReadUtcMicroseconds(sTime)? - I_UNIX_EPOCH_MICROSECONDS;
    // The integer conversion would round distant timestamps before division.
    if iMicroseconds.unsigned_abs() > (1 << 53) {
        return format!("{iMicroseconds}e-6").parse().ok();
    }
    Some(iMicroseconds as f64 / I_MICROSECONDS_PER_SECOND as f64)
}

/// An absent legacy heartbeat cannot establish staleness. An unsupported
/// timestamp is a separate observation, pending the persisted-state reader.
pub(crate) fn foptionalbIsHeartbeatStale(sLastHeartbeat: &str, dNowEpoch: f64) -> Option<bool> {
    if sLastHeartbeat.is_empty() { return Some(false); }
    if !dNowEpoch.is_finite() { return None; }
    Some(dNowEpoch - foptionaldReadRunnerEpoch(sLastHeartbeat)? > D_STALE_HEARTBEAT_SECONDS)
}

/// Recorded when the runner stopped without writing its own exit code.
const I_RUNNER_DISAPPEARED_EXIT: i32 = -9999;

/// Declare a running state dead once its heartbeat is stale, or return none
/// when it stands. The incident is the cause and its time. A container can
/// read this file, so the caller first removes credentials and host paths,
/// collapses whitespace and limits the length. The caller also stamps the
/// project path the state was read from, so the result returns to that file.
/// An unreadable field is an error, never a live or dead run.
pub(crate) fn foptionaljsonDeclareRunnerDead(
    jsonState: &Value, optionaltIncident: Option<(&str, &str)>, dNowEpoch: f64, sNowIso: &str,
) -> Result<Option<Value>, &'static str> {
    let dictState = jsonState.as_object().ok_or("Expected a run state")?;
    match dictState.get("bRunning") {
        None | Some(Value::Bool(false)) => return Ok(None),
        Some(Value::Bool(true)) => {}
        Some(_) => return Err("Expected a true or false running flag"),
    }
    let sHeartbeat = match dictState.get("sLastHeartbeat") {
        None => "",
        Some(jsonHeartbeat) => jsonHeartbeat.as_str().ok_or("Expected a text heartbeat")?,
    };
    if !foptionalbIsHeartbeatStale(sHeartbeat, dNowEpoch).ok_or("The heartbeat time cannot be read")? { return Ok(None); }
    let dAge = dNowEpoch - foptionaldReadRunnerEpoch(sHeartbeat).ok_or("The heartbeat time cannot be read")?;
    let mut dictDead = dictState.clone();
    // Read the active step before the completed fields clear it.
    let jsonActiveStep = dictState.get("iActiveStep").cloned().unwrap_or_else(|| json!(-1));
    let Value::Object(dictCompleted) = fjsonBuildCompletedState(I_RUNNER_DISAPPEARED_EXIT, sNowIso) else {
        return Err("Expected completed run fields");
    };
    dictDead.extend(dictCompleted);
    dictDead.extend([
        (String::from("iActiveStepAtDeath"), jsonActiveStep),
        (String::from("sFailureReason"),
            json!(format!("heartbeat_stale (last beat {dAge:.0}s ago, window {D_STALE_HEARTBEAT_SECONDS:.0}s)"))),
    ]);
    if let Some((sCause, sIncidentIso)) = optionaltIncident {
        dictDead.extend([(String::from("sFailureCauseHost"), json!(sCause)), (String::from("sLastHostIncidentIso"), json!(sIncidentIso))]);
    } else {
        for sField in ["sFailureCauseHost", "sLastHostIncidentIso"] { let _ = dictDead.entry(sField).or_insert_with(|| json!("")); }
    }
    Ok(Some(Value::Object(dictDead)))
}

/// Advisory only. Recompute from the step clock on each poll.
pub(crate) fn foptionaljsonBuildActiveStepBudgetStatus(
    bRunning: bool, dBudgetSeconds: f64, sStartedIso: &str, dNowEpoch: f64,
) -> Option<Value> {
    if !dBudgetSeconds.is_finite() { return None; }
    let dBudget = if dBudgetSeconds > 0.0 { dBudgetSeconds } else { 0.0 };
    let dElapsed = if bRunning && dBudget > 0.0 && !sStartedIso.is_empty() {
        if !dNowEpoch.is_finite() { return None; }
        (dNowEpoch - foptionaldReadRunnerEpoch(sStartedIso)?).max(0.0)
    } else {
        0.0
    };
    Some(json!({
        "fActiveStepBudgetSeconds": dBudget,
        "fActiveStepElapsedSeconds": dElapsed,
        "bActiveStepOverBudget": dElapsed > dBudget,
    }))
}

/// Only a confirmed absence or a known run can supply a poll result.
pub(crate) enum PipelineObservation<'a> {
    Absent,
    Observed(&'a Value),
}

pub(crate) fn foptionaljsonBuildRunStateForPoll(
    recordObservation: PipelineObservation<'_>, sOpenWorkflowPath: &str, dNowEpoch: f64,
) -> Option<Value> {
    let jsonIdle = json!({"bRunning": false});
    let jsonState = match recordObservation {
        PipelineObservation::Absent => &jsonIdle,
        PipelineObservation::Observed(jsonRun) => {
            let sPath = match jsonRun.get("sWorkflowPath") { Some(jsonPath) => jsonPath.as_str()?, None => "" };
            if !sPath.is_empty() && !sOpenWorkflowPath.is_empty() && sPath != sOpenWorkflowPath {
                &jsonIdle
            } else {
                jsonRun
            }
        }
    };
    let bRunning = jsonState.get("bRunning")?.as_bool()?;
    let dBudget = match jsonState.get("fActiveStepBudgetSeconds") {
        Some(jsonValue) => jsonValue.as_f64()?, None => 0.0,
    };
    let sStart = match jsonState.get("sActiveStepStartedIso") { Some(jsonValue) => jsonValue.as_str()?, None => "" };
    let mut jsonPoll = foptionaljsonBuildActiveStepBudgetStatus(bRunning, dBudget, sStart, dNowEpoch)?;
    jsonPoll["bRunning"] = Value::Bool(bRunning);
    jsonPoll["iActiveStep"] = match jsonState.get("iActiveStep") {
        Some(jsonStep) => Value::from(jsonStep.as_i64()?), None => Value::from(-1),
    };
    jsonPoll["dictStepResults"] = match jsonState.get("dictStepResults") {
        Some(jsonResults) => Value::Object(jsonResults.as_object()?.clone()), None => json!({}),
    };
    Some(jsonPoll)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn frecordCreateRun() -> PipelineRun {
        PipelineRun {
            sWorkflowPath: "/input/.vaibify/projects/model.json".into(),
            sProjectRepoPath: "/output".into(), sWorkflowName: "model".into(), sRunId: "marker".into(),
        }
    }

    #[test]
    fn fnTakeBothInitialTimesAndKeepTheLoadedWorkflowSeparateFromItsRepository() {
        let recordRun = frecordCreateRun();
        let mut iterTimes = ["2026-01-01T00:00:01+00:00", "2026-01-01T00:00:01.125000+00:00"].into_iter();
        let jsonState = foptionaljsonBuildInitialState(&recordRun, "runAll", "run.log", 9, 572,
            || iterTimes.next().map(str::to_owned)).unwrap();
        assert_eq!(jsonState, json!({
            "bRunning": true, "sAction": "runAll", "sLogPath": "run.log", "sPhase": "running",
            "sWorkflowPath": "/input/.vaibify/projects/model.json", "sProjectRepoPath": "/output",
            "sStartTime": "2026-01-01T00:00:01+00:00", "sLastHeartbeat": "2026-01-01T00:00:01.125000+00:00",
            "sEndTime": "", "iExitCode": -1, "iActiveStep": -1, "iRunnerPid": 572, "iStepCount": 9,
            "dictStepResults": {}, "listRecentOutput": [], "sFailureReason": "",
            "sActiveStepStartedIso": "", "fActiveStepBudgetSeconds": 0.0,
        }));
        for listAvailable in [vec![], vec!["2026-01-01T00:00:01+00:00"]] {
            let mut iterAvailable = listAvailable.into_iter();
            assert!(foptionaljsonBuildInitialState(&recordRun, "runAll", "", 1, 0,
                || iterAvailable.next().map(str::to_owned)).is_none());
        }
    }

    #[test]
    fn fnKeepBudgetAndHeartbeatIndependentAndClearTheTimerOnPause() {
        let sStart = "2026-01-02T00:00:00+00:00";
        let sBeat = "2026-01-02T00:01:00+00:00";
        assert_eq!(fjsonBuildStepStarted(14, 0.125, sStart).unwrap(), json!({
            "iActiveStep": 14, "sActiveStepStartedIso": sStart, "fActiveStepBudgetSeconds": 0.125,
        }));
        assert_eq!(fjsonBuildStepStarted(1, -0.0, sStart).unwrap()["fActiveStepBudgetSeconds"].to_string(), "0.0");
        for dBudget in [f64::INFINITY, f64::NEG_INFINITY, f64::NAN] {
            assert!(fjsonBuildStepStarted(1, dBudget, sStart).is_err());
        }
        assert_eq!(fjsonBuildHeartbeatUpdate(sBeat), json!({"sLastHeartbeat": sBeat}));
        assert_eq!(fjsonBuildInteractivePause(15, "check δ"), json!({
            "bRunning": true, "bInteractivePause": true, "iActiveStep": 15, "sActiveStepName": "check δ",
            "sActiveStepStartedIso": "", "fActiveStepBudgetSeconds": 0.0,
        }));
    }

    #[test]
    fn fnKeepFinalizationDistinctFromTerminalSuccessOrFailure() {
        assert_eq!(fjsonBuildFinalizingState(), json!({"sPhase": "finalizing"}));
        for iExitCode in [-9, 0, 17] {
            assert_eq!(fjsonBuildCompletedState(iExitCode, "2026-01-02T00:02:00+00:00"), json!({
                "bRunning": false, "bInteractivePause": false, "sPhase": "terminal",
                "iActiveStep": -1, "iExitCode": iExitCode, "sEndTime": "2026-01-02T00:02:00+00:00",
                "sActiveStepStartedIso": "", "fActiveStepBudgetSeconds": 0.0,
            }));
        }
    }

    #[test]
    fn fnKeepFiveHundredRecentLinesIncludingBlankAndUnicodeOutput() {
        let mut listOutput = Vec::new();
        for iLine in 0..500 { fnAppendOutput(&mut listOutput, iLine.to_string()); }
        assert_eq!(listOutput.len(), 500);
        assert_eq!(listOutput[0], "0");
        fnAppendOutput(&mut listOutput, String::new());
        fnAppendOutput(&mut listOutput, "result λ".into());
        assert_eq!(listOutput.len(), 500);
        assert_eq!(listOutput[0], "2");
        assert_eq!(listOutput[497], "499");
        assert_eq!(listOutput[498], "");
        assert_eq!(listOutput[499], "result λ");
    }

    #[test]
    fn fnMeasureHeartbeatAgeAtTheStrictBoundaryWithoutTreatingAbsenceAsStale() {
        let sHeartbeat = "1970-01-01T01:00:00.125000+01:00";
        for (dNow, bExpected) in [(0.0, false), (60.125, false), (60.125001, true)] {
            assert_eq!(foptionalbIsHeartbeatStale(sHeartbeat, dNow), Some(bExpected));
        }
        assert_eq!(foptionalbIsHeartbeatStale("", 1_000_000.0), Some(false));
        assert_eq!(foptionalbIsHeartbeatStale("unparsed", 1_000_000.0), None);
        assert_eq!(foptionalbIsHeartbeatStale(sHeartbeat, f64::INFINITY), None);
    }

    #[test]
    fn fnReadRunnerSecondsWithoutRoundingMicrosecondsBeforeDivision() {
        for (sStamp, dExpected) in [
            ("1969-12-31T23:59:59.875000+00:00", -0.125),
            ("1650-01-01T00:00:00.000001+00:00", -10098172799.999998),
            ("2290-01-01T00:00:00.000001+00:00", 10098259200.000002),
        ] {
            assert_eq!(foptionaldReadRunnerEpoch(sStamp), Some(dExpected));
        }
    }

    #[test]
    fn fnDeclareADeadRunnerWithItsStepAndCause() {
        let sEnd = "1970-01-01T00:02:00+00:00";
        let jsonState = json!({"bRunning":true, "sLastHeartbeat":"1970-01-01T00:00:10+00:00", "iActiveStep":4, "sWorkflowName":"kept",
            "sPhase":"running", "sFailureCauseHost":"older"});
        let mut jsonExpected = json!({"bRunning":false, "bInteractivePause":false, "sPhase":"terminal", "iActiveStep":-1, "iExitCode":-9999,
            "sEndTime":sEnd, "sActiveStepStartedIso":"", "fActiveStepBudgetSeconds":0.0, "iActiveStepAtDeath":4, "sWorkflowName":"kept",
            "sLastHeartbeat":"1970-01-01T00:00:10+00:00", "sFailureReason":"heartbeat_stale (last beat 110s ago, window 60s)",
            "sFailureCauseHost":"lost", "sLastHostIncidentIso":"then"});
        assert_eq!(foptionaljsonDeclareRunnerDead(&jsonState, Some(("lost", "then")), 120.0, sEnd), Ok(Some(jsonExpected.clone())));
        jsonExpected["sFailureCauseHost"] = json!("older");
        jsonExpected["sLastHostIncidentIso"] = json!("");
        assert_eq!(foptionaljsonDeclareRunnerDead(&jsonState, None, 120.0, sEnd), Ok(Some(jsonExpected)));
        assert_eq!(foptionaljsonDeclareRunnerDead(&jsonState, None, 70.0, sEnd), Ok(None));
    }

    #[test]
    fn fnNeverGuessWhetherAnUnreadableRunIsAlive() {
        for jsonState in [json!({}), json!({"bRunning":false, "sLastHeartbeat":3}), json!({"bRunning":true}),
            json!({"bRunning":true, "sLastHeartbeat":""})] {
            assert_eq!(foptionaljsonDeclareRunnerDead(&jsonState, None, 1e9, ""), Ok(None));
        }
        for (jsonState, dNowEpoch, sReason) in [
            (json!([]), 1e9, "Expected a run state"), (Value::Null, 1e9, "Expected a run state"),
            (json!({"bRunning":null}), 1e9, "Expected a true or false running flag"),
            (json!({"bRunning":true, "sLastHeartbeat":null}), 1e9, "Expected a text heartbeat"),
            (json!({"bRunning":true, "sLastHeartbeat":"soon"}), 1e9, "The heartbeat time cannot be read"),
            (json!({"bRunning":true, "sLastHeartbeat":"1970-01-01T00:00:10+00:00"}), f64::NAN, "The heartbeat time cannot be read"),
        ] {
            assert_eq!(foptionaljsonDeclareRunnerDead(&jsonState, None, dNowEpoch, ""), Err(sReason));
        }
    }

    #[test]
    fn fnRecomputeBudgetAtEveryPollWithoutChangingRunStatus() {
        let sStart = "1970-01-01T00:16:40+00:00";
        for (dNow, dElapsed, bOver) in [(999.0, 0.0, false), (1000.5, 0.5, false), (2500.0, 1500.0, true)] {
            assert_eq!(foptionaljsonBuildActiveStepBudgetStatus(true, 0.5, sStart, dNow), Some(json!({
                "fActiveStepBudgetSeconds": 0.5,
                "fActiveStepElapsedSeconds": dElapsed,
                "bActiveStepOverBudget": bOver,
            })));
        }
    }

    #[test]
    fn fnDoNotAgeAnInactiveStepOrAnUnsetTimer() {
        for (bRunning, dBudget, sStamp, dExpected) in [
            (false, 2.5, "1970-01-01T00:00:00+00:00", 2.5),
            (true, 1.0, "", 1.0),
            (true, -3.0, "1970-01-01T00:00:00+00:00", 0.0),
            (true, 0.0, "1970-01-01T00:00:00+00:00", 0.0),
        ] {
            assert_eq!(foptionaljsonBuildActiveStepBudgetStatus(bRunning, dBudget, sStamp, 1000.0), Some(json!({
                "fActiveStepBudgetSeconds": dExpected,
                "fActiveStepElapsedSeconds": 0.0,
                "bActiveStepOverBudget": false,
            })));
        }
        let sStamp = "1970-01-01T00:00:00+00:00";
        assert!(foptionaljsonBuildActiveStepBudgetStatus(true, 1.0, "unparsed", 0.0).is_none());
        assert!(foptionaljsonBuildActiveStepBudgetStatus(true, f64::INFINITY, sStamp, 0.0).is_none());
        assert!(foptionaljsonBuildActiveStepBudgetStatus(true, 1.0, sStamp, f64::NAN).is_none());
    }

    #[test]
    fn fnProjectVerdictsAndBudgetOnlyOntoTheOpenWorkflow() {
        use PipelineObservation::{Absent, Observed};
        let jsonResults = json!({"1": {"sStatus": "passed"}, "2": {"sStatus": "failed", "iExitCode": 17}});
        let mut jsonRun = json!({
            "bRunning": true, "iActiveStep": 3, "sWorkflowPath": "/first/run.json",
            "dictStepResults": jsonResults, "sActiveStepStartedIso": "1970-01-01T00:00:00+00:00",
            "fActiveStepBudgetSeconds": 1.5, "listRecentOutput": ["private line"],
        });
        let jsonIdle = json!({
            "bRunning": false, "iActiveStep": -1, "dictStepResults": {},
            "fActiveStepBudgetSeconds": 0.0, "fActiveStepElapsedSeconds": 0.0, "bActiveStepOverBudget": false,
        });
        assert_eq!(foptionaljsonBuildRunStateForPoll(Absent, "", 3.0), Some(jsonIdle.clone()));
        assert_eq!(foptionaljsonBuildRunStateForPoll(Observed(&jsonRun), "/second/run.json", 3.0), Some(jsonIdle));
        for sOpen in ["", "/first/run.json"] {
            assert_eq!(foptionaljsonBuildRunStateForPoll(Observed(&jsonRun), sOpen, 3.0), Some(json!({
                "bRunning": true, "iActiveStep": 3, "dictStepResults": jsonResults,
                "fActiveStepBudgetSeconds": 1.5, "fActiveStepElapsedSeconds": 3.0, "bActiveStepOverBudget": true,
            })));
        }
        jsonRun["bRunning"] = Value::Bool(false);
        jsonRun["sWorkflowPath"] = Value::String(String::new());
        let jsonDone = foptionaljsonBuildRunStateForPoll(Observed(&jsonRun), "/second/run.json", 4.0).unwrap();
        assert_eq!(jsonDone["dictStepResults"], jsonResults);
        assert_eq!(jsonDone["iActiveStep"], 3);
        assert_eq!(jsonDone["bRunning"], false);
        assert_eq!(jsonDone["bActiveStepOverBudget"], false);
    }

    #[test]
    fn fnDistinguishMissingOptionalRunFieldsFromAnUnavailableObservation() {
        use PipelineObservation::Observed;
        let jsonRun = json!({"bRunning": true});
        let jsonPoll = foptionaljsonBuildRunStateForPoll(Observed(&jsonRun), "/local", 0.0).unwrap();
        assert_eq!(jsonPoll["iActiveStep"], -1);
        assert_eq!(jsonPoll["dictStepResults"], json!({}));
        assert_eq!(jsonPoll["bRunning"], true);
        for jsonBad in [
            Value::Null, json!({}), json!({"bRunning": "yes"}), json!({"bRunning": true, "iActiveStep": "3"}),
            json!({"bRunning": true, "sWorkflowPath": false}), json!({"bRunning": true, "dictStepResults": []}),
            json!({"bRunning": true, "sActiveStepStartedIso": 1}),
            json!({"bRunning": true, "fActiveStepBudgetSeconds": []}),
        ] {
            assert!(foptionaljsonBuildRunStateForPoll(Observed(&jsonBad), "/local", 0.0).is_none());
        }
    }

    fn fdictReadWorkflow(sWorkflow: &str) -> DecodedJournalObject {
        let recordPolicy = crate::journalJsonNumber::JournalIntegerDigitPolicy::frecordCreate(0).unwrap();
        let mut jsonWorkflow = crate::journalJsonValue::fjsonDecodeJournalJsonValue(sWorkflow.as_bytes(), recordPolicy)
            .unwrap();
        let DecodedJournalValue::Object(dictWorkflow) = &mut jsonWorkflow else { panic!("expected a workflow"); };
        std::mem::replace(dictWorkflow, DecodedJournalObject::fdictCreateEmpty())
    }

    #[test]
    fn fnResolvePositiveStepBudgetBeforeWorkflowDefaultWithNoBuiltInLimit() {
        let dictWorkflow = fdictReadWorkflow(r#"{"fDefaultWallClockBudgetSeconds":" ９_０.5 ", "listSteps":[
            {"fWallClockBudgetSeconds":0.25}, {"fWallClockBudgetSeconds":" +٢.5e1 "},
            {"fWallClockBudgetSeconds":true}, {"fWallClockBudgetSeconds":null}, {"fWallClockBudgetSeconds":"NaN"},
            {"fWallClockBudgetSeconds":"1__0"}, {"fWallClockBudgetSeconds":[]}, {"fWallClockBudgetSeconds":false},
            {"fWallClockBudgetSeconds":-5}, {"fWallClockBudgetSeconds":"-inf"}, {"fWallClockBudgetSeconds":0},
            {"fWallClockBudgetSeconds":"\ud800"}, {"fWallClockBudgetSeconds":9007199254740993}
        ]}"#);
        let daExpected = [0.25, 25.0, 1.0, 90.5, 90.5, 90.5, 90.5, 90.5, 90.5, 90.5, 90.5, 90.5, 9007199254740992.0];
        for (iIndex, dExpected) in daExpected.into_iter().enumerate() {
            assert_eq!(fjsonBuildAutomaticStepEvent(&dictWorkflow, iIndex).unwrap(), json!({
                "sType": "stepStarted", "iStepNumber": iIndex + 1, "fWallClockBudgetSeconds": dExpected,
            }));
        }
        for sSource in [r#"{"listSteps":[{}]}"#, r#"{"fDefaultWallClockBudgetSeconds":"bad","listSteps":[{}]}"#] {
            let jsonEvent = fjsonBuildAutomaticStepEvent(&fdictReadWorkflow(sSource), 0).unwrap();
            assert_eq!(jsonEvent["fWallClockBudgetSeconds"].to_string(), "0.0");
        }
        for sInvalid in ["{}", r#"{"listSteps":[]}"#, r#"{"listSteps":[null]}"#,
            r#"{"listSteps":[{"fWallClockBudgetSeconds":"1e999"}]}"#] {
            assert!(fjsonBuildAutomaticStepEvent(&fdictReadWorkflow(sInvalid), 0).is_err());
        }
    }

    #[test]
    fn fnRejectAnUnrepresentableIntegerInsteadOfFallingBackToTheDefault() {
        for sSign in ["", "-"] {
            let sWorkflow = r#"{"listSteps":[{"fWallClockBudgetSeconds":TOKEN}],"fDefaultWallClockBudgetSeconds":4}"#
                .replace("TOKEN", &format!("{sSign}{}", "9".repeat(350)));
            let dictWorkflow = fdictReadWorkflow(&sWorkflow);
            assert_eq!(fjsonBuildAutomaticStepEvent(&dictWorkflow, 0), Err("Step budget integer is too large"));
        }
    }

    #[test]
    fn fnKeepTheResolvedBudgetFromEventThroughWriterAndPoll() {
        let mut dictWorkflow = fdictReadWorkflow(r#"{"fDefaultWallClockBudgetSeconds":1.5,
            "listSteps":[{"fWallClockBudgetSeconds":99},{"bInteractive":true}, {"bRunEnabled":false},{}]}"#);
        let Some(DecodedJournalValue::Array(listSteps)) = dictWorkflow.foptionaljsonFind("listSteps") else {
            panic!("expected steps");
        };
        let setIndices = std::collections::BTreeSet::from([2, 3]);
        let listPlan = crate::pipelineSteps::flistSelectRunSteps(listSteps, 1, Some(&setIndices)).unwrap();
        assert_eq!(listPlan, vec![(2, "A02".into(), false), (3, "A03".into(), false)]);
        let jsonEvent = fjsonBuildAutomaticStepEvent(&dictWorkflow, listPlan[0].0).unwrap();
        dictWorkflow.fnInsertDecoded(vaibify_domain::operationJournal::PythonString::fsCreateFromUnicode(
            "fDefaultWallClockBudgetSeconds"), DecodedJournalValue::Float(30.0));
        let sStart = "1970-01-01T00:16:40+00:00";
        let mut jsonState = fjsonBuildStepUpdateFromEvent(&jsonEvent, sStart).unwrap();
        jsonState["bRunning"] = Value::Bool(true);
        let recordRun = PipelineObservation::Observed(&jsonState);
        let jsonPoll = foptionaljsonBuildRunStateForPoll(recordRun, "", 1002.0).unwrap();
        assert_eq!(jsonPoll["iActiveStep"], 3);
        assert_eq!(jsonPoll["fActiveStepElapsedSeconds"], 2.0);
        assert_eq!(jsonPoll["fActiveStepBudgetSeconds"], 1.5);
        assert_eq!(jsonPoll["bActiveStepOverBudget"], true);
        assert_eq!(jsonPoll["bRunning"], true);
        let jsonNext = fjsonBuildAutomaticStepEvent(&dictWorkflow, listPlan[1].0).unwrap();
        assert_eq!(jsonNext["fWallClockBudgetSeconds"], 30.0);
    }

    #[test]
    fn fnDefaultAnOmittedEventBudgetWithoutSilentlyAcceptingMalformedFields() {
        let jsonLegacy = json!({"sType": "stepStarted", "iStepNumber": 1});
        let jsonUpdate = fjsonBuildStepUpdateFromEvent(&jsonLegacy, "stamp").unwrap();
        assert_eq!(jsonUpdate, json!({
            "iActiveStep": 1, "sActiveStepStartedIso": "stamp", "fActiveStepBudgetSeconds": 0.0,
        }));
        for jsonInvalid in [
            json!({"sType": "output", "iStepNumber": 1}), json!({"sType": "stepStarted"}),
            json!({"sType": "stepStarted", "iStepNumber": -1}),
            json!({"sType": "stepStarted", "iStepNumber": 5, "fWallClockBudgetSeconds": "bad"}),
        ] {
            assert!(fjsonBuildStepUpdateFromEvent(&jsonInvalid, "stamp").is_err());
        }
    }

    #[tokio::test]
    async fn fnSkipTheHeartbeatWhenTheRunAlreadyFinished() {
        let iResult = fgenericRunWithStateHeartbeat(async { 17 },
            |_| panic!("heartbeat after completion"), |_| panic!("unexpected clock failure")).await;
        assert_eq!(iResult, 17);
    }

    #[tokio::test]
    async fn fnKeepTheStateClockAliveAcrossWriterBackpressureAndStopBeforeDrain() {
        use std::time::Duration;
        use tokio::sync::{Notify, mpsc};
        let (recordSend, mut recordReceive) = mpsc::channel::<Value>(1);
        let recordReported = Notify::new();
        let mut listFailures = Vec::new();
        let recordStart = tokio::time::Instant::now();
        let mut listTimes = Vec::new();
        let futureOwner = async {
            recordReported.notified().await;
            let jsonFirst = recordReceive.recv().await.unwrap();
            let jsonNext = recordReceive.recv().await.unwrap();
            (jsonFirst, jsonNext, 17)
        };
        let futureRun = fgenericRunWithStateHeartbeat(futureOwner, |jsonUpdate| {
            listTimes.push(recordStart.elapsed());
            recordSend.try_send(jsonUpdate).map_err(std::io::Error::other)
        }, |errorUpdate| {
            listFailures.push(errorUpdate.to_string());
            recordReported.notify_one();
        });
        let (jsonFirst, jsonNext, iResult) = tokio::time::timeout(Duration::from_secs(45), futureRun).await.unwrap();
        assert_eq!(iResult, 17);
        assert_eq!(listFailures.len(), 1);
        assert_eq!(listTimes.len(), 3);
        assert!(listTimes[0] >= Duration::from_secs(5));
        assert!(listTimes[2] >= Duration::from_secs(15));
        assert!(recordReceive.is_empty());
        for jsonBeat in [&jsonFirst, &jsonNext] {
            assert_eq!(jsonBeat.as_object().unwrap().len(), 1);
            let sStamp = jsonBeat["sLastHeartbeat"].as_str().unwrap();
            assert!(sStamp.ends_with("+00:00") && foptionaldReadRunnerEpoch(sStamp).is_some());
        }
        assert_ne!(jsonFirst, jsonNext);
    }

    #[test]
    fn fnKeepUnknownRunStatsDistinctFromMeasuredZerosAndFalse() {
        let jsonAbsent = fjsonBuildStepStats(7, 0.0, 0.25, -1, None, None, None).unwrap();
        assert_eq!(jsonAbsent, json!({"sType":"stepStats", "iStepNumber":7, "dictRunStats":{
            "fWallClock":0.2, "sFinishedUtc":"1969-12-31T23:59:59Z",
        }}));
        let jsonZero = fjsonBuildStepStats(8, 2.0, 2.75, 951_782_400_999_999_999,
            Some(0.0), Some(0), Some(false)).unwrap();
        assert_eq!(jsonZero["dictRunStats"], json!({
            "fWallClock":0.8, "sFinishedUtc":"2000-02-29T00:00:00Z", "fCpuTime":0.0,
            "iExitCode":0, "bDeterminismEnvApplied":false,
        }));
    }

    #[test]
    fn fnRoundTheActualBinaryDurationsAndKeepTheFailedOutcome() {
        let jsonEvent = fjsonBuildStepStats(3, 0.0, 0.15, 0, Some(0.05), Some(17), Some(true)).unwrap();
        assert_eq!(jsonEvent["dictRunStats"], json!({
            "fWallClock":0.1, "sFinishedUtc":"1970-01-01T00:00:00Z", "fCpuTime":0.1,
            "iExitCode":17, "bDeterminismEnvApplied":true,
        }));
        assert!(fdRoundRunSeconds(-0.02).unwrap().is_sign_negative());
        assert!(fjsonBuildStepStats(1, 0.0, f64::NAN, 0, None, None, None).is_err());
        assert!(fjsonBuildStepStats(1, 0.0, 1.0, 0, Some(f64::INFINITY), None, None).is_err());
        assert!(fjsonBuildStepStats(1, 0.0, 1.0, i128::MAX, None, None, None).is_err());
    }
}
