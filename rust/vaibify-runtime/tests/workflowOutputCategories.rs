use serde_json::{json, Value};
use vaibify_runtime::workflowPlanning;

const S_CASES: &str = include_str!("../../../tests/fixtures/workflowOutputCategories/sharedExpectedOracles.json");

fn fjsonReadCategoryCase(jsonCase: &Value) -> Result<Value, String> {
    let sOperation = jsonCase["sOperation"].as_str().expect("literal operation");
    match sOperation {
        "fileCategory" => workflowPlanning::fjsonReadFileCategory(
            &jsonCase["jsonStep"], jsonCase["sFilePath"].as_str().expect("literal path")),
        "plotCategory" => workflowPlanning::fjsonReadPlotCategory(
            &jsonCase["jsonStep"], jsonCase["sFilePath"].as_str().expect("literal path")),
        "archiveFiles" => workflowPlanning::flistCollectArchiveFiles(
            &jsonCase["jsonWorkflow"], jsonCase["sArrayKey"].as_str().expect("literal array key"))
            .map(|saFiles| json!(saFiles)),
        "supportingFiles" => workflowPlanning::flistCollectSupportingFiles(
            &jsonCase["jsonWorkflow"], jsonCase["sArrayKey"].as_str().expect("literal array key"))
            .map(|saFiles| json!(saFiles)),
        "archivePlots" => workflowPlanning::flistCollectArchivePlots(&jsonCase["jsonWorkflow"])
            .map(|saFiles| json!(saFiles)),
        "archiveData" => workflowPlanning::flistCollectArchiveDataFiles(&jsonCase["jsonWorkflow"])
            .map(|saFiles| json!(saFiles)),
        "supportingPlots" => workflowPlanning::flistCollectSupportingPlots(&jsonCase["jsonWorkflow"])
            .map(|saFiles| json!(saFiles)),
        "supportingData" => workflowPlanning::flistCollectSupportingDataFiles(&jsonCase["jsonWorkflow"])
            .map(|saFiles| json!(saFiles)),
        _ => panic!("unknown literal operation"),
    }
}

#[test]
fn fnCompareOutputCategoriesWithIndependentLiterals() {
    let jsonCorpus: Value = serde_json::from_str(S_CASES).expect("literal corpus JSON");
    assert_eq!(jsonCorpus["iSchemaVersion"], json!(1));
    for jsonCase in jsonCorpus["listCases"].as_array().expect("accepted cases") {
        let jsonActual = fjsonReadCategoryCase(jsonCase)
            .unwrap_or_else(|sError| panic!("{}: {sError}", jsonCase["sCase"]));
        assert_eq!(jsonActual, jsonCase["jsonExpected"], "{}", jsonCase["sCase"]);
    }
}

#[test]
fn fnRefuseMalformedCategoryProjectionShapes() {
    let jsonCorpus: Value = serde_json::from_str(S_CASES).expect("literal corpus JSON");
    for jsonCase in jsonCorpus["listRefusals"].as_array().expect("typed refusals") {
        let sError = fjsonReadCategoryCase(jsonCase).expect_err("malformed shape must refuse");
        assert_eq!(sError, jsonCase["sExpectedError"].as_str().expect("literal error"),
            "{}", jsonCase["sCase"]);
    }
}
