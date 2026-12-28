//! What a fresh clone knows about its tests. The saved state of a project stays on the machine that
//! made it, but the test markers travel with the repository. From them and from the files present
//! now, every step gets the results that still hold, marked as restored and not as run here.
//! Nobody has looked at anything on this machine yet, so the user's own approval stays empty.
#![forbid(unsafe_code)]

use std::collections::BTreeMap;

use serde_json::{json, Map, Value};

use crate::pythonValues::fsReadLooseText;
use crate::stateDocument::fjsonMakeEmptySection;
use crate::testMarkerContract::{foptionaldictReadObject, flistReadRuns, TestMarkerReading};

const LIST_AXES: [(&str, &str); 3] = [("integrity", "sIntegrity"), ("qualitative", "sQualitative"), ("quantitative", "sQuantitative")];

/// The file names under which a step's marker can lie: the present one, which no other step can
/// have, and the one that older versions wrote, which two steps can share.
pub(crate) fn flistNameMarkers(sDirectory: &str) -> [String; 2] {
    let sTrimmed = sDirectory.trim_matches('/');
    [format!("{}.json", sTrimmed.replace('~', "~0").replace('/', "~1")), format!("{}.json", sTrimmed.replace('/', "_"))]
}

/// Read the bytes of a marker, or say why they are none.
pub(crate) fn fjsonReadMarker(baContent: &[u8]) -> Result<Value, String> {
    serde_json::from_slice(baContent).ok().filter(Value::is_object).ok_or_else(|| "its content is not a test marker".to_owned())
}

/// Choose the marker that records this step's tests. One that names another directory is never this
/// step's. One that names none counts only under a file name that no other directory ever produced.
/// One that nobody could read comes back as that error: unreadable must not read as never tested.
pub(crate) fn foptionaljsonSelectMarker<'a>(dictMarkers: &'a BTreeMap<String, Result<Value, String>>, sDirectory: &str) -> Option<&'a Result<Value, String>> {
    flistNameMarkers(sDirectory).iter().find_map(|sName| {
        let resultMarker = dictMarkers.get(sName)?;
        let Ok(jsonMarker) = resultMarker else { return Some(resultMarker); };
        let sRecorded = fsReadLooseText(&jsonMarker["sDirectory"]);
        let bOwn = match sRecorded.trim_matches('/') {
            "" => sDirectory.trim_matches('/').is_empty() || !sName.contains(['_', '~']),
            sOwner => sOwner == sDirectory.trim_matches('/'),
        };
        bOwn.then_some(resultMarker)
    })
}

/// Compare the outputs that a run recorded with the files now. Missing outranks changed, and a run
/// that recorded nothing cannot be tied to any state of the files.
fn ftCompareOutputs(dictRun: &Map<String, Value>, dictMeasured: &BTreeMap<String, String>) -> Result<(&'static str, Vec<String>), String> {
    let Some(dictRecorded) = foptionaldictReadObject(dictRun, "dictOutputHashes")?
        .filter(|dictRecorded| !dictRecorded.is_empty()) else { return Ok(("unrecorded", Vec::new())); };
    let fsMeasure = |sPath: &String| dictMeasured.get(sPath).map_or("", String::as_str);
    let mut saChanged: Vec<String> = dictRecorded.iter().filter(|(sPath, jsonHash)| !fsMeasure(sPath).is_empty() && jsonHash.as_str() != Some(fsMeasure(sPath)))
        .map(|(sPath, _)| sPath.clone()).collect();
    saChanged.sort();
    let bMissing = dictRecorded.keys().any(|sPath| fsMeasure(sPath).is_empty());
    Ok((if bMissing { "outputs-missing" } else if !saChanged.is_empty() { "outputs-changed" } else { "match" }, saChanged))
}

/// List the outputs that the markers recorded, so that the caller measures them all.
pub(crate) fn flistRecordedOutputs(jsonMarker: &Value) -> Result<Vec<String>, String> {
    let mut saPaths = Vec::new();
    for (_, dictRun) in flistReadRuns(jsonMarker)? {
        saPaths.extend(foptionaldictReadObject(dictRun, "dictOutputHashes")?.into_iter().flat_map(|dictRecorded| dictRecorded.keys().cloned()));
    }
    Ok(saPaths)
}

