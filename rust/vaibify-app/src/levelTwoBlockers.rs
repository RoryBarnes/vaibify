//! The reasons shown for a project that is not yet published (Level 2), judged from
//! the workflow and from what the last checks of its remotes recorded. Nothing here
//! opens a file or asks a remote. An empty list does not by itself grant the level:
//! Level 1 comes first, and Python's separate gate also refuses a withheld Zenodo
//! comparison beside a public archive, and an old sign-off on a second AI Declaration.
#![forbid(unsafe_code)]

use std::collections::{BTreeMap, BTreeSet};
use serde_json::{json, Value};
use crate::declarationFreshness::flistBuildDeclarationBlockers;
use crate::imageDeposit::{fbIsBlank, fsTrim};
use crate::projectLevel::fbEveryDeclarationSigned;
use crate::publishedCopies::{fbBelongsToLevelTwo, fjsonBlockProject, fjsonDescribeAccess, fjsonDescribeCopy, flistFindSharedNames, flistJudgeRemote, I_COMPARISON_SCOPE};
use crate::publishedEnvelope::{fbIsRecent, foptionaltReadPaths};
use crate::stepLevelCells::fjsonReadObject;
use crate::stepRepoPaths::{flistReadTexts, fsReadText};

/// What the caller measured for this workflow, all in one poll.
pub(crate) struct LevelTwoFacts<'a> {
    /// One label for each step. A label stored in the step replaces it.
    pub(crate) saLabels: &'a [String],
    pub(crate) sNow: &'a str,
    /// The record of the last check of each remote, by its name.
    pub(crate) jsonRemoteChecks: &'a Value,
    /// The published files' hashes now, or nothing if they could not be read.
    pub(crate) optionaldictPublishedHashes: Option<&'a BTreeMap<String, String>>,
    /// The verdict on the AI Declaration's sign-off.
    pub(crate) jsonDeclaration: &'a Value,
    /// The snapshot of the project's environment, or null.
    pub(crate) jsonEnvironment: &'a Value,
    /// Which figures each push sent to Overleaf, by commit.
    pub(crate) jsonOverleafPushes: &'a Value,
    /// The hashes of the pushed figures now.
    pub(crate) dictFigureHashes: &'a BTreeMap<String, String>,
    /// The hashes of those figures on arXiv, or nothing if it could not be asked.
    pub(crate) optionaldictArxivHashes: Option<&'a BTreeMap<String, String>>,
    pub(crate) optionalsNewestArxivVersion: Option<&'a str>,
}

/// Read what the project declares about one remote. A remote that is not
/// configured is null.
fn fjsonReadRemote<'a>(jsonWorkflow: &'a Value, sRemote: &str) -> Result<&'a Value, String> {
    let jsonRemotes = fjsonReadObject(jsonWorkflow, "dictRemotes")?;
    if jsonRemotes.is_null() { Ok(&Value::Null) } else { fjsonReadObject(jsonRemotes, sRemote) }
}

/// Report whether every AI model is declared with its maker, its name and the dates
/// of use. A model with open weights also needs their source and version.
pub(crate) fn fbDeclaresModels(jsonProvenance: &Value) -> bool {
    let fbIsComplete = |jsonModel: &Value| {
        let saOpen: &[&str] = if jsonModel["bOpenWeights"] == true { &["sWeightsSource", "sWeightsRevisionHash"] } else { &[] };
        ["sVendor", "sModelId", "sUseStartDate", "sUseEndDate"].iter().chain(saOpen).all(|sField| !fbIsBlank(&jsonModel[*sField]) && jsonModel[*sField].as_str().is_none_or(|sAnswer| !fsTrim(sAnswer).is_empty()))
    };
    jsonProvenance["listDeclaredModels"].as_array().is_some_and(|listModels| !listModels.is_empty() && listModels.iter().all(fbIsComplete))
}

/// Report whether the question about the researcher's own agent setup is answered. Any answer
/// will do; nothing has to be disclosed.
pub(crate) fn fbAnswersPersonalSetup(jsonProvenance: &Value) -> bool {
    matches!(jsonProvenance["dictPersonalLayer"]["sStatus"].as_str(), Some("none" | "declared-private" | "included"))
}

