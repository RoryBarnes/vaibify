//! How far each step has come at Levels 1 and 2, requirement by requirement.
#![forbid(unsafe_code)]

use std::collections::BTreeSet;
use serde_json::{Value, json};
use crate::levelCells::{fbNamesRemote, fjsonBuildLevelCell};
use crate::stepLevelWarnings::flistReadBlockers;

const LIST_TEST_KINDS: [&str; 4] = ["sUnitTest", "sIntegrity", "sQualitative", "sQuantitative"];
const LIST_LEVEL_ONE_REASONS: [&str; 10] = [
    "input-data-undeclared", "dependency-unreconciled", "upstream-modified", "outputs-modified", "script-stale", "axis-not-green",
    "test-freshness-unchecked", "dependency-scan-not-current", "attestation-stale", "user-not-approved",
];
const LIST_LEVEL_TWO_REASONS: [&str; 7] = [
    "not-in-github-mirror", "not-in-zenodo-deposit", "figure-not-frozen", "basename-collision", "ai-declaration-unattested",
    "ai-declaration-stale", "ai-declaration-uncheckable",
];

/// Read an object field, taking a missing or null one as empty.
pub(crate) fn fjsonReadObject<'a>(jsonParent: &'a Value, sField: &str) -> Result<&'a Value, String> {
    match jsonParent.get(sField) {
        None | Some(Value::Null) => Ok(&Value::Null),
        Some(jsonValue) if jsonValue.is_object() => Ok(jsonValue),
        Some(_) => Err(format!("{sField} must be an object")),
    }
}

/// Report whether a list field names anything.
pub(crate) fn fbListsAnything(jsonParent: &Value, sField: &str) -> Result<bool, String> {
    match &jsonParent[sField] {
        Value::Null => Ok(false),
        jsonValue => jsonValue.as_array().map(|listItems| !listItems.is_empty()).ok_or_else(|| format!("{sField} must be a list")),
    }
}

/// Collect one step's reasons at one level, refusing any this file does not know.
fn fsetCollectStepReasons<'a>(listReasons: &[(i64, &'a str)], iStep: usize, saKnown: &[&str]) -> Result<BTreeSet<&'a str>, String> {
    let setReasons: BTreeSet<&str> = listReasons.iter().filter(|(iBlocked, _)| usize::try_from(*iBlocked) == Ok(iStep)).map(|(_, sReason)| *sReason).collect();
    match setReasons.iter().find(|sReason| !saKnown.contains(*sReason)) {
        Some(sUnknown) => Err(format!("Unknown step blocker {sUnknown}")),
        None => Ok(setReasons),
    }
}

/// Name a step that has no recorded run, test or sign-off: `unassessed` when
/// some of its outputs exist, otherwise `not-started`.
pub(crate) fn foptionalsNameInactivity(jsonStep: &Value, jsonVerification: &Value, bHasOutputs: bool) -> Result<Option<&'static str>, String> {
    let bRan = fjsonReadObject(jsonStep, "dictRunStats")?.as_object().is_some_and(|dictStats| !dictStats.is_empty());
    let bSigned = !matches!(jsonVerification["sLastUserUpdate"].as_str(), None | Some(""))
        || !(jsonVerification["sUser"].is_null() || jsonVerification["sUser"] == "untested");
    let bTested = LIST_TEST_KINDS.iter().any(|sKind| jsonVerification.get(*sKind).is_some_and(|jsonResult| jsonResult != "untested"));
    Ok(if bRan || bSigned || bTested { None } else if bHasOutputs { Some("unassessed") } else { Some("not-started") })
}

