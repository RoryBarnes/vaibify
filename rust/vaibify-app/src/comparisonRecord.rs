//! The record that a comparison with GitHub, Zenodo, Overleaf or arXiv leaves
//! behind, which the Level 2 and Level 3 checks read later. The caller has already
//! asked the remote and hashed the files. When the remote could not be asked there
//! is nothing to record, and the previous record must be left as it is.
#![forbid(unsafe_code)]

use std::collections::{BTreeMap, BTreeSet};
use serde_json::{json, Value};
use vaibify_runtime::journalBridge::fsComputeJournalBytesSha256;
use crate::publishedCopies::{flistReadDeclaredDeposits, I_COMPARISON_SCOPE};
use crate::rebuildRecord::fsJudgeArchivedRecord;
use crate::stepRepoPaths::fsReadText;

const S_REBUILD_RECORD: &str = "l3_attestation.json";

/// One Zenodo deposit, as a reader without an account sees it. `jsonAccess` holds
/// its `sRecordId`, `sState` and `sReason`. The files are named without folders,
/// because a deposit has none. The hash of the rebuild record is computed here from
/// its bytes, which are `None` when the deposit does not hold that file.
pub(crate) struct ArchivedDeposit {
    pub(crate) jsonAccess: Value,
    pub(crate) dictHashes: BTreeMap<String, String>,
    pub(crate) optionalbaRebuildRecord: Option<Vec<u8>>,
}

/// Record how the files here compare with the remote's copies. A file that the
/// remote does not hold is left out of `dictRemoteHashes` and counts as different.
fn fjsonCompare(sService: &str, sNow: &str, dictHashes: &BTreeMap<String, String>, dictRemoteHashes: &BTreeMap<String, String>) -> Value {
    let listDiverged: Vec<Value> = dictHashes.iter().filter(|(sPath, sHash)| dictRemoteHashes.get(*sPath) != Some(*sHash))
        .map(|(sPath, sHash)| json!({"sPath":sPath, "sExpected":sHash, "sActual":dictRemoteHashes.get(sPath)})).collect();
    json!({"sService":sService, "sLastVerified":sNow, "iTotalFiles":dictHashes.len(), "iMatching":dictHashes.len() - listDiverged.len(), "listDiverged":listDiverged,
        "listComparedPaths":dictHashes.keys().collect::<Vec<_>>(), "iScopeVersion":I_COMPARISON_SCOPE, "dictComparedHashes":dictHashes})
}

/// Refuse to compare nothing, which would otherwise read as full agreement, and a file
/// that could not be hashed, which the caller must leave out.
fn fnRequireFiles(dictHashes: &BTreeMap<String, String>) -> Result<(), String> {
    if dictHashes.values().any(String::is_empty) { return Err("A file to compare has no hash".into()); }
    if dictHashes.is_empty() { Err("No declared workflow outputs exist locally to compare against the remote \u{2014} run the workflow first".into()) } else { Ok(()) }
}

/// Record a comparison with Overleaf or arXiv, whose files are the pushed figures.
pub(crate) fn fjsonRecordManuscript(sService: &str, sNow: &str, dictHashes: &BTreeMap<String, String>, dictRemoteHashes: &BTreeMap<String, String>) -> Result<Value, String> {
    if sService != "overleaf" && sService != "arxiv" { return Err(format!("{sService} does not hold a manuscript")); }
    fnRequireFiles(dictHashes)?;
    Ok(fjsonCompare(sService, sNow, dictHashes, dictRemoteHashes))
}

/// Record a comparison with GitHub. `jsonAccess` says whether a reader can open the
/// repository; anything but a definite answer is an error. The record names the
/// repository and branch that were read.
pub(crate) fn fjsonRecordGithub(jsonRemote: &Value, sNow: &str, dictHashes: &BTreeMap<String, String>, dictRemoteHashes: &BTreeMap<String, String>, jsonAccess: &Value) -> Result<Value, String> {
    fnRequireFiles(dictHashes)?;
    if !matches!(jsonAccess["sState"].as_str(), Some("public" | "not-public")) { return Err("It is not known whether a reader can open the GitHub repository".into()); }
    let mut jsonRecord = fjsonCompare("github", sNow, dictHashes, dictRemoteHashes);
    let sCommit = fsReadText(jsonRemote, "sCommittedSha")?;
    let sBranch = fsReadText(jsonRemote, "sBranch")?;
    jsonRecord["sCommittedShaVerified"] = json!((!sCommit.is_empty()).then_some(sCommit));
    jsonRecord["dictRemoteIdentity"] = json!({"sOwner":fsReadText(jsonRemote, "sOwner")?, "sRepo":fsReadText(jsonRemote, "sRepo")?, "sBranch":if sBranch.is_empty() { "main" } else { sBranch }});
    jsonRecord["dictPublicAccess"] = jsonAccess.clone();
    Ok(jsonRecord)
}

