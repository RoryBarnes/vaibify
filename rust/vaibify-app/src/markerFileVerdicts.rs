//! Whether the files each recorded test run saw are still the files there now.
#![forbid(unsafe_code)]

use std::collections::{BTreeMap, BTreeSet};
use serde_json::{Map, Value, json};
use crate::testMarkerContract::{fdReadTime, flistReadRuns, foptionaldictReadObject};

fn flistReadRecordedHashes(dictRun: &Map<String, Value>) -> Result<Vec<(&str, &str)>, String> {
    let mut listHashes = Vec::new();
    for sField in ["dictOutputHashes", "dictInputHashes"] {
        for (sPath, jsonHash) in foptionaldictReadObject(dictRun, sField)?.into_iter().flatten() {
            listHashes.push((sPath.as_str(), jsonHash.as_str().ok_or_else(|| format!("Expected text hashes in the marker's {sField}"))?));
        }
    }
    Ok(listHashes)
}

/// List every file any run recorded, so the caller measures them all.
pub(crate) fn fsetListRecordedPaths(jsonMarker: &Value) -> Result<BTreeSet<String>, String> {
    let mut setPaths = BTreeSet::new();
    for (_, dictRun) in flistReadRuns(jsonMarker)? {
        setPaths.extend(flistReadRecordedHashes(dictRun)?.into_iter().map(|(sPath, _)| sPath.to_owned()));
    }
    Ok(setPaths)
}