/// List a step's Level 1 requirements and whether each is met; `None` means it
/// could not be checked. An AI declaration step has none, because its sign-off
/// belongs to Level 2. A passed test whose files could not be compared with its
/// record counts as unchecked, never as met; a step with no test results gets one
/// unknown row in their place.
fn flistJudgeLevelOne(jsonStep: &Value, jsonVerification: &Value, setReasons: &BTreeSet<&str>, bUnchecked: bool) -> Result<Vec<(&'static str, Option<bool>)>, String> {
    if jsonStep["sStepKind"] == "ai-declaration" { return Ok(Vec::new()); }
    let mut listRequirements = Vec::new();
    for sKind in LIST_TEST_KINDS {
        if let Some(jsonResult) = jsonVerification.get(sKind) {
            let bPassed = matches!(jsonResult.as_str(), Some("passed" | "passed-from-marker" | "unnecessary"));
            listRequirements.push((sKind, if bPassed && bUnchecked { None } else { Some(bPassed) }));
        }
    }
    if bUnchecked && listRequirements.is_empty() { listRequirements.push(("test-freshness", None)); }
    let bSignOffStale = jsonVerification["sUser"] == "stale" && !jsonVerification["sLastUserUpdate"].is_null();
    let bReadable = !jsonStep.get("dictVerification").is_some_and(Value::is_null);
    let bInOrder = bReadable && jsonVerification["bUpstreamModified"] != true && !fbListsAnything(jsonVerification, "listModifiedFiles")? && !bSignOffStale
        && !["upstream-modified", "outputs-modified", "script-stale", "attestation-stale"].iter().any(|sReason| setReasons.contains(sReason));
    listRequirements.push(("user-attestation", Some(jsonVerification["sUser"] == "passed")));
    listRequirements.push(("timing-clean", Some(bInOrder)));
    listRequirements.push(("input-data-declared", Some(fbListsAnything(jsonStep, "saInputDataFiles")? || jsonStep["bNoInputData"] == true)));
    if setReasons.contains("dependency-unreconciled") {
        listRequirements.push(("dependencies-reconciled", Some(false)));
    } else if setReasons.contains("dependency-scan-not-current") {
        listRequirements.push(("dependencies-reconciled", None));
    }
    Ok(listRequirements)
}

/// List a step's Level 2 requirements for a workflow with a repository. A remote
/// whose last check is out of date makes its requirement unknown.
fn flistJudgeLevelTwo(jsonStep: &Value, setReasons: &BTreeSet<&str>, bGithubUnknown: bool, bZenodoUnknown: bool, bTracksFigures: bool) -> Result<Vec<(&'static str, Option<bool>)>, String> {
    let foptionalbClear = |bUnknown: bool, sReason: &str| if bUnknown { None } else { Some(!setReasons.contains(sReason)) };
    let mut listRequirements = vec![
        ("github-mirror", foptionalbClear(bGithubUnknown, "not-in-github-mirror")),
        ("zenodo-deposit", foptionalbClear(bZenodoUnknown, "not-in-zenodo-deposit")),
    ];
    let bHasPlots = fbListsAnything(jsonStep, "saPlotFiles")? && jsonStep["saPlotFiles"].as_array().is_some_and(|listPlots| listPlots.iter().any(|jsonPlot| jsonPlot.as_str().is_some_and(|sPlot| !sPlot.is_empty())));
    if bTracksFigures && bHasPlots { listRequirements.push(("figure-frozen", foptionalbClear(false, "figure-not-frozen"))); }
    if setReasons.contains("basename-collision") { listRequirements.push(("unique-basenames", Some(false))); }
    if jsonStep["sStepKind"] == "ai-declaration" {
        let bRefused = setReasons.contains("ai-declaration-unattested") || setReasons.contains("ai-declaration-stale");
        listRequirements.push(("ai-declaration-attested", if setReasons.contains("ai-declaration-uncheckable") { None } else { Some(!bRefused) }));
    }
    Ok(listRequirements)
}

/// Build one step's status at a level from its requirements, so that the counts
/// and the listed requirements always agree.
pub(crate) fn fjsonBuildStepCell(jsonStep: &Value, sLevel: &str, listRequirements: &[(&str, Option<bool>)], optionalsInactivity: Option<&str>) -> Result<Value, String> {
    let bReached = fjsonReadObject(jsonStep, "dictLevelHighWater")?.get(sLevel).is_some();
    let iMet = listRequirements.iter().filter(|(_, optionalbMet)| *optionalbMet == Some(true)).count();
    let bUnknown = listRequirements.iter().any(|(_, optionalbMet)| optionalbMet.is_none());
    let mut jsonCell = fjsonBuildLevelCell(iMet, listRequirements.len(), optionalsInactivity, bUnknown, bReached);
    jsonCell["listRequirements"] = listRequirements.iter().map(|(sName, optionalbMet)| json!({"sName":sName, "bMet":optionalbMet})).collect();
    Ok(jsonCell)
}

