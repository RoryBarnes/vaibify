//! Decode the marked text from the fixed cgroup memory read.
#![forbid(unsafe_code)]

use std::collections::BTreeMap;
use vaibify_domain::pythonWhitespace::fbIsPythonWhitespace;
use crate::pythonCharacters::{fbIsPythonDigit, foptionalsNormalizePythonNumber};

#[derive(Clone, Debug, Eq, PartialEq, serde::Serialize)]
pub(crate) struct CgroupMemorySample {
    #[serde(rename = "sCgroupVersion")]
    pub optionalsCgroupVersion: Option<&'static str>,
    pub sLimitKind: &'static str,
    #[serde(rename = "iUsageBytes")]
    pub optionaliUsageBytes: Option<i128>,
    #[serde(rename = "iLimitBytes")]
    pub optionaliLimitBytes: Option<i128>,
    #[serde(rename = "iOomCount")]
    pub optionaliOomCount: Option<i128>,
    #[serde(rename = "iOomKillCount")]
    pub optionaliOomKillCount: Option<i128>,
    #[serde(rename = "iAnonBytes")]
    pub optionaliAnonBytes: Option<i128>,
    #[serde(rename = "iFileBytes")]
    pub optionaliFileBytes: Option<i128>,
    #[serde(rename = "iShmemBytes")]
    pub optionaliShmemBytes: Option<i128>,
    #[serde(rename = "iKernelBytes")]
    pub optionaliKernelBytes: Option<i128>,
    #[serde(rename = "iInactiveFileBytes")]
    pub optionaliInactiveFileBytes: Option<i128>,
    #[serde(rename = "iWorkingSetBytes")]
    pub optionaliWorkingSetBytes: Option<i128>,
}

#[derive(Debug, Eq, PartialEq)]
pub(crate) enum CgroupMemoryError { InvalidStatistic, NumberOutOfRange }

fn fiterSplitFields(sText: &str) -> impl Iterator<Item = &str> {
    sText.split(|sCharacter| fbIsPythonWhitespace(sCharacter as u32)).filter(|sField| !sField.is_empty())
}

fn ftSplitMemoryRead(sRead: &str) -> (Option<&str>, BTreeMap<&str, String>) {
    let mut optionalsVersion = None;
    let mut dictFiles = BTreeMap::new();
    let mut optionalsCurrent = None;
    for sLine in sRead.split(['\n', '\r', '\x0b', '\x0c', '\x1c', '\x1d', '\x1e', '\u{85}', '\u{2028}', '\u{2029}']) {
        if let Some(sTail) = sLine.strip_prefix("@@ cgroup ") {
            optionalsVersion = Some(sTail.trim_matches(|sCharacter| fbIsPythonWhitespace(sCharacter as u32)));
            optionalsCurrent = None;
        } else if let Some(sTail) = sLine.strip_prefix("@@ file ") {
            let mut iterFields = fiterSplitFields(sTail);
            optionalsCurrent = iterFields.next();
            if let Some(sFile) = optionalsCurrent {
                if iterFields.eq(["MISSING"]) {
                    dictFiles.remove(sFile);
                    optionalsCurrent = None;
                } else {
                    dictFiles.insert(sFile, String::new());
                }
            }
        } else if let Some(sFile) = optionalsCurrent {
            let sText = dictFiles.get_mut(sFile).expect("a current file has a marker");
            sText.push_str(sLine);
            sText.push('\n');
        }
    }
    (optionalsVersion, dictFiles)
}

// Linux counters fit in 64 bits. Keep synthetic out-of-range integers distinct from a missing read.
fn foptionaliParseCount(sValue: &str) -> Result<Option<i128>, CgroupMemoryError> {
    let sText = sValue.trim_matches(|sCharacter| fbIsPythonWhitespace(sCharacter as u32));
    let sNormalized;
    let sNumber = if sText.is_ascii() && !sText.contains('_') {
        sText
    } else {
        let Some(sDigits) = foptionalsNormalizePythonNumber(sText) else { return Ok(None); };
        sNormalized = sDigits;
        &sNormalized
    };
    let sDigits = sNumber.strip_prefix(['+', '-']).unwrap_or(sNumber);
    if sDigits.is_empty() || sDigits.len() > 4300 || !sDigits.bytes().all(|iByte| iByte.is_ascii_digit()) {
        return Ok(None);
    }
    sNumber.parse().map(Some).map_err(|_| CgroupMemoryError::NumberOutOfRange)
}

fn foptionaltReadPair(sLine: &str) -> Option<(&str, &str)> {
    let mut iterFields = fiterSplitFields(sLine);
    let tPair = (iterFields.next()?, iterFields.next()?);
    iterFields.next().is_none().then_some(tPair)
}

