//! Pure parsing and precedence for host-global timeout text.

use vaibify_domain::pythonWhitespace::fbIsPythonWhitespace;

// Zero code points of the decimal digit sets in Python 3.14's Unicode 16.0.0.
const IA_TIMEOUT_DECIMAL_ZEROES: &[u32] = &[
    0x000030, 0x000660, 0x0006F0, 0x0007C0, 0x000966, 0x0009E6, 0x000A66, 0x000AE6,
    0x000B66, 0x000BE6, 0x000C66, 0x000CE6, 0x000D66, 0x000DE6, 0x000E50, 0x000ED0,
    0x000F20, 0x001040, 0x001090, 0x0017E0, 0x001810, 0x001946, 0x0019D0, 0x001A80,
    0x001A90, 0x001B50, 0x001BB0, 0x001C40, 0x001C50, 0x00A620, 0x00A8D0, 0x00A900,
    0x00A9D0, 0x00A9F0, 0x00AA50, 0x00ABF0, 0x00FF10, 0x0104A0, 0x010D30, 0x010D40,
    0x011066, 0x0110F0, 0x011136, 0x0111D0, 0x0112F0, 0x011450, 0x0114D0, 0x011650,
    0x0116C0, 0x0116D0, 0x0116DA, 0x011730, 0x0118E0, 0x011950, 0x011BF0, 0x011C50,
    0x011D50, 0x011DA0, 0x011F50, 0x016130, 0x016A60, 0x016AC0, 0x016B50, 0x016D70,
    0x01CCF0, 0x01D7CE, 0x01D7D8, 0x01D7E2, 0x01D7EC, 0x01D7F6, 0x01E140, 0x01E2F0,
    0x01E4F0, 0x01E5F1, 0x01E950, 0x01FBF0,
];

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

fn foptionaliReadTimeoutDecimalDigit(iCodepoint: u32) -> Option<u32> {
    IA_TIMEOUT_DECIMAL_ZEROES.iter().find_map(|&iZero| {
        iCodepoint.checked_sub(iZero).filter(|&iDigit| iDigit < 10)
    })
}

fn foptionalsNormalizeTimeoutNumber(sText: &str) -> Option<String> {
    let mut iterCharacters = sText.chars().map(|sCharacter| {
        if sCharacter.is_ascii() { return sCharacter; }
        foptionaliReadTimeoutDecimalDigit(sCharacter as u32).map_or(sCharacter, |iDigit|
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