/// Build every step's Level 1 and Level 2 status. `setWithOutputs` holds the
/// steps with an output on disk and `setUnchecked` those whose test files could
/// not be compared. Without a repository nothing counts as published. A step
/// with a Level 1 blocker whose requirements all look met is an error, so that a
/// blocked step never reads as attained. All inputs must come from one poll and
/// one unchanged workflow, and the caller must show an error, never old results.
pub(crate) fn flistBuildStepCells(jsonWorkflow: &Value, listLevelOneBlockers: &[Value], listLevelTwoBlockers: &[Value], setWithOutputs: &BTreeSet<usize>, setUnchecked: &BTreeSet<usize>) -> Result<Vec<Value>, String> {
    let listSteps = jsonWorkflow["listSteps"].as_array().ok_or("listSteps must be a list")?;
    let bHasRepo = match &jsonWorkflow["sProjectRepoPath"] {
        Value::Null => false,
        jsonPath => !jsonPath.as_str().ok_or("sProjectRepoPath must be text")?.is_empty(),
    };
    let bTracksFigures = fbNamesRemote(jsonWorkflow, "overleaf", "sProjectId")?;
    let listLevelOne = flistReadBlockers(listLevelOneBlockers)?;
    let listLevelTwo = flistReadBlockers(listLevelTwoBlockers)?;
    if listLevelOne.iter().any(|(iStep, _)| *iStep < 0) { return Err("A Level 1 blocker must name its step".into()); }
    if listLevelOne.iter().chain(&listLevelTwo).any(|(iStep, _)| usize::try_from(*iStep).is_ok_and(|iIndex| iIndex >= listSteps.len())) {
        return Err("A blocker names a step that does not exist".into());
    }
    let fbWorkflowHas = |sReason: &str| listLevelTwo.iter().any(|(iStep, sFound)| *iStep < 0 && *sFound == sReason);
    let bGithubUnknown = fbWorkflowHas("github-verify-stale");
    let bZenodoUnknown = fbWorkflowHas("zenodo-verify-stale") || fbWorkflowHas("zenodo-archive-not-public");
    listSteps.iter().enumerate().map(|(iStep, jsonStep)| {
        if !jsonStep.is_object() { return Err(format!("Step {iStep} must be an object")); }
        let jsonVerification = fjsonReadObject(jsonStep, "dictVerification")?;
        let mut setOne = fsetCollectStepReasons(&listLevelOne, iStep, &LIST_LEVEL_ONE_REASONS)?;
        for jsonBlocker in listLevelOneBlockers.iter().filter(|jsonBlocker| jsonBlocker["iStepIndex"] == iStep) {
            match &jsonBlocker["sDependencyState"] {
                Value::Null => {}
                jsonState if jsonState == "unreconciled" => { setOne.insert("dependency-unreconciled"); }
                jsonState if jsonState == "not-current" => { setOne.insert("dependency-scan-not-current"); }
                jsonState => return Err(format!("Unknown dependency state {jsonState}")),
            }
        }
        let listOne = flistJudgeLevelOne(jsonStep, jsonVerification, &setOne, setUnchecked.contains(&iStep))?;
        if !setOne.is_empty() && !listOne.is_empty() && listOne.iter().all(|(_, optionalbMet)| *optionalbMet == Some(true)) {
            return Err(format!("Step {iStep} is blocked at Level 1 for a reason none of its requirements show"));
        }
        let setTwo = fsetCollectStepReasons(&listLevelTwo, iStep, &LIST_LEVEL_TWO_REASONS)?;
        let optionalsInactivity = foptionalsNameInactivity(jsonStep, jsonVerification, setWithOutputs.contains(&iStep))?;
        let listTwo = if bHasRepo {
            flistJudgeLevelTwo(jsonStep, &setTwo, bGithubUnknown, bZenodoUnknown, bTracksFigures)?
        } else { vec![("github-mirror", Some(false)), ("zenodo-deposit", Some(false))] };
        Ok(json!({
            "s1":fjsonBuildStepCell(jsonStep, "1", &listOne, optionalsInactivity)?,
            "s2":fjsonBuildStepCell(jsonStep, "2", &listTwo, optionalsInactivity)?,
        }))
    }).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fjsonBlock(iStep: i64, sReason: &str) -> Value { json!({"iStepIndex":iStep, "sCriterion":sReason}) }

    fn fjsonMakeGoodStep() -> Value {
        json!({"bNoInputData":true, "saPlotFiles":["a.pdf"], "dictVerification":{"sUser":"passed", "sLastUserUpdate":"t", "sUnitTest":"passed", "sIntegrity":"unnecessary"}})
    }

    /// Judge one step in a linked project and shorten a status to its state and unmet or unknown names.
    fn fsSummarize(jsonStep: &Value, sLevel: &str, listOne: &[Value], listTwo: &[Value], bOutputs: bool, bUnchecked: bool) -> String {
        let jsonWorkflow = json!({"sProjectRepoPath":"/r", "listSteps":[jsonStep], "dictRemotes":{"overleaf":{"sProjectId":"p"}}});
        let fsetChoose = |bChosen: bool| if bChosen { BTreeSet::from([0]) } else { BTreeSet::new() };
        let jsonCell = flistBuildStepCells(&jsonWorkflow, listOne, listTwo, &fsetChoose(bOutputs), &fsetChoose(bUnchecked)).unwrap()[0][sLevel].clone();
        let sNames: String = jsonCell["listRequirements"].as_array().unwrap().iter().filter(|jsonItem| jsonItem["bMet"] != true)
            .map(|jsonItem| format!(" {}={}", jsonItem["sName"].as_str().unwrap(), jsonItem["bMet"])).collect();
        format!("{} {}/{}{sNames}", jsonCell["sState"].as_str().unwrap(), jsonCell["iSatisfied"], jsonCell["iTotal"])
    }

    #[test]
    fn fnJudgeLevelOneByEveryRequirement() {
        let jsonGood = fjsonMakeGoodStep();
        assert_eq!(fsSummarize(&jsonGood, "s1", &[], &[], false, false), "attained 5/5");
        assert_eq!(fsSummarize(&jsonGood, "s1", &[], &[], false, true), "partial 3/5 sUnitTest=null sIntegrity=null");
        for (sPath, jsonValue, sExpected) in [
            ("/dictVerification/sUnitTest", json!("failed"), "partial 4/5 sUnitTest=false"), ("/dictVerification/sUnitTest", json!("passed-from-marker"), "attained 5/5"),
            ("/dictVerification/sUser", json!("stale"), "partial 3/5 user-attestation=false timing-clean=false"), ("/bNoInputData", json!(false), "partial 4/5 input-data-declared=false"),
        ] {
            let mut jsonStep = jsonGood.clone();
            *jsonStep.pointer_mut(sPath).unwrap() = jsonValue;
            assert_eq!(fsSummarize(&jsonStep, "s1", &[], &[], false, false), sExpected, "{sPath}");
        }
        for (sField, jsonValue) in [("bUpstreamModified", json!(true)), ("listModifiedFiles", json!(["a"]))] {
            let mut jsonStep = jsonGood.clone();
            jsonStep["dictVerification"][sField] = jsonValue;
            assert_eq!(fsSummarize(&jsonStep, "s1", &[], &[], false, false), "partial 4/5 timing-clean=false", "{sField}");
        }
        for sReason in ["upstream-modified", "outputs-modified", "script-stale", "attestation-stale"] {
            assert_eq!(fsSummarize(&jsonGood, "s1", &[fjsonBlock(0, sReason)], &[], false, false), "partial 4/5 timing-clean=false", "{sReason}");
        }
        let jsonNull = json!({"bNoInputData":true, "dictVerification":null, "dictRunStats":{"x":1}});
        assert_eq!(fsSummarize(&jsonNull, "s1", &[], &[], false, false), "partial 1/3 user-attestation=false timing-clean=false");
        for (sState, sMet) in [("unreconciled", "false"), ("not-current", "null")] {
            let jsonBlocker = json!({"iStepIndex":0, "sCriterion":"axis-not-green", "sDependencyState":sState});
            assert_eq!(fsSummarize(&jsonGood, "s1", &[jsonBlocker], &[], false, false), format!("partial 5/6 dependencies-reconciled={sMet}"));
        }
    }

    #[test]
    fn fnJudgeLevelTwoByEveryRequirement() {
        let jsonGood = fjsonMakeGoodStep();
        assert_eq!(fsSummarize(&jsonGood, "s2", &[], &[], false, false), "attained 3/3");
        for (iStep, sReason, sExpected) in [
            (0, "not-in-github-mirror", "partial 2/3 github-mirror=false"), (0, "not-in-zenodo-deposit", "partial 2/3 zenodo-deposit=false"),
            (0, "figure-not-frozen", "partial 2/3 figure-frozen=false"), (0, "basename-collision", "partial 3/4 unique-basenames=false"),
            (-1, "github-verify-stale", "partial 2/3 github-mirror=null"), (-1, "zenodo-verify-stale", "partial 2/3 zenodo-deposit=null"),
            (-1, "zenodo-archive-not-public", "partial 2/3 zenodo-deposit=null"), (-1, "basename-collision", "attained 3/3"),
        ] {
            assert_eq!(fsSummarize(&jsonGood, "s2", &[], &[fjsonBlock(iStep, sReason)], false, false), sExpected, "{sReason}");
        }
        let jsonDeclaration = json!({"sStepKind":"ai-declaration", "dictVerification":{"sUser":"passed"}});
        assert_eq!(fsSummarize(&jsonDeclaration, "s1", &[], &[], false, false), "not-applicable 0/0");
        assert_eq!(fsSummarize(&jsonDeclaration, "s2", &[], &[], false, false), "attained 3/3");
        for (sReason, sMet) in [("ai-declaration-unattested", "false"), ("ai-declaration-stale", "false"), ("ai-declaration-uncheckable", "null")] {
            assert_eq!(fsSummarize(&jsonDeclaration, "s2", &[], &[fjsonBlock(0, sReason)], false, false), format!("partial 2/3 ai-declaration-attested={sMet}"));
        }
        let jsonBare = json!({"listSteps":[jsonGood, {"dictLevelHighWater":{"2":"t"}, "dictRunStats":{"x":1}}]});
        let listCells = flistBuildStepCells(&jsonBare, &[], &[], &BTreeSet::new(), &BTreeSet::new()).unwrap();
        assert_eq!((&listCells[0]["s2"]["sState"], &listCells[0]["s2"]["iTotal"]), (&json!("none"), &json!(2)));
        assert_eq!((&listCells[1]["s2"]["bRegression"], &listCells[1]["s1"]["bRegression"]), (&json!(true), &json!(false)));
    }

    #[test]
    fn fnShowAStepNobodyHasTouched() {
        for (jsonStep, bActive) in [
            (json!({}), false), (json!({"dictVerification":null, "dictRunStats":null, "dictLevelHighWater":null}), false), (json!({"dictRunStats":{}, "dictVerification":{"sUser":"untested", "sUnitTest":"untested", "sLastUserUpdate":""}}), false),
            (json!({"dictRunStats":{"x":1}}), true), (json!({"dictVerification":{"sLastUserUpdate":"t"}}), true),
            (json!({"dictVerification":{"sUser":"failed"}}), true), (json!({"dictVerification":{"sQuantitative":"failed"}}), true),
        ] {
            let sBare = fsSummarize(&jsonStep, "s2", &[], &[], false, false);
            let sWithOutputs = fsSummarize(&jsonStep, "s2", &[], &[], true, false);
            assert_eq!((sBare.starts_with("not-started"), sWithOutputs.starts_with("unassessed")), (!bActive, !bActive), "{jsonStep}");
        }
    }

    #[test]
    fn fnRefuseAStepThatCannotBeJudged() {
        let setNone = BTreeSet::new();
        for jsonWrong in [json!({}), json!({"listSteps":[3]}), json!({"listSteps":[{"dictVerification":[]}]}), json!({"listSteps":[{"dictRunStats":[1]}]}),
            json!({"listSteps":[{"dictVerification":{"listModifiedFiles":"a"}}]}), json!({"listSteps":[{"dictLevelHighWater":"1"}]}), json!({"listSteps":[], "sProjectRepoPath":1})] {
            assert!(flistBuildStepCells(&jsonWrong, &[], &[], &setNone, &setNone).is_err(), "{jsonWrong}");
        }
        let jsonWorkflow = json!({"listSteps":[{}]});
        for jsonBlocker in [fjsonBlock(-1, "script-stale"), fjsonBlock(1, "script-stale"), fjsonBlock(0, "new-check"), json!({"iStepIndex":0, "sCriterion":"script-stale", "sDependencyState":"odd"})] {
            assert!(flistBuildStepCells(&jsonWorkflow, &[jsonBlocker.clone()], &[], &setNone, &setNone).is_err(), "{jsonBlocker}");
        }
        let jsonNoTests = json!({"listSteps":[{"bNoInputData":true, "dictVerification":{"sUser":"passed", "sLastUserUpdate":"t"}}]});
        assert_eq!(fsSummarize(&jsonNoTests["listSteps"][0], "s1", &[fjsonBlock(0, "test-freshness-unchecked")], &[], false, true), "partial 3/4 test-freshness=null");
        assert!(flistBuildStepCells(&jsonNoTests, &[fjsonBlock(0, "test-freshness-unchecked")], &[], &setNone, &setNone).is_err());
        for jsonBlocker in [fjsonBlock(1, "figure-not-frozen"), fjsonBlock(0, "new-check")] {
            assert!(flistBuildStepCells(&jsonWorkflow, &[], &[jsonBlocker.clone()], &setNone, &setNone).is_err(), "{jsonBlocker}");
        }
    }
}
