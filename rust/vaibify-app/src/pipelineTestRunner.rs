//! Run every enabled step's tests without running its commands.
#![forbid(unsafe_code)]

use std::io;
use serde_json::{Value, json};
use crate::journalJsonNumber::JournalIntegerDigitPolicy;
use crate::pipelineRunEvents::{fjsonCopyStepFields, fjsonCreateStepOutput, flistBuildStepBanner, fsDisplayStepName};
use crate::pipelineSteps::flistSelectRunSteps;
use vaibify_domain::operationJournal::{DecodedJournalObject, DecodedJournalValue, PythonString};
use vaibify_runtime::workflowPlanning::flistCreateTestCommandGroups;

fn fjsonDecodeEvent(jsonEvent: Value) -> io::Result<DecodedJournalValue> {
    let recordPolicy = JournalIntegerDigitPolicy::frecordCreate(0).expect("generated numbers");
    crate::journalJsonValue::fjsonDecodeJournalJsonValue(jsonEvent.to_string().as_bytes(), recordPolicy).map_err(io::Error::other)
}

/// Drive an admitted test run in workflow order. The refresh handler returns
/// the test files it could not restore. Any one refuses the run, because its
/// result could not be recorded and an earlier verdict would remain on display.
/// The prepare handler returns the date source to announce. The test handler
/// takes the zero-based index and the step's test fields, and owns execution.
pub(crate) async fn fiRunAllStepTests<F, G, H, J>(
    dictWorkflow: &DecodedJournalObject, genericRefresh: F, genericPrepare: G, mut genericTest: H, mut genericDeliver: J,
) -> io::Result<i64>
where
    F: AsyncFnOnce() -> io::Result<Vec<String>>,
    G: AsyncFnOnce() -> io::Result<String>,
    H: AsyncFnMut(usize, &Value) -> io::Result<i64>,
    J: AsyncFnMut(DecodedJournalValue) -> io::Result<()>,
{
    genericDeliver(fjsonDecodeEvent(json!({"sType":"started", "sCommand":"runAllTests"}))?).await?;
    let saFailures = genericRefresh().await?;
    if !saFailures.is_empty() {
        let sRefusal = format!("{} The tests were not run: their result could not have been recorded, and the dashboard \
            would have kept showing the previous run's. Make those files writable, then run the tests again.", saFailures.join(" "));
        genericDeliver(fjsonDecodeEvent(json!({"sType":"preflightFailed", "listErrors":[sRefusal]}))?).await?;
        genericDeliver(fjsonDecodeEvent(json!({"sType":"failed", "iExitCode":1}))?).await?;
        return Ok(1);
    }
    let sEpochSource = genericPrepare().await?;
    if !sEpochSource.is_empty() {
        genericDeliver(fjsonCreateStepOutput(PythonString::fsCreateFromUnicode(&sEpochSource))).await?;
    }
    let listSteps = match dictWorkflow.foptionaljsonFind("listSteps") {
        None => &[][..],
        Some(DecodedJournalValue::Array(listSteps)) => listSteps,
        Some(_) => return Err(io::Error::new(io::ErrorKind::InvalidInput, "Expected a list of workflow steps")),
    };
    let mut iFinalExitCode = 0;
    for (iIndex, sLabel, _) in flistSelectRunSteps(listSteps, 1, None).map_err(io::Error::other)? {
        let DecodedJournalValue::Object(dictStep) = &listSteps[iIndex] else { unreachable!("selected steps are objects") };
        let jsonTests = fjsonCopyStepFields(dictStep, &["dictTests", "saTestCommands"])?;
        if flistCreateTestCommandGroups(&jsonTests).map_err(io::Error::other)?.is_empty() { continue; }
        let iStepNumber = iIndex + 1;
        let sName = match dictStep.foptionaljsonFind("sName") {
            None => PythonString::fsCreateFromUnicode(&format!("Step {iStepNumber}")),
            Some(jsonName) => fsDisplayStepName(jsonName)?,
        };
        for sLine in flistBuildStepBanner(&sLabel, &sName, None) { genericDeliver(fjsonCreateStepOutput(sLine)).await?; }
        genericDeliver(fjsonDecodeEvent(json!({"sType":"stepStarted", "iStepNumber":iStepNumber}))?).await?;
        let iExitCode = genericTest(iIndex, &jsonTests).await?;
        let sType = if iExitCode == 0 { "stepPass" } else { "stepFail" };
        genericDeliver(fjsonDecodeEvent(json!({
            "sType":sType, "iStepNumber":iStepNumber, "iExitCode":iExitCode, "bFromTestRun":true,
        }))?).await?;
        if iExitCode != 0 { iFinalExitCode = 1; }
    }
    let sType = if iFinalExitCode == 0 { "completed" } else { "failed" };
    genericDeliver(fjsonDecodeEvent(json!({"sType":sType, "iExitCode":iFinalExitCode}))?).await?;
    Ok(iFinalExitCode)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::RefCell;

    fn fjsonEncodeEvent(jsonEvent: &DecodedJournalValue) -> Value {
        let recordPolicy = JournalIntegerDigitPolicy::frecordCreate(0).unwrap();
        serde_json::from_slice(&crate::journalJsonEncoding::fbaEncodeJournalJsonValue(jsonEvent, recordPolicy).unwrap()).unwrap()
    }

    /// Return the run's result and every call. The call numbered iFailure fails.
    async fn ftRunFixture(jsonWorkflow: &Value, jsonFailures: Value, sEpochSource: &str, iaExits: &[i64], iFailure: usize) -> (Value, Vec<Value>) {
        let jsonDecoded = fjsonDecodeEvent(jsonWorkflow.clone()).unwrap();
        let DecodedJournalValue::Object(dictWorkflow) = &jsonDecoded else { panic!("expected a workflow") };
        let listCalls = RefCell::new(Vec::new());
        let fnRecordCall = |jsonCall: Value| {
            listCalls.borrow_mut().push(jsonCall);
            if listCalls.borrow().len() == iFailure + 1 { Err(io::Error::other("stopped")) } else { Ok(()) }
        };
        let saFailures: Vec<String> = serde_json::from_value(jsonFailures).unwrap();
        let resultRun = fiRunAllStepTests(dictWorkflow,
            async || { fnRecordCall(json!("refresh"))?; Ok(saFailures) },
            async || { fnRecordCall(json!("prepare"))?; Ok(sEpochSource.to_owned()) },
            async |iIndex, jsonTests: &Value| { fnRecordCall(json!(["test", iIndex, jsonTests]))?; Ok(iaExits[iIndex]) },
            async |jsonEvent| fnRecordCall(fjsonEncodeEvent(&jsonEvent))).await;
        let jsonResult = resultRun.map_or_else(|errorRun| json!(errorRun.to_string()), |iExitCode| json!(iExitCode));
        (jsonResult, listCalls.into_inner())
    }

    fn fjsonOutput(sLine: &str) -> Value { json!({"sType":"output", "sLine":sLine}) }

    #[tokio::test]
    async fn fnTestEachEnabledStepAndKeepAnEarlierFailure() {
        let jsonWorkflow = json!({"listSteps":[
            {"sName":"A", "saTestCommands":["x"]}, {"sName":"Off", "bRunEnabled":false, "saTestCommands":["x"]},
            {"sName":"None", "dictTests":{"dictIntegrity":{"saCommands":[]}}},
            {"bInteractive":true, "dictTests":{"dictIntegrity":{"saCommands":["y"]}}}]});
        let jsonLast = json!({"dictTests":{"dictIntegrity":{"saCommands":["y"]}}});
        let listExpected = vec![json!({"sType":"started", "sCommand":"runAllTests"}), json!("refresh"), json!("prepare"),
            fjsonOutput("dated by HEAD"),
            fjsonOutput(""), fjsonOutput("============"), fjsonOutput("Step A01 - A"), fjsonOutput("============"), fjsonOutput(""),
            json!({"sType":"stepStarted", "iStepNumber":1}), json!(["test", 0, {"saTestCommands":["x"]}]),
            json!({"sType":"stepFail", "iStepNumber":1, "iExitCode":5, "bFromTestRun":true}),
            fjsonOutput(""), fjsonOutput("================="), fjsonOutput("Step I01 - Step 4"), fjsonOutput("================="),
            fjsonOutput(""), json!({"sType":"stepStarted", "iStepNumber":4}), json!(["test", 3, jsonLast]),
            json!({"sType":"stepPass", "iStepNumber":4, "iExitCode":0, "bFromTestRun":true}),
            json!({"sType":"failed", "iExitCode":1})];
        assert_eq!(ftRunFixture(&jsonWorkflow, json!([]), "dated by HEAD", &[5, 9, 9, 0], 99).await, (json!(1), listExpected.clone()));
        for iFailure in 0..listExpected.len() {
            assert_eq!(ftRunFixture(&jsonWorkflow, json!([]), "dated by HEAD", &[5, 9, 9, 0], iFailure).await,
                (json!("stopped"), listExpected[..=iFailure].to_vec()));
        }
        let (jsonResult, listCalls) = ftRunFixture(&jsonWorkflow, json!([]), "", &[0, 9, 9, 0], 99).await;
        assert_eq!((jsonResult, listCalls.last().unwrap()), (json!(0), &json!({"sType":"completed", "iExitCode":0})));
        assert_eq!(ftRunFixture(&json!({"listSteps":[]}), json!([]), "", &[], 99).await, (json!(0),
            vec![listExpected[0].clone(), json!("refresh"), json!("prepare"), json!({"sType":"completed", "iExitCode":0})]));
    }

    #[tokio::test]
    async fn fnRefuseTheRunWhenItsResultCouldNotBeRecorded() {
        let jsonWorkflow = json!({"listSteps":[{"sName":"A", "saTestCommands":["x"]}]});
        let sRefusal = "one failed. two failed. The tests were not run: their result could not have been recorded, and the dashboard \
            would have kept showing the previous run's. Make those files writable, then run the tests again.";
        assert_eq!(ftRunFixture(&jsonWorkflow, json!(["one failed.", "two failed."]), "x", &[0], 99).await,
            (json!(1), vec![json!({"sType":"started", "sCommand":"runAllTests"}), json!("refresh"),
                json!({"sType":"preflightFailed", "listErrors":[sRefusal]}), json!({"sType":"failed", "iExitCode":1})]));
    }

    #[tokio::test]
    async fn fnRefuseMalformedTestsInsteadOfReportingCompletion() {
        for (jsonWorkflow, sReason) in [
            (json!({"listSteps":3}), "Expected a list of workflow steps"), (json!({"listSteps":[3]}), "Expected a workflow step"),
            (json!({"listSteps":[{"dictTests":3}]}), "dictTests must be an object"),
            (json!({"listSteps":[{"saTestCommands":[3]}]}), "saTestCommands must be an array of strings"),
        ] {
            let (jsonResult, listCalls) = ftRunFixture(&jsonWorkflow, json!([]), "", &[0], 99).await;
            assert_eq!((jsonResult, listCalls.last().unwrap()), (json!(sReason), &json!("prepare")));
        }
        assert_eq!(ftRunFixture(&json!({}), json!([]), "", &[], 99).await.0, json!(0));
    }
}
