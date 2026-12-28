//! The receipt archived with a deposit: what vaibify saw of Level 2 at one moment, never a
//! claim about now. Its layout is permanent, and one observation always gives the same
//! bytes. Nothing here reads a file, asks a service or looks at the clock.
#![forbid(unsafe_code)]

use std::collections::{BTreeMap, BTreeSet};
use serde_json::{json, Value};
use crate::imageDeposit::fbIsBlank;
use crate::proofCatalog::flistDeriveFromObservation;
use crate::publishedCopies::{fbBelongsToLevelTwo, foptionalsNameOtherDeposits, I_COMPARISON_SCOPE};
use crate::rerunGrading::{flistReadNames, flistRequire};
use crate::stepRepoPaths::fsReadText;

const S_RECORDS: &str = "vaibify's Level 2 verdicts at the moment in dictObservation.sEvaluatedAtUtc. A record of what was observed, not a claim about now.";
const S_COMPLETED_ALONE: &str = "Level 2 was met against the declared records named in dictEvidence.zenodo, and the checkpoint version alone holds every Level 2 file.";
const S_COMPLETED_TOGETHER: &str = "Level 2 was met against the declared records together; the checkpoint version alone lacks the files listed in dictCompletes.listCheckpointLacks.";
const S_FIRST: &str = "No archive existed before this one. Level 2 requires the files to match an archive, which this deposit is the first to provide; a completion version records whether they do.";
const S_LATER: &str = "Level 2 was checked against the previously declared records (see dictEvidence.zenodo). This version is what the next verify compares the files with.";
const SA_OBSERVED: [&str; 8] = ["sEvaluatedAtUtc", "sInputs", "sInputsReason", "bCoherent", "listChangedReads", "iPublicationScopeVersion", "iCriteriaVersion", "fMaxStaleHours"];

/// Read an object that may be missing. Any other value that is not an object is an error.
fn fjsonReadObject(jsonParent: &Value, sField: &str) -> Result<Value, String> {
    match &jsonParent[sField] {
        Value::Null => Ok(json!({})),
        jsonFound @ Value::Object(_) => Ok(jsonFound.clone()),
        _ => Err(format!("{sField} must be an object")),
    }
}

/// Read the record of one service. A service that was never checked has an empty one, but
/// an observation without any records is damaged, and must not read as nothing to report.
fn fjsonReadRecord(jsonObservation: &Value, sService: &str) -> Result<Value, String> {
    if !jsonObservation["dictRecords"].is_object() { return Err("the observation lacks dictRecords".into()); }
    fjsonReadObject(&jsonObservation["dictRecords"], sService)
}

/// Read a list that may be missing.
fn flistReadObjects(jsonParent: &Value, sField: &str) -> Result<Vec<Value>, String> {
    if jsonParent[sField].is_null() { Ok(Vec::new()) } else { flistRequire(jsonParent, sField).cloned() }
}

fn fjsonTakeTexts(jsonSource: &Value, saFields: &[&str]) -> Result<Value, String> {
    let mut jsonTaken = json!({});
    for sField in saFields { jsonTaken[*sField] = json!(fsReadText(jsonSource, sField)?); }
    Ok(jsonTaken)
}

