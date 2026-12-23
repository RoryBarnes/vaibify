//! UTC conversion for the modern journal claim timestamp format.

const I_MICROSECONDS_PER_SECOND: i64 = 1_000_000;
const I_MICROSECONDS_PER_MINUTE: i64 = 60 * I_MICROSECONDS_PER_SECOND;
const I_MICROSECONDS_PER_DAY: i64 = 1_440 * I_MICROSECONDS_PER_MINUTE;

fn foptionaliReadDecimal(baDigits: &[u8]) -> Option<i64> {
    baDigits.iter().try_fold(0, |iValue, &iByte| {
        let iDigit = iByte.checked_sub(b'0')?;
        (iDigit < 10).then_some(iValue * 10 + i64::from(iDigit))
    })
}

fn fiCountDaysBeforeYear(iYear: i64) -> i64 {
    let iPriorYear = iYear - 1;
    iPriorYear * 365 + iPriorYear / 4 - iPriorYear / 100 + iPriorYear / 400
}

fn foptionaliReadCalendarDay(baDate: &[u8]) -> Option<i64> {
    if baDate[4] != b'-' || baDate[7] != b'-' {
        return None;
    }
    let iYear = foptionaliReadDecimal(&baDate[..4])?;
    if iYear == 0 {
        return None;
    }
    let bLeapYear = iYear % 4 == 0 && (iYear % 100 != 0 || iYear % 400 == 0);
    let iaMonthLengths = [31, if bLeapYear { 29 } else { 28 }, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
    let iMonthIndex = usize::try_from(foptionaliReadDecimal(&baDate[5..7])? - 1).ok()?;
    let iMonthLength = *iaMonthLengths.get(iMonthIndex)?;
    let iDay = foptionaliReadDecimal(&baDate[8..10])?;
    if !(1..=iMonthLength).contains(&iDay) {
        return None;
    }
    Some(fiCountDaysBeforeYear(iYear) + iaMonthLengths[..iMonthIndex].iter().sum::<i64>() + iDay - 1)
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
    let iUtcLimit = fiCountDaysBeforeYear(10_000) * I_MICROSECONDS_PER_DAY;
    (0..iUtcLimit).contains(&iUtc).then_some(iUtc - fiCountDaysBeforeYear(1970) * I_MICROSECONDS_PER_DAY)
}

#[cfg(test)]
mod tests {
    use super::*;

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
