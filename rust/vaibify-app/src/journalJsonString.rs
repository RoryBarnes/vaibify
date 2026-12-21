//! Raw JSON string tokens and complete literals; no whole-journal parser or IO.
#![forbid(unsafe_code)]

use std::error::Error;
use std::fmt;
use vaibify_domain::operationJournal::PythonString;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum JournalStringProblem {
    InvalidUtf8,
    InvalidStartOffset,
    NotQuotedString,
    Unterminated,
    InvalidEscape,
    InvalidUnicodeEscape,
    UnescapedControl,
    TrailingData,
    InvalidDecodedCodepoint,
}

impl JournalStringProblem {
    pub fn fsReadName(self) -> &'static str {
        match self {
            Self::InvalidUtf8 => "InvalidUtf8",
            Self::InvalidStartOffset => "InvalidStartOffset",
            Self::NotQuotedString => "NotQuotedString",
            Self::Unterminated => "Unterminated",
            Self::InvalidEscape => "InvalidEscape",
            Self::InvalidUnicodeEscape => "InvalidUnicodeEscape",
            Self::UnescapedControl => "UnescapedControl",
            Self::TrailingData => "TrailingData",
            Self::InvalidDecodedCodepoint => "InvalidDecodedCodepoint",
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct JournalStringDecodeError {
    pub recordProblem: JournalStringProblem,
    pub iByteOffset: usize,
}

impl fmt::Display for JournalStringDecodeError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(formatter, "journal JSON string {} at byte {}",
            self.recordProblem.fsReadName(), self.iByteOffset)
    }
}

impl Error for JournalStringDecodeError {}

pub struct JournalStringToken {
    pub sValue: PythonString,
    pub iNextByteOffset: usize,
}

fn foptionaliReadHexQuad(baDigits: &[u8]) -> Option<u32> {
    if baDigits.len() != 4 { return None; }
    let mut iValue = 0;
    for &iByte in baDigits {
        let iDigit = match iByte {
            b'0'..=b'9' => u32::from(iByte - b'0'),
            b'a'..=b'f' => u32::from(iByte - b'a') + 10,
            b'A'..=b'F' => u32::from(iByte - b'A') + 10,
            _ => return None,
        };
        iValue = iValue * 16 + iDigit;
    }
    Some(iValue)
}

/// Validated Python text projected to Rust UTF8, with raw surrogate positions retained.
/// Escaped surrogate pairs still belong to the shared JSON lexer, not this projection.
pub(crate) struct JournalJsonText {
    sUtf8: String,
    listRawSurrogates: Vec<(usize, u32)>,
}

impl JournalJsonText {
    pub(crate) fn frecordCreateFromCodepoints(sInput: &PythonString) -> Self {
        let mut sUtf8 = String::new();
        let mut listRawSurrogates = Vec::new();
        for &iCodepoint in sInput.flistBorrowCodepoints() {
            if (0xd800..=0xdfff).contains(&iCodepoint) {
                listRawSurrogates.push((sUtf8.len(), iCodepoint));
                sUtf8.push('\u{fffd}');
            } else {
                sUtf8.push(char::from_u32(iCodepoint).expect("validated PythonString codepoint"));
            }
        }
        Self { sUtf8, listRawSurrogates }
    }

    pub(crate) fn fsBorrowUtf8(&self) -> &str { &self.sUtf8 }

    fn foptionaliReadRawSurrogate(&self, iByteOffset: usize) -> Option<u32> {
        self.listRawSurrogates.binary_search_by_key(&iByteOffset, |&(iOffset, _)| iOffset)
            .ok().map(|iIndex| self.listRawSurrogates[iIndex].1)
    }
}

pub(crate) fn frecordScanPythonJsonStringText(
    recordText: &JournalJsonText, iStartByteOffset: usize,
) -> Result<JournalStringToken, JournalStringDecodeError> {
    frecordScanJournalJsonStringSource(recordText.fsBorrowUtf8(), iStartByteOffset, Some(recordText))
}

/// Scan one quoted token at a UTF8 byte boundary, leaving its suffix unread.
pub fn frecordScanJournalJsonString(
    baInput: &[u8], iStartByteOffset: usize,
) -> Result<JournalStringToken, JournalStringDecodeError> {
    let sInput = std::str::from_utf8(baInput).map_err(|errorUtf8| JournalStringDecodeError {
        recordProblem: JournalStringProblem::InvalidUtf8, iByteOffset: errorUtf8.valid_up_to(),
    })?;
    frecordScanJournalJsonStringText(sInput, iStartByteOffset)
}

