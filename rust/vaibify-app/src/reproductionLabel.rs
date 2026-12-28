//! Whether the dashboard may say "Reproduced" beside a project's name. An author earns it
//! with their own current rebuild record. A reader of another person's project earns it
//! with their newest record that has a verdict, and only while every file is still what
//! that rerun saw. Evidence that could not be read is neither a yes nor a no.
#![forbid(unsafe_code)]

use std::collections::BTreeMap;
use serde_json::{json, Value};
use crate::imageDeposit::fbIsBlank;
use crate::levelThreeBlockers::flistParseManifest;
use crate::publishedEnvelope::foptionaliReadMoment;
use crate::rebuildRecord::fbIsRebuildRecordCurrent;
use crate::reproductionReport::fsRenderVerdict;
use crate::rerunGrading::{flistReadNames, flistRequire};
use crate::stepRepoPaths::fsReadText;

const S_MANIFEST: &str = "MANIFEST.sha256";
const SA_REPRODUCED: [&str; 3] = ["reproduced", "byte-identical", "comparisons-passed"];
const SA_NOT_REPRODUCED: [&str; 4] = ["diverged", "not-reproduced", "insufficient-evidence", "inputs-changed"];

/// What one look at the project found.
pub(crate) struct LabelEvidence<'a> {
    /// Whose manifest it is, from git: "own", "foreign" or "undetermined".
    pub(crate) sOwner: &'a str,
    /// The author's rebuild record, brought up to date. Null if there is none.
    pub(crate) jsonRebuild: &'a Value,
    /// The profile that the project asks for now, or why it asks for none.
    pub(crate) resultProfile: Result<&'a Value, &'a str>,
    /// Every reproduction record by its file name. Nothing if they could not all be read.
    pub(crate) optionaldictRecords: Option<&'a BTreeMap<String, String>>,
    pub(crate) optionalsManifest: Option<&'a str>,
    /// The present hash of each file. One that is missing, is reached through a link or lies
    /// outside the project is left out.
    pub(crate) dictLive: &'a BTreeMap<String, String>,
    /// The last attempt that gave no verdict. Null if there is none.
    pub(crate) jsonLastUnrun: &'a Value,
}

fn fjsonMakeLabel(sState: &str, sReason: &str) -> Value {
    json!({"bShow":false, "sState":sState, "sReason":sReason, "bEmulated":false, "sPlatform":"", "sRecordedIso":"", "sLatestAttemptIso":"", "sLatestAttemptVerdict":"", "sVerdictRendered":""})
}

/// Show the label, and name an attempt without a verdict that came later. Such an attempt
/// established nothing, so the label stays.
fn fjsonShowLabel(jsonLastUnrun: &Value, sRecorded: &str, jsonPlatform: &Value, sPlatformField: &str, sRendered: &str) -> Result<Value, String> {
    let mut jsonLabel = fjsonMakeLabel("reproduced", "");
    jsonLabel["bShow"] = json!(true);
    jsonLabel["sRecordedIso"] = json!(sRecorded);
    jsonLabel["sVerdictRendered"] = json!(sRendered);
    if jsonPlatform.is_object() {
        jsonLabel["bEmulated"] = json!(!fbIsBlank(&jsonPlatform["bEmulated"]));
        jsonLabel["sPlatform"] = json!(fsReadText(jsonPlatform, sPlatformField)?);
    }
    if fbIsBlank(jsonLastUnrun) { return Ok(jsonLabel); }
    let sAttempt = fsReadText(jsonLastUnrun, "sRecordedIso")?;
    let bLater = match (foptionaliReadMoment(sAttempt), foptionaliReadMoment(sRecorded)) { (Some(iAttempt), Some(iRecorded)) => iAttempt > iRecorded, _ => sAttempt > sRecorded };
    if bLater {
        jsonLabel["sLatestAttemptIso"] = json!(sAttempt);
        jsonLabel["sLatestAttemptVerdict"] = json!("no-verdict");
        jsonLabel["sReason"] = json!(flistReadNames(jsonLastUnrun, "listReasons")?.first().unwrap_or(&""));
    }
    Ok(jsonLabel)
}