/// Say what a category's judgement means for a fresh clone.
fn fsNameRestoredResult(jsonState: &Value) -> &str {
    match (jsonState["sState"].as_str(), jsonState["sNotCurrentBecause"].as_str()) {
        (Some("passed"), _) => "passed-from-marker",
        (Some("failed"), _) => "failed",
        (_, Some(sReason @ ("outputs-changed" | "outputs-missing"))) => sReason,
        _ => "untested",
    }
}

/// Derive a step's saved results from its marker. `dictMeasured` holds the git blob hash of every
/// recorded output that is there now. A clone's file times say nothing, so none is asked for, and
/// the test files that the marker names stand for those present.
pub(crate) fn fjsonRestoreResults(jsonMarker: &Value, dictMeasured: &BTreeMap<String, String>) -> Result<Value, String> {
    let mut jsonResults = json!({"sUser": "", "sLastTestRun": "", "listModifiedFiles": [], "sUnitTest": "untested"});
    for (_, sAxis) in LIST_AXES { jsonResults[sAxis] = json!("untested"); }
    let mut dictVerdicts = BTreeMap::new();
    for (sRunId, dictRun) in flistReadRuns(jsonMarker)? {
        let _ = dictVerdicts.insert(sRunId.to_owned(), ftCompareOutputs(dictRun, dictMeasured)?.0.to_owned());
    }
    let mut recordReading = TestMarkerReading::default();
    recordReading.fnReadMarker(jsonMarker, BTreeMap::new(), dictVerdicts, BTreeMap::new(), BTreeMap::new())?;
    let sLatest = recordReading.fsLatestRun();
    let jsonLatest = if jsonMarker["dictRuns"].is_object() { &jsonMarker["dictRuns"][sLatest] } else { jsonMarker };
    let Some(dictLatest) = jsonLatest.as_object().filter(|dictLatest| !dictLatest.is_empty()) else { return Ok(jsonResults); };
    jsonResults["sLastTestRun"] = dictLatest.get("sRunAtUtc").cloned().unwrap_or_else(|| json!(""));
    jsonResults["listModifiedFiles"] = json!(ftCompareOutputs(dictLatest, dictMeasured)?.1);
    let saFiles: Vec<String> = jsonMarker["dictTestFiles"].as_object().filter(|_| jsonMarker["dictRuns"].is_object()).into_iter().flat_map(|dictFiles| dictFiles.keys().cloned()).collect();
    let jsonStates = recordReading.fjsonDeriveCategoryStates(&saFiles);
    let mut saKnown = Vec::new();
    for (sCategory, sAxis) in LIST_AXES {
        if jsonStates[sCategory]["bHasMarkerInfo"] != true { continue; }
        let sResult = fsNameRestoredResult(&jsonStates[sCategory]);
        jsonResults[sAxis] = json!(sResult);
        saKnown.push(sResult);
    }
    if saKnown.contains(&"failed") { jsonResults["sUnitTest"] = json!("failed"); }
    else if saKnown.windows(2).all(|saPair| saPair[0] == saPair[1]) { jsonResults["sUnitTest"] = json!(saKnown.first().unwrap_or(&"untested")); }
    Ok(jsonResults)
}

