//! Memory readings and incident history for each container name.
//! Observations confer no authority to remove a container.
#![forbid(unsafe_code)]

pub(crate) mod current;
pub(crate) mod incident;
pub(crate) mod sampler;

use std::collections::{BTreeMap, BTreeSet};
use std::sync::{Mutex, PoisonError};
use std::time::Duration;
use vaibify_domain::resourceIdentity::ResourceName;
use crate::calendarClock::foptionalsNormalizeDockerTime;
use crate::pendingContainerReads::PendingContainerReads;
use crate::cgroupMemory::{CgroupMemoryError, CgroupMemorySample, frecordParseCgroupMemory};
use crate::dockerContainerRead::{
    DockerContainerObservation, DockerContainerSnapshot, fbIsLowercaseHexIdentifier, frecordInspectSelectedDockerContainer,
};

const S_RAISE_CONTAINER_LIMIT: &str = "To raise the limit, open Settings.";

fn foptionalsBorrowExitedId<'a>(recordSnapshot: &'a DockerContainerSnapshot, sTarget: &str) -> Option<&'a str> {
    let sId = recordSnapshot.optionalsContainerId.as_deref()?;
    let sName = recordSnapshot.optionalsDaemonName.as_deref()?;
    (recordSnapshot.sRequestedContainer == sTarget && sName.strip_prefix('/').unwrap_or(sName) == sTarget
        && recordSnapshot.optionalbRunning == Some(false) && recordSnapshot.bReportedExited
        && fbIsLowercaseHexIdentifier(sId, 64)).then_some(sId)
}

#[derive(Clone, Debug, Default, Eq, PartialEq, serde::Serialize)]
pub(crate) struct ExitedMemoryEvidence {
    bAnswered: bool,
    sContainerId: String,
    bOomKilled: bool,
    #[serde(rename = "iExitCode")]
    optionaliExitCode: Option<i64>,
    sFinishedIso: String,
    #[serde(skip)]
    bSameStoppedContainer: bool,
}

impl ExitedMemoryEvidence {
    fn fbConfirmsExitedOomKill(&self) -> bool {
        self.bSameStoppedContainer && self.bOomKilled
    }

    pub(crate) async fn frecordRead(
        recordDocker: bollard::Docker, sName: &ResourceName, recordPrior: &DockerContainerSnapshot,
    ) -> Self {
        let sTarget = sName.fsBorrowName();
        if !crate::resourceAcquisition::fbIsValidResourceName(sTarget) { return Self::default(); }
        let Some(sPriorId) = foptionalsBorrowExitedId(recordPrior, sTarget) else { return Self::default(); };
        let futureRead = frecordInspectSelectedDockerContainer(recordDocker, sTarget);
        let Ok(Ok(DockerContainerObservation::Present(recordSnapshot))) =
            tokio::time::timeout(Duration::from_secs(10), futureRead).await else { return Self::default(); };
        Self {
            bAnswered: true,
            bSameStoppedContainer: foptionalsBorrowExitedId(&recordSnapshot, sTarget) == Some(sPriorId),
            sContainerId: recordSnapshot.optionalsContainerId.unwrap_or_default(),
            bOomKilled: recordSnapshot.optionalbOomKilled.unwrap_or(false),
            optionaliExitCode: recordSnapshot.optionaliExitCode,
            sFinishedIso: recordSnapshot.optionalsFinishedAt.as_deref()
                .and_then(foptionalsNormalizeDockerTime).unwrap_or_default(),
        }
    }
}

#[derive(Clone, Debug, serde::Serialize)]
pub(crate) struct MemoryIncident {
    sIncidentId: String,
    sContainerId: String,
    sKind: &'static str,
    iKillCount: i128,
    sWindowStartIso: String,
    sWindowEndIso: String,
    bLimitEventInWindow: bool,
    sLimitKind: &'static str,
    #[serde(rename = "iLimitBytes")]
    optionaliLimitBytes: Option<i128>,
}

#[derive(Clone, Debug, serde::Serialize)]
struct MemoryBaseline {
    sContainerId: String,
    iOomKillCount: i128,
    #[serde(rename = "iOomCount")]
    optionaliOomCount: Option<i128>,
    sSampledIso: String,
}

#[derive(Clone, Debug, serde::Serialize)]
struct MemoryMeasurement {
    #[serde(flatten)]
    recordSample: CgroupMemorySample,
    sContainerId: String,
    sSampledIso: String,
    sState: &'static str,
    sReason: String,
    #[serde(rename = "bDockerReportsOomKilled")]
    optionalbDockerReportsOomKilled: Option<bool>,
    bNear: bool,
    sNearSinceIso: String,
}

#[derive(Clone, Debug, Default, serde::Serialize)]
pub(crate) struct MemoryHistory {
    sContainerId: String,
    #[serde(rename = "dictCurrent")]
    optionalrecordCurrent: Option<MemoryMeasurement>,
    #[serde(rename = "dictBaseline")]
    optionalrecordBaseline: Option<MemoryBaseline>,
    listIncidents: Vec<MemoryIncident>,
    sWatchedSinceIso: String,
    #[serde(skip)]
    sWatchedContainerId: String,
}

pub(crate) enum MemoryReadFailure {
    Gone,
    NotRunning,
    Timeout,
    Unreadable,
}

