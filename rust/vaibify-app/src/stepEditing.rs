//! Changes to the list of steps. References by number are written as references by name before any
//! step moves, as every save does, so no reference to a step has to be renumbered. A reference to a deleted step
//! then names a step that is gone, and the checks report it. Python renumbers instead, and there a
//! numbered reference to a deleted step comes to mean the step after it.
#![forbid(unsafe_code)]

use serde_json::{json, Value};

use crate::pythonValues::fsReadLooseText;
use crate::stateDocument::fsFingerprintDefinition;
use crate::workflowMigrations::{fnChangeReferences, fnNameSteps, fnReferToStepsByName};

pub(crate) const LIST_TEST_KINDS: [(&str, &str); 3] = [("dictIntegrity", "sIntegrity"), ("dictQualitative", "sQualitative"), ("dictQuantitative", "sQuantitative")];

/// Make a new step from what was asked for. A field that is missing or empty gets its default.
pub(crate) fn fjsonMakeStep(jsonRequest: &Value) -> Value {
    let mut jsonStep = json!({"sName": jsonRequest["sName"], "sDirectory": jsonRequest["sDirectory"], "bRunEnabled": true, "listRemoteData": [], "saDependencies": [], "dictRunStats": {},
        "dictTests": {"dictQualitative": {"saCommands": [], "sFilePath": ""}, "dictQuantitative": {"saCommands": [], "sFilePath": "", "sStandardsPath": ""}, "dictIntegrity": {"saCommands": [], "sFilePath": ""}, "listUserTests": []},
        "dictVerification": {"sUnitTest": "untested", "sUser": "untested", "sQualitative": "untested", "sQuantitative": "untested", "sIntegrity": "untested"}});
    for sField in ["bPlotOnly", "bInteractive", "bNoInputData"] { jsonStep[sField] = json!(jsonRequest[sField] == true); }
    for sField in ["saDataCommands", "saOutputDataFiles", "saTestCommands", "saPlotCommands", "saPlotFiles", "saInputDataFiles"] {
        jsonStep[sField] = if jsonRequest[sField].is_array() { jsonRequest[sField].clone() } else { json!([]) };
    }
    jsonStep
}

/// Get the steps, ready to be moved. Only numbers that belong to no step are left as numbers.
fn flistOpenSteps(jsonWorkflow: &mut Value) -> Result<&mut Vec<Value>, String> {
    fnNameSteps(jsonWorkflow)?;
    fnReferToStepsByName(jsonWorkflow)?;
    jsonWorkflow.get_mut("listSteps").and_then(Value::as_array_mut).ok_or_else(|| "'listSteps' is not a list".to_owned())
}

/// Insert a step. A number that pointed beyond the last step goes up by one, so that it does not
/// come to mean a step that it never meant. Numbers in the new step count the steps of afterwards.
pub(crate) fn fnInsertStep(jsonWorkflow: &mut Value, iPosition: usize, jsonStep: Value) -> Result<(), String> {
    let iCount = flistOpenSteps(jsonWorkflow)?.len();
    if iPosition > iCount { return Err(format!("Step position {iPosition} out of range")); }
    fnChangeReferences(jsonWorkflow, |iNumber| (iNumber > iCount).then(|| format!("{{Step{:02}", iNumber.saturating_add(1))))?;
    flistOpenSteps(jsonWorkflow)?.insert(iPosition, jsonStep);
    Ok(())
}

pub(crate) fn fnDeleteStep(jsonWorkflow: &mut Value, iStep: usize) -> Result<(), String> {
    let listSteps = flistOpenSteps(jsonWorkflow)?;
    if iStep >= listSteps.len() { return Err(format!("Step index {iStep} out of range")); }
    let _ = listSteps.remove(iStep);
    Ok(())
}

pub(crate) fn fnMoveStep(jsonWorkflow: &mut Value, iFrom: usize, iTo: usize) -> Result<(), String> {
    let listSteps = flistOpenSteps(jsonWorkflow)?;
    for (sEnd, iStep) in [("From", iFrom), ("To", iTo)] { if iStep >= listSteps.len() { return Err(format!("{sEnd} index {iStep} out of range")); } }
    let jsonStep = listSteps.remove(iFrom);
    listSteps.insert(iTo, jsonStep);
    Ok(())
}