/// Build the section of a project that has no saved state. `dictMarkers` holds the project's marker
/// files by name. A step whose marker is missing, unreadable or damaged gets no entry, which reads
/// as untested, and it never costs another step its results.
pub(crate) fn fjsonRestoreSection(jsonWorkflow: &Value, dictMarkers: &BTreeMap<String, Result<Value, String>>, dictMeasured: &BTreeMap<String, String>, sNow: &str) -> Value {
    let mut jsonSection = fjsonMakeEmptySection(sNow);
    for jsonStep in jsonWorkflow["listSteps"].as_array().into_iter().flatten() {
        let sDirectory = jsonStep["sDirectory"].as_str().unwrap_or_default();
        if sDirectory.is_empty() { continue; }
        let Some(Ok(jsonMarker)) = foptionaljsonSelectMarker(dictMarkers, sDirectory) else { continue; };
        let Ok(jsonResults) = fjsonRestoreResults(jsonMarker, dictMeasured) else { continue; };
        let sKey = jsonStep["sStepId"].as_str().filter(|sStepId| !sStepId.is_empty()).unwrap_or(sDirectory);
        jsonSection["dictStepState"][sKey] = json!({"dictVerification": jsonResults, "dictRunStats": {}});
    }
    jsonSection
}

#[cfg(test)]
mod tests {
    use super::*;
    use vaibify_runtime::workflowPlanning::foptionalsLocateTestMarker;

    fn fjsonMarker(sFile: &str, sOutcome: &str) -> Value {
        json!({"sDirectory": "a", "dictRuns": {"r1": {"fTimestamp": 5, "sRunAtUtc": "2026", "iExitStatus": 0, "dictOutputHashes": {"a/x": "1", "a/y": "2"}}},
            "dictTestFiles": {sFile: {"listNodeIds": ["t"], "dictOutcomes": {"t": {"sOutcome": sOutcome, "sRunId": "r1"}}}}})
    }

    fn fdictMeasure(listMeasured: &[(&str, &str)]) -> BTreeMap<String, String> {
        listMeasured.iter().map(|(sPath, sHash)| ((*sPath).to_owned(), (*sHash).to_owned())).collect()
    }

    #[test]
    fn fnRestoreOnlyWhatTheFilesStillProve() {
        let dictSame = fdictMeasure(&[("a/x", "1"), ("a/y", "2")]);
        for (sOutcome, dictNow, sResult, listChanged) in [
            ("passed", dictSame.clone(), "passed-from-marker", json!([])),
            ("failed", dictSame.clone(), "failed", json!([])),
            ("passed", fdictMeasure(&[("a/x", "9"), ("a/y", "2")]), "outputs-changed", json!(["a/x"])),
            ("failed", fdictMeasure(&[("a/x", "9"), ("a/y", "8")]), "outputs-changed", json!(["a/x", "a/y"])),
            ("passed", fdictMeasure(&[("a/x", "9")]), "outputs-missing", json!(["a/x"])),
            ("passed", fdictMeasure(&[("a/x", "1"), ("a/y", "")]), "outputs-missing", json!([])),
        ] {
            let jsonResults = fjsonRestoreResults(&fjsonMarker("test_integrity.py", sOutcome), &dictNow).unwrap();
            assert_eq!(jsonResults, json!({"sUser": "", "sLastTestRun": "2026", "listModifiedFiles": listChanged, "sUnitTest": sResult,
                "sIntegrity": sResult, "sQualitative": "untested", "sQuantitative": "untested"}), "{sOutcome}");
        }
        // Without a record of its outputs, a run cannot vouch for anything.
        let mut jsonMarker = fjsonMarker("test_integrity.py", "passed");
        jsonMarker["dictRuns"]["r1"]["dictOutputHashes"] = json!({});
        assert_eq!(fjsonRestoreResults(&jsonMarker, &dictSame).unwrap()["sIntegrity"], "untested");
        jsonMarker["dictRuns"] = json!({});
        assert_eq!(fjsonRestoreResults(&jsonMarker, &dictSame).unwrap()["sLastTestRun"], "");
    }

