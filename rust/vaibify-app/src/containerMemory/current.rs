//! The memory monitor evaluates freshness when the reader asks.
#![forbid(unsafe_code)]

use crate::calendarClock::foptionaliReadUtcMicroseconds;
use crate::cgroupMemory::{CgroupMemoryError, frecordParseCgroupMemory};
use crate::pendingContainerReads::I_MEMORY_READ_TIMEOUT_SECONDS;
use super::{MemoryHistory, MemoryMeasurement, S_RAISE_CONTAINER_LIMIT};

pub(super) const I_SAMPLE_INTERVAL_SECONDS: u64 = 15;
const I_STALE_AFTER_SECONDS: u64 = 3 * I_SAMPLE_INTERVAL_SECONDS;

fn foptionaldReadAge(sStamp: &str, sNow: &str) -> Option<f64> {
    let iElapsed = foptionaliReadUtcMicroseconds(sNow)? - foptionaliReadUtcMicroseconds(sStamp)?;
    // Convert the exact decimal seconds once, as Python does for total_seconds.
    format!("{}e-6", iElapsed.max(0)).parse().ok()
}

pub(crate) fn fsFormatBytes(iBytes: i128) -> String {
    fsFormatByteAmount(iBytes as f64)
}

pub(crate) fn fsFormatByteAmount(dBytes: f64) -> String {
    if dBytes < 1048576.0 { return format!("{} KB", (dBytes / 1024.0).round_ties_even() as i128); }
    if dBytes < 1073741824.0 { return format!("{} MB", (dBytes / 1048576.0).round_ties_even() as i128); }
    let sAmount = format!("{:.1}", dBytes / 1073741824.0);
    format!("{} GB", sAmount.strip_suffix(".0").unwrap_or(&sAmount))
}

pub(super) fn fsCountProcesses(iCount: i128) -> String {
    if iCount == 1 { "1 process".into() } else { format!("{iCount} processes") }
}

pub(crate) fn fsDescribeKillCount(iCount: i128) -> String {
    if iCount == 0 { String::new() } else { format!("{} killed for lack of memory", fsCountProcesses(iCount)) }
}

fn ftDescribeUnknown(sReason: &str) -> (&'static str, String, String) {
    ("unknown", format!("Memory could not be checked: {sReason}."), "Memory unknown".into())
}

fn ftDescribeReading(recordCurrent: &MemoryMeasurement) -> (&'static str, String, String) {
    let recordSample = &recordCurrent.recordSample;
    let optionalsUsed = recordSample.optionaliWorkingSetBytes.map(fsFormatBytes);
    if recordSample.sLimitKind == "unlimited" {
        return match optionalsUsed {
            Some(sUsed) => ("ok", format!("No memory limit. About {sUsed} is in use (an estimate of the working set)."),
                format!("Memory ~{sUsed} · no limit")),
            None => ("ok", "No memory limit.".into(), "Memory · no limit".into()),
        };
    }
    let ("finite", Some(sUsed), Some(iLimit)) =
        (recordSample.sLimitKind, optionalsUsed, recordSample.optionaliLimitBytes)
    else { return ftDescribeUnknown("the container's memory figures were incomplete"); };
    let sLimit = fsFormatBytes(iLimit);
    let sAmount = sUsed.split_once(' ').map_or(sUsed.as_str(), |(sNumber, _)| sNumber);
    let sChip = format!("Memory ~{sAmount} / {sLimit}");
    if recordCurrent.bNear {
        ("near", format!("Memory in use is near this container's limit: about {sUsed} of {sLimit} (an estimate). \
            At the limit the kernel kills a process in the container. {S_RAISE_CONTAINER_LIMIT}"), sChip)
    } else {
        ("ok", format!("About {sUsed} of this container's {sLimit} memory limit is in use \
            (an estimate of the working set)."), sChip)
    }
}