/// Reuse the same lexer after a whole document has already passed strict UTF8.
pub fn frecordScanJournalJsonStringText(
    sInput: &str, iStartByteOffset: usize,
) -> Result<JournalStringToken, JournalStringDecodeError> {
    frecordScanJournalJsonStringSource(sInput, iStartByteOffset, None)
}

fn frecordScanJournalJsonStringSource(
    sInput: &str, iStartByteOffset: usize, optionalrecordText: Option<&JournalJsonText>,
) -> Result<JournalStringToken, JournalStringDecodeError> {
    let sText = sInput.get(iStartByteOffset..).ok_or(JournalStringDecodeError {
        recordProblem: JournalStringProblem::InvalidStartOffset, iByteOffset: iStartByteOffset,
    })?;
    let ferrorAt = |recordProblem, iOffset| JournalStringDecodeError {
        recordProblem, iByteOffset: iStartByteOffset + iOffset,
    };
    if !sText.starts_with('"') {
        return Err(ferrorAt(JournalStringProblem::NotQuotedString, 0));
    }
    let baText = sText.as_bytes();
    let mut listCodepoints = Vec::new();
    let mut iIndex = 1;
    while iIndex < baText.len() {
        let iByte = baText[iIndex];
        if iByte == b'"' {
            let sValue = PythonString::fsCreateFromCodepoints(listCodepoints).map_err(
                |_| ferrorAt(JournalStringProblem::InvalidDecodedCodepoint, iIndex),
            )?;
            return Ok(JournalStringToken {
                sValue, iNextByteOffset: iStartByteOffset + iIndex + 1,
            });
        }
        if iByte < 32 {
            return Err(ferrorAt(JournalStringProblem::UnescapedControl, iIndex));
        }
        if iByte != b'\\' {
            let sCharacter = sText[iIndex..].chars().next()
                .ok_or_else(|| ferrorAt(JournalStringProblem::Unterminated, iIndex))?;
            let iCodepoint = optionalrecordText.and_then(|recordText| {
                recordText.foptionaliReadRawSurrogate(iStartByteOffset + iIndex)
            }).unwrap_or_else(|| u32::from(sCharacter));
            listCodepoints.push(iCodepoint);
            iIndex += sCharacter.len_utf8();
            continue;
        }
        let &iEscape = baText.get(iIndex + 1)
            .ok_or_else(|| ferrorAt(JournalStringProblem::Unterminated, iIndex))?;
        if iEscape == b'u' {
            let mut iCodepoint = foptionaliReadHexQuad(
                baText.get(iIndex + 2..iIndex + 6).unwrap_or(&[]),
            ).ok_or_else(|| ferrorAt(JournalStringProblem::InvalidUnicodeEscape, iIndex))?;
            iIndex += 6;
            if (0xd800..=0xdbff).contains(&iCodepoint)
                && baText.get(iIndex..iIndex + 2) == Some(b"\\u".as_slice())
            {
                if let Some(iLow) = foptionaliReadHexQuad(
                    baText.get(iIndex + 2..iIndex + 6).unwrap_or(&[]),
                ) {
                    if (0xdc00..=0xdfff).contains(&iLow) {
                        iCodepoint = 0x10000 + ((iCodepoint - 0xd800) << 10) + iLow - 0xdc00;
                        iIndex += 6;
                    }
                }
            }
            listCodepoints.push(iCodepoint);
            continue;
        }
        let iCodepoint = match iEscape {
            b'"' => 34, b'\\' => 92, b'/' => 47,
            b'b' => 8, b'f' => 12, b'n' => 10, b'r' => 13, b't' => 9,
            _ => return Err(ferrorAt(JournalStringProblem::InvalidEscape, iIndex)),
        };
        listCodepoints.push(iCodepoint);
        iIndex += 2;
    }
    Err(ferrorAt(JournalStringProblem::Unterminated, iIndex))
}

/// Decode one complete quoted literal, accepting only JSON whitespace outside it.
pub fn fsDecodeJournalJsonString(baInput: &[u8]) -> Result<PythonString, JournalStringDecodeError> {
    let iStartByteOffset = baInput.iter().position(
        |&iByte| !matches!(iByte, b' ' | b'\t' | b'\r' | b'\n'),
    ).unwrap_or(baInput.len());
    let recordString = frecordScanJournalJsonString(baInput, iStartByteOffset)?;
    if let Some(iTrailing) = baInput[recordString.iNextByteOffset..].iter().position(
        |&iByte| !matches!(iByte, b' ' | b'\t' | b'\r' | b'\n'),
    ) {
        return Err(JournalStringDecodeError {
            recordProblem: JournalStringProblem::TrailingData,
            iByteOffset: recordString.iNextByteOffset + iTrailing,
        });
    }
    Ok(recordString.sValue)
}

