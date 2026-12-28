//! Turns a finished rerun into the result that is recorded. The checker's verdict counts
//! only when the host found nothing to disagree with. Everything else is "could not run",
//! which is never recorded as a check of the project.
#![forbid(unsafe_code)]

use std::collections::{BTreeMap, BTreeSet};
use serde_json::{json, Value};
use crate::imageDeposit::fbIsBlank;
use crate::reportCrossCheck::{flistCrossCheckReport, HostEvidence};
use crate::rerunGrading::{flistReadNames, flistRequire, fsRequireText};
use crate::stepRepoPaths::fsReadText;

const S_UNREADABLE: &str = "MANIFEST.sha256 missing or unreadable";

/// What the host knows about a finished rerun.
pub(crate) struct RerunFacts<'a> {
    /// The manifest as it was before the rerun, in its order. Nothing if it was unreadable.
    pub(crate) optionallistPublished: Option<&'a [(String, String)]>,
    /// The files' hashes after the rerun. A missing file is not here. Nothing if no file could be hashed.
    pub(crate) optionaldictObserved: Option<&'a BTreeMap<String, String>>,
    /// The files that were deleted first, so that only the rerun can have made them.
    pub(crate) setProduced: &'a BTreeSet<String>,
    /// The files that a person made. They are not graded.
    pub(crate) setCarried: &'a BTreeSet<String>,
    pub(crate) bRunSucceeded: bool,
    pub(crate) bManifestMoved: bool,
    pub(crate) jsonFailure: &'a Value,
    pub(crate) jsonClearing: &'a Value,
}

/// The checker's answer, with the plan it graded and how the host saw each command end.
pub(crate) struct CheckerAnswer<'a> {
    pub(crate) jsonReport: &'a Value,
    pub(crate) jsonPlan: &'a Value,
    pub(crate) sRules: &'a str,
    pub(crate) dictExits: &'a BTreeMap<String, i64>,
}

/// Describe a rerun that has no verdict, and why.
pub(crate) fn fjsonDescribeUnrun(sReason: &str) -> Value {
    json!({"bPassed":false, "bRerunAttempted":false, "iOutputHashesMatched":0, "iOutputHashesTotal":0, "iPinnedInputsUnchanged":0, "iPinnedInputsTotal":0, "dictPreRerunClearing":{},
        "listCarriedPaths":[], "listFileOutcomes":[], "dictRerunFailure":{}, "listDivergedHashes":[sReason]})
}

/// Compare each published file by its bytes alone.
fn flistCompareFiles(recordRerun: &RerunFacts) -> Result<Vec<Value>, String> {
    let listPublished = recordRerun.optionallistPublished.ok_or(S_UNREADABLE)?;
    if listPublished.is_empty() { return Err("MANIFEST.sha256 pins no files".into()); }
    if listPublished.iter().all(|(sPath, _)| recordRerun.setCarried.contains(sPath)) { return Err("every manifest entry is an output of a step the rerun does not execute".into()); }
    let dictObserved = recordRerun.optionaldictObserved.ok_or(S_UNREADABLE)?;
    let listFiles: Vec<Value> = listPublished.iter().map(|(sPath, sPublished)| {
        let optionalsObserved = dictObserved.get(sPath);
        let sRole = if recordRerun.setCarried.contains(sPath) { "carried" } else if recordRerun.setProduced.contains(sPath) { "output" } else { "pinned-input" };
        let sStatus = if sRole == "carried" { "carried" } else { match optionalsObserved { None => "missing", Some(sObserved) if sObserved == sPublished => "matched", Some(_) => "diverged" } };
        json!({"sPath":sPath, "sExpected":sPublished, "sObserved":optionalsObserved, "sStatus":sStatus, "sRole":sRole})
    }).collect();
    if !listFiles.iter().any(|jsonFile| jsonFile["sRole"] == "output") {
        return Err("no declared output of a step the rerun executes is pinned in MANIFEST.sha256, so the rerun has nothing it could have regenerated and compared".into());
    }
    Ok(listFiles)
}

/// Say why the run was stopped before its first step, naming each problem once.
fn fsDescribeEarlyStop(jsonFailure: &Value) -> Result<String, String> {
    let mut saLines = vec!["the run was stopped before any step could start"];
    for sProblem in flistReadNames(jsonFailure, "listErrors")? { if !saLines[1..].contains(&sProblem) { saLines.push(sProblem); } }
    Ok(saLines.join("; "))
}

