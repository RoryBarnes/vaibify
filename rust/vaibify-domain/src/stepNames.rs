//! Validation and slug derivation for ordinary Python-string step names.
#![forbid(unsafe_code)]

use alloc::string::String;
use crate::operationJournal::PythonString;

const S_EMPTY_NAME: &str = "The step name must not be empty";
const S_LONG_NAME: &str = "Step names are limited to 100 characters";
const S_BAD_ALPHABET: &str = "Step names may contain only letters, digits, spaces, and hyphens — the name becomes the step's directory name";
const S_NO_LETTER_OR_DIGIT: &str = "Step names need at least one letter or digit";

fn fbIsPythonNameWhitespace(iCodepoint: u32) -> bool {
    matches!(iCodepoint, 0x9..=0xd | 0x1c..=0x20 | 0x85 | 0xa0 | 0x1680
        | 0x2000..=0x200a | 0x2028 | 0x2029 | 0x202f | 0x205f | 0x3000)
}

fn fbIsAsciiLetterOrDigit(iCodepoint: u32) -> bool {
    matches!(iCodepoint, 0x30..=0x39 | 0x41..=0x5a | 0x61..=0x7a)
}

pub fn fsValidateStepName(sName: &PythonString) -> Result<String, String> {
    let listCodepoints = sName.flistBorrowCodepoints();
    let iStart = listCodepoints.iter().position(
        |iCodepoint| !fbIsPythonNameWhitespace(*iCodepoint),
    ).unwrap_or(listCodepoints.len());
    let iEnd = listCodepoints.iter().rposition(
        |iCodepoint| !fbIsPythonNameWhitespace(*iCodepoint),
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

pub fn ftValidateStepNameAndCreateSlug(sName: &PythonString) -> Result<(String, String), String> {
    let sTrimmed = fsValidateStepName(sName)?;
    let mut sSlug = String::new();
    let mut bStartOfWord = true;
    for iByte in sTrimmed.bytes() {
        if iByte == b' ' {
            bStartOfWord = true;
            continue;
        }
        sSlug.push(char::from(if bStartOfWord { iByte.to_ascii_uppercase() } else { iByte }));
        bStartOfWord = false;
    }
    Ok((sTrimmed, sSlug))
}