/// Python ensure_ascii string bytes; no whole-payload formatting or sorting.
pub fn fbaEncodeJournalJsonString(sValue: &PythonString) -> Vec<u8> {
    let mut baOutput = vec![b'"'];
    for &iCodepoint in sValue.flistBorrowCodepoints() {
        match iCodepoint {
            8 => baOutput.extend_from_slice(b"\\b"),
            9 => baOutput.extend_from_slice(b"\\t"),
            10 => baOutput.extend_from_slice(b"\\n"),
            12 => baOutput.extend_from_slice(b"\\f"),
            13 => baOutput.extend_from_slice(b"\\r"),
            34 => baOutput.extend_from_slice(b"\\\""),
            92 => baOutput.extend_from_slice(b"\\\\"),
            0x20..=0x7e => baOutput.push(iCodepoint as u8),
            0..=0xffff => baOutput.extend_from_slice(format!("\\u{iCodepoint:04x}").as_bytes()),
            _ => {
                let iHigh = 0xd800 + ((iCodepoint - 0x10000) >> 10);
                let iLow = 0xdc00 + ((iCodepoint - 0x10000) & 0x3ff);
                baOutput.extend_from_slice(format!("\\u{iHigh:04x}\\u{iLow:04x}").as_bytes());
            }
        }
    }
    baOutput.push(b'"');
    baOutput
}

#[cfg(test)]
mod tests {
    use super::*;
    use vaibify_domain::operationJournal::{
        fjournalValidateDecodedJournal, DecodedJournalObject, DecodedJournalValue, JournalInteger,
    };

    fn fjsonReadLiteralCases() -> serde_json::Value {
        // Test data contains ASCII hex/codepoints; serde does not parse journal input.
        serde_json::from_str(include_str!(
            "../../../tests/fixtures/journalJsonStrings/cases.json"
        )).unwrap()
    }

    fn fbaDecodeHex(sHex: &str) -> Vec<u8> {
        assert_eq!(sHex.len() % 2, 0);
        (0..sHex.len()).step_by(2)
            .map(|iIndex| u8::from_str_radix(&sHex[iIndex..iIndex + 2], 16).unwrap()).collect()
    }

    fn flistReadCodepoints(jsonValue: &serde_json::Value) -> Vec<u32> {
        jsonValue.as_array().unwrap().iter()
            .map(|jsonCodepoint| u32::try_from(jsonCodepoint.as_u64().unwrap()).unwrap()).collect()
    }

    #[test]
    fn fnDecodeTheIndependentlyExpectedStringLiterals() {
        let jsonCases = fjsonReadLiteralCases();
        for jsonCase in jsonCases["listAccepted"].as_array().unwrap() {
            let baInput = fbaDecodeHex(jsonCase["sRawHex"].as_str().unwrap());
            let sDecoded = fsDecodeJournalJsonString(&baInput).unwrap();
            let listExpected = flistReadCodepoints(&jsonCase["listExpectedCodepoints"]);
            assert_eq!(sDecoded.flistBorrowCodepoints(), listExpected.as_slice());
            assert_eq!(fbaEncodeJournalJsonString(&sDecoded), fbaDecodeHex(jsonCase["sCanonicalJsonHex"].as_str().unwrap()));
        }
    }

    #[test]
    fn fnEncodePythonCodepointsWithoutAssumingUniversalRoundtripIdentity() {
        let jsonCases = fjsonReadLiteralCases();
        for jsonCase in jsonCases["listEncoding"].as_array().unwrap() {
            let sInput = PythonString::fsCreateFromCodepoints(flistReadCodepoints(&jsonCase["listInputCodepoints"])).unwrap();
            let baEncoded = fbaEncodeJournalJsonString(&sInput);
            assert_eq!(baEncoded, fbaDecodeHex(jsonCase["sExpectedJsonHex"].as_str().unwrap()));
            let listExpected = flistReadCodepoints(&jsonCase["listExpectedDecodedCodepoints"]);
            assert_eq!(fsDecodeJournalJsonString(&baEncoded).unwrap().flistBorrowCodepoints(), listExpected.as_slice());
        }
    }

