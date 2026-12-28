//! The main reason each step is not yet self-consistent (Level 1), judged from
//! the workflow and from what the last poll measured. Nothing here opens a file.
#![forbid(unsafe_code)]

use std::collections::{BTreeMap, BTreeSet};
use serde_json::{json, Map, Value};
use crate::stepLevelCells::{fbListsAnything, fjsonReadObject};
use crate::stepRepoPaths::flistResolveOutputRepoPaths;

const LIST_TEST_KINDS: [(&str, &str); 4] = [("sUnitTest", "unit"), ("sIntegrity", "integrity"), ("sQualitative", "qualitative"), ("sQuantitative", "quantitative")];

/// What the caller measured, all in one poll and for this workflow. Steps are
/// numbered from zero.
pub(crate) struct LevelOneFacts<'a> {
    /// One label for each step. A label stored in the step replaces it.
    pub(crate) saLabels: &'a [String],
    /// The time of the newest output of each step that has one, in whole seconds.
    pub(crate) dictOutputTimes: &'a BTreeMap<usize, i64>,
    /// The steps each step reads from.
    pub(crate) dictUpstream: &'a BTreeMap<usize, BTreeSet<usize>>,
    /// Steps whose script is newer than their outputs, unless their files still
    /// match the manifest.
    pub(crate) setStaleScripts: &'a BTreeSet<usize>,
    /// Files whose match with the last test run could not be checked.
    pub(crate) dictUnchecked: &'a BTreeMap<usize, Vec<String>>,
    /// The verdict of the dependency scan for each step that was scanned.
    pub(crate) dictScans: &'a BTreeMap<usize, Value>,
}

/// List the tests that count against a step, each with its recorded result. A
/// result that is not text counts against it too.
fn flistFindUnpassedTests(jsonVerification: &Value) -> Vec<(&'static str, &str)> {
    LIST_TEST_KINDS.iter().filter_map(|(sField, sName)| {
        let sResult = jsonVerification.get(*sField)?.as_str().unwrap_or_default();
        (!matches!(sResult, "passed" | "passed-from-marker" | "unnecessary")).then_some((*sName, sResult))
    }).collect()
}

/// Name the tests with one result. `unit` sums up the others, so it is named
/// only when it stands alone.
fn fsNameTests(listUnpassed: &[(&str, &str)], sResult: &str) -> String {
    let mut saNames: Vec<&str> = listUnpassed.iter().filter(|(_, sFound)| *sFound == sResult).map(|(sName, _)| *sName).collect();
    if saNames.len() > 1 { saNames.retain(|sName| *sName != "unit"); }
    saNames.join(", ")
}

fn fjsonMarkFiles(saFiles: &[String], sMark: &str) -> Value {
    Value::Object(saFiles.iter().map(|sFile| (sFile.clone(), json!(sMark))).collect::<Map<_, _>>())
}

/// Start a blocker with the fields that every reason has.
fn fjsonStartBlocker(iStep: usize, sLabel: &str, sReason: &str, saFiles: &[String], sRemedy: &str) -> Value {
    json!({"iLevel":1, "iStepIndex":iStep, "sStepLabel":sLabel, "sScope":"step", "sCriterion":sReason,
        "listOffendingFiles":saFiles, "listOffendingUpstreamSteps":[], "sRemediationHint":sRemedy})
}