fn fjsonLabelAuthor(recordEvidence: &LabelEvidence) -> Result<Value, String> {
    let jsonRebuild = recordEvidence.jsonRebuild;
    let sManifestHash = recordEvidence.dictLive.get(S_MANIFEST).map_or("", String::as_str);
    if recordEvidence.resultProfile.is_ok_and(|jsonProfile| fbIsRebuildRecordCurrent(jsonRebuild, jsonProfile, sManifestHash)) {
        return fjsonShowLabel(recordEvidence.jsonLastUnrun, fsReadText(jsonRebuild, "sAttestedAtUtc")?, &jsonRebuild["dictReproductionProvenance"], "sPlatform", fsReadText(jsonRebuild, "sVerdictRendered")?);
    }
    if !jsonRebuild.is_object() { return Ok(fjsonMakeLabel("absent", "no Level 3 attestation is on file")); }
    if jsonRebuild["sStatus"] != "passed" { return Ok(fjsonMakeLabel("diverged", "the latest Level 3 verification did not reproduce the manifest")); }
    let bPresentCheck = fbIsBlank(&jsonRebuild["bHistorical"]) && jsonRebuild["iSchemaVersion"].as_u64().is_some_and(|iVersion| iVersion >= 7) && jsonRebuild["sComparisonPolicy"] == "comparison-v1";
    if !bPresentCheck { return Ok(fjsonMakeLabel("evidence-changed", "the Level 3 attestation is from the previous check, which the current Level 3 requirement does not accept")); }
    let sReason = match recordEvidence.resultProfile {
        Err(sProblem) => sProblem.to_string(),
        Ok(jsonProfile) if ["sProfileId", "dictRequested"].iter().all(|sField| jsonRebuild[*sField] == jsonProfile[*sField]) => "the Level 3 attestation does not cover the current manifest".into(),
        Ok(jsonProfile) => format!("the last rebuild ran under the execution profile {}, and this project now asks for {}; regenerate the reproducibility envelope, then run the verification again",
            match fsReadText(jsonRebuild, "sProfileId")? { "" => "(none recorded)", sRan => sRan }, fsReadText(jsonProfile, "sProfileId")?),
    };
    Ok(fjsonMakeLabel("evidence-changed", &sReason))
}

/// Say why the files are no longer what the rerun saw. Empty if they still are.
fn fsFindChange(recordEvidence: &LabelEvidence, jsonRecord: &Value) -> Result<String, String> {
    let fbIsLive = |sPath: &str, sHash: &str| !sHash.is_empty() && recordEvidence.dictLive.get(sPath).is_some_and(|sLive| sLive == sHash);
    let sGraded = fsReadText(jsonRecord, "sManifestDigest")?;
    if !fbIsLive(S_MANIFEST, sGraded.strip_prefix("sha256:").unwrap_or(sGraded)) { return Ok("MANIFEST.sha256 is not the manifest the reproduction graded".into()); }
    if !fbIsLive(fsReadText(jsonRecord, "sWorkflowRelativePath")?, fsReadText(jsonRecord, "sWorkflowDigest")?) { return Ok("the workflow file is not the one the reproduction ran".into()); }
    let Some(Ok(listEntries)) = recordEvidence.optionalsManifest.map(flistParseManifest) else { return Ok("the manifest could not be read to compare its entries".into()); };
    let mut dictSeen = BTreeMap::new();
    for jsonFile in flistRequire(jsonRecord, "listFileOutcomes")? { let _ = dictSeen.insert(fsReadText(jsonFile, "sPath")?, fsReadText(jsonFile, "sObserved")?); }
    let optionaltMoved = listEntries.iter().find(|tEntry| !fbIsLive(&tEntry.0, dictSeen.get(tEntry.0.as_str()).copied().unwrap_or("")));
    Ok(optionaltMoved.map_or_else(String::new, |tEntry| format!("{} is not what the reproduction observed", tEntry.0)))
}

