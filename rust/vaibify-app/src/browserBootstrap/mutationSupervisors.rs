//! Keep an admitted mutation visible while its supervisor waits, runs and settles.
//! Registration does not authorize a worker or replace the project's mutation lock.
#![forbid(unsafe_code)]

use std::collections::BTreeSet;
use std::future::Future;
use std::sync::Arc;
use std::time::Duration;
use tokio::sync::{oneshot, watch};
use vaibify_runtime::ownershipRegistry::{DurableTaskMember, OwnershipSnapshot, PipelineRun, RuntimeOwnershipRegistry};
use crate::canonicalJournalOwner::AutomaticRead;
use crate::ownedChild::ReservedStartControl;
use super::{BrowserBootstrapEngine, BrowserBootstrapStore, BrowserConnectionError, ResourceName};
use super::{fsMintOpaqueHexIdentifier, CanonicalJournalOwner, JournalOwnerError, LeaseIdentity, ReservedStartTask, StartReservation};

const S_DESCRIBED_GUARDED_OPERATION: &str = "a guarded operation";
const S_DESCRIBED_DURABLE_TASK: &str = "a long-running task";

pub(crate) enum DurableWork<'a> {
    Other(String, &'a str, &'a str),
    Pipeline(&'a PipelineRun),
}

pub(super) struct MutationSupervisor {
    sName: ResourceName,
    sDescription: String,
    recordTicket: watch::Receiver<bool>,
}

impl BrowserBootstrapStore {
    pub(super) fn fbHasLiveMutationSupervisor(&self, sName: &ResourceName) -> bool {
        self.foptionalsDescribeRegisteredMutation(sName).is_some()
    }

    fn foptionalsDescribeRegisteredMutation(&self, sName: &ResourceName) -> Option<&str> {
        self.listMutationSupervisors.iter().find(|recordSupervisor| &recordSupervisor.sName == sName)
            .map(|recordSupervisor| recordSupervisor.sDescription.as_str())
    }
}

impl BrowserBootstrapEngine {
    /// With the project gate held, claim the exclusive task slot for an issued
    /// start. A refusal leaves its prepared journal and result for settlement.
    pub(crate) fn fnRegisterAdmittedStart(
        &self, dictRegistry: &mut RuntimeOwnershipRegistry, recordCanonical: &CanonicalJournalOwner,
        recordReservation: &Arc<StartReservation>, recordTask: &ReservedStartTask, identityLease: &LeaseIdentity,
    ) -> Result<(), JournalOwnerError> {
        recordCanonical.fnRequireCurrentStart(dictRegistry, recordReservation, identityLease)
            .map_err(JournalOwnerError::Registry)?;
        let sLabel = recordTask.fsBorrowUnlaunchedStartLabel(recordReservation)
            .map_err(JournalOwnerError::StartTask)?;
        let sTaskId = fsMintOpaqueHexIdentifier()
            .map_err(|_| JournalOwnerError::BrowserClaim(BrowserConnectionError::DurableTaskIdUnavailable))?;
        recordCanonical.fgenericWithCurrentStartAdmission(|| {
            let lockStore = self.flockRequireOpenClaimStore().map_err(JournalOwnerError::BrowserClaim)?;
            if lockStore.bClosed { return Err(JournalOwnerError::BrowserClaim(BrowserConnectionError::ShuttingDown)); }
            dictRegistry.fnRegisterDurableStart(recordCanonical.frecordBorrowOwnership(), recordReservation, sLabel, sTaskId)
                .map_err(JournalOwnerError::Registry)
        }).map_err(JournalOwnerError::Resource)?
    }

