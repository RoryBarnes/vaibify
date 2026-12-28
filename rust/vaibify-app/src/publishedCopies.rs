//! The Level 2 reasons that concern GitHub and Zenodo: whether each is known to
//! hold the project's published files as they are now, and whether a reader can
//! open it. Everything is judged from the record of the last comparison, and a
//! record that cannot answer asks for a new comparison. Nothing here opens a file.
#![forbid(unsafe_code)]

use std::collections::{BTreeMap, BTreeSet};
use serde_json::{json, Value};
use crate::assessmentPlan::LIST_ENVELOPE;
use crate::imageDeposit::{fbIsBlank, fsTrim};
use crate::publishedEnvelope::{fbIsRecent, foptionaltReadPaths};
use crate::stepRepoPaths::{flistResolvePublishedRepoPaths, fsReadText, fsetCollectDeclaredRepoPaths};

/// The set of compared files that a record must have been made with.
pub(crate) const I_COMPARISON_SCOPE: i64 = 7;

fn fsNameRemote(bZenodo: bool) -> &'static str { if bZenodo { "Zenodo" } else { "GitHub" } }
fn fsNameStaleReason(bZenodo: bool) -> &'static str { if bZenodo { "zenodo-verify-stale" } else { "github-verify-stale" } }

/// Report whether a published file belongs to Level 2. The files needed only to
/// rebuild the project belong to Level 3. A few files are never compared, or are
/// compared without being required.
pub(crate) fn fbBelongsToLevelTwo(sPath: &str) -> bool {
    !LIST_ENVELOPE.contains(&sPath) && !sPath.starts_with(".vaibify/test_markers/")
        && !matches!(sPath, ".vaibify/l3_attestation.json" | ".vaibify/ai_provenance.json" | ".gitignore" | ".vaibify/outputProvenance.json" | ".vaibify/proofReceipt.json")
}

/// List the declared files that Level 2 publishes. The caller hashes them.
pub(crate) fn fsetCollectPublishedPaths(jsonWorkflow: &Value) -> Result<BTreeSet<String>, String> {
    let listSteps = jsonWorkflow["listSteps"].as_array().ok_or("listSteps must be a list")?;
    let mut setPaths = fsetCollectDeclaredRepoPaths(jsonWorkflow, listSteps)?;
    setPaths.retain(|sPath| fbBelongsToLevelTwo(sPath));
    Ok(setPaths)
}

pub(crate) fn fjsonBlockProject(sReason: &str, saFiles: &[&str], sRemedy: &str) -> Value {
    json!({"iLevel":2, "iStepIndex":-1, "sStepLabel":"(workflow)", "sScope":"workflow", "sCriterion":sReason, "listOffendingFiles":saFiles, "listOffendingUpstreamSteps":[], "sRemediationHint":sRemedy})
}

/// Charge `setFiles` to each step that declares one, and the rest to the project.
fn flistChargeFiles(jsonWorkflow: &Value, saLabels: &[String], setFiles: &BTreeSet<&str>, setMustCharge: &BTreeSet<&str>, bSorted: bool, sReason: &str, sRemedy: &str) -> Result<Vec<Value>, String> {
    let listSteps = jsonWorkflow["listSteps"].as_array().ok_or("listSteps must be a list")?;
    if saLabels.len() != listSteps.len() { return Err("Expected one label for each step".into()); }
    let mut setUncharged = setMustCharge.clone();
    let mut listBlockers = Vec::new();
    for (iStep, jsonStep) in listSteps.iter().enumerate() {
        let mut saFound = flistResolvePublishedRepoPaths(jsonStep, jsonWorkflow).map_err(|sError| format!("Step {iStep}: {sError}"))?;
        saFound.retain(|sPath| setFiles.contains(sPath.as_str()));
        if bSorted { saFound.sort(); saFound.dedup(); }
        if saFound.is_empty() { continue; }
        for sPath in &saFound { let _ = setUncharged.remove(sPath.as_str()); }
        let sLabel = jsonStep["sLabel"].as_str().filter(|sStored| !sStored.is_empty()).unwrap_or(&saLabels[iStep]);
        listBlockers.push(json!({"iLevel":2, "iStepIndex":iStep, "sStepLabel":sLabel, "sScope":"step", "sCriterion":sReason, "listOffendingFiles":saFound, "listOffendingUpstreamSteps":[], "sRemediationHint":sRemedy}));
    }
    if !setUncharged.is_empty() { listBlockers.push(fjsonBlockProject(sReason, &setUncharged.into_iter().collect::<Vec<_>>(), sRemedy)); }
    Ok(listBlockers)
}