/// Describe tests that failed, were not run or no longer fit the files, by the
/// most serious result among them.
fn fjsonDescribeUnpassedTests(iStep: usize, sLabel: &str, saOutputs: &[String], listUnpassed: &[(&str, &str)]) -> Value {
    let sState = ["failed", "outputs-missing", "outputs-changed"].into_iter()
        .find(|sState| listUnpassed.iter().any(|(_, sResult)| sResult == sState)).unwrap_or("untested");
    let sNames = fsNameTests(listUnpassed, sState);
    let sChanged = "Output changed since the last test run (file newer than its verification marker) \u{2014} re-run tests, then verify";
    let (sRemedy, sMark) = match sState {
        "failed" => (format!("Re-run failing tests ({sNames}), then verify"), "failed"),
        "outputs-missing" => ("Declared output missing \u{2014} re-run step, then verify".into(), "missing"),
        "outputs-changed" => (sChanged.into(), "stale"),
        _ if sNames.is_empty() => ("Re-run failing tests, then verify".into(), ""),
        _ => (format!("Test category never run ({sNames}) \u{2014} run tests, then verify"), ""),
    };
    let mut jsonBlocker = fjsonStartBlocker(iStep, sLabel, "axis-not-green", saOutputs, &sRemedy);
    jsonBlocker["sSubState"] = json!(sState);
    if !sMark.is_empty() { jsonBlocker["dictOffendingFileMarks"] = fjsonMarkFiles(saOutputs, sMark); }
    if sState == "outputs-changed" { jsonBlocker["dictOffendingFileHints"] = fjsonMarkFiles(saOutputs, sChanged); }
    jsonBlocker
}

/// Describe reads of another step's output that the workflow does not declare.
fn fjsonDescribeHiddenReads(iStep: usize, sLabel: &str, listSteps: &[Value], listFindings: &[Value]) -> Result<Value, String> {
    let (mut setScripts, mut setUpstream, mut saReads) = (BTreeSet::new(), BTreeSet::new(), Vec::new());
    for jsonFinding in listFindings {
        let fsRead = |sField: &str| jsonFinding[sField].as_str().ok_or_else(|| format!("A dependency finding needs {sField}"));
        let (sScript, sUpstream) = (fsRead("sScriptPath")?, fsRead("sUpstreamStepId")?);
        saReads.push(format!("{sScript} reads {} ({sUpstream}'s {})", fsRead("sScannedPath")?, fsRead("sMatchedOutput")?));
        setScripts.insert(sScript.to_string());
        setUpstream.extend(listSteps.iter().rposition(|jsonStep| jsonStep["sStepId"] == sUpstream));
    }
    let sRemedy = format!("The dependency scan found an undeclared cross-step read: {}. Declare it with a {{step:<id>.<stem>}} token or saDependencies, or dismiss the finding.", saReads.join("; "));
    let mut jsonBlocker = fjsonStartBlocker(iStep, sLabel, "dependency-unreconciled", &setScripts.into_iter().collect::<Vec<_>>(), &sRemedy);
    jsonBlocker["listOffendingUpstreamSteps"] = json!(setUpstream);
    Ok(jsonBlocker)
}

/// Describe outputs older than something they were made from, naming each
/// earlier step whose outputs are newer.
fn fjsonDescribeOldOutputs(iStep: usize, sLabel: &str, saOutputs: &[String], recordFacts: &LevelOneFacts, fsLabel: impl Fn(usize) -> String) -> Value {
    let fiReadTime = |iIndex: &usize| recordFacts.dictOutputTimes.get(iIndex).copied().unwrap_or(0);
    let listNewer: Vec<usize> = recordFacts.dictUpstream.get(&iStep).into_iter().flatten().copied().filter(|iUpstream| fiReadTime(iUpstream) > fiReadTime(&iStep)).collect();
    let mut jsonBlocker = fjsonStartBlocker(iStep, sLabel, "upstream-modified", saOutputs, "Re-run step to clear stale outputs");
    if !listNewer.is_empty() && !saOutputs.is_empty() {
        let sNames = listNewer.iter().map(|&iUpstream| fsLabel(iUpstream)).collect::<Vec<_>>().join(", ");
        jsonBlocker["dictOffendingFileHints"] = fjsonMarkFiles(saOutputs, &format!("Upstream step {sNames} modified after this output was produced \u{2014} re-run this step"));
    }
    jsonBlocker["listOffendingUpstreamSteps"] = json!(listNewer);
    jsonBlocker["dictOffendingFileMarks"] = fjsonMarkFiles(saOutputs, "stale");
    jsonBlocker
}