/// Make the receipt. `jsonArchive` describes the deposit that receives it. A completion
/// also needs `jsonCompletes`, and an observation that held still and met Level 2.
pub(crate) fn fjsonBuildReceipt(jsonObservation: &Value, sKind: &str, jsonArchive: &Value, jsonCompletes: &Value) -> Result<Value, String> {
    let bCompletion = match (sKind, jsonCompletes) { ("completion", Value::Object(_)) => true, ("checkpoint", Value::Null) => false, _ => return Err("a completion, and only a completion, names what it completes".into()) };
    if bCompletion && (jsonObservation["bCoherent"] != true || jsonObservation["dictVerdict"]["bAtLeastLevel2"] != true) { return Err("only an observation that held still and met Level 2 can complete an archive".into()); }
    let sCircumstance = match (bCompletion, jsonCompletes["bCheckpointAloneSuffices"] == true) {
        (true, true) => S_COMPLETED_ALONE,
        (true, false) => S_COMPLETED_TOGETHER,
        _ if fsReadText(jsonArchive, "sFollowsRecordId")?.is_empty() => S_FIRST,
        _ => S_LATER,
    };
    let mut jsonObserved = json!({});
    for sField in SA_OBSERVED { jsonObserved[sField] = jsonObservation.get(sField).ok_or_else(|| format!("the observation lacks {sField}"))?.clone(); }
    for sField in ["dictWorkflowIdentity", "dictVerdict"] { if !jsonObservation[sField].is_object() { return Err(format!("{sField} must be an object")); } }
    if !jsonObservation["fMaxStaleHours"].is_f64() { return Err("fMaxStaleHours must be a decimal number".into()); }
    let mut jsonHolder = fjsonTakeTexts(jsonArchive, &["sEndpoint", "sConceptDoi", "sFollowsRecordId"])?;
    let mut listContents = Vec::new();
    for jsonFile in flistReadObjects(jsonArchive, "listContents")? {
        let mut jsonTaken = fjsonTakeTexts(&jsonFile, &["sKey", "sRepoPath", "sSha256", "sMd5"])?;
        jsonTaken["iSizeBytes"] = json!(if jsonFile["iSizeBytes"].is_null() { 0 } else { jsonFile["iSizeBytes"].as_u64().ok_or("iSizeBytes must be a whole number")? });
        listContents.push(jsonTaken);
    }
    jsonHolder["listContents"] = json!(listContents);
    Ok(json!({"iSchemaVersion":1, "sKind":sKind, "sWhatThisRecords":S_RECORDS, "sCircumstance":sCircumstance, "dictObservation":jsonObserved, "dictVaibify":fjsonReadObject(jsonObservation, "dictVaibify")?,
        "dictWorkflow":jsonObservation["dictWorkflowIdentity"], "dictVerdict":jsonObservation["dictVerdict"], "listRequirements":flistDeriveFromObservation(jsonObservation)?,
        "dictEvidence":fjsonBuildEvidence(jsonObservation)?, "dictArchive":jsonHolder, "dictCompletes":jsonCompletes}))
}

fn fjsonBuildEvidence(jsonObservation: &Value) -> Result<Value, String> {
    let jsonConditions = &jsonObservation["dictApplicability"];
    let mut jsonEvidence = json!({"github":fjsonBuildRemoteEvidence(jsonObservation, "github")?, "zenodo":fjsonBuildRemoteEvidence(jsonObservation, "zenodo")?});
    if jsonConditions["overleaf-bound"] == true { jsonEvidence["overleaf"] = fjsonBuildOverleafEvidence(jsonObservation)?; }
    if jsonConditions["arxiv-recorded"] == true { jsonEvidence["arxiv"] = fjsonBuildArxivEvidence(&jsonObservation["dictManuscript"])?; }
    Ok(jsonEvidence)
}

/// Describe GitHub or Zenodo: which remote, what a reader is served, and every file.
fn fjsonBuildRemoteEvidence(jsonObservation: &Value, sService: &str) -> Result<Value, String> {
    let jsonRecord = fjsonReadRecord(jsonObservation, sService)?;
    let jsonRemote = fjsonReadObject(&jsonRecord, "dictRemoteIdentity")?;
    let jsonGaps = &jsonObservation["dictGaps"];
    let fjsonFindAnswer = |sField: &str| Some(&jsonGaps[sField][sService]).filter(|jsonAnswer| jsonAnswer.is_object()).cloned().ok_or_else(|| format!("{sField} says nothing about {sService}"));
    let mut jsonEvidence = json!({"sCheckedAtUtc":fsReadText(&jsonRecord, "sLastVerified")?, "dictPublicAccess":fjsonFindAnswer("dictPublicAccessStates")?, "dictPublishedCopy":fjsonFindAnswer("dictPublishedCopyStates")?,
        "dictComparison":fjsonBuildComparison(&jsonRecord, sService == "zenodo")?});
    if sService == "github" {
        jsonEvidence["dictRemote"] = fjsonTakeTexts(&jsonRemote, &["sOwner", "sRepo", "sBranch"])?;
        jsonEvidence["sCommittedShaVerified"] = json!(fsReadText(&jsonRecord, "sCommittedShaVerified")?);
        return Ok(jsonEvidence);
    }
    jsonEvidence["dictRemote"] = json!({"sEndpoint":fsReadText(&jsonRemote, "sEndpoint")?, "listRecordIds":flistReadNames(&jsonRemote, "listRecordIds")?});
    let listAsked = flistReadObjects(&fjsonReadObject(&jsonRecord, "dictPublicAccess")?, "listRecords")?;
    jsonEvidence["dictPublicAccess"]["listRecords"] = json!(listAsked.iter().map(|jsonAsked| fjsonTakeTexts(jsonAsked, &["sRecordId", "sState", "sReason"])).collect::<Result<Vec<Value>, String>>()?);
    jsonEvidence["sDoi"] = json!(fsReadText(&jsonRecord, "sZenodoDoi")?);
    Ok(jsonEvidence)
}

