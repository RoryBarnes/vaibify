//! Python's sorted indent-two journal value bytes; no IO or runtime admission.
#![forbid(unsafe_code)]

use std::error::Error;
use std::fmt;
use crate::journalJsonNumber::JournalIntegerDigitPolicy;
use crate::journalJsonString::fbaEncodeJournalJsonString;
use vaibify_domain::operationJournal::{DecodedJournalValue, PythonString};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum JournalJsonEncodeError {
    IntegerDigitLimitExceeded { iDigits: usize, iMaximumDigits: usize },
    FloatFormatterRejected,
}

impl fmt::Display for JournalJsonEncodeError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::IntegerDigitLimitExceeded { iDigits, iMaximumDigits } => write!(
                formatter, "journal integer has {iDigits} digits; explicit limit is {iMaximumDigits}",
            ),
            Self::FloatFormatterRejected => formatter.write_str("journal float formatter returned unsupported numeric text"),
        }
    }
}

impl Error for JournalJsonEncodeError {}

pub(crate) fn fsFormatJournalPythonFloat(dValue: f64) -> Result<String, JournalJsonEncodeError> {
    if dValue.is_nan() { return Ok("NaN".into()); }
    if dValue.is_infinite() {
        return Ok(if dValue.is_sign_negative() { "-Infinity" } else { "Infinity" }.into());
    }
    if dValue == 0.0 {
        return Ok(if dValue.is_sign_negative() { "-0.0" } else { "0.0" }.into());
    }
    let sFormatted = serde_json::to_string(&dValue)
        .map_err(|_| JournalJsonEncodeError::FloatFormatterRejected)?;
    let sUnsigned = sFormatted.strip_prefix('-').unwrap_or(&sFormatted);
    let listParts: Vec<_> = sUnsigned.split(['e', 'E']).collect();
    if listParts.is_empty() || listParts.len() > 2 {
        return Err(JournalJsonEncodeError::FloatFormatterRejected);
    }
    let iExponent = if listParts.len() == 2 {
        listParts[1].parse::<i32>().map_err(|_| JournalJsonEncodeError::FloatFormatterRejected)?
    } else { 0 };
    let sCoefficient = listParts[0];
    let iPoint = i32::try_from(sCoefficient.find('.').unwrap_or(sCoefficient.len()))
        .map_err(|_| JournalJsonEncodeError::FloatFormatterRejected)?;
    let sDigits: String = sCoefficient.chars().filter(|&sCharacter| sCharacter != '.').collect();
    if sDigits.is_empty() || !sDigits.bytes().all(|iByte| iByte.is_ascii_digit()) {
        return Err(JournalJsonEncodeError::FloatFormatterRejected);
    }
    let iLeading = sDigits.bytes().position(|iByte| iByte != b'0')
        .ok_or(JournalJsonEncodeError::FloatFormatterRejected)?;
    let iDecimalPosition = iPoint + iExponent - i32::try_from(iLeading)
        .map_err(|_| JournalJsonEncodeError::FloatFormatterRejected)?;
    let sSignificant = sDigits[iLeading..].trim_end_matches('0');
    let iScientificExponent = iDecimalPosition - 1;
    let mut sResult = String::from(if dValue.is_sign_negative() { "-" } else { "" });
    if (-4..16).contains(&iScientificExponent) {
        if iDecimalPosition <= 0 {
            sResult.push_str("0.");
            sResult.push_str(&"0".repeat((-iDecimalPosition) as usize));
            sResult.push_str(sSignificant);
        } else if iDecimalPosition as usize >= sSignificant.len() {
            sResult.push_str(sSignificant);
            sResult.push_str(&"0".repeat(iDecimalPosition as usize - sSignificant.len()));
            sResult.push_str(".0");
        } else {
            sResult.push_str(&sSignificant[..iDecimalPosition as usize]);
            sResult.push('.');
            sResult.push_str(&sSignificant[iDecimalPosition as usize..]);
        }
    } else {
        sResult.push_str(&sSignificant[..1]);
        if sSignificant.len() > 1 {
            sResult.push('.');
            sResult.push_str(&sSignificant[1..]);
        }
        sResult.push('e');
        sResult.push(if iScientificExponent < 0 { '-' } else { '+' });
        sResult.push_str(&format!("{:02}", iScientificExponent.unsigned_abs()));
    }
    Ok(sResult)
}