/// Report whether two descriptions of a GitHub repository agree. An owner or name
/// that `tExpected` leaves empty agrees with any, and so does a branch that either
/// one leaves empty.
fn fbNamesSameRepository(tExpected: (&str, &str, &str), tFound: (&str, &str, &str)) -> bool {
    let fbAgrees = |sExpected: &str, sFound: &str| sExpected.is_empty() || sExpected.to_lowercase() == sFound.to_lowercase();
    fbAgrees(tExpected.0, tFound.0) && fbAgrees(tExpected.1, tFound.1) && (tExpected.2.is_empty() || tFound.2.is_empty() || tExpected.2 == tFound.2)
}

fn ftReadRepository(jsonRemote: &Value) -> Result<(&str, &str, &str), String> {
    if jsonRemote.is_null() { return Ok(("", "", "")); }
    Ok((fsReadText(jsonRemote, "sOwner")?, fsReadText(jsonRemote, "sRepo")?, fsReadText(jsonRemote, "sBranch")?))
}

/// Say why a GitHub record is about another repository or branch than the one the
/// project publishes to now, or nothing if it is the same. The last push from this
/// hub names the repository. A workflow loaded without that is judged by what it
/// declares.
fn foptionalsNameOtherRepository(jsonWorkflow: &Value, jsonRecorded: &Value) -> Result<Option<String>, String> {
    let tDeclared = ftReadRepository(&jsonWorkflow["dictRemotes"]["github"])?;
    let mut tExpected = tDeclared;
    if let Some(jsonPushes) = jsonWorkflow.get("_dictHostGithubBinding") {
        let tPushed = ftReadRepository(&jsonPushes[fsReadText(jsonWorkflow, "sProjectRepoPath")?])?;
        if tPushed.0.is_empty() {
            return Ok(Some("This project has not pushed to GitHub from this hub, so there is no recorded remote to verify against. Push once with Sync \u{2192} Push to GitHub; verification then compares your files to that remote.".into()));
        }
        if !fbNamesSameRepository(tDeclared, tPushed) {
            let sBranch = if tPushed.2.is_empty() { String::new() } else { format!(", branch {}", tPushed.2) };
            return Ok(Some(format!("The GitHub remote this project would verify against is not the one it last pushed to ({}/{}{sBranch}). Push to the remote you intend; verification then follows that push.", tPushed.0, tPushed.1)));
        }
        tExpected = tPushed;
    }
    tExpected.2 = [tExpected.2, tDeclared.2, "main"].into_iter().find(|sBranch| !sBranch.is_empty()).unwrap_or_default();
    let fsRecorded = |sField: &str| if fbIsBlank(&jsonRecorded[sField]) { "" } else { jsonRecorded[sField].as_str().unwrap_or("(unreadable)") };
    let tRecorded = (fsRecorded("sOwner"), fsRecorded("sRepo"), fsRecorded("sBranch"));
    Ok((!fbNamesSameRepository(tExpected, tRecorded)).then(|| format!("Not compared: the last GitHub check compared {}/{}, branch {}, which is not the remote this project publishes to now \u{2014} verify again to check the current one.", tRecorded.0, tRecorded.1, tRecorded.2)))
}

/// Name the Zenodo site that holds the project's record, or would hold a new one.
pub(crate) fn fsNameZenodoSite(jsonWorkflow: &Value) -> Result<&str, String> {
    let jsonZenodo = &jsonWorkflow["dictRemotes"]["zenodo"];
    let sRecorded = if jsonZenodo.is_null() { "" } else { fsReadText(jsonZenodo, "sService")? };
    Ok([sRecorded, fsReadText(jsonWorkflow, "sZenodoService")?, "sandbox"].into_iter().find(|sSite| !sSite.is_empty()).unwrap_or_default())
}

/// Read the identifiers of the Zenodo deposits that a project declares, each once: its
/// main one, then the others in their order. An entry without an identifier is left out.
pub(crate) fn flistReadDeclaredDeposits(jsonZenodo: &Value) -> Vec<String> {
    let mut setSeen = BTreeSet::new();
    let iterDeposits = std::iter::once(jsonZenodo).chain(jsonZenodo["listRecords"].as_array().into_iter().flatten());
    iterDeposits.map(|jsonDeposit| &jsonDeposit["sRecordId"]).filter(|jsonRecord| !fbIsBlank(jsonRecord))
        .map(|jsonRecord| jsonRecord.as_str().map_or_else(|| jsonRecord.to_string(), |sRecord| fsTrim(sRecord).to_string()))
        .filter(|sRecord| !sRecord.is_empty() && setSeen.insert(sRecord.clone())).collect()
}

