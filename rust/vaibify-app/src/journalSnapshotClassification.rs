//! Pure classification of byte-bounded journal captures.
#![forbid(unsafe_code)]

use crate::journalJsonNumber::{JournalIntegerDigitPolicy, JournalNumberProblem};
use crate::journalJsonString::JournalStringProblem;
use crate::journalJsonValue::{
    fjsonDecodeJournalJsonValue, JournalJsonDecodeError, JournalJsonProblem,
};
use crate::journalReadBoundary::CapturedJournalBytes;
use vaibify_domain::operationJournal::{
    fjournalValidateDecodedJournal, DecodedJournalObject, DecodedJournalValue,
    JournalReadRefusal, PythonString,
};
use vaibify_runtime::journalBridge::fsComputeJournalBytesSha256;

/// Caller records its diagnostic reference. No profile is a runtime default.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum JournalJsonDiagnosticProfile {
    Cpython39To310,
    Cpython311To312,
    Cpython313Plus,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum JournalSnapshotRuntimeFailure {
    RuntimeError,
    RecursionError,
    UnmappedLexicalError(JournalJsonDecodeError),
    InvalidDomainProjection,
}

pub enum JournalCaptureOutcome {
    Valid(DecodedJournalObject),
    DomainRefusal(JournalReadRefusal),
    MalformedJson(PythonString),
    RuntimeUnresolved(JournalSnapshotRuntimeFailure),
}

/// Owns the exact capture and its computed hash, never reserialized bytes.
pub struct ClassifiedJournalCapture {
    recordBytes: CapturedJournalBytes,
    sRawSha256: String,
    recordOutcome: JournalCaptureOutcome,
}

impl ClassifiedJournalCapture {
    pub fn fbaBorrowCapturedBytes(&self) -> &[u8] {
        self.recordBytes.fbaBorrowBytes()
    }

    pub fn fsBorrowRawSha256(&self) -> &str {
        &self.sRawSha256
    }

    pub fn frecordBorrowOutcome(&self) -> &JournalCaptureOutcome {
        &self.recordOutcome
    }

    pub fn foptionalsReadState(&self) -> Option<&'static str> {
        match &self.recordOutcome {
            JournalCaptureOutcome::Valid(_) => Some("valid"),
            JournalCaptureOutcome::DomainRefusal(errorRead) => Some(errorRead.fsReadState()),
            JournalCaptureOutcome::MalformedJson(_) => Some("malformed"),
            JournalCaptureOutcome::RuntimeUnresolved(_) => None,
        }
    }

    pub fn foptionalsDescribe(&self) -> Option<PythonString> {
        match &self.recordOutcome {
            JournalCaptureOutcome::Valid(_) => Some(PythonString::fsCreateFromUnicode("")),
            JournalCaptureOutcome::DomainRefusal(errorRead) => Some(errorRead.fsDescribe()),
            JournalCaptureOutcome::MalformedJson(sDetail) => Some(sDetail.clone()),
            JournalCaptureOutcome::RuntimeUnresolved(_) => None,
        }
    }

    /// Runtime failures have no Python-compatible snapshot tuple or digest result.
    pub fn foptionalsReadSnapshotSha256(&self) -> Option<&str> {
        match &self.recordOutcome {
            JournalCaptureOutcome::RuntimeUnresolved(_) => None,
            _ => Some(&self.sRawSha256),
        }
    }

    pub fn foptionaldictCreateOutcomeOperations(&self) -> Option<DecodedJournalObject> {
        match &self.recordOutcome {
            JournalCaptureOutcome::Valid(dictOperations) => Some(dictOperations.clone()),
            JournalCaptureOutcome::DomainRefusal(_) | JournalCaptureOutcome::MalformedJson(_) => {
                Some(DecodedJournalObject::fdictCreateEmpty())
            }
            JournalCaptureOutcome::RuntimeUnresolved(_) => None,
        }
    }
}

fn frecordBindCapturedOutcome(
    recordBytes: CapturedJournalBytes, recordOutcome: JournalCaptureOutcome,
) -> ClassifiedJournalCapture {
    let sRawSha256 = fsComputeJournalBytesSha256(recordBytes.fbaBorrowBytes());
    ClassifiedJournalCapture { recordBytes, sRawSha256, recordOutcome }
}

/// Record a caller-observed runtime failure without converting it to malformed.
pub fn frecordKeepJournalRuntimeFailure(
    recordBytes: CapturedJournalBytes, errorFailure: JournalSnapshotRuntimeFailure,
) -> ClassifiedJournalCapture {
    frecordBindCapturedOutcome(recordBytes, JournalCaptureOutcome::RuntimeUnresolved(errorFailure))
}

