use serde_json::Value;
use vaibify_runtime::workflowFieldTypes;

const S_CASES: &str = include_str!("../../../tests/fixtures/workflowFieldTypes/sharedExpectedOracles.json");

#[test]
fn fnCompareFieldDiagnosticsWithIndependentSourceLiterals() {
    let jsonCorpus: Value = serde_json::from_str(S_CASES).expect("shared literal JSON");
    for jsonCase in jsonCorpus["listAccepted"].as_array().expect("accepted domain cases") {
        let sActual = workflowFieldTypes::fsDescribeUntypedField(&jsonCase["dictWorkflow"])
            .unwrap_or_else(|sError| panic!("{}: {sError}", jsonCase["sName"]));
        assert_eq!(sActual, jsonCase["sExpected"].as_str().expect("literal diagnostic"),
            "{}", jsonCase["sName"]);
    }
}

#[test]
fn fnRefuseWorkflowShapesOutsideTheNormalizedDomain() {
    let jsonCorpus: Value = serde_json::from_str(S_CASES).expect("shared literal JSON");
    for jsonCase in jsonCorpus["listShapeRefusals"].as_array().expect("shape exclusions") {
        assert!(workflowFieldTypes::fsDescribeUntypedField(&jsonCase["jsonWorkflow"]).is_err(),
            "{}", jsonCase["sName"]);
    }
}
