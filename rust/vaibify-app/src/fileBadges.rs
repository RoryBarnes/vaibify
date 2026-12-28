//! The marks beside each file in the dashboard: whether GitHub and arXiv hold the file as it is
//! now, whether it is as it was last sent to Overleaf and Zenodo, and what Git says about it here.
#![forbid(unsafe_code)]

use serde_json::{json, Value};
use crate::gitStates::foptionalsFindState;
use crate::imageDeposit::fbIsBlank;
use crate::publishedEnvelope::foptionaltReadPaths;

/// Report whether a check of GitHub or arXiv compares this file at all.
fn fbIsCompared(sPath: &str) -> bool {
    !sPath.starts_with(".vaibify/test_markers/") && !matches!(sPath, ".gitignore" | ".vaibify/outputProvenance.json" | ".vaibify/proofReceipt.json")
}

/// Judge a file by the last comparison with GitHub or arXiv. `none` means that the comparison
/// found no such file there. `unknown` means that nobody has compared the file as it is now:
/// `sContentHash` is its SHA-256 now, and the record holds the one that was compared.
fn fsJudgeCompared(sPath: &str, sContentHash: &str, jsonStatus: &Value) -> &'static str {
    if !fbIsCompared(sPath) { return "not-compared"; }
    if fbIsBlank(&jsonStatus["sLastVerified"]) { return "unknown"; }
    // A damaged record could be the one that says that this file differs.
    let Some((setCompared, setDiverged)) = foptionaltReadPaths(jsonStatus) else { return "unknown" };
    if !setCompared.contains(sPath) { return "unknown"; }
    let sMark = if setDiverged.contains(sPath) {
        let optionaljsonEntry = jsonStatus["listDiverged"].as_array().into_iter().flatten().rev().find(|jsonEntry| jsonEntry["sPath"] == sPath);
        // The one who compares always writes what was found there, and null for no file.
        match optionaljsonEntry.and_then(|jsonEntry| jsonEntry.get("sActual")) {
            Some(Value::Null) => return "none",
            Some(Value::String(sActual)) => if sActual.is_empty() { return "none" } else { "drifted" },
            _ => return "unknown",
        }
    } else { "synced" };
    let bIsAsCompared = !sContentHash.is_empty() && jsonStatus["dictComparedHashes"][sPath] == sContentHash;
    if bIsAsCompared { sMark } else { "unknown" }
}

/// Judge a file by what was last sent to Overleaf or Zenodo. `sHash` is its hash now, or empty
/// if it could not be read, and then nobody knows whether it changed. `tServices` holds the
/// Zenodo service of that deposit and the one in use now. A file sent to another service must be
/// sent again, so it counts as different, although nobody compared it.
fn fsJudgeSent(jsonChosen: &Value, jsonSentHash: &Value, sHash: &str, tServices: (&Value, &str)) -> &'static str {
    if fbIsBlank(jsonChosen) { return "none"; }
    let Some(sSentHash) = jsonSentHash.as_str().filter(|sSent| !sSent.is_empty()) else { return "unknown" };
    if !tServices.1.is_empty() && tServices.0 != tServices.1 { return "drifted"; }
    if sHash.is_empty() { return "unknown"; }
    if sHash == sSentHash { "synced" } else { "drifted" }
}

/// Judge a file by Git's answer here. Without a repository there is no answer.
fn fsJudgeLocal(sPath: &str, jsonRepository: &Value) -> &'static str {
    if jsonRepository["bIsRepo"] != true { return "none"; }
    match foptionalsFindState(jsonRepository, sPath) {
        None | Some("committed") => "synced",
        Some("dirty" | "conflict") => "dirty",
        Some("untracked") => "untracked",
        Some("ignored") => "ignored",
        Some(_) => "drifted",
    }
}

