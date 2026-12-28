//! What happened to a Zenodo publish that was interrupted, and what may be done about it.
//! The caller asks Zenodo about the deposit named in the stored record and passes the
//! answer here. A question that nobody answered is never read as "it is gone", because
//! the record may be the only trace of a permanent DOI.
#![forbid(unsafe_code)]

use std::collections::{BTreeMap, BTreeSet};
use serde_json::{json, Value};
use vaibify_runtime::journalBridge::fsComputeJournalBytesSha256;
use crate::imageDeposit::fbIsBlank;
use crate::stepRepoPaths::fsReadText;

const S_STAMP: &str = "vaibify-promotion: ";

/// What Zenodo said when it was asked for the deposit, on the site that holds it.
pub(crate) enum DepositAnswer {
    Found(Value),
    /// Zenodo answered that there is no such deposit.
    Missing,
    /// Nobody could tell, and why.
    Unknown(String),
}

/// Read a list of objects, taking a missing or empty one as empty.
fn flistReadObjects<'a>(jsonParent: &'a Value, sField: &str) -> Result<Vec<&'a Value>, String> {
    if fbIsBlank(&jsonParent[sField]) { return Ok(Vec::new()); }
    let listFound = jsonParent[sField].as_array().ok_or_else(|| format!("{sField} must be a list"))?;
    if listFound.iter().any(|jsonEntry| !jsonEntry.is_object()) { return Err(format!("{sField} must hold objects")); }
    Ok(listFound.iter().collect())
}

/// Give the files that a deposit holds by name.
fn fdictReadHeldFiles(jsonDeposit: &Value) -> Result<BTreeMap<&str, &Value>, String> {
    flistReadObjects(jsonDeposit, "files")?.into_iter().map(|jsonFile| {
        let sName = fsReadText(jsonFile, "filename")?;
        Ok((if sName.is_empty() { fsReadText(jsonFile, "key")? } else { sName }, jsonFile))
    }).collect()
}

/// Read the MD5 of a file that a deposit holds. Zenodo may put `md5:` before it.
fn fsReadHeldHash(jsonHeld: &Value) -> &str { jsonHeld["checksum"].as_str().unwrap_or_default().rsplit(':').next().unwrap_or_default() }

/// Report whether a deposit holds the intended bytes of a file, by hash and by size.
fn fbHolds(optionaljsonHeld: Option<&&Value>, sHash: &str, jsonSize: &Value) -> bool {
    optionaljsonHeld.is_some_and(|jsonHeld| !sHash.is_empty() && fsReadHeldHash(jsonHeld) == sHash && jsonHeld["filesize"].as_f64().is_some_and(|dSize| Some(dSize) == jsonSize.as_f64()))
}

/// List the intended files that a deposit does not hold as they should be.
fn flistFindFilesNotHeld(jsonRecord: &Value, dictHeld: &BTreeMap<&str, &Value>) -> Result<Vec<String>, String> {
    let mut saNotHeld = Vec::new();
    for jsonFile in flistReadObjects(jsonRecord, "listFiles")? {
        let sName = fsReadText(jsonFile, "sBasename")?;
        if !fbHolds(dictHeld.get(sName), fsReadText(jsonFile, "sMd5")?, &jsonFile["iBytes"]) { saNotHeld.push(if sName.is_empty() { "(unnamed file)".into() } else { sName.to_string() }); }
    }
    Ok(saNotHeld)
}

fn fjsonMakeOutcome(sOutcome: &str, sMessage: &str) -> Value {
    let saActions: &[&str] = match sOutcome { "resumable" | "gone" => &["discard"], "publishable" => &["resume", "discard"], "published" => &["adopt"], _ => &[] };
    json!({"sOutcome":sOutcome, "sMessage":sMessage, "listActions":saActions, "sDoi":"", "sConceptDoi":""})
}