/// Judge whether a reader can open every deposit. One that is known to be closed
/// settles it, even if another could not be asked. Otherwise a deposit that could
/// not be asked is an error, because there is no answer to record.
fn fjsonJudgeAccess(listDeposits: &[ArchivedDeposit]) -> Result<Value, String> {
    if listDeposits.is_empty() { return Err("No Zenodo deposit was asked".into()); }
    let mut dictReasons: BTreeMap<&str, Vec<&str>> = BTreeMap::new();
    let mut listShown = Vec::new();
    for recordDeposit in listDeposits {
        let jsonAccess = &recordDeposit.jsonAccess;
        let sState = fsReadText(jsonAccess, "sState")?;
        if !matches!(sState, "public" | "not-public" | "unchecked") { return Err(format!("Unknown access state {sState}")); }
        dictReasons.entry(sState).or_default().push(fsReadText(jsonAccess, "sReason")?);
        listShown.push(json!({"sRecordId":jsonAccess["sRecordId"], "sState":sState, "sReason":jsonAccess["sReason"]}));
    }
    let sState = ["not-public", "unchecked", "public"].into_iter().find(|sState| dictReasons.contains_key(sState)).unwrap_or_default();
    let sReason = dictReasons[sState].join(" ");
    if sState == "unchecked" { Err(sReason) } else { Ok(json!({"sState":sState, "sReason":sReason, "listRecords":listShown})) }
}

/// Find each file's hash in the deposits. The copy that agrees counts if any deposit
/// holds one, and otherwise the first copy found. Two files that share a name would
/// overwrite each other in a deposit, so neither can be found.
fn fdictFindArchivedHashes(dictHashes: &BTreeMap<String, String>, listDeposits: &[ArchivedDeposit]) -> BTreeMap<String, String> {
    let fsReadFileName = |sPath: &str| sPath.rsplit('/').next().unwrap_or_default().to_string();
    let listArchived: Vec<BTreeMap<String, String>> = listDeposits.iter().map(|recordDeposit| {
        let mut dictArchived = recordDeposit.dictHashes.clone();
        let _ = dictArchived.remove(S_REBUILD_RECORD);
        dictArchived.extend(recordDeposit.optionalbaRebuildRecord.iter().map(|baRecord| (S_REBUILD_RECORD.to_string(), fsComputeJournalBytesSha256(baRecord))));
        dictArchived
    }).collect();
    let mut dictFound = BTreeMap::new();
    for (sPath, sHash) in dictHashes {
        let sName = fsReadFileName(sPath);
        if dictHashes.keys().filter(|sOther| fsReadFileName(sOther) == sName).count() > 1 { continue; }
        let saCopies: Vec<&String> = listArchived.iter().filter_map(|dictArchived| dictArchived.get(&sName)).collect();
        let Some(sFirst) = saCopies.first() else { continue; };
        let _ = dictFound.insert(sPath.clone(), if saCopies.contains(&sHash) { sHash.clone() } else { sFirst.to_string() });
    }
    dictFound
}

/// Say whether the archive's own rebuild record covers the archive's own manifest.
/// The first record found counts, in the order the project declares its deposits. If it
/// cannot be read, the answer is no. Python goes on to the next deposit; this does not,
/// because this reader also rejects a few files that Python can read.
fn fjsonJudgeRebuildRecord(listDeposits: &[ArchivedDeposit], sManifestHash: &str) -> Value {
    let optionalbaFirst = listDeposits.iter().find_map(|recordDeposit| recordDeposit.optionalbaRebuildRecord.as_ref());
    let jsonFound: Value = optionalbaFirst.and_then(|baRecord| serde_json::from_slice(baRecord).ok()).unwrap_or_default();
    let sReason = if jsonFound.is_null() && optionalbaFirst.is_some() { "attestation-unreadable" } else { fsJudgeArchivedRecord(&jsonFound, sManifestHash) };
    json!({"bCoversArchivedManifest":sReason == "covers", "sReason":sReason})
}