    #[test]
    fn fnSumUpOnlyTheCategoriesThatWereTested() {
        let dictSame = fdictMeasure(&[("a/x", "1"), ("a/y", "2")]);
        let mut jsonMarker = fjsonMarker("test_integrity.py", "passed");
        jsonMarker["dictTestFiles"]["test_quantitative.py"] = json!({"listNodeIds": ["q"], "dictOutcomes": {}});
        let jsonResults = fjsonRestoreResults(&jsonMarker, &dictSame).unwrap();
        assert_eq!((&jsonResults["sIntegrity"], &jsonResults["sQuantitative"], &jsonResults["sUnitTest"]), (&json!("passed-from-marker"), &json!("untested"), &json!("untested")));
        jsonMarker["dictTestFiles"]["test_quantitative.py"]["dictOutcomes"] = json!({"q": {"sOutcome": "failed", "sRunId": "r1"}});
        assert_eq!(fjsonRestoreResults(&jsonMarker, &dictSame).unwrap()["sUnitTest"], "failed");
        let jsonOld = json!({"sRunAtUtc": "2025", "fTimestamp": 1, "dictOutputHashes": {"a/x": "1"}, "dictCategories": {"integrity": {"iPassed": 2, "iFailed": 0}}});
        let jsonResults = fjsonRestoreResults(&jsonOld, &dictSame).unwrap();
        assert_eq!((&jsonResults["sUnitTest"], &jsonResults["sLastTestRun"]), (&json!("passed-from-marker"), &json!("2025")));
    }

    #[test]
    fn fnNeverTakeTheMarkerOfAnotherStep() {
        for sDirectory in ["a", "/x/y/", "x_y", "x~1y"] {
            assert!(foptionalsLocateTestMarker("/r", "p.json", sDirectory).unwrap().ends_with(&format!("/p/{}", flistNameMarkers(sDirectory)[0])));
        }
        let fbSelect = |sName: &str, jsonOwner: Value, sDirectory: &str| {
            let dictMarkers = BTreeMap::from([(sName.to_owned(), Ok(json!({"sDirectory": jsonOwner})))]);
            foptionaljsonSelectMarker(&dictMarkers, sDirectory).is_some()
        };
        for (sName, jsonOwner, sDirectory, bExpected) in [
            ("x~1y.json", json!("x/y"), "x/y", true), ("x_y.json", json!("/x/y/"), "x/y", true), ("x_y.json", json!("x/y"), "x_y", false),
            ("x_y.json", json!(""), "x_y", false), ("x~1y.json", json!(null), "x/y", false), ("a.json", json!(""), "a", true), ("a.json", json!("b"), "a", false),
        ] { assert_eq!(fbSelect(sName, jsonOwner, sDirectory), bExpected, "{sName} {sDirectory}"); }
        let dictMarkers = BTreeMap::from([("x~1y.json".to_owned(), Err("PermissionError".to_owned())), ("x_y.json".to_owned(), Ok(json!({"sDirectory": "x/y"})))]);
        assert!(foptionaljsonSelectMarker(&dictMarkers, "x/y").unwrap().is_err());
    }

    #[test]
    fn fnLoseOnlyTheStepWithADamagedMarker() {
        let dictMarkers = BTreeMap::from([("a.json".to_owned(), Ok(fjsonMarker("test_integrity.py", "passed"))),
            ("b.json".to_owned(), Ok(json!({"dictRuns": {"r": 7}}))), ("c.json".to_owned(), fjsonReadMarker(b"[1]"))]);
        let jsonWorkflow = json!({"listSteps": [{"sDirectory": "a", "sStepId": "s1"}, {"sDirectory": "b"}, {"sDirectory": "c"}, {"sDirectory": "d"}, {}]});
        assert_eq!(dictMarkers["c.json"], Err("its content is not a test marker".to_owned()));
        let jsonSection = fjsonRestoreSection(&jsonWorkflow, &dictMarkers, &fdictMeasure(&[("a/x", "1"), ("a/y", "2")]), "now");
        assert_eq!(jsonSection["dictStepState"].as_object().unwrap().keys().collect::<Vec<_>>(), ["s1"]);
        assert_eq!(jsonSection["dictStepState"]["s1"]["dictVerification"]["sIntegrity"], "passed-from-marker");
        assert_eq!((&jsonSection["sLastUpdated"], &jsonSection["dictStepState"]["s1"]["dictRunStats"]), (&json!("now"), &json!({})));
        assert_eq!(flistRecordedOutputs(dictMarkers["a.json"].as_ref().unwrap()).unwrap(), ["a/x", "a/y"]);
    }
}