/// Replace fields of a step. When a person confirms a step, the definition that they looked at is
/// noted, so that the confirmation does not speak for commands which come later.
pub(crate) fn fnUpdateStep(jsonWorkflow: &mut Value, iStep: usize, jsonUpdates: &Value) -> Result<(), String> {
    let jsonStep = jsonWorkflow["listSteps"].get_mut(iStep).filter(|jsonStep| jsonStep.is_object()).ok_or_else(|| format!("Step index {iStep} out of range"))?;
    for (sField, jsonValue) in jsonUpdates.as_object().ok_or("the changes of a step are not an object")? { jsonStep[sField] = jsonValue.clone(); }
    if jsonUpdates.get("dictVerification").is_some() { fnNoteProducer(jsonWorkflow, iStep, "dictVerification")?; }
    Ok(())
}

/// Note under which definition a result was made. Only whoever made the result may call this:
/// noting it at every save would vouch for old results that nobody looked at again.
pub(crate) fn fnNoteProducer(jsonWorkflow: &mut Value, iStep: usize, sField: &str) -> Result<(), String> {
    let sDefinition = fsFingerprintDefinition(jsonWorkflow)?;
    let jsonStep = jsonWorkflow["listSteps"].get_mut(iStep).ok_or_else(|| format!("Step index {iStep} out of range"))?;
    if jsonStep.get("dictDefinitionProducers").is_none() { jsonStep["dictDefinitionProducers"] = json!({}); }
    let _ = jsonStep["dictDefinitionProducers"].as_object_mut().ok_or("'dictDefinitionProducers' is not an object")?.insert(sField.into(), json!(sDefinition));
    Ok(())
}

