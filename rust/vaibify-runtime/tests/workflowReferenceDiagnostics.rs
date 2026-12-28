use serde_json::Value;
use vaibify_runtime::workflowPlanning::fjsonPlanReferenceDiagnostics;

const S_CASES: &str = include_str!("../../../tests/fixtures/workflowReferenceDiagnostics/sharedExpectedOracles.json");

#[test]
fn fnCompareCapturedReferenceDiagnosticsWithIndependentLiterals() {
    let jsonCorpus: Value = serde_json::from_str(S_CASES).expect("literal corpus JSON");
    for jsonCase in jsonCorpus["listAccepted"].as_array().expect("accepted cases") {
        let jsonActual = fjsonPlanReferenceDiagnostics(&jsonCase["dictRequest"])
            .unwrap_or_else(|sError| panic!("{}: {sError}", jsonCase["sName"]));
        assert_eq!(jsonActual, jsonCase["dictExpected"], "{}", jsonCase["sName"]);
    }
}

#[test]
fn fnRefuseMalformedCapturedReferenceShapes() {
    let jsonCorpus: Value = serde_json::from_str(S_CASES).expect("literal corpus JSON");
    for jsonCase in jsonCorpus["listTypedRefusals"].as_array().expect("typed refusal cases") {
        assert!(fjsonPlanReferenceDiagnostics(&jsonCase["dictRequest"]).is_err(),
            "{}", jsonCase["sName"]);
    }
}
