//! The checks that a project's `project.json` passes when it is loaded. The file can be written
//! from inside the container, so a wrong type or a path out of the project is refused by name.
//! Two things are refused that Python lets through or stops at with an error: a field that is no list
//! where a list belongs (an empty text or object counts as an empty list), and a whole number of
//! cores written as `-0` or with more than 64 bits.
#![forbid(unsafe_code)]

use std::collections::BTreeSet;

use serde_json::Value;
use vaibify_runtime::workflowFieldTypes::fsDescribeUntypedField;
use vaibify_runtime::workflowPlanning::{fjsonFindStepIdentityConflict, fsNormalizePosixPathText};

use crate::pythonValues::{fsReadLooseText, fsRepresentPythonText, fsRepresentPythonValue};

const LIST_OUTPUT_FIELDS: [&str; 3] = ["saOutputDataFiles", "saPlotFiles", "saScratchDirs"];
const LIST_INPUT_FIELDS: [&str; 2] = ["saInputDataFiles", "listRemoteData"];

fn fsLabelStep(iIndex: usize) -> String { format!("Step{:02}", iIndex + 1) }

/// Describe the first thing that is wrong with a project, or nothing when it can be used.
pub(crate) fn foptionalsDescribeFailure(jsonWorkflow: &Value) -> Option<String> {
    fnCheckWorkflow(jsonWorkflow).err()
}

fn fnCheckWorkflow(jsonWorkflow: &Value) -> Result<(), String> {
    for sKey in ["sPlotDirectory", "listSteps"] {
        if jsonWorkflow.get(sKey).is_none() { return Err(format!("missing required top-level key '{sKey}'")); }
    }
    let listSteps = jsonWorkflow["listSteps"].as_array().ok_or("'listSteps' is not a list")?;
    for (iIndex, jsonStep) in listSteps.iter().enumerate() { fnCheckStepFields(&fsLabelStep(iIndex), jsonStep)?; }
    match fsDescribeUntypedField(jsonWorkflow)? { sProblem if sProblem.is_empty() => {} sProblem => return Err(sProblem) }
    fnCheckIdentities(jsonWorkflow)?;
    for (iIndex, jsonStep) in listSteps.iter().enumerate() { fnCheckOutputs(&fsLabelStep(iIndex), jsonStep)?; }
    for (iIndex, jsonDataset) in flistRead(jsonWorkflow, "listDatasets", "the project")?.iter().enumerate() {
        if !jsonDataset.is_object() { return Err(format!("Dataset{:02} is not an object", iIndex + 1)); }
        fnStayInside(&jsonDataset["sDestination"], |sPlace| format!("Dataset{:02}: sDestination '{sPlace}'", iIndex + 1))?;
    }
    for (iIndex, jsonStep) in listSteps.iter().enumerate() { fnCheckInputs(&fsLabelStep(iIndex), jsonStep)?; }
    fnStayInside(&jsonWorkflow["sPlotDirectory"], |sPlace| format!("sPlotDirectory '{sPlace}'"))?;
    for (iIndex, jsonStep) in listSteps.iter().enumerate() {
        fnStayInside(&jsonStep["sDirectory"], |sPlace| format!("{}: sDirectory '{sPlace}'", fsLabelStep(iIndex)))?;
    }
    Ok(())
}

/// Read a list that may be missing, or stand as an empty text or object. `sOwner` names what
/// holds it, for the error.
fn flistRead<'a>(jsonOwner: &'a Value, sField: &str, sOwner: &str) -> Result<&'a [Value], String> {
    match jsonOwner.get(sField) {
        None => Ok(&[]),
        Some(jsonField) if jsonField == "" || jsonField.as_object().is_some_and(serde_json::Map::is_empty) => Ok(&[]),
        Some(jsonField) => jsonField.as_array().map(Vec::as_slice).ok_or_else(|| format!("{sOwner}: '{sField}' must be a list")),
    }
}