/// Call a kind of test `unnecessary` where a step has none of it. Only `untested` is replaced, and
/// not where the tests could not be derived or cannot be read. Says whether anything changed.
pub(crate) fn fbMarkMissingTests(jsonWorkflow: &mut Value) -> bool {
    let mut bChanged = false;
    for jsonStep in jsonWorkflow.get_mut("listSteps").and_then(Value::as_array_mut).into_iter().flatten().filter(|jsonStep| jsonStep.is_object()) {
        if jsonStep.get("dictVerification").is_none() { jsonStep["dictVerification"] = json!({}); }
        let jsonTests = &jsonStep["dictTests"];
        let fbHolds = |sKind: &str, sField: &str| match jsonTests.as_object() {
            Some(dictTests) => dictTests.get(sKind).is_some_and(|jsonKind| !jsonKind.is_object() || !fsReadLooseText(&jsonKind[sField]).is_empty()),
            None => !fsReadLooseText(jsonTests).is_empty(),
        };
        let mut saMissing: Vec<&str> = LIST_TEST_KINDS.iter().filter(|(sKind, _)| !fbHolds(sKind, "saCommands") && !fbHolds(sKind, "sError")).map(|(_, sState)| *sState).collect();
        if !LIST_TEST_KINDS.iter().any(|(sKind, _)| fbHolds(sKind, "saCommands")) { saMissing.push("sUnitTest"); }
        for sState in saMissing {
            if jsonStep["dictVerification"][sState] == "untested" { jsonStep["dictVerification"][sState] = json!("unnecessary"); bChanged = true; }
        }
    }
    bChanged
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fjsonMakeProject() -> Value {
        json!({"listSteps": [{"sStepId": "a"}, {"sStepId": "b", "saDataCommands": ["{Step01.x}"]}, {"sStepId": "c", "saPlotCommands": ["{Step02.y} {step:a.z}"]}]})
    }

    fn flistNames(jsonWorkflow: &Value) -> Vec<&str> { jsonWorkflow["listSteps"].as_array().unwrap().iter().map(|jsonStep| jsonStep["sStepId"].as_str().unwrap_or("")).collect() }

    #[test]
    fn fnKeepReferencesWhenStepsMove() {
        let mut jsonWorkflow = fjsonMakeProject();
        fnMoveStep(&mut jsonWorkflow, 2, 0).unwrap();
        assert_eq!((flistNames(&jsonWorkflow), &jsonWorkflow["listSteps"][0]["saPlotCommands"][0]), (vec!["c", "a", "b"], &json!("{step:b.y} {step:a.z}")));
        fnInsertStep(&mut jsonWorkflow, 3, json!({"sStepId": "d"})).unwrap();
        fnDeleteStep(&mut jsonWorkflow, 2).unwrap();
        assert_eq!((flistNames(&jsonWorkflow), &jsonWorkflow["listSteps"][0]["saPlotCommands"][0]), (vec!["c", "a", "d"], &json!("{step:b.y} {step:a.z}")));
    }

    #[test]
    fn fnRefuseAPlaceThatDoesNotExist() {
        let mut jsonWorkflow = fjsonMakeProject();
        assert_eq!(fnInsertStep(&mut jsonWorkflow, 4, json!({})).unwrap_err(), "Step position 4 out of range");
        assert_eq!(fnDeleteStep(&mut jsonWorkflow, 3).unwrap_err(), "Step index 3 out of range");
        assert_eq!((fnMoveStep(&mut jsonWorkflow, 3, 0).unwrap_err(), fnMoveStep(&mut jsonWorkflow, 0, 3).unwrap_err()), ("From index 3 out of range".to_owned(), "To index 3 out of range".to_owned()));
        assert_eq!(fnUpdateStep(&mut jsonWorkflow, 3, &json!({})).unwrap_err(), "Step index 3 out of range");
        assert_eq!(flistNames(&jsonWorkflow), ["a", "b", "c"]);
    }

    #[test]
    fn fnNoteWhatAPersonLookedAt() {
        let mut jsonWorkflow = fjsonMakeProject();
        fnUpdateStep(&mut jsonWorkflow, 0, &json!({"sName": "new"})).unwrap();
        assert_eq!((&jsonWorkflow["listSteps"][0]["sName"], jsonWorkflow["listSteps"][0].get("dictDefinitionProducers")), (&json!("new"), None));
        fnUpdateStep(&mut jsonWorkflow, 0, &json!({"dictVerification": {"sUser": "passed"}})).unwrap();
        assert_eq!(jsonWorkflow["listSteps"][0]["dictDefinitionProducers"], json!({"dictVerification": fsFingerprintDefinition(&jsonWorkflow).unwrap()}));
    }

    #[test]
    fn fnMakeAStepWithoutResults() {
        let jsonStep = fjsonMakeStep(&json!({"sName": "Fit", "sDirectory": "fit", "saPlotFiles": ["a.pdf"], "bPlotOnly": true, "saDataCommands": null}));
        assert_eq!((&jsonStep["sName"], &jsonStep["saPlotFiles"], &jsonStep["bPlotOnly"], &jsonStep["bInteractive"], &jsonStep["saDataCommands"]), (&json!("Fit"), &json!(["a.pdf"]), &json!(true), &json!(false), &json!([])));
        assert_eq!((&jsonStep["dictVerification"]["sUser"], &jsonStep["bRunEnabled"]), (&json!("untested"), &json!(true)));
    }

    #[test]
    fn fnCallOnlyMissingTestsUnnecessary() {
        let jsonStates = json!({"sIntegrity": "untested", "sQualitative": "untested", "sQuantitative": "failed", "sUnitTest": "untested"});
        let mut jsonWorkflow = json!({"listSteps": [{"dictVerification": jsonStates, "dictTests": {"dictIntegrity": {"saCommands": ["t"]}}}, {"dictVerification": jsonStates, "dictTests": {"dictIntegrity": {"sError": "x"}}}]});
        assert!(fbMarkMissingTests(&mut jsonWorkflow));
        assert_eq!(jsonWorkflow["listSteps"][0]["dictVerification"], json!({"sIntegrity": "untested", "sQualitative": "unnecessary", "sQuantitative": "failed", "sUnitTest": "untested"}));
        assert_eq!(jsonWorkflow["listSteps"][1]["dictVerification"], json!({"sIntegrity": "untested", "sQualitative": "unnecessary", "sQuantitative": "failed", "sUnitTest": "unnecessary"}));
        assert!(!fbMarkMissingTests(&mut jsonWorkflow));
    }

    #[test]
    fn fnKeepANumberThatPointsNowhere() {
        for iPosition in [0, 3] {
            let mut jsonWorkflow = fjsonMakeProject();
            jsonWorkflow["listSteps"][2]["saPlotCommands"] = json!(["{Step04.y} {Step01.x}"]);
            fnInsertStep(&mut jsonWorkflow, iPosition, json!({"sStepId": "d"})).unwrap();
            fnReferToStepsByName(&mut jsonWorkflow).unwrap();
            let jsonStep = jsonWorkflow["listSteps"].as_array().unwrap().iter().find(|jsonStep| jsonStep["sStepId"] == "c").unwrap();
            assert_eq!(jsonStep["saPlotCommands"], json!(["{Step05.y} {step:a.x}"]));
        }
    }

    #[test]
    fn fnLeaveUnreadableTestsAlone() {
        for jsonTests in [json!("x"), json!(["t"]), json!({"dictIntegrity": ["pytest t.py"]}), json!({"dictIntegrity": null})] {
            let mut jsonWorkflow = json!({"listSteps": [{"dictVerification": {"sIntegrity": "untested", "sUnitTest": "untested"}, "dictTests": jsonTests}]});
            assert!(!fbMarkMissingTests(&mut jsonWorkflow), "{jsonWorkflow}");
        }
    }
}
