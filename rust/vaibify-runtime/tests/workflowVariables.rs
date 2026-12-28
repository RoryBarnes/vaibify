//! Independent normalized text-only workflow-variable expectations.
#![forbid(unsafe_code)]
#![deny(unused_must_use)]

use serde_json::{json, Value};
use vaibify_runtime::workflowPlanning::{fjsonCreateStepOutputVariables, fsResolveWorkflowVariables};

#[test]
fn fnMatchIndependentOnePassAndOutputVariableLiterals() -> Result<(), String> {
    let jsonFixture: Value = serde_json::from_str(include_str!(
        "../../../tests/fixtures/workflowVariables/sharedExpectedOracles.json",
    )).map_err(|errorValue| errorValue.to_string())?;
    assert_eq!(jsonFixture["iSchemaVersion"].as_u64(), Some(1));
    let listCases = jsonFixture["listCases"].as_array().ok_or("MissingCases")?;
    assert!(!listCases.is_empty());
    for jsonCase in listCases {
        let sCase = jsonCase["sCase"].as_str().ok_or("MissingCaseName")?;
        let jsonActual = match jsonCase["sOperation"].as_str() {
            Some("resolve") => json!(fsResolveWorkflowVariables(
                jsonCase["sTemplate"].as_str().ok_or("MissingTemplate")?,
                &jsonCase["dictVariables"],
            )?),
            Some("stepVariables") => fjsonCreateStepOutputVariables(
                &jsonCase["dictWorkflow"], &jsonCase["dictVariables"],
            )?,
            _ => return Err("UnknownLiteralOperation".into()),
        };
        assert_eq!(jsonActual, jsonCase["jsonExpected"], "{}", sCase);
    }
    Ok(())
}

#[test]
fn fnRefuseUnsupportedShapesWithoutReturningAPartialVariableMap() -> Result<(), String> {
    let jsonFixture: Value = serde_json::from_str(include_str!(
        "../../../tests/fixtures/workflowVariables/sharedExpectedOracles.json",
    )).map_err(|errorValue| errorValue.to_string())?;
    let listCases = jsonFixture["listRefusals"].as_array().ok_or("MissingRefusals")?;
    assert!(!listCases.is_empty());
    for jsonCase in listCases {
        let sCase = jsonCase["sCase"].as_str().ok_or("MissingCaseName")?;
        let sExpected = jsonCase["sExpectedError"].as_str().ok_or("MissingError")?;
        let sActual = match jsonCase["sOperation"].as_str() {
            Some("resolve") => fsResolveWorkflowVariables(
                jsonCase["sTemplate"].as_str().ok_or("MissingTemplate")?,
                &jsonCase["jsonVariables"],
            ).unwrap_err(),
            Some("stepVariables") => fjsonCreateStepOutputVariables(
                &jsonCase["jsonWorkflow"], &jsonCase["jsonVariables"],
            ).unwrap_err(),
            _ => return Err("UnknownRefusalOperation".into()),
        };
        assert_eq!(sActual, sExpected, "{}", sCase);
    }
    Ok(())
}
