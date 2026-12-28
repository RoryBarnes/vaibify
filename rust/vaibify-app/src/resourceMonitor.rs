//! Monitor readings for a container already authorized by the caller.
#![forbid(unsafe_code)]

use std::future::Future;
use std::time::Duration;
use serde::{Deserialize, Serialize};
use crate::pendingContainerReads::foptionalgenericAwaitRead;

const RECORD_DISK_TIMEOUT: Duration = Duration::from_secs(10);

#[derive(Debug, Default, Deserialize, Serialize)]
pub(crate) struct FilesystemUsage {
    pub(crate) iTotalBytes: i128,
    pub(crate) iUsedBytes: i128,
    pub(crate) iFreeBytes: i128,
}

pub(crate) enum FilesystemReadError {
    Timeout,
    Parse,
    Daemon,
    Response { iStatusCode: u16, sMessage: String },
}

impl FilesystemReadError {
    fn fsDescribeFailure(&self) -> &'static str {
        match self {
            Self::Timeout => "timeout",
            Self::Parse => "parse-error",
            Self::Response { iStatusCode: 404, .. } => "container-not-running",
            Self::Response { iStatusCode: 409, sMessage } if sMessage.to_lowercase().contains("not running") => {
                "container-not-running"
            }
            _ => "daemon-unreachable",
        }
    }
}

#[derive(Debug, Default, Serialize)]
pub(crate) struct DiskReport {
    bAvailable: bool,
    sReason: &'static str,
    #[serde(flatten)]
    recordUsage: FilesystemUsage,
    #[serde(rename = "fFreeFraction")]
    dFreeFraction: f64,
    sTotalHuman: String,
    sUsedHuman: String,
    sFreeHuman: String,
}

fn fsFormatDiskBytes(iBytes: i128) -> String {
    let mut dAmount = iBytes as f64;
    for sUnit in ["B", "KiB", "MiB", "GiB", "TiB"] {
        if dAmount < 1024.0 { return format!("{dAmount:.1} {sUnit}"); }
        dAmount /= 1024.0;
    }
    format!("{dAmount:.1} PiB")
}

impl DiskReport {
    fn frecordDescribeUsage(recordUsage: FilesystemUsage) -> Self {
        let dFreeFraction = if recordUsage.iTotalBytes > 0 {
            recordUsage.iFreeBytes as f64 / recordUsage.iTotalBytes as f64
        } else { 0.0 };
        Self {
            bAvailable: true, sReason: "", dFreeFraction,
            sTotalHuman: fsFormatDiskBytes(recordUsage.iTotalBytes),
            sUsedHuman: fsFormatDiskBytes(recordUsage.iUsedBytes),
            sFreeHuman: fsFormatDiskBytes(recordUsage.iFreeBytes),
            recordUsage,
        }
    }

    pub(crate) fn fbIsDiskWarning(&self) -> bool {
        self.bAvailable && self.dFreeFraction < 0.10
    }
}

pub(crate) async fn frecordReadDiskUsage<F, R>(sContainerId: String, genericRead: F) -> DiskReport
where
    F: FnOnce(String, &'static str) -> R + Send + 'static,
    R: Future<Output = Result<FilesystemUsage, FilesystemReadError>> + Send + 'static,
{
    let futureRead = async move { genericRead(sContainerId, "/").await };
    let errorRead = match foptionalgenericAwaitRead(RECORD_DISK_TIMEOUT, futureRead).await {
        Ok(Some(Ok(recordUsage))) => return DiskReport::frecordDescribeUsage(recordUsage),
        Ok(Some(Err(errorRead))) => errorRead,
        Ok(None) => FilesystemReadError::Timeout,
        Err(_) => FilesystemReadError::Daemon,
    };
    DiskReport { sReason: errorRead.fsDescribeFailure(), ..DiskReport::default() }
}

pub(crate) enum StatisticsReadError {
    Timeout,
    Daemon,
    Rejected { sStderr: String },
}

impl StatisticsReadError {
    fn fsDescribeFailure(&self) -> &'static str {
        if let Self::Timeout = self { return "timeout"; }
        if let Self::Rejected { sStderr } = self {
            let sLower = sStderr.to_lowercase();
            if !sLower.contains("cannot connect to the docker daemon")
                && (sLower.contains("no such container") || sLower.contains("is not running")) {
                return "container-not-running";
            }
        }
        "daemon-unreachable"
    }
}

#[derive(Debug, Serialize)]
pub(crate) struct MonitorReport {
    bAvailable: bool,
    sReason: &'static str,
    #[serde(rename = "fCpuPercent")]
    dCpuPercent: f64,
    #[serde(rename = "fMemoryPercent")]
    dMemoryPercent: f64,
    sMemoryUsage: String,
    sMemoryLimit: String,
    #[serde(rename = "dictDisk")]
    recordDisk: DiskReport,
    bDiskWarning: bool,
    sMemoryKillText: String,
}