/// List the Level 2 files that a record compared, in order.
fn fsetReadCompared(jsonRecord: &Value) -> Result<BTreeSet<&str>, String> {
    Ok(flistReadNames(jsonRecord, "listComparedPaths")?.into_iter().filter(|sPath| fbBelongsToLevelTwo(sPath)).collect())
}

/// Say of each compared file whether the published copy matched, differed or was absent.
fn fjsonBuildComparison(jsonRecord: &Value, bZenodo: bool) -> Result<Value, String> {
    let jsonHashes = fjsonReadObject(jsonRecord, "dictComparedHashes")?;
    let listDiverged = flistReadObjects(jsonRecord, "listDiverged")?;
    let mut dictDiverged = BTreeMap::new();
    for jsonEntry in &listDiverged {
        let sPath = fsReadText(jsonEntry, "sPath")?;
        if sPath.is_empty() { return Err("a file that differs has no name".into()); }
        let _ = dictDiverged.insert(sPath, jsonEntry);
    }
    let jsonRemote = fjsonReadObject(jsonRecord, "dictRemoteIdentity")?;
    let saRecords = flistReadNames(&jsonRemote, "listRecordIds")?;
    let mut listOutcomes = Vec::new();
    for sPath in fsetReadCompared(jsonRecord)? {
        let sHash = fsReadText(&jsonHashes, sPath)?;
        let (sExpected, sObserved, sOutcome) = match dictDiverged.get(sPath) {
            None => (sHash, sHash, "matched"),
            Some(jsonEntry) => {
                let sActual = fsReadText(jsonEntry, "sActual")?;
                (if sHash.is_empty() { fsReadText(jsonEntry, "sExpected")? } else { sHash }, sActual, if sActual.is_empty() { "absent" } else { "differs" })
            }
        };
        let mut jsonOutcome = json!({"sPath":sPath, "sExpectedSha256":sExpected, "sObservedSha256":sObserved, "sOutcome":sOutcome});
        if bZenodo { jsonOutcome["sMatchedInRecordId"] = json!(if sOutcome == "matched" && saRecords.len() == 1 { saRecords[0] } else { "" }); }
        listOutcomes.push(jsonOutcome);
    }
    Ok(json!({"bWithheld":!fbIsBlank(&jsonRecord["bComparisonWithheld"]), "listOutcomes":listOutcomes}))
}

/// Describe the comparison with Overleaf. The receipt is public, so it never names the
/// Overleaf project.
fn fjsonBuildOverleafEvidence(jsonObservation: &Value) -> Result<Value, String> {
    let jsonRecord = fjsonReadRecord(jsonObservation, "overleaf")?;
    let jsonManuscript = &jsonObservation["dictManuscript"];
    let fiReadCount = |sField: &str| if jsonRecord[sField].is_null() { Ok(0) } else { jsonRecord[sField].as_u64().ok_or_else(|| format!("{sField} must be a whole number")) };
    let listDiverged = flistReadObjects(&jsonRecord, "listDiverged")?;
    let mut saDiverged = listDiverged.iter().map(|jsonEntry| fsReadText(jsonEntry, "sPath")).collect::<Result<Vec<&str>, String>>()?;
    saDiverged.sort_unstable();
    let mut listMoving = Vec::new();
    for jsonBlocker in flistRequire(jsonObservation, "listLevel2Blockers")?.iter().filter(|jsonBlocker| jsonBlocker["sCriterion"] == "figure-not-frozen") {
        listMoving.push(json!({"sStepLabel":fsReadText(jsonBlocker, "sStepLabel")?, "listFigures":flistReadNames(jsonBlocker, "listOffendingFiles")?}));
    }
    Ok(json!({"sCheckedAtUtc":fsReadText(&jsonRecord, "sLastVerified")?, "bFresh":jsonObservation["dictRecordFresh"]["overleaf"] == true, "bScopeCurrent":jsonRecord["iScopeVersion"] == I_COMPARISON_SCOPE,
        "iMatching":fiReadCount("iMatching")?, "iTotalFiles":fiReadCount("iTotalFiles")?, "listDivergedPaths":saDiverged,
        "sLastPushCommit":fsReadText(jsonManuscript, "sLastPushCommit")?, "listPushedFigures":flistReadNames(jsonManuscript, "listPushedFigures")?, "listNotFrozen":listMoving}))
}