    /// Register and move the exact Start into a detached worker. Its future owns
    /// finalization, and a refusal returns both pieces of the caller's custody.
    pub(crate) fn ftSuperviseAdmittedStart<T, F, R>(
        self: &Arc<Self>, dictRegistry: &mut RuntimeOwnershipRegistry, recordCanonical: CanonicalJournalOwner,
        recordReservation: &Arc<StartReservation>, mut recordTask: ReservedStartTask, identityLease: &LeaseIdentity,
        genericRun: R,
    ) -> Result<(Arc<ReservedStartControl>, oneshot::Receiver<T>), (JournalOwnerError, CanonicalJournalOwner, ReservedStartTask)>
    where
        T: Send + 'static,
        F: Future<Output = T> + Send + 'static,
        R: FnOnce(CanonicalJournalOwner, ReservedStartTask) -> F + Send + 'static,
    {
        let Ok(recordRuntime) = tokio::runtime::Handle::try_current() else {
            return Err((JournalOwnerError::BrowserClaim(BrowserConnectionError::StartSupervisorUnavailable),
                recordCanonical, recordTask));
        };
        if let Err(errorRegistration) = self.fnRegisterAdmittedStart(
            dictRegistry, &recordCanonical, recordReservation, &recordTask, identityLease)
        {
            return Err((errorRegistration, recordCanonical, recordTask));
        }
        let (recordDone, recordTicket) = watch::channel(false);
        let recordControl = recordTask.frecordBindSupervisor(recordTicket, Arc::clone(&self.recordMemory));
        let (recordReply, recordOutcome) = oneshot::channel();
        recordRuntime.spawn(async move {
            let genericOutcome = genericRun(recordCanonical, recordTask).await;
            recordDone.send_replace(true);
            let _ = recordReply.send(genericOutcome);
        });
        Ok((recordControl, recordOutcome))
    }

    /// The caller holds the project gate and supplies an admitted owner. Register
    /// before launching a member so shutdown cannot miss an outstanding receipt.
    pub(crate) fn frecordRegisterAdmittedDurableMember(
        &self, dictRegistry: &mut RuntimeOwnershipRegistry, recordOwner: &OwnershipSnapshot,
        sTaskId: String, recordWork: DurableWork<'_>,
    ) -> Result<DurableTaskMember, BrowserConnectionError> {
        let lockStore = self.flockRequireOpenClaimStore()?;
        if lockStore.bClosed { return Err(BrowserConnectionError::ShuttingDown); }
        match recordWork {
            DurableWork::Pipeline(recordRun) => dictRegistry.frecordBeginPipelineRun(recordOwner, sTaskId, recordRun),
            DurableWork::Other(sOperation, sJoinableKind, sMemberKey) => dictRegistry.frecordBeginDurableTaskMember(
                recordOwner, sTaskId, sOperation, sJoinableKind, sMemberKey),
        }.map_err(BrowserConnectionError::Owner)
    }

    pub(crate) fn fsMintDurableExecutionId() -> Result<String, JournalOwnerError> {
        fsMintOpaqueHexIdentifier()
            .map_err(|_| JournalOwnerError::BrowserClaim(BrowserConnectionError::DurableTaskIdUnavailable))
    }

    pub(crate) fn frecordRegisterAdmittedDurableExecution(
        &self, dictRegistry: &mut RuntimeOwnershipRegistry, recordOwner: &OwnershipSnapshot,
        sTaskId: String, recordWork: DurableWork<'_>,
    ) -> Result<DurableTaskMember, JournalOwnerError> {
        self.frecordRegisterAdmittedDurableMember(dictRegistry, recordOwner, sTaskId, recordWork)
            .map_err(|errorBrowser| match errorBrowser {
                BrowserConnectionError::Owner(errorOwner) => JournalOwnerError::Registry(errorOwner),
                errorBrowser => JournalOwnerError::BrowserClaim(errorBrowser),
            })
    }