fn foptionaldReadFiniteNumber(sText: &str) -> Option<f64> {
    let sNumber = crate::pythonCharacters::foptionalsNormalizePythonNumber(sText.trim())?;
    sNumber.parse::<f64>().ok().filter(|dValue| dValue.is_finite())
}

fn fbIsReadableMemorySize(sText: &str) -> bool {
    let sUpper = sText.to_ascii_uppercase();
    for sUnit in ["KIB", "MIB", "GIB", "TIB", "PIB", "EIB", "KB", "MB", "GB", "TB", "PB", "EB", "B"] {
        if let Some(sNumber) = sUpper.strip_suffix(sUnit) {
            return foptionaldReadFiniteNumber(sNumber).is_some_and(|dAmount| dAmount >= 0.0);
        }
    }
    false
}

fn foptionaltParseStatistics(sOutput: &str) -> Option<(f64, f64, String, String)> {
    let jsonRaw: serde_json::Value = serde_json::from_str(sOutput).ok()?;
    let dCpu = foptionaldReadFiniteNumber(jsonRaw.get("CPUPerc")?.as_str()?.trim_end_matches('%'))?;
    let dMemory = foptionaldReadFiniteNumber(jsonRaw.get("MemPerc")?.as_str()?.trim_end_matches('%'))?;
    let (sUsage, sLimit) = jsonRaw.get("MemUsage")?.as_str()?.split_once('/')?;
    let (sUsage, sLimit) = (sUsage.trim(), sLimit.trim());
    if !fbIsReadableMemorySize(sUsage) || !fbIsReadableMemorySize(sLimit) { return None; }
    Some((dCpu, dMemory, sUsage.to_owned(), sLimit.to_owned()))
}

