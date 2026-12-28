//! Private normalized-JSON comparisons to the existing pure truth kernel.
#![forbid(unsafe_code)]
#![deny(unused_must_use)]

use serde_json::{Map, Number, Value};
use std::collections::BTreeSet;
use vaibify_domain::truthDerivation::{
    frecordComputeTestAxes, fsAggregateUnitTestFromAxes, fsResolveCategoryAxisFromState,
    fsResolveUnitTestFromExitCode, fsRunVerdictFromHashes, TruthInteger, TruthObject,
    TruthString, TruthValue,
};

fn fjsonBuildTruthInput(jsonValue: &Value, iDepth: usize) -> Result<TruthValue, String> {
    if iDepth > 32 { return Err("UnsupportedInputDepth".into()); }
    match jsonValue {
        Value::Null => Ok(TruthValue::Null),
        Value::Bool(bValue) => Ok(TruthValue::Boolean(*bValue)),
        Value::Number(_) if jsonValue.is_i64() || jsonValue.is_u64() => {
            TruthInteger::fiCreateFromDecimal(&jsonValue.to_string())
                .map(TruthValue::Integer).map_err(|_| "UnsupportedInteger".into())
        }
        Value::Number(_) => jsonValue.as_f64().filter(|dValue| dValue.is_finite())
            .map(TruthValue::Float).ok_or_else(|| "UnsupportedNumber".into()),
        Value::String(sValue) => Ok(TruthValue::String(TruthString::fsCreateFromUnicode(sValue))),
        Value::Array(listValues) => listValues.iter()
            .map(|jsonChild| fjsonBuildTruthInput(jsonChild, iDepth + 1))
            .collect::<Result<Vec<_>, _>>().map(TruthValue::List),
        Value::Object(dictValues) => {
            let mut dictResult = TruthObject::fdictCreateEmpty();
            for (sKey, jsonChild) in dictValues {
                dictResult.fnInsert(TruthString::fsCreateFromUnicode(sKey),
                    fjsonBuildTruthInput(jsonChild, iDepth + 1)?);
            }
            Ok(TruthValue::Object(dictResult))
        }
    }
}

fn fsReadTruthString(sValue: &TruthString) -> Result<String, String> {
    sValue.flistBorrowCodepoints().iter().map(|iCodepoint| {
        char::from_u32(*iCodepoint).ok_or_else(|| "UnsupportedNonScalarOutput".to_string())
    }).collect()
}

fn fjsonReadTruthOutput(jsonValue: &TruthValue) -> Result<Value, String> {
    match jsonValue {
        TruthValue::Null => Ok(Value::Null),
        TruthValue::Boolean(bValue) => Ok(Value::Bool(*bValue)),
        TruthValue::Integer(iValue) => iValue.fsBorrowCanonicalDecimal().parse::<i64>()
            .map(Value::from).or_else(|_| iValue.fsBorrowCanonicalDecimal().parse::<u64>().map(Value::from))
            .map_err(|_| "UnsupportedOutputInteger".into()),
        TruthValue::Float(dValue) => Number::from_f64(*dValue).map(Value::Number)
            .ok_or_else(|| "UnsupportedOutputNumber".into()),
        TruthValue::String(sValue) => fsReadTruthString(sValue).map(Value::String),
        TruthValue::List(listValues) => listValues.iter().map(fjsonReadTruthOutput)
            .collect::<Result<Vec<_>, _>>().map(Value::Array),
        TruthValue::Object(dictValues) => {
            let mut dictResult = Map::new();
            for (sKey, jsonChild) in dictValues.flistBorrowEntries() {
                let _ = dictResult.insert(fsReadTruthString(sKey)?, fjsonReadTruthOutput(jsonChild)?);
            }
            Ok(Value::Object(dictResult))
        }
    }
}

fn fnRequireCanonicalCategoryScope(jsonAvailable: &Value, jsonStates: &Value) -> Result<(), String> {
    let listCategories = ["integrity", "qualitative", "quantitative"];
    if let Some(dictStates) = jsonStates.as_object() {
        if dictStates.keys().any(|sKey| !listCategories.contains(&sKey.as_str())) {
            return Err("UnsupportedDynamicCategoryKey".into());
        }
    }
    if let Some(listAvailable) = jsonAvailable.as_array() {
        for jsonCategory in listAvailable {
            if !jsonCategory.as_str().is_some_and(|sCategory| listCategories.contains(&sCategory)) {
                return Err("UnsupportedCategoryName".into());
            }
        }
    } else if !jsonAvailable.is_null() {
        return Err("UnsupportedCategoryCollection".into());
    }
    Ok(())
}

