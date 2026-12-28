//! Each step's warning, and the record of when it first reached each level.
#![forbid(unsafe_code)]

use std::collections::BTreeSet;
use serde_json::{Value, json};

fn fsReadCellState<'a>(jsonCells: &'a Value, iLevel: usize) -> &'a str {
    jsonCells[format!("s{iLevel}").as_str()]["sState"].as_str().unwrap_or_default()
}

/// Find the lowest level a step has not reached, or 4 when it has reached all
/// three. A level with no requirements counts as reached, and an unknown or
/// missing one does not.
fn fiFindLowestUnreachedLevel(jsonCells: &Value) -> usize {
    (1..=3).find(|&iLevel| !matches!(fsReadCellState(jsonCells, iLevel), "attained" | "not-applicable")).unwrap_or(4)
}

/// Build the one warning a step shows. It speaks for the lowest level the step
/// has not reached, and only when that level was lost or its files are out of
/// order. A newer program is mentioned when nothing else is wrong, unless every
/// level is reached, because then its bytes already matched.
fn fjsonBuildStepWarning(jsonStep: &Value, jsonCells: &Value, setCriteria: &BTreeSet<&str>, bNewerBinary: bool) -> Value {
    let iLowest = fiFindLowestUnreachedLevel(jsonCells);
    let bOutOfOrder = iLowest == 1 && ["upstream-modified", "outputs-modified", "script-stale", "attestation-stale"].iter().any(|sCriterion| setCriteria.contains(sCriterion));
    let bRegressed = iLowest <= 3 && jsonCells[format!("s{iLowest}").as_str()]["bRegression"] == true;
    let bFailedTests = iLowest == 1 && ["sUnitTest", "sIntegrity", "sQualitative", "sQuantitative"].iter()
        .any(|sTest| jsonStep["dictVerification"][*sTest] == "failed");
    let (jsonLevel, jsonSeverity, sHint) = if bRegressed || bOutOfOrder {
        if bFailedTests {
            (json!(iLowest), json!("red"), "Tests failed at Level 1 — re-run the failing tests, then verify".to_string())
        } else if bOutOfOrder {
            (json!(iLowest), json!("orange"), "Outputs are out of timestamp order — re-run the step to clear it".to_string())
        } else {
            (json!(iLowest), json!("orange"), format!("Level {iLowest} was previously attained and has regressed"))
        }
    } else if bNewerBinary && iLowest <= 3 {
        (json!(1), json!("orange"), "A binary this step depends on was modified after the step's outputs were produced — re-run the step to confirm the results still hold".to_string())
    } else {
        (Value::Null, Value::Null, String::new())
    };
    json!({"iLowestNonAttainedLevel":iLowest, "iWarningLevel":jsonLevel, "sWarningSeverity":jsonSeverity, "sWarningHint":sHint})
}

/// Refuse level cells that could hide a warning because they cannot be read.
fn fnRequireLevelCells(jsonCells: &Value) -> Result<(), String> {
    let bReadable = ["s1", "s2", "s3"].iter().all(|sKey| jsonCells[*sKey]["sState"].is_string() && jsonCells[*sKey]["bRegression"].is_boolean());
    if bReadable { Ok(()) } else { Err("Expected a state and a regression flag for each level".into()) }
}

/// Read each blocker's step number and reason. A blocker that cannot be read is
/// an error, so it never vanishes from a warning or a count.
pub(crate) fn flistReadBlockers(listBlockers: &[Value]) -> Result<Vec<(i64, &str)>, String> {
    listBlockers.iter().map(|jsonBlocker| {
        jsonBlocker["iStepIndex"].as_i64().zip(jsonBlocker["sCriterion"].as_str()).ok_or_else(|| "Expected a step number and a reason for each blocker".into())
    }).collect()
}

