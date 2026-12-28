//! What a person who is not the author records after rebuilding a project. It is evidence
//! of one attempt and never the author's own claim: vaibify gives such a run no way to
//! attest. A path outside the project and an address that holds a password are refused.
//! Free text, such as the output of a failed step, is kept as it came: whoever wrote it
//! must have removed secrets. Nothing here reads or writes a file.
#![forbid(unsafe_code)]

use serde_json::{json, Map, Value};
use crate::imageDeposit::fbIsBlank;
use crate::rerunGrading::{flistReadNames, flistRequire, fsRequireText};
use crate::stepRepoPaths::fsReadText;

const I_COULD_NOT_RUN: i64 = 4;
/// The only facts about the source that a report may hold.
const SA_SOURCE_FACTS: [&str; 10] = ["sKind", "sRepositoryName", "sResolvedCommit", "sRemoteUrl", "sWorkflowName", "sWorkflowPath", "sPinnedImageReference", "sRequiredArchitecture", "bDepositOnRecord", "sDepositVersionDoi"];
const S_CLONE_NOTE: &str = "recorded as a reproduction because the attestation was last committed by another identity";
const S_NO_ARCHITECTURE: &str = "the daemon's architecture was not obtained during this verification (the daemon did not answer, or the lane did not ask), so this record does not say which architecture ran the rerun";

/// What a report says beside the result of the rerun.
pub(crate) struct ReportFacts<'a> {
    pub(crate) sReportId: &'a str,
    pub(crate) sCreatedAt: &'a str,
    pub(crate) dDurationSeconds: f64,
    /// Which vaibify ran.
    pub(crate) jsonVaibify: &'a Value,
}

/// Read a field that is empty when it is missing: a list, or an object.
fn fjsonReadOr(jsonParent: &Value, sField: &str, jsonEmpty: Value) -> Result<Value, String> {
    let jsonFound = &jsonParent[sField];
    if jsonFound.is_null() { return Ok(jsonEmpty); }
    if jsonFound.is_array() != jsonEmpty.is_array() || jsonFound.is_object() != jsonEmpty.is_object() { return Err(format!("{sField} has the wrong type")); }
    Ok(jsonFound.clone())
}

/// Take the facts about the source that a report may hold, and only those.
fn fdictTakeSourceFacts(jsonSource: &Value) -> Result<Map<String, Value>, String> {
    let mut dictSource = Map::new();
    for sField in SA_SOURCE_FACTS {
        let _ = match &jsonSource[sField] {
            jsonFlag @ Value::Bool(_) if sField == "bDepositOnRecord" => dictSource.insert(sField.into(), jsonFlag.clone()),
            _ => dictSource.insert(sField.into(), json!(fsReadText(jsonSource, sField)?)),
        };
    }
    fnRefuseOutsidePath(fsReadText(jsonSource, "sWorkflowPath")?)?;
    fnRefusePrivateAddress(fsReadText(jsonSource, "sRemoteUrl")?)?;
    Ok(dictSource)
}

/// Refuse an address that is a place on this computer or may hold a user or a secret.
fn fnRefusePrivateAddress(sAddress: &str) -> Result<(), String> {
    let sPlace = sAddress.split_once("://").map_or(sAddress, |tParts| tParts.1);
    let bLocal = sPlace.starts_with(['/', '.', '~']) || sAddress.to_ascii_lowercase().starts_with("file:");
    let bNamesUser = sPlace.split('/').next().is_some_and(|sHost| sHost.contains('@'));
    if bLocal || bNamesUser || sAddress.contains(['?', '#']) { Err("the address of the source is private or may hold a secret".into()) } else { Ok(()) }
}

fn fnRefuseOutsidePath(sPath: &str) -> Result<(), String> {
    if sPath.starts_with('/') || sPath.split('/').any(|sPart| sPart == "..") { Err("a report may not name a path outside the project".into()) } else { Ok(()) }
}