    /// The supervisor owns all physical work and settlement. Only its reply belongs
    /// to the requester. A lost supervisor leaves its name held for recovery.
    pub(crate) fn frecordSuperviseAdmittedMutation<T: Send + 'static>(
        self: &Arc<Self>, sName: ResourceName, futureSupervisor: impl Future<Output = T> + Send + 'static,
    ) -> Result<oneshot::Receiver<T>, BrowserConnectionError> {
        self.frecordSuperviseAdmittedMutationWithDescription(sName, "", "", futureSupervisor)
    }

    /// Keep the caller's display-safe operation and target with its admitted supervisor.
    pub(crate) fn frecordSuperviseAdmittedMutationWithDescription<T: Send + 'static>(
        self: &Arc<Self>, sName: ResourceName, sOperationKind: &str, sTarget: &str,
        futureSupervisor: impl Future<Output = T> + Send + 'static,
    ) -> Result<oneshot::Receiver<T>, BrowserConnectionError> {
        let (recordDone, recordTicket) = watch::channel(false);
        {
            let mut lockStore = self.flockRequireOpenClaimStore()?;
            if lockStore.bClosed { return Err(BrowserConnectionError::ShuttingDown); }
            lockStore.listMutationSupervisors.push(MutationSupervisor {
                sName, sDescription: fsDescribeMutation(sOperationKind, sTarget), recordTicket: recordTicket.clone(),
            });
        }
        Ok(self.frecordRunRegisteredMutation(recordDone, recordTicket, futureSupervisor))
    }

    /// The caller holds exclusive registry access and has already tried the project gate.
    /// Check and register under one store lock so another supervisor cannot enter between them.
    pub(crate) fn frecordSuperviseAutomaticRead<T: Send + 'static>(
        self: &Arc<Self>, dictRegistry: &RuntimeOwnershipRegistry, recordOwner: &OwnershipSnapshot,
        bProjectBusy: bool, sTarget: &str,
        futureSupervisor: impl Future<Output = Result<T, JournalOwnerError>> + Send + 'static,
    ) -> Result<AutomaticRead<T>, BrowserConnectionError> {
        let sName = recordOwner.fsBorrowResourceName();
        let (recordDone, recordTicket) = watch::channel(false);
        {
            let mut lockStore = self.flockRequireOpenClaimStore()?;
            if lockStore.bClosed { return Err(BrowserConnectionError::ShuttingDown); }
            let optionalsPause = if let Some(sDescription) = lockStore.foptionalsDescribeRegisteredMutation(sName) {
                Some(sDescription)
            } else if dictRegistry.fbHasLiveDurableTask(recordOwner).map_err(BrowserConnectionError::Owner)? {
                Some(S_DESCRIBED_DURABLE_TASK)
            } else {
                bProjectBusy.then_some(S_DESCRIBED_GUARDED_OPERATION)
            };
            if let Some(sDescription) = optionalsPause {
                return Ok(AutomaticRead::Paused(sDescription.to_owned()));
            }
            lockStore.listMutationSupervisors.push(MutationSupervisor {
                sName: sName.clone(), sDescription: fsDescribeMutation("helper", sTarget), recordTicket: recordTicket.clone(),
            });
        }
        Ok(AutomaticRead::Supervised(self.frecordRunRegisteredMutation(recordDone, recordTicket, futureSupervisor)))
    }

    fn frecordRunRegisteredMutation<T: Send + 'static>(
        self: &Arc<Self>, recordDone: watch::Sender<bool>, recordTicket: watch::Receiver<bool>,
        futureSupervisor: impl Future<Output = T> + Send + 'static,
    ) -> oneshot::Receiver<T> {
        let recordEngine = Arc::clone(self);
        let (recordReply, recordOutcome) = oneshot::channel();
        tokio::spawn(async move {
            let genericOutcome = futureSupervisor.await;
            if let Ok(mut lockStore) = recordEngine.lockStore.lock() {
                lockStore.listMutationSupervisors.retain(|recordSupervisor|
                    !recordSupervisor.recordTicket.same_channel(&recordTicket));
                recordDone.send_replace(true);
            }
            let _ = recordReply.send(genericOutcome);
        });
        recordOutcome
    }

    pub(crate) fn fsetReadLiveMutationSupervisors(&self) -> Result<BTreeSet<ResourceName>, BrowserConnectionError> {
        let lockStore = self.lockStore.lock().map_err(|_| BrowserConnectionError::CredentialStoreUnavailable)?;
        Ok(lockStore.listMutationSupervisors.iter().map(|recordSupervisor| recordSupervisor.sName.clone()).collect())
    }

    /// Take one entry per supervisor and durable group, in registration order within each lane.
    pub(crate) fn flistDescribeEveryLiveMutation(
        &self, dictRegistry: &RuntimeOwnershipRegistry,
    ) -> Result<Vec<(ResourceName, String)>, BrowserConnectionError> {
        let mut listLive: Vec<_> = {
            let lockStore = self.lockStore.lock().map_err(|_| BrowserConnectionError::CredentialStoreUnavailable)?;
            lockStore.listMutationSupervisors.iter().map(|recordSupervisor|
                (recordSupervisor.sName.clone(), recordSupervisor.sDescription.clone())).collect()
        };
        listLive.extend(dictRegistry.flistDescribeLiveDurableTasks().into_iter()
            .map(|(sName, sOperation)| (sName.clone(), sOperation.to_owned())));
        Ok(listLive)
    }

    pub(crate) fn fsDescribeLiveMutationWork(
        &self, dictRegistry: &RuntimeOwnershipRegistry, sName: &ResourceName,
    ) -> Result<String, BrowserConnectionError> {
        self.fsDescribeWorkBlockingAJoin(dictRegistry, sName, "")
    }

    /// Observe the first supervisor or a durable group whose kind does not match.
    /// The caller separately checks member keys during admission.
    pub(crate) fn fsDescribeWorkBlockingAJoin(
        &self, dictRegistry: &RuntimeOwnershipRegistry, sName: &ResourceName, sJoinableKind: &str,
    ) -> Result<String, BrowserConnectionError> {
        let lockStore = self.lockStore.lock().map_err(|_| BrowserConnectionError::CredentialStoreUnavailable)?;
        if let Some(sDescription) = lockStore.foptionalsDescribeRegisteredMutation(sName) {
            return Ok(sDescription.to_owned());
        }
        if dictRegistry.fbHasLiveDurableTaskBlockingJoin(sName, sJoinableKind) {
            return Ok(S_DESCRIBED_DURABLE_TASK.to_owned());
        }
        Ok(String::new())
    }

    /// Close new work before taking the snapshot. One deadline covers every supervisor.
    /// Report durable members without awaiting or cancelling them. If the registry
    /// is busy, the caller must retain all locks until it can observe the owners.
    pub(crate) async fn fsetDrainMutationSupervisors(
        &self, lockRegistry: &tokio::sync::Mutex<RuntimeOwnershipRegistry>, recordTimeout: Duration,
    ) -> Result<BTreeSet<ResourceName>, BrowserConnectionError> {
        let listLive: Vec<_> = {
            let mut lockStore = self.lockStore.lock().map_err(|_| BrowserConnectionError::CredentialStoreUnavailable)?;
            lockStore.bMutationAdmissionsClosed = true;
            lockStore.listMutationSupervisors.iter().map(|recordSupervisor| recordSupervisor.recordTicket.clone()).collect()
        };
        let _ = tokio::time::timeout(recordTimeout, async move {
            for mut recordTicket in listLive {
                let _ = recordTicket.wait_for(|bDone| *bDone).await;
            }
        }).await;
        let dictRegistry = lockRegistry.try_lock().map_err(|_| BrowserConnectionError::ReleaseActivityUnavailable)?;
        let mut setLive = self.fsetReadLiveMutationSupervisors()?;
        setLive.extend(dictRegistry.fsetReadNamesWithLiveDurableTasks());
        Ok(setLive)
    }
}