fn fjsonJudgeDeposit(jsonRecord: &Value, jsonDeposit: &Value) -> Result<Value, String> {
    if jsonDeposit["id"] != jsonRecord["iDepositId"] { return Err("Zenodo answered about another deposit".into()); }
    if fbIsBlank(&jsonRecord["listFiles"]) { return Err("The record lists no files, so nothing can be compared".into()); }
    let dictHeld = fdictReadHeldFiles(jsonDeposit)?;
    let mut saNotMatching = flistFindFilesNotHeld(jsonRecord, &dictHeld)?;
    if jsonRecord["sLane"] == "completion" {
        let setIntended: BTreeSet<&str> = flistReadObjects(jsonRecord, "listFiles")?.into_iter().filter_map(|jsonFile| jsonFile["sBasename"].as_str()).collect();
        saNotMatching.extend(dictHeld.keys().filter(|sName| !setIntended.contains(*sName)).map(|sName| sName.to_string()));
    }
    let sState = fsReadText(jsonDeposit, "state")?;
    if sState == "error" { return Ok(fjsonMakeOutcome("errored", "Zenodo reports this deposit as errored. Vaibify will neither resume nor discard it; open it on Zenodo and follow their guidance.")); }
    if sState == "done" {
        if !saNotMatching.is_empty() { return Ok(fjsonMakeOutcome("mismatched", &format!("This published record does not hold the files this promotion intended: {}.", saNotMatching.join(", ")))); }
        let mut jsonOutcome = fjsonMakeOutcome("published", "This promotion completed: the record is published and holds the intended files.");
        jsonOutcome["sDoi"] = json!(fsReadText(jsonDeposit, "doi")?);
        jsonOutcome["sConceptDoi"] = json!(fsReadText(jsonDeposit, "conceptdoi")?);
        return Ok(jsonOutcome);
    }
    if !matches!(sState, "unsubmitted" | "inprogress") || jsonDeposit["submitted"] != false { return Err(format!("Zenodo did not say that this deposit is unpublished; its state is \"{sState}\"")); }
    if saNotMatching.is_empty() { return Ok(fjsonMakeOutcome("publishable", "This deposit is still a draft and already holds every intended file; only the publish is left.")); }
    let mut jsonOutcome = fjsonMakeOutcome("resumable", &format!("This deposit is still a draft and is missing {} of its files.", saNotMatching.len()));
    jsonOutcome["listNotMatching"] = json!(saNotMatching);
    Ok(jsonOutcome)
}

/// Say what happened to one publish, and which actions that allows. An error says
/// nothing about the deposit, so the caller must keep the record.
pub(crate) fn fjsonJudgePublish(jsonRecord: &Value, recordAnswer: &DepositAnswer) -> Result<Value, String> {
    if !jsonRecord.is_object() { return Err("The record of a publish must be an object".into()); }
    if jsonRecord["iDepositId"] == 0 && jsonRecord["sPhase"] == "intended" { return Ok(fjsonMakeOutcome("gone", "No deposit was created.")); }
    if jsonRecord["iDepositId"].as_u64().unwrap_or(0) == 0 { return Err("The record does not name the deposit".into()); }
    match recordAnswer {
        DepositAnswer::Missing => Ok(fjsonMakeOutcome("gone", "Zenodo answered 404: this deposit no longer exists.")),
        DepositAnswer::Unknown(sReason) => Ok(fjsonMakeOutcome("unknown", &format!("Vaibify could not ask Zenodo what happened to this deposit ({sReason}), so the record is kept. A question nobody answered is not a 'no'."))),
        DepositAnswer::Found(jsonDeposit) => fjsonJudgeDeposit(jsonRecord, jsonDeposit),
    }
}

/// Say why the receipt stored here is not the one that a completion recorded, or
/// nothing if it is.
fn fsDescribeStoredReceipt(jsonRecord: &Value, optionalbaReceipt: Option<&[u8]>) -> &'static str {
    let jsonWanted = &jsonRecord["dictCompletionReceipt"];
    match optionalbaReceipt {
        None => "the stored completion receipt is missing",
        Some(baReceipt) if !baReceipt.is_empty() && jsonWanted["sSha256"] == fsComputeJournalBytesSha256(baReceipt) && jsonWanted["iSizeBytes"].as_u64() == u64::try_from(baReceipt.len()).ok() => "",
        Some(_) => "the stored completion receipt is not the one this completion journaled; it was altered or replaced",
    }
}