/// Make the report of one rerun. `jsonSource` says what was rebuilt, `jsonAcquired` how its
/// image was obtained, and `jsonRecheck` whether that image is the deposited one. An error
/// means that the result does not say whether there was a verdict, or contradicts itself.
pub(crate) fn fjsonBuildReport(jsonResult: &Value, jsonSource: &Value, jsonAcquired: &Value, jsonRecheck: &Value, recordFacts: &ReportFacts) -> Result<Value, String> {
    let bAttempted = jsonResult["bRerunAttempted"].as_bool().ok_or("bRerunAttempted must be true or false")?;
    let sVerdict = if bAttempted { fsRequireText(jsonResult, "sVerdict")? } else { "no-verdict" };
    let iExit = if bAttempted { jsonResult["iAssessmentExitCode"].as_i64().ok_or("iAssessmentExitCode must be a whole number")? } else { I_COULD_NOT_RUN };
    let bReproduced = bAttempted && ["byte-identical", "comparisons-passed"].contains(&sVerdict);
    if bReproduced != (iExit == 0) || jsonResult["bPassed"] != bReproduced { return Err("the verdict, the exit code and bPassed disagree".into()); }
    let jsonGraded = if bAttempted { jsonResult.clone() } else { json!({}) };
    let jsonAssessment = if jsonGraded["dictAssessmentReport"].is_null() { Value::Null } else { fjsonReadOr(&jsonGraded, "dictAssessmentReport", json!({}))? };
    let dictSource = fdictTakeSourceFacts(jsonSource)?;
    let sResultDigest = fsReadText(jsonResult, "sManifestDigest")?;
    let jsonProvenance = &jsonResult["dictReproductionProvenance"];
    let mut jsonReport = json!({"sReportId":recordFacts.sReportId, "iSchemaVersion":4, "sVaibifyVersion":fsRequireText(recordFacts.jsonVaibify, "sDescribe")?, "dictVaibify":recordFacts.jsonVaibify, "sCreatedAtIso":recordFacts.sCreatedAt,
        "dictSource":dictSource, "sManifestDigest":if sResultDigest.is_empty() { fsReadText(jsonSource, "sManifestDigest")? } else { sResultDigest },
        "dictPlatform":{"sRequiredPlatform":fsReadText(jsonAcquired, "sRequiredPlatform")?, "sObtainedPlatform":fsReadText(jsonAcquired, "sObtainedPlatform")?, "sDaemonArchitecture":fsReadText(jsonAcquired, "sDaemonArchitecture")?, "bEmulated":!fbIsBlank(&jsonAcquired["bEmulated"])},
        "sObtainedFrom":fsReadText(jsonAcquired, "sObtainedFrom")?, "sImageReferenceRun":fsReadText(jsonAcquired, "sImageReference")?, "listAcquisitionAttempts":fjsonReadOr(jsonAcquired, "listAttempts", json!([]))?,
        "sVerdict":sVerdict, "iExitCode":iExit, "bRerunAttempted":bAttempted, "dictReproductionProvenance":if jsonProvenance.is_object() { jsonProvenance } else { &Value::Null }, "sReproducedManifestPath":null, "fDurationSeconds":recordFacts.dDurationSeconds,
        "dictAssessmentReport":jsonAssessment,
        "dictImageRecheck":{"sVerdict":if jsonRecheck.is_null() { "" } else { fsReadText(jsonRecheck, "sVerdict")? }, "sReason":if jsonRecheck.is_null() { "" } else { fsReadText(jsonRecheck, "sReason")? }, "bVacuous":!fbIsBlank(&jsonRecheck["bVacuous"])}});
    for sField in ["sVerdictRendered", "sTallyRendered", "sComparisonPolicy"] { jsonReport[sField] = json!(fsReadText(&jsonGraded, sField)?); }
    jsonReport["sShadowTeardown"] = json!(fsReadText(jsonResult, "sShadowTeardown")?);
    jsonReport["dictTally"] = fjsonReadOr(&jsonGraded, "dictTally", json!({}))?;
    for sField in ["iOutputHashesMatched", "iOutputHashesTotal", "iPinnedInputsUnchanged", "iPinnedInputsTotal"] { jsonReport[sField] = json!(jsonResult[sField].as_u64().ok_or_else(|| format!("{sField} must be a count"))?); }
    for sField in ["dictPreRerunClearing", "dictRerunFailure"] { jsonReport[sField] = fjsonReadOr(jsonResult, sField, json!({}))?; }
    for sField in ["listDivergedHashes", "listMatchedPaths", "listCarriedPaths", "listFileOutcomes"] { jsonReport[sField] = fjsonReadOr(jsonResult, sField, json!([]))?; }
    Ok(jsonReport)
}

