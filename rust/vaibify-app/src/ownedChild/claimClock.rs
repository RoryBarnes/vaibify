//! UTC conversion for the modern claim timestamp format.

use crate::calendarClock::{
    I_MICROSECONDS_PER_SECOND, I_MICROSECONDS_PER_MINUTE, I_MICROSECONDS_PER_DAY,
    fiCountDaysBeforeYear, fiReadMonthLength, foptionaltReadLocalTime,
};

pub(super) const I_UNIX_EPOCH_MICROSECONDS: i64 = fiCountDaysBeforeYear(1970) * I_MICROSECONDS_PER_DAY;
const I_UTC_LIMIT_MICROSECONDS: i64 = fiCountDaysBeforeYear(10_000) * I_MICROSECONDS_PER_DAY;

/// Read an explicit-offset journal claim as signed UTC Unix microseconds.
pub(super) fn foptionaliReadClaimMicroseconds(sClaim: &str) -> Option<i64> {
    let (iLocalDay, iLocalClock, iOffsetMinutes) = foptionaltReadLocalTime(sClaim)?;
    let iUtc = iLocalDay * I_MICROSECONDS_PER_DAY + iLocalClock - iOffsetMinutes * I_MICROSECONDS_PER_MINUTE;
    (0..I_UTC_LIMIT_MICROSECONDS).contains(&iUtc).then_some(iUtc - I_UNIX_EPOCH_MICROSECONDS)
}

fn ftReadCalendarDate(iCalendarDay: i64) -> (i64, i64, i64) {
    let (mut iYear, mut iUpperYear) = (1, 10_000);
    while iUpperYear - iYear > 1 {
        let iCandidate = (iYear + iUpperYear) / 2;
        if fiCountDaysBeforeYear(iCandidate) <= iCalendarDay {
            iYear = iCandidate;
        } else {
            iUpperYear = iCandidate;
        }
    }
    let mut iDay = iCalendarDay - fiCountDaysBeforeYear(iYear);
    for iMonth in 1..=12 {
        let iMonthLength = fiReadMonthLength(iYear, iMonth);
        if iDay < iMonthLength {
            return (iYear, iMonth, iDay + 1);
        }
        iDay -= iMonthLength;
    }
    unreachable!("valid UTC day belongs to a calendar month")
}