impl MemoryHistory {
    fn fnNoteWatchBegan(&mut self, sContainerId: &str, sNowIso: &str) {
        if self.sWatchedSinceIso.is_empty() || (!sContainerId.is_empty() && self.sWatchedContainerId != sContainerId) {
            self.sWatchedContainerId = sContainerId.to_owned();
            self.sWatchedSinceIso = sNowIso.to_owned();
        }
    }

    fn fnSelectContainer(&mut self, sContainerId: &str) {
        if !sContainerId.is_empty() && self.sContainerId != sContainerId {
            self.sContainerId = sContainerId.to_owned();
            self.optionalrecordCurrent = None;
            self.optionalrecordBaseline = None;
        }
    }

    fn fnAppendIncident(&mut self, recordIncident: MemoryIncident) {
        if !self.listIncidents.iter().any(|recordKnown| recordKnown.sIncidentId == recordIncident.sIncidentId) {
            self.listIncidents.push(recordIncident);
        }
    }

    fn fnFoldCounters(
        &mut self, sContainerId: &str, recordSample: &CgroupMemorySample, optionalsStartedAt: Option<&str>, sSampledIso: &str,
    ) -> Result<(), CgroupMemoryError> {
        let Some(iKills) = recordSample.optionaliOomKillCount else { return Ok(()); };
        let optionaltWindow = match &self.optionalrecordBaseline {
            None if iKills > 0 => Some(("beforeObservation", iKills,
                optionalsStartedAt.and_then(foptionalsNormalizeDockerTime).unwrap_or_default(), false)),
            Some(recordBefore) if iKills > recordBefore.iOomKillCount => Some(("oomKill",
                iKills.checked_sub(recordBefore.iOomKillCount).ok_or(CgroupMemoryError::NumberOutOfRange)?,
                recordBefore.sSampledIso.clone(), recordBefore.optionaliOomCount.zip(recordSample.optionaliOomCount)
                    .is_some_and(|(iBefore, iAfter)| iAfter > iBefore))),
            _ => None,
        };
        if let Some((sKind, iKillCount, sWindowStartIso, bLimitEventInWindow)) = optionaltWindow {
            self.fnAppendIncident(MemoryIncident {
                sIncidentId: format!("{sKind}:{sContainerId}:{iKills}"), sContainerId: sContainerId.to_owned(),
                sKind, iKillCount, sWindowStartIso, sWindowEndIso: sSampledIso.to_owned(), bLimitEventInWindow,
                sLimitKind: recordSample.sLimitKind, optionaliLimitBytes: recordSample.optionaliLimitBytes,
            });
        }
        self.optionalrecordBaseline = Some(MemoryBaseline {
            sContainerId: sContainerId.to_owned(), iOomKillCount: iKills,
            optionaliOomCount: recordSample.optionaliOomCount, sSampledIso: sSampledIso.to_owned(),
        });
        Ok(())
    }

    fn fbIsNearLimit(&self, recordSample: &CgroupMemorySample) -> bool {
        if recordSample.sLimitKind != "finite" { return false; }
        let bWasNear = self.optionalrecordCurrent.as_ref().is_some_and(|recordLast| recordLast.bNear);
        let Some((iLimit, iWorkingSet)) = recordSample.optionaliLimitBytes.zip(recordSample.optionaliWorkingSetBytes)
            else { return bWasNear; };
        if iLimit == 0 { return bWasNear; }
        let dThreshold = if bWasNear { 0.80 } else { 0.85 };
        // Python compares the integer to the float without rounding the integer first.
        iWorkingSet >= (dThreshold * iLimit as f64).ceil() as i128
    }
}

#[derive(Default)]
pub(crate) struct ContainerMemoryStore {
    recordReads: PendingContainerReads,
    lockSampling: tokio::sync::Mutex<()>,
    lockHistory: Mutex<BTreeMap<ResourceName, MemoryHistory>>,
}

impl ContainerMemoryStore {
    /// The state probe identified a running container. Suppression follows
    /// the name while the read itself always targets the observed ID.
    async fn fnMeasureRunningContainer<F, R>(
        &self, sName: &ResourceName, sContainerId: &str, tState: (Option<&str>, bool),
        genericRead: F, fsSampledAt: impl Fn() -> String,
    ) -> Result<(), CgroupMemoryError>
    where
        F: FnOnce(String) -> R + Send + 'static,
        R: std::future::Future<Output = std::io::Result<String>> + Send + 'static,
    {
        let sTarget = sContainerId.to_owned();
        let resultRead = self.recordReads.foptionalgenericReadWithDeadline(
            sName.fsBorrowName(), move || genericRead(sTarget)).await;
        let (errorRead, sReason) = match resultRead {
            Ok(Some(Ok(sMarked))) => {
                let recordSample = frecordParseCgroupMemory(&sMarked)?;
                return self.fnRecordMeasurement(sName, sContainerId, recordSample, tState, &fsSampledAt());
            }
            Ok(None) => (MemoryReadFailure::Timeout, ""),
            Ok(Some(Err(_))) => (MemoryReadFailure::Unreadable, "its memory files could not be read (OSError)"),
            Err(_) => (MemoryReadFailure::Unreadable, "its memory files could not be read (worker failed)"),
        };
        self.fnRecordFailure(sName, sContainerId, errorRead, sReason, &fsSampledAt());
        Ok(())
    }

    pub(crate) fn fnRecordExitedEvidence(&self, sName: &ResourceName, recordEvidence: &ExitedMemoryEvidence) {
        if !recordEvidence.fbConfirmsExitedOomKill() { return; }
        self.fnRecordExitedOomKill(sName, &recordEvidence.sContainerId, &recordEvidence.sFinishedIso);
    }