/// Report whether the project must still say what it wants done with its image. It
/// is asked only once an image is recorded, and a deposit is itself an answer.
fn fbMustAnswerAboutImage(jsonWorkflow: &Value, jsonEnvironment: &Value) -> bool {
    let jsonContainer = &jsonEnvironment["dictContainer"];
    let bDeposited = jsonContainer["dictImageArchive"].is_object() || !fbIsBlank(&jsonContainer["dictImageArchiveLineage"]["sVersionDoi"]);
    let bAnswered = matches!(jsonWorkflow["dictImageArchive"]["sAnswer"].as_str(), Some("archived" | "referenced" | "declined"));
    !fbIsBlank(&jsonContainer["sImageDigest"]) && !bDeposited && !bAnswered
}

/// List the project's answers that are still missing.
fn flistFindMissingAnswers(jsonWorkflow: &Value, jsonEnvironment: &Value) -> Vec<Value> {
    let jsonProvenance = &jsonWorkflow["dictAiProvenance"];
    let bAnswered = fbAnswersPersonalSetup(jsonProvenance);
    let mut listBlockers = Vec::new();
    if !fbDeclaresModels(jsonProvenance) { listBlockers.push(fjsonBlockProject("ai-models-undeclared", &[], "Declare each AI model used in the AI section of the Project block")); }
    if !bAnswered { listBlockers.push(fjsonBlockProject("personal-layer-unanswered", &[], "Answer the Personal AI Configuration question in the AI section of the Project block")); }
    if fbMustAnswerAboutImage(jsonWorkflow, jsonEnvironment) {
        listBlockers.push(fjsonBlockProject("image-archive-unanswered", &[], "Answer the Environment archive question in the Artifacts section of the Project block: deposit the container image, point at a deposit that already holds it, or decline. Declining passes this requirement \u{2014} but the image is a local resource a prune or a rebuild can remove, so the opportunity may not come back."));
    }
    listBlockers
}

/// List the figures sent to Overleaf by the push that the project records.
pub(crate) fn fsetFindPushedFigures(jsonWorkflow: &Value, jsonOverleafPushes: &Value) -> Result<BTreeSet<String>, String> {
    let jsonOverleaf = fjsonReadRemote(jsonWorkflow, "overleaf")?;
    let sCommit = if jsonOverleaf.is_null() { "" } else { fsReadText(jsonOverleaf, "sLastPushCommit")? };
    Ok(match jsonOverleafPushes.get(sCommit).filter(|_| !sCommit.is_empty()) {
        Some(Value::Object(dictFigures)) => dictFigures.iter().filter(|(_, jsonTarget)| jsonTarget.is_string()).map(|(sFigure, _)| sFigure.clone()).collect(),
        Some(Value::Array(listFigures)) => listFigures.iter().filter_map(Value::as_str).map(String::from).collect(),
        _ => BTreeSet::new(),
    })
}