/// Say why a Zenodo record is about other deposits than the project declares now,
/// or nothing if they are the same.
pub(crate) fn foptionalsNameOtherDeposits(jsonWorkflow: &Value, jsonRecorded: &Value) -> Result<Option<String>, String> {
    let sSite = fsNameZenodoSite(jsonWorkflow)?;
    let jsonZenodo = &jsonWorkflow["dictRemotes"]["zenodo"];
    let setDeclared: BTreeSet<String> = flistReadDeclaredDeposits(jsonZenodo).into_iter().collect();
    if jsonRecorded["sEndpoint"] == sSite && jsonRecorded["listRecordIds"] == json!(setDeclared) { return Ok(None); }
    let fsList = |saRecords: Vec<&str>| if saRecords.is_empty() { "none".to_string() } else { saRecords.join(", ") };
    Ok(Some(format!("Not compared: the last Zenodo check covered record(s) {} on {}, not the record(s) this project declares now ({} on {sSite}) \u{2014} verify again to check them.",
        fsList(jsonRecorded["listRecordIds"].as_array().into_iter().flatten().filter_map(Value::as_str).collect()),
        jsonRecorded["sEndpoint"].as_str().filter(|sFound| !sFound.is_empty()).unwrap_or("an unrecorded instance"), fsList(setDeclared.iter().map(String::as_str).collect()))))
}

/// Say why a record is about another remote than the project's own now, or nothing if it is not.
fn foptionalsNameOtherRemote(jsonWorkflow: &Value, bZenodo: bool, jsonStatus: &Value) -> Result<Option<String>, String> {
    let jsonRecorded = &jsonStatus["dictRemoteIdentity"];
    if !jsonRecorded.is_object() { return Ok(Some(format!("The last {} check did not record which remote it compared \u{2014} verify again.", fsNameRemote(bZenodo)))); }
    if !bZenodo { foptionalsNameOtherRepository(jsonWorkflow, jsonRecorded) } else { foptionalsNameOtherDeposits(jsonWorkflow, jsonRecorded) }
}

/// Report whether a record is less than a day old and covers the present set of files.
fn fbIsCurrent(jsonStatus: &Value, sNow: &str) -> bool {
    jsonStatus["iScopeVersion"] == I_COMPARISON_SCOPE && jsonStatus["sLastVerified"].as_str().is_some_and(|sVerified| fbIsRecent(sVerified, sNow))
}

/// Say why a record is no evidence about the remote as it is now, or nothing if it is.
fn foptionalsRejectRecord(jsonWorkflow: &Value, bZenodo: bool, jsonStatus: &Value, sNow: &str) -> Result<Option<String>, String> {
    if !fbIsCurrent(jsonStatus, sNow) { return Ok(Some(format!("{} sync check is stale \u{2014} re-verify to refresh status", fsNameRemote(bZenodo)))); }
    foptionalsNameOtherRemote(jsonWorkflow, bZenodo, jsonStatus)
}

/// Report whether every published file that could be hashed is still the one compared. A record
/// that holds no hashes cannot tell and does not count against the project, as in Python.
fn fbFilesUnchanged(jsonStatus: &Value, optionaldictHashes: Option<&BTreeMap<String, String>>) -> bool {
    !jsonStatus["dictComparedHashes"].is_object() || optionaldictHashes.is_some_and(|dictHashes| {
        dictHashes.iter().filter(|(sPath, _)| fbBelongsToLevelTwo(sPath)).all(|(sPath, sHash)| jsonStatus["dictComparedHashes"][sPath.as_str()] == **sHash)
    })
}

/// Report whether a record that found no difference proves that the files match. It
/// must add up, and must describe the commit or the site that the project has now.
fn fbProvesMatch(jsonWorkflow: &Value, bZenodo: bool, jsonStatus: &Value, setCompared: &BTreeSet<&str>) -> Result<bool, String> {
    let iDiffering = jsonStatus["listDiverged"].as_array().map_or(0, Vec::len);
    let bAddsUp = jsonStatus["iTotalFiles"].as_u64().is_some_and(|iTotal| iTotal > 0 && jsonStatus["iMatching"].as_u64().and_then(|iMatching| iMatching.checked_add(iDiffering as u64)) == Some(iTotal));
    let bSameSource = if !bZenodo {
        let jsonGithub = &jsonWorkflow["dictRemotes"]["github"];
        let sCommitted = if jsonGithub.is_null() { "" } else { fsReadText(jsonGithub, "sCommittedSha")? };
        if fbIsBlank(&jsonStatus["sCommittedShaVerified"]) { sCommitted.is_empty() } else { jsonStatus["sCommittedShaVerified"] == sCommitted }
    } else { jsonStatus["sEndpointVerified"] == fsNameZenodoSite(jsonWorkflow)? };
    Ok(bAddsUp && bSameSource && setCompared.iter().any(|sPath| fbBelongsToLevelTwo(sPath)))
}