/// Record a comparison with the project's Zenodo deposits. `listDeposits` must hold each
/// one once, in the order that `flistReadDeclaredDeposits` gives, because the first copy
/// of a file can decide. `sSite` names the Zenodo site that was asked. If a reader cannot
/// open one of the deposits, nothing is compared, and the record says so.
pub(crate) fn fjsonRecordZenodo(jsonRemote: &Value, sSite: &str, sNow: &str, dictHashes: &BTreeMap<String, String>, listDeposits: &[ArchivedDeposit]) -> Result<Value, String> {
    fnRequireFiles(dictHashes)?;
    let saDeclared = flistReadDeclaredDeposits(jsonRemote);
    let bAllAsked = listDeposits.iter().map(|recordDeposit| recordDeposit.jsonAccess["sRecordId"].as_str()).eq(saDeclared.iter().map(|sDeclared| Some(sDeclared.as_str())));
    if sSite.is_empty() || !bAllAsked { return Err("Each declared Zenodo deposit must be given once, in the declared order, and no other".into()); }
    let jsonAccess = fjsonJudgeAccess(listDeposits)?;
    let bWithheld = jsonAccess["sState"] != "public";
    let mut jsonRecord = if bWithheld { fjsonCompare("zenodo", sNow, &BTreeMap::new(), &BTreeMap::new()) } else {
        let dictArchived = fdictFindArchivedHashes(dictHashes, listDeposits);
        let mut jsonCompared = fjsonCompare("zenodo", sNow, dictHashes, &dictArchived);
        jsonCompared["dictArchivedAttestation"] = fjsonJudgeRebuildRecord(listDeposits, dictArchived.get("MANIFEST.sha256").map_or("", String::as_str));
        jsonCompared
    };
    if bWithheld { jsonRecord["dictArchivedAttestation"] = Value::Null; }
    let sDoi = fsReadText(jsonRemote, "sDoi")?;
    jsonRecord["bComparisonWithheld"] = json!(bWithheld);
    jsonRecord["dictPublicAccess"] = jsonAccess;
    jsonRecord["sZenodoDoi"] = json!((!sDoi.is_empty()).then_some(sDoi));
    jsonRecord["sEndpointVerified"] = json!(sSite);
    jsonRecord["dictRemoteIdentity"] = json!({"sEndpoint":sSite, "listRecordIds":saDeclared.into_iter().collect::<BTreeSet<_>>()});
    Ok(jsonRecord)
}

#[cfg(test)]
mod tests {
    use super::*;

    const S_NOW: &str = "2026-12-27T12:00:00Z";

    fn fdictMake(listPairs: &[(&str, &str)]) -> BTreeMap<String, String> {
        listPairs.iter().map(|(sPath, sHash)| (sPath.to_string(), sHash.to_string())).collect()
    }

    fn frecordMakeDeposit(sRecord: &str, sState: &str, listPairs: &[(&str, &str)], optionalsRebuild: Option<&str>) -> ArchivedDeposit {
        ArchivedDeposit { jsonAccess: json!({"sRecordId":sRecord, "sState":sState, "sReason":format!("{sRecord} is {sState}.")}), dictHashes: fdictMake(listPairs),
            optionalbaRebuildRecord: optionalsRebuild.map(|sText| sText.as_bytes().to_vec()) }
    }

    #[test]
    fn fnRecordEveryFileThatDiffers() {
        let dictHashes = fdictMake(&[("a", "1"), ("b", "2"), ("c", "3")]);
        let dictRemote = fdictMake(&[("a", "1"), ("b", "9"), ("d", "4")]);
        let jsonRecord = fjsonRecordGithub(&json!({"sOwner":"O", "sRepo":"R", "sCommittedSha":"c1"}), S_NOW, &dictHashes, &dictRemote, &json!({"sState":"public"})).unwrap();
        assert_eq!(jsonRecord, json!({"sService":"github", "sLastVerified":S_NOW, "iTotalFiles":3, "iMatching":1, "iScopeVersion":7, "listComparedPaths":["a", "b", "c"], "dictComparedHashes":{"a":"1", "b":"2", "c":"3"},
            "listDiverged":[{"sPath":"b", "sExpected":"2", "sActual":"9"}, {"sPath":"c", "sExpected":"3", "sActual":null}],
            "sCommittedShaVerified":"c1", "dictRemoteIdentity":{"sOwner":"O", "sRepo":"R", "sBranch":"main"}, "dictPublicAccess":{"sState":"public"}}));
        assert_eq!(fjsonRecordGithub(&json!({"sBranch":"work"}), S_NOW, &dictHashes, &dictRemote, &json!({"sState":"not-public"})).unwrap()["dictRemoteIdentity"], json!({"sOwner":"", "sRepo":"", "sBranch":"work"}));
        for jsonAccess in [json!(null), json!({"sState":"unchecked"})] { assert!(fjsonRecordGithub(&json!({}), S_NOW, &dictHashes, &dictRemote, &jsonAccess).is_err()); }
        assert_eq!(fjsonRecordManuscript("arxiv", S_NOW, &dictHashes, &dictHashes).unwrap()["iMatching"], 3);
        assert!(fjsonRecordManuscript("zenodo", S_NOW, &dictHashes, &dictHashes).is_err());
    }

