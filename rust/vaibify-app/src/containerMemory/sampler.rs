//! Fresh Docker state for a serialized sampling loop. Only a running ID is measured.
#![forbid(unsafe_code)]

use std::collections::BTreeSet;
use bollard::Docker;
use vaibify_domain::resourceIdentity::ResourceName;
use vaibify_runtime::ownershipRegistry::RuntimeOwnershipRegistry;
use crate::calendarClock::foptionalsNormalizeDockerTime;
use crate::cgroupMemory::CgroupMemoryError;
use crate::dockerContainerRead::{
    DockerContainerObservation, DockerContainerReloadError, DockerContainerSnapshot,
    fbIsLowercaseHexIdentifier, frecordReloadDockerContainer,
};
use crate::dockerDaemon::{DockerDaemonError, frecordPrepareDockerReadClient};
use super::{ContainerMemoryStore, MemoryReadFailure};

pub(crate) struct ContainerMemorySampler {
    recordDocker: Docker,
    setFetchedContainerIds: BTreeSet<String>,
}

impl ContainerMemoryStore {
    /// The caller owns the loop and its selected client. A new interval
    /// starts after the previous pass, including when that pass failed.
    pub(crate) async fn fnRunMemorySampler<S, F>(
        &self, recordShutdown: tokio::sync::oneshot::Receiver<()>,
        mut genericSleep: S, mut genericSample: F, fnReportFailure: impl Fn(std::io::Error),
    )
    where
        S: AsyncFnMut(std::time::Duration),
        F: AsyncFnMut(&Self) -> std::io::Result<()>,
    {
        let recordInterval = std::time::Duration::from_secs(super::current::I_SAMPLE_INTERVAL_SECONDS);
        let futureSample = async {
            loop {
                genericSleep(recordInterval).await;
                if let Err(errorSample) = genericSample(self).await {
                    fnReportFailure(errorSample);
                }
            }
        };
        tokio::select! {
            biased;
            _ = recordShutdown => {}
            _ = futureSample => {}
        }
    }

    /// Snapshot the rows before resolving host mode or doing any Docker IO.
    /// A pass owns the publishing slot, even if its selected client is absent.
    pub(crate) async fn flistSampleOwnedContainers<F, R>(
        &self, lockRegistry: &tokio::sync::Mutex<RuntimeOwnershipRegistry>,
        mut optionalrecordSampler: Option<&mut ContainerMemorySampler>, fbIsHostProject: impl Fn(&ResourceName) -> bool,
        genericRead: F, fsSampledAt: impl Fn() -> String,
    ) -> Vec<(ResourceName, CgroupMemoryError)>
    where
        F: FnOnce(Docker, String) -> R + Clone + Send + 'static,
        R: std::future::Future<Output = std::io::Result<String>> + Send + 'static,
    {
        let _lockPass = self.lockSampling.lock().await;
        let mut listTargets = lockRegistry.lock().await.flistCaptureMemoryTargets();
        listTargets.retain(|(sName, _)| !fbIsHostProject(sName));
        let setSampled = listTargets.iter().map(|(sName, _)| sName.clone()).collect();
        self.fnForgetOpeningsOfUnownedNames(&setSampled);
        let mut listFailures = Vec::new();
        for (sName, sId) in listTargets {
            let Some(recordSampler) = optionalrecordSampler.as_deref_mut() else {
                self.fnRecordFailure(&sName, &sId, MemoryReadFailure::Unreadable, "Docker is not reachable", &fsSampledAt());
                continue;
            };
            if let Err(errorSample) = recordSampler.fnSampleContainerMemory(
                self, &sName, &sId, genericRead.clone(), &fsSampledAt).await
            {
                listFailures.push((sName, errorSample));
            }
        }
        listFailures
    }
}

impl ContainerMemorySampler {
    pub(crate) async fn frecordPrepare(recordSelected: Docker) -> Result<Self, DockerDaemonError> {
        let recordDocker = frecordPrepareDockerReadClient(recordSelected).await?;
        Ok(Self { recordDocker, setFetchedContainerIds: BTreeSet::new() })
    }