/// List what is wrong with the published copy, given a record that is evidence.
/// `optionaldictHashes` holds the published files' hashes now, without any file
/// that is absent, or nothing if they could not be read.
fn flistJudgeCopy(jsonWorkflow: &Value, saLabels: &[String], bZenodo: bool, jsonStatus: &Value, optionaldictHashes: Option<&BTreeMap<String, String>>) -> Result<Vec<Value>, String> {
    let sName = fsNameRemote(bZenodo);
    let flistAskAgain = |sRemedy: &str| Ok(vec![fjsonBlockProject(fsNameStaleReason(bZenodo), &[], sRemedy)]);
    if !fbFilesUnchanged(jsonStatus, optionaldictHashes) { return flistAskAgain(&format!("Published files changed (or were declared) after the last {sName} check \u{2014} re-verify to compare them")); }
    let sContradicts = if !bZenodo { "GitHub sync check is stale \u{2014} re-verify to refresh status" }
        else { "The last Zenodo check ran against a different instance than this project is configured for, or contradicts itself \u{2014} re-verify to refresh status" };
    let Some((setCompared, setDiffering)) = foptionaltReadPaths(jsonStatus) else { return flistAskAgain(sContradicts); };
    let (sReason, sRemedy) = if !bZenodo { ("not-in-github-mirror", "Published files differ from the GitHub mirror \u{2014} push to clear blocker") }
        else { ("not-in-zenodo-deposit", "Published files differ from the Zenodo deposit \u{2014} archive to clear blocker") };
    let setMustCharge = setCompared.intersection(&setDiffering).copied().filter(|sPath| fbBelongsToLevelTwo(sPath)).collect();
    let listDiffering = flistChargeFiles(jsonWorkflow, saLabels, &setDiffering, &setMustCharge, false, sReason, sRemedy)?;
    if !listDiffering.is_empty() { return Ok(listDiffering); }
    if bZenodo && jsonStatus["sZenodoDoi"].as_str().is_none_or(str::is_empty) {
        return Ok(vec![fjsonBlockProject(sReason, &[], "No Zenodo DOI is recorded for this project \u{2014} archive to a deposit, then re-verify")]);
    }
    if fbProvesMatch(jsonWorkflow, bZenodo, jsonStatus, &setCompared)? { Ok(Vec::new()) } else { flistAskAgain(sContradicts) }
}

/// List the reasons that one remote gives against Level 2, its files first and
/// then whether a reader can open it. `jsonStatus` is the record of the last
/// comparison, or null.
pub(crate) fn flistJudgeRemote(jsonWorkflow: &Value, saLabels: &[String], bZenodo: bool, jsonStatus: &Value, sNow: &str, optionaldictHashes: Option<&BTreeMap<String, String>>) -> Result<Vec<Value>, String> {
    if let Some(sWhy) = foptionalsRejectRecord(jsonWorkflow, bZenodo, jsonStatus, sNow)? { return Ok(vec![fjsonBlockProject(fsNameStaleReason(bZenodo), &[], &sWhy)]); }
    let bWithheld = bZenodo && !fbIsBlank(&jsonStatus["bComparisonWithheld"]);
    let mut listBlockers = if bWithheld { Vec::new() } else { flistJudgeCopy(jsonWorkflow, saLabels, bZenodo, jsonStatus, optionaldictHashes)? };
    let (sName, jsonAccess) = (fsNameRemote(bZenodo), &jsonStatus["dictPublicAccess"]);
    match jsonAccess["sState"].as_str() {
        Some("public") => {}
        Some("not-public") => listBlockers.push(fjsonBlockProject(if !bZenodo { "github-repository-not-public" } else { "zenodo-archive-not-public" }, &[], jsonAccess["sReason"].as_str().unwrap_or_default())),
        _ if jsonAccess.is_object() => listBlockers.push(fjsonBlockProject(fsNameStaleReason(bZenodo), &[], &format!("The last {sName} check recorded no verdict about readers \u{2014} verify again."))),
        _ => listBlockers.push(fjsonBlockProject(fsNameStaleReason(bZenodo), &[], &format!("The last {sName} check was made before vaibify asked what a reader is served \u{2014} verify again."))),
    }
    Ok(listBlockers)
}

fn fjsonStateAnswer(sState: &str, sReason: &str) -> Value { json!({"sState":sState, "sReason":sReason}) }

/// Say in the words of a status row why a record answers nothing now, or nothing if it does.
fn foptionalsDescribeGap(jsonWorkflow: &Value, bZenodo: bool, jsonStatus: &Value, sNow: &str) -> Result<Option<String>, String> {
    let sName = fsNameRemote(bZenodo);
    if fbIsBlank(&jsonStatus["sLastVerified"]) { return Ok(Some(format!("{sName} has not been checked yet \u{2014} verify to check it."))); }
    if !fbIsCurrent(jsonStatus, sNow) { return Ok(Some(format!("The last {sName} check is out of date \u{2014} verify again to refresh it."))); }
    foptionalsNameOtherRemote(jsonWorkflow, bZenodo, jsonStatus)
}

