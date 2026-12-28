//! The test results of a step taken together. Each kind of test has its own result. The one that
//! stands for the step is derived from them and never guessed: one failure fails the step, and one
//! kind without a result leaves it untested.
#![forbid(unsafe_code)]

use serde_json::{json, Value};
use vaibify_runtime::workflowPlanning::fsNormalizePosixPathText;

use crate::reproduceSteps::fsQuoteForShell;
use crate::stepEditing::LIST_TEST_KINDS;

/// List the results of the kinds of test that a step has commands for. A kind that was declared
/// unnecessary demands none. What cannot be understood counts as untested.
fn flistDemandedResults(jsonStep: &Value) -> Vec<&str> {
    LIST_TEST_KINDS.into_iter().filter_map(|(sKind, sAxis)| {
        let (jsonTests, jsonKind) = (&jsonStep["dictTests"], &jsonStep["dictTests"][sKind]);
        let bNoCommands = match &jsonKind["saCommands"] {
            Value::Null => (jsonTests.is_object() || jsonTests.is_null()) && (jsonKind.is_object() || jsonKind.is_null()),
            Value::Array(listCommands) => listCommands.is_empty(),
            Value::String(sCommands) => sCommands.is_empty(),
            _ => false,
        };
        let sResult = jsonStep["dictVerification"][sAxis].as_str().unwrap_or("untested");
        (!bNoCommands && sResult != "unnecessary").then_some(sResult)
    }).collect()
}

/// Derive the result of a step from those of its kinds of test. A result that was restored from a
/// marker is never passed off as one that was obtained here.
fn fsDeriveStepResult(saResults: &[&str]) -> &'static str {
    if saResults.is_empty() { return "unnecessary"; }
    if saResults.contains(&"failed") { return "failed"; }
    if saResults.iter().any(|sResult| !["passed", "passed-from-marker"].contains(sResult)) { return "untested"; }
    if saResults.contains(&"passed-from-marker") { "passed-from-marker" } else { "passed" }
}

/// Derive the result of a step anew.
pub(crate) fn fnDeriveTestResult(jsonStep: &mut Value) -> Result<(), String> {
    let sResult = fsDeriveStepResult(&flistDemandedResults(jsonStep));
    let dictStep = jsonStep.as_object_mut().ok_or("a step is not an object")?;
    let _ = dictStep.entry("dictVerification").or_insert_with(|| json!({})).as_object_mut().ok_or("'dictVerification' is not an object")?.insert("sUnitTest".into(), json!(sResult));
    Ok(())
}

/// Derive the results of all steps anew, and say whether one was wrong. Saved results can be older
/// than this rule. A step that demands no result keeps what it has.
pub(crate) fn fbDeriveAllTestResults(jsonWorkflow: &mut Value) -> bool {
    let mut bChanged = false;
    for jsonStep in jsonWorkflow.get_mut("listSteps").and_then(Value::as_array_mut).into_iter().flatten() {
        if flistDemandedResults(jsonStep).is_empty() { continue; }
        let jsonBefore = jsonStep["dictVerification"]["sUnitTest"].clone();
        bChanged |= fnDeriveTestResult(jsonStep).is_ok() && jsonStep["dictVerification"]["sUnitTest"] != jsonBefore;
    }
    bChanged
}

/// Whether one of the declared kinds of test already runs this file.
fn fbIsFileOfAKind(jsonStep: &Value, sFilePath: &str, sRepository: &str) -> bool {
    let sTarget = fsNormalizePosixPathText(sFilePath);
    jsonStep["dictTests"].as_object().into_iter().flatten().any(|(_, jsonKind)| {
        let sFile = jsonKind["sFilePath"].as_str().unwrap_or_default();
        let sWhole = if sFile.starts_with('/') || sRepository.is_empty() { sFile.to_owned() } else { format!("{sRepository}/{sFile}") };
        !sFile.is_empty() && fsNormalizePosixPathText(&sWhole) == sTarget
    })
}

/// Keep the command that runs a test file which has just passed, so that later test runs repeat it.
/// The path is quoted, because the command is run again and again.
pub(crate) fn fnKeepTestCommand(jsonStep: &mut Value, sFilePath: &str, sRepository: &str) -> Result<(), String> {
    if fbIsFileOfAKind(jsonStep, sFilePath, sRepository) { return Ok(()); }
    let jsonCommand = json!(format!("python -m pytest {} -v", fsQuoteForShell(sFilePath)));
    let dictStep = jsonStep.as_object_mut().ok_or("a step is not an object")?;
    let listCommands = dictStep.entry("saTestCommands").or_insert_with(|| json!([])).as_array_mut().ok_or("'saTestCommands' is not a list")?;
    if !listCommands.contains(&jsonCommand) { listCommands.push(jsonCommand); }
    Ok(())
}