/// Make the record that a verification leaves in a clone of another person's project,
/// instead of writing over the author's own record. `sRepositoryRoot` gives only its last
/// name. `jsonReproducedPath` is null if the rerun compared nothing.
pub(crate) fn fjsonBuildCloneRecord(jsonResult: &Value, jsonEnvironment: &Value, sWorkflowName: &str, sRepositoryRoot: &str, jsonReproducedPath: &Value, recordFacts: &ReportFacts) -> Result<Value, String> {
    let jsonProvenance = fjsonReadOr(jsonResult, "dictReproductionProvenance", json!({}))?;
    let jsonContainer = fjsonReadOr(jsonEnvironment, "dictContainer", json!({}))?;
    let jsonBaseline = fjsonReadOr(jsonResult, "dictBaselineEvidence", json!({}))?;
    let bBaselineKnown = jsonBaseline["bBaselineKnown"] == true;
    let (sCommit, jsonDiffering) = if bBaselineKnown { (fsRequireText(&jsonBaseline, "sResolvedCommit")?, json!(flistRequire(&jsonBaseline, "listPathsDifferingFromBaseline")?)) } else { ("", Value::Null) };
    if bBaselineKnown && sCommit.is_empty() { return Err("a known baseline must name its commit".into()); }
    fnRefuseOutsidePath(if jsonReproducedPath.is_null() { "" } else { jsonReproducedPath.as_str().ok_or("the path of the reproduced manifest must be text")? })?;
    let mut jsonRecheck = fjsonReadOr(jsonResult, "dictImageArchiveCheck", json!({}))?;
    jsonRecheck["bVacuous"] = json!(jsonRecheck["sVerdict"] == "vacuous");
    let jsonDeposit = if jsonContainer["dictImageArchive"].is_object() { jsonContainer["dictImageArchive"].clone() } else { json!({}) };
    let sPinned = match fsReadText(&jsonProvenance, "sImageDigestPinned")? { "" => fsReadText(&jsonContainer, "sImageDigest")?, sPinned => sPinned };
    let (sPlatform, sArchitecture) = (fsReadText(&jsonProvenance, "sPlatform")?, fsReadText(jsonResult, "sDaemonArchitecture")?);
    let jsonSource = json!({"sKind":"checkout", "sRepositoryName":sRepositoryRoot.trim_end_matches('/').rsplit('/').next().unwrap_or(""), "sResolvedCommit":sCommit, "sWorkflowName":sWorkflowName,
        "sWorkflowPath":fsReadText(jsonResult, "sWorkflowRelativePath")?, "sPinnedImageReference":sPinned, "sRequiredArchitecture":fsReadText(&jsonContainer, "sArchitecture")?, "bDepositOnRecord":!fbIsBlank(&jsonDeposit), "sDepositVersionDoi":fsReadText(&jsonDeposit, "sVersionDoi")?});
    let jsonAcquired = json!({"sRequiredPlatform":sPlatform, "sObtainedPlatform":sPlatform, "sDaemonArchitecture":sArchitecture, "bEmulated":!fbIsBlank(&jsonProvenance["bEmulated"]), "sObtainedFrom":fsReadText(&jsonProvenance, "sObtainedFrom")?, "sImageReference":fsReadText(&jsonProvenance, "sImageReference")?});
    let mut jsonRecord = fjsonBuildReport(jsonResult, &jsonSource, &jsonAcquired, &jsonRecheck, recordFacts)?;
    if sArchitecture.is_empty() { jsonRecord["dictPlatform"]["sDaemonArchitectureUnknownReason"] = json!(S_NO_ARCHITECTURE); }
    for sField in ["sWorkflowRelativePath", "sWorkflowDigest"] { jsonRecord[sField] = json!(fsReadText(jsonResult, sField)?); }
    jsonRecord["listPathsDifferingFromBaseline"] = jsonDiffering;
    jsonRecord["bBaselineKnown"] = json!(bBaselineKnown);
    jsonRecord["sReproducedManifestPath"] = jsonReproducedPath.clone();
    jsonRecord["sRecordedNote"] = json!(S_CLONE_NOTE);
    Ok(jsonRecord)
}