/// Say whether a reader without a login can open the published copy: `public`, `not-public`,
/// or `unknown` with the reason.
pub(crate) fn fjsonDescribeAccess(jsonWorkflow: &Value, bZenodo: bool, jsonStatus: &Value, sNow: &str) -> Result<Value, String> {
    if let Some(sGap) = foptionalsDescribeGap(jsonWorkflow, bZenodo, jsonStatus, sNow)? { return Ok(fjsonStateAnswer("unknown", &sGap)); }
    let (sName, jsonAccess) = (fsNameRemote(bZenodo), &jsonStatus["dictPublicAccess"]);
    if !jsonAccess.is_object() { return Ok(fjsonStateAnswer("unknown", &format!("The last {sName} check was made before vaibify asked what a reader is served \u{2014} verify again."))); }
    Ok(match jsonAccess["sState"].as_str() {
        Some(sState @ ("public" | "not-public")) => fjsonStateAnswer(sState, jsonAccess["sReason"].as_str().unwrap_or_default()),
        _ => fjsonStateAnswer("unknown", &format!("The last {sName} check recorded no verdict about readers \u{2014} verify again.")),
    })
}

/// Say whether the published copy holds the project's files as they are now: `matched`,
/// `differs`, or `unknown` with the reason. A comparison that was withheld is `unknown`.
pub(crate) fn fjsonDescribeCopy(jsonWorkflow: &Value, bZenodo: bool, jsonStatus: &Value, sNow: &str, optionaldictHashes: Option<&BTreeMap<String, String>>) -> Result<Value, String> {
    if let Some(sGap) = foptionalsDescribeGap(jsonWorkflow, bZenodo, jsonStatus, sNow)? { return Ok(fjsonStateAnswer("unknown", &sGap)); }
    let sName = fsNameRemote(bZenodo);
    if !fbIsBlank(&jsonStatus["bComparisonWithheld"]) { return Ok(fjsonStateAnswer("unknown", &format!("Not compared: {}", jsonStatus["dictPublicAccess"]["sReason"].as_str().unwrap_or_default()))); }
    if !fbFilesUnchanged(jsonStatus, optionaldictHashes) { return Ok(fjsonStateAnswer("unknown", &format!("Published files changed (or were declared) after the last {sName} check \u{2014} verify again to compare them."))); }
    let sContradicts = format!("The last {sName} check no longer answers for this project (a commit recorded since, or a record that contradicts itself) \u{2014} verify again.");
    let Some((setCompared, setDiffering)) = foptionaltReadPaths(jsonStatus) else { return Ok(fjsonStateAnswer("unknown", &sContradicts)); };
    let saDiffering: Vec<&str> = setCompared.intersection(&setDiffering).copied().filter(|sPath| fbBelongsToLevelTwo(sPath)).collect();
    if !saDiffering.is_empty() {
        let sMore = if saDiffering.len() > 5 { " \u{2026}" } else { "" };
        return Ok(fjsonStateAnswer("differs", &format!("{} published file(s) differ from {sName}: {}{sMore}", saDiffering.len(), saDiffering[..saDiffering.len().min(5)].join(", "))));
    }
    if bZenodo && jsonStatus["sZenodoDoi"].as_str().is_none_or(str::is_empty) { return Ok(fjsonStateAnswer("differs", "No Zenodo DOI is recorded for this project \u{2014} archive to a deposit, then verify again.")); }
    Ok(if fbProvesMatch(jsonWorkflow, bZenodo, jsonStatus, &setCompared)? { fjsonStateAnswer("matched", &format!("Every published file matches {sName}.")) } else { fjsonStateAnswer("unknown", &sContradicts) })
}

/// List the published files that share a name. A Zenodo deposit has no folders,
/// so one would replace the other.
pub(crate) fn flistFindSharedNames(jsonWorkflow: &Value, saLabels: &[String]) -> Result<Vec<Value>, String> {
    let setPaths = fsetCollectPublishedPaths(jsonWorkflow)?;
    let mut dictByName: BTreeMap<&str, Vec<&str>> = BTreeMap::new();
    for sPath in &setPaths { dictByName.entry(sPath.rsplit('/').next().unwrap_or_default()).or_default().push(sPath); }
    dictByName.retain(|_, saPaths| saPaths.len() > 1);
    if dictByName.is_empty() { return Ok(Vec::new()); }
    let sGroups = dictByName.values().map(|saPaths| saPaths.join(", ")).collect::<Vec<_>>().join("; ");
    let setShared = dictByName.into_values().flatten().collect();
    flistChargeFiles(jsonWorkflow, saLabels, &setShared, &setShared, true, "basename-collision", &format!("A Zenodo deposit is flat, so files sharing a name overwrite each other: {sGroups}. Rename one of each."))
}

#[cfg(test)]
mod tests {
    use super::*;

    const S_NOW: &str = "2026-12-27T12:00:00+00:00";

    /// A project whose two files match both remotes, with the record of each check.
    fn fjsonMakeProject() -> Value {
        json!({"listSteps":[{"sDirectory":"a", "saOutputDataFiles":["o.csv"]}, {"sDirectory":"b", "saOutputDataFiles":["p.csv"]}], "sProjectRepoPath":"/workspace/P",
            "dictRemotes":{"github":{"sOwner":"Owner", "sRepo":"Repo", "sCommittedSha":"c1"}, "zenodo":{"sRecordId":" 12 ", "sService":"zenodo", "listRecords":[{"sRecordId":7}, {"sRecordId":"12"}]}}})
    }

