//! Calendar validation shared by journal claims and Docker timestamps.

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
