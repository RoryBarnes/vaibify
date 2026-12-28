//! Checks the report of a rerun against what the host saw itself. The report is written
//! beside the published code, so its word is not enough: any problem listed here means
//! that the rerun has no verdict.
#![forbid(unsafe_code)]

use std::collections::{BTreeMap, BTreeSet};
use serde_json::Value;
use crate::rerunGrading::{flistFindReportConflicts, flistReadNames, flistRequire, fsRequireText};

/// What the host saw of a rerun.
pub(crate) struct HostEvidence<'a> {
    /// How each command ended, by its name. A command that never ran is not here.
    pub(crate) dictExits: &'a BTreeMap<String, i64>,
    /// The hash that the manifest gives for each published file. The caller must refuse a
    /// manifest that names a file twice, because only one hash fits here.
    pub(crate) dictPublished: &'a BTreeMap<String, String>,
    /// The hash of each of those files after the rerun. A missing file is not here.
    pub(crate) dictObserved: &'a BTreeMap<String, String>,
    pub(crate) bManifestMoved: bool,
}

/// Compare the graded files and their hashes.
fn flistCheckHashes(jsonReport: &Value, jsonPlan: &Value, recordHost: &HostEvidence, setCarried: &BTreeSet<&str>) -> Result<Vec<String>, String> {
    let mut setPlanned = setCarried.clone();
    for jsonStep in flistRequire(jsonPlan, "listSteps")? {
        for jsonOutput in flistRequire(jsonStep, "listOutputs")? { let _ = setPlanned.insert(fsRequireText(jsonOutput, "sPath")?); }
    }
    let mut dictReported = BTreeMap::new();
    for jsonOutput in flistRequire(jsonReport, "listOutputs")? {
        if dictReported.insert(fsRequireText(jsonOutput, "sPath")?, jsonOutput).is_some() { return Err("the report grades a file twice".into()); }
    }
    let mut saProblems = Vec::new();
    if !dictReported.keys().copied().eq(recordHost.dictPublished.keys().map(String::as_str).filter(|sPath| setPlanned.contains(sPath))) {
        saProblems.push("the report grades a different set of outputs from the manifest's".into());
    }
    for (sPath, jsonOutput) in dictReported {
        let Some(sPublished) = recordHost.dictPublished.get(sPath).filter(|_| setPlanned.contains(sPath)) else { continue };
        if jsonOutput["sExpectedSha256"] != *sPublished { saProblems.push(format!("{sPath}: expected hash differs")); }
        let jsonSaid = jsonOutput.get("sObservedSha256").filter(|jsonSaid| jsonSaid.is_null() || jsonSaid.is_string()).ok_or("sObservedSha256 must be text or null")?;
        if jsonSaid.as_str() != recordHost.dictObserved.get(sPath).map(String::as_str) { saProblems.push(format!("{sPath}: observed hash differs")); }
    }
    Ok(saProblems)
}

/// Compare how each command ended.
fn flistCheckExits(jsonReport: &Value, dictExits: &BTreeMap<String, i64>) -> Result<Vec<String>, String> {
    let mut dictReported = BTreeMap::new();
    for jsonCommand in flistRequire(jsonReport, "listInvocations")? {
        let jsonExit = jsonCommand.get("iExitStatus").filter(|jsonExit| jsonExit.is_null() || jsonExit.is_i64()).ok_or("iExitStatus must be a whole number or null")?;
        if dictReported.insert(fsRequireText(jsonCommand, "sInvocationId")?, jsonExit.as_i64()).is_some() { return Err("the report names a command twice".into()); }
    }
    let setNames: BTreeSet<&str> = dictReported.keys().copied().chain(dictExits.keys().map(String::as_str)).collect();
    let fsWrite = |optionaliExit: Option<i64>| optionaliExit.map_or("None".to_string(), |iExit| iExit.to_string());
    Ok(setNames.into_iter().filter_map(|sName| {
        let (optionaliSeen, optionaliSaid) = (dictExits.get(sName).copied(), dictReported.get(sName).copied().flatten());
        (optionaliSeen != optionaliSaid).then(|| format!("{sName}: the host saw exit {}, the report says {}", fsWrite(optionaliSeen), fsWrite(optionaliSaid)))
    }).collect())
}