/// Describe what arXiv answered. A question that failed keeps its error, and one that
/// nobody asked has neither an answer nor an error.
fn fjsonBuildArxivEvidence(jsonManuscript: &Value) -> Result<Value, String> {
    let listAnswers = flistRequire(jsonManuscript, "listArxivAnswers")?;
    let fjsonFindAnswer = |sQuestion: &str| listAnswers.iter().find(|jsonAnswer| jsonAnswer["sQuestion"] == sQuestion).cloned().unwrap_or_else(|| json!({}));
    let (jsonLatest, jsonHashes) = (fjsonFindAnswer("latest-version"), fjsonFindAnswer("remote-hashes"));
    let (sLatest, sRecorded, sError) = (fsReadText(&jsonLatest, "genericAnswer")?, fsReadText(jsonManuscript, "sRecordedVersion")?, fsReadText(&jsonHashes, "sError")?);
    let mut listOutcomes = Vec::new();
    if sError.is_empty() && !jsonHashes["genericAnswer"].is_null() {
        let mut saFigures = flistReadNames(jsonManuscript, "listPushedFigures")?;
        saFigures.sort_unstable();
        for sPath in saFigures {
            let (sExpected, sObserved) = (fsReadText(&jsonManuscript["dictLocalFigureHashes"], sPath)?, fsReadText(&jsonHashes["genericAnswer"], sPath)?);
            let sOutcome = if sObserved.is_empty() { "absent" } else if sObserved == sExpected { "matched" } else { "differs" };
            listOutcomes.push(json!({"sPath":sPath, "sExpectedSha256":sExpected, "sObservedSha256":sObserved, "sOutcome":sOutcome}));
        }
    }
    Ok(json!({"sArxivId":fsReadText(jsonManuscript, "sArxivId")?, "sRecordedVersion":sRecorded, "dictLatestVersion":{"sAnswer":sLatest, "sError":fsReadText(&jsonLatest, "sError")?},
        "bVersionCurrent":!sLatest.is_empty() && sLatest == sRecorded, "dictFigureComparison":{"listOutcomes":listOutcomes, "sError":sError}, "sLastPushCommit":fsReadText(jsonManuscript, "sLastPushCommit")?}))
}

/// Say what a completion claims about the version it completes. Level 2 may be met by
/// several records together, so this also says which files that version alone lacks.
pub(crate) fn fjsonDescribeCompleted(jsonObservation: &Value, sRecord: &str, sDoi: &str, sReceiptHash: &str, listInventory: &[Value]) -> Result<Value, String> {
    let jsonRecord = fjsonReadRecord(jsonObservation, "zenodo")?;
    let setCompared = fsetReadCompared(&jsonRecord)?;
    if setCompared.is_empty() { return Err("no Level 2 file was compared with Zenodo, so there is nothing to complete".into()); }
    let jsonHashes = fjsonReadObject(&jsonRecord, "dictComparedHashes")?;
    let mut setHeld = BTreeSet::new();
    for jsonFile in listInventory { let _ = setHeld.insert((fsReadText(jsonFile, "sRepoPath")?, fsReadText(jsonFile, "sSha256")?)); }
    let mut saLacking = Vec::new();
    for sPath in setCompared {
        let sHash = fsReadText(&jsonHashes, sPath)?;
        if sHash.is_empty() || !setHeld.contains(&(sPath, sHash)) { saLacking.push(sPath); }
    }
    Ok(json!({"sCheckpointRecordId":sRecord, "sCheckpointDoi":sDoi, "sCheckpointReceiptSha256":sReceiptHash, "bCheckpointAloneSuffices":saLacking.is_empty(), "listCheckpointLacks":saLacking}))
}