fn fjsonLabelReader(recordEvidence: &LabelEvidence, sWorkflowPath: &str) -> Result<Value, String> {
    let dictRecords = recordEvidence.optionaldictRecords.ok_or("the reproduction records or the manifest could not be read")?;
    let mut optionaljsonNewest = None;
    for sText in dictRecords.values().rev() {
        let jsonRecord = serde_json::from_str::<Value>(sText).ok().filter(Value::is_object).ok_or("a reproduction record could not be parsed")?;
        let sVerdict = fsReadText(&jsonRecord, "sVerdict")?;
        let bDecides = SA_REPRODUCED.contains(&sVerdict) || SA_NOT_REPRODUCED.contains(&sVerdict);
        if optionaljsonNewest.is_none() && bDecides && !sWorkflowPath.is_empty() && jsonRecord["sWorkflowRelativePath"] == sWorkflowPath { optionaljsonNewest = Some(jsonRecord); }
    }
    let Some(jsonNewest) = optionaljsonNewest else { return Ok(fjsonMakeLabel("absent", "")); };
    if !jsonNewest["dictPlatform"].is_null() && !jsonNewest["dictPlatform"].is_object() { return Err("the newest reproduction record does not say where it ran".into()); }
    let sRendered = if fsReadText(&jsonNewest, "sVerdictRendered")?.is_empty() { String::new() } else { fsRenderVerdict(&jsonNewest)? };
    if SA_NOT_REPRODUCED.contains(&fsReadText(&jsonNewest, "sVerdict")?) { return Ok(fjsonMakeLabel("diverged", if sRendered.is_empty() { "the newest reproduction did not match" } else { &sRendered })); }
    if recordEvidence.sOwner != "foreign" { return Err("git could not say whose manifest this is".into()); }
    let sChange = fsFindChange(recordEvidence, &jsonNewest)?;
    if !sChange.is_empty() { return Ok(fjsonMakeLabel("evidence-changed", &sChange)); }
    fjsonShowLabel(recordEvidence.jsonLastUnrun, fsReadText(&jsonNewest, "sCreatedAtIso")?, &jsonNewest["dictPlatform"], "sObtainedPlatform", &sRendered)
}

/// Decide the label for one workflow. A damaged record makes it unreadable, never shown.
pub(crate) fn fjsonDecideLabel(recordEvidence: &LabelEvidence, sWorkflowPath: &str) -> Value {
    let resultLabel = if recordEvidence.sOwner == "own" { fjsonLabelAuthor(recordEvidence) } else { fjsonLabelReader(recordEvidence, sWorkflowPath) };
    resultLabel.unwrap_or_else(|sProblem| fjsonMakeLabel("unreadable", &sProblem))
}

#[cfg(test)]
mod tests {
    use super::*;

    const S_HASH: &str = "aa";

    /// A project whose newest record says that everything was reproduced, and still holds.
    fn fjsonMakeRecord() -> Value {
        json!({"sVerdict":"byte-identical", "sVerdictRendered":"Reproduced: every file byte-identical", "sWorkflowRelativePath":"w.json", "sWorkflowDigest":"bb", "sManifestDigest":"sha256:aa",
            "sCreatedAtIso":"2026-10-01T00:00:00.000000+00:00", "dictPlatform":{"bEmulated":true, "sObtainedPlatform":"linux/amd64"}, "listFileOutcomes":[{"sPath":"a.csv", "sObserved":"cc"}]})
    }

    fn fjsonMakeRebuild() -> Value {
        json!({"sStatus":"passed", "iSchemaVersion":8, "sComparisonPolicy":"comparison-v1", "sProfileId":"speed-v1", "dictRequested":{}, "sManifestDigestAtAttestation":"sha256:aa",
            "sAttestedAtUtc":"2026-10-01T00:00:00Z", "sVerdictRendered":"Said then", "dictReproductionProvenance":{"sPlatform":"linux/arm64"}})
    }