/// Say what happened to a completion, which adds a receipt to files that Zenodo already
/// has. Only that receipt can be uploaded again, because only it is still stored here.
pub(crate) fn fjsonJudgeCompletion(jsonRecord: &Value, recordAnswer: &DepositAnswer, optionalbaReceipt: Option<&[u8]>) -> Result<Value, String> {
    let mut jsonOutcome = fjsonJudgePublish(jsonRecord, recordAnswer)?;
    if jsonOutcome["sOutcome"] != "resumable" { return Ok(jsonOutcome); }
    let sProblem = fsDescribeStoredReceipt(jsonRecord, optionalbaReceipt);
    let saNotMatching: Vec<&str> = jsonOutcome["listNotMatching"].as_array().into_iter().flatten().filter_map(Value::as_str).collect();
    if sProblem.is_empty() && jsonRecord["dictCompletionReceipt"]["sKey"].as_str().is_some_and(|sReceipt| saNotMatching == [sReceipt]) {
        jsonOutcome["listActions"] = json!(["resume", "discard"]);
        jsonOutcome["sMessage"] = json!("This completion is still a draft and only its receipt is missing or wrong. Vaibify still holds the stored receipt, so resuming uploads exactly those bytes, checks the draft, and publishes.");
        return Ok(jsonOutcome);
    }
    let sWhy = if sProblem.is_empty() { format!("files other than the receipt differ from what was intended: {}", saNotMatching.join(", ")) } else { sProblem.into() };
    jsonOutcome["sMessage"] = json!(format!("{} Resume is not offered: {sWhy}.", jsonOutcome["sMessage"].as_str().unwrap_or_default()));
    Ok(jsonOutcome)
}

/// List the files that a new draft did not take over intact from the version before it,
/// and any that version never had. The receipt is left out: the draft may hold either one.
pub(crate) fn flistFindInheritedChanges(jsonRecord: &Value, jsonDeposit: &Value) -> Result<Vec<String>, String> {
    let dictHeld = fdictReadHeldFiles(jsonDeposit)?;
    let listBefore = flistReadObjects(jsonRecord, "listCheckpointInventory")?;
    let mut saChanged = Vec::new();
    for jsonFile in &listBefore {
        let sName = jsonFile["sKey"].as_str().ok_or("sKey must be text")?;
        if jsonRecord["dictCompletionReceipt"]["sKey"] != sName && !fbHolds(dictHeld.get(sName), fsReadText(jsonFile, "sMd5")?, &jsonFile["iSizeBytes"]) { saChanged.push(sName.to_string()); }
    }
    saChanged.extend(dictHeld.keys().filter(|sName| !listBefore.iter().any(|jsonFile| jsonFile["sKey"] == **sName)).map(|sName| sName.to_string()));
    Ok(saChanged)
}

/// List the files in which a new draft is not a copy of the version before it. A draft
/// that differs may hold somebody's work.
pub(crate) fn flistFindDraftChanges(jsonDraft: &Value, jsonBefore: &Value) -> Result<Vec<String>, String> {
    let (dictDraft, dictBefore) = (fdictReadHeldFiles(jsonDraft)?, fdictReadHeldFiles(jsonBefore)?);
    let setNames: BTreeSet<&str> = dictDraft.keys().chain(dictBefore.keys()).copied().collect();
    let fbSame = |sName: &str| dictDraft.get(sName).zip(dictBefore.get(sName)).is_some_and(|(jsonDraft, jsonBefore)| fbHolds(Some(jsonDraft), fsReadHeldHash(jsonBefore), &jsonBefore["filesize"]));
    Ok(setNames.into_iter().filter(|sName| !fbSame(sName)).map(str::to_string).collect())
}