/// Answer who asked for a test run. The highest exit code stands for all, and a missing one for a failure.
pub(crate) fn fjsonDescribeTestRun(bAllPassed: bool, jsonResults: &Value) -> Value {
    let iExitCode = jsonResults.as_object().into_iter().flatten().map(|(_, jsonResult)| jsonResult["iExitCode"].as_i64().unwrap_or(1)).max().unwrap_or(0);
    json!({"bPassed": bAllPassed, "iExitCode": iExitCode, "sOutput": "", "dictCategoryResults": jsonResults})
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fjsonStep(sIntegrity: &str, sQualitative: &str) -> Value {
        json!({"dictTests": {"dictIntegrity": {"saCommands": ["i"], "sFilePath": "a/tests/test_integrity.py"}, "dictQualitative": {"saCommands": ["q"]}, "dictQuantitative": {"saCommands": []}},
            "dictVerification": {"sIntegrity": sIntegrity, "sQualitative": sQualitative, "sQuantitative": "failed"}})
    }

    #[test]
    fn fnPassAStepOnlyWhenEveryDemandedTestPassed() {
        for (sIntegrity, sQualitative, sExpected) in [("passed", "passed", "passed"), ("passed", "failed", "failed"), ("untested", "failed", "failed"), ("passed", "untested", "untested"),
            ("passed", "error", "untested"), ("passed", "outputs-changed", "untested"), ("passed", "passed-from-marker", "passed-from-marker"), ("passed", "unnecessary", "passed"), ("unnecessary", "unnecessary", "unnecessary")] {
            let mut jsonStep = fjsonStep(sIntegrity, sQualitative);
            fnDeriveTestResult(&mut jsonStep).unwrap();
            assert_eq!(jsonStep["dictVerification"]["sUnitTest"], sExpected, "{sIntegrity} {sQualitative}");
        }
        // What is damaged never helps a step to pass.
        for (sKind, sAxis, jsonDamaged) in [("dictQuantitative", "sQuantitative", json!("x")), ("dictQuantitative", "sQuantitative", json!({"saCommands": "run"})),
            ("dictQuantitative", "sQuantitative", json!({"saCommands": 7})), ("dictQualitative", "sQualitative", json!([]))] {
            let mut jsonStep = fjsonStep("passed", "passed");
            jsonStep["dictTests"][sKind] = jsonDamaged;
            jsonStep["dictVerification"][sAxis] = json!(7);
            fnDeriveTestResult(&mut jsonStep).unwrap();
            assert_eq!(jsonStep["dictVerification"]["sUnitTest"], "untested", "{sKind}");
        }
    }

    #[test]
    fn fnKeepAFailureWhenTheListOfTestsIsDamaged() {
        for jsonDamaged in [json!("x"), json!([]), json!(7)] {
            for (sIntegrity, sExpected) in [("failed", "failed"), ("passed", "untested")] {
                let mut jsonStep = json!({"dictTests": jsonDamaged, "dictVerification": {"sIntegrity": sIntegrity}});
                fnDeriveTestResult(&mut jsonStep).unwrap();
                assert_eq!(jsonStep["dictVerification"]["sUnitTest"], sExpected, "{jsonDamaged}");
            }
        }
        let mut jsonStep = json!({});
        fnDeriveTestResult(&mut jsonStep).unwrap();
        assert_eq!(jsonStep["dictVerification"]["sUnitTest"], "unnecessary");
    }

    #[test]
    fn fnCorrectOnlyResultsThatWereWrong() {
        let mut jsonWorkflow = json!({"listSteps": [fjsonStep("passed", "passed"), {"dictVerification": {"sUnitTest": "passed"}}, "damaged", fjsonStep("passed", "passed")]});
        jsonWorkflow["listSteps"][3]["dictVerification"]["sUnitTest"] = json!("passed");
        let jsonOthers = jsonWorkflow["listSteps"].as_array().unwrap()[1..].to_vec();
        assert!(fbDeriveAllTestResults(&mut jsonWorkflow));
        assert_eq!(jsonWorkflow["listSteps"][0]["dictVerification"]["sUnitTest"], "passed");
        assert_eq!(jsonWorkflow["listSteps"].as_array().unwrap()[1..], jsonOthers[..]);
        assert!(!fbDeriveAllTestResults(&mut jsonWorkflow));
        assert!(!fbDeriveAllTestResults(&mut json!({"listSteps": null})));
    }

    #[test]
    fn fnKeepACommandOnceAndQuoted() {
        let mut jsonStep = fjsonStep("passed", "passed");
        for sFile in ["/r/a/tests/test_integrity.py", "/r/a/../a/tests//test_integrity.py"] { fnKeepTestCommand(&mut jsonStep, sFile, "/r").unwrap(); }
        assert!(jsonStep.get("saTestCommands").is_none());
        for _ in 0..2 { fnKeepTestCommand(&mut jsonStep, "/r/it's; rm x.py", "/r").unwrap(); }
        assert_eq!(jsonStep["saTestCommands"], json!([r"python -m pytest '/r/it'\''s; rm x.py' -v"]));
        fnKeepTestCommand(&mut jsonStep, "/other/a/tests/test_integrity.py", "/r").unwrap();
        assert_eq!(jsonStep["saTestCommands"].as_array().unwrap().len(), 2);
        assert!(fnKeepTestCommand(&mut json!({"saTestCommands": "x"}), "/r/t.py", "/r").is_err());
    }

    #[test]
    fn fnAnswerWithTheHighestExitCode() {
        let jsonResults = json!({"dictIntegrity": {"iExitCode": 1}, "dictQualitative": {"iExitCode": 5}, "dictQuantitative": {"iExitCode": 0}});
        assert_eq!(fjsonDescribeTestRun(false, &jsonResults), json!({"bPassed": false, "iExitCode": 5, "sOutput": "", "dictCategoryResults": jsonResults}));
        assert_eq!(fjsonDescribeTestRun(true, &json!({}))["iExitCode"], 0);
        assert_eq!(fjsonDescribeTestRun(false, &json!({"dictIntegrity": {}}))["iExitCode"], 1);
    }
}