/// List what a reader should see first when the results were not reproduced.
fn flistExplainFailure(recordRerun: &RerunFacts, sVerdict: &str, listFiles: &[Value]) -> Result<Vec<String>, String> {
    let mut saLines = vec![sVerdict.to_string()];
    if !recordRerun.bRunSucceeded {
        saLines.push("the reproduction run failed".into());
        let jsonFailure = recordRerun.jsonFailure;
        if !fbIsBlank(jsonFailure) {
            let sLabel = fsReadText(jsonFailure, "sStepLabel")?;
            let iExit = if fbIsBlank(&jsonFailure["iExitCode"]) { 0 } else { jsonFailure["iExitCode"].as_i64().ok_or("iExitCode must be a whole number")? };
            saLines.push(format!("step {} '{}' stopped with error code {iExit}", if sLabel.is_empty() { "?" } else { sLabel }, fsReadText(jsonFailure, "sStepName")?));
        }
    }
    for jsonFile in listFiles.iter().filter(|jsonFile| jsonFile["sStatus"] == "diverged" || jsonFile["sStatus"] == "missing") { saLines.push(fsRequireText(jsonFile, "sPath")?.into()); }
    Ok(saLines)
}

/// Give each file its grade from the report. A file that the rerun should have left alone
/// is unchanged, changed or missing.
fn flistAddGrades(listFiles: &[Value], jsonReport: &Value) -> Result<Vec<Value>, String> {
    let mut dictGraded = BTreeMap::new();
    for jsonOutput in flistRequire(jsonReport, "listOutputs")? { let _ = dictGraded.insert(fsRequireText(jsonOutput, "sPath")?, jsonOutput); }
    listFiles.iter().map(|jsonFile| {
        let mut jsonGraded = jsonFile.clone();
        let (jsonOutcome, jsonReason) = match dictGraded.get(fsRequireText(jsonFile, "sPath")?) {
            Some(jsonOutput) => (jsonOutput["sOutcome"].clone(), jsonOutput["sReason"].clone()),
            None => (json!(match fsRequireText(jsonFile, "sStatus")? { "matched" => "unchanged", "diverged" => "changed", sStatus => sStatus }), json!("")),
        };
        jsonGraded["sOutcome"] = jsonOutcome;
        jsonGraded["sOutcomeReason"] = jsonReason;
        Ok(jsonGraded)
    }).collect()
}

/// Work out the result, or the reason that there is none.
fn fjsonFindResult(recordRerun: &RerunFacts, recordAnswer: &CheckerAnswer) -> Result<Value, String> {
    let listFiles = flistCompareFiles(recordRerun)?;
    if recordRerun.jsonFailure["sKind"] == "preflight" { return Err(fsDescribeEarlyStop(recordRerun.jsonFailure)?); }
    let listPublished = recordRerun.optionallistPublished.unwrap_or_default();
    let dictPublished: BTreeMap<String, String> = listPublished.iter().cloned().collect();
    if dictPublished.len() != listPublished.len() { return Err("MANIFEST.sha256 names a file twice".into()); }
    let recordHost = HostEvidence { dictExits: recordAnswer.dictExits, dictPublished: &dictPublished, dictObserved: recordRerun.optionaldictObserved.ok_or(S_UNREADABLE)?, bManifestMoved: recordRerun.bManifestMoved };
    let jsonReport = recordAnswer.jsonReport;
    let saProblems = flistCrossCheckReport(jsonReport, recordAnswer.jsonPlan, recordAnswer.sRules, &recordHost);
    if !saProblems.is_empty() { return Err(format!("inconsistent assessment: {}", saProblems.join("; "))); }
    let sVerdict = fsRequireText(jsonReport, "sVerdictRendered")?;
    if jsonReport["iExitCode"] == 4 { return Err(sVerdict.strip_prefix("Could not run: ").unwrap_or(sVerdict).into()); }
    let bPassed = jsonReport["iExitCode"] == 0;
    if bPassed && !recordRerun.bRunSucceeded { return Err(flistExplainFailure(recordRerun, sVerdict, &[])?[1..].join("; ")); }
    let fiCount = |sRole: &str, bOnlyMatched: bool| listFiles.iter().filter(|jsonFile| jsonFile["sRole"] == sRole && (!bOnlyMatched || jsonFile["sStatus"] == "matched")).count();
    let flistSelect = |sStatus: &str| listFiles.iter().filter(|jsonFile| jsonFile["sStatus"] == sStatus).filter_map(|jsonFile| jsonFile["sPath"].as_str()).collect::<BTreeSet<&str>>();
    let fjsonKeep = |jsonValue: &Value| if fbIsBlank(jsonValue) { json!({}) } else { jsonValue.clone() };
    let mut jsonResult = json!({"bPassed":bPassed, "bRerunAttempted":true, "iOutputHashesMatched":fiCount("output", true), "iOutputHashesTotal":fiCount("output", false),
        "iPinnedInputsUnchanged":fiCount("pinned-input", true), "iPinnedInputsTotal":fiCount("pinned-input", false), "dictPreRerunClearing":fjsonKeep(recordRerun.jsonClearing), "listMatchedPaths":flistSelect("matched"),
        "listCarriedPaths":flistSelect("carried"), "listFileOutcomes":flistAddGrades(&listFiles, jsonReport)?, "dictRerunFailure":fjsonKeep(recordRerun.jsonFailure), "dictAssessmentReport":jsonReport, "iAssessmentExitCode":jsonReport["iExitCode"],
        "listDivergedHashes":if bPassed { Vec::new() } else { flistExplainFailure(recordRerun, sVerdict, &listFiles)? }});
    for sField in ["sVerdict", "sVerdictRendered", "sTallyRendered", "dictTally", "sComparisonPolicy", "sComparisonPolicySource"] { jsonResult[sField] = jsonReport[sField].clone(); }
    Ok(jsonResult)
}