/// Check that a step has its fields. No run executes the two old lists of commands: a step whose
/// work stood there would do nothing and still pass.
fn fnCheckStepFields(sLabel: &str, jsonStep: &Value) -> Result<(), String> {
    if !jsonStep.is_object() { return Err(format!("{sLabel} is not an object")); }
    for sField in ["sName", "sDirectory", "saPlotCommands", "saPlotFiles"] {
        if jsonStep.get(sField).is_none() { return Err(format!("{sLabel} is missing required field '{sField}'")); }
    }
    if !jsonStep["sDirectory"].is_string() && !fsReadLooseText(&jsonStep["sDirectory"]).is_empty() { return Err(format!("{sLabel}: 'sDirectory' must be a text")); }
    for sField in LIST_OUTPUT_FIELDS { flistRead(jsonStep, sField, sLabel)?; }
    for sField in LIST_INPUT_FIELDS { if !fsReadLooseText(&jsonStep[sField]).is_empty() { flistRead(jsonStep, sField, sLabel)?; } }
    match ["saSetupCommands", "saCommands"].iter().find(|sField| !fsReadLooseText(&jsonStep[**sField]).is_empty()) {
        Some(sField) => Err(format!("{sLabel} '{}' lists commands in '{sField}', which no run executes; move them into 'saDataCommands' or 'saPlotCommands'",
            jsonStep["sName"].as_str().map_or_else(|| fsRepresentPythonValue(&jsonStep["sName"]), str::to_owned))),
        None => Ok(()),
    }
}

/// Check that results can be attached to one step, and a digest to one record.
fn fnCheckIdentities(jsonWorkflow: &Value) -> Result<(), String> {
    let jsonStepConflict = fjsonFindStepIdentityConflict(jsonWorkflow, false)?;
    let fsLabel = |jsonConflict: &Value, sField: &str| fsLabelStep(jsonConflict[sField].as_u64().unwrap_or_default() as usize);
    match jsonStepConflict["sKind"].as_str() {
        Some("NonStringStepId") => return Err(format!("{} has a non-string sStepId ({}); step ids must be strings",
            fsLabel(&jsonStepConflict, "iStepIndex"), fsRepresentPythonValue(&jsonStepConflict["jsonStepId"]))),
        Some(_) => return Err(format!("{} and {} share sStepId {}; step ids must be unique so results and cross-step references cannot attach to the wrong step",
            fsLabel(&jsonStepConflict, "iFirstStepIndex"), fsLabel(&jsonStepConflict, "iSecondStepIndex"), fsRepresentPythonValue(&jsonStepConflict["sStepId"]))),
        None => {}
    }
    for (iIndex, jsonStep) in jsonWorkflow["listSteps"].as_array().into_iter().flatten().enumerate() {
        let mut setSeen = BTreeSet::new();
        for sPath in jsonStep["listRemoteData"].as_array().into_iter().flatten().filter_map(|jsonRemote| jsonRemote["sPath"].as_str()).filter(|sPath| !sPath.is_empty() && !sPath.contains('{')) {
            let sNormal = fsNormalizePosixPathText(sPath);
            if setSeen.contains(&sNormal) {
                return Err(format!("{} declares two listRemoteData records for {}; record paths must be unique within a step so a digest cannot attach to the wrong record",
                    fsLabelStep(iIndex), fsRepresentPythonText(&sNormal)));
            }
            let _ = setSeen.insert(sNormal);
        }
    }
    Ok(())
}

/// Refuse a path that leaves the project. A path with `{` in it is known only at a run, so it is
/// judged there.
fn fnStayInside(jsonPath: &Value, fsDescribe: impl Fn(&str) -> String) -> Result<(), String> {
    let Some(sPath) = jsonPath.as_str().filter(|sPath| !sPath.is_empty() && !sPath.contains('{')) else { return Ok(()); };
    if sPath.starts_with('/') { return Err(format!("{} must be repo-relative, not absolute", fsDescribe(sPath))); }
    fnRefuseEscape(sPath, || fsDescribe(sPath))
}

fn fnRefuseEscape(sPath: &str, fsDescribe: impl Fn() -> String) -> Result<(), String> {
    let sNormal = fsNormalizePosixPathText(sPath);
    if sNormal == ".." || sNormal.starts_with("../") { return Err(format!("{} escapes the project repo (resolves to '{sNormal}')", fsDescribe())); }
    Ok(())
}

fn fnCheckOutputs(sLabel: &str, jsonStep: &Value) -> Result<(), String> {
    let sDirectory = jsonStep["sDirectory"].as_str().unwrap_or_default();
    for sField in LIST_OUTPUT_FIELDS {
        for sPath in flistRead(jsonStep, sField, sLabel)?.iter().filter_map(Value::as_str).filter(|sPath| !sPath.contains('{')) {
            let fsDescribe = || format!("{sLabel}: {sField} entry '{sPath}'");
            if sPath.starts_with('/') { return Err(format!("{} must be repo-relative, not absolute", fsDescribe())); }
            let sJoined = if sDirectory.is_empty() { sPath.to_owned() } else { format!("{sDirectory}/{sPath}") };
            fnRefuseEscape(&sJoined, fsDescribe)?;
        }
    }
    Ok(())
}

