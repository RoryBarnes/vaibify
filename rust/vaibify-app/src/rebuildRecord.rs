//! Whether the record of the last full rebuild still supports Level 3.
//! Only a passed rebuild of the present files, judged under the present rules,
//! counts. A field of the wrong type never does. This module also makes that record, and
//! brings an older one up to date without claiming what its checker never looked at.
#![forbid(unsafe_code)]

use serde_json::{json, Value};
use crate::rerunGrading::{fdictRequire, flistReadNames, flistRequire, fsRequireText};
use crate::stepRepoPaths::fsReadText;

const I_FIRST_ASSESSED_VERSION: u64 = 7;
const S_COMPARISON_RULES: &str = "comparison-v1";

/// Report whether a record names the manifest with this SHA-256, in hexadecimal.
fn fbNamesManifest(jsonRecord: &Value, sManifestHash: &str) -> bool {
    !sManifestHash.is_empty() && jsonRecord["sManifestDigestAtAttestation"].as_str().and_then(|sNamed| sNamed.strip_prefix("sha256:")) == Some(sManifestHash)
}

/// Report whether the project's own record is current. `jsonProfile` holds the
/// `sProfileId` and `dictRequested` that the project asks for now; null means
/// that it gives no valid answer, and then no record is current.
pub(crate) fn fbIsRebuildRecordCurrent(jsonRecord: &Value, jsonProfile: &Value, sManifestHash: &str) -> bool {
    let bPresentRules = jsonRecord["iSchemaVersion"].as_u64().is_some_and(|iVersion| iVersion >= I_FIRST_ASSESSED_VERSION)
        && matches!(jsonRecord["bHistorical"], Value::Null | Value::Bool(false)) && jsonRecord["sComparisonPolicy"] == S_COMPARISON_RULES;
    let bSameProfile = jsonProfile["sProfileId"].is_string() && ["sProfileId", "dictRequested"].iter().all(|sField| jsonRecord[*sField] == jsonProfile[*sField]);
    jsonRecord["sStatus"] == "passed" && bPresentRules && bSameProfile && fbNamesManifest(jsonRecord, sManifestHash)
}

/// Say whether a record found in an archive covers the manifest in the same
/// archive, or why not. Null means that the archive holds no record; for a file
/// that exists but holds none, pass any other value that is not an object. The files
/// on this computer play no part, so a later local change cannot undo it.
pub(crate) fn fsJudgeArchivedRecord(jsonArchived: &Value, sArchivedManifestHash: &str) -> &'static str {
    match jsonArchived {
        Value::Null => "no-attestation-in-archive",
        Value::Object(_) if jsonArchived["sStatus"] != "passed" => "attestation-did-not-pass",
        Value::Object(_) if fbNamesManifest(jsonArchived, sArchivedManifestHash) => "covers",
        Value::Object(_) => "attestation-describes-other-manifest",
        _ => "attestation-unreadable",
    }
}

const I_RECORD_VERSION: u64 = 8;
/// What the checker's report adds to a record.
const SA_ASSESSMENT: [&str; 7] = ["dictAssessmentReport", "dictTally", "sComparisonPolicy", "sVerdict", "sVerdictRendered", "sProfileId", "dictRequested"];
/// What the version after each older one added. An old record gets null there, never an
/// empty value, because nobody looked.
const LIST_ADDED: [(u64, &[&str]); 7] = [
    (1, &["dictAiProvenance"]), (2, &["listCarriedPaths"]), (3, &["dictRerunFailure"]), (4, &["listFileOutcomes", "dictReproductionProvenance", "sReproducedManifestPath"]),
    (5, &["iPinnedInputsUnchanged", "iPinnedInputsTotal", "dictPreRerunClearing"]), (6, &SA_ASSESSMENT), (7, &["dictVaibify"]),
];