fn flistReadSteps(jsonWorkflow: &Value) -> Result<&[Value], String> {
    if !jsonWorkflow.is_object() { return Err("Expected a workflow".into()); }
    match &jsonWorkflow["listSteps"] {
        Value::Null => Ok(&[]),
        jsonSteps => jsonSteps.as_array().map(Vec::as_slice).ok_or_else(|| "Expected a list of workflow steps".into()),
    }
}

/// Build every step's warning, in step order. Level cells and newer-program
/// flags are given in the same order, one for each step. Blockers are those of
/// Level 1.
pub(crate) fn flistBuildStepWarnings(
    jsonWorkflow: &Value, listStepCells: &[Value], listBlockers: &[Value], listNewerBinary: &[bool],
) -> Result<Vec<Value>, String> {
    let listSteps = flistReadSteps(jsonWorkflow)?;
    if listStepCells.len() != listSteps.len() || listNewerBinary.len() != listSteps.len() { return Err("Expected one result for each step".into()); }
    let listReasons = flistReadBlockers(listBlockers)?;
    listSteps.iter().zip(listStepCells).zip(listNewerBinary).zip(0_i64..).map(|(((jsonStep, jsonCells), &bNewerBinary), iIndex)| {
        if !jsonStep.is_object() { return Err("Expected a workflow step".into()); }
        fnRequireLevelCells(jsonCells)?;
        let setCriteria = listReasons.iter().filter(|(iStep, _)| *iStep == iIndex).map(|(_, sCriterion)| *sCriterion).collect();
        Ok(fjsonBuildStepWarning(jsonStep, jsonCells, &setCriteria, bNewerBinary))
    }).collect()
}

/// Count the steps that block a level. Blockers of the whole workflow share the
/// number -1 and count once.
pub(crate) fn fiCountBlockingSteps(listBlockers: &[Value]) -> Result<usize, String> {
    Ok(flistReadBlockers(listBlockers)?.into_iter().map(|(iStep, _)| iStep).collect::<BTreeSet<i64>>().len())
}

fn fbRecordReachedLevels(jsonHolder: &mut Value, sField: &str, jsonCells: &Value, sNow: &str) -> Result<bool, String> {
    fnRequireLevelCells(jsonCells)?;
    let dictHolder = jsonHolder.as_object_mut().ok_or("Expected a step or workflow")?;
    let mut bChanged = false;
    for iLevel in (1..=3).filter(|&iLevel| fsReadCellState(jsonCells, iLevel) == "attained") {
        let dictTimes = dictHolder.entry(sField).or_insert_with(|| json!({})).as_object_mut().ok_or_else(|| format!("{sField} must be an object"))?;
        let sLevel = iLevel.to_string();
        if dictTimes.contains_key(&sLevel) { continue; }
        let _ = dictTimes.insert(sLevel, json!(sNow));
        bChanged = true;
    }
    Ok(bChanged)
}