/// List what a project with an Overleaf manuscript still has to send or check.
fn flistJudgeOverleaf(jsonWorkflow: &Value, recordFacts: &LevelTwoFacts, setPushed: &BTreeSet<String>) -> Result<Vec<Value>, String> {
    let jsonOverleaf = fjsonReadRemote(jsonWorkflow, "overleaf")?;
    if jsonOverleaf.is_null() || fsReadText(jsonOverleaf, "sProjectId")?.is_empty() { return Ok(Vec::new()); }
    let mut listBlockers = Vec::new();
    for (iStep, jsonStep) in jsonWorkflow["listSteps"].as_array().ok_or("listSteps must be a list")?.iter().enumerate() {
        let saUnsent: Vec<&str> = flistReadTexts(jsonStep, "saPlotFiles")?.into_iter().filter(|sFigure| !sFigure.is_empty() && !setPushed.contains(*sFigure)).collect();
        if saUnsent.is_empty() { continue; }
        let sLabel = jsonStep["sLabel"].as_str().filter(|sStored| !sStored.is_empty()).or_else(|| recordFacts.saLabels.get(iStep).map(String::as_str)).ok_or("Expected one label for each step")?;
        listBlockers.push(json!({"iLevel":2, "iStepIndex":iStep, "sStepLabel":sLabel, "sScope":"step", "sCriterion":"figure-not-frozen", "listOffendingFiles":saUnsent, "listOffendingUpstreamSteps":[],
            "sRemediationHint":"Plot not pushed to Overleaf at recorded commit \u{2014} push manuscript figures"}));
    }
    let jsonStatus = &recordFacts.jsonRemoteChecks["overleaf"];
    if !jsonStatus["sLastVerified"].as_str().is_some_and(|sVerified| fbIsRecent(sVerified, recordFacts.sNow)) {
        listBlockers.push(fjsonBlockProject("overleaf-verify-stale", &[], "The Overleaf check is missing or stale \u{2014} click Verify now on the Overleaf manuscript row"));
    } else if !fbEveryFigureMatched(jsonStatus) {
        let saDiffering: Vec<&str> = jsonStatus["listDiverged"].as_array().into_iter().flatten().filter_map(|jsonEntry| jsonEntry["sPath"].as_str()).collect();
        listBlockers.push(fjsonBlockProject("not-in-overleaf", &saDiffering, "The last Overleaf check did not find every figure matching \u{2014} push figures from the Repos panel, then verify again"));
    }
    Ok(listBlockers)
}

/// Report whether the last Overleaf check covered the present set of files, adds
/// up, and found every figure it compared to match.
fn fbEveryFigureMatched(jsonStatus: &Value) -> bool {
    let Some((setCompared, setDiffering)) = foptionaltReadPaths(jsonStatus) else { return false; };
    let setPublished: BTreeSet<&str> = setCompared.into_iter().filter(|sPath| fbBelongsToLevelTwo(sPath)).collect();
    let iDiffering = jsonStatus["listDiverged"].as_array().map_or(0, Vec::len) as u64;
    let bAddsUp = jsonStatus["iTotalFiles"].as_u64().is_some_and(|iTotal| iTotal > 0 && jsonStatus["iMatching"].as_u64().and_then(|iMatching| iMatching.checked_add(iDiffering)) == Some(iTotal));
    jsonStatus["iScopeVersion"] == I_COMPARISON_SCOPE && bAddsUp && !setPublished.is_empty() && setPublished.is_disjoint(&setDiffering)
}

/// List what differs from a paper the project says is on arXiv. A project that names
/// no paper has nothing to check.
fn flistJudgeArxiv(jsonWorkflow: &Value, recordFacts: &LevelTwoFacts, setPushed: &BTreeSet<String>) -> Result<Vec<Value>, String> {
    let jsonArxiv = fjsonReadRemote(jsonWorkflow, "arxiv")?;
    if jsonArxiv.is_null() || fsReadText(jsonArxiv, "sArxivId")?.is_empty() { return Ok(Vec::new()); }
    let bMatches = !setPushed.is_empty() && recordFacts.optionaldictArxivHashes.is_some_and(|dictArxiv| {
        setPushed.iter().all(|sFigure| recordFacts.dictFigureHashes.get(sFigure).is_some_and(|sHash| !sHash.is_empty() && dictArxiv.get(sFigure) == Some(sHash)))
    });
    let sRecorded = fsReadText(jsonArxiv, "sArxivVersion")?;
    let mut listBlockers = Vec::new();
    if !bMatches { listBlockers.push(fjsonBlockProject("arxiv-mismatch", &[], "arXiv tarball doesn't match Overleaf push at recorded commit")); }
    if sRecorded.is_empty() || recordFacts.optionalsNewestArxivVersion != Some(sRecorded) { listBlockers.push(fjsonBlockProject("arxiv-version-stale", &[], "arXiv has a newer version \u{2014} update sArxivVersion or re-submit")); }
    Ok(listBlockers)
}

