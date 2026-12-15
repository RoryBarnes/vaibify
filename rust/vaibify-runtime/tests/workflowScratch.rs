//! Ordinary literal comparisons of lexical string results, never path admission.
use serde_json::Value;
use vaibify_runtime::workflowPlanning::{
    flistResolveStepScratchDirs, fsResolveOneScratchDir, fsResolveStepWorkdir,
};

#[test]
fn fnCompareScratchTextToIndependentPythonContractLiterals() {
    let jsonCorpus: Value = serde_json::from_str(include_str!(
        "../../../tests/fixtures/workflowScratch/sharedExpectedOracles.json"))
        .expect("fixed literal corpus must parse");
    assert_eq!(jsonCorpus["iSchemaVersion"], 1);
    for jsonCase in jsonCorpus["listCases"].as_array().expect("accepted case array") {
        let sCase = jsonCase["sCase"].as_str().expect("case name");
        let jsonVariables = &jsonCase["dictVariables"];
        match jsonCase["sOperation"].as_str().expect("fixed operation") {
            "workdir" => assert_eq!(fsResolveStepWorkdir(
                jsonCase["sStepDirectory"].as_str().expect("directory string"), jsonVariables)
                .expect(sCase), jsonCase["sExpected"].as_str().expect("expected string"), "{sCase}"),
            "scratchOne" => assert_eq!(fsResolveOneScratchDir(
                jsonCase["sPath"].as_str().expect("path text"),
                jsonCase["sStepWorkdir"].as_str().expect("workdir text"), jsonVariables)
                .expect(sCase), jsonCase["sExpected"].as_str().expect("expected string"), "{sCase}"),
            "scratchDirs" => assert_eq!(serde_json::to_value(flistResolveStepScratchDirs(
                &jsonCase["dictStep"], jsonVariables).expect(sCase)).expect("string array"),
                jsonCase["saExpected"], "{sCase}"),
            _ => panic!("unknown corpus operation: {sCase}"),
        }
    }
}

#[test]
fn fnRefuseMalformedSelectedScratchShapesWithoutClaimingPythonRawShapeParity() {
    let jsonCorpus: Value = serde_json::from_str(include_str!(
        "../../../tests/fixtures/workflowScratch/sharedExpectedOracles.json"))
        .expect("fixed literal corpus must parse");
    for jsonCase in jsonCorpus["listRefusals"].as_array().expect("refusal case array") {
        let sCase = jsonCase["sCase"].as_str().expect("case name");
        assert_eq!(flistResolveStepScratchDirs(&jsonCase["dictStep"], &jsonCase["dictVariables"])
            .expect_err(sCase), jsonCase["sExpectedError"].as_str().expect("error string"), "{sCase}");
    }
}
