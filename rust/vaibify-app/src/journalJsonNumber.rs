//! Raw JSON number tokens; caller-selected integer policy, no IO or admission.
#![forbid(unsafe_code)]

use std::error::Error;
use std::fmt;
use vaibify_domain::operationJournal::{DecodedJournalValue, JournalInteger};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct JournalIntegerDigitPolicy {
    iMaximumDigits: usize,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct JournalIntegerDigitPolicyError {
    pub iMaximumDigits: usize,
}

impl fmt::Display for JournalIntegerDigitPolicyError {
    fn fmt(&self, recordFormatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(recordFormatter, "integer digit limit {} must be zero or 640..=2147483647",
            self.iMaximumDigits)
    }
}

impl Error for JournalIntegerDigitPolicyError {}

impl JournalIntegerDigitPolicy {
    /// An explicit recorded CPython policy; zero means unlimited. No runtime default.
    pub fn frecordCreate(iMaximumDigits: usize) -> Result<Self, JournalIntegerDigitPolicyError> {
        if iMaximumDigits != 0 && !(640..=2147483647).contains(&iMaximumDigits) {
            return Err(JournalIntegerDigitPolicyError { iMaximumDigits });
        }
        Ok(Self { iMaximumDigits })
    }

    pub fn fiReadMaximumDigits(self) -> usize {
        self.iMaximumDigits
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum JournalNumberProblem {
    InvalidUtf8,
    InvalidStartOffset,
    ExpectedNumber,
    IntegerDigitLimitExceeded,
    InvalidDecodedInteger,
    InvalidDecodedFloat,
    TrailingData,
}

impl JournalNumberProblem {
    pub fn fsReadName(self) -> &'static str {
        match self {
            Self::InvalidUtf8 => "InvalidUtf8",
            Self::InvalidStartOffset => "InvalidStartOffset",
            Self::ExpectedNumber => "ExpectedNumber",
            Self::IntegerDigitLimitExceeded => "IntegerDigitLimitExceeded",
            Self::InvalidDecodedInteger => "InvalidDecodedInteger",
            Self::InvalidDecodedFloat => "InvalidDecodedFloat",
            Self::TrailingData => "TrailingData",
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct JournalNumberDecodeError {
    pub recordProblem: JournalNumberProblem,
    pub iByteOffset: usize,
}

impl fmt::Display for JournalNumberDecodeError {
    fn fmt(&self, recordFormatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(recordFormatter, "journal JSON number {} at byte {}",
            self.recordProblem.fsReadName(), self.iByteOffset)
    }
}

impl Error for JournalNumberDecodeError {}

pub struct JournalNumberToken {
    pub jsonValue: DecodedJournalValue,
    pub iNextByteOffset: usize,
}

fn fiFindAsciiDigitEnd(baInput: &[u8], mut iIndex: usize) -> usize {
    while baInput.get(iIndex).is_some_and(u8::is_ascii_digit) {
        iIndex += 1;
    }
    iIndex
}

/// Scan at one UTF8 byte boundary; separators and incomplete suffixes remain unread.
pub fn frecordScanJournalJsonNumber(
    sInput: &str, iStartByteOffset: usize, recordPolicy: JournalIntegerDigitPolicy,
) -> Result<JournalNumberToken, JournalNumberDecodeError> {
    let ferrorAt = |recordProblem, iByteOffset| JournalNumberDecodeError {
        recordProblem, iByteOffset,
    };
    let sRemaining = sInput.get(iStartByteOffset..).ok_or_else(
        || ferrorAt(JournalNumberProblem::InvalidStartOffset, iStartByteOffset),
    )?;
    for (sConstant, iBits) in [("NaN", 0x7ff8000000000000_u64),
        ("Infinity", 0x7ff0000000000000), ("-Infinity", 0xfff0000000000000)]
    {
        if sRemaining.starts_with(sConstant) {
            return Ok(JournalNumberToken {
                jsonValue: DecodedJournalValue::Float(f64::from_bits(iBits)),
                iNextByteOffset: iStartByteOffset + sConstant.len(),
            });
        }
    }
    let baInput = sInput.as_bytes();
    let mut iIndex = iStartByteOffset;
    if baInput.get(iIndex) == Some(&b'-') { iIndex += 1; }
    let iDigitStart = iIndex;
    match baInput.get(iIndex) {
        Some(b'0') => iIndex += 1,
        Some(b'1'..=b'9') => iIndex = fiFindAsciiDigitEnd(baInput, iIndex),
        _ => return Err(ferrorAt(JournalNumberProblem::ExpectedNumber, iStartByteOffset)),
    }
    let iIntegerEnd = iIndex;
    let mut bFloat = false;
    if baInput.get(iIndex) == Some(&b'.')
        && baInput.get(iIndex + 1).is_some_and(u8::is_ascii_digit)
    {
        bFloat = true;
        iIndex = fiFindAsciiDigitEnd(baInput, iIndex + 1);
    }
    if matches!(baInput.get(iIndex), Some(b'e' | b'E')) {
        let mut iExponentStart = iIndex + 1;
        if matches!(baInput.get(iExponentStart), Some(b'+' | b'-')) {
            iExponentStart += 1;
        }
        if baInput.get(iExponentStart).is_some_and(u8::is_ascii_digit) {
            bFloat = true;
            iIndex = fiFindAsciiDigitEnd(baInput, iExponentStart);
        }
    }
    let sLexeme = &sInput[iStartByteOffset..iIndex];
    let jsonValue = if bFloat {
        DecodedJournalValue::Float(sLexeme.parse::<f64>().map_err(
            |_| ferrorAt(JournalNumberProblem::InvalidDecodedFloat, iStartByteOffset),
        )?)
    } else {
        if recordPolicy.iMaximumDigits != 0
            && iIntegerEnd - iDigitStart > recordPolicy.iMaximumDigits
        {
            return Err(ferrorAt(JournalNumberProblem::IntegerDigitLimitExceeded, iStartByteOffset));
        }
        DecodedJournalValue::Integer(JournalInteger::fiCreateFromDecimal(sLexeme).map_err(
            |_| ferrorAt(JournalNumberProblem::InvalidDecodedInteger, iStartByteOffset),
        )?)
    };
    Ok(JournalNumberToken { jsonValue, iNextByteOffset: iIndex })
}

/// Decode one complete number with strict UTF8 and only JSON whitespace outside it.
pub fn fjsonDecodeJournalJsonNumber(
    baInput: &[u8], recordPolicy: JournalIntegerDigitPolicy,
) -> Result<DecodedJournalValue, JournalNumberDecodeError> {
    let sInput = std::str::from_utf8(baInput).map_err(|errorUtf8| JournalNumberDecodeError {
        recordProblem: JournalNumberProblem::InvalidUtf8, iByteOffset: errorUtf8.valid_up_to(),
    })?;
    let sText = sInput.trim_start_matches(|sCharacter| matches!(sCharacter, ' ' | '\t' | '\r' | '\n'));
    let iStartByteOffset = sInput.len() - sText.len();
    let recordNumber = frecordScanJournalJsonNumber(sInput, iStartByteOffset, recordPolicy)?;
    if let Some(iTrailing) = baInput[recordNumber.iNextByteOffset..].iter().position(
        |&iByte| !matches!(iByte, b' ' | b'\t' | b'\r' | b'\n'),
    ) {
        return Err(JournalNumberDecodeError {
            recordProblem: JournalNumberProblem::TrailingData,
            iByteOffset: recordNumber.iNextByteOffset + iTrailing,
        });
    }
    Ok(recordNumber.jsonValue)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fjsonReadLiteralCases() -> serde_json::Value {
        // ASCII hex and expected bits only; serde never parses the journal number.
        serde_json::from_str(include_str!(
            "../../../tests/fixtures/journalJsonNumbers/cases.json"
        )).unwrap()
    }

    fn fbaDecodeHex(sHex: &str) -> Vec<u8> {
        assert_eq!(sHex.len() % 2, 0);
        (0..sHex.len()).step_by(2)
            .map(|iIndex| u8::from_str_radix(&sHex[iIndex..iIndex + 2], 16).unwrap()).collect()
    }

    fn fnRequireExpectedValue(jsonActual: &DecodedJournalValue, jsonExpected: &serde_json::Value) {
        match jsonActual {
            DecodedJournalValue::Integer(iValue) => {
                assert_eq!(jsonExpected["sKind"], "Integer");
                assert_eq!(iValue.fsBorrowCanonicalDecimal(), jsonExpected["sDecimal"].as_str().unwrap());
            }
            DecodedJournalValue::Float(dValue) => {
                assert_eq!(jsonExpected["sKind"], "Float");
                let iExpected = u64::from_str_radix(jsonExpected["sBitsHex"].as_str().unwrap(), 16).unwrap();
                assert_eq!(dValue.to_bits(), iExpected);
            }
            _ => panic!("the number codec must return an existing integer or float variant"),
        }
    }

    #[test]
    fn fnDecodeIndependentNumbersWithoutLosingIntegerIdentityOrFloatBits() {
        let jsonCases = fjsonReadLiteralCases();
        for jsonCase in jsonCases["listAccepted"].as_array().unwrap() {
            let recordPolicy = JournalIntegerDigitPolicy::frecordCreate(
                usize::try_from(jsonCase["iMaximumDigits"].as_u64().unwrap()).unwrap(),
            ).unwrap();
            let baInput = fbaDecodeHex(jsonCase["sRawHex"].as_str().unwrap());
            let jsonDecoded = fjsonDecodeJournalJsonNumber(&baInput, recordPolicy).unwrap();
            fnRequireExpectedValue(&jsonDecoded, &jsonCase["dictExpected"]);
        }
    }

    #[test]
    fn fnPreserveTypedRefusalsAndIntegerPolicyPriority() {
        let jsonCases = fjsonReadLiteralCases();
        for jsonCase in jsonCases["listRefused"].as_array().unwrap() {
            let recordPolicy = JournalIntegerDigitPolicy::frecordCreate(
                usize::try_from(jsonCase["iMaximumDigits"].as_u64().unwrap()).unwrap(),
            ).unwrap();
            let baInput = fbaDecodeHex(jsonCase["sRawHex"].as_str().unwrap());
            let errorDecode = match fjsonDecodeJournalJsonNumber(&baInput, recordPolicy) {
                Err(errorDecode) => errorDecode,
                Ok(_) => panic!("a refused independent number case was accepted"),
            };
            assert_eq!(errorDecode.recordProblem.fsReadName(), jsonCase["sExpectedProblem"].as_str().unwrap());
            assert!(errorDecode.iByteOffset <= baInput.len());
        }
    }

    #[test]
    fn fnReturnTheByteEndOfOneNumberWithoutConsumingItsInvalidSuffix() {
        let jsonCases = fjsonReadLiteralCases();
        for jsonCase in jsonCases["listPrefixes"].as_array().unwrap() {
            let recordPolicy = JournalIntegerDigitPolicy::frecordCreate(
                usize::try_from(jsonCase["iMaximumDigits"].as_u64().unwrap()).unwrap(),
            ).unwrap();
            let baInput = fbaDecodeHex(jsonCase["sSourceHex"].as_str().unwrap());
            let sInput = std::str::from_utf8(&baInput).unwrap();
            let iStart = usize::try_from(jsonCase["iStartByteOffset"].as_u64().unwrap()).unwrap();
            let recordNumber = frecordScanJournalJsonNumber(sInput, iStart, recordPolicy).unwrap();
            assert_eq!(recordNumber.iNextByteOffset,
                usize::try_from(jsonCase["iExpectedNextByteOffset"].as_u64().unwrap()).unwrap());
            fnRequireExpectedValue(&recordNumber.jsonValue, &jsonCase["dictExpected"]);
        }
    }

    #[test]
    fn fnRequireAnExplicitSupportedIntegerPolicy() {
        let jsonCases = fjsonReadLiteralCases();
        for jsonCase in jsonCases["listPolicies"].as_array().unwrap() {
            let iMaximum = usize::try_from(jsonCase["iMaximumDigits"].as_u64().unwrap()).unwrap();
            let recordPolicyResult = JournalIntegerDigitPolicy::frecordCreate(iMaximum);
            assert_eq!(recordPolicyResult.is_ok(), jsonCase["bConstructorAccepted"].as_bool().unwrap());
            if let Ok(recordPolicy) = recordPolicyResult { assert_eq!(recordPolicy.fiReadMaximumDigits(), iMaximum); }
        }
    }

    #[test]
    fn fnRefuseOffsetsInsideUtf8AndDistinguishEndOfInput() {
        let recordPolicy = JournalIntegerDigitPolicy::frecordCreate(0).unwrap();
        for iStart in [1, 5] {
            assert!(matches!(frecordScanJournalJsonNumber("é42", iStart, recordPolicy),
                Err(JournalNumberDecodeError { recordProblem: JournalNumberProblem::InvalidStartOffset, .. })));
        }
        assert!(matches!(frecordScanJournalJsonNumber("é42", 4, recordPolicy),
            Err(JournalNumberDecodeError { recordProblem: JournalNumberProblem::ExpectedNumber, .. })));
        let errorDecode = match fjsonDecodeJournalJsonNumber(b"  1.0e-", recordPolicy) {
            Err(errorDecode) => errorDecode,
            Ok(_) => panic!("an incomplete exponent must remain trailing data"),
        };
        assert_eq!(errorDecode.recordProblem, JournalNumberProblem::TrailingData);
        assert_eq!(errorDecode.iByteOffset, 5);
    }
}
