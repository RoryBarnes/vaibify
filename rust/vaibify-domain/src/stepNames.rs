//! Validation and slug derivation for ordinary Python-string step names.
#![forbid(unsafe_code)]

use alloc::string::String;
use alloc::vec::Vec;
use crate::operationJournal::PythonString;
use crate::pythonWhitespace::fbIsPythonWhitespace;
use crate::unicodeUppercase::LIST_UPPERCASE_MAPPINGS;

pub const T_RAW_SLUG_REFERENCE_PYTHON_VERSION: (u8, u8, u8) = (3, 14, 10);
pub const T_RAW_SLUG_REFERENCE_UNICODE_VERSION: (u8, u8, u8) = (16, 0, 0);

const S_EMPTY_NAME: &str = "The step name must not be empty";
const S_LONG_NAME: &str = "Step names are limited to 100 characters";
const S_BAD_ALPHABET: &str = "Step names may contain only letters, digits, spaces, and hyphens — the name becomes the step's directory name";
const S_NO_LETTER_OR_DIGIT: &str = "Step names need at least one letter or digit";

fn fbIsAsciiLetterOrDigit(iCodepoint: u32) -> bool {
    matches!(iCodepoint, 0x30..=0x39 | 0x41..=0x5a | 0x61..=0x7a)
}

pub fn fsValidateStepName(sName: &PythonString) -> Result<String, String> {
    let listCodepoints = sName.flistBorrowCodepoints();
    let iStart = listCodepoints.iter().position(
        |iCodepoint| !fbIsPythonWhitespace(*iCodepoint),
    ).unwrap_or(listCodepoints.len());
    let iEnd = listCodepoints.iter().rposition(
        |iCodepoint| !fbIsPythonWhitespace(*iCodepoint),
    ).map_or(iStart, |iIndex| iIndex + 1);
    let listTrimmed = &listCodepoints[iStart..iEnd];
    if listTrimmed.is_empty() { return Err(String::from(S_EMPTY_NAME)); }
    if listTrimmed.len() > 100 { return Err(String::from(S_LONG_NAME)); }
    if listTrimmed.iter().any(|iCodepoint| !fbIsAsciiLetterOrDigit(*iCodepoint)
        && !matches!(*iCodepoint, 0x20 | 0x2d)) {
        return Err(String::from(S_BAD_ALPHABET));
    }
    if !listTrimmed.iter().any(|iCodepoint| fbIsAsciiLetterOrDigit(*iCodepoint)) {
        return Err(String::from(S_NO_LETTER_OR_DIGIT));
    }
    Ok(listTrimmed.iter().map(|iCodepoint| char::from(*iCodepoint as u8)).collect())
}

/// Text projection fixed to Python3.14.10 / Unicode16; never a path permission.
pub fn fsCreateRawStepSlug(sName: &PythonString) -> PythonString {
    let mut listSlug = Vec::new();
    let mut bStartOfWord = true;
    for &iCodepoint in sName.flistBorrowCodepoints() {
        if fbIsPythonWhitespace(iCodepoint) {
            bStartOfWord = true;
            continue;
        }
        if bStartOfWord {
            let iUpperCodepoint = match iCodepoint {
                0x019b => 0xa7dc,
                0x0264 => 0xa7cb,
                0x1c8a => 0x1c89,
                0xa7cd => 0xa7cc,
                0xa7db => 0xa7da,
                0x10d70..=0x10d85 => iCodepoint - 0x20,
                _ => iCodepoint,
            };
            if iUpperCodepoint != iCodepoint {
                listSlug.push(iUpperCodepoint);
            } else if let Ok(iMappingIndex) = LIST_UPPERCASE_MAPPINGS.binary_search_by_key(
                &iCodepoint, |tMapping| tMapping.0,
            ) {
                listSlug.extend_from_slice(LIST_UPPERCASE_MAPPINGS[iMappingIndex].1);
            } else {
                listSlug.push(iCodepoint);
            }
        } else {
            listSlug.push(iCodepoint);
        }
        bStartOfWord = false;
    }
    PythonString::fsCreateFromCodepoints(listSlug)
        .expect("validated source codepoints and fixed uppercase mappings remain in range")
}

pub fn ftValidateStepNameAndCreateSlug(sName: &PythonString) -> Result<(String, String), String> {
    let sTrimmed = fsValidateStepName(sName)?;
    let sSlug = fsCreateRawStepSlug(&PythonString::fsCreateFromUnicode(&sTrimmed));
    let sSlug = sSlug.flistBorrowCodepoints().iter().map(|iCodepoint|
        char::from_u32(*iCodepoint).expect("validated ASCII slug remains scalar"),
    ).collect();
    Ok((sTrimmed, sSlug))
}