    fn fjsonMakeRecord(bZenodo: bool) -> Value {
        json!({"sLastVerified":"2026-12-27T11:00:00Z", "iScopeVersion":7, "iTotalFiles":3, "iMatching":3, "listDiverged":[], "listComparedPaths":["a/o.csv", "b/p.csv", "Dockerfile"],
            "dictComparedHashes":{"a/o.csv":"1", "b/p.csv":"2"}, "dictPublicAccess":{"sState":"public"}, "sCommittedShaVerified":"c1", "sEndpointVerified":"zenodo", "sZenodoDoi":"10.1/x",
            "dictRemoteIdentity":if bZenodo { json!({"sEndpoint":"zenodo", "listRecordIds":["12", "7"]}) } else { json!({"sOwner":"owner", "sRepo":"repo", "sBranch":"main"}) }})
    }

    fn fsListReasons(listBlockers: &[Value]) -> String {
        listBlockers.iter().map(|jsonBlocker| format!("{} {} {}", jsonBlocker["iStepIndex"], jsonBlocker["sCriterion"].as_str().unwrap(), jsonBlocker["listOffendingFiles"])).collect::<Vec<_>>().join("; ")
    }

    /// Judge one remote after changing one field of the project or of its record.
    fn flistJudgeAfter(bZenodo: bool, sPath: &str, jsonValue: Value) -> Vec<Value> {
        let mut jsonBoth = json!({"project":fjsonMakeProject(), "record":fjsonMakeRecord(bZenodo)});
        let (sParent, sField) = sPath.rsplit_once('/').unwrap();
        jsonBoth.pointer_mut(sParent).unwrap()[sField] = jsonValue;
        let dictHashes = BTreeMap::from([("a/o.csv".to_string(), "1".to_string()), ("b/p.csv".to_string(), "2".to_string())]);
        flistJudgeRemote(&jsonBoth["project"], &["A01".into(), "A02".into()], bZenodo, &jsonBoth["record"], S_NOW, Some(&dictHashes)).unwrap()
    }

    #[test]
    fn fnAcceptOnlyARecordThatStillAnswers() {
        for bZenodo in [false, true] {
            assert_eq!(flistJudgeAfter(bZenodo, "/record/unused", json!(1)), Vec::<Value>::new());
            for (sPath, jsonValue, sHint) in [
                ("/record/iScopeVersion", json!(6), "sync check is stale"), ("/record/sLastVerified", json!("2026-12-26T11:00:00Z"), "sync check is stale"), ("/record/sLastVerified", Value::Null, "sync check is stale"),
                ("/record/dictRemoteIdentity", Value::Null, "did not record which remote"), ("/record/dictComparedHashes", json!({"a/o.csv":"old", "b/p.csv":"2"}), "changed (or were declared)"),
                ("/record/dictComparedHashes", json!({"a/o.csv":"1"}), "changed (or were declared)"), ("/record/iMatching", json!(2), "re-verify to refresh"), ("/record/iTotalFiles", json!(0), "re-verify to refresh"),
                ("/record/listComparedPaths", json!(["Dockerfile"]), "re-verify to refresh"), ("/record/listDiverged", json!([{}]), "re-verify to refresh"),
                ("/record/dictPublicAccess", Value::Null, "before vaibify asked"), ("/record/dictPublicAccess", json!({}), "no verdict about readers"),
            ] {
                let listBlockers = flistJudgeAfter(bZenodo, sPath, jsonValue);
                assert_eq!(fsListReasons(&listBlockers), if bZenodo { "-1 zenodo-verify-stale []" } else { "-1 github-verify-stale []" }, "{sPath}");
                assert!(listBlockers[0]["sRemediationHint"].as_str().unwrap().contains(sHint), "{sPath} {listBlockers:?}");
            }
        }
        assert_eq!(flistJudgeAfter(false, "/record/dictComparedHashes", Value::Null), Vec::<Value>::new());
        let listUnread = flistJudgeRemote(&fjsonMakeProject(), &["A01".into(), "A02".into()], false, &fjsonMakeRecord(false), S_NOW, None).unwrap();
        assert_eq!(fsListReasons(&listUnread), "-1 github-verify-stale []");
    }