/// Compare the hashes each run recorded with what this check measured. A path
/// maps to its git blob hash now, the kind the marker records, or to `None`
/// when the file is proven missing. A path without an answer is unknown, which
/// is not evidence of a change. Handle an absent or unreadable marker first.
///
/// The step has changed only when no run still matches and some run's files
/// changed, and it then names the newest such run's paths. Otherwise it names
/// the unanswered paths of every run that could not be checked, because a
/// matching run says nothing about another run's results.
pub(crate) fn fjsonJudgeRecordedFiles(jsonMarker: &Value, dictMeasured: &BTreeMap<String, Option<String>>) -> Result<Value, String> {
    let (mut dictVerdicts, mut dictMatched) = (Map::new(), Map::new());
    let (mut bAnyMatch, mut setUnchecked) = (false, BTreeSet::new());
    let mut optionaltNewestChange: Option<(f64, BTreeSet<&str>)> = None;
    for (sRunId, dictRun) in flistReadRuns(jsonMarker)? {
        let (mut setMatched, mut setChanged, mut setUnknown) = (BTreeSet::new(), BTreeSet::new(), BTreeSet::new());
        let listHashes = flistReadRecordedHashes(dictRun)?;
        for (sPath, sRecorded) in &listHashes {
            let _ = match dictMeasured.get(*sPath) {
                _ if sRecorded.is_empty() => setChanged.insert(*sPath),
                Some(None) => setChanged.insert(*sPath),
                Some(Some(sNow)) if sNow == sRecorded => setMatched.insert(*sPath),
                Some(Some(sNow)) if !sNow.is_empty() => setChanged.insert(*sPath),
                _ => setUnknown.insert(*sPath),
            };
        }
        setUnknown.retain(|sPath| !setChanged.contains(sPath));
        let sVerdict = if listHashes.is_empty() { "none" } else if !setChanged.is_empty() { "drift" }
            else if !setUnknown.is_empty() { "unknown" } else { "match" };
        let _ = dictVerdicts.insert(sRunId.to_owned(), json!(sVerdict));
        let _ = dictMatched.insert(sRunId.to_owned(), json!(setMatched));
        bAnyMatch |= sVerdict == "match";
        if sVerdict == "unknown" { setUnchecked.append(&mut setUnknown); }
        let dFinished = fdReadTime(dictRun)?;
        if sVerdict == "drift" && optionaltNewestChange.as_ref().is_none_or(|(dNewest, _)| dFinished > *dNewest) {
            optionaltNewestChange = Some((dFinished, setChanged));
        }
    }
    let setChanged = optionaltNewestChange.filter(|_| !bAnyMatch).map(|(_, setChanged)| setChanged).unwrap_or_default();
    if !setChanged.is_empty() { setUnchecked.clear(); }
    Ok(json!({"listDrifted":setChanged, "listUnknown":setUnchecked, "dictRunVerdicts":dictVerdicts, "dictMatchedPathsByRun":dictMatched}))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fjsonRun(dFinished: f64, jsonOutputs: &Value) -> Value { json!({"fTimestamp":dFinished, "dictOutputHashes":jsonOutputs}) }

    fn fjsonJudge(jsonRuns: &Value, jsonMeasured: &Value) -> Value {
        let jsonResult = fjsonJudgeRecordedFiles(&json!({"dictRuns":jsonRuns}), &serde_json::from_value(jsonMeasured.clone()).unwrap()).unwrap();
        json!([jsonResult["listDrifted"], jsonResult["listUnknown"], jsonResult["dictRunVerdicts"]])
    }

    #[test]
    fn fnCallAFileChangedOnlyOnEvidence() {
        for (jsonRecorded, jsonMeasured, sVerdict, jsonMatched) in [
            (json!({"a":"1"}), json!({"a":"1"}), "match", json!(["a"])), (json!({"a":"1"}), json!({"a":"2"}), "drift", json!([])),
            (json!({"a":"1"}), json!({"a":null}), "drift", json!([])), (json!({"a":"1"}), json!({}), "unknown", json!([])),
            (json!({"a":"1"}), json!({"a":""}), "unknown", json!([])), (json!({"a":""}), json!({"a":""}), "drift", json!([])),
            (json!({"a":"1", "b":"1"}), json!({"b":"1"}), "unknown", json!(["b"])), (json!({"a":"1", "b":"1"}), json!({"b":"2"}), "drift", json!([])),
            (json!({}), json!({"a":"1"}), "none", json!([])),
        ] {
            let jsonResult = fjsonJudgeRecordedFiles(&json!({"dictRuns":{"r":fjsonRun(1.0, &jsonRecorded)}}), &serde_json::from_value(jsonMeasured).unwrap()).unwrap();
            assert_eq!((&jsonResult["dictRunVerdicts"]["r"], &jsonResult["dictMatchedPathsByRun"]["r"]), (&json!(sVerdict), &jsonMatched), "{jsonRecorded}");
        }
        let jsonOld = json!({"dictOutputHashes":{"a":"1"}, "dictInputHashes":{"in":"1"}});
        let jsonResult = fjsonJudgeRecordedFiles(&jsonOld, &[("a".to_owned(), Some("1".to_owned())), ("in".to_owned(), Some("2".to_owned()))].into()).unwrap();
        assert_eq!((&jsonResult["listDrifted"], &jsonResult["dictRunVerdicts"]), (&json!(["in"]), &json!({"legacy":"drift"})));
        assert_eq!(fsetListRecordedPaths(&jsonOld).unwrap(), ["a".to_owned(), "in".to_owned()].into());
    }

    #[test]
    fn fnFoldTheRunsIntoOneVerdictForTheStep() {
        let (jsonFirst, jsonSecond) = (fjsonRun(20.0, &json!({"a":"1", "z":"1"})), fjsonRun(10.0, &json!({"b":"1", "c":"1"})));
        let jsonRuns = json!({"r1":jsonFirst, "r2":jsonSecond});
        for (jsonMeasured, jsonExpected) in [
            (json!({"a":"2", "z":"1", "b":"2"}), json!([["a"], [], {"r1":"drift", "r2":"drift"}])),
            (json!({"a":"2", "z":"1", "b":"1", "c":"1"}), json!([[], [], {"r1":"drift", "r2":"match"}])),
            (json!({"a":"1", "z":"1", "b":"1"}), json!([[], ["c"], {"r1":"match", "r2":"unknown"}])),
            (json!({"a":"2"}), json!([["a"], [], {"r1":"drift", "r2":"unknown"}])),
            (json!({}), json!([[], ["a", "b", "c", "z"], {"r1":"unknown", "r2":"unknown"}])),
        ] {
            assert_eq!(fjsonJudge(&jsonRuns, &jsonMeasured), jsonExpected, "{jsonMeasured}");
        }
    }

    #[test]
    fn fnRefuseHashesThatCannotBeRead() {
        for (jsonMarker, sReason) in [
            (json!([]), "Expected a test marker"), (json!({"dictRuns":{"r":7}}), "Expected an object for each test run"),
            (json!({"dictRuns":{"r":{"dictOutputHashes":[]}}}), "Expected an object in the marker's dictOutputHashes"),
            (json!({"dictRuns":{"r":{"dictInputHashes":{"a":7}}}}), "Expected text hashes in the marker's dictInputHashes"),
        ] {
            assert_eq!(fjsonJudgeRecordedFiles(&jsonMarker, &BTreeMap::new()).unwrap_err(), sReason);
            assert_eq!(fsetListRecordedPaths(&jsonMarker).unwrap_err(), sReason);
        }
    }
}