    async fn frecordReadState(
        &mut self, sContainerId: &str,
    ) -> Result<DockerContainerSnapshot, (MemoryReadFailure, &'static str)> {
        if sContainerId.is_empty() { return Err((MemoryReadFailure::NotRunning, "")); }
        if !fbIsLowercaseHexIdentifier(sContainerId, 64) {
            return Err((MemoryReadFailure::Unreadable, "Docker did not identify the container"));
        }
        match frecordReloadDockerContainer(&self.recordDocker, sContainerId, &mut self.setFetchedContainerIds).await {
            Err(errorReload) => Err((MemoryReadFailure::Unreadable, fsDescribeFailedInspection(errorReload))),
            Ok(DockerContainerObservation::Absent { .. }) => Err((MemoryReadFailure::Gone, "")),
            Ok(DockerContainerObservation::Present(recordState)) => Ok(recordState),
        }
    }

    /// Each call borrows the sampler through publication. Only the read worker
    /// can outlive this call, and it has no access to the store.
    async fn fnSampleContainerMemory<F, R>(
        &mut self, recordStore: &ContainerMemoryStore, sName: &ResourceName, sContainerId: &str,
        genericRead: F, fsSampledAt: impl Fn() -> String,
    ) -> Result<(), CgroupMemoryError>
    where
        F: FnOnce(Docker, String) -> R + Send + 'static,
        R: std::future::Future<Output = std::io::Result<String>> + Send + 'static,
    {
        let (errorRead, sReason) = match self.frecordReadState(sContainerId).await {
            Err(tFailure) => tFailure,
            Ok(recordState) if recordState.optionalbRunning == Some(true) && recordState.bReportedRunning => {
                let tState = (recordState.optionalsStartedAt.as_deref(), recordState.optionalbOomKilled.unwrap_or(false));
                let recordDocker = self.recordDocker.clone();
                return recordStore.fnMeasureRunningContainer(sName, sContainerId, tState,
                    move |sTarget| genericRead(recordDocker, sTarget), fsSampledAt).await;
            }
            Ok(recordState) if recordState.optionalbRunning == Some(false) && recordState.bReportedExited => {
                if recordState.optionalbOomKilled == Some(true) {
                    let sFinished = recordState.optionalsFinishedAt.as_deref()
                        .and_then(foptionalsNormalizeDockerTime).unwrap_or_default();
                    recordStore.fnRecordExitedOomKill(sName, sContainerId, &sFinished);
                }
                (MemoryReadFailure::NotRunning, "")
            }
            Ok(_) => (MemoryReadFailure::Unreadable, "Docker did not describe the running state"),
        };
        recordStore.fnRecordFailure(sName, sContainerId, errorRead, sReason, &fsSampledAt());
        Ok(())
    }
}