enum JournalJsonEncodeFrame<'a> {
    Value(&'a DecodedJournalValue, usize),
    String(&'a PythonString),
    Bytes(&'static [u8]),
    Indent(usize),
}

fn fnAppendJournalIndent(baOutput: &mut Vec<u8>, iDepth: usize) {
    for _ in 0..iDepth { baOutput.extend_from_slice(b"  "); }
}

/// Explicit integer policy only; CPython's runtime recursion behavior stays separate.
pub fn fbaEncodeJournalJsonValue(
    jsonValue: &DecodedJournalValue, recordIntegerPolicy: JournalIntegerDigitPolicy,
) -> Result<Vec<u8>, JournalJsonEncodeError> {
    let mut baOutput = Vec::new();
    let mut listPending = vec![JournalJsonEncodeFrame::Value(jsonValue, 0)];
    while let Some(recordFrame) = listPending.pop() {
        match recordFrame {
            JournalJsonEncodeFrame::Bytes(baBytes) => baOutput.extend_from_slice(baBytes),
            JournalJsonEncodeFrame::Indent(iDepth) => fnAppendJournalIndent(&mut baOutput, iDepth),
            JournalJsonEncodeFrame::String(sValue) => baOutput.extend_from_slice(&fbaEncodeJournalJsonString(sValue)),
            JournalJsonEncodeFrame::Value(jsonValue, iDepth) => match jsonValue {
                DecodedJournalValue::Null => baOutput.extend_from_slice(b"null"),
                DecodedJournalValue::Boolean(bValue) => baOutput.extend_from_slice(if *bValue { b"true" } else { b"false" }),
                DecodedJournalValue::Integer(iValue) => {
                    let sDecimal = iValue.fsBorrowCanonicalDecimal();
                    let iDigits = sDecimal.trim_start_matches('-').len();
                    let iMaximumDigits = recordIntegerPolicy.fiReadMaximumDigits();
                    if iMaximumDigits != 0 && iDigits > iMaximumDigits {
                        return Err(JournalJsonEncodeError::IntegerDigitLimitExceeded { iDigits, iMaximumDigits });
                    }
                    baOutput.extend_from_slice(sDecimal.as_bytes());
                }
                DecodedJournalValue::Float(dValue) => baOutput.extend_from_slice(fsFormatJournalPythonFloat(*dValue)?.as_bytes()),
                DecodedJournalValue::String(sValue) => baOutput.extend_from_slice(&fbaEncodeJournalJsonString(sValue)),
                DecodedJournalValue::Array(listValues) => {
                    if listValues.is_empty() { baOutput.extend_from_slice(b"[]"); continue; }
                    baOutput.extend_from_slice(b"[\n");
                    listPending.push(JournalJsonEncodeFrame::Bytes(b"]"));
                    listPending.push(JournalJsonEncodeFrame::Indent(iDepth));
                    listPending.push(JournalJsonEncodeFrame::Bytes(b"\n"));
                    for (iIndex, jsonChild) in listValues.iter().enumerate().rev() {
                        listPending.push(JournalJsonEncodeFrame::Value(jsonChild, iDepth + 1));
                        listPending.push(JournalJsonEncodeFrame::Indent(iDepth + 1));
                        if iIndex != 0 { listPending.push(JournalJsonEncodeFrame::Bytes(b",\n")); }
                    }
                }
                DecodedJournalValue::Object(dictValues) => {
                    let mut listEntries: Vec<_> = dictValues.flistBorrowEntries().iter().collect();
                    if listEntries.is_empty() { baOutput.extend_from_slice(b"{}"); continue; }
                    listEntries.sort_by(|tLeft, tRight| tLeft.0.cmp(&tRight.0));
                    baOutput.extend_from_slice(b"{\n");
                    listPending.push(JournalJsonEncodeFrame::Bytes(b"}"));
                    listPending.push(JournalJsonEncodeFrame::Indent(iDepth));
                    listPending.push(JournalJsonEncodeFrame::Bytes(b"\n"));
                    for (iIndex, tEntry) in listEntries.into_iter().enumerate().rev() {
                        listPending.push(JournalJsonEncodeFrame::Value(&tEntry.1, iDepth + 1));
                        listPending.push(JournalJsonEncodeFrame::Bytes(b": "));
                        listPending.push(JournalJsonEncodeFrame::String(&tEntry.0));
                        listPending.push(JournalJsonEncodeFrame::Indent(iDepth + 1));
                        if iIndex != 0 { listPending.push(JournalJsonEncodeFrame::Bytes(b",\n")); }
                    }
                }
            },
        }
    }
    Ok(baOutput)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::journalJsonValue::fjsonDecodeJournalJsonValue;
    use vaibify_domain::operationJournal::{DecodedJournalObject, JournalInteger};

    fn fjsonReadEncodingCases() -> serde_json::Value {
        serde_json::from_str(include_str!(
            "../../../tests/fixtures/journalJsonEncoding/cases.json"
        )).unwrap()
    }

    fn fbaDecodeHex(sHex: &str) -> Vec<u8> {
        assert_eq!(sHex.len() % 2, 0);
        (0..sHex.len()).step_by(2)
            .map(|iIndex| u8::from_str_radix(&sHex[iIndex..iIndex + 2], 16).unwrap()).collect()
    }

    #[test]
    fn fnEncodeTheIndependentlyExpectedCanonicalValues() {
        let jsonCases = fjsonReadEncodingCases();
        for jsonCase in jsonCases["listValues"].as_array().unwrap() {
            let recordPolicy = JournalIntegerDigitPolicy::frecordCreate(0).unwrap();
            let jsonValue = fjsonDecodeJournalJsonValue(&fbaDecodeHex(jsonCase["sRawValueHex"].as_str().unwrap()), recordPolicy).unwrap();
            let baActual = fbaEncodeJournalJsonValue(&jsonValue, recordPolicy).unwrap();
            assert_eq!(baActual, fbaDecodeHex(jsonCase["sExpectedCanonicalHex"].as_str().unwrap()), "{}", jsonCase["sId"]);
            assert!(!baActual.ends_with(b"\n"));
        }
    }

    #[test]
    fn fnMatchTheIndependentFloatBitsAndPythonSpellings() {
        let jsonCases = fjsonReadEncodingCases();
        let recordPolicy = JournalIntegerDigitPolicy::frecordCreate(0).unwrap();
        for jsonRow in jsonCases["listFloatRows"].as_array().unwrap() {
            let sBits = jsonRow[0].as_str().unwrap();
            let dValue = f64::from_bits(u64::from_str_radix(sBits, 16).unwrap());
            let baActual = fbaEncodeJournalJsonValue(&DecodedJournalValue::Float(dValue), recordPolicy).unwrap();
            assert_eq!(baActual, jsonRow[1].as_str().unwrap().as_bytes(), "IEEE754 bits {sBits}");
        }
    }

    #[test]
    fn fnApplyOnlyTheExplicitIntegerEncodingPolicy() {
        let jsonCases = fjsonReadEncodingCases();
        for jsonCase in jsonCases["listIntegerPolicies"].as_array().unwrap() {
            let iValue = JournalInteger::fiCreateFromDecimal(jsonCase["sCanonicalDecimal"].as_str().unwrap()).unwrap();
            let iMaximumDigits = usize::try_from(jsonCase["iIntegerDigitPolicy"].as_u64().unwrap()).unwrap();
            let recordPolicy = JournalIntegerDigitPolicy::frecordCreate(iMaximumDigits).unwrap();
            let resultEncoding = fbaEncodeJournalJsonValue(&DecodedJournalValue::Integer(iValue), recordPolicy);
            if jsonCase["sOutcome"].as_str().unwrap() == "ACCEPTED" {
                assert_eq!(resultEncoding.unwrap(), fbaDecodeHex(jsonCase["sExpectedJsonHex"].as_str().unwrap()));
            } else {
                assert!(matches!(resultEncoding, Err(JournalJsonEncodeError::IntegerDigitLimitExceeded { .. })));
            }
        }
    }

    #[test]
    fn fnSortCodepointKeysWithoutChangingTheirStoredOrder() {
        let mut dictValues = DecodedJournalObject::fdictCreateEmpty();
        for sKey in ["z", "a", "middle"] {
            dictValues.fnInsertDecoded(PythonString::fsCreateFromUnicode(sKey), DecodedJournalValue::Null);
        }
        let jsonValue = DecodedJournalValue::Object(dictValues);
        let recordPolicy = JournalIntegerDigitPolicy::frecordCreate(0).unwrap();
        assert_eq!(fbaEncodeJournalJsonValue(&jsonValue, recordPolicy).unwrap(), b"{\n  \"a\": null,\n  \"middle\": null,\n  \"z\": null\n}");
        match &jsonValue {
            DecodedJournalValue::Object(dictValues) => {
                let listNames: Vec<_> = dictValues.flistBorrowEntries().iter().map(|tEntry| tEntry.0.clone()).collect();
                assert_eq!(listNames, ["z", "a", "middle"].map(PythonString::fsCreateFromUnicode));
            }
            _ => panic!("the borrowed encoder must preserve its input value"),
        }
    }

    #[test]
    fn fnEncodeDeepOwnedValuesIterativelyWithoutARecursionPolicyClaim() {
        let iDepth = 512;
        let mut jsonValue = DecodedJournalValue::Integer(JournalInteger::fiCreateFromDecimal("0").unwrap());
        for _ in 0..iDepth { jsonValue = DecodedJournalValue::Array(vec![jsonValue]); }
        let baActual = fbaEncodeJournalJsonValue(&jsonValue, JournalIntegerDigitPolicy::frecordCreate(0).unwrap()).unwrap();
        let mut baExpected = Vec::new();
        for iLevel in 0..iDepth {
            baExpected.extend_from_slice(" ".repeat(2 * iLevel).as_bytes());
            baExpected.extend_from_slice(b"[\n");
        }
        baExpected.extend_from_slice(" ".repeat(2 * iDepth).as_bytes());
        baExpected.push(b'0');
        for iLevel in (0..iDepth).rev() {
            baExpected.push(b'\n');
            baExpected.extend_from_slice(" ".repeat(2 * iLevel).as_bytes());
            baExpected.push(b']');
        }
        assert_eq!(baActual, baExpected);
        assert_eq!(baActual.len(), 2 * iDepth * iDepth + 4 * iDepth + 1);
    }
}
