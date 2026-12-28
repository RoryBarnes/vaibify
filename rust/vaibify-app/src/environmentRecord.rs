//! What a project records about the environment that made its results
//! (`.vaibify/environment.json`), and the order in which the three reproducibility files are
//! written. The caller measures, reads and writes.
#![forbid(unsafe_code)]

use serde_json::{json, Value};
use crate::environmentCapture::{fbDescribesSame, fjsonCarryDeposit, foptionalsReadVersion};
use crate::imageDeposit::fbIsBlank;

/// The parts that every record has, for a project in a container or on the computer itself.
const LIST_MEASURED: [&str; 4] = ["dictSystemTools", "iSourceDateEpoch", "dictExecutionProfile", "dictOutputProvenance"];
const LIST_ARCHIVES: [&str; 3] = ["dictImageArchive", "dictSupersededImageArchive", "dictImageArchiveLineage"];
const S_FILE: &str = ".vaibify/environment.json";
const S_DELETING: &str = "if no image was ever archived";

/// Describe the tools of a container from what `python`, `gcc --version` and the system's own
/// description printed. A tool that could not be asked is null.
pub(crate) fn fjsonDescribeTools(optionalsPython: Option<&str>, optionalsCompiler: Option<&str>, optionalsSystem: Option<&str>) -> Value {
    json!({"sPython":optionalsPython.and_then(foptionalsReadVersion), "sGcc":optionalsCompiler.and_then(foptionalsReadVersion), "sLibc":null, "sOsRelease":optionalsSystem})
}

/// Describe one program that the project uses. `optionaltAnswer` is what it printed when asked for its
/// version, as output and error text, or nothing if it failed. Without a hash there is no version.
pub(crate) fn fjsonDescribeProgram(sPath: &str, sHash: &str, optionaltAnswer: Option<(&str, &str)>) -> Value {
    if sHash.is_empty() { return json!({"sBinaryPath":sPath, "sSha256":null, "sVersion":null}); }
    json!({"sBinaryPath":sPath, "sSha256":sHash, "sVersion":optionaltAnswer.and_then(|(sOutput, sError)| foptionalsReadVersion(sOutput).or_else(|| foptionalsReadVersion(sError)))})
}

/// Read a record that vaibify saved. `resultText` is nothing only if the file is known to be
/// missing, and an error if it could not be read. A damaged file is told from both, because
/// only there Git or deleting it helps. `sDeleting` says when it may be deleted.
pub(crate) fn fjsonReadSaved(resultText: Result<Option<&str>, String>, sFile: &str, sDeleting: &str) -> Result<Value, String> {
    let Some(sText) = resultText.map_err(|sError| format!("the present {sFile} could not be read ({sError}), so it was not changed. Try again."))? else { return Ok(Value::Null) };
    serde_json::from_str(sText).ok().filter(Value::is_object).ok_or_else(|| fsDescribeDamage(sFile, sDeleting))
}

pub(crate) fn fsDescribeDamage(sFile: &str, sDeleting: &str) -> String { format!("the present {sFile} is damaged, so it was not changed. Restore it from Git, or delete it {sDeleting}.") }

fn fbIsUnnamed(jsonImage: &Value) -> bool { ["sImageDigest", "sArchitecture"].iter().any(|sField| fbIsBlank(&jsonImage[*sField])) }

/// Describe the image now, with the record of its archive if the old entry holds one. One image
/// can have two names, its ID and its name in a registry, so `saNames` holds all that it has
/// now; it keeps the name under which it was archived. Only another image that is known may
/// replace the record; a question that Docker did not answer may not. An image loaded from the
/// archive file has no name of a registry, so one archived under such a name counts as another.
fn fjsonCarryImage(jsonOld: &Value, jsonImage: &Value, saNames: &[&str]) -> Result<Value, String> {
    if LIST_ARCHIVES[..2].iter().all(|sField| jsonOld[*sField].is_null()) { return Ok(fjsonCarryDeposit(jsonOld, jsonImage)); }
    if fbIsUnnamed(jsonImage) {
        let sReason = if fbIsBlank(&jsonImage["sUnpinnedReason"]) { "Try again while the container runs." } else { jsonImage["sUnpinnedReason"].as_str().unwrap_or_default() };
        return Err(format!("Docker did not say which image this is or for which kind of processor, so the present {S_FILE}, which records an archived image, was not changed. {sReason}"));
    }
    // The entry can have been written for a newer image while the older one was being archived.
    let jsonArchived = if fbIsUnnamed(&jsonOld["dictImageArchive"]) { jsonOld } else { &jsonOld["dictImageArchive"] };
    if fbIsUnnamed(jsonArchived) { return Err(format!("the present {S_FILE} records an archived image but does not say which image it is, so it was not changed. Restore it from Git, or note the DOI and remove `dictContainer` from the file.")); }
    let (mut jsonBefore, mut jsonNow) = (jsonOld.clone(), jsonImage.clone());
    let bSameImage = jsonArchived["sArchitecture"] == jsonImage["sArchitecture"] && (jsonArchived["sImageDigest"] == jsonImage["sImageDigest"] || saNames.iter().any(|sName| jsonArchived["sImageDigest"] == *sName));
    if bSameImage { jsonNow["sImageDigest"] = jsonArchived["sImageDigest"].clone(); }
    for sField in ["sImageDigest", "sArchitecture"] { jsonBefore[sField] = jsonArchived[sField].clone(); }
    Ok(fjsonCarryDeposit(&jsonBefore, &jsonNow))
}