    fn fnRecordExitedOomKill(&self, sName: &ResourceName, sContainerId: &str, sFinishedIso: &str) {
        let mut dictHistory = self.lockHistory.lock().unwrap_or_else(PoisonError::into_inner);
        dictHistory.entry(sName.clone()).or_default().fnAppendIncident(MemoryIncident {
            sIncidentId: format!("exitedOomKilled:{sContainerId}"),
            sContainerId: sContainerId.to_owned(), sKind: "exitedOomKilled", iKillCount: 1,
            sWindowStartIso: sFinishedIso.to_owned(), sWindowEndIso: sFinishedIso.to_owned(),
            bLimitEventInWindow: false, sLimitKind: "unknown", optionaliLimitBytes: None,
        });
    }

    pub(crate) fn fnRecordMeasurement(
        &self, sName: &ResourceName, sContainerId: &str, recordSample: CgroupMemorySample,
        tState: (Option<&str>, bool), sSampledIso: &str,
    ) -> Result<(), CgroupMemoryError> {
        let (optionalsStartedAt, bOomKilled) = tState;
        let mut dictHistory = self.lockHistory.lock().unwrap_or_else(PoisonError::into_inner);
        let recordHistory = dictHistory.entry(sName.clone()).or_default();
        recordHistory.fnSelectContainer(sContainerId);
        recordHistory.fnFoldCounters(sContainerId, &recordSample, optionalsStartedAt, sSampledIso)?;
        let bNear = recordHistory.fbIsNearLimit(&recordSample);
        let sNearSinceIso = if bNear {
            recordHistory.optionalrecordCurrent.as_ref().filter(|recordLast| recordLast.bNear)
                .map_or(sSampledIso, |recordLast| &recordLast.sNearSinceIso)
        } else { "" };
        recordHistory.optionalrecordCurrent = Some(MemoryMeasurement {
            recordSample, sContainerId: sContainerId.to_owned(), sSampledIso: sSampledIso.to_owned(),
            sState: "measured", sReason: String::new(), optionalbDockerReportsOomKilled: Some(bOomKilled),
            bNear, sNearSinceIso: sNearSinceIso.to_owned(),
        });
        Ok(())
    }

    pub(crate) fn fnRecordFailure(
        &self, sName: &ResourceName, sContainerId: &str, errorRead: MemoryReadFailure, sReason: &str, sSampledIso: &str,
    ) {
        let sState = match errorRead {
            MemoryReadFailure::Gone => "gone",
            MemoryReadFailure::NotRunning => "notRunning",
            MemoryReadFailure::Timeout => "timeout",
            MemoryReadFailure::Unreadable => "unreadable",
        };
        let recordSample = frecordParseCgroupMemory("").expect("an empty read contains no invalid statistic");
        let mut dictHistory = self.lockHistory.lock().unwrap_or_else(PoisonError::into_inner);
        let recordHistory = dictHistory.entry(sName.clone()).or_default();
        recordHistory.fnSelectContainer(sContainerId);
        let optionalrecordPrevious = recordHistory.optionalrecordCurrent.take();
        recordHistory.optionalrecordCurrent = Some(MemoryMeasurement {
            recordSample, sContainerId: recordHistory.sContainerId.clone(), sSampledIso: sSampledIso.to_owned(),
            sState, sReason: sReason.to_owned(), optionalbDockerReportsOomKilled: None,
            bNear: optionalrecordPrevious.as_ref().is_some_and(|recordLast| recordLast.bNear),
            sNearSinceIso: optionalrecordPrevious.map(|recordLast| recordLast.sNearSinceIso).unwrap_or_default(),
        });
    }

    pub(crate) fn fnNoteWatchBegan(&self, sName: &ResourceName, sNowIso: &str) {
        let mut dictHistory = self.lockHistory.lock().unwrap_or_else(PoisonError::into_inner);
        dictHistory.entry(sName.clone()).or_default().fnNoteWatchBegan("", sNowIso);
    }

    /// Read after route authorization. Resolve the same first owner as the sampler,
    /// then release the registry before looking up host mode or formatting history.
    /// Serialize the typed report directly so totals can exceed a single u64.
    pub(crate) async fn frecordDescribeMemoryForContainerId(
        &self, lockRegistry: &tokio::sync::Mutex<vaibify_runtime::ownershipRegistry::RuntimeOwnershipRegistry>,
        sContainerId: &str, sNowIso: &str, fbIsHostProject: impl Fn(&ResourceName) -> bool,
    ) -> Result<incident::MemoryReport, CgroupMemoryError> {
        let optionalrecordOwner = lockRegistry.lock().await.foptionalrecordCaptureContainerOwner(sContainerId);
        self.frecordDescribeMemoryForTarget(optionalrecordOwner.as_ref(), sContainerId, sNowIso, fbIsHostProject)
    }

