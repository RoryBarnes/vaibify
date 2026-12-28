//! What must be true before a publish on Zenodo starts, and the record that is written first.
//! A permanent DOI that nobody wrote down cannot be found again, so the record comes before the
//! first request, and it names each file by its content. Nothing here asks Zenodo.
#![forbid(unsafe_code)]

use std::collections::BTreeSet;
use serde_json::{json, Value};
use vaibify_domain::pythonWhitespace::fbIsPythonWhitespace;
use crate::dockerContainerRead::fbIsLowercaseHexIdentifier;
use crate::imageDeposit::{flistDescribeArchiveMismatch, fsClassifyDeposit, fsTrim};
use crate::stepRepoPaths::fsReadText;

const LIST_RECEIPT_FIELDS: [&str; 4] = ["sKey", "sSha256", "sMd5", "iSizeBytes"];

/// Refuse to make a deposit permanent unless it is known to be in Zenodo's sandbox. A guess
/// could spend a second permanent DOI on files that already have one.
pub(crate) fn foptionalsRefusePromotion(jsonDeposit: &Value, sWhat: &str) -> Option<String> {
    match fsClassifyDeposit(jsonDeposit) {
        "sandbox" => None,
        "permanent" => Some(format!("{sWhat} is already on production Zenodo, so there is nothing to promote. Nothing was deposited.")),
        _ => Some(format!("{sWhat} does not record which Zenodo instance it lives on, so vaibify cannot say it is a sandbox deposit and will not spend a production DOI on a guess. Nothing was deposited.")),
    }
}

/// Choose the bytes of the image: those on this computer, or the sandbox's copy if Docker says
/// that the image is gone. `optionalbPresent` is nothing if Docker could not be asked.
pub(crate) fn fsChooseImageBytes(optionalbPresent: Option<bool>, jsonEnvironment: &Value) -> Result<&'static str, String> {
    match optionalbPresent {
        Some(true) => return Ok("local-image"),
        None => return Err("vaibify could not ask Docker whether this image is still on this machine, so it will not guess which bytes to deposit. Start Docker and try again. Nothing was deposited.".into()),
        Some(false) => {}
    }
    let saMismatches = flistDescribeArchiveMismatch(jsonEnvironment)?;
    if saMismatches.is_empty() { return Ok("sandbox-archive"); }
    Err(format!("The image this envelope pins is not on this machine, and the sandbox deposit cannot stand in for it: {} Nothing was deposited.", saMismatches.join(" ")))
}

/// Put the name of a publish into the deposit's description. It ties the deposit to the
/// record that started it.
pub(crate) fn fsStampDescription(sDescription: &str, sPublish: &str) -> String {
    let sText = sDescription.trim_end_matches(|sCharacter| fbIsPythonWhitespace(u32::from(sCharacter)));
    fsTrim(&format!("{sText}\n\nvaibify-promotion: {sPublish}")).to_string()
}

/// Accept the files of a publish only if each has a name of its own, because a deposit has no
/// folders, and hashes and a size. Zenodo reports only the MD5 and the size.
fn fnRequireDistinctFiles(listFiles: &[Value]) -> Result<(), String> {
    let mut setNames = BTreeSet::new();
    for jsonFile in listFiles {
        let sName = fsReadText(jsonFile, "sBasename")?;
        if sName.is_empty() || sName.contains('/') { return Err(format!("a deposit cannot hold a file named '{sName}'")); }
        if !setNames.insert(sName) { return Err(format!("two files of the deposit are both named '{sName}'")); }
        if fsReadText(jsonFile, "sSha256")?.is_empty() || !fbIsLowercaseHexIdentifier(fsReadText(jsonFile, "sMd5")?, 32) || jsonFile["iBytes"].as_u64().is_none() { return Err(format!("the size and hashes of '{sName}' are not known")); }
    }
    if setNames.is_empty() { Err("a publish needs at least one file".into()) } else { Ok(()) }
}