fn fsDescribeUtf8Failure(baInput: &[u8], errorUtf8: std::str::Utf8Error) -> String {
    let iStart = errorUtf8.valid_up_to();
    let iLength = errorUtf8.error_len().unwrap_or(baInput.len() - iStart);
    let sReason = if errorUtf8.error_len().is_none() {
        "unexpected end of data"
    } else if !(0xc2..=0xf4).contains(&baInput[iStart]) {
        "invalid start byte"
    } else {
        "invalid continuation byte"
    };
    if iLength == 1 {
        format!("'utf-8' codec can't decode byte 0x{:02x} in position {iStart}: {sReason}", baInput[iStart])
    } else {
        format!("'utf-8' codec can't decode bytes in position {iStart}-{}: {sReason}", iStart + iLength - 1)
    }
}

fn foptionaliFindUnterminatedStringStart(sInput: &str) -> Option<usize> {
    let baInput = sInput.as_bytes();
    let mut optionaliStart = None;
    let mut iIndex = 0;
    while iIndex < baInput.len() {
        if optionaliStart.is_some() && baInput[iIndex] == b'\\' {
            iIndex += 2;
            continue;
        }
        if baInput[iIndex] == b'"' {
            optionaliStart = if optionaliStart.is_some() { None } else { Some(iIndex) };
        }
        iIndex += 1;
    }
    optionaliStart
}

fn fsDescribeJsonPosition(sInput: &str, sMessage: &str, iByteOffset: usize) -> String {
    let sPrefix = &sInput[..iByteOffset];
    let iPosition = sPrefix.chars().count();
    let iLine = sPrefix.bytes().filter(|&iByte| iByte == b'\n').count() + 1;
    let iColumn = sPrefix.rsplit('\n').next().unwrap_or("").chars().count() + 1;
    format!("{sMessage}: line {iLine} column {iColumn} (char {iPosition})")
}

fn ftReadLexicalDiagnostic(
    sInput: &str, errorDecode: JournalJsonDecodeError,
    recordProfile: JournalJsonDiagnosticProfile,
) -> Result<(&'static str, usize), JournalSnapshotRuntimeFailure> {
    let iOffset = errorDecode.iByteOffset;
    if !sInput.is_char_boundary(iOffset) {
        return Err(JournalSnapshotRuntimeFailure::UnmappedLexicalError(errorDecode));
    }
    let baInput = sInput.as_bytes();
    let optionaliPrevious = baInput[..iOffset].iter().rposition(
        |&iByte| !matches!(iByte, b' ' | b'\t' | b'\r' | b'\n'),
    );
    if recordProfile == JournalJsonDiagnosticProfile::Cpython313Plus
        && optionaliPrevious.is_some_and(|iPrevious| baInput[iPrevious] == b',')
    {
        match (errorDecode.recordProblem, baInput.get(iOffset)) {
            (JournalJsonProblem::ExpectedValue, Some(b']')) => {
                return Ok(("Illegal trailing comma before end of array", optionaliPrevious.unwrap()));
            }
            (JournalJsonProblem::ExpectedObjectKey, Some(b'}')) => {
                return Ok(("Illegal trailing comma before end of object", optionaliPrevious.unwrap()));
            }
            _ => {}
        }
    }
    let sMessage = match errorDecode.recordProblem {
        JournalJsonProblem::ExpectedValue
            | JournalJsonProblem::Number(JournalNumberProblem::ExpectedNumber) => "Expecting value",
        JournalJsonProblem::ExpectedObjectKey => "Expecting property name enclosed in double quotes",
        JournalJsonProblem::ExpectedColon => "Expecting ':' delimiter",
        JournalJsonProblem::ExpectedArrayDelimiter | JournalJsonProblem::ExpectedObjectDelimiter => {
            "Expecting ',' delimiter"
        }
        JournalJsonProblem::TrailingData => "Extra data",
        JournalJsonProblem::String(JournalStringProblem::UnescapedControl) => "Invalid control character at",
        JournalJsonProblem::String(JournalStringProblem::InvalidEscape) => "Invalid \\escape",
        JournalJsonProblem::String(JournalStringProblem::InvalidUnicodeEscape) => {
            return Ok(("Invalid \\uXXXX escape", iOffset + 1));
        }
        JournalJsonProblem::String(JournalStringProblem::Unterminated) => {
            let iStart = foptionaliFindUnterminatedStringStart(sInput).ok_or(
                JournalSnapshotRuntimeFailure::UnmappedLexicalError(errorDecode),
            )?;
            return Ok(("Unterminated string starting at", iStart));
        }
        _ => return Err(JournalSnapshotRuntimeFailure::UnmappedLexicalError(errorDecode)),
    };
    Ok((sMessage, iOffset))
}

