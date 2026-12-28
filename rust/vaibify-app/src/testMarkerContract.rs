//! What a test marker says about each test category, judged run by run.
#![forbid(unsafe_code)]

use std::collections::{BTreeMap, BTreeSet};
use serde_json::{Map, Value, json};

const LIST_CATEGORY_PREFIXES: [(&str, &str); 3] =
    [("test_integrity", "integrity"), ("test_qualitative", "qualitative"), ("test_quantitative", "quantitative")];
const LIST_NON_FAILING_OUTCOMES: [&str; 4] = ["passed", "skipped", "xfailed", "xpassed"];
const S_OUTPUTS_NEWER: &str = "outputs-newer-than-run";
/// Why a run no longer applies, most severe first. All but the newer outputs are hash verdicts.
const LIST_REASONS: [&str; 5] = ["outputs-missing", "outputs-changed", "drift", S_OUTPUTS_NEWER, "unrecorded"];

#[derive(Default)]
struct MarkerRun { dFinished: f64, bStamped: bool, bCleanExit: bool }

/// `None` for the test list means no whole-file collection has recorded it.
/// Each outcome is whether the test did not fail, and the run that said so.
#[derive(Default)]
struct MarkerFile { bCollectionError: bool, optionalsaNodeIds: Option<Vec<String>>, dictOutcomes: BTreeMap<String, (bool, String)> }

#[derive(Default)]
struct LegacyCounts { iPassed: u64, iFailed: u64, sRunId: String }

/// One step's marker beside what the caller measured for that step.
#[derive(Default)]
pub(crate) struct TestMarkerReading {
    dictRuns: BTreeMap<String, MarkerRun>,
    dictTestFiles: BTreeMap<String, MarkerFile>,
    dictLegacyCounts: BTreeMap<String, LegacyCounts>,
    optionaldUnattributedFailure: Option<f64>,
    dictFileModTimes: BTreeMap<String, f64>,
    dictRunVerdicts: BTreeMap<String, String>,
    dictOutputModTimes: BTreeMap<String, f64>,
    dictMatchedPathsByRun: BTreeMap<String, BTreeSet<String>>,
}

pub(crate) fn foptionaldictReadObject<'a>(dictParent: &'a Map<String, Value>, sField: &str) -> Result<Option<&'a Map<String, Value>>, String> {
    match dictParent.get(sField) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::Object(dictValue)) => Ok(Some(dictValue)),
        Some(_) => Err(format!("Expected an object in the marker's {sField}")),
    }
}

fn fsReadText(dictParent: &Map<String, Value>, sField: &str) -> Result<String, String> {
    match dictParent.get(sField) {
        None | Some(Value::Null) => Ok(String::new()),
        Some(Value::String(sText)) => Ok(sText.clone()),
        Some(_) => Err(format!("Expected text in the marker's {sField}")),
    }
}

pub(crate) fn fdReadTime(dictParent: &Map<String, Value>) -> Result<f64, String> {
    dictParent.get("fTimestamp").map_or(Some(0.0), Value::as_f64).ok_or_else(|| "Expected a number in the marker's fTimestamp".into())
}

/// List a marker's runs. One written before runs existed is itself the only run.
pub(crate) fn flistReadRuns(jsonMarker: &Value) -> Result<Vec<(&str, &Map<String, Value>)>, String> {
    let dictMarker = jsonMarker.as_object().ok_or("Expected a test marker")?;
    let Some(dictRuns) = foptionaldictReadObject(dictMarker, "dictRuns")? else { return Ok(vec![("legacy", dictMarker)]); };
    dictRuns.iter().map(|(sRunId, jsonRun)| {
        jsonRun.as_object().map(|dictRun| (sRunId.as_str(), dictRun)).ok_or_else(|| "Expected an object for each test run".to_owned())
    }).collect()
}

fn fiReadCount(dictParent: &Map<String, Value>, sField: &str) -> Result<u64, String> {
    dictParent.get(sField).map_or(Some(0), Value::as_u64).ok_or_else(|| format!("Expected a count in the marker's {sField}"))
}

