//! The reproducibility level that a whole project has reached, from 0 to 3. Every
//! level needs the one below it. Other modules find the reasons against each level;
//! this one adds what those lists cannot say. Nothing here opens a file.
#![forbid(unsafe_code)]

use serde_json::Value;
use crate::declarationFreshness::fbIsDeclaration;
use crate::imageDeposit::fbIsBlank;

/// What is known about a project, all from one poll. Give `true` only for what is
/// known to be so. A list that could not be built must stop the caller, because an
/// empty one says that there is no reason.
pub(crate) struct LevelEvidence<'a> {
    pub(crate) bHasRepository: bool,
    /// The project runs in a container. One on the host has no image to pin, so it
    /// stops at Level 2.
    pub(crate) bHasContainer: bool,
    pub(crate) listLevelOneBlockers: &'a [Value],
    pub(crate) listLevelTwoBlockers: &'a [Value],
    /// The reasons of single steps, from `flistBuildLevelThreeBlockers`.
    pub(crate) listStepBlockers: &'a [Value],
    /// The reasons of the whole project, from `flistBuildProjectBlockers`.
    pub(crate) listProjectBlockers: &'a [Value],
    /// The record of the last Zenodo check alone, or null; not the records of every remote.
    pub(crate) jsonZenodoCheck: &'a Value,
    pub(crate) bManifestComplete: bool,
    /// The manifest was compared with the files and no file contradicts it. A file that
    /// could not be hashed is no contradiction, as in Python.
    pub(crate) bManifestFitsFiles: bool,
    pub(crate) bDeterminismDeclared: bool,
}

/// Report whether every AI Declaration is signed. The Level 2 list can miss a later
/// one whose sign-off is old.
pub(crate) fn fbEveryDeclarationSigned(listSteps: &[Value]) -> bool {
    listSteps.iter().filter(|jsonStep| fbIsDeclaration(jsonStep)).all(|jsonStep| jsonStep["dictVerification"]["sUser"] == "passed")
}

/// Judge a project's level. Input data that was fetched without a committed record
/// of its origin holds the project at 0. Python gives Level 2 in two cases that this
/// refuses: a withheld Zenodo comparison whose counts agree, and a step whose only
/// differing files belong to Level 3.
pub(crate) fn fiJudgeProjectLevel(jsonWorkflow: &Value, recordEvidence: &LevelEvidence) -> Result<i64, String> {
    let listSteps = jsonWorkflow["listSteps"].as_array().ok_or("listSteps must be a list")?;
    let bOriginsKnown = fbIsBlank(&jsonWorkflow["listUnresolvedRemoteDataMarkers"]);
    if !recordEvidence.bHasRepository || !bOriginsKnown || listSteps.is_empty() || !recordEvidence.listLevelOneBlockers.is_empty() { return Ok(0); }
    let bWithheld = !fbIsBlank(&recordEvidence.jsonZenodoCheck["bComparisonWithheld"]);
    if !recordEvidence.listLevelTwoBlockers.is_empty() || bWithheld || !fbEveryDeclarationSigned(listSteps) { return Ok(1); }
    let bReady = recordEvidence.bHasContainer && recordEvidence.bManifestComplete && recordEvidence.bManifestFitsFiles && recordEvidence.bDeterminismDeclared;
    Ok(if bReady && recordEvidence.listStepBlockers.is_empty() && recordEvidence.listProjectBlockers.is_empty() { 3 } else { 2 })
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    /// Judge a project that would be at Level 3, after one change to its workflow and
    /// with some of its evidence spoiled. `sSpoiled` names the parts to spoil.
    fn fiJudgeAfter(sField: &str, jsonValue: Value, sSpoiled: &str) -> i64 {
        let mut jsonWorkflow = json!({"listSteps":[{"sStepId":"a"}, {"sStepKind":"ai-declaration", "dictVerification":{"sUser":"passed"}}]});
        jsonWorkflow[sField] = jsonValue;
        let listReason = [json!({"sCriterion":"any"})];
        let flistReasons = |sPart: &str| -> &[Value] { if sSpoiled.contains(sPart) { &listReason } else { &[] } };
        fiJudgeProjectLevel(&jsonWorkflow, &LevelEvidence {
            bHasRepository: !sSpoiled.contains("repository"), bHasContainer: !sSpoiled.contains("host"), listLevelOneBlockers: flistReasons("one"), listLevelTwoBlockers: flistReasons("two"),
            listStepBlockers: flistReasons("step"), listProjectBlockers: flistReasons("project"), jsonZenodoCheck: &json!({"bComparisonWithheld":sSpoiled.contains("withheld")}),
            bManifestComplete: !sSpoiled.contains("complete"), bManifestFitsFiles: !sSpoiled.contains("fits"), bDeterminismDeclared: !sSpoiled.contains("declared"),
        }).unwrap()
    }

    #[test]
    fn fnStopBelowTheFirstLevelThatFails() {
        for (sSpoiled, iExpected) in [("", 3), ("repository", 0), ("one", 0), ("two", 1), ("withheld", 1), ("step", 2), ("project", 2), ("host", 2), ("complete", 2), ("fits", 2), ("declared", 2),
            ("one two step", 0), ("two project", 1), ("two host", 1)] {
            assert_eq!(fiJudgeAfter("unused", Value::Null, sSpoiled), iExpected, "{sSpoiled}");
        }
    }

    #[test]
    fn fnHoldAProjectBackForWhatItsWorkflowSays() {
        let fjsonMakeSigned = |sUser: &str| json!([{"sStepId":"a"}, {"sStepKind":"ai-declaration", "dictVerification":{"sUser":"passed"}}, {"sStepKind":"ai-declaration", "dictVerification":{"sUser":sUser}}]);
        for (sField, jsonValue, iExpected) in [
            ("listSteps", json!([]), 0), ("listUnresolvedRemoteDataMarkers", json!(["raw/in.csv"]), 0), ("listUnresolvedRemoteDataMarkers", json!([]), 3),
            ("listSteps", fjsonMakeSigned("passed"), 3), ("listSteps", fjsonMakeSigned("stale"), 1),
        ] {
            assert_eq!(fiJudgeAfter(sField, jsonValue.clone(), ""), iExpected, "{jsonValue}");
        }
        assert!(fiJudgeProjectLevel(&json!({}), &LevelEvidence { bHasRepository: true, bHasContainer: true, listLevelOneBlockers: &[], listLevelTwoBlockers: &[], listStepBlockers: &[],
            listProjectBlockers: &[], jsonZenodoCheck: &Value::Null, bManifestComplete: true, bManifestFitsFiles: true, bDeterminismDeclared: true }).is_err());
    }
}
