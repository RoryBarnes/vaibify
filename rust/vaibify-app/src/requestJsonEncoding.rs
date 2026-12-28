//! Request.json byte encodings only; policy, routing and capability ownership stay with callers.
#![forbid(unsafe_code)]

use std::error::Error;
use std::fmt;
use vaibify_domain::operationJournal::{DecodedJournalValue, PythonString};
use crate::journalJsonNumber::JournalIntegerDigitPolicy;
use crate::journalJsonValue::{fjsonDecodePythonJsonValue, JournalJsonDecodeError};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum RequestJsonEncoding { Utf8, Utf16Little, Utf16Big, Utf32Little, Utf32Big }

#[derive(Debug)]
pub(crate) enum RequestJsonDecodeError {
    Encoding { iByteOffset: usize },
    Json(JournalJsonDecodeError),
}
impl fmt::Display for RequestJsonDecodeError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Encoding { iByteOffset } => write!(formatter, "invalid request JSON encoding at byte {iByteOffset}"),
            Self::Json(errorJson) => write!(formatter, "{errorJson}"),
        }
    }
}
impl Error for RequestJsonDecodeError {}

fn ftDetectRequestJsonEncoding(baInput: &[u8]) -> (RequestJsonEncoding, usize) {
    if baInput.starts_with(b"\x00\x00\xfe\xff") { return (RequestJsonEncoding::Utf32Big, 4); }
    if baInput.starts_with(b"\xff\xfe\x00\x00") { return (RequestJsonEncoding::Utf32Little, 4); }
    if baInput.starts_with(b"\xfe\xff") { return (RequestJsonEncoding::Utf16Big, 2); }
    if baInput.starts_with(b"\xff\xfe") { return (RequestJsonEncoding::Utf16Little, 2); }
    if baInput.starts_with(b"\xef\xbb\xbf") { return (RequestJsonEncoding::Utf8, 3); }
    if baInput.len() >= 4 {
        if baInput[0] == 0 {
            return (if baInput[1] != 0 { RequestJsonEncoding::Utf16Big } else { RequestJsonEncoding::Utf32Big }, 0);
        }
        if baInput[1] == 0 {
            return (if baInput[2] != 0 || baInput[3] != 0 { RequestJsonEncoding::Utf16Little } else { RequestJsonEncoding::Utf32Little }, 0);
        }
    } else if baInput.len() == 2 {
        if baInput[0] == 0 { return (RequestJsonEncoding::Utf16Big, 0); }
        if baInput[1] == 0 { return (RequestJsonEncoding::Utf16Little, 0); }
    }
    (RequestJsonEncoding::Utf8, 0)
}

fn flistDecodeRequestUtf8(baInput: &[u8], iStart: usize) -> Result<Vec<u32>, RequestJsonDecodeError> {
    let mut listCodepoints = Vec::new();
    let mut iIndex = iStart;
    while iIndex < baInput.len() {
        match std::str::from_utf8(&baInput[iIndex..]) {
            Ok(sRest) => { listCodepoints.extend(sRest.chars().map(u32::from)); break; }
            Err(errorUtf8) => {
                let iValidEnd = iIndex + errorUtf8.valid_up_to();
                let sValid = std::str::from_utf8(&baInput[iIndex..iValidEnd]).expect("reported valid UTF8 prefix");
                listCodepoints.extend(sValid.chars().map(u32::from));
                let baInvalid = &baInput[iValidEnd..];
                if baInvalid.len() < 3 || baInvalid[0] != 0xed
                    || !(0xa0..=0xbf).contains(&baInvalid[1]) || !(0x80..=0xbf).contains(&baInvalid[2])
                { return Err(RequestJsonDecodeError::Encoding { iByteOffset: iValidEnd }); }
                listCodepoints.push(0xd000 + (u32::from(baInvalid[1] & 0x3f) << 6) + u32::from(baInvalid[2] & 0x3f));
                iIndex = iValidEnd + 3;
            }
        }
    }
    Ok(listCodepoints)
}