    /// A browser read can use its checked owner without awaiting a second lookup.
    pub(crate) fn frecordDescribeMemoryForTarget(
        &self, optionalrecordOwner: Option<&vaibify_runtime::ownershipRegistry::OwnershipSnapshot>,
        sContainerId: &str, sNowIso: &str, fbIsHostProject: impl Fn(&ResourceName) -> bool,
    ) -> Result<incident::MemoryReport, CgroupMemoryError> {
        let bOwned = optionalrecordOwner.is_some();
        let sName = optionalrecordOwner.map(|recordOwner| recordOwner.fsBorrowResourceName().clone())
            .unwrap_or_else(|| ResourceName::fsCreate(sContainerId.to_owned()));
        let bHostProject = fbIsHostProject(&sName);
        let mut recordHistory = if bHostProject {
            MemoryHistory::default()
        } else if bOwned {
            let mut dictHistory = self.lockHistory.lock().unwrap_or_else(PoisonError::into_inner);
            let recordStored = dictHistory.entry(sName.clone()).or_default();
            recordStored.fnNoteWatchBegan(sContainerId, sNowIso);
            recordStored.clone()
        } else {
            self.foptionalrecordReadHistory(&sName).unwrap_or_default()
        };
        if bOwned && !sContainerId.is_empty() {
            recordHistory.optionalrecordCurrent = recordHistory.optionalrecordCurrent
                .filter(|recordCurrent| recordCurrent.sContainerId == sContainerId);
        }
        recordHistory.frecordDescribeMemory(&sName, sNowIso, bHostProject)
    }

    pub(crate) fn fnForgetOpeningsOfUnownedNames(&self, setOwnedNames: &BTreeSet<ResourceName>) {
        let mut dictHistory = self.lockHistory.lock().unwrap_or_else(PoisonError::into_inner);
        for (sName, recordHistory) in dictHistory.iter_mut() {
            if !setOwnedNames.contains(sName) {
                recordHistory.sWatchedSinceIso.clear();
                recordHistory.sWatchedContainerId.clear();
                recordHistory.optionalrecordCurrent = None;
            }
        }
    }

    pub(crate) fn foptionalrecordReadHistory(&self, sName: &ResourceName) -> Option<MemoryHistory> {
        self.lockHistory.lock().unwrap_or_else(PoisonError::into_inner).get(sName).cloned()
    }

