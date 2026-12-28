//! How far each step has come at Level 3, counting only what applies to it.
#![forbid(unsafe_code)]

use std::collections::BTreeSet;
use serde_json::Value;
use crate::declaredBinaries::{fbCommandNames, flistFindStepBinaries, flistReadDeclaredBinaries, flistReadStepCommands, fsReadProgramName};
use crate::stepLevelCells::{fjsonBuildStepCell, fjsonReadObject, foptionalsNameInactivity};
use crate::stepLevelWarnings::flistReadBlockers;
use crate::stepRepoPaths::{flistResolveOutputRepoPaths, flistResolveScriptRepoPaths, flistResolveStandardRepoPaths, foptionalsResolveDeclarationRepoPath};

const LIST_LEVEL_THREE_CHECKS: [&str; 6] = [
    "missing-from-manifest", "script-not-pinned", "nondeterminism-undeclared", "binary-not-declared", "binary-not-captured", "binary-drifted",
];

/// The reason given when a program's bytes could not be read for comparison. It
/// has no row of its own: it makes the row for a changed program unknown.
const S_PROGRAM_UNCHECKABLE: &str = "binary-uncheckable";

/// List the Level 3 checks that apply to a step, because it declares a file,
/// runs a script, uses randomness without a seed, or uses a program.
fn fsetFindApplicableChecks(jsonStep: &Value, jsonWorkflow: &Value, saDeclared: &[String], saKnownPrograms: &[&str], bArchiveTests: bool) -> Result<BTreeSet<&'static str>, String> {
    let saScripts = flistResolveScriptRepoPaths(jsonStep)?;
    let mut saPaths = flistResolveOutputRepoPaths(jsonStep, jsonWorkflow)?;
    if bArchiveTests { saPaths.extend(flistResolveStandardRepoPaths(jsonStep)?); }
    saPaths.extend(foptionalsResolveDeclarationRepoPath(jsonStep)?);
    let saCommands = flistReadStepCommands(jsonStep)?;
    let bUsesProgram = !flistFindStepBinaries(jsonStep, saDeclared)?.is_empty();
    let mut iterNames = saDeclared.iter().map(|sPath| fsReadProgramName(sPath)).chain(saKnownPrograms.iter().copied());
    Ok([
        ("missing-from-manifest", saPaths.iter().chain(&saScripts).any(|sPath| !sPath.is_empty())),
        ("script-not-pinned", !saScripts.is_empty()),
        ("nondeterminism-undeclared", fjsonReadObject(jsonStep, "dictVerification")?["bUnseededRandomnessWarning"] == true),
        ("binary-not-declared", iterNames.any(|sName| saCommands.iter().any(|sCommand| fbCommandNames(sCommand, sName)))),
        ("binary-not-captured", bUsesProgram),
        ("binary-drifted", bUsesProgram),
    ].into_iter().filter(|(_, bApplies)| *bApplies).map(|(sCheck, _)| sCheck).collect())
}

/// Collect one step's failing checks. A blocker names its main reason and lists
/// them all; one without a list has only its main reason.
fn fsetCollectFailures<'a>(listBlockers: &'a [Value], iStep: usize) -> Result<BTreeSet<&'a str>, String> {
    let mut setFailing = BTreeSet::new();
    for jsonBlocker in listBlockers.iter().filter(|jsonBlocker| jsonBlocker["iStepIndex"] == iStep) {
        let _ = setFailing.insert(jsonBlocker["sCriterion"].as_str().ok_or("Expected a reason for each blocker")?);
        match &jsonBlocker["listFailingCriteria"] {
            Value::Null => {}
            jsonFailing => for jsonReason in jsonFailing.as_array().ok_or("listFailingCriteria must be a list")? {
                let _ = setFailing.insert(jsonReason.as_str().ok_or("listFailingCriteria must hold text")?);
            },
        }
    }
    match setFailing.iter().find(|sReason| **sReason != S_PROGRAM_UNCHECKABLE && !LIST_LEVEL_THREE_CHECKS.contains(*sReason)) {
        Some(sUnknown) => Err(format!("Unknown step blocker {sUnknown}")),
        None => Ok(setFailing),
    }
}

