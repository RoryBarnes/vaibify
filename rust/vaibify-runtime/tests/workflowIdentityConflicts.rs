use serde_json::Value;
use vaibify_runtime::workflowPlanning;

const S_CASES: &str = include_str!("../../../tests/fixtures/workflowIdentityConflicts/sharedExpectedOracles.json");

fn fjsonReadIdentityCase(jsonCase: &Value) -> Result<Value, String> {
    let jsonWorkflow = jsonCase.get("dictWorkflow").unwrap_or(&jsonCase["jsonWorkflow"]);
    match jsonCase["sOperation"].as_str() {
        Some("stepId") => workflowPlanning::fjsonFindStepIdentityConflict(jsonWorkflow,
            jsonCase["bRequirePresent"].as_bool().ok_or("literal require-present must be boolean")?),
        Some("remotePath") => workflowPlanning::fjsonFindRemoteDataIdentityConflict(jsonWorkflow),
        _ => Err("unsupported literal operation".into()),
    }
}

#[test]
fn fnCompareIdentityConflictWitnessesWithIndependentLiterals() {
    let jsonCorpus: Value = serde_json::from_str(S_CASES).expect("literal corpus JSON");
    for jsonCase in jsonCorpus["listAccepted"].as_array().expect("accepted cases") {
        let jsonActual = fjsonReadIdentityCase(jsonCase)
            .unwrap_or_else(|sError| panic!("{}: {sError}", jsonCase["sName"]));
        assert_eq!(jsonActual, jsonCase["jsonExpectedWitness"], "{}", jsonCase["sName"]);
    }
}

#[test]
fn fnRefuseUnsupportedIdentityCollectionShapes() {
    let jsonCorpus: Value = serde_json::from_str(S_CASES).expect("literal corpus JSON");
    for jsonCase in jsonCorpus["listTypedRefusals"].as_array().expect("typed refusals") {
        assert!(fjsonReadIdentityCase(jsonCase).is_err(), "{}", jsonCase["sName"]);
    }
}