/// Give the result to record for a finished rerun. `resultAnswer` is the checker's answer,
/// or why it gave none. Anything damaged or missing means that there is no verdict.
pub(crate) fn fjsonDecideRerun(recordRerun: &RerunFacts, resultAnswer: Result<&CheckerAnswer, &str>) -> Value {
    resultAnswer.map_err(String::from).and_then(|recordAnswer| fjsonFindResult(recordRerun, recordAnswer)).unwrap_or_else(|sReason| fjsonDescribeUnrun(&sReason))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::rerunGrading::fjsonGradeRerun;

    /// Decide a rerun of one step that writes `a` from `input`, beside a file `given` by a
    /// person. The host saw `sSeen` as the hash of `a`; every published hash is `1`.
    fn fjsonDecide(sSeen: &str, bRunSucceeded: bool, bManifestMoved: bool, jsonFailure: &Value, saPublished: &[&str]) -> Value {
        let jsonPlan = json!({"listCarriedPaths":["given"], "dictClearingJob":{"listProduced":["a"]}, "listSteps":[{"sStepLabel":"A01", "listStandardSets":[], "listDataInvocations":["d"], "listPlotInvocations":[], "dictTestGroups":{}, "listOutputs":[{"sPath":"a", "sSection":"data", "sKind":"data"}]}]});
        let fjsonHashes = |sHash: &str| json!({"sExpectedSha256":"1", "sObservedSha256":sHash, "dictImageCheck":null});
        let jsonReport = fjsonGradeRerun(&jsonPlan, &json!({"sComparisonPolicySource":"recorded", "sManifestState":"read", "sLedgerState":"read", "listStandardSets":[], "dictContexts":{},
            "dictIntegrity":{"listChangedInputs":[], "listMissingInputs":[], "bManifestMoved":false}, "dictInvocations":{"d":{"iExitStatus":0, "sReportState":"none expected", "sReportDetail":"", "listTestcases":[]}},
            "dictOutputs":{"a":fjsonHashes(sSeen), "given":fjsonHashes("1")}})).unwrap();
        let listPublished: Vec<(String, String)> = saPublished.iter().map(|sPath| (sPath.to_string(), "1".to_string())).collect();
        let mut dictObserved: BTreeMap<String, String> = listPublished.iter().cloned().collect();
        let _ = dictObserved.insert("a".into(), sSeen.into());
        let (setProduced, setCarried) = (BTreeSet::from(["a".to_string()]), BTreeSet::from(["given".to_string()]));
        let dictExits = BTreeMap::from([("d".to_string(), 0)]);
        fjsonDecideRerun(&RerunFacts { optionallistPublished: Some(&listPublished), optionaldictObserved: Some(&dictObserved), setProduced: &setProduced, setCarried: &setCarried, bRunSucceeded, bManifestMoved, jsonFailure, jsonClearing: &Value::Null },
            Ok(&CheckerAnswer { jsonReport: &jsonReport, jsonPlan: &jsonPlan, sRules: "comparison-v1", dictExits: &dictExits }))
    }

    #[test]
    fn fnRecordWhatWasReproduced() {
        let jsonResult = fjsonDecide("1", true, false, &Value::Null, &["a", "given", "input"]);
        for (sField, jsonExpected) in [("bPassed", json!(true)), ("sVerdict", json!("byte-identical")), ("iOutputHashesMatched", json!(1)), ("iPinnedInputsTotal", json!(1)), ("listCarriedPaths", json!(["given"])), ("listMatchedPaths", json!(["a", "input"])), ("listDivergedHashes", json!([]))] {
            assert_eq!(jsonResult[sField], jsonExpected, "{sField}");
        }
        assert_eq!((&jsonResult["listFileOutcomes"][0]["sOutcome"], &jsonResult["listFileOutcomes"][2]["sOutcome"]), (&json!("byte-identical"), &json!("unchanged")));
        let jsonResult = fjsonDecide("2", false, false, &json!({"sStepLabel":"A01", "sStepName":"One", "iExitCode":2}), &["a", "given", "input"]);
        assert_eq!((&jsonResult["bPassed"], &jsonResult["bRerunAttempted"], &jsonResult["iOutputHashesMatched"]), (&json!(false), &json!(true), &json!(0)));
        assert_eq!(jsonResult["listDivergedHashes"], json!(["Not enough evidence: a were not assessed", "the reproduction run failed", "step A01 'One' stopped with error code 2", "a"]));
    }

    #[test]
    fn fnGiveNoVerdictWithoutEvidence() {
        for (jsonResult, sReason) in [
            (fjsonDecide("1", true, true, &Value::Null, &["a", "given", "input"]), "inconsistent assessment: the manifest's movement is misreported"),
            (fjsonDecide("1", false, false, &Value::Null, &["a", "given", "input"]), "the reproduction run failed"),
            (fjsonDecide("1", false, false, &json!({"sStepLabel":"A02", "sStepName":"Two", "iExitCode":1}), &["a", "given", "input"]), "the reproduction run failed; step A02 'Two' stopped with error code 1"),
            (fjsonDecide("1", true, false, &json!({"sKind":"preflight", "listErrors":["x", "x", "y"]}), &["a", "given", "input"]), "the run was stopped before any step could start; x; y"),
            (fjsonDecide("1", true, false, &Value::Null, &[]), "MANIFEST.sha256 pins no files"), (fjsonDecide("1", true, false, &Value::Null, &["given"]), "every manifest entry is an output of a step the rerun does not execute"),
            (fjsonDecide("1", true, false, &Value::Null, &["given", "input"]), "no declared output of a step the rerun executes is pinned in MANIFEST.sha256, so the rerun has nothing it could have regenerated and compared"),
            (fjsonDecide("1", true, false, &Value::Null, &["a", "a", "given"]), "MANIFEST.sha256 names a file twice"),
        ] { assert_eq!((&jsonResult["bPassed"], &jsonResult["bRerunAttempted"], &jsonResult["listDivergedHashes"]), (&json!(false), &json!(false), &json!([sReason]))); }
        let (setNone, jsonNone) = (BTreeSet::new(), Value::Null);
        let recordRerun = RerunFacts { optionallistPublished: None, optionaldictObserved: None, setProduced: &setNone, setCarried: &setNone, bRunSucceeded: true, bManifestMoved: false, jsonFailure: &jsonNone, jsonClearing: &jsonNone };
        assert_eq!(fjsonDecideRerun(&recordRerun, Err("no answer")), fjsonDescribeUnrun("no answer"));
        let recordAnswer = CheckerAnswer { jsonReport: &jsonNone, jsonPlan: &jsonNone, sRules: "comparison-v1", dictExits: &BTreeMap::new() };
        assert_eq!(fjsonDecideRerun(&recordRerun, Ok(&recordAnswer))["listDivergedHashes"], json!([S_UNREADABLE]));
    }
}