/// Build every step's Level 3 status. A step with nothing to reproduce reads as
/// not applicable, never as attained. A host project, or one with no repository,
/// meets nothing. A program that could not be checked counts in the total and is
/// never met. `saKnownPrograms` names programs to look for in commands even when
/// the workflow does not declare them.
pub(crate) fn flistBuildLevelThreeCells(jsonWorkflow: &Value, listBlockers: &[Value], setWithOutputs: &BTreeSet<usize>, saKnownPrograms: &[&str]) -> Result<Vec<Value>, String> {
    let listSteps = jsonWorkflow["listSteps"].as_array().ok_or("listSteps must be a list")?;
    let bHasRepo = match &jsonWorkflow["sProjectRepoPath"] {
        Value::Null => false,
        jsonPath => !jsonPath.as_str().ok_or("sProjectRepoPath must be text")?.is_empty(),
    };
    let bArchiveTests = match jsonWorkflow.get("bArchiveTests") {
        None => true,
        Some(jsonArchive) => jsonArchive.as_bool().ok_or("bArchiveTests must be true or false")?,
    };
    let listReasons = flistReadBlockers(listBlockers)?;
    if listReasons.iter().any(|(iStep, _)| usize::try_from(*iStep).is_ok_and(|iIndex| iIndex >= listSteps.len())) {
        return Err("A blocker names a step that does not exist".into());
    }
    let bCanMeet = bHasRepo && !listReasons.iter().any(|(iStep, sReason)| *iStep < 0 && *sReason == "host-mode");
    let saDeclared = flistReadDeclaredBinaries(jsonWorkflow)?;
    listSteps.iter().enumerate().map(|(iStep, jsonStep)| {
        if !jsonStep.is_object() { return Err(format!("Step {iStep} must be an object")); }
        let setFailing = fsetCollectFailures(listBlockers, iStep)?;
        let setApplicable = fsetFindApplicableChecks(jsonStep, jsonWorkflow, &saDeclared, saKnownPrograms, bArchiveTests).map_err(|sError| format!("Step {iStep}: {sError}"))?;
        let bUncheckable = bCanMeet && setFailing.contains(S_PROGRAM_UNCHECKABLE) && !setFailing.contains("binary-drifted");
        let listRequirements: Vec<(&str, Option<bool>)> = LIST_LEVEL_THREE_CHECKS.iter().filter_map(|sCheck| {
            if bUncheckable && *sCheck == "binary-drifted" { return Some((*sCheck, None)); }
            let bFailing = setFailing.contains(sCheck);
            (!bCanMeet || bFailing || setApplicable.contains(sCheck)).then_some((*sCheck, Some(bCanMeet && !bFailing)))
        }).collect();
        let optionalsInactivity = foptionalsNameInactivity(jsonStep, fjsonReadObject(jsonStep, "dictVerification")?, setWithOutputs.contains(&iStep))?;
        fjsonBuildStepCell(jsonStep, "3", &listRequirements, optionalsInactivity)
    }).collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    /// Judge one step that has run, and list each requirement with `+`, `-` or, if unknown, `?`.
    fn fsSummarize(jsonStep: &Value, jsonBlockers: Value, jsonChanges: Value) -> String {
        let mut jsonWorkflow = json!({"sProjectRepoPath":"/r", "sPlot":"Plot", "listDeclaredBinaries":[{"sBinaryPath":"/b/model", "sPurpose":"p", "sExpectedVersion":"1"}]});
        for (sKey, jsonValue) in jsonChanges.as_object().unwrap() { jsonWorkflow[sKey] = jsonValue.clone(); }
        jsonWorkflow["listSteps"] = json!([jsonStep]);
        jsonWorkflow["listSteps"][0]["dictRunStats"] = json!({"x":1});
        let jsonCell = flistBuildLevelThreeCells(&jsonWorkflow, jsonBlockers.as_array().unwrap(), &BTreeSet::new(), &["common"]).unwrap().remove(0);
        let sChecks: String = jsonCell["listRequirements"].as_array().unwrap().iter()
            .map(|jsonItem| format!(" {}{}", match jsonItem["bMet"].as_bool() { Some(true) => "+", Some(false) => "-", None => "?" }, jsonItem["sName"].as_str().unwrap())).collect();
        format!("{}{sChecks}", jsonCell["sState"].as_str().unwrap())
    }

    #[test]
    fn fnCountOnlyTheChecksThatApply() {
        for (jsonStep, sExpected) in [
            (json!({}), "not-applicable"), (json!({"saPlotFiles":["{sPlot}/a"]}), "attained +missing-from-manifest"), (json!({"saPlotFiles":["{sMissing}"]}), "not-applicable"),
            (json!({"saOutputDataFiles":["a"]}), "attained +missing-from-manifest"), (json!({"dictTests":{"dictIntegrity":{"sStandardsPath":"a"}}}), "attained +missing-from-manifest"),
            (json!({"sStepKind":"ai-declaration", "sDeclarationFile":"a"}), "attained +missing-from-manifest"),
            (json!({"saDataCommands":["python a.py"]}), "attained +missing-from-manifest +script-not-pinned"),
            (json!({"dictVerification":{"bUnseededRandomnessWarning":true}}), "attained +nondeterminism-undeclared"),
            (json!({"saDataCommands":["common in"]}), "attained +binary-not-declared"), (json!({"saDataCommands":["commonly in"]}), "not-applicable"),
            (json!({"saPlotCommands":["model in"]}), "attained +binary-not-declared +binary-not-captured +binary-drifted"),
            (json!({"saBinaryDependencies":["model"]}), "attained +binary-not-captured +binary-drifted"),
        ] {
            assert_eq!(fsSummarize(&jsonStep, json!([]), json!({})), sExpected, "{jsonStep}");
        }
        let jsonStandards = json!({"dictTests":{"dictIntegrity":{"sStandardsPath":"a"}}});
        assert_eq!(fsSummarize(&jsonStandards, json!([]), json!({"bArchiveTests":false})), "not-applicable");
    }

    #[test]
    fn fnShowEveryFailingCheck() {
        let jsonStep = json!({"saDataCommands":["python a.py"]});
        let jsonFailing = json!([{"iStepIndex":0, "sCriterion":"script-not-pinned", "listFailingCriteria":["script-not-pinned", "binary-drifted"]}]);
        assert_eq!(fsSummarize(&jsonStep, jsonFailing, json!({})), "partial +missing-from-manifest -script-not-pinned -binary-drifted");
        assert_eq!(fsSummarize(&jsonStep, json!([{"iStepIndex":0, "sCriterion":"missing-from-manifest"}]), json!({})), "partial -missing-from-manifest +script-not-pinned");
        let sNothing = LIST_LEVEL_THREE_CHECKS.iter().fold(String::from("none"), |sText, sCheck| format!("{sText} -{sCheck}"));
        assert_eq!(fsSummarize(&jsonStep, json!([{"iStepIndex":-1, "sCriterion":"host-mode"}]), json!({})), sNothing);
        assert_eq!(fsSummarize(&jsonStep, json!([]), json!({"sProjectRepoPath":""})), sNothing);
        let jsonIdle = json!({"sProjectRepoPath":"/r", "listSteps":[{"saPlotFiles":["a"]}, {}]});
        let listCells = flistBuildLevelThreeCells(&jsonIdle, &[], &BTreeSet::from([0]), &[]).unwrap();
        assert_eq!((&listCells[0]["sState"], &listCells[1]["sState"]), (&json!("unassessed"), &json!("not-applicable")));
    }

    #[test]
    fn fnLeaveAnUncheckableProgramUnknown() {
        let jsonStep = json!({"saDataCommands":["python a.py"], "saBinaryDependencies":["model"]});
        let fjsonBlock = |saFailing: &[&str]| json!([{"iStepIndex":0, "sCriterion":saFailing[0], "listFailingCriteria":saFailing}]);
        assert_eq!(fsSummarize(&jsonStep, fjsonBlock(&["binary-uncheckable"]), json!({})),
            "partial +missing-from-manifest +script-not-pinned +binary-not-captured ?binary-drifted");
        assert_eq!(fsSummarize(&json!({}), fjsonBlock(&["binary-uncheckable"]), json!({})), "unknown ?binary-drifted");
        assert_eq!(fsSummarize(&json!({}), fjsonBlock(&["binary-drifted", "binary-uncheckable"]), json!({})), "none -binary-drifted");
        let sNoRepository = fsSummarize(&json!({}), fjsonBlock(&["binary-uncheckable"]), json!({"sProjectRepoPath":""}));
        assert!(sNoRepository.starts_with("none ") && sNoRepository.ends_with(" -binary-drifted"), "{sNoRepository}");
    }

    #[test]
    fn fnRefuseWhatLevelThreeCannotJudge() {
        for jsonWrong in [json!({}), json!({"listSteps":[1]}), json!({"listSteps":[], "bArchiveTests":"no"}), json!({"listSteps":[], "sProjectRepoPath":1}), json!({"listSteps":[{"saDataCommands":[1]}]})] {
            assert!(flistBuildLevelThreeCells(&jsonWrong, &[], &BTreeSet::new(), &[]).is_err(), "{jsonWrong}");
        }
        for jsonBlocker in [json!({"iStepIndex":1, "sCriterion":"binary-drifted"}), json!({"iStepIndex":0, "sCriterion":"new-check"}),
            json!({"iStepIndex":0, "sCriterion":"binary-drifted", "listFailingCriteria":["new-check"]}), json!({"iStepIndex":0, "sCriterion":"binary-drifted", "listFailingCriteria":"all"})] {
            assert!(flistBuildLevelThreeCells(&json!({"listSteps":[{}]}), &[jsonBlocker.clone()], &BTreeSet::new(), &[]).is_err(), "{jsonBlocker}");
        }
    }
}
