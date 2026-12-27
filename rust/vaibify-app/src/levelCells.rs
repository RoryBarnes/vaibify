//! How far a step or the whole workflow has come at each level.
#![forbid(unsafe_code)]

use std::collections::BTreeSet;
use serde_json::{Value, json};
use crate::stepLevelWarnings::flistReadBlockers;

const LIST_PUBLICATION_CHECKS: [&str; 9] = [
    "github-verify-stale", "zenodo-verify-stale", "not-in-github-mirror", "not-in-zenodo-deposit",
    "github-repository-not-public", "zenodo-archive-not-public", "ai-models-undeclared", "personal-layer-unanswered",
    "image-archive-unanswered",
];
const LIST_ENVELOPE_CHECKS: [&str; 12] = [
    "dockerfile-not-pinned", "dependency-lock-missing", "environment-snapshot-missing", "reproduce-script-missing",
    "l3-attestation-stale", "binaries-not-declared-or-waived", "envelope-not-in-github-mirror", "envelope-not-in-zenodo-archive",
    "attestation-not-in-zenodo-archive", "image-not-archived", "an-archive-is-a-sandbox-deposit", "reproduce-script-stale",
];

/// Turn counts of met requirements into one level's status. A level with no
/// requirements does not apply. A step with no recorded activity shows that
/// instead of a judgment. One requirement that could not be checked keeps the
/// level from being attained, but never hides the ones that are met.
/// `bRegression` marks a level reached before and not now.
pub(crate) fn fjsonBuildLevelCell(iSatisfied: usize, iTotal: usize, optionalsInactivity: Option<&str>, bUnknown: bool, bReachedBefore: bool) -> Value {
    let sState = match optionalsInactivity.filter(|sInactivity| !sInactivity.is_empty()) {
        _ if iTotal == 0 => "not-applicable",
        Some(sInactivity) => sInactivity,
        None if iSatisfied >= iTotal && !bUnknown => "attained",
        None if iSatisfied > 0 => "partial",
        None if bUnknown => "unknown",
        None => "none",
    };
    json!({"sState":sState, "iSatisfied":iSatisfied, "iTotal":iTotal, "bRegression":bReachedBefore && !matches!(sState, "attained" | "not-applicable")})
}

/// Report whether the workflow names an account at a remote service.
pub(crate) fn fbNamesRemote(jsonWorkflow: &Value, sService: &str, sIdField: &str) -> Result<bool, String> {
    let mut jsonValue = jsonWorkflow;
    for sField in ["dictRemotes", sService] {
        jsonValue = &jsonValue[sField];
        if jsonValue.is_null() { return Ok(false); }
        if !jsonValue.is_object() { return Err(format!("{sField} must be an object")); }
    }
    match &jsonValue[sIdField] {
        Value::Null => Ok(false),
        jsonId => jsonId.as_str().map(|sId| !sId.is_empty()).ok_or_else(|| format!("{sIdField} must be text")),
    }
}