/// Record when each step, and the whole workflow, first reached a level, and
/// report whether anything was added. A recorded time is never changed or
/// removed, so a lost level stays visible. After an error the workflow may be
/// partly updated, and the caller must not save it.
pub(crate) fn fbRecordLevelHistory(jsonWorkflow: &mut Value, listStepCells: &[Value], jsonScopeCells: &Value, sNow: &str) -> Result<bool, String> {
    if flistReadSteps(jsonWorkflow)?.len() != listStepCells.len() { return Err("Expected one result for each step".into()); }
    let mut bChanged = false;
    for (iIndex, jsonCells) in listStepCells.iter().enumerate() {
        bChanged |= fbRecordReachedLevels(&mut jsonWorkflow["listSteps"][iIndex], "dictLevelHighWater", jsonCells, sNow)?;
    }
    bChanged |= fbRecordReachedLevels(jsonWorkflow, "dictWorkflowLevelHighWater", jsonScopeCells, sNow)?;
    Ok(bChanged)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fjsonCells(saStates: [&str; 3], iRegressed: usize) -> Value {
        json!({"s1":{"sState":saStates[0], "bRegression":iRegressed == 1}, "s2":{"sState":saStates[1], "bRegression":iRegressed == 2},
            "s3":{"sState":saStates[2], "bRegression":iRegressed == 3}})
    }

    #[test]
    fn fnWarnAtTheLowestUnreachedLevel() {
        let jsonFailed = json!({"dictVerification":{"sQuantitative":"failed"}});
        let jsonPlain = json!({"dictVerification":{"sQuantitative":"passed"}});
        for (jsonStep, saStates, iRegressed, sCriterion, bNewer, iLowest, jsonLevel, jsonSeverity, sStart) in [
            (&jsonFailed, ["partial", "none", "none"], 1, "", true, 1, json!(1), json!("red"), "Tests failed"),
            (&jsonFailed, ["partial", "none", "none"], 0, "", false, 1, json!(null), json!(null), ""),
            (&jsonPlain, ["unknown", "none", "none"], 0, "script-stale", true, 1, json!(1), json!("orange"), "Outputs are out"),
            (&jsonPlain, ["none", "none", "none"], 0, "tests-failing", false, 1, json!(null), json!(null), ""),
            (&jsonFailed, ["attained", "partial", "none"], 2, "script-stale", false, 2, json!(2), json!("orange"), "Level 2 was"),
            (&jsonPlain, ["attained", "partial", "partial"], 3, "", true, 2, json!(1), json!("orange"), "A binary"),
            (&jsonPlain, ["attained", "not-applicable", "partial"], 3, "", false, 3, json!(3), json!("orange"), "Level 3 was"),
            (&jsonPlain, ["attained", "attained", "attained"], 0, "", true, 4, json!(null), json!(null), ""),
        ] {
            let jsonWorkflow = json!({"listSteps":[{}, jsonStep]});
            let listBlockers = [json!({"iStepIndex":0, "sCriterion":"upstream-modified"}), json!({"iStepIndex":1, "sCriterion":sCriterion})];
            let listCells = [fjsonCells(["attained"; 3], 0), fjsonCells(saStates, iRegressed)];
            let jsonWarning = flistBuildStepWarnings(&jsonWorkflow, &listCells, &listBlockers, &[false, bNewer]).unwrap().remove(1);
            assert_eq!([&jsonWarning["iLowestNonAttainedLevel"], &jsonWarning["iWarningLevel"], &jsonWarning["sWarningSeverity"]],
                [&json!(iLowest), &jsonLevel, &jsonSeverity], "{saStates:?} {sCriterion}");
            let sHint = jsonWarning["sWarningHint"].as_str().unwrap();
            assert!(sHint.starts_with(sStart) && sHint.is_empty() == sStart.is_empty(), "{sHint}");
        }
        assert!(flistBuildStepWarnings(&json!({"listSteps":[{}]}), &[], &[], &[false]).is_err());
        assert!(flistBuildStepWarnings(&json!([]), &[], &[], &[]).is_err());
    }

    #[test]
    fn fnKeepTheFirstTimeALevelWasReached() {
        let mut jsonWorkflow = json!({"listSteps":[{"dictLevelHighWater":{"1":"old"}}, {}]});
        let listCells = [fjsonCells(["attained", "attained", "partial"], 0), fjsonCells(["unknown", "not-applicable", "none"], 0)];
        let jsonScope = fjsonCells(["attained", "none", "none"], 0);
        assert!(fbRecordLevelHistory(&mut jsonWorkflow, &listCells, &jsonScope, "new").unwrap());
        let jsonExpected = json!({"listSteps":[{"dictLevelHighWater":{"1":"old", "2":"new"}}, {}], "dictWorkflowLevelHighWater":{"1":"new"}});
        assert_eq!(jsonWorkflow, jsonExpected);
        let listLost = [fjsonCells(["none"; 3], 1), fjsonCells(["none"; 3], 0)];
        assert!(!fbRecordLevelHistory(&mut jsonWorkflow, &listLost, &jsonScope, "later").unwrap());
        assert_eq!(jsonWorkflow, jsonExpected);
        assert!(fbRecordLevelHistory(&mut jsonWorkflow, &listCells[..1], &jsonScope, "later").is_err());
        assert!(fbRecordLevelHistory(&mut json!({"dictWorkflowLevelHighWater":3}), &[], &jsonScope, "later").is_err());
    }

    #[test]
    fn fnCountEachBlockingStepOnce() {
        let listBlockers = [-1, 2, -1, 0, 2].map(|iStep| json!({"iStepIndex":iStep, "sCriterion":"any"}));
        assert_eq!(fiCountBlockingSteps(&listBlockers).unwrap(), 3);
        for jsonWrong in [json!(3), json!({}), json!({"iStepIndex":"0", "sCriterion":"any"}), json!({"iStepIndex":0})] {
            assert!(fiCountBlockingSteps(&[jsonWrong]).is_err());
        }
    }

    #[test]
    fn fnShowEveryReasonAndHintInFull() {
        let fjsonWarn = |jsonStep: &Value, jsonCells: &Value, sCriterion: &str, bNewer: bool| {
            let listBlockers = [json!({"iStepIndex":0, "sCriterion":sCriterion})];
            flistBuildStepWarnings(&json!({"listSteps":[jsonStep]}), &[jsonCells.clone()], &listBlockers, &[bNewer]).unwrap().remove(0)["sWarningHint"].clone()
        };
        let jsonLost = fjsonCells(["none"; 3], 1);
        for sCriterion in ["upstream-modified", "outputs-modified", "script-stale", "attestation-stale"] {
            assert_eq!(fjsonWarn(&json!({}), &jsonLost, sCriterion, true), "Outputs are out of timestamp order — re-run the step to clear it");
        }
        for sTest in ["sUnitTest", "sIntegrity", "sQualitative", "sQuantitative"] {
            assert_eq!(fjsonWarn(&json!({"dictVerification":{sTest:"failed"}}), &jsonLost, "script-stale", true),
                "Tests failed at Level 1 — re-run the failing tests, then verify");
        }
        assert_eq!(fjsonWarn(&json!({}), &jsonLost, "other", true), "Level 1 was previously attained and has regressed");
        assert_eq!(fjsonWarn(&json!({}), &fjsonCells(["none"; 3], 0), "other", true),
            "A binary this step depends on was modified after the step's outputs were produced — re-run the step to confirm the results still hold");
    }

    #[test]
    fn fnRefuseResultsThatCannotBeRead() {
        let jsonGood = fjsonCells(["attained"; 3], 0);
        let mut jsonFlag = jsonGood.clone();
        jsonFlag["s2"]["bRegression"] = json!(1);
        let mut jsonState = jsonGood.clone();
        jsonState["s3"]["sState"] = json!(null);
        for jsonWrong in [json!(null), json!({}), jsonFlag, jsonState] {
            let mut jsonWorkflow = json!({"listSteps":[{}]});
            assert!(flistBuildStepWarnings(&jsonWorkflow, &[jsonWrong.clone()], &[], &[false]).is_err());
            assert!(fbRecordLevelHistory(&mut jsonWorkflow, &[jsonWrong.clone()], &jsonGood, "now").is_err());
            assert!(fbRecordLevelHistory(&mut jsonWorkflow, &[jsonGood.clone()], &jsonWrong, "now").is_err());
        }
        let mut jsonWorkflow = json!({"listSteps":[3]});
        assert!(flistBuildStepWarnings(&jsonWorkflow, &[jsonGood.clone()], &[], &[false]).is_err());
        assert!(fbRecordLevelHistory(&mut jsonWorkflow, &[jsonGood.clone()], &jsonGood, "now").is_err());
        assert!(flistBuildStepWarnings(&json!({"listSteps":[{}]}), &[jsonGood], &[json!({"iStepIndex":0})], &[false]).is_err());
    }
}
