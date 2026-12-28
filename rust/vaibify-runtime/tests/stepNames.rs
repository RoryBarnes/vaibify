//! One shared independent table exercised against the real pure Rust functions.
#![forbid(unsafe_code)]

use serde_json::Value;
use vaibify_domain::operationJournal::PythonString;
use vaibify_domain::stepNames::{fsValidateStepName, ftValidateStepNameAndCreateSlug};

#[test]
fn fnCompareStepNameCasesWithTheIndependentTable() {
    let jsonFixture: Value = serde_json::from_str(include_str!(
        "../../../tests/fixtures/stepNames/independentCases.json",
    )).expect("the independent step-name fixture must be valid JSON");
    assert_eq!(jsonFixture["iSchemaVersion"].as_u64(), Some(1));
    let listCases = jsonFixture["listCases"].as_array().expect("step-name cases must be an array");
    assert_eq!(listCases.len(), 88);
    for jsonCase in listCases {
        let sCase = jsonCase["sCase"].as_str().expect("each case has an identity");
        let listCodepoints: Vec<u32> = jsonCase["listCodepoints"].as_array().expect("codepoint array")
            .iter().map(|jsonCodepoint| u32::try_from(jsonCodepoint.as_u64().expect("unsigned codepoint"))
                .expect("codepoint must fit u32")).collect();
        let sName = PythonString::fsCreateFromCodepoints(listCodepoints).expect("Python codepoint range");
        let resultName = fsValidateStepName(&sName);
        let resultPair = ftValidateStepNameAndCreateSlug(&sName);
        let jsonExpected = &jsonCase["dictExpected"];
        match jsonExpected["sOutcome"].as_str().expect("literal expected outcome") {
            "VALUE" => {
                let sTrimmed = jsonExpected["sTrimmedName"].as_str().expect("literal trimmed name");
                let sSlug = jsonExpected["sSlug"].as_str().expect("literal slug");
                assert_eq!(resultName, Ok(String::from(sTrimmed)), "{sCase}");
                assert_eq!(resultPair, Ok((String::from(sTrimmed), String::from(sSlug))), "{sCase}");
            }
            "REFUSED" => {
                assert_eq!(jsonExpected["sExceptionType"].as_str(), Some("ValueError"));
                let sMessage = jsonExpected["sMessage"].as_str().expect("literal refusal");
                assert_eq!(resultName, Err(String::from(sMessage)), "{sCase}");
                assert_eq!(resultPair, Err(String::from(sMessage)), "{sCase}");
            }
            _ => panic!("unknown expected step-name outcome: {sCase}"),
        }
    }
}
