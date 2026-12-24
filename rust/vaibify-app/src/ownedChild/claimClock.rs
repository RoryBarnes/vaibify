//! UTC conversion for the modern claim timestamp format.

const I_MICROSECONDS_PER_SECOND: i64 = 1_000_000;
const I_MICROSECONDS_PER_MINUTE: i64 = 60 * I_MICROSECONDS_PER_SECOND;
const I_MICROSECONDS_PER_DAY: i64 = 1_440 * I_MICROSECONDS_PER_MINUTE;
pub(super) const I_UNIX_EPOCH_MICROSECONDS: i64 = fiCountDaysBeforeYear(1970) * I_MICROSECONDS_PER_DAY;
const I_UTC_LIMIT_MICROSECONDS: i64 = fiCountDaysBeforeYear(10_000) * I_MICROSECONDS_PER_DAY;

fn foptionaliReadDecimal(baDigits: &[u8]) -> Option<i64> {
    baDigits.iter().try_fold(0, |iValue, &iByte| {
        let iDigit = iByte.checked_sub(b'0')?;
        (iDigit < 10).then_some(iValue * 10 + i64::from(iDigit))
    })
}

const fn fiCountDaysBeforeYear(iYear: i64) -> i64 {
    let iPriorYear = iYear - 1;
    iPriorYear * 365 + iPriorYear / 4 - iPriorYear / 100 + iPriorYear / 400
}

fn fiReadMonthLength(iYear: i64, iMonth: i64) -> i64 {
    match iMonth {
        2 => {
            let bLeapYear = iYear % 4 == 0 && (iYear % 100 != 0 || iYear % 400 == 0);
            if bLeapYear { 29 } else { 28 }
        }
        4 | 6 | 9 | 11 => 30,
        _ => 31,
    }
}

fn foptionaliReadCalendarDay(baDate: &[u8]) -> Option<i64> {
    if baDate[4] != b'-' || baDate[7] != b'-' {
        return None;
    }
    let iYear = foptionaliReadDecimal(&baDate[..4])?;
    if iYear == 0 {
        return None;
    }
    let iMonth = foptionaliReadDecimal(&baDate[5..7])?;
    if !(1..=12).contains(&iMonth) {
        return None;
    }
    let iDay = foptionaliReadDecimal(&baDate[8..10])?;
    if !(1..=fiReadMonthLength(iYear, iMonth)).contains(&iDay) {
        return None;
    }
    let iDaysBeforeMonth = (1..iMonth).map(|iPriorMonth| fiReadMonthLength(iYear, iPriorMonth)).sum::<i64>();
    Some(fiCountDaysBeforeYear(iYear) + iDaysBeforeMonth + iDay - 1)
}

fn foptionaliReadHoursAndMinutes(baClock: &[u8]) -> Option<i64> {
    if baClock[2] != b':' {
        return None;
    }
    let iHour = foptionaliReadDecimal(&baClock[..2])?;
    let iMinute = foptionaliReadDecimal(&baClock[3..5])?;
    (iHour < 24 && iMinute < 60).then_some(iHour * 60 + iMinute)
}

fn foptionaliReadLocalClock(baClock: &[u8]) -> Option<i64> {
    let (baTime, baFraction) = baClock.split_at(8);
    if baTime[5] != b':' {
        return None;
    }
    let iMinuteOfDay = foptionaliReadHoursAndMinutes(&baTime[..5])?;
    let iSecond = foptionaliReadDecimal(&baTime[6..8])?;
    if iSecond >= 60 {
        return None;
    }
    let iMicrosecond = match baFraction {
        [] => 0,
        [b'.', baDigits @ ..] if (1..=6).contains(&baDigits.len()) =>
            foptionaliReadDecimal(baDigits)? * 10_i64.pow((6 - baDigits.len()) as u32),
        _ => return None,
    };
    Some(iMinuteOfDay * I_MICROSECONDS_PER_MINUTE + iSecond * I_MICROSECONDS_PER_SECOND + iMicrosecond)
}

/// Read an explicit-offset journal claim as signed UTC Unix microseconds.
pub(super) fn foptionaliReadClaimMicroseconds(sClaim: &str) -> Option<i64> {
    let baClaim = sClaim.as_bytes();
    if !(25..=32).contains(&baClaim.len()) || baClaim[10] != b'T' {
        return None;
    }
    let (baLocal, baOffset) = baClaim.split_at(baClaim.len() - 6);
    let iOffsetSign = match baOffset[0] {
        b'+' => 1,
        b'-' => -1,
        _ => return None,
    };
    let iLocalDay = foptionaliReadCalendarDay(&baLocal[..10])?;
    let iLocalClock = foptionaliReadLocalClock(&baLocal[11..])?;
    let iOffsetMinutes = iOffsetSign * foptionaliReadHoursAndMinutes(&baOffset[1..])?;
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
