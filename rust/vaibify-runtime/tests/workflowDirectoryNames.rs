//! Shared fixed literals against the real raw-slug and lexical directory primitives.
#![forbid(unsafe_code)]

use serde_json::{json, Value};
use vaibify_domain::operationJournal::PythonString;
use vaibify_domain::stepNames::{
    fsCreateRawStepSlug, T_RAW_SLUG_REFERENCE_PYTHON_VERSION,
    T_RAW_SLUG_REFERENCE_UNICODE_VERSION,
};
use vaibify_runtime::workflowPlanning::{fbStepDirectoryConforms, flistDirectoryContractWarnings};

fn fjsonReadCorpus() -> Value {
    serde_json::from_str(include_str!(
        "../../../tests/fixtures/workflowDirectoryNames/sharedExpectedOracles.json",
    )).expect("independent directory literals must be JSON")
}

fn flistReadCodepoints(jsonValue: &Value) -> Vec<u32> {
    jsonValue.as_array().expect("codepoint array").iter().map(|jsonCodepoint|
        u32::try_from(jsonCodepoint.as_u64().expect("unsigned codepoint"))
            .expect("fixture codepoint fits u32"),
    ).collect()
}

fn fjsonReadDirectoryCase(jsonCase: &Value) -> Result<Value, String> {
    match jsonCase["sOperation"].as_str().expect("closed literal operation") {
        "rawSlug" => {
            let sName = PythonString::fsCreateFromCodepoints(flistReadCodepoints(&jsonCase["iaInput"]))
                .map_err(|_| String::from("input codepoint outside Python string range"))?;
            Ok(json!(fsCreateRawStepSlug(&sName).flistBorrowCodepoints()))
        }
        "conformance" => Ok(json!(fbStepDirectoryConforms(&jsonCase["jsonStep"])?)),
        "warnings" => Ok(json!(flistDirectoryContractWarnings(&jsonCase["jsonWorkflow"])?)),
        _ => Err(String::from("unknown literal directory operation")),
    }
}

#[test]
fn fnCompareCommonDirectoryLiterals() {
    let jsonCorpus = fjsonReadCorpus();
    let listCases = jsonCorpus["listCommonAccepted"].as_array().expect("common literals");
    assert_eq!(listCases.len(), 186);
    for jsonCase in listCases {
        let sName = jsonCase["sName"].as_str().expect("case identity");
        let sExpectedKey = match jsonCase["sOperation"].as_str().expect("operation") {
            "rawSlug" => "iaExpected", "conformance" => "bExpected", "warnings" => "saExpected",
            _ => panic!("unknown operation in {sName}"),
        };
        assert_eq!(fjsonReadDirectoryCase(jsonCase), Ok(jsonCase[sExpectedKey].clone()), "{sName}");
    }
}

#[test]
fn fnCompareFixedUnicode16ReferenceFacts() {
    assert_eq!(T_RAW_SLUG_REFERENCE_PYTHON_VERSION, (3, 14, 10));
    assert_eq!(T_RAW_SLUG_REFERENCE_UNICODE_VERSION, (16, 0, 0));
    let jsonCorpus = fjsonReadCorpus();
    let listCases = jsonCorpus["listUnicode16ReferenceFacts"].as_array().expect("fixed16 facts");
    assert_eq!(listCases.len(), 27);
    for jsonCase in listCases {
        assert_eq!(fjsonReadDirectoryCase(jsonCase), Ok(jsonCase["iaExpected"].clone()),
            "fixed Unicode16 fact {}", jsonCase["sName"]);
    }
}

#[test]
fn fnRefuseDirectoryShapesOutsideTheNormalizedBoundary() {
    let jsonCorpus = fjsonReadCorpus();
    let listCases = jsonCorpus["listTypedRefusals"].as_array().expect("typed boundary cases");
    assert_eq!(listCases.len(), 10);
    for jsonCase in listCases {
        assert_eq!(fjsonReadDirectoryCase(jsonCase),
            Err(jsonCase["sExpectedError"].as_str().expect("typed refusal").to_string()),
            "{}", jsonCase["sName"]);
    }
}

#[test]
fn fnRefuseCodepointsOutsideTheExistingPythonStringRange() {
    let jsonCorpus = fjsonReadCorpus();
    for jsonCase in jsonCorpus["listCodepointRefusals"].as_array().expect("codepoint refusals") {
        let resultName = PythonString::fsCreateFromCodepoints(flistReadCodepoints(&jsonCase["iaInput"]));
        assert_eq!(resultName.as_ref().unwrap_err().iCodepointIndex as u64,
            jsonCase["iExpectedBadIndex"].as_u64().expect("bad index"));
        assert_eq!(u64::from(resultName.unwrap_err().iCodepoint),
            jsonCase["iExpectedBadCodepoint"].as_u64().expect("bad codepoint"));
    }
}