/// The authorized caller owns the stats process and its timeout. Read
/// the incident history after both observations, at the time of reporting.
pub(crate) async fn frecordReadMonitor<S, F, R, M>(
    sContainerId: &str, genericStatistics: S, genericRead: F, genericMemory: M,
) -> Result<MonitorReport, crate::cgroupMemory::CgroupMemoryError>
where
    S: AsyncFnOnce(&str) -> Result<String, StatisticsReadError>,
    F: FnOnce(String, &'static str) -> R + Send + 'static,
    R: Future<Output = Result<FilesystemUsage, FilesystemReadError>> + Send + 'static,
    M: AsyncFnOnce(&str) -> Result<crate::containerMemory::incident::MemoryReport, crate::cgroupMemory::CgroupMemoryError>,
{
    let resultStatistics = genericStatistics(sContainerId).await
        .map_err(|errorRead| errorRead.fsDescribeFailure())
        .and_then(|sOutput| foptionaltParseStatistics(&sOutput).ok_or("parse-error"));
    let recordDisk = frecordReadDiskUsage(sContainerId.to_owned(), genericRead).await;
    let recordMemory = genericMemory(sContainerId).await?;
    let (sReason, tReading) = match resultStatistics {
        Ok(tReading) => ("", tReading),
        Err(sReason) => (sReason, (0.0, 0.0, "0B".into(), "0B".into())),
    };
    let (dCpuPercent, dMemoryPercent, sMemoryUsage, sMemoryLimit) = tReading;
    Ok(MonitorReport {
        bAvailable: sReason.is_empty(), sReason, dCpuPercent, dMemoryPercent, sMemoryUsage, sMemoryLimit,
        bDiskWarning: recordDisk.fbIsDiskWarning(), recordDisk,
        sMemoryKillText: crate::containerMemory::current::fsDescribeKillCount(recordMemory.iKillCount),
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use tokio::sync::oneshot;

    fn frecordDescribeFixtureMemory(sId: &str) -> crate::containerMemory::incident::MemoryReport {
        let sName = vaibify_domain::resourceIdentity::ResourceName::fsCreate(sId.into());
        let mut recordReport = crate::containerMemory::MemoryHistory::default()
            .frecordDescribeMemory(&sName, "2026-01-01T00:00:00+00:00", false).unwrap();
        recordReport.iKillCount = 1;
        recordReport
    }

    #[tokio::test]
    async fn fnKeepDiskAndIncidentInformationAcrossUnavailableAndRecoveredStatistics() {
        let jsonBusy = json!({"CPUPerc": "235.50%", "MemPerc": "12.34%", "MemUsage": "512MiB / 4GiB"});
        let jsonIdle = json!({"CPUPerc": "0.00%", "MemPerc": "0.00%", "MemUsage": "0B / 4GiB"});
        let jsonPartial = json!({"MemPerc": "12.34%", "MemUsage": "512MiB / 4GiB"});
        for (jsonRaw, bAvailable, dCpu, dMemory, sUsage, sLimit) in [
            (jsonIdle, true, 0.0, 0.0, "0B", "4GiB"),
            (jsonPartial, false, 0.0, 0.0, "0B", "0B"),
            (jsonBusy, true, 235.5, 12.34, "512MiB", "4GiB"),
        ] {
            let recordReport = frecordReadMonitor("real-id", async |sId: &str| {
                assert_eq!(sId, "real-id");
                Ok(jsonRaw.to_string())
            }, |sId, sPath| async move {
                assert_eq!((sId.as_str(), sPath), ("real-id", "/"));
                Ok(FilesystemUsage { iTotalBytes: 100, iUsedBytes: 73, iFreeBytes: 9 })
            }, async |sId: &str| {
                assert_eq!(sId, "real-id");
                Ok(frecordDescribeFixtureMemory(sId))
            }).await.unwrap();
            assert_eq!(serde_json::to_value(recordReport).unwrap(), json!({
                "bAvailable": bAvailable, "sReason": (if bAvailable { "" } else { "parse-error" }),
                "fCpuPercent": dCpu, "fMemoryPercent": dMemory, "sMemoryUsage": sUsage, "sMemoryLimit": sLimit,
                "sMemoryKillText": "1 process killed for lack of memory", "bDiskWarning": true,
                "dictDisk": {"bAvailable": true, "sReason": "", "fFreeFraction": 0.09,
                    "iTotalBytes": 100, "iUsedBytes": 73, "iFreeBytes": 9,
                    "sTotalHuman": "100.0 B", "sUsedHuman": "73.0 B", "sFreeHuman": "9.0 B"}
            }));
        }
    }

    #[test]
    fn fnWithholdInvalidNumbersPartialUsageAndNonobjectReadings() {
        for sJson in ["bad json", "{}", "null", "[]", "123", r#""bad""#] {
            assert_eq!(foptionaltParseStatistics(sJson), None, "{sJson}");
        }
        let jsonGood = json!({"CPUPerc":"15.2%", "MemPerc":"23%", "MemUsage":"1.2 GiB / 4 GiB"});
        assert_eq!(foptionaltParseStatistics(&jsonGood.to_string()).unwrap(),
            (15.2, 23.0, "1.2 GiB".into(), "4 GiB".into()));
        for sKey in ["MemPerc", "CPUPerc", "MemUsage"] {
            let mut jsonPartial = jsonGood.clone();
            let _ = jsonPartial.as_object_mut().unwrap().remove(sKey);
            assert!(foptionaltParseStatistics(&jsonPartial.to_string()).is_none());
            for jsonValue in [json!(null), json!(4), json!(""), json!("--"), json!("bad%"),
                json!("NaN%"), json!("Inf"), json!("-Inf%"), json!("1e400"), json!("-- / --"),
                json!("1MiB / --"), json!("bad / 2GiB"), json!(" / 2GiB")] {
                jsonPartial[sKey] = jsonValue;
                assert_eq!(foptionaltParseStatistics(&jsonPartial.to_string()), None, "{jsonPartial}");
            }
        }
    }

    #[tokio::test]
    async fn fnDistinguishStatsTransportErrorsFromDiskFailure() {
        for (errorRead, sReason) in [
            (StatisticsReadError::Daemon, "daemon-unreachable"),
            (StatisticsReadError::Timeout, "timeout"),
            (StatisticsReadError::Rejected { sStderr: "No such container".into() }, "container-not-running"),
            (StatisticsReadError::Rejected { sStderr: "It IS NOT RUNNING".into() }, "container-not-running"),
            (StatisticsReadError::Rejected { sStderr: "unrecognized".into() }, "daemon-unreachable"),
            (StatisticsReadError::Rejected { sStderr: "Cannot connect to the Docker daemon, no such container".into() },
                "daemon-unreachable"),
        ] {
            let recordReport = frecordReadMonitor("id", async move |_: &str| Err(errorRead),
                |_, _| async { Err(FilesystemReadError::Parse) },
                async |sId: &str| Ok(frecordDescribeFixtureMemory(sId))).await.unwrap();
            assert!(!recordReport.bAvailable);
            assert_eq!(recordReport.sReason, sReason);
            assert_eq!(recordReport.recordDisk.sReason, "parse-error");
            assert!(!recordReport.bDiskWarning);
        }
    }

    #[tokio::test]
    async fn fnReadOnlyTheRequestedContainerRootAndKeepReservedSpaceSeparate() {
        let recordDisk = frecordReadDiskUsage("container-id".into(), |sId, sPath| async move {
            assert_eq!((sId.as_str(), sPath), ("container-id", "/"));
            Ok(FilesystemUsage { iTotalBytes: 10240, iUsedBytes: 6144, iFreeBytes: 1024 })
        }).await;
        assert_eq!(serde_json::to_value(&recordDisk).unwrap(), json!({
            "bAvailable": true, "sReason": "", "fFreeFraction": 0.1,
            "iTotalBytes": 10240, "iUsedBytes": 6144, "iFreeBytes": 1024,
            "sTotalHuman": "10.0 KiB", "sUsedHuman": "6.0 KiB", "sFreeHuman": "1.0 KiB"
        }));
        assert!(!recordDisk.fbIsDiskWarning());
    }

    #[test]
    fn fnWarnOnlyBelowOneTenthAndPreserveZeroTotalBehavior() {
        for (iTotalBytes, iFreeBytes, dExpected, bWarning) in [
            (100, 9, 0.09, true), (100, 11, 0.11, false), (0, 12, 0.0, true),
        ] {
            let recordDisk = DiskReport::frecordDescribeUsage(FilesystemUsage { iTotalBytes, iUsedBytes: 0, iFreeBytes });
            assert_eq!(recordDisk.dFreeFraction, dExpected);
            assert_eq!(recordDisk.fbIsDiskWarning(), bWarning);
        }
    }

    #[test]
    fn fnReportByteCountsPastTheUnsignedWordAndRoundAtBinaryUnits() {
        let sPayload = r#"{"iTotalBytes":18446744073709551616,"iUsedBytes":1310720,"iFreeBytes":1023}"#;
        let recordDisk = DiskReport::frecordDescribeUsage(serde_json::from_str(sPayload).unwrap());
        assert!(serde_json::to_string(&recordDisk).unwrap().contains(r#""iTotalBytes":18446744073709551616,"#));
        assert_eq!(recordDisk.sTotalHuman, "16384.0 PiB");
        assert_eq!(recordDisk.sUsedHuman, "1.2 MiB");
        assert_eq!(recordDisk.sFreeHuman, "1023.0 B");
        assert_eq!(fsFormatDiskBytes(1 << 30), "1.0 GiB");
        assert_eq!(fsFormatDiskBytes(1 << 40), "1.0 TiB");
    }

    #[tokio::test]
    async fn fnDistinguishMissingCountsFromUnavailableOrStoppedContainers() {
        for (errorRead, sReason) in [
            (FilesystemReadError::Response { iStatusCode: 404, sMessage: String::new() }, "container-not-running"),
            (FilesystemReadError::Response { iStatusCode: 409, sMessage: "NOT RUNNING".into() }, "container-not-running"),
            (FilesystemReadError::Response { iStatusCode: 409, sMessage: "busy".into() }, "daemon-unreachable"),
            (FilesystemReadError::Response { iStatusCode: 500, sMessage: "not running".into() }, "daemon-unreachable"),
            (FilesystemReadError::Daemon, "daemon-unreachable"),
            (FilesystemReadError::Timeout, "timeout"),
        ] {
            let recordDisk = frecordReadDiskUsage("id".into(), |_, _| async move { Err(errorRead) }).await;
            assert!(!recordDisk.bAvailable);
            assert_eq!(recordDisk.sReason, sReason);
            assert!(!recordDisk.fbIsDiskWarning());
        }
        let recordDisk = frecordReadDiskUsage("id".into(), |_, _| async {
            serde_json::from_str(r#"{"iUsedBytes":10,"iTotalBytes":100}"#).map_err(|_| FilesystemReadError::Parse)
        }).await;
        assert_eq!(serde_json::to_value(&recordDisk).unwrap(), json!({
            "bAvailable": false, "sReason": "parse-error", "fFreeFraction": 0.0,
            "iTotalBytes": 0, "iUsedBytes": 0, "iFreeBytes": 0,
            "sTotalHuman": "", "sUsedHuman": "", "sFreeHuman": ""
        }));
        assert!(!recordDisk.fbIsDiskWarning());
    }

    #[tokio::test]
    async fn fnBoundTheDiskCallerWhileTheWorkerCanStillFinish() {
        assert_eq!(RECORD_DISK_TIMEOUT, Duration::from_secs(10));
        let (recordAllow, recordResume) = oneshot::channel();
        let (recordFinish, recordFinished) = oneshot::channel();
        let futureRead = frecordReadDiskUsage("id".into(), |_, _| async move {
            recordResume.await.unwrap();
            recordFinish.send(()).unwrap();
            Ok(FilesystemUsage::default())
        });
        let recordBefore = std::time::Instant::now();
        let recordDisk = tokio::time::timeout(Duration::from_secs(20), futureRead).await.unwrap();
        assert!(recordBefore.elapsed() >= Duration::from_secs(10));
        assert!(!recordDisk.bAvailable);
        assert_eq!(recordDisk.sReason, "timeout");
        recordAllow.send(()).unwrap();
        tokio::time::timeout(Duration::from_secs(3), recordFinished).await.unwrap().unwrap();
    }
}
