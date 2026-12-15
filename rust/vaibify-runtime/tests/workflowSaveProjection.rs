use serde_json::Value;
use vaibify_runtime::workflowSaveProjection;

const S_CASES: &str = include_str!("../../../tests/fixtures/workflowSaveProjection/sharedExpectedOracles.json");

#[test]
fn fnCompareThreeSaveValuesWithPresealedSourceLiterals() {
    let jsonCorpus: Value = serde_json::from_str(S_CASES).expect("shared literal JSON");
    for jsonCase in jsonCorpus["listAccepted"].as_array().expect("accepted value cases") {
        let jsonWorkflow = &jsonCase["jsonWorkflow"];
        let sTimestamp = jsonCase["sTimestamp"].as_str().expect("caller supplied string");
        let (jsonDefinition, jsonState, jsonBookkeeping) =
            workflowSaveProjection::ftProjectWorkflowSaveValues(jsonWorkflow, sTimestamp)
                .unwrap_or_else(|sError| panic!("{}: {sError}", jsonCase["sName"]));
        assert_eq!(jsonDefinition, jsonCase["dictExpected"]["dictDeclarative"], "{}", jsonCase["sName"]);
        assert_eq!(jsonState, jsonCase["dictExpected"]["dictState"], "{}", jsonCase["sName"]);
        assert_eq!(jsonBookkeeping, jsonCase["dictExpected"]["dictBookkeeping"], "{}", jsonCase["sName"]);
    }
}

#[test]
fn fnRefuseOnlyTheDeclaredConsumedShapeBoundary() {
    let jsonCorpus: Value = serde_json::from_str(S_CASES).expect("shared literal JSON");
    for jsonCase in jsonCorpus["listShapeRefusals"].as_array().expect("shape exclusions") {
        let resultProjection = workflowSaveProjection::ftProjectWorkflowSaveValues(&jsonCase["jsonWorkflow"], "");
        assert_eq!(resultProjection.unwrap_err(), jsonCase["sExpectedError"].as_str()
            .expect("literal normalized refusal"), "{}", jsonCase["sName"]);
    }
}