/// Name another publish whose stamp a deposit's description carries, or nothing. Zenodo
/// keeps descriptions as HTML, so the stamp may be anywhere in the text.
pub(crate) fn fsFindOtherStamp<'a>(sDescription: &'a str, sPublish: &str) -> &'a str {
    sDescription.match_indices(S_STAMP).filter_map(|(iStart, _)| sDescription.get(iStart + S_STAMP.len()..iStart + S_STAMP.len() + 42))
        .find(|sFound| *sFound != sPublish && sFound.strip_prefix("promotion-").is_some_and(|sDigits| sDigits.bytes().all(|iByte| iByte.is_ascii_digit() || (b'a'..=b'f').contains(&iByte)))).unwrap_or_default()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fjsonMakeRecord(sLane: &str) -> Value {
        json!({"iDepositId":7, "sLane":sLane, "listFiles":[{"sBasename":"a", "sMd5":"1", "iBytes":3}, {"sBasename":"r", "sMd5":"2", "iBytes":0}],
            "dictCompletionReceipt":{"sKey":"r", "sSha256":fsComputeJournalBytesSha256(b"receipt"), "iSizeBytes":7}})
    }

    fn fjsonMakeDeposit(sState: &str, saSpoiled: &[&str]) -> Value {
        let fjsonFile = |sName: &str, sHash: &str, iSize: u64| json!({"filename":sName, "checksum":format!("md5:{}", if saSpoiled.contains(&sName) { "9" } else { sHash }), "filesize":iSize});
        let mut listFiles = vec![fjsonFile("a", "1", 3), fjsonFile("r", "2", 0)];
        if saSpoiled.contains(&"extra") { listFiles.push(fjsonFile("x", "3", 1)); }
        json!({"id":7, "state":sState, "submitted":sState == "done", "doi":"10.5281/d", "conceptdoi":"10.5281/c", "files":listFiles})
    }

    fn fsJudge(sLane: &str, sState: &str, saSpoiled: &[&str]) -> String {
        fjsonJudgePublish(&fjsonMakeRecord(sLane), &DepositAnswer::Found(fjsonMakeDeposit(sState, saSpoiled))).unwrap()["sOutcome"].as_str().unwrap().into()
    }

    #[test]
    fn fnJudgeWhatZenodoHolds() {
        for (sLane, sState, saSpoiled, sExpected) in [
            ("image", "done", &[][..], "published"), ("image", "done", &["a"], "mismatched"), ("image", "unsubmitted", &[], "publishable"), ("image", "unsubmitted", &["r"], "resumable"),
            ("image", "error", &[], "errored"), ("image", "done", &["extra"], "published"), ("completion", "done", &["extra"], "mismatched"), ("completion", "inprogress", &["extra"], "resumable"),
        ] { assert_eq!(fsJudge(sLane, sState, saSpoiled), sExpected, "{sLane} {sState} {saSpoiled:?}"); }
        let jsonDone = fjsonJudgePublish(&fjsonMakeRecord("image"), &DepositAnswer::Found(fjsonMakeDeposit("done", &[]))).unwrap();
        assert_eq!((&jsonDone["sDoi"], &jsonDone["sConceptDoi"], &jsonDone["listActions"]), (&json!("10.5281/d"), &json!("10.5281/c"), &json!(["adopt"])));
    }

    #[test]
    fn fnKeepARecordThatNobodyCouldAnswer() {
        let jsonRecord = fjsonMakeRecord("image");
        let jsonUnknown = fjsonJudgePublish(&jsonRecord, &DepositAnswer::Unknown("timeout".into())).unwrap();
        assert_eq!((&jsonUnknown["sOutcome"], &jsonUnknown["listActions"]), (&json!("unknown"), &json!([])));
        assert_eq!(fjsonJudgePublish(&jsonRecord, &DepositAnswer::Missing).unwrap()["sOutcome"], "gone");
        assert_eq!(fjsonJudgePublish(&json!({"iDepositId":0, "sPhase":"intended"}), &DepositAnswer::Unknown(String::new())).unwrap()["sMessage"], "No deposit was created.");
        for jsonDamaged in [Value::Null, json!({"iDepositId":"7"}), json!({"iDepositId":-7}), json!({"sPhase":"intended"}), json!({"iDepositId":0, "sPhase":"drafted"})] { assert!(fjsonJudgePublish(&jsonDamaged, &DepositAnswer::Missing).is_err(), "{jsonDamaged}"); }
        for (sField, jsonValue) in [("state", json!("")), ("state", json!("odd")), ("state", Value::Null), ("files", json!(3)), ("files", json!([3])), ("id", json!(8)), ("submitted", json!(true)), ("submitted", Value::Null)] {
            let mut jsonDeposit = fjsonMakeDeposit("unsubmitted", &[]);
            jsonDeposit[sField] = jsonValue;
            assert!(fjsonJudgePublish(&jsonRecord, &DepositAnswer::Found(jsonDeposit.clone())).is_err(), "{jsonDeposit}");
        }
        assert!(fjsonJudgePublish(&json!({"iDepositId":7, "listFiles":[]}), &DepositAnswer::Found(fjsonMakeDeposit("done", &[]))).is_err());
    }

    #[test]
    fn fnCompareHashAndSize() {
        for (jsonHeld, bExpected) in [(json!({"checksum":"md5:1", "filesize":3}), true), (json!({"checksum":"1", "filesize":3.0}), true), (json!({"checksum":"1", "filesize":4}), false), (json!({"checksum":"1"}), false), (json!({"filesize":3}), false)] {
            assert_eq!(fbHolds(Some(&&jsonHeld), "1", &json!(3)), bExpected, "{jsonHeld}");
        }
        assert!(!fbHolds(None, "1", &json!(3)) && !fbHolds(Some(&&json!({"filesize":3})), "", &json!(3)) && !fbHolds(Some(&&json!({"checksum":"1"})), "1", &Value::Null));
        assert!(fbHolds(Some(&&json!({"checksum":"1", "filesize":0})), "1", &json!(0)));
    }

    #[test]
    fn fnResumeOnlyWithTheStoredReceipt() {
        let fjsonJudge = |saSpoiled: &[&str], optionalbaReceipt: Option<&[u8]>| fjsonJudgeCompletion(&fjsonMakeRecord("completion"), &DepositAnswer::Found(fjsonMakeDeposit("unsubmitted", saSpoiled)), optionalbaReceipt).unwrap();
        assert_eq!(fjsonJudge(&["r"], Some(b"receipt"))["listActions"], json!(["resume", "discard"]));
        for (saSpoiled, optionalbaReceipt, sReason) in [(&["r"][..], None, "is missing."), (&["r"], Some(&b"changed"[..]), "altered or replaced."), (&["a", "r"], Some(b"receipt"), "intended: a, r."), (&["a"], Some(b"receipt"), "intended: a.")] {
            let jsonOutcome = fjsonJudge(saSpoiled, optionalbaReceipt);
            assert_eq!(jsonOutcome["listActions"], json!(["discard"]));
            assert!(jsonOutcome["sMessage"].as_str().unwrap().ends_with(sReason), "{jsonOutcome}");
        }
        assert_eq!(fjsonJudge(&[], None)["sOutcome"], "publishable");
    }

    #[test]
    fn fnFindWhatADraftDidNotInherit() {
        let jsonRecord = json!({"dictCompletionReceipt":{"sKey":"r"}, "listCheckpointInventory":[{"sKey":"a", "sMd5":"1", "iSizeBytes":3}, {"sKey":"r", "sMd5":"8", "iSizeBytes":1}]});
        assert_eq!(flistFindInheritedChanges(&jsonRecord, &fjsonMakeDeposit("", &[])).unwrap(), Vec::<String>::new());
        assert_eq!(flistFindInheritedChanges(&jsonRecord, &fjsonMakeDeposit("", &["a", "extra"])).unwrap(), ["a", "x"]);
        assert_eq!(flistFindDraftChanges(&fjsonMakeDeposit("", &["r", "extra"]), &fjsonMakeDeposit("done", &[])).unwrap(), ["r", "x"]);
        for jsonDraft in [json!({}), json!({"files":[{"key":"k", "filesize":1}]})] { assert_eq!(flistFindDraftChanges(&jsonDraft, &json!({"files":[{"key":"k", "filesize":1}]})).unwrap(), ["k"]); }
    }

    #[test]
    fn fnFindAStampAnywhere() {
        let (sOne, sTwo) = (format!("promotion-{}", "a".repeat(32)), format!("promotion-{}", "1".repeat(32)));
        let sText = format!("<p>x vaibify-promotion: {sOne}</p>vaibify-promotion: {sTwo}<br>");
        assert_eq!(fsFindOtherStamp(&sText, &sOne), sTwo);
        assert_eq!(fsFindOtherStamp(&sText, ""), sOne);
        for sOther in [format!("vaibify-promotion: {sOne}"), sOne.clone(), "vaibify-promotion: promotion-12".into(), format!("vaibify-promotion: promotion-{}", "G".repeat(32)), format!("vaibify-promotion: promotion-{}é", "a".repeat(31))] { assert_eq!(fsFindOtherStamp(&sOther, &sOne), "", "{sOther}"); }
    }
}