fn fsCategoryOfFileName(sFileName: &str) -> &'static str {
    LIST_CATEGORY_PREFIXES.iter().find(|(sPrefix, _)| sFileName.contains(sPrefix)).map_or("other", |(_, sCategory)| sCategory)
}

impl MarkerRun {
    fn fnRead(&mut self, dictRun: &Map<String, Value>) -> Result<(), String> {
        self.bCleanExit = dictRun.get("iExitStatus").map_or(Some(0), Value::as_i64).ok_or("Expected a whole number in the marker's iExitStatus")? == 0;
        self.dFinished = fdReadTime(dictRun)?;
        self.bStamped = !fsReadText(dictRun, "sRunAtUtc")?.is_empty();
        Ok(())
    }
}

impl MarkerFile {
    fn fnRead(&mut self, dictFile: &Map<String, Value>) -> Result<(), String> {
        self.optionalsaNodeIds = match dictFile.get("listNodeIds") {
            None | Some(Value::Null) => None,
            Some(jsonNodeIds) => Some(jsonNodeIds.as_array().and_then(|listNodeIds| {
                listNodeIds.iter().map(|jsonNodeId| jsonNodeId.as_str().map(str::to_owned)).collect::<Option<Vec<_>>>()
            }).ok_or("Expected test names in the marker's listNodeIds")?),
        };
        for (sNodeId, jsonOutcome) in foptionaldictReadObject(dictFile, "dictOutcomes")?.into_iter().flatten() {
            let dictOutcome = jsonOutcome.as_object().ok_or("Expected an object for each test outcome")?;
            let bPassing = LIST_NON_FAILING_OUTCOMES.contains(&fsReadText(dictOutcome, "sOutcome")?.as_str());
            let _ = self.dictOutcomes.insert(sNodeId.clone(), (bPassing, fsReadText(dictOutcome, "sRunId")?));
        }
        self.bCollectionError = foptionaldictReadObject(dictFile, "dictCollectionError")?.is_some_and(|dictError| !dictError.is_empty());
        Ok(())
    }
}

impl LegacyCounts {
    fn fnRead(&mut self, dictCounts: &Map<String, Value>, sRunId: String) -> Result<(), String> {
        self.iPassed = fiReadCount(dictCounts, "iPassed")?;
        self.iFailed = fiReadCount(dictCounts, "iFailed")?;
        self.sRunId = sRunId;
        Ok(())
    }
}

impl TestMarkerReading {
    /// Read a marker of either shape. One written before runs existed becomes
    /// a single run named `legacy` with counts and no test list. The times are
    /// in seconds, and the verdicts and matched paths are keyed by run.
    /// A marker that cannot be read is an error and changes nothing.
    pub(crate) fn fnReadMarker(
        &mut self, jsonMarker: &Value, dictFileModTimes: BTreeMap<String, f64>, dictRunVerdicts: BTreeMap<String, String>,
        dictOutputModTimes: BTreeMap<String, f64>, dictMatchedPathsByRun: BTreeMap<String, BTreeSet<String>>,
    ) -> Result<(), String> {
        let dictMarker = jsonMarker.as_object().ok_or("Expected a test marker")?;
        let mut recordReading = Self { dictFileModTimes, dictRunVerdicts, dictOutputModTimes, dictMatchedPathsByRun, ..Self::default() };
        for (sRunId, dictRun) in flistReadRuns(jsonMarker)? {
            recordReading.dictRuns.entry(sRunId.to_owned()).or_default().fnRead(dictRun)?;
        }
        if dictMarker.get("dictRuns").is_some_and(Value::is_object) {
            recordReading.fnReadFilesAndCounts(dictMarker)?;
        } else {
            for (sCategory, jsonCounts) in foptionaldictReadObject(dictMarker, "dictCategories")?.into_iter().flatten() {
                let Some(dictCounts) = jsonCounts.as_object() else { continue; };
                recordReading.dictLegacyCounts.entry(sCategory.clone()).or_default().fnRead(dictCounts, "legacy".into())?;
            }
        }
        *self = recordReading;
        Ok(())
    }