/// List every reason against Level 2, those about the whole project first and then
/// by step. The caller first settles a project without a repository, which has no
/// reasons here and is not at Level 2 either.
pub(crate) fn flistBuildLevelTwoBlockers(jsonWorkflow: &Value, recordFacts: &LevelTwoFacts) -> Result<Vec<Value>, String> {
    let setPushed = fsetFindPushedFigures(jsonWorkflow, recordFacts.jsonOverleafPushes)?;
    let mut listBlockers = Vec::new();
    for (bZenodo, sRemote) in [(false, "github"), (true, "zenodo")] {
        listBlockers.extend(flistJudgeRemote(jsonWorkflow, recordFacts.saLabels, bZenodo, &recordFacts.jsonRemoteChecks[sRemote], recordFacts.sNow, recordFacts.optionaldictPublishedHashes)?);
    }
    listBlockers.extend(flistFindSharedNames(jsonWorkflow, recordFacts.saLabels)?);
    listBlockers.extend(flistBuildDeclarationBlockers(jsonWorkflow, recordFacts.saLabels, recordFacts.jsonDeclaration)?);
    listBlockers.extend(flistFindMissingAnswers(jsonWorkflow, recordFacts.jsonEnvironment));
    listBlockers.extend(flistJudgeOverleaf(jsonWorkflow, recordFacts, &setPushed)?);
    listBlockers.extend(flistJudgeArxiv(jsonWorkflow, recordFacts, &setPushed)?);
    listBlockers.sort_by_key(|jsonBlocker| jsonBlocker["iStepIndex"].as_i64());
    Ok(listBlockers)
}