fn foptionaliReadEvent(sEvents: &str, sKey: &str) -> Result<Option<i128>, CgroupMemoryError> {
    match sEvents.lines().filter_map(foptionaltReadPair).find(|&(sName, _)| sName == sKey) {
        Some((_, sCount)) => foptionaliParseCount(sCount),
        None => Ok(None),
    }
}

fn ftReadMemoryLimit(bVersionTwo: bool, sLimit: &str) -> Result<(&'static str, Option<i128>), CgroupMemoryError> {
    if bVersionTwo && sLimit.trim_matches(|sCharacter| fbIsPythonWhitespace(sCharacter as u32)) == "max" {
        return Ok(("unlimited", None));
    }
    Ok(match foptionaliParseCount(sLimit)? {
        None => ("unknown", None),
        Some(iLimit) if !bVersionTwo && iLimit >= 1_i128 << 62 => ("unlimited", None),
        Some(iLimit) => ("finite", Some(iLimit)),
    })
}

fn fdictReadMemoryStatistics(sText: &str) -> Result<BTreeMap<&str, i128>, CgroupMemoryError> {
    let mut dictStatistics = BTreeMap::new();
    for (sKey, sValue) in sText.lines().filter_map(foptionaltReadPair) {
        if sValue.chars().all(|sCharacter| fbIsPythonDigit(sCharacter as u32)) {
            let iCount = foptionaliParseCount(sValue)?.ok_or(CgroupMemoryError::InvalidStatistic)?;
            dictStatistics.insert(sKey, iCount);
        }
    }
    Ok(dictStatistics)
}