/// Describe a publish that is about to start. `sNow` is the present time in UTC.
pub(crate) fn fjsonDescribeStart(sPublish: &str, sLane: &str, sSite: &str, listFiles: &[Value], iParent: u64, sNow: &str) -> Result<Value, String> {
    if !sPublish.strip_prefix("promotion-").is_some_and(|sDigits| fbIsLowercaseHexIdentifier(sDigits, 32)) { return Err("the name of the publish is not valid".into()); }
    if !["image", "project", "completion"].contains(&sLane) || !["zenodo", "sandbox"].contains(&sSite) { return Err("the record of a publish must say what is published, and on which Zenodo site".into()); }
    fnRequireDistinctFiles(listFiles)?;
    Ok(json!({"sPromotionId":sPublish, "sLane":sLane, "sTargetService":sSite, "iParentDepositId":iParent, "listFiles":listFiles, "iDepositId":0, "sPhase":"intended", "sStartedIso":sNow}))
}

fn fjsonTakeReceiptFields(jsonItem: &Value) -> Result<Value, String> {
    for sField in &LIST_RECEIPT_FIELDS[..3] { if fsReadText(jsonItem, sField)?.is_empty() { return Err(format!("a file of the archive has no {sField}")); } }
    if jsonItem["iSizeBytes"].as_u64().is_none() { return Err("a file of the archive has no size".into()); }
    Ok(LIST_RECEIPT_FIELDS.iter().map(|sField| ((*sField).to_string(), jsonItem[*sField].clone())).collect())
}

/// Describe the second version of a project's archive before it starts. It holds the files of
/// the first one, which `jsonFirst` describes, with only the receipt replaced.
pub(crate) fn fjsonDescribeCompletionStart(sPublish: &str, sSite: &str, jsonFirst: &Value, jsonReceipt: &Value, sNow: &str) -> Result<Value, String> {
    let sRecord = fsReadText(jsonFirst, "sRecordId")?;
    let iParent = sRecord.parse().ok().filter(|iRecord| *iRecord > 0).ok_or("the first version of the archive has no record number")?;
    let listData = jsonFirst["listContents"].as_array().ok_or("the files of the first version are not known")?;
    let (jsonFirstReceipt, jsonNewReceipt) = (fjsonTakeReceiptFields(jsonFirst)?, fjsonTakeReceiptFields(jsonReceipt)?);
    if jsonFirstReceipt["sKey"] != jsonNewReceipt["sKey"] { return Err("the two receipts of an archive must have the same name".into()); }
    let mut listFiles = Vec::new();
    for jsonItem in listData.iter().chain([jsonReceipt]) {
        listFiles.push(json!({"sSourcePath":fsReadText(jsonItem, "sRepoPath")?, "sBasename":fsReadText(jsonItem, "sKey")?, "sSha256":fsReadText(jsonItem, "sSha256")?, "sMd5":fsReadText(jsonItem, "sMd5")?, "iBytes":jsonItem["iSizeBytes"]}));
    }
    let mut jsonStart = fjsonDescribeStart(sPublish, "completion", sSite, &listFiles, iParent, sNow)?;
    let mut listInventory = listData.iter().map(fjsonTakeReceiptFields).collect::<Result<Vec<_>, _>>()?;
    listInventory.push(jsonFirstReceipt);
    jsonStart["sCheckpointRecordId"] = json!(sRecord);
    jsonStart["sCheckpointDoi"] = json!(fsReadText(jsonFirst, "sDoi")?);
    jsonStart["sCheckpointReceiptSha256"] = jsonFirst["sSha256"].clone();
    jsonStart["listCheckpointInventory"] = json!(listInventory);
    jsonStart["dictCompletionReceipt"] = jsonNewReceipt;
    Ok(jsonStart)
}