/// Build the three statuses of the workflow as a whole, which count only the
/// requirements that belong to no single step. Without a project repository
/// nothing counts as met, because the blocker lists are then empty and must not
/// read as success. A host project meets nothing at Level 3. A blocker of the
/// whole workflow that is not listed here is an error, so it never drops out of
/// a count. A missing AI declaration step is the one exception: it shows on that
/// step's own row, so Level 2 can read as attained here while it still blocks.
pub(crate) fn fjsonBuildWorkflowCells(jsonWorkflow: &Value, listLevelTwoBlockers: &[Value], listLevelThreeBlockers: &[Value]) -> Result<Value, String> {
    if !jsonWorkflow.is_object() { return Err("Expected a workflow".into()); }
    let bHasRepo = match &jsonWorkflow["sProjectRepoPath"] {
        Value::Null => false,
        jsonPath => !jsonPath.as_str().ok_or("sProjectRepoPath must be text")?.is_empty(),
    };
    let setPublication: BTreeSet<&str> = flistReadBlockers(listLevelTwoBlockers)?.into_iter().filter(|(iStep, _)| *iStep < 0).map(|(_, sReason)| sReason).collect();
    let setEnvelope: BTreeSet<&str> = flistReadBlockers(listLevelThreeBlockers)?.into_iter().filter(|(iStep, _)| *iStep < 0).map(|(_, sReason)| sReason).collect();
    let mut saPublication = LIST_PUBLICATION_CHECKS.to_vec();
    if fbNamesRemote(jsonWorkflow, "arxiv", "sArxivId")? { saPublication.extend(["arxiv-mismatch", "arxiv-version-stale"]); }
    if fbNamesRemote(jsonWorkflow, "overleaf", "sProjectId")? { saPublication.extend(["overleaf-verify-stale", "not-in-overleaf"]); }
    if setPublication.contains("basename-collision") { saPublication.push("basename-collision"); }
    for (setBlocked, saChecks, sShownElsewhere) in [
        (&setPublication, saPublication.as_slice(), "missing-ai-declaration-step"), (&setEnvelope, LIST_ENVELOPE_CHECKS.as_slice(), "host-mode"),
    ] {
        if let Some(sUnlisted) = setBlocked.iter().find(|sReason| !saChecks.contains(*sReason) && **sReason != sShownElsewhere) {
            return Err(format!("Unlisted workflow blocker {sUnlisted}"));
        }
    }
    let jsonReached = &jsonWorkflow["dictWorkflowLevelHighWater"];
    if !jsonReached.is_null() && !jsonReached.is_object() { return Err("dictWorkflowLevelHighWater must be an object".into()); }
    let fjsonCount = |saChecks: &[&str], setBlocked: &BTreeSet<&str>, bCanMeet: bool, sLevel: &str| {
        let iMet = if bCanMeet { saChecks.iter().filter(|sCheck| !setBlocked.contains(*sCheck)).count() } else { 0 };
        fjsonBuildLevelCell(iMet, saChecks.len(), None, false, jsonReached.get(sLevel).is_some())
    };
    Ok(json!({
        "s1":fjsonCount(&["project-repository"], &BTreeSet::new(), bHasRepo, "1"),
        "s2":fjsonCount(&saPublication, &setPublication, bHasRepo, "2"),
        "s3":fjsonCount(&LIST_ENVELOPE_CHECKS, &setEnvelope, bHasRepo && !setEnvelope.contains("host-mode"), "3"),
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fjsonBlock(iStep: i64, sReason: &str) -> Value { json!({"iStepIndex":iStep, "sCriterion":sReason}) }

    fn flistSummarize(jsonCells: &Value) -> Vec<String> {
        ["s1", "s2", "s3"].iter().map(|sKey| {
            let jsonCell = &jsonCells[*sKey];
            format!("{} {}/{} {}", jsonCell["sState"].as_str().unwrap(), jsonCell["iSatisfied"], jsonCell["iTotal"], jsonCell["bRegression"])
        }).collect()
    }

    #[test]
    fn fnNeverCallAnUncheckedLevelAttained() {
        for (iSatisfied, iTotal, optionalsInactivity, bUnknown, sState, bRegression) in [
            (0, 0, Some("not-started"), false, "not-applicable", false), (0, 0, None, true, "not-applicable", false),
            (2, 2, Some("unassessed"), false, "unassessed", true), (2, 2, None, false, "attained", false), (2, 2, None, true, "partial", true),
            (1, 1, Some(""), false, "attained", false), (1, 2, None, true, "partial", true), (0, 2, None, true, "unknown", true), (0, 2, None, false, "none", true),
        ] {
            let jsonExpected = json!({"sState":sState, "iSatisfied":iSatisfied, "iTotal":iTotal, "bRegression":bRegression});
            assert_eq!(fjsonBuildLevelCell(iSatisfied, iTotal, optionalsInactivity, bUnknown, true), jsonExpected);
            assert_eq!(fjsonBuildLevelCell(iSatisfied, iTotal, optionalsInactivity, bUnknown, false)["bRegression"], false);
        }
    }

    #[test]
    fn fnCountOnlyWhatBelongsToTheWholeWorkflow() {
        let jsonPlain = json!({"sProjectRepoPath":"/r", "dictWorkflowLevelHighWater":{"3":"t"}});
        assert_eq!(flistSummarize(&fjsonBuildWorkflowCells(&jsonPlain, &[], &[]).unwrap()), ["attained 1/1 false", "attained 9/9 false", "attained 12/12 false"]);
        let listTwo = [fjsonBlock(-1, "zenodo-verify-stale"), fjsonBlock(-1, "basename-collision"), fjsonBlock(0, "not-in-github-mirror"), fjsonBlock(-1, "missing-ai-declaration-step")];
        let listThree = [fjsonBlock(-1, "image-not-archived"), fjsonBlock(-1, "image-not-archived"), fjsonBlock(2, "dockerfile-not-pinned")];
        assert_eq!(flistSummarize(&fjsonBuildWorkflowCells(&jsonPlain, &listTwo, &listThree).unwrap()), ["attained 1/1 false", "partial 8/10 false", "partial 11/12 true"]);
        let jsonLinked = json!({"sProjectRepoPath":"/r", "dictRemotes":{"arxiv":{"sArxivId":"1"}, "overleaf":{"sProjectId":"p"}}});
        let listLinked = [fjsonBlock(-1, "not-in-overleaf"), fjsonBlock(-1, "arxiv-mismatch")];
        assert_eq!(flistSummarize(&fjsonBuildWorkflowCells(&jsonLinked, &listLinked, &[fjsonBlock(-1, "host-mode")]).unwrap()),
            ["attained 1/1 false", "partial 11/13 false", "none 0/12 false"]);
        let jsonNoRepo = json!({"sProjectRepoPath":"", "dictRemotes":{"arxiv":{"sArxivId":""}, "overleaf":null}});
        assert_eq!(flistSummarize(&fjsonBuildWorkflowCells(&jsonNoRepo, &[], &[]).unwrap()), ["none 0/1 false", "none 0/9 false", "none 0/12 false"]);
    }

    #[test]
    fn fnLowerTheCountForEveryListedBlocker() {
        let jsonLinked = json!({"sProjectRepoPath":"/r", "dictRemotes":{"arxiv":{"sArxivId":"1"}, "overleaf":{"sProjectId":"p"}}});
        for sReason in ["github-verify-stale", "zenodo-verify-stale", "not-in-github-mirror", "not-in-zenodo-deposit", "github-repository-not-public",
            "zenodo-archive-not-public", "ai-models-undeclared", "personal-layer-unanswered", "image-archive-unanswered", "arxiv-mismatch",
            "arxiv-version-stale", "overleaf-verify-stale", "not-in-overleaf"] {
            assert_eq!(fjsonBuildWorkflowCells(&jsonLinked, &[fjsonBlock(-1, sReason)], &[]).unwrap()["s2"]["iSatisfied"], 12, "{sReason}");
        }
        for sReason in ["dockerfile-not-pinned", "dependency-lock-missing", "environment-snapshot-missing", "reproduce-script-missing",
            "l3-attestation-stale", "binaries-not-declared-or-waived", "envelope-not-in-github-mirror", "envelope-not-in-zenodo-archive",
            "attestation-not-in-zenodo-archive", "image-not-archived", "an-archive-is-a-sandbox-deposit", "reproduce-script-stale"] {
            assert_eq!(fjsonBuildWorkflowCells(&jsonLinked, &[], &[fjsonBlock(-1, sReason)]).unwrap()["s3"]["iSatisfied"], 11, "{sReason}");
        }
    }

    #[test]
    fn fnRefuseAWorkflowThatCannotBeCounted() {
        let listUnlisted = [fjsonBlock(-1, "new-check")];
        assert!(fjsonBuildWorkflowCells(&json!({}), &listUnlisted, &[]).is_err());
        assert!(fjsonBuildWorkflowCells(&json!({}), &[], &listUnlisted).is_err());
        assert!(fjsonBuildWorkflowCells(&json!({}), &[fjsonBlock(-1, "not-in-overleaf")], &[]).is_err());
        for jsonWrong in [json!(null), json!([]), json!({"sProjectRepoPath":3}), json!({"dictRemotes":[]}), json!({"dictRemotes":{"arxiv":"x"}}),
            json!({"dictRemotes":{"overleaf":{"sProjectId":7}}}), json!({"dictWorkflowLevelHighWater":"1"})] {
            assert!(fjsonBuildWorkflowCells(&jsonWrong, &[], &[]).is_err(), "{jsonWrong}");
        }
        assert!(fjsonBuildWorkflowCells(&json!({}), &[json!({"iStepIndex":-1})], &[]).is_err());
        assert!(fjsonBuildWorkflowCells(&json!({}), &[], &[json!(3)]).is_err());
    }
}
