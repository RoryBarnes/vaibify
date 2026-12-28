//! First numeric/state field diagnostic for a normalized decoded workflow.
#![forbid(unsafe_code)]

use serde_json::Value;

fn fbIsWholeNumberOrAbsent(jsonValue: &Value) -> bool {
    jsonValue.is_null() || jsonValue.is_i64() || jsonValue.is_u64()
}

fn fbIsNumberAboveZeroOrAbsent(jsonValue: &Value, bInclusive: bool) -> bool {
    jsonValue.is_null() || jsonValue.as_f64().is_some_and(|dValue|
        dValue.is_finite() && (dValue > 0.0 || (bInclusive && dValue == 0.0)))
}

fn fbIsEmptyVerificationValue(jsonValue: &Value) -> bool {
    match jsonValue {
        Value::Null => true,
        Value::Bool(bValue) => !*bValue,
        Value::Number(_) => jsonValue.as_f64() == Some(0.0),
        Value::String(sValue) => sValue.is_empty(),
        Value::Array(listValues) => listValues.is_empty(),
        Value::Object(dictValues) => dictValues.is_empty(),
    }
}

fn fbIsVerificationStateWord(sState: &str) -> bool {
    let sWord = sState.strip_suffix('\n').unwrap_or(sState);
    let baWord = sWord.as_bytes();
    (1..=32).contains(&baWord.len()) && baWord[0].is_ascii_lowercase()
        && baWord[1..].iter().all(|iByte| iByte.is_ascii_lowercase() || *iByte == b'-')
}

fn fsDescribeUntypedStepField(iIndex: usize, jsonStep: &Value) -> String {
    let sLabel = format!("Step{:02}", iIndex + 1);
    if !fbIsNumberAboveZeroOrAbsent(&jsonStep["fWallClockBudgetSeconds"], true) {
        return format!("{sLabel} 'fWallClockBudgetSeconds' must be a number, zero or more");
    }
    let jsonVerification = &jsonStep["dictVerification"];
    if fbIsEmptyVerificationValue(jsonVerification) { return String::new(); }
    let Some(dictVerification) = jsonVerification.as_object() else {
        return format!("{sLabel} 'dictVerification' must be an object");
    };
    for sField in ["sUser", "sUnitTest", "sIntegrity", "sQualitative", "sQuantitative"] {
        if let Some(jsonState) = dictVerification.get(sField) {
            if !jsonState.is_null()
                && !jsonState.as_str().is_some_and(fbIsVerificationStateWord) {
                return format!("{sLabel} 'dictVerification.{sField}' must be a lowercase state word such as 'passed'");
            }
        }
    }
    String::new()
}

/// An empty diagnostic means only these fields are well formed, not admission.
pub fn fsDescribeUntypedField(jsonWorkflow: &Value) -> Result<String, String> {
    let dictWorkflow = jsonWorkflow.as_object().ok_or("workflow must be a normalized object")?;
    let listSteps = match dictWorkflow.get("listSteps") {
        Some(jsonSteps) => jsonSteps.as_array().ok_or("listSteps must be an array")?.as_slice(),
        None => &[],
    };
    if listSteps.iter().any(|jsonStep| !jsonStep.is_object()) {
        return Err("each step must be a normalized object".into());
    }
    if !fbIsWholeNumberOrAbsent(&jsonWorkflow["iNumberOfCores"]) {
        return Ok("'iNumberOfCores' must be a whole number".into());
    }
    for (sField, bInclusive, sRequirement) in [
        ("fTolerance", false, "a number greater than zero"),
        ("fDefaultWallClockBudgetSeconds", true, "a number, zero or more"),
    ] {
        if !fbIsNumberAboveZeroOrAbsent(&jsonWorkflow[sField], bInclusive) {
            return Ok(format!("'{sField}' must be {sRequirement}"));
        }
    }
    for (iIndex, jsonStep) in listSteps.iter().enumerate() {
        let sProblem = fsDescribeUntypedStepField(iIndex, jsonStep);
        if !sProblem.is_empty() { return Ok(sProblem); }
    }
    Ok(String::new())
}