/// Mark one file. `optionaltHashes` is nothing for a file that does not exist, which has no state
/// anywhere. Otherwise it holds the file's hash as Git makes it, which is recorded when a file is
/// sent, and its SHA-256, which is recorded when it is compared; one that is not known is empty.
/// `jsonSent` is what is recorded about sending the file. `optionaljsonArxiv` is nothing for a
/// project without a paper on arXiv.
pub(crate) fn fjsonMarkFile(sPath: &str, optionaltHashes: Option<(&str, &str)>, jsonRepository: &Value, jsonSent: &Value, sZenodoService: &str, jsonGithub: &Value, optionaljsonArxiv: Option<&Value>) -> Value {
    let Some((sHash, sContentHash)) = optionaltHashes else { return json!({"sGithub":"none", "sOverleaf":"none", "sZenodo":"none", "sArxiv":"none", "sGitState":"none"}) };
    json!({
        "sGitState":fsJudgeLocal(sPath, jsonRepository),
        "sGithub":fsJudgeCompared(sPath, sContentHash, jsonGithub),
        "sOverleaf":fsJudgeSent(&jsonSent["bOverleaf"], &jsonSent["sOverleafLastPushedDigest"], sHash, (&Value::Null, "")),
        "sZenodo":fsJudgeSent(&jsonSent["bZenodo"], &jsonSent["sZenodoLastPushedDigest"], sHash, (&jsonSent["sZenodoLastPushedEndpoint"], sZenodoService)),
        "sArxiv":optionaljsonArxiv.map_or("none", |jsonArxiv| fsJudgeCompared(sPath, sContentHash, jsonArxiv)),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnClaimOnlyWhatWasCompared() {
        let jsonStatus = json!({"sLastVerified":"t", "dictComparedHashes":{"same":"c", "other":"c", "gone":"c", "new":"c", "harmed":"c", "empty":"c"}, "listComparedPaths":["same", "other", "gone", "harmed", "empty"], "listDiverged":[{"sPath":"other", "sActual":"h"}, {"sPath":"gone", "sActual":""}, {"sPath":"new", "sActual":"h"}, {"sPath":"harmed"}, {"sPath":"empty", "sActual":null}]});
        for (sPath, sExpected) in [("same", "synced"), ("other", "drifted"), ("gone", "none"), ("empty", "none"), ("harmed", "unknown"), ("new", "unknown"), (".gitignore", "not-compared"), (".vaibify/test_markers/a.json", "not-compared"), (".vaibify/proofReceipt.json", "not-compared")] { assert_eq!(fsJudgeCompared(sPath, "c", &jsonStatus), sExpected, "{sPath}"); }
        for sPath in ["same", "other"] { for sContentHash in ["edited since", ""] { assert_eq!(fsJudgeCompared(sPath, sContentHash, &jsonStatus), "unknown", "{sPath} {sContentHash}"); } }
        for jsonBad in [json!(null), json!({"listComparedPaths":["same"], "dictComparedHashes":{"same":"c"}}), json!({"sLastVerified":"t"}), json!({"sLastVerified":"t", "listComparedPaths":["same"], "listDiverged":[]}), json!({"sLastVerified":"t", "listComparedPaths":["same"], "dictComparedHashes":{"same":"c"}, "listDiverged":[3]})] { assert_eq!(fsJudgeCompared("same", "c", &jsonBad), "unknown", "{jsonBad}"); }
    }

    #[test]
    fn fnClaimOnlyWhatWasSent() {
        let tNone = (&Value::Null, "");
        for (jsonChosen, jsonSentHash, sHash, sExpected) in [(json!(false), json!("h"), "h", "none"), (json!(true), json!(null), "h", "unknown"), (json!(true), json!("h"), "h", "synced"), (json!(true), json!("h"), "i", "drifted"), (json!(true), json!("h"), "", "unknown")] { assert_eq!(fsJudgeSent(&jsonChosen, &jsonSentHash, sHash, tNone), sExpected, "{jsonSentHash} {sHash}"); }
        for (jsonService, sNow, sExpected) in [(json!("sandbox"), "zenodo", "drifted"), (json!(null), "zenodo", "drifted"), (json!("zenodo"), "zenodo", "synced"), (json!("sandbox"), "", "synced")] { assert_eq!(fsJudgeSent(&json!(true), &json!("h"), "h", (&jsonService, sNow)), sExpected, "{jsonService} {sNow}"); }
    }

    #[test]
    fn fnShowTheLocalState() {
        let jsonRepository = json!({"bIsRepo":true, "dictFileStates":{"a":"dirty", "b":"conflict", "c":"uncommitted", "d/":"untracked", "e":"ignored", "f":"committed"}});
        for (sPath, sExpected) in [("a", "dirty"), ("b", "dirty"), ("c", "drifted"), ("d/x", "untracked"), ("e", "ignored"), ("f", "synced"), ("g", "synced")] { assert_eq!(fsJudgeLocal(sPath, &jsonRepository), sExpected, "{sPath}"); }
        assert_eq!(fsJudgeLocal("a", &json!({"bIsRepo":false, "dictFileStates":{"a":"dirty"}})), "none");
    }

    #[test]
    fn fnMarkEachPlaceByItsOwnRecord() {
        let jsonSent = json!({"bOverleaf":true, "sOverleafLastPushedDigest":"h", "bZenodo":true, "sZenodoLastPushedDigest":"h", "sZenodoLastPushedEndpoint":"sandbox"});
        let fjsonRecord = |sActual: &str| json!({"sLastVerified":"t", "listComparedPaths":["a"], "dictComparedHashes":{"a":"c"}, "listDiverged":[{"sPath":"a", "sActual":sActual}]});
        let jsonRepository = json!({"bIsRepo":true, "dictFileStates":{"a":"untracked"}});
        assert_eq!(fjsonMarkFile("a", Some(("h", "c")), &jsonRepository, &jsonSent, "zenodo", &fjsonRecord("x"), Some(&fjsonRecord(""))), json!({"sGitState":"untracked", "sGithub":"drifted", "sOverleaf":"synced", "sZenodo":"drifted", "sArxiv":"none"}));
        assert_eq!(fjsonMarkFile("a", Some(("h", "c")), &jsonRepository, &Value::Null, "", &fjsonRecord("x"), None)["sArxiv"], "none");
        assert!(fjsonMarkFile("a", None, &jsonRepository, &jsonSent, "", &fjsonRecord("x"), Some(&fjsonRecord("x"))).as_object().unwrap().values().all(|jsonMark| jsonMark == "none"));
    }
}
