//! Independent literals for pure output-token mapping and producer entries.
#![forbid(unsafe_code)]
#![deny(unused_must_use)]

use serde_json::{json, Value};
use vaibify_runtime::workflowPlanning::{flistCreateOutputProducerEntries, flistCreateOutputStemEntries};

#[test]
fn fnMatchIndependentOutputTokenEntriesIncludingTheirOrder() -> Result<(), String> {
    let jsonFixture: Value = serde_json::from_str(include_str!(
        "../../../tests/fixtures/workflowOutputTokens/sharedExpectedOracles.json",
    )).map_err(|errorValue| errorValue.to_string())?;
    assert_eq!(jsonFixture["iSchemaVersion"].as_u64(), Some(1));
    let listCases = jsonFixture["listCases"].as_array().ok_or("MissingCases")?;
    assert!(!listCases.is_empty());
    for jsonCase in listCases {
        let sCase = jsonCase["sCase"].as_str().ok_or("MissingCaseName")?;
        let jsonActual = match jsonCase["sOperation"].as_str() {
            Some("stems") => {
                let saOutputs = jsonCase["saOutputFiles"].as_array().ok_or("MissingOutputFiles")?
                    .iter().map(|jsonOutput| jsonOutput.as_str().map(String::from)
                        .ok_or("NonStringFixturePath")).collect::<Result<Vec<_>, _>>()?;
                json!(flistCreateOutputStemEntries(&saOutputs))
            }
            Some("registry") => json!(flistCreateOutputProducerEntries(&jsonCase["dictWorkflow"])?),
            _ => return Err("UnknownLiteralOperation".into()),
        };
        assert_eq!(jsonActual, jsonCase["listExpectedEntries"], "{}", sCase);
    }
    Ok(())
}

#[test]
fn fnRefuseUnsupportedDecodedWorkflowShapesWithoutReturningPartialEntries() -> Result<(), String> {
    let jsonFixture: Value = serde_json::from_str(include_str!(
        "../../../tests/fixtures/workflowOutputTokens/sharedExpectedOracles.json",
    )).map_err(|errorValue| errorValue.to_string())?;
    let listCases = jsonFixture["listCandidateRefusals"].as_array().ok_or("MissingRefusals")?;
    assert!(!listCases.is_empty());
    for jsonCase in listCases {
        assert_eq!(flistCreateOutputProducerEntries(&jsonCase["jsonWorkflow"]).as_ref().err()
            .map(String::as_str), jsonCase["sExpectedError"].as_str(), "{}", jsonCase["sCase"]);
    }
    Ok(())
}