fn fjsonReadKnownTruthCase(sFunction: &str, listArguments: &[Value]) -> Result<Value, String> {
    if sFunction == "fdictComputeTestAxes" && listArguments.len() == 4 {
        fnRequireCanonicalCategoryScope(&listArguments[2], &listArguments[3])?;
    }
    let listInputs = listArguments.iter().map(|jsonValue| fjsonBuildTruthInput(jsonValue, 0))
        .collect::<Result<Vec<_>, _>>()?;
    match (sFunction, listInputs.as_slice()) {
        ("fsRunVerdictFromHashes", [jsonExpected, jsonOnDisk]) => {
            fsRunVerdictFromHashes(jsonExpected, jsonOnDisk)
                .map_err(|errorValue| format!("{:?}", errorValue))
                .and_then(|sValue| fsReadTruthString(&sValue).map(Value::String))
        }
        ("fdictComputeTestAxes", [jsonLatest, jsonOnDisk, jsonCategories, jsonStates]) => {
            frecordComputeTestAxes(jsonLatest, jsonOnDisk, jsonCategories, jsonStates)
                .map_err(|errorValue| format!("{:?}", errorValue))
                .and_then(|recordAxes| fjsonReadTruthOutput(&TruthValue::Object(recordAxes.fdictBorrowFields().clone())))
        }
        ("fsAggregateUnitTestFromAxes", [jsonAxes]) => fsAggregateUnitTestFromAxes(jsonAxes)
            .map_err(|errorValue| format!("{:?}", errorValue))
            .and_then(|sValue| fsReadTruthString(&sValue).map(Value::String)),
        ("fsResolveCategoryAxisFromState", [jsonState]) => fsResolveCategoryAxisFromState(jsonState)
            .map_err(|errorValue| format!("{:?}", errorValue))
            .and_then(|sValue| fsReadTruthString(&sValue).map(Value::String)),
        ("fsResolveUnitTestFromExitCode", [jsonExitCode]) => fsResolveUnitTestFromExitCode(jsonExitCode)
            .map_err(|errorValue| format!("{:?}", errorValue))
            .and_then(|sValue| fsReadTruthString(&sValue).map(Value::String)),
        _ => Err("UnsupportedFunctionOrArity".into()),
    }
}

#[test]
fn fnCompareTheFiveFunctionsToIndependentSharedTruthOracles() -> Result<(), String> {
    let jsonFixture: Value = serde_json::from_str(include_str!(
        "../../../tests/fixtures/truthDerivation/sharedExpectedOracles.json",
    )).map_err(|errorValue| errorValue.to_string())?;
    assert_eq!(jsonFixture["iSchemaVersion"].as_u64(), Some(1));
    let listCases = jsonFixture["listCases"].as_array().ok_or("MissingLiteralCases")?;
    assert!(!listCases.is_empty());
    let mut setFunctions = BTreeSet::new();
    for jsonCase in listCases {
        let sId = jsonCase["sId"].as_str().ok_or("MissingCaseId")?;
        let sFunction = jsonCase["sFunction"].as_str().ok_or("MissingFunction")?;
        let _ = setFunctions.insert(sFunction);
        let listArguments = jsonCase["listArguments"].as_array().ok_or("MissingArguments")?;
        let resultActual = fjsonReadKnownTruthCase(sFunction, listArguments);
        if jsonCase["dictExpected"]["sOutcome"] == "error" {
            assert_eq!(resultActual.as_ref().err().map(String::as_str),
                jsonCase["dictExpected"]["sErrorType"].as_str(), "{}", sId);
        } else {
            assert_eq!(resultActual.as_ref(), Ok(&jsonCase["dictExpected"]["jsonValue"]), "{}", sId);
        }
    }
    assert_eq!(setFunctions, BTreeSet::from(["fsRunVerdictFromHashes", "fdictComputeTestAxes",
        "fsAggregateUnitTestFromAxes", "fsResolveCategoryAxisFromState", "fsResolveUnitTestFromExitCode"]));
    Ok(())
}

#[test]
fn fnRefuseDynamicCategoryNormalizationOutsideTheSharedScope() -> Result<(), String> {
    let jsonFixture: Value = serde_json::from_str(include_str!(
        "../../../tests/fixtures/truthDerivation/sharedExpectedOracles.json",
    )).map_err(|errorValue| errorValue.to_string())?;
    let listRefusals = jsonFixture["listNormalizedRefusals"].as_array().ok_or("MissingLiteralRefusals")?;
    assert!(!listRefusals.is_empty());
    for jsonCase in listRefusals {
        assert!(fnRequireCanonicalCategoryScope(&jsonCase["listAvailable"], &jsonCase["dictStates"]).is_err(),
            "{}", jsonCase["sId"]);
    }
    Ok(())
}