/// Say in one line how a report ended. One from before version 4 compared bytes alone,
/// and still reads as what it said then.
pub(crate) fn fsRenderVerdict(jsonReport: &Value) -> Result<String, String> {
    let (sVerdict, sRendered) = (fsReadText(jsonReport, "sVerdict")?, fsReadText(jsonReport, "sVerdictRendered")?);
    let jsonPlatform = fjsonReadOr(jsonReport, "dictPlatform", json!({}))?;
    let sWhere = if fbIsBlank(&jsonPlatform["bEmulated"]) { String::new() } else { format!("{} image on a {} host", fsReadText(&jsonPlatform, "sRequiredPlatform")?, fsReadText(&jsonPlatform, "sDaemonArchitecture")?) };
    let bReproduced = ["reproduced", "byte-identical", "comparisons-passed"].contains(&sVerdict);
    Ok(if !sRendered.is_empty() { if bReproduced && !sWhere.is_empty() { format!("{sRendered} (under emulation: {sWhere})") } else { sRendered.into() } }
    else if sVerdict == "reproduced" { if sWhere.is_empty() { "reproduced".into() } else { format!("reproduced under emulation ({sWhere})") } }
    else if sVerdict == "diverged" { "diverged".into() }
    else { format!("Could not run: {}", flistReadNames(jsonReport, "listDivergedHashes")?.first().unwrap_or(&"the rerun never started")) })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fjsonMakeResult() -> Value {
        json!({"bPassed":true, "bRerunAttempted":true, "sVerdict":"byte-identical", "sVerdictRendered":"Reproduced: every file byte-identical", "iAssessmentExitCode":0, "iOutputHashesMatched":1, "iOutputHashesTotal":1, "iPinnedInputsUnchanged":2, "iPinnedInputsTotal":2,
            "sManifestDigest":"sha256:ab", "sWorkflowRelativePath":"w.json", "sWorkflowDigest":"d", "dictBaselineEvidence":{"bBaselineKnown":true, "sResolvedCommit":"c0", "listPathsDifferingFromBaseline":["x"]},
            "dictReproductionProvenance":{"sPlatform":"linux/amd64", "bEmulated":true, "sObtainedFrom":"registry"}, "sDaemonArchitecture":"arm64"})
    }

    fn fjsonBuildClone(jsonResult: &Value) -> Result<Value, String> {
        fjsonBuildCloneRecord(jsonResult, &json!({"dictContainer":{"sImageDigest":"sha256:i", "dictImageArchive":{"sVersionDoi":"10.5281/zenodo.7"}}}), "W", "/srv/reader/project/", &Value::Null,
            &ReportFacts { sReportId: "r", sCreatedAt: "t", dDurationSeconds: 1.0, jsonVaibify: &json!({"sDescribe":"v1"}) })
    }

    #[test]
    fn fnRecordAnotherPersonsRunAsAReproduction() {
        let jsonRecord = fjsonBuildClone(&fjsonMakeResult()).unwrap();
        for (sPointer, jsonExpected) in [("/sVerdict", json!("byte-identical")), ("/iExitCode", json!(0)), ("/dictSource/sRepositoryName", json!("project")), ("/dictSource/sResolvedCommit", json!("c0")), ("/dictSource/sPinnedImageReference", json!("sha256:i")), ("/dictSource/sDepositVersionDoi", json!("10.5281/zenodo.7")),
            ("/bBaselineKnown", json!(true)), ("/listPathsDifferingFromBaseline", json!(["x"])), ("/sRecordedNote", json!(S_CLONE_NOTE)), ("/dictPlatform/bEmulated", json!(true))] { assert_eq!(jsonRecord.pointer(sPointer), Some(&jsonExpected), "{sPointer}"); }
        assert!(!jsonRecord.to_string().contains("/srv/reader"));
        assert_eq!(fsRenderVerdict(&jsonRecord).unwrap(), "Reproduced: every file byte-identical (under emulation: linux/amd64 image on a arm64 host)");
        let mut jsonUnknown = fjsonMakeResult();
        jsonUnknown["dictBaselineEvidence"] = Value::Null;
        jsonUnknown["sDaemonArchitecture"] = json!("");
        let jsonRecord = fjsonBuildClone(&jsonUnknown).unwrap();
        assert_eq!((&jsonRecord["bBaselineKnown"], &jsonRecord["listPathsDifferingFromBaseline"], &jsonRecord["dictPlatform"]["sDaemonArchitectureUnknownReason"]), (&json!(false), &Value::Null, &json!(S_NO_ARCHITECTURE)));
    }

    #[test]
    fn fnNeverGiveAVerdictThatWasNotReached() {
        let mut jsonUnrun = fjsonMakeResult();
        jsonUnrun["bRerunAttempted"] = json!(false);
        assert!(fjsonBuildClone(&jsonUnrun).is_err());
        jsonUnrun["bPassed"] = json!(false);
        jsonUnrun["listDivergedHashes"] = json!(["no space"]);
        let jsonRecord = fjsonBuildClone(&jsonUnrun).unwrap();
        assert_eq!((&jsonRecord["sVerdict"], &jsonRecord["iExitCode"], fsRenderVerdict(&jsonRecord).unwrap()), (&json!("no-verdict"), &json!(4), "Could not run: no space".into()));
        assert_eq!((&jsonRecord["sVerdictRendered"], &jsonRecord["dictAssessmentReport"]), (&json!(""), &Value::Null));
        for (sField, jsonDamaged) in [("bPassed", json!(false)), ("iAssessmentExitCode", json!(1)), ("sVerdict", json!("not-reproduced")), ("dictAssessmentReport", json!("r")), ("sWorkflowRelativePath", json!("/srv/reader/w.json")), ("sWorkflowRelativePath", json!("../w.json")), ("dictBaselineEvidence", json!({"bBaselineKnown":true, "sResolvedCommit":"", "listPathsDifferingFromBaseline":[]})), ("bRerunAttempted", Value::Null), ("sVerdict", Value::Null), ("iAssessmentExitCode", Value::Null), ("iOutputHashesTotal", json!("1")), ("listFileOutcomes", json!({})), ("dictBaselineEvidence", json!({"bBaselineKnown":true}))] {
            let mut jsonResult = fjsonMakeResult();
            jsonResult[sField] = jsonDamaged;
            assert!(fjsonBuildClone(&jsonResult).is_err(), "{sField}");
        }
        for (sAddress, bExpected) in [("", true), ("https://example.org/a@b", true), ("example.org:a/b", true), ("https://me:secret@example.org/a", false), ("git@example.org:a/b", false), ("/srv/project", false), ("../project", false), ("FILE:///srv/project", false), ("file:srv", false), ("FILE:srv", false), ("~/project", false), ("https://example.org/a?token=x", false), ("https://example.org/a#x", false)] {
            assert_eq!(fdictTakeSourceFacts(&json!({"sRemoteUrl":sAddress})).is_ok(), bExpected, "{sAddress}");
        }
        for (jsonSource, bExpected) in [(json!({"sKind":["a"]}), false), (json!({"bDepositOnRecord":true}), true), (json!({"sKind":true}), false), (json!([]), false)] {
            assert_eq!(fdictTakeSourceFacts(&jsonSource).is_ok(), bExpected, "{jsonSource}");
        }
    }

    #[test]
    fn fnReadOldAndNewVerdicts() {
        let jsonEmulated = json!({"bEmulated":true, "sRequiredPlatform":"p", "sDaemonArchitecture":"h"});
        for (jsonReport, sExpected) in [
            (json!({"sVerdict":"reproduced"}), "reproduced"), (json!({"sVerdict":"reproduced", "dictPlatform":jsonEmulated}), "reproduced under emulation (p image on a h host)"), (json!({"sVerdict":"diverged", "dictPlatform":jsonEmulated}), "diverged"),
            (json!({"sVerdict":"not-reproduced", "sVerdictRendered":"Not reproduced: a", "dictPlatform":jsonEmulated}), "Not reproduced: a"), (json!({"sVerdict":"no-verdict"}), "Could not run: the rerun never started"), (json!({}), "Could not run: the rerun never started"),
        ] { assert_eq!(fsRenderVerdict(&jsonReport).unwrap(), sExpected); }
    }
}