fn ftDescribeLevel(
    optionalrecordCurrent: Option<&MemoryMeasurement>, optionaldAge: Option<f64>, bAwaiting: bool,
) -> (&'static str, String, String) {
    let Some(recordCurrent) = optionalrecordCurrent else {
        if bAwaiting {
            return ("pending", format!("Checking memory: this container has not been measured since it was opened. \
                The hub measures each open container every {I_SAMPLE_INTERVAL_SECONDS} seconds."), "Checking Memory".into());
        }
        return ftDescribeUnknown(&format!(
            "no measurement has arrived, though one is due within {I_STALE_AFTER_SECONDS} seconds of opening it"));
    };
    match recordCurrent.sState {
        "timeout" => ftDescribeUnknown(&format!("the container did not answer within {I_MEMORY_READ_TIMEOUT_SECONDS} seconds")),
        "notRunning" => ftDescribeUnknown("the container is not running"),
        "gone" => ftDescribeUnknown("Docker no longer has this container"),
        "measured" if optionaldAge.is_none_or(|dAge| dAge > I_STALE_AFTER_SECONDS as f64) =>
            ftDescribeUnknown(&format!("the last measurement is {} seconds old", optionaldAge.unwrap_or_default() as i64)),
        "measured" => ftDescribeReading(recordCurrent),
        _ if recordCurrent.sReason.is_empty() => ftDescribeUnknown("the reason is unknown"),
        _ => ftDescribeUnknown(&recordCurrent.sReason),
    }
}

fn fjsonDescribeFields(optionalrecordCurrent: Option<&MemoryMeasurement>) -> Result<serde_json::Value, CgroupMemoryError> {
    if let Some(recordCurrent) = optionalrecordCurrent {
        return serde_json::to_value(recordCurrent).map_err(|_| CgroupMemoryError::NumberOutOfRange);
    }
    let mut jsonEmpty = serde_json::json!(frecordParseCgroupMemory("")?);
    jsonEmpty["sState"] = "noSampleYet".into();
    jsonEmpty["sReason"] = "".into();
    jsonEmpty["sSampledIso"] = "".into();
    jsonEmpty["bNear"] = false.into();
    jsonEmpty["sNearSinceIso"] = "".into();
    Ok(jsonEmpty)
}