/// Format a UTC clock reading at Python's automatic microsecond precision.
pub(super) fn foptionalsFormatClaimTime(iUnixNanoseconds: i128) -> Option<String> {
    let iUtc = i64::try_from(iUnixNanoseconds.div_euclid(1_000) + i128::from(I_UNIX_EPOCH_MICROSECONDS)).ok()?;
    if !(0..I_UTC_LIMIT_MICROSECONDS).contains(&iUtc) {
        return None;
    }
    let (iYear, iMonth, iDay) = ftReadCalendarDate(iUtc / I_MICROSECONDS_PER_DAY);
    let iClock = iUtc % I_MICROSECONDS_PER_DAY;
    let iHour = iClock / (60 * I_MICROSECONDS_PER_MINUTE);
    let iMinute = iClock / I_MICROSECONDS_PER_MINUTE % 60;
    let iSecond = iClock / I_MICROSECONDS_PER_SECOND % 60;
    let iMicrosecond = iClock % I_MICROSECONDS_PER_SECOND;
    let sClock = format!("{iYear:04}-{iMonth:02}-{iDay:02}T{iHour:02}:{iMinute:02}:{iSecond:02}");
    if iMicrosecond == 0 {
        Some(format!("{sClock}+00:00"))
    } else {
        Some(format!("{sClock}.{iMicrosecond:06}+00:00"))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnFormatLiteralUtcDatesAtPythonMicrosecondPrecision() {
        for (iUnixNanoseconds, optionalsExpected) in [
            (0_i128, Some("1970-01-01T00:00:00+00:00")),
            (999, Some("1970-01-01T00:00:00+00:00")),
            (1_999, Some("1970-01-01T00:00:00.000001+00:00")),
            (100_123_456, Some("1970-01-01T00:00:00.100123+00:00")),
            (-1, Some("1969-12-31T23:59:59.999999+00:00")),
            (-1_001, Some("1969-12-31T23:59:59.999998+00:00")),
            (-1_000_000_000, Some("1969-12-31T23:59:59+00:00")),
            (-2_203_891_200_000_000_000, Some("1900-03-01T00:00:00+00:00")),
            (951_782_400_000_000_000, Some("2000-02-29T00:00:00+00:00")),
            (1_767_225_600_123_456_789, Some("2026-01-01T00:00:00.123456+00:00")),
            (-62_135_596_800_000_000_000, Some("0001-01-01T00:00:00+00:00")),
            (-62_135_596_800_000_000_001, None),
            (253_402_300_799_999_999_999, Some("9999-12-31T23:59:59.999999+00:00")),
            (253_402_300_800_000_000_000, None),
            (i128::MIN, None),
            (i128::MAX, None),
        ] {
            assert_eq!(foptionalsFormatClaimTime(iUnixNanoseconds).as_deref(), optionalsExpected, "{iUnixNanoseconds}");
        }
    }

    #[test]
    fn fnReadExactFractionsOffsetsAndCalendarBoundaries() {
        for (sClaim, iExpected) in [
            ("1970-01-01T00:00:00+00:00", 0),
            ("1969-12-31T23:59:59.999999+00:00", -1),
            ("1969-12-31T23:59:59.1+00:00", -900_000),
            ("1970-01-01T00:00:00.000001+00:00", 1),
            ("1970-01-01T00:00:00.123456+00:01", -59_876_544),
            ("1969-12-31T23:30:00.25-00:30", 250_000),
            ("1970-01-02T00:00:00+23:59", 60_000_000),
            ("1900-03-01T00:00:00+00:00", -2_203_891_200_000_000),
            ("2000-02-29T00:00:00+00:00", 951_782_400_000_000),
            ("2000-03-01T00:30:00+01:00", 951_867_000_000_000),
            ("2026-01-01T00:00:00.123456+00:00", 1_767_225_600_123_456),
            ("0001-01-01T00:01:00+00:01", -62_135_596_800_000_000),
            ("9999-12-31T23:58:59.999999-00:01", 253_402_300_799_999_999),
        ] {
            assert_eq!(foptionaliReadClaimMicroseconds(sClaim), Some(iExpected), "{sClaim}");
        }
    }

    #[test]
    fn fnRejectMalformedUnsupportedAndOutOfCalendarClaims() {
        for sClaim in [
            "",
            "2026-01-01T00:00:00",
            "2026-01-01T00:00:00Z",
            "2026-01-01 00:00:00+00:00",
            "2026-01-01T00:00:00+00:00\n",
            "2026-01-01T00:00:00+0000",
            "2026-01-01T00:00:00+00:00:01",
            "2026-01-01T00:00:00+24:00",
            "2026-01-01T00:00:00-00:60",
            "2026-01-01T00:00:00+0:00",
            "2026-01-01T00:00:00.+00:00",
            "2026-01-01T00:00:00.1234567+00:00",
            "2026-01-01T00:00:00,1+00:00",
            "2026-01-01T00:00:00.é+00:00",
            "2026-01-01T00:00:0+00:00",
            "2026-01-01T00:00:60+00:00",
            "2026-01-01T00:60:00+00:00",
            "2026-01-01T24:00:00+00:00",
            "2026-٠1-01T00:00:00+00:00",
            "2026-1-01T00:00:00+00:00",
            "2026-00-01T00:00:00+00:00",
            "2026-13-01T00:00:00+00:00",
            "2026-01-00T00:00:00+00:00",
            "2026-04-31T00:00:00+00:00",
            "1900-02-29T00:00:00+00:00",
            "2000-02-30T00:00:00+00:00",
            "0000-01-01T00:00:00+00:00",
            "10000-01-01T00:00:00+00:00",
            "0001-01-01T00:00:00+00:01",
            "9999-12-31T23:59:59.999999-00:01",
        ] {
            assert_eq!(foptionaliReadClaimMicroseconds(sClaim), None, "{sClaim:?}");
        }
    }
}