    #[test]
    fn fnRefuseToRecordAnEmptyComparison() {
        let dictNone = BTreeMap::new();
        assert!(fjsonRecordGithub(&json!({}), S_NOW, &dictNone, &dictNone, &json!({"sState":"public"})).is_err());
        assert!(fjsonRecordManuscript("overleaf", S_NOW, &fdictMake(&[("a", "")]), &fdictMake(&[("a", "")])).is_err());
        assert!(fjsonRecordManuscript("overleaf", S_NOW, &dictNone, &dictNone).is_err());
        assert!(fjsonRecordZenodo(&json!({"sRecordId":"1"}), "zenodo", S_NOW, &dictNone, &[frecordMakeDeposit("1", "public", &[], None)]).is_err());
    }

    #[test]
    fn fnFindAFileInAnyDeposit() {
        let dictHashes = fdictMake(&[("S/a", "1"), ("b", "2"), ("T/same", "3"), ("U/same", "3"), ("e", "5")]);
        let listDeposits = [frecordMakeDeposit("12", "public", &[("a", "9"), ("b", "6")], None), frecordMakeDeposit("7", "public", &[("a", "1"), ("b", "8"), ("same", "3")], None)];
        let jsonRecord = fjsonRecordZenodo(&json!({"sRecordId":"12", "listRecords":[{"sRecordId":" 7 "}], "sDoi":"10.5281/zenodo.12"}), "zenodo", S_NOW, &dictHashes, &listDeposits).unwrap();
        assert_eq!(jsonRecord["listDiverged"], json!([{"sPath":"T/same", "sExpected":"3", "sActual":null}, {"sPath":"U/same", "sExpected":"3", "sActual":null},
            {"sPath":"b", "sExpected":"2", "sActual":"6"}, {"sPath":"e", "sExpected":"5", "sActual":null}]));
        assert_eq!((&jsonRecord["sZenodoDoi"], &jsonRecord["bComparisonWithheld"]), (&json!("10.5281/zenodo.12"), &json!(false)));
        assert_eq!(jsonRecord["dictRemoteIdentity"], json!({"sEndpoint":"zenodo", "listRecordIds":["12", "7"]}));
        assert_eq!(jsonRecord["dictArchivedAttestation"], json!({"bCoversArchivedManifest":false, "sReason":"no-attestation-in-archive"}));
    }

    #[test]
    fn fnCompareNothingWithAClosedArchive() {
        let dictHashes = fdictMake(&[("a", "1")]);
        let fjsonRecordBoth = |sFirst: &str, sSecond: &str| fjsonRecordZenodo(&json!({"sRecordId":"1", "listRecords":[{"sRecordId":"2"}]}), "sandbox", S_NOW, &dictHashes,
            &[frecordMakeDeposit("1", sFirst, &[("a", "1")], Some("{}")), frecordMakeDeposit("2", sSecond, &[], None)]);
        for (sFirst, sSecond, sReason) in [("not-public", "unchecked", "1 is not-public."), ("public", "not-public", "2 is not-public."), ("not-public", "not-public", "1 is not-public. 2 is not-public.")] {
            let jsonRecord = fjsonRecordBoth(sFirst, sSecond).unwrap();
            assert_eq!((&jsonRecord["bComparisonWithheld"], &jsonRecord["iTotalFiles"], &jsonRecord["listComparedPaths"], &jsonRecord["dictArchivedAttestation"]), (&json!(true), &json!(0), &json!([]), &Value::Null));
            assert_eq!((&jsonRecord["dictPublicAccess"]["sState"], &jsonRecord["dictPublicAccess"]["sReason"]), (&json!("not-public"), &json!(sReason)));
        }
        assert_eq!(fjsonRecordBoth("public", "unchecked").unwrap_err(), "2 is unchecked.");
        assert!(fjsonRecordBoth("public", "odd").is_err());
        assert_eq!(fjsonRecordBoth("public", "public").unwrap()["iMatching"], 1);
    }

