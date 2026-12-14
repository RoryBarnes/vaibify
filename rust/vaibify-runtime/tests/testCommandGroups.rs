//! Shared independent ordinary-string test-command groups and flat ordering.
#![forbid(unsafe_code)]
#![deny(unused_must_use)]

use serde_json::{json, Value};
use vaibify_runtime::workflowPlanning::{flistCreateTestCommandGroups, flistResolveTestCommands};

#[test]
fn fnMatchIndependentOrderedGroupsAndTheirFlatCommands() -> Result<(), String> {
    let jsonFixture: Value = serde_json::from_str(include_str!(
        "../../../tests/fixtures/testCommandGroups/sharedExpectedOracles.json",
    )).map_err(|errorValue| errorValue.to_string())?;
    assert_eq!(jsonFixture["iSchemaVersion"].as_u64(), Some(1));
    let listCases = jsonFixture["listCases"].as_array().ok_or("MissingLiteralCases")?;
    assert!(!listCases.is_empty());
    for jsonCase in listCases {
        let sCase = jsonCase["sCase"].as_str().ok_or("MissingCaseName")?;
        assert_eq!(json!(flistCreateTestCommandGroups(&jsonCase["dictStep"])?),
            jsonCase["listExpectedGroups"], "{}", sCase);
        assert_eq!(json!(flistResolveTestCommands(&jsonCase["dictStep"])?),
            jsonCase["saExpectedFlat"], "{}", sCase);
    }
    Ok(())
}

#[test]
fn fnRefuseMalformedSelectedFieldsWithoutReturningPartialCommands() -> Result<(), String> {
    let jsonFixture: Value = serde_json::from_str(include_str!(
        "../../../tests/fixtures/testCommandGroups/sharedExpectedOracles.json",
    )).map_err(|errorValue| errorValue.to_string())?;
    let listCases = jsonFixture["listRefusals"].as_array().ok_or("MissingRefusalCases")?;
    assert!(!listCases.is_empty());
    for jsonCase in listCases {
        let sCase = jsonCase["sCase"].as_str().ok_or("MissingCaseName")?;
        let sExpected = jsonCase["sExpectedError"].as_str().ok_or("MissingRefusalText")?;
        assert_eq!(flistCreateTestCommandGroups(&jsonCase["jsonStep"]).unwrap_err(),
            sExpected, "{}", sCase);
        assert_eq!(flistResolveTestCommands(&jsonCase["jsonStep"]).unwrap_err(),
            sExpected, "{}", sCase);
    }
    Ok(())
}
