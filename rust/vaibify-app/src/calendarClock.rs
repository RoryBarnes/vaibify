//! Calendar conversion for claims, pipeline timing and Docker timestamps.

mod localOffset;

pub(crate) const I_MICROSECONDS_PER_SECOND: i64 = 1_000_000;
pub(crate) const I_MICROSECONDS_PER_MINUTE: i64 = 60 * I_MICROSECONDS_PER_SECOND;
pub(crate) const I_MICROSECONDS_PER_DAY: i64 = 1_440 * I_MICROSECONDS_PER_MINUTE;

fn foptionaliReadDecimal(baDigits: &[u8]) -> Option<i64> {
    baDigits.iter().try_fold(0, |iValue, &iByte| {
        let iDigit = iByte.checked_sub(b'0')?;
        (iDigit < 10).then_some(iValue * 10 + i64::from(iDigit))
    })
}

pub(crate) const fn fiCountDaysBeforeYear(iYear: i64) -> i64 {
    let iPriorYear = iYear - 1;
    iPriorYear * 365 + iPriorYear / 4 - iPriorYear / 100 + iPriorYear / 400
}

pub(crate) fn fiReadMonthLength(iYear: i64, iMonth: i64) -> i64 {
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

/// Validate local calendar and offset fields before converting or displaying them.
pub(crate) fn foptionaltReadLocalTime(sTime: &str) -> Option<(i64, i64, i64)> {
    let baTime = sTime.as_bytes();
    if !(25..=32).contains(&baTime.len()) || baTime[10] != b'T' {
        return None;
    }
    let (baLocal, baOffset) = baTime.split_at(baTime.len() - 6);
    let iOffsetSign = match baOffset[0] {
        b'+' => 1,
        b'-' => -1,
        _ => return None,
    };
    let iLocalDay = foptionaliReadCalendarDay(&baLocal[..10])?;
    let iLocalClock = foptionaliReadLocalClock(&baLocal[11..])?;
    let iOffsetMinutes = iOffsetSign * foptionaliReadHoursAndMinutes(&baOffset[1..])?;
    Some((iLocalDay, iLocalClock, iOffsetMinutes))
}

pub(crate) fn foptionaliReadUtcMicroseconds(sTime: &str) -> Option<i64> {
    let (iLocalDay, iLocalClock, iOffsetMinutes) = foptionaltReadLocalTime(sTime)?;
    Some(iLocalDay * I_MICROSECONDS_PER_DAY + iLocalClock - iOffsetMinutes * I_MICROSECONDS_PER_MINUTE)
}

pub(crate) fn foptionalsNormalizeDockerTime(sTime: &str) -> Option<String> {
    let sText = sTime.trim();
    if !sText.is_ascii() || sText.starts_with("0001-01-01") { return None; }
    let (sMain, sSuffix) = sText.split_at_checked(19)?;
    let iOffset = sSuffix.find(['Z', '+', '-']).unwrap_or(sSuffix.len());
    let (sFraction, sZone) = sSuffix.split_at(iOffset);
    let sZone = match sZone { "" | "Z" | "-00:00" => "+00:00", _ => sZone };
    let sDigits = sFraction.strip_prefix('.').unwrap_or("");
    if !sFraction.is_empty() && (sDigits.is_empty() || !sDigits.bytes().all(|iByte| iByte.is_ascii_digit())) {
        return None;
    }
    let sLocal = format!("{sMain}{}{sZone}", &sFraction[..sFraction.len().min(7)]);
    let (_, iClock, _) = foptionaltReadLocalTime(&sLocal)?;
    let iFraction = iClock % I_MICROSECONDS_PER_SECOND;
    if iFraction == 0 { Some(format!("{sMain}{sZone}")) }
    else { Some(format!("{sMain}.{iFraction:06}{sZone}")) }
}

pub(crate) const I_UNIX_EPOCH_MICROSECONDS: i64 = fiCountDaysBeforeYear(1970) * I_MICROSECONDS_PER_DAY;

pub(crate) const I_UTC_LIMIT_MICROSECONDS: i64 = fiCountDaysBeforeYear(10_000) * I_MICROSECONDS_PER_DAY;

/// Keep the fractional part separate. Claims retain it and step statistics use whole seconds.
pub(crate) fn foptionaltFormatUtcClock(iUnixNanoseconds: i128) -> Option<(String, i64)> {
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
    Some((sClock, iMicrosecond))
}

pub(crate) fn ftReadCalendarDate(iCalendarDay: i64) -> (i64, i64, i64) {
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
    unreachable!("valid day belongs to a calendar month")
}

fn foptionaltReadMonitorTime(sTime: &str) -> Option<(i64, i64)> {
    let iUtc = foptionaliReadUtcMicroseconds(sTime).or_else(|| {
        let sExplicit = foptionalsNormalizeDockerTime(sTime)?;
        foptionaliReadUtcMicroseconds(&sExplicit)
    })?;
    let iUnixSeconds = (iUtc - I_UNIX_EPOCH_MICROSECONDS).div_euclid(I_MICROSECONDS_PER_SECOND);
    let iOffset = localOffset::foptionaliReadLocalOffsetSeconds(iUnixSeconds)?;
    let iLocal = iUtc.checked_add(iOffset.checked_mul(I_MICROSECONDS_PER_SECOND)?)?;
    if !(0..fiCountDaysBeforeYear(10_000) * I_MICROSECONDS_PER_DAY).contains(&iLocal) { return None; }
    Some((iLocal / I_MICROSECONDS_PER_DAY, iLocal % I_MICROSECONDS_PER_DAY / I_MICROSECONDS_PER_SECOND))
}

fn fsDescribeLocalTime(iDay: i64, iSeconds: i64, iToday: i64) -> String {
    const SA_MONTHS: [&str; 12] = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
    let iHour = iSeconds / 3600;
    let sPeriod = if iHour < 12 { "AM" } else { "PM" };
    let sClock = format!("{}:{:02}:{:02} {sPeriod}", 1 + (iHour + 11) % 12, iSeconds / 60 % 60, iSeconds % 60);
    if iToday == iDay { return sClock; }
    let (_, iMonth, iDate) = ftReadCalendarDate(iDay);
    let sMonth = SA_MONTHS[(iMonth - 1) as usize];
    format!("{sMonth} {iDate}, {sClock}")
}

pub(crate) fn fsFormatMonitorClock(sWhen: &str, sNow: &str) -> String {
    let Some((iDay, iSeconds)) = foptionaltReadMonitorTime(sWhen) else { return String::new(); };
    let Some((iToday, _)) = foptionaltReadMonitorTime(sNow) else { return String::new(); };
    fsDescribeLocalTime(iDay, iSeconds, iToday)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnIncludeTheLocalDateOnlyOutsideToday() {
        let iLeapDay = fiCountDaysBeforeYear(2024) + 59;
        assert_eq!(fsDescribeLocalTime(iLeapDay, 0, iLeapDay), "12:00:00 AM");
        assert_eq!(fsDescribeLocalTime(iLeapDay, 43200, iLeapDay), "12:00:00 PM");
        assert_eq!(fsDescribeLocalTime(iLeapDay, 86399, iLeapDay + 1), "Feb 29, 11:59:59 PM");
        assert_eq!(fsDescribeLocalTime(iLeapDay + 1, 3662, iLeapDay), "Mar 1, 1:01:02 AM");
        assert_eq!(fsDescribeLocalTime(fiCountDaysBeforeYear(2023), 0, fiCountDaysBeforeYear(2024)), "Jan 1, 12:00:00 AM");
    }

    #[test]
    fn fnReadOneInstantThroughDifferentOffsetsAcrossTheEpoch() {
        let sWhen = "1969-12-31T23:59:59.999999+00:00";
        let sNow = "1970-01-01T05:29:59.999999+05:30";
        let sClock = fsFormatMonitorClock(sWhen, sNow);
        assert!(!sClock.is_empty() && !sClock.contains(','));
        assert_eq!(sClock, fsFormatMonitorClock(sNow, sWhen));
        assert_eq!(sClock, fsFormatMonitorClock("1969-12-31T23:59:59", sNow));
        assert_eq!(fsFormatMonitorClock("2024-02-30T00:00:00+00:00", sNow), "");
    }
}