/// Describe the receipt of a finished second version for the project's record, from what was
/// written before it started and from what Zenodo answered.
pub(crate) fn fjsonDescribeFinishedCompletion(jsonStart: &Value, jsonPublished: &Value) -> Result<Value, String> {
    let mut jsonNote = fjsonTakeReceiptFields(&jsonStart["dictCompletionReceipt"])?;
    let iRecord = [jsonPublished, jsonStart].into_iter().filter_map(|jsonSource| jsonSource["iDepositId"].as_u64()).find(|iRecord| *iRecord > 0).ok_or("the finished publish has no record number")?;
    let listFiles = jsonStart["listFiles"].as_array().filter(|listFiles| !listFiles.is_empty()).ok_or("the files of the finished publish are not known")?;
    let mut listContents = Vec::new();
    for jsonFile in listFiles.iter().filter(|jsonFile| jsonFile["sBasename"] != jsonNote["sKey"]) {
        listContents.push(json!({"sKey":fsReadText(jsonFile, "sBasename")?, "sRepoPath":fsReadText(jsonFile, "sSourcePath")?, "sSha256":fsReadText(jsonFile, "sSha256")?, "sMd5":fsReadText(jsonFile, "sMd5")?, "iSizeBytes":jsonFile["iBytes"]}));
    }
    jsonNote["sKind"] = json!("completion");
    jsonNote["sRecordId"] = json!(iRecord.to_string());
    jsonNote["sDoi"] = json!(fsReadText(jsonPublished, "sDoi")?);
    jsonNote["listContents"] = json!(listContents);
    Ok(jsonNote)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fsNamePublish() -> String { format!("promotion-{}", "0a".repeat(16)) }

    fn fjsonBuildItem(sKey: &str) -> Value { json!({"sKey":sKey, "sRepoPath":format!("d/{sKey}"), "sSha256":format!("s{sKey}"), "sMd5":"ab".repeat(16), "iSizeBytes":3}) }

    #[test]
    fn fnPromoteOnlyASandboxDeposit() {
        assert_eq!(foptionalsRefusePromotion(&json!({"sService":"sandbox"}), "It"), None);
        assert!(foptionalsRefusePromotion(&json!({"sService":"zenodo"}), "It").unwrap().starts_with("It is already on production"));
        assert!(foptionalsRefusePromotion(&json!({}), "It").unwrap().contains("will not spend a production DOI on a guess"));
        assert_eq!(fsChooseImageBytes(Some(true), &Value::Null), Ok("local-image"));
        assert!(fsChooseImageBytes(None, &json!({})).unwrap_err().contains("could not ask Docker"));
        assert!(fsChooseImageBytes(Some(false), &json!({"dictContainer":{"sImageDigest":"i@sha256:1"}})).unwrap_err().contains("cannot stand in for it"));
        assert_eq!(fsStampDescription("a \n", "p"), "a\n\nvaibify-promotion: p");
        assert_eq!(fsStampDescription("", "p"), "vaibify-promotion: p");
    }

    #[test]
    fn fnRecordOnlyFilesThatCanBeFoundAgain() {
        let jsonFile = json!({"sBasename":"a", "sSha256":"h", "sMd5":"ab".repeat(16), "iBytes":0});
        let fjsonStart = |listFiles: &[Value]| fjsonDescribeStart(&fsNamePublish(), "image", "zenodo", listFiles, 0, "t");
        assert_eq!(fjsonStart(&[jsonFile.clone()]), Ok(json!({"sPromotionId":fsNamePublish(), "sLane":"image", "sTargetService":"zenodo", "iParentDepositId":0, "listFiles":[jsonFile], "iDepositId":0, "sPhase":"intended", "sStartedIso":"t"})));
        assert!(fjsonStart(&[jsonFile.clone(), jsonFile.clone()]).unwrap_err().contains("both named 'a'"));
        assert!(fjsonStart(&[]).is_err());
        for (sField, jsonBad, sReason) in [("sBasename", json!(""), "named ''"), ("sBasename", json!("d/a"), "named 'd/a'"), ("sSha256", json!(""), "are not known"), ("sMd5", json!("x"), "are not known"), ("iBytes", Value::Null, "are not known")] {
            let mut jsonOther = jsonFile.clone();
            jsonOther[sField] = jsonBad;
            assert!(fjsonStart(&[jsonOther]).unwrap_err().contains(sReason), "{sField}");
        }
        for (sLane, sSite) in [("complete", "zenodo"), ("image", ""), ("image", "other")] { assert!(fjsonDescribeStart(&fsNamePublish(), sLane, sSite, &[jsonFile.clone()], 0, "t").unwrap_err().contains("on which Zenodo site"), "{sLane} {sSite}"); }
        assert!(fjsonDescribeStart("promotion-1", "image", "zenodo", &[jsonFile], 0, "t").unwrap_err().contains("name of the publish"));
    }

    #[test]
    fn fnReplaceOnlyTheReceipt() {
        let mut jsonFirst = fjsonBuildItem("receipt.json");
        jsonFirst["sRecordId"] = json!("12");
        jsonFirst["sDoi"] = json!("10.5281/zenodo.12");
        jsonFirst["listContents"] = json!([fjsonBuildItem("a"), fjsonBuildItem("b")]);
        let mut jsonReceipt = fjsonBuildItem("receipt.json");
        jsonReceipt["sSha256"] = json!("new");
        let fjsonStart = |jsonBefore: &Value, jsonAfter: &Value| fjsonDescribeCompletionStart(&fsNamePublish(), "zenodo", jsonBefore, jsonAfter, "t");
        let jsonStart = fjsonStart(&jsonFirst, &jsonReceipt).unwrap();
        assert_eq!((&jsonStart["sLane"], &jsonStart["iParentDepositId"], &jsonStart["sCheckpointReceiptSha256"]), (&json!("completion"), &json!(12), &json!("sreceipt.json")));
        assert_eq!(jsonStart["listFiles"].as_array().unwrap().iter().map(|jsonFile| jsonFile["sSha256"].as_str().unwrap()).collect::<Vec<_>>(), ["sa", "sb", "new"]);
        assert_eq!(jsonStart["listCheckpointInventory"].as_array().unwrap().iter().map(|jsonFile| jsonFile["sSha256"].as_str().unwrap()).collect::<Vec<_>>(), ["sa", "sb", "sreceipt.json"]);
        let jsonNote = fjsonDescribeFinishedCompletion(&jsonStart, &json!({"iDepositId":13, "sDoi":"d"})).unwrap();
        assert_eq!((&jsonNote["sRecordId"], &jsonNote["sSha256"], &jsonNote["listContents"]), (&json!("13"), &json!("new"), &jsonFirst["listContents"]));
        assert!(fjsonDescribeFinishedCompletion(&jsonStart, &json!({"sDoi":"d"})).unwrap_err().contains("no record number"));
        for jsonFiles in [Value::Null, json!("damaged"), json!([])] {
            let mut jsonDamaged = jsonStart.clone();
            jsonDamaged["listFiles"] = jsonFiles;
            assert!(fjsonDescribeFinishedCompletion(&jsonDamaged, &json!({"iDepositId":13})).unwrap_err().contains("are not known"));
        }
        assert!(fjsonStart(&jsonFirst, &fjsonBuildItem("other")).unwrap_err().contains("the same name"));
        for (sField, jsonBad) in [("sRecordId", json!("")), ("sRecordId", json!("0")), ("listContents", Value::Null), ("sMd5", json!("")), ("iSizeBytes", Value::Null)] {
            let mut jsonOther = jsonFirst.clone();
            jsonOther[sField] = jsonBad;
            assert!(fjsonStart(&jsonOther, &jsonReceipt).is_err(), "{sField}");
        }
    }
}