    fn fnReadFilesAndCounts(&mut self, dictMarker: &Map<String, Value>) -> Result<(), String> {
        for (sFileName, jsonFile) in foptionaldictReadObject(dictMarker, "dictTestFiles")?.into_iter().flatten() {
            let dictFile = jsonFile.as_object().ok_or("Expected an object for each test file")?;
            self.dictTestFiles.entry(sFileName.clone()).or_default().fnRead(dictFile)?;
        }
        for (sCategory, jsonCounts) in foptionaldictReadObject(dictMarker, "dictLegacyCategories")?.into_iter().flatten() {
            let dictCounts = jsonCounts.as_object().ok_or("Expected counts for each test category")?;
            self.dictLegacyCounts.entry(sCategory.clone()).or_default().fnRead(dictCounts, fsReadText(dictCounts, "sRunId")?)?;
        }
        self.optionaldUnattributedFailure = foptionaldictReadObject(dictMarker, "dictUnattributedFailure")?
            .filter(|dictFailure| !dictFailure.is_empty()).map(fdReadTime).transpose()?;
        Ok(())
    }

    /// Name the newest of these runs, or nothing. Equal times go to the first name.
    fn fsNewestRun<'a>(&'a self, iterRunIds: impl Iterator<Item = &'a String>) -> &'a str {
        let mut optionaltNewest: Option<(&str, f64)> = None;
        for sRunId in iterRunIds {
            let Some(recordRun) = self.dictRuns.get(sRunId) else { continue; };
            if optionaltNewest.is_none_or(|(_, dNewest)| recordRun.dFinished > dNewest) { optionaltNewest = Some((sRunId, recordRun.dFinished)); }
        }
        optionaltNewest.map_or("", |(sRunId, _)| sRunId)
    }

    pub(crate) fn fsLatestRun(&self) -> &str { self.fsNewestRun(self.dictRuns.keys()) }

    /// List the outputs newer than a run, except those whose recorded contents
    /// this check measured unchanged. Anything uncertain stays listed.
    pub(crate) fn flistOutputsOutrunningRun(&self, sRunId: &str) -> Vec<&str> {
        let dFinished = self.dictRuns.get(sRunId).map_or(0.0, |recordRun| recordRun.dFinished);
        let optionalsetMatched = self.dictMatchedPathsByRun.get(sRunId);
        self.dictOutputModTimes.iter().filter(|(sPath, dModified)| {
            **dModified > dFinished && !optionalsetMatched.is_some_and(|setMatched| setMatched.contains(*sPath))
        }).map(|(sPath, _)| sPath.as_str()).collect()
    }