    #[test]
    fn fnNoticeWhenTheProjectMovedToAnotherRemote() {
        for (bZenodo, sPath, jsonValue, sHint) in [
            (false, "/record/dictRemoteIdentity", json!({"sOwner":"Owner", "sRepo":"Repo", "sBranch":7}), "branch (unreadable), which is not"),
            (false, "/record/sCommittedShaVerified", json!("c0"), "is stale"), (true, "/record/sEndpointVerified", json!("sandbox"), "different instance"), (true, "/record/sZenodoDoi", json!(""), "No Zenodo DOI"),
            (false, "/record/dictRemoteIdentity", json!({"sOwner":"Owner", "sRepo":"Repo", "sBranch":"work"}), "Not compared"),
            (false, "/project/dictRemotes/github/sBranch", json!("work"), "owner/repo, branch main"), (false, "/project/dictRemotes/github/sRepo", json!("Other"), "Not compared"),
            (false, "/project/_dictHostGithubBinding", json!({}), "has not pushed"), (false, "/project/_dictHostGithubBinding", json!({"/workspace/P":{"sOwner":"Owner", "sRepo":"Moved", "sBranch":"b"}}), "(Owner/Moved, branch b)"),
            (false, "/project/_dictHostGithubBinding", json!({"/workspace/P":{"sOwner":"Owner", "sRepo":"Repo", "sBranch":"b"}}), "Not compared"),
            (true, "/project/dictRemotes/zenodo/sService", json!("sandbox"), "12, 7 on zenodo, not the record(s) this project declares now (12, 7 on sandbox)"), (true, "/project/dictRemotes/zenodo/listRecords", Value::Null, "(12 on zenodo)"),
        ] {
            let listBlockers = flistJudgeAfter(bZenodo, sPath, jsonValue);
            assert_eq!(listBlockers.len(), 1, "{sPath}");
            assert!(listBlockers[0]["sRemediationHint"].as_str().unwrap().contains(sHint), "{sPath} {listBlockers:?}");
        }
        for (jsonVerified, iExpected) in [(json!(7), 1), (json!(["c"]), 1), (json!(""), 0), (Value::Null, 0)] {
            let (mut jsonProject, mut jsonRecord) = (fjsonMakeProject(), fjsonMakeRecord(false));
            jsonProject["dictRemotes"]["github"]["sCommittedSha"] = Value::Null;
            jsonRecord["sCommittedShaVerified"] = jsonVerified;
            let dictHashes = BTreeMap::from([("a/o.csv".to_string(), "1".to_string())]);
            assert_eq!(flistJudgeRemote(&jsonProject, &["A01".into(), "A02".into()], false, &jsonRecord, S_NOW, Some(&dictHashes)).unwrap().len(), iExpected, "{jsonRecord}");
        }
        assert_eq!(flistJudgeAfter(false, "/project/_dictHostGithubBinding", json!({"/workspace/P":{"sOwner":"OWNER", "sRepo":"repo"}})), Vec::<Value>::new());
    }

    #[test]
    fn fnChargeADifferenceToTheStepThatOwnsTheFile() {
        for (jsonDiffering, sExpected) in [
            (json!([{"sPath":"b/p.csv"}]), "1 not-in-github-mirror [\"b/p.csv\"]"), (json!([{"sPath":"Dockerfile"}]), ""), (json!([{"sPath":"never/compared"}]), ""),
        ] {
            let mut jsonRecord = fjsonMakeRecord(false);
            jsonRecord["listDiverged"] = jsonDiffering;
            jsonRecord["iMatching"] = json!(2);
            assert_eq!(fsListReasons(&flistJudgeRemote(&fjsonMakeProject(), &["A01".into(), "A02".into()], false, &jsonRecord, S_NOW, Some(&BTreeMap::new())).unwrap()), sExpected);
            jsonRecord["listComparedPaths"] = json!(["a/o.csv", "b/p.csv", ".vaibify/projects/p.json"]);
            jsonRecord["listDiverged"] = json!([{"sPath":".vaibify/projects/p.json"}]);
            assert_eq!(fsListReasons(&flistJudgeRemote(&fjsonMakeProject(), &["A01".into(), "A02".into()], false, &jsonRecord, S_NOW, Some(&BTreeMap::new())).unwrap()), "-1 not-in-github-mirror [\".vaibify/projects/p.json\"]");
        }
    }

    #[test]
    fn fnReportWhatAReaderCannotOpen() {
        for bZenodo in [false, true] {
            let listBlockers = flistJudgeAfter(bZenodo, "/record/dictPublicAccess", json!({"sState":"not-public", "sReason":"Closed."}));
            assert_eq!(fsListReasons(&listBlockers), if bZenodo { "-1 zenodo-archive-not-public []" } else { "-1 github-repository-not-public []" });
            assert_eq!(listBlockers[0]["sRemediationHint"], "Closed.");
        }
        let mut jsonRecord = fjsonMakeRecord(true);
        for jsonWithheld in [json!(true), json!(1)] {
            jsonRecord["bComparisonWithheld"] = jsonWithheld;
            jsonRecord["iTotalFiles"] = json!(0);
            assert_eq!(flistJudgeRemote(&fjsonMakeProject(), &["A01".into(), "A02".into()], true, &jsonRecord, S_NOW, None).unwrap(), Vec::<Value>::new());
        }
    }