/// Answer every question of Level 2 for a status page. `iLevel` is the project's level from
/// `fiJudgeProjectLevel`. The caller adds the three answers that hold back no level: whether the
/// prompt record is current, the supervision clean, and the project context file there.
pub(crate) fn fjsonDescribeLevelTwo(jsonWorkflow: &Value, recordFacts: &LevelTwoFacts, iLevel: i64) -> Result<Value, String> {
    let listSteps = jsonWorkflow["listSteps"].as_array().ok_or("listSteps must be a list")?;
    let setPushed = fsetFindPushedFigures(jsonWorkflow, recordFacts.jsonOverleafPushes)?;
    let (jsonGithub, jsonZenodo) = (&recordFacts.jsonRemoteChecks["github"], &recordFacts.jsonRemoteChecks["zenodo"]);
    let fjsonAskCopy = |bZenodo: bool, jsonStatus: &Value| fjsonDescribeCopy(jsonWorkflow, bZenodo, jsonStatus, recordFacts.sNow, recordFacts.optionaldictPublishedHashes);
    let jsonCopies = json!({"github":fjsonAskCopy(false, jsonGithub)?, "zenodo":fjsonAskCopy(true, jsonZenodo)?});
    let jsonAccess = json!({"github":fjsonDescribeAccess(jsonWorkflow, false, jsonGithub, recordFacts.sNow)?, "zenodo":fjsonDescribeAccess(jsonWorkflow, true, jsonZenodo, recordFacts.sNow)?});
    let bDeclared = flistBuildDeclarationBlockers(jsonWorkflow, recordFacts.saLabels, recordFacts.jsonDeclaration)?.is_empty() && fbEveryDeclarationSigned(listSteps);
    Ok(json!({
        "bAtLeastLevel1": iLevel >= 1, "bAtLeastLevel2": iLevel >= 2,
        "bGithubFullySynced": jsonCopies["github"]["sState"] == "matched", "bZenodoFullySynced": jsonCopies["zenodo"]["sState"] == "matched",
        "bGithubRepositoryPublic": jsonAccess["github"]["sState"] == "public", "bZenodoArchivePublic": jsonAccess["zenodo"]["sState"] == "public",
        "dictPublicAccessStates": jsonAccess, "dictPublishedCopyStates": jsonCopies,
        "bArxivFullySynced": flistJudgeArxiv(jsonWorkflow, recordFacts, &setPushed)?.is_empty(), "bOverleafFullySynced": flistJudgeOverleaf(jsonWorkflow, recordFacts, &setPushed)?.is_empty(),
        "bAiDeclarationAttested": bDeclared, "bAiModelsDeclared": fbDeclaresModels(&jsonWorkflow["dictAiProvenance"]), "bPersonalLayerDeclared": fbAnswersPersonalSetup(&jsonWorkflow["dictAiProvenance"]),
        "bImageArchiveAnswered": !fbMustAnswerAboutImage(jsonWorkflow, recordFacts.jsonEnvironment), "bNoBasenameCollisions": flistFindSharedNames(jsonWorkflow, recordFacts.saLabels)?.is_empty(),
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A project that meets Level 2, with everything the last poll measured.
    fn fjsonMakeProject() -> Value {
        let fjsonMakeRecord = |jsonIdentity: Value| json!({"sLastVerified":"2026-12-27T11:00:00Z", "iScopeVersion":7, "iTotalFiles":1, "iMatching":1, "listDiverged":[], "listComparedPaths":["F/p.pdf"],
            "dictComparedHashes":{"F/p.pdf":"1"}, "dictPublicAccess":{"sState":"public"}, "sEndpointVerified":"zenodo", "sZenodoDoi":"10.1/x", "dictRemoteIdentity":jsonIdentity});
        json!({"workflow":{"listSteps":[{"sDirectory":"F", "saPlotFiles":["p.pdf"]}, {"sStepKind":"ai-declaration", "dictVerification":{"sUser":"passed"}}],
                "dictRemotes":{"github":{"sOwner":"o", "sRepo":"r"}, "zenodo":{"sRecordId":"7", "sService":"zenodo"}, "overleaf":{"sProjectId":"P", "sLastPushCommit":"c"}, "arxiv":{"sArxivId":"1", "sArxivVersion":"v2"}},
                "dictAiProvenance":{"listDeclaredModels":[{"sVendor":"V", "sModelId":"M", "sUseStartDate":"2026", "sUseEndDate":"2026"}], "dictPersonalLayer":{"sStatus":"declared-private"}}, "dictImageArchive":{"sAnswer":"declined"}},
            "checks":{"github":fjsonMakeRecord(json!({"sOwner":"o", "sRepo":"r", "sBranch":"main"})), "zenodo":fjsonMakeRecord(json!({"sEndpoint":"zenodo", "listRecordIds":["7"]})), "overleaf":fjsonMakeRecord(Value::Null)},
            "declaration":{"sVerdict":"fresh", "listChanges":[], "sReason":""}, "environment":{"dictContainer":{"sImageDigest":"sha256:1"}}, "pushes":{"c":{"p.pdf":"figures/p.pdf"}}, "arxiv":{"p.pdf":"1"}, "newest":"v2"})
    }

    /// Ask about that project after changing one field of it.
    fn fgenericJudgeAfter<T>(sPath: &str, jsonValue: Value, fgenericAsk: impl Fn(&Value, &LevelTwoFacts) -> T) -> T {
        let mut jsonAll = fjsonMakeProject();
        let (sParent, sField) = sPath.rsplit_once('/').unwrap();
        jsonAll.pointer_mut(sParent).unwrap()[sField] = jsonValue;
        let optionaldictArxiv: Option<BTreeMap<String, String>> = serde_json::from_value(jsonAll["arxiv"].clone()).unwrap();
        fgenericAsk(&jsonAll["workflow"], &LevelTwoFacts {
            saLabels: &["A01".into(), "I01".into()], sNow: "2026-12-27T12:00:00+00:00", jsonRemoteChecks: &jsonAll["checks"], optionaldictPublishedHashes: Some(&BTreeMap::from([("F/p.pdf".into(), "1".into())])),
            jsonDeclaration: &jsonAll["declaration"], jsonEnvironment: &jsonAll["environment"], jsonOverleafPushes: &jsonAll["pushes"], dictFigureHashes: &BTreeMap::from([("p.pdf".into(), "1".into())]),
            optionaldictArxivHashes: optionaldictArxiv.as_ref(), optionalsNewestArxivVersion: jsonAll["newest"].as_str(),
        })
    }

    /// List the reasons after changing one field of that project.
    fn fsJudgeAfter(sPath: &str, jsonValue: Value) -> String {
        let listBlockers = fgenericJudgeAfter(sPath, jsonValue, |jsonWorkflow, recordFacts| flistBuildLevelTwoBlockers(jsonWorkflow, recordFacts).unwrap());
        listBlockers.iter().map(|jsonBlocker| format!("{} {}", jsonBlocker["iStepIndex"], jsonBlocker["sCriterion"].as_str().unwrap())).collect::<Vec<_>>().join(", ")
    }

    #[test]
    fn fnAskOnlyForAnswersThatAreMissing() {
        for (sPath, jsonValue, sExpected) in [
            ("/workflow/unused", Value::Null, ""), ("/workflow/dictAiProvenance/listDeclaredModels", json!([]), "-1 ai-models-undeclared"),
            ("/workflow/dictAiProvenance/listDeclaredModels/0/sVendor", json!(" "), "-1 ai-models-undeclared"), ("/workflow/dictAiProvenance/listDeclaredModels/0/bOpenWeights", json!(true), "-1 ai-models-undeclared"),
            ("/workflow/dictAiProvenance/dictPersonalLayer/sStatus", json!("maybe"), "-1 personal-layer-unanswered"), ("/workflow/dictAiProvenance/dictPersonalLayer/sStatus", json!("none"), ""),
            ("/workflow/dictImageArchive", Value::Null, "-1 image-archive-unanswered"), ("/declaration/sVerdict", json!("unknown"), "1 ai-declaration-uncheckable"),
        ] {
            assert_eq!(fsJudgeAfter(sPath, jsonValue.clone()), sExpected, "{sPath} {jsonValue}");
        }
        let mut jsonProject = fjsonMakeProject()["workflow"].clone();
        jsonProject["dictImageArchive"] = Value::Null;
        for (jsonContainer, bExpected) in [
            (json!({"sImageDigest":"d"}), true), (json!({}), false), (Value::Null, false), (json!({"sImageDigest":"d", "dictImageArchive":{}}), false),
            (json!({"sImageDigest":"d", "dictImageArchiveLineage":{"sVersionDoi":"10.1/x"}}), false), (json!({"sImageDigest":"d", "dictImageArchiveLineage":{}}), true),
        ] {
            assert_eq!(fbMustAnswerAboutImage(&jsonProject, &json!({"dictContainer":jsonContainer})), bExpected, "{jsonContainer}");
        }
    }

    #[test]
    fn fnCheckAManuscriptOnlyWhenThereIsOne() {
        for (sPath, jsonValue, sExpected) in [
            ("/workflow/dictRemotes/overleaf/sLastPushCommit", json!("other"), "-1 arxiv-mismatch, 0 figure-not-frozen"), ("/pushes/c", json!(["p.pdf"]), ""), ("/pushes/c", json!({"p.pdf":3}), "-1 arxiv-mismatch, 0 figure-not-frozen"),
            ("/checks/overleaf", Value::Null, "-1 overleaf-verify-stale"), ("/checks/overleaf/sLastVerified", json!("2026-12-25T11:00:00Z"), "-1 overleaf-verify-stale"),
            ("/checks/overleaf/iScopeVersion", json!(6), "-1 not-in-overleaf"), ("/checks/overleaf/iMatching", json!(0), "-1 not-in-overleaf"), ("/checks/overleaf/listComparedPaths", json!([]), "-1 not-in-overleaf"),
            ("/arxiv", Value::Null, "-1 arxiv-mismatch"), ("/arxiv/p.pdf", json!("9"), "-1 arxiv-mismatch"), ("/newest", json!("v3"), "-1 arxiv-version-stale"), ("/newest", Value::Null, "-1 arxiv-version-stale"),
            ("/workflow/dictRemotes/arxiv/sArxivVersion", Value::Null, "-1 arxiv-version-stale"),
        ] {
            assert_eq!(fsJudgeAfter(sPath, jsonValue.clone()), sExpected, "{sPath} {jsonValue}");
        }
        assert_eq!(fsJudgeAfter("/workflow/dictRemotes/overleaf/sProjectId", json!("")), "");
        let mut jsonProject = fjsonMakeProject();
        jsonProject["workflow"]["dictRemotes"] = json!({"overleaf":Value::Null});
        assert!(fsetFindPushedFigures(&jsonProject["workflow"], &jsonProject["pushes"]).unwrap().is_empty());
    }

    #[test]
    fn fnReportTheProjectBeforeItsSteps() {
        assert_eq!(fsJudgeAfter("/checks", Value::Null), "-1 github-verify-stale, -1 zenodo-verify-stale, -1 overleaf-verify-stale");
        assert_eq!(fsJudgeAfter("/workflow/listSteps/1/dictVerification/sUser", json!("failed")), "1 ai-declaration-unattested");
        assert_eq!(fsJudgeAfter("/workflow/listSteps/0/saPlotFiles", json!(["p.pdf", "a/p.pdf"])), "0 basename-collision, 0 figure-not-frozen");
    }

    #[test]
    fn fnAnswerEveryQuestionOfLevelTwo() {
        let fjsonAsk = |sPath: &str, jsonValue: Value, iLevel: i64| fgenericJudgeAfter(sPath, jsonValue, |jsonWorkflow, recordFacts| fjsonDescribeLevelTwo(jsonWorkflow, recordFacts, iLevel).unwrap());
        let jsonAll = fjsonAsk("/workflow/unused", Value::Null, 2);
        assert!(jsonAll.as_object().unwrap().values().all(|jsonAnswer| !jsonAnswer.is_boolean() || *jsonAnswer == true), "{jsonAll}");
        assert_eq!((&jsonAll["dictPublishedCopyStates"]["zenodo"]["sState"], &jsonAll["dictPublicAccessStates"]["github"]["sState"]), (&json!("matched"), &json!("public")));
        for (sPath, jsonValue, sQuestion) in [
            ("/checks/github/iMatching", json!(0), "bGithubFullySynced"), ("/checks/zenodo/iMatching", json!(0), "bZenodoFullySynced"), ("/checks/github/dictPublicAccess/sState", json!("not-public"), "bGithubRepositoryPublic"), ("/checks/zenodo/dictPublicAccess/sState", json!("odd"), "bZenodoArchivePublic"),
            ("/newest", json!("v3"), "bArxivFullySynced"), ("/checks/overleaf/iMatching", json!(0), "bOverleafFullySynced"), ("/workflow/listSteps/1/dictVerification/sUser", json!("stale"), "bAiDeclarationAttested"), ("/declaration/sVerdict", json!("stale"), "bAiDeclarationAttested"),
            ("/workflow/dictAiProvenance/listDeclaredModels", json!([]), "bAiModelsDeclared"), ("/workflow/dictAiProvenance/dictPersonalLayer", Value::Null, "bPersonalLayerDeclared"), ("/workflow/dictImageArchive", Value::Null, "bImageArchiveAnswered"), ("/workflow/listSteps/0/saOutputDataFiles", json!(["a/p.pdf"]), "bNoBasenameCollisions"),
        ] {
            let jsonFound = fjsonAsk(sPath, jsonValue, 2);
            let saRefused: Vec<&String> = jsonFound.as_object().unwrap().iter().filter(|(_, jsonAnswer)| **jsonAnswer == false).map(|(sName, _)| sName).collect();
            assert_eq!(saRefused, [sQuestion], "{sPath}");
        }
        let jsonLower = fjsonAsk("/workflow/unused", Value::Null, 1);
        assert_eq!((&jsonLower["bAtLeastLevel1"], &jsonLower["bAtLeastLevel2"]), (&json!(true), &json!(false)));
        assert_eq!(fjsonAsk("/workflow/unused", Value::Null, 0)["bAtLeastLevel1"], false);
    }
}
