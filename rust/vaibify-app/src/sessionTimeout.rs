//! Pure parsing and precedence for host-global timeout text.

use crate::pythonCharacters::foptionaliReadDecimalDigit;
use vaibify_domain::pythonWhitespace::fbIsPythonWhitespace;

pub(crate) fn fdResolveTimeoutSeconds(
    optionalsEnvironment: Option<&str>, optionalsPreference: Option<&str>, dFallback: f64,
) -> f64 {
    optionalsEnvironment.and_then(foptionaldParseTimeoutSeconds)
        .or_else(|| optionalsPreference.and_then(foptionaldParseTimeoutSeconds))
        .unwrap_or(dFallback)
}

fn foptionaldParseTimeoutSeconds(sValue: &str) -> Option<f64> {
    let sTrimmed = sValue.trim_matches(|sCharacter| fbIsPythonWhitespace(sCharacter as u32));
    if ["never", "off", "none", "disabled"].iter().any(|sToken| sTrimmed.eq_ignore_ascii_case(sToken)) {
        return Some(f64::INFINITY);
    }
    let sNormalized;
    let sNumber = if sTrimmed.is_ascii() && !sTrimmed.contains('_') {
        sTrimmed
    } else {
        sNormalized = foptionalsNormalizeTimeoutNumber(sTrimmed)?;
        sNormalized.as_str()
    };
    sNumber.parse::<f64>().ok().filter(|&dSeconds| dSeconds >= 0.0)
}

fn foptionalsNormalizeTimeoutNumber(sText: &str) -> Option<String> {
    let mut iterCharacters = sText.chars().map(|sCharacter| {
        if sCharacter.is_ascii() { return sCharacter; }
        foptionaliReadDecimalDigit(sCharacter as u32).map_or(sCharacter, |iDigit|
            char::from_u32(u32::from('0') + iDigit).expect("decimal digit maps to ASCII"))
    }).peekable();
    let mut sNumeric = String::with_capacity(sText.len());
    let mut bPreviousDigit = false;
    while let Some(sCharacter) = iterCharacters.next() {
        if sCharacter == '_' {
            if !bPreviousDigit || !iterCharacters.peek().is_some_and(char::is_ascii_digit) {
                return None;
            }
        } else {
            sNumeric.push(sCharacter);
        }
        bPreviousDigit = sCharacter.is_ascii_digit();
    }
    Some(sNumeric)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnResolveEnvironmentThenPreferenceThenSuppliedFallback() {
        for (optionalsEnvironment, optionalsPreference, dExpected) in [
            (Some("0"), Some("12"), 0.0),
            (Some("OFF"), Some("12"), f64::INFINITY),
            (Some("-inf"), Some("12"), 12.0),
            (Some("NaN"), Some("off"), f64::INFINITY),
            (Some(""), Some("1__2"), 37.25),
            (None, Some(" 12 "), 12.0),
            (None, None, 37.25),
        ] {
            assert_eq!(fdResolveTimeoutSeconds(optionalsEnvironment, optionalsPreference, 37.25), dExpected);
        }
    }

    #[test]
    fn fnParsePythonNumbersAndNeverTokens() {
        for (sValue, dExpected) in [
            ("never", f64::INFINITY), ("OFF", f64::INFINITY), ("None", f64::INFINITY),
            ("\u{1c}\u{2007}disabled\u{85}\u{1f}", f64::INFINITY),
            ("+Inf", f64::INFINITY), ("INFINITY", f64::INFINITY), ("1e309", f64::INFINITY),
            ("+1_2.5_0E+0_1", 125.0), (".5", 0.5), ("1.", 1.0), ("1e-2", 0.01),
            ("\u{3000}١_२.５e+١\u{a0}", 125.0),
            ("\u{1d7d9}_\u{1d7da}", 12.0),
        ] {
            assert_eq!(foptionaldParseTimeoutSeconds(sValue), Some(dExpected), "{sValue:?}");
        }
        for sValue in ["-0", "-0.0", "-٠e10", "-1e-999"] {
            let dZero = foptionaldParseTimeoutSeconds(sValue).unwrap();
            assert!(dZero == 0.0 && dZero.is_sign_negative(), "{sValue:?}");
        }
    }

    #[test]
    fn fnUseThePython314TimeoutDigitRepertoire() {
        // Python 3.11 falls back for Garay and Kawi digits.
        assert_eq!(fdResolveTimeoutSeconds(Some("\u{10d41}"), Some("12"), 604800.0), 1.0);
        assert_eq!(fdResolveTimeoutSeconds(None, Some("\u{11f51}"), 604800.0), 1.0);
        // Tolong Siki decimal digits were added in Unicode 17.0.
        assert_eq!(fdResolveTimeoutSeconds(Some("\u{11de1}"), Some("12"), 604800.0), 12.0);
        assert_eq!(fdResolveTimeoutSeconds(None, Some("\u{11de1}"), 604800.0), 604800.0);
    }

    #[test]
    fn fnRejectMalformedNanAndNegativeValues() {
        for sValue in [
            "", " \u{85} ", "NaN", "+NaN", "-nan", "-inf", "-1", "-1e309", "−1",
            "_1", "1_", "1__2", "1_.2", "1._2", "1_e1", "1e_1", "1e+_1", "1_²",
            "1\u{a0}2", "1\u{1c}2", "\u{200b}1", "²", "Ⅷ", "0x1p+0",
            "+off", ".", "+", "1e+", "12 seconds", "1\0",
        ] {
            assert_eq!(foptionaldParseTimeoutSeconds(sValue), None, "{sValue:?}");
        }
    }
}