/// Bring an older record up to the present version. One made before version 7 compared
/// bytes alone, so it is marked as historical. A version that is not known stays as it is.
/// Nothing means that this is not a record.
pub(crate) fn foptionaljsonUpdateRecord(jsonRecord: &Value) -> Option<Value> {
    let mut jsonUpdated = Value::Object(jsonRecord.as_object()?.clone());
    let mut iVersion = jsonRecord.get("iSchemaVersion").map_or(Some(1), Value::as_u64);
    for (iFrom, saAdded) in LIST_ADDED {
        if iVersion != Some(iFrom) { continue; }
        for sField in saAdded { jsonUpdated[*sField] = Value::Null; }
        if iFrom + 1 == I_FIRST_ASSESSED_VERSION { jsonUpdated["bHistorical"] = json!(true); }
        iVersion = Some(iFrom + 1);
        jsonUpdated["iSchemaVersion"] = json!(iVersion);
    }
    Some(jsonUpdated)
}

/// What a record says beside the result of the rerun.
pub(crate) struct RecordFacts<'a> {
    /// The SHA-256 of the manifest that the files were compared with, after `sha256:`.
    pub(crate) sManifestDigest: &'a str,
    pub(crate) sImageDigest: &'a str,
    pub(crate) sTimestamp: &'a str,
    pub(crate) dDurationSeconds: f64,
    /// Where the hashes of the rerun were written. Null if there were none.
    pub(crate) jsonReproducedPath: &'a Value,
    pub(crate) jsonAiProvenance: &'a Value,
    pub(crate) jsonImageCheck: &'a Value,
    pub(crate) jsonVaibify: &'a Value,
}

/// Make the record of a finished rerun from its result. An error means that the rerun
/// gave no verdict, or that its result lacks what every record must say. Then nothing may
/// be recorded, and the last good record stays.
pub(crate) fn fjsonBuildRecord(jsonResult: &Value, recordFacts: &RecordFacts) -> Result<Value, String> {
    let bPassed = jsonResult["bPassed"].as_bool().ok_or("bPassed must be true or false")?;
    if jsonResult["bRerunAttempted"] != true { return Err("a rerun without a verdict is not recorded".into()); }
    for sField in ["listDivergedHashes", "listCarriedPaths", "listFileOutcomes"] { let _ = flistRequire(jsonResult, sField)?; }
    let _ = (flistReadNames(jsonResult, "listDivergedHashes")?, flistReadNames(jsonResult, "listCarriedPaths")?);
    for sField in ["dictRerunFailure", "dictPreRerunClearing"] { let _ = fdictRequire(jsonResult, sField)?; }
    let mut jsonRecord = json!({"iSchemaVersion":I_RECORD_VERSION, "sStatus":if bPassed { "passed" } else { "failed" }, "sManifestDigestAtAttestation":recordFacts.sManifestDigest, "sImageDigest":recordFacts.sImageDigest, "sAttestedAtUtc":recordFacts.sTimestamp,
        "fDurationSeconds":recordFacts.dDurationSeconds, "sReproducedManifestPath":recordFacts.jsonReproducedPath, "sRunLogPath":"", "dictAiProvenance":recordFacts.jsonAiProvenance, "dictImageArchiveCheck":recordFacts.jsonImageCheck, "bHistorical":false, "dictVaibify":recordFacts.jsonVaibify});
    for sField in ["iOutputHashesMatched", "iOutputHashesTotal", "iPinnedInputsUnchanged", "iPinnedInputsTotal"] {
        jsonRecord[sField] = json!(jsonResult[sField].as_u64().ok_or_else(|| format!("{sField} must be a count"))?);
    }
    for sField in ["dictPreRerunClearing", "listCarriedPaths", "dictRerunFailure", "listDivergedHashes", "listFileOutcomes", "dictReproductionProvenance"].into_iter().chain(SA_ASSESSMENT) { jsonRecord[sField] = jsonResult[sField].clone(); }
    Ok(jsonRecord)
}