/// Say what makes a sign-off old, for the step and for each of its files. A sign-off covers a
/// step's data files when the step has no plot. One given before vaibify recorded those files
/// never covered them, so it would be false to say that they changed.
fn ftDescribeOldSignOff(jsonStep: &Value, jsonVerification: &Value) -> (&'static str, &'static str) {
    let fbNamesAFile = |sField: &str| jsonStep[sField].as_array().into_iter().flatten().any(|jsonFile| jsonFile != "");
    let bRecorded = jsonVerification["dictUserVerifiedHashes"].as_object().is_some_and(|dictHashes| !dictHashes.is_empty());
    if !fbNamesAFile("saPlotFiles") && fbNamesAFile("saOutputDataFiles") && !bRecorded {
        let sPredates = "This sign-off was given before vaibify recorded a step's data files, so it holds none of them \u{2014} sign off again to record them";
        return (sPredates, sPredates);
    }
    ("Outputs changed since you verified \u{2014} re-verify or re-run", "This output changed after you verified \u{2014} re-verify or re-run")
}

/// Find a step's main reason, the most basic one first: until its inputs are
/// declared, nothing else said about the step means much. An AI declaration has
/// no reason here, because its sign-off belongs to Level 2. A change in an earlier
/// step is named before a change of the step's own files, because it explains them.
fn foptionaljsonFindReason(jsonWorkflow: &Value, listSteps: &[Value], iStep: usize, recordFacts: &LevelOneFacts) -> Result<Option<Value>, String> {
    let jsonStep = &listSteps[iStep];
    if !jsonStep.is_object() { return Err("must be an object".into()); }
    if jsonStep["sStepKind"] == "ai-declaration" { return Ok(None); }
    let fsLabel = |iIndex: usize| listSteps[iIndex]["sLabel"].as_str().filter(|sStored| !sStored.is_empty()).unwrap_or(&recordFacts.saLabels[iIndex]).to_string();
    let sLabel = fsLabel(iStep);
    let fjsonStart = |sReason: &str, saFiles: &[String], sRemedy: &str| fjsonStartBlocker(iStep, &sLabel, sReason, saFiles, sRemedy);
    if !fbListsAnything(jsonStep, "saInputDataFiles")? && jsonStep["bNoInputData"] != true {
        return Ok(Some(fjsonStart("input-data-undeclared", &[], "Declare the step's raw input data files in its Input Data block, or check 'No input data needed' \u{2014} Level 1 requires an explicit declaration")));
    }
    let jsonScan = recordFacts.dictScans.get(&iStep).unwrap_or(&Value::Null);
    if jsonScan["sState"] == "unreconciled" {
        return fjsonDescribeHiddenReads(iStep, &sLabel, listSteps, jsonScan["listFindings"].as_array().ok_or("A dependency scan needs its findings")?).map(Some);
    }
    let mut saOutputs = flistResolveOutputRepoPaths(jsonStep, jsonWorkflow)?;
    saOutputs.sort();
    let jsonVerification = fjsonReadObject(jsonStep, "dictVerification")?;
    let bUnreadable = jsonStep.get("dictVerification").is_some_and(Value::is_null);
    if jsonVerification["bUpstreamModified"] == true { return Ok(Some(fjsonDescribeOldOutputs(iStep, &sLabel, &saOutputs, recordFacts, fsLabel))); }
    if bUnreadable || fbListsAnything(jsonVerification, "listModifiedFiles")? {
        let mut saChanged = jsonVerification["listModifiedFiles"].as_array().into_iter().flatten()
            .map(|jsonFile| jsonFile.as_str().map(str::to_string).ok_or("listModifiedFiles must hold names of files")).collect::<Result<Vec<_>, _>>()?;
        saChanged.sort();
        let mut jsonBlocker = fjsonStart("outputs-modified", &saChanged, "These files changed after the step's results were recorded \u{2014} re-run the step, or run its tests, to record them");
        jsonBlocker["dictOffendingFileMarks"] = fjsonMarkFiles(&saChanged, "stale");
        return Ok(Some(jsonBlocker));
    }
    if recordFacts.setStaleScripts.contains(&iStep) {
        let mut jsonBlocker = fjsonStart("script-stale", &saOutputs, "Script edited after output \u{2014} re-run step to clear blocker");
        jsonBlocker["dictOffendingFileMarks"] = fjsonMarkFiles(&saOutputs, "stale");
        return Ok(Some(jsonBlocker));
    }
    let listUnpassed = flistFindUnpassedTests(jsonVerification);
    if !listUnpassed.is_empty() { return Ok(Some(fjsonDescribeUnpassedTests(iStep, &sLabel, &saOutputs, &listUnpassed))); }
    if let Some(saUnchecked) = recordFacts.dictUnchecked.get(&iStep).filter(|saFiles| !saFiles.is_empty()) {
        let mut saFiles = saUnchecked.clone();
        saFiles.sort();
        return Ok(Some(fjsonStart("test-freshness-unchecked", &saFiles, "Could not check whether the files still match the last test run \u{2014} not a failure. Click to run a diagnosis")));
    }
    if jsonScan["sState"] == "not-current" {
        let sCause = jsonScan["sReason"].as_str().filter(|sCause| !sCause.is_empty()).unwrap_or("unknown reason");
        return Ok(Some(fjsonStart("dependency-scan-not-current", &[], &format!("Dependency scan not current: {sCause}. Rescan dependencies."))));
    }
    if jsonVerification["sUser"] == "passed" { return Ok(None); }
    if jsonVerification["sUser"] != "stale" || jsonVerification["sLastUserUpdate"].is_null() {
        return Ok(Some(fjsonStart("user-not-approved", &[], "Step has never been verified \u{2014} click verify when satisfied")));
    }
    let (sRemedy, sFileHint) = ftDescribeOldSignOff(jsonStep, jsonVerification);
    let mut jsonBlocker = fjsonStart("attestation-stale", &saOutputs, sRemedy);
    jsonBlocker["dictOffendingFileHints"] = fjsonMarkFiles(&saOutputs, sFileHint);
    jsonBlocker["dictOffendingFileMarks"] = fjsonMarkFiles(&saOutputs, "stale");
    Ok(Some(jsonBlocker))
}