    #[test]
    fn fnRefuseInvalidUtf8AndIncompleteOrNonStringTokens() {
        let jsonCases = fjsonReadLiteralCases();
        for jsonCase in jsonCases["listRefused"].as_array().unwrap() {
            let baInput = fbaDecodeHex(jsonCase["sRawHex"].as_str().unwrap());
            let errorDecode = fsDecodeJournalJsonString(&baInput).unwrap_err();
            assert_eq!(errorDecode.recordProblem.fsReadName(), jsonCase["sExpectedLeafProblem"].as_str().unwrap());
            assert!(errorDecode.iByteOffset <= baInput.len());
        }
        assert_eq!(fsDecodeJournalJsonString("\"é\"x".as_bytes()).unwrap_err().iByteOffset, 4);
        assert_eq!(fsDecodeJournalJsonString(b"  \"\" x").unwrap_err().iByteOffset, 5);
    }

    #[test]
    fn fnUseDecodedNamesWithTheExistingJournalValidator() {
        let mut dictPayload = DecodedJournalObject::fdictCreateEmpty();
        dictPayload.fnInsertDecoded(fsDecodeJournalJsonString(br#""iSchemaVersion""#).unwrap(),
            DecodedJournalValue::Integer(JournalInteger::fiCreateFromDecimal("1").unwrap()));
        dictPayload.fnInsertDecoded(fsDecodeJournalJsonString(br#""dictOperations""#).unwrap(),
            DecodedJournalValue::Object(DecodedJournalObject::fdictCreateEmpty()));
        assert!(fjournalValidateDecodedJournal(&DecodedJournalValue::Object(dictPayload)).is_ok());
    }

    #[test]
    fn fnReuseOrderedDuplicateReplacementAfterEscapedKeyDecoding() {
        let mut dictPayload = DecodedJournalObject::fdictCreateEmpty();
        for (baKey, sInteger) in [(br#""k""#.as_slice(), "0"),
            (br#""other""#.as_slice(), "2"), (br#""\u006b""#.as_slice(), "1")]
        {
            dictPayload.fnInsertDecoded(fsDecodeJournalJsonString(baKey).unwrap(),
                DecodedJournalValue::Integer(JournalInteger::fiCreateFromDecimal(sInteger).unwrap()));
        }
        assert_eq!(dictPayload.flistBorrowEntries().len(), 2);
        assert!(dictPayload.flistBorrowEntries()[0].0.fbEqualsUnicode("k"));
        assert!(dictPayload.flistBorrowEntries()[1].0.fbEqualsUnicode("other"));
        match dictPayload.foptionaljsonFind("k") {
            Some(DecodedJournalValue::Integer(iValue)) => assert_eq!(iValue.fsBorrowCanonicalDecimal(), "1"),
            _ => panic!("the existing ordered object must keep the last duplicate value"),
        }
    }
    #[test]
    fn fnScanIndependentStringTokensWithConsumedByteOffsets() {
        let jsonCases = fjsonReadLiteralCases();
        for jsonCase in jsonCases["listPrefixes"].as_array().unwrap() {
            let baInput = fbaDecodeHex(jsonCase["sSourceHex"].as_str().unwrap());
            let iStart = usize::try_from(jsonCase["iStartByteOffset"].as_u64().unwrap()).unwrap();
            let recordString = frecordScanJournalJsonString(&baInput, iStart).unwrap();
            assert_eq!(recordString.iNextByteOffset,
                usize::try_from(jsonCase["iExpectedNextByteOffset"].as_u64().unwrap()).unwrap());
            let listExpected = flistReadCodepoints(&jsonCase["listExpectedCodepoints"]);
            assert_eq!(recordString.sValue.flistBorrowCodepoints(), listExpected.as_slice());
        }
    }

    #[test]
    fn fnRefuseInvalidUtf8BeforeOffsetsAndRequireAnExplicitQuotedStart() {
        let jsonCases = fjsonReadLiteralCases();
        for jsonCase in jsonCases["listPrefixRefused"].as_array().unwrap() {
            let baInput = fbaDecodeHex(jsonCase["sSourceHex"].as_str().unwrap());
            let iStart = usize::try_from(jsonCase["iStartByteOffset"].as_u64().unwrap()).unwrap();
            let errorDecode = match frecordScanJournalJsonString(&baInput, iStart) {
                Err(errorDecode) => errorDecode,
                Ok(_) => panic!("a refused independent prefix case was accepted"),
            };
            assert_eq!(errorDecode.recordProblem.fsReadName(), jsonCase["sExpectedProblem"].as_str().unwrap());
            if let Some(iExpected) = jsonCase.get("iExpectedErrorByteOffset").and_then(|jsonValue| jsonValue.as_u64()) {
                assert_eq!(errorDecode.iByteOffset, usize::try_from(iExpected).unwrap());
            }
        }
    }

}