fn fnCheckInputs(sLabel: &str, jsonStep: &Value) -> Result<(), String> {
    for sField in LIST_INPUT_FIELDS {
        for jsonEntry in jsonStep[sField].as_array().into_iter().flatten() {
            let bRemote = sField == "listRemoteData";
            if bRemote && !jsonEntry.is_object() { return Err(format!("{sLabel}: listRemoteData entries must be objects with an sPath field")); }
            fnCheckInputPath(if bRemote { &jsonEntry["sPath"] } else { jsonEntry }, sLabel, sField)?;
        }
    }
    Ok(())
}

/// Check one path of raw data. A line break would split the list of files that a run asks for.
fn fnCheckInputPath(jsonPath: &Value, sLabel: &str, sField: &str) -> Result<(), String> {
    let sPath = jsonPath.as_str().unwrap_or_default();
    if sPath.contains(['\n', '\r', '\0']) { return Err(format!("{sLabel}: {sField} path contains an illegal control character (newline or null byte)")); }
    if sPath.contains("{Step") || sPath.contains("{step:") {
        return Err(format!("{sLabel}: {sField} '{sPath}' must not reference a step product — inputs are raw data no step produces; declare cross-step files as tokens in commands instead"));
    }
    fnStayInside(jsonPath, |sPlace| format!("{sLabel}: {sField} '{sPlace}'"))
}