/// List the main reason for each step that has one, in step order. A step whose
/// scan found a problem carries it beside whatever its main reason is. The caller
/// first settles a project without a repository or steps, which has no reasons
/// here and is not at Level 1 either. A step that is not an object, a list that is
/// not a list, a changed file without a name and a test record that is not an object are errors.
/// Python gives such a step a reason, reads past the field or stops. Only a plain `true` says that a step needs
/// no input data.
pub(crate) fn flistBuildLevelOneBlockers(jsonWorkflow: &Value, recordFacts: &LevelOneFacts) -> Result<Vec<Value>, String> {
    let listSteps = jsonWorkflow["listSteps"].as_array().ok_or("listSteps must be a list")?;
    if recordFacts.saLabels.len() != listSteps.len() { return Err("Expected one label for each step".into()); }
    let mut iterNumbers = recordFacts.dictUpstream.iter().flat_map(|(iStep, setUpstream)| setUpstream.iter().chain([iStep])).chain(recordFacts.setStaleScripts)
        .chain(recordFacts.dictUnchecked.keys()).chain(recordFacts.dictScans.keys()).chain(recordFacts.dictOutputTimes.keys());
    if iterNumbers.any(|&iStep| iStep >= listSteps.len()) { return Err("A measurement names a step that does not exist".into()); }
    let mut listBlockers = Vec::new();
    for iStep in 0..listSteps.len() {
        let jsonScan = recordFacts.dictScans.get(&iStep).unwrap_or(&Value::Null);
        if !matches!(jsonScan["sState"].as_str(), Some("unreconciled" | "not-current" | "reconciled")) && !jsonScan.is_null() {
            return Err(format!("Step {iStep}: unknown dependency state {}", jsonScan["sState"]));
        }
        let Some(mut jsonBlocker) = foptionaljsonFindReason(jsonWorkflow, listSteps, iStep, recordFacts).map_err(|sError| format!("Step {iStep}: {sError}"))? else { continue; };
        if jsonScan["sState"] == "unreconciled" || jsonScan["sState"] == "not-current" {
            jsonBlocker["sDependencyState"] = jsonScan["sState"].clone();
            jsonBlocker["listDependencyFindings"] = jsonScan["listFindings"].clone();
            jsonBlocker["sDependencyReason"] = jsonScan["sReason"].clone();
        }
        listBlockers.push(jsonBlocker);
    }
    Ok(listBlockers)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Judge the second of two steps. It reads from the first, whose output is newer.
    fn fjsonJudge(jsonStep: &Value, bStaleScript: bool, saUnchecked: &[&str], optionaljsonScan: Option<Value>) -> Value {
        let jsonWorkflow = json!({"listSteps":[{"bNoInputData":true, "sStepId":"first", "sLabel":"X1", "dictVerification":{"sUser":"passed"}}, jsonStep]});
        let mut listBlockers = flistBuildLevelOneBlockers(&jsonWorkflow, &LevelOneFacts {
            saLabels: &["A01".into(), "A02".into()], dictOutputTimes: &BTreeMap::from([(0, 9), (1, 5)]), dictUpstream: &BTreeMap::from([(1, BTreeSet::from([0]))]),
            setStaleScripts: &if bStaleScript { BTreeSet::from([1]) } else { BTreeSet::new() },
            dictUnchecked: &BTreeMap::from([(1, saUnchecked.iter().map(|sFile| sFile.to_string()).collect())]), dictScans: &optionaljsonScan.map(|jsonFound| (1, jsonFound)).into_iter().collect(),
        }).unwrap();
        assert!(listBlockers.len() < 2);
        listBlockers.pop().unwrap_or(Value::Null)
    }

    fn fjsonMakeStep(jsonVerification: Value) -> Value {
        json!({"bNoInputData":true, "sStepId":"s", "sDirectory":"fit", "saOutputDataFiles":["o.csv"], "dictVerification":jsonVerification})
    }

    #[test]
    fn fnReportTheMostBasicReasonFirst() {
        let jsonHidden = json!({"sState":"unreconciled", "sReason":"", "listFindings":[{"sScriptPath":"fit/a.py", "sScannedPath":"../x", "sUpstreamStepId":"first", "sMatchedOutput":"x"}]});
        let jsonOld = json!({"sState":"not-current", "sReason":"a.py changed", "listFindings":[]});
        let mut jsonStep = fjsonMakeStep(json!({"bUpstreamModified":true, "listModifiedFiles":["fit/o.csv"], "sUnitTest":"failed", "sUser":"stale", "sLastUserUpdate":"t"}));
        jsonStep["bNoInputData"] = json!(false);
        let fsReason = |jsonStep: &Value, bStale: bool, saUnchecked: &[&str], jsonScan: &Value| fjsonJudge(jsonStep, bStale, saUnchecked, Some(jsonScan.clone()))["sCriterion"].as_str().unwrap_or("none").to_string();
        assert_eq!(fsReason(&jsonStep, true, &["f"], &jsonHidden), "input-data-undeclared");
        jsonStep["bNoInputData"] = json!(true);
        assert_eq!(fsReason(&jsonStep, true, &["f"], &jsonHidden), "dependency-unreconciled");
        assert_eq!(fsReason(&jsonStep, true, &["f"], &jsonOld), "upstream-modified");
        jsonStep["dictVerification"]["bUpstreamModified"] = json!(false);
        assert_eq!(fsReason(&jsonStep, true, &["f"], &jsonOld), "outputs-modified");
        jsonStep["dictVerification"]["listModifiedFiles"] = json!([]);
        assert_eq!(fsReason(&jsonStep, true, &["f"], &jsonOld), "script-stale");
        assert_eq!(fsReason(&jsonStep, false, &["f"], &jsonOld), "axis-not-green");
        jsonStep["dictVerification"]["sUnitTest"] = json!("passed");
        assert_eq!(fsReason(&jsonStep, false, &["f"], &jsonOld), "test-freshness-unchecked");
        assert_eq!(fsReason(&jsonStep, false, &[], &jsonOld), "dependency-scan-not-current");
        assert_eq!(fsReason(&jsonStep, false, &[], &json!({"sState":"reconciled"})), "attestation-stale");
        jsonStep["dictVerification"]["sLastUserUpdate"] = Value::Null;
        assert_eq!(fsReason(&jsonStep, false, &[], &json!({"sState":"reconciled"})), "user-not-approved");
        jsonStep["dictVerification"]["sUser"] = json!("passed");
        assert_eq!(fsReason(&jsonStep, false, &[], &json!({"sState":"reconciled"})), "none");
        assert_eq!(fjsonJudge(&json!({"sStepKind":"ai-declaration"}), true, &["f"], None), Value::Null);
    }

    #[test]
    fn fnSayWhatToDoAboutEachReason() {
        let jsonApproved = json!({"sUser":"passed"});
        for (jsonVerification, bStale, saUnchecked, optionaljsonScan, sReason, sRemedy, jsonFiles, bMarked) in [
            (jsonApproved.clone(), true, vec![], None, "script-stale", "Script edited after output \u{2014} re-run step to clear blocker", json!(["fit/o.csv"]), true),
            (jsonApproved.clone(), false, vec!["b", "a"], None, "test-freshness-unchecked", "Could not check whether the files still match the last test run \u{2014} not a failure. Click to run a diagnosis", json!(["a", "b"]), false),
            (jsonApproved, false, vec![], Some(json!({"sState":"not-current", "sReason":"a.py changed", "listFindings":[]})), "dependency-scan-not-current", "Dependency scan not current: a.py changed. Rescan dependencies.", json!([]), false),
            (json!({}), false, vec![], None, "user-not-approved", "Step has never been verified \u{2014} click verify when satisfied", json!([]), false),
            (json!({"listModifiedFiles":["fit/o.csv"]}), false, vec![], None, "outputs-modified", "These files changed after the step's results were recorded \u{2014} re-run the step, or run its tests, to record them", json!(["fit/o.csv"]), true),
            (json!({"sUser":"stale", "sLastUserUpdate":"t", "dictUserVerifiedHashes":{"fit/o.csv":"1"}}), false, vec![], None, "attestation-stale", "Outputs changed since you verified \u{2014} re-verify or re-run", json!(["fit/o.csv"]), true),
        ] {
            let jsonBlocker = fjsonJudge(&fjsonMakeStep(jsonVerification), bStale, &saUnchecked, optionaljsonScan.clone());
            assert_eq!((&jsonBlocker["sCriterion"], &jsonBlocker["sRemediationHint"], &jsonBlocker["listOffendingFiles"]), (&json!(sReason), &json!(sRemedy), &jsonFiles));
            assert_eq!(jsonBlocker.get("dictOffendingFileMarks"), bMarked.then_some(&json!({"fit/o.csv":"stale"})), "{sReason}");
            assert_eq!(jsonBlocker.get("sDependencyReason"), optionaljsonScan.as_ref().map(|jsonScan| &jsonScan["sReason"]), "{sReason}");
        }
        let sDeclare = "Declare the step's raw input data files in its Input Data block, or check 'No input data needed' \u{2014} Level 1 requires an explicit declaration";
        assert_eq!(fjsonJudge(&json!({"sStepId":"s"}), false, &[], None)["sRemediationHint"], sDeclare);
    }

    #[test]
    fn fnNameOnlyTheFilesThatChanged() {
        let jsonBlocker = fjsonJudge(&fjsonMakeStep(json!({"listModifiedFiles":["fit/z.csv", "fit/b.csv"], "sUser":"passed"})), false, &[], None);
        assert_eq!((&jsonBlocker["listOffendingFiles"], &jsonBlocker["dictOffendingFileMarks"]), (&json!(["fit/b.csv", "fit/z.csv"]), &json!({"fit/b.csv":"stale", "fit/z.csv":"stale"})));
        assert_eq!((&jsonBlocker["listOffendingUpstreamSteps"], jsonBlocker.get("dictOffendingFileHints")), (&json!([]), None));
        let jsonUnreadable = fjsonJudge(&fjsonMakeStep(Value::Null), false, &[], None);
        assert_eq!((&jsonUnreadable["sCriterion"], &jsonUnreadable["listOffendingFiles"]), (&json!("outputs-modified"), &json!([])));
    }

    #[test]
    fn fnSayThatAnOldSignOffNeverCoveredTheData() {
        for (saPlots, saData, jsonHashes, bPredates) in [
            (json!([]), json!(["o.csv"]), Value::Null, true), (json!([""]), json!(["o.csv"]), json!({}), true), (json!(["p.pdf"]), json!(["o.csv"]), Value::Null, false),
            (json!([]), json!([""]), Value::Null, false), (json!([]), json!(["o.csv"]), json!({"fit/o.csv":"1"}), false),
        ] {
            let mut jsonStep = fjsonMakeStep(json!({"sUser":"stale", "sLastUserUpdate":"t", "dictUserVerifiedHashes":jsonHashes}));
            (jsonStep["saPlotFiles"], jsonStep["saOutputDataFiles"]) = (saPlots, saData);
            let jsonBlocker = fjsonJudge(&jsonStep, false, &[], None);
            assert_eq!(jsonBlocker["sRemediationHint"].as_str().unwrap().starts_with("This sign-off was given before"), bPredates, "{jsonStep}");
            let sPattern = if bPredates { "This sign-off was given before" } else { "This output changed" };
            assert!(jsonBlocker["dictOffendingFileHints"].as_object().unwrap().values().all(|jsonHint| jsonHint.as_str().unwrap().starts_with(sPattern)), "{jsonStep}");
        }
    }

    #[test]
    fn fnRefuseAMeasurementOfAnUnknownStep() {
        for iPart in 0..5 {
            let fdictPlace = |iWanted: usize| -> BTreeMap<usize, Vec<String>> { if iPart == iWanted { BTreeMap::from([(1, vec!["f".into()])]) } else { BTreeMap::new() } };
            let recordFacts = LevelOneFacts { saLabels: &["A01".into()], dictOutputTimes: &fdictPlace(0).into_keys().map(|iStep| (iStep, 1)).collect(), dictUpstream: &fdictPlace(1).into_keys().map(|iStep| (iStep, BTreeSet::new())).collect(),
                setStaleScripts: &fdictPlace(2).into_keys().collect(), dictUnchecked: &fdictPlace(3), dictScans: &fdictPlace(4).into_keys().map(|iStep| (iStep, Value::Null)).collect() };
            assert!(flistBuildLevelOneBlockers(&json!({"listSteps":[{}]}), &recordFacts).is_err(), "{iPart}");
        }
    }

    #[test]
    fn fnNameTheNewerEarlierStep() {
        let jsonBlocker = fjsonJudge(&fjsonMakeStep(json!({"bUpstreamModified":true, "sUser":"passed"})), false, &[], None);
        assert_eq!(jsonBlocker, json!({"iLevel":1, "iStepIndex":1, "sStepLabel":"A02", "sScope":"step", "sCriterion":"upstream-modified", "listOffendingFiles":["fit/o.csv"],
            "listOffendingUpstreamSteps":[0], "sRemediationHint":"Re-run step to clear stale outputs", "dictOffendingFileMarks":{"fit/o.csv":"stale"},
            "dictOffendingFileHints":{"fit/o.csv":"Upstream step X1 modified after this output was produced \u{2014} re-run this step"}}));
    }

    #[test]
    fn fnDescribeTestsByTheirWorstResult() {
        for (jsonVerification, sState, sRemedy, jsonMarks) in [
            (json!({"sUnitTest":"failed", "sIntegrity":"failed", "sQualitative":"outputs-missing"}), "failed", "Re-run failing tests (integrity), then verify", json!({"fit/o.csv":"failed"})),
            (json!({"sUnitTest":"failed"}), "failed", "Re-run failing tests (unit), then verify", json!({"fit/o.csv":"failed"})),
            (json!({"sIntegrity":"outputs-missing", "sQualitative":"outputs-changed"}), "outputs-missing", "Declared output missing \u{2014} re-run step, then verify", json!({"fit/o.csv":"missing"})),
            (json!({"sIntegrity":"outputs-changed", "sQuantitative":"untested"}), "outputs-changed", "Output changed since the last test run (file newer than its verification marker) \u{2014} re-run tests, then verify", json!({"fit/o.csv":"stale"})),
            (json!({"sIntegrity":"untested", "sQuantitative":"untested", "sUnitTest":"unnecessary"}), "untested", "Test category never run (integrity, quantitative) \u{2014} run tests, then verify", Value::Null),
            (json!({"sIntegrity":null}), "untested", "Re-run failing tests, then verify", Value::Null),
        ] {
            let jsonBlocker = fjsonJudge(&fjsonMakeStep(jsonVerification.clone()), false, &[], None);
            assert_eq!((&jsonBlocker["sSubState"], &jsonBlocker["sRemediationHint"], &jsonBlocker["dictOffendingFileMarks"]), (&json!(sState), &json!(sRemedy), &jsonMarks), "{jsonVerification}");
            assert_eq!(jsonBlocker.get("dictOffendingFileHints").is_some(), sState == "outputs-changed");
        }
    }

    #[test]
    fn fnCarryTheScanBesideAnotherReason() {
        let jsonFindings = json!([{"sScriptPath":"fit/b.py", "sScannedPath":"../x", "sUpstreamStepId":"first", "sMatchedOutput":"x"}, {"sScriptPath":"fit/a.py", "sScannedPath":"y", "sUpstreamStepId":"gone", "sMatchedOutput":"z"}]);
        let jsonScan = json!({"sState":"unreconciled", "sReason":"", "listFindings":jsonFindings});
        let jsonBlocker = fjsonJudge(&fjsonMakeStep(json!({"sUser":"passed"})), false, &[], Some(jsonScan.clone()));
        assert_eq!((&jsonBlocker["listOffendingFiles"], &jsonBlocker["listOffendingUpstreamSteps"]), (&json!(["fit/a.py", "fit/b.py"]), &json!([0])));
        assert!(jsonBlocker["sRemediationHint"].as_str().unwrap().contains("read: fit/b.py reads ../x (first's x); fit/a.py reads y (gone's z). Declare it with a {step:<id>.<stem>} token"));
        let jsonOther = fjsonJudge(&json!({"dictVerification":{}}), false, &[], Some(jsonScan));
        assert_eq!((&jsonOther["sCriterion"], &jsonOther["sDependencyState"], &jsonOther["listDependencyFindings"]), (&json!("input-data-undeclared"), &json!("unreconciled"), &jsonFindings));
    }

    #[test]
    fn fnRefuseWhatCannotBeJudged() {
        let fbRefuses = |jsonSteps: Value, jsonScan: Value, iUpstream: usize| {
            flistBuildLevelOneBlockers(&json!({"listSteps":jsonSteps}), &LevelOneFacts { saLabels: &["A01".into()], dictOutputTimes: &BTreeMap::new(),
                dictUpstream: &BTreeMap::from([(0, BTreeSet::from([iUpstream]))]), setStaleScripts: &BTreeSet::new(), dictUnchecked: &BTreeMap::new(), dictScans: &BTreeMap::from([(0, jsonScan)]) }).is_err()
        };
        assert!(!fbRefuses(json!([{}]), Value::Null, 0));
        for (jsonSteps, jsonScan, iUpstream) in [
            (json!([null]), Value::Null, 0), (json!([]), Value::Null, 0), (json!([{}]), json!({"sState":"lost"}), 0), (json!([{}]), Value::Null, 1), (json!([{"saInputDataFiles":"a"}]), Value::Null, 0),
            (json!([{"bNoInputData":true, "dictVerification":{"listModifiedFiles":[1]}}]), Value::Null, 0),
            (json!([{"bNoInputData":true}]), json!({"sState":"unreconciled"}), 0), (json!([{"bNoInputData":true, "dictVerification":"passed"}]), Value::Null, 0),
        ] {
            assert!(fbRefuses(jsonSteps.clone(), jsonScan.clone(), iUpstream), "{jsonSteps} {jsonScan} {iUpstream}");
        }
    }
}
