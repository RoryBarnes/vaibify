//! Iterative JSON decoding for journal values, independent of the Python call stack.
#![forbid(unsafe_code)]

use std::error::Error;
use std::fmt;
use crate::journalJsonNumber::{
    frecordScanJournalJsonNumber, JournalIntegerDigitPolicy,
    JournalNumberDecodeError, JournalNumberProblem,
};
use crate::journalJsonString::{
    frecordScanJournalJsonStringText, frecordScanPythonJsonStringText, JournalJsonText,
    JournalStringDecodeError, JournalStringProblem, JournalStringToken,
};
use vaibify_domain::operationJournal::{DecodedJournalObject, DecodedJournalValue, PythonString};

pub(crate) fn fbHasPythonJsonTruth(jsonValue: &DecodedJournalValue) -> bool {
    match jsonValue {
        DecodedJournalValue::Null => false,
        DecodedJournalValue::Boolean(bValue) => *bValue,
        DecodedJournalValue::Integer(iValue) => iValue.fsBorrowCanonicalDecimal() != "0",
        DecodedJournalValue::Float(dValue) => *dValue != 0.0,
        DecodedJournalValue::String(sValue) => sValue.fiReadLength() != 0,
        DecodedJournalValue::Array(listValues) => !listValues.is_empty(),
        DecodedJournalValue::Object(dictValues) => !dictValues.flistBorrowEntries().is_empty(),
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum JournalJsonProblem {
    InvalidUtf8,
    ExpectedValue,
    ExpectedObjectKey,
    ExpectedColon,
    ExpectedArrayDelimiter,
    ExpectedObjectDelimiter,
    TrailingData,
    String(JournalStringProblem),
    Number(JournalNumberProblem),
}

impl JournalJsonProblem {
    pub fn fsReadName(self) -> &'static str {
        match self {
            Self::InvalidUtf8 => "InvalidUtf8",
            Self::ExpectedValue => "ExpectedValue",
            Self::ExpectedObjectKey => "ExpectedObjectKey",
            Self::ExpectedColon => "ExpectedColon",
            Self::ExpectedArrayDelimiter => "ExpectedArrayDelimiter",
            Self::ExpectedObjectDelimiter => "ExpectedObjectDelimiter",
            Self::TrailingData => "TrailingData",
            Self::String(recordProblem) => recordProblem.fsReadName(),
            Self::Number(recordProblem) => recordProblem.fsReadName(),
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct JournalJsonDecodeError {
    pub recordProblem: JournalJsonProblem,
    pub iByteOffset: usize,
}

impl fmt::Display for JournalJsonDecodeError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(formatter, "journal JSON {} at byte {}",
            self.recordProblem.fsReadName(), self.iByteOffset)
    }
}

impl Error for JournalJsonDecodeError {}

impl From<JournalStringDecodeError> for JournalJsonDecodeError {
    fn from(errorString: JournalStringDecodeError) -> Self {
        Self { recordProblem: JournalJsonProblem::String(errorString.recordProblem),
            iByteOffset: errorString.iByteOffset }
    }
}

impl From<JournalNumberDecodeError> for JournalJsonDecodeError {
    fn from(errorNumber: JournalNumberDecodeError) -> Self {
        Self { recordProblem: JournalJsonProblem::Number(errorNumber.recordProblem),
            iByteOffset: errorNumber.iByteOffset }
    }
}

enum JournalJsonFrame {
    Array(Vec<DecodedJournalValue>),
    Object(DecodedJournalObject, PythonString),
}

fn fiSkipJournalJsonWhitespace(baInput: &[u8], mut iIndex: usize) -> usize {
    while matches!(baInput.get(iIndex), Some(b' ' | b'\t' | b'\r' | b'\n')) {
        iIndex += 1;
    }
    iIndex
}

fn ftReadJournalJsonObjectKey(
    sInput: &str, iIndex: usize, optionalrecordText: Option<&JournalJsonText>,
) -> Result<(PythonString, usize), JournalJsonDecodeError> {
    if sInput.as_bytes().get(iIndex) != Some(&b'"') {
        return Err(JournalJsonDecodeError {
            recordProblem: JournalJsonProblem::ExpectedObjectKey, iByteOffset: iIndex,
        });
    }
    let recordString = frecordScanJournalJsonValueString(sInput, iIndex, optionalrecordText)?;
    let iColon = fiSkipJournalJsonWhitespace(sInput.as_bytes(), recordString.iNextByteOffset);
    if sInput.as_bytes().get(iColon) != Some(&b':') {
        return Err(JournalJsonDecodeError {
            recordProblem: JournalJsonProblem::ExpectedColon, iByteOffset: iColon,
        });
    }
    Ok((recordString.sValue, fiSkipJournalJsonWhitespace(sInput.as_bytes(), iColon + 1)))
}

/// Assemble one value using explicit frames. The journal reader bounds the input bytes.
pub fn fjsonDecodeJournalJsonValue(
    baInput: &[u8], recordIntegerPolicy: JournalIntegerDigitPolicy,
) -> Result<DecodedJournalValue, JournalJsonDecodeError> {
    let sInput = std::str::from_utf8(baInput).map_err(|errorUtf8| JournalJsonDecodeError {
        recordProblem: JournalJsonProblem::InvalidUtf8, iByteOffset: errorUtf8.valid_up_to(),
    })?;
    fjsonDecodeJournalJsonText(sInput, recordIntegerPolicy, None)
}

pub(crate) fn fjsonDecodePythonJsonValue(
    sInput: &PythonString, recordIntegerPolicy: JournalIntegerDigitPolicy,
) -> Result<DecodedJournalValue, JournalJsonDecodeError> {
    let recordText = JournalJsonText::frecordCreateFromCodepoints(sInput);
    fjsonDecodeJournalJsonText(recordText.fsBorrowUtf8(), recordIntegerPolicy, Some(&recordText))
}

fn frecordScanJournalJsonValueString(
    sInput: &str, iIndex: usize, optionalrecordText: Option<&JournalJsonText>,
) -> Result<JournalStringToken, JournalStringDecodeError> {
    match optionalrecordText {
        Some(recordText) => frecordScanPythonJsonStringText(recordText, iIndex),
        None => frecordScanJournalJsonStringText(sInput, iIndex),
    }
}

fn fjsonDecodeJournalJsonText(
    sInput: &str, recordIntegerPolicy: JournalIntegerDigitPolicy,
    optionalrecordText: Option<&JournalJsonText>,
) -> Result<DecodedJournalValue, JournalJsonDecodeError> {
    let baInput = sInput.as_bytes();
    let mut iIndex = 0;
    let mut listFrames = Vec::new();
    let mut optionaljsonValue = None;
    loop {
        if optionaljsonValue.is_none() {
            iIndex = fiSkipJournalJsonWhitespace(baInput, iIndex);
            let jsonValue = match baInput.get(iIndex) {
                Some(b'[') => {
                    iIndex = fiSkipJournalJsonWhitespace(baInput, iIndex + 1);
                    if baInput.get(iIndex) == Some(&b']') {
                        iIndex += 1;
                        DecodedJournalValue::Array(Vec::new())
                    } else {
                        listFrames.push(JournalJsonFrame::Array(Vec::new()));
                        continue;
                    }
                }
                Some(b'{') => {
                    let dictValues = DecodedJournalObject::fdictCreateEmpty();
                    iIndex = fiSkipJournalJsonWhitespace(baInput, iIndex + 1);
                    if baInput.get(iIndex) == Some(&b'}') {
                        iIndex += 1;
                        DecodedJournalValue::Object(dictValues)
                    } else {
                        let (sKey, iNext) = ftReadJournalJsonObjectKey(sInput, iIndex, optionalrecordText)?;
                        iIndex = iNext;
                        listFrames.push(JournalJsonFrame::Object(dictValues, sKey));
                        continue;
                    }
                }
                Some(b'"') => {
                    let recordString = frecordScanJournalJsonValueString(sInput, iIndex, optionalrecordText)?;
                    iIndex = recordString.iNextByteOffset;
                    DecodedJournalValue::String(recordString.sValue)
                }
                Some(b'n') if sInput[iIndex..].starts_with("null") => {
                    iIndex += 4;
                    DecodedJournalValue::Null
                }
                Some(b't') if sInput[iIndex..].starts_with("true") => {
                    iIndex += 4;
                    DecodedJournalValue::Boolean(true)
                }
                Some(b'f') if sInput[iIndex..].starts_with("false") => {
                    iIndex += 5;
                    DecodedJournalValue::Boolean(false)
                }
                Some(b'-' | b'0'..=b'9' | b'N' | b'I') => {
                    let recordNumber = frecordScanJournalJsonNumber(sInput, iIndex, recordIntegerPolicy)?;
                    iIndex = recordNumber.iNextByteOffset;
                    recordNumber.jsonValue
                }
                _ => return Err(JournalJsonDecodeError {
                    recordProblem: JournalJsonProblem::ExpectedValue, iByteOffset: iIndex,
                }),
            };
            optionaljsonValue = Some(jsonValue);
        }
        let jsonValue = optionaljsonValue.take().expect("the lexical branch produces one value");
        iIndex = fiSkipJournalJsonWhitespace(baInput, iIndex);
        match listFrames.pop() {
            None => {
                if iIndex != baInput.len() {
                    return Err(JournalJsonDecodeError {
                        recordProblem: JournalJsonProblem::TrailingData, iByteOffset: iIndex,
                    });
                }
                return Ok(jsonValue);
            }
            Some(JournalJsonFrame::Array(mut listValues)) => {
                listValues.push(jsonValue);
                match baInput.get(iIndex) {
                    Some(b']') => {
                        iIndex += 1;
                        optionaljsonValue = Some(DecodedJournalValue::Array(listValues));
                    }
                    Some(b',') => {
                        iIndex += 1;
                        listFrames.push(JournalJsonFrame::Array(listValues));
                    }
                    _ => return Err(JournalJsonDecodeError {
                        recordProblem: JournalJsonProblem::ExpectedArrayDelimiter, iByteOffset: iIndex,
                    }),
                }
            }
            Some(JournalJsonFrame::Object(mut dictValues, sKey)) => {
                dictValues.fnInsertDecoded(sKey, jsonValue);
                match baInput.get(iIndex) {
                    Some(b'}') => {
                        iIndex += 1;
                        optionaljsonValue = Some(DecodedJournalValue::Object(dictValues));
                    }
                    Some(b',') => {
                        let iKeyStart = fiSkipJournalJsonWhitespace(baInput, iIndex + 1);
                        let (sKey, iNext) = ftReadJournalJsonObjectKey(sInput, iKeyStart, optionalrecordText)?;
                        iIndex = iNext;
                        listFrames.push(JournalJsonFrame::Object(dictValues, sKey));
                    }
                    _ => return Err(JournalJsonDecodeError {
                        recordProblem: JournalJsonProblem::ExpectedObjectDelimiter, iByteOffset: iIndex,
                    }),
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::{json, Value};

    enum JournalJsonVisit<'a> {
        Value(&'a DecodedJournalValue),
        Key(&'a PythonString),
        ArrayEnd,
        ObjectEnd,
    }

    fn fjsonReadLiteralCases() -> Value {
        serde_json::from_str(include_str!(
            "../../../tests/fixtures/journalJsonValues/cases.json"
        )).unwrap()
    }

    fn fbaDecodeHex(sHex: &str) -> Vec<u8> {
        assert_eq!(sHex.len() % 2, 0);
        (0..sHex.len()).step_by(2)
            .map(|iIndex| u8::from_str_radix(&sHex[iIndex..iIndex + 2], 16).unwrap()).collect()
    }

    fn flistFlattenActualValue(jsonValue: &DecodedJournalValue) -> Vec<Value> {
        let mut listEvents = Vec::new();
        let mut listPending = vec![JournalJsonVisit::Value(jsonValue)];
        while let Some(recordVisit) = listPending.pop() {
            match recordVisit {
                JournalJsonVisit::ArrayEnd => listEvents.push(json!(["ArrayEnd"])),
                JournalJsonVisit::ObjectEnd => listEvents.push(json!(["ObjectEnd"])),
                JournalJsonVisit::Key(sKey) => listEvents.push(json!(["Key", sKey.flistBorrowCodepoints()])),
                JournalJsonVisit::Value(jsonValue) => match jsonValue {
                    DecodedJournalValue::Null => listEvents.push(json!(["Null"])),
                    DecodedJournalValue::Boolean(bValue) => listEvents.push(json!(["Boolean", bValue])),
                    DecodedJournalValue::Integer(iValue) => listEvents.push(json!(["Integer", iValue.fsBorrowCanonicalDecimal()])),
                    DecodedJournalValue::Float(dValue) => listEvents.push(json!(["Float", format!("{:016x}", dValue.to_bits())])),
                    DecodedJournalValue::String(sValue) => listEvents.push(json!(["String", sValue.flistBorrowCodepoints()])),
                    DecodedJournalValue::Array(listValues) => {
                        listEvents.push(json!(["ArrayBegin", listValues.len()]));
                        listPending.push(JournalJsonVisit::ArrayEnd);
                        for jsonChild in listValues.iter().rev() {
                            listPending.push(JournalJsonVisit::Value(jsonChild));
                        }
                    }
                    DecodedJournalValue::Object(dictValues) => {
                        listEvents.push(json!(["ObjectBegin", dictValues.flistBorrowEntries().len()]));
                        listPending.push(JournalJsonVisit::ObjectEnd);
                        for (sKey, jsonChild) in dictValues.flistBorrowEntries().iter().rev() {
                            listPending.push(JournalJsonVisit::Value(jsonChild));
                            listPending.push(JournalJsonVisit::Key(sKey));
                        }
                    }
                },
            }
        }
        listEvents
    }

    #[test]
    fn fnDecodeIndependentValuesWithExactTypesBitsAndObjectOrder() {
        let jsonCases = fjsonReadLiteralCases();
        for jsonCase in jsonCases["listAccepted"].as_array().unwrap() {
            let baInput = fbaDecodeHex(jsonCase["sRawHex"].as_str().unwrap());
            let recordPolicy = JournalIntegerDigitPolicy::frecordCreate(
                usize::try_from(jsonCase["iMaximumIntegerDigits"].as_u64().unwrap()).unwrap(),
            ).unwrap();
            let jsonDecoded = fjsonDecodeJournalJsonValue(&baInput, recordPolicy).unwrap();
            assert_eq!(flistFlattenActualValue(&jsonDecoded), *jsonCase["listExpectedEvents"].as_array().unwrap());
        }
    }

    #[test]
    fn fnRefuseIndependentMalformedValuesWithoutLosingLeafProblems() {
        let jsonCases = fjsonReadLiteralCases();
        for jsonCase in jsonCases["listRefused"].as_array().unwrap() {
            let baInput = fbaDecodeHex(jsonCase["sRawHex"].as_str().unwrap());
            let recordPolicy = JournalIntegerDigitPolicy::frecordCreate(
                usize::try_from(jsonCase["iMaximumIntegerDigits"].as_u64().unwrap()).unwrap(),
            ).unwrap();
            let errorDecode = fjsonDecodeJournalJsonValue(&baInput, recordPolicy).unwrap_err();
            assert_eq!(errorDecode.recordProblem.fsReadName(), jsonCase["sExpectedProblem"].as_str().unwrap());
        }
    }

    #[test]
    fn fnReuseIterativeDomainCloneAndDropOnDeepValues() {
        let jsonCases = fjsonReadLiteralCases();
        let recordPolicy = JournalIntegerDigitPolicy::frecordCreate(4300).unwrap();
        for jsonCase in jsonCases["listAccepted"].as_array().unwrap().iter().filter(
            |jsonCase| jsonCase["sId"].as_str().unwrap().starts_with("deep-observed-"),
        ) {
            let baInput = fbaDecodeHex(jsonCase["sRawHex"].as_str().unwrap());
            let jsonDecoded = fjsonDecodeJournalJsonValue(&baInput, recordPolicy).unwrap();
            let jsonCloned = jsonDecoded.clone();
            assert_eq!(flistFlattenActualValue(&jsonCloned), *jsonCase["listExpectedEvents"].as_array().unwrap());
            drop(jsonDecoded);
            drop(jsonCloned);
        }
    }
}