/// Compare the published files that the rerun should have left alone. The report may
/// name more changes than the host saw, because it also looked before the run.
fn flistCheckInputs(jsonReport: &Value, jsonPlan: &Value, recordHost: &HostEvidence, setCarried: &BTreeSet<&str>) -> Result<Vec<String>, String> {
    let setProduced: BTreeSet<&str> = flistRequire(&jsonPlan["dictClearingJob"], "listProduced").and_then(|_| flistReadNames(&jsonPlan["dictClearingJob"], "listProduced"))?.into_iter().collect();
    let jsonIntegrity = &jsonReport["dictIntegrity"];
    if !jsonIntegrity.is_object() { return Err("dictIntegrity must be an object".into()); }
    let (saChanged, saMissing) = (flistReadNames(jsonIntegrity, "listChangedInputs")?, flistReadNames(jsonIntegrity, "listMissingInputs")?);
    let (mut bHidesChange, mut bHidesLoss) = (false, false);
    for (sPath, sPublished) in recordHost.dictPublished {
        if setProduced.contains(sPath.as_str()) || setCarried.contains(sPath.as_str()) { continue; }
        match recordHost.dictObserved.get(sPath) {
            None => bHidesLoss |= !saMissing.contains(&sPath.as_str()),
            Some(sObserved) => bHidesChange |= sObserved != sPublished && !saChanged.contains(&sPath.as_str()),
        }
    }
    let bSaysMoved = jsonIntegrity["bManifestMoved"].as_bool().unwrap_or(false);
    Ok([(bHidesChange, "a changed input the host saw is not reported"), (bHidesLoss, "a missing input the host saw is not reported"), (bSaysMoved != recordHost.bManifestMoved, "the manifest's movement is misreported")]
        .into_iter().filter(|(bProblem, _)| *bProblem).map(|(_, sProblem)| sProblem.to_string()).collect())
}

fn flistCheckAll(jsonReport: &Value, jsonPlan: &Value, sRules: &str, recordHost: &HostEvidence) -> Result<Vec<String>, String> {
    if jsonReport["sComparisonPolicy"] != sRules { return Ok(vec!["the report was graded under another policy".into()]); }
    let setCarried: BTreeSet<&str> = flistReadNames(jsonPlan, "listCarriedPaths")?.into_iter().collect();
    let mut saProblems = flistCheckHashes(jsonReport, jsonPlan, recordHost, &setCarried)?;
    saProblems.extend(flistCheckExits(jsonReport, recordHost.dictExits)?);
    saProblems.extend(flistCheckInputs(jsonReport, jsonPlan, recordHost, &setCarried)?);
    let saConflicts = flistFindReportConflicts(jsonReport, jsonPlan)?;
    if !saConflicts.is_empty() { saProblems.push(format!("re-derivation disagrees on {}", saConflicts.join(", "))); }
    Ok(saProblems)
}

/// List every reason not to trust the report. `sRules` names the rules that the project
/// recorded. Only an empty list gives the rerun a verdict, so a damaged report is a reason.
pub(crate) fn flistCrossCheckReport(jsonReport: &Value, jsonPlan: &Value, sRules: &str, recordHost: &HostEvidence) -> Vec<String> {
    flistCheckAll(jsonReport, jsonPlan, sRules, recordHost).unwrap_or_else(|sProblem| vec![format!("the report is malformed ({sProblem})")])
}

#[cfg(test)]
mod tests {
    use serde_json::json;
    use super::*;
    use crate::rerunGrading::fjsonGradeRerun;

    fn fjsonMakePlan() -> Value {
        json!({"listCarriedPaths":["given"], "dictClearingJob":{"listProduced":["a"]}, "listSteps":[{"sStepLabel":"A01", "listStandardSets":[], "listDataInvocations":["d"], "listPlotInvocations":[], "dictTestGroups":{}, "listOutputs":[{"sPath":"a", "sSection":"data", "sKind":"data"}]}]})
    }

    fn fjsonMakeReport() -> Value {
        let jsonHashes = json!({"sExpectedSha256":"1", "sObservedSha256":"1", "dictImageCheck":null});
        fjsonGradeRerun(&fjsonMakePlan(), &json!({"sComparisonPolicySource":"recorded", "sManifestState":"read", "sLedgerState":"read", "listStandardSets":[], "dictContexts":{},
            "dictIntegrity":{"listChangedInputs":[], "listMissingInputs":[], "bManifestMoved":false}, "dictInvocations":{"d":{"iExitStatus":0, "sReportState":"none expected", "sReportDetail":"", "listTestcases":[]}},
            "dictOutputs":{"a":jsonHashes, "given":jsonHashes}})).unwrap()
    }

    fn fdictMakeHashes(saPaths: &[&str]) -> BTreeMap<String, String> { saPaths.iter().map(|sPath| (sPath.to_string(), "1".to_string())).collect() }

