//! The fixed Python Host predicate over Latin1-normalized header bytes; no authorization.
#![forbid(unsafe_code)]

use crate::journalJsonNumber::JournalIntegerDigitPolicy;
use vaibify_domain::pythonWhitespace::fbIsPythonWhitespace;

fn fbaTrimHostWhitespace(mut baInput: &[u8]) -> &[u8] {
    while baInput.first().is_some_and(|&iByte| fbIsPythonWhitespace(u32::from(iByte))) {
        baInput = &baInput[1..];
    }
    while baInput.last().is_some_and(|&iByte| fbIsPythonWhitespace(u32::from(iByte))) {
        baInput = &baInput[..baInput.len() - 1];
    }
    baInput
}

fn ftSplitHostPort(baHostPort: &[u8]) -> (&[u8], &[u8]) {
    if baHostPort.starts_with(b"[") {
        let Some(iBracket) = baHostPort.iter().position(|&iByte| iByte == b']') else {
            return (baHostPort, b"");
        };
        let baRest = &baHostPort[iBracket + 1..];
        let iColonEnd = baRest.iter().position(|&iByte| iByte != b':').unwrap_or(baRest.len());
        let baPort = if baRest.starts_with(b":") { &baRest[iColonEnd..] } else { b"" };
        return (&baHostPort[..iBracket + 1], baPort);
    }
    match baHostPort.iter().rposition(|&iByte| iByte == b':') {
        Some(iColon) => (&baHostPort[..iColon], &baHostPort[iColon + 1..]),
        None => (baHostPort, b""),
    }
}

fn fbIsIntegerPortWhitespace(iByte: u8) -> bool {
    matches!(iByte, 0x09..=0x0d | 0x20 | 0x85 | 0xa0)
}

fn fbPortMatchesExpected(mut baPort: &[u8], iExpectedPort: u16,
    recordPolicy: JournalIntegerDigitPolicy) -> bool {
    while baPort.first().is_some_and(|&iByte| fbIsIntegerPortWhitespace(iByte)) {
        baPort = &baPort[1..];
    }
    while baPort.last().is_some_and(|&iByte| fbIsIntegerPortWhitespace(iByte)) {
        baPort = &baPort[..baPort.len() - 1];
    }
    let bNegative = baPort.starts_with(b"-");
    if matches!(baPort.first(), Some(b'+' | b'-')) { baPort = &baPort[1..]; }
    let mut iDigits = 0_usize;
    let mut iValue = 0_u32;
    let mut bPriorDigit = false;
    for &iByte in baPort {
        if iByte.is_ascii_digit() {
            iDigits += 1;
            iValue = (iValue * 10 + u32::from(iByte - b'0')).min(65536);
            bPriorDigit = true;
        } else if iByte == b'_' && bPriorDigit {
            bPriorDigit = false;
        } else {
            return false;
        }
    }
    bPriorDigit && (recordPolicy.fiReadMaximumDigits() == 0
        || iDigits <= recordPolicy.fiReadMaximumDigits())
        && (!bNegative || iValue == 0) && iValue == u32::from(iExpectedPort)
}

/// Input is one first Host field decoded by Latin1, represented without a UTF8 conversion.
/// The explicit integer policy is supplied by the caller; this predicate grants no access.
pub fn fbIsAllowedHostHeader(baHostHeader: &[u8], iExpectedPort: u16,
    recordPolicy: JournalIntegerDigitPolicy) -> bool {
    let baFirst = baHostHeader.split(|&iByte| iByte == b',').next().unwrap_or(b"");
    let (baHost, baPort) = ftSplitHostPort(fbaTrimHostWhitespace(baFirst));
    matches!(baHost, b"127.0.0.1" | b"localhost" | b"[::1]")
        && (baPort.is_empty() || fbPortMatchesExpected(baPort, iExpectedPort, recordPolicy))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fbaDecodeHex(sHex: &str) -> Vec<u8> {
        assert_eq!(sHex.len() % 2, 0);
        (0..sHex.len()).step_by(2)
            .map(|iIndex| u8::from_str_radix(&sHex[iIndex..iIndex + 2], 16).unwrap()).collect()
    }

    #[test]
    fn fnPreserveIndependentLatin1HostAndExplicitIntegerPolicyCases() {
        let jsonCorpus: serde_json::Value = serde_json::from_str(include_str!(
            "../../../tests/fixtures/hostHeaderBoundary/cases.json"
        )).unwrap();
        for jsonCase in jsonCorpus["listCases"].as_array().unwrap() {
            let recordPolicy = JournalIntegerDigitPolicy::frecordCreate(
                usize::try_from(jsonCase["iMaximumDigits"].as_u64().unwrap()).unwrap(),
            ).unwrap();
            let baHost = fbaDecodeHex(jsonCase["sLatin1BytesHex"].as_str().unwrap());
            let iPort = u16::try_from(jsonCase["iExpectedPort"].as_u64().unwrap()).unwrap();
            assert_eq!(fbIsAllowedHostHeader(&baHost, iPort, recordPolicy),
                jsonCase["bExpected"].as_bool().unwrap(), "{}", jsonCase["sId"]);
        }
    }
}