fn fsDescribeFailedInspection(errorReload: DockerContainerReloadError) -> &'static str {
    match errorReload {
        DockerContainerReloadError::Identity(_) => "Docker did not identify the container",
        DockerContainerReloadError::Response => "Docker did not describe the container (APIError)",
        DockerContainerReloadError::Timeout => "Docker did not describe the container (ReadTimeout)",
        DockerContainerReloadError::Unanswered => "Docker did not describe the container",
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::dockerContainerRead::tests::{ftStartContainerProtocolFixture, flistFinishContainerProtocolFixture};

    const S_VERSION: &str = r#"{"ApiVersion":"1.24"}"#;

    fn fsDescribeRunningFixture(sId: &str) -> String {
        serde_json::json!({
            "Id":sId, "Name":"/fixture-owner",
            "State":{"Running":true,"Status":"running","StartedAt":"2026-10-08T23:00:00.000007890Z","OOMKilled":false}
        }).to_string()
    }

    fn fnAdoptMemoryFixture(dictRegistry: &mut RuntimeOwnershipRegistry, sName: &str, sId: &str) {
        use vaibify_domain::operationJournal::JournalInteger;
        use vaibify_domain::ownershipIdentity::{OwnershipIdentity, S_NO_PRIOR_OWNER};
        use vaibify_domain::resourceIdentity::{BrowserSessionIdentity, LeaseGeneration, LeaseIdentity, ResourceId};
        let identityOwner = OwnershipIdentity::fidentityRecordOwnership(
            LeaseIdentity::fidentityCreateLease(S_NO_PRIOR_OWNER.into()),
            LeaseIdentity::fidentityCreateLease(format!("lease-{sName}")),
            LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal("7").unwrap()),
            BrowserSessionIdentity::fidentityCreateSession(format!("browser-{sName}")),
        );
        dictRegistry.fnRecordAdoptedOwnerWithContainerId(ResourceName::fsCreate(sName.into()),
            ResourceId::fidentityCreateId(format!("canonical-{sName}")), identityOwner, None, Some(sId.into())).unwrap();
    }

    #[tokio::test]
    async fn fnReportOnlyTheOwnedContainerDuringAReplacementMemoryWindow() {
        let recordStore = ContainerMemoryStore::default();
        let sName = ResourceName::fsCreate("zulu".into());
        let sOld = "da58".repeat(16);
        let sNew = "be73".repeat(16);
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        fnAdoptMemoryFixture(&mut dictRegistry, "zulu", &sOld);
        let lockRegistry = tokio::sync::Mutex::new(dictRegistry);
        let fjsonRead = async |sId: &str, sNow: &str| {
            let recordReport = recordStore.frecordDescribeMemoryForContainerId(&lockRegistry, sId, sNow, |sOwner| {
                assert!(lockRegistry.try_lock().is_ok());
                assert_eq!(sOwner, &sName);
                false
            }).await.unwrap();
            serde_json::to_value(recordReport).unwrap()
        };
        let sBefore = "2026-10-09T16:59:00+00:00";
        let sOpened = "2026-10-09T17:00:00+00:00";
        let sLate = "2026-10-09T17:00:40+00:00";
        let sAfter = "2026-10-09T17:00:46+00:00";
        assert_eq!(fjsonRead(&sOld, sBefore).await["dictCurrent"]["sLevel"], "pending");
        let recordSample = crate::cgroupMemory::frecordParseCgroupMemory(
            "@@ cgroup v2\n@@ file memory.current\n910\n@@ file memory.max\n1000\n@@ file memory.stat\ninactive_file 10\n@@ file memory.events\noom_kill 1").unwrap();
        recordStore.fnRecordMeasurement(&sName, &sOld, recordSample.clone(), (None, false), sOpened).unwrap();
        let mut dictReplacement = RuntimeOwnershipRegistry::fdictCreateEmpty();
        fnAdoptMemoryFixture(&mut dictReplacement, "zulu", &sNew);
        *lockRegistry.lock().await = dictReplacement;
        let jsonNew = fjsonRead(&sNew, sOpened).await;
        assert_eq!(jsonNew["dictCurrent"]["sLevel"], "pending");
        assert!(jsonNew["dictCurrent"]["iWorkingSetBytes"].is_null());
        assert_eq!(jsonNew["iKillCount"], 1);
        assert_eq!(jsonNew["listIncidents"][0]["sContainerId"], sOld);
        assert_eq!(recordStore.foptionalrecordReadHistory(&sName).unwrap().optionalrecordBaseline.unwrap().sContainerId, sOld);
        recordStore.fnRecordFailure(&sName, &sOld, MemoryReadFailure::Timeout, "", sLate);
        assert_eq!(fjsonRead(&sNew, sLate).await["dictCurrent"]["sLevel"], "pending");
        recordStore.fnRecordMeasurement(&sName, &sOld, recordSample.clone(), (None, false), sLate).unwrap();
        assert_eq!(fjsonRead(&sNew, "2026-10-09T17:00:45+00:00").await["dictCurrent"]["sLevel"], "pending");
        let jsonOverdue = fjsonRead(&sNew, sAfter).await;
        assert_eq!(jsonOverdue["dictCurrent"]["sLevel"], "unknown");
        assert!(jsonOverdue["dictCurrent"]["iWorkingSetBytes"].is_null());
        recordStore.fnRecordMeasurement(&sName, &sNew, recordSample, (None, false), sAfter).unwrap();
        let jsonReady = fjsonRead(&sNew, sAfter).await;
        assert_eq!(jsonReady["dictCurrent"]["sContainerId"], sNew);
        assert_eq!(jsonReady["dictCurrent"]["iWorkingSetBytes"], 900);
        assert_eq!(jsonReady["iKillCount"], 2);
    }

    #[tokio::test]
    async fn fnOpenMemoryOnlyForTheFirstMatchingContainerOwner() {
        let recordStore = ContainerMemoryStore::default();
        let sId = "da58".repeat(16);
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        fnAdoptMemoryFixture(&mut dictRegistry, "zulu", &sId);
        fnAdoptMemoryFixture(&mut dictRegistry, "alpha", &sId);
        fnAdoptMemoryFixture(&mut dictRegistry, "local", "local");
        let lockRegistry = tokio::sync::Mutex::new(dictRegistry);
        for (sTarget, sExpected, sLevel) in [
            ("local", "local", "notApplicable"), ("missing", "missing", "unknown"), (sId.as_str(), "zulu", "pending"),
        ] {
            let recordReport = recordStore.frecordDescribeMemoryForContainerId(
                &lockRegistry, sTarget, "2026-10-09T17:00:00+00:00", |sName| sName.fsBorrowName() == "local",
            ).await.unwrap();
            let jsonReport = serde_json::to_value(recordReport).unwrap();
            assert_eq!(jsonReport["sContainerName"], sExpected);
            assert_eq!(jsonReport["dictCurrent"]["sLevel"], sLevel);
        }
        let dictHistory = recordStore.lockHistory.lock().unwrap();
        assert_eq!(dictHistory.len(), 1);
        assert_eq!(dictHistory.keys().next().unwrap().fsBorrowName(), "zulu");
    }

    #[tokio::test]
    async fn fnKeepTheFullKillCountAcrossOwnedContainerIdsOnTheWire() {
        let recordStore = ContainerMemoryStore::default();
        let sName = ResourceName::fsCreate("zulu".into());
        let sId = "be73".repeat(16);
        let sNow = "2026-10-09T17:00:00+00:00";
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        fnAdoptMemoryFixture(&mut dictRegistry, "zulu", &sId);
        let lockRegistry = tokio::sync::Mutex::new(dictRegistry);
        recordStore.fnRecordExitedOomKill(&sName, &"da58".repeat(16), sNow);
        let recordSample = crate::cgroupMemory::frecordParseCgroupMemory(
            "@@ cgroup v2\n@@ file memory.events\noom_kill 18446744073709551615").unwrap();
        recordStore.fnRecordMeasurement(&sName, &sId, recordSample, (None, false), sNow).unwrap();
        let recordReport = recordStore.frecordDescribeMemoryForContainerId(
            &lockRegistry, &sId, sNow, |_| false).await.unwrap();
        assert_eq!(recordReport.iKillCount, 1_i128 << 64);
        let sReport = serde_json::to_string(&recordReport).unwrap();
        assert!(sReport.contains("\"iKillCount\":18446744073709551616"));
    }

    #[tokio::test]
    async fn fnWaitBetweenPassesAndContinueAfterAReportedSamplerFailure() {
        let recordStore = ContainerMemoryStore::default();
        let (recordStop, recordShutdown) = tokio::sync::oneshot::channel();
        let recordNext = tokio::sync::Semaphore::new(0);
        let recordFinish = tokio::sync::Semaphore::new(0);
        let listEvents = std::cell::RefCell::new(Vec::new());
        let mut iPass = 0;
        let mut futureRun = std::pin::pin!(recordStore.fnRunMemorySampler(recordShutdown,
            async |recordInterval| {
                assert_eq!(recordInterval, std::time::Duration::from_secs(15));
                listEvents.borrow_mut().push("sleep");
                recordNext.acquire().await.unwrap().forget();
            },
            async |recordActive| {
                assert!(std::ptr::eq(recordActive, &recordStore));
                iPass += 1;
                listEvents.borrow_mut().push("sample");
                recordFinish.acquire().await.unwrap().forget();
                if iPass == 1 { return Err(std::io::Error::other("fixture failure")); }
                listEvents.borrow_mut().push("complete");
                Ok(())
            },
            |errorSample| {
                assert_eq!(errorSample.to_string(), "fixture failure");
                listEvents.borrow_mut().push("report");
            }));
        assert!(futures_util::poll!(&mut futureRun).is_pending());
        assert_eq!(*listEvents.borrow(), ["sleep"]);
        for sExpected in ["report", "complete"] {
            recordNext.add_permits(1);
            assert!(futures_util::poll!(&mut futureRun).is_pending());
            assert_eq!(listEvents.borrow().last(), Some(&"sample"));
            recordFinish.add_permits(1);
            assert!(futures_util::poll!(&mut futureRun).is_pending());
            assert!(listEvents.borrow().ends_with(&[sExpected, "sleep"]));
        }
        recordStop.send(()).unwrap();
        recordNext.add_permits(1);
        assert!(futures_util::poll!(&mut futureRun).is_ready());
        assert_eq!(*listEvents.borrow(), ["sleep", "sample", "report", "sleep", "sample", "complete", "sleep"]);
    }

    #[tokio::test]
    async fn fnStopTheSamplerDuringAReadWithoutReleasingItsPendingSlot() {
        let recordStore = ContainerMemoryStore::default();
        let sName = ResourceName::fsCreate("fixture-owner".into());
        let sId = "da58".repeat(16);
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        fnAdoptMemoryFixture(&mut dictRegistry, sName.fsBorrowName(), &sId);
        let lockRegistry = tokio::sync::Mutex::new(dictRegistry);
        let mut listReplies = vec![Some((200, S_VERSION.into()))];
        listReplies.extend(vec![Some((200, fsDescribeRunningFixture(&sId))); 2]);
        let (recordDocker, taskProtocol) = ftStartContainerProtocolFixture(listReplies).await;
        let mut recordSampler = ContainerMemorySampler::frecordPrepare(recordDocker).await.unwrap();
        let (recordStop, recordShutdown) = tokio::sync::oneshot::channel();
        let recordEntered = std::sync::Arc::new(tokio::sync::Notify::new());
        let recordRelease = std::sync::Arc::new(tokio::sync::Notify::new());
        let mut futureRun = std::pin::pin!(recordStore.fnRunMemorySampler(recordShutdown,
            async |_| tokio::task::yield_now().await,
            async |recordActive: &ContainerMemoryStore| {
                let recordStart = recordEntered.clone();
                let recordWait = recordRelease.clone();
                let listFailures = recordActive.flistSampleOwnedContainers(
                    &lockRegistry, Some(&mut recordSampler), |_| false, move |_, sTarget| async move {
                        recordStart.notify_one();
                        recordWait.notified().await;
                        Ok(sTarget)
                    }, || panic!("unexpected publication after shutdown")).await;
                assert!(listFailures.is_empty());
                Ok(())
            }, |_| panic!("unexpected sampler error")));
        tokio::select! {
            _ = &mut futureRun => panic!("unexpected sampler exit before the read"),
            _ = recordEntered.notified() => {}
            _ = tokio::time::sleep(std::time::Duration::from_secs(4)) => panic!("read did not start"),
        }
        recordStop.send(()).unwrap();
        assert!(futures_util::poll!(&mut futureRun).is_ready());
        assert!(recordStore.recordReads.fbHasPendingRead(sName.fsBorrowName()));
        let optionaliSecond = recordStore.recordReads.foptionalgenericReadWithDeadline(
            sName.fsBorrowName(), || async { 2 }).await.unwrap();
        assert_eq!(optionaliSecond, None);
        recordRelease.notify_one();
        super::super::tests::fnWaitForReadSlot(&recordStore, &sName).await;
        assert!(recordStore.foptionalrecordReadHistory(&sName).is_none());
        assert_eq!(flistFinishContainerProtocolFixture(taskProtocol).await.len(), 3);
    }

    #[tokio::test]
    async fn fnSampleInOwnerOrderWithoutHoldingTheRegistryOrStoppingAtOneFailure() {
        let recordStore = ContainerMemoryStore::default();
        let sFirst = "da58".repeat(16);
        let sHost = "f1a2".repeat(16);
        let sLast = "c321".repeat(16);
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        fnAdoptMemoryFixture(&mut dictRegistry, "zulu", &sFirst);
        fnAdoptMemoryFixture(&mut dictRegistry, "host", &sHost);
        fnAdoptMemoryFixture(&mut dictRegistry, "alpha", &sLast);
        let lockRegistry = tokio::sync::Mutex::new(dictRegistry);
        let sHostName = ResourceName::fsCreate("host".into());
        recordStore.fnNoteWatchBegan(&sHostName, "opened");
        let mut listReplies = vec![Some((200, S_VERSION.into()))];
        for sTarget in [&sFirst, &sLast] {
            listReplies.extend(vec![Some((200, fsDescribeRunningFixture(sTarget))); 2]);
        }
        let (recordDocker, taskProtocol) = ftStartContainerProtocolFixture(listReplies).await;
        let mut recordSampler = ContainerMemorySampler::frecordPrepare(recordDocker).await.unwrap();
        let sBadId = sFirst.clone();
        let listFailures = recordStore.flistSampleOwnedContainers(&lockRegistry, Some(&mut recordSampler), |sName| {
            assert!(lockRegistry.try_lock().is_ok());
            sName == &sHostName
        }, move |_, sTarget| {
            let bInvalid = sTarget == sBadId;
            async move { Ok(if bInvalid { "@@ cgroup v2\n@@ file memory.stat\nanon ²".to_owned() }
                else { "@@ cgroup v2\n@@ file memory.current\n901".to_owned() }) }
        }, || "later".into()).await;
        assert_eq!(listFailures, vec![(ResourceName::fsCreate("zulu".into()), CgroupMemoryError::InvalidStatistic)]);
        let recordHost = recordStore.foptionalrecordReadHistory(&sHostName).unwrap();
        assert!(recordHost.optionalrecordCurrent.is_none() && recordHost.sWatchedSinceIso.is_empty());
        let sNext = ResourceName::fsCreate("alpha".into());
        let recordCurrent = recordStore.foptionalrecordReadHistory(&sNext).unwrap().optionalrecordCurrent.unwrap();
        assert_eq!(recordCurrent.sContainerId, sLast);
        assert_eq!(recordCurrent.recordSample.optionaliUsageBytes, Some(901));
        let saRequests = flistFinishContainerProtocolFixture(taskProtocol).await;
        assert_eq!(saRequests[1..], [&sFirst, &sFirst, &sLast, &sLast].map(|sTarget|
            format!("GET /v1.24/containers/{sTarget}/json HTTP/1.1")));
    }

    #[tokio::test]
    async fn fnMarkEvenUnresolvedOwnersUnreadableWhenDockerIsUnavailable() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        fnAdoptMemoryFixture(&mut dictRegistry, "pending", "");
        fnAdoptMemoryFixture(&mut dictRegistry, "ready", &"da58".repeat(16));
        let lockRegistry = tokio::sync::Mutex::new(dictRegistry);
        let recordStore = ContainerMemoryStore::default();
        let lockSamples = std::sync::Mutex::new(0);
        let listFailures = recordStore.flistSampleOwnedContainers(&lockRegistry, None, |_| false,
            |_, _| async { panic!("unexpected measurement without Docker") },
            || {
                let mut lockCount = lockSamples.lock().unwrap();
                *lockCount += 1;
                format!("sample {}", *lockCount)
            }).await;
        assert!(listFailures.is_empty());
        assert_eq!(*lockSamples.lock().unwrap(), 2);
        for (sName, sTime) in [("pending", "sample 1"), ("ready", "sample 2")] {
            let recordHistory = recordStore.foptionalrecordReadHistory(&ResourceName::fsCreate(sName.into())).unwrap();
            let recordCurrent = recordHistory.optionalrecordCurrent.unwrap();
            assert_eq!(recordCurrent.sSampledIso, sTime);
            assert_eq!(recordCurrent.sState, "unreadable");
            assert_eq!(recordCurrent.sReason, "Docker is not reachable");
        }
    }

    #[tokio::test]
    async fn fnSerializeMemoryPublicationAcrossAnOwnerReplacementWhileDockerIsWaiting() {
        let sName = ResourceName::fsCreate("fixture-owner".into());
        let sOld = "da58".repeat(16);
        let sNew = "f1a2".repeat(16);
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        fnAdoptMemoryFixture(&mut dictRegistry, sName.fsBorrowName(), &sOld);
        let lockRegistry = tokio::sync::Mutex::new(dictRegistry);
        let recordStore = ContainerMemoryStore::default();
        let (recordDocker, recordEntered, recordRelease, taskProtocol) =
            crate::dockerContainerRead::tests::ftStartGatedContainerProtocolFixture(vec![
                Some((200, S_VERSION.into())), Some((200, fsDescribeRunningFixture(&sOld))),
                Some((200, fsDescribeRunningFixture(&sOld))),
            ]).await;
        let mut recordSampler = ContainerMemorySampler::frecordPrepare(recordDocker).await.unwrap();
        let mut futureFirst = std::pin::pin!(recordStore.flistSampleOwnedContainers(
            &lockRegistry, Some(&mut recordSampler), |_| false,
            |_, _| async { Ok("@@ cgroup v2\n@@ file memory.current\n421".into()) }, || "first".into()));
        tokio::select! {
            _ = &mut futureFirst => panic!("unexpected completion before reload"),
            resultRequest = recordEntered => assert_eq!(resultRequest.unwrap(), format!("GET /v1.24/containers/{sOld}/json HTTP/1.1")),
        }
        let mut dictReplacement = RuntimeOwnershipRegistry::fdictCreateEmpty();
        fnAdoptMemoryFixture(&mut dictReplacement, sName.fsBorrowName(), &sNew);
        *lockRegistry.try_lock().expect("the pass held the registry during Docker IO") = dictReplacement;
        let mut futureNext = std::pin::pin!(recordStore.flistSampleOwnedContainers(
            &lockRegistry, None, |_| false, |_, _| async { panic!("unexpected read") }, || "second".into()));
        tokio::select! {
            biased;
            _ = &mut futureNext => panic!("unexpected publication ahead of the earlier pass"),
            _ = tokio::task::yield_now() => {}
        }
        recordRelease.send(()).unwrap();
        assert!(futureFirst.await.is_empty());
        let recordFirst = recordStore.foptionalrecordReadHistory(&sName).unwrap().optionalrecordCurrent.unwrap();
        assert_eq!(recordFirst.sContainerId, sOld);
        assert_eq!(recordFirst.sState, "measured");
        assert!(futureNext.await.is_empty());
        let recordNext = recordStore.foptionalrecordReadHistory(&sName).unwrap().optionalrecordCurrent.unwrap();
        assert_eq!(recordNext.sContainerId, sNew);
        assert_eq!(recordNext.sSampledIso, "second");
        assert_eq!(recordNext.recordSample.optionaliUsageBytes, None);
        assert_eq!(flistFinishContainerProtocolFixture(taskProtocol).await.len(), 3);
    }

    #[tokio::test]
    async fn fnReloadContainerMemoryByExactIdBeforeRecordingItsCountersOrExit() {
        let sName = ResourceName::fsCreate("fixture-owner".into());
        let sId = "da58".repeat(16);
        let sStopped = serde_json::json!({"Id":sId, "Name":"/fixture-owner", "State":{
            "Running":false,"Status":"exited","OOMKilled":true,"FinishedAt":"2026-10-09T04:30:01.800009821Z"
        }}).to_string();
        let (recordDocker, taskProtocol) = ftStartContainerProtocolFixture(vec![
            Some((200, S_VERSION.into())), Some((200, sStopped.clone())), Some((200, fsDescribeRunningFixture(&sId))),
            Some((200, sStopped.clone())), Some((200, sStopped)),
        ]).await;
        let recordStore = ContainerMemoryStore::default();
        let mut recordSampler = ContainerMemorySampler::frecordPrepare(recordDocker).await.unwrap();
        let sExpected = sId.clone();
        recordSampler.fnSampleContainerMemory(&recordStore, &sName, &sId, move |_, sTarget| async move {
            assert_eq!(sTarget, sExpected);
            Ok("@@ cgroup v2\n@@ file memory.current\n208\n@@ file memory.events\noom_kill 2\n".to_owned())
        }, || "measured time".into()).await.unwrap();
        let recordMeasured = recordStore.foptionalrecordReadHistory(&sName).unwrap();
        assert_eq!(recordMeasured.listIncidents.len(), 1);
        assert_eq!(recordMeasured.listIncidents[0].sWindowStartIso, "2026-10-08T23:00:00.000007+00:00");
        assert_eq!(recordMeasured.listIncidents[0].iKillCount, 2);
        let recordCurrent = recordMeasured.optionalrecordCurrent.unwrap();
        assert_eq!(recordCurrent.optionalbDockerReportsOomKilled, Some(false));
        assert_eq!(recordCurrent.recordSample.optionaliUsageBytes, Some(208));
        for _ in 0..2 {
            recordSampler.fnSampleContainerMemory(&recordStore, &sName, &sId,
                |_, _| async { panic!("unexpected read after exit") }, || "stopped time".into()).await.unwrap();
            let recordStopped = recordStore.foptionalrecordReadHistory(&sName).unwrap();
            assert_eq!(recordStopped.optionalrecordCurrent.unwrap().sState, "notRunning");
            assert_eq!(recordStopped.listIncidents.len(), 2);
            let recordExit = &recordStopped.listIncidents[1];
            assert_eq!(recordExit.sIncidentId, format!("exitedOomKilled:{sId}"));
            assert_eq!(recordExit.sWindowEndIso, "2026-10-09T04:30:01.800009+00:00");
        }
        let saRequests = flistFinishContainerProtocolFixture(taskProtocol).await;
        assert_eq!(saRequests[0], "GET /version HTTP/1.1");
        assert_eq!(saRequests[1..], vec![format!("GET /v1.24/containers/{sId}/json HTTP/1.1"); 4]);
    }

    #[tokio::test]
    async fn fnEvictOnlyMissingContainerHandlesAndKeepFailedSamplesUnknown() {
        let sName = ResourceName::fsCreate("fixture-owner".into());
        let sId = "da58".repeat(16);
        let sRunning = fsDescribeRunningFixture(&sId);
        let sError = r#"{"message":"fixture unavailable"}"#;
        let (recordDocker, taskProtocol) = ftStartContainerProtocolFixture(vec![
            Some((200, S_VERSION.into())), Some((200, sRunning.clone())), Some((500, sError.into())),
            Some((404, sError.into())), Some((404, sError.into())), Some((200, sRunning)),
            Some((200, fsDescribeRunningFixture(&"f1a2".repeat(16)))),
        ]).await;
        let recordStore = ContainerMemoryStore::default();
        let mut recordSampler = ContainerMemorySampler::frecordPrepare(recordDocker).await.unwrap();
        for (sTarget, sState, sReason, bCached) in [
            ("", "notRunning", "", false),
            ("fixture-owner", "unreadable", "Docker did not identify the container", false),
            (sId.as_str(), "unreadable", "Docker did not describe the container (APIError)", true),
            (&sId, "gone", "", false),
            (&sId, "gone", "", false),
            (&sId, "unreadable", "Docker did not identify the container", true),
        ] {
            recordSampler.fnSampleContainerMemory(&recordStore, &sName, sTarget,
                |_, _| async { panic!("unexpected read without matching state") }, || "sample time".into()).await.unwrap();
            let recordHistory = recordStore.foptionalrecordReadHistory(&sName).unwrap();
            let recordCurrent = recordHistory.optionalrecordCurrent.unwrap();
            assert_eq!(recordCurrent.sState, sState);
            assert_eq!(recordCurrent.sReason, sReason);
            assert_eq!(recordCurrent.recordSample.optionaliUsageBytes, None);
            assert!(recordHistory.listIncidents.is_empty());
            assert_eq!(recordSampler.setFetchedContainerIds.contains(&sId), bCached);
        }
        let saRequests = flistFinishContainerProtocolFixture(taskProtocol).await;
        assert_eq!(saRequests[1..], vec![format!("GET /v1.24/containers/{sId}/json HTTP/1.1"); 6]);
    }

    #[tokio::test]
    async fn fnWithholdMemoryReadingsForMissingOrContradictoryRunningState() {
        let sName = ResourceName::fsCreate("fixture-owner".into());
        let sId = "da58".repeat(16);
        let listStates = [
            serde_json::json!({"OOMKilled":true}),
            serde_json::json!({"Running":true,"Status":"exited"}),
            serde_json::json!({"Running":false,"Status":"running","OOMKilled":true}),
            serde_json::json!({"Running":true}),
            serde_json::json!({"Running":true,"Status":"created"}),
            serde_json::json!({"Running":true,"Status":"dead"}),
            serde_json::json!({"Running":false,"OOMKilled":true}),
            serde_json::json!({"Running":false,"Status":"created","OOMKilled":true}),
            serde_json::json!({"Running":false,"Status":"paused","OOMKilled":true}),
            serde_json::json!({"Running":false,"Status":"restarting","OOMKilled":true}),
        ];
        let mut listReplies = vec![Some((200, S_VERSION.into())), Some((200, fsDescribeRunningFixture(&sId)))];
        for jsonState in &listStates {
            listReplies.push(Some((200, serde_json::json!({"Id":sId,"State":jsonState}).to_string())));
        }
        let (recordDocker, taskProtocol) = ftStartContainerProtocolFixture(listReplies).await;
        let recordStore = ContainerMemoryStore::default();
        let mut recordSampler = ContainerMemorySampler::frecordPrepare(recordDocker).await.unwrap();
        for (iIndex, jsonState) in listStates.iter().enumerate() {
            let sSampled = format!("2026-10-09T04:31:{iIndex:02}+00:00");
            let (recordCalled, recordObserved) = tokio::sync::oneshot::channel();
            recordSampler.fnSampleContainerMemory(&recordStore, &sName, &sId, move |_, _| async move {
                recordCalled.send(()).unwrap();
                Ok(String::new())
            }, || sSampled.clone()).await.unwrap();
            assert!(recordObserved.await.is_err(), "unexpected memory read for {jsonState}");
            let recordHistory = recordStore.foptionalrecordReadHistory(&sName).unwrap();
            assert!(recordHistory.listIncidents.is_empty(), "{jsonState}");
            let recordCurrent = recordHistory.optionalrecordCurrent.unwrap();
            assert_eq!(recordCurrent.sSampledIso, sSampled, "{jsonState}");
            assert_eq!(recordCurrent.sState, "unreadable", "{jsonState}");
            assert_eq!(recordCurrent.sReason, "Docker did not describe the running state", "{jsonState}");
        }
        assert_eq!(flistFinishContainerProtocolFixture(taskProtocol).await.len(), listStates.len() + 2);
    }
}