fn fsDescribeMutation(sOperationKind: &str, sTarget: &str) -> String {
    if sOperationKind.is_empty() {
        S_DESCRIBED_GUARDED_OPERATION.to_owned()
    } else if sTarget.is_empty() {
        sOperationKind.to_owned()
    } else {
        format!("{sOperationKind} on {sTarget}")
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use vaibify_domain::operationJournal::JournalInteger;
    use vaibify_domain::ownershipIdentity::{OwnershipIdentity, S_NO_PRIOR_OWNER};
    use vaibify_domain::resourceIdentity::{BrowserSessionIdentity, LeaseGeneration, ResourceId};
    use vaibify_runtime::ownershipRegistry::OwnershipRegistryError;

    fn fidentityCreateOwner(sOwner: &str, sGeneration: &str) -> OwnershipIdentity {
        OwnershipIdentity::fidentityRecordOwnership(
            LeaseIdentity::fidentityCreateLease(S_NO_PRIOR_OWNER.into()),
            LeaseIdentity::fidentityCreateLease(format!("lease-{sOwner}")),
            LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal(sGeneration).unwrap()),
            BrowserSessionIdentity::fidentityCreateSession(format!("browser-{sOwner}")),
        )
    }

    fn frecordAdoptOwner(dictRegistry: &mut RuntimeOwnershipRegistry, sName: &ResourceName) -> OwnershipSnapshot {
        let identityResource = ResourceId::fidentityCreateId(format!("opaque-{}", sName.fsBorrowName()));
        dictRegistry.fnRecordAdoptedOwner(sName.clone(), identityResource.clone(),
            fidentityCreateOwner(sName.fsBorrowName(), "7"), None).unwrap();
        dictRegistry.frecordCaptureOwnership(sName, &identityResource).unwrap()
    }

    async fn ftHoldDescribedSupervisor(
        recordEngine: &Arc<BrowserBootstrapEngine>, sName: &ResourceName, sKind: &str, sTarget: &str,
    ) -> (oneshot::Sender<()>, oneshot::Receiver<()>) {
        let (recordRelease, recordWait) = oneshot::channel();
        let (recordReady, recordStarted) = oneshot::channel();
        let recordReply = recordEngine.frecordSuperviseAdmittedMutationWithDescription(sName.clone(), sKind, sTarget, async move {
            recordReady.send(()).unwrap();
            recordWait.await.unwrap()
        }).unwrap();
        tokio::time::timeout(Duration::from_secs(5), recordStarted).await.unwrap().unwrap();
        (recordRelease, recordReply)
    }

    #[tokio::test]
    async fn fnDescribeEachLiveSupervisorInOrderAndKeepDroppedObserversVisible() {
        let lockRegistry = tokio::sync::Mutex::new(RuntimeOwnershipRegistry::fdictCreateEmpty());
        let recordEngine = Arc::new(BrowserBootstrapEngine::frecordCreate());
        let sZulu = ResourceName::fsCreate("zulu-owner".into());
        let sAlpha = ResourceName::fsCreate("alpha-owner".into());
        let (recordReleaseFirst, recordReplyFirst) =
            ftHoldDescribedSupervisor(&recordEngine, &sZulu, "running tests", "project north").await;
        let (recordReleaseAlpha, recordReplyAlpha) =
            ftHoldDescribedSupervisor(&recordEngine, &sAlpha, "checking files", "").await;
        let (recordReleaseLast, recordReplyLast) =
            ftHoldDescribedSupervisor(&recordEngine, &sZulu, "", "ignored without a kind").await;
        drop(recordReplyLast);

        {
            let dictRegistry = lockRegistry.lock().await;
            assert_eq!(recordEngine.flistDescribeEveryLiveMutation(&dictRegistry).unwrap(), vec![
                (sZulu.clone(), "running tests on project north".to_owned()),
                (sAlpha.clone(), "checking files".to_owned()),
                (sZulu.clone(), "a guarded operation".to_owned()),
            ]);
            assert_eq!(recordEngine.fsDescribeLiveMutationWork(&dictRegistry, &sZulu).unwrap(), "running tests on project north");
            assert_eq!(recordEngine.fsDescribeWorkBlockingAJoin(&dictRegistry, &sAlpha, "pipeline").unwrap(), "checking files");
        }
        recordReleaseFirst.send(()).unwrap();
        recordReplyFirst.await.unwrap();
        {
            let dictRegistry = lockRegistry.lock().await;
            assert_eq!(recordEngine.fsDescribeLiveMutationWork(&dictRegistry, &sZulu).unwrap(), "a guarded operation");
        }
        let setHeld = recordEngine.fsetDrainMutationSupervisors(&lockRegistry, Duration::ZERO).await.unwrap();
        assert_eq!(setHeld, BTreeSet::from([sZulu.clone(), sAlpha.clone()]));
        recordReleaseAlpha.send(()).unwrap();
        recordReplyAlpha.await.unwrap();
        {
            let dictRegistry = lockRegistry.lock().await;
            assert_eq!(recordEngine.flistDescribeEveryLiveMutation(&dictRegistry).unwrap(),
                vec![(sZulu.clone(), "a guarded operation".to_owned())]);
            assert_eq!(recordEngine.fsDescribeLiveMutationWork(&dictRegistry, &sAlpha).unwrap(), "");
        }
        recordReleaseLast.send(()).unwrap();
        assert!(recordEngine.fsetDrainMutationSupervisors(&lockRegistry, Duration::from_secs(5)).await.unwrap().is_empty());
        let dictRegistry = lockRegistry.lock().await;
        assert!(recordEngine.flistDescribeEveryLiveMutation(&dictRegistry).unwrap().is_empty());
    }

    #[tokio::test]
    async fn fnDescribeDurableGroupsInRegistrationOrderAcrossJoinTransferAndSettlement() {
        let recordEngine = Arc::new(BrowserBootstrapEngine::frecordCreate());
        let sAlpha = ResourceName::fsCreate("alpha-owner".into());
        let sZulu = ResourceName::fsCreate("zulu-owner".into());
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordAlpha = frecordAdoptOwner(&mut dictRegistry, &sAlpha);
        let recordZulu = frecordAdoptOwner(&mut dictRegistry, &sZulu);
        let recordFirst = recordEngine.frecordRegisterAdmittedDurableMember(
            &mut dictRegistry, &recordZulu, "pipeline-id".into(), DurableWork::Other("the pipeline run".into(), "pipeline", "project-A")).unwrap();
        let recordOther = recordEngine.frecordRegisterAdmittedDurableMember(
            &mut dictRegistry, &recordAlpha, "verify-id".into(), DurableWork::Other("the verification".into(), "", "")).unwrap();
        let recordSuccessor = dictRegistry.frecordReplaceAdoptedOwnership(
            &recordZulu, fidentityCreateOwner("zulu-successor", "8")).unwrap();
        let recordJoined = recordEngine.frecordRegisterAdmittedDurableMember(
            &mut dictRegistry, &recordSuccessor, "later-id".into(), DurableWork::Other("other wording".into(), "pipeline", "project-B")).unwrap();
        assert!(matches!(recordEngine.frecordRegisterAdmittedDurableMember(
            &mut dictRegistry, &recordSuccessor, "duplicate".into(), DurableWork::Other("duplicate key".into(), "pipeline", "project-B")),
            Err(BrowserConnectionError::Owner(OwnershipRegistryError::DurableTaskBusy { .. }))));
        let (recordRelease, recordReply) =
            ftHoldDescribedSupervisor(&recordEngine, &sZulu, "reading settings", "project south").await;
        assert_eq!(recordEngine.flistDescribeEveryLiveMutation(&dictRegistry).unwrap(), vec![
            (sZulu.clone(), "reading settings on project south".to_owned()),
            (sZulu.clone(), "the pipeline run".to_owned()),
            (sAlpha.clone(), "the verification".to_owned()),
        ]);
        assert_eq!(recordEngine.fsDescribeWorkBlockingAJoin(&dictRegistry, &sZulu, "pipeline").unwrap(),
            "reading settings on project south");
        recordRelease.send(()).unwrap();
        recordReply.await.unwrap();

        assert_eq!(recordEngine.fsDescribeLiveMutationWork(&dictRegistry, &sZulu).unwrap(), "a long-running task");
        for (sKind, sExpected) in [("pipeline", ""), ("Pipeline", "a long-running task"), ("", "a long-running task")] {
            assert_eq!(recordEngine.fsDescribeWorkBlockingAJoin(&dictRegistry, &sZulu, sKind).unwrap(), sExpected);
        }
        for sKind in ["", "pipeline"] {
            assert_eq!(recordEngine.fsDescribeWorkBlockingAJoin(&dictRegistry, &sAlpha, sKind).unwrap(), "a long-running task");
        }
        assert!(dictRegistry.fbFinishDurableTaskMember(&recordFirst));
        assert_eq!(recordEngine.flistDescribeEveryLiveMutation(&dictRegistry).unwrap(), vec![
            (sZulu.clone(), "the pipeline run".to_owned()), (sAlpha.clone(), "the verification".to_owned()),
        ]);
        assert!(dictRegistry.fbFinishDurableTaskMember(&recordJoined));
        assert_eq!(recordEngine.fsDescribeLiveMutationWork(&dictRegistry, &sZulu).unwrap(), "");
        assert_eq!(recordEngine.flistDescribeEveryLiveMutation(&dictRegistry).unwrap(),
            vec![(sAlpha.clone(), "the verification".to_owned())]);
        let recordNext = recordEngine.frecordRegisterAdmittedDurableMember(
            &mut dictRegistry, &recordSuccessor, "next-id".into(), DurableWork::Other("the next run".into(), "pipeline", "project-A")).unwrap();
        assert_eq!(recordEngine.flistDescribeEveryLiveMutation(&dictRegistry).unwrap(), vec![
            (sAlpha.clone(), "the verification".to_owned()), (sZulu.clone(), "the next run".to_owned()),
        ]);

        let lockRegistry = tokio::sync::Mutex::new(dictRegistry);
        assert_eq!(recordEngine.fsetDrainMutationSupervisors(&lockRegistry, Duration::ZERO).await.unwrap(),
            BTreeSet::from([sZulu.clone(), sAlpha.clone()]));
        let mut dictRegistry = lockRegistry.lock().await;
        assert!(dictRegistry.fbFinishDurableTaskMember(&recordOther));
        assert!(dictRegistry.fbFinishDurableTaskMember(&recordNext));
        assert!(recordEngine.flistDescribeEveryLiveMutation(&dictRegistry).unwrap().is_empty());
    }

    #[tokio::test]
    async fn fnRetireOnlyTheFinishedSupervisorAndWaitForItsPeer() {
        let lockRegistry = tokio::sync::Mutex::new(RuntimeOwnershipRegistry::fdictCreateEmpty());
        let recordEngine = Arc::new(BrowserBootstrapEngine::frecordCreate());
        let sName = ResourceName::fsCreate("owner-a".into());
        let sPeer = ResourceName::fsCreate("owner-b".into());
        let (recordRelease, recordWait) = oneshot::channel();
        let recordFirst = recordEngine.frecordSuperviseAdmittedMutation(sName.clone(), async move {
            recordWait.await.unwrap()
        }).unwrap();
        let recordSecond = recordEngine.frecordSuperviseAdmittedMutation(sName.clone(), async { 9 }).unwrap();
        let (recordOther, recordBlock) = oneshot::channel();
        let recordThird = recordEngine.frecordSuperviseAdmittedMutation(sPeer.clone(), async move {
            recordBlock.await.unwrap()
        }).unwrap();
        let setBoth = BTreeSet::from([sName.clone(), sPeer.clone()]);
        assert_eq!(recordEngine.fsetReadLiveMutationSupervisors().unwrap(), setBoth);
        assert_eq!(recordSecond.await.unwrap(), 9);
        assert_eq!(recordEngine.fsetReadLiveMutationSupervisors().unwrap(), setBoth);

        let mut futureDrain = Box::pin(recordEngine.fsetDrainMutationSupervisors(&lockRegistry, Duration::from_secs(5)));
        assert!(futures_util::poll!(&mut futureDrain).is_pending());
        assert!(matches!(recordEngine.frecordSuperviseAdmittedMutation(sName.clone(), async {}),
            Err(BrowserConnectionError::ShuttingDown)));
        recordOther.send(17).unwrap();
        assert_eq!(recordThird.await.unwrap(), 17);
        assert_eq!(recordEngine.fsetReadLiveMutationSupervisors().unwrap(), BTreeSet::from([sName.clone()]));
        assert!(futures_util::poll!(&mut futureDrain).is_pending());
        drop(recordFirst);
        recordRelease.send(()).unwrap();
        assert!(futureDrain.await.unwrap().is_empty());
        assert!(matches!(recordEngine.frecordSuperviseAdmittedMutation(sName, async {}),
            Err(BrowserConnectionError::ShuttingDown)));
    }

    #[tokio::test]
    async fn fnKeepSupervisorAccountingThroughLostObserversAndCancelledDrains() {
        let lockRegistry = tokio::sync::Mutex::new(RuntimeOwnershipRegistry::fdictCreateEmpty());
        let recordEngine = Arc::new(BrowserBootstrapEngine::frecordCreate());
        let sName = ResourceName::fsCreate("stable-owner".into());
        let sGate = recordEngine.fsCloseAdmissions(None).unwrap();
        assert!(matches!(recordEngine.frecordSuperviseAdmittedMutation(sName.clone(), async {}),
            Err(BrowserConnectionError::QuitAdmissionsClosed)));
        assert!(recordEngine.fsetReadLiveMutationSupervisors().unwrap().is_empty());
        recordEngine.fnReopenAdmissions(&sGate).unwrap();
        let (recordRelease, recordWait) = oneshot::channel();
        let recordOutcome = recordEngine.frecordSuperviseAdmittedMutation(sName.clone(), async move {
            recordWait.await.unwrap()
        }).unwrap();
        drop(recordOutcome);
        let mut futureDrain = Box::pin(recordEngine.fsetDrainMutationSupervisors(&lockRegistry, Duration::from_secs(5)));
        assert!(futures_util::poll!(&mut futureDrain).is_pending());
        drop(futureDrain);
        assert!(matches!(recordEngine.frecordSuperviseAdmittedMutation(sName.clone(), async {}),
            Err(BrowserConnectionError::ShuttingDown)));
        let setRemaining = recordEngine.fsetDrainMutationSupervisors(&lockRegistry, Duration::ZERO).await.unwrap();
        assert_eq!(setRemaining, BTreeSet::from([sName]));
        recordRelease.send(()).unwrap();
        assert!(recordEngine.fsetDrainMutationSupervisors(&lockRegistry, Duration::from_secs(5)).await.unwrap().is_empty());
    }

    #[tokio::test]
    async fn fnKeepExistingWorkVisibleButRefuseNewSupervisorsWhenTheEngineCloses() {
        let recordEngine = Arc::new(BrowserBootstrapEngine::frecordCreate());
        let sName = ResourceName::fsCreate("closing-owner".into());
        let (recordRelease, recordWait) = oneshot::channel();
        let recordOutcome = recordEngine.frecordSuperviseAdmittedMutation(sName.clone(), async move {
            recordWait.await.unwrap()
        }).unwrap();
        recordEngine.fnClose().unwrap();
        assert!(matches!(recordEngine.frecordSuperviseAdmittedMutation(sName.clone(), async {}),
            Err(BrowserConnectionError::ShuttingDown)));
        assert_eq!(recordEngine.fsetReadLiveMutationSupervisors().unwrap(), BTreeSet::from([sName]));
        recordRelease.send(23).unwrap();
        assert_eq!(recordOutcome.await.unwrap(), 23);
        assert!(recordEngine.fsetReadLiveMutationSupervisors().unwrap().is_empty());
    }

    #[tokio::test]
    async fn fnRetainUncertainWorkWhenTheSupervisorPanics() {
        let lockRegistry = tokio::sync::Mutex::new(RuntimeOwnershipRegistry::fdictCreateEmpty());
        let recordEngine = Arc::new(BrowserBootstrapEngine::frecordCreate());
        let sName = ResourceName::fsCreate("uncertain-owner".into());
        let recordOutcome = recordEngine.frecordSuperviseAdmittedMutation::<()>(sName.clone(), async {
            panic!("fixture supervisor lost during settlement")
        }).unwrap();
        assert!(recordOutcome.await.is_err());
        assert_eq!(recordEngine.fsetReadLiveMutationSupervisors().unwrap(), BTreeSet::from([sName.clone()]));
        assert_eq!(recordEngine.fsetDrainMutationSupervisors(&lockRegistry, Duration::ZERO).await.unwrap(), BTreeSet::from([sName]));
    }
}