    /// Decide the label after `fnChange` changed the sample project.
    fn fjsonDecideAfter(sOwner: &str, fnChange: impl Fn(&mut Value, &mut Value, &mut BTreeMap<String, String>, &mut Value)) -> Value {
        let (mut jsonRecord, mut jsonRebuild, mut jsonUnrun) = (fjsonMakeRecord(), fjsonMakeRebuild(), Value::Null);
        let mut dictLive = BTreeMap::from([(S_MANIFEST, S_HASH), ("w.json", "bb"), ("a.csv", "cc")].map(|tFile| (tFile.0.to_string(), tFile.1.to_string())));
        fnChange(&mut jsonRecord, &mut jsonRebuild, &mut dictLive, &mut jsonUnrun);
        let dictRecords = BTreeMap::from([("2".to_string(), jsonRecord.to_string())]);
        fjsonDecideLabel(&LabelEvidence { sOwner, jsonRebuild: &jsonRebuild, resultProfile: Ok(&json!({"sProfileId":"speed-v1", "dictRequested":{}})), optionaldictRecords: Some(&dictRecords),
            optionalsManifest: Some("cc  a.csv\n"), dictLive: &dictLive, jsonLastUnrun: &jsonUnrun }, "w.json")
    }

    #[test]
    fn fnShowOnlyWhatStillHolds() {
        let jsonShown = fjsonDecideAfter("foreign", |_, _, _, _| {});
        assert_eq!((&jsonShown["bShow"], &jsonShown["sState"], &jsonShown["bEmulated"], &jsonShown["sPlatform"]), (&json!(true), &json!("reproduced"), &json!(true), &json!("linux/amd64")));
        for (sPointer, jsonValue, sState) in [("/sVerdict", json!("not-reproduced"), "diverged"), ("/sVerdict", json!("no-verdict"), "absent"), ("/sWorkflowRelativePath", json!("other.json"), "absent"), ("/sManifestDigest", json!("sha256:zz"), "evidence-changed"),
            ("/sManifestDigest", json!(""), "evidence-changed"), ("/sWorkflowDigest", json!("zz"), "evidence-changed"), ("/listFileOutcomes/0/sObserved", json!("zz"), "evidence-changed"), ("/listFileOutcomes", json!([]), "evidence-changed"), ("/listFileOutcomes", Value::Null, "unreadable"), ("/sVerdictRendered", json!(1), "unreadable")] {
            let jsonLabel = fjsonDecideAfter("foreign", |jsonRecord, _, _, _| *jsonRecord.pointer_mut(sPointer).unwrap() = jsonValue.clone());
            assert_eq!((&jsonLabel["bShow"], jsonLabel["sState"].as_str().unwrap()), (&json!(false), sState), "{sPointer} {jsonValue}");
        }
        assert_eq!(fjsonDecideAfter("foreign", |jsonRecord, _, _, _| { jsonRecord["sVerdictRendered"] = Value::Null; jsonRecord["sVerdict"] = json!("reproduced"); jsonRecord["dictPlatform"] = json!("arm"); })["sState"], "unreadable");
        for sPath in [S_MANIFEST, "w.json", "a.csv"] {
            assert_eq!(fjsonDecideAfter("foreign", |_, _, dictLive, _| { let _ = dictLive.remove(sPath); })["sState"], "evidence-changed", "{sPath}");
        }
        assert_eq!(fjsonDecideAfter("undetermined", |_, _, _, _| {})["sState"], "unreadable");
    }

    #[test]
    fn fnReadTheNewestDecisiveRecord() {
        let (mut jsonOlder, mut jsonNewer) = (fjsonMakeRecord(), fjsonMakeRecord());
        jsonOlder["sVerdict"] = json!("diverged");
        jsonNewer["sVerdict"] = json!("no-verdict");
        let dictLive = BTreeMap::from([(S_MANIFEST.to_string(), S_HASH.to_string()), ("w.json".to_string(), "bb".to_string())]);
        let fjsonRead = |optionaldictRecords: Option<&BTreeMap<String, String>>, optionalsManifest: Option<&str>| fjsonDecideLabel(&LabelEvidence { sOwner: "foreign", jsonRebuild: &fjsonMakeRebuild(),
            resultProfile: Err("none"), optionaldictRecords, optionalsManifest, dictLive: &dictLive, jsonLastUnrun: &Value::Null }, "w.json");
        let mut dictRecords = BTreeMap::from([("1".to_string(), jsonOlder.to_string()), ("3".to_string(), jsonNewer.to_string())]);
        assert_eq!(fjsonRead(Some(&dictRecords), Some(""))["sState"], "diverged");
        let _ = dictRecords.insert("2".into(), fjsonMakeRecord().to_string());
        assert_eq!(fjsonRead(Some(&dictRecords), Some(""))["bShow"], true);
        assert_eq!(fjsonRead(Some(&dictRecords), None)["sState"], "evidence-changed");
        assert_eq!(fjsonRead(None, Some(""))["sState"], "unreadable");
        jsonNewer["sVerdict"] = json!(1);
        let _ = dictRecords.insert("4".into(), jsonNewer.to_string());
        assert_eq!(fjsonRead(Some(&dictRecords), Some(""))["sState"], "unreadable");
        let _ = dictRecords.remove("4");
        let _ = dictRecords.insert("0".into(), "[]".into());
        assert_eq!(fjsonRead(Some(&dictRecords), Some(""))["sState"], "unreadable");
    }