    #[cfg(test)]
    pub(crate) fn flistReadExitedIncidents(&self, sName: &ResourceName) -> Vec<serde_json::Value> {
        self.foptionalrecordReadHistory(sName).unwrap_or_default().listIncidents.into_iter()
            .filter(|recordIncident| recordIncident.sKind == "exitedOomKilled")
            .map(|recordIncident| serde_json::to_value(recordIncident).unwrap()).collect()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::dockerContainerRead::tests::{ftStartContainerProtocolFixture, flistFinishContainerProtocolFixture};

    fn fsMarkReadFixture(iUsage: u64) -> String {
        format!("@@ cgroup v2\n@@ file memory.current\n{iUsage}\n@@ file memory.max\n1000\n\
            @@ file memory.events\noom 0\noom_kill 0\n@@ file memory.stat\ninactive_file 10\n")
    }

    async fn fnSampleReadyFixture(recordStore: &ContainerMemoryStore, sName: &ResourceName, sId: &str, iUsage: u64) {
        let sExpected = sId.to_owned();
        recordStore.fnMeasureRunningContainer(sName, sId, (None, false), move |sTarget| async move {
            assert_eq!(sTarget, sExpected);
            Ok(fsMarkReadFixture(iUsage))
        }, || "fixture time".into()).await.unwrap();
        let recordCurrent = recordStore.foptionalrecordReadHistory(sName).unwrap().optionalrecordCurrent.unwrap();
        assert_eq!(recordCurrent.sContainerId, sId);
        assert_eq!(recordCurrent.sState, "measured");
        assert_eq!(recordCurrent.recordSample.optionaliUsageBytes, Some(i128::from(iUsage)));
        assert_eq!(recordCurrent.recordSample.optionaliWorkingSetBytes, Some(i128::from(iUsage) - 10));
    }

    pub(super) async fn fnWaitForReadSlot(recordStore: &ContainerMemoryStore, sName: &ResourceName) {
        tokio::time::timeout(Duration::from_secs(4), async {
            while recordStore.recordReads.fbHasPendingRead(sName.fsBorrowName()) { tokio::task::yield_now().await; }
        }).await.unwrap();
    }

    #[tokio::test]
    async fn fnSuppressAReplacementMemoryReadUntilTheTimedOutWorkerFinishes() {
        let sName = ResourceName::fsCreate("fixture-owner".into());
        let sPeer = ResourceName::fsCreate("fixture-peer".into());
        let sOld = "da58".repeat(16);
        let sNew = "f1a2".repeat(16);
        for bLateError in [false, true] {
            let recordStore = ContainerMemoryStore {
                recordReads: PendingContainerReads::frecordCreateFixture(Duration::from_millis(120)),
                ..Default::default()
            };
            fnSampleReadyFixture(&recordStore, &sName, &sOld, 101).await;
            let (recordEnter, recordEntered) = tokio::sync::oneshot::channel();
            let (recordRelease, recordWait) = tokio::sync::oneshot::channel();
            let futureSample = recordStore.fnMeasureRunningContainer(&sName, &sOld, (None, false), move |sTarget| async move {
                recordEnter.send(sTarget).unwrap();
                recordWait.await.unwrap();
                if bLateError { Err(std::io::Error::other("late fixture error")) }
                else { Ok(fsMarkReadFixture(999)) }
            }, || "timeout".into());
            tokio::time::timeout(Duration::from_secs(4), futureSample).await.unwrap().unwrap();
            assert_eq!(recordEntered.await.unwrap(), sOld);
            let recordHistory = recordStore.foptionalrecordReadHistory(&sName).unwrap();
            assert_eq!(recordHistory.optionalrecordBaseline.unwrap().iOomKillCount, 0);
            let recordTimeout = recordHistory.optionalrecordCurrent.unwrap();
            assert_eq!(recordTimeout.sState, "timeout");
            assert_eq!(recordTimeout.recordSample.optionaliUsageBytes, None);
            assert!(recordStore.recordReads.fbHasPendingRead(sName.fsBorrowName()));
            recordStore.fnMeasureRunningContainer(&sName, &sNew, (None, false),
                |_| async { panic!("unexpected second read") }, || "new ID".into()).await.unwrap();
            let recordReplacement = recordStore.foptionalrecordReadHistory(&sName).unwrap();
            assert!(recordReplacement.optionalrecordBaseline.is_none());
            let recordNew = recordReplacement.optionalrecordCurrent.unwrap();
            assert_eq!(recordNew.sContainerId, sNew);
            assert_eq!(recordNew.sState, "timeout");
            assert_eq!(recordNew.recordSample.optionaliWorkingSetBytes, None);
            fnSampleReadyFixture(&recordStore, &sPeer, &"c321".repeat(16), 301).await;
            let jsonBefore = serde_json::to_value(recordStore.foptionalrecordReadHistory(&sName)).unwrap();
            recordRelease.send(()).unwrap();
            fnWaitForReadSlot(&recordStore, &sName).await;
            assert_eq!(serde_json::to_value(recordStore.foptionalrecordReadHistory(&sName)).unwrap(), jsonBefore);
            fnSampleReadyFixture(&recordStore, &sName, &sNew, 201).await;
        }
    }

    #[tokio::test]
    async fn fnRetainAPendingMemoryReadWhenTheRequesterDrops() {
        let recordStore = ContainerMemoryStore::default();
        let sName = ResourceName::fsCreate("fixture-owner".into());
        let sOld = "da58".repeat(16);
        fnSampleReadyFixture(&recordStore, &sName, &sOld, 501).await;
        let jsonBefore = serde_json::to_value(recordStore.foptionalrecordReadHistory(&sName)).unwrap();
        let (recordEnter, recordEntered) = tokio::sync::oneshot::channel();
        let (recordRelease, recordWait) = tokio::sync::oneshot::channel();
        {
            let futureSample = recordStore.fnMeasureRunningContainer(&sName, &sOld, (None, false), move |sTarget| async move {
                recordEnter.send(sTarget).unwrap();
                recordWait.await.unwrap();
                Ok(fsMarkReadFixture(999))
            }, || panic!("unexpected sample after cancellation"));
            tokio::select! {
                _ = futureSample => panic!("unexpected early measurement"),
                resultEntered = recordEntered => assert_eq!(resultEntered.unwrap(), sOld),
            }
        }
        let optionaliSuppressed = recordStore.recordReads.foptionalgenericReadWithDeadline(sName.fsBorrowName(),
            || async { 53 }).await.unwrap();
        assert_eq!(optionaliSuppressed, None);
        assert_eq!(recordStore.recordReads.foptionalgenericReadWithDeadline("fixture-direct", || async { 21 }).await.unwrap(), Some(21));
        recordRelease.send(()).unwrap();
        fnWaitForReadSlot(&recordStore, &sName).await;
        assert_eq!(serde_json::to_value(recordStore.foptionalrecordReadHistory(&sName)).unwrap(), jsonBefore);
        fnSampleReadyFixture(&recordStore, &sName, &"f1a2".repeat(16), 601).await;
    }

    #[tokio::test]
    async fn fnKeepFailedMemoryReadsUnknownAndReleaseTheirSlots() {
        let recordStore = ContainerMemoryStore::default();
        let sName = ResourceName::fsCreate("fixture-owner".into());
        let sId = "da58".repeat(16);
        for bPanic in [false, true] {
            recordStore.fnMeasureRunningContainer(&sName, &sId, (None, false), move |_| async move {
                if bPanic { panic!("synthetic worker failure"); }
                Err(std::io::Error::other("private fixture error"))
            }, || "failure".into()).await.unwrap();
            let recordFailed = recordStore.foptionalrecordReadHistory(&sName).unwrap().optionalrecordCurrent.unwrap();
            assert_eq!(recordFailed.sState, "unreadable");
            assert_eq!(recordFailed.sReason, if bPanic { "its memory files could not be read (worker failed)" }
                else { "its memory files could not be read (OSError)" });
            assert_eq!(recordFailed.recordSample.optionaliUsageBytes, None);
            assert!(!recordStore.recordReads.fbHasPendingRead(sName.fsBorrowName()));
            fnSampleReadyFixture(&recordStore, &sName, &sId, 99).await;
        }
    }

    fn frecordParseMeasurement(iUsage: u64, sLimit: &str, sCounters: &str) -> CgroupMemorySample {
        frecordParseCgroupMemory(&format!(
            "@@ cgroup v2\n@@ file memory.current\n{iUsage}\n@@ file memory.max\n{sLimit}\n\
             @@ file memory.events\n{sCounters}\n@@ file memory.stat\ninactive_file 0\n")).unwrap()
    }

    #[test]
    fn fnTrackMemoryThresholdsAcrossFailuresAndUnknownMeasurements() {
        let recordStore = ContainerMemoryStore::default();
        let sName = ResourceName::fsCreate("fixture.watch".into());
        let sId = "41".repeat(32);
        for (iUsage, sLimit, sTime, bExpected, sSince) in [
            (849, "1000", "first", false, ""),
            (850, "1000", "second", true, "second"),
            (800, "1000", "third", true, "second"),
            (1, "0", "fourth", true, "second"),
            (799, "1000", "fifth", false, ""),
            (860, "1000", "sixth", true, "sixth"),
            (990, "max", "seventh", false, ""),
            (979983278915819903, "1152921504606846976", "large", false, ""),
            (979983278915819904, "1152921504606846976", "large-exact", true, "large-exact"),
        ] {
            let recordSample = frecordParseMeasurement(iUsage, sLimit, "oom_kill 0");
            recordStore.fnRecordMeasurement(&sName, &sId, recordSample, (None, true), sTime).unwrap();
            let recordCurrent = recordStore.foptionalrecordReadHistory(&sName).unwrap().optionalrecordCurrent.unwrap();
            assert_eq!((recordCurrent.bNear, recordCurrent.sNearSinceIso.as_str()), (bExpected, sSince), "{sTime}");
            assert_eq!(recordCurrent.optionalbDockerReportsOomKilled, Some(true));
            recordStore.fnRecordFailure(&sName, "", MemoryReadFailure::Timeout, "late", "later");
            let recordFailed = recordStore.foptionalrecordReadHistory(&sName).unwrap().optionalrecordCurrent.unwrap();
            assert_eq!(recordFailed.sContainerId, sId);
            assert_eq!((recordFailed.bNear, recordFailed.sNearSinceIso.as_str()), (bExpected, sSince));
            assert_eq!(recordFailed.recordSample.optionaliUsageBytes, None);
            assert_eq!(recordFailed.optionalbDockerReportsOomKilled, None);
            assert_eq!(recordFailed.sState, "timeout");
        }
    }

    #[test]
    fn fnKeepMemoryIncidentWindowsAcrossCounterGapsAndReplacement() {
        let recordStore = ContainerMemoryStore::default();
        let sName = ResourceName::fsCreate("fixture.windows".into());
        let sOriginal = "72".repeat(32);
        let sNext = "81".repeat(32);
        for (sId, sTime, sCounters) in [
            (&sOriginal, "one", "oom_kill 2\noom 4"),
            (&sOriginal, "two", "oom_kill 2\noom 5"),
            (&sOriginal, "gap", "oom 9"),
            (&sOriginal, "three", "oom_kill 5\noom 6"),
            (&sOriginal, "four", "oom_kill 6"),
            (&sOriginal, "five", "oom_kill 7\noom 8"),
            (&sOriginal, "reset", "oom_kill 0\noom 0"),
            (&sOriginal, "repeat", "oom_kill 5\noom 4"),
            (&sNext, "six", "oom_kill 1\noom 1"),
        ] {
            recordStore.fnRecordMeasurement(&sName, sId, frecordParseMeasurement(72, "100", sCounters),
                (Some("2024-02-29T03:04:05.987654321Z"), false), sTime).unwrap();
        }
        let recordHistory = recordStore.foptionalrecordReadHistory(&sName).unwrap();
        let recordBaseline = recordHistory.optionalrecordBaseline.unwrap();
        assert_eq!(recordBaseline.sContainerId, sNext);
        assert_eq!(recordBaseline.iOomKillCount, 1);
        let listIncidents = recordHistory.listIncidents;
        assert_eq!(listIncidents.len(), 5);
        assert_eq!(listIncidents[0].sKind, "beforeObservation");
        assert_eq!(listIncidents[0].sWindowStartIso, "2024-02-29T03:04:05.987654+00:00");
        assert_eq!(listIncidents[1].sIncidentId, format!("oomKill:{sOriginal}:5"));
        assert_eq!(listIncidents[1].iKillCount, 3);
        assert_eq!(listIncidents[1].sWindowStartIso, "two");
        assert_eq!(listIncidents[1].sWindowEndIso, "three");
        assert!(listIncidents[1].bLimitEventInWindow);
        assert!(!listIncidents[2].bLimitEventInWindow && !listIncidents[3].bLimitEventInWindow);
        assert_eq!(listIncidents[4].sIncidentId, format!("beforeObservation:{sNext}:1"));
    }

    #[test]
    fn fnCarryNearMemoryAcrossAnUnreadableWorkingSetUntilTheLimitIsUnknown() {
        let recordStore = ContainerMemoryStore::default();
        let sName = ResourceName::fsCreate("fixture.read".into());
        let sId = "8a".repeat(32);
        recordStore.fnRecordMeasurement(&sName, &sId, frecordParseMeasurement(93, "100", "oom_kill 4"),
            (None, false), "high").unwrap();
        for (sLimit, bNear) in [("100", true), ("unknown", false)] {
            let sRead = format!("@@ cgroup v2\n@@ file memory.current\n1\n@@ file memory.max\n{sLimit}\n@@ file memory.stat MISSING");
            recordStore.fnRecordMeasurement(&sName, &sId, frecordParseCgroupMemory(&sRead).unwrap(),
                (None, false), "later").unwrap();
            let recordHistory = recordStore.foptionalrecordReadHistory(&sName).unwrap();
            let recordCurrent = recordHistory.optionalrecordCurrent.unwrap();
            assert_eq!(recordCurrent.bNear, bNear);
            assert_eq!(recordCurrent.recordSample.optionaliWorkingSetBytes, None);
            assert_eq!(recordHistory.optionalrecordBaseline.unwrap().sSampledIso, "high");
        }
    }

    #[test]
    fn fnForgetClosedMemoryWatchWithoutRepeatingThePreviousIncident() {
        let recordStore = ContainerMemoryStore::default();
        let sName = ResourceName::fsCreate("fixture.closed".into());
        let sPeer = ResourceName::fsCreate("fixture.open".into());
        let sId = "73".repeat(32);
        recordStore.fnNoteWatchBegan(&sName, "first");
        recordStore.fnNoteWatchBegan(&sName, "again");
        recordStore.fnNoteWatchBegan(&sPeer, "peer");
        let recordSample = frecordParseMeasurement(90, "100", "oom_kill 1");
        recordStore.fnRecordMeasurement(&sName, &sId, recordSample.clone(), (None, false), "sample").unwrap();
        assert_eq!(recordStore.foptionalrecordReadHistory(&sName).unwrap().sWatchedSinceIso, "first");
        recordStore.fnForgetOpeningsOfUnownedNames(&BTreeSet::from([sPeer.clone()]));
        assert_eq!(recordStore.foptionalrecordReadHistory(&sPeer).unwrap().sWatchedSinceIso, "peer");
        let recordClosed = recordStore.foptionalrecordReadHistory(&sName).unwrap();
        assert!(recordClosed.optionalrecordCurrent.is_none() && recordClosed.sWatchedSinceIso.is_empty());
        assert_eq!(recordClosed.optionalrecordBaseline.unwrap().iOomKillCount, 1);
        recordStore.fnNoteWatchBegan(&sName, "reopen");
        recordStore.fnRecordMeasurement(&sName, &sId, recordSample, (None, false), "sample-new").unwrap();
        let recordReopened = recordStore.foptionalrecordReadHistory(&sName).unwrap();
        assert_eq!(recordReopened.sWatchedSinceIso, "reopen");
        assert_eq!(recordReopened.listIncidents.len(), 1);
        assert_eq!(recordReopened.listIncidents[0].sWindowEndIso, "sample");
        recordStore.fnRecordFailure(&sName, &"91".repeat(32), MemoryReadFailure::NotRunning, "", "replacement");
        let recordNext = recordStore.foptionalrecordReadHistory(&sName).unwrap();
        assert!(recordNext.optionalrecordBaseline.is_none());
        assert!(!recordNext.optionalrecordCurrent.unwrap().bNear);
        assert_eq!(recordNext.listIncidents.len(), 1);
    }

    #[test]
    fn fnNormalizeOnlyRepresentableDockerExitTimesWithoutChangingOffsets() {
        for (sInput, sExpected) in [
            (" 2024-02-29T09:08:07.123456999Z ", "2024-02-29T09:08:07.123456+00:00"),
            ("2000-02-29T09:08:07.1-05:30", "2000-02-29T09:08:07.100000-05:30"),
            ("1900-02-28T09:08:07.000000999+05:45", "1900-02-28T09:08:07+05:45"),
            ("2026-01-02T00:00:00-00:00", "2026-01-02T00:00:00+00:00"),
            ("2026-01-02T00:00:00", "2026-01-02T00:00:00+00:00"),
        ] {
            assert_eq!(foptionalsNormalizeDockerTime(sInput).as_deref(), Some(sExpected));
        }
        for sInvalid in ["", "0001-01-01T00:00:00Z", "1900-02-29T12:34:56Z", "2026-12-31T24:00:00Z",
            "2026-01-02T00:00:00+24:00", "2026-01-02T00:00:00.1xZ", "2026-01-02T00:00:0éZ"] {
            assert_eq!(foptionalsNormalizeDockerTime(sInvalid), None, "{sInvalid}");
        }
    }

    async fn frecordInspectPriorFixture(sName: &ResourceName, sId: &str) -> DockerContainerSnapshot {
        let sTarget = sName.fsBorrowName();
        let jsonPrior = serde_json::json!({"Id":sId,"Name":format!("/{sTarget}"),
            "State":{"Running":false,"Status":"exited"}});
        let (recordDocker, taskProtocol) = ftStartContainerProtocolFixture(vec![
            Some((200, r#"{"ApiVersion":"1.24"}"#.into())), Some((200, jsonPrior.to_string()))]).await;
        let DockerContainerObservation::Present(recordPrior) =
            frecordInspectSelectedDockerContainer(recordDocker, sTarget).await.unwrap() else { panic!("missing prior") };
        assert_eq!(flistFinishContainerProtocolFixture(taskProtocol).await,
            ["GET /version HTTP/1.1".to_string(), format!("GET /v1.24/containers/{sTarget}/json HTTP/1.1")]);
        recordPrior
    }

    #[tokio::test]
    async fn fnSkipMemoryInspectionWhenTheFirstReplyCannotIdentifyAnExitedContainer() {
        let sName = ResourceName::fsCreate("project.one".into());
        let recordPrior = frecordInspectPriorFixture(&sName, &"ab".repeat(32)).await;
        let (recordDocker, recordListener) = crate::dockerContainerRead::tests::ftBindContainerProtocolFixture().await;
        for sCase in ["running", "status", "missing", "short", "uppercase", "name", "request"] {
            let mut recordChanged = recordPrior.clone();
            match sCase {
                "running" => recordChanged.optionalbRunning = Some(true),
                "status" => recordChanged.bReportedExited = false,
                "missing" => recordChanged.optionalsContainerId = None,
                "short" => recordChanged.optionalsContainerId = Some("ab".repeat(6)),
                "uppercase" => recordChanged.optionalsContainerId = Some("AB".repeat(32)),
                "name" => recordChanged.optionalsDaemonName = Some("/project.two".into()),
                "request" => recordChanged.sRequestedContainer = "project.two".into(),
                _ => unreachable!(),
            }
            let futureRead = ExitedMemoryEvidence::frecordRead(recordDocker.clone(), &sName, &recordChanged);
            tokio::select! {
                biased;
                _ = recordListener.accept() => panic!("unexpected second lookup for {sCase}"),
                recordReply = futureRead => assert_eq!(recordReply, ExitedMemoryEvidence::default(), "{sCase}"),
            }
        }
    }

    #[tokio::test]
    async fn fnKeepInconsistentMemoryObservationsOutOfExitedIncidents() {
        let sName = ResourceName::fsCreate("project.one".into());
        let sOld = "ab".repeat(32);
        let recordPrior = frecordInspectPriorFixture(&sName, &sOld).await;
        let recordStore = ContainerMemoryStore::default();
        for sCase in ["running", "status", "unspecified", "missing", "empty", "short", "changed", "other-name"] {
            let mut jsonBody = serde_json::json!({"Id":sOld,"Name":"/project.one",
                "State":{"Status":"exited","Running":false,"OOMKilled":true}});
            match sCase {
                "running" => jsonBody["State"]["Running"] = true.into(),
                "status" => jsonBody["State"]["Status"] = "running".into(),
                "unspecified" => { jsonBody["State"].as_object_mut().unwrap().remove("Running"); }
                "missing" => { jsonBody.as_object_mut().unwrap().remove("Id"); }
                "empty" => jsonBody["Id"] = "".into(),
                "short" => jsonBody["Id"] = sOld[..12].into(),
                "changed" => jsonBody["Id"] = "cd".repeat(32).into(),
                "other-name" => jsonBody["Name"] = "/project.two".into(),
                _ => unreachable!(),
            }
            let (recordDocker, taskProtocol) = ftStartContainerProtocolFixture(vec![
                Some((200, r#"{"ApiVersion":"1.24"}"#.into())), Some((200, jsonBody.to_string()))]).await;
            let recordReply = ExitedMemoryEvidence::frecordRead(recordDocker, &sName, &recordPrior).await;
            assert_eq!(flistFinishContainerProtocolFixture(taskProtocol).await.len(), 2);
            assert!(recordReply.bAnswered && recordReply.bOomKilled, "{sCase}");
            assert!(!recordReply.bSameStoppedContainer, "{sCase}");
            recordStore.fnRecordExitedEvidence(&sName, &recordReply);
            assert!(recordStore.flistReadExitedIncidents(&sName).is_empty(), "{sCase}");
        }
    }

    #[tokio::test]
    async fn fnKeepExitedMemoryEvidenceByNameAndExactIdAcrossReplacements() {
        let recordStore = ContainerMemoryStore::default();
        let sName = ResourceName::fsCreate("project.one".into());
        let sOther = ResourceName::fsCreate("project.two".into());
        let sOld = "ab".repeat(32);
        let sNew = "ac".repeat(32);
        let sFinished = "2026-01-02T00:00:00.123456789Z";
        let sZero = "0001-01-01T00:00:00Z";
        for (iStatus, sId, bKilled, iCode, sTime, iExpected) in [
            (503, &sOld, true, 9, sFinished, 0),
            (404, &sOld, true, 9, sFinished, 0),
            (200, &sOld, false, 137, sFinished, 0),
            (200, &sOld, true, 9, sFinished, 1),
            (200, &sOld, true, 137, sZero, 1),
            (200, &sNew, true, 137, sZero, 2),
        ] {
            let recordPrior = frecordInspectPriorFixture(&sName, sId).await;
            let jsonBody = serde_json::json!({"message":"fixture", "Id":sId, "Name":"/project.one",
                "State":{"Status":"exited","Running":false,"OOMKilled":bKilled,"ExitCode":iCode,"FinishedAt":sTime}});
            let (recordDocker, taskProtocol) = ftStartContainerProtocolFixture(vec![
                Some((200, r#"{"ApiVersion":"1.24"}"#.into())), Some((iStatus, jsonBody.to_string()))]).await;
            let recordReply = ExitedMemoryEvidence::frecordRead(recordDocker, &sName, &recordPrior).await;
            assert_eq!(flistFinishContainerProtocolFixture(taskProtocol).await,
                ["GET /version HTTP/1.1", "GET /v1.24/containers/project.one/json HTTP/1.1"]);
            if iStatus == 200 {
                assert!(recordReply.bAnswered);
                assert_eq!(recordReply.sContainerId, *sId);
                assert_eq!(recordReply.optionaliExitCode, Some(iCode));
            } else { assert_eq!(recordReply, ExitedMemoryEvidence::default()); }
            recordStore.fnRecordExitedEvidence(&sName, &recordReply);
            assert_eq!(recordStore.flistReadExitedIncidents(&sName).len(), iExpected);
            assert!(recordStore.flistReadExitedIncidents(&sOther).is_empty());
        }
        let listIncidents = recordStore.flistReadExitedIncidents(&sName);
        assert_eq!(listIncidents[0], serde_json::json!({
            "sIncidentId":format!("exitedOomKilled:{sOld}"), "sContainerId":sOld,
            "sKind":"exitedOomKilled", "iKillCount":1, "bLimitEventInWindow":false,
            "sWindowStartIso":"2026-01-02T00:00:00.123456+00:00", "sWindowEndIso":"2026-01-02T00:00:00.123456+00:00",
            "sLimitKind":"unknown", "iLimitBytes":null,
        }));
        assert_eq!(listIncidents[1]["sContainerId"], sNew);
        assert_eq!(listIncidents[1]["sWindowStartIso"], "");
    }
}