/// Write one value as Python's `json.dumps` does: in ASCII, with keys in order.
fn fsEscapeText(sText: &str) -> String {
    let mut sEscaped = String::new();
    for sCharacter in sText.chars() {
        if sCharacter.is_ascii() && sCharacter != '\u{7f}' { sEscaped.push(sCharacter); continue; }
        for iUnit in sCharacter.encode_utf16(&mut [0; 2]) { sEscaped.push_str(&format!("\\u{iUnit:04x}")); }
    }
    sEscaped
}

/// Put every list in one fixed order: objects by the field that names them, and
/// everything else by its text.
fn fjsonSortLists(jsonValue: &Value) -> Result<Value, String> {
    if let Some(dictFields) = jsonValue.as_object() { return dictFields.iter().map(|(sKey, jsonField)| Ok((sKey.clone(), fjsonSortLists(jsonField)?))).collect(); }
    let Some(listItems) = jsonValue.as_array() else { return Ok(jsonValue.clone()); };
    let mut listSorted = Vec::new();
    for jsonItem in listItems {
        let sOrder = if let Some(dictFields) = jsonItem.as_object() {
            let jsonName = ["sId", "sKey", "sPath", "sRecordId", "sStepLabel", "sQuestion"].into_iter().find_map(|sKey| dictFields.get(sKey)).and_then(Value::as_str);
            format!("0{}", jsonName.ok_or("a listed object has no name")?)
        } else if jsonItem.is_array() { return Err("a receipt holds no list of lists".into()); } else { format!("1{}", fsEscapeText(&jsonItem.to_string())) };
        listSorted.push((sOrder, fjsonSortLists(jsonItem)?));
    }
    listSorted.sort_by(|tLeft, tRight| tLeft.0.cmp(&tRight.0));
    Ok(listSorted.into_iter().map(|tItem| tItem.1).collect())
}

/// Write the receipt exactly as it is archived.
pub(crate) fn fsRenderReceipt(jsonReceipt: &Value) -> Result<String, String> {
    let sPlain = serde_json::to_string_pretty(&fjsonSortLists(jsonReceipt)?).map_err(|errorFormat| errorFormat.to_string())?;
    Ok(fsEscapeText(&sPlain) + "\n")
}