    #[test]
    fn fnJudgeAnAuthorByTheirOwnRecord() {
        let jsonShown = fjsonDecideAfter("own", |jsonRecord, _, _, _| *jsonRecord = json!([]));
        assert_eq!((&jsonShown["bShow"], &jsonShown["sPlatform"], &jsonShown["sVerdictRendered"]), (&json!(true), &json!("linux/arm64"), &json!("Said then")));
        for (sField, jsonValue, sState, sReason) in [("sStatus", json!("failed"), "diverged", "did not reproduce"), ("bHistorical", json!(true), "evidence-changed", "previous check"), ("iSchemaVersion", json!(6), "evidence-changed", "previous check"),
            ("sComparisonPolicy", json!("comparison-v0"), "evidence-changed", "previous check"), ("sProfileId", json!("across-v1"), "evidence-changed", "ran under the execution profile across-v1"), ("sManifestDigestAtAttestation", json!("sha256:zz"), "evidence-changed", "current manifest")] {
            let jsonLabel = fjsonDecideAfter("own", |_, jsonRebuild, _, _| jsonRebuild[sField] = jsonValue.clone());
            assert_eq!((&jsonLabel["bShow"], jsonLabel["sState"].as_str().unwrap()), (&json!(false), sState), "{sField}");
            assert!(jsonLabel["sReason"].as_str().unwrap().contains(sReason), "{sField}");
        }
        assert_eq!(fjsonDecideAfter("own", |_, jsonRebuild, _, _| *jsonRebuild = Value::Null)["sState"], "absent");
        let fjsonRefuse = |sOwner: &str, sPath: &str| {
            let mut jsonNameless = fjsonMakeRecord();
            jsonNameless["sWorkflowRelativePath"] = json!("");
            let dictLive = BTreeMap::from([(S_MANIFEST.to_string(), S_HASH.to_string()), (String::new(), "bb".to_string())]);
            fjsonDecideLabel(&LabelEvidence { sOwner, jsonRebuild: &fjsonMakeRebuild(), resultProfile: Err("no such profile"), optionaldictRecords: Some(&BTreeMap::from([("1".to_string(), jsonNameless.to_string())])),
                optionalsManifest: Some(""), dictLive: &dictLive, jsonLastUnrun: &Value::Null }, sPath)
        };
        assert_eq!((&fjsonRefuse("own", "w.json")["sState"], &fjsonRefuse("own", "w.json")["sReason"]), (&json!("evidence-changed"), &json!("no such profile")));
        assert_eq!(fjsonRefuse("foreign", "")["sState"], "absent");
    }

    #[test]
    fn fnNameOnlyALaterAttempt() {
        for (sAttempt, bNamed) in [("2026-10-01T00:00:00.500000+00:00", true), ("2026-09-30T23:59:59.900000+00:00", false), ("2026-10-01T00:00:00+00:00", false), ("2026-10-01T01:00:00+02:00", false)] {
            for sOwner in ["own", "foreign"] {
                let jsonLabel = fjsonDecideAfter(sOwner, |_, _, _, jsonUnrun| *jsonUnrun = json!({"sRecordedIso":sAttempt, "listReasons":["no space", "x"]}));
                assert_eq!(jsonLabel["bShow"], true);
                assert_eq!((jsonLabel["sLatestAttemptIso"] == sAttempt, jsonLabel["sReason"] == "no space", jsonLabel["sLatestAttemptVerdict"] == "no-verdict"), (bNamed, bNamed, bNamed), "{sOwner} {sAttempt}");
            }
        }
    }
}