/// Compose the record. `optionaltImage` is the image now with all its names, or nothing for a
/// project that is registered as one without a container. `resultPrevious` is the text of the
/// file on disk, as in `fjsonReadSaved`. An error stops the caller, because the old record may
/// be the only one that says where the image is archived. Nothing means that the file is right
/// as it is.
pub(crate) fn foptionaljsonComposeRecord(jsonMeasured: &Value, optionaltImage: Option<(&Value, &[&str])>, resultPrevious: Result<Option<&str>, String>, listPrograms: &[Value], sNow: &str) -> Result<Option<Value>, String> {
    let jsonPrevious = fjsonReadSaved(resultPrevious, S_FILE, S_DELETING)?;
    let jsonOld = &jsonPrevious["dictContainer"];
    let fbIsNoObject = |jsonPart: &Value| !jsonPart.is_null() && !jsonPart.is_object();
    if fbIsNoObject(jsonOld) || LIST_ARCHIVES.iter().any(|sField| fbIsNoObject(&jsonOld[*sField])) { return Err(fsDescribeDamage(S_FILE, S_DELETING)); }
    let mut jsonRecord = json!({"sTimestamp":sNow, "sSchemaVersion":"1"});
    for sPart in LIST_MEASURED {
        if jsonMeasured[sPart].is_null() { return Err(format!("{sPart} was not measured")); }
        jsonRecord[sPart] = jsonMeasured[sPart].clone();
    }
    match optionaltImage {
        Some((jsonImage, saNames)) => jsonRecord["dictContainer"] = fjsonCarryImage(jsonOld, jsonImage, saNames)?,
        None if LIST_ARCHIVES.iter().any(|sField| !jsonOld[*sField].is_null()) => {
            let sDoi = LIST_ARCHIVES.iter().find_map(|sField| jsonOld[*sField]["sVersionDoi"].as_str()).unwrap_or("without a DOI");
            return Err(format!("the present {S_FILE} records an archived image ({sDoi}), but this project has no container now, so it was not changed. If it runs without a container on purpose, note the DOI and remove `dictContainer` from the file."));
        }
        None => jsonRecord["sMode"] = json!("host"),
    }
    if !listPrograms.is_empty() { jsonRecord["dictHostBinaries"] = json!({"listBinaries":listPrograms}); }
    Ok((!fbDescribesSame(&jsonPrevious, &jsonRecord)).then_some(jsonRecord))
}