/// List the files that a step fetched from elsewhere, without those that cannot be looked up.
pub(crate) fn flistReadRemoteDataPaths(jsonStep: &Value) -> Vec<&str> {
    jsonStep["listRemoteData"].as_array().into_iter().flatten().filter_map(|jsonRemote| jsonRemote["sPath"].as_str())
        .filter(|sPath| !sPath.is_empty() && !sPath.contains('{') && fnCheckInputPath(&Value::from(*sPath), "", "listRemoteData").is_ok()).collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    /// Check a project with one good step in which `jsonStepChange` and `jsonChange` replace fields.
    fn fsCheck(jsonChange: Value, jsonStepChange: Value) -> String {
        let mut jsonStep = json!({"sName": "Fit", "sDirectory": "fit", "saPlotCommands": [], "saPlotFiles": ["a.pdf"], "sStepId": "fit-1"});
        for (sKey, jsonValue) in jsonStepChange.as_object().unwrap() { jsonStep[sKey] = jsonValue.clone(); }
        let mut jsonWorkflow = json!({"sPlotDirectory": "Plot", "listSteps": [{"sName": "Get", "sDirectory": "get", "saPlotCommands": [], "saPlotFiles": []}, jsonStep]});
        for (sKey, jsonValue) in jsonChange.as_object().unwrap() { jsonWorkflow[sKey] = jsonValue.clone(); }
        foptionalsDescribeFailure(&jsonWorkflow).unwrap_or_default()
    }

    #[test]
    fn fnAcceptAnOrdinaryProject() {
        assert_eq!(fsCheck(json!({"iNumberOfCores": -1, "fTolerance": 1e-9, "listDatasets": [{"sDestination": "data/x"}]}), json!({"saOutputDataFiles": ["../get/a.csv", "/{sPlotDirectory}/x"], "fWallClockBudgetSeconds": 0,
            "saInputDataFiles": ["data/raw.csv"], "listRemoteData": [{"sPath": "data/b"}, {"sPath": "data/c"}], "dictVerification": {"sUser": "passed", "sUnitTest": null}, "saSetupCommands": []})), "");
        assert_eq!(fsCheck(json!({}), json!({"saInputDataFiles": null, "listRemoteData": 0, "sDirectory": null, "dictVerification": null, "saScratchDirs": {}, "saPlotFiles": ""})), "");
    }

    #[test]
    fn fnNameWhatIsMissingOrOfTheWrongKind() {
        assert_eq!(foptionalsDescribeFailure(&json!({"listSteps": []})).unwrap(), "missing required top-level key 'sPlotDirectory'");
        assert_eq!(foptionalsDescribeFailure(&json!({"sPlotDirectory": "", "listSteps": [{"sName": "a"}]})).unwrap(), "Step01 is missing required field 'sDirectory'");
        assert_eq!(fsCheck(json!({}), json!({"saCommands": ["python a.py"]})), "Step02 'Fit' lists commands in 'saCommands', which no run executes; move them into 'saDataCommands' or 'saPlotCommands'");
        for (jsonChange, jsonStepChange, sReason) in [
            (json!({"listSteps": {}}), json!({}), "'listSteps' is not a list"), (json!({"listSteps": [7]}), json!({}), "Step01 is not an object"), (json!({"listDatasets": [7]}), json!({}), "Dataset01 is not an object"),
            (json!({"iNumberOfCores": 1.5}), json!({}), "'iNumberOfCores'"), (json!({"iNumberOfCores": true}), json!({}), "'iNumberOfCores'"), (json!({"fTolerance": 0}), json!({}), "'fTolerance'"),
            (json!({"fDefaultWallClockBudgetSeconds": -1}), json!({}), "zero or more"), (json!({}), json!({"fWallClockBudgetSeconds": "\"><script>"}), "Step02 'fWallClockBudgetSeconds'"),
            (json!({}), json!({"dictVerification": [1]}), "'dictVerification' must be"), (json!({}), json!({"dictVerification": {"sUser": "x\" onclick"}}), "lowercase state word"),
            (json!({}), json!({"dictVerification": {"sUnitTest": "a".repeat(33)}}), "lowercase state word"), (json!({}), json!({"dictVerification": {"sUnitTest": "-a"}}), "lowercase state word"), (json!({}), json!({"saPlotFiles": null}), "must be a list"),
            (json!({}), json!({"saPlotFiles": "abc"}), "'saPlotFiles' must be a list"), (json!({}), json!({"listRemoteData": {"a": 1}}), "'listRemoteData' must be a list"), (json!({}), json!({"sDirectory": 7}), "'sDirectory' must be a text"),
            (json!({}), json!({"listRemoteData": ["a"]}), "must be objects"),
        ] {
            assert!(fsCheck(jsonChange.clone(), jsonStepChange.clone()).contains(sReason), "{jsonChange} {jsonStepChange}");
        }
    }

    #[test]
    fn fnRefuseTwoOwnersOfOneResult() {
        assert_eq!(fsCheck(json!({}), json!({"sStepId": 7})), "Step02 has a non-string sStepId (7); step ids must be strings");
        let jsonStep = json!({"sName": "a", "sDirectory": "a", "saPlotCommands": [], "saPlotFiles": [], "sStepId": "x"});
        assert!(fsCheck(json!({"listSteps": [jsonStep.clone(), jsonStep]}), json!({})).starts_with("Step01 and Step02 share sStepId 'x'; step ids must be unique"));
        assert!(fsCheck(json!({}), json!({"listRemoteData": [{"sPath": "d/a"}, {"sPath": "./d//a"}]})).starts_with("Step02 declares two listRemoteData records for 'd/a';"));
    }

    #[test]
    fn fnRefuseAPathOutOfTheProject() {
        for (jsonChange, jsonStepChange, sReason) in [
            (json!({}), json!({"saOutputDataFiles": ["/etc/a"]}), "Step02: saOutputDataFiles entry '/etc/a' must be repo-relative, not absolute"),
            (json!({}), json!({"saScratchDirs": ["../../a"]}), "Step02: saScratchDirs entry '../../a' escapes the project repo (resolves to '../a')"),
            (json!({"listDatasets": [{"sDestination": ".."}]}), json!({}), "Dataset01: sDestination '..' escapes the project repo (resolves to '..')"),
            (json!({}), json!({"saInputDataFiles": ["a/../../b"]}), "Step02: saInputDataFiles 'a/../../b' escapes the project repo (resolves to '../b')"),
            (json!({}), json!({"listRemoteData": [{"sPath": "/a"}]}), "Step02: listRemoteData '/a' must be repo-relative, not absolute"),
            (json!({"sPlotDirectory": "/a"}), json!({}), "sPlotDirectory '/a' must be repo-relative, not absolute"),
            (json!({}), json!({"sDirectory": "../fit", "saPlotFiles": []}), "Step02: sDirectory '../fit' escapes the project repo (resolves to '../fit')"),
        ] {
            assert_eq!(fsCheck(jsonChange, jsonStepChange), sReason);
        }
        for sBad in ["a\nb", "a\r", "a\0", "{Step01.x}", "{step:fit.x}"] { assert!(!fsCheck(json!({}), json!({"saInputDataFiles": [sBad]})).is_empty(), "{sBad:?}"); }
        assert_eq!(flistReadRemoteDataPaths(&json!({"listRemoteData": [{"sPath": "a"}, {"sPath": ""}, {"sPath": "/b"}, {"sPath": "../c"}, {"sPath": "{x}"}, 7, {"sPath": "d\n"}, {"sPath": "./e"}]})), ["a", "./e"]);
    }
}