    /// Say why a run no longer applies, or nothing when no named reason does.
    fn fsReasonNotCurrent(&self, sRunId: &str) -> &'static str {
        let sVerdict = self.dictRunVerdicts.get(sRunId).map_or("", String::as_str);
        if let Some(sReason) = LIST_REASONS.iter().find(|sReason| **sReason == sVerdict && **sReason != S_OUTPUTS_NEWER) { return sReason; }
        if self.flistOutputsOutrunningRun(sRunId).is_empty() { "" } else { S_OUTPUTS_NEWER }
    }

    /// Give a run's finish time when its results still apply. An unknown
    /// verdict does not by itself end them, because the page reports it separately.
    fn foptionaldFindCurrentFinish(&self, sRunId: &str) -> Option<f64> {
        let recordRun = self.dictRuns.get(sRunId).filter(|recordRun| recordRun.bStamped)?;
        if !self.fsReasonNotCurrent(sRunId).is_empty() { return None; }
        let bFailedSince = self.optionaldUnattributedFailure.is_some_and(|dFailed| dFailed >= recordRun.dFinished);
        (!bFailedSince).then_some(recordRun.dFinished)
    }

    fn fbOutcomeIsCurrent(&self, sFileName: &str, sRunId: &str) -> bool {
        let dModified = self.dictFileModTimes.get(sFileName).copied().unwrap_or(0.0);
        self.foptionaldFindCurrentFinish(sRunId).is_some_and(|dFinished| dModified <= dFinished)
    }

    /// Read a category from its old counts, or nothing when no test passed or
    /// failed. Any newer test file ends them, since they name no files.
    fn foptionaljsonJudgeLegacyCounts(&self, sCategory: &str) -> Option<Value> {
        let recordCounts = self.dictLegacyCounts.get(sCategory).filter(|recordCounts| recordCounts.iPassed > 0 || recordCounts.iFailed > 0)?;
        let iTotal = recordCounts.iPassed.saturating_add(recordCounts.iFailed);
        let bCurrent = self.foptionaldFindCurrentFinish(&recordCounts.sRunId)
            .is_some_and(|dFinished| self.dictFileModTimes.values().all(|dModified| *dModified <= dFinished));
        let bFailed = recordCounts.iFailed > 0 || self.dictRuns.get(&recordCounts.sRunId).is_some_and(|recordRun| !recordRun.bCleanExit);
        Some(json!({
            "sState":if !bCurrent { "untested" } else if bFailed { "failed" } else { "passed" },
            "iTotalTests":iTotal, "iCurrentTests":if bCurrent { iTotal } else { 0 }, "iFailedTests":if bCurrent { recordCounts.iFailed } else { 0 },
            "bHasMarkerInfo":true, "bLegacy":true, "sNotCurrentBecause":self.fsReasonNotCurrent(&recordCounts.sRunId), "listNeverRunFiles":[],
        }))
    }

    /// Fail on any current failure or a file that would not load. Pass only
    /// when every present file lists its tests and all of them pass now.
    fn fjsonJudgeCategory(&self, sCategory: &str, saPresentFiles: &[String]) -> Value {
        let (mut iTotal, mut iCurrent, mut iFailed) = (0_usize, 0_usize, 0_usize);
        let (mut bAnyKnown, mut bAnyFailed, mut bAllPassed) = (false, false, true);
        let (mut saNeverRun, mut setReasons) = (Vec::new(), BTreeSet::new());
        for sFileName in saPresentFiles.iter().filter(|sFileName| fsCategoryOfFileName(sFileName) == sCategory) {
            let Some(recordFile) = self.dictTestFiles.get(sFileName) else {
                saNeverRun.push(sFileName);
                continue;
            };
            bAnyKnown = true;
            if recordFile.bCollectionError {
                bAnyFailed = true;
                continue;
            }
            let Some(saNodeIds) = &recordFile.optionalsaNodeIds else {
                bAllPassed = false;
                continue;
            };
            let listCurrent: Vec<bool> = saNodeIds.iter().filter_map(|sNodeId| recordFile.dictOutcomes.get(sNodeId))
                .filter(|(_, sRunId)| self.fbOutcomeIsCurrent(sFileName, sRunId)).map(|(bPassing, _)| *bPassing).collect();
            let iFileFailed = listCurrent.iter().filter(|bPassing| !**bPassing).count();
            iTotal += saNodeIds.len();
            iCurrent += listCurrent.len();
            iFailed += iFileFailed;
            bAnyFailed |= iFileFailed > 0;
            if saNodeIds.is_empty() || listCurrent.len() < saNodeIds.len() {
                bAllPassed = false;
                let sNewest = self.fsNewestRun(recordFile.dictOutcomes.values().map(|(_, sRunId)| sRunId));
                if !sNewest.is_empty() { let _ = setReasons.insert(self.fsReasonNotCurrent(sNewest)); }
            }
        }
        if iTotal == 0 && !bAnyFailed {
            if let Some(jsonLegacy) = self.foptionaljsonJudgeLegacyCounts(sCategory) { return jsonLegacy; }
        }
        let sState = if bAnyFailed { "failed" } else if bAnyKnown && bAllPassed && saNeverRun.is_empty() { "passed" } else { "untested" };
        let sReason = if sState == "untested" { LIST_REASONS.iter().find(|sReason| setReasons.contains(**sReason)).copied().unwrap_or("") } else { "" };
        json!({
            "sState":sState, "iTotalTests":iTotal, "iCurrentTests":iCurrent, "iFailedTests":iFailed, "bHasMarkerInfo":bAnyKnown, "bLegacy":false,
            "sNotCurrentBecause":sReason, "listNeverRunFiles":if bAnyKnown { saNeverRun } else { Vec::new() },
        })
    }

    /// Judge each category over the test files present now. A category the
    /// marker never mentions says so in `bHasMarkerInfo`, and its saved state
    /// is left to its other writers.
    pub(crate) fn fjsonDeriveCategoryStates(&self, saPresentFiles: &[String]) -> Value {
        LIST_CATEGORY_PREFIXES.iter().map(|(_, sCategory)| ((*sCategory).to_owned(), self.fjsonJudgeCategory(sCategory, saPresentFiles))).collect()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use vaibify_runtime::workflowPlanning::flistResolveTestSourcePaths;

    const S_FILE: &str = "test_quantitative_a.py";

    fn fjsonRun(dFinished: f64) -> Value { json!({"fTimestamp":dFinished, "sRunAtUtc":"2026", "iExitStatus":0}) }

    fn fjsonFile(sFirst: &str, sSecond: &str) -> Value {
        json!({"listNodeIds":["a", "b"], "dictOutcomes":{"a":{"sOutcome":sFirst, "sRunId":"r1"}, "b":{"sOutcome":sSecond, "sRunId":"r2"}}})
    }

    fn fjsonMarker(jsonFile: &Value) -> Value {
        json!({"dictRuns":{"r1":fjsonRun(10.0), "r2":fjsonRun(20.0)}, "dictTestFiles":{S_FILE:jsonFile}})
    }

    /// The measured values are file times, run verdicts, output times and matched paths.
    fn fjsonJudge(jsonMarker: &Value, jsonMeasured: &Value, saFiles: &[&str]) -> Value {
        let mut recordReading = TestMarkerReading::default();
        recordReading.fnReadMarker(jsonMarker, serde_json::from_value(jsonMeasured[0].clone()).unwrap(),
            serde_json::from_value(jsonMeasured[1].clone()).unwrap(), serde_json::from_value(jsonMeasured[2].clone()).unwrap(),
            serde_json::from_value(jsonMeasured[3].clone()).unwrap()).unwrap();
        recordReading.fjsonDeriveCategoryStates(&saFiles.iter().map(|sFile| (*sFile).to_owned()).collect::<Vec<_>>())
    }

    fn fjsonSummarize(jsonMarker: &Value, jsonMeasured: &Value, saFiles: &[&str]) -> Value {
        let jsonState = &fjsonJudge(jsonMarker, jsonMeasured, saFiles)["quantitative"];
        json!([jsonState["sState"], jsonState["iCurrentTests"], jsonState["iFailedTests"], jsonState["sNotCurrentBecause"]])
    }

    #[test]
    fn fnJudgeEachResultByItsOwnRun() {
        let jsonPassing = fjsonMarker(&fjsonFile("passed", "xfailed"));
        for (jsonMeasured, jsonExpected) in [
            (json!([{}, {}, {}, {}]), json!(["passed", 2, 0, ""])),
            (json!([{}, {"r1":"drift"}, {}, {}]), json!(["untested", 1, 0, ""])),
            (json!([{}, {"r2":"drift"}, {}, {}]), json!(["untested", 1, 0, "drift"])),
            (json!([{}, {"r1":"unknown", "r2":"none"}, {}, {}]), json!(["passed", 2, 0, ""])),
            (json!([{S_FILE:10.0}, {}, {}, {}]), json!(["passed", 2, 0, ""])),
            (json!([{S_FILE:15.0}, {}, {}, {}]), json!(["untested", 1, 0, ""])),
            (json!([{}, {}, {"o":10.0}, {}]), json!(["passed", 2, 0, ""])),
            (json!([{}, {}, {"o":25.0}, {"r1":["o"]}]), json!(["untested", 1, 0, "outputs-newer-than-run"])),
            (json!([{}, {}, {"o":25.0}, {"r1":["o"], "r2":["o"]}]), json!(["passed", 2, 0, ""])),
        ] {
            assert_eq!(fjsonSummarize(&jsonPassing, &jsonMeasured, &[S_FILE]), jsonExpected, "{jsonMeasured}");
        }
        let jsonFailing = fjsonMarker(&fjsonFile("failed", "passed"));
        assert_eq!(fjsonSummarize(&jsonFailing, &json!([{}, {}, {}, {}]), &[S_FILE]), json!(["failed", 2, 1, ""]));
        assert_eq!(fjsonSummarize(&jsonFailing, &json!([{}, {"r1":"drift"}, {}, {}]), &[S_FILE]), json!(["untested", 1, 0, ""]));
    }

    #[test]
    fn fnPassOnlyWhenEveryPresentTestIsAccountedFor() {
        let jsonNothing = json!([{}, {}, {}, {}]);
        let jsonPassing = fjsonMarker(&fjsonFile("passed", "skipped"));
        let jsonStates = fjsonJudge(&jsonPassing, &jsonNothing, &[S_FILE, "test_quantitative_b.py", "test_integrity.py", "test_other.py"]);
        assert_eq!(jsonStates["quantitative"], json!({"sState":"untested", "iTotalTests":2, "iCurrentTests":2, "iFailedTests":0,
            "bHasMarkerInfo":true, "bLegacy":false, "sNotCurrentBecause":"", "listNeverRunFiles":["test_quantitative_b.py"]}));
        let jsonSilent = json!({"sState":"untested", "iTotalTests":0, "iCurrentTests":0, "iFailedTests":0,
            "bHasMarkerInfo":false, "bLegacy":false, "sNotCurrentBecause":"", "listNeverRunFiles":[]});
        assert_eq!((&jsonStates["integrity"], &jsonStates["qualitative"]), (&jsonSilent, &jsonSilent));
        for (jsonFile, jsonExpected) in [
            (json!({"listNodeIds":null, "dictOutcomes":{"a":{"sOutcome":"passed", "sRunId":"r1"}}}), json!(["untested", 0, 0, ""])),
            (json!({"listNodeIds":[]}), json!(["untested", 0, 0, ""])),
            (json!({"listNodeIds":["a"], "dictOutcomes":{"a":{"sOutcome":"passed", "sRunId":"gone"}}}), json!(["untested", 0, 0, ""])),
            (json!({"listNodeIds":["a"], "dictOutcomes":{"a":{"sRunId":"r1"}}}), json!(["failed", 1, 1, ""])),
            (json!({"listNodeIds":["a"], "dictCollectionError":{"sMessage":"x"}}), json!(["failed", 0, 0, ""])),
        ] {
            assert_eq!(fjsonSummarize(&fjsonMarker(&jsonFile), &jsonNothing, &[S_FILE]), jsonExpected, "{jsonFile}");
        }
        for (dFailed, sExpected) in [(9.0, "passed"), (10.0, "untested")] {
            let mut jsonMarker = jsonPassing.clone();
            jsonMarker["dictUnattributedFailure"] = json!({"fTimestamp":dFailed});
            assert_eq!(fjsonJudge(&jsonMarker, &jsonNothing, &[S_FILE])["quantitative"]["sState"], sExpected);
        }
        let mut jsonUnstamped = jsonPassing.clone();
        jsonUnstamped["dictRuns"]["r1"]["sRunAtUtc"] = json!("");
        assert_eq!(fjsonSummarize(&jsonUnstamped, &jsonNothing, &[S_FILE]), json!(["untested", 1, 0, ""]));
    }

    #[test]
    fn fnReadAMarkerWrittenBeforeRunsExisted() {
        let mut jsonMarker = fjsonRun(10.0);
        jsonMarker["dictCategories"] = json!({"quantitative":{"iPassed":3, "iFailed":0}, "integrity":{"iPassed":0, "iFailed":0}, "qualitative":7});
        for (jsonMeasured, jsonExpected) in [
            (json!([{"test_integrity.py":10.0}, {}, {}, {}]), json!(["passed", 3, 0, ""])),
            (json!([{"test_integrity.py":11.0}, {}, {}, {}]), json!(["untested", 0, 0, ""])),
            (json!([{}, {"legacy":"outputs-missing"}, {}, {}]), json!(["untested", 0, 0, "outputs-missing"])),
        ] {
            let jsonStates = fjsonJudge(&jsonMarker, &jsonMeasured, &[S_FILE]);
            assert_eq!(fjsonSummarize(&jsonMarker, &jsonMeasured, &[S_FILE]), jsonExpected);
            assert_eq!((&jsonStates["quantitative"]["bLegacy"], &jsonStates["quantitative"]["iTotalTests"]), (&json!(true), &json!(3)));
            assert_eq!((&jsonStates["integrity"]["bHasMarkerInfo"], &jsonStates["qualitative"]["bHasMarkerInfo"]), (&json!(false), &json!(false)));
        }
        jsonMarker["iExitStatus"] = json!(1);
        assert_eq!(fjsonSummarize(&jsonMarker, &json!([{}, {}, {}, {}]), &[S_FILE]), json!(["failed", 3, 0, ""]));
        let mut jsonMixed = fjsonMarker(&fjsonFile("passed", "passed"));
        jsonMixed["dictLegacyCategories"] = json!({"quantitative":{"iFailed":1, "sRunId":"r1"}, "integrity":{"iFailed":1, "sRunId":"r1"}});
        let jsonStates = fjsonJudge(&jsonMixed, &json!([{}, {}, {}, {}]), &[S_FILE]);
        assert_eq!((&jsonStates["quantitative"]["sState"], &jsonStates["integrity"]["sState"]), (&json!("passed"), &json!("failed")));
    }

    #[test]
    fn fnNameTheNewestRunAndTheStrongestReason() {
        let mut recordReading = TestMarkerReading::default();
        recordReading.fnReadMarker(&fjsonMarker(&fjsonFile("passed", "passed")), BTreeMap::new(), BTreeMap::new(),
            [("late".to_owned(), 21.0), ("middle".to_owned(), 15.0)].into(), BTreeMap::new()).unwrap();
        assert_eq!(recordReading.fsLatestRun(), "r2");
        assert_eq!(recordReading.flistOutputsOutrunningRun("r1"), ["late", "middle"]);
        assert_eq!(recordReading.flistOutputsOutrunningRun("r2"), ["late"]);
        let mut jsonMarker = fjsonMarker(&fjsonFile("passed", "passed"));
        jsonMarker["dictTestFiles"]["test_quantitative_b.py"] = json!({"listNodeIds":["c"], "dictOutcomes":{"c":{"sOutcome":"passed", "sRunId":"r1"}}});
        assert_eq!(fjsonSummarize(&jsonMarker, &json!([{}, {"r1":"outputs-changed", "r2":"unrecorded"}, {}, {}]), &[S_FILE, "test_quantitative_b.py"])[3], "outputs-changed");
    }

    #[test]
    fn fnFindEachTestFileARecordOrTheStepNames() {
        let jsonVariables = json!({"sRepoRoot":"/workspace/r"});
        for (jsonStep, saExpected) in [
            (json!({"sDirectory":"up/\u{c9}tude", "dictTests":null}),
                vec!["/workspace/r/up/\u{c9}tude/tests/test_integrity_\u{e9}tude.py", "/workspace/r/up/\u{c9}tude/tests/test_qualitative_\u{e9}tude.py",
                    "/workspace/r/up/\u{c9}tude/tests/test_quantitative_\u{e9}tude.py"]),
            (json!({"sDirectory":"s", "dictTests":{"dictIntegrity":{"sFilePath":"tests/../a.py"}, "dictQualitative":{"sFilePath":"s/./b.py"},
                "dictQuantitative":{"sFilePath":"{x}.py"}, "listUserTests":[{"sFilePath":"u.py"}, {}, {"sFilePath":"/abs/./v.py"}]}}),
                vec!["/workspace/r/s/a.py", "/workspace/r/s/b.py", "/workspace/r/s/tests/test_quantitative_s.py", "/workspace/r/u.py", "/abs/./v.py"]),
            (json!({"sDirectory":"a/S/", "dictTests":{"dictIntegrity":{"sFilePath":"/workspace/x.py"}, "dictQualitative":{"sFilePath":"/else/b.py"}}}),
                vec!["/workspace/r/x.py", "/workspace/r/else/b.py", "/workspace/r/a/S/tests/test_quantitative_s.py"]),
            (json!({"sDirectory":"s", "dictTests":{"dictIntegrity":{"sFilePath":"/workspace/r/s/tests/a.py"}, "dictQualitative":{"sFilePath":"/workspace/r2/b.py"}}}),
                vec!["/workspace/r/s/tests/a.py", "/workspace/r/r2/b.py", "/workspace/r/s/tests/test_quantitative_s.py"]),
            (json!({"sDirectory":"", "dictTests":{"listUserTests":[{"sFilePath":"u.py"}]}}), vec![]), (json!({}), vec![]),
        ] {
            let listSources = flistResolveTestSourcePaths(&jsonStep, &jsonVariables).unwrap();
            assert_eq!(listSources.iter().map(|(_, sPath)| sPath.as_str()).collect::<Vec<_>>(), saExpected);
            let saCategories: Vec<&str> = listSources.iter().map(|(sCategory, _)| sCategory.as_str()).collect();
            assert!(saCategories.iter().copied().eq(["integrity", "qualitative", "quantitative", "", ""].into_iter().take(saExpected.len())));
        }
        assert_eq!(flistResolveTestSourcePaths(&json!({"sDirectory":"/"}), &json!({})).unwrap()[0].1, "/tests/test_integrity.py");
        for (jsonStep, sReason) in [
            (json!([]), "UnsupportedStepObject"), (json!({"sDirectory":3}), "sDirectory must be a string"),
            (json!({"sDirectory":"s", "dictTests":[]}), "dictTests must be an object"),
            (json!({"sDirectory":"s", "dictTests":{"dictIntegrity":"a.py"}}), "each test entry must be an object"),
            (json!({"sDirectory":"s", "dictTests":{"dictIntegrity":{"sFilePath":3}}}), "sFilePath must be a string"),
            (json!({"sDirectory":"s", "dictTests":{"listUserTests":{}}}), "listUserTests must be an array"),
        ] {
            assert_eq!(flistResolveTestSourcePaths(&jsonStep, &jsonVariables).unwrap_err(), sReason);
        }
    }

    #[test]
    fn fnRefuseAMarkerThatCannotBeRead() {
        for (jsonMarker, sReason) in [
            (json!([]), "Expected a test marker"), (Value::Null, "Expected a test marker"),
            (json!({"dictRuns":[]}), "Expected an object in the marker's dictRuns"),
            (json!({"dictRuns":{"r":null}}), "Expected an object for each test run"),
            (json!({"dictRuns":{"r":{"fTimestamp":"1"}}}), "Expected a number in the marker's fTimestamp"),
            (json!({"dictRuns":{"r":{"iExitStatus":null}}}), "Expected a whole number in the marker's iExitStatus"),
            (json!({"dictRuns":{"r":{"sRunAtUtc":7}}}), "Expected text in the marker's sRunAtUtc"),
            (json!({"dictRuns":{}, "dictTestFiles":[]}), "Expected an object in the marker's dictTestFiles"),
            (json!({"dictRuns":{}, "dictTestFiles":{"f":[]}}), "Expected an object for each test file"),
            (json!({"dictRuns":{}, "dictTestFiles":{"f":{"listNodeIds":[7]}}}), "Expected test names in the marker's listNodeIds"),
            (json!({"dictRuns":{}, "dictTestFiles":{"f":{"dictOutcomes":{"a":"passed"}}}}), "Expected an object for each test outcome"),
            (json!({"dictRuns":{}, "dictLegacyCategories":{"integrity":3}}), "Expected counts for each test category"),
            (json!({"dictCategories":{"integrity":{"iFailed":-1}}}), "Expected a count in the marker's iFailed"),
            (json!({"dictRuns":{}, "dictUnattributedFailure":{"fTimestamp":null}}), "Expected a number in the marker's fTimestamp"),
        ] {
            let mut recordReading = TestMarkerReading::default();
            recordReading.fnReadMarker(&json!({"dictRuns":{"kept":{}}}), BTreeMap::new(), BTreeMap::new(), BTreeMap::new(), BTreeMap::new()).unwrap();
            let sRefusal = recordReading.fnReadMarker(&jsonMarker, BTreeMap::new(), BTreeMap::new(), BTreeMap::new(), BTreeMap::new()).unwrap_err();
            assert_eq!((sRefusal.as_str(), recordReading.fsLatestRun()), (sReason, "kept"), "{jsonMarker}");
        }
    }
}