pub(crate) fn frecordParseCgroupMemory(sRead: &str) -> Result<CgroupMemorySample, CgroupMemoryError> {
    let (optionalsVersion, dictFiles) = ftSplitMemoryRead(sRead);
    let (optionalsCgroupVersion, sUsage, sLimit, sEvents) = match optionalsVersion {
        Some("v1") => (Some("v1"), "memory.usage_in_bytes", "memory.limit_in_bytes", "memory.oom_control"),
        Some("v2") => (Some("v2"), "memory.current", "memory.max", "memory.events"),
        _ => (None, "", "", ""),
    };
    let bVersionTwo = optionalsCgroupVersion == Some("v2");
    let fsReadFile = |sKey: &str| dictFiles.get(sKey).map(String::as_str).unwrap_or("");
    let optionaliUsageBytes = foptionaliParseCount(fsReadFile(sUsage))?;
    let (sLimitKind, optionaliLimitBytes) = ftReadMemoryLimit(bVersionTwo, fsReadFile(sLimit))?;
    let sCounters = fsReadFile(sEvents);
    let dictStatistics = fdictReadMemoryStatistics(if optionalsCgroupVersion.is_some() { fsReadFile("memory.stat") } else { "" })?;
    let foptionaliRead = |sKey: &str, sTotal: &str, sFallback: &str| {
        if bVersionTwo { dictStatistics.get(sKey) }
        else { dictStatistics.get(sTotal).or_else(|| dictStatistics.get(sFallback)) }.copied()
    };
    let optionaliInactiveFileBytes = foptionaliRead("inactive_file", "total_inactive_file", "inactive_file");
    Ok(CgroupMemorySample {
        optionalsCgroupVersion, sLimitKind, optionaliUsageBytes, optionaliLimitBytes, optionaliInactiveFileBytes,
        optionaliOomCount: if bVersionTwo { foptionaliReadEvent(sCounters, "oom")? } else { None },
        optionaliOomKillCount: foptionaliReadEvent(sCounters, "oom_kill")?,
        optionaliAnonBytes: foptionaliRead("anon", "total_rss", "rss"),
        optionaliFileBytes: foptionaliRead("file", "total_cache", "cache"),
        optionaliShmemBytes: foptionaliRead("shmem", "total_shmem", "shmem"),
        optionaliKernelBytes: if bVersionTwo { dictStatistics.get("kernel").copied() } else { None },
        optionaliWorkingSetBytes: optionaliUsageBytes.zip(optionaliInactiveFileBytes)
            .map(|(iUsage, iInactive)| iUsage.saturating_sub(iInactive).max(0)),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnDecodeDistinctVersionTwoMemoryFieldsAndExactCounterNames() {
        let recordSample = frecordParseCgroupMemory(
            "@@ cgroup v2\n@@ file memory.current\n1000\n@@ file memory.max\n2048\n\
             @@ file memory.events\noom_group_kill 91\noom_kill_disable 48\noom_kill 2\noom 6\noom 9\n\
             @@ file memory.stat\nanon 300\nfile 400\nshmem 12\nkernel 90\ninactive_file 130\n").unwrap();
        assert_eq!(serde_json::to_value(&recordSample).unwrap(), serde_json::json!({
            "sCgroupVersion":"v2","iUsageBytes":1000,"sLimitKind":"finite","iLimitBytes":2048,
            "iOomCount":6,"iOomKillCount":2,"iAnonBytes":300,"iFileBytes":400,"iShmemBytes":12,
            "iKernelBytes":90,"iInactiveFileBytes":130,"iWorkingSetBytes":870,
        }));
    }

    #[test]
    fn fnPreferVersionOneTotalsAndKeepTheLimitSentinelVersionSpecific() {
        let sRead = "@@ cgroup v1\n@@ file memory.usage_in_bytes\n17\n\
            @@ file memory.oom_control\noom 31\noom_kill 3\n@@ file memory.stat\n\
            total_rss 11\nrss 2\ncache 6\nshmem 7\ntotal_shmem 8\nkernel 14\n\
            total_inactive_file 21\ninactive_file 1\n@@ file memory.limit_in_bytes\n";
        let recordSample = frecordParseCgroupMemory(&format!("{sRead}4611686018427387904")).unwrap();
        assert_eq!(serde_json::to_value(&recordSample).unwrap(), serde_json::json!({
            "sCgroupVersion":"v1","iUsageBytes":17,"sLimitKind":"unlimited","iLimitBytes":null,
            "iOomCount":null,"iOomKillCount":3,"iAnonBytes":11,"iFileBytes":6,"iShmemBytes":8,
            "iKernelBytes":null,"iInactiveFileBytes":21,"iWorkingSetBytes":0,
        }));
        assert_eq!(frecordParseCgroupMemory(&format!("{sRead}4611686018427387903")).unwrap().optionaliLimitBytes,
            Some(4611686018427387903));
        assert_eq!(frecordParseCgroupMemory("@@ cgroup v2\n@@ file memory.max\n4611686018427387904").unwrap()
            .optionaliLimitBytes, Some(4611686018427387904));
    }

    #[test]
    fn fnDistinguishUnknownMemoryFromZeroAcrossRepeatedMarkers() {
        let recordSample = frecordParseCgroupMemory(
            "@@ cgroup v1\n@@ cgroup v2\n@@ file memory.current\n93\n@@ file memory.current MISSING\n17\n\
             @@ file memory.max\nmax\n@@ file memory.events\noom invalid\noom 4\noom_kill 0\n\
             @@ file memory.stat\nanon 8\nanon 0\nanon -5\ninactive_file 0").unwrap();
        assert_eq!(recordSample.optionaliUsageBytes, None);
        assert_eq!(recordSample.optionaliWorkingSetBytes, None);
        assert_eq!(recordSample.sLimitKind, "unlimited");
        assert_eq!(recordSample.optionaliOomCount, None);
        assert_eq!(recordSample.optionaliOomKillCount, Some(0));
        assert_eq!(recordSample.optionaliAnonBytes, Some(0));
        assert_eq!(recordSample.optionaliInactiveFileBytes, Some(0));
        let recordUnknown = frecordParseCgroupMemory("@@ cgroup v3\n@@ file memory.stat\nanon 2").unwrap();
        assert_eq!(recordUnknown, frecordParseCgroupMemory("").unwrap());
        assert_eq!(recordUnknown.sLimitKind, "unknown");
        assert_eq!(recordUnknown.optionaliOomKillCount, None);
        assert_eq!(recordUnknown.optionaliAnonBytes, None);
    }

    #[test]
    fn fnKeepPythonMemoryIntegerRulesSeparateFromDigitOnlyStatistics() {
        let recordSample = frecordParseCgroupMemory(
            "@@ cgroup v2\r\n@@ file memory.current\n+１_٢٣\u{2028}@@ file memory.events\noom\u{a0}١_٢\noom_kill 1__0\n\
             @@ file memory.stat\nanon ９\nfile 1_0\nshmem +4\ninactive_file ２０").unwrap();
        assert_eq!(recordSample.optionaliUsageBytes, Some(123));
        assert_eq!(recordSample.optionaliOomCount, Some(12));
        assert_eq!(recordSample.optionaliOomKillCount, None);
        assert_eq!(recordSample.optionaliAnonBytes, Some(9));
        assert_eq!(recordSample.optionaliFileBytes, None);
        assert_eq!(recordSample.optionaliShmemBytes, None);
        assert_eq!(recordSample.optionaliWorkingSetBytes, Some(103));
        assert_eq!(frecordParseCgroupMemory("@@ cgroup v2\n@@ file memory.stat\nanon ²"),
            Err(CgroupMemoryError::InvalidStatistic));
        assert_eq!(foptionaliParseCount("18446744073709551615"), Ok(Some(i128::from(u64::MAX))));
        assert_eq!(foptionaliParseCount(&"9".repeat(40)), Err(CgroupMemoryError::NumberOutOfRange));
        assert_eq!(foptionaliParseCount(&"0".repeat(4301)), Ok(None));
    }
}