fn fsDescribeLexicalFailure(
    baInput: &[u8], errorDecode: JournalJsonDecodeError,
    recordPolicy: JournalIntegerDigitPolicy, recordProfile: JournalJsonDiagnosticProfile,
) -> Result<String, JournalSnapshotRuntimeFailure> {
    let sInput = match std::str::from_utf8(baInput) {
        Ok(sInput) => sInput,
        Err(errorUtf8) => return Ok(format!("journal is not valid JSON: {}", fsDescribeUtf8Failure(baInput, errorUtf8))),
    };
    if sInput.starts_with('\u{feff}') {
        return Ok(format!("journal is not valid JSON: {}", fsDescribeJsonPosition(
            sInput, "Unexpected UTF-8 BOM (decode using utf-8-sig)", 0,
        )));
    }
    if errorDecode.recordProblem == JournalJsonProblem::Number(JournalNumberProblem::IntegerDigitLimitExceeded) {
        let sDigits = sInput[errorDecode.iByteOffset..].trim_start_matches('-');
        let iDigits = sDigits.bytes().take_while(u8::is_ascii_digit).count();
        let sLimitUnit = if recordProfile == JournalJsonDiagnosticProfile::Cpython39To310 {
            ""
        } else {
            " digits"
        };
        return Ok(format!("journal is not valid JSON: Exceeds the limit ({}{sLimitUnit}) for integer string conversion: value has {iDigits} digits; use sys.set_int_max_str_digits() to increase the limit", recordPolicy.fiReadMaximumDigits()));
    }
    let (sMessage, iOffset) = ftReadLexicalDiagnostic(sInput, errorDecode, recordProfile)?;
    Ok(format!("journal is not valid JSON: {}", fsDescribeJsonPosition(sInput, sMessage, iOffset)))
}

fn frecordClassifyDecodedValue(jsonPayload: &DecodedJournalValue) -> JournalCaptureOutcome {
    match fjournalValidateDecodedJournal(jsonPayload) {
        Err(errorRead) => JournalCaptureOutcome::DomainRefusal(errorRead),
        Ok(_) => {
            if let DecodedJournalValue::Object(dictPayload) = jsonPayload {
                if let Some(DecodedJournalValue::Object(dictOperations)) = dictPayload.foptionaljsonFind("dictOperations") {
                    return JournalCaptureOutcome::Valid(dictOperations.clone());
                }
            }
            JournalCaptureOutcome::RuntimeUnresolved(JournalSnapshotRuntimeFailure::InvalidDomainProjection)
        }
    }
}