fn flistDecodeRequestWide(
    baInput: &[u8], iStart: usize, bLittleEndian: bool, iWidth: usize,
) -> Result<Vec<u32>, RequestJsonDecodeError> {
    let mut listCodepoints = Vec::new();
    let mut iIndex = iStart;
    while iIndex < baInput.len() {
        let baUnit = baInput.get(iIndex..iIndex + iWidth)
            .ok_or(RequestJsonDecodeError::Encoding { iByteOffset: iIndex })?;
        let mut iCodepoint = 0;
        for iPart in 0..iWidth {
            let iByteIndex = if bLittleEndian { iWidth - 1 - iPart } else { iPart };
            iCodepoint = (iCodepoint << 8) | u32::from(baUnit[iByteIndex]);
        }
        iIndex += iWidth;
        if iWidth == 2 && (0xd800..=0xdbff).contains(&iCodepoint) {
            if let Some(baNext) = baInput.get(iIndex..iIndex + 2) {
                let iLow = if bLittleEndian { u16::from_le_bytes([baNext[0], baNext[1]]) }
                    else { u16::from_be_bytes([baNext[0], baNext[1]]) };
                if (0xdc00..=0xdfff).contains(&iLow) {
                    iCodepoint = 0x10000 + ((iCodepoint - 0xd800) << 10) + u32::from(iLow) - 0xdc00;
                    iIndex += 2;
                }
            }
        }
        if iCodepoint > 0x10ffff {
            return Err(RequestJsonDecodeError::Encoding { iByteOffset: iIndex - iWidth });
        }
        listCodepoints.push(iCodepoint);
    }
    Ok(listCodepoints)
}