impl MemoryHistory {
    pub(crate) fn ftDescribeCurrentMemory(
        &self, sNow: &str, bHostProject: bool,
    ) -> Result<(serde_json::Value, i128), CgroupMemoryError> {
        if bHostProject {
            return Ok((serde_json::json!({
                "sState":"", "sLevel":"notApplicable", "sChipText":"",
                "sSentence":"This project runs on the host, outside any container, so vaibify does not watch its memory."
            }), 0));
        }
        let iKills = self.listIncidents.iter().try_fold(0_i128, |iTotal, recordEvent|
            iTotal.checked_add(recordEvent.iKillCount)).ok_or(CgroupMemoryError::NumberOutOfRange)?;
        let optionalrecordCurrent = self.optionalrecordCurrent.as_ref();
        let bAwaiting = optionalrecordCurrent.is_none() && foptionaldReadAge(&self.sWatchedSinceIso, sNow)
            .is_some_and(|dAge| dAge <= I_STALE_AFTER_SECONDS as f64);
        let optionaldAge = optionalrecordCurrent.and_then(|recordCurrent| foptionaldReadAge(&recordCurrent.sSampledIso, sNow));
        let (sLevel, sSentence, mut sChipText) = ftDescribeLevel(optionalrecordCurrent, optionaldAge, bAwaiting);
        if iKills != 0 { sChipText.push_str(&format!(" · {} killed", fsCountProcesses(iKills))); }
        let mut jsonCurrent = fjsonDescribeFields(optionalrecordCurrent)?;
        jsonCurrent["fSampleAgeSeconds"] = optionaldAge.into();
        jsonCurrent["bAwaitingFirstSample"] = bAwaiting.into();
        jsonCurrent["sLevel"] = sLevel.into();
        jsonCurrent["sSentence"] = sSentence.into();
        jsonCurrent["sChipText"] = sChipText.into();
        Ok((jsonCurrent, iKills))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use super::super::{ContainerMemoryStore, MemoryReadFailure};
    use vaibify_domain::resourceIdentity::ResourceName;

    const S_STAMP: &str = "2026-10-09T22:30:00+05:30";
    const S_THRESHOLD: &str = "2026-10-09T17:00:45+00:00";
    const S_OVERDUE: &str = "2026-10-09T17:00:45.000001+00:00";

    #[test]
    fn fnExpirePendingAndMeasuredMemoryOnlyAfterTheLastToleratedMicrosecond() {
        let sName = ResourceName::fsCreate("fixture-owner".into());
        let recordStore = ContainerMemoryStore::default();
        recordStore.fnNoteWatchBegan(&sName, S_STAMP);
        let recordOpened = recordStore.foptionalrecordReadHistory(&sName).unwrap();
        let (jsonPending, _) = recordOpened.ftDescribeCurrentMemory(S_THRESHOLD, false).unwrap();
        assert_eq!(jsonPending["sChipText"], "Checking Memory");
        assert_eq!(jsonPending["bAwaitingFirstSample"], true);
        assert_eq!(jsonPending["fSampleAgeSeconds"], serde_json::Value::Null);
        assert!(jsonPending.get("sContainerId").is_none());
        let (jsonLate, _) = recordOpened.ftDescribeCurrentMemory(S_OVERDUE, false).unwrap();
        assert_eq!(jsonLate["sLevel"], "unknown");
        assert_eq!(jsonLate["bAwaitingFirstSample"], false);
        let recordSample = frecordParseCgroupMemory(
            "@@ cgroup v2\n@@ file memory.current\n910\n@@ file memory.max\n1000\n@@ file memory.stat\ninactive_file 10").unwrap();
        recordStore.fnRecordMeasurement(&sName, &"da58".repeat(16), recordSample, (None, false), S_STAMP).unwrap();
        let recordMeasured = recordStore.foptionalrecordReadHistory(&sName).unwrap();
        let (jsonFresh, _) = recordMeasured.ftDescribeCurrentMemory(S_THRESHOLD, false).unwrap();
        assert_eq!(jsonFresh["sLevel"], "near");
        assert_eq!(jsonFresh["fSampleAgeSeconds"], 45.0);
        let (jsonStale, _) = recordMeasured.ftDescribeCurrentMemory(S_OVERDUE, false).unwrap();
        assert_eq!(jsonStale["sLevel"], "unknown");
        assert_eq!(jsonStale["sChipText"], "Memory unknown");
        assert_eq!(jsonStale["fSampleAgeSeconds"], 45.000001);
        assert_eq!(jsonStale["iWorkingSetBytes"], 900);
        assert_eq!(recordMeasured.ftDescribeCurrentMemory(S_THRESHOLD, false).unwrap().0, jsonFresh);
    }

    #[test]
    fn fnKeepIncidentCountsVisibleAfterFailureButExcludeThemOnTheHost() {
        let sName = ResourceName::fsCreate("fixture-owner".into());
        let recordStore = ContainerMemoryStore::default();
        let sNew = "c321".repeat(16);
        recordStore.fnRecordExitedOomKill(&sName, &"da58".repeat(16), S_STAMP);
        recordStore.fnNoteWatchBegan(&sName, S_STAMP);
        let recordOpened = recordStore.foptionalrecordReadHistory(&sName).unwrap();
        let (jsonPending, iOne) = recordOpened.ftDescribeCurrentMemory(S_THRESHOLD, false).unwrap();
        assert_eq!(jsonPending["sChipText"], "Checking Memory · 1 process killed");
        assert_eq!(fsDescribeKillCount(iOne), "1 process killed for lack of memory");
        recordStore.fnRecordExitedOomKill(&sName, &"f1a2".repeat(16), S_STAMP);
        recordStore.fnRecordFailure(&sName, &sNew, MemoryReadFailure::Timeout, "", S_THRESHOLD);
        let recordFailed = recordStore.foptionalrecordReadHistory(&sName).unwrap();
        let (jsonFailed, iBoth) = recordFailed.ftDescribeCurrentMemory(S_STAMP, false).unwrap();
        assert_eq!(jsonFailed["sChipText"], "Memory unknown · 2 processes killed");
        assert_eq!(jsonFailed["sContainerId"], sNew);
        assert_eq!(jsonFailed["sSentence"], "Memory could not be checked: the container did not answer within 5 seconds.");
        assert_eq!(jsonFailed["fSampleAgeSeconds"], 0.0);
        assert_eq!(fsDescribeKillCount(iBoth), "2 processes killed for lack of memory");
        let (jsonHost, iNone) = recordFailed.ftDescribeCurrentMemory(S_THRESHOLD, true).unwrap();
        assert_eq!(jsonHost["sLevel"], "notApplicable");
        assert!(jsonHost.get("sContainerId").is_none());
        assert_eq!(fsDescribeKillCount(iNone), "");
    }

    #[test]
    fn fnRoundTheElapsedSecondsOnlyOnceForWidelySeparatedDates() {
        let optionaldAge = foptionaldReadAge("1000-01-01T00:00:00+00:00", "2000-01-01T00:00:00.000002+00:00");
        assert_eq!(optionaldAge, Some(31556908800.0_f64.next_up()));
    }

    #[test]
    fn fnAccumulateMoreThanOneFullCounterAcrossContainerIds() {
        let sName = ResourceName::fsCreate("fixture-owner".into());
        let recordStore = ContainerMemoryStore::default();
        recordStore.fnRecordExitedOomKill(&sName, &"da58".repeat(16), S_STAMP);
        let recordSample = frecordParseCgroupMemory(
            "@@ cgroup v2\n@@ file memory.current\n18446744073709551615\n@@ file memory.max\nmax\n\
             @@ file memory.stat\ninactive_file 0\n@@ file memory.events\noom_kill 18446744073709551615").unwrap();
        recordStore.fnRecordMeasurement(&sName, &"f1a2".repeat(16), recordSample, (None, false), S_STAMP).unwrap();
        let recordHistory = recordStore.foptionalrecordReadHistory(&sName).unwrap();
        let (jsonCurrent, iKills) = recordHistory.ftDescribeCurrentMemory(S_THRESHOLD, false).unwrap();
        assert_eq!(jsonCurrent["iUsageBytes"].as_u64(), Some(u64::MAX));
        assert_eq!(jsonCurrent["iOomKillCount"].as_u64(), Some(u64::MAX));
        assert_eq!(iKills, 1_i128 << 64);
        let recordReport = recordHistory.frecordDescribeMemory(&sName, S_THRESHOLD, false).unwrap();
        let sReport = serde_json::to_string(&recordReport).unwrap();
        assert!(sReport.contains("\"iKillCount\":18446744073709551616"));
        assert_eq!(jsonCurrent["sChipText"], "Memory ~17179869184 GB · no limit · 18446744073709551616 processes killed");
    }

    #[test]
    fn fnRoundMemoryInBinaryUnitsAtEvenTiesAndUnitBoundaries() {
        for (iBytes, sExpected) in [
            (512, "0 KB"), (1536, "2 KB"), (2560, "2 KB"),
            ((1 << 20) - 1, "1024 KB"), (1 << 20, "1 MB"), (5 << 19, "2 MB"),
            ((1 << 30) - 1, "1024 MB"), (1 << 30, "1 GB"), (5 << 28, "1.2 GB"), (7 << 28, "1.8 GB"),
        ] { assert_eq!(fsFormatBytes(iBytes), sExpected); }
    }
}