/// Name the copy of a record that is kept for good: by its time, then by how it ended.
pub(crate) fn fsNameRecordCopy(jsonRecord: &Value) -> Result<String, String> {
    let sTimestamp = fsRequireText(jsonRecord, "sAttestedAtUtc")?.replace([':', '-'], "");
    let sStatus = fsReadText(jsonRecord, "sStatus")?;
    if [sTimestamp.as_str(), sStatus].iter().any(|sPart| sPart.is_empty() || !sPart.chars().all(|sCharacter| sCharacter.is_ascii_alphanumeric())) { return Err("A record needs a plain time and a status in its name".into()); }
    Ok(format!("{sTimestamp}_{sStatus}.json"))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn fjsonMakeRecord(sField: &str, jsonValue: Value) -> Value {
        let mut jsonRecord = json!({"iSchemaVersion":8, "sStatus":"passed", "sComparisonPolicy":"comparison-v1", "sProfileId":"p", "dictRequested":{"iThreads":1}, "sManifestDigestAtAttestation":"sha256:ab"});
        jsonRecord[sField] = jsonValue;
        jsonRecord
    }

    #[test]
    fn fnCountOnlyAPassedRebuildOfThePresentFiles() {
        let jsonProfile = json!({"sProfileId":"p", "dictRequested":{"iThreads":1}});
        for (sField, jsonValue, bExpected) in [
            ("unused", json!(1), true), ("bHistorical", json!(false), true), ("iSchemaVersion", json!(7), true), ("iSchemaVersion", json!(6), false), ("iSchemaVersion", Value::Null, false), ("iSchemaVersion", json!("8"), false),
            ("bHistorical", json!(true), false), ("bHistorical", json!("no"), false), ("sComparisonPolicy", json!("comparison-v0"), false), ("sStatus", json!("failed"), false), ("sStatus", json!(true), false),
            ("sProfileId", json!("q"), false), ("dictRequested", json!({"iThreads":2}), false), ("sManifestDigestAtAttestation", json!("sha256:cd"), false), ("sManifestDigestAtAttestation", json!("ab"), false),
        ] {
            assert_eq!(fbIsRebuildRecordCurrent(&fjsonMakeRecord(sField, jsonValue.clone()), &jsonProfile, "ab"), bExpected, "{sField} {jsonValue}");
        }
        assert!(!fbIsRebuildRecordCurrent(&fjsonMakeRecord("sManifestDigestAtAttestation", json!("sha256:")), &jsonProfile, ""));
        let mut jsonNoProfile = fjsonMakeRecord("sProfileId", Value::Null);
        jsonNoProfile["dictRequested"] = Value::Null;
        assert!(!fbIsRebuildRecordCurrent(&jsonNoProfile, &Value::Null, "ab"));
        assert!(!fbIsRebuildRecordCurrent(&Value::Null, &jsonProfile, "ab"));
    }

    #[test]
    fn fnJudgeAnArchivedRecordAgainstItsOwnArchive() {
        for (jsonArchived, sHash, sExpected) in [
            (fjsonMakeRecord("iSchemaVersion", json!(1)), "ab", "covers"), (fjsonMakeRecord("unused", json!(1)), "cd", "attestation-describes-other-manifest"), (fjsonMakeRecord("sManifestDigestAtAttestation", json!("sha256:")), "", "attestation-describes-other-manifest"),
            (fjsonMakeRecord("sStatus", json!("failed")), "ab", "attestation-did-not-pass"), (json!({}), "ab", "attestation-did-not-pass"), (json!([1]), "ab", "attestation-unreadable"), (Value::Null, "ab", "no-attestation-in-archive"),
        ] {
            assert_eq!(fsJudgeArchivedRecord(&jsonArchived, sHash), sExpected, "{jsonArchived}");
        }
    }

    fn fjsonBuild(jsonResult: &Value) -> Result<Value, String> {
        fjsonBuildRecord(jsonResult, &RecordFacts { sManifestDigest: "sha256:ab", sImageDigest: "i", sTimestamp: "2026-01-02T03:04:05Z", dDurationSeconds: 1.5, jsonReproducedPath: &json!("REPRODUCED.sha256"), jsonAiProvenance: &Value::Null, jsonImageCheck: &Value::Null, jsonVaibify: &json!({"sCommit":"c"}) })
    }

    #[test]
    fn fnRecordOnlyACompleteResult() {
        let mut jsonResult = json!({"bPassed":true, "bRerunAttempted":true, "iOutputHashesMatched":1, "iOutputHashesTotal":1, "iPinnedInputsUnchanged":2, "iPinnedInputsTotal":2, "listDivergedHashes":[], "listCarriedPaths":[], "listFileOutcomes":[{"sPath":"a"}],
            "dictRerunFailure":{}, "dictPreRerunClearing":{}, "sComparisonPolicy":"comparison-v1", "sProfileId":"p", "dictRequested":{"iThreads":1}});
        let jsonRecord = fjsonBuild(&jsonResult).unwrap();
        for (sField, jsonExpected) in [("sStatus", json!("passed")), ("iSchemaVersion", json!(8)), ("bHistorical", json!(false)), ("iPinnedInputsTotal", json!(2)), ("dictVaibify", json!({"sCommit":"c"})), ("listFileOutcomes", json!([{"sPath":"a"}])), ("sReproducedManifestPath", json!("REPRODUCED.sha256")), ("sVerdict", Value::Null)] {
            assert_eq!(jsonRecord[sField], jsonExpected, "{sField}");
        }
        assert!(fbIsRebuildRecordCurrent(&jsonRecord, &json!({"sProfileId":"p", "dictRequested":{"iThreads":1}}), "ab"));
        assert_eq!(fsNameRecordCopy(&jsonRecord).as_deref(), Ok("20260102T030405Z_passed.json"));
        for (sField, jsonDamaged) in [("bPassed", json!("yes")), ("bRerunAttempted", json!(false)), ("iOutputHashesTotal", json!(-1)), ("listFileOutcomes", Value::Null), ("listDivergedHashes", json!([1])), ("listCarriedPaths", Value::Null), ("dictRerunFailure", Value::Null), ("dictPreRerunClearing", json!([]))] {
            let mut jsonBroken = jsonResult.clone();
            jsonBroken[sField] = jsonDamaged;
            assert!(fjsonBuild(&jsonBroken).is_err(), "{sField}");
        }
        jsonResult["bPassed"] = json!(false);
        assert_eq!(fjsonBuild(&jsonResult).unwrap()["sStatus"], "failed");
        for (sTimestamp, sStatus) in [("../x", "passed"), ("", "passed"), ("2026", "a/b"), ("2026", "")] { assert!(fsNameRecordCopy(&json!({"sAttestedAtUtc":sTimestamp, "sStatus":sStatus})).is_err(), "{sTimestamp} {sStatus}"); }
    }

    #[test]
    fn fnBringAnOldRecordUpToDate() {
        let jsonUpdated = foptionaljsonUpdateRecord(&json!({"sStatus":"passed", "sVerdict":"made up", "sComparisonPolicy":"comparison-v1"})).unwrap();
        for (sField, jsonExpected) in [("iSchemaVersion", json!(8)), ("sStatus", json!("passed")), ("bHistorical", json!(true)), ("sVerdict", Value::Null), ("sComparisonPolicy", Value::Null)] { assert_eq!(jsonUpdated[sField], jsonExpected, "{sField}"); }
        for sField in ["listCarriedPaths", "dictRerunFailure", "listFileOutcomes", "iPinnedInputsTotal", "dictVaibify"] { assert!(jsonUpdated.get(sField).is_some_and(Value::is_null), "{sField}"); }
        let jsonAssessed = foptionaljsonUpdateRecord(&json!({"iSchemaVersion":7, "sVerdict":"kept"})).unwrap();
        assert_eq!((&jsonAssessed["sVerdict"], jsonAssessed.get("bHistorical")), (&json!("kept"), None));
        for jsonSame in [json!({"iSchemaVersion":8, "a":1}), json!({"iSchemaVersion":99}), json!({"iSchemaVersion":"1"})] { assert_eq!(foptionaljsonUpdateRecord(&jsonSame), Some(jsonSame.clone())); }
        assert_eq!(foptionaljsonUpdateRecord(&json!([1])), None);
    }
}