    #[test]
    fn fnAskEveryDeclaredDeposit() {
        let dictHashes = fdictMake(&[("a", "1")]);
        let fbRecords = |jsonRemote: Value, sSite: &str| fjsonRecordZenodo(&jsonRemote, sSite, S_NOW, &dictHashes, &[frecordMakeDeposit("1", "public", &[], None)]).is_ok();
        assert!(fbRecords(json!({"sRecordId":1}), "zenodo"));
        assert!(!fbRecords(json!({"sRecordId":"1", "listRecords":[{"sRecordId":"2"}]}), "zenodo"));
        assert!(!fbRecords(json!({"sRecordId":"2"}), "zenodo"));
        assert!(!fbRecords(json!({"sRecordId":"1", "listRecords":[{"sRecordId":true}]}), "zenodo"));
        assert!(!fbRecords(json!({"sRecordId":"1"}), ""));
        assert!(fjsonRecordZenodo(&json!({}), "zenodo", S_NOW, &dictHashes, &[]).is_err());
    }

    #[test]
    fn fnTakeTheDepositsOnceInTheDeclaredOrder() {
        let dictHashes = fdictMake(&[("MANIFEST.sha256", "ab")]);
        let jsonRemote = json!({"sRecordId":"7", "listRecords":[{"sRecordId":"12"}, {"sRecordId":"7"}]});
        let sGood = r#"{"sStatus":"passed", "sManifestDigestAtAttestation":"sha256:ab"}"#;
        let fjsonAsk = |saAsked: &[&str]| {
            let listDeposits: Vec<ArchivedDeposit> = saAsked.iter().map(|sRecord| frecordMakeDeposit(sRecord, "public", &[("MANIFEST.sha256", "ab")], Some(if *sRecord == "7" { r#"{"sStatus":"failed"}"# } else { sGood }))).collect();
            fjsonRecordZenodo(&jsonRemote, "zenodo", S_NOW, &dictHashes, &listDeposits)
        };
        assert_eq!(fjsonAsk(&["7", "12"]).unwrap()["dictArchivedAttestation"]["sReason"], "attestation-did-not-pass");
        for saAsked in [vec!["12", "7"], vec!["7", "12", "12"], vec!["7", "7", "12"], vec!["7", "12", ""]] { assert!(fjsonAsk(&saAsked).is_err(), "{saAsked:?}"); }
    }

    #[test]
    fn fnIgnoreAGivenHashOfTheRebuildRecord() {
        let dictHashes = fdictMake(&[(".vaibify/l3_attestation.json", "x")]);
        let listDeposits = [frecordMakeDeposit("1", "public", &[("l3_attestation.json", "x")], None)];
        assert_eq!(fjsonRecordZenodo(&json!({"sRecordId":"1"}), "zenodo", S_NOW, &dictHashes, &listDeposits).unwrap()["iMatching"], 0);
    }

    #[test]
    fn fnJudgeTheArchivedRebuildRecord() {
        let dictHashes = fdictMake(&[("MANIFEST.sha256", "ab"), (".vaibify/l3_attestation.json", "x")]);
        let sGood = r#"{"sStatus":"passed", "sManifestDigestAtAttestation":"sha256:ab"}"#;
        for (optionalsFirst, optionalsSecond, sManifest, sExpected) in [
            (Some(sGood), None, "ab", "covers"), (None, Some(sGood), "ab", "covers"), (Some("{"), Some(sGood), "ab", "attestation-unreadable"), (Some(sGood), None, "cd", "attestation-describes-other-manifest"),
            (Some("null"), Some(sGood), "ab", "attestation-unreadable"), (Some("{"), None, "ab", "attestation-unreadable"), (Some("{}"), Some(sGood), "ab", "attestation-did-not-pass"), (None, None, "ab", "no-attestation-in-archive"),
        ] {
            let listDeposits = [frecordMakeDeposit("1", "public", &[("MANIFEST.sha256", sManifest), ("l3_attestation.json", "stale")], optionalsFirst), frecordMakeDeposit("2", "public", &[], optionalsSecond)];
            let jsonRecord = fjsonRecordZenodo(&json!({"sRecordId":"1", "listRecords":[{"sRecordId":"2"}]}), "zenodo", S_NOW, &dictHashes, &listDeposits).unwrap();
            assert_eq!(jsonRecord["dictArchivedAttestation"], json!({"bCoversArchivedManifest":sExpected == "covers", "sReason":sExpected}), "{optionalsFirst:?} {optionalsSecond:?}");
            let jsonHeld = jsonRecord["listDiverged"].as_array().unwrap().iter().find(|jsonEntry| jsonEntry["sPath"] == ".vaibify/l3_attestation.json").unwrap()["sActual"].clone();
            assert_eq!(jsonHeld, json!(optionalsFirst.or(optionalsSecond).map(|sText| fsComputeJournalBytesSha256(sText.as_bytes()))));
        }
    }
}