/// Say which receipt the newest archived version holds. `jsonStatus` is the record of the
/// last Zenodo check, or null. A completion counts as verified only once that check is
/// about the records that the project declares now.
pub(crate) fn fjsonDescribeArchive(jsonWorkflow: &Value, jsonStatus: &Value) -> Result<Value, String> {
    let fjsonState = |sState: &str, sMessage: String| Ok(json!({"sState":sState, "sMessage":sMessage, "bOfferCompletion":sState == "checkpoint"}));
    if let Some(jsonRunning) = flistReadObjects(jsonWorkflow, "listPendingPromotions")?.iter().find(|jsonPublish| jsonPublish["sLane"] == "completion") {
        return fjsonState("completion-in-flight", format!("A completion version is in flight ({}); settle it from its row below.", fsReadText(jsonRunning, "sPromotionId")?));
    }
    let jsonNote = fjsonReadObject(&jsonWorkflow["dictRemotes"]["zenodo"], "dictReceipt")?;
    if fbIsBlank(&jsonNote) { return fjsonState("none", "The latest archive version carries no PROOF receipt; the next version you archive will.".into()); }
    let sRecord = fsReadText(&jsonNote, "sRecordId")?;
    match fsReadText(&jsonNote, "sKind")? {
        "checkpoint" => return fjsonState("checkpoint", format!("The latest version, record {sRecord}, carries a checkpoint receipt. Once a verify establishes Level 2, archive the completion receipt: a new version with the same files that records it.")),
        "completion" => {}
        sOther => return Err(format!("unknown kind of receipt: {sOther}")),
    }
    let jsonRecorded = &jsonStatus["dictRemoteIdentity"];
    if jsonRecorded.is_object() && foptionalsNameOtherDeposits(jsonWorkflow, jsonRecorded)?.is_none() {
        return fjsonState("completion", format!("The latest version, record {sRecord}, carries a completion receipt: it records that Level 2 was met."));
    }
    match fsReadText(&jsonNote, "sVerifyWarning")? {
        "" => fjsonState("completion-pending", format!("Completion archived as record {sRecord}; verification pending.")),
        sWarning => fjsonState("completion-verify-failed", format!("Completion archived as record {sRecord}; its verification did not complete: {sWarning} Verify now to try again.")),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fjsonMakeObservation() -> Value {
        let jsonCopies = json!({"github":{"sState":"matched", "sReason":""}, "zenodo":{"sState":"matched", "sReason":""}});
        let jsonReaders = json!({"github":{"sState":"public", "sReason":""}, "zenodo":{"sState":"public", "sReason":""}});
        json!({"sEvaluatedAtUtc":"2026-10-01T00:00:00Z", "sInputs":"one-snapshot", "sInputsReason":"", "bCoherent":true, "listChangedReads":[], "iPublicationScopeVersion":7, "iCriteriaVersion":1, "fMaxStaleHours":24.0,
            "dictVerdict":{"bAtLeastLevel1":true, "bAtLeastLevel2":true}, "dictWorkflowIdentity":{"sName":"é😀\u{7f}"}, "dictVaibify":{"sDescribe":"v1"},
            "dictGaps":{"dictPublishedCopyStates":jsonCopies, "dictPublicAccessStates":jsonReaders, "bNoBasenameCollisions":true, "bAiDeclarationAttested":true, "bAiModelsDeclared":true, "bPersonalLayerDeclared":true, "bImageArchiveAnswered":true, "bOverleafFullySynced":true, "bArxivFullySynced":true},
            "listLevel2Blockers":[{"sCriterion":"figure-not-frozen", "sScope":"step", "sStepLabel":"A01", "listOffendingFiles":["f.pdf"]}], "dictApplicability":{"always":true, "overleaf-bound":true, "arxiv-recorded":true, "image-pinned":true},
            "dictRecords":{"github":{"listComparedPaths":["b.csv", "a.csv", "gone.csv", ".vaibify/l3_attestation.json"], "dictComparedHashes":{"a.csv":"1", "b.csv":"2", "gone.csv":"3"}, "listDiverged":[{"sPath":"b.csv", "sActual":"9"}, {"sPath":"gone.csv", "sActual":null}]},
                "zenodo":{"listComparedPaths":["a.csv"], "dictComparedHashes":{"a.csv":"1"}, "dictRemoteIdentity":{"sEndpoint":"production", "listRecordIds":["7"]}, "sZenodoDoi":"d", "dictPublicAccess":{"listRecords":[{"sRecordId":"7", "sState":"public"}]}}, "overleaf":{"sProjectId":"hiddenOverleafId"}},
            "dictRecordFresh":{"overleaf":true}, "dictManuscript":{"sLastPushCommit":"c", "listPushedFigures":["f.pdf", "g.pdf"], "sArxivId":"2601.00001", "sRecordedVersion":"v2", "dictLocalFigureHashes":{"f.pdf":"5", "g.pdf":"6"},
                "listArxivAnswers":[{"sQuestion":"latest-version", "genericAnswer":"v2", "sError":""}, {"sQuestion":"remote-hashes", "genericAnswer":{"f.pdf":"5", "g.pdf":"0"}, "sError":""}]}})
    }

    fn fjsonBuildPlain(jsonObservation: &Value) -> Value { fjsonBuildReceipt(jsonObservation, "checkpoint", &json!({}), &Value::Null).unwrap() }

    #[test]
    fn fnReportEveryFileAsItWasFound() {
        let jsonEvidence = &fjsonBuildPlain(&fjsonMakeObservation())["dictEvidence"];
        let saGithub: Vec<&str> = jsonEvidence["github"]["dictComparison"]["listOutcomes"].as_array().unwrap().iter().map(|jsonOutcome| jsonOutcome["sOutcome"].as_str().unwrap()).collect();
        assert_eq!(saGithub, ["matched", "differs", "absent"]);
        assert_eq!(jsonEvidence["zenodo"]["dictComparison"]["listOutcomes"][0]["sMatchedInRecordId"], "7");
        let jsonFigures = &jsonEvidence["arxiv"]["dictFigureComparison"]["listOutcomes"];
        assert_eq!((&jsonFigures[0]["sOutcome"], &jsonFigures[1]["sOutcome"], &jsonEvidence["arxiv"]["bVersionCurrent"]), (&json!("matched"), &json!("differs"), &json!(true)));
        assert_eq!(jsonEvidence["overleaf"]["listNotFrozen"], json!([{"sStepLabel":"A01", "listFigures":["f.pdf"]}]));
        assert!(!jsonEvidence.to_string().contains("hiddenOverleafId"));
        let mut jsonFailed = fjsonMakeObservation();
        jsonFailed["dictManuscript"]["listArxivAnswers"][1]["sError"] = json!("timeout");
        let jsonFailed = &fjsonBuildPlain(&jsonFailed)["dictEvidence"]["arxiv"]["dictFigureComparison"];
        assert_eq!(jsonFailed, &json!({"listOutcomes":[], "sError":"timeout"}));
    }

    #[test]
    fn fnCompleteOnlyWhatHeldStillAndMetLevelTwo() {
        let jsonObservation = fjsonMakeObservation();
        let fjsonDescribe = |sHash: &str| fjsonDescribeCompleted(&jsonObservation, "7", "d", "h", &[json!({"sRepoPath":"a.csv", "sSha256":sHash})]).unwrap();
        assert_eq!((&fjsonDescribe("1")["bCheckpointAloneSuffices"], &fjsonDescribe("2")["listCheckpointLacks"]), (&json!(true), &json!(["a.csv"])));
        let mut jsonHashless = fjsonMakeObservation();
        jsonHashless["dictRecords"]["zenodo"]["dictComparedHashes"] = json!({});
        assert_eq!(fjsonDescribeCompleted(&jsonHashless, "7", "d", "h", &[json!({"sRepoPath":"a.csv", "sSha256":""})]).unwrap()["bCheckpointAloneSuffices"], false);
        assert_eq!(fjsonBuildReceipt(&jsonObservation, "completion", &json!({}), &fjsonDescribe("1")).unwrap()["sCircumstance"], S_COMPLETED_ALONE);
        assert_eq!(fjsonBuildReceipt(&jsonObservation, "completion", &json!({}), &fjsonDescribe("2")).unwrap()["sCircumstance"], S_COMPLETED_TOGETHER);
        assert_eq!(fjsonBuildReceipt(&jsonObservation, "checkpoint", &json!({"sFollowsRecordId":"6"}), &Value::Null).unwrap()["sCircumstance"], S_LATER);
        assert_eq!(fjsonBuildPlain(&jsonObservation)["sCircumstance"], S_FIRST);
        for (sPointer, jsonValue) in [("/bCoherent", json!(false)), ("/dictVerdict/bAtLeastLevel2", json!(false))] {
            let mut jsonMoved = fjsonMakeObservation();
            *jsonMoved.pointer_mut(sPointer).unwrap() = jsonValue;
            assert!(fjsonBuildReceipt(&jsonMoved, "completion", &json!({}), &fjsonDescribe("1")).is_err(), "{sPointer}");
        }
        assert!(fjsonBuildReceipt(&jsonObservation, "completion", &json!({}), &Value::Null).is_err());
        assert!(fjsonBuildReceipt(&jsonObservation, "checkpoint", &json!({}), &fjsonDescribe("1")).is_err());
    }

    #[test]
    fn fnWriteTheSameBytesForTheSameObservation() {
        let jsonValue = json!({"b":["é", "z", "a"], "a":[{"sKey":"2", "sPath":"1"}, {"sPath":"1"}], "c":[], "d":24.0});
        assert_eq!(fsRenderReceipt(&jsonValue).unwrap(), "{\n  \"a\": [\n    {\n      \"sPath\": \"1\"\n    },\n    {\n      \"sKey\": \"2\",\n      \"sPath\": \"1\"\n    }\n  ],\n  \"b\": [\n    \"\\u00e9\",\n    \"a\",\n    \"z\"\n  ],\n  \"c\": [],\n  \"d\": 24.0\n}\n");
        assert!(fsRenderReceipt(&fjsonBuildPlain(&fjsonMakeObservation())).unwrap().contains(r"\u00e9\ud83d\ude00\u007f"));
        for jsonNameless in [json!([{"a":1}]), json!([[1]])] { assert!(fsRenderReceipt(&jsonNameless).is_err()); }
    }

    #[test]
    fn fnOfferACompletionOnlyAfterACheckpoint() {
        let jsonStatus = json!({"dictRemoteIdentity":{"sEndpoint":"sandbox", "listRecordIds":["8"]}});
        for (jsonNote, sRecord, jsonPending, sState) in [(json!({"sKind":"checkpoint", "sRecordId":"8"}), "8", json!([]), "checkpoint"), (json!({"sKind":"completion", "sRecordId":"8"}), "8", json!([{"sLane":"publish"}]), "completion"), (json!({"sKind":"completion", "sRecordId":"9"}), "9", json!([]), "completion-pending"),
            (json!({"sKind":"completion", "sRecordId":"9", "sVerifyWarning":"No answer."}), "9", json!([]), "completion-verify-failed"), (Value::Null, "8", json!([]), "none"), (json!({"sKind":"checkpoint"}), "8", json!([{"sLane":"completion", "sPromotionId":"p"}]), "completion-in-flight")] {
            let jsonWorkflow = json!({"dictRemotes":{"zenodo":{"sRecordId":sRecord, "dictReceipt":jsonNote}}, "listPendingPromotions":jsonPending});
            let jsonState = fjsonDescribeArchive(&jsonWorkflow, &jsonStatus).unwrap();
            assert_eq!((jsonState["sState"].as_str().unwrap(), jsonState["bOfferCompletion"] == true), (sState, sState == "checkpoint"));
        }
        assert_eq!(fjsonDescribeArchive(&json!({"dictRemotes":{"zenodo":{"sRecordId":"8", "dictReceipt":{"sKind":"completion"}}}}), &Value::Null).unwrap()["sState"], "completion-pending");
        assert!(fjsonDescribeArchive(&json!({"dictRemotes":{"zenodo":{"dictReceipt":{"sKind":"odd"}}}}), &Value::Null).is_err());
    }

    #[test]
    fn fnRefuseADamagedObservation() {
        let listHeld = [json!({"sRepoPath":"a.csv", "sSha256":"1"})];
        for (sPointer, jsonValue, bDescribes) in [("/dictRecords", Value::Null, false), ("/dictRecords", json!([]), false), ("/dictRecords/zenodo/listComparedPaths", json!([]), false), ("/dictRecords/zenodo/listComparedPaths", json!(["MANIFEST.sha256"]), false), ("/fMaxStaleHours", json!(24), true), ("/dictRecords/github/listDiverged/0/sPath", Value::Null, true)] {
            let mut jsonDamaged = fjsonMakeObservation();
            *jsonDamaged.pointer_mut(sPointer).unwrap() = jsonValue;
            assert_eq!(fjsonDescribeCompleted(&jsonDamaged, "7", "d", "h", &listHeld).is_ok(), bDescribes, "{sPointer}");
            assert_eq!(fjsonBuildReceipt(&jsonDamaged, "checkpoint", &json!({}), &Value::Null).is_ok(), sPointer.contains("listComparedPaths"), "{sPointer}");
        }
        let mut jsonNever = fjsonMakeObservation();
        jsonNever["dictRecords"]["zenodo"] = Value::Null;
        assert_eq!(fjsonBuildPlain(&jsonNever)["dictEvidence"]["zenodo"]["dictComparison"]["listOutcomes"], json!([]));
    }

    #[test]
    fn fnKeepWhatAReaderNeeds() {
        let mut jsonObservation = fjsonMakeObservation();
        jsonObservation["dictRecords"]["zenodo"]["dictRemoteIdentity"]["listRecordIds"] = json!(["7", "8"]);
        jsonObservation["dictRecords"]["zenodo"]["bComparisonWithheld"] = json!(true);
        jsonObservation["dictRecords"]["overleaf"]["iScopeVersion"] = json!(I_COMPARISON_SCOPE);
        let jsonFile = json!({"sKey":"a", "sRepoPath":"a.csv", "sSha256":"1", "sMd5":"m", "iSizeBytes":5});
        let jsonReceipt = fjsonBuildReceipt(&jsonObservation, "checkpoint", &json!({"listContents":[jsonFile]}), &Value::Null).unwrap();
        assert_eq!(jsonReceipt["dictArchive"]["listContents"], json!([jsonFile]));
        assert_eq!(jsonReceipt["dictEvidence"]["zenodo"]["dictComparison"], json!({"bWithheld":true, "listOutcomes":[{"sPath":"a.csv", "sExpectedSha256":"1", "sObservedSha256":"1", "sOutcome":"matched", "sMatchedInRecordId":""}]}));
        assert_eq!(jsonReceipt["dictEvidence"]["overleaf"]["bScopeCurrent"], true);
        assert!(!jsonReceipt.to_string().contains("hiddenOverleafId"));
    }
}