pub(crate) fn fjsonDecodeRequestJsonBytes(
    baInput: &[u8], recordIntegerPolicy: JournalIntegerDigitPolicy,
) -> Result<DecodedJournalValue, RequestJsonDecodeError> {
    let (recordEncoding, iStart) = ftDetectRequestJsonEncoding(baInput);
    let listCodepoints = match recordEncoding {
        RequestJsonEncoding::Utf8 => flistDecodeRequestUtf8(baInput, iStart)?,
        RequestJsonEncoding::Utf16Little => flistDecodeRequestWide(baInput, iStart, true, 2)?,
        RequestJsonEncoding::Utf16Big => flistDecodeRequestWide(baInput, iStart, false, 2)?,
        RequestJsonEncoding::Utf32Little => flistDecodeRequestWide(baInput, iStart, true, 4)?,
        RequestJsonEncoding::Utf32Big => flistDecodeRequestWide(baInput, iStart, false, 4)?,
    };
    let sInput = PythonString::fsCreateFromCodepoints(listCodepoints)
        .expect("byte decoder only emits Python Unicode codepoints");
    fjsonDecodePythonJsonValue(&sInput, recordIntegerPolicy).map_err(RequestJsonDecodeError::Json)
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;
    use serde_json::Value;

    pub(crate) fn fjsonReadRequestEncodingCases() -> Value {
        serde_json::from_str(include_str!("../../../tests/fixtures/requestJsonEncodingCases.json")).unwrap()
    }

    pub(crate) fn fbaReadEncodingCase(sHex: &str) -> Vec<u8> {
        assert_eq!(sHex.len() % 2, 0);
        sHex.as_bytes().chunks_exact(2).map(|baPair| {
            u8::from_str_radix(std::str::from_utf8(baPair).unwrap(), 16).unwrap()
        }).collect()
    }

    fn fnAssertDecodedLiteral(jsonActual: &DecodedJournalValue, jsonExpected: &Value) {
        match (jsonExpected["sKind"].as_str().unwrap(), jsonActual) {
            ("Null", DecodedJournalValue::Null) => {},
            ("Boolean", DecodedJournalValue::Boolean(bValue)) => assert_eq!(*bValue, jsonExpected["bValue"].as_bool().unwrap()),
            ("Integer", DecodedJournalValue::Integer(iValue)) => assert_eq!(iValue.fsBorrowCanonicalDecimal(), jsonExpected["sDecimal"].as_str().unwrap()),
            ("Float", DecodedJournalValue::Float(dValue)) => assert_eq!(format!("{:016x}", dValue.to_bits()), jsonExpected["sBits"].as_str().unwrap()),
            ("String", DecodedJournalValue::String(sValue)) => assert_eq!(sValue.flistBorrowCodepoints(), jsonExpected["iaCodepoints"].as_array().unwrap().iter().map(|jsonPoint| jsonPoint.as_u64().unwrap() as u32).collect::<Vec<_>>()),
            ("Array", DecodedJournalValue::Array(listValues)) => {
                let listExpected = jsonExpected["listValues"].as_array().unwrap();
                assert_eq!(listValues.len(), listExpected.len());
                for (jsonValue, jsonLiteral) in listValues.iter().zip(listExpected) { fnAssertDecodedLiteral(jsonValue, jsonLiteral); }
            }
            ("Object", DecodedJournalValue::Object(dictValues)) => {
                let listExpected = jsonExpected["listEntries"].as_array().unwrap();
                assert_eq!(dictValues.flistBorrowEntries().len(), listExpected.len());
                for ((sKey, jsonValue), jsonLiteral) in dictValues.flistBorrowEntries().iter().zip(listExpected) {
                    assert_eq!(sKey.flistBorrowCodepoints(), jsonLiteral["iaKeyCodepoints"].as_array().unwrap().iter().map(|jsonPoint| jsonPoint.as_u64().unwrap() as u32).collect::<Vec<_>>());
                    fnAssertDecodedLiteral(jsonValue, &jsonLiteral["jsonValue"]);
                }
            }
            _ => panic!("source-derived decoded value kind differs"),
        }
    }

    #[test]
    fn fnPreserveCallerIntegerPolicyWithoutChoosingAProductionDefault() {
        let sDigits = "1".repeat(641);
        let mut baInput = vec![0xff, 0xfe];
        for iByte in sDigits.bytes() { baInput.extend_from_slice(&[iByte, 0]); }
        let recordLimited = JournalIntegerDigitPolicy::frecordCreate(640).unwrap();
        assert!(matches!(fjsonDecodeRequestJsonBytes(&baInput, recordLimited), Err(RequestJsonDecodeError::Json(_))));
        let recordUnlimited = JournalIntegerDigitPolicy::frecordCreate(0).unwrap();
        let jsonValue = fjsonDecodeRequestJsonBytes(&baInput, recordUnlimited).unwrap();
        let DecodedJournalValue::Integer(iValue) = &jsonValue else { panic!("literal integer kind"); };
        assert_eq!(iValue.fsBorrowCanonicalDecimal(), sDigits);
    }

    #[test]
    fn fnDecodeOriginalPythonByteEncodingAndValueLiterals() {
        let jsonCases = fjsonReadRequestEncodingCases();
        let recordPolicy = JournalIntegerDigitPolicy::frecordCreate(4300).unwrap();
        for jsonCase in jsonCases["listCases"].as_array().unwrap() {
            let baInput = fbaReadEncodingCase(jsonCase["sInputHex"].as_str().unwrap());
            let resultValue = fjsonDecodeRequestJsonBytes(&baInput, recordPolicy);
            if jsonCase["bAccepted"].as_bool().unwrap() {
                let jsonValue = resultValue.unwrap_or_else(|errorDecode| panic!("{}: {errorDecode}", jsonCase["sName"]));
                fnAssertDecodedLiteral(&jsonValue, &jsonCase["jsonExpected"]);
            } else {
                assert!(resultValue.is_err(), "{}", jsonCase["sName"]);
            }
        }
    }
}
