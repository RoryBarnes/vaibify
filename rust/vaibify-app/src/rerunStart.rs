//! Whether a rerun may start, and what it says about where its files came from. A rerun that
//! skips a step, or that writes in another folder than the one compared afterwards, would find
//! every published file untouched and call it reproduced. Such a rerun is refused here.
#![forbid(unsafe_code)]

use serde_json::{json, Value};
use vaibify_domain::operationJournal::PythonString;
use vaibify_runtime::workflowPlanning::fsNormalizePosixPathText;
use crate::executionProfile::fjsonBuildWantedProfile;
use crate::imageDeposit::{fbIsBlank, fsTrim};
use crate::levelThreeBlockers::flistSplitLines;
use crate::pythonCharacters::fsQuotePythonString;
use crate::reproduceSteps::fbNeedsAPerson;
use crate::rerunGrading::flistReadNames;
use crate::stepRepoPaths::fsReadText;

pub(crate) const LIST_SETTINGS: [&str; 5] = ["OPENBLAS_CORETYPE", "NPY_DISABLE_CPU_FEATURES", "OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "GLIBC_TUNABLES"];

fn fsQuote(jsonValue: &Value) -> String {
    match jsonValue { Value::String(sText) => fsQuotePythonString(&PythonString::fsCreateFromUnicode(sText)), Value::Null => "None".into(), jsonOther => jsonOther.to_string() }
}

/// Name each step that a rerun without a person would leave out although it could run it.
/// A step that needs a person is not among them: its files are given, and not graded.
fn flistNameBlockingSteps(jsonWorkflow: &Value) -> Result<Vec<String>, String> {
    let listSteps = match &jsonWorkflow["listSteps"] { Value::Null => &[][..], jsonSteps => jsonSteps.as_array().ok_or("listSteps must be a list")?.as_slice() };
    if listSteps.is_empty() { return Ok(vec!["workflow contains no steps to execute".into()]); }
    let mut saReasons = Vec::new();
    for jsonStep in listSteps {
        if !jsonStep.is_object() { return Err("Expected a workflow step".into()); }
        let bDisabled = jsonStep.get("bRunEnabled").is_some_and(fbIsBlank);
        if bDisabled && !fbNeedsAPerson(jsonStep) { saReasons.push(format!("step '{}' is disabled and would not execute", fsReadText(jsonStep, "sName")?)); }
    }
    Ok(saReasons)
}

fn fsTakeFolder(sPath: &str) -> &str {
    let sFolder = &sPath[..sPath.rfind('/').map_or(0, |iSlash| iSlash + 1)];
    let sTrimmed = sFolder.trim_end_matches('/');
    if sTrimmed.is_empty() { sFolder } else { sTrimmed }
}

/// Find the folder in which the runner will run the steps of this workflow file.
fn fsFindRunRoot(sWorkflowPath: &str) -> &str {
    let sFolder = fsTakeFolder(fsTakeFolder(sWorkflowPath));
    sFolder.rfind("/.vaibify").map_or(sFolder, |iCut| &sFolder[..iCut])
}

/// List why a rerun must not start, or nothing if it may. `sComparedRoot` is the folder whose
/// files are compared afterwards, and `resultProfile` comes from `fjsonReadRecordedProfile`.
pub(crate) fn flistFindStartProblems(jsonWorkflow: &Value, sWorkflowPath: &str, sComparedRoot: &str, resultProfile: &Result<Value, String>) -> Result<Vec<String>, String> {
    let saBlocking = flistNameBlockingSteps(jsonWorkflow)?;
    if !saBlocking.is_empty() { return Ok(saBlocking); }
    let (sRunRoot, sCompared) = (fsNormalizePosixPathText(fsFindRunRoot(sWorkflowPath)), fsNormalizePosixPathText(sComparedRoot));
    if sRunRoot != sCompared {
        return Ok(vec![format!("the rerun would execute in a different directory from the one the comparison reads: it would run in {} while the comparison reads {}", fsQuote(&json!(sRunRoot)), fsQuote(&json!(sCompared)))]);
    }
    Ok(resultProfile.as_ref().err().cloned().into_iter().collect())
}

/// Name the workflow file by its place in the project, or nothing if it lies elsewhere.
pub(crate) fn foptionalsLocateWorkflow(sWorkflowPath: &str, sRoot: &str) -> Option<String> {
    if !sWorkflowPath.starts_with('/') || !sRoot.starts_with('/') { return None; }
    let (sFile, sFolder) = (fsNormalizePosixPathText(sWorkflowPath), fsNormalizePosixPathText(sRoot));
    let sPrefix = format!("{}/", sFolder.trim_matches('/'));
    sFile.trim_start_matches('/').strip_prefix(sPrefix.trim_start_matches('/')).filter(|sInside| !sInside.is_empty()).map(String::from)
}

fn fbHoldsOnly(sText: &str, iLongest: usize, sAllowed: &str) -> bool {
    sText.len() <= iLongest && sText.chars().all(|sCharacter| sCharacter.is_ascii_digit() || sCharacter.is_ascii_lowercase() || sAllowed.contains(sCharacter))
}

/// Whether a value can stand in a setting. It ends up in shell text.
pub(crate) fn fbIsPlainSetting(sValue: &str) -> bool { fbHoldsOnly(sValue, 64, "ABCDEFGHIJKLMNOPQRSTUVWXYZ_.,=-") }

/// Read the settings that the published environment recorded, and which the rerun must use
/// again. An environment from before such records asks for none. The file may come from a
/// stranger, so only known settings with plain values are accepted. The caller must stop if it
/// cannot read the file.
pub(crate) fn fjsonReadRecordedProfile(jsonEnvironment: &Value) -> Result<Value, String> {
    if !jsonEnvironment.is_object() { return Err("the recorded environment is not an object".into()); }
    let jsonProfile = &jsonEnvironment["dictExecutionProfile"];
    if jsonProfile.is_null() { return fjsonBuildWantedProfile(&json!({})); }
    let mut saProblems = Vec::new();
    if !jsonProfile.is_object() { saProblems.push("the execution profile is not an object".into()); }
    else {
        if !jsonProfile["sProfileId"].as_str().is_some_and(|sName| !sName.is_empty() && fbHoldsOnly(sName, 32, "-")) { saProblems.push(format!("profile ID {} is not valid", fsQuote(&jsonProfile["sProfileId"]))); }
        match jsonProfile["dictRequested"].as_object() {
            None => saProblems.push("the requested settings are not an object".into()),
            Some(dictRequested) => for (sKey, jsonValue) in dictRequested {
                if !LIST_SETTINGS.contains(&sKey.as_str()) { saProblems.push(format!("setting {} is not allowed", fsQuote(&json!(sKey)))); }
                else if !jsonValue.as_str().is_some_and(|sValue| fbIsPlainSetting(sValue)) { saProblems.push(format!("the value of {sKey} is not allowed")); }
            },
        }
        if !matches!(jsonProfile["sRequiredLevel"].as_str(), Some("" | "x86-64-v2" | "x86-64-v3" | "x86-64-v4")) { saProblems.push(format!("required level {} is not known", fsQuote(&jsonProfile["sRequiredLevel"]))); }
        match jsonProfile["listFloorKeys"].as_array() {
            None => saProblems.push("the floor keys are not a list".into()),
            Some(listKeys) => saProblems.extend(listKeys.iter().filter(|jsonKey| !jsonKey.as_str().is_some_and(|sKey| LIST_SETTINGS.contains(&sKey))).map(|jsonKey| format!("floor key {} is not allowed", fsQuote(jsonKey)))),
        }
    }
    if !saProblems.is_empty() { return Err(format!("the recorded execution profile cannot be applied: {}", saProblems.join("; "))); }
    Ok(json!({"sProfileId":jsonProfile["sProfileId"], "dictRequested":jsonProfile["dictRequested"], "sRequiredLevel":jsonProfile["sRequiredLevel"], "listFloorKeys":jsonProfile["listFloorKeys"]}))
}

/// Read what the clearing program removed before the rerun. Its answer counts only if it ended
/// well and named no obstacle; otherwise the rerun must not run.
pub(crate) fn fjsonReadClearing(iExitCode: i64, sOutput: &str, sErrors: &str) -> Result<Value, String> {
    let optionalsAnswer = flistSplitLines(sOutput).into_iter().rev().find_map(|sLine| sLine.strip_prefix("VAIBIFY_RERUN_PREPARATION "));
    let Some(sAnswer) = optionalsAnswer.filter(|_| [0, 4].contains(&iExitCode)) else {
        let sSaid = format!("{sErrors}{sOutput}");
        let iaStarts: Vec<usize> = fsTrim(&sSaid).char_indices().rev().take(400).map(|tPlace| tPlace.0).collect();
        return Err(format!("the shadow could not be prepared for the rerun (exit {iExitCode}); the rerun was not attempted. {}", &fsTrim(&sSaid)[iaStarts.last().copied().unwrap_or(0)..]));
    };
    let jsonAnswer: Value = serde_json::from_str(fsTrim(sAnswer)).map_err(|_| "the answer of the clearing program cannot be read; the rerun was not attempted")?;
    if ["listRefusals", "listDeletedOutputs", "listClearedScratch"].iter().any(|sField| !jsonAnswer[*sField].is_array()) { return Err("the answer of the clearing program is not complete; the rerun was not attempted".into()); }
    let saRefusals = flistReadNames(&jsonAnswer, "listRefusals")?;
    if iExitCode != 0 || !saRefusals.is_empty() { return Err(format!("the rerun was refused before any file was deleted: {}", saRefusals.join("; "))); }
    Ok(json!({"listDeletedOutputs":flistReadNames(&jsonAnswer, "listDeletedOutputs")?, "listClearedScratch":flistReadNames(&jsonAnswer, "listClearedScratch")?}))
}

/// Find the computer and settings that made a published file. The record must name exactly
/// these bytes: one about earlier bytes says nothing about them.
pub(crate) fn fjsonFindMakingContext(jsonRecords: &Value, sPath: &str, sHash: &str) -> Value {
    let jsonOutput = &jsonRecords["dictOutputs"][sPath];
    let jsonContext = &jsonRecords["dictRunContexts"][jsonOutput["sRunContextId"].as_str().unwrap_or_default()];
    if sHash.is_empty() || jsonOutput["sSha256"] != sHash || !jsonContext.is_object() { return json!({"sState":"production context unknown"}); }
    json!({"sState":"recorded", "sSection":jsonOutput.get("sSection").unwrap_or(&json!("")), "sRunContextId":jsonOutput["sRunContextId"], "dictRunContext":jsonContext})
}

/// Put beside each made file that differs what made the published one, and beside the result
/// what the rerun ran under. `jsonRecords` must be read before the rerun, which replaces it.
pub(crate) fn fnAttachContexts(jsonResult: &mut Value, jsonRecords: &Value, jsonRerunContext: &Value) {
    jsonResult["dictRerunContext"] = jsonRerunContext.clone();
    for jsonFile in jsonResult["listFileOutcomes"].as_array_mut().into_iter().flatten() {
        if jsonFile["sRole"] != "output" || jsonFile["sObserved"] == jsonFile["sExpected"] { continue; }
        let jsonContext = fjsonFindMakingContext(jsonRecords, jsonFile["sPath"].as_str().unwrap_or_default(), jsonFile["sExpected"].as_str().unwrap_or_default());
        jsonFile["dictProductionContext"] = jsonContext;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const S_PATH: &str = "/shadow/r/.vaibify/workflows/w.json";

    #[test]
    fn fnRefuseARerunThatProvesNothing() {
        let resultNone = Ok(json!({}));
        let flistFind = |jsonWorkflow: Value, sPath: &str, sRoot: &str| flistFindStartProblems(&jsonWorkflow, sPath, sRoot, &resultNone).unwrap();
        let jsonGood = json!({"listSteps":[{"sName":"a"}, {"sName":"ask", "bInteractive":true, "bRunEnabled":false}]});
        assert!(flistFind(jsonGood.clone(), S_PATH, "/shadow/r/").is_empty());
        for jsonEmpty in [json!({}), json!({"listSteps":[]})] { assert_eq!(flistFind(jsonEmpty, S_PATH, "/shadow/r"), ["workflow contains no steps to execute"]); }
        assert_eq!(flistFind(json!({"listSteps":[{"sName":"a", "bRunEnabled":false}, {"sName":"b"}]}), S_PATH, "/shadow/r"), ["step 'a' is disabled and would not execute"]);
        assert_eq!(flistFind(jsonGood.clone(), S_PATH, "/shadow"), ["the rerun would execute in a different directory from the one the comparison reads: it would run in '/shadow/r' while the comparison reads '/shadow'"]);
        assert_eq!(flistFindStartProblems(&jsonGood, S_PATH, "/shadow/r", &Err("no".into())), Ok(vec!["no".to_string()]));
        for jsonBad in [json!({"listSteps":[3]}), json!({"listSteps":"a"})] { assert!(flistFindStartProblems(&jsonBad, S_PATH, "/shadow/r", &resultNone).is_err()); }
    }

    #[test]
    fn fnLocateTheWorkflowFile() {
        for (sPath, sRoot, optionalsExpected) in [(S_PATH, "/shadow/r", Some(".vaibify/workflows/w.json")), (S_PATH, "/shadow/r/", Some(".vaibify/workflows/w.json")), ("/w.json", "/", Some("w.json")), ("/shadow/rest/w.json", "/shadow/r", None), ("/shadow/r/../w.json", "/shadow/r", None), ("w.json", "/", None), ("", "/", None)] {
            assert_eq!(foptionalsLocateWorkflow(sPath, sRoot).as_deref(), optionalsExpected, "{sPath} {sRoot}");
        }
    }

    #[test]
    fn fnAcceptOnlyKnownSettings() {
        let jsonGood = json!({"sProfileId":"across-v1", "dictRequested":{"OMP_NUM_THREADS":"1"}, "sRequiredLevel":"x86-64-v3", "listFloorKeys":["OPENBLAS_CORETYPE"]});
        let fjsonRead = |jsonProfile: Value| fjsonReadRecordedProfile(&json!({"dictExecutionProfile":jsonProfile}));
        assert_eq!(fjsonRead(jsonGood.clone()), Ok(jsonGood.clone()));
        assert_eq!(fjsonReadRecordedProfile(&json!({})).unwrap()["sProfileId"], "speed-v1");
        assert!(fjsonReadRecordedProfile(&Value::Null).is_err());
        assert!(fjsonRead(json!([])).unwrap_err().ends_with("the execution profile is not an object"));
        for (sField, jsonBad, sReason) in [("sProfileId", json!("A b"), "profile ID 'A b' is not valid"), ("sProfileId", json!(""), "profile ID '' is not valid"), ("dictRequested", json!([]), "the requested settings are not an object"), ("dictRequested", json!({"LD_PRELOAD":"a"}), "setting 'LD_PRELOAD' is not allowed"),
            ("dictRequested", json!({"OMP_NUM_THREADS":"1;ls"}), "the value of OMP_NUM_THREADS is not allowed"), ("dictRequested", json!({"OMP_NUM_THREADS":1}), "the value of OMP_NUM_THREADS is not allowed"), ("sRequiredLevel", json!("x86-64-v9"), "required level 'x86-64-v9' is not known"),
            ("listFloorKeys", Value::Null, "the floor keys are not a list"), ("listFloorKeys", json!(["PATH"]), "floor key 'PATH' is not allowed")] {
            let mut jsonProfile = jsonGood.clone();
            jsonProfile[sField] = jsonBad;
            assert_eq!(fjsonRead(jsonProfile), Err(format!("the recorded execution profile cannot be applied: {sReason}")));
        }
    }

    #[test]
    fn fnBelieveOnlyACompletedClearing() {
        let fsAnswer = |sRefusals: &str| format!("noise\nVAIBIFY_RERUN_PREPARATION {{\"listRefusals\":{sRefusals},\"listDeletedOutputs\":[\"a\"],\"listClearedScratch\":[]}}\nmore\n");
        assert_eq!(fjsonReadClearing(0, &fsAnswer("[]"), ""), Ok(json!({"listDeletedOutputs":["a"], "listClearedScratch":[]})));
        assert_eq!(fjsonReadClearing(4, &fsAnswer("[\"b\",\"c\"]"), "").unwrap_err(), "the rerun was refused before any file was deleted: b; c");
        assert!(fjsonReadClearing(0, &fsAnswer("[\"b\"]"), "").unwrap_err().ends_with(": b"));
        assert!(fjsonReadClearing(4, &fsAnswer("[]"), "").unwrap_err().starts_with("the rerun was refused"));
        assert!(fjsonReadClearing(1, &fsAnswer("[]"), "x").unwrap_err().starts_with("the shadow could not be prepared for the rerun (exit 1)"));
        assert_eq!(fjsonReadClearing(1, "", &"é".repeat(500)).unwrap_err().matches('é').count(), 400);
        assert!(fjsonReadClearing(0, "VAIBIFY_RERUN_PREPARATION {", "").is_err());
        for sAnswer in ["{}", "[]", "3", "{\"listRefusals\":[]}", "{\"listRefusals\":[],\"listDeletedOutputs\":[]}"] { assert!(fjsonReadClearing(0, &format!("VAIBIFY_RERUN_PREPARATION {sAnswer}"), "").unwrap_err().contains("not complete"), "{sAnswer}"); }
    }

    #[test]
    fn fnSayWhatMadeAFileThatDiffers() {
        let jsonRecords = json!({"dictOutputs":{"a":{"sSha256":"11", "sRunContextId":"c", "sSection":"data"}, "b":{"sSha256":"11", "sRunContextId":"gone"}}, "dictRunContexts":{"c":{"sCpu":"x"}}});
        let jsonKnown = json!({"sState":"recorded", "sSection":"data", "sRunContextId":"c", "dictRunContext":{"sCpu":"x"}});
        assert_eq!(fjsonFindMakingContext(&jsonRecords, "a", "11"), jsonKnown);
        for (sPath, sHash) in [("a", "22"), ("a", ""), ("b", "11"), ("z", "11")] { assert_eq!(fjsonFindMakingContext(&jsonRecords, sPath, sHash), json!({"sState":"production context unknown"}), "{sPath}"); }
        let fjsonFile = |sRole: &str, jsonSeen: Value| json!({"sPath":"a", "sRole":sRole, "sExpected":"11", "sObserved":jsonSeen});
        let mut jsonResult = json!({"listFileOutcomes":[fjsonFile("output", json!("22")), fjsonFile("output", Value::Null), fjsonFile("output", json!("11")), fjsonFile("carried", json!("22"))]});
        fnAttachContexts(&mut jsonResult, &jsonRecords, &json!({"sCpu":"y"}));
        assert_eq!(jsonResult["dictRerunContext"]["sCpu"], "y");
        assert_eq!(jsonResult["listFileOutcomes"].as_array().unwrap().iter().map(|jsonFile| jsonFile["dictProductionContext"] == jsonKnown).collect::<Vec<_>>(), [true, true, false, false]);
        assert!(jsonResult["listFileOutcomes"][2].get("dictProductionContext").is_none());
    }
}