    /// Check a report when the host saw these files unchanged, and `sChanged` with another hash.
    fn fsCheck(jsonReport: &Value, saObserved: &[&str], sChanged: &str, iExit: i64, bManifestMoved: bool) -> String {
        let mut dictObserved = fdictMakeHashes(saObserved);
        if !sChanged.is_empty() { let _ = dictObserved.insert(sChanged.into(), "2".into()); }
        let dictExits = BTreeMap::from([("d".to_string(), iExit)]);
        flistCrossCheckReport(jsonReport, &fjsonMakePlan(), "comparison-v1", &HostEvidence { dictExits: &dictExits, dictPublished: &fdictMakeHashes(&["a", "given", "input"]), dictObserved: &dictObserved, bManifestMoved }).join("; ")
    }

    #[test]
    fn fnBelieveOnlyWhatTheHostSaw() {
        let jsonReport = fjsonMakeReport();
        for (saObserved, sChanged, iExit, bMoved, sExpected) in [
            (&["a", "given", "input"][..], "", 0, false, ""), (&["a", "given", "input"], "a", 0, false, "a: observed hash differs"), (&["given", "input"], "", 0, false, "a: observed hash differs"),
            (&["a", "given", "input"], "", 1, false, "d: the host saw exit 1, the report says 0"), (&["a", "given", "input"], "input", 0, false, "a changed input the host saw is not reported"),
            (&["a", "given"], "", 0, false, "a missing input the host saw is not reported"), (&["a", "given", "input"], "", 0, true, "the manifest's movement is misreported"),
            (&["a", "given", "input"], "given", 0, false, "given: observed hash differs"),
        ] { assert_eq!(fsCheck(&jsonReport, saObserved, sChanged, iExit, bMoved), sExpected); }
    }

    #[test]
    fn fnRefuseAnAlteredReport() {
        let fsCheckWith = |sPointer: &str, jsonValue: Value| {
            let mut jsonReport = fjsonMakeReport();
            *jsonReport.pointer_mut(sPointer).unwrap() = jsonValue;
            fsCheck(&jsonReport, &["a", "given", "input"], "", 0, false)
        };
        assert_eq!(fsCheckWith("/sComparisonPolicy", json!("comparison-v0")), "the report was graded under another policy");
        assert_eq!(fsCheckWith("/listOutputs/0/sExpectedSha256", json!("7")), "a: expected hash differs; re-derivation disagrees on dictTally, iExitCode, listOutputs, sTallyRendered, sVerdict, sVerdictRendered");
        assert_eq!(fsCheckWith("/sVerdictRendered", json!("fine")), "re-derivation disagrees on sVerdictRendered");
        assert!(fsCheckWith("/listOutputs", json!([])).starts_with("the report grades a different set of outputs from the manifest's; "));
        assert!(fsCheckWith("/listInvocations", json!([])).starts_with("d: the host saw exit 0, the report says None"));
        let mut jsonDamaged = fjsonMakeReport();
        jsonDamaged["listOutputs"][1]["sObservedSha256"] = json!(5);
        assert!(fsCheck(&jsonDamaged, &["a", "input"], "", 0, false).starts_with("the report is malformed"));
        for (sPointer, jsonValue) in [("/listInvocations/0/iExitStatus", json!("0")), ("/listOutputs/0/sPath", json!("given")), ("/dictIntegrity", json!(3))] { assert!(fsCheckWith(sPointer, jsonValue).starts_with("the report is malformed"), "{sPointer}"); }
        for sField in ["dictClearingJob", "listCarriedPaths"] {
            let mut jsonPlan = fjsonMakePlan();
            jsonPlan[sField] = json!(3);
            let dictHashes = fdictMakeHashes(&["a", "given", "input"]);
            let recordHost = HostEvidence { dictExits: &BTreeMap::from([("d".to_string(), 0)]), dictPublished: &dictHashes, dictObserved: &dictHashes, bManifestMoved: false };
            assert!(!flistCrossCheckReport(&fjsonMakeReport(), &jsonPlan, "comparison-v1", &recordHost).is_empty(), "{sField}");
        }
        let mut jsonTwice = fjsonMakeReport();
        let jsonCommand = jsonTwice["listInvocations"][0].clone();
        jsonTwice["listInvocations"].as_array_mut().unwrap().push(jsonCommand);
        assert!(fsCheck(&jsonTwice, &["a", "given", "input"], "", 0, false).contains("names a command twice"));
    }
}