    #[test]
    fn fnFindFilesThatShareAName() {
        let mut jsonProject = fjsonMakeProject();
        assert_eq!(flistFindSharedNames(&jsonProject, &["A01".into(), "A02".into()]).unwrap(), Vec::<Value>::new());
        jsonProject["listSteps"][1]["saPlotFiles"] = json!(["o.csv"]);
        let listBlockers = flistFindSharedNames(&jsonProject, &["A01".into(), "A02".into()]).unwrap();
        assert_eq!(fsListReasons(&listBlockers), "0 basename-collision [\"a/o.csv\"]; 1 basename-collision [\"b/o.csv\"]");
        assert!(listBlockers[0]["sRemediationHint"].as_str().unwrap().contains("a/o.csv, b/o.csv. Rename"));
    }

    #[test]
    fn fnSayWhatIsKnownOfThePublishedCopy() {
        let ftDescribe = |bZenodo: bool, sPath: &str, jsonValue: Value| {
            let mut jsonBoth = json!({"project":fjsonMakeProject(), "record":fjsonMakeRecord(bZenodo)});
            let (sParent, sField) = sPath.rsplit_once('/').unwrap();
            jsonBoth.pointer_mut(sParent).unwrap()[sField] = jsonValue;
            let dictHashes = BTreeMap::from([("a/o.csv".to_string(), "1".to_string())]);
            let fsJoin = |jsonAnswer: Value| format!("{}: {}", jsonAnswer["sState"].as_str().unwrap(), jsonAnswer["sReason"].as_str().unwrap());
            (fsJoin(fjsonDescribeCopy(&jsonBoth["project"], bZenodo, &jsonBoth["record"], S_NOW, Some(&dictHashes)).unwrap()), fsJoin(fjsonDescribeAccess(&jsonBoth["project"], bZenodo, &jsonBoth["record"], S_NOW).unwrap()))
        };
        for bZenodo in [false, true] {
            let (sCopy, sAccess) = ftDescribe(bZenodo, "/record/unused", json!(1));
            assert!(sCopy.starts_with("matched: Every published file matches") && sAccess == "public: ", "{sCopy} {sAccess}");
            for (sPath, jsonValue, sReason) in [("/record/sLastVerified", Value::Null, "has not been checked yet"), ("/record/sLastVerified", json!("2026-12-26T11:00:00Z"), "is out of date"), ("/record/iScopeVersion", json!(6), "is out of date"), ("/record/dictRemoteIdentity", Value::Null, "did not record which remote")] {
                let (sCopy, sAccess) = ftDescribe(bZenodo, sPath, jsonValue);
                assert!(sCopy.starts_with("unknown: ") && sCopy.contains(sReason) && sCopy == sAccess, "{sPath} {sCopy} {sAccess}");
            }
            for (sPath, jsonValue, sExpected) in [("/record/bComparisonWithheld", json!(true), "unknown: Not compared: "), ("/record/dictComparedHashes", json!({}), "unknown: Published files changed"), ("/record/iMatching", json!(2), "unknown: The last"), ("/record/listDiverged", json!([{}]), "unknown: The last"), ("/record/listDiverged", json!([{"sPath":"b/p.csv"}, {"sPath":"Dockerfile"}]), "differs: 1 published file(s) differ from")] {
                let (sCopy, sAccess) = ftDescribe(bZenodo, sPath, jsonValue);
                assert!(sCopy.starts_with(sExpected) && sAccess == "public: ", "{sPath} {sCopy} {sAccess}");
            }
            for (jsonValue, sExpected) in [(json!({"sState":"not-public", "sReason":"Closed."}), "not-public: Closed."), (Value::Null, "before vaibify asked"), (json!({"sState":"odd"}), "no verdict about readers")] { assert!(ftDescribe(bZenodo, "/record/dictPublicAccess", jsonValue).1.contains(sExpected)); }
        }
        assert!(ftDescribe(true, "/record/sZenodoDoi", Value::Null).0.starts_with("differs: No Zenodo DOI"));
        assert!(ftDescribe(false, "/record/sCommittedShaVerified", json!("c0")).0.starts_with("unknown: The last GitHub check no longer"));
        let mut jsonRecord = fjsonMakeRecord(false);
        jsonRecord["listComparedPaths"] = json!(["1", "2", "3", "4", "5", "6"]);
        jsonRecord["listDiverged"] = json!([{"sPath":"6"}, {"sPath":"1"}, {"sPath":"2"}, {"sPath":"3"}, {"sPath":"4"}, {"sPath":"5"}]);
        assert_eq!(fjsonDescribeCopy(&fjsonMakeProject(), false, &jsonRecord, S_NOW, Some(&BTreeMap::new())).unwrap()["sReason"], "6 published file(s) differ from GitHub: 1, 2, 3, 4, 5 \u{2026}");
    }
}