/// Write the three files and say for each whether it was written. The manifest comes last and
/// describes the other two as they are on disk. One that fails does not stop the others, so the
/// caller shows each failure beside the manifest's success.
pub(crate) fn fjsonWriteFiles(fnWriteLock: impl Fn() -> Result<(), String>, fnWriteRecord: impl Fn() -> Result<(), String>, fnWriteManifest: impl Fn() -> Result<(), String>) -> Value {
    let fjsonDescribe = |resultWritten: Result<(), String>| { let sReason = resultWritten.err(); json!({"bWritten":sReason.is_none(), "sSkipReason":sReason.unwrap_or_default()}) };
    let (jsonLock, jsonRecord) = (fjsonDescribe(fnWriteLock()), fjsonDescribe(fnWriteRecord()));
    json!({"MANIFEST.sha256":fjsonDescribe(fnWriteManifest()), "requirements.lock":jsonLock, ".vaibify/environment.json":jsonRecord})
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::RefCell;

    fn fjsonMeasure() -> Value { json!({"dictSystemTools":{"sGcc":"gcc 13"}, "iSourceDateEpoch":7, "dictExecutionProfile":{"sProfileId":"p"}, "dictOutputProvenance":{}}) }

    fn foptionaljsonCompose(jsonImage: &Value, saNames: &[&str], jsonPrevious: &Value) -> Result<Option<Value>, String> {
        let sPrevious = jsonPrevious.to_string();
        foptionaljsonComposeRecord(&fjsonMeasure(), Some((jsonImage, saNames)), Ok((!jsonPrevious.is_null()).then_some(sPrevious.as_str())), &[], "now")
    }

    #[test]
    fn fnKeepTheRecordOfTheArchivedImage() {
        let jsonImage = json!({"sImageDigest":"d", "sArchitecture":"amd64"});
        let jsonFirst = foptionaljsonCompose(&jsonImage, &[], &Value::Null).unwrap().unwrap();
        assert_eq!(jsonFirst, json!({"sTimestamp":"now", "sSchemaVersion":"1", "dictSystemTools":{"sGcc":"gcc 13"}, "iSourceDateEpoch":7, "dictExecutionProfile":{"sProfileId":"p"}, "dictOutputProvenance":{}, "dictContainer":jsonImage}));
        let jsonArchive = json!({"sVersionDoi":"10.5281/zenodo.7", "sImageDigest":"d", "sArchitecture":"amd64"});
        let mut jsonArchived = jsonFirst.clone();
        jsonArchived["dictContainer"]["dictImageArchive"] = jsonArchive.clone();
        jsonArchived["iSourceDateEpoch"] = json!(6);
        let jsonPushed = json!({"sImageDigest":"h.org/x@d2", "sArchitecture":"amd64"});
        for (jsonNow, saNames) in [(&jsonImage, vec![]), (&jsonPushed, vec!["h.org/x@d2", "d"])] {
            let jsonKept = foptionaljsonCompose(jsonNow, &saNames, &jsonArchived).unwrap().unwrap();
            assert_eq!((&jsonKept["dictContainer"]["sImageDigest"], &jsonKept["dictContainer"]["dictImageArchive"]), (&json!("d"), &jsonArchive));
        }
        for (jsonNow, saNames) in [(&jsonPushed, vec!["h.org/x@d2"]), (&json!({"sImageDigest":"h.org/x@d2", "sArchitecture":"arm64"}), vec!["h.org/x@d2", "d"])] {
            let jsonOther = foptionaljsonCompose(jsonNow, &saNames, &jsonArchived).unwrap().unwrap();
            assert_eq!((&jsonOther["dictContainer"]["sImageDigest"], jsonOther["dictContainer"].get("dictImageArchive")), (&jsonNow["sImageDigest"], None));
            assert_eq!(jsonOther["dictContainer"]["dictImageArchiveLineage"]["sVersionDoi"], "10.5281/zenodo.7");
        }
        // The entry names another image than the archive in it: the archive goes by its own name.
        let mut jsonMixed = jsonArchived.clone();
        jsonMixed["dictContainer"]["sImageDigest"] = json!("d3");
        assert_eq!(foptionaljsonCompose(&jsonImage, &[], &jsonMixed).unwrap().unwrap()["dictContainer"], jsonArchived["dictContainer"]);
        let jsonNewer = foptionaljsonCompose(&json!({"sImageDigest":"d3", "sArchitecture":"amd64"}), &[], &jsonMixed).unwrap().unwrap();
        assert_eq!((jsonNewer["dictContainer"].get("dictImageArchive"), &jsonNewer["dictContainer"]["dictImageArchiveLineage"]["sVersionDoi"]), (None, &json!("10.5281/zenodo.7")));
        let jsonUnnamed = json!({"dictContainer":{"dictImageArchive":jsonArchive}});
        assert_eq!(foptionaljsonCompose(&jsonImage, &[], &jsonUnnamed).unwrap().unwrap()["dictContainer"]["dictImageArchive"], jsonArchive);
        assert!(foptionaljsonCompose(&jsonImage, &[], &json!({"dictContainer":{"dictImageArchive":{}}})).unwrap_err().contains("does not say which image"));
    }

    #[test]
    fn fnReplaceNoRecordWithoutKnowing() {
        let jsonImage = json!({"sImageDigest":"d", "sArchitecture":"amd64"});
        let fsRefuse = |resultPrevious: Result<Option<&str>, String>, bHasContainer: bool| foptionaljsonComposeRecord(&fjsonMeasure(), bHasContainer.then_some((&jsonImage, &[][..])), resultPrevious, &[], "now").unwrap_err();
        assert!(fsRefuse(Err("no answer".into()), true).ends_with("could not be read (no answer), so it was not changed. Try again."));
        for sDamaged in ["", "<<<<<<< HEAD\n{}", "[]", "null", r#"{"dictContainer":["x"]}"#, r#"{"dictContainer":{"dictImageArchive":"x"}}"#, r#"{"dictContainer":{"dictImageArchiveLineage":0}}"#] { assert!(fsRefuse(Ok(Some(sDamaged)), true).contains("is damaged, so it was not changed. Restore it from Git"), "{sDamaged}"); }
        for sField in LIST_ARCHIVES { assert!(fsRefuse(Ok(Some(&json!({"dictContainer":{sField:{"sVersionDoi":"10.5281/zenodo.7"}}}).to_string())), false).contains("(10.5281/zenodo.7), but this project has no container now"), "{sField}"); }
        let jsonArchived = json!({"dictContainer":{"sImageDigest":"d", "sArchitecture":"amd64", "dictImageArchive":{"sVersionDoi":"v"}}});
        for (jsonUnknown, sAdvice) in [(json!({"sImageDigest":"d", "sArchitecture":""}), "Try again while the container runs."), (json!({"sImageDigest":null, "sArchitecture":"amd64", "sUnpinnedReason":"Rebuild it."}), "was not changed. Rebuild it.")] {
            assert!(foptionaljsonCompose(&jsonUnknown, &["d"], &jsonArchived).unwrap_err().ends_with(sAdvice));
            assert!(foptionaljsonCompose(&jsonUnknown, &["d"], &json!({"dictContainer":{"dictImageArchiveLineage":{"sVersionDoi":"v"}}})).is_ok());
        }
    }

    #[test]
    fn fnWriteOnlyWhatChanged() {
        let foptionaljsonAsk = |jsonMeasured: &Value, optionalsPrevious: Option<&str>, sNow: &str| foptionaljsonComposeRecord(jsonMeasured, None, Ok(optionalsPrevious), &[json!({"sBinaryPath":"/b"})], sNow);
        let jsonFirst = foptionaljsonAsk(&fjsonMeasure(), None, "then").unwrap().unwrap();
        assert_eq!((&jsonFirst["sMode"], jsonFirst.get("dictContainer"), &jsonFirst["dictHostBinaries"]["listBinaries"][0]["sBinaryPath"]), (&json!("host"), None, &json!("/b")));
        assert_eq!(foptionaljsonAsk(&fjsonMeasure(), Some(&jsonFirst.to_string()), "now").unwrap(), None);
        for sPart in LIST_MEASURED {
            let mut jsonMeasured = fjsonMeasure();
            jsonMeasured[sPart] = Value::Null;
            assert_eq!(foptionaljsonAsk(&jsonMeasured, None, "now").unwrap_err(), format!("{sPart} was not measured"));
        }
    }

    #[test]
    fn fnDescribeToolsAndPrograms() {
        assert_eq!(fjsonDescribeTools(Some("\n 3.12 \nx"), Some("gcc 13\ny"), None), json!({"sPython":"3.12", "sGcc":"gcc 13", "sLibc":null, "sOsRelease":null}));
        assert_eq!(fjsonDescribeTools(None, None, Some("x"))["sPython"], Value::Null);
        assert_eq!(fjsonDescribeProgram("/b", "", Some(("1", ""))), json!({"sBinaryPath":"/b", "sSha256":null, "sVersion":null}));
        for (optionaltAnswer, jsonVersion) in [(Some((" \nv1\nv2", "e")), json!("v1")), (Some((" ", "e2")), json!("e2")), (Some(("", "")), Value::Null), (None, Value::Null)] { assert_eq!(fjsonDescribeProgram("/b", "h", optionaltAnswer), json!({"sBinaryPath":"/b", "sSha256":"h", "sVersion":jsonVersion})); }
    }

    #[test]
    fn fnWriteTheManifestLast() {
        let listOrder = RefCell::new(Vec::new());
        let jsonAll = fjsonWriteFiles(|| { listOrder.borrow_mut().push("lock"); Err("no uv".into()) }, || { listOrder.borrow_mut().push("record"); Ok(()) }, || { listOrder.borrow_mut().push("manifest"); Ok(()) });
        assert_eq!(*listOrder.borrow(), ["lock", "record", "manifest"]);
        assert_eq!(jsonAll, json!({"MANIFEST.sha256":{"bWritten":true, "sSkipReason":""}, "requirements.lock":{"bWritten":false, "sSkipReason":"no uv"}, ".vaibify/environment.json":{"bWritten":true, "sSkipReason":""}}));
    }
}
