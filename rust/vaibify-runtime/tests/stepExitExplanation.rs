use serde_json::Value;
use vaibify_domain::stepExitExplanation;

const S_CASES: &str = include_str!("../../../tests/fixtures/stepExitExplanation/sharedExpectedOracles.json");

// A private comparison carrier, not an installed protocol or production DTO.
fn ftReadTypedExitInput(jsonInput: &Value) -> Result<(i64, &str, bool), &'static str> {
    let dictInput = jsonInput.as_object().ok_or("input must be an object")?;
    if dictInput.len() != 3 || !["iExitCode", "sCommand", "bHostProject"].iter()
        .all(|sField| dictInput.contains_key(*sField)) {
        return Err("input must contain exactly the three typed fields");
    }
    Ok((dictInput["iExitCode"].as_i64().ok_or("integer must fit i64")?,
        dictInput["sCommand"].as_str().ok_or("command must be scalar Unicode")?,
        dictInput["bHostProject"].as_bool().ok_or("host mode must be boolean")?))
}

#[test]
fn fnCompareExactExitExplanationTextWithIndependentLiterals() {
    let jsonCorpus: Value = serde_json::from_str(S_CASES).expect("shared literal JSON");
    for jsonCase in jsonCorpus["listAccepted"].as_array().expect("accepted literal cases") {
        let (iExitCode, sCommand, bHostProject) = ftReadTypedExitInput(&jsonCase["dictInput"])
            .unwrap_or_else(|sError| panic!("{}: {sError}", jsonCase["sName"]));
        let sActual = stepExitExplanation::fsExplainExitCode(iExitCode, sCommand, bHostProject);
        assert_eq!(sActual, jsonCase["sExpected"].as_str().expect("literal text"),
            "{}", jsonCase["sName"]);
    }
}

#[test]
fn fnRefuseValuesOutsideThePrivateTypedComparisonDomain() {
    let jsonCorpus: Value = serde_json::from_str(S_CASES).expect("shared literal JSON");
    for jsonCase in jsonCorpus["listTypedRefusals"].as_array().expect("typed exclusions") {
        let sInput = jsonCase["sInputJson"].as_str().expect("encoded exclusion input");
        let bRefused = match serde_json::from_str::<Value>(sInput) {
            Ok(jsonInput) => ftReadTypedExitInput(&jsonInput).is_err(),
            Err(_) => true,
        };
        assert!(bRefused, "{}", jsonCase["sName"]);
    }
}