/// Validate syntax and schema at any depth that fits the capture.
/// Diagnostic profiles select error wording without imposing a Python stack limit.
pub fn frecordClassifyCapturedJournal(
    recordBytes: CapturedJournalBytes, recordPolicy: JournalIntegerDigitPolicy,
    recordProfile: JournalJsonDiagnosticProfile,
) -> ClassifiedJournalCapture {
    let recordOutcome = match fjsonDecodeJournalJsonValue(recordBytes.fbaBorrowBytes(), recordPolicy) {
        Ok(jsonPayload) => frecordClassifyDecodedValue(&jsonPayload),
        Err(errorDecode) => match fsDescribeLexicalFailure(
            recordBytes.fbaBorrowBytes(), errorDecode, recordPolicy, recordProfile,
        ) {
            Ok(sDetail) => JournalCaptureOutcome::MalformedJson(PythonString::fsCreateFromUnicode(&sDetail)),
            Err(errorFailure) => JournalCaptureOutcome::RuntimeUnresolved(errorFailure),
        },
    };
    frecordBindCapturedOutcome(recordBytes, recordOutcome)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::journalJsonEncoding::fbaEncodeJournalJsonValue;
    use serde_json::Value;

    fn fbaDecodeHex(sHex: &str) -> Vec<u8> {
        assert_eq!(sHex.len() % 2, 0);
        (0..sHex.len()).step_by(2)
            .map(|iIndex| u8::from_str_radix(&sHex[iIndex..iIndex + 2], 16).unwrap()).collect()
    }

    fn fjsonReadCorpus() -> Value {
        serde_json::from_str(include_str!(
            "../../../tests/fixtures/journalSnapshotClassification/cases.json"
        )).unwrap()
    }

    #[test]
    fn fnMatchSharedRawCaptureOutcomesAndExactDiagnostics() {
        for jsonCase in fjsonReadCorpus()["listCases"].as_array().unwrap() {
            let baRaw = fbaDecodeHex(jsonCase["sRawHex"].as_str().unwrap());
            let recordPolicy = JournalIntegerDigitPolicy::frecordCreate(
                jsonCase["iIntegerDigitPolicy"].as_u64().unwrap() as usize,
            ).unwrap();
            for (sKey, recordProfile) in [("listDetail313Plus", JournalJsonDiagnosticProfile::Cpython313Plus),
                ("listDetail311To312", JournalJsonDiagnosticProfile::Cpython311To312),
                ("listDetail39To310", JournalJsonDiagnosticProfile::Cpython39To310)]
            {
                let recordSnapshot = frecordClassifyCapturedJournal(
                    CapturedJournalBytes::frecordCapture(baRaw.clone()).unwrap(), recordPolicy, recordProfile,
                );
                assert_eq!(recordSnapshot.fbaBorrowCapturedBytes(), baRaw);
                assert_eq!(recordSnapshot.foptionalsReadSnapshotSha256(), jsonCase["sRawSha256"].as_str());
                assert_eq!(recordSnapshot.foptionalsReadState(), jsonCase["sExpectedReadState"].as_str());
                let sExpected = PythonString::fsCreateFromCodepoints(jsonCase[sKey].as_array().unwrap()
                    .iter().map(|jsonPoint| jsonPoint.as_u64().unwrap() as u32).collect()).unwrap();
                assert_eq!(recordSnapshot.foptionalsDescribe(), Some(sExpected), "{}", jsonCase["sName"]);
                let dictOperations = recordSnapshot.foptionaldictCreateOutcomeOperations().unwrap();
                let baActual = fbaEncodeJournalJsonValue(
                    &DecodedJournalValue::Object(dictOperations), recordPolicy,
                ).unwrap();
                assert_eq!(baActual, fbaDecodeHex(jsonCase["sExpectedOperationsCanonicalHex"].as_str().unwrap()));
            }
        }
    }

    #[test]
    fn fnBindDifferentRawRepresentationsToTheirOwnDigests() {
        for jsonPair in fjsonReadCorpus()["listRawDigestRelations"].as_array().unwrap() {
            let mut listDigests = Vec::new();
            for jsonInput in jsonPair["listInputs"].as_array().unwrap() {
                let baRaw = fbaDecodeHex(jsonInput["sRawHex"].as_str().unwrap());
                let recordSnapshot = frecordClassifyCapturedJournal(
                    CapturedJournalBytes::frecordCapture(baRaw).unwrap(),
                    JournalIntegerDigitPolicy::frecordCreate(0).unwrap(),
                    JournalJsonDiagnosticProfile::Cpython313Plus,
                );
                assert_eq!(recordSnapshot.foptionalsReadState(), Some("valid"));
                assert_eq!(recordSnapshot.fsBorrowRawSha256(), jsonInput["sRawSha256"].as_str().unwrap());
                listDigests.push(recordSnapshot.fsBorrowRawSha256().to_owned());
            }
            assert_ne!(listDigests[0], listDigests[1]);
        }
    }

    #[test]
    fn fnKeepRuntimeFailuresDistinctFromMalformedSnapshots() {
        for errorFailure in [JournalSnapshotRuntimeFailure::RecursionError, JournalSnapshotRuntimeFailure::RuntimeError] {
            let recordSnapshot = frecordKeepJournalRuntimeFailure(
                CapturedJournalBytes::frecordCapture(b"{}".to_vec()).unwrap(), errorFailure,
            );
            assert_eq!(recordSnapshot.fbaBorrowCapturedBytes(), b"{}");
            assert_eq!(recordSnapshot.fsBorrowRawSha256(), fsComputeJournalBytesSha256(b"{}"));
            assert_eq!(recordSnapshot.foptionalsReadState(), None);
            assert_eq!(recordSnapshot.foptionalsDescribe(), None);
            assert_eq!(recordSnapshot.foptionalsReadSnapshotSha256(), None);
            assert!(recordSnapshot.foptionaldictCreateOutcomeOperations().is_none());
            assert!(matches!(recordSnapshot.frecordBorrowOutcome(), JournalCaptureOutcome::RuntimeUnresolved(_)));
        }
    }

    #[test]
    fn fnRefuseUnmappedInternalLexicalFailuresAsRuntimeIssues() {
        let errorDecode = JournalJsonDecodeError {
            recordProblem: JournalJsonProblem::Number(JournalNumberProblem::InvalidDecodedFloat),
            iByteOffset: 0,
        };
        assert_eq!(fsDescribeLexicalFailure(b"0", errorDecode,
            JournalIntegerDigitPolicy::frecordCreate(0).unwrap(),
            JournalJsonDiagnosticProfile::Cpython313Plus),
            Err(JournalSnapshotRuntimeFailure::UnmappedLexicalError(errorDecode)));
    }
}
