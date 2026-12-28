//! App-owned canonical journal custody paired with the current runtime record.
//! No legacy acknowledgement or observation can construct this receipt.
#![forbid(unsafe_code)]

use crate::dockerContainerRead::{
    foptionalrecordObserveCreatedContainer, ClaimTargetChange, ClaimTargetObservation,
    DockerContainerObservation, DockerContainerReadError, DockerContainerSnapshot,
};
use crate::dockerExecRead::{
    ftAssessAndSummarizeJournalOperations, DockerJournalIdentityLists, DockerJournalObservedState,
    JournalOperationAssessment,
};
use crate::journalSession::JournalSessionVersion;
use std::collections::BTreeSet;
use std::fmt;
use std::sync::Arc;
use std::time::Instant;
use tokio::process::Command;
use tokio::sync::{oneshot, Mutex};
use vaibify_domain::operationJournal::{
    HolderField, HolderUpdate, JournalInteger, JournalRecord, KnownOperationKind, OperationIdentity, PythonString,
};
use vaibify_domain::ownershipIdentity::{OwnershipIdentity, S_NO_PRIOR_OWNER};
use vaibify_domain::resourceIdentity::{LeaseGeneration, ResourceName};
use vaibify_domain::resourceIdentity::{BrowserSessionIdentity, LeaseIdentity};
use vaibify_runtime::ownershipRegistry::{
    DurableTaskMember, OwnershipRegistryError, OwnershipSnapshot, RuntimeOwnershipRegistry, StartProgress, StartReservation,
};
use crate::browserBootstrap::{
    fidentityMintHostClaimLease, fsMintOpaqueHexIdentifier,
    BrowserBootstrapEngine, BrowserConnectionError, BrowserStartCancelWait, DurableWork, FailedStartPhysicalSettlement,
};
use crate::journalResourceLease::JournalResourceError;
use crate::journalDiskStore::JournalStoreReceipt;
use crate::journalSession::{JournalSession, JournalSessionError};
use crate::ownedChild::{
    fiReadCurrentProcessGroup, foptionalsReadCurrentClaimIso, OwnedChildCaptureLimits, OwnedChildRefusal,
    OwnedChildSpawnFailure, OwnedChildTiming, ReservedStartControl, ReservedStartTask,
};
use crate::resourceAcquisition::lifecycleLock::ClaimLifecycleLockError;

pub(crate) enum JournalOwnerError {
    Resource(JournalResourceError),
    Registry(OwnershipRegistryError),
    BrowserClaim(BrowserConnectionError),
    ClaimTarget(ClaimTargetChange),
    ClaimRetryExpired,
    ClaimLifecycle(ClaimLifecycleLockError),
    HostLeaseEntropy,
    HelperIdentityUnavailable,
    HelperClockUnavailable,
    HelperRefused {
        errorCause: Box<JournalOwnerError>,
        resultCleanup: Result<JournalStoreReceipt, JournalSessionError>,
    },
    Journal(JournalSessionError),
    DockerRead(DockerContainerReadError),
    StartTask(OwnedChildRefusal),
    StartSpawn(OwnedChildSpawnFailure),
    StartNotRegistered,
    StartNotPromoted,
    StartNotAmended,
    StartInspectionRefused(DockerContainerObservation),
    StaleStartObservation,
    ProjectBusy,
    JournalWorker(tokio::task::JoinError),
    DurableWorker(tokio::task::JoinError),
    DurableCompletionRefused { errorWork: Box<JournalOwnerError>, errorRetirement: Box<JournalOwnerError> },
    LiveTerminalRecords,
}

impl fmt::Debug for JournalOwnerError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        let sDescription = match self {
            Self::Resource(_) => "Resource", Self::Registry(_) => "Registry", Self::BrowserClaim(_) => "BrowserClaim",
            Self::ClaimTarget(_) => "ClaimTarget",
            Self::ClaimRetryExpired => "ClaimRetryExpired",
            Self::ClaimLifecycle(_) => "ClaimLifecycle",
            Self::HostLeaseEntropy => "HostLeaseEntropy",
            Self::HelperIdentityUnavailable => "HelperIdentityUnavailable",
            Self::HelperClockUnavailable => "HelperClockUnavailable",
            Self::HelperRefused { .. } => "HelperRefused",
            Self::Journal(_) => "Journal",
            Self::DockerRead(_) => "DockerRead",
            Self::StartTask(_) => "StartTask",
            Self::StartSpawn(_) => "StartSpawn",
            Self::StartNotRegistered => "StartNotRegistered",
            Self::StartNotPromoted => "StartNotPromoted",
            Self::StartNotAmended => "StartNotAmended",
            Self::StartInspectionRefused(_) => "StartInspectionRefused",
            Self::StaleStartObservation => "StaleStartObservation",
            Self::ProjectBusy => "ProjectBusy",
            Self::JournalWorker(_) => "JournalWorker",
            Self::DurableWorker(_) => "DurableWorker",
            Self::DurableCompletionRefused { errorWork, errorRetirement } => return formatter
                .debug_struct("DurableCompletionRefused").field("work", errorWork)
                .field("retirement", errorRetirement).finish(),
            Self::LiveTerminalRecords => "LiveTerminalRecords",
        };
        formatter.write_str(sDescription)
    }
}

/// A failed transfer retains the same canonical session and any recorded owner.
#[must_use]
pub(crate) struct JournalOwnerFailure {
    optionalrecordSession: Option<JournalSession>,
    errorCause: JournalOwnerError,
    bRegistryRecordWasInserted: bool,
}

impl fmt::Debug for JournalOwnerFailure {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.debug_struct("JournalOwnerFailure")
            .field("cause", &self.errorCause)
            .field("registryRecordWasInserted", &self.bRegistryRecordWasInserted).finish()
    }
}

impl JournalOwnerFailure {
    fn ferrorRetain(
        recordSession: JournalSession, errorCause: JournalOwnerError,
        bRegistryRecordWasInserted: bool,
    ) -> Self {
        Self { optionalrecordSession: Some(recordSession), errorCause, bRegistryRecordWasInserted }
    }

    pub(crate) fn ferrorBorrowCause(&self) -> &JournalOwnerError { &self.errorCause }

    /// Reports an earlier insertion, never whether that owner is still current.
    pub(crate) fn fbDidInsertRegistryRecord(&self) -> bool { self.bRegistryRecordWasInserted }

    pub(crate) fn frecordRecoverSession(mut self) -> JournalSession {
        self.optionalrecordSession.take().expect("failed transfer retains its owned session")
    }
}

impl Drop for JournalOwnerFailure {
    fn drop(&mut self) {
        if let Some(recordSession) = self.optionalrecordSession.take() {
            std::mem::forget(recordSession);
        }
    }
}

/// A non-cloneable, non-serializable receipt owning an already admitted session.
#[must_use]
pub(crate) struct CanonicalJournalOwner {
    optionalrecordSession: Option<JournalSession>,
    recordOwnership: OwnershipSnapshot,
    optionaltStart: Option<(Arc<StartReservation>, JournalRecord)>,
    optionalrecordPromotedStart: Option<Arc<JournalRecord>>,
    optionalsAmendedContainerId: Option<Arc<PythonString>>,
}

/// A journal failure and a child request failure can occur together.
#[must_use]
pub(crate) struct CanonicalStartCancellation {
    pub(crate) recordWait: BrowserStartCancelWait,
    pub(crate) resultJournal: Result<JournalStoreReceipt, JournalOwnerError>,
    pub(crate) resultChildRequest: Result<(), OwnedChildRefusal>,
}

/// A paused automatic read has no worker or result. An admitted read's reply
/// can be dropped independently of its supervised worker.
pub(crate) enum AutomaticRead<T> {
    Paused(String),
    Supervised(oneshot::Receiver<Result<T, JournalOwnerError>>),
}

/// Each launch returns its own reply. The receipt remains with the worker.
pub(crate) struct DurableMemberLaunch<T> {
    pub(crate) sTaskId: String,
    pub(crate) iOwnerGeneration: LeaseGeneration,
    pub(crate) recordOutcome: oneshot::Receiver<Result<T, JournalOwnerError>>,
}

/// The worker declares checked physical completion separately from its result.
pub(crate) enum DurableMemberCompletion<T> {
    Conclusive(Result<T, JournalOwnerError>),
    Unconfirmed(JournalOwnerError),
}

/// Commit-time authority for the exact registered member. It borrows the
/// existing canonical session and cannot transfer custody or retire the member.
pub(crate) struct DurableMemberExecution {
    lockProject: Arc<Mutex<CanonicalJournalOwner>>,
    lockRegistry: Arc<Mutex<RuntimeOwnershipRegistry>>,
    recordMember: DurableTaskMember,
}

impl Drop for DurableMemberExecution {
    fn drop(&mut self) {
        self.recordMember.fnRecordWorkerFinished();
    }
}

impl DurableMemberExecution {
    /// Blocking worker checkpoint for a short journal or effect phase. Long
    /// waits and physical execution occur between checkpoints. Reenter before
    /// each later effect after a wait. The supplied generation can follow a transfer.
    pub(crate) fn fgenericWithCurrentDurableMember<T, F>(&self, genericCommit: F) -> Result<T, JournalOwnerError>
    where F: FnOnce(&mut JournalSession, &LeaseGeneration) -> Result<T, JournalOwnerError>,
    {
        let mut lockOwner = self.lockProject.blocking_lock();
        self.fnRequireCanonicalRow(&lockOwner)?;
        let recordSession = lockOwner.optionalrecordSession.as_mut().expect("canonical owner retains its session");
        let iGeneration = {
            let lockCurrent = self.lockRegistry.blocking_lock();
            let iCurrent = lockCurrent.fiRequireDurableMemberGeneration(&self.recordMember)
                .map_err(JournalOwnerError::Registry)?;
            recordSession.fnRequireCurrentWritableResource().map_err(JournalOwnerError::Resource)?;
            iCurrent.clone()
        };
        genericCommit(recordSession, &iGeneration)
    }

    fn fnRequireCanonicalRow(&self, recordOwner: &CanonicalJournalOwner) -> Result<(), JournalOwnerError> {
        if !self.recordMember.fbBelongsToOwnershipRow(&recordOwner.recordOwnership) {
            return Err(JournalOwnerError::Registry(OwnershipRegistryError::WrongResource));
        }
        Ok(())
    }

    /// A poison refusal blocks effects, but does not erase physical completion.
    async fn fnRetireCompletedDurableMember(&self) -> Result<(), JournalOwnerError> {
        let lockOwner = self.lockProject.lock().await;
        self.fnRequireCanonicalRow(&lockOwner)?;
        if !self.lockRegistry.lock().await.fbFinishDurableTaskMember(&self.recordMember) {
            return Err(JournalOwnerError::Registry(OwnershipRegistryError::StaleDurableTaskMember));
        }
        Ok(())
    }
}

/// Report the physical outcome independently of the attempt to settle or quarantine it.
#[must_use]
pub(crate) struct AutomaticReadCompletion<T> {
    pub(crate) sOperationId: PythonString,
    pub(crate) resultWorker: Result<T, String>,
    pub(crate) resultJournal: Result<JournalStoreReceipt, JournalSessionError>,
}

/// Only the canonical owner can designate a Start child under current admission.
pub(crate) struct AdmittedStartLaunch<'a> {
    recordReservation: &'a Arc<StartReservation>,
    processCommand: Command,
}

impl<'a> AdmittedStartLaunch<'a> {
    pub(crate) fn ftTakeLaunch(self) -> (&'a Arc<StartReservation>, Command) {
        (self.recordReservation, self.processCommand)
    }
}

/// A successful-start observation tied to one confirmed amendment.
#[must_use]
pub(crate) struct StartedContainerEvidence {
    recordReservation: Arc<StartReservation>,
    identityLease: LeaseIdentity,
    recordPromoted: Arc<JournalRecord>,
    sAmendedContainerId: Arc<PythonString>,
    optionalrecordRunning: Option<DockerContainerSnapshot>,
}

impl StartedContainerEvidence {
    /// None records that the name list was unanswered and inspection did not run.
    pub(crate) fn foptionalrecordBorrowRunningInspection(&self) -> Option<&DockerContainerSnapshot> {
        self.optionalrecordRunning.as_ref()
    }
}

/// The checked commit lends its exact mutable session to the journal writer.
pub(crate) struct StartedContainerCommit<'a> {
    recordSession: &'a mut JournalSession,
    recordPromoted: &'a JournalRecord,
    sAmendedContainerId: &'a PythonString,
}

impl<'a> StartedContainerCommit<'a> {
    pub(crate) fn ftTakeSessionAndAmendment(self) -> (&'a mut JournalSession, &'a JournalRecord, &'a PythonString) {
        (self.recordSession, self.recordPromoted, self.sAmendedContainerId)
    }
}

impl fmt::Debug for CanonicalJournalOwner {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str("CanonicalJournalOwner")
    }
}

impl CanonicalJournalOwner {
    pub(crate) fn frecordAdoptCurrentSession(
        recordSession: JournalSession, dictRegistry: &mut RuntimeOwnershipRegistry,
        identityOwnership: OwnershipIdentity, optionalsPoison: Option<PythonString>,
    ) -> Result<Self, JournalOwnerFailure> {
        Self::frecordAdoptCurrentSessionWithContainerId(
            recordSession, dictRegistry, identityOwnership, optionalsPoison, None)
    }

    /// The session supplies the canonical name and ID. The claim ID is a separate caller fact.
    fn frecordAdoptCurrentSessionWithContainerId(
        recordSession: JournalSession, dictRegistry: &mut RuntimeOwnershipRegistry,
        identityOwnership: OwnershipIdentity, optionalsPoison: Option<PythonString>, optionalsContainerId: Option<String>,
    ) -> Result<Self, JournalOwnerFailure> {
        let (sName, identityResource) = recordSession.ftBorrowResourceIdentity();
        let resultInsert = recordSession.fnRevalidateCurrentResource().map_err(JournalOwnerError::Resource).and_then(|_| {
            dictRegistry.fnRecordAdoptedOwnerWithContainerId(sName.clone(), identityResource.clone(),
                identityOwnership, optionalsPoison, optionalsContainerId).map_err(JournalOwnerError::Registry)
        });
        Self::frecordFinishAdoptedClaim(recordSession, dictRegistry, resultInsert)
    }

    /// Revalidate the already authorized fresh claim before its passive credential recheck.
    /// The caller retains exclusive registry access throughout.
    pub(crate) fn frecordAdoptAuthenticatedBrowserClaim(
        recordSession: JournalSession, dictRegistry: &mut RuntimeOwnershipRegistry, identityOwnership: OwnershipIdentity,
        recordClaimTarget: &ClaimTargetObservation, recordEngine: &BrowserBootstrapEngine, sCredential: &str,
    ) -> Result<Self, JournalOwnerFailure> {
        let resultInsert = recordEngine.fnInsertAuthenticatedBrowserClaim(
            dictRegistry, &recordSession, identityOwnership, recordClaimTarget, sCredential,
        );
        Self::frecordFinishAdoptedClaim(recordSession, dictRegistry, resultInsert)
    }

    /// Adopt an already authorized fresh claim for a registered host fixture.
    /// The caller supplies the selected host target, the earlier authenticated
    /// browser identity and exclusive registry access. Check lifecycle admission
    /// before the passive credential recheck and return a lease only on adoption.
    pub(crate) fn ftAdoptAuthenticatedHostClaim(
        recordSession: JournalSession, dictRegistry: &mut RuntimeOwnershipRegistry,
        identityBrowser: &BrowserSessionIdentity, recordClaimTarget: &ClaimTargetObservation,
        recordEngine: &BrowserBootstrapEngine, sCredential: &str,
    ) -> Result<(Self, LeaseIdentity), JournalOwnerFailure> {
        let (sName, _) = recordSession.ftBorrowResourceIdentity();
        if let Err(errorTarget) = recordClaimTarget.fnRequireHostName(sName) {
            return Err(JournalOwnerFailure::ferrorRetain(recordSession, JournalOwnerError::ClaimTarget(errorTarget), false));
        }
        let resultLifecycle = recordEngine.fnRequireOpenBrowserClaimAdmissions()
            .map_err(JournalOwnerError::BrowserClaim)
            .and_then(|()| recordSession.fnProbeBoundClaimLifecycle().map_err(|errorLifecycle| match errorLifecycle {
                ClaimLifecycleLockError::Canonical(errorResource) => JournalOwnerError::Resource(errorResource),
                errorLifecycle => JournalOwnerError::ClaimLifecycle(errorLifecycle),
            }));
        if let Err(errorLifecycle) = resultLifecycle {
            return Err(JournalOwnerFailure::ferrorRetain(recordSession, errorLifecycle, false));
        }
        let identityLease = match fidentityMintHostClaimLease() {
            Ok(identityLease) => identityLease,
            Err(_) => return Err(JournalOwnerFailure::ferrorRetain(recordSession, JournalOwnerError::HostLeaseEntropy, false)),
        };
        let identityOwnership = OwnershipIdentity::fidentityRecordOwnership(
            LeaseIdentity::fidentityCreateLease(S_NO_PRIOR_OWNER.into()), identityLease.clone(),
            LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal("1").expect("initial generation")),
            identityBrowser.clone(),
        );
        let recordOwner = Self::frecordAdoptAuthenticatedBrowserClaim(
            recordSession, dictRegistry, identityOwnership, recordClaimTarget, recordEngine, sCredential,
        )?;
        Ok((recordOwner, identityLease))
    }

    fn frecordFinishAdoptedClaim(
        recordSession: JournalSession, dictRegistry: &RuntimeOwnershipRegistry, resultInsert: Result<(), JournalOwnerError>,
    ) -> Result<Self, JournalOwnerFailure> {
        if let Err(errorClaim) = resultInsert {
            return Err(JournalOwnerFailure::ferrorRetain(recordSession, errorClaim, false));
        }
        let (sName, identityResource) = recordSession.ftBorrowResourceIdentity();
        let recordOwnership = match dictRegistry.frecordCaptureOwnership(sName, identityResource) {
            Ok(recordOwnership) => recordOwnership,
            Err(errorRegistry) => return Err(JournalOwnerFailure::ferrorRetain(recordSession,
                JournalOwnerError::Registry(errorRegistry), true)),
        };
        Ok(Self { optionalrecordSession: Some(recordSession), recordOwnership, optionaltStart: None,
            optionalrecordPromotedStart: None, optionalsAmendedContainerId: None })
    }

    /// Adopt an already authorized fresh start after its canonical journal is prepared.
    pub(crate) fn ftAdoptCurrentStart(
        recordSession: JournalSession, dictRegistry: &mut RuntimeOwnershipRegistry,
        identityOwnership: OwnershipIdentity, identityOperation: &OperationIdentity,
    ) -> Result<(Self, Arc<StartReservation>), JournalOwnerFailure> {
        let recordPrepared = match recordSession.frecordReadPreparedStart(identityOperation) {
            Ok(recordPrepared) => recordPrepared,
            Err(errorJournal) => return Err(JournalOwnerFailure::ferrorRetain(recordSession,
                JournalOwnerError::Journal(errorJournal), false)),
        };
        let (sName, identityResource) = recordSession.ftBorrowResourceIdentity();
        let (recordOwnership, recordReservation) = match dictRegistry.ftRecordAdoptedStart(
            sName.clone(), identityResource.clone(), identityOwnership,
            identityOperation.fsBorrowOperationId().clone(),
        ) {
            Ok(tAdoption) => tAdoption,
            Err(errorRegistry) => return Err(JournalOwnerFailure::ferrorRetain(recordSession,
                JournalOwnerError::Registry(errorRegistry), false)),
        };
        let optionaltStart = Some((Arc::clone(&recordReservation), recordPrepared));
        Ok((Self { optionalrecordSession: Some(recordSession), recordOwnership, optionaltStart,
            optionalrecordPromotedStart: None, optionalsAmendedContainerId: None }, recordReservation))
    }

    pub(crate) fn frecordBorrowOwnership(&self) -> &OwnershipSnapshot { &self.recordOwnership }

    /// Retry an admitted browser claim against its original owner and lease.
    /// The caller has selected the target and completed any coordinator retry.
    pub(crate) async fn fnClaimWithSameBrowserLease(
        lockProject: &Arc<Mutex<Self>>, lockRegistry: &Arc<Mutex<RuntimeOwnershipRegistry>>,
        recordExpectedOwner: &OwnershipSnapshot, recordEngine: &Arc<BrowserBootstrapEngine>, sCredential: &str,
        identityLease: &LeaseIdentity, optionalrecordDeadline: Option<Instant>,
    ) -> Result<(), JournalOwnerError> {
        if recordEngine.fbQuitAdmissionGateClosed()
            .map_err(|_| JournalOwnerError::BrowserClaim(BrowserConnectionError::CredentialStoreUnavailable))?
        {
            return Err(JournalOwnerError::BrowserClaim(BrowserConnectionError::QuitAdmissionsClosed));
        }
        let lockOwner = Arc::clone(lockProject).lock_owned().await;
        let lockCurrent = Arc::clone(lockRegistry).lock_owned().await;
        Self::fnRequireClaimRetryOnTime(optionalrecordDeadline)?;
        recordEngine.fnRequireOpenBrowserClaimAdmissions().map_err(JournalOwnerError::BrowserClaim)?;
        lockOwner.fnRequireCurrentClaimOwner(&lockCurrent, recordExpectedOwner)?;

        let recordWorkerEngine = Arc::clone(recordEngine);
        // Dropping the waiter cancels a probe that has yet to start.
        let (recordProbe, recordWaitProbe) = tokio::sync::oneshot::channel::<()>();
        let optionaltProbe = tokio::task::spawn_blocking(move || {
            if recordProbe.is_closed() { return None; }
            let resultProbe = Self::fnRequireClaimRetryOnTime(optionalrecordDeadline)
                .and_then(|()| recordWorkerEngine.fnRequireOpenBrowserClaimAdmissions().map_err(JournalOwnerError::BrowserClaim))
                .and_then(|()| lockOwner.optionalrecordSession.as_ref().expect("current claim retains its canonical session")
                    .fnProbeBoundClaimLifecycle().map_err(JournalOwnerError::ClaimLifecycle));
            Some((lockOwner, lockCurrent, resultProbe))
        }).await.map_err(JournalOwnerError::JournalWorker)?;
        drop(recordWaitProbe);
        let (lockOwner, mut lockCurrent, resultProbe) = optionaltProbe.expect("the claim caller retained its probe");
        resultProbe?;
        lockOwner.fnRequireCurrentClaimOwner(&lockCurrent, recordExpectedOwner)?;
        let recordSession = lockOwner.optionalrecordSession.as_ref().expect("current claim retains its canonical session");
        let bRefreshed = recordSession.fgenericWithCurrentClaimAdmission(||
            recordEngine.fbRefreshBrowserSameLeaseClaim(&mut lockCurrent, &lockOwner.recordOwnership, sCredential, identityLease))
            .map_err(JournalOwnerError::Resource)?.map_err(JournalOwnerError::BrowserClaim)?;
        if !bRefreshed {
            return Err(JournalOwnerError::Registry(OwnershipRegistryError::ForeignLease));
        }
        Ok(())
    }

    fn fnRequireClaimRetryOnTime(optionalrecordDeadline: Option<Instant>) -> Result<(), JournalOwnerError> {
        if optionalrecordDeadline.is_some_and(|recordDeadline| Instant::now() >= recordDeadline) {
            return Err(JournalOwnerError::ClaimRetryExpired);
        }
        Ok(())
    }

    fn fnRequireCurrentClaimOwner(
        &self, dictRegistry: &RuntimeOwnershipRegistry, recordExpectedOwner: &OwnershipSnapshot,
    ) -> Result<(), JournalOwnerError> {
        let recordSession = self.optionalrecordSession.as_ref().expect("canonical owner retains its session");
        let (sName, _) = recordSession.ftBorrowResourceIdentity();
        if sName.fsBorrowName() != recordExpectedOwner.ftBorrowBrowserBinding().0 {
            return Err(JournalOwnerError::Registry(OwnershipRegistryError::WrongResource));
        }
        dictRegistry.frecordReadBrowserActivity(recordExpectedOwner).map_err(JournalOwnerError::Registry)?;
        dictRegistry.frecordReadBrowserActivity(&self.recordOwnership).map_err(JournalOwnerError::Registry)?;
        Ok(())
    }

    /// Recheck the captured lane after queuing an already authorized mutation.
    /// This does not authenticate the caller or establish disk admission.
    pub(crate) fn fnRequireCurrentMutationOwner(
        &self, dictRegistry: &RuntimeOwnershipRegistry, recordExpected: &OwnershipSnapshot,
    ) -> Result<(), JournalOwnerError> {
        self.fnRequireCurrentClaimOwner(dictRegistry, recordExpected)?;
        if dictRegistry.fbReadPoisonPresence(&self.recordOwnership).map_err(JournalOwnerError::Registry)? {
            return Err(JournalOwnerError::Registry(OwnershipRegistryError::Poisoned));
        }
        Ok(())
    }

    fn fsReadHelperTime() -> Result<PythonString, JournalOwnerError> {
        foptionalsReadCurrentClaimIso().map(|sTime| PythonString::fsCreateFromUnicode(&sTime))
            .ok_or(JournalOwnerError::HelperClockUnavailable)
    }

    fn frecordCaptureHelperHolder() -> Result<HolderUpdate, JournalOwnerError> {
        let iPid = JournalInteger::fiCreateFromDecimal(&std::process::id().to_string())
            .map_err(|_| JournalOwnerError::HelperIdentityUnavailable)?;
        let iGroup = JournalInteger::fiCreateFromDecimal(&fiReadCurrentProcessGroup().to_string())
            .map_err(|_| JournalOwnerError::HelperIdentityUnavailable)?;
        let mut recordHolder = HolderUpdate::frecordCreateEmpty();
        for recordField in [HolderField::HolderPid(iPid), HolderField::HolderProcessGroup(iGroup)] {
            recordHolder.fnInsert(recordField)
                .map_err(|errorCause| JournalOwnerError::Journal(JournalSessionError::Transition(errorCause)))?;
        }
        Ok(recordHolder)
    }

    fn ferrorRefuseUnstartedHelper(
        &mut self, sOperationId: &PythonString, errorCause: JournalOwnerError,
    ) -> JournalOwnerError {
        let recordSession = self.optionalrecordSession.as_mut().expect("a prepared helper retains its session");
        JournalOwnerError::HelperRefused {
            errorCause: Box::new(errorCause),
            resultCleanup: recordSession.frecordSettleOperation(sOperationId),
        }
    }

    fn fsAdmitAutomaticHelper(
        &mut self, lockRegistry: &Mutex<RuntimeOwnershipRegistry>, recordExpected: &OwnershipSnapshot,
        sTarget: PythonString,
    ) -> Result<PythonString, JournalOwnerError> {
        let recordHolder = Self::frecordCaptureHelperHolder()?;
        let sIdentifier = fsMintOpaqueHexIdentifier().map_err(|_| JournalOwnerError::HelperIdentityUnavailable)?;
        let sOperationId = PythonString::fsCreateFromUnicode(&sIdentifier);
        let recordSession = self.optionalrecordSession.as_mut().expect("an admitted read retains its session");
        recordSession.ftPrepareOperation(sOperationId.clone(), KnownOperationKind::Helper, sTarget,
            Self::fsReadHelperTime()?).map_err(JournalOwnerError::Journal)?;
        let sInFlight = self.fnRecheckAutomaticRead(lockRegistry, recordExpected)
            .and_then(|()| Self::fsReadHelperTime())
            .map_err(|errorCause| self.ferrorRefuseUnstartedHelper(&sOperationId, errorCause))?;
        let recordSession = self.optionalrecordSession.as_mut().expect("a prepared helper retains its session");
        recordSession.frecordPromoteOperation(&sOperationId, &recordHolder, sInFlight)
            .map_err(JournalOwnerError::Journal)?;
        recordSession.fnVerifyOperationIdentity(&sOperationId, &recordHolder)
            .map_err(JournalOwnerError::Journal)
            .and_then(|()| self.fnRecheckAutomaticRead(lockRegistry, recordExpected))
            .map_err(|errorCause| self.ferrorRefuseUnstartedHelper(&sOperationId, errorCause))?;
        Ok(sOperationId)
    }

    /// Run the already authorized read in its helper journal. The worker returns
    /// only after its physical work ends. Its error text must be safe to publish.
    pub(crate) fn frecordSuperviseJournaledAutomaticRead<T, F>(
        recordEngine: &Arc<BrowserBootstrapEngine>, lockProject: &Arc<Mutex<Self>>,
        lockRegistry: &Arc<Mutex<RuntimeOwnershipRegistry>>, recordExpected: OwnershipSnapshot,
        sTarget: &str, genericWorker: F,
    ) -> Result<AutomaticRead<AutomaticReadCompletion<T>>, JournalOwnerError>
    where
        T: Send + 'static,
        F: FnOnce() -> Result<T, String> + Send + 'static,
    {
        let sDetail = PythonString::fsCreateFromUnicode(sTarget);
        Self::frecordSuperviseAdmittedAutomaticRead(recordEngine, lockProject, lockRegistry, recordExpected, sTarget,
            move |recordOwner, lockRegistry, recordExpected| {
                let sOperationId = recordOwner.fsAdmitAutomaticHelper(lockRegistry, recordExpected, sDetail)?;
                let resultWorker = genericWorker();
                recordOwner.fnRecheckAutomaticRead(lockRegistry, recordExpected)?;
                let recordSession = recordOwner.optionalrecordSession.as_mut().expect("an admitted read retains its session");
                let resultJournal = match &resultWorker {
                    Ok(_) => recordSession.frecordSettleOperation(&sOperationId),
                    Err(sReason) => {
                        let sNote = PythonString::fsCreateFromUnicode(&format!("worker failed before settling: {sReason}"));
                        recordSession.frecordMarkNeedsReconciliation(&sOperationId, Some(&sNote))
                    }
                };
                Ok(AutomaticReadCompletion { sOperationId, resultWorker, resultJournal })
            })
    }

    /// Start only an already admitted automatic read. The caller supplies its
    /// project's canonical lock and the captured owner for that admission.
    /// The worker owns prepare, effects, and physical settlement, including
    /// any failure. Revalidate before effects and settlement after any wait.
    fn frecordSuperviseAdmittedAutomaticRead<T, F>(
        recordEngine: &Arc<BrowserBootstrapEngine>, lockProject: &Arc<Mutex<Self>>,
        lockRegistry: &Arc<Mutex<RuntimeOwnershipRegistry>>, recordExpected: OwnershipSnapshot,
        sTarget: &str, genericWorker: F,
    ) -> Result<AutomaticRead<T>, JournalOwnerError>
    where
        T: Send + 'static,
        F: FnOnce(&mut Self, &Mutex<RuntimeOwnershipRegistry>, &OwnershipSnapshot) -> Result<T, JournalOwnerError>
            + Send + 'static,
    {
        let optionallockOwner = Arc::clone(lockProject).try_lock_owned().ok();
        let lockCurrent = lockRegistry.try_lock()
            .map_err(|_| JournalOwnerError::BrowserClaim(BrowserConnectionError::ReleaseActivityUnavailable))?;
        if let Some(lockOwner) = &optionallockOwner {
            lockOwner.fnRequireCurrentMutationOwner(&lockCurrent, &recordExpected)?;
        } else if lockCurrent.fbReadPoisonPresence(&recordExpected).map_err(JournalOwnerError::Registry)? {
            return Err(JournalOwnerError::Registry(OwnershipRegistryError::Poisoned));
        }

        let lockRegistry = Arc::clone(lockRegistry);
        let recordExpectedWorker = recordExpected.clone();
        recordEngine.frecordSuperviseAutomaticRead(&lockCurrent, &recordExpected, optionallockOwner.is_none(),
            sTarget, async move {
                let mut lockOwner = optionallockOwner.expect("an admitted automatic read holds the project gate");
                tokio::task::spawn_blocking(move || {
                    lockOwner.fnRecheckAutomaticRead(&lockRegistry, &recordExpectedWorker)?;
                    let genericOutcome = genericWorker(&mut lockOwner, &lockRegistry, &recordExpectedWorker)?;
                    // Verify custody without replacing a failed store receipt with its write-uncertain flag.
                    let lockCurrent = lockRegistry.blocking_lock();
                    lockOwner.fnRequireCurrentMutationOwner(&lockCurrent, &recordExpectedWorker)?;
                    let recordSession = lockOwner.optionalrecordSession.as_ref().expect("the worker retains its session");
                    recordSession.fnRevalidateCurrentResource().map_err(JournalOwnerError::Resource)?;
                    recordSession.fgenericWithCurrentClaimAdmission(|| genericOutcome).map_err(JournalOwnerError::Resource)
                }).await.expect("a lost automatic read worker leaves its supervision registered")
            }).map_err(JournalOwnerError::BrowserClaim)
    }

    /// Blocking worker guard for current ownership and its retained canonical lease.
    pub(crate) fn fnRecheckAutomaticRead(
        &self, lockRegistry: &Mutex<RuntimeOwnershipRegistry>, recordExpected: &OwnershipSnapshot,
    ) -> Result<(), JournalOwnerError> {
        let lockCurrent = lockRegistry.blocking_lock();
        self.fnRequireCurrentMutationOwner(&lockCurrent, recordExpected)?;
        self.optionalrecordSession.as_ref().expect("canonical owner retains its session")
            .fnRequireCurrentWritableResource().map_err(JournalOwnerError::Resource)
    }

    /// The caller already authorized this member and supplies its captured
    /// owner and the project's existing canonical custody. Register under the
    /// project gate, then let distinct members run outside that gate.
    pub(crate) async fn frecordLaunchAdmittedDurableMember<T, F>(
        recordEngine: &BrowserBootstrapEngine, lockProject: &Arc<Mutex<Self>>,
        lockRegistry: &Arc<Mutex<RuntimeOwnershipRegistry>>, recordExpected: &OwnershipSnapshot,
        recordWork: DurableWork<'_>, genericWorker: F,
    ) -> Result<DurableMemberLaunch<T>, JournalOwnerError>
    where
        T: Send + 'static,
        F: FnOnce(&DurableMemberExecution) -> DurableMemberCompletion<T> + Send + 'static,
    {
        recordEngine.fnRequireOpenBrowserClaimAdmissions().map_err(JournalOwnerError::BrowserClaim)?;
        let lockOwner = Arc::clone(lockProject).lock_owned().await;
        if !lockOwner.recordOwnership.fbSharesResourceRow(recordExpected) {
            return Err(JournalOwnerError::Registry(OwnershipRegistryError::WrongResource));
        }
        let lockCurrent = Arc::clone(lockRegistry).lock_owned().await;
        let (lockOwner, mut lockCurrent, sTaskId) = tokio::task::spawn_blocking(move || {
            let sTaskId = BrowserBootstrapEngine::fsMintDurableExecutionId()?;
            lockOwner.optionalrecordSession.as_ref().expect("canonical owner retains its session")
                .fnRequireCurrentWritableResource().map_err(JournalOwnerError::Resource)?;
            Ok::<_, JournalOwnerError>((lockOwner, lockCurrent, sTaskId))
        }).await.map_err(JournalOwnerError::JournalWorker)??;

        let recordSession = lockOwner.optionalrecordSession.as_ref().expect("canonical owner retains its session");
        let recordMember = recordSession.fgenericWithCurrentClaimAdmission(|| {
            recordEngine.frecordRegisterAdmittedDurableExecution(
                &mut lockCurrent, recordExpected, sTaskId, recordWork)
        }).map_err(JournalOwnerError::Resource)??;
        let iOwnerGeneration = lockCurrent.foptionaliReadOwnerGeneration(recordExpected.fsBorrowResourceName())
            .expect("registration has a current owner").clone();
        let sTaskId = recordMember.fsBorrowTaskId().to_owned();
        drop(lockCurrent);
        drop(lockOwner);

        // There is no await after insertion until the independent worker is spawned.
        let recordExecution = DurableMemberExecution {
            lockProject: Arc::clone(lockProject), lockRegistry: Arc::clone(lockRegistry), recordMember,
        };
        let (recordReply, recordOutcome) = oneshot::channel();
        tokio::spawn(async move {
            let _ = recordReply.send(Self::fgenericRunDurableMember(recordExecution, genericWorker).await);
        });
        Ok(DurableMemberLaunch { sTaskId, iOwnerGeneration, recordOutcome })
    }

    async fn fgenericRunDurableMember<T, F>(recordExecution: DurableMemberExecution, genericWorker: F)
        -> Result<T, JournalOwnerError>
    where
        T: Send + 'static,
        F: FnOnce(&DurableMemberExecution) -> DurableMemberCompletion<T> + Send + 'static,
    {
        let (recordExecution, recordCompletion) = tokio::task::spawn_blocking(move || {
            let recordCompletion = match recordExecution.fgenericWithCurrentDurableMember(|_, _| Ok(())) {
                Ok(()) => genericWorker(&recordExecution),
                Err(errorAuthority) => DurableMemberCompletion::Conclusive(Err(errorAuthority)),
            };
            recordExecution.recordMember.fnRecordWorkerFinished();
            (recordExecution, recordCompletion)
        }).await.map_err(JournalOwnerError::DurableWorker)?;
        match recordCompletion {
            DurableMemberCompletion::Conclusive(resultWork) => {
                match (resultWork, recordExecution.fnRetireCompletedDurableMember().await) {
                    (Err(errorWork), Err(errorRetirement)) => Err(JournalOwnerError::DurableCompletionRefused {
                        errorWork: Box::new(errorWork), errorRetirement: Box::new(errorRetirement),
                    }),
                    (Err(errorCause), _) | (_, Err(errorCause)) => Err(errorCause),
                    (Ok(genericResult), Ok(())) => Ok(genericResult),
                }
            }
            DurableMemberCompletion::Unconfirmed(errorWork) => Err(errorWork),
        }
    }

    fn fbMayObserveIdleOrphan(
        &self, dictRegistry: &RuntimeOwnershipRegistry, recordExpected: &OwnershipSnapshot, dGraceSeconds: f64,
    ) -> Result<bool, JournalOwnerError> {
        self.fnRequireCurrentClaimOwner(dictRegistry, recordExpected)?;
        let recordActivity = dictRegistry.frecordReadBrowserActivity(recordExpected).map_err(JournalOwnerError::Registry)?;
        if recordActivity.optionalrecordOrphanedSince.is_none()
            || dictRegistry.foptionalsetBorrowLiveTerminalIds(recordExpected.fsBorrowResourceName()).is_some()
        {
            return Ok(false);
        }
        dictRegistry.fbOwnerIsReapable(recordExpected, dGraceSeconds).map_err(JournalOwnerError::Registry)
    }

    /// Observe only a vacant journal for the captured idle orphan. Before any release the caller
    /// must still recheck this version, current ownership and work under the commit guards.
    pub(crate) async fn foptionalrecordObserveIdleOrphanJournal(
        lockProject: &Arc<Mutex<Self>>, lockRegistry: &Mutex<RuntimeOwnershipRegistry>,
        recordExpected: &OwnershipSnapshot, dGraceSeconds: f64,
    ) -> Result<Option<JournalSessionVersion>, JournalOwnerError> {
        let lockOwner = Arc::clone(lockProject).try_lock_owned()
            .map_err(|_| JournalOwnerError::ProjectBusy)?;
        if !lockOwner.fbMayObserveIdleOrphan(&*lockRegistry.lock().await, recordExpected, dGraceSeconds)? {
            return Ok(None);
        }
        let (lockOwner, resultVersion) = tokio::task::spawn_blocking(move || {
            let recordSession = lockOwner.optionalrecordSession.as_ref().expect("canonical owner retains its session");
            let resultVersion = recordSession.ftReadVersionedSnapshot().map(|(recordVersion, journalCurrent)|
                journalCurrent.flistBorrowOperations().is_empty().then_some(recordVersion));
            (lockOwner, resultVersion)
        }).await.map_err(JournalOwnerError::JournalWorker)?;
        let lockCurrent = lockRegistry.lock().await;
        if !lockOwner.fbMayObserveIdleOrphan(&lockCurrent, recordExpected, dGraceSeconds)? {
            return Ok(None);
        }
        resultVersion.map_err(JournalOwnerError::Journal)
    }

    /// Keep the project gate and canonical receipt together through the disk work.
    /// A journal observation grants no transfer or terminal authority.
    pub(crate) async fn foptionalrecordReadTransferJournalBlocker(
        lockProject: &Arc<Mutex<Self>>, lockRegistry: &Mutex<RuntimeOwnershipRegistry>,
        tTarget: &(ResourceName, LeaseGeneration),
        fsetReadCurrentExecIds: impl Fn() -> BTreeSet<PythonString>,
    ) -> Result<Option<JournalRecord>, JournalOwnerError> {
        let lockOwner = Arc::clone(lockProject).try_lock_owned()
            .map_err(|_| JournalOwnerError::ProjectBusy)?;
        {
            let lockCurrent = lockRegistry.lock().await;
            lockOwner.fnRequireCurrentProjectTarget(&lockCurrent, tTarget)?;
        }
        let (lockOwner, resultJournal) = tokio::task::spawn_blocking(move || {
            let recordSession = lockOwner.optionalrecordSession.as_ref()
                .expect("owned receipt retains its canonical session");
            let resultJournal = recordSession.fjournalReadTransferSnapshot();
            (lockOwner, resultJournal)
        }).await.map_err(JournalOwnerError::JournalWorker)?;
        let lockCurrent = lockRegistry.lock().await;
        lockOwner.fnRequireCurrentProjectTarget(&lockCurrent, tTarget)?;
        let journalCurrent = resultJournal.map_err(JournalOwnerError::Journal)?;
        let setActiveExecIds = fsetReadCurrentExecIds();
        let setEmpty = BTreeSet::new();
        let setTerminalRecordIds = lockCurrent.foptionalsetBorrowLiveTerminalIds(&tTarget.0).unwrap_or(&setEmpty);
        Ok(JournalSession::foptionalrecordFindTransferJournalBlocker(
            &journalCurrent, &setActiveExecIds, setTerminalRecordIds))
    }

    /// Call under the current registry guard at the transfer commit point.
    pub(crate) fn fnRequireNoLiveTerminalForTransfer(
        &self, dictRegistry: &RuntimeOwnershipRegistry, tTarget: &(ResourceName, LeaseGeneration),
    ) -> Result<(), JournalOwnerError> {
        self.fnRequireCurrentProjectTarget(dictRegistry, tTarget)?;
        if dictRegistry.foptionalsetBorrowLiveTerminalIds(&tTarget.0).is_some() {
            return Err(JournalOwnerError::LiveTerminalRecords);
        }
        Ok(())
    }

    /// Observe one version of the current owner's journal with the caller's optional Docker client.
    /// The returned observations grant no settlement or release authority.
    pub(crate) async fn ftObserveDockerJournal(
        lockProject: &Arc<Mutex<Self>>, lockRegistry: &Mutex<RuntimeOwnershipRegistry>,
        tTarget: &(ResourceName, LeaseGeneration), optionalrecordDocker: Option<bollard::Docker>,
    ) -> Result<(
        JournalSessionVersion, Vec<(OperationIdentity, JournalOperationAssessment)>,
        DockerJournalObservedState, DockerJournalIdentityLists,
    ), JournalOwnerError> {
        let lockOwner = Arc::clone(lockProject).try_lock_owned()
            .map_err(|_| JournalOwnerError::ProjectBusy)?;
        lockOwner.fnRequireCurrentProjectTarget(&*lockRegistry.lock().await, tTarget)?;
        let (lockOwner, resultSnapshot) = tokio::task::spawn_blocking(move || {
            let recordSession = lockOwner.optionalrecordSession.as_ref()
                .expect("canonical owner retains its session");
            let resultSnapshot = recordSession.ftReadVersionedSnapshot();
            (lockOwner, resultSnapshot)
        }).await.map_err(JournalOwnerError::JournalWorker)?;
        lockOwner.fnRequireCurrentProjectTarget(&*lockRegistry.lock().await, tTarget)?;
        let (recordVersion, journalCurrent) = resultSnapshot.map_err(JournalOwnerError::Journal)?;
        // The submitted observation keeps the project occupied if its caller is cancelled.
        let (lockOwner, listAssessments, recordState, recordIdentities) = tokio::spawn(async move {
            let (listAssessments, recordState, recordIdentities) =
                ftAssessAndSummarizeJournalOperations(optionalrecordDocker, &journalCurrent).await;
            let listAssessments = listAssessments.into_iter().map(|(identityOperation, recordAssessment)|
                (identityOperation.clone(), recordAssessment)).collect::<Vec<_>>();
            (lockOwner, listAssessments, recordState, recordIdentities)
        }).await.map_err(JournalOwnerError::JournalWorker)?;
        lockOwner.fnRequireCurrentProjectTarget(&*lockRegistry.lock().await, tTarget)?;
        let (lockOwner, resultVersion) = tokio::task::spawn_blocking(move || {
            let recordSession = lockOwner.optionalrecordSession.as_ref()
                .expect("canonical owner retains its session");
            let resultVersion = recordSession.frecordReadVersion();
            (lockOwner, resultVersion)
        }).await.map_err(JournalOwnerError::JournalWorker)?;
        let lockCurrent = lockRegistry.lock().await;
        lockOwner.fnRequireCurrentProjectTarget(&lockCurrent, tTarget)?;
        if resultVersion.map_err(JournalOwnerError::Journal)? != recordVersion {
            return Err(JournalOwnerError::Journal(JournalSessionError::StaleSnapshot));
        }
        Ok((recordVersion, listAssessments, recordState, recordIdentities))
    }

    fn fnRequireCurrentProjectTarget(
        &self, dictRegistry: &RuntimeOwnershipRegistry, tTarget: &(ResourceName, LeaseGeneration),
    ) -> Result<(), JournalOwnerError> {
        let recordSession = self.optionalrecordSession.as_ref().expect("owned receipt retains its canonical session");
        let (sName, _) = recordSession.ftBorrowResourceIdentity();
        let (sTarget, iExpectedGeneration) = tTarget;
        if sName != sTarget {
            return Err(JournalOwnerError::Registry(OwnershipRegistryError::WrongResource));
        }
        let bPoisoned = dictRegistry.fbReadPoisonPresence(&self.recordOwnership).map_err(JournalOwnerError::Registry)?;
        if dictRegistry.foptionaliReadOwnerGeneration(sTarget) != Some(iExpectedGeneration) {
            return Err(JournalOwnerError::Registry(OwnershipRegistryError::StaleOwnership));
        }
        if bPoisoned {
            return Err(JournalOwnerError::Registry(OwnershipRegistryError::Poisoned));
        }
        Ok(())
    }

    pub(crate) fn fnRequireCurrentStart(
        &self, dictRegistry: &RuntimeOwnershipRegistry, recordReservation: &Arc<StartReservation>,
        identityLease: &LeaseIdentity,
    ) -> Result<(), OwnershipRegistryError> {
        if !self.optionaltStart.as_ref().is_some_and(|(recordAdopted, _)|
            Arc::ptr_eq(recordAdopted, recordReservation))
        {
            return Err(OwnershipRegistryError::StaleStartReservation);
        }
        dictRegistry.fnRequireCurrentStartReservation(&self.recordOwnership, recordReservation)?;
        let (_, sBrowser) = self.recordOwnership.ftBorrowBrowserBinding();
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession(sBrowser.into());
        if !dictRegistry.fbBrowserSessionOwnsLease(&self.recordOwnership, &identityBrowser, identityLease)? {
            return Err(OwnershipRegistryError::ForeignLease);
        }
        Ok(())
    }

    /// Check physical custody before taking the fixture admission mutex. Keep
    /// that mutex through the registry change, including the browser gate.
    pub(crate) fn fgenericWithCurrentStartAdmission<T, F>(
        &self, genericRegister: F,
    ) -> Result<T, JournalResourceError>
    where F: FnOnce() -> T,
    {
        let recordSession = self.optionalrecordSession.as_ref().expect("canonical owner retains its session");
        recordSession.fnRevalidateCurrentResource()?;
        recordSession.fgenericWithCurrentClaimAdmission(genericRegister)
    }

    fn fnRequireCurrentStartJournalWrite(
        &self, dictRegistry: &RuntimeOwnershipRegistry, recordReservation: &Arc<StartReservation>,
        identityLease: &LeaseIdentity,
    ) -> Result<(), JournalOwnerError> {
        self.fnRequireCurrentStart(dictRegistry, recordReservation, identityLease)
            .map_err(JournalOwnerError::Registry)?;
        if dictRegistry.fbReadPoisonPresence(&self.recordOwnership).map_err(JournalOwnerError::Registry)? {
            return Err(JournalOwnerError::Registry(OwnershipRegistryError::Poisoned));
        }
        if !dictRegistry.fbDurableStartIsCurrent(&self.recordOwnership, recordReservation)
            .map_err(JournalOwnerError::Registry)?
        {
            return Err(JournalOwnerError::StartNotRegistered);
        }
        Ok(())
    }

    /// Keep the authorized request together even if the caller drops its reply.
    pub(crate) fn ftaskRequestBrowserStartCancel(
        lockProject: Arc<Mutex<Self>>, lockRegistry: Arc<Mutex<RuntimeOwnershipRegistry>>,
        recordEngine: Arc<BrowserBootstrapEngine>, recordReservation: Arc<StartReservation>,
        recordControl: Arc<ReservedStartControl>, identityLease: LeaseIdentity,
        sCredential: String, optionalsReservationLabel: Option<String>,
    ) -> tokio::task::JoinHandle<Result<CanonicalStartCancellation, JournalOwnerError>> {
        tokio::spawn(async move {
            let mut lockOwner = lockProject.lock_owned().await;
            let lockCurrent = lockRegistry.lock_owned().await;
            tokio::task::spawn_blocking(move || {
                let (recordWait, resultJournal) = lockOwner.ftMarkAndJournalBrowserStartCancel(
                    &recordEngine, &lockCurrent, &recordReservation, &recordControl, &identityLease,
                    &sCredential, optionalsReservationLabel.as_deref()).map_err(JournalOwnerError::BrowserClaim)?;
                drop(lockCurrent);
                drop(lockOwner);
                let resultChildRequest = recordControl.fnRequestCancel(&recordReservation);
                Ok(CanonicalStartCancellation { recordWait, resultJournal, resultChildRequest })
            }).await.map_err(JournalOwnerError::JournalWorker)?
        })
    }

    /// A refused mark leaves the child alone. Journal errors retain the mark.
    fn ftMarkAndJournalBrowserStartCancel(
        &mut self, recordEngine: &BrowserBootstrapEngine, dictRegistry: &RuntimeOwnershipRegistry,
        recordReservation: &Arc<StartReservation>, recordControl: &ReservedStartControl,
        identityLease: &LeaseIdentity, sCredential: &str, optionalsReservationLabel: Option<&str>,
    ) -> Result<(BrowserStartCancelWait, Result<JournalStoreReceipt, JournalOwnerError>), BrowserConnectionError> {
        let recordWait = recordEngine.frecordMarkBrowserStartControlCancelRequested(
            dictRegistry, &self.recordOwnership, sCredential, recordReservation, recordControl, optionalsReservationLabel)?;
        let resultJournal = self.fnRequireCurrentStartJournalWrite(dictRegistry, recordReservation, identityLease)
            .and_then(|()| {
                let recordPromoted = self.optionalrecordPromotedStart.as_deref()
                    .ok_or(JournalOwnerError::StartNotPromoted)?;
                self.optionalrecordSession.as_mut().expect("a promoted start retains its session")
                    .frecordRequestPromotedStartCancel(recordPromoted, self.optionalsAmendedContainerId.as_deref())
                    .map_err(JournalOwnerError::Journal)
            });
        Ok((recordWait, resultJournal))
    }

    /// Blocking publication under the current registry and canonical custody.
    /// Promotion records the holder before launch without authorizing a launch.
    pub(crate) fn frecordPromoteStartJournal(
        &mut self, dictRegistry: &RuntimeOwnershipRegistry, recordReservation: &Arc<StartReservation>,
        recordTask: &ReservedStartTask, identityLease: &LeaseIdentity, sInFlightIso: PythonString,
    ) -> Result<JournalStoreReceipt, JournalOwnerError> {
        self.fnRequireCurrentStartJournalWrite(dictRegistry, recordReservation, identityLease)?;
        let sReservationLabel = recordTask.fsBorrowReservationLabel(recordReservation)
            .map_err(JournalOwnerError::StartTask)?;
        let (_, recordPrepared) = self.optionaltStart.as_ref()
            .expect("current-start validation requires retained start identity");
        let (recordPromoted, recordReceipt) = self.optionalrecordSession.as_mut()
            .expect("canonical owner retains its session").ftPromoteAdoptedStart(recordPrepared, sReservationLabel, sInFlightIso)
            .map_err(JournalOwnerError::Journal)?;
        self.optionalrecordPromotedStart = Some(Arc::new(recordPromoted));
        self.optionalsAmendedContainerId = None;
        Ok(recordReceipt)
    }

    /// Amend using the designated create child's result, retained during supervision.
    /// This record alone gives no permission to start the container.
    pub(crate) fn frecordAmendCreatedContainerId(
        &mut self, dictRegistry: &RuntimeOwnershipRegistry, recordReservation: &Arc<StartReservation>,
        recordTask: &mut ReservedStartTask, identityLease: &LeaseIdentity,
    ) -> Result<JournalStoreReceipt, JournalOwnerError> {
        self.fnRequireCurrentStartJournalWrite(dictRegistry, recordReservation, identityLease)?;
        let recordPromoted = self.optionalrecordPromotedStart.as_ref()
            .ok_or(JournalOwnerError::StartNotPromoted)?;
        recordTask.fsBorrowReservationLabel(recordReservation).map_err(JournalOwnerError::StartTask)?;
        self.optionalsAmendedContainerId = None;
        let (sContainerId, recordReceipt) = self.optionalrecordSession.as_mut()
            .expect("canonical owner retains its session")
            .ftAmendCreatedStartContainer(recordPromoted, recordReservation, recordTask)
            .map_err(|errorJournal| match errorJournal {
                JournalSessionError::StartTask(errorTask) => JournalOwnerError::StartTask(errorTask),
                errorOther => JournalOwnerError::Journal(errorOther),
            })?;
        self.optionalsAmendedContainerId = Some(Arc::new(sContainerId));
        recordReservation.fnRecordStartProgress(StartProgress::ContainerIdAmended);
        Ok(recordReceipt)
    }

    /// Read the start target on a blocking worker under the caller's retained guards.
    /// The resolved ID supplies a target only.
    pub(crate) fn fsRequireAmendedStartTarget<'a>(
        &'a self, dictRegistry: &'a RuntimeOwnershipRegistry, recordReservation: &Arc<StartReservation>,
        recordTask: &'a ReservedStartTask, identityLease: &LeaseIdentity,
    ) -> Result<&'a str, JournalOwnerError> {
        self.fnRequireCurrentStartJournalWrite(dictRegistry, recordReservation, identityLease)?;
        let recordPromoted = self.optionalrecordPromotedStart.as_ref()
            .ok_or(JournalOwnerError::StartNotPromoted)?;
        if self.optionalsAmendedContainerId.is_none() {
            return Err(JournalOwnerError::StartNotAmended);
        }
        let sTarget = recordTask.fsRequireCreatedStartTarget(recordReservation, recordPromoted)
            .map_err(JournalOwnerError::StartTask)?;
        self.fnRequireRetainedStartContainerId(sTarget)?;
        self.fnCheckAmendedStartJournal(false)?;
        Ok(sTarget)
    }

    /// The blocking worker retains project and registry custody through child adoption.
    pub(crate) fn fnLaunchAmendedStart(
        &self, dictRegistry: &RuntimeOwnershipRegistry, recordReservation: &Arc<StartReservation>,
        recordTask: &mut ReservedStartTask, identityLease: &LeaseIdentity,
        recordLimits: OwnedChildCaptureLimits, recordTiming: OwnedChildTiming,
    ) -> Result<(), JournalOwnerError> {
        self.fnLaunchAmendedStartWithProgram(dictRegistry, recordReservation, recordTask,
            identityLease, || Command::new("docker"), recordLimits, recordTiming)
    }

    fn fnLaunchAmendedStartWithProgram<F>(
        &self, dictRegistry: &RuntimeOwnershipRegistry, recordReservation: &Arc<StartReservation>,
        recordTask: &mut ReservedStartTask, identityLease: &LeaseIdentity, genericPrepare: F,
        recordLimits: OwnedChildCaptureLimits, recordTiming: OwnedChildTiming,
    ) -> Result<(), JournalOwnerError>
    where F: FnOnce() -> Command,
    {
        let sTarget = self.fsRequireAmendedStartTarget(dictRegistry, recordReservation, recordTask, identityLease)?.to_owned();
        self.fgenericWithCurrentStartAdmission(|| {
            let mut processCommand = genericPrepare();
            processCommand.args(["start", sTarget.as_str()]);
            let recordLaunch = AdmittedStartLaunch { recordReservation, processCommand };
            recordTask.fnLaunchAdmittedStart(recordLaunch, recordLimits, recordTiming)
        }).map_err(JournalOwnerError::Resource)?.map_err(JournalOwnerError::StartSpawn)
    }

    fn fnRequireRetainedStartContainerId(&self, sTarget: &str) -> Result<(), JournalOwnerError> {
        let sAmendedContainerId = self.optionalsAmendedContainerId.as_ref()
            .ok_or(JournalOwnerError::StartNotAmended)?;
        if !sAmendedContainerId.fbEqualsUnicode(sTarget) {
            return Err(JournalOwnerError::Journal(JournalSessionError::StartAmendmentChanged));
        }
        Ok(())
    }

    fn fnCheckAmendedStartJournal(&self, bAllowCancellation: bool) -> Result<(), JournalOwnerError> {
        let recordPromoted = self.optionalrecordPromotedStart.as_ref()
            .ok_or(JournalOwnerError::StartNotPromoted)?;
        let sAmendedContainerId = self.optionalsAmendedContainerId.as_ref()
            .ok_or(JournalOwnerError::StartNotAmended)?;
        self.optionalrecordSession.as_ref().expect("canonical owner retains its session")
            .fnRequireAmendedStartTarget(recordPromoted, sAmendedContainerId, bAllowCancellation)
            .map_err(JournalOwnerError::Journal)
    }

    /// Read the daemon's point-in-time answer for this attempt's exact started container.
    /// Each awaited journal read retains custody of the same canonical owner.
    pub(crate) async fn foptionalrecordObserveStartedContainer(
        recordOwner: &Arc<CanonicalJournalOwner>, lockRegistry: &Mutex<RuntimeOwnershipRegistry>,
        recordReservation: &Arc<StartReservation>, recordTask: &ReservedStartTask,
        identityLease: &LeaseIdentity, recordDocker: bollard::Docker,
    ) -> Result<Option<DockerContainerObservation>, JournalOwnerError> {
        recordOwner.fnRequireCurrentStartJournalWrite(&*lockRegistry.lock().await,
            recordReservation, identityLease)?;
        let recordPromoted = recordOwner.optionalrecordPromotedStart.as_ref()
            .ok_or(JournalOwnerError::StartNotPromoted)?;
        let (sTarget, _) = recordTask.ftRequireStartedContainer(recordReservation, recordPromoted)
            .map_err(JournalOwnerError::StartTask)?;
        recordOwner.fnRequireRetainedStartContainerId(sTarget)?;
        let (sName, _) = recordOwner.optionalrecordSession.as_ref()
            .expect("canonical owner retains its session").ftBorrowResourceIdentity();
        Self::fnCheckAmendedStartJournalOffLoop(recordOwner).await?;
        recordOwner.fnRequireCurrentStartJournalWrite(&*lockRegistry.lock().await,
            recordReservation, identityLease)?;
        let resultObservation = foptionalrecordObserveCreatedContainer(recordDocker, sName.fsBorrowName(), sTarget).await;
        Self::fnCheckAmendedStartJournalOffLoop(recordOwner).await?;
        recordOwner.fnRequireCurrentStartJournalWrite(&*lockRegistry.lock().await,
            recordReservation, identityLease)?;
        resultObservation.map_err(JournalOwnerError::DockerRead)
    }

    async fn fnCheckAmendedStartJournalOffLoop(recordOwner: &Arc<CanonicalJournalOwner>) -> Result<(), JournalOwnerError> {
        let recordOwner = Arc::clone(recordOwner);
        tokio::task::spawn_blocking(move || recordOwner.fnCheckAmendedStartJournal(true))
            .await.map_err(JournalOwnerError::JournalWorker)?
    }

    /// Display the launch hint only for a stopped inspection of this Start's amended ID.
    pub(crate) fn foptionalsDescribeStoppedStart(
        &self, errorInspection: &JournalOwnerError, optionalsTrustChoice: Option<&str>,
    ) -> Option<String> {
        let JournalOwnerError::StartInspectionRefused(DockerContainerObservation::Present(recordStopped)) =
            errorInspection else { return None; };
        let sCreatedId = recordStopped.sRequestedContainer.as_str();
        self.fnRequireRetainedStartContainerId(sCreatedId).ok()?;
        if recordStopped.optionalsContainerId.as_deref() != Some(sCreatedId) || recordStopped.optionalbRunning != Some(false)
        { return None; }
        let sName = self.recordOwnership.fsBorrowResourceName().fsBorrowName();
        let sHint = if optionalsTrustChoice == Some("restricted") {
            "It was started restricted (no root, no capabilities, and its own entrypoint replaced by an idle shell), \
             and this image may need root or its own entrypoint to run. Choose another option for this image, \
             or check that it contains a shell the unprivileged user can run."
        } else {
            "Check the image's command, then start it again."
        };
        Some(format!("Container '{sName}' was created and started, but it is not running -- \
            its entrypoint exited immediately. {sHint}"))
    }

    /// Preserve the unanswered-list fallback while requiring a running exact inspection when answered.
    pub(crate) async fn frecordObserveSuccessfulStart(
        recordOwner: &Arc<CanonicalJournalOwner>, lockRegistry: &Mutex<RuntimeOwnershipRegistry>,
        recordReservation: &Arc<StartReservation>, recordTask: &ReservedStartTask,
        identityLease: &LeaseIdentity, recordDocker: bollard::Docker,
    ) -> Result<StartedContainerEvidence, JournalOwnerError> {
        let optionalrecordObservation = Self::foptionalrecordObserveStartedContainer(
            recordOwner, lockRegistry, recordReservation, recordTask, identityLease, recordDocker).await?;
        let optionalrecordRunning = match optionalrecordObservation {
            None => None,
            Some(DockerContainerObservation::Present(recordRunning))
                if recordRunning.optionalbRunning == Some(true) => Some(recordRunning),
            Some(recordObservation) => return Err(JournalOwnerError::StartInspectionRefused(recordObservation)),
        };
        let sAmendedContainerId = recordOwner.optionalsAmendedContainerId.as_ref()
            .ok_or(JournalOwnerError::StartNotAmended)?;
        let recordPromoted = recordOwner.optionalrecordPromotedStart.as_ref()
            .ok_or(JournalOwnerError::StartNotPromoted)?;
        Ok(StartedContainerEvidence {
            recordReservation: Arc::clone(recordReservation), identityLease: identityLease.clone(),
            recordPromoted: Arc::clone(recordPromoted),
            sAmendedContainerId: Arc::clone(sAmendedContainerId), optionalrecordRunning,
        })
    }

    /// Run on a blocking worker, retaining the project and registry guards through both commits.
    /// Return the write receipt and whether a cancellation request lost the race.
    pub(crate) fn ftCommitSuccessfulStart(
        &mut self, dictRegistry: &mut RuntimeOwnershipRegistry, recordReservation: &Arc<StartReservation>,
        recordTask: &ReservedStartTask, identityLease: &LeaseIdentity, recordEvidence: StartedContainerEvidence,
    ) -> Result<(JournalStoreReceipt, bool), JournalOwnerError> {
        self.fnRequireCurrentStartJournalWrite(dictRegistry, recordReservation, identityLease)?;
        let recordPromoted = self.optionalrecordPromotedStart.as_ref()
            .ok_or(JournalOwnerError::StartNotPromoted)?;
        let sAmendedContainerId = self.optionalsAmendedContainerId.as_ref()
            .ok_or(JournalOwnerError::StartNotAmended)?;
        if !Arc::ptr_eq(&recordEvidence.recordReservation, recordReservation)
            || &recordEvidence.identityLease != identityLease
            || !Arc::ptr_eq(&recordEvidence.recordPromoted, recordPromoted)
            || !Arc::ptr_eq(&recordEvidence.sAmendedContainerId, sAmendedContainerId)
        {
            return Err(JournalOwnerError::StaleStartObservation);
        }
        let (sTarget, bTaskCancellationRequested) = recordTask.ftRequireStartedContainer(recordReservation, recordPromoted)
            .map_err(JournalOwnerError::StartTask)?;
        self.fnRequireRetainedStartContainerId(sTarget)?;
        recordTask.fnRecordPriorExit();
        let recordCommit = StartedContainerCommit {
            recordSession: self.optionalrecordSession.as_mut().expect("canonical owner retains its session"),
            recordPromoted, sAmendedContainerId,
        };
        let (recordReceipt, bJournalCancellationRequested) = JournalSession::ftSettleAmendedStart(recordCommit)
            .map_err(JournalOwnerError::Journal)?;
        if !dictRegistry.fbSettleSuccessfulStart(&self.recordOwnership, recordReservation, sTarget)
            .map_err(JournalOwnerError::Registry)?
        {
            return Err(JournalOwnerError::Registry(OwnershipRegistryError::StaleStartReservation));
        }
        self.optionalsAmendedContainerId = None;
        Ok((recordReceipt, bTaskCancellationRequested || bJournalCancellationRequested))
    }

    /// Blocking journal IO under retained canonical and registry authority.
    pub(crate) fn frecordSettleStartJournal(
        &mut self, dictRegistry: &RuntimeOwnershipRegistry, identityLease: &LeaseIdentity,
        recordPhysical: &FailedStartPhysicalSettlement<'_>,
    ) -> Result<Result<JournalStoreReceipt, JournalSessionError>, OwnershipRegistryError> {
        self.fnRequireCurrentStart(dictRegistry, recordPhysical.frecordBorrowReservation(), identityLease)?;
        let (_, recordPrepared) = self.optionaltStart.as_ref()
            .expect("current-start validation requires retained start identity");
        Ok(self.optionalrecordSession.as_mut().expect("canonical owner retains its session")
            .frecordSettleAdoptedStart(recordPrepared.fidentityBorrowOperation(),
                recordPrepared.fsBorrowPreparedIso(), recordPhysical))
    }

    /// Only after the caller has drained work and closed all channels on an admitted fixture.
    /// Refusal returns the intact owner. Once committed only the checked close result remains.
    pub(crate) fn fnReleaseDrainedFixture(
        mut self, dictRegistry: &mut RuntimeOwnershipRegistry,
        identityBrowser: &BrowserSessionIdentity, identityLease: &LeaseIdentity,
    ) -> Result<Result<(), JournalResourceError>, (Self, JournalOwnerError)> {
        let recordSession = self.optionalrecordSession.as_mut().expect("current owner retains its session");
        match recordSession.fnReleaseDrainedOwner(dictRegistry, &self.recordOwnership, identityBrowser, identityLease) {
            Ok(resultClose) => {
                drop(self.optionalrecordSession.take());
                Ok(resultClose)
            }
            Err(errorRelease) => Err((self, errorRelease)),
        }
    }

    /// Currency is separate from mutation admission, poison policy and release.
    pub(crate) fn frecordTakeCurrentSession(
        mut self, dictRegistry: &RuntimeOwnershipRegistry,
    ) -> Result<JournalSession, JournalOwnerFailure> {
        let recordSession = self.optionalrecordSession.take()
            .expect("owned receipt retains its session until this consuming transfer");
        if let Err(errorResource) = recordSession.fnRevalidateCurrentResource() {
            return Err(JournalOwnerFailure::ferrorRetain(recordSession,
                JournalOwnerError::Resource(errorResource), true));
        }
        if let Err(errorRegistry) = dictRegistry.fbReadPoisonPresence(&self.recordOwnership) {
            return Err(JournalOwnerFailure::ferrorRetain(recordSession,
                JournalOwnerError::Registry(errorRegistry), true));
        }
        Ok(recordSession)
    }
}

impl Drop for CanonicalJournalOwner {
    fn drop(&mut self) {
        // The app must explicitly recover/transfer custody, never infer release from Drop.
        if let Some(recordSession) = self.optionalrecordSession.take() {
            std::mem::forget(recordSession);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::dockerContainerRead::tests::{
        flistFinishContainerProtocolFixture, fnRequireReadOnlyContainerListRequests,
        fnRequireRunningClaimRequests, ftBindContainerProtocolFixture, ftPrepareRunningClaimFixture,
        ftStartContainerProtocolFixture, ftStartGatedContainerProtocolFixture, S_CLAIM_FIRST_ID, S_CLAIM_SECOND_ID,
    };
    use crate::dockerExecRead::DockerTerminalAssessment;
    use crate::ownedChild::journalProcess::{HostProcessDetail, HostProcessVerdict};
    use std::cell::{Cell, RefCell};
    use std::{fs, path::Path};
    use std::time::Duration;
    use tokio::sync::oneshot;
    use tokio::task::JoinHandle;
    use vaibify_domain::operationJournal::{
        JournalDecisionRefusal, JournalInteger, RecordState,
    };
    use vaibify_domain::ownershipIdentity::S_NO_PRIOR_OWNER;
    use vaibify_domain::resourceIdentity::{
        BrowserSessionIdentity, LeaseIdentity, ResourceId,
    };
    use vaibify_runtime::ownershipRegistry::{BrowserLane, StartCancelOutcome, StartPollObservation, StartResultState};
    use crate::browserBootstrap::{BootstrapIssuedSession, ReservationDaemonObservation};
    use crate::containerFailure::{DockerRuntime, StartFailure};
    use crate::dockerContainerRead::{ClaimContainerResolution, ClaimProjectMode};
    use crate::journalDiskStore::{JournalStoreError, JournalStoreStage};
    use crate::journalJsonNumber::JournalIntegerDigitPolicy;
    use crate::journalResourceLease::{
        fixtures::JournalMutationFixture, JournalResourceRefusal, JournalResourceStage,
    };
    use crate::journalSnapshotClassification::JournalJsonDiagnosticProfile;

    fn fidentityCreateOwner() -> OwnershipIdentity {
        OwnershipIdentity::fidentityRecordOwnership(
            LeaseIdentity::fidentityCreateLease(S_NO_PRIOR_OWNER.into()),
            LeaseIdentity::fidentityCreateLease("literal-lease-distinct".into()),
            LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal("7").unwrap()),
            BrowserSessionIdentity::fidentityCreateSession("literal-browser-distinct".into()),
        )
    }

    fn frecordCreateSession(recordFixture: &JournalMutationFixture) -> JournalSession {
        JournalSession::frecordCreate(recordFixture.frecordAcquire().unwrap(),
            JournalIntegerDigitPolicy::frecordCreate(4300).unwrap(),
            JournalJsonDiagnosticProfile::Cpython313Plus)
    }

    fn ftCreateAutomaticReadFixture(
        recordFixture: &JournalMutationFixture,
    ) -> (Arc<Mutex<CanonicalJournalOwner>>, Arc<Mutex<RuntimeOwnershipRegistry>>, OwnershipSnapshot) {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = CanonicalJournalOwner::frecordAdoptCurrentSession(
            frecordCreateSession(recordFixture), &mut dictRegistry, fidentityCreateOwner(), None).unwrap();
        let recordExpected = recordOwner.frecordBorrowOwnership().clone();
        (Arc::new(Mutex::new(recordOwner)), Arc::new(Mutex::new(dictRegistry)), recordExpected)
    }

    fn fnRejectUnexpectedAutomaticRead(
        _: &mut CanonicalJournalOwner, _: &Mutex<RuntimeOwnershipRegistry>, _: &OwnershipSnapshot,
    ) -> Result<(), JournalOwnerError> {
        panic!("a paused or refused read entered its worker")
    }

    fn frecordRejectUnexpectedDurableWorker(_: &DurableMemberExecution) -> DurableMemberCompletion<()> {
        panic!("a refused durable member entered its worker")
    }

    fn frecordRunDurableFixture(
        recordExecution: &DurableMemberExecution, sMember: &str, pathEffect: std::path::PathBuf,
        recordEntered: oneshot::Sender<LeaseGeneration>, recordWaitEffect: oneshot::Receiver<()>,
        recordSettled: oneshot::Sender<LeaseGeneration>, recordWaitReturn: oneshot::Receiver<()>,
    ) -> DurableMemberCompletion<String> {
        let sOperation = PythonString::fsCreateFromUnicode(sMember);
        let iGeneration = recordExecution.fgenericWithCurrentDurableMember(|recordSession, iGeneration| {
            recordSession.ftPrepareOperation(sOperation.clone(), KnownOperationKind::Helper,
                PythonString::fsCreateFromUnicode(sMember),
                PythonString::fsCreateFromUnicode("2001-02-03T04:05:06+00:00"),
            ).map_err(JournalOwnerError::Journal)?;
            let mut recordHolder = HolderUpdate::frecordCreateEmpty();
            let iPid = JournalInteger::fiCreateFromDecimal(&std::process::id().to_string()).unwrap();
            recordHolder.fnInsert(HolderField::HolderPid(iPid)).unwrap();
            recordSession.frecordPromoteOperation(&sOperation, &recordHolder,
                PythonString::fsCreateFromUnicode("2001-02-03T04:05:07+00:00"),
            ).map_err(JournalOwnerError::Journal)?;
            Ok(iGeneration.clone())
        }).expect("fixture prepares the exact member's journal");
        recordEntered.send(iGeneration).unwrap();
        recordWaitEffect.blocking_recv().unwrap();
        let resultEffect = recordExecution.fgenericWithCurrentDurableMember(|recordSession, iGeneration| {
            fs::write(pathEffect, sMember).expect("fixture physically writes distinct output");
            recordSession.frecordSettleOperation(&sOperation).map_err(JournalOwnerError::Journal)?;
            Ok(iGeneration.clone())
        });
        let iGeneration = match resultEffect {
            Ok(iGeneration) => iGeneration,
            Err(errorEffect) => return DurableMemberCompletion::Unconfirmed(errorEffect),
        };
        recordSettled.send(iGeneration).unwrap();
        recordWaitReturn.blocking_recv().unwrap();
        DurableMemberCompletion::Conclusive(Ok(sMember.to_owned()))
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnKeepTheExactPipelineVisibleUntilItsWorkerHasReturned() {
        use vaibify_runtime::ownershipRegistry::PipelineRun;
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let recordFixture = JournalMutationFixture::frecordCreate();
        let (lockProject, lockRegistry, recordExpected) = ftCreateAutomaticReadFixture(&recordFixture);
        let recordRun = PipelineRun {
            sProjectRepoPath: "/work/one".into(), sWorkflowName: "First".into(),
            sWorkflowPath: "/work/one/.vaibify/projects/run.json".into(), sRunId: "marker".into(),
        };
        let (recordEntered, recordWaitEntered) = oneshot::channel();
        let (recordResume, recordWaitResume) = oneshot::channel();
        let recordLaunch = CanonicalJournalOwner::frecordLaunchAdmittedDurableMember(
            &recordEngine, &lockProject, &lockRegistry, &recordExpected, DurableWork::Pipeline(&recordRun),
            move |_| {
                recordEntered.send(()).unwrap();
                recordWaitResume.blocking_recv().unwrap();
                DurableMemberCompletion::Conclusive(Ok(()))
            },
        ).await.unwrap();
        tokio::time::timeout(Duration::from_secs(5), recordWaitEntered).await.unwrap().unwrap();
        drop(recordLaunch.recordOutcome);
        assert_eq!(lockRegistry.lock().await.flistBorrowPipelineRuns(&recordExpected).unwrap(), [&recordRun]);
        let recordRetry = PipelineRun { sRunId: "retry".into(), ..recordRun.clone() };
        assert!(matches!(CanonicalJournalOwner::frecordLaunchAdmittedDurableMember(
            &recordEngine, &lockProject, &lockRegistry, &recordExpected, DurableWork::Pipeline(&recordRetry),
            frecordRejectUnexpectedDurableWorker).await,
            Err(JournalOwnerError::Registry(OwnershipRegistryError::DurableTaskBusy { sTaskId, .. }))
                if sTaskId == recordLaunch.sTaskId));
        recordResume.send(()).unwrap();
        tokio::time::timeout(Duration::from_secs(5), async {
            while lockRegistry.lock().await.fbHasLiveDurableTask(&recordExpected).unwrap() {
                tokio::task::yield_now().await;
            }
        }).await.unwrap();
        assert!(lockRegistry.lock().await.flistBorrowPipelineRuns(&recordExpected).unwrap().is_empty());
        let recordRetryLaunch = CanonicalJournalOwner::frecordLaunchAdmittedDurableMember(
            &recordEngine, &lockProject, &lockRegistry, &recordExpected, DurableWork::Pipeline(&recordRetry),
            |_| DurableMemberCompletion::Conclusive(Ok(())),
        ).await.unwrap();
        tokio::time::timeout(Duration::from_secs(5), recordRetryLaunch.recordOutcome).await.unwrap().unwrap().unwrap();
        assert!(lockRegistry.lock().await.flistBorrowPipelineRuns(&recordExpected).unwrap().is_empty());
        fnDisposeCanonicalStartFixture(recordFixture, Arc::try_unwrap(lockProject).unwrap().into_inner());
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnRetainDistinctDurableMembersThroughTransferAndRequesterLoss() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let recordFixture = JournalMutationFixture::frecordCreate();
        let (lockProject, lockRegistry, recordExpected) = ftCreateAutomaticReadFixture(&recordFixture);
        let pathFirst = recordFixture.pathControl.join("project/first-durable-output");
        let pathSecond = recordFixture.pathControl.join("project/second-durable-output");
        let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
        let setLive = BTreeSet::from([recordExpected.fsBorrowResourceName().clone()]);
        {
            let lockOwner = lockProject.try_lock().unwrap();
            let (sName, identityResource) = lockOwner.optionalrecordSession.as_ref().unwrap().ftBorrowResourceIdentity();
            assert_eq!(sName.fsBorrowName(), "fixture-owner");
            assert_ne!(identityResource, &ResourceId::fidentityCreateId("fixture-owner".into()));
        }
        let (recordEnteredFirst, recordWaitEnteredFirst) = oneshot::channel();
        let (recordSendFirst, recordWaitFirst) = oneshot::channel();
        let (recordSettledFirst, recordWaitSettledFirst) = oneshot::channel();
        let (recordReturnFirst, recordWaitReturnFirst) = oneshot::channel();
        let pathEffect = pathFirst.clone();
        let recordFirst = CanonicalJournalOwner::frecordLaunchAdmittedDurableMember(
            &recordEngine, &lockProject, &lockRegistry, &recordExpected, DurableWork::Other("a pipeline run".into(), "pipeline", "first"),
            move |recordExecution| frecordRunDurableFixture(recordExecution, "first", pathEffect,
                recordEnteredFirst, recordWaitFirst, recordSettledFirst, recordWaitReturnFirst),
        ).await.unwrap();
        let iFirst = tokio::time::timeout(Duration::from_secs(5), recordWaitEnteredFirst).await.unwrap().unwrap();
        assert_eq!(iFirst, recordFirst.iOwnerGeneration);
        drop(recordFirst.recordOutcome);

        let (recordEnteredSecond, recordWaitEnteredSecond) = oneshot::channel();
        let (recordSendSecond, recordWaitSecond) = oneshot::channel();
        let (recordSettledSecond, recordWaitSettledSecond) = oneshot::channel();
        let (recordReturnSecond, recordWaitReturnSecond) = oneshot::channel();
        let pathEffect = pathSecond.clone();
        let mut recordSecond = CanonicalJournalOwner::frecordLaunchAdmittedDurableMember(
            &recordEngine, &lockProject, &lockRegistry, &recordExpected, DurableWork::Other("a later operation".into(), "pipeline", "second"),
            move |recordExecution| frecordRunDurableFixture(recordExecution, "second", pathEffect,
                recordEnteredSecond, recordWaitSecond, recordSettledSecond, recordWaitReturnSecond),
        ).await.unwrap();
        let iSecond = tokio::time::timeout(Duration::from_secs(5), recordWaitEnteredSecond).await.unwrap().unwrap();
        assert_eq!(iSecond.fiBorrowGeneration().fsBorrowCanonicalDecimal(), "7");
        assert_eq!(recordSecond.sTaskId, recordFirst.sTaskId);
        let jsonJournal: serde_json::Value = serde_json::from_slice(&fs::read(&pathJournal).unwrap()).unwrap();
        assert_eq!(jsonJournal["dictOperations"]["first"]["sState"], "IN_FLIGHT");
        assert_eq!(jsonJournal["dictOperations"]["second"]["sState"], "IN_FLIGHT");
        assert!(!pathFirst.exists() && !pathSecond.exists());
        assert!(matches!(CanonicalJournalOwner::frecordLaunchAdmittedDurableMember(
            &recordEngine, &lockProject, &lockRegistry, &recordExpected, DurableWork::Other("ignored duplicate".into(), "pipeline", "second"),
            frecordRejectUnexpectedDurableWorker).await,
            Err(JournalOwnerError::Registry(OwnershipRegistryError::DurableTaskBusy { sTaskId, sOperation }))
                if sTaskId == recordFirst.sTaskId && sOperation == "a pipeline run"));

        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession("successor-browser".into());
        let identityLease = LeaseIdentity::fidentityCreateLease("successor-lease".into());
        let iSuccessor = LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal("11").unwrap());
        let identitySuccessor = OwnershipIdentity::fidentityRecordOwnership(
            LeaseIdentity::fidentityCreateLease("literal-lease-distinct".into()), identityLease.clone(),
            iSuccessor.clone(), identityBrowser.clone(),
        );
        let recordSuccessor = {
            let lockHeld = lockProject.lock().await;
            let recordSuccessor = lockRegistry.lock().await.frecordReplaceAdoptedOwnership(&recordExpected, identitySuccessor).unwrap();
            drop(lockHeld);
            recordSuccessor
        };
        assert_eq!(recordEngine.fsetDrainMutationSupervisors(&lockRegistry, Duration::ZERO).await.unwrap(), setLive);
        assert_eq!(lockRegistry.lock().await.fnCommitDrainedRelease(&recordSuccessor, &identityBrowser, &identityLease,
            || Ok::<_, ()>(())), Err(OwnershipRegistryError::ReleaseLiveDurableTask));
        fnRequirePhysicalClaimLockHeld(&recordFixture);

        recordSendSecond.send(()).unwrap();
        let iObserved = tokio::time::timeout(Duration::from_secs(5), recordWaitSettledSecond).await.unwrap().unwrap();
        assert_eq!(iObserved, iSuccessor);
        let lockHeld = lockProject.lock().await;
        recordReturnSecond.send(()).unwrap();
        assert!(tokio::time::timeout(Duration::from_millis(40), &mut recordSecond.recordOutcome).await.is_err());
        drop(lockHeld);
        let sReply = tokio::time::timeout(Duration::from_secs(5), recordSecond.recordOutcome).await.unwrap().unwrap().unwrap();
        assert_eq!(sReply, "second");
        assert_eq!(fs::read(&pathSecond).unwrap(), b"second");
        assert!(!pathFirst.exists());
        assert_eq!(recordEngine.fsetDrainMutationSupervisors(&lockRegistry, Duration::ZERO).await.unwrap(), setLive);
        assert_eq!(lockRegistry.lock().await.fnCommitDrainedRelease(&recordSuccessor, &identityBrowser, &identityLease,
            || Ok::<_, ()>(())), Err(OwnershipRegistryError::ReleaseLiveDurableTask));

        recordSendFirst.send(()).unwrap();
        let iObserved = tokio::time::timeout(Duration::from_secs(5), recordWaitSettledFirst).await.unwrap().unwrap();
        assert_eq!(iObserved, iSuccessor);
        recordReturnFirst.send(()).unwrap();
        tokio::time::timeout(Duration::from_secs(5), async {
            while lockRegistry.lock().await.fbHasLiveDurableTask(&recordSuccessor).unwrap() {
                tokio::task::yield_now().await;
            }
        }).await.unwrap();
        assert_eq!(fs::read(&pathFirst).unwrap(), b"first");
        assert!(!pathJournal.exists());
        fnRequirePhysicalClaimLockHeld(&recordFixture);
        let mut recordOwner = Arc::try_unwrap(lockProject).unwrap().into_inner();
        recordOwner.recordOwnership = recordSuccessor;
        recordOwner.fnReleaseDrainedFixture(&mut *lockRegistry.lock().await, &identityBrowser, &identityLease).unwrap().unwrap();
        let fileContender = fs::File::open(recordFixture.pathControl.join("locks/fixture-owner.lock")).unwrap();
        crate::journalResourceLease::operatingSystem::fnAcquireCanonicalLock(&fileContender).unwrap();
        drop(fileContender);
        recordFixture.fnRemove();
    }

    #[test]
    fn fnRefuseDurableRegistrationWhenTheHolderChangesDuringTheRegistryWait() {
        frecordCreateSingleWorkerRuntime().block_on(async {
            let recordEngine = BrowserBootstrapEngine::frecordCreate();
            let recordFixture = JournalMutationFixture::frecordCreate();
            let (lockProject, lockRegistry, recordExpected) = ftCreateAutomaticReadFixture(&recordFixture);
            let pathLock = recordFixture.pathControl.join("locks/fixture-owner.lock");
            let lockHeld = lockRegistry.lock().await;
            let futureLaunch = CanonicalJournalOwner::frecordLaunchAdmittedDurableMember(
                &recordEngine, &lockProject, &lockRegistry, &recordExpected, DurableWork::Other("a pipeline run".into(), "pipeline", "first"),
                frecordRejectUnexpectedDurableWorker);
            tokio::pin!(futureLaunch);
            assert!(tokio::time::timeout(Duration::ZERO, &mut futureLaunch).await.is_err());
            assert!(lockProject.try_lock().is_err());
            // The sole blocking thread must finish any preflight already submitted.
            tokio::time::timeout(Duration::from_secs(5), tokio::task::spawn_blocking(|| ())).await.unwrap().unwrap();
            fs::write(&pathLock, b"holder changed while the registry gate was occupied").unwrap();
            drop(lockHeld);
            assert!(matches!(tokio::time::timeout(Duration::from_secs(5), futureLaunch).await.unwrap(),
                Err(JournalOwnerError::Resource(errorResource))
                    if errorResource.optionalerrorRefusal == Some(JournalResourceRefusal::HolderChanged)));
            assert_eq!(lockRegistry.lock().await.fbHasLiveDurableTask(&recordExpected), Ok(false));
            assert!(!recordFixture.pathControl.join("journal/fixture-owner.operationJournal").exists());
            fnRequirePhysicalClaimLockHeld(&recordFixture);
            let mut lockOwner = lockProject.lock().await;
            let recordSession = lockOwner.optionalrecordSession.take().unwrap();
            recordFixture.fnDisposeUncertainLease(recordSession.frecordIntoLease());
            recordFixture.fnRemove();
        });
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnRefuseDurableEntryAndEffectsAfterRevocationDuringRegistryWait() {
        for bWorkerEntered in [false, true] {
            let recordEngine = BrowserBootstrapEngine::frecordCreate();
            let recordFixture = JournalMutationFixture::frecordCreate();
            let (lockProject, lockRegistry, recordExpected) = ftCreateAutomaticReadFixture(&recordFixture);
            let pathEffect = recordFixture.pathControl.join("project/forbidden-after-revocation");
            let pathWrite = pathEffect.clone();
            let (recordEntered, mut recordWaitEntered) = oneshot::channel();
            let (recordResume, recordWaitResume) = oneshot::channel();
            let recordLaunch = CanonicalJournalOwner::frecordLaunchAdmittedDurableMember(
                &recordEngine, &lockProject, &lockRegistry, &recordExpected, DurableWork::Other("a pipeline run".into(), "pipeline", "first"),
                move |recordExecution| {
                    assert!(bWorkerEntered, "revocation must prevent worker entry");
                    recordEntered.send(()).unwrap();
                    recordWaitResume.blocking_recv().unwrap();
                    DurableMemberCompletion::Conclusive(recordExecution.fgenericWithCurrentDurableMember(|_, _| {
                        fs::write(pathWrite, b"revoked durable worker reached a physical effect").unwrap();
                        Ok(())
                    }))
                },
            ).await.unwrap();
            if bWorkerEntered {
                tokio::time::timeout(Duration::from_secs(5), &mut recordWaitEntered).await.unwrap().unwrap();
            }
            let lockHeld = lockRegistry.try_lock().unwrap();
            recordResume.send(()).unwrap();
            tokio::time::timeout(Duration::from_secs(5), async {
                while lockProject.try_lock().is_ok() {
                    tokio::task::yield_now().await;
                }
            }).await.unwrap();
            recordFixture.fnRevoke();
            drop(lockHeld);

            let resultWork = tokio::time::timeout(Duration::from_secs(5), recordLaunch.recordOutcome).await.unwrap().unwrap();
            assert!(matches!(resultWork, Err(JournalOwnerError::Resource(errorResource))
                if errorResource.optionalerrorRefusal == Some(JournalResourceRefusal::StaleAdmission)));
            assert!(!pathEffect.exists());
            assert!(!recordFixture.pathControl.join("journal/fixture-owner.operationJournal").exists());
            assert_eq!(lockRegistry.lock().await.fbHasLiveDurableTask(&recordExpected), Ok(false));
            fnRequirePhysicalClaimLockHeld(&recordFixture);
            fnDisposeCanonicalStartFixture(recordFixture, Arc::try_unwrap(lockProject).unwrap().into_inner());
        }
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnRefuseDurableLaunchWithKnownUncertainLeaseWrites() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let recordFixture = JournalMutationFixture::frecordCreate();
        let (lockProject, lockRegistry, recordExpected) = ftCreateAutomaticReadFixture(&recordFixture);
        let mut lockOwner = lockProject.lock().await;
        let mut recordLease = lockOwner.optionalrecordSession.take().unwrap().frecordIntoLease();
        recordLease.fnMarkWriteUncertain();
        lockOwner.optionalrecordSession = Some(JournalSession::frecordCreate(recordLease,
            JournalIntegerDigitPolicy::frecordCreate(4300).unwrap(), JournalJsonDiagnosticProfile::Cpython313Plus));
        drop(lockOwner);
        assert!(matches!(CanonicalJournalOwner::frecordLaunchAdmittedDurableMember(
            &recordEngine, &lockProject, &lockRegistry, &recordExpected, DurableWork::Other("a pipeline run".into(), "pipeline", "first"),
            frecordRejectUnexpectedDurableWorker).await, Err(JournalOwnerError::Resource(errorResource))
                if errorResource.optionalerrorRefusal == Some(JournalResourceRefusal::WriteUncertain)));
        assert_eq!(lockRegistry.lock().await.fbHasLiveDurableTask(&recordExpected), Ok(false));
        assert!(!recordFixture.pathControl.join("journal/fixture-owner.operationJournal").exists());
        fnRequirePhysicalClaimLockHeld(&recordFixture);
        fnDisposeCanonicalStartFixture(recordFixture, Arc::try_unwrap(lockProject).unwrap().into_inner());
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnRefusePoisonedDurableEffectsAndRetireOnlyKnownCompletion() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let recordFixture = JournalMutationFixture::frecordCreate();
        let (lockProject, lockRegistry, recordExpected) = ftCreateAutomaticReadFixture(&recordFixture);
        let pathEffect = recordFixture.pathControl.join("project/forbidden-after-poison");
        let pathWrite = pathEffect.clone();
        let (recordEntered, recordWaitEntered) = oneshot::channel();
        let (recordResume, recordWaitResume) = oneshot::channel();
        let recordLaunch = CanonicalJournalOwner::frecordLaunchAdmittedDurableMember(
            &recordEngine, &lockProject, &lockRegistry, &recordExpected, DurableWork::Other("a pipeline run".into(), "pipeline", "first"),
            move |recordExecution| {
                recordEntered.send(()).unwrap();
                recordWaitResume.blocking_recv().unwrap();
                DurableMemberCompletion::Conclusive(recordExecution.fgenericWithCurrentDurableMember(|_, _| {
                    fs::write(pathWrite, b"the poisoned member must never reach this write").unwrap();
                    Ok(())
                }))
            },
        ).await.unwrap();
        tokio::time::timeout(Duration::from_secs(5), recordWaitEntered).await.unwrap().unwrap();
        let lockHeld = lockProject.lock().await;
        lockRegistry.lock().await.fnRecordPoison(&recordExpected, PythonString::fsCreateFromUnicode("held")).unwrap();
        drop(lockHeld);
        recordResume.send(()).unwrap();
        let resultReply = tokio::time::timeout(Duration::from_secs(5), recordLaunch.recordOutcome).await.unwrap().unwrap();
        assert!(matches!(resultReply, Err(JournalOwnerError::Registry(OwnershipRegistryError::Poisoned))));
        assert!(!pathEffect.exists());
        assert_eq!(lockRegistry.lock().await.fbHasLiveDurableTask(&recordExpected), Ok(false));
        assert_eq!(lockRegistry.lock().await.fbReadPoisonPresence(&recordExpected), Ok(true));
        fnRequirePhysicalClaimLockHeld(&recordFixture);
        fnDisposeCanonicalStartFixture(recordFixture, Arc::try_unwrap(lockProject).unwrap().into_inner());
    }

    fn ftCreatePipelineFixture(
        recordFixture: &JournalMutationFixture,
    ) -> (Arc<Mutex<CanonicalJournalOwner>>, Arc<Mutex<RuntimeOwnershipRegistry>>, OwnershipSnapshot, String) {
        let sId = "ad".repeat(32);
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = CanonicalJournalOwner::frecordAdoptCurrentSessionWithContainerId(
            frecordCreateSession(recordFixture), &mut dictRegistry, fidentityCreateOwner(), None, Some(sId.clone())).unwrap();
        let recordExpected = recordOwner.frecordBorrowOwnership().clone();
        (Arc::new(Mutex::new(recordOwner)), Arc::new(Mutex::new(dictRegistry)), recordExpected, sId)
    }

    #[test]
    fn fnStopCountingTheWorkerBeforeRetirementAcquiresTheProject() {
        use vaibify_runtime::ownershipRegistry::PipelineRun;
        frecordCreateSingleWorkerRuntime().block_on(async {
            let recordEngine = BrowserBootstrapEngine::frecordCreate();
            let recordFixture = JournalMutationFixture::frecordCreate();
            let (lockProject, lockRegistry, recordExpected, sId) = ftCreatePipelineFixture(&recordFixture);
            let recordRun = PipelineRun {
                sProjectRepoPath: "/first".into(), sWorkflowName: "First".into(),
                sWorkflowPath: "/first/project.json".into(), sRunId: "first-run".into(),
            };
            let (recordEntered, recordWaitEntered) = oneshot::channel();
            let (recordResume, recordWaitResume) = oneshot::channel();
            let recordLaunch = CanonicalJournalOwner::frecordLaunchAdmittedDurableMember(
                &recordEngine, &lockProject, &lockRegistry, &recordExpected, DurableWork::Pipeline(&recordRun),
                move |_| {
                    recordEntered.send(()).unwrap();
                    recordWaitResume.blocking_recv().unwrap();
                    DurableMemberCompletion::Conclusive(Ok(()))
                },
            ).await.unwrap();
            tokio::time::timeout(Duration::from_secs(5), recordWaitEntered).await.unwrap().unwrap();
            let lockHeld = lockProject.lock().await;
            assert_eq!(lockRegistry.lock().await.flistCaptureContainerProjects(&recordExpected, &sId).unwrap(),
                [("First".into(), "/first".into())]);
            recordResume.send(()).unwrap();
            // The sentinel can run only after the pipeline leaves the single blocking worker.
            tokio::time::timeout(Duration::from_secs(5), tokio::task::spawn_blocking(|| ())).await.unwrap().unwrap();
            {
                let lockCurrent = lockRegistry.lock().await;
                assert!(lockCurrent.flistCaptureContainerProjects(&recordExpected, &sId).unwrap().is_empty());
                assert_eq!(lockCurrent.fbHasLiveDurableTask(&recordExpected), Ok(true));
            }
            drop(lockHeld);
            tokio::time::timeout(Duration::from_secs(5), recordLaunch.recordOutcome).await.unwrap().unwrap().unwrap();
            assert_eq!(lockRegistry.lock().await.fbHasLiveDurableTask(&recordExpected), Ok(false));
            fnDisposeCanonicalStartFixture(recordFixture, Arc::try_unwrap(lockProject).unwrap().into_inner());
        });
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnKeepCustodyWithoutReportingReturnedPipelineWorkersAsRunning() {
        use vaibify_runtime::ownershipRegistry::PipelineRun;
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let recordFixture = JournalMutationFixture::frecordCreate();
        let (lockProject, lockRegistry, recordExpected, sId) = ftCreatePipelineFixture(&recordFixture);
        for bPanic in [false, true] {
            let sProject = if bPanic { "/panic" } else { "/uncertain" };
            let recordRun = PipelineRun {
                sProjectRepoPath: sProject.into(), sWorkflowName: "example".into(),
                sWorkflowPath: format!("{sProject}/project.json"), sRunId: format!("marker-{bPanic}"),
            };
            let recordLaunch = CanonicalJournalOwner::frecordLaunchAdmittedDurableMember(
                &recordEngine, &lockProject, &lockRegistry, &recordExpected, DurableWork::Pipeline(&recordRun),
                move |_| {
                    if bPanic { panic!("pipeline worker failed"); }
                    DurableMemberCompletion::<()>::Unconfirmed(JournalOwnerError::Journal(JournalSessionError::StaleSnapshot))
                },
            ).await.unwrap();
            let resultOutcome = tokio::time::timeout(Duration::from_secs(5), recordLaunch.recordOutcome).await.unwrap().unwrap();
            if bPanic {
                assert!(matches!(resultOutcome, Err(JournalOwnerError::DurableWorker(errorWorker)) if errorWorker.is_panic()));
            } else {
                assert!(matches!(resultOutcome, Err(JournalOwnerError::Journal(JournalSessionError::StaleSnapshot))));
            }
            let mut lockCurrent = lockRegistry.lock().await;
            assert_eq!(lockCurrent.fbHasLiveDurableTask(&recordExpected), Ok(true));
            assert!(matches!(lockCurrent.frecordBeginPipelineRun(&recordExpected, "retry".into(), &recordRun),
                Err(OwnershipRegistryError::DurableTaskBusy { .. })));
            assert_eq!(lockCurrent.foptionaltBorrowLastPipelineRun(&sId, sProject),
                Some((sProject, recordRun.sWorkflowPath.as_str())));
            assert!(lockCurrent.flistBorrowPipelineRuns(&recordExpected).unwrap().is_empty());
            assert!(lockCurrent.flistCaptureContainerProjects(&recordExpected, &sId).unwrap().is_empty());
        }
        fnRequirePhysicalClaimLockHeld(&recordFixture);
        fnDisposeCanonicalStartFixture(recordFixture, Arc::try_unwrap(lockProject).unwrap().into_inner());
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnKeepPanicAndUnconfirmedDurableMembersVisible() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let recordFixture = JournalMutationFixture::frecordCreate();
        let (lockProject, lockRegistry, recordExpected) = ftCreateAutomaticReadFixture(&recordFixture);
        let recordPanic = CanonicalJournalOwner::frecordLaunchAdmittedDurableMember(
            &recordEngine, &lockProject, &lockRegistry, &recordExpected, DurableWork::Other("a pipeline run".into(), "pipeline", "panic"),
            frecordRejectUnexpectedDurableWorker,
        ).await.unwrap();
        assert!(matches!(tokio::time::timeout(Duration::from_secs(5), recordPanic.recordOutcome).await.unwrap().unwrap(),
            Err(JournalOwnerError::DurableWorker(errorWorker)) if errorWorker.is_panic()));
        let recordUnconfirmed = CanonicalJournalOwner::frecordLaunchAdmittedDurableMember(
            &recordEngine, &lockProject, &lockRegistry, &recordExpected, DurableWork::Other("a later operation".into(), "pipeline", "uncertain"),
            |_| DurableMemberCompletion::<()>::Unconfirmed(JournalOwnerError::Journal(JournalSessionError::StaleSnapshot)),
        ).await.unwrap();
        assert!(matches!(tokio::time::timeout(Duration::from_secs(5), recordUnconfirmed.recordOutcome).await.unwrap().unwrap(),
            Err(JournalOwnerError::Journal(JournalSessionError::StaleSnapshot))));
        for sKey in ["panic", "uncertain"] {
            assert!(matches!(CanonicalJournalOwner::frecordLaunchAdmittedDurableMember(
                &recordEngine, &lockProject, &lockRegistry, &recordExpected, DurableWork::Other("ignored".into(), "pipeline", sKey),
                frecordRejectUnexpectedDurableWorker).await,
                Err(JournalOwnerError::Registry(OwnershipRegistryError::DurableTaskBusy { sTaskId, sOperation }))
                    if sTaskId == recordPanic.sTaskId && sOperation == "a pipeline run"));
        }
        assert_eq!(recordEngine.fsetDrainMutationSupervisors(&lockRegistry, Duration::ZERO).await.unwrap(),
            BTreeSet::from([recordExpected.fsBorrowResourceName().clone()]));
        fnRequirePhysicalClaimLockHeld(&recordFixture);
        fnDisposeCanonicalStartFixture(recordFixture, Arc::try_unwrap(lockProject).unwrap().into_inner());
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnKeepBothTheWorkFailureAndExactRetirementRefusal() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let recordFixture = JournalMutationFixture::frecordCreate();
        let (lockProject, lockRegistry, recordExpected) = ftCreateAutomaticReadFixture(&recordFixture);
        let recordLaunch = CanonicalJournalOwner::frecordLaunchAdmittedDurableMember(
            &recordEngine, &lockProject, &lockRegistry, &recordExpected, DurableWork::Other("a pipeline run".into(), "pipeline", "first"),
            |recordExecution| {
                // Remove the fixture receipt to force a later compare-and-retire refusal.
                let lockHeld = recordExecution.lockProject.blocking_lock();
                assert!(recordExecution.lockRegistry.blocking_lock().fbFinishDurableTaskMember(&recordExecution.recordMember));
                drop(lockHeld);
                DurableMemberCompletion::<()>::Conclusive(Err(JournalOwnerError::Journal(JournalSessionError::StaleSnapshot)))
            },
        ).await.unwrap();
        let resultWork = tokio::time::timeout(Duration::from_secs(5), recordLaunch.recordOutcome).await.unwrap().unwrap();
        assert!(matches!(resultWork, Err(JournalOwnerError::DurableCompletionRefused { errorWork, errorRetirement })
            if matches!(*errorWork, JournalOwnerError::Journal(JournalSessionError::StaleSnapshot))
                && matches!(*errorRetirement, JournalOwnerError::Registry(OwnershipRegistryError::StaleDurableTaskMember))));
        fnRequirePhysicalClaimLockHeld(&recordFixture);
        fnDisposeCanonicalStartFixture(recordFixture, Arc::try_unwrap(lockProject).unwrap().into_inner());
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnPauseAutomaticReadsInSupervisorDurableAndProjectOrder() {
        let recordEngine = Arc::new(BrowserBootstrapEngine::frecordCreate());
        let recordFixture = JournalMutationFixture::frecordCreate();
        let (lockProject, lockRegistry, recordExpected) = ftCreateAutomaticReadFixture(&recordFixture);
        let sName = recordExpected.fsBorrowResourceName();
        let sOtherName = ResourceName::fsCreate("other-project".into());
        let (recordReleaseOther, recordWaitOther) = oneshot::channel();
        let recordOther = recordEngine.frecordSuperviseAdmittedMutationWithDescription(
            sOtherName.clone(), "checking files", "elsewhere", async move { recordWaitOther.await.unwrap() }).unwrap();
        let (recordRelease, recordWait) = oneshot::channel();
        let recordCurrent = recordEngine.frecordSuperviseAdmittedMutationWithDescription(
            sName.clone(), "cleaning", "selected project", async move { recordWait.await.unwrap() }).unwrap();
        let recordDurable = recordEngine.frecordRegisterAdmittedDurableMember(&mut *lockRegistry.try_lock().unwrap(),
            &recordExpected, "task-identifier".into(), DurableWork::Other("a pipeline run".into(), "pipeline", "member")).unwrap();
        let lockHeld = lockProject.try_lock().unwrap();

        let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
        let pathLock = recordFixture.pathControl.join("locks/fixture-owner.lock");
        let baHolder = fs::read(&pathLock).unwrap();
        fs::write(&pathLock, b"changed holder during pause tests").unwrap();
        let frecordRead = || CanonicalJournalOwner::frecordSuperviseAdmittedAutomaticRead(
            &recordEngine, &lockProject, &lockRegistry, recordExpected.clone(), "repository badges", fnRejectUnexpectedAutomaticRead);
        assert!(matches!(frecordRead(), Ok(AutomaticRead::Paused(sDescription)) if sDescription == "cleaning on selected project"));
        recordRelease.send(()).unwrap();
        tokio::time::timeout(Duration::from_secs(5), recordCurrent).await.unwrap().unwrap();
        drop(lockHeld);
        assert!(matches!(frecordRead(), Ok(AutomaticRead::Paused(sDescription)) if sDescription == "a long-running task"));
        assert!(lockRegistry.try_lock().unwrap().fbFinishDurableTaskMember(&recordDurable));
        let lockHeld = lockProject.try_lock().unwrap();
        assert!(matches!(frecordRead(), Ok(AutomaticRead::Paused(sDescription)) if sDescription == "a guarded operation"));
        assert_eq!(recordEngine.fsetReadLiveMutationSupervisors().unwrap(), BTreeSet::from([sOtherName]));
        assert!(!pathJournal.exists());
        fnRequirePhysicalClaimLockHeld(&recordFixture);
        drop(lockHeld);

        fs::write(&pathLock, baHolder).unwrap();
        let AutomaticRead::Supervised(recordOutcome) = CanonicalJournalOwner::frecordSuperviseAdmittedAutomaticRead(
            &recordEngine, &lockProject, &lockRegistry, recordExpected.clone(), "repository badges", |_, _, _| Ok(37),
        ).unwrap() else { panic!("another project's supervisor must not pause the read") };
        assert_eq!(tokio::time::timeout(Duration::from_secs(5), recordOutcome).await.unwrap().unwrap().unwrap(), 37);
        recordReleaseOther.send(()).unwrap();
        tokio::time::timeout(Duration::from_secs(5), recordOther).await.unwrap().unwrap();
        fnDisposeCanonicalStartFixture(recordFixture, Arc::try_unwrap(lockProject).unwrap().into_inner());
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnRefuseAutomaticReadWithoutAuthorityAtRegistrationOrWorkerEntry() {
        let recordEngine = Arc::new(BrowserBootstrapEngine::frecordCreate());
        let recordFixture = JournalMutationFixture::frecordCreate();
        let (lockProject, lockRegistry, recordExpected) = ftCreateAutomaticReadFixture(&recordFixture);
        let sOtherName = ResourceName::fsCreate("other-project".into());
        let identityOtherResource = ResourceId::fidentityCreateId("other-resource-id".into());
        let identityOtherOwner = OwnershipIdentity::fidentityRecordOwnership(
            LeaseIdentity::fidentityCreateLease(S_NO_PRIOR_OWNER.into()), LeaseIdentity::fidentityCreateLease("other-lease".into()),
            LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal("9").unwrap()),
            BrowserSessionIdentity::fidentityCreateSession("other-browser".into()));
        let mut lockCurrent = lockRegistry.try_lock().unwrap();
        lockCurrent.fnRecordAdoptedOwner(sOtherName.clone(), identityOtherResource.clone(), identityOtherOwner, None).unwrap();
        let recordOther = lockCurrent.frecordCaptureOwnership(&sOtherName, &identityOtherResource).unwrap();
        let frecordRead = |recordExpected| CanonicalJournalOwner::frecordSuperviseAdmittedAutomaticRead(
            &recordEngine, &lockProject, &lockRegistry, recordExpected, "repository badges", fnRejectUnexpectedAutomaticRead);
        assert!(matches!(frecordRead(recordExpected.clone()),
            Err(JournalOwnerError::BrowserClaim(BrowserConnectionError::ReleaseActivityUnavailable))));
        drop(lockCurrent);
        assert!(matches!(frecordRead(recordOther), Err(JournalOwnerError::Registry(OwnershipRegistryError::WrongResource))));

        let sQuit = recordEngine.fsCloseAdmissions(None).unwrap();
        assert!(matches!(frecordRead(recordExpected.clone()),
            Err(JournalOwnerError::BrowserClaim(BrowserConnectionError::QuitAdmissionsClosed))));
        assert!(recordEngine.fsetReadLiveMutationSupervisors().unwrap().is_empty());
        recordEngine.fnReopenAdmissions(&sQuit).unwrap();
        let AutomaticRead::Supervised(recordOutcome) = frecordRead(recordExpected.clone()).unwrap() else {
            panic!("the read must be registered before ownership changes")
        };
        let recordSuccessor = lockRegistry.try_lock().unwrap().frecordReplaceAdoptedOwnership(
            &recordExpected, fidentityCreateOwner()).unwrap();
        let resultRead = tokio::time::timeout(Duration::from_secs(5), recordOutcome).await.unwrap().unwrap();
        assert!(matches!(resultRead, Err(JournalOwnerError::Registry(OwnershipRegistryError::StaleOwnership))));
        assert!(recordEngine.fsetReadLiveMutationSupervisors().unwrap().is_empty());
        assert!(!recordFixture.pathControl.join("journal/fixture-owner.operationJournal").exists());
        fnRequirePhysicalClaimLockHeld(&recordFixture);
        assert_eq!(lockRegistry.try_lock().unwrap().fbReadPoisonPresence(&recordSuccessor), Ok(false));
        fnDisposeCanonicalStartFixture(recordFixture, Arc::try_unwrap(lockProject).unwrap().into_inner());
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnWithholdAnAutomaticReadResultAfterItsPhysicalHolderChanges() {
        let recordEngine = Arc::new(BrowserBootstrapEngine::frecordCreate());
        let recordFixture = JournalMutationFixture::frecordCreate();
        let (lockProject, lockRegistry, recordExpected) = ftCreateAutomaticReadFixture(&recordFixture);
        let pathLock = recordFixture.pathControl.join("locks/fixture-owner.lock");
        let pathWorkerLock = pathLock.clone();
        let AutomaticRead::Supervised(recordOutcome) = CanonicalJournalOwner::frecordSuperviseAdmittedAutomaticRead(
            &recordEngine, &lockProject, &lockRegistry, recordExpected, "repository badges",
            move |_, _, _| {
                let baObserved = fs::read(&pathWorkerLock).expect("read the original fixture holder");
                fs::write(pathWorkerLock, b"changed during the read").expect("replace the fixture holder");
                Ok(baObserved)
            },
        ).unwrap() else { panic!("the quiet project must admit the read") };
        let resultRead = tokio::time::timeout(Duration::from_secs(5), recordOutcome).await.unwrap().unwrap();
        assert!(matches!(resultRead, Err(JournalOwnerError::Resource(errorAdmission))
            if errorAdmission.optionalerrorRefusal == Some(JournalResourceRefusal::HolderChanged)));
        assert_eq!(fs::read(pathLock).unwrap(), b"changed during the read");
        assert!(recordEngine.fsetReadLiveMutationSupervisors().unwrap().is_empty());
        fnRequirePhysicalClaimLockHeld(&recordFixture);
        fnDisposeCanonicalStartFixture(recordFixture, Arc::try_unwrap(lockProject).unwrap().into_inner());
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnJournalTheActualAutomaticHelperAndRetainItsPeers() {
        for bFail in [false, true] {
            let recordEngine = Arc::new(BrowserBootstrapEngine::frecordCreate());
            let recordFixture = JournalMutationFixture::frecordCreate();
            let (lockProject, lockRegistry, recordExpected) = ftCreateAutomaticReadFixture(&recordFixture);
            let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
            let mut lockOwner = lockProject.lock().await;
            lockOwner.optionalrecordSession.as_mut().unwrap().ftPrepareOperation(
                PythonString::fsCreateFromUnicode("other"), KnownOperationKind::Helper,
                PythonString::fsCreateFromUnicode("unrelated"), PythonString::fsCreateFromUnicode("before")).unwrap();
            drop(lockOwner);
            let jsonBefore: serde_json::Value = serde_json::from_slice(&fs::read(&pathJournal).unwrap()).unwrap();
            let pathLive = pathJournal.clone();
            let (recordCaptured, recordWait) = oneshot::channel();
            let AutomaticRead::Supervised(recordOutcome) = CanonicalJournalOwner::frecordSuperviseJournaledAutomaticRead(
                &recordEngine, &lockProject, &lockRegistry, recordExpected, "read repository badges", move || {
                    recordCaptured.send(fs::read(pathLive).unwrap()).unwrap();
                    if bFail { Err("fixture read failed".to_owned()) } else { Ok(47) }
                }).unwrap() else { panic!("a distinct helper must not block this read") };
            let recordCompletion = tokio::time::timeout(Duration::from_secs(5), recordOutcome).await.unwrap().unwrap().unwrap();
            recordCompletion.resultJournal.unwrap();
            let jsonLive: serde_json::Value = serde_json::from_slice(&recordWait.await.unwrap()).unwrap();
            let dictOperations = jsonLive["dictOperations"].as_object().unwrap();
            assert_eq!(dictOperations.len(), 2);
            let (sKey, jsonOwn) = dictOperations.iter().find(|(sName, _)| *sName != "other").unwrap();
            assert_eq!(sKey.len(), 32);
            assert!(sKey.bytes().all(|iByte| iByte.is_ascii_hexdigit() && !iByte.is_ascii_uppercase()));
            assert_eq!(recordCompletion.sOperationId, PythonString::fsCreateFromUnicode(sKey));
            assert_eq!(jsonOwn["sState"], "IN_FLIGHT");
            assert_eq!(jsonOwn["sKind"], "helper");
            assert_eq!(jsonOwn["sTarget"], "read repository badges");
            assert_eq!(jsonOwn["iHolderPid"], std::process::id());
            assert_eq!(jsonOwn["iHolderProcessGroup"], fiReadCurrentProcessGroup());
            for sField in ["sPreparedIso", "sInFlightIso"] {
                assert!(jsonOwn[sField].as_str().unwrap().ends_with("+00:00"));
            }
            let mut jsonAfter: serde_json::Value = serde_json::from_slice(&fs::read(pathJournal).unwrap()).unwrap();
            if bFail {
                assert_eq!(recordCompletion.resultWorker.unwrap_err(), "fixture read failed");
                let jsonFailed = jsonAfter["dictOperations"].as_object_mut().unwrap().remove(sKey).unwrap();
                assert_eq!(jsonFailed["sState"], "NEEDS_RECONCILIATION");
                assert_eq!(jsonFailed["sNote"], "worker failed before settling: fixture read failed");
            } else {
                assert_eq!(recordCompletion.resultWorker.unwrap(), 47);
            }
            assert_eq!(jsonAfter, jsonBefore);
            fnDisposeCanonicalStartFixture(recordFixture, Arc::try_unwrap(lockProject).unwrap().into_inner());
        }
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnReturnThePhysicalHelperOutcomeAndOriginalStoreErrorBeforeRefusingFurtherWrites() {
        for bFail in [false, true] {
            let recordEngine = Arc::new(BrowserBootstrapEngine::frecordCreate());
            let recordFixture = JournalMutationFixture::frecordCreate();
            let (lockProject, lockRegistry, recordExpected) = ftCreateAutomaticReadFixture(&recordFixture);
            let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
            let pathPartial = pathJournal.with_extension(format!("operationJournal.partialWrite.{}", std::process::id()));
            let mut lockOwner = lockProject.lock().await;
            lockOwner.optionalrecordSession.as_mut().unwrap().ftPrepareOperation(
                PythonString::fsCreateFromUnicode("sibling"), KnownOperationKind::Helper,
                PythonString::fsCreateFromUnicode("unrelated"), PythonString::fsCreateFromUnicode("before")).unwrap();
            drop(lockOwner);
            let AutomaticRead::Supervised(recordOutcome) = CanonicalJournalOwner::frecordSuperviseJournaledAutomaticRead(
                &recordEngine, &lockProject, &lockRegistry, recordExpected.clone(), "read repository badges", move || {
                    fs::create_dir(pathPartial).unwrap();
                    if bFail { Err("fixture read failed".to_owned()) } else { Ok(47) }
                }).unwrap() else { panic!("a distinct helper must not block this read") };
            let recordCompletion = tokio::time::timeout(Duration::from_secs(5), recordOutcome).await.unwrap().unwrap().unwrap();
            assert_eq!(recordCompletion.resultWorker, if bFail { Err("fixture read failed".to_owned()) } else { Ok(47) });
            assert!(matches!(recordCompletion.resultJournal, Err(JournalSessionError::Store(JournalStoreError::Io(_)))));
            let jsonLive: serde_json::Value = serde_json::from_slice(&fs::read(&pathJournal).unwrap()).unwrap();
            let dictOperations = jsonLive["dictOperations"].as_object().unwrap();
            assert_eq!(dictOperations.len(), 2);
            assert_eq!(dictOperations["sibling"]["sState"], "PREPARED");
            assert!(dictOperations.iter().any(|(sKey, jsonOwn)| PythonString::fsCreateFromUnicode(sKey)
                == recordCompletion.sOperationId && jsonOwn["sState"] == "IN_FLIGHT"));
            let AutomaticRead::Supervised(recordRetry) = CanonicalJournalOwner::frecordSuperviseJournaledAutomaticRead(
                &recordEngine, &lockProject, &lockRegistry, recordExpected, "repeat read",
                || -> Result<(), String> { panic!("new work ran after a journal write failure") },
            ).unwrap() else { panic!("the prior supervisor should have retired") };
            assert!(matches!(tokio::time::timeout(Duration::from_secs(5), recordRetry).await.unwrap().unwrap(),
                Err(JournalOwnerError::Resource(errorResource))
                if errorResource.optionalerrorRefusal == Some(JournalResourceRefusal::WriteUncertain)));
            fnDisposeCanonicalStartFixture(recordFixture, Arc::try_unwrap(lockProject).unwrap().into_inner());
        }
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnRemoveOnlyTheNeverLaunchedAutomaticHelperOnQuarantine() {
        let recordEngine = Arc::new(BrowserBootstrapEngine::frecordCreate());
        let recordFixture = JournalMutationFixture::frecordCreate();
        let (lockProject, lockRegistry, recordExpected) = ftCreateAutomaticReadFixture(&recordFixture);
        let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
        let mut lockOwner = lockProject.lock().await;
        let recordSession = lockOwner.optionalrecordSession.as_mut().unwrap();
        let sOther = PythonString::fsCreateFromUnicode("original");
        recordSession.ftPrepareOperation(sOther.clone(), KnownOperationKind::Helper,
            PythonString::fsCreateFromUnicode("unrelated"), PythonString::fsCreateFromUnicode("before")).unwrap();
        recordSession.frecordMarkNeedsReconciliation(&sOther, None).unwrap();
        drop(lockOwner);
        let baBefore = fs::read(&pathJournal).unwrap();
        let AutomaticRead::Supervised(recordOutcome) = CanonicalJournalOwner::frecordSuperviseJournaledAutomaticRead(
            &recordEngine, &lockProject, &lockRegistry, recordExpected, "read repository badges",
            || -> Result<(), String> { panic!("a quarantined project must refuse before the read") },
        ).unwrap() else { panic!("this refusal belongs to journal admission") };
        let resultRead = tokio::time::timeout(Duration::from_secs(5), recordOutcome).await.unwrap().unwrap();
        assert!(matches!(resultRead, Err(JournalOwnerError::HelperRefused { errorCause, resultCleanup: Ok(_) })
            if matches!(*errorCause, JournalOwnerError::Journal(JournalSessionError::Quarantined(ref recordPeer))
                if recordPeer.fidentityBorrowOperation().fsBorrowOperationId() == &sOther
                    && recordPeer.frecordReadState() == RecordState::NeedsReconciliation)));
        assert_eq!(fs::read(pathJournal).unwrap(), baBefore);
        fnDisposeCanonicalStartFixture(recordFixture, Arc::try_unwrap(lockProject).unwrap().into_inner());
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnRetainAnAutomaticReadThroughRequesterLossAndJournalSettlement() {
        let recordEngine = Arc::new(BrowserBootstrapEngine::frecordCreate());
        let recordFixture = JournalMutationFixture::frecordCreate();
        let (lockProject, lockRegistry, recordExpected) = ftCreateAutomaticReadFixture(&recordFixture);
        let pathSource = recordFixture.pathControl.join("project/fixture-read-source");
        let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
        fs::write(&pathSource, b"known read source").unwrap();
        let pathRead = pathSource.clone();
        let setLive = BTreeSet::from([recordExpected.fsBorrowResourceName().clone()]);
        let (recordEntered, recordWaitEntered) = oneshot::channel();
        let (recordRelease, recordWaitRelease) = oneshot::channel();
        let (recordObserved, recordWaitObserved) = oneshot::channel();
        let AutomaticRead::Supervised(recordOutcome) = CanonicalJournalOwner::frecordSuperviseAdmittedAutomaticRead(
            &recordEngine, &lockProject, &lockRegistry, recordExpected.clone(), "repository badges",
            move |recordOwner, lockRegistry, recordExpected| {
                let sOperation = PythonString::fsCreateFromUnicode("fixture-automatic-read");
                let recordSession = recordOwner.optionalrecordSession.as_mut().unwrap();
                recordSession.ftPrepareOperation(sOperation.clone(), KnownOperationKind::Helper,
                    PythonString::fsCreateFromUnicode("repository badges"),
                    PythonString::fsCreateFromUnicode("2001-02-03T04:05:06+00:00"),
                ).map_err(JournalOwnerError::Journal)?;
                let mut recordHolder = HolderUpdate::frecordCreateEmpty();
                let iPid = JournalInteger::fiCreateFromDecimal(&std::process::id().to_string()).unwrap();
                recordHolder.fnInsert(HolderField::HolderPid(iPid)).unwrap();
                recordSession.frecordPromoteOperation(&sOperation, &recordHolder,
                    PythonString::fsCreateFromUnicode("2001-02-03T04:05:07+00:00"),
                ).map_err(JournalOwnerError::Journal)?;

                recordEntered.send(()).unwrap();
                recordWaitRelease.blocking_recv().unwrap();
                recordOwner.fnRecheckAutomaticRead(lockRegistry, recordExpected)?;
                let baObserved = fs::read(pathRead).unwrap();
                recordOwner.fnRecheckAutomaticRead(lockRegistry, recordExpected)?;
                recordOwner.optionalrecordSession.as_mut().unwrap().frecordSettleOperation(&sOperation)
                    .map_err(JournalOwnerError::Journal)?;
                recordObserved.send(baObserved.clone()).unwrap();
                Ok(baObserved)
            },
        ).unwrap() else { panic!("the quiet project must admit the read") };
        tokio::time::timeout(Duration::from_secs(5), recordWaitEntered).await.unwrap().unwrap();
        let baInFlight = fs::read(&pathJournal).unwrap();
        let jsonJournal: serde_json::Value = serde_json::from_slice(&baInFlight).unwrap();
        let jsonOperation = &jsonJournal["dictOperations"]["fixture-automatic-read"];
        assert_eq!(jsonOperation["sState"], "IN_FLIGHT");
        assert_eq!(jsonOperation["sKind"], "helper");
        assert!(matches!(CanonicalJournalOwner::frecordSuperviseAdmittedAutomaticRead(
            &recordEngine, &lockProject, &lockRegistry, recordExpected, "second read", fnRejectUnexpectedAutomaticRead),
            Ok(AutomaticRead::Paused(sDescription)) if sDescription == "helper on repository badges"));

        drop(recordOutcome);
        assert_eq!(recordEngine.fsetDrainMutationSupervisors(&lockRegistry, Duration::ZERO).await.unwrap(), setLive);
        assert!(lockProject.try_lock().is_err());
        assert_eq!(fs::read(&pathJournal).unwrap(), baInFlight);
        fnRequirePhysicalClaimLockHeld(&recordFixture);
        recordRelease.send(()).unwrap();
        let baObserved = tokio::time::timeout(Duration::from_secs(5), recordWaitObserved).await.unwrap().unwrap();
        assert_eq!(baObserved, b"known read source");
        assert!(recordEngine.fsetDrainMutationSupervisors(&lockRegistry, Duration::from_secs(5)).await.unwrap().is_empty());
        assert!(!pathJournal.exists());
        assert_eq!(fs::read(pathSource).unwrap(), b"known read source");
        fnRequirePhysicalClaimLockHeld(&recordFixture);
        fnDisposeCanonicalStartFixture(recordFixture, Arc::try_unwrap(lockProject).unwrap().into_inner());
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnKeepLostAutomaticReadSupervisionVisibleToDrain() {
        let recordEngine = Arc::new(BrowserBootstrapEngine::frecordCreate());
        let recordFixture = JournalMutationFixture::frecordCreate();
        let (lockProject, lockRegistry, recordExpected) = ftCreateAutomaticReadFixture(&recordFixture);
        let setLive = BTreeSet::from([recordExpected.fsBorrowResourceName().clone()]);
        let AutomaticRead::Supervised(recordOutcome) = CanonicalJournalOwner::frecordSuperviseAdmittedAutomaticRead(
            &recordEngine, &lockProject, &lockRegistry, recordExpected, "repository badges", fnRejectUnexpectedAutomaticRead,
        ).unwrap() else { panic!("the quiet project must admit the read") };
        assert!(tokio::time::timeout(Duration::from_secs(5), recordOutcome).await.unwrap().is_err());
        assert_eq!(recordEngine.fsetDrainMutationSupervisors(&lockRegistry, Duration::ZERO).await.unwrap(), setLive);
        fnRequirePhysicalClaimLockHeld(&recordFixture);
        fnDisposeCanonicalStartFixture(recordFixture, Arc::try_unwrap(lockProject).unwrap().into_inner());
    }

    fn ftPrepareStartSession(recordFixture: &JournalMutationFixture) -> (JournalSession, OperationIdentity) {
        let mut recordSession = frecordCreateSession(recordFixture);
        let (identityOperation, _) = recordSession.ftPrepareOperation(
            PythonString::fsCreateFromUnicode("fixture-start"), KnownOperationKind::Start,
            PythonString::fsCreateFromUnicode("fixture-owner"),
            PythonString::fsCreateFromUnicode("2001-02-03T04:05:06+00:00")).unwrap();
        (recordSession, identityOperation)
    }

    fn fnRequireCanonicalBusy(recordFixture: &JournalMutationFixture) {
        let resultLease = recordFixture.frecordAcquire();
        assert!(resultLease.is_err());
        let errorResource = resultLease.err().unwrap();
        assert!(errorResource.listIoIssues.iter()
            .any(|errorIssue| errorIssue.recordStage == JournalResourceStage::AcquireLock));
    }

    fn fnRequirePhysicalClaimLockHeld(recordFixture: &JournalMutationFixture) {
        let fileContender = fs::File::open(recordFixture.pathControl.join("locks/fixture-owner.lock")).unwrap();
        let errorLock = crate::journalResourceLease::operatingSystem::fnAcquireCanonicalLock(&fileContender).unwrap_err();
        assert_eq!(errorLock.kind(), std::io::ErrorKind::WouldBlock);
    }

    fn ftIssueFixtureTransferTarget(dictRegistry: &RuntimeOwnershipRegistry) -> (ResourceName, LeaseGeneration) {
        let recordEngine = crate::browserBootstrap::BrowserBootstrapEngine::frecordCreate();
        let sName = ResourceName::fsCreate("fixture-owner".into());
        let iGeneration = LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal("7").unwrap());
        let (_, optionalsCapability) = recordEngine.ftDescribeOrMintTransferCapability(
            dictRegistry, &sName, Some(&iGeneration)).unwrap();
        recordEngine.foptionaltReadEligibleTransfer(optionalsCapability.unwrap().fsBorrowCapability(), 30.0).unwrap().unwrap()
    }

    fn frecordCreateSingleWorkerRuntime() -> tokio::runtime::Runtime {
        tokio::runtime::Builder::new_current_thread().max_blocking_threads(1).enable_time().enable_io().build().unwrap()
    }

    async fn ftOccupyJournalWorker() -> (JoinHandle<()>, oneshot::Sender<()>) {
        let (recordReady, recordWaitReady) = oneshot::channel();
        let (recordRelease, recordWaitRelease) = oneshot::channel();
        let taskBlock = tokio::task::spawn_blocking(move || {
            recordReady.send(()).unwrap();
            let _ = recordWaitRelease.blocking_recv();
        });
        tokio::time::timeout(Duration::from_secs(5), recordWaitReady).await.unwrap().unwrap();
        (taskBlock, recordRelease)
    }

    async fn fnRunSupervisedMutationFixture(
        lockProject: Arc<Mutex<CanonicalJournalOwner>>, lockRegistry: Arc<Mutex<RuntimeOwnershipRegistry>>,
        recordExpected: OwnershipSnapshot, pathEffect: std::path::PathBuf,
        recordEntered: oneshot::Sender<()>, recordWaitRelease: oneshot::Receiver<()>,
    ) -> Result<(), JournalOwnerError> {
        let mut lockOwner = lockProject.lock_owned().await;
        lockOwner.fnRequireCurrentMutationOwner(&*lockRegistry.lock().await, &recordExpected)?;
        tokio::task::spawn_blocking(move || {
            let fnRecheck = |recordOwner: &CanonicalJournalOwner| {
                recordOwner.fnRequireCurrentMutationOwner(&*lockRegistry.blocking_lock(), &recordExpected)
            };
            let sOperationId = PythonString::fsCreateFromUnicode("fixture-supervised");
            fnRecheck(&lockOwner)?;
            lockOwner.optionalrecordSession.as_mut().unwrap().ftPrepareOperation(
                sOperationId.clone(), KnownOperationKind::Helper,
                PythonString::fsCreateFromUnicode("fixture-supervised-output"),
                PythonString::fsCreateFromUnicode("2001-02-03T04:05:06+00:00"),
            ).map_err(JournalOwnerError::Journal)?;
            fnRecheck(&lockOwner)?;
            let mut recordHolder = HolderUpdate::frecordCreateEmpty();
            let iPid = JournalInteger::fiCreateFromDecimal(&std::process::id().to_string()).unwrap();
            recordHolder.fnInsert(HolderField::HolderPid(iPid)).unwrap();
            lockOwner.optionalrecordSession.as_mut().unwrap().frecordPromoteOperation(
                &sOperationId, &recordHolder, PythonString::fsCreateFromUnicode("2001-02-03T04:05:07+00:00"),
            ).map_err(JournalOwnerError::Journal)?;
            fnRecheck(&lockOwner)?;

            recordEntered.send(()).expect("fixture observes worker entry");
            recordWaitRelease.blocking_recv().expect("fixture releases the worker");
            fnRecheck(&lockOwner)?;
            fs::write(pathEffect, b"supervised fixture worker completed").unwrap();
            fnRecheck(&lockOwner)?;
            lockOwner.optionalrecordSession.as_mut().unwrap().frecordSettleOperation(&sOperationId)
                .map_err(JournalOwnerError::Journal)?;
            Ok(())
        }).await.map_err(JournalOwnerError::JournalWorker)?
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnRetainTheCanonicalMutationWorkerThroughObserverDropAndTimedDrain() {
        let recordEngine = Arc::new(BrowserBootstrapEngine::frecordCreate());
        let recordFixture = JournalMutationFixture::frecordCreate();
        let pathEffect = recordFixture.pathControl.join("project/fixture-supervised-output");
        let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = CanonicalJournalOwner::frecordAdoptCurrentSession(
            frecordCreateSession(&recordFixture), &mut dictRegistry, fidentityCreateOwner(), None).unwrap();
        let recordExpected = recordOwner.frecordBorrowOwnership().clone();
        recordOwner.fnRequireCurrentClaimOwner(&dictRegistry, &recordExpected).unwrap();
        let sName = recordExpected.fsBorrowResourceName().clone();
        let lockProject = Arc::new(Mutex::new(recordOwner));
        let lockRegistry = Arc::new(Mutex::new(dictRegistry));
        let (recordEntered, recordWaitEntered) = oneshot::channel();
        let (recordRelease, recordWaitRelease) = oneshot::channel();
        let recordWaitComplete = recordEngine.frecordSuperviseAdmittedMutation(
            sName.clone(), fnRunSupervisedMutationFixture(
                Arc::clone(&lockProject), Arc::clone(&lockRegistry), recordExpected,
                pathEffect.clone(), recordEntered, recordWaitRelease,
            ),
        ).unwrap();
        tokio::time::timeout(Duration::from_secs(5), recordWaitEntered).await.unwrap().unwrap();

        let baInFlight = fs::read(&pathJournal).unwrap();
        let jsonInFlight: serde_json::Value = serde_json::from_slice(&baInFlight).unwrap();
        let jsonOperation = &jsonInFlight["dictOperations"]["fixture-supervised"];
        assert_eq!(jsonOperation["sState"], "IN_FLIGHT");
        assert_eq!(jsonOperation["sKind"], "helper");
        assert_eq!(jsonOperation["iHolderPid"], u64::from(std::process::id()));
        assert!(!pathEffect.exists());
        assert!(lockProject.try_lock().is_err());
        fnRequirePhysicalClaimLockHeld(&recordFixture);
        let setLive = BTreeSet::from([sName]);
        assert_eq!(recordEngine.fsetReadLiveMutationSupervisors().unwrap(), setLive);

        drop(recordWaitComplete);
        assert_eq!(recordEngine.fsetDrainMutationSupervisors(&lockRegistry, Duration::from_millis(10)).await.unwrap(), setLive);
        assert_eq!(recordEngine.fsetReadLiveMutationSupervisors().unwrap(), setLive);
        assert!(!pathEffect.exists());
        assert!(lockProject.try_lock().is_err());
        assert_eq!(fs::read(&pathJournal).unwrap(), baInFlight);
        fnRequirePhysicalClaimLockHeld(&recordFixture);

        recordRelease.send(()).unwrap();
        assert!(recordEngine.fsetDrainMutationSupervisors(&lockRegistry, Duration::from_secs(5)).await.unwrap().is_empty());
        assert!(recordEngine.fsetReadLiveMutationSupervisors().unwrap().is_empty());
        assert_eq!(fs::read(&pathEffect).unwrap(), b"supervised fixture worker completed");
        assert!(!pathJournal.exists());
        fnRequirePhysicalClaimLockHeld(&recordFixture);
        let recordOwner = Arc::try_unwrap(lockProject).unwrap().into_inner();
        let dictRegistry = Arc::try_unwrap(lockRegistry).ok().unwrap().into_inner();
        let recordSession = recordOwner.frecordTakeCurrentSession(&dictRegistry).unwrap();
        let (recordVersion, journalCurrent) = recordSession.ftReadVersionedSnapshot().unwrap();
        assert_eq!(recordVersion, JournalSessionVersion::Absent);
        assert!(journalCurrent.flistBorrowOperations().is_empty());
        recordSession.frecordIntoLease().fnRelease().unwrap();
        recordFixture.fnRemove();
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnRefuseTheQueuedCanonicalMutationAfterAnEqualValueOwnerReplacement() {
        fnCheckRefusedMutationAfterQueue(false).await;
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnRefuseTheQueuedCanonicalMutationAfterAnEmptyPoison() {
        fnCheckRefusedMutationAfterQueue(true).await;
    }

    async fn fnCheckRefusedMutationAfterQueue(bPoison: bool) {
        let recordEngine = Arc::new(BrowserBootstrapEngine::frecordCreate());
        let recordFixture = JournalMutationFixture::frecordCreate();
        let pathEffect = recordFixture.pathControl.join("project/fixture-supervised-output");
        let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = CanonicalJournalOwner::frecordAdoptCurrentSession(
            frecordCreateSession(&recordFixture), &mut dictRegistry, fidentityCreateOwner(), None).unwrap();
        let recordExpected = recordOwner.frecordBorrowOwnership().clone();
        recordOwner.fnRequireCurrentClaimOwner(&dictRegistry, &recordExpected).unwrap();
        let sName = recordExpected.fsBorrowResourceName().clone();
        let lockProject = Arc::new(Mutex::new(recordOwner));
        let lockRegistry = Arc::new(Mutex::new(dictRegistry));
        let mut lockCurrent = lockProject.lock().await;

        let (recordWaiting, recordWaitWaiting) = oneshot::channel();
        let (recordEntered, recordWaitEntered) = oneshot::channel();
        let (recordRelease, recordWaitRelease) = oneshot::channel();
        let futureMutation = fnRunSupervisedMutationFixture(
            Arc::clone(&lockProject), Arc::clone(&lockRegistry), recordExpected.clone(),
            pathEffect.clone(), recordEntered, recordWaitRelease,
        );
        let recordWaitComplete = recordEngine.frecordSuperviseAdmittedMutation(sName.clone(), async move {
            recordWaiting.send(()).unwrap();
            futureMutation.await
        }).unwrap();
        tokio::time::timeout(Duration::from_secs(5), recordWaitWaiting).await.unwrap().unwrap();
        assert_eq!(recordEngine.fsetReadLiveMutationSupervisors().unwrap(), BTreeSet::from([sName]));
        assert!(!pathJournal.exists());
        assert!(!pathEffect.exists());
        let recordSuccessor = if bPoison {
            lockRegistry.lock().await.fnRecordPoison(&recordExpected, PythonString::fsCreateFromUnicode("")).unwrap();
            recordExpected.clone()
        } else {
            let recordSuccessor = lockRegistry.lock().await.frecordReplaceAdoptedOwnership(
                &recordExpected, fidentityCreateOwner()).unwrap();
            lockCurrent.recordOwnership = recordSuccessor.clone();
            recordSuccessor
        };
        recordRelease.send(()).unwrap();
        drop(lockCurrent);

        let resultMutation = tokio::time::timeout(Duration::from_secs(5), recordWaitComplete).await.unwrap().unwrap();
        let errorExpected = if bPoison { OwnershipRegistryError::Poisoned } else { OwnershipRegistryError::StaleOwnership };
        assert!(matches!(resultMutation, Err(JournalOwnerError::Registry(errorActual)) if errorActual == errorExpected));
        assert!(recordWaitEntered.await.is_err());
        assert!(recordEngine.fsetDrainMutationSupervisors(&lockRegistry, Duration::from_secs(5)).await.unwrap().is_empty());
        assert!(!pathJournal.exists());
        assert!(!pathEffect.exists());
        fnRequirePhysicalClaimLockHeld(&recordFixture);
        let recordOwner = Arc::try_unwrap(lockProject).unwrap().into_inner();
        let dictRegistry = Arc::try_unwrap(lockRegistry).ok().unwrap().into_inner();
        recordOwner.fnRequireCurrentClaimOwner(&dictRegistry, &recordSuccessor).unwrap();
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordSuccessor), Ok(bPoison));
        let mut recordLease = recordOwner.frecordTakeCurrentSession(&dictRegistry).unwrap().frecordIntoLease();
        if bPoison { recordFixture.fnDisposeUncertainLease(recordLease); }
        else { recordLease.fnRelease().unwrap(); }
        recordFixture.fnRemove();
    }

    const S_OBSERVED_EXEC: &str = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";

    fn ftPrepareDockerJournalOwner(
        recordFixture: &JournalMutationFixture,
    ) -> (RuntimeOwnershipRegistry, CanonicalJournalOwner, OperationIdentity) {
        let mut recordSession = frecordCreateSession(recordFixture);
        let (identityOperation, _) = recordSession.ftPrepareOperation(
            PythonString::fsCreateFromUnicode("owned-journal-operation"), KnownOperationKind::Exec,
            PythonString::fsCreateFromUnicode("fixture-output-distinct"),
            PythonString::fsCreateFromUnicode("2001-02-03T04:05:06+00:00")).unwrap();
        let mut recordHolder = HolderUpdate::frecordCreateEmpty();
        recordHolder.fnInsert(HolderField::DockerExecId(PythonString::fsCreateFromUnicode(S_OBSERVED_EXEC))).unwrap();
        recordSession.frecordPromoteOperation(identityOperation.fsBorrowOperationId(), &recordHolder,
            PythonString::fsCreateFromUnicode("2001-02-03T04:05:07+00:00")).unwrap();
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = CanonicalJournalOwner::frecordAdoptCurrentSession(
            recordSession, &mut dictRegistry, fidentityCreateOwner(), None).unwrap();
        (dictRegistry, recordOwner, identityOperation)
    }

    async fn ftStartGatedJournalDaemon() -> (bollard::Docker, oneshot::Receiver<()>, oneshot::Sender<()>, JoinHandle<()>) {
        use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader};
        let recordListener = tokio::net::TcpListener::bind(("127.0.0.1", 0)).await.unwrap();
        let sEndpoint = format!("http://{}", recordListener.local_addr().unwrap());
        let recordDocker = bollard::Docker::connect_with_http(&sEndpoint, 8, bollard::API_DEFAULT_VERSION).unwrap();
        let (recordEntered, recordWaitEntered) = oneshot::channel();
        let (recordRelease, recordWaitRelease) = oneshot::channel();
        let taskDaemon = tokio::spawn(async move {
            tokio::time::timeout(Duration::from_secs(10), async {
                let saPaths = ["/version".to_owned(), format!("/v1.24/exec/{S_OBSERVED_EXEC}/json")];
                let mut optionalrecordEntered = Some(recordEntered);
                let mut optionalrecordWaitRelease = Some(recordWaitRelease);
                for (iRequest, sPath) in saPaths.into_iter().enumerate() {
                    let (mut recordSocket, _) = recordListener.accept().await.unwrap();
                    let mut iterHeaders = BufReader::new(&mut recordSocket).lines();
                    assert_eq!(iterHeaders.next_line().await.unwrap().unwrap(), format!("GET {sPath} HTTP/1.1"));
                    loop {
                        let sHeader = iterHeaders.next_line().await.unwrap().unwrap();
                        if sHeader.is_empty() { break; }
                    }
                    drop(iterHeaders);
                    let sBody = if iRequest == 0 {
                        r#"{"ApiVersion":"1.24"}"#.to_owned()
                    } else {
                        optionalrecordEntered.take().unwrap().send(()).unwrap();
                        if optionalrecordWaitRelease.take().unwrap().await.is_err() { return; }
                        serde_json::json!({"ID": S_OBSERVED_EXEC, "Running": false, "ExitCode": 0}).to_string()
                    };
                    let sReply = format!("HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{sBody}", sBody.len());
                    recordSocket.write_all(sReply.as_bytes()).await.unwrap();
                }
            }).await.unwrap();
        });
        (recordDocker, recordWaitEntered, recordRelease, taskDaemon)
    }

    fn ftStartWaitingJournalChild() -> (u32, std::sync::mpsc::Sender<()>, JoinHandle<bool>) {
        use std::os::unix::process::CommandExt;
        use std::process::{Command, Stdio};

        let mut processChild = Command::new("python3")
            .args(["-I", "-B", "-c", "import select\nselect.select([0], [], [], 20)\n"])
            .stdin(Stdio::piped()).process_group(0).spawn().unwrap();
        let iPid = processChild.id();
        let (recordCloseInput, recordWaitCloseInput) = std::sync::mpsc::channel();
        let taskReap = tokio::task::spawn_blocking(move || {
            let _ = recordWaitCloseInput.recv_timeout(Duration::from_secs(20));
            drop(processChild.stdin.take());
            processChild.wait().unwrap().success()
        });
        (iPid, recordCloseInput, taskReap)
    }

    fn ftPrepareMixedJournalOwner(
        recordFixture: &JournalMutationFixture, iPid: u32,
    ) -> (RuntimeOwnershipRegistry, CanonicalJournalOwner, Vec<u8>) {
        let jsonHost = serde_json::json!({
            "sState":"IN_FLIGHT", "sKind":"host-exec", "sTarget":"fixture-host-target",
            "sPreparedIso":"2099-02-03T04:05:06+00:00", "sInFlightIso":"2099-02-03T04:05:07+00:00",
            "iHolderPid":iPid, "iHolderProcessGroup":iPid,
        });
        let mut jsonHelper = jsonHost.clone();
        jsonHelper["sKind"] = "helper".into();
        let jsonDocker = serde_json::json!({
            "sState":"IN_FLIGHT", "sKind":"exec", "sTarget":"fixture-docker-target",
            "sPreparedIso":"2001-02-03T04:05:06+00:00", "sInFlightIso":"2001-02-03T04:05:07+00:00",
            "sDockerExecId":S_OBSERVED_EXEC,
        });
        let baJournal = format!(r#"{{"iSchemaVersion":1,"dictOperations":{{
            "03-reaped":{jsonHelper},"02-docker":{jsonDocker},"01-live":{jsonHost}
        }}}}"#).into_bytes();
        let (dictRegistry, recordOwner) = ftAdoptFixtureJournal(recordFixture, &baJournal);
        (dictRegistry, recordOwner, baJournal)
    }

    fn ftAdoptFixtureJournal(
        recordFixture: &JournalMutationFixture, baJournal: &[u8],
    ) -> (RuntimeOwnershipRegistry, CanonicalJournalOwner) {
        let recordSession = frecordCreateSession(recordFixture);
        fs::write(recordFixture.pathControl.join("journal/fixture-owner.operationJournal"), baJournal).unwrap();
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = CanonicalJournalOwner::frecordAdoptCurrentSession(
            recordSession, &mut dictRegistry, fidentityCreateOwner(), None).unwrap();
        (dictRegistry, recordOwner)
    }

    #[tokio::test]
    async fn fnReadTheSameHostChildOnBothSidesOfACanonicalDockerObservation() {
        let (iPid, recordCloseInput, taskReap) = ftStartWaitingJournalChild();
        crate::ownedChild::processStartClock::fnWaitForFixtureElapsedSecond().await;
        let (recordFixture, dictRegistry, recordOwner, baBefore) = tokio::task::spawn_blocking(move || {
            let recordFixture = JournalMutationFixture::frecordCreate();
            let (dictRegistry, recordOwner, baBefore) = ftPrepareMixedJournalOwner(&recordFixture, iPid);
            (recordFixture, dictRegistry, recordOwner, baBefore)
        }).await.unwrap();
        let tTarget = ftIssueFixtureTransferTarget(&dictRegistry);
        let lockProject = Arc::new(Mutex::new(recordOwner));
        let lockRegistry = Mutex::new(dictRegistry);
        let (recordDocker, recordWaitEntered, recordRelease, taskDaemon) = ftStartGatedJournalDaemon().await;
        let mut futureObserve = Box::pin(CanonicalJournalOwner::ftObserveDockerJournal(
            &lockProject, &lockRegistry, &tTarget, Some(recordDocker)));
        tokio::time::timeout(Duration::from_secs(5), async {
            tokio::select! {
                resultObserved = &mut futureObserve => panic!("finished before the daemon gate: {}", resultObserved.is_ok()),
                resultEntered = recordWaitEntered => resultEntered.unwrap(),
            }
        }).await.unwrap();
        assert!(lockProject.try_lock().is_err());
        assert!(lockRegistry.try_lock().is_ok());
        recordCloseInput.send(()).unwrap();
        assert!(tokio::time::timeout(Duration::from_secs(5), taskReap).await.unwrap().unwrap());
        recordRelease.send(()).unwrap();
        let (recordVersion, listAssessments, recordState, recordIdentities) =
            tokio::time::timeout(Duration::from_secs(5), futureObserve).await.unwrap().unwrap();
        tokio::time::timeout(Duration::from_secs(5), taskDaemon).await.unwrap().unwrap();

        assert!(matches!(recordVersion, JournalSessionVersion::Captured(_)));
        assert_eq!(recordState, DockerJournalObservedState::Busy);
        assert!(matches!(listAssessments.as_slice(), [
            (identityLive, JournalOperationAssessment::Host(
                HostProcessVerdict::Busy, HostProcessDetail::HolderPresent(iObservedPid))),
            (identityDocker, JournalOperationAssessment::Docker(DockerTerminalAssessment::SettledExecExited)),
            (identityReaped, JournalOperationAssessment::Host(HostProcessVerdict::Settled, HostProcessDetail::GroupEmpty)),
        ] if u32::try_from(*iObservedPid) == Ok(iPid)
            && identityLive.fsBorrowOperationId().fbEqualsUnicode("01-live")
            && identityDocker.fsBorrowOperationId().fbEqualsUnicode("02-docker")
            && identityReaped.fsBorrowOperationId().fbEqualsUnicode("03-reaped")));
        assert!(recordIdentities.listOutsideProfile.is_empty());
        assert_eq!(recordIdentities.listBusy, vec![listAssessments[0].0.clone()]);
        assert_eq!(recordIdentities.listWouldClear, vec![listAssessments[1].0.clone(), listAssessments[2].0.clone()]);
        assert!(recordIdentities.listQuarantined.is_empty());
        let recordOwner = Arc::into_inner(lockProject).unwrap().into_inner();
        tokio::task::spawn_blocking(move || {
            assert_eq!(fs::read(recordFixture.pathControl.join("journal/fixture-owner.operationJournal")).unwrap(), baBefore);
            fnRequireCanonicalBusy(&recordFixture);
            let recordSession = recordOwner.frecordTakeCurrentSession(&lockRegistry.into_inner()).unwrap();
            recordFixture.fnDisposeUncertainLease(recordSession.frecordIntoLease());
            recordFixture.fnRemove();
        }).await.unwrap();
    }

    #[tokio::test]
    async fn fnPreserveAnUnestablishedHostClaimWithoutADockerClient() {
        let (iPid, recordCloseInput, taskReap) = ftStartWaitingJournalChild();
        let baJournal = format!(r#"{{"iSchemaVersion":1,"dictOperations":{{
            "02-quarantine":{{"sState":"NEEDS_RECONCILIATION","sKind":"helper","sTarget":"target",
              "sPreparedIso":"before","sNote":"retained"}},
            "01-legacy":{{"sState":"IN_FLIGHT","sKind":"host-exec","sTarget":"target",
              "sPreparedIso":"before","sInFlightIso":"2099-02-03T04:05:07","iHolderPid":{iPid},"iHolderProcessGroup":{iPid}}},
            "00-prepared":{{"sState":"PREPARED","sKind":"helper","sTarget":"target","sPreparedIso":"before"}}
        }}}}"#).into_bytes();
        let (recordFixture, dictRegistry, recordOwner) = tokio::task::spawn_blocking({
            let baJournal = baJournal.clone();
            move || {
                let recordFixture = JournalMutationFixture::frecordCreate();
                let (dictRegistry, recordOwner) = ftAdoptFixtureJournal(&recordFixture, &baJournal);
                (recordFixture, dictRegistry, recordOwner)
            }
        }).await.unwrap();
        let tTarget = ftIssueFixtureTransferTarget(&dictRegistry);
        let lockProject = Arc::new(Mutex::new(recordOwner));
        let lockRegistry = Mutex::new(dictRegistry);
        let resultObserved = tokio::time::timeout(Duration::from_secs(5), CanonicalJournalOwner::ftObserveDockerJournal(
            &lockProject, &lockRegistry, &tTarget, None)).await;
        recordCloseInput.send(()).unwrap();
        assert!(tokio::time::timeout(Duration::from_secs(5), taskReap).await.unwrap().unwrap());
        let (_, listAssessments, recordState, recordIdentities) = resultObserved.unwrap().unwrap();
        assert!(matches!(listAssessments.as_slice(), [
            (identityPrepared, JournalOperationAssessment::Host(HostProcessVerdict::Settled, HostProcessDetail::PreparedBeforeLaunch)),
            (identityLegacy, JournalOperationAssessment::Host(HostProcessVerdict::OutsideProfile, HostProcessDetail::UnsupportedClaimTime)),
            (identityQuarantine, JournalOperationAssessment::Host(
                HostProcessVerdict::QuarantinePermanent, HostProcessDetail::StoredQuarantine(Some(sNote)))),
        ] if identityPrepared.fsBorrowOperationId().fbEqualsUnicode("00-prepared")
            && identityLegacy.fsBorrowOperationId().fbEqualsUnicode("01-legacy")
            && identityQuarantine.fsBorrowOperationId().fbEqualsUnicode("02-quarantine")
            && sNote.fbEqualsUnicode("retained")));
        assert_eq!(recordState, DockerJournalObservedState::Incomplete);
        assert_eq!(recordIdentities.listWouldClear, vec![listAssessments[0].0.clone()]);
        assert_eq!(recordIdentities.listOutsideProfile, vec![listAssessments[1].0.clone()]);
        assert_eq!(recordIdentities.listQuarantined, vec![listAssessments[2].0.clone()]);
        assert!(recordIdentities.listBusy.is_empty());
        let recordOwner = Arc::into_inner(lockProject).unwrap().into_inner();
        tokio::task::spawn_blocking(move || {
            assert_eq!(fs::read(recordFixture.pathControl.join("journal/fixture-owner.operationJournal")).unwrap(), baJournal);
            fnRequireCanonicalBusy(&recordFixture);
            let recordSession = recordOwner.frecordTakeCurrentSession(&lockRegistry.into_inner()).unwrap();
            recordFixture.fnDisposeUncertainLease(recordSession.frecordIntoLease());
            recordFixture.fnRemove();
        }).await.unwrap();
    }

    #[tokio::test]
    async fn fnDiscardStaleCanonicalDockerJournalObservationsAndReleaseTheRegistryDuringDaemonWait() {
        for sChange in ["current", "bytes", "owner", "poison", "cancel"] {
            let recordFixture = JournalMutationFixture::frecordCreate();
            let (dictRegistry, recordOwner, identityOperation) = ftPrepareDockerJournalOwner(&recordFixture);
            let recordOwnership = recordOwner.frecordBorrowOwnership().clone();
            let tTarget = ftIssueFixtureTransferTarget(&dictRegistry);
            let lockProject = Arc::new(Mutex::new(recordOwner));
            let lockRegistry = Mutex::new(dictRegistry);
            let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
            let baBefore = fs::read(&pathJournal).unwrap();
            let (recordDocker, recordWaitEntered, recordRelease, taskDaemon) = ftStartGatedJournalDaemon().await;
            let tWrongName = (ResourceName::fsCreate("fixture-resource-id".into()), tTarget.1.clone());
            assert!(matches!(CanonicalJournalOwner::ftObserveDockerJournal(
                &lockProject, &lockRegistry, &tWrongName, Some(recordDocker.clone())).await,
                Err(JournalOwnerError::Registry(OwnershipRegistryError::WrongResource))));
            let mut futureObserve = Box::pin(CanonicalJournalOwner::ftObserveDockerJournal(
                &lockProject, &lockRegistry, &tTarget, Some(recordDocker.clone())));
            tokio::time::timeout(Duration::from_secs(5), async {
                tokio::select! {
                    resultObserved = &mut futureObserve => panic!("finished before the daemon gate: {}", resultObserved.is_ok()),
                    resultEntered = recordWaitEntered => resultEntered.unwrap(),
                }
            }).await.unwrap();
            assert!(lockProject.try_lock().is_err());
            assert!(matches!(CanonicalJournalOwner::ftObserveDockerJournal(
                &lockProject, &lockRegistry, &tTarget, Some(recordDocker)).await, Err(JournalOwnerError::ProjectBusy)));
            fnRequireCanonicalBusy(&recordFixture);
            let mut lockCurrent = lockRegistry.try_lock().expect("daemon wait retains no registry guard");
            let mut baExpected = baBefore;
            match sChange {
                "bytes" => {
                    baExpected.push(b'\n');
                    fs::write(&pathJournal, &baExpected).unwrap();
                }
                "owner" => {
                    lockCurrent.frecordReplaceAdoptedOwnership(&recordOwnership, fidentityCreateOwner()).unwrap();
                    assert_eq!(lockCurrent.foptionaliReadOwnerGeneration(&tTarget.0), Some(&tTarget.1));
                }
                "poison" => lockCurrent.fnRecordPoison(&recordOwnership, PythonString::fsCreateFromUnicode("")).unwrap(),
                _ => {}
            }
            drop(lockCurrent);
            if sChange == "cancel" {
                drop(futureObserve);
                assert!(lockProject.try_lock().is_err());
                assert!(lockRegistry.try_lock().is_ok());
                fnRequireCanonicalBusy(&recordFixture);
                recordRelease.send(()).unwrap();
                let lockOwner = tokio::time::timeout(Duration::from_secs(5), lockProject.lock()).await.unwrap();
                drop(lockOwner);
                fnRequireCanonicalBusy(&recordFixture);
            } else {
                recordRelease.send(()).unwrap();
                let resultObserved = tokio::time::timeout(Duration::from_secs(5), futureObserve).await.unwrap();
                match sChange {
                    "bytes" => assert!(matches!(resultObserved, Err(JournalOwnerError::Journal(JournalSessionError::StaleSnapshot)))),
                    "owner" => assert!(matches!(resultObserved, Err(JournalOwnerError::Registry(OwnershipRegistryError::StaleOwnership)))),
                    "poison" => assert!(matches!(resultObserved, Err(JournalOwnerError::Registry(OwnershipRegistryError::Poisoned)))),
                    _ => {
                        let (recordVersion, listAssessments, recordState, recordIdentities) = resultObserved.unwrap();
                        assert!(matches!(recordVersion, JournalSessionVersion::Captured(_)));
                        assert!(matches!(listAssessments.as_slice(),
                            [(identityObserved, JournalOperationAssessment::Docker(DockerTerminalAssessment::SettledExecExited))]
                            if identityObserved == &identityOperation));
                        assert_eq!(recordState, DockerJournalObservedState::AllSettled);
                        assert_eq!(recordIdentities.listWouldClear, vec![identityOperation]);
                        assert!(recordIdentities.listBusy.is_empty());
                        assert!(recordIdentities.listQuarantined.is_empty());
                        assert!(recordIdentities.listOutsideProfile.is_empty());
                    }
                }
            }
            tokio::time::timeout(Duration::from_secs(5), taskDaemon).await.unwrap().unwrap();
            assert_eq!(fs::read(&pathJournal).unwrap(), baExpected);
            fnRequireCanonicalBusy(&recordFixture);
            let recordOwner = Arc::into_inner(lockProject).unwrap().into_inner();
            let recordSession = match recordOwner.frecordTakeCurrentSession(&lockRegistry.into_inner()) {
                Ok(recordSession) => recordSession,
                Err(errorFailure) => errorFailure.frecordRecoverSession(),
            };
            recordFixture.fnDisposeUncertainLease(recordSession.frecordIntoLease());
            recordFixture.fnRemove();
        }
    }

    #[test]
    fn fnKeepCanonicalCustodyThroughQueuedDockerJournalReadsAndRecheckBeforeProbing() {
        frecordCreateSingleWorkerRuntime().block_on(async {
            for bDropWaiter in [false, true] {
                let recordFixture = JournalMutationFixture::frecordCreate();
                let (dictRegistry, recordOwner, _) = ftPrepareDockerJournalOwner(&recordFixture);
                let recordOwnership = recordOwner.frecordBorrowOwnership().clone();
                let tTarget = ftIssueFixtureTransferTarget(&dictRegistry);
                let lockProject = Arc::new(Mutex::new(recordOwner));
                let lockRegistry = Mutex::new(dictRegistry);
                let recordListener = tokio::net::TcpListener::bind(("127.0.0.1", 0)).await.unwrap();
                let sEndpoint = format!("http://{}", recordListener.local_addr().unwrap());
                let recordDocker = bollard::Docker::connect_with_http(
                    &sEndpoint, 8, bollard::API_DEFAULT_VERSION).unwrap();
                let (taskBlock, recordRelease) = ftOccupyJournalWorker().await;
                let mut futureObserve = Box::pin(CanonicalJournalOwner::ftObserveDockerJournal(
                    &lockProject, &lockRegistry, &tTarget, Some(recordDocker)));
                assert!(futures_util::poll!(&mut futureObserve).is_pending());
                let mut lockCurrent = lockRegistry.try_lock().expect("queued disk read retains no registry guard");
                if bDropWaiter {
                    drop(futureObserve);
                    assert!(lockProject.try_lock().is_err());
                } else {
                    lockCurrent.fnRecordPoison(&recordOwnership, PythonString::fsCreateFromUnicode("")).unwrap();
                    drop(lockCurrent);
                    recordRelease.send(()).unwrap();
                    let resultObserved = tokio::time::timeout(Duration::from_secs(5), async {
                        tokio::select! {
                            biased;
                            resultContact = recordListener.accept() => {
                                panic!("unexpected Docker contact after the owner became poisoned: {}", resultContact.is_ok());
                            }
                            resultObserved = futureObserve => resultObserved,
                        }
                    }).await.unwrap();
                    assert!(matches!(resultObserved, Err(JournalOwnerError::Registry(OwnershipRegistryError::Poisoned))));
                    tokio::time::timeout(Duration::from_secs(5), taskBlock).await.unwrap().unwrap();
                    let recordOwner = Arc::into_inner(lockProject).unwrap().into_inner();
                    let recordSession = recordOwner.frecordTakeCurrentSession(&lockRegistry.into_inner()).unwrap();
                    recordFixture.fnDisposeUncertainLease(recordSession.frecordIntoLease());
                    recordFixture.fnRemove();
                    continue;
                }
                drop(lockCurrent);
                fnRequireCanonicalBusy(&recordFixture);
                recordRelease.send(()).unwrap();
                tokio::time::timeout(Duration::from_secs(5), taskBlock).await.unwrap().unwrap();
                let lockOwner = tokio::time::timeout(Duration::from_secs(5), lockProject.lock()).await.unwrap();
                drop(lockOwner);
                // The single blocking worker drops the detached read's guard before this barrier.
                tokio::time::timeout(Duration::from_secs(5), tokio::task::spawn_blocking(|| ())).await.unwrap().unwrap();
                let recordOwner = Arc::into_inner(lockProject).unwrap().into_inner();
                let recordSession = recordOwner.frecordTakeCurrentSession(&lockRegistry.into_inner()).unwrap();
                recordFixture.fnDisposeUncertainLease(recordSession.frecordIntoLease());
                recordFixture.fnRemove();
            }
        });
    }

    #[test]
    fn fnKeepTheProjectBusyAfterDroppingAQueuedJournalWaiter() {
        frecordCreateSingleWorkerRuntime().block_on(async {
            let recordFixture = JournalMutationFixture::frecordCreate();
            let (mut recordSession, identityOperation) = ftPrepareStartSession(&recordFixture);
            recordSession.frecordSettleOperation(identityOperation.fsBorrowOperationId()).unwrap();
            let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
            let recordOwner = CanonicalJournalOwner::frecordAdoptCurrentSession(
                recordSession, &mut dictRegistry, fidentityCreateOwner(), None).unwrap();
            let tTarget = ftIssueFixtureTransferTarget(&dictRegistry);
            let lockProject = Arc::new(Mutex::new(recordOwner));
            let lockRegistry = Mutex::new(dictRegistry);
            let (taskBlock, recordRelease) = ftOccupyJournalWorker().await;
            let fsetRejectUnexpectedExecRead = || panic!("busy or dropped observation must not classify");
            let mut futureRead = Box::pin(CanonicalJournalOwner::foptionalrecordReadTransferJournalBlocker(
                &lockProject, &lockRegistry, &tTarget, fsetRejectUnexpectedExecRead));
            assert!(futures_util::poll!(&mut futureRead).is_pending());
            let lockCurrent = lockRegistry.try_lock().expect("queued work leaves registry available");
            drop(futureRead);
            assert!(lockProject.try_lock().is_err());
            {
                let mut futureRetry = Box::pin(CanonicalJournalOwner::foptionalrecordReadTransferJournalBlocker(
                    &lockProject, &lockRegistry, &tTarget, fsetRejectUnexpectedExecRead));
                assert!(matches!(futures_util::poll!(&mut futureRetry),
                    std::task::Poll::Ready(Err(JournalOwnerError::ProjectBusy))));
            }
            drop(lockCurrent);
            assert_eq!(tokio::spawn(async { 7 }).await.unwrap(), 7);
            fnRequireCanonicalBusy(&recordFixture);
            recordRelease.send(()).unwrap();
            tokio::time::timeout(Duration::from_secs(5), taskBlock).await.unwrap().unwrap();
            // The one blocking worker executes this after the dropped waiter's read.
            tokio::time::timeout(Duration::from_secs(5), tokio::task::spawn_blocking(|| ())).await.unwrap().unwrap();
            let recordOwner = Arc::into_inner(lockProject).unwrap().into_inner();
            let recordSession = recordOwner.frecordTakeCurrentSession(&lockRegistry.into_inner()).unwrap();
            recordSession.frecordIntoLease().fnRelease().unwrap();
            recordFixture.fnRemove();
        });
    }

    #[test]
    fn fnReadNewLiveIdsAndRecheckOwnerAndPoisonAfterJournalWait() {
        frecordCreateSingleWorkerRuntime().block_on(async {
            for sChange in ["id-arrives", "id-leaves", "terminal-arrives", "owner", "poison"] {
                let recordFixture = JournalMutationFixture::frecordCreate();
                let mut recordSession = frecordCreateSession(&recordFixture);
                let recordKind = if sChange == "terminal-arrives" {
                    KnownOperationKind::Terminal
                } else {
                    KnownOperationKind::Exec
                };
                let sOperationId = PythonString::fsCreateFromUnicode("queued-operation");
                recordSession.ftPrepareOperation(sOperationId.clone(), recordKind,
                    PythonString::fsCreateFromUnicode("fixture-target"),
                    PythonString::fsCreateFromUnicode("2001-02-03T04:05:06+00:00")).unwrap();
                let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
                let recordOwner = CanonicalJournalOwner::frecordAdoptCurrentSession(
                    recordSession, &mut dictRegistry, fidentityCreateOwner(), None).unwrap();
                let tTarget = ftIssueFixtureTransferTarget(&dictRegistry);
                let recordOwnership = recordOwner.frecordBorrowOwnership().clone();
                let lockProject = Arc::new(Mutex::new(recordOwner));
                let lockRegistry = Mutex::new(dictRegistry);
                let (taskBlock, recordRelease) = ftOccupyJournalWorker().await;
                let recordLiveIds = RefCell::new(BTreeSet::new());
                if sChange == "id-leaves" {
                    recordLiveIds.borrow_mut().insert(sOperationId.clone());
                }
                let recordReadIds = Cell::new(false);
                let resultObservation = {
                    let mut futureRead = Box::pin(CanonicalJournalOwner::foptionalrecordReadTransferJournalBlocker(
                        &lockProject, &lockRegistry, &tTarget, || {
                            recordReadIds.set(true);
                            recordLiveIds.borrow().clone()
                        }));
                    assert!(futures_util::poll!(&mut futureRead).is_pending());
                    assert!(!recordReadIds.get());
                    let mut lockCurrent = lockRegistry.try_lock().unwrap();
                    match sChange {
                        "id-arrives" => { recordLiveIds.borrow_mut().insert(sOperationId.clone()); }
                        "id-leaves" => { assert!(recordLiveIds.borrow_mut().remove(&sOperationId)); }
                        "terminal-arrives" => lockCurrent.fnRecordLiveTerminal(tTarget.0.clone(), sOperationId.clone()),
                        "owner" => {
                            lockCurrent.frecordReplaceAdoptedOwnership(&recordOwnership, fidentityCreateOwner()).unwrap();
                            assert_eq!(lockCurrent.foptionaliReadOwnerGeneration(&tTarget.0), Some(&tTarget.1));
                        }
                        _ => lockCurrent.fnRecordPoison(&recordOwnership, PythonString::fsCreateFromUnicode("")).unwrap(),
                    }
                    recordRelease.send(()).unwrap();
                    tokio::time::timeout(Duration::from_secs(5), taskBlock).await.unwrap().unwrap();
                    tokio::time::timeout(Duration::from_secs(5), tokio::task::spawn_blocking(|| ())).await.unwrap().unwrap();
                    assert!(futures_util::poll!(&mut futureRead).is_pending());
                    assert!(lockProject.try_lock().is_err());
                    assert!(!recordReadIds.get());
                    drop(lockCurrent);
                    tokio::time::timeout(Duration::from_secs(5), futureRead).await.unwrap()
                };
                match sChange {
                    "id-arrives" | "terminal-arrives" => assert!(matches!(resultObservation, Ok(None))),
                    "id-leaves" => assert_eq!(
                        resultObservation.unwrap().unwrap().fidentityBorrowOperation().fsBorrowOperationId(), &sOperationId),
                    "owner" => assert!(matches!(resultObservation,
                        Err(JournalOwnerError::Registry(OwnershipRegistryError::StaleOwnership)))),
                    _ => assert!(matches!(resultObservation,
                        Err(JournalOwnerError::Registry(OwnershipRegistryError::Poisoned)))),
                }
                assert_eq!(recordReadIds.get(), matches!(sChange, "id-arrives" | "id-leaves" | "terminal-arrives"));
                let recordOwner = Arc::into_inner(lockProject).unwrap().into_inner();
                if sChange == "terminal-arrives" {
                    assert!(matches!(recordOwner.fnRequireNoLiveTerminalForTransfer(
                        &*lockRegistry.lock().await, &tTarget), Err(JournalOwnerError::LiveTerminalRecords)));
                }
                let mut recordSession = match recordOwner.frecordTakeCurrentSession(&lockRegistry.into_inner()) {
                    Ok(recordSession) => recordSession,
                    Err(errorFailure) => errorFailure.frecordRecoverSession(),
                };
                recordSession.frecordSettleOperation(&sOperationId).unwrap();
                recordSession.frecordIntoLease().fnRelease().unwrap();
                recordFixture.fnRemove();
            }
        });
    }

    #[tokio::test]
    async fn fnObserveOnlyAnIdleOrphansEmptyCanonicalJournalWithoutReleasingIt() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = CanonicalJournalOwner::frecordAdoptCurrentSession(
            frecordCreateSession(&recordFixture), &mut dictRegistry, fidentityCreateOwner(), None).unwrap();
        let recordExpected = recordOwner.frecordBorrowOwnership().clone();
        let lockProject = Arc::new(Mutex::new(recordOwner));
        let lockRegistry = Mutex::new(dictRegistry);
        let foptionalrecordObserve = || CanonicalJournalOwner::foptionalrecordObserveIdleOrphanJournal(
            &lockProject, &lockRegistry, &recordExpected, 0.0);
        assert_eq!(foptionalrecordObserve().await.unwrap(), None);
        assert!(lockRegistry.lock().await.fbMarkBrowserOrphaned(
            &recordExpected, fidentityCreateOwner().fidentityBorrowBrowserSession()));
        assert_eq!(CanonicalJournalOwner::foptionalrecordObserveIdleOrphanJournal(
            &lockProject, &lockRegistry, &recordExpected, f64::INFINITY).await.unwrap(), None);
        assert_eq!(foptionalrecordObserve().await.unwrap(), Some(JournalSessionVersion::Absent));
        let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
        assert!(!pathJournal.exists());
        let sOperation = PythonString::fsCreateFromUnicode("orphan-work");
        {
            let mut lockOwner = lockProject.lock().await;
            lockOwner.optionalrecordSession.as_mut().unwrap().ftPrepareOperation(
                sOperation.clone(), KnownOperationKind::HostExec, PythonString::fsCreateFromUnicode("separate-target"),
                PythonString::fsCreateFromUnicode("2001-02-03T04:05:06+00:00")).unwrap();
            assert!(matches!(foptionalrecordObserve().await, Err(JournalOwnerError::ProjectBusy)));
        }
        let baPrepared = fs::read(&pathJournal).unwrap();
        assert_eq!(foptionalrecordObserve().await.unwrap(), None);
        assert_eq!(fs::read(&pathJournal).unwrap(), baPrepared);
        lockProject.lock().await.optionalrecordSession.as_mut().unwrap().frecordSettleOperation(&sOperation).unwrap();
        assert_eq!(fs::read(&pathJournal).unwrap_err().kind(), std::io::ErrorKind::NotFound);
        assert_eq!(foptionalrecordObserve().await.unwrap(), Some(JournalSessionVersion::Absent));
        let baEmpty = br#"{"iSchemaVersion":1,"sContainerName":"fixture-owner","dictOperations":{}}"#;
        fs::write(&pathJournal, baEmpty).unwrap();
        assert_eq!(foptionalrecordObserve().await.unwrap(), Some(JournalSessionVersion::Captured(
            "ab3418d6b58a21319e1265679334f9fd36da439c0925047ccf4f44762d98653e".into())));
        assert_eq!(fs::read(&pathJournal).unwrap(), baEmpty);
        for sInvalid in ["{", r#"{"iSchemaVersion":42,"dictOperations":{}}"#] {
            fs::write(&pathJournal, sInvalid).unwrap();
            assert!(matches!(foptionalrecordObserve().await, Err(JournalOwnerError::Journal(JournalSessionError::Unwritable(_)))));
            assert_eq!(fs::read_to_string(&pathJournal).unwrap(), sInvalid);
            fnRequirePhysicalClaimLockHeld(&recordFixture);
        }
        let recordOwner = Arc::into_inner(lockProject).unwrap().into_inner();
        let recordSession = recordOwner.frecordTakeCurrentSession(&lockRegistry.into_inner()).unwrap();
        recordFixture.fnDisposeUncertainLease(recordSession.frecordIntoLease());
        recordFixture.fnRemove();
    }

    #[test]
    fn fnKeepTheIdleOrphanBoundDuringQueuedJournalReads() {
        frecordCreateSingleWorkerRuntime().block_on(async {
            for sCase in ["agent", "terminal", "replacement", "cancel"] {
                let recordFixture = JournalMutationFixture::frecordCreate();
                let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
                let recordOwner = CanonicalJournalOwner::frecordAdoptCurrentSession(
                    frecordCreateSession(&recordFixture), &mut dictRegistry, fidentityCreateOwner(), None).unwrap();
                let recordExpected = recordOwner.frecordBorrowOwnership().clone();
                let identityBrowser = fidentityCreateOwner().fidentityBorrowBrowserSession().clone();
                let lockProject = Arc::new(Mutex::new(recordOwner));
                let lockRegistry = Mutex::new(dictRegistry);
                let (taskBlock, recordRelease) = ftOccupyJournalWorker().await;
                {
                    let mut futureActive = Box::pin(CanonicalJournalOwner::foptionalrecordObserveIdleOrphanJournal(
                        &lockProject, &lockRegistry, &recordExpected, 0.0));
                    assert!(matches!(futures_util::poll!(&mut futureActive), std::task::Poll::Ready(Ok(None))));
                }
                assert!(lockRegistry.lock().await.fbMarkBrowserOrphaned(&recordExpected, &identityBrowser));
                let mut futureRead = Box::pin(CanonicalJournalOwner::foptionalrecordObserveIdleOrphanJournal(
                    &lockProject, &lockRegistry, &recordExpected, 0.0));
                assert!(futures_util::poll!(&mut futureRead).is_pending());
                let mut lockCurrent = lockRegistry.try_lock().expect("registry available during journal IO");
                let optionalrecordRequest = match sCase {
                    "agent" => Some(lockCurrent.frecordBeginAdmittedAgentRequest(&recordExpected).unwrap()),
                    "terminal" => {
                        lockCurrent.fnRecordLiveTerminal(recordExpected.fsBorrowResourceName().clone(),
                            PythonString::fsCreateFromUnicode("live-terminal"));
                        None
                    }
                    "replacement" => {
                        let recordSuccessor = lockCurrent.frecordReplaceAdoptedOwnership(&recordExpected, fidentityCreateOwner()).unwrap();
                        assert!(lockCurrent.fbMarkBrowserOrphaned(&recordSuccessor, &identityBrowser));
                        None
                    }
                    _ => None,
                };
                drop(lockCurrent);
                if sCase == "cancel" {
                    drop(futureRead);
                    assert!(lockProject.try_lock().is_err());
                    fnRequirePhysicalClaimLockHeld(&recordFixture);
                    recordRelease.send(()).unwrap();
                } else {
                    recordRelease.send(()).unwrap();
                    let resultRead = tokio::time::timeout(Duration::from_secs(5), futureRead).await.unwrap();
                    if sCase == "replacement" {
                        assert!(matches!(resultRead, Err(JournalOwnerError::Registry(OwnershipRegistryError::StaleOwnership))));
                        let (recordSuccessor, _) = lockRegistry.lock().await.foptionaltCaptureBrowserOwner(&identityBrowser).unwrap();
                        assert!(matches!(CanonicalJournalOwner::foptionalrecordObserveIdleOrphanJournal(
                            &lockProject, &lockRegistry, &recordSuccessor, 0.0).await,
                            Err(JournalOwnerError::Registry(OwnershipRegistryError::StaleOwnership))));
                    } else {
                        assert_eq!(resultRead.unwrap(), None);
                    }
                }
                drop(optionalrecordRequest);
                tokio::time::timeout(Duration::from_secs(5), taskBlock).await.unwrap().unwrap();
                tokio::time::timeout(Duration::from_secs(5), tokio::task::spawn_blocking(|| ())).await.unwrap().unwrap();
                fnRequirePhysicalClaimLockHeld(&recordFixture);
                let mut recordOwner = Arc::into_inner(lockProject).unwrap().into_inner();
                let recordSession = recordOwner.optionalrecordSession.take().unwrap();
                recordFixture.fnDisposeUncertainLease(recordSession.frecordIntoLease());
                recordFixture.fnRemove();
            }
        });
    }

    #[tokio::test]
    async fn fnReadTheIssuedTransferTargetsJournalWithoutReleasingCustody() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut recordSession = frecordCreateSession(&recordFixture);
        let sExec = PythonString::fsCreateFromUnicode("registered-exec");
        let sTerminal = PythonString::fsCreateFromUnicode("registered-terminal");
        for (sOperation, recordKind) in [(&sExec, KnownOperationKind::Exec), (&sTerminal, KnownOperationKind::Terminal)] {
            recordSession.ftPrepareOperation(sOperation.clone(), recordKind,
                PythonString::fsCreateFromUnicode("fixture-target"),
                PythonString::fsCreateFromUnicode("2001-02-03T04:05:06+00:00")).unwrap();
        }
        let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
        let baBefore = fs::read(&pathJournal).unwrap();
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = CanonicalJournalOwner::frecordAdoptCurrentSession(
            recordSession, &mut dictRegistry, fidentityCreateOwner(), None).unwrap();
        let tTarget = ftIssueFixtureTransferTarget(&dictRegistry);
        let sPeerName = ResourceName::fsCreate("fixture-resource-id".into());
        let identityPeer = OwnershipIdentity::fidentityRecordOwnership(
            LeaseIdentity::fidentityCreateLease(S_NO_PRIOR_OWNER.into()),
            LeaseIdentity::fidentityCreateLease("peer-lease".into()),
            tTarget.1.clone(),
            BrowserSessionIdentity::fidentityCreateSession("peer-browser".into()),
        );
        dictRegistry.fnRecordAdoptedOwner(sPeerName.clone(),
            ResourceId::fidentityCreateId("fixture-owner".into()), identityPeer, None).unwrap();
        dictRegistry.fnRecordLiveTerminal(sPeerName, sTerminal.clone());
        assert!(recordOwner.fnRequireNoLiveTerminalForTransfer(&dictRegistry, &tTarget).is_ok());
        dictRegistry.fnRecordLiveTerminal(tTarget.0.clone(), PythonString::fsCreateFromUnicode("registered-terminal-other"));
        let lockProject = Arc::new(Mutex::new(recordOwner));
        let lockRegistry = Mutex::new(dictRegistry);
        let recordFirst = CanonicalJournalOwner::foptionalrecordReadTransferJournalBlocker(
            &lockProject, &lockRegistry, &tTarget, BTreeSet::new
        ).await.unwrap().unwrap();
        assert_eq!(recordFirst.fidentityBorrowOperation().fsBorrowOperationId(), &sExec);
        let recordSecond = CanonicalJournalOwner::foptionalrecordReadTransferJournalBlocker(
            &lockProject, &lockRegistry, &tTarget, || BTreeSet::from([sExec.clone()])
        ).await.unwrap().unwrap();
        assert_eq!(recordSecond.fidentityBorrowOperation().fsBorrowOperationId(), &sTerminal);
        lockRegistry.lock().await.fnRecordLiveTerminal(tTarget.0.clone(), sTerminal.clone());
        assert!(CanonicalJournalOwner::foptionalrecordReadTransferJournalBlocker(
            &lockProject, &lockRegistry, &tTarget,
            || BTreeSet::from([sExec.clone()])
        ).await.unwrap().is_none());
        assert_eq!(fs::read(&pathJournal).unwrap(), baBefore);
        fnRequireCanonicalBusy(&recordFixture);
        let recordOwner = Arc::into_inner(lockProject).unwrap().into_inner();
        let mut recordSession = recordOwner.frecordTakeCurrentSession(&lockRegistry.into_inner()).unwrap();
        recordSession.frecordSettleOperation(&sExec).unwrap();
        recordSession.frecordSettleOperation(&sTerminal).unwrap();
        recordSession.frecordIntoLease().fnRelease().unwrap();
        recordFixture.frecordAcquire().unwrap().fnRelease().unwrap();
        recordFixture.fnRemove();
    }

    #[test]
    fn fnVetoTransferWithoutAJournalAfterTheTerminalSocketDisconnects() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = CanonicalJournalOwner::frecordAdoptCurrentSession(
            frecordCreateSession(&recordFixture), &mut dictRegistry, fidentityCreateOwner(), None).unwrap();
        let tTarget = ftIssueFixtureTransferTarget(&dictRegistry);
        let recordOwnership = recordOwner.frecordBorrowOwnership();
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession("literal-browser-distinct".into());
        let identityLease = LeaseIdentity::fidentityCreateLease("literal-lease-distinct".into());
        let recordConnection = dictRegistry.frecordOpenBrowserConnection(
            recordOwnership, &identityBrowser, &identityLease, BrowserLane::Terminal).unwrap();
        assert!(recordOwner.fnRequireNoLiveTerminalForTransfer(&dictRegistry, &tTarget).is_ok());
        let sOperationId = PythonString::fsCreateFromUnicode("live-without-journal");
        dictRegistry.fnRecordLiveTerminal(tTarget.0.clone(), sOperationId.clone());
        assert!(dictRegistry.fnRecordBrowserDisconnect(recordConnection).is_ok());
        assert_eq!(dictRegistry.frecordReadBrowserActivity(recordOwnership).unwrap().iLiveConnectionCount, 0);
        assert!(matches!(recordOwner.fnRequireNoLiveTerminalForTransfer(&dictRegistry, &tTarget),
            Err(JournalOwnerError::LiveTerminalRecords)));
        assert_eq!(dictRegistry.foptionalsetBorrowLiveTerminalIds(&tTarget.0), Some(&BTreeSet::from([sOperationId])));
        assert_eq!(dictRegistry.fbBrowserSessionOwnsLease(recordOwnership, &identityBrowser, &identityLease), Ok(true));
        let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
        assert_eq!(fs::symlink_metadata(&pathJournal).unwrap_err().kind(), std::io::ErrorKind::NotFound);
        fnRequireCanonicalBusy(&recordFixture);
        let recordSession = recordOwner.frecordTakeCurrentSession(&dictRegistry).unwrap();
        recordFixture.fnDisposeUncertainLease(recordSession.frecordIntoLease());
        recordFixture.fnRemove();
    }

    #[tokio::test]
    async fn fnRefuseInvalidTransferBindingsAndPoisonBeforeJournalObservation() {
        for bReplaceOwner in [false, true] {
            let recordFixture = JournalMutationFixture::frecordCreate();
            let (recordSession, _) = ftPrepareStartSession(&recordFixture);
            let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
            let recordOwner = CanonicalJournalOwner::frecordAdoptCurrentSession(
                recordSession, &mut dictRegistry, fidentityCreateOwner(), None).unwrap();
            let tTarget = ftIssueFixtureTransferTarget(&dictRegistry);
            dictRegistry.fnRecordLiveTerminal(tTarget.0.clone(), PythonString::fsCreateFromUnicode("observed-terminal"));
            let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
            let baBefore = fs::read(&pathJournal).unwrap();
            let recordOwnership = recordOwner.frecordBorrowOwnership().clone();
            let lockProject = Arc::new(Mutex::new(recordOwner));
            let mut lockRegistry = Mutex::new(dictRegistry);
            let fsetRejectUnexpectedExecRead = || panic!("journal cannot be classified on refusal");
            recordFixture.fnRevoke();
            let tWrongName = (ResourceName::fsCreate("fixture-resource-id".into()), tTarget.1.clone());
            assert!(matches!(CanonicalJournalOwner::foptionalrecordReadTransferJournalBlocker(
                &lockProject, &lockRegistry, &tWrongName, fsetRejectUnexpectedExecRead).await,
                Err(JournalOwnerError::Registry(OwnershipRegistryError::WrongResource))));

            if bReplaceOwner {
                let dictRegistry = lockRegistry.get_mut();
                let recordCurrent = dictRegistry.frecordReplaceAdoptedOwnership(
                    &recordOwnership, fidentityCreateOwner()).unwrap();
                assert_eq!(dictRegistry.foptionaliReadOwnerGeneration(&tTarget.0), Some(&tTarget.1));
                dictRegistry.fnRecordPoison(&recordCurrent, PythonString::fsCreateFromUnicode("")).unwrap();
                assert!(matches!(CanonicalJournalOwner::foptionalrecordReadTransferJournalBlocker(
                    &lockProject, &lockRegistry, &tTarget, fsetRejectUnexpectedExecRead).await,
                    Err(JournalOwnerError::Registry(OwnershipRegistryError::StaleOwnership))));
                assert!(matches!(lockProject.lock().await.fnRequireNoLiveTerminalForTransfer(
                    &*lockRegistry.lock().await, &tTarget),
                    Err(JournalOwnerError::Registry(OwnershipRegistryError::StaleOwnership))));
            } else {
                assert!(matches!(CanonicalJournalOwner::foptionalrecordReadTransferJournalBlocker(
                    &lockProject, &lockRegistry, &tTarget, fsetRejectUnexpectedExecRead).await,
                    Err(JournalOwnerError::Journal(JournalSessionError::Admission(errorResource)))
                    if errorResource.optionalerrorRefusal == Some(JournalResourceRefusal::StaleAdmission)));
                lockRegistry.get_mut().fnRecordPoison(&recordOwnership, PythonString::fsCreateFromUnicode("")).unwrap();
                let tWrongGeneration = (tTarget.0.clone(),
                    LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal("8").unwrap()));
                assert!(matches!(CanonicalJournalOwner::foptionalrecordReadTransferJournalBlocker(
                    &lockProject, &lockRegistry, &tWrongGeneration, fsetRejectUnexpectedExecRead).await,
                    Err(JournalOwnerError::Registry(OwnershipRegistryError::StaleOwnership))));
                assert!(matches!(CanonicalJournalOwner::foptionalrecordReadTransferJournalBlocker(
                    &lockProject, &lockRegistry, &tTarget, fsetRejectUnexpectedExecRead).await,
                    Err(JournalOwnerError::Registry(OwnershipRegistryError::Poisoned))));
                assert!(matches!(lockProject.lock().await.fnRequireNoLiveTerminalForTransfer(
                    &*lockRegistry.lock().await, &tTarget),
                    Err(JournalOwnerError::Registry(OwnershipRegistryError::Poisoned))));
            }
            assert_eq!(fs::read(&pathJournal).unwrap(), baBefore);
            let recordOwner = Arc::into_inner(lockProject).unwrap().into_inner();
            let errorFailure = recordOwner.frecordTakeCurrentSession(&lockRegistry.into_inner()).err().unwrap();
            recordFixture.fnDisposeUncertainLease(errorFailure.frecordRecoverSession().frecordIntoLease());
            recordFixture.fnRemove();
        }
    }

    fn ftIssueCanonicalStartFixture(
        recordFixture: &JournalMutationFixture, bSibling: bool,
    ) -> (RuntimeOwnershipRegistry, CanonicalJournalOwner, Arc<StartReservation>, ReservedStartTask) {
        let (mut dictRegistry, recordOwner, recordReservation, recordTask) =
            ftPrepareLabeledStartFixture(recordFixture, bSibling);
        let identityLease = LeaseIdentity::fidentityCreateLease("literal-lease-distinct".into());
        BrowserBootstrapEngine::frecordCreate().fnRegisterAdmittedStart(
            &mut dictRegistry, &recordOwner, &recordReservation, &recordTask, &identityLease).unwrap();
        (dictRegistry, recordOwner, recordReservation, recordTask)
    }

    fn ftPrepareLabeledStartFixture(
        recordFixture: &JournalMutationFixture, bSibling: bool,
    ) -> (RuntimeOwnershipRegistry, CanonicalJournalOwner, Arc<StartReservation>, ReservedStartTask) {
        let (mut recordSession, identityOperation) = ftPrepareStartSession(recordFixture);
        if bSibling {
            recordSession.ftPrepareOperation(
                PythonString::fsCreateFromUnicode("fixture-sibling"), KnownOperationKind::Exec,
                PythonString::fsCreateFromUnicode("fixture-output"),
                PythonString::fsCreateFromUnicode("2001-02-03T04:05:07+00:00")).unwrap();
        }
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let (recordOwner, recordReservation) = CanonicalJournalOwner::ftAdoptCurrentStart(
            recordSession, &mut dictRegistry, fidentityCreateOwner(), &identityOperation).unwrap();
        let recordTask = ReservedStartTask::frecordIssue(
            &mut dictRegistry, recordOwner.frecordBorrowOwnership(), Arc::clone(&recordReservation)).unwrap();
        (dictRegistry, recordOwner, recordReservation, recordTask)
    }

    fn frecordObserveStartFixture<'a>(
        recordTask: &ReservedStartTask, recordReservation: &'a Arc<StartReservation>,
        optionalsaLookup: Option<&'a [&'a str]>, optionalsaRecheck: Option<&[&str]>,
    ) -> ReservationDaemonObservation<'a> {
        let mut recordDaemon = ReservationDaemonObservation::frecordCapture(recordTask, recordReservation, optionalsaLookup).unwrap();
        recordDaemon.fnRecordRecheck(recordTask, recordReservation, optionalsaRecheck).unwrap();
        recordDaemon
    }

    fn fnDisposeCanonicalStartFixture(recordFixture: JournalMutationFixture, mut recordOwner: CanonicalJournalOwner) {
        let recordSession = recordOwner.optionalrecordSession.take().unwrap();
        recordFixture.fnDisposeUncertainLease(recordSession.frecordIntoLease());
        recordFixture.fnRemove();
    }

    async fn fiLaunchCanonicalStartFixture(
        recordTask: &mut ReservedStartTask, recordReservation: &Arc<StartReservation>, pathReady: &Path,
    ) -> u32 {
        let mut processCommand = Command::new("/bin/sh");
        processCommand.args(["-c", "printf '%s\\n' \"$$\" > \"$1\"; exec /bin/sleep 12", "fixture-child"]).arg(pathReady);
        recordTask.fnLaunchChild(recordReservation, processCommand, Vec::new(),
            OwnedChildCaptureLimits { iMaximumInputBytes: 0, iMaximumStdoutBytes: 64, iMaximumStderrBytes: 64 },
            OwnedChildTiming { optionalrecordExecutionDeadline: None,
                recordTerminateGrace: Duration::from_secs(1), recordFinalWaitGrace: Duration::from_secs(3),
                recordPipeDrainGrace: Duration::from_secs(1) }).unwrap();
        let resultReady = tokio::time::timeout(Duration::from_secs(4), async {
            loop {
                if let Ok(sReady) = tokio::fs::read_to_string(pathReady).await {
                    if let Some(iPid) = sReady.strip_suffix('\n').and_then(|sPid| sPid.parse::<u32>().ok()) {
                        return iPid;
                    }
                }
                tokio::time::sleep(Duration::from_millis(10)).await;
            }
        }).await;
        if resultReady.is_err() {
            recordTask.fnRequestCancel(recordReservation).unwrap();
            let _ = tokio::time::timeout(Duration::from_secs(6),
                recordTask.frecordSuperviseCurrent(recordReservation)).await;
        }
        resultReady.expect("real child must report its own PID before cancellation")
    }

    #[test]
    fn fnKeepAdmissionHeldThroughStartRegistrationAndRejectChangedHolderBytes() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let (mut dictRegistry, recordOwner, recordReservation, recordTask) =
            ftPrepareLabeledStartFixture(&recordFixture, false);
        let identityLease = LeaseIdentity::fidentityCreateLease("literal-lease-distinct".into());
        assert!(!recordFixture.fbIsAdmissionHeld());
        recordOwner.fgenericWithCurrentStartAdmission(|| assert!(recordFixture.fbIsAdmissionHeld())).unwrap();
        assert!(!recordFixture.fbIsAdmissionHeld());
        let pathLock = recordFixture.pathControl.join("locks/fixture-owner.lock");
        fs::write(&pathLock, b"different actual holder bytes").unwrap();
        assert!(matches!(BrowserBootstrapEngine::frecordCreate().fnRegisterAdmittedStart(
            &mut dictRegistry, &recordOwner, &recordReservation, &recordTask, &identityLease),
            Err(JournalOwnerError::Resource(errorAdmission))
                if errorAdmission.optionalerrorRefusal == Some(JournalResourceRefusal::HolderChanged)));
        assert!(dictRegistry.fsetReadNamesWithLiveDurableTasks().is_empty());
        fnRequirePhysicalClaimLockHeld(&recordFixture);
        fnDisposeCanonicalStartFixture(recordFixture, recordOwner);
    }

    #[test]
    fn fnRejectStartRegistrationAfterRevocationWithoutOccupyingTheSlot() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let (mut dictRegistry, recordOwner, recordReservation, recordTask) =
            ftPrepareLabeledStartFixture(&recordFixture, false);
        let recordSnapshot = recordOwner.frecordBorrowOwnership();
        let identityLease = LeaseIdentity::fidentityCreateLease("literal-lease-distinct".into());
        let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
        let baBefore = fs::read(&pathJournal).unwrap();
        recordFixture.fnRevoke();
        assert!(matches!(BrowserBootstrapEngine::frecordCreate().fnRegisterAdmittedStart(
            &mut dictRegistry, &recordOwner, &recordReservation, &recordTask, &identityLease),
            Err(JournalOwnerError::Resource(errorAdmission))
                if errorAdmission.optionalerrorRefusal == Some(JournalResourceRefusal::StaleAdmission)));
        assert_eq!(dictRegistry.fbHasLiveDurableTask(recordSnapshot), Ok(false));
        assert_eq!(dictRegistry.fnRequireCurrentStartReservation(recordSnapshot, &recordReservation), Ok(()));
        assert_eq!(fs::read(&pathJournal).unwrap(), baBefore);
        fnRequirePhysicalClaimLockHeld(&recordFixture);
        fnDisposeCanonicalStartFixture(recordFixture, recordOwner);
    }

    #[test]
    fn fnKeepThePipelineMemberWhenAnIssuedStartCannotRegister() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let recordFixture = JournalMutationFixture::frecordCreate();
        let (mut dictRegistry, mut recordOwner, recordReservation, mut recordTask) =
            ftPrepareLabeledStartFixture(&recordFixture, false);
        let recordSnapshot = recordOwner.frecordBorrowOwnership().clone();
        let identityLease = LeaseIdentity::fidentityCreateLease("literal-lease-distinct".into());
        let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
        let baBefore = fs::read(&pathJournal).unwrap();
        let recordMember = recordEngine.frecordRegisterAdmittedDurableMember(
            &mut dictRegistry, &recordSnapshot, "pipeline-id".into(), DurableWork::Other("a pipeline run".into(), "pipeline", "first")).unwrap();
        assert!(matches!(recordEngine.fnRegisterAdmittedStart(
            &mut dictRegistry, &recordOwner, &recordReservation, &recordTask, &identityLease),
            Err(JournalOwnerError::Registry(OwnershipRegistryError::DurableTaskBusy { sTaskId, sOperation }))
                if sTaskId == "pipeline-id" && sOperation == "a pipeline run"));
        assert!(matches!(recordOwner.frecordPromoteStartJournal(&dictRegistry, &recordReservation, &recordTask,
            &identityLease, PythonString::fsCreateFromUnicode("2001-02-03T04:05:08+00:00")),
            Err(JournalOwnerError::StartNotRegistered)));
        assert_eq!(fs::read(&pathJournal).unwrap(), baBefore);
        recordTask.fnRequestCancel(&recordReservation).unwrap();
        let recordDaemon = frecordObserveStartFixture(&recordTask, &recordReservation, Some(&[]), Some(&[]));
        let recordSettled = recordEngine.frecordSettleCanonicalFailedStart(&mut dictRegistry, &mut recordOwner,
            &recordReservation, &recordTask, &identityLease, recordDaemon, (StartFailure::Cancelled, DockerRuntime::Unknown)).unwrap();
        assert_eq!(recordSettled.optionalresultOwnership, Some(Ok((true, false))));
        assert!(recordSettled.resultJournal.unwrap().bDeletionAttempted);
        assert!(!pathJournal.exists());
        assert_eq!(dictRegistry.foptionaltReadStartResult(&recordReservation), Some((StartResultState::Failed, false)));
        let recordPeer = recordEngine.frecordRegisterAdmittedDurableMember(
            &mut dictRegistry, &recordSnapshot, "proposal".into(), DurableWork::Other("a pipeline run".into(), "pipeline", "second")).unwrap();
        assert_eq!(recordPeer.fsBorrowTaskId(), "pipeline-id");
        assert!(dictRegistry.fbFinishDurableTaskMember(&recordPeer));
        assert!(dictRegistry.fbFinishDurableTaskMember(&recordMember));
        fnRequirePhysicalClaimLockHeld(&recordFixture);
        fnDisposeCanonicalStartFixture(recordFixture, recordOwner);
    }

    #[tokio::test]
    async fn fnRefuseASecondDurableOperationWhileARegisteredStartHasCustody() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let recordFixture = JournalMutationFixture::frecordCreate();
        let (mut dictRegistry, recordOwner, recordReservation, recordTask) =
            ftPrepareLabeledStartFixture(&recordFixture, false);
        let identityLease = LeaseIdentity::fidentityCreateLease("literal-lease-distinct".into());
        let recordSnapshot = recordOwner.frecordBorrowOwnership();
        let sGate = recordEngine.fsCloseAdmissions(None).unwrap();
        assert!(matches!(recordEngine.fnRegisterAdmittedStart(
            &mut dictRegistry, &recordOwner, &recordReservation, &recordTask, &identityLease),
            Err(JournalOwnerError::BrowserClaim(BrowserConnectionError::QuitAdmissionsClosed))));
        recordEngine.fnReopenAdmissions(&sGate).unwrap();
        let identityForeign = LeaseIdentity::fidentityCreateLease("other-lease".into());
        assert!(matches!(recordEngine.fnRegisterAdmittedStart(
            &mut dictRegistry, &recordOwner, &recordReservation, &recordTask, &identityForeign),
            Err(JournalOwnerError::Registry(OwnershipRegistryError::ForeignLease))));
        assert_eq!(dictRegistry.fbHasLiveDurableTask(recordSnapshot), Ok(false));
        recordEngine.fnRegisterAdmittedStart(
            &mut dictRegistry, &recordOwner, &recordReservation, &recordTask, &identityLease).unwrap();
        let sLabel = recordTask.fsBorrowReservationLabel(&recordReservation).unwrap();
        assert!(matches!(recordEngine.frecordRegisterAdmittedDurableMember(
            &mut dictRegistry, recordSnapshot, "pipeline-id".into(), DurableWork::Other("a pipeline run".into(), "pipeline", "first")),
            Err(BrowserConnectionError::Owner(OwnershipRegistryError::DurableTaskBusy { sTaskId, sOperation }))
                if sOperation == "the container start" && sTaskId.len() == 32 && sTaskId != sLabel));
        let lockRegistry = Mutex::new(dictRegistry);
        assert_eq!(recordEngine.fsetDrainMutationSupervisors(&lockRegistry, Duration::ZERO).await.unwrap(),
            BTreeSet::from([recordSnapshot.fsBorrowResourceName().clone()]));
        fnRequirePhysicalClaimLockHeld(&recordFixture);
        fnDisposeCanonicalStartFixture(recordFixture, recordOwner);
    }

    #[tokio::test]
    async fn fnRefuseShutdownAndRetroactiveStartRegistrationBeforePublishingTheHolder() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let (mut dictRegistry, recordOwner, recordReservation, mut recordTask) =
            ftPrepareLabeledStartFixture(&recordFixture, false);
        let identityLease = LeaseIdentity::fidentityCreateLease("literal-lease-distinct".into());
        let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
        let baBefore = fs::read(&pathJournal).unwrap();
        let recordClosed = BrowserBootstrapEngine::frecordCreate();
        recordClosed.fnClose().unwrap();
        assert!(matches!(recordClosed.fnRegisterAdmittedStart(
            &mut dictRegistry, &recordOwner, &recordReservation, &recordTask, &identityLease),
            Err(JournalOwnerError::BrowserClaim(BrowserConnectionError::ShuttingDown))));
        let recordDrained = BrowserBootstrapEngine::frecordCreate();
        let mut lockRegistry = Mutex::new(dictRegistry);
        assert!(recordDrained.fsetDrainMutationSupervisors(&lockRegistry, Duration::ZERO).await.unwrap().is_empty());
        assert!(matches!(recordDrained.fnRegisterAdmittedStart(
            lockRegistry.get_mut(), &recordOwner, &recordReservation, &recordTask, &identityLease),
            Err(JournalOwnerError::BrowserClaim(BrowserConnectionError::ShuttingDown))));
        recordTask.fnLaunchChild(&recordReservation, Command::new("/bin/true"), Vec::new(),
            OwnedChildCaptureLimits { iMaximumInputBytes: 0, iMaximumStdoutBytes: 64, iMaximumStderrBytes: 64 },
            frecordCreateFixtureTiming()).unwrap();
        let recordReceipt = recordTask.frecordSuperviseCurrent(&recordReservation).await.unwrap();
        assert!(recordReceipt.optionalprocessExit.is_some_and(|processExit| processExit.success()));
        assert!(matches!(BrowserBootstrapEngine::frecordCreate().fnRegisterAdmittedStart(
            lockRegistry.get_mut(), &recordOwner, &recordReservation, &recordTask, &identityLease),
            Err(JournalOwnerError::StartTask(OwnedChildRefusal::StartAlreadyLaunched))));
        assert!(lockRegistry.get_mut().fsetReadNamesWithLiveDurableTasks().is_empty());
        assert_eq!(fs::read(&pathJournal).unwrap(), baBefore);
        fnRequirePhysicalClaimLockHeld(&recordFixture);
        fnDisposeCanonicalStartFixture(recordFixture, recordOwner);
    }

    #[tokio::test]
    async fn fnKeepTheQuarantinedStartLiveOnlyUntilItsDirectWorkerFinishes() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let recordFixture = JournalMutationFixture::frecordCreate();
        let (mut dictRegistry, mut recordOwner, recordReservation, mut recordTask) =
            ftIssueCanonicalStartFixture(&recordFixture, false);
        let recordSnapshot = recordOwner.frecordBorrowOwnership().clone();
        let identityLease = LeaseIdentity::fidentityCreateLease("literal-lease-distinct".into());
        recordOwner.frecordPromoteStartJournal(&dictRegistry, &recordReservation, &recordTask, &identityLease,
            PythonString::fsCreateFromUnicode("2001-02-03T04:05:08+00:00")).unwrap();
        let recordObservation = dictRegistry.frecordCaptureStartCancelObservation(&recordSnapshot, &recordReservation).unwrap();
        let pathReady = recordFixture.pathControl.join("fixture-start.ready");
        let iChild = fiLaunchCanonicalStartFixture(&mut recordTask, &recordReservation, &pathReady).await;
        recordTask.fnRequestCancel(&recordReservation).unwrap();
        let recordEarly = frecordObserveStartFixture(&recordTask, &recordReservation, Some(&[]), Some(&[]));
        let resultEarly = recordEngine.frecordSettleCanonicalFailedStart(&mut dictRegistry, &mut recordOwner,
            &recordReservation, &recordTask, &identityLease, recordEarly, (StartFailure::Cancelled, DockerRuntime::Unknown));
        let resultLive = dictRegistry.fbHasLiveDurableTask(&recordSnapshot);
        let recordEarlyOutcome = recordObservation.frecordReadOutcome();
        let recordExit = tokio::time::timeout(Duration::from_secs(7),
            recordTask.frecordSuperviseCurrent(&recordReservation)).await.unwrap().unwrap();
        assert_eq!(recordExit.iSpawnedPid, iChild);
        assert_eq!(resultEarly.unwrap().optionalresultOwnership, Some(Ok((true, false))));
        assert_eq!(resultLive, Ok(true));
        let recordUndrained = StartCancelOutcome {
            recordState: StartResultState::Failed, bQuarantined: true, bSettled: false,
        };
        assert_eq!(recordEarlyOutcome, recordUndrained);
        assert_eq!(recordObservation.frecordReadOutcome(), recordUndrained);
        let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
        let baQuarantined = fs::read(&pathJournal).unwrap();
        let jsonActual: serde_json::Value = serde_json::from_slice(&baQuarantined).unwrap();
        assert_eq!(jsonActual["dictOperations"]["fixture-start"]["sState"], "NEEDS_RECONCILIATION");

        let mut listWaiters = Vec::new();
        for _ in 0..2 {
            let recordWaiting = Arc::clone(&recordObservation);
            let (recordReady, recordRegistered) = oneshot::channel();
            listWaiters.push(tokio::spawn(async move {
                let mut futureWait = Box::pin(recordWaiting.fnAwaitSettlement());
                assert!(futures_util::poll!(&mut futureWait).is_pending());
                recordReady.send(()).unwrap();
                futureWait.await;
                recordWaiting.frecordReadOutcome()
            }));
            recordRegistered.await.unwrap();
        }
        let recordLate = frecordObserveStartFixture(&recordTask, &recordReservation, None, None);
        assert_eq!(recordEngine.ftSettleBrowserFailedStart(&mut dictRegistry, &recordSnapshot,
            &recordReservation, &recordTask, &identityLease, recordLate, false), Ok((false, false)));
        for taskWait in listWaiters {
            let resultWake = tokio::time::timeout(Duration::from_secs(2), taskWait).await;
            assert!(matches!(resultWake, Ok(Ok(recordOutcome)) if recordOutcome == recordObservation.frecordReadOutcome()));
        }
        assert_eq!(dictRegistry.fbHasLiveDurableTask(&recordSnapshot), Ok(false));
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordSnapshot), Ok(true));
        assert_eq!(recordObservation.frecordReadOutcome(), StartCancelOutcome { bSettled: true, ..recordUndrained });
        assert_eq!(dictRegistry.foptionaltReadStartResult(&recordReservation), Some((StartResultState::Failed, true)));
        assert_eq!(fs::read(&pathJournal).unwrap(), baQuarantined);
        fnRequirePhysicalClaimLockHeld(&recordFixture);
        fnDisposeCanonicalStartFixture(recordFixture, recordOwner);
    }

    fn ftAdoptSupervisedStartFixture(
        recordFixture: &JournalMutationFixture, dictRegistry: &mut RuntimeOwnershipRegistry,
        recordEngine: &BrowserBootstrapEngine, recordIssued: &BootstrapIssuedSession, identityLease: &LeaseIdentity,
    ) -> (CanonicalJournalOwner, Arc<StartReservation>, ReservedStartTask) {
        let (recordSession, identityOperation) = ftPrepareStartSession(recordFixture);
        let identityOwner = OwnershipIdentity::fidentityRecordOwnership(
            LeaseIdentity::fidentityCreateLease(S_NO_PRIOR_OWNER.into()), identityLease.clone(),
            LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal("7").unwrap()),
            BrowserSessionIdentity::fidentityCreateSession(recordIssued.fsBorrowSessionId().into()),
        );
        let (recordOwner, recordReservation) = CanonicalJournalOwner::ftAdoptCurrentStart(
            recordSession, dictRegistry, identityOwner, &identityOperation).unwrap();
        let recordTask = recordEngine.frecordIssueBrowserStartTask(dictRegistry, recordOwner.frecordBorrowOwnership(),
            recordIssued.fsBorrowCredential(), Arc::clone(&recordReservation)).unwrap();
        (recordOwner, recordReservation, recordTask)
    }

    fn fnSettleSupervisedStartFixture(
        recordEngine: &BrowserBootstrapEngine, dictRegistry: &mut RuntimeOwnershipRegistry,
        recordOwner: &mut CanonicalJournalOwner, recordReservation: &Arc<StartReservation>,
        recordTask: &ReservedStartTask, identityLease: &LeaseIdentity, saFound: &[&str],
    ) {
        let recordDaemon = frecordObserveStartFixture(recordTask, recordReservation, Some(saFound), Some(&[]));
        let recordSettlement = recordEngine.frecordSettleCanonicalFailedStart(
            dictRegistry, recordOwner, recordReservation, recordTask, identityLease, recordDaemon, (StartFailure::Cancelled, DockerRuntime::Unknown)).unwrap();
        assert!(recordSettlement.resultJournal.is_ok());
        assert_eq!(recordSettlement.optionalresultOwnership, Some(Ok((true, true))));
    }

    #[tokio::test]
    async fn fnRestrictJournalCancellationToTheAuthorizedStartAndRetainTheMarkOnError() {
        for sCase in ["current", "changed-label", "changed-container", "prepared"] {
            let recordEngine = BrowserBootstrapEngine::frecordCreate();
            let recordIssued = frecordRedeemClaimFixture(&recordEngine);
            let recordOther = frecordRedeemClaimFixture(&recordEngine);
            let identityLease = LeaseIdentity::fidentityCreateLease("journal-cancel-lease".into());
            let recordFixture = JournalMutationFixture::frecordCreate();
            let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
            let (mut recordOwner, recordStart, mut recordTask) = ftAdoptSupervisedStartFixture(
                &recordFixture, &mut dictRegistry, &recordEngine, &recordIssued, &identityLease);
            recordEngine.fnRegisterAdmittedStart(&mut dictRegistry, &recordOwner, &recordStart, &recordTask, &identityLease).unwrap();
            recordOwner.optionalrecordSession.as_mut().unwrap().ftPrepareOperation(
                PythonString::fsCreateFromUnicode("other-operation"), KnownOperationKind::Exec,
                PythonString::fsCreateFromUnicode("unrelated-output"),
                PythonString::fsCreateFromUnicode("2001-02-03T04:05:07+00:00")).unwrap();
            if sCase != "prepared" {
                fnObserveSuccessfulCanonicalCreateFixture(&mut recordOwner, &dictRegistry, &recordStart, &mut recordTask,
                    &identityLease, &"abc9".repeat(16)).await;
                recordOwner.frecordAmendCreatedContainerId(&dictRegistry, &recordStart, &mut recordTask, &identityLease).unwrap();
            }
            let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
            let mut jsonExpected: serde_json::Value = serde_json::from_slice(&fs::read(&pathJournal).unwrap()).unwrap();
            if sCase.starts_with("changed-") {
                let jsonStart = &mut jsonExpected["dictOperations"]["fixture-start"];
                if sCase == "changed-label" {
                    jsonStart["sReservationLabel"] = serde_json::json!("other-label");
                } else {
                    jsonStart["sDockerContainerId"] = serde_json::json!("fd31".repeat(16));
                }
                fs::write(&pathJournal, serde_json::to_vec(&jsonExpected).unwrap()).unwrap();
            }
            let baBefore = fs::read(&pathJournal).unwrap();
            let sLabel = recordTask.fsBorrowReservationLabel(&recordStart).unwrap();
            let sCredential = recordIssued.fsBorrowCredential();
            let mut ftCancel = |sCaller: &str, sRequested: &str| recordOwner.ftMarkAndJournalBrowserStartCancel(
                &recordEngine, &dictRegistry, &recordStart, recordTask.frecordBorrowControl(),
                &identityLease, sCaller, Some(sRequested));
            assert_eq!(ftCancel(recordOther.fsBorrowCredential(), sLabel).err(), Some(BrowserConnectionError::ForeignStartSession));
            assert_eq!(ftCancel(sCredential, "stale").err(), Some(BrowserConnectionError::StaleStartLabel));
            assert_eq!(recordTask.ftReadCancelledDirectSettlement(&recordStart), Err(OwnedChildRefusal::StartAdmissionOpen));
            assert_eq!(fs::read(&pathJournal).unwrap(), baBefore);
            let (recordWait, resultJournal) = ftCancel(sCredential, sLabel).unwrap();
            assert_eq!(recordWait.frecordAwaitOutcome(Duration::ZERO).await.sReservationLabel, sLabel);
            assert_eq!(recordTask.ftReadCancelledDirectSettlement(&recordStart), Ok((true, false)));
            match sCase {
                "current" => {
                    assert!(resultJournal.unwrap().bPublished);
                    jsonExpected["dictOperations"]["fixture-start"]["sState"] = serde_json::json!("CANCEL_REQUESTED");
                    let baCancelled = fs::read(&pathJournal).unwrap();
                    assert_eq!(serde_json::from_slice::<serde_json::Value>(&baCancelled).unwrap(), jsonExpected);
                    assert!(matches!(ftCancel(sCredential, sLabel).unwrap().1,
                        Err(JournalOwnerError::Journal(JournalSessionError::Decision(
                            JournalDecisionRefusal::NotInFlight { recordState: RecordState::CancelRequested, .. })))));
                    assert_eq!(fs::read(&pathJournal).unwrap(), baCancelled);
                }
                "prepared" => assert!(matches!(resultJournal, Err(JournalOwnerError::StartNotPromoted))),
                "changed-label" => assert!(matches!(resultJournal, Err(JournalOwnerError::Journal(JournalSessionError::StartPromotionChanged)))),
                _ => assert!(matches!(resultJournal, Err(JournalOwnerError::Journal(JournalSessionError::StartAmendmentChanged)))),
            }
            if sCase != "current" { assert_eq!(fs::read(&pathJournal).unwrap(), baBefore); }
            fnRequirePhysicalClaimLockHeld(&recordFixture);
            fnDisposeCanonicalStartFixture(recordFixture, recordOwner);
        }
    }

    #[test]
    fn fnKeepTheOnlyJournalWorkerFreeWhileTwoCancelWaitersAwaitSettlement() {
        frecordCreateSingleWorkerRuntime().block_on(async {
            let recordEngine = BrowserBootstrapEngine::frecordCreate();
            let recordIssued = frecordRedeemClaimFixture(&recordEngine);
            let identityLease = LeaseIdentity::fidentityCreateLease("settlement-worker-lease".into());
            let recordFixture = JournalMutationFixture::frecordCreate();
            let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
            let (mut recordOwner, recordStart, recordTask) = ftAdoptSupervisedStartFixture(
                &recordFixture, &mut dictRegistry, &recordEngine, &recordIssued, &identityLease);
            recordEngine.fnRegisterAdmittedStart(&mut dictRegistry, &recordOwner, &recordStart, &recordTask, &identityLease).unwrap();
            recordOwner.frecordPromoteStartJournal(&dictRegistry, &recordStart, &recordTask, &identityLease,
                PythonString::fsCreateFromUnicode("2001-02-03T04:05:08+00:00")).unwrap();
            let (recordWait, resultJournal) = recordOwner.ftMarkAndJournalBrowserStartCancel(
                &recordEngine, &dictRegistry, &recordStart, recordTask.frecordBorrowControl(),
                &identityLease, recordIssued.fsBorrowCredential(), None).unwrap();
            assert!(resultJournal.unwrap().bPublished);

            let (taskBlock, recordRelease) = ftOccupyJournalWorker().await;
            let mut futureFirst = Box::pin(recordWait.frecordAwaitOutcome(Duration::from_secs(5)));
            let mut futureSecond = Box::pin(recordWait.frecordAwaitOutcome(Duration::from_secs(5)));
            assert!(futures_util::poll!(&mut futureFirst).is_pending());
            assert!(futures_util::poll!(&mut futureSecond).is_pending());
            let mut taskSettle = tokio::task::spawn_blocking(move || {
                fnSettleSupervisedStartFixture(&recordEngine, &mut dictRegistry, &mut recordOwner, &recordStart,
                    &recordTask, &identityLease, &[]);
                recordOwner
            });
            recordRelease.send(()).unwrap();
            taskBlock.await.unwrap();
            let resultProgress = tokio::time::timeout(Duration::from_secs(2), &mut taskSettle).await;
            let bProgress = resultProgress.is_ok();
            let recordOwner = match resultProgress {
                Ok(resultOwner) => resultOwner.unwrap(),
                Err(_) => taskSettle.await.unwrap(),
            };
            fnDisposeCanonicalStartFixture(recordFixture, recordOwner);
            assert!(bProgress, "Cancel waits occupied the only journal worker needed for settlement");
            let recordFirst = futureFirst.await;
            assert!(recordFirst.bCancelled);
            assert_eq!(futureSecond.await, recordFirst);
        });
    }

    #[test]
    fn fnReachTheOriginalChildAfterAStartJournalWriteFailsEvenWithoutAReply() {
        for bDropReply in [false, true] {
            frecordCreateSingleWorkerRuntime().block_on(fnExerciseContendedCancelAfterStoreFailure(bDropReply));
        }
    }

    async fn fnExerciseContendedCancelAfterStoreFailure(bDropReply: bool) {
        let recordEngine = Arc::new(BrowserBootstrapEngine::frecordCreate());
        let recordIssued = frecordRedeemClaimFixture(&recordEngine);
        let identityLease = LeaseIdentity::fidentityCreateLease("blocked-write-lease".into());
        let recordFixture = JournalMutationFixture::frecordCreate();
        let pathReady = recordFixture.pathControl.join("cancel-write.ready");
        let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
        let lockRegistry = Arc::new(Mutex::new(RuntimeOwnershipRegistry::fdictCreateEmpty()));
        let mut dictRegistry = lockRegistry.lock().await;
        let (recordOwner, recordStart, recordTask) = ftAdoptSupervisedStartFixture(
            &recordFixture, &mut dictRegistry, &recordEngine, &recordIssued, &identityLease);
        let sLabel = recordTask.fsBorrowReservationLabel(&recordStart).unwrap().to_owned();
        let (recordReady, recordWaitReady) = oneshot::channel();
        let lockWorker = Arc::clone(&lockRegistry);
        let recordWorkerStart = Arc::clone(&recordStart);
        let identityWorkerLease = identityLease.clone();
        let (recordControl, recordReply) = recordEngine.ftSuperviseAdmittedStart(
            &mut dictRegistry, recordOwner, &recordStart, recordTask, &identityLease,
            move |mut recordOwner, mut recordTask| async move {
                recordOwner.frecordPromoteStartJournal(&*lockWorker.lock().await, &recordWorkerStart, &recordTask,
                    &identityWorkerLease, PythonString::fsCreateFromUnicode("2001-02-03T04:05:08+00:00")).unwrap();
                let iPid = fiLaunchCanonicalStartFixture(&mut recordTask, &recordWorkerStart, &pathReady).await;
                let lockProject = Arc::new(Mutex::new(recordOwner));
                let _ = recordReady.send(Arc::clone(&lockProject));
                let recordExit = recordTask.frecordSuperviseCurrent(&recordWorkerStart).await.unwrap();
                assert_eq!(recordExit.iSpawnedPid, iPid);
                assert!(recordExit.bCancelRequested && (recordExit.bTerminateSent || recordExit.bKillRequested));
                assert!(recordExit.optionalprocessExit.is_some());
                (lockProject, recordTask)
            }).unwrap_or_else(|(errorRegistration, _, _)| panic!("fixture Start refused: {errorRegistration:?}"));
        drop(dictRegistry);
        let lockProject = tokio::time::timeout(Duration::from_secs(7), recordWaitReady).await.unwrap().unwrap();
        let baBefore = fs::read(&pathJournal).unwrap();
        fs::create_dir(pathJournal.with_extension(format!("operationJournal.partialWrite.{}", std::process::id()))).unwrap();
        let (taskBlock, recordRelease) = ftOccupyJournalWorker().await;
        let lockHold = lockRegistry.lock().await;
        let taskCancel = CanonicalJournalOwner::ftaskRequestBrowserStartCancel(lockProject, Arc::clone(&lockRegistry),
            Arc::clone(&recordEngine), Arc::clone(&recordStart), recordControl, identityLease,
            recordIssued.fsBorrowCredential().to_owned(), Some(sLabel));
        let optionaltaskCancel = if bDropReply { drop(taskCancel); None } else { Some(taskCancel) };
        // The registry holder must be able to finish its own blocking work while Cancel queues.
        tokio::task::yield_now().await;
        let taskProgress = tokio::task::spawn_blocking(|| ());
        recordRelease.send(()).unwrap();
        taskBlock.await.unwrap();
        let bProgress = matches!(tokio::time::timeout(Duration::from_secs(2), taskProgress).await, Ok(Ok(())));
        drop(lockHold);
        let (lockProject, recordTask) = tokio::time::timeout(Duration::from_secs(7), recordReply).await.unwrap().unwrap();
        if let Some(taskCancel) = optionaltaskCancel {
            let recordCancel = taskCancel.await.unwrap().unwrap();
            assert!(matches!(recordCancel.resultJournal,
                Err(JournalOwnerError::Journal(JournalSessionError::Store(JournalStoreError::Io(_))))));
            assert_eq!(recordCancel.resultChildRequest, Ok(()));
            let recordReport = recordCancel.recordWait.frecordAwaitOutcome(Duration::ZERO).await;
            assert!(!recordReport.recordOutcome.bSettled && !recordReport.bCancelled);
        }
        assert_eq!(recordTask.ftReadCancelledDirectSettlement(&recordStart), Ok((true, true)));
        assert_eq!(fs::read(&pathJournal).unwrap(), baBefore);
        fnRequirePhysicalClaimLockHeld(&recordFixture);
        fnDisposeCanonicalStartFixture(recordFixture, Arc::try_unwrap(lockProject).unwrap().into_inner());
        assert!(bProgress, "Cancel occupied the only blocking worker while waiting for the registry");
    }

    async fn fnRequireStartRetryConflict(
        sName: &ResourceName, recordRetry: vaibify_runtime::ownershipRegistry::StartRetryObservation, sMessage: &str,
    ) {
        use crate::nativeBootstrapHttp::{fnRequireStartPostReply, foptionalrecordBuildStartRetryResponse};
        let sTarget = sName.clone();
        fnRequireStartPostReply("", move || foptionalrecordBuildStartRetryResponse(&sTarget, &recordRetry).unwrap(),
            "fixture-owner", 409, serde_json::json!({
                "sName": "fixture-owner", "sMessage": sMessage, "detail": {"sMessage": sMessage},
            })).await;
    }

    #[tokio::test]
    async fn fnNotifyStartExpiryBeforeALateWorkerReturnsWithoutSettlingOrReleasingIt() {
        let recordEngine = Arc::new(BrowserBootstrapEngine::frecordCreate());
        let recordIssued = frecordRedeemClaimFixture(&recordEngine);
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let identityLease = LeaseIdentity::fidentityCreateLease("ceiling-lease".into());
        let (recordOwner, recordStart, recordTask) = ftAdoptSupervisedStartFixture(
            &recordFixture, &mut dictRegistry, &recordEngine, &recordIssued, &identityLease);
        let recordSnapshot = recordOwner.frecordBorrowOwnership().clone();
        let recordWorkerStart = Arc::clone(&recordStart);
        let (recordExpired, recordNotification) = oneshot::channel();
        let (recordResume, recordWait) = oneshot::channel();
        let (recordReturned, recordObserve) = oneshot::channel();
        let (recordControl, recordReply) = recordEngine.ftSuperviseAdmittedStart(
            &mut dictRegistry, recordOwner, &recordStart, recordTask, &identityLease,
            move |recordOwner, mut recordTask| async move {
                let recordResult = recordTask.frecordRunStartWithCeiling(
                    &recordWorkerStart, Duration::from_millis(80), recordExpired, async |_| {
                        recordWorkerStart.fnRecordStartProgress(StartProgress::Creating);
                        recordWait.await.unwrap();
                        ("late fixture result", tokio::time::Instant::now())
                    }).await.unwrap();
                assert!(matches!(recordResult, crate::ownedChild::StartLaunchOutcome::Expired {
                    resultRequest: Ok(()), optionalgenericLateResult: Some("late fixture result"),
                }));
                assert!(recordReturned.send((recordOwner, recordTask)).is_ok());
            }).unwrap_or_else(|(errorRegistration, _, _)| panic!("fixture registration refused: {errorRegistration:?}"));
        drop(recordReply);
        let mut recordDone = recordControl.foptionalrecordCloneCompletion().unwrap();
        assert_eq!(tokio::time::timeout(Duration::from_secs(4), recordNotification).await.unwrap().unwrap(), Ok(()));
        assert_eq!(recordStart.ftReadHeartbeat().0, StartProgress::Creating);
        assert!(!*recordDone.borrow());
        assert_eq!(dictRegistry.foptionaltReadStartResult(&recordStart), Some((StartResultState::Pending, false)));
        assert_eq!(dictRegistry.fbHasLiveDurableTask(&recordSnapshot), Ok(true));
        fnRequireCanonicalBusy(&recordFixture);
        recordResume.send(()).unwrap();
        let (mut recordOwner, recordTask) = tokio::time::timeout(Duration::from_secs(4), recordObserve).await.unwrap().unwrap();
        tokio::time::timeout(Duration::from_secs(4), recordDone.changed()).await.unwrap().unwrap();
        assert!(*recordDone.borrow());
        assert_eq!(recordTask.ftReadCancelledDirectSettlement(&recordStart), Ok((true, false)));
        assert_eq!(dictRegistry.foptionaltReadStartResult(&recordStart), Some((StartResultState::Pending, false)));
        assert_eq!(dictRegistry.fbHasLiveDurableTask(&recordSnapshot), Ok(true));
        fnRequireCanonicalBusy(&recordFixture);
        let recordDaemon = frecordObserveStartFixture(&recordTask, &recordStart, Some(&[]), Some(&[]));
        let recordFailure = StartFailure::Launch { sDisplayMessage: "fixture launch timed out", sExceptionName: "RuntimeError" };
        let recordSettled = recordEngine.frecordSettleCanonicalFailedStart(&mut dictRegistry, &mut recordOwner,
            &recordStart, &recordTask, &identityLease, recordDaemon, (recordFailure, DockerRuntime::Unknown)).unwrap();
        assert_eq!(recordSettled.optionalresultOwnership, Some(Ok((true, true))));
        assert_eq!(dictRegistry.foptionaltReadStartResult(&recordStart), Some((StartResultState::Failed, false)));
        fnDisposeCanonicalStartFixture(recordFixture, recordOwner);
    }

    #[tokio::test]
    async fn fnReplyToStartRetriesUsingTheLiveReservationAndTheExactAcknowledgement() {
        use crate::nativeBootstrapHttp::{
            fnRequireStartPostReply, foptionalrecordBuildStartRetryResponse, foptionalrecordBuildSupervisedStartResponse,
        };
        use vaibify_runtime::ownershipRegistry::StartRetryObservation;

        let recordEngine = Arc::new(BrowserBootstrapEngine::frecordCreate());
        let recordIssued = frecordRedeemClaimFixture(&recordEngine);
        let recordPeer = frecordRedeemClaimFixture(&recordEngine);
        let sCredential = recordIssued.fsBorrowCredential();
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession(recordIssued.fsBorrowSessionId().into());
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let sName = ResourceName::fsCreate("fixture-owner".into());
        let mut optionalsPrevious: Option<String> = None;
        for sLease in ["fixture-first", "fixture-next"] {
            let identityLease = LeaseIdentity::fidentityCreateLease(sLease.into());
            let (recordOwner, recordStart, recordTask) = ftAdoptSupervisedStartFixture(
                &recordFixture, &mut dictRegistry, &recordEngine, &recordIssued, &identityLease);
            let sLabel = recordTask.fsBorrowReservationLabel(&recordStart).unwrap().to_owned();
            assert_ne!(optionalsPrevious.as_deref(), Some(sLabel.as_str()));
            let (recordControl, recordReply) = recordEngine.ftSuperviseAdmittedStart(
                &mut dictRegistry, recordOwner, &recordStart, recordTask, &identityLease,
                |recordOwner, recordTask| async move { (recordOwner, recordTask) })
                .unwrap_or_else(|(errorRegistration, _, _)| panic!("fixture registration refused: {errorRegistration:?}"));
            let jsonAcceptance = serde_json::json!({
                "sName": "fixture-owner", "sReservationId": sLabel,
                "sStatusPath": "/api/containers/fixture-owner/start-status", "bAlreadyStarting": false,
            });
            fnRequireStartPostReply("", move || foptionalrecordBuildSupervisedStartResponse(&recordControl).unwrap(),
                "fixture-owner", 202, jsonAcceptance.clone()).await;
            let (mut recordOwner, mut recordTask) = recordReply.await.unwrap();
            if optionalsPrevious.is_none() {
                let (recordPending, bChanged) = recordEngine.ftCheckBrowserStartRetry(
                    &mut dictRegistry, &sName, sCredential, Some("not-the-issued-label")).unwrap();
                assert!(!bChanged);
                let mut jsonRepeated = jsonAcceptance;
                jsonRepeated["bAlreadyStarting"] = serde_json::json!(true);
                let sTarget = sName.clone();
                fnRequireStartPostReply("", move || foptionalrecordBuildStartRetryResponse(&sTarget, &recordPending).unwrap(),
                    "fixture-owner", 202, jsonRepeated).await;
                let (recordRefused, bChanged) = recordEngine.ftCheckBrowserStartRetry(
                    &mut dictRegistry, &sName, recordPeer.fsBorrowCredential(), Some(&sLabel)).unwrap();
                assert!(!bChanged);
                let sMessage = "Container 'fixture-owner' is in use in another browser session.";
                fnRequireStartRetryConflict(&sName, recordRefused, sMessage).await;
            }
            recordTask.fnRequestCancel(&recordStart).unwrap();
            fnSettleSupervisedStartFixture(&recordEngine, &mut dictRegistry, &mut recordOwner,
                &recordStart, &recordTask, &identityLease, &[]);
            recordOwner.fnReleaseDrainedFixture(&mut dictRegistry, &identityBrowser, &identityLease).unwrap().unwrap();
            if optionalsPrevious.is_some() { break; }
            for optionalsWrong in [None, Some("incorrect-label")] {
                let (recordUnseen, bChanged) = recordEngine.ftCheckBrowserStartRetry(
                    &mut dictRegistry, &sName, sCredential, optionalsWrong).unwrap();
                assert!(!bChanged);
                let sMessage = concat!("The previous start of 'fixture-owner' failed and has not been acknowledged. ",
                    "Read its outcome from the start-status poll, then start it again as an explicit new attempt.");
                fnRequireStartRetryConflict(&sName, recordUnseen, sMessage).await;
            }
            assert_eq!(recordEngine.ftCheckBrowserStartRetry(&mut dictRegistry, &sName, sCredential, Some(&sLabel)),
                Ok((StartRetryObservation::NoPriorFailure, true)));
            optionalsPrevious = Some(sLabel);
        }
        recordFixture.fnRemove();
    }

    #[tokio::test]
    async fn fnAwaitOnlyTheOriginalStartThroughReleaseAndFinalization() {
        let recordEngine = Arc::new(BrowserBootstrapEngine::frecordCreate());
        let recordIssued = frecordRedeemClaimFixture(&recordEngine);
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession(recordIssued.fsBorrowSessionId().into());
        let identityLease = LeaseIdentity::fidentityCreateLease("first-supervised-lease".into());
        let recordFixture = JournalMutationFixture::frecordCreate();
        let pathReady = recordFixture.pathControl.join("fixture-start.ready");
        let lockRegistry = Arc::new(Mutex::new(RuntimeOwnershipRegistry::fdictCreateEmpty()));
        let mut dictRegistry = lockRegistry.lock().await;
        let (recordOwner, recordStart, recordTask) = ftAdoptSupervisedStartFixture(
            &recordFixture, &mut dictRegistry, &recordEngine, &recordIssued, &identityLease);
        let recordSnapshot = recordOwner.frecordBorrowOwnership().clone();
        let sLabel = recordTask.fsBorrowReservationLabel(&recordStart).unwrap().to_owned();
        let (recordReady, recordWaitReady) = oneshot::channel();
        let (recordSettled, recordWaitSettled) = oneshot::channel();
        let (recordJournalRead, recordWaitJournalRead) = oneshot::channel::<()>();
        let (recordClose, recordWaitClose) = oneshot::channel::<()>();
        let (recordClosed, recordWaitClosed) = oneshot::channel();
        let (recordReturn, recordWaitReturn) = oneshot::channel::<()>();
        let lockWorker = Arc::clone(&lockRegistry);
        let recordWorkerEngine = Arc::clone(&recordEngine);
        let recordWorkerStart = Arc::clone(&recordStart);
        let identityWorkerLease = identityLease.clone();
        let identityWorkerBrowser = identityBrowser.clone();
        let (recordControl, recordReply) = recordEngine.ftSuperviseAdmittedStart(
            &mut dictRegistry, recordOwner, &recordStart, recordTask, &identityLease,
            move |mut recordOwner, mut recordTask| async move {
                recordOwner.frecordPromoteStartJournal(&*lockWorker.lock().await, &recordWorkerStart, &recordTask,
                    &identityWorkerLease, PythonString::fsCreateFromUnicode("2001-02-03T04:05:08+00:00")).unwrap();
                fiLaunchCanonicalStartFixture(&mut recordTask, &recordWorkerStart, &pathReady).await;
                let lockProject = Arc::new(Mutex::new(recordOwner));
                {
                    let mut futureChild = Box::pin(recordTask.frecordSuperviseCurrent(&recordWorkerStart));
                    assert!(futures_util::poll!(&mut futureChild).is_pending());
                    let _ = recordReady.send(Arc::clone(&lockProject));
                    let recordExit = futureChild.await.unwrap();
                    assert!(recordExit.bCancelRequested && recordExit.optionalprocessExit.is_some());
                }
                let _ = recordWaitJournalRead.await;
                let mut recordOwner = Arc::try_unwrap(lockProject).unwrap().into_inner();
                fnSettleSupervisedStartFixture(&recordWorkerEngine, &mut *lockWorker.lock().await,
                    &mut recordOwner, &recordWorkerStart, &recordTask, &identityWorkerLease, &["fixture-labelled-id"]);
                let _ = recordSettled.send(());
                let _ = recordWaitClose.await;
                recordOwner.fnReleaseDrainedFixture(&mut *lockWorker.lock().await, &identityWorkerBrowser, &identityWorkerLease)
                    .unwrap().unwrap();
                let _ = recordClosed.send(());
                let _ = recordWaitReturn.await;
            }).unwrap_or_else(|(errorRegistration, _, _)| panic!("could not register the fixture Start: {errorRegistration:?}"));
        drop(recordReply);
        drop(dictRegistry);
        let lockProject = tokio::time::timeout(Duration::from_secs(7), recordWaitReady).await.unwrap().unwrap();
        let taskCancel = CanonicalJournalOwner::ftaskRequestBrowserStartCancel(lockProject, Arc::clone(&lockRegistry),
            Arc::clone(&recordEngine), Arc::clone(&recordStart), Arc::clone(&recordControl), identityLease,
            recordIssued.fsBorrowCredential().to_owned(), Some(sLabel.clone()));
        let CanonicalStartCancellation { recordWait, resultJournal, resultChildRequest } =
            tokio::time::timeout(Duration::from_secs(5), taskCancel).await.unwrap().unwrap().unwrap();
        let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
        let jsonMarked: serde_json::Value = serde_json::from_slice(&fs::read(pathJournal).unwrap()).unwrap();
        recordJournalRead.send(()).unwrap();
        resultChildRequest.unwrap();
        tokio::time::timeout(Duration::from_secs(7), recordWaitSettled).await.unwrap().unwrap();
        assert!(resultJournal.unwrap().bPublished);
        assert_eq!(jsonMarked["dictOperations"]["fixture-start"]["sState"], "CANCEL_REQUESTED");
        assert_eq!(jsonMarked["dictOperations"]["fixture-start"]["sReservationLabel"], sLabel);
        fnRequirePhysicalClaimLockHeld(&recordFixture);
        let recordTimed = tokio::time::timeout(Duration::from_secs(2),
            recordWait.frecordAwaitOutcome(Duration::from_millis(25))).await.unwrap();
        assert_eq!(recordTimed.recordOutcome, StartCancelOutcome {
            recordState: StartResultState::Failed, bQuarantined: false, bSettled: true,
        });
        assert_eq!(recordTimed.optionalbWorkerReturned, Some(false));
        assert!(!recordTimed.bCancelled);
        recordClose.send(()).unwrap();
        tokio::time::timeout(Duration::from_secs(5), recordWaitClosed).await.unwrap().unwrap();

        let identityNextLease = LeaseIdentity::fidentityCreateLease("replacement-supervised-lease".into());
        let (mut recordNext, recordNextStart, mut recordNextTask) = {
            let mut dictRegistry = lockRegistry.lock().await;
            let tRetry = recordEngine.ftCheckBrowserStartRetry(&mut dictRegistry, recordSnapshot.fsBorrowResourceName(),
                recordIssued.fsBorrowCredential(), Some(&sLabel)).unwrap();
            assert!(tRetry.1);
            ftAdoptSupervisedStartFixture(&recordFixture, &mut dictRegistry, &recordEngine, &recordIssued, &identityNextLease)
        };
        let mut dictRegistry = lockRegistry.lock().await;
        assert_eq!(recordEngine.frecordMarkBrowserStartControlCancelRequested(&dictRegistry, recordNext.frecordBorrowOwnership(),
            recordIssued.fsBorrowCredential(), &recordNextStart, &recordControl, None).err(),
            Some(BrowserConnectionError::StartTask(OwnedChildRefusal::WrongStartReservation)));
        recordEngine.fnRegisterAdmittedStart(&mut dictRegistry, &recordNext, &recordNextStart, &recordNextTask, &identityNextLease).unwrap();
        recordNext.frecordPromoteStartJournal(&dictRegistry, &recordNextStart, &recordNextTask, &identityNextLease,
            PythonString::fsCreateFromUnicode("2001-02-03T04:05:08+00:00")).unwrap();
        drop(dictRegistry);
        fiLaunchCanonicalStartFixture(&mut recordNextTask, &recordNextStart,
            &recordFixture.pathControl.join("fixture-replacement.ready")).await;

        let mut futureReport = Box::pin(recordWait.frecordAwaitOutcome(Duration::from_secs(5)));
        let bOriginalStillWaiting = futures_util::poll!(&mut futureReport).is_pending();
        recordReturn.send(()).unwrap();
        let resultReport = if bOriginalStillWaiting {
            Some(tokio::time::timeout(Duration::from_secs(2), futureReport).await)
        } else { None };
        let resultNextCancellation = recordNextTask.ftReadCancelledDirectSettlement(&recordNextStart);
        let resultNextCurrent = lockRegistry.lock().await.fbDurableStartIsCurrent(recordNext.frecordBorrowOwnership(), &recordNextStart);
        recordNextTask.fnRequestCancel(&recordNextStart).unwrap();
        tokio::time::timeout(Duration::from_secs(7), recordNextTask.frecordSuperviseCurrent(&recordNextStart)).await.unwrap().unwrap();
        let mut dictRegistry = lockRegistry.lock().await;
        fnSettleSupervisedStartFixture(&recordEngine, &mut dictRegistry, &mut recordNext,
            &recordNextStart, &recordNextTask, &identityNextLease, &["replacement-labelled-id"]);
        recordNext.fnReleaseDrainedFixture(&mut dictRegistry, &identityBrowser, &identityNextLease).unwrap().unwrap();
        drop(dictRegistry);
        recordFixture.fnRemove();

        let recordReport = resultReport.expect("the original must await its own finalization").unwrap();
        assert_eq!(recordReport.sReservationLabel, sLabel);
        assert_eq!(recordReport.optionalbWorkerReturned, Some(true));
        assert!(recordReport.bCancelled);
        assert_eq!(resultNextCancellation, Err(OwnedChildRefusal::StartAdmissionOpen));
        assert_eq!(resultNextCurrent, Ok(true));
        crate::nativeBootstrapHttp::fnRequireStartCancelReply(recordTimed, serde_json::json!({
            "sName": "fixture-owner", "sReservationId": sLabel, "bCancelled": false,
            "sState": "FAILED", "sMessage": "The start is still terminating; poll its status for the outcome.",
            "bQuarantined": false,
        })).await;
        crate::nativeBootstrapHttp::fnRequireStartCancelReply(recordReport, serde_json::json!({
            "sName": "fixture-owner", "sReservationId": sLabel, "bCancelled": true,
            "sState": "FAILED", "sMessage": "", "bQuarantined": false,
        })).await;
    }

    #[tokio::test]
    async fn fnDoNotTreatAClosedStartCompletionTicketAsAWorkerReturn() {
        let recordEngine = Arc::new(BrowserBootstrapEngine::frecordCreate());
        let recordIssued = frecordRedeemClaimFixture(&recordEngine);
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession(recordIssued.fsBorrowSessionId().into());
        let identityLease = LeaseIdentity::fidentityCreateLease("panic-fixture-lease".into());
        let recordFixture = JournalMutationFixture::frecordCreate();
        let lockRegistry = Arc::new(Mutex::new(RuntimeOwnershipRegistry::fdictCreateEmpty()));
        let mut dictRegistry = lockRegistry.lock().await;
        let (recordOwner, recordStart, recordTask) = ftAdoptSupervisedStartFixture(
            &recordFixture, &mut dictRegistry, &recordEngine, &recordIssued, &identityLease);
        let recordSnapshot = recordOwner.frecordBorrowOwnership().clone();
        let identityWorkerLease = identityLease.clone();
        let recordWorkerStart = Arc::clone(&recordStart);
        let recordWorkerEngine = Arc::clone(&recordEngine);
        let lockWorker = Arc::clone(&lockRegistry);
        let (recordFinish, recordWaitFinish) = oneshot::channel();
        let (recordControl, recordReply) = recordEngine.ftSuperviseAdmittedStart::<(), _, _>(
            &mut dictRegistry, recordOwner, &recordStart, recordTask, &identityLease,
            move |mut recordOwner, recordTask| async move {
                recordWaitFinish.await.unwrap();
                let mut dictRegistry = lockWorker.lock().await;
                fnSettleSupervisedStartFixture(&recordWorkerEngine, &mut dictRegistry,
                    &mut recordOwner, &recordWorkerStart, &recordTask, &identityWorkerLease, &[]);
                recordOwner.fnReleaseDrainedFixture(&mut dictRegistry, &identityBrowser, &identityWorkerLease).unwrap().unwrap();
                panic!("fixture supervisor did not return normally");
            }).unwrap_or_else(|(errorRegistration, _, _)| panic!("could not register the fixture Start: {errorRegistration:?}"));
        let recordWait = recordEngine.frecordMarkBrowserStartControlCancelRequested(
            &dictRegistry, &recordSnapshot, recordIssued.fsBorrowCredential(), &recordStart, &recordControl, None).unwrap();
        drop(dictRegistry);
        recordFinish.send(()).unwrap();
        assert!(tokio::time::timeout(Duration::from_secs(5), recordReply).await.unwrap().is_err());
        let recordReport = recordWait.frecordAwaitOutcome(Duration::from_millis(25)).await;
        assert_eq!(recordReport.recordOutcome, StartCancelOutcome {
            recordState: StartResultState::Failed, bQuarantined: false, bSettled: true,
        });
        assert_eq!(recordReport.optionalbWorkerReturned, Some(false));
        assert!(!recordReport.bCancelled);
        recordFixture.fnRemove();
    }

    #[tokio::test]
    async fn fnSettleTheCancelledStartOnlyAfterSeeingItsLabelAndConfirmingRemoval() {
        for bFoundLabelledContainer in [false, true] {
            let recordFixture = JournalMutationFixture::frecordCreate();
            let (dictRegistry, mut recordOwner, recordReservation, recordTask) =
                ftIssueCanonicalStartFixture(&recordFixture, true);
            fnRequireCanonicalBusy(&recordFixture);
            let iHolderPid = std::process::id();
            let sOperationId = PythonString::fsCreateFromUnicode("fixture-start");
            let sReservationLabel = recordTask.fsBorrowReservationLabel(&recordReservation).unwrap().to_owned();
            assert_ne!(sReservationLabel, "fixture-start");
            let identityLease = LeaseIdentity::fidentityCreateLease("literal-lease-distinct".into());
            let (mut dictRegistry, mut recordOwner, recordReservation, mut recordTask) = tokio::task::spawn_blocking(move || {
                let recordReceipt = recordOwner.frecordPromoteStartJournal(&dictRegistry, &recordReservation,
                    &recordTask, &identityLease, PythonString::fsCreateFromUnicode("2001-02-03T04:05:08+00:00")).unwrap();
                assert!(recordReceipt.bPublished && recordReceipt.bDirectorySyncSucceeded);
                (dictRegistry, recordOwner, recordReservation, recordTask)
            }).await.unwrap();
            let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
            let jsonPromoted: serde_json::Value = serde_json::from_slice(&fs::read(&pathJournal).unwrap()).unwrap();
            assert_eq!(jsonPromoted["dictOperations"]["fixture-start"]["sState"], "IN_FLIGHT");
            assert_eq!(jsonPromoted["dictOperations"]["fixture-start"]["sReservationLabel"], sReservationLabel);
            assert_eq!(jsonPromoted["dictOperations"]["fixture-start"]["iHolderPid"], iHolderPid);
            let pathReady = recordFixture.pathControl.join("fixture-start.ready");
            let iChildPid = fiLaunchCanonicalStartFixture(&mut recordTask, &recordReservation, &pathReady).await;
            assert_ne!(iChildPid, iHolderPid);
            assert_eq!(dictRegistry.fbDurableStartIsCurrent(recordOwner.frecordBorrowOwnership(), &recordReservation),
                Ok(true));
            recordOwner.optionalrecordSession.as_mut().unwrap().frecordRequestCancel(&sOperationId).unwrap();
            recordTask.fnRequestCancel(&recordReservation).unwrap();
            let recordExit = tokio::time::timeout(Duration::from_secs(7),
                recordTask.frecordSuperviseCurrent(&recordReservation)).await.unwrap().unwrap();
            assert_eq!(recordExit.iSpawnedPid, iChildPid);
            assert!(recordExit.bCancelRequested && (recordExit.bTerminateSent || recordExit.bKillRequested)
                && recordExit.optionalprocessExit.is_some_and(|processExit| !processExit.success()));

            let taskSettlement = tokio::task::spawn_blocking(move || {
                let mut jsonExpected = serde_json::json!({
                    "dictOperations": {
                        "fixture-start": {
                            "sKind": "start", "sPreparedIso": "2001-02-03T04:05:06+00:00",
                            "sInFlightIso": "2001-02-03T04:05:08+00:00", "sState": "CANCEL_REQUESTED",
                            "sTarget": "fixture-owner", "iHolderPid": iHolderPid,
                            "sReservationLabel": sReservationLabel,
                        },
                        "fixture-sibling": {
                            "sKind": "exec", "sPreparedIso": "2001-02-03T04:05:07+00:00",
                            "sState": "PREPARED", "sTarget": "fixture-output",
                        },
                    },
                    "iSchemaVersion": 1, "sContainerName": "fixture-owner",
                });
                let jsonCancelled: serde_json::Value = serde_json::from_slice(&fs::read(&pathJournal).unwrap()).unwrap();
                assert_eq!(jsonCancelled, jsonExpected);
                let saFound = ["labelled-container-id"];
                let saLookup = if bFoundLabelledContainer { saFound.as_slice() } else { &[] };
                let mut recordDaemon = ReservationDaemonObservation::frecordCapture(&recordTask, &recordReservation,
                    Some(saLookup)).unwrap();
                fnRequireCanonicalBusy(&recordFixture);
                recordDaemon.fnRecordRecheck(&recordTask, &recordReservation, Some(&[])).unwrap();
                fnRequireCanonicalBusy(&recordFixture);
                if bFoundLabelledContainer {
                    jsonExpected["dictOperations"].as_object_mut().unwrap().remove("fixture-start").unwrap();
                } else {
                    let jsonStart = &mut jsonExpected["dictOperations"]["fixture-start"];
                    jsonStart["sState"] = serde_json::json!("NEEDS_RECONCILIATION");
                    jsonStart["sNote"] = serde_json::json!(concat!(
                        "start settlement inconclusive: the container create was killed mid-flight and no ",
                        "labelled container appeared within the settlement window; the daemon may still create one"));
                }
                let recordEngine = BrowserBootstrapEngine::frecordCreate();
                let identityLease = LeaseIdentity::fidentityCreateLease("literal-lease-distinct".into());
                let recordSettled = recordEngine.frecordSettleCanonicalFailedStart(&mut dictRegistry, &mut recordOwner,
                    &recordReservation, &recordTask, &identityLease, recordDaemon, (StartFailure::Cancelled, DockerRuntime::Unknown)).unwrap();
                assert_eq!(recordSettled.optionalresultOwnership, Some(Ok((true, bFoundLabelledContainer))));
                assert_eq!(dictRegistry.fbHasLiveDurableTask(recordOwner.frecordBorrowOwnership()), Ok(false));
                assert!(recordSettled.resultJournal.unwrap().bPublished);
                let jsonActual: serde_json::Value = serde_json::from_slice(&fs::read(pathJournal).unwrap()).unwrap();
                assert_eq!(jsonActual, jsonExpected);
                assert_eq!(dictRegistry.fbReadPoisonPresence(recordOwner.frecordBorrowOwnership()), Ok(!bFoundLabelledContainer));
                fnRequireCanonicalBusy(&recordFixture);
                fnDisposeCanonicalStartFixture(recordFixture, recordOwner);
            });
            tokio::time::timeout(Duration::from_secs(10), taskSettlement).await.unwrap().unwrap();
        }
    }

    fn fnLaunchCanonicalCreateFixture(
        recordOwner: &CanonicalJournalOwner, dictRegistry: &RuntimeOwnershipRegistry,
        recordReservation: &Arc<StartReservation>, recordTask: &mut ReservedStartTask,
        identityLease: &LeaseIdentity, processCommand: Command, iMaximumStdoutBytes: usize,
    ) -> Result<Result<(), OwnedChildSpawnFailure>, JournalOwnerError> {
        recordOwner.fnRequireCurrentStartJournalWrite(dictRegistry, recordReservation, identityLease)?;
        let recordPromotion = recordOwner.optionalrecordPromotedStart.as_ref()
            .ok_or(JournalOwnerError::StartNotPromoted)?;
        Ok(recordTask.fnLaunchCreateFixture(recordReservation, Arc::clone(recordPromotion), processCommand,
            OwnedChildCaptureLimits { iMaximumInputBytes: 0, iMaximumStdoutBytes, iMaximumStderrBytes: 256 },
            frecordCreateFixtureTiming()))
    }

    fn frecordCreateFixtureTiming() -> OwnedChildTiming {
        OwnedChildTiming { optionalrecordExecutionDeadline: None, recordTerminateGrace: Duration::from_secs(1),
            recordFinalWaitGrace: Duration::from_secs(3), recordPipeDrainGrace: Duration::from_secs(1) }
    }

    fn fprocessPrintCreateFixture(sOutput: &str) -> Command {
        let mut processCommand = Command::new("/usr/bin/printf");
        processCommand.args(["%s", sOutput]);
        processCommand
    }

    async fn fnSuperviseCreateFixture(recordTask: &mut ReservedStartTask, recordReservation: &Arc<StartReservation>) {
        let recordReceipt = tokio::time::timeout(Duration::from_secs(7),
            recordTask.frecordSuperviseCurrent(recordReservation)).await.unwrap().unwrap();
        assert!(recordReceipt.optionalprocessExit.is_some());
    }

    async fn fnObserveSuccessfulCanonicalCreateFixture(
        recordOwner: &mut CanonicalJournalOwner, dictRegistry: &RuntimeOwnershipRegistry,
        recordReservation: &Arc<StartReservation>, recordTask: &mut ReservedStartTask,
        identityLease: &LeaseIdentity, sCreatedId: &str,
    ) {
        recordOwner.frecordPromoteStartJournal(dictRegistry, recordReservation, recordTask, identityLease,
            PythonString::fsCreateFromUnicode("2001-02-03T04:05:08+00:00")).unwrap();
        assert_eq!(recordReservation.ftReadHeartbeat().0, StartProgress::Reserved);
        fnLaunchCanonicalCreateFixture(recordOwner, dictRegistry, recordReservation, recordTask,
            identityLease, fprocessPrintCreateFixture(sCreatedId), 96).unwrap().unwrap();
        assert_eq!(recordReservation.ftReadHeartbeat().0, StartProgress::Creating);
        fnSuperviseCreateFixture(recordTask, recordReservation).await;
        assert_eq!(recordReservation.ftReadHeartbeat().0, StartProgress::Creating);
        assert_eq!(recordTask.foptionalsBorrowCreatedContainerId(recordReservation), Ok(Some(sCreatedId)));
    }

    fn fnLaunchAmendedStartFixture(
        recordOwner: &CanonicalJournalOwner, dictRegistry: &RuntimeOwnershipRegistry,
        recordReservation: &Arc<StartReservation>, recordTask: &mut ReservedStartTask,
        identityLease: &LeaseIdentity, bFail: bool,
    ) {
        let mut processCommand = Command::new("/bin/sh");
        processCommand.args(["-c", "test \"$#\" = 3 && test \"$2\" = start || exit 63; printf '%s' \"$3\" >&2; printf '%064d' 0; exit \"$1\"",
            "fixture-docker", if bFail { "17" } else { "0" }]);
        recordOwner.fnLaunchAmendedStartWithProgram(dictRegistry, recordReservation, recordTask, identityLease,
            || processCommand,
            OwnedChildCaptureLimits { iMaximumInputBytes: 0, iMaximumStdoutBytes: 96, iMaximumStderrBytes: 96 },
            frecordCreateFixtureTiming()).unwrap();
    }

    async fn ftPrepareObservedStartFixture(
        recordFixture: &JournalMutationFixture, bSibling: bool, sCreatedId: &str,
    ) -> (Arc<CanonicalJournalOwner>, Mutex<RuntimeOwnershipRegistry>, Arc<StartReservation>, ReservedStartTask, LeaseIdentity) {
        let (dictRegistry, mut recordOwner, recordReservation, mut recordTask) =
            ftIssueCanonicalStartFixture(recordFixture, bSibling);
        let identityLease = LeaseIdentity::fidentityCreateLease("literal-lease-distinct".into());
        fnObserveSuccessfulCanonicalCreateFixture(&mut recordOwner, &dictRegistry, &recordReservation,
            &mut recordTask, &identityLease, sCreatedId).await;
        recordOwner.frecordAmendCreatedContainerId(&dictRegistry, &recordReservation,
            &mut recordTask, &identityLease).unwrap();
        fnLaunchAmendedStartFixture(&recordOwner, &dictRegistry, &recordReservation,
            &mut recordTask, &identityLease, false);
        fnSuperviseCreateFixture(&mut recordTask, &recordReservation).await;
        (Arc::new(recordOwner), Mutex::new(dictRegistry), recordReservation, recordTask, identityLease)
    }

    async fn frecordObserveStartCompletionFixture(
        recordOwner: &Arc<CanonicalJournalOwner>, lockRegistry: &Mutex<RuntimeOwnershipRegistry>,
        recordReservation: &Arc<StartReservation>, recordTask: &ReservedStartTask,
        identityLease: &LeaseIdentity, sCreatedId: &str, sCase: &str,
    ) -> Result<StartedContainerEvidence, JournalOwnerError> {
        let optionaltList = match sCase {
            "unanswered" => None,
            "running" => Some((200, "[]".into())),
            _ => Some((200, r#"[{"Id":"other-listed-container"}]"#.into())),
        };
        let mut listReplies = vec![Some((200, r#"{"ApiVersion":"1.24"}"#.into())), optionaltList];
        if sCase != "unanswered" {
            listReplies.push(Some((200, r#"{"ApiVersion":"1.24"}"#.into())));
            listReplies.push(Some(match sCase {
                "absent" => (404, r#"{"message":"gone"}"#.into()),
                "inspect-failed" => (503, r#"{"message":"unavailable"}"#.into()),
                "missing-state" => (200, serde_json::json!({"Id": sCreatedId}).to_string()),
                "wrong-id" => (200, serde_json::json!({"Id": "a".repeat(64), "State": {"Running": true}}).to_string()),
                _ => (200, serde_json::json!({"Id": sCreatedId, "State": {"Running": sCase == "running"}}).to_string()),
            }));
        }
        let (recordDocker, taskProtocol) = ftStartContainerProtocolFixture(listReplies).await;
        let resultObserved = CanonicalJournalOwner::frecordObserveSuccessfulStart(
            recordOwner, lockRegistry, recordReservation, recordTask, identityLease, recordDocker).await;
        let saRequests = flistFinishContainerProtocolFixture(taskProtocol).await;
        fnRequireReadOnlyContainerListRequests(&saRequests[..2], 1, &serde_json::json!({"name": ["^fixture-owner$"]}));
        if sCase == "unanswered" {
            assert_eq!(saRequests.len(), 2);
        } else {
            assert_eq!(&saRequests[2..], &["GET /version HTTP/1.1".to_owned(),
                format!("GET /v1.24/containers/{sCreatedId}/json HTTP/1.1")]);
        }
        resultObserved
    }

    #[tokio::test]
    async fn fnRetainThePriorExitThroughBothCanonicalStartOutcomes() {
        for bSucceed in [true, false] {
            let recordEngine = Arc::new(BrowserBootstrapEngine::frecordCreate());
            let recordFixture = JournalMutationFixture::frecordCreate();
            let (mut dictRegistry, recordOwner, recordReservation, recordTask) = ftPrepareLabeledStartFixture(&recordFixture, false);
            let sName = recordOwner.frecordBorrowOwnership().fsBorrowResourceName().clone();
            let identityLease = LeaseIdentity::fidentityCreateLease("literal-lease-distinct".into());
            let recordStart = Arc::clone(&recordReservation);
            let recordWorker = Arc::clone(&recordEngine);
            let identityWorker = identityLease.clone();
            let (recordSupply, recordReceive) = oneshot::channel();
            let (_, recordReply) = recordEngine.ftSuperviseAdmittedStart(
                &mut dictRegistry, recordOwner, &recordReservation, recordTask, &identityLease,
                move |mut recordOwner, mut recordTask| async move {
                    let mut dictRegistry = recordReceive.await.unwrap();
                    recordOwner.frecordPromoteStartJournal(&dictRegistry, &recordStart, &recordTask, &identityWorker,
                        PythonString::fsCreateFromUnicode("2001-02-03T04:05:08+00:00")).unwrap();
                    let jsonPrior = serde_json::json!({"Id":"ab".repeat(32), "Name":"/fixture-owner",
                        "State":{"Status":"exited","Running":false}});
                    let jsonOld = serde_json::json!({"Id":"ab".repeat(32), "Name":"/fixture-owner",
                        "State":{"Status":"exited","Running":false,"OOMKilled":true,"ExitCode":9}});
                    let (recordDocker, taskProtocol) = ftStartContainerProtocolFixture(vec![
                        Some((200, r#"{"ApiVersion":"1.24"}"#.into())), Some((200, jsonPrior.to_string())),
                        Some((200, r#"{"ApiVersion":"1.24"}"#.into())), Some((200, jsonOld.to_string()))]).await;
                    let DockerContainerObservation::Present(recordPrior) =
                        crate::dockerContainerRead::frecordInspectSelectedDockerContainer(recordDocker.clone(), "fixture-owner")
                            .await.unwrap() else { panic!("missing prior incarnation") };
                    recordTask.frecordCapturePriorExit(&recordStart, recordDocker.clone(), &recordPrior).await.unwrap();
                    assert_eq!(flistFinishContainerProtocolFixture(taskProtocol).await,
                        ["GET /version HTTP/1.1", "GET /v1.24/containers/fixture-owner/json HTTP/1.1",
                         "GET /version HTTP/1.1", "GET /v1.24/containers/fixture-owner/json HTTP/1.1"]);
                    assert!(recordWorker.recordMemory.flistReadExitedIncidents(
                        recordOwner.frecordBorrowOwnership().fsBorrowResourceName()).is_empty());
                    if !bSucceed {
                        recordTask.fnRequestCancel(&recordStart).unwrap();
                        fnSettleSupervisedStartFixture(&recordWorker, &mut dictRegistry, &mut recordOwner, &recordStart,
                            &recordTask, &identityWorker, &[]);
                        return recordOwner;
                    }
                    let sNew = "cd".repeat(32);
                    fnLaunchCanonicalCreateFixture(&recordOwner, &dictRegistry, &recordStart, &mut recordTask,
                        &identityWorker, fprocessPrintCreateFixture(&sNew), 96).unwrap().unwrap();
                    fnSuperviseCreateFixture(&mut recordTask, &recordStart).await;
                    assert!(matches!(recordTask.frecordCapturePriorExit(&recordStart, recordDocker, &recordPrior).await,
                        Err(OwnedChildRefusal::StartAlreadyLaunched)));
                    recordOwner.frecordAmendCreatedContainerId(&dictRegistry, &recordStart, &mut recordTask, &identityWorker).unwrap();
                    fnLaunchAmendedStartFixture(&recordOwner, &dictRegistry, &recordStart, &mut recordTask, &identityWorker, false);
                    fnSuperviseCreateFixture(&mut recordTask, &recordStart).await;
                    let recordOwner = Arc::new(recordOwner);
                    let lockRegistry = Mutex::new(dictRegistry);
                    let recordEvidence = frecordObserveStartCompletionFixture(&recordOwner, &lockRegistry,
                        &recordStart, &recordTask, &identityWorker, &sNew, "running").await.unwrap();
                    let mut recordOwner = Arc::try_unwrap(recordOwner).unwrap();
                    recordOwner.ftCommitSuccessfulStart(&mut lockRegistry.into_inner(), &recordStart, &recordTask,
                        &identityWorker, recordEvidence).unwrap();
                    recordOwner
                }).unwrap_or_else(|(errorRegistration, _, _)| panic!("fixture registration refused: {errorRegistration:?}"));
            assert!(recordSupply.send(dictRegistry).is_ok());
            let recordOwner = tokio::time::timeout(Duration::from_secs(12), recordReply).await.unwrap().unwrap();
            let listIncidents = recordEngine.recordMemory.flistReadExitedIncidents(&sName);
            assert_eq!(listIncidents.len(), 1, "success = {bSucceed}");
            assert_eq!(listIncidents[0]["sContainerId"], "ab".repeat(32));
            fnDisposeCanonicalStartFixture(recordFixture, recordOwner);
        }
    }

    #[tokio::test]
    async fn fnCommitTheObservedStartOnlyAfterItsJournalSettlement() {
        let sCreatedId = "da58".repeat(16);
        for (sCase, sCancellation) in [("running", "none"), ("unanswered", "none"),
            ("running", "task"), ("running", "journal"), ("running", "both"),
            ("unanswered", "before-observation")]
        {
            let bSibling = sCase == "running";
            let recordFixture = JournalMutationFixture::frecordCreate();
            let (mut recordOwner, lockRegistry, recordReservation, mut recordTask, identityLease) =
                ftPrepareObservedStartFixture(&recordFixture, bSibling, &sCreatedId).await;
            let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
            let sOperation = PythonString::fsCreateFromUnicode("fixture-start");
            if sCancellation == "before-observation" {
                Arc::get_mut(&mut recordOwner).unwrap().optionalrecordSession.as_mut().unwrap()
                    .frecordRequestCancel(&sOperation).unwrap();
                recordTask.fnRequestCancel(&recordReservation).unwrap();
            }
            let baBefore = fs::read(&pathJournal).unwrap();
            let recordEvidence = frecordObserveStartCompletionFixture(&recordOwner, &lockRegistry,
                &recordReservation, &recordTask, &identityLease, &sCreatedId, sCase).await.unwrap();
            let recordReplay = frecordObserveStartCompletionFixture(&recordOwner, &lockRegistry,
                &recordReservation, &recordTask, &identityLease, &sCreatedId, sCase).await.unwrap();
            if sCase == "running" {
                let recordRunning = recordEvidence.foptionalrecordBorrowRunningInspection().unwrap();
                assert_eq!(recordRunning.optionalsContainerId.as_deref(), Some(sCreatedId.as_str()));
                assert_eq!(recordRunning.optionalbRunning, Some(true));
            } else {
                assert!(recordEvidence.foptionalrecordBorrowRunningInspection().is_none());
            }
            let mut recordOwner = Arc::try_unwrap(recordOwner).unwrap();
            let mut dictRegistry = lockRegistry.into_inner();
            let sName = ResourceName::fsCreate("fixture-owner".into());
            let identityBrowser = BrowserSessionIdentity::fidentityCreateSession("literal-browser-distinct".into());
            let sReservationLabel = recordTask.fsBorrowReservationLabel(&recordReservation).unwrap().to_owned();
            assert_eq!(dictRegistry.foptionaltReadStartResult(&recordReservation), Some((StartResultState::Pending, false)));
            assert_eq!(dictRegistry.frecordObserveStartPoll(&sName, Some(&identityBrowser)),
                StartPollObservation::Pending { optionalsReservationLabel: Some(sReservationLabel.clone()), bHeartbeatStale: false });
            assert_eq!(fs::read(&pathJournal).unwrap(), baBefore);
            let optionalrecordCancelObservation = matches!(sCancellation, "task" | "both").then(|| {
                let recordObservation = dictRegistry.frecordCaptureStartCancelObservation(recordOwner.frecordBorrowOwnership(),
                    &recordReservation).unwrap();
                recordTask.fnMarkCancelRequested(&recordReservation).unwrap();
                recordObservation
            });
            if matches!(sCancellation, "journal" | "both") {
                recordOwner.optionalrecordSession.as_mut().unwrap().frecordRequestCancel(&sOperation).unwrap();
            }
            if bSibling {
                recordOwner.optionalrecordSession.as_mut().unwrap().ftPrepareOperation(
                    PythonString::fsCreateFromUnicode("fixture-added-after-observation"), KnownOperationKind::Exec,
                    PythonString::fsCreateFromUnicode("fixture-later-target"),
                    PythonString::fsCreateFromUnicode("2001-02-03T04:05:09+00:00")).unwrap();
            }
            let baBeforeSettle = fs::read(&pathJournal).unwrap();
            let sExpectedCreatedId = sCreatedId.clone();
            let taskSettlement = tokio::task::spawn_blocking(move || {
                assert_eq!(dictRegistry.fbDurableStartIsCurrent(recordOwner.frecordBorrowOwnership(), &recordReservation),
                    Ok(true));
                let (recordReceipt, bCancellationWasLate) = recordOwner.ftCommitSuccessfulStart(&mut dictRegistry, &recordReservation,
                    &recordTask, &identityLease, recordEvidence).unwrap();
                assert_eq!(dictRegistry.fbHasLiveDurableTask(recordOwner.frecordBorrowOwnership()), Ok(false));
                assert_eq!(bCancellationWasLate, sCancellation != "none", "wrong report for {sCase}/{sCancellation}");
                if bSibling {
                    assert!(recordReceipt.bPublished && recordReceipt.bDirectorySyncSucceeded);
                    let mut jsonExpected: serde_json::Value = serde_json::from_slice(&baBeforeSettle).unwrap();
                    jsonExpected["dictOperations"].as_object_mut().unwrap().remove("fixture-start").unwrap();
                    let jsonAfter: serde_json::Value = serde_json::from_slice(&fs::read(&pathJournal).unwrap()).unwrap();
                    assert_eq!(jsonAfter, jsonExpected);
                } else {
                    assert_eq!(recordReceipt.optionalbTargetAbsentAtUnlink, Some(true));
                    assert_eq!(fs::read(&pathJournal).unwrap_err().kind(), std::io::ErrorKind::NotFound);
                }
                assert_eq!(dictRegistry.foptionaltReadStartResult(&recordReservation), Some((StartResultState::Succeeded, false)));
                if let Some(recordObservation) = optionalrecordCancelObservation {
                    assert_eq!(recordObservation.frecordReadOutcome(), StartCancelOutcome {
                        recordState: StartResultState::Succeeded, bQuarantined: false, bSettled: true,
                    });
                }
                assert_eq!(dictRegistry.frecordObserveStartPoll(&sName, Some(&identityBrowser)),
                    StartPollObservation::SucceededCurrent {
                        sReservationLabel, optionalsContainerId: Some(sExpectedCreatedId.clone()),
                    });
                assert!(dictRegistry.frecordCaptureOwnership(
                    &sName, &ResourceId::fidentityCreateId("fixture-resource-id".into())).is_ok());
                assert!(matches!(dictRegistry.frecordCaptureOwnership(
                    &sName, &ResourceId::fidentityCreateId(sExpectedCreatedId)), Err(OwnershipRegistryError::WrongResource)));
                assert_eq!(dictRegistry.fbBrowserSessionOwnsLease(recordOwner.frecordBorrowOwnership(),
                    &identityBrowser, &identityLease), Ok(true));
                assert!(matches!(recordOwner.ftCommitSuccessfulStart(&mut dictRegistry, &recordReservation,
                    &recordTask, &identityLease, recordReplay),
                    Err(JournalOwnerError::Registry(OwnershipRegistryError::StaleStartReservation))));
                fnRequireCanonicalBusy(&recordFixture);
                fnDisposeCanonicalStartFixture(recordFixture, recordOwner);
            });
            tokio::time::timeout(Duration::from_secs(8), taskSettlement).await.unwrap().unwrap();
        }
    }

    #[tokio::test]
    async fn fnKeepFailedOrNonrunningInspectionsOutOfSuccessfulSettlement() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let sCreatedId = "da58".repeat(16);
        let (recordOwner, lockRegistry, recordReservation, mut recordTask, identityLease) =
            ftPrepareObservedStartFixture(&recordFixture, true, &sCreatedId).await;
        recordTask.fnRequestCancel(&recordReservation).unwrap();
        let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
        let baBefore = fs::read(&pathJournal).unwrap();
        for sCase in ["stopped", "missing-state", "absent", "inspect-failed", "wrong-id"] {
            let resultObserved = frecordObserveStartCompletionFixture(&recordOwner, &lockRegistry,
                &recordReservation, &recordTask, &identityLease, &sCreatedId, sCase).await;
            let errorInspection = resultObserved.as_ref().err().expect("expected inspection refusal");
            assert_eq!(recordOwner.foptionalsDescribeStoppedStart(errorInspection, None).is_some(), sCase == "stopped");
            assert!(match sCase {
                "stopped" | "missing-state" => matches!(resultObserved,
                    Err(JournalOwnerError::StartInspectionRefused(DockerContainerObservation::Present(recordStopped)))
                    if recordStopped.optionalbRunning == (sCase == "stopped").then_some(false)),
                "absent" => matches!(resultObserved,
                    Err(JournalOwnerError::StartInspectionRefused(DockerContainerObservation::Absent { sRequestedContainer }))
                    if sRequestedContainer == sCreatedId),
                "inspect-failed" => matches!(resultObserved, Err(JournalOwnerError::DockerRead(DockerContainerReadError::Inspection))),
                _ => matches!(resultObserved, Err(JournalOwnerError::DockerRead(DockerContainerReadError::InspectionIdentityMismatch))),
            }, "unexpected outcome for {sCase}");
        }
        assert_eq!(lockRegistry.lock().await.foptionaltReadStartResult(&recordReservation), Some((StartResultState::Pending, false)));
        assert_eq!(fs::read(&pathJournal).unwrap(), baBefore);
        fnRequireCanonicalBusy(&recordFixture);
        fnDisposeCanonicalStartFixture(recordFixture, Arc::try_unwrap(recordOwner).unwrap());
    }

    fn fnRefuseMismatchedStoppedStartHints(recordOwner: &CanonicalJournalOwner, mut errorInspection: JournalOwnerError) {
        let JournalOwnerError::StartInspectionRefused(DockerContainerObservation::Present(recordStopped)) =
            &mut errorInspection else { panic!("expected exact inspection"); };
        recordStopped.optionalsContainerId = Some("c1".repeat(32));
        assert_eq!(recordOwner.foptionalsDescribeStoppedStart(&errorInspection, None), None);
        if let JournalOwnerError::StartInspectionRefused(DockerContainerObservation::Present(recordOther)) = &mut errorInspection {
            recordOther.sRequestedContainer = "c1".repeat(32);
        }
        assert_eq!(recordOwner.foptionalsDescribeStoppedStart(&errorInspection, None), None);
    }

    #[tokio::test]
    async fn fnDeliverOnlyTheExactStoppedStartHintThroughFailureSettlement() {
        let sCreatedId = "da58".repeat(16);
        let sDefault = "Check the image's command, then start it again.";
        let sRestricted = concat!(
            "It was started restricted (no root, no capabilities, and its own entrypoint replaced by an idle shell), ",
            "and this image may need root or its own entrypoint to run. Choose another option for this image, ",
            "or check that it contains a shell the unprivileged user can run.",
        );
        for (sChoice, sHint, bQuarantined) in [
            ("as-built", sDefault, false), ("restricted", sRestricted, false),
            ("restricted ", sDefault, false), ("restricted", sRestricted, true),
        ] {
            let recordFixture = JournalMutationFixture::frecordCreate();
            let (recordOwner, lockRegistry, recordReservation, mut recordTask, identityLease) =
                ftPrepareObservedStartFixture(&recordFixture, false, &sCreatedId).await;
            let errorInspection = frecordObserveStartCompletionFixture(&recordOwner, &lockRegistry,
                &recordReservation, &recordTask, &identityLease, &sCreatedId, "stopped").await.err().unwrap();
            let sExpected = format!("Container 'fixture-owner' was created and started, but it is not running -- \
                its entrypoint exited immediately. {sHint}");
            let sMessage = recordOwner.foptionalsDescribeStoppedStart(&errorInspection, Some(sChoice)).unwrap();
            assert_eq!(sMessage, sExpected);
            fnRefuseMismatchedStoppedStartHints(&recordOwner, errorInspection);
            let mut recordOwner = Arc::try_unwrap(recordOwner).unwrap();
            let mut dictRegistry = lockRegistry.into_inner();
            recordTask.fnRequestCancel(&recordReservation).unwrap();
            let recordDaemon = frecordObserveStartFixture(&recordTask, &recordReservation,
                if bQuarantined { None } else { Some(&[]) }, Some(&[]));
            let recordFailure = StartFailure::Launch { sDisplayMessage: &sMessage, sExceptionName: "RuntimeError" };
            let recordSettled = BrowserBootstrapEngine::frecordCreate().frecordSettleCanonicalFailedStart(
                &mut dictRegistry, &mut recordOwner, &recordReservation, &recordTask, &identityLease,
                recordDaemon, (recordFailure, DockerRuntime::Unknown)).unwrap();
            assert_eq!(recordSettled.optionalresultOwnership, Some(Ok((true, !bQuarantined))));
            let sError = format!("Start of 'fixture-owner' failed: {:.240}{}", sExpected, if bQuarantined {
                " The container could not be proven clean (the Docker daemon did not answer the reservation-label query), \
                 so it is quarantined; run 'vaibify reconcile' before starting it again."
            } else { "" });
            let sName = recordOwner.frecordBorrowOwnership().fsBorrowResourceName();
            let identityBrowser = BrowserSessionIdentity::fidentityCreateSession("literal-browser-distinct".into());
            let recordPoll = dictRegistry.frecordObserveStartPoll(sName, Some(&identityBrowser));
            crate::nativeBootstrapHttp::fnRequirePollHttpReply(sName, recordPoll, 200, serde_json::json!({
                "sName":"fixture-owner", "sState":"FAILED", "sReservationId":recordTask.fsBorrowReservationLabel(&recordReservation).unwrap(),
                "sError":sError, "bQuarantined":bQuarantined,
            })).await;
            fnDisposeCanonicalStartFixture(recordFixture, recordOwner);
        }
    }

    #[tokio::test]
    async fn fnRejectStaleStartEvidenceAndUnconfirmedJournalPublication() {
        let sCreatedId = "da58".repeat(16);
        for sChange in ["target", "holder", "owner", "amendment", "replaced-child", "store", "quarantine", "poison"] {
            let recordFixture = JournalMutationFixture::frecordCreate();
            let (recordOwner, lockRegistry, recordReservation, mut recordTask, identityLease) =
                ftPrepareObservedStartFixture(&recordFixture, true, &sCreatedId).await;
            let recordEvidence = frecordObserveStartCompletionFixture(&recordOwner, &lockRegistry,
                &recordReservation, &recordTask, &identityLease, &sCreatedId, "running").await.unwrap();
            let mut recordOwner = Arc::try_unwrap(recordOwner).unwrap();
            let mut dictRegistry = lockRegistry.into_inner();
            let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
            let baObserved = fs::read(&pathJournal).unwrap();
            match sChange {
                "target" | "holder" => {
                    recordOwner.optionalrecordSession.as_mut().unwrap().frecordRequestCancel(
                        &PythonString::fsCreateFromUnicode("fixture-start")).unwrap();
                    let mut jsonChanged: serde_json::Value = serde_json::from_slice(&fs::read(&pathJournal).unwrap()).unwrap();
                    let jsonStart = &mut jsonChanged["dictOperations"]["fixture-start"];
                    assert_eq!(jsonStart["sState"], "CANCEL_REQUESTED");
                    if sChange == "target" {
                        jsonStart["sDockerContainerId"] = serde_json::json!("cd26".repeat(16));
                    } else {
                        jsonStart["iHolderPid"] = serde_json::json!(i64::from(std::process::id()) + 1);
                    }
                    fs::write(&pathJournal, serde_json::to_vec(&jsonChanged).unwrap()).unwrap();
                }
                "owner" => {
                    dictRegistry.frecordReplaceAdoptedOwnership(
                        recordOwner.frecordBorrowOwnership(), fidentityCreateOwner()).unwrap();
                }
                "amendment" => {
                    recordOwner.frecordAmendCreatedContainerId(&dictRegistry, &recordReservation,
                        &mut recordTask, &identityLease).unwrap();
                    assert_eq!(fs::read(&pathJournal).unwrap(), baObserved);
                }
                "quarantine" => {
                    recordOwner.optionalrecordSession.as_mut().unwrap().frecordMarkNeedsReconciliation(
                        &PythonString::fsCreateFromUnicode("fixture-start"), None).unwrap();
                }
                "poison" => {
                    dictRegistry.fnRecordPoison(recordOwner.frecordBorrowOwnership(),
                        PythonString::fsCreateFromUnicode("fixture-poison")).unwrap();
                }
                "replaced-child" => {
                    recordTask.fnLaunchChild(&recordReservation, fprocessPrintCreateFixture(&sCreatedId), Vec::new(),
                        OwnedChildCaptureLimits { iMaximumInputBytes: 0, iMaximumStdoutBytes: 96, iMaximumStderrBytes: 96 },
                        frecordCreateFixtureTiming()).unwrap();
                    fnSuperviseCreateFixture(&mut recordTask, &recordReservation).await;
                }
                _ => {
                    let pathTemporary = pathJournal.with_file_name(
                        format!("fixture-owner.operationJournal.partialWrite.{}", std::process::id()));
                    fs::create_dir(pathTemporary).unwrap();
                }
            }
            recordTask.fnMarkCancelRequested(&recordReservation).unwrap();
            let baBeforeCommit = fs::read(&pathJournal).unwrap();
            let taskSettlement = tokio::task::spawn_blocking(move || {
                let resultCommit = recordOwner.ftCommitSuccessfulStart(&mut dictRegistry, &recordReservation,
                    &recordTask, &identityLease, recordEvidence);
                assert!(match sChange {
                    "target" => matches!(resultCommit, Err(JournalOwnerError::Journal(JournalSessionError::StartAmendmentChanged))),
                    "holder" => matches!(resultCommit, Err(JournalOwnerError::Journal(JournalSessionError::StartPromotionChanged))),
                    "owner" => matches!(resultCommit, Err(JournalOwnerError::Registry(OwnershipRegistryError::StaleOwnership))),
                    "amendment" => matches!(resultCommit, Err(JournalOwnerError::StaleStartObservation)),
                    "quarantine" => matches!(resultCommit, Err(JournalOwnerError::Journal(JournalSessionError::Decision(
                        JournalDecisionRefusal::NotInFlight { recordState: RecordState::NeedsReconciliation, .. })))),
                    "poison" => matches!(resultCommit, Err(JournalOwnerError::Registry(OwnershipRegistryError::Poisoned))),
                    "replaced-child" => matches!(resultCommit, Err(JournalOwnerError::StartTask(OwnedChildRefusal::WrongChild))),
                    _ => matches!(resultCommit, Err(JournalOwnerError::Journal(JournalSessionError::Store(JournalStoreError::Io(errorStore))))
                        if errorStore.listIoIssues.iter().any(|errorIssue| errorIssue.recordStage == JournalStoreStage::CreateTemporary)),
                }, "unexpected commit result for {sChange}");
                assert_eq!(dictRegistry.foptionaltReadStartResult(&recordReservation), Some((StartResultState::Pending, false)));
                assert_eq!(fs::read(&pathJournal).unwrap(), baBeforeCommit);
                if sChange == "store" {
                    let sName = ResourceName::fsCreate("fixture-owner".into());
                    let identityBrowser = BrowserSessionIdentity::fidentityCreateSession("literal-browser-distinct".into());
                    let sReservationLabel = recordTask.fsBorrowReservationLabel(&recordReservation).unwrap();
                    assert_eq!(dictRegistry.frecordObserveStartPoll(&sName, Some(&identityBrowser)),
                        StartPollObservation::Pending { optionalsReservationLabel: Some(sReservationLabel.into()), bHeartbeatStale: false });
                }
                fnRequireCanonicalBusy(&recordFixture);
                fnDisposeCanonicalStartFixture(recordFixture, recordOwner);
            });
            tokio::time::timeout(Duration::from_secs(8), taskSettlement).await.unwrap().unwrap();
        }
    }

    #[tokio::test]
    async fn fnRefuseAnotherCanonicalSessionsEvidenceWithMatchingJournalBytes() {
        let sCreatedId = "da58".repeat(16);
        let recordFirstFixture = JournalMutationFixture::frecordCreate();
        let (recordFirstOwner, lockFirstRegistry, recordFirstReservation, recordFirstTask, identityFirstLease) =
            ftPrepareObservedStartFixture(&recordFirstFixture, true, &sCreatedId).await;
        let recordEvidence = frecordObserveStartCompletionFixture(&recordFirstOwner, &lockFirstRegistry,
            &recordFirstReservation, &recordFirstTask, &identityFirstLease, &sCreatedId, "running").await.unwrap();
        let recordOtherFixture = JournalMutationFixture::frecordCreate();
        let (recordOtherOwner, lockOtherRegistry, recordOtherReservation, recordOtherTask, identityOtherLease) =
            ftPrepareObservedStartFixture(&recordOtherFixture, true, &sCreatedId).await;
        let baMatching = fs::read(recordFirstFixture.pathControl.join("journal/fixture-owner.operationJournal")).unwrap();
        let pathOther = recordOtherFixture.pathControl.join("journal/fixture-owner.operationJournal");
        fs::write(&pathOther, &baMatching).unwrap();
        let mut recordOtherOwner = Arc::try_unwrap(recordOtherOwner).unwrap();
        let mut dictOtherRegistry = lockOtherRegistry.into_inner();
        let taskCommit = tokio::task::spawn_blocking(move || {
            assert!(matches!(recordOtherOwner.ftCommitSuccessfulStart(&mut dictOtherRegistry,
                &recordOtherReservation, &recordOtherTask, &identityOtherLease, recordEvidence),
                Err(JournalOwnerError::StaleStartObservation)));
            assert_eq!(dictOtherRegistry.foptionaltReadStartResult(&recordOtherReservation), Some((StartResultState::Pending, false)));
            assert_eq!(fs::read(&pathOther).unwrap(), baMatching);
            fnRequireCanonicalBusy(&recordOtherFixture);
            fnDisposeCanonicalStartFixture(recordOtherFixture, recordOtherOwner);
        });
        tokio::time::timeout(Duration::from_secs(8), taskCommit).await.unwrap().unwrap();
        assert_eq!(lockFirstRegistry.lock().await.foptionaltReadStartResult(&recordFirstReservation),
            Some((StartResultState::Pending, false)));
        fnRequireCanonicalBusy(&recordFirstFixture);
        fnDisposeCanonicalStartFixture(recordFirstFixture, Arc::try_unwrap(recordFirstOwner).unwrap());
    }

    #[tokio::test]
    async fn fnKeepTheCreateReceiptAfterAnAdmittedStartSpawnFails() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let (dictRegistry, mut recordOwner, recordReservation, mut recordTask) =
            ftIssueCanonicalStartFixture(&recordFixture, true);
        let identityLease = LeaseIdentity::fidentityCreateLease("literal-lease-distinct".into());
        let sCreatedId = "db86".repeat(16);
        fnObserveSuccessfulCanonicalCreateFixture(&mut recordOwner, &dictRegistry, &recordReservation,
            &mut recordTask, &identityLease, &sCreatedId).await;
        recordOwner.frecordAmendCreatedContainerId(&dictRegistry, &recordReservation,
            &mut recordTask, &identityLease).unwrap();
        let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
        let baBefore = fs::read(&pathJournal).unwrap();
        let resultLaunch = recordOwner.fnLaunchAmendedStartWithProgram(&dictRegistry, &recordReservation, &mut recordTask,
            &identityLease, || {
                assert!(recordFixture.fbIsAdmissionHeld());
                Command::new(recordFixture.pathControl.join("missing-program"))
            }, OwnedChildCaptureLimits { iMaximumInputBytes: 0, iMaximumStdoutBytes: 96, iMaximumStderrBytes: 96 },
            frecordCreateFixtureTiming());
        assert!(matches!(resultLaunch, Err(JournalOwnerError::StartSpawn(OwnedChildSpawnFailure::Io(errorSpawn)))
            if errorSpawn.kind() == std::io::ErrorKind::NotFound));
        assert_eq!(recordOwner.fsRequireAmendedStartTarget(&dictRegistry, &recordReservation,
            &recordTask, &identityLease).unwrap(), sCreatedId);
        assert_eq!(recordTask.ftRequireStartedContainer(&recordReservation,
            recordOwner.optionalrecordPromotedStart.as_ref().unwrap()), Err(OwnedChildRefusal::MissingDesignatedStartChild));
        assert_eq!(recordReservation.ftReadHeartbeat().0, StartProgress::ContainerIdAmended);
        assert_eq!(fs::read(&pathJournal).unwrap(), baBefore);
        fnRequireCanonicalBusy(&recordFixture);
        recordFixture.fnRevoke();
        let resultRevoked = recordOwner.fnLaunchAmendedStartWithProgram(&dictRegistry, &recordReservation, &mut recordTask,
            &identityLease, || panic!("revoked admission reached Start preparation"),
            OwnedChildCaptureLimits { iMaximumInputBytes: 0, iMaximumStdoutBytes: 96, iMaximumStderrBytes: 96 },
            frecordCreateFixtureTiming());
        assert!(resultRevoked.is_err());
        assert_eq!(fs::read(&pathJournal).unwrap(), baBefore);
        fnDisposeCanonicalStartFixture(recordFixture, recordOwner);
    }

    #[tokio::test]
    async fn fnUseTheConfirmedAmendmentAsTheSubsequentStartTarget() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let (dictRegistry, mut recordOwner, recordReservation, mut recordTask) =
            ftIssueCanonicalStartFixture(&recordFixture, true);
        let identityLease = LeaseIdentity::fidentityCreateLease("literal-lease-distinct".into());
        let sCreatedId = "da58".repeat(16);
        fnObserveSuccessfulCanonicalCreateFixture(&mut recordOwner, &dictRegistry, &recordReservation,
            &mut recordTask, &identityLease, &sCreatedId).await;
        assert!(matches!(recordOwner.fsRequireAmendedStartTarget(&dictRegistry, &recordReservation,
            &recordTask, &identityLease), Err(JournalOwnerError::StartNotAmended)));
        recordOwner.frecordAmendCreatedContainerId(&dictRegistry, &recordReservation,
            &mut recordTask, &identityLease).unwrap();
        assert!(matches!(recordOwner.fsRequireAmendedStartTarget(&dictRegistry, &recordReservation,
            &recordTask, &LeaseIdentity::fidentityCreateLease("wrong-start-lease".into())),
            Err(JournalOwnerError::Registry(OwnershipRegistryError::ForeignLease))));
        let mut dictForeign = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let (recordForeign, recordForeignReservation) = dictForeign.ftRecordAdoptedStart(
            ResourceName::fsCreate("fixture-owner".into()), ResourceId::fidentityCreateId("fixture-resource-id".into()),
            fidentityCreateOwner(), PythonString::fsCreateFromUnicode("fixture-start")).unwrap();
        let recordForeignTask = ReservedStartTask::frecordIssue(
            &mut dictForeign, &recordForeign, Arc::clone(&recordForeignReservation)).unwrap();
        assert!(matches!(recordOwner.fsRequireAmendedStartTarget(&dictRegistry, &recordReservation,
            &recordForeignTask, &identityLease), Err(JournalOwnerError::StartTask(OwnedChildRefusal::WrongStartReservation))));
        let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
        let baAmended = fs::read(&pathJournal).unwrap();
        fnLaunchAmendedStartFixture(&recordOwner, &dictRegistry, &recordReservation, &mut recordTask, &identityLease, false);
        let recordStarted = tokio::time::timeout(Duration::from_secs(7),
            recordTask.frecordSuperviseCurrent(&recordReservation)).await.unwrap().unwrap();
        assert!(recordStarted.optionalprocessExit.unwrap().success());
        assert_eq!(recordStarted.recordStderr.baRetained, sCreatedId.as_bytes());
        assert_eq!(recordStarted.recordStdout.baRetained, "0".repeat(64).as_bytes());
        assert_eq!(fs::read(&pathJournal).unwrap(), baAmended);
        assert!(matches!(recordOwner.fsRequireAmendedStartTarget(&dictRegistry, &recordReservation,
            &recordTask, &identityLease), Err(JournalOwnerError::StartTask(OwnedChildRefusal::WrongChild))));
        let recordOwner = Arc::new(recordOwner);
        let lockRegistry = Mutex::new(dictRegistry);
        for sCase in ["unanswered", "running", "stopped", "absent", "inspect-failed"] {
            let optionaltListReply = if sCase == "unanswered" { None } else {
                Some((200, r#"[{"Id":"older-listed-container"}]"#.into()))
            };
            let mut listReplies = vec![Some((200, r#"{"ApiVersion":"1.24"}"#.into())), optionaltListReply];
            if sCase != "unanswered" {
                listReplies.push(Some((200, r#"{"ApiVersion":"1.24"}"#.into())));
                listReplies.push(Some(match sCase {
                    "absent" => (404, r#"{"message":"gone"}"#.into()),
                    "inspect-failed" => (503, r#"{"message":"unavailable"}"#.into()),
                    _ => (200, serde_json::json!({"Id": sCreatedId, "State": {"Running": sCase == "running"}}).to_string()),
                }));
            }
            let (recordDocker, taskProtocol) = ftStartContainerProtocolFixture(listReplies).await;
            let resultObserved = CanonicalJournalOwner::foptionalrecordObserveStartedContainer(
                &recordOwner, &lockRegistry, &recordReservation, &recordTask, &identityLease, recordDocker).await;
            match sCase {
                "unanswered" => assert!(matches!(resultObserved, Ok(None))),
                "absent" => assert!(matches!(resultObserved, Ok(Some(DockerContainerObservation::Absent { sRequestedContainer }))
                    if sRequestedContainer == sCreatedId)),
                "inspect-failed" => assert!(matches!(resultObserved,
                    Err(JournalOwnerError::DockerRead(DockerContainerReadError::Inspection)))),
                _ => assert!(matches!(resultObserved, Ok(Some(DockerContainerObservation::Present(recordSnapshot)))
                    if recordSnapshot.optionalbRunning == Some(sCase == "running")
                        && recordSnapshot.sRequestedContainer == sCreatedId)),
            }
            let saRequests = flistFinishContainerProtocolFixture(taskProtocol).await;
            fnRequireReadOnlyContainerListRequests(&saRequests[..2], 1, &serde_json::json!({"name": ["^fixture-owner$"]}));
            if sCase == "unanswered" {
                assert_eq!(saRequests.len(), 2);
            } else {
                assert_eq!(&saRequests[2..], &["GET /version HTTP/1.1".to_owned(),
                    format!("GET /v1.24/containers/{sCreatedId}/json HTTP/1.1")]);
            }
        }
        assert_eq!(fs::read(&pathJournal).unwrap(), baAmended);
        fnRequireCanonicalBusy(&recordFixture);
        fnDisposeCanonicalStartFixture(recordFixture, Arc::try_unwrap(recordOwner).unwrap());
    }

    #[tokio::test]
    async fn fnRefuseDockerObservationWithoutTheSuccessfulCurrentDesignatedStartChild() {
        for sCase in ["unrelated", "running", "failed", "replaced-child", "changed-amendment", "stale-owner"] {
            let recordFixture = JournalMutationFixture::frecordCreate();
            let (mut dictRegistry, mut recordOwner, recordReservation, mut recordTask) =
                ftIssueCanonicalStartFixture(&recordFixture, true);
            let identityLease = LeaseIdentity::fidentityCreateLease("literal-lease-distinct".into());
            let sCreatedId = "da58".repeat(16);
            fnObserveSuccessfulCanonicalCreateFixture(&mut recordOwner, &dictRegistry, &recordReservation,
                &mut recordTask, &identityLease, &sCreatedId).await;
            recordOwner.frecordAmendCreatedContainerId(&dictRegistry, &recordReservation,
                &mut recordTask, &identityLease).unwrap();
            if sCase == "unrelated" {
                recordTask.fnLaunchChild(&recordReservation, fprocessPrintCreateFixture(&sCreatedId), Vec::new(),
                    OwnedChildCaptureLimits { iMaximumInputBytes: 0, iMaximumStdoutBytes: 96, iMaximumStderrBytes: 96 },
                    frecordCreateFixtureTiming()).unwrap();
            } else {
                fnLaunchAmendedStartFixture(&recordOwner, &dictRegistry, &recordReservation,
                    &mut recordTask, &identityLease, sCase == "failed");
            }
            if sCase != "running" {
                fnSuperviseCreateFixture(&mut recordTask, &recordReservation).await;
            }
            let recordProgress = if matches!(sCase, "unrelated" | "running" | "failed") {
                StartProgress::ContainerIdAmended
            } else {
                StartProgress::Started
            };
            assert_eq!(recordReservation.ftReadHeartbeat().0, recordProgress);
            if sCase == "replaced-child" {
                recordTask.fnLaunchChild(&recordReservation, fprocessPrintCreateFixture(&sCreatedId), Vec::new(),
                    OwnedChildCaptureLimits { iMaximumInputBytes: 0, iMaximumStdoutBytes: 96, iMaximumStderrBytes: 96 },
                    frecordCreateFixtureTiming()).unwrap();
                fnSuperviseCreateFixture(&mut recordTask, &recordReservation).await;
            }
            if sCase == "changed-amendment" {
                let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
                let mut jsonJournal: serde_json::Value = serde_json::from_slice(&fs::read(&pathJournal).unwrap()).unwrap();
                jsonJournal["dictOperations"]["fixture-start"]["sDockerContainerId"] = serde_json::json!("abcd".repeat(16));
                fs::write(&pathJournal, serde_json::to_vec(&jsonJournal).unwrap()).unwrap();
            }
            if sCase == "stale-owner" {
                dictRegistry.frecordReplaceAdoptedOwnership(
                    recordOwner.frecordBorrowOwnership(), fidentityCreateOwner()).unwrap();
            }
            let recordOwner = Arc::new(recordOwner);
            let lockRegistry = Mutex::new(dictRegistry);
            let (recordDocker, recordListener) = ftBindContainerProtocolFixture().await;
            let resultObserved = tokio::time::timeout(Duration::from_secs(2), async {
                tokio::select! {
                    resultObserved = CanonicalJournalOwner::foptionalrecordObserveStartedContainer(
                        &recordOwner, &lockRegistry, &recordReservation, &recordTask, &identityLease, recordDocker) => resultObserved,
                    _ = recordListener.accept() => panic!("unexpected Docker connection for {sCase}"),
                }
            }).await.unwrap();
            assert!(match sCase {
                "unrelated" => matches!(resultObserved, Err(JournalOwnerError::StartTask(OwnedChildRefusal::MissingDesignatedStartChild))),
                "running" => matches!(resultObserved, Err(JournalOwnerError::StartTask(OwnedChildRefusal::UnsettledStartChild))),
                "failed" => matches!(resultObserved, Err(JournalOwnerError::StartTask(OwnedChildRefusal::FailedStartChild))),
                "replaced-child" => matches!(resultObserved, Err(JournalOwnerError::StartTask(OwnedChildRefusal::WrongChild))),
                "changed-amendment" => matches!(resultObserved, Err(JournalOwnerError::Journal(JournalSessionError::StartAmendmentChanged))),
                _ => matches!(resultObserved, Err(JournalOwnerError::Registry(OwnershipRegistryError::StaleOwnership))),
            }, "unexpected observation for {sCase}: {resultObserved:?}");
            let futureAccept = recordListener.accept();
            tokio::pin!(futureAccept);
            assert!(futures_util::poll!(&mut futureAccept).is_pending());
            if sCase == "running" {
                fnSuperviseCreateFixture(&mut recordTask, &recordReservation).await;
            }
            fnDisposeCanonicalStartFixture(recordFixture, Arc::try_unwrap(recordOwner).unwrap());
        }
    }

    #[tokio::test]
    async fn fnRecheckStartAuthorityAfterTheExactContainerInspection() {
        for sChange in ["owner", "amendment", "cancel", "none"] {
            let recordFixture = JournalMutationFixture::frecordCreate();
            let (dictRegistry, mut recordOwner, recordReservation, mut recordTask) =
                ftIssueCanonicalStartFixture(&recordFixture, true);
            let identityLease = LeaseIdentity::fidentityCreateLease("literal-lease-distinct".into());
            let sCreatedId = "da58".repeat(16);
            fnObserveSuccessfulCanonicalCreateFixture(&mut recordOwner, &dictRegistry, &recordReservation,
                &mut recordTask, &identityLease, &sCreatedId).await;
            recordOwner.frecordAmendCreatedContainerId(&dictRegistry, &recordReservation,
                &mut recordTask, &identityLease).unwrap();
            fnLaunchAmendedStartFixture(&recordOwner, &dictRegistry, &recordReservation,
                &mut recordTask, &identityLease, false);
            fnSuperviseCreateFixture(&mut recordTask, &recordReservation).await;
            let recordOwner = Arc::new(recordOwner);
            let lockRegistry = Mutex::new(dictRegistry);
            let (recordDocker, recordWaitEntered, recordRelease, taskProtocol) = ftStartGatedContainerProtocolFixture(vec![
                Some((200, r#"{"ApiVersion":"1.24"}"#.into())),
                Some((200, r#"[{"Id":"older-listed-container"}]"#.into())),
                Some((200, r#"{"ApiVersion":"1.24"}"#.into())),
                Some((200, serde_json::json!({"Id": sCreatedId, "State": {"Running": true}}).to_string())),
            ]).await;
            let mut futureObserve = Box::pin(CanonicalJournalOwner::foptionalrecordObserveStartedContainer(
                &recordOwner, &lockRegistry, &recordReservation, &recordTask, &identityLease, recordDocker));
            let sRequest = tokio::time::timeout(Duration::from_secs(5), async {
                tokio::select! {
                    resultObserved = &mut futureObserve => panic!("unexpected result before inspection: {resultObserved:?}"),
                    resultEntered = recordWaitEntered => resultEntered.unwrap(),
                }
            }).await.unwrap();
            assert_eq!(sRequest, format!("GET /v1.24/containers/{sCreatedId}/json HTTP/1.1"));
            {
                let mut lockCurrent = lockRegistry.try_lock().expect("inspection wait leaves the registry available");
                if sChange == "owner" {
                    lockCurrent.frecordReplaceAdoptedOwnership(
                        recordOwner.frecordBorrowOwnership(), fidentityCreateOwner()).unwrap();
                }
            }
            let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
            let mut baExpected = fs::read(&pathJournal).unwrap();
            if matches!(sChange, "amendment" | "cancel") {
                let mut jsonJournal: serde_json::Value = serde_json::from_slice(&baExpected).unwrap();
                let jsonStart = &mut jsonJournal["dictOperations"]["fixture-start"];
                if sChange == "amendment" {
                    jsonStart["sDockerContainerId"] = serde_json::json!("abcd".repeat(16));
                } else {
                    jsonStart["sState"] = serde_json::json!("CANCEL_REQUESTED");
                }
                baExpected = serde_json::to_vec(&jsonJournal).unwrap();
                fs::write(&pathJournal, &baExpected).unwrap();
            }
            recordRelease.send(()).unwrap();
            let resultObserved = tokio::time::timeout(Duration::from_secs(5), futureObserve).await.unwrap();
            assert!(match sChange {
                "owner" => matches!(&resultObserved, Err(JournalOwnerError::Registry(OwnershipRegistryError::StaleOwnership))),
                "amendment" => matches!(&resultObserved, Err(JournalOwnerError::Journal(JournalSessionError::StartAmendmentChanged))),
                _ => matches!(&resultObserved, Ok(Some(DockerContainerObservation::Present(recordSnapshot)))
                    if recordSnapshot.optionalbRunning == Some(true) && recordSnapshot.sRequestedContainer == sCreatedId),
            }, "unexpected observation after {sChange}: {resultObserved:?}");
            let saRequests = flistFinishContainerProtocolFixture(taskProtocol).await;
            assert_eq!(saRequests.len(), 4);
            fnRequireReadOnlyContainerListRequests(&saRequests[..2], 1, &serde_json::json!({"name": ["^fixture-owner$"]}));
            assert_eq!(fs::read(&pathJournal).unwrap(), baExpected);
            fnRequireCanonicalBusy(&recordFixture);
            fnDisposeCanonicalStartFixture(recordFixture, Arc::try_unwrap(recordOwner).unwrap());
        }
    }

    #[tokio::test]
    async fn fnRefuseTheStartTargetAfterCancellationOrChangedAmendment() {
        let identityLease = LeaseIdentity::fidentityCreateLease("literal-lease-distinct".into());
        let sCreatedId = "da58".repeat(16);
        for sCase in ["cancel-flag", "cancel-record", "removed-id", "changed-id", "changed-pid", "failed-retry", "stale-owner"] {
            let recordFixture = JournalMutationFixture::frecordCreate();
            let (mut dictRegistry, mut recordOwner, recordReservation, mut recordTask) =
                ftIssueCanonicalStartFixture(&recordFixture, true);
            fnObserveSuccessfulCanonicalCreateFixture(&mut recordOwner, &dictRegistry, &recordReservation,
                &mut recordTask, &identityLease, &sCreatedId).await;
            recordOwner.frecordAmendCreatedContainerId(&dictRegistry, &recordReservation,
                &mut recordTask, &identityLease).unwrap();
            let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
            let baAmended = fs::read(&pathJournal).unwrap();
            match sCase {
                "cancel-flag" => {
                    let processCommand = fprocessPrintCreateFixture(recordOwner.fsRequireAmendedStartTarget(
                        &dictRegistry, &recordReservation, &recordTask, &identityLease).unwrap());
                    recordTask.fnMarkCancelRequested(&recordReservation).unwrap();
                    assert!(matches!(recordTask.fnLaunchChild(&recordReservation, processCommand, Vec::new(),
                        OwnedChildCaptureLimits { iMaximumInputBytes: 0, iMaximumStdoutBytes: 96, iMaximumStderrBytes: 96 },
                        frecordCreateFixtureTiming()), Err(OwnedChildSpawnFailure::Refused(OwnedChildRefusal::StartCancelled))));
                }
                "cancel-record" => {
                    recordOwner.optionalrecordSession.as_mut().unwrap().frecordRequestCancel(
                        &PythonString::fsCreateFromUnicode("fixture-start")).unwrap();
                }
                "stale-owner" => {
                    dictRegistry.frecordReplaceAdoptedOwnership(
                        recordOwner.frecordBorrowOwnership(), fidentityCreateOwner()).unwrap();
                }
                _ => {
                    let mut jsonChanged: serde_json::Value = serde_json::from_slice(&baAmended).unwrap();
                    let jsonStart = &mut jsonChanged["dictOperations"]["fixture-start"];
                    match sCase {
                        "removed-id" => { jsonStart.as_object_mut().unwrap().remove("sDockerContainerId").unwrap(); }
                        "changed-pid" => jsonStart["iHolderPid"] = serde_json::json!(u64::from(std::process::id()) + 1),
                        _ => jsonStart["sDockerContainerId"] = serde_json::json!("cd26".repeat(16)),
                    }
                    fs::write(&pathJournal, serde_json::to_vec(&jsonChanged).unwrap()).unwrap();
                    if sCase == "failed-retry" {
                        assert!(matches!(recordOwner.frecordAmendCreatedContainerId(&dictRegistry, &recordReservation,
                            &mut recordTask, &identityLease), Err(JournalOwnerError::Journal(JournalSessionError::Decision(
                                JournalDecisionRefusal::HolderIdentityChanged { .. })))));
                        fs::write(&pathJournal, &baAmended).unwrap();
                    }
                }
            }
            let baBeforeRead = fs::read(&pathJournal).unwrap();
            let resultTarget = recordOwner.fsRequireAmendedStartTarget(&dictRegistry, &recordReservation,
                &recordTask, &identityLease);
            assert!(match sCase {
                "cancel-flag" => matches!(resultTarget, Err(JournalOwnerError::StartTask(OwnedChildRefusal::StartCancelled))),
                "cancel-record" => matches!(resultTarget, Err(JournalOwnerError::Journal(JournalSessionError::Decision(
                    JournalDecisionRefusal::NotInFlight { recordState: RecordState::CancelRequested, .. })))),
                "stale-owner" => matches!(resultTarget, Err(JournalOwnerError::Registry(OwnershipRegistryError::StaleOwnership))),
                "changed-pid" => matches!(resultTarget, Err(JournalOwnerError::Journal(JournalSessionError::StartPromotionChanged))),
                "failed-retry" => matches!(resultTarget, Err(JournalOwnerError::StartNotAmended)),
                _ => matches!(resultTarget, Err(JournalOwnerError::Journal(JournalSessionError::StartAmendmentChanged))),
            }, "unexpected target decision for {sCase}");
            let resultLaunch = recordOwner.fnLaunchAmendedStartWithProgram(&dictRegistry,
                &recordReservation, &mut recordTask, &identityLease,
                || panic!("refused target reached command preparation for {sCase}"),
                OwnedChildCaptureLimits { iMaximumInputBytes: 0, iMaximumStdoutBytes: 96, iMaximumStderrBytes: 96 },
                frecordCreateFixtureTiming());
            assert!(resultLaunch.is_err());
            assert_eq!(fs::read(&pathJournal).unwrap(), baBeforeRead);
            assert_eq!(recordTask.foptionalsBorrowCreatedContainerId(&recordReservation), Ok(Some(sCreatedId.as_str())));
            fnRequireCanonicalBusy(&recordFixture);
            fnDisposeCanonicalStartFixture(recordFixture, recordOwner);
        }
    }

    #[tokio::test]
    async fn fnRetainTheCreateResultAndAmendOnlyAnInFlightStart() {
        let identityLease = LeaseIdentity::fidentityCreateLease("literal-lease-distinct".into());
        let sCreatedId = "da58".repeat(16);
        let sOtherId = "cd26".repeat(16);
        for sCase in ["normal", "same", "conflict", "cancelled", "cancel-flag"] {
            let recordFixture = JournalMutationFixture::frecordCreate();
            let (dictRegistry, mut recordOwner, recordReservation, mut recordTask) =
                ftIssueCanonicalStartFixture(&recordFixture, true);
            let sOperationId = PythonString::fsCreateFromUnicode("fixture-start");
            recordOwner.frecordPromoteStartJournal(&dictRegistry, &recordReservation, &recordTask, &identityLease,
                PythonString::fsCreateFromUnicode("2001-02-03T04:05:08+00:00")).unwrap();
            fnLaunchCanonicalCreateFixture(&recordOwner, &dictRegistry, &recordReservation, &mut recordTask,
                &identityLease, fprocessPrintCreateFixture(&format!("  {sCreatedId}\n")), 96).unwrap().unwrap();
            fnSuperviseCreateFixture(&mut recordTask, &recordReservation).await;
            assert_eq!(recordTask.foptionalsBorrowCreatedContainerId(&recordReservation), Ok(Some(sCreatedId.as_str())));
            if sCase == "normal" {
                assert!(matches!(fnLaunchCanonicalCreateFixture(&recordOwner, &dictRegistry, &recordReservation,
                    &mut recordTask, &identityLease, fprocessPrintCreateFixture(&sOtherId), 96),
                    Ok(Err(OwnedChildSpawnFailure::Refused(OwnedChildRefusal::CreateChildAlreadyDesignated)))));
                recordTask.fnLaunchChild(&recordReservation, fprocessPrintCreateFixture(&sOtherId), Vec::new(),
                    OwnedChildCaptureLimits { iMaximumInputBytes: 0, iMaximumStdoutBytes: 96, iMaximumStderrBytes: 96 },
                    frecordCreateFixtureTiming()).unwrap();
                fnSuperviseCreateFixture(&mut recordTask, &recordReservation).await;
            }
            let recordSession = recordOwner.optionalrecordSession.as_mut().unwrap();
            if matches!(sCase, "same" | "conflict") {
                let sPriorId = if sCase == "same" { &sCreatedId } else { &sOtherId };
                let mut recordHolder = HolderUpdate::frecordCreateEmpty();
                recordHolder.fnInsert(HolderField::DockerContainerId(PythonString::fsCreateFromUnicode(sPriorId))).unwrap();
                recordSession.frecordAmendHolder(&sOperationId, &recordHolder).unwrap();
            }
            if sCase == "cancelled" {
                recordSession.frecordRequestCancel(&sOperationId).unwrap();
            }
            if matches!(sCase, "cancelled" | "cancel-flag") {
                recordTask.fnMarkCancelRequested(&recordReservation).unwrap();
            }
            let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
            let baBefore = fs::read(&pathJournal).unwrap();
            let resultAmend = recordOwner.frecordAmendCreatedContainerId(&dictRegistry, &recordReservation,
                &mut recordTask, &identityLease);
            assert_eq!(recordReservation.ftReadHeartbeat().0,
                if resultAmend.is_ok() { StartProgress::ContainerIdAmended } else { StartProgress::Creating });
            assert_eq!(recordTask.foptionalsBorrowCreatedContainerId(&recordReservation), Ok(Some(sCreatedId.as_str())));
            match sCase {
                "conflict" => assert!(matches!(resultAmend,
                    Err(JournalOwnerError::Journal(JournalSessionError::Decision(
                        JournalDecisionRefusal::HolderIdentityChanged { sOperationId: sRefusedId, sIdentityKey })))
                    if sRefusedId == sOperationId && sIdentityKey.fbEqualsUnicode("sDockerContainerId"))),
                "cancelled" => assert!(matches!(resultAmend,
                    Err(JournalOwnerError::Journal(JournalSessionError::Decision(
                        JournalDecisionRefusal::NotInFlight { sOperationId: sRefusedId, recordState: RecordState::CancelRequested })))
                    if sRefusedId == sOperationId)),
                _ => {
                    let recordReceipt = resultAmend.unwrap();
                    assert!(recordReceipt.bPublished && recordReceipt.bDirectorySyncSucceeded);
                    let mut jsonExpected: serde_json::Value = serde_json::from_slice(&baBefore).unwrap();
                    jsonExpected["dictOperations"]["fixture-start"]["sDockerContainerId"] = serde_json::json!(sCreatedId);
                    let jsonActual: serde_json::Value = serde_json::from_slice(&fs::read(&pathJournal).unwrap()).unwrap();
                    assert_eq!(jsonActual, jsonExpected);
                }
            }
            let baAfter = fs::read(&pathJournal).unwrap();
            if matches!(sCase, "conflict" | "cancelled") {
                assert_eq!(baAfter, baBefore);
                assert!(matches!(recordOwner.fsRequireAmendedStartTarget(&dictRegistry, &recordReservation,
                    &recordTask, &identityLease), Err(JournalOwnerError::StartNotAmended)));
            }
            assert_eq!(recordTask.foptionalsBorrowCreatedContainerId(&recordReservation), Ok(Some(sCreatedId.as_str())));
            fnRequireCanonicalBusy(&recordFixture);
            fnDisposeCanonicalStartFixture(recordFixture, recordOwner);
        }
    }

    #[tokio::test]
    async fn fnRefuseReplacementOfThePromotedFieldsBeforeAmendingTheContainerId() {
        let identityLease = LeaseIdentity::fidentityCreateLease("literal-lease-distinct".into());
        let sCreatedId = "da58".repeat(16);
        for sField in ["iHolderPid", "sPreparedIso", "sInFlightIso", "sReservationLabel",
            "iHolderProcessGroup", "sDockerExecId", "sNote", "lost-id", "altered-id"] {
            let recordFixture = JournalMutationFixture::frecordCreate();
            let (recordSession, identityOperation) = ftPrepareStartSession(&recordFixture);
            let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
            if matches!(sField, "lost-id" | "altered-id") {
                let mut jsonPrepared: serde_json::Value = serde_json::from_slice(&fs::read(&pathJournal).unwrap()).unwrap();
                jsonPrepared["dictOperations"]["fixture-start"]["sDockerContainerId"] = serde_json::json!("cd26".repeat(16));
                fs::write(&pathJournal, serde_json::to_vec(&jsonPrepared).unwrap()).unwrap();
            }
            let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
            let (mut recordOwner, recordReservation) = CanonicalJournalOwner::ftAdoptCurrentStart(
                recordSession, &mut dictRegistry, fidentityCreateOwner(), &identityOperation).unwrap();
            let mut recordTask = ReservedStartTask::frecordIssue(
                &mut dictRegistry, recordOwner.frecordBorrowOwnership(), Arc::clone(&recordReservation)).unwrap();
            BrowserBootstrapEngine::frecordCreate().fnRegisterAdmittedStart(
                &mut dictRegistry, &recordOwner, &recordReservation, &recordTask, &identityLease).unwrap();
            recordOwner.frecordPromoteStartJournal(&dictRegistry, &recordReservation, &recordTask, &identityLease,
                PythonString::fsCreateFromUnicode("2001-02-03T04:05:08+00:00")).unwrap();
            fnLaunchCanonicalCreateFixture(&recordOwner, &dictRegistry, &recordReservation, &mut recordTask,
                &identityLease, fprocessPrintCreateFixture(&sCreatedId), 96).unwrap().unwrap();
            fnSuperviseCreateFixture(&mut recordTask, &recordReservation).await;
            let mut jsonChanged: serde_json::Value = serde_json::from_slice(&fs::read(&pathJournal).unwrap()).unwrap();
            let jsonStart = &mut jsonChanged["dictOperations"]["fixture-start"];
            match sField {
                "iHolderPid" => jsonStart[sField] = serde_json::json!(u64::from(std::process::id()) + 1),
                "sPreparedIso" | "sInFlightIso" => jsonStart[sField] = serde_json::json!("changed-time"),
                "iHolderProcessGroup" => jsonStart[sField] = serde_json::json!(1234),
                "sDockerExecId" | "sNote" => jsonStart[sField] = serde_json::json!("unexpected field"),
                "sReservationLabel" => {
                    let sLabel = jsonStart[sField].as_str().unwrap();
                    let sPrefix = if sLabel.starts_with('0') { "1" } else { "0" };
                    jsonStart[sField] = serde_json::json!(format!("{sPrefix}{}", &sLabel[1..]));
                }
                "lost-id" => { jsonStart.as_object_mut().unwrap().remove("sDockerContainerId").unwrap(); }
                "altered-id" => jsonStart["sDockerContainerId"] = serde_json::json!(sCreatedId),
                _ => unreachable!(),
            }
            let baChanged = serde_json::to_vec(&jsonChanged).unwrap();
            fs::write(&pathJournal, &baChanged).unwrap();
            assert!(matches!(recordOwner.frecordAmendCreatedContainerId(&dictRegistry, &recordReservation,
                &mut recordTask, &identityLease),
                Err(JournalOwnerError::Journal(JournalSessionError::StartPromotionChanged))));
            assert_eq!(recordTask.foptionalsBorrowCreatedContainerId(&recordReservation), Ok(Some(sCreatedId.as_str())));
            assert_eq!(fs::read(&pathJournal).unwrap(), baChanged);
            fnRequireCanonicalBusy(&recordFixture);
            fnDisposeCanonicalStartFixture(recordFixture, recordOwner);
        }
    }

    #[tokio::test]
    async fn fnRetainTheCreatedIdAcrossStaleOwnershipButRequireCanonicalPromotion() {
        let identityLease = LeaseIdentity::fidentityCreateLease("literal-lease-distinct".into());
        let sCreatedId = "da58".repeat(16);
        for bPromoted in [false, true] {
            let recordFixture = JournalMutationFixture::frecordCreate();
            let (mut dictRegistry, mut recordOwner, recordReservation, mut recordTask) =
                ftIssueCanonicalStartFixture(&recordFixture, false);
            let sInFlightIso = PythonString::fsCreateFromUnicode("2001-02-03T04:05:08+00:00");
            if bPromoted {
                recordOwner.frecordPromoteStartJournal(&dictRegistry, &recordReservation,
                    &recordTask, &identityLease, sInFlightIso).unwrap();
                let identityWrongLease = LeaseIdentity::fidentityCreateLease("wrong-create-lease".into());
                assert!(matches!(fnLaunchCanonicalCreateFixture(&recordOwner, &dictRegistry, &recordReservation,
                    &mut recordTask, &identityWrongLease, fprocessPrintCreateFixture(&sCreatedId), 96),
                    Err(JournalOwnerError::Registry(OwnershipRegistryError::ForeignLease))));
                assert_eq!(recordTask.ftReadDirectChildFacts(&recordReservation), Ok((None, false)));
                fnLaunchCanonicalCreateFixture(&recordOwner, &dictRegistry, &recordReservation, &mut recordTask,
                    &identityLease, fprocessPrintCreateFixture(&sCreatedId), 96).unwrap().unwrap();
                fnSuperviseCreateFixture(&mut recordTask, &recordReservation).await;
                assert!(matches!(recordOwner.frecordAmendCreatedContainerId(&dictRegistry,
                    &recordReservation, &mut recordTask, &identityWrongLease),
                    Err(JournalOwnerError::Registry(OwnershipRegistryError::ForeignLease))));
                dictRegistry.frecordReplaceAdoptedOwnership(
                    recordOwner.frecordBorrowOwnership(), fidentityCreateOwner()).unwrap();
            } else {
                let mut recordHolder = HolderUpdate::frecordCreateEmpty();
                recordHolder.fnInsert(HolderField::HolderPid(
                    JournalInteger::fiCreateFromDecimal(&std::process::id().to_string()).unwrap())).unwrap();
                recordHolder.fnInsert(HolderField::ReservationLabel(PythonString::fsCreateFromUnicode(
                    recordTask.fsBorrowReservationLabel(&recordReservation).unwrap()))).unwrap();
                recordOwner.optionalrecordSession.as_mut().unwrap().frecordPromoteOperation(
                    &PythonString::fsCreateFromUnicode("fixture-start"), &recordHolder, sInFlightIso).unwrap();
                assert!(matches!(fnLaunchCanonicalCreateFixture(&recordOwner, &dictRegistry, &recordReservation,
                    &mut recordTask, &identityLease, fprocessPrintCreateFixture(&sCreatedId), 96),
                    Err(JournalOwnerError::StartNotPromoted)));
            }
            let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
            let baBefore = fs::read(&pathJournal).unwrap();
            let resultAmend = recordOwner.frecordAmendCreatedContainerId(&dictRegistry,
                &recordReservation, &mut recordTask, &identityLease);
            if bPromoted {
                assert!(matches!(resultAmend, Err(JournalOwnerError::Registry(OwnershipRegistryError::StaleOwnership))));
                assert_eq!(recordTask.foptionalsBorrowCreatedContainerId(&recordReservation), Ok(Some(sCreatedId.as_str())));
            } else {
                assert!(matches!(resultAmend, Err(JournalOwnerError::StartNotPromoted)));
                assert_eq!(recordTask.foptionalsBorrowCreatedContainerId(&recordReservation), Ok(None));
            }
            assert_eq!(fs::read(&pathJournal).unwrap(), baBefore);
            fnRequireCanonicalBusy(&recordFixture);
            fnDisposeCanonicalStartFixture(recordFixture, recordOwner);
        }
    }

    #[tokio::test]
    async fn fnRefuseUnattributedOrUnsuccessfulCreateChildOutput() {
        let identityLease = LeaseIdentity::fidentityCreateLease("literal-lease-distinct".into());
        let sCreatedId = "da58".repeat(16);
        for sCase in ["missing", "ordinary", "truncated", "uppercase", "noisy", "failed",
            "cancelled", "other-promotion", "next-after-failure"] {
            let recordFixture = JournalMutationFixture::frecordCreate();
            let (dictRegistry, mut recordOwner, recordReservation, mut recordTask) =
                ftIssueCanonicalStartFixture(&recordFixture, true);
            recordOwner.frecordPromoteStartJournal(&dictRegistry, &recordReservation, &recordTask, &identityLease,
                PythonString::fsCreateFromUnicode("2001-02-03T04:05:08+00:00")).unwrap();
            let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
            let baBefore = fs::read(&pathJournal).unwrap();
            if sCase == "ordinary" {
                recordTask.fnLaunchChild(&recordReservation, fprocessPrintCreateFixture(&sCreatedId), Vec::new(),
                    OwnedChildCaptureLimits { iMaximumInputBytes: 0, iMaximumStdoutBytes: 96, iMaximumStderrBytes: 96 },
                    frecordCreateFixtureTiming()).unwrap();
            } else if sCase != "missing" {
                let processCommand = match sCase {
                    "truncated" | "noisy" => fprocessPrintCreateFixture(&format!("{sCreatedId}\nextra")),
                    "uppercase" | "next-after-failure" => fprocessPrintCreateFixture(&sCreatedId.to_uppercase()),
                    "failed" => {
                        let mut processCommand = Command::new("/usr/bin/awk");
                        processCommand.args(["-v", &format!("id={sCreatedId}"), "BEGIN { print id; exit 7 }"]);
                        processCommand
                    }
                    "cancelled" => {
                        let mut processCommand = Command::new("/bin/sleep");
                        processCommand.arg("12");
                        processCommand
                    }
                    _ => fprocessPrintCreateFixture(&sCreatedId),
                };
                let iMaximumStdoutBytes = if sCase == "truncated" { 64 } else { 96 };
                fnLaunchCanonicalCreateFixture(&recordOwner, &dictRegistry, &recordReservation, &mut recordTask,
                    &identityLease, processCommand, iMaximumStdoutBytes).unwrap().unwrap();
                assert!(matches!(recordOwner.frecordAmendCreatedContainerId(&dictRegistry, &recordReservation,
                    &mut recordTask, &identityLease),
                    Err(JournalOwnerError::StartTask(OwnedChildRefusal::UnconfirmedCreateChild))));
                if sCase == "cancelled" {
                    recordTask.fnRequestCancel(&recordReservation).unwrap();
                }
            }
            if sCase != "missing" {
                fnSuperviseCreateFixture(&mut recordTask, &recordReservation).await;
            }
            if sCase == "next-after-failure" {
                recordTask.fnLaunchChild(&recordReservation, fprocessPrintCreateFixture(&sCreatedId), Vec::new(),
                    OwnedChildCaptureLimits { iMaximumInputBytes: 0, iMaximumStdoutBytes: 96, iMaximumStderrBytes: 96 },
                    frecordCreateFixtureTiming()).unwrap();
                fnSuperviseCreateFixture(&mut recordTask, &recordReservation).await;
            }
            if sCase == "other-promotion" {
                let recordLookalike = recordOwner.optionalrecordPromotedStart.as_deref().unwrap().clone();
                recordOwner.optionalrecordPromotedStart = Some(Arc::new(recordLookalike));
                assert_eq!(recordTask.foptionalsBorrowCreatedContainerId(&recordReservation), Ok(Some(sCreatedId.as_str())));
            } else {
                assert_eq!(recordTask.foptionalsBorrowCreatedContainerId(&recordReservation), Ok(None));
            }
            let errorExpected = match sCase {
                "missing" | "ordinary" => OwnedChildRefusal::MissingCreateChild,
                "truncated" => OwnedChildRefusal::IncompleteCreateStdout,
                "failed" | "cancelled" => OwnedChildRefusal::FailedCreateChild,
                "other-promotion" => OwnedChildRefusal::WrongCreatePromotion,
                "next-after-failure" => OwnedChildRefusal::WrongChild,
                _ => OwnedChildRefusal::InvalidCreatedContainerId,
            };
            assert!(matches!(recordOwner.frecordAmendCreatedContainerId(&dictRegistry, &recordReservation,
                &mut recordTask, &identityLease), Err(JournalOwnerError::StartTask(errorObserved))
                if errorObserved == errorExpected), "unexpected result for {sCase}");
            assert_eq!(fs::read(&pathJournal).unwrap(), baBefore);
            fnRequireCanonicalBusy(&recordFixture);
            fnDisposeCanonicalStartFixture(recordFixture, recordOwner);
        }
    }

    #[test]
    fn fnRefuseWrongOrStaleOwnershipBeforePromotingTheStart() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let (mut dictRegistry, mut recordOwner, recordReservation, recordTask) =
            ftIssueCanonicalStartFixture(&recordFixture, true);
        let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
        let baPrepared = fs::read(&pathJournal).unwrap();
        let identityLease = LeaseIdentity::fidentityCreateLease("literal-lease-distinct".into());
        let mut dictForeign = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let (recordForeign, recordForeignReservation) = dictForeign.ftRecordAdoptedStart(
            ResourceName::fsCreate("fixture-owner".into()), ResourceId::fidentityCreateId("fixture-resource-id".into()),
            fidentityCreateOwner(), PythonString::fsCreateFromUnicode("fixture-start")).unwrap();
        let recordForeignTask = ReservedStartTask::frecordIssue(
            &mut dictForeign, &recordForeign, Arc::clone(&recordForeignReservation)).unwrap();
        let sInFlightIso = PythonString::fsCreateFromUnicode("2001-02-03T04:05:08+00:00");
        assert!(matches!(recordOwner.frecordPromoteStartJournal(&dictRegistry, &recordReservation,
            &recordForeignTask, &identityLease, sInFlightIso.clone()),
            Err(JournalOwnerError::StartTask(OwnedChildRefusal::WrongStartReservation))));
        assert!(matches!(recordOwner.frecordPromoteStartJournal(&dictRegistry, &recordForeignReservation,
            &recordForeignTask, &identityLease, sInFlightIso.clone()),
            Err(JournalOwnerError::Registry(OwnershipRegistryError::StaleStartReservation))));
        assert!(matches!(recordOwner.frecordPromoteStartJournal(&dictRegistry, &recordReservation, &recordTask,
            &LeaseIdentity::fidentityCreateLease("foreign-lease".into()), sInFlightIso.clone()),
            Err(JournalOwnerError::Registry(OwnershipRegistryError::ForeignLease))));
        let recordSuccessor = dictRegistry.frecordReplaceAdoptedOwnership(
            recordOwner.frecordBorrowOwnership(), fidentityCreateOwner()).unwrap();
        assert!(matches!(recordOwner.frecordPromoteStartJournal(&dictRegistry, &recordReservation,
            &recordTask, &identityLease, sInFlightIso),
            Err(JournalOwnerError::Registry(OwnershipRegistryError::StaleOwnership))));
        assert_eq!(dictRegistry.fnRequireCurrentStartReservation(&recordSuccessor, &recordReservation), Ok(()));
        assert_eq!(fs::read(&pathJournal).unwrap(), baPrepared);
        fnRequireCanonicalBusy(&recordFixture);
        fnDisposeCanonicalStartFixture(recordFixture, recordOwner);
    }

    #[test]
    fn fnPromoteReorderedStartFieldsAndKeepTheCurrentSibling() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let (dictRegistry, mut recordOwner, recordReservation, recordTask) =
            ftIssueCanonicalStartFixture(&recordFixture, true);
        let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
        let baReplacement = br#"{"iSchemaVersion":1,"sContainerName":"fixture-owner","dictOperations":{
            "fixture-start":{"sTarget":"fixture-owner","sState":"PREPARED",
                "sPreparedIso":"2001-02-03T04:05:06+00:00","sKind":"start"},
            "fixture-sibling":{"sKind":"exec","sPreparedIso":"2001-02-03T04:05:07+00:00",
                "sState":"PREPARED","sTarget":"new-sibling-target"}}}"#;
        let mut jsonExpected: serde_json::Value = serde_json::from_slice(baReplacement).unwrap();
        let jsonBefore: serde_json::Value = serde_json::from_slice(&fs::read(&pathJournal).unwrap()).unwrap();
        assert_eq!(jsonBefore["dictOperations"]["fixture-start"], jsonExpected["dictOperations"]["fixture-start"]);
        let pathReplacement = pathJournal.with_extension("replacement");
        fs::write(&pathReplacement, baReplacement).unwrap();
        fs::rename(pathReplacement, &pathJournal).unwrap();
        let identityLease = LeaseIdentity::fidentityCreateLease("literal-lease-distinct".into());
        recordOwner.frecordPromoteStartJournal(&dictRegistry, &recordReservation, &recordTask,
            &identityLease, PythonString::fsCreateFromUnicode("2001-02-03T04:05:08+00:00")).unwrap();
        let jsonStart = &mut jsonExpected["dictOperations"]["fixture-start"];
        jsonStart["sState"] = serde_json::json!("IN_FLIGHT");
        jsonStart["sInFlightIso"] = serde_json::json!("2001-02-03T04:05:08+00:00");
        jsonStart["sReservationLabel"] = serde_json::json!(recordTask.fsBorrowReservationLabel(&recordReservation).unwrap());
        jsonStart["iHolderPid"] = serde_json::json!(std::process::id());
        let jsonActual: serde_json::Value = serde_json::from_slice(&fs::read(pathJournal).unwrap()).unwrap();
        assert_eq!(jsonActual, jsonExpected);
        fnRequireCanonicalBusy(&recordFixture);
        fnDisposeCanonicalStartFixture(recordFixture, recordOwner);
    }

    #[test]
    fn fnRefusePromotionWhenTheAdoptedPreparationWasReplacedOrCancelled() {
        let identityLease = LeaseIdentity::fidentityCreateLease("literal-lease-distinct".into());
        for sFault in ["replacement-time", "replacement-fields", "added-note", "added-clock", "cancelled", "malformed"] {
            let recordFixture = JournalMutationFixture::frecordCreate();
            let (dictRegistry, mut recordOwner, recordReservation, recordTask) =
                ftIssueCanonicalStartFixture(&recordFixture, true);
            let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
            let pathReplacement = recordFixture.pathControl.join("journal/replacement");
            let mut jsonReplacement: serde_json::Value = serde_json::from_slice(&fs::read(&pathJournal).unwrap()).unwrap();
            let jsonStart = &mut jsonReplacement["dictOperations"]["fixture-start"];
            match sFault {
                "replacement-time" => jsonStart["sPreparedIso"] = serde_json::json!("2001-02-03T04:06:06+00:00"),
                "replacement-fields" => jsonStart["iHolderPid"] = serde_json::json!(7123),
                "added-note" => jsonStart["sNote"] = serde_json::json!("replacement note"),
                "added-clock" => jsonStart["sInFlightIso"] = serde_json::json!("2001-02-03T04:05:07+00:00"),
                "cancelled" => {
                    jsonStart["sState"] = serde_json::json!("CANCEL_REQUESTED");
                    jsonStart["sInFlightIso"] = serde_json::json!("2001-02-03T04:05:07+00:00");
                }
                _ => {}
            }
            let baReplacement = if sFault == "malformed" { b"{".to_vec() }
                else { serde_json::to_vec(&jsonReplacement).unwrap() };
            fs::write(&pathReplacement, &baReplacement).unwrap();
            fs::rename(&pathReplacement, &pathJournal).unwrap();
            let resultPromotion = recordOwner.frecordPromoteStartJournal(&dictRegistry, &recordReservation,
                &recordTask, &identityLease, PythonString::fsCreateFromUnicode("2001-02-03T04:05:08+00:00"));
            assert!(match sFault {
                "replacement-time" | "replacement-fields" | "added-note" | "added-clock" => matches!(resultPromotion,
                    Err(JournalOwnerError::Journal(JournalSessionError::StartPreparationChanged))),
                "cancelled" => matches!(resultPromotion,
                    Err(JournalOwnerError::Journal(JournalSessionError::StartNotPrepared(RecordState::CancelRequested)))),
                _ => matches!(resultPromotion, Err(JournalOwnerError::Journal(JournalSessionError::Unwritable(_)))),
            }, "unexpected promotion result for {sFault}");
            assert_eq!(fs::read(&pathJournal).unwrap(), baReplacement);
            fnRequireCanonicalBusy(&recordFixture);
            fnDisposeCanonicalStartFixture(recordFixture, recordOwner);
        }
    }

    #[test]
    fn fnSettleTheAdoptedStartAndPreserveTheSiblingUnderTheSameLock() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let identityLease = LeaseIdentity::fidentityCreateLease("literal-lease-distinct".into());
        let saRemaining = ["labelled-container"];
        for (bSibling, optionalsaRecheck, optionalsExpectedNote) in [
            (false, Some(&[][..]), None),
            (true, Some(&[][..]), None),
            (true, None, Some("start settlement inconclusive: the Docker daemon stopped answering before the removal could be confirmed")),
            (true, Some(saRemaining.as_slice()), Some("start settlement inconclusive: a container bearing the reservation label survived removal")),
        ] {
            let recordFixture = JournalMutationFixture::frecordCreate();
            let (mut dictRegistry, mut recordOwner, recordReservation, mut recordTask) =
                ftIssueCanonicalStartFixture(&recordFixture, bSibling);
            recordTask.fnRequestCancel(&recordReservation).unwrap();
            let recordSnapshot = recordOwner.frecordBorrowOwnership().clone();
            assert!(matches!(dictRegistry.frecordCaptureOwnership(&ResourceName::fsCreate("fixture-owner".into()),
                &ResourceId::fidentityCreateId("fixture-owner".into())), Err(OwnershipRegistryError::WrongResource)));
            fnRequireCanonicalBusy(&recordFixture);
            let recordDaemon = frecordObserveStartFixture(&recordTask, &recordReservation, Some(&[]), optionalsaRecheck);
            let recordSettled = recordEngine.frecordSettleCanonicalFailedStart(&mut dictRegistry, &mut recordOwner,
                &recordReservation, &recordTask, &identityLease, recordDaemon, (StartFailure::Cancelled, DockerRuntime::Unknown)).unwrap();
            let bClean = optionalsExpectedNote.is_none();
            assert_eq!(recordSettled.optionalresultOwnership, Some(Ok((true, bClean))));
            assert_eq!(dictRegistry.fbReadPoisonPresence(&recordSnapshot), Ok(!bClean));
            assert_eq!(dictRegistry.fbHasLiveDurableTask(&recordSnapshot), Ok(false));
            let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
            let recordReceipt = recordSettled.resultJournal.unwrap();
            if bSibling {
                assert!(recordReceipt.bPublished && recordReceipt.bDirectorySyncSucceeded);
                let jsonActual: serde_json::Value = serde_json::from_slice(&fs::read(&pathJournal).unwrap()).unwrap();
                let mut jsonExpected = serde_json::json!({
                    "dictOperations": {"fixture-sibling": {
                        "sKind": "exec", "sPreparedIso": "2001-02-03T04:05:07+00:00",
                        "sState": "PREPARED", "sTarget": "fixture-output",
                    }},
                    "iSchemaVersion": 1, "sContainerName": "fixture-owner",
                });
                if let Some(sNote) = optionalsExpectedNote {
                    jsonExpected["dictOperations"]["fixture-start"] = serde_json::json!({
                        "sKind": "start", "sPreparedIso": "2001-02-03T04:05:06+00:00",
                        "sState": "NEEDS_RECONCILIATION", "sTarget": "fixture-owner", "sNote": sNote,
                    });
                }
                assert_eq!(jsonActual, jsonExpected);
            } else {
                assert_eq!(recordReceipt.optionalbTargetAbsentAtUnlink, Some(true));
                assert_eq!(fs::read(&pathJournal).unwrap_err().kind(), std::io::ErrorKind::NotFound);
            }
            fnRequireCanonicalBusy(&recordFixture);
            fnDisposeCanonicalStartFixture(recordFixture, recordOwner);
        }
    }

    #[test]
    fn fnRefuseWrongStartCustodyBeforeChangingTheCanonicalFile() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let recordFixture = JournalMutationFixture::frecordCreate();
        let (mut dictRegistry, mut recordOwner, recordReservation, mut recordTask) = ftIssueCanonicalStartFixture(&recordFixture, false);
        recordTask.fnRequestCancel(&recordReservation).unwrap();
        let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
        let baPrepared = fs::read(&pathJournal).unwrap();
        let identityLease = LeaseIdentity::fidentityCreateLease("literal-lease-distinct".into());
        let mut dictForeign = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let (recordForeign, recordForeignReservation) = dictForeign.ftRecordAdoptedStart(
            ResourceName::fsCreate("fixture-owner".into()), ResourceId::fidentityCreateId("fixture-resource-id".into()),
            fidentityCreateOwner(), PythonString::fsCreateFromUnicode("fixture-start")).unwrap();
        let mut recordForeignTask = ReservedStartTask::frecordIssue(&mut dictForeign, &recordForeign, Arc::clone(&recordForeignReservation)).unwrap();
        recordForeignTask.fnRequestCancel(&recordForeignReservation).unwrap();
        let recordDaemon = frecordObserveStartFixture(&recordTask, &recordReservation, Some(&[]), Some(&[]));
        assert!(matches!(recordEngine.frecordSettleCanonicalFailedStart(&mut dictRegistry, &mut recordOwner,
            &recordReservation, &recordForeignTask, &identityLease, recordDaemon, (StartFailure::Cancelled, DockerRuntime::Unknown)),
            Err(BrowserConnectionError::StartTask(OwnedChildRefusal::WrongStartReservation))));
        let recordDaemon = frecordObserveStartFixture(&recordForeignTask, &recordForeignReservation, Some(&[]), Some(&[]));
        assert!(matches!(recordEngine.frecordSettleCanonicalFailedStart(&mut dictRegistry, &mut recordOwner,
            &recordForeignReservation, &recordForeignTask, &identityLease, recordDaemon, (StartFailure::Cancelled, DockerRuntime::Unknown)),
            Err(BrowserConnectionError::Owner(OwnershipRegistryError::StaleStartReservation))));
        let recordDaemon = frecordObserveStartFixture(&recordTask, &recordReservation, Some(&[]), Some(&[]));
        assert!(matches!(recordEngine.frecordSettleCanonicalFailedStart(&mut dictRegistry, &mut recordOwner,
            &recordReservation, &recordTask, &LeaseIdentity::fidentityCreateLease("foreign-lease".into()), recordDaemon, (StartFailure::Cancelled, DockerRuntime::Unknown)),
            Err(BrowserConnectionError::Owner(OwnershipRegistryError::ForeignLease))));
        let recordSuccessor = dictRegistry.frecordReplaceAdoptedOwnership(recordOwner.frecordBorrowOwnership(),
            fidentityCreateOwner()).unwrap();
        let recordDaemon = frecordObserveStartFixture(&recordTask, &recordReservation, Some(&[]), Some(&[]));
        assert!(matches!(recordEngine.frecordSettleCanonicalFailedStart(&mut dictRegistry, &mut recordOwner,
            &recordReservation, &recordTask, &identityLease, recordDaemon, (StartFailure::Cancelled, DockerRuntime::Unknown)),
            Err(BrowserConnectionError::Owner(OwnershipRegistryError::StaleOwnership))));
        assert_eq!(dictRegistry.fnRequireCurrentStartReservation(&recordSuccessor, &recordReservation), Ok(()));
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordSuccessor), Ok(false));
        assert_eq!(fs::read(&pathJournal).unwrap(), baPrepared);
        fnRequireCanonicalBusy(&recordFixture);
        fnDisposeCanonicalStartFixture(recordFixture, recordOwner);
    }

    #[test]
    fn fnDistinguishMissingFailedStartsFromQuarantineAndStalePreparation() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let identityLease = LeaseIdentity::fidentityCreateLease("literal-lease-distinct".into());
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession("literal-browser-distinct".into());
        for sFault in ["missing", "missing-record", "malformed", "different-preparation", "needs-reconciliation"] {
            let recordFixture = JournalMutationFixture::frecordCreate();
            let (mut dictRegistry, mut recordOwner, recordReservation, mut recordTask) =
                ftIssueCanonicalStartFixture(&recordFixture, sFault == "missing-record");
            recordTask.fnRequestCancel(&recordReservation).unwrap();
            let recordSnapshot = recordOwner.frecordBorrowOwnership().clone();
            let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
            let optionalbaExpected = match sFault {
                "missing" => { fs::remove_file(&pathJournal).unwrap(); None }
                "malformed" => { fs::write(&pathJournal, b"{").unwrap(); Some(b"{".to_vec()) }
                _ => {
                    let mut jsonJournal: serde_json::Value = serde_json::from_slice(&fs::read(&pathJournal).unwrap()).unwrap();
                    if sFault == "missing-record" {
                        jsonJournal["dictOperations"].as_object_mut().unwrap().remove("fixture-start").unwrap();
                    } else if sFault == "different-preparation" {
                        jsonJournal["dictOperations"]["fixture-start"]["sPreparedIso"] = serde_json::json!("2001-03-03T04:05:06+00:00");
                    } else {
                        jsonJournal["dictOperations"]["fixture-start"]["sState"] = serde_json::json!("NEEDS_RECONCILIATION");
                    }
                    let baChanged = serde_json::to_vec(&jsonJournal).unwrap();
                    fs::write(&pathJournal, &baChanged).unwrap();
                    Some(baChanged)
                }
            };
            let recordDaemon = frecordObserveStartFixture(&recordTask, &recordReservation, Some(&[]), Some(&[]));
            let recordSettled = recordEngine.frecordSettleCanonicalFailedStart(&mut dictRegistry, &mut recordOwner,
                &recordReservation, &recordTask, &identityLease, recordDaemon, (StartFailure::Cancelled, DockerRuntime::Unknown)).unwrap();
            assert!(matches!((sFault, recordSettled.resultJournal),
                ("missing" | "missing-record", Err(JournalSessionError::Decision(JournalDecisionRefusal::OperationMissing { .. })))
                | ("malformed", Err(JournalSessionError::Unwritable(_)))
                | ("different-preparation", Err(JournalSessionError::StartPreparationChanged))
                | ("needs-reconciliation", Err(JournalSessionError::Decision(JournalDecisionRefusal::NeedsReconciliation { .. })))));
            let bQuarantined = matches!(sFault, "malformed" | "needs-reconciliation");
            let bStale = sFault == "different-preparation";
            assert_eq!(recordSettled.optionalresultOwnership, (!bStale).then_some(Ok((true, !bQuarantined))));
            let recordPoll = dictRegistry.frecordObserveStartPoll(recordSnapshot.fsBorrowResourceName(), Some(&identityBrowser));
            let sLabel = recordTask.fsBorrowReservationLabel(&recordReservation).unwrap();
            if bStale {
                assert!(matches!(recordPoll, StartPollObservation::Pending { optionalsReservationLabel: Some(sCurrent), .. }
                    if sCurrent == sLabel));
            } else {
                let optionalsReason = match sFault {
                    "malformed" => Some("the operation journal is unreadable"),
                    "needs-reconciliation" => Some("this start's journal record already needs reconciliation"),
                    _ => None,
                };
                let sMessage = optionalsReason.map_or_else(|| "The start was cancelled.".to_owned(), |sReason|
                    format!("The start was cancelled. The container could not be proven clean (physical cleanup was conclusive. {sReason}), so it is quarantined; run 'vaibify reconcile' before starting it again."));
                assert_eq!(recordPoll, StartPollObservation::Failed {
                    sReservationLabel: sLabel.into(), bQuarantined, optionalsSafeError: Some(sMessage),
                });
            }
            assert_eq!(dictRegistry.fnRequireCurrentStartReservation(&recordSnapshot, &recordReservation),
                if bStale { Ok(()) } else { Err(OwnershipRegistryError::StaleStartReservation) });
            assert_eq!(dictRegistry.fbReadPoisonPresence(&recordSnapshot), Ok(bQuarantined));
            match optionalbaExpected {
                Some(baExpected) => assert_eq!(fs::read(&pathJournal).unwrap(), baExpected),
                None => assert_eq!(fs::read(&pathJournal).unwrap_err().kind(), std::io::ErrorKind::NotFound),
            }
            fnRequireCanonicalBusy(&recordFixture);
            fnDisposeCanonicalStartFixture(recordFixture, recordOwner);
        }
    }

    #[test]
    fn fnRetainTheReservationAndRealStoreErrorBeforeOwnershipCommit() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let identityLease = LeaseIdentity::fidentityCreateLease("literal-lease-distinct".into());
        for bPhysicalConclusive in [false, true] {
            let recordFixture = JournalMutationFixture::frecordCreate();
            let (mut dictRegistry, mut recordOwner, recordReservation, mut recordTask) = ftIssueCanonicalStartFixture(&recordFixture, true);
            recordTask.fnRequestCancel(&recordReservation).unwrap();
            let recordSnapshot = recordOwner.frecordBorrowOwnership().clone();
            let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
            let baPrepared = fs::read(&pathJournal).unwrap();
            let pathTemporary = pathJournal.with_file_name(format!("fixture-owner.operationJournal.partialWrite.{}", std::process::id()));
            fs::create_dir(&pathTemporary).unwrap();
            let recordDaemon = frecordObserveStartFixture(&recordTask, &recordReservation, Some(&[]),
                bPhysicalConclusive.then_some(&[]));
            let recordSettled = recordEngine.frecordSettleCanonicalFailedStart(&mut dictRegistry, &mut recordOwner,
                &recordReservation, &recordTask, &identityLease, recordDaemon, (StartFailure::Cancelled, DockerRuntime::Unknown)).unwrap();
            assert!(matches!(recordSettled.resultJournal, Err(JournalSessionError::Store(JournalStoreError::Io(errorStore)))
                if errorStore.listIoIssues.iter().any(|errorIssue| errorIssue.recordStage == JournalStoreStage::CreateTemporary)));
            assert_eq!(recordSettled.optionalresultOwnership, None);
            assert_eq!(dictRegistry.fnRequireCurrentStartReservation(&recordSnapshot, &recordReservation), Ok(()));
            assert_eq!(dictRegistry.fbDurableStartIsCurrent(&recordSnapshot, &recordReservation), Ok(true));
            assert_eq!(dictRegistry.fbReadPoisonPresence(&recordSnapshot), Ok(false));
            assert_eq!(fs::read(&pathJournal).unwrap(), baPrepared);
            fnRequireCanonicalBusy(&recordFixture);
            fnDisposeCanonicalStartFixture(recordFixture, recordOwner);
        }
    }

    fn ferrorRequireFreshStartRefusal(
        recordFixture: &JournalMutationFixture, recordSession: JournalSession,
        identityOperation: &OperationIdentity,
    ) -> JournalOwnerFailure {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let errorFailure = CanonicalJournalOwner::ftAdoptCurrentStart(
            recordSession, &mut dictRegistry, fidentityCreateOwner(), identityOperation)
            .err().expect("adoption requires this resource's matching PREPARED start");
        assert!(!errorFailure.fbDidInsertRegistryRecord());
        assert!(matches!(dictRegistry.frecordCaptureOwnership(&ResourceName::fsCreate("fixture-owner".into()),
            &ResourceId::fidentityCreateId("fixture-resource-id".into())),
            Err(OwnershipRegistryError::MissingOwner)));
        fnRequireCanonicalBusy(recordFixture);
        errorFailure
    }

    #[test]
    fn fnBindActualDistinctNameAndIdAndTransferTheSameRealJournalSession() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let recordSession = frecordCreateSession(&recordFixture);
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = CanonicalJournalOwner::frecordAdoptCurrentSession(recordSession,
            &mut dictRegistry, fidentityCreateOwner(), None).unwrap();
        assert!(matches!(dictRegistry.frecordCaptureOwnership(
            &ResourceName::fsCreate("fixture-owner".into()),
            &ResourceId::fidentityCreateId("fixture-owner".into())),
            Err(OwnershipRegistryError::WrongResource)));
        fnRequireCanonicalBusy(&recordFixture);
        let mut recordSession = recordOwner.frecordTakeCurrentSession(&dictRegistry).unwrap_or_else(|_| {
            panic!("actual current owner must transfer its same session")
        });
        let sOperationId = PythonString::fsCreateFromUnicode("owned-operation");
        recordSession.ftPrepareOperation(sOperationId.clone(), KnownOperationKind::Exec,
            PythonString::fsCreateFromUnicode("artifact-distinct"),
            PythonString::fsCreateFromUnicode("2001-02-03T04:05:06+00:00")).unwrap();
        let baActual = fs::read(recordFixture.pathControl.join("journal/fixture-owner.operationJournal")).unwrap();
        const BA_EXPECTED: &[u8] = br#"{
  "dictOperations": {
    "owned-operation": {
      "sKind": "exec",
      "sPreparedIso": "2001-02-03T04:05:06+00:00",
      "sState": "PREPARED",
      "sTarget": "artifact-distinct"
    }
  },
  "iSchemaVersion": 1,
  "sContainerName": "fixture-owner"
}"#;
        assert_eq!(baActual, BA_EXPECTED);
        recordSession.frecordSettleOperation(&sOperationId).unwrap();
        recordSession.frecordIntoLease().fnRelease().unwrap();
        assert!(dictRegistry.frecordCaptureOwnership(&ResourceName::fsCreate("fixture-owner".into()),
            &ResourceId::fidentityCreateId("fixture-resource-id".into())).is_ok());
        recordFixture.fnRemove();
    }

    #[test]
    fn fnKeepCanonicalCustodyDuringFailedStartSettlementAndProtectTheSuccessor() {
        for bTransferred in [false, true] {
            let recordFixture = JournalMutationFixture::frecordCreate();
            let (recordSession, identityOperation) = ftPrepareStartSession(&recordFixture);
            let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
            let jsonPrepared: serde_json::Value = serde_json::from_slice(&fs::read(&pathJournal).unwrap()).unwrap();
            assert_eq!(jsonPrepared, serde_json::json!({
                "dictOperations": {"fixture-start": {
                    "sKind": "start", "sPreparedIso": "2001-02-03T04:05:06+00:00",
                    "sState": "PREPARED", "sTarget": "fixture-owner",
                }},
                "iSchemaVersion": 1, "sContainerName": "fixture-owner",
            }));
            fnRequireCanonicalBusy(&recordFixture);

            let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
            let (mut recordOwner, recordReservation) = CanonicalJournalOwner::ftAdoptCurrentStart(
                recordSession, &mut dictRegistry, fidentityCreateOwner(), &identityOperation).unwrap();
            let recordPrior = recordOwner.frecordBorrowOwnership().clone();
            assert_eq!(recordPrior.ftBorrowBrowserBinding(), ("fixture-owner", "literal-browser-distinct"));
            assert!(dictRegistry.frecordCaptureOwnership(&ResourceName::fsCreate("fixture-owner".into()),
                &ResourceId::fidentityCreateId("fixture-resource-id".into())).is_ok());

            // This fixture prepared a journal entry and never launched a process or created a container.
            let recordSettlement = recordOwner.optionalrecordSession.as_mut().unwrap()
                .frecordSettleOperation(identityOperation.fsBorrowOperationId()).unwrap();
            let bJournalSettled = recordSettlement.bDeletionAttempted
                && recordSettlement.optionalbTargetAbsentAtUnlink == Some(true);
            assert!(bJournalSettled);
            assert!(matches!(fs::metadata(&pathJournal), Err(errorIo) if errorIo.kind() == std::io::ErrorKind::NotFound));
            fnRequireCanonicalBusy(&recordFixture);

            let identityPriorLease = LeaseIdentity::fidentityCreateLease("literal-lease-distinct".into());
            let (recordCurrent, identityCurrentLease) = if bTransferred {
                let identitySuccessorLease = LeaseIdentity::fidentityCreateLease("fixture-successor-lease".into());
                let identitySuccessor = OwnershipIdentity::fidentityRecordOwnership(
                    identityPriorLease.clone(), identitySuccessorLease.clone(),
                    LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal("8").unwrap()),
                    BrowserSessionIdentity::fidentityCreateSession("fixture-successor-browser".into()),
                );
                (dictRegistry.frecordReplaceAdoptedOwnership(&recordPrior, identitySuccessor).unwrap(),
                    identitySuccessorLease)
            } else { (recordPrior.clone(), identityPriorLease.clone()) };

            if bTransferred {
                assert_eq!(dictRegistry.ftSettleFailedStart(&recordPrior, &recordReservation,
                    &identityPriorLease, true, bJournalSettled), Err(OwnershipRegistryError::StaleOwnership));
            }
            assert_eq!(dictRegistry.ftSettleFailedStart(&recordCurrent, &recordReservation,
                &identityCurrentLease, true, bJournalSettled), Ok((true, !bTransferred)));
            fnRequireCanonicalBusy(&recordFixture);

            let resultSession = recordOwner.frecordTakeCurrentSession(&dictRegistry);
            let recordSession = if bTransferred {
                let errorFailure = resultSession.err().expect("the replaced owner must be refused");
                assert!(matches!(errorFailure.ferrorBorrowCause(),
                    JournalOwnerError::Registry(OwnershipRegistryError::StaleOwnership)));
                fnRequireCanonicalBusy(&recordFixture);
                // Recover the retained session for fixture cleanup.
                errorFailure.frecordRecoverSession()
            } else {
                resultSession.unwrap()
            };
            recordSession.frecordIntoLease().fnRelease().unwrap();
            recordFixture.frecordAcquire().unwrap().fnRelease().unwrap();
            recordFixture.fnRemove();
        }
    }

    #[test]
    fn fnRetainFreshStartCustodyWhenTheBrowserAlreadyOwnsAnotherResource() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let sOther = ResourceName::fsCreate("other-name".into());
        let identityOther = ResourceId::fidentityCreateId("other-id".into());
        dictRegistry.fnRecordAdoptedOwner(sOther.clone(), identityOther.clone(),
            fidentityCreateOwner(), Some(PythonString::fsCreateFromUnicode(""))).unwrap();
        let recordPrior = dictRegistry.frecordCaptureOwnership(&sOther, &identityOther).unwrap();

        let (recordSession, identityOperation) = ftPrepareStartSession(&recordFixture);
        let errorFailure = CanonicalJournalOwner::ftAdoptCurrentStart(
            recordSession, &mut dictRegistry, fidentityCreateOwner(), &identityOperation)
            .err().expect("the occupied browser must prevent adoption");
        assert!(matches!(errorFailure.ferrorBorrowCause(),
            JournalOwnerError::Registry(OwnershipRegistryError::SessionAlreadyBound { sHeldName })
            if *sHeldName == sOther));
        assert!(!errorFailure.fbDidInsertRegistryRecord());
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordPrior), Ok(true));
        assert!(matches!(dictRegistry.frecordCaptureOwnership(&ResourceName::fsCreate("fixture-owner".into()),
            &ResourceId::fidentityCreateId("fixture-resource-id".into())), Err(OwnershipRegistryError::MissingOwner)));
        fnRequireCanonicalBusy(&recordFixture);
        let mut recordSession = errorFailure.frecordRecoverSession();
        recordSession.frecordSettleOperation(identityOperation.fsBorrowOperationId()).unwrap();
        recordSession.frecordIntoLease().fnRelease().unwrap();
        recordFixture.frecordAcquire().unwrap().fnRelease().unwrap();
        recordFixture.fnRemove();
    }

    #[test]
    fn fnRefuseFreshStartWhenThePreparedOperationIsMissing() {
        for bKeepOtherStart in [false, true] {
            let recordFixture = JournalMutationFixture::frecordCreate();
            let (mut recordSession, identityOperation) = ftPrepareStartSession(&recordFixture);
            recordSession.frecordSettleOperation(identityOperation.fsBorrowOperationId()).unwrap();
            if bKeepOtherStart {
                recordSession.ftPrepareOperation(
                    PythonString::fsCreateFromUnicode("other-start"), KnownOperationKind::Start,
                    PythonString::fsCreateFromUnicode("fixture-owner"),
                    PythonString::fsCreateFromUnicode("2001-02-03T04:05:06+00:00")).unwrap();
            }
            let errorFailure = ferrorRequireFreshStartRefusal(&recordFixture, recordSession, &identityOperation);
            assert!(matches!(errorFailure.ferrorBorrowCause(), JournalOwnerError::Journal(
                JournalSessionError::Decision(JournalDecisionRefusal::OperationMissing { sOperationId }))
                if sOperationId.fbEqualsUnicode("fixture-start")));
            recordFixture.fnDisposeUncertainLease(errorFailure.frecordRecoverSession().frecordIntoLease());
            recordFixture.fnRemove();
        }
    }

    #[test]
    fn fnRefuseFreshStartWithTheWrongKindTargetOrState() {
        for (recordKind, sTarget, bPromote) in [
            (KnownOperationKind::Exec, "fixture-owner", false),
            (KnownOperationKind::Start, "other-target", false),
            (KnownOperationKind::Start, "fixture-owner", true),
        ] {
            let recordFixture = JournalMutationFixture::frecordCreate();
            let mut recordSession = frecordCreateSession(&recordFixture);
            let (identityOperation, _) = recordSession.ftPrepareOperation(
                PythonString::fsCreateFromUnicode("fixture-start"), recordKind,
                PythonString::fsCreateFromUnicode(sTarget),
                PythonString::fsCreateFromUnicode("2001-02-03T04:05:06+00:00")).unwrap();
            if bPromote {
                let mut recordHolder = HolderUpdate::frecordCreateEmpty();
                recordHolder.fnInsert(HolderField::ReservationLabel(
                    PythonString::fsCreateFromUnicode("fixture-reservation"))).unwrap();
                recordSession.frecordPromoteOperation(identityOperation.fsBorrowOperationId(), &recordHolder,
                    PythonString::fsCreateFromUnicode("2001-02-03T04:06:00+00:00")).unwrap();
            }

            let errorFailure = ferrorRequireFreshStartRefusal(&recordFixture, recordSession, &identityOperation);
            match (recordKind, sTarget, bPromote, errorFailure.ferrorBorrowCause()) {
                (KnownOperationKind::Exec, "fixture-owner", false,
                    JournalOwnerError::Journal(JournalSessionError::WrongStartKind(sKind))) =>
                    assert!(sKind.fbEqualsUnicode("exec")),
                (KnownOperationKind::Start, "other-target", false,
                    JournalOwnerError::Journal(JournalSessionError::WrongStartTarget(sActualTarget))) =>
                    assert!(sActualTarget.fbEqualsUnicode("other-target")),
                (KnownOperationKind::Start, "fixture-owner", true,
                    JournalOwnerError::Journal(JournalSessionError::StartNotPrepared(RecordState::InFlight))) => (),
                _ => panic!("unexpected fresh-start refusal for {recordKind:?}, {sTarget}, {bPromote}: {errorFailure:?}"),
            }
            recordFixture.fnDisposeUncertainLease(errorFailure.frecordRecoverSession().frecordIntoLease());
            recordFixture.fnRemove();
        }
    }

    #[test]
    fn fnRefuseFreshStartAfterAWriteFailureDespiteAMatchingPreparedRecord() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let (mut recordSession, identityOperation) = ftPrepareStartSession(&recordFixture);
        let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
        let baPrepared = fs::read(&pathJournal).unwrap();
        let pathTemporary = pathJournal.with_extension(format!("operationJournal.partialWrite.{}", std::process::id()));
        fs::create_dir(&pathTemporary).unwrap();
        assert!(matches!(recordSession.ftPrepareOperation(
            PythonString::fsCreateFromUnicode("other-start"), KnownOperationKind::Start,
            PythonString::fsCreateFromUnicode("fixture-owner"),
            PythonString::fsCreateFromUnicode("2001-02-03T04:06:00+00:00")),
            Err(JournalSessionError::Store(JournalStoreError::Io(_)))));
        fs::remove_dir(&pathTemporary).unwrap();

        let errorFailure = ferrorRequireFreshStartRefusal(&recordFixture, recordSession, &identityOperation);
        assert!(matches!(errorFailure.ferrorBorrowCause(),
            JournalOwnerError::Journal(JournalSessionError::Admission(errorResource))
            if errorResource.optionalerrorRefusal == Some(JournalResourceRefusal::WriteUncertain)));
        assert_eq!(fs::read(&pathJournal).unwrap(), baPrepared);
        recordFixture.fnDisposeUncertainLease(errorFailure.frecordRecoverSession().frecordIntoLease());
        recordFixture.fnRemove();
    }

    #[tokio::test]
    async fn fnDeliverSettledFailureOnlyToItsInitiatorUntilAcknowledged() {
        use vaibify_runtime::ownershipRegistry::StartRetryObservation::{NoPriorFailure, UnacknowledgedFailure};

        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let recordIssued = frecordRedeemClaimFixture(&recordEngine);
        let recordPeer = frecordRedeemClaimFixture(&recordEngine);
        let sCredential = recordIssued.fsBorrowCredential();
        let sOther = recordPeer.fsBorrowCredential();
        let identityLease = LeaseIdentity::fidentityCreateLease("fixture-lease".into());
        for bQuarantined in [false, true] {
            let recordFixture = JournalMutationFixture::frecordCreate();
            let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
            let (mut recordOwner, recordStart, mut recordTask) = ftAdoptSupervisedStartFixture(
                &recordFixture, &mut dictRegistry, &recordEngine, &recordIssued, &identityLease);
            recordEngine.fnRegisterAdmittedStart(&mut dictRegistry, &recordOwner, &recordStart, &recordTask, &identityLease).unwrap();
            recordTask.fnRequestCancel(&recordStart).unwrap();
            let sLabel = recordTask.fsBorrowReservationLabel(&recordStart).unwrap();
            let recordDaemon = frecordObserveStartFixture(&recordTask, &recordStart,
                if bQuarantined { None } else { Some(&[]) }, Some(&[]));
            let recordFailure = StartFailure::Launch { sDisplayMessage: "  fixture failure  ", sExceptionName: "RuntimeError" };
            let recordSettled = recordEngine.frecordSettleCanonicalFailedStart(&mut dictRegistry, &mut recordOwner,
                &recordStart, &recordTask, &identityLease, recordDaemon, (recordFailure, DockerRuntime::Unknown)).unwrap();
            assert_eq!(recordSettled.optionalresultOwnership, Some(Ok((true, !bQuarantined))));
            let sName = recordOwner.frecordBorrowOwnership().fsBorrowResourceName();
            let sError = if bQuarantined {
                "Start of 'fixture-owner' failed: fixture failure The container could not be proven clean (the Docker daemon did not answer the reservation-label query), so it is quarantined; run 'vaibify reconcile' before starting it again."
            } else { "Start of 'fixture-owner' failed: fixture failure" };
            assert_eq!(recordEngine.ftCheckBrowserStartRetry(&mut dictRegistry, sName, sOther, Some(sLabel)),
                Ok((NoPriorFailure, false)));
            for _ in 0..2 {
                assert_eq!(recordEngine.frecordObserveBrowserStartPoll(&mut dictRegistry, sName, sOther),
                    Ok(StartPollObservation::Denied));
                let recordPoll = recordEngine.frecordObserveBrowserStartPoll(&mut dictRegistry, sName, sCredential).unwrap();
                crate::nativeBootstrapHttp::fnRequirePollHttpReply(sName, recordPoll, 200, serde_json::json!({
                    "sName": "fixture-owner", "sState": "FAILED", "sReservationId": sLabel,
                    "sError": sError, "bQuarantined": bQuarantined,
                })).await;
            }
            assert_eq!(recordEngine.ftCheckBrowserStartRetry(&mut dictRegistry, sName, sCredential, None),
                Ok((UnacknowledgedFailure, false)));
            assert_eq!(recordEngine.ftCheckBrowserStartRetry(&mut dictRegistry, sName, sCredential, Some(sLabel)),
                Ok((NoPriorFailure, true)));
            assert!(matches!(recordEngine.frecordObserveBrowserStartPoll(&mut dictRegistry, sName, sCredential),
                Ok(StartPollObservation::Owned { .. })));
            assert_eq!(dictRegistry.fbReadPoisonPresence(recordOwner.frecordBorrowOwnership()), Ok(bQuarantined));
            fnDisposeCanonicalStartFixture(recordFixture, recordOwner);
        }
    }

    fn frecordRedeemClaimFixture(recordEngine: &BrowserBootstrapEngine) -> BootstrapIssuedSession {
        let recordCapability = recordEngine.foptionalsMintBootstrapCapability(false).unwrap().unwrap();
        recordEngine.foptionalrecordRedeemCapability(recordCapability.fsBorrowCapability()).unwrap().unwrap()
    }

    fn fidentityCreateClaimFixture(sSession: &str, sLease: &str) -> OwnershipIdentity {
        OwnershipIdentity::fidentityRecordOwnership(
            LeaseIdentity::fidentityCreateLease(S_NO_PRIOR_OWNER.into()), LeaseIdentity::fidentityCreateLease(sLease.into()),
            LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal("7").unwrap()),
            BrowserSessionIdentity::fidentityCreateSession(sSession.into()),
        )
    }

    fn ftCreateSameLeaseClaimFixture(recordEngine: &BrowserBootstrapEngine) -> (
        JournalMutationFixture, Arc<Mutex<CanonicalJournalOwner>>, Arc<Mutex<RuntimeOwnershipRegistry>>,
        OwnershipSnapshot, BootstrapIssuedSession, LeaseIdentity,
    ) {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let recordIssued = frecordRedeemClaimFixture(recordEngine);
        let identityLease = LeaseIdentity::fidentityCreateLease("fixture-claim-lease".into());
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession(recordIssued.fsBorrowSessionId().into());
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = CanonicalJournalOwner::frecordAdoptCurrentSessionWithContainerId(
            frecordCreateSession(&recordFixture), &mut dictRegistry,
            fidentityCreateClaimFixture(recordIssued.fsBorrowSessionId(), "fixture-claim-lease"), None, Some(S_CLAIM_FIRST_ID.into()),
        ).unwrap();
        let recordExpected = recordOwner.frecordBorrowOwnership().clone();
        let recordSocket = dictRegistry.frecordOpenBrowserConnection(&recordExpected, &identityBrowser,
            &identityLease, BrowserLane::Pipeline).unwrap();
        assert!(dictRegistry.fnRecordBrowserDisconnect(recordSocket).is_ok());
        (recordFixture, Arc::new(Mutex::new(recordOwner)), Arc::new(Mutex::new(dictRegistry)),
            recordExpected, recordIssued, identityLease)
    }

    #[tokio::test]
    async fn fnRetainTheOwnerAndPhysicalLockUntilTheDrainedJournalIsClear() {
        use crate::journalResourceLease::operatingSystem::fnAcquireCanonicalLock;
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let (recordFixture, lockOwner, lockRegistry, recordExpected, recordIssued, identityLease) =
            ftCreateSameLeaseClaimFixture(&recordEngine);
        let mut recordOwner = Arc::try_unwrap(lockOwner).unwrap().into_inner();
        let mut dictRegistry = Arc::try_unwrap(lockRegistry).ok().unwrap().into_inner();
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession(recordIssued.fsBorrowSessionId().into());
        let fileContender = fs::File::open(recordFixture.pathControl.join("locks/fixture-owner.lock")).unwrap();
        let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
        let sOperation = PythonString::fsCreateFromUnicode("fixture-never-launched");
        recordOwner.optionalrecordSession.as_mut().unwrap().ftPrepareOperation(
            sOperation.clone(), KnownOperationKind::Exec, PythonString::fsCreateFromUnicode("artifact"),
            PythonString::fsCreateFromUnicode("2001-02-03T04:05:06+00:00")).unwrap();
        let baPrepared = fs::read(&pathJournal).unwrap();
        let (mut recordOwner, errorRelease) = recordOwner.fnReleaseDrainedFixture(
            &mut dictRegistry, &identityBrowser, &identityLease).unwrap_err();
        assert!(matches!(errorRelease, JournalOwnerError::Resource(errorResource)
            if errorResource.optionalerrorRefusal == Some(JournalResourceRefusal::PriorJournalUnsettled)));
        assert_eq!(dictRegistry.fbBrowserSessionOwnsLease(&recordExpected, &identityBrowser, &identityLease), Ok(true));
        assert_eq!(fnAcquireCanonicalLock(&fileContender).unwrap_err().kind(), std::io::ErrorKind::WouldBlock);
        assert_eq!(fs::read(&pathJournal).unwrap(), baPrepared);

        recordOwner.optionalrecordSession.as_mut().unwrap().frecordSettleOperation(&sOperation).unwrap();
        recordOwner.fnReleaseDrainedFixture(&mut dictRegistry, &identityBrowser, &identityLease).unwrap().unwrap();
        assert_eq!(dictRegistry.frecordReadBrowserActivity(&recordExpected), Err(OwnershipRegistryError::MissingOwner));
        assert!(dictRegistry.foptionaltCaptureBrowserOwner(&identityBrowser).is_none());
        fnAcquireCanonicalLock(&fileContender).unwrap();
        fileContender.unlock().unwrap();
        crate::journalDiskCapture::operatingSystem::fnCloseFile(fileContender).unwrap();
        recordFixture.fnRemove();
    }

    #[tokio::test]
    async fn fnApplyQuitAndDeadlineInTheirClaimQueueOrder() {
        let recordEngine = Arc::new(BrowserBootstrapEngine::frecordCreate());
        let (recordFixture, lockProject, lockRegistry, recordExpected, recordIssued, identityLease) =
            ftCreateSameLeaseClaimFixture(&recordEngine);
        let sCredential = recordIssued.fsBorrowCredential();
        let recordBefore = lockRegistry.lock().await.frecordReadBrowserActivity(&recordExpected).unwrap();
        let pathLifecycle = recordFixture.pathControl.join("lifecycleLocks/fixture-owner.lock");
        let lockWaiting = lockProject.lock().await;
        let sGateId = recordEngine.fsCloseAdmissions(None).unwrap();
        {
            let futureClaim = CanonicalJournalOwner::fnClaimWithSameBrowserLease(
                &lockProject, &lockRegistry, &recordExpected, &recordEngine, sCredential, &identityLease, Some(Instant::now()),
            );
            tokio::pin!(futureClaim);
            assert!(matches!(futures_util::poll!(&mut futureClaim), std::task::Poll::Ready(Err(
                JournalOwnerError::BrowserClaim(BrowserConnectionError::QuitAdmissionsClosed)))));
        }
        recordEngine.fnReopenAdmissions(&sGateId).unwrap();
        let mut futureClaim = Box::pin(CanonicalJournalOwner::fnClaimWithSameBrowserLease(
            &lockProject, &lockRegistry, &recordExpected, &recordEngine, sCredential, &identityLease, Some(Instant::now()),
        ));
        assert!(futures_util::poll!(&mut futureClaim).is_pending());
        recordEngine.fnCloseAppMutationAdmissions().unwrap();
        let _ = recordEngine.fsCloseAdmissions(None).unwrap();
        drop(lockWaiting);
        assert!(matches!(futureClaim.as_mut().await, Err(JournalOwnerError::ClaimRetryExpired)));
        assert_eq!(lockRegistry.lock().await.frecordReadBrowserActivity(&recordExpected), Ok(recordBefore));
        assert!(!pathLifecycle.exists());
        drop(futureClaim);
        fnDisposeCanonicalStartFixture(recordFixture, Arc::try_unwrap(lockProject).unwrap().into_inner());
    }

    #[tokio::test]
    async fn fnRecheckSameLeaseClaimAfterTheRegistryWaitBeforeRefreshing() {
        for sCase in ["stable", "quit", "app-closed", "revoked", "stale", "wrong-lease", "copied-lease", "poisoned"] {
            let recordEngine = Arc::new(BrowserBootstrapEngine::frecordCreate());
            let (recordFixture, lockProject, lockRegistry, recordExpected, recordIssued, identityLease) =
                ftCreateSameLeaseClaimFixture(&recordEngine);
            let recordPeer = frecordRedeemClaimFixture(&recordEngine);
            let sCredential = if sCase == "copied-lease" {
                assert_ne!(recordPeer.fsBorrowSessionId(), recordIssued.fsBorrowSessionId());
                assert!(recordEngine.fbValidateCredential(recordPeer.fsBorrowCredential()).unwrap());
                recordPeer.fsBorrowCredential()
            } else { recordIssued.fsBorrowCredential() };
            let mut lockWaiting = lockRegistry.lock().await;
            let recordBefore = lockWaiting.frecordReadBrowserActivity(&recordExpected).unwrap();
            let identityPresented = if sCase == "wrong-lease" {
                LeaseIdentity::fidentityCreateLease("wrong-lease".into())
            } else { identityLease };
            let mut futureClaim = Box::pin(CanonicalJournalOwner::fnClaimWithSameBrowserLease(
                &lockProject, &lockRegistry, &recordExpected, &recordEngine, sCredential, &identityPresented, None,
            ));
            assert!(futures_util::poll!(&mut futureClaim).is_pending());
            assert!(lockProject.try_lock().is_err());
            let recordCurrent = match sCase {
                "quit" => { let _ = recordEngine.fsCloseAdmissions(None).unwrap(); recordExpected.clone() }
                "app-closed" => { recordEngine.fnCloseAppMutationAdmissions().unwrap(); recordExpected.clone() }
                "revoked" => {
                    assert!(recordEngine.fbRevokeSessionWithNotice(recordIssued.fsBorrowSessionId(), "fixture revoked", "").unwrap());
                    lockWaiting.fnRecordPoison(&recordExpected, PythonString::fsCreateFromUnicode("fixture poison")).unwrap();
                    recordExpected.clone()
                }
                "poisoned" => {
                    lockWaiting.fnRecordPoison(&recordExpected, PythonString::fsCreateFromUnicode("fixture poison")).unwrap();
                    recordExpected.clone()
                }
                "stale" => lockWaiting.frecordReplaceAdoptedOwnership(&recordExpected,
                    fidentityCreateClaimFixture(recordIssued.fsBorrowSessionId(), "fixture-claim-lease")).unwrap(),
                _ => recordExpected.clone(),
            };
            let recordExpectedActivity = lockWaiting.frecordReadBrowserActivity(&recordCurrent).unwrap();
            drop(lockWaiting);
            let resultClaim = futureClaim.as_mut().await;
            match sCase {
                "stable" => resultClaim.unwrap(),
                "quit" => assert!(matches!(resultClaim, Err(JournalOwnerError::BrowserClaim(BrowserConnectionError::QuitAdmissionsClosed)))),
                "app-closed" => assert!(matches!(resultClaim, Err(JournalOwnerError::BrowserClaim(BrowserConnectionError::ShuttingDown)))),
                "revoked" => assert!(matches!(resultClaim, Err(JournalOwnerError::BrowserClaim(BrowserConnectionError::InvalidCredential)))),
                "stale" => assert!(matches!(resultClaim, Err(JournalOwnerError::Registry(OwnershipRegistryError::StaleOwnership)))),
                "poisoned" => assert!(matches!(resultClaim, Err(JournalOwnerError::BrowserClaim(
                    BrowserConnectionError::Owner(OwnershipRegistryError::Poisoned))))),
                _ => assert!(matches!(resultClaim, Err(JournalOwnerError::Registry(OwnershipRegistryError::ForeignLease)))),
            }
            let recordAfter = lockRegistry.lock().await.frecordReadBrowserActivity(&recordCurrent).unwrap();
            let pathLifecycle = recordFixture.pathControl.join("lifecycleLocks/fixture-owner.lock");
            if sCase == "stable" {
                assert!(recordAfter.optionalrecordLastChange > recordBefore.optionalrecordLastChange);
                let jsonHolder: serde_json::Value = serde_json::from_slice(&fs::read(pathLifecycle).unwrap()).unwrap();
                assert_eq!(jsonHolder["sOperation"], "checked");
                assert_eq!(jsonHolder["sProjectName"], "fixture-owner");
                assert_eq!(jsonHolder["iPid"].as_u64(), Some(u64::from(std::process::id())));
                let identityBrowser = BrowserSessionIdentity::fidentityCreateSession(recordIssued.fsBorrowSessionId().into());
                assert_eq!(lockRegistry.lock().await.frecordObserveStartPoll(
                    &ResourceName::fsCreate("fixture-owner".into()), Some(&identityBrowser),
                ), StartPollObservation::Owned { optionalsContainerId: Some(S_CLAIM_FIRST_ID.into()) });
            } else {
                assert_eq!(recordAfter, recordExpectedActivity);
                assert_eq!(pathLifecycle.exists(), matches!(sCase, "revoked" | "wrong-lease" | "copied-lease" | "poisoned"));
            }
            fnRequireCanonicalBusy(&recordFixture);
            drop(futureClaim);
            fnDisposeCanonicalStartFixture(recordFixture, Arc::try_unwrap(lockProject).unwrap().into_inner());
        }
    }

    #[tokio::test]
    async fn fnRefuseSameLeaseClaimWhenLifecycleIsBusyOrCanonicalAdmissionIsStale() {
        use crate::journalResourceLease::operatingSystem::fnAcquireCanonicalLock;
        use std::os::unix::fs::OpenOptionsExt;

        let recordEngine = Arc::new(BrowserBootstrapEngine::frecordCreate());
        let (recordFixture, lockProject, lockRegistry, recordExpected, recordIssued, identityLease) =
            ftCreateSameLeaseClaimFixture(&recordEngine);
        let recordBefore = lockRegistry.lock().await.frecordReadBrowserActivity(&recordExpected).unwrap();
        lockRegistry.lock().await.fnRecordPoison(
            &recordExpected, PythonString::fsCreateFromUnicode("fixture poison"),
        ).unwrap();
        let pathLifecycle = recordFixture.pathControl.join("lifecycleLocks/fixture-owner.lock");
        let fileHolder = fs::OpenOptions::new().read(true).write(true).create_new(true).mode(0o600).open(&pathLifecycle).unwrap();
        let baHolder = br#"{"sOperation":"started","iPid":2345}"#;
        fnAcquireCanonicalLock(&fileHolder).unwrap();
        fs::write(&pathLifecycle, baHolder).unwrap();
        let sCredential = recordIssued.fsBorrowCredential();
        let resultClaim = CanonicalJournalOwner::fnClaimWithSameBrowserLease(
            &lockProject, &lockRegistry, &recordExpected, &recordEngine, sCredential, &identityLease, None,
        ).await;
        assert!(matches!(resultClaim, Err(JournalOwnerError::ClaimLifecycle(ClaimLifecycleLockError::Busy {
            sOperation: "started", iHolderPid: 2345,
        }))));
        assert_eq!(fs::read(&pathLifecycle).unwrap(), baHolder);
        drop(fileHolder);
        fs::remove_file(&pathLifecycle).unwrap();
        recordFixture.fnRevoke();
        let resultClaim = CanonicalJournalOwner::fnClaimWithSameBrowserLease(
            &lockProject, &lockRegistry, &recordExpected, &recordEngine, sCredential, &identityLease, None,
        ).await;
        assert!(matches!(resultClaim, Err(JournalOwnerError::ClaimLifecycle(ClaimLifecycleLockError::Canonical(errorAdmission)))
            if errorAdmission.optionalerrorRefusal == Some(JournalResourceRefusal::StaleAdmission)));
        assert!(!pathLifecycle.exists());
        assert_eq!(lockRegistry.lock().await.frecordReadBrowserActivity(&recordExpected), Ok(recordBefore));
        fnRequirePhysicalClaimLockHeld(&recordFixture);
        fnDisposeCanonicalStartFixture(recordFixture, Arc::try_unwrap(lockProject).unwrap().into_inner());
    }

    #[test]
    fn fnRecheckQuitAndStickyShutdownBeforeAQueuedProbeWrites() {
        let recordRuntime = frecordCreateSingleWorkerRuntime();
        recordRuntime.block_on(async {
            for bSticky in [false, true] {
                let recordEngine = Arc::new(BrowserBootstrapEngine::frecordCreate());
                let (recordFixture, lockProject, lockRegistry, recordExpected, recordIssued, identityLease) =
                    ftCreateSameLeaseClaimFixture(&recordEngine);
                let recordBefore = lockRegistry.lock().await.frecordReadBrowserActivity(&recordExpected).unwrap();
                let pathLifecycle = recordFixture.pathControl.join("lifecycleLocks/fixture-owner.lock");
                let (taskBlocking, recordRelease) = ftOccupyJournalWorker().await;
                let mut futureClaim = Box::pin(CanonicalJournalOwner::fnClaimWithSameBrowserLease(
                    &lockProject, &lockRegistry, &recordExpected, &recordEngine, recordIssued.fsBorrowCredential(), &identityLease, None,
                ));
                assert!(futures_util::poll!(&mut futureClaim).is_pending());
                assert!(lockProject.try_lock().is_err());
                assert!(lockRegistry.try_lock().is_err());
                let errorExpected = if bSticky {
                    recordEngine.fnCloseAppMutationAdmissions().unwrap();
                    BrowserConnectionError::ShuttingDown
                } else {
                    let _ = recordEngine.fsCloseAdmissions(None).unwrap();
                    BrowserConnectionError::QuitAdmissionsClosed
                };
                recordRelease.send(()).unwrap();
                taskBlocking.await.unwrap();
                let resultClaim = tokio::time::timeout(Duration::from_secs(3), futureClaim.as_mut()).await.unwrap();
                assert!(matches!(resultClaim, Err(JournalOwnerError::BrowserClaim(errorBrowser)) if errorBrowser == errorExpected));
                assert!(!pathLifecycle.exists());
                assert_eq!(lockRegistry.lock().await.frecordReadBrowserActivity(&recordExpected), Ok(recordBefore));
                fnRequireCanonicalBusy(&recordFixture);
                drop(futureClaim);
                fnDisposeCanonicalStartFixture(recordFixture, Arc::try_unwrap(lockProject).unwrap().into_inner());
            }
        });
    }

    #[test]
    fn fnCancelAQueuedClaimWithoutWritingALifecycleMarker() {
        let recordRuntime = frecordCreateSingleWorkerRuntime();
        recordRuntime.block_on(async {
            let recordEngine = Arc::new(BrowserBootstrapEngine::frecordCreate());
            let (recordFixture, lockProject, lockRegistry, recordExpected, recordIssued, identityLease) =
                ftCreateSameLeaseClaimFixture(&recordEngine);
            let recordBefore = lockRegistry.lock().await.frecordReadBrowserActivity(&recordExpected).unwrap();
            let pathLifecycle = recordFixture.pathControl.join("lifecycleLocks/fixture-owner.lock");
            let (taskBlocking, recordRelease) = ftOccupyJournalWorker().await;

            let mut futureClaim = Box::pin(CanonicalJournalOwner::fnClaimWithSameBrowserLease(
                &lockProject, &lockRegistry, &recordExpected, &recordEngine, recordIssued.fsBorrowCredential(), &identityLease, None,
            ));
            assert!(futures_util::poll!(&mut futureClaim).is_pending());
            drop(futureClaim);
            assert!(lockProject.try_lock().is_err());
            assert!(lockRegistry.try_lock().is_err());
            assert!(!pathLifecycle.exists());
            fnRequireCanonicalBusy(&recordFixture);

            recordRelease.send(()).unwrap();
            taskBlocking.await.unwrap();
            let lockOwner = tokio::time::timeout(Duration::from_secs(3), lockProject.lock()).await.unwrap();
            assert_eq!(lockRegistry.lock().await.frecordReadBrowserActivity(&recordExpected), Ok(recordBefore));
            assert!(!pathLifecycle.exists());
            drop(lockOwner);
            fnDisposeCanonicalStartFixture(recordFixture, Arc::try_unwrap(lockProject).unwrap().into_inner());
        });
    }

    #[test]
    fn fnKeepStartedProbeCustodyAndSkipACanceledRefresh() {
        let recordRuntime = frecordCreateSingleWorkerRuntime();
        recordRuntime.block_on(async {
            let recordEngine = Arc::new(BrowserBootstrapEngine::frecordCreate());
            let (recordFixture, lockProject, lockRegistry, recordExpected, recordIssued, identityLease) =
                ftCreateSameLeaseClaimFixture(&recordEngine);
            let recordBefore = lockRegistry.lock().await.frecordReadBrowserActivity(&recordExpected).unwrap();
            let pathLifecycle = recordFixture.pathControl.join("lifecycleLocks/fixture-owner.lock");
            let (taskBlocking, recordRelease) = ftOccupyJournalWorker().await;
            let mut futureClaim = Box::pin(CanonicalJournalOwner::fnClaimWithSameBrowserLease(
                &lockProject, &lockRegistry, &recordExpected, &recordEngine, recordIssued.fsBorrowCredential(), &identityLease, None,
            ));
            assert!(futures_util::poll!(&mut futureClaim).is_pending());
            assert!(!pathLifecycle.exists());
            recordRelease.send(()).unwrap();
            taskBlocking.await.unwrap();
            tokio::time::timeout(Duration::from_secs(3), async {
                while !pathLifecycle.exists() {
                    assert!(lockProject.try_lock().is_err());
                    assert!(lockRegistry.try_lock().is_err());
                    tokio::time::sleep(Duration::from_millis(1)).await;
                }
            }).await.unwrap();
            assert!(lockProject.try_lock().is_err());
            assert!(lockRegistry.try_lock().is_err());
            drop(futureClaim);
            let lockOwner = tokio::time::timeout(Duration::from_secs(3), lockProject.lock()).await.unwrap();
            let jsonHolder: serde_json::Value = serde_json::from_slice(&fs::read(&pathLifecycle).unwrap()).unwrap();
            assert_eq!(jsonHolder["sOperation"], "checked");
            assert_eq!(lockRegistry.lock().await.frecordReadBrowserActivity(&recordExpected), Ok(recordBefore));
            fnRequireCanonicalBusy(&recordFixture);
            drop(lockOwner);
            fnDisposeCanonicalStartFixture(recordFixture, Arc::try_unwrap(lockProject).unwrap().into_inner());
        });
    }

    #[test]
    fn fnRequireCurrentAuthorityAfterAnAdmittedClaimProbe() {
        let recordRuntime = frecordCreateSingleWorkerRuntime();
        recordRuntime.block_on(async {
            for sCase in ["quit", "expired", "stale", "late"] {
                let recordEngine = Arc::new(BrowserBootstrapEngine::frecordCreate());
                let (recordFixture, lockProject, lockRegistry, recordExpected, recordIssued, identityLease) =
                    ftCreateSameLeaseClaimFixture(&recordEngine);
                let recordBefore = lockRegistry.lock().await.frecordReadBrowserActivity(&recordExpected).unwrap();
                let pathLifecycle = recordFixture.pathControl.join("lifecycleLocks/fixture-owner.lock");
                let (taskBlocking, recordRelease) = ftOccupyJournalWorker().await;
                let recordDeadline = Instant::now() + Duration::from_secs(1);
                let mut futureClaim = Box::pin(CanonicalJournalOwner::fnClaimWithSameBrowserLease(
                    &lockProject, &lockRegistry, &recordExpected, &recordEngine, recordIssued.fsBorrowCredential(),
                    &identityLease, Some(recordDeadline),
                ));
                assert!(futures_util::poll!(&mut futureClaim).is_pending());
                assert!(!pathLifecycle.exists());
                recordRelease.send(()).unwrap();
                taskBlocking.await.unwrap();
                // The only blocking worker must finish the queued probe before running this sentinel.
                tokio::time::timeout(Duration::from_secs(3), tokio::task::spawn_blocking(|| ())).await.unwrap().unwrap();
                let jsonHolder: serde_json::Value = serde_json::from_slice(&fs::read(&pathLifecycle).unwrap()).unwrap();
                assert_eq!(jsonHolder["sOperation"], "checked");
                match sCase {
                    "quit" => { recordEngine.fsCloseAdmissions(None).unwrap(); }
                    "expired" => assert!(recordEngine.fbRevokeSessionWithNotice(
                        recordIssued.fsBorrowSessionId(), "fixture revoked", "").unwrap()),
                    "stale" => recordFixture.fnRevoke(),
                    _ => {
                        tokio::time::sleep_until(tokio::time::Instant::from_std(recordDeadline)).await;
                        assert!(Instant::now() >= recordDeadline);
                    }
                }
                let resultClaim = futureClaim.as_mut().await;
                let recordAfter = lockRegistry.lock().await.frecordReadBrowserActivity(&recordExpected).unwrap();
                if sCase == "late" {
                    resultClaim.unwrap();
                    assert!(recordAfter.optionalrecordLastChange > recordBefore.optionalrecordLastChange);
                } else {
                    match (sCase, resultClaim) {
                        ("quit", Err(JournalOwnerError::BrowserClaim(BrowserConnectionError::QuitAdmissionsClosed))) => (),
                        ("expired", Err(JournalOwnerError::BrowserClaim(BrowserConnectionError::InvalidCredential))) => (),
                        ("stale", Err(JournalOwnerError::Resource(errorAdmission)))
                            if errorAdmission.optionalerrorRefusal == Some(JournalResourceRefusal::StaleAdmission) => (),
                        _ => panic!("unexpected claim result after {sCase}"),
                    }
                    assert_eq!(recordAfter, recordBefore);
                }
                fnRequirePhysicalClaimLockHeld(&recordFixture);
                drop(futureClaim);
                fnDisposeCanonicalStartFixture(recordFixture, Arc::try_unwrap(lockProject).unwrap().into_inner());
            }
        });
    }

    #[tokio::test]
    async fn fnGrantFreshHostLeaseOnlyToTheAuthenticatedCanonicalOwner() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let recordIssued = frecordRedeemClaimFixture(&recordEngine);
        let recordPeer = frecordRedeemClaimFixture(&recordEngine);
        let sCredential = recordIssued.fsBorrowCredential();
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession(
            recordEngine.foptionalsAuthenticateCredential(sCredential).unwrap().unwrap());
        assert!(identityBrowser.fsBorrowSessionId() != recordPeer.fsBorrowSessionId());

        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let sName = ResourceName::fsCreate("fixture-owner".into());
        let identityResource = ResourceId::fidentityCreateId("fixture-resource-id".into());
        let recordTarget = ClaimTargetObservation::frecordObserve(sName.clone(), ClaimProjectMode::Host).await.unwrap();
        let (recordOwner, identityLease) = CanonicalJournalOwner::ftAdoptAuthenticatedHostClaim(
            frecordCreateSession(&recordFixture), &mut dictRegistry, &identityBrowser,
            &recordTarget, &recordEngine, sCredential,
        ).unwrap();
        assert!(!identityLease.fbIsEmpty());
        for sUnrelated in [sCredential, identityBrowser.fsBorrowSessionId(), S_NO_PRIOR_OWNER] {
            assert!(identityLease != LeaseIdentity::fidentityCreateLease(sUnrelated.into()));
        }
        assert_eq!(dictRegistry.foptionaliReadOwnerGeneration(&sName).unwrap()
            .fiBorrowGeneration().fsBorrowCanonicalDecimal(), "1");
        assert!(dictRegistry.frecordCaptureOwnership(&sName, &identityResource).is_ok());
        assert!(matches!(dictRegistry.frecordCaptureOwnership(&sName,
            &ResourceId::fidentityCreateId("fixture-owner".into())), Err(OwnershipRegistryError::WrongResource)));
        assert_eq!(recordEngine.frecordObserveBrowserStartPoll(&mut dictRegistry, &sName, sCredential),
            Ok(StartPollObservation::Owned { optionalsContainerId: Some("fixture-owner".into()) }));

        let recordSnapshot = recordOwner.frecordBorrowOwnership();
        assert!(matches!(recordEngine.ftOpenBrowserConnection(&mut dictRegistry, recordSnapshot,
            recordPeer.fsBorrowCredential(), &identityLease, BrowserLane::Pipeline, false),
            Err(BrowserConnectionError::Owner(OwnershipRegistryError::ForeignLease))));
        let identityUnrelatedLease = fidentityMintHostClaimLease().unwrap();
        assert!(matches!(recordEngine.ftOpenBrowserConnection(&mut dictRegistry, recordSnapshot,
            sCredential, &identityUnrelatedLease, BrowserLane::Pipeline, false),
            Err(BrowserConnectionError::Owner(OwnershipRegistryError::ForeignLease))));
        let (recordConnection, _) = recordEngine.ftOpenBrowserConnection(&mut dictRegistry, recordSnapshot,
            sCredential, &identityLease, BrowserLane::Pipeline, false).unwrap();
        assert!(dictRegistry.fnRecordBrowserDisconnect(recordConnection).is_ok());
        fnRequireCanonicalBusy(&recordFixture);
        fnDisposeCanonicalStartFixture(recordFixture, recordOwner);
    }

    #[tokio::test]
    async fn fnKeepFreshHostSessionAcrossARealLifecycleHolderAndRetry() {
        use crate::journalResourceLease::{fixtures::JournalPythonControl, operatingSystem::fnAcquireCanonicalLock};
        use std::os::unix::fs::MetadataExt;

        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let recordIssued = frecordRedeemClaimFixture(&recordEngine);
        let recordRevoked = frecordRedeemClaimFixture(&recordEngine);
        let sCredential = recordIssued.fsBorrowCredential();
        let sRevokedCredential = recordRevoked.fsBorrowCredential();
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession(
            recordEngine.foptionalsAuthenticateCredential(sCredential).unwrap().unwrap());
        let identityRevoked = BrowserSessionIdentity::fidentityCreateSession(
            recordEngine.foptionalsAuthenticateCredential(sRevokedCredential).unwrap().unwrap());
        assert!(identityBrowser != identityRevoked);
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut recordSession = frecordCreateSession(&recordFixture);
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let sName = ResourceName::fsCreate("fixture-owner".into());
        let identityResource = ResourceId::fidentityCreateId("fixture-resource-id".into());
        let recordTarget = ClaimTargetObservation::frecordObserve(sName.clone(), ClaimProjectMode::Host).await.unwrap();
        let pathLifecycle = recordFixture.pathControl.join("lifecycleLocks/fixture-owner.lock");
        let recordPython = JournalPythonControl::frecordStart(&recordFixture.pathControl, "hold-lifecycle");
        let iPythonPid = recordPython.jsonObserved["iChildPid"].as_u64().unwrap() as u32;
        let baHolder = fs::read(&pathLifecycle).unwrap();
        let iLifecycleInode = fs::metadata(&pathLifecycle).unwrap().ino();
        assert!(recordEngine.fbRevokeSessionWithNotice(identityRevoked.fsBorrowSessionId(), "ended", "").unwrap());

        for (identityPresented, sPresentedCredential) in [
            (&identityBrowser, sCredential), (&identityRevoked, sRevokedCredential),
        ] {
            let errorFailure = CanonicalJournalOwner::ftAdoptAuthenticatedHostClaim(
                recordSession, &mut dictRegistry, identityPresented, &recordTarget, &recordEngine, sPresentedCredential,
            ).err().expect("held lifecycle lock must refuse the claim");
            assert!(matches!(errorFailure.ferrorBorrowCause(), JournalOwnerError::ClaimLifecycle(
                ClaimLifecycleLockError::Busy { sOperation: "started", iHolderPid }) if *iHolderPid == iPythonPid));
            assert!(!errorFailure.fbDidInsertRegistryRecord());
            assert!(matches!(dictRegistry.frecordCaptureOwnership(&sName, &identityResource),
                Err(OwnershipRegistryError::MissingOwner)));
            assert_eq!(fs::read(&pathLifecycle).unwrap(), baHolder);
            assert_eq!(fs::metadata(&pathLifecycle).unwrap().ino(), iLifecycleInode);
            fnRequirePhysicalClaimLockHeld(&recordFixture);
            recordSession = errorFailure.frecordRecoverSession();
        }
        let fileContender = fs::File::open(&pathLifecycle).unwrap();
        assert_eq!(fnAcquireCanonicalLock(&fileContender).unwrap_err().kind(), std::io::ErrorKind::WouldBlock);
        recordPython.fnFinish();

        let (recordOwner, identityLease) = CanonicalJournalOwner::ftAdoptAuthenticatedHostClaim(
            recordSession, &mut dictRegistry, &identityBrowser, &recordTarget, &recordEngine, sCredential,
        ).unwrap();
        let jsonChecked: serde_json::Value = serde_json::from_slice(&fs::read(&pathLifecycle).unwrap()).unwrap();
        assert_eq!(jsonChecked["sOperation"], "checked");
        assert_eq!(jsonChecked["iPid"], u64::from(std::process::id()));
        assert_eq!(jsonChecked["sProjectName"], "fixture-owner");
        assert_eq!(fs::metadata(&pathLifecycle).unwrap().ino(), iLifecycleInode);
        fnAcquireCanonicalLock(&fileContender).unwrap();
        fileContender.unlock().unwrap();
        crate::journalDiskCapture::operatingSystem::fnCloseFile(fileContender).unwrap();
        assert_eq!(dictRegistry.fbBrowserSessionOwnsLease(recordOwner.frecordBorrowOwnership(),
            &identityBrowser, &identityLease), Ok(true));
        fnRequirePhysicalClaimLockHeld(&recordFixture);
        fnDisposeCanonicalStartFixture(recordFixture, recordOwner);
    }

    #[tokio::test]
    async fn fnRefuseFreshHostLeaseForWrongTargetOrBrowser() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let recordIssued = frecordRedeemClaimFixture(&recordEngine);
        let recordPeer = frecordRedeemClaimFixture(&recordEngine);
        let recordRevoked = frecordRedeemClaimFixture(&recordEngine);
        let sCredential = recordIssued.fsBorrowCredential();
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession(
            recordEngine.foptionalsAuthenticateCredential(sCredential).unwrap().unwrap());
        let identityRevoked = BrowserSessionIdentity::fidentityCreateSession(
            recordEngine.foptionalsAuthenticateCredential(recordRevoked.fsBorrowCredential()).unwrap().unwrap());
        let identityEmpty = BrowserSessionIdentity::fidentityCreateSession(String::new());
        assert!(recordEngine.fbRevokeSessionWithNotice(identityRevoked.fsBorrowSessionId(), "revoked", "").unwrap());

        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut recordSession = frecordCreateSession(&recordFixture);
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let sName = ResourceName::fsCreate("fixture-owner".into());
        let identityResource = ResourceId::fidentityCreateId("fixture-resource-id".into());
        let recordHost = ClaimTargetObservation::frecordObserve(sName.clone(), ClaimProjectMode::Host).await.unwrap();
        let recordContainer = ClaimTargetObservation::frecordObserve(
            sName.clone(), ClaimProjectMode::Container(None)).await.unwrap();
        let recordOtherHost = ClaimTargetObservation::frecordObserve(
            ResourceName::fsCreate("peer-name".into()), ClaimProjectMode::Host).await.unwrap();
        let pathLifecycle = recordFixture.pathControl.join("lifecycleLocks/fixture-owner.lock");
        for (recordTarget, identityExpectedBrowser, sPresented, errorExpected) in [
            (&recordOtherHost, &identityBrowser, sCredential, JournalOwnerError::ClaimTarget(ClaimTargetChange::Name)),
            (&recordContainer, &identityBrowser, sCredential, JournalOwnerError::ClaimTarget(ClaimTargetChange::HostModeRequired)),
            (&recordHost, &identityBrowser, recordPeer.fsBorrowCredential(),
                JournalOwnerError::BrowserClaim(BrowserConnectionError::ForeignClaimSession)),
            (&recordHost, &identityEmpty, sCredential,
                JournalOwnerError::BrowserClaim(BrowserConnectionError::ForeignClaimSession)),
            (&recordHost, &identityRevoked, recordRevoked.fsBorrowCredential(),
                JournalOwnerError::BrowserClaim(BrowserConnectionError::InvalidCredential)),
        ] {
            let bWrongTarget = matches!(&errorExpected, JournalOwnerError::ClaimTarget(_));
            let optionalsQuit = bWrongTarget.then(|| recordEngine.fsCloseAdmissions(None).unwrap());
            let errorFailure = CanonicalJournalOwner::ftAdoptAuthenticatedHostClaim(recordSession,
                &mut dictRegistry, identityExpectedBrowser, recordTarget, &recordEngine, sPresented,
            ).err().expect("fresh host claim refused");
            match (errorFailure.ferrorBorrowCause(), errorExpected) {
                (JournalOwnerError::BrowserClaim(errorActual), JournalOwnerError::BrowserClaim(errorExpected)) =>
                    assert_eq!(*errorActual, errorExpected),
                (JournalOwnerError::ClaimTarget(errorActual), JournalOwnerError::ClaimTarget(errorExpected)) =>
                    assert_eq!(*errorActual, errorExpected),
                _ => panic!("unexpected host claim refusal: {errorFailure:?}"),
            }
            assert_eq!(pathLifecycle.exists(), !bWrongTarget);
            if let Some(sQuit) = optionalsQuit { recordEngine.fnReopenAdmissions(&sQuit).unwrap(); }
            assert!(!errorFailure.fbDidInsertRegistryRecord());
            assert!(matches!(dictRegistry.frecordCaptureOwnership(&sName, &identityResource),
                Err(OwnershipRegistryError::MissingOwner)));
            fnRequireCanonicalBusy(&recordFixture);
            recordSession = errorFailure.frecordRecoverSession();
        }
        recordFixture.fnDisposeUncertainLease(recordSession.frecordIntoLease());
        recordFixture.fnRemove();
    }

    #[tokio::test]
    async fn fnPreserveFreshHostCustodyOnStaleClosedAndDuplicateClaimRefusals() {
        for sCase in ["stale", "quit", "closed-store", "closed-admission", "lifecycle-directory", "duplicate"] {
            let recordEngine = BrowserBootstrapEngine::frecordCreate();
            let recordIssued = frecordRedeemClaimFixture(&recordEngine);
            let sCredential = recordIssued.fsBorrowCredential();
            let identityBrowser = BrowserSessionIdentity::fidentityCreateSession(
                recordEngine.foptionalsAuthenticateCredential(sCredential).unwrap().unwrap());
            let recordFixture = JournalMutationFixture::frecordCreate();
            let recordSession = frecordCreateSession(&recordFixture);
            let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
            let sName = ResourceName::fsCreate("fixture-owner".into());
            let identityResource = ResourceId::fidentityCreateId("fixture-resource-id".into());
            let recordTarget = ClaimTargetObservation::frecordObserve(sName.clone(), ClaimProjectMode::Host).await.unwrap();
            let pathLifecycle = recordFixture.pathControl.join("lifecycleLocks/fixture-owner.lock");
            match sCase {
                "stale" => recordFixture.fnRevoke(),
                "quit" => { let _ = recordEngine.fsCloseAdmissions(None).unwrap(); },
                "lifecycle-directory" => fs::remove_dir(pathLifecycle.parent().unwrap()).unwrap(),
                "closed-store" => recordEngine.fnClose().unwrap(),
                "closed-admission" => recordEngine.fnCloseAppMutationAdmissions().unwrap(),
                "duplicate" => dictRegistry.fnRecordAdoptedOwner(sName.clone(), identityResource.clone(),
                    fidentityCreateClaimFixture(identityBrowser.fsBorrowSessionId(), "earlier-lease"), None).unwrap(),
                _ => unreachable!(),
            }
            let errorFailure = CanonicalJournalOwner::ftAdoptAuthenticatedHostClaim(
                recordSession, &mut dictRegistry, &identityBrowser, &recordTarget, &recordEngine, sCredential,
            ).err().expect("fresh host claim refused");
            match (sCase, errorFailure.ferrorBorrowCause()) {
                ("stale", JournalOwnerError::Resource(errorResource))
                    if errorResource.optionalerrorRefusal == Some(JournalResourceRefusal::StaleAdmission) => (),
                ("quit", JournalOwnerError::BrowserClaim(BrowserConnectionError::QuitAdmissionsClosed)) => (),
                ("closed-store", JournalOwnerError::BrowserClaim(BrowserConnectionError::InvalidCredential)) => (),
                ("lifecycle-directory", JournalOwnerError::ClaimLifecycle(ClaimLifecycleLockError::Resource(_))) => (),
                ("closed-admission", JournalOwnerError::BrowserClaim(BrowserConnectionError::ShuttingDown)) => (),
                ("duplicate", JournalOwnerError::Registry(OwnershipRegistryError::AlreadyOwned)) => (),
                _ => panic!("unexpected fresh host refusal for {sCase}: {errorFailure:?}"),
            }
            assert_eq!(pathLifecycle.exists(), matches!(sCase, "closed-store" | "duplicate"));
            assert!(!errorFailure.fbDidInsertRegistryRecord());
            if sCase == "duplicate" {
                let recordOwner = dictRegistry.frecordCaptureOwnership(&sName, &identityResource).ok().unwrap();
                assert_eq!(dictRegistry.fbBrowserSessionOwnsLease(&recordOwner, &identityBrowser,
                    &LeaseIdentity::fidentityCreateLease("earlier-lease".into())), Ok(true));
                assert_eq!(dictRegistry.foptionaliReadOwnerGeneration(&sName).unwrap()
                    .fiBorrowGeneration().fsBorrowCanonicalDecimal(), "7");
            } else {
                assert!(matches!(dictRegistry.frecordCaptureOwnership(&sName, &identityResource),
                    Err(OwnershipRegistryError::MissingOwner)));
            }
            fnRequirePhysicalClaimLockHeld(&recordFixture);
            recordFixture.fnDisposeUncertainLease(errorFailure.frecordRecoverSession().frecordIntoLease());
            recordFixture.fnRemove();
        }
    }

    #[tokio::test]
    async fn fnRequireThePresentingClaimCredentialAndRetainCustodyOnRefusal() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let recordIssued = frecordRedeemClaimFixture(&recordEngine);
        let recordPeer = frecordRedeemClaimFixture(&recordEngine);
        let recordRevoked = frecordRedeemClaimFixture(&recordEngine);
        let sSession = recordIssued.fsBorrowSessionId();
        let sCredential = recordIssued.fsBorrowCredential();
        assert!(sSession != recordPeer.fsBorrowSessionId() && sSession != recordRevoked.fsBorrowSessionId());
        assert!(recordEngine.fbRevokeSessionWithNotice(recordRevoked.fsBorrowSessionId(), "ended while waiting", "").unwrap());

        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut recordSession = frecordCreateSession(&recordFixture);
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let sName = ResourceName::fsCreate("fixture-owner".into());
        let identityResource = ResourceId::fidentityCreateId("fixture-resource-id".into());
        let (listReplies, saPaths) = ftPrepareRunningClaimFixture(Some("/fixture-owner"), "/peer-name", false);
        let (recordDocker, taskProtocol) = ftStartContainerProtocolFixture(listReplies).await;
        let recordClaimTarget = ClaimTargetObservation::frecordObserve(
            sName.clone(), ClaimProjectMode::Container(Some(recordDocker)),
        ).await.unwrap();
        fnRequireRunningClaimRequests(&flistFinishContainerProtocolFixture(taskProtocol).await, &saPaths);
        for (sPresentedCredential, sBrowser, errorExpected) in [
            ("", sSession, BrowserConnectionError::InvalidCredential),
            (sSession, sSession, BrowserConnectionError::InvalidCredential),
            (recordRevoked.fsBorrowCredential(), recordRevoked.fsBorrowSessionId(), BrowserConnectionError::InvalidCredential),
            (recordPeer.fsBorrowCredential(), sSession, BrowserConnectionError::ForeignClaimSession),
            (sCredential, "", BrowserConnectionError::ForeignClaimSession),
        ] {
            let errorFailure = CanonicalJournalOwner::frecordAdoptAuthenticatedBrowserClaim(
                recordSession, &mut dictRegistry, fidentityCreateClaimFixture(sBrowser, "fixture-lease"),
                &recordClaimTarget, &recordEngine, sPresentedCredential,
            ).unwrap_err();
            assert!(matches!(errorFailure.ferrorBorrowCause(), JournalOwnerError::BrowserClaim(errorClaim)
                if *errorClaim == errorExpected));
            assert!(!errorFailure.fbDidInsertRegistryRecord());
            assert!(matches!(dictRegistry.frecordCaptureOwnership(&sName, &identityResource), Err(OwnershipRegistryError::MissingOwner)));
            fnRequireCanonicalBusy(&recordFixture);
            recordSession = errorFailure.frecordRecoverSession();
        }

        let recordOwner = CanonicalJournalOwner::frecordAdoptAuthenticatedBrowserClaim(
            recordSession, &mut dictRegistry, fidentityCreateClaimFixture(sSession, "fixture-lease"),
            &recordClaimTarget, &recordEngine, sCredential,
        ).unwrap();
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession(sSession.into());
        assert_eq!(dictRegistry.fbBrowserSessionOwnsLease(recordOwner.frecordBorrowOwnership(),
            &identityBrowser, &LeaseIdentity::fidentityCreateLease("fixture-lease".into())), Ok(true));
        assert_eq!(recordEngine.frecordObserveBrowserStartPoll(&mut dictRegistry, &sName, recordPeer.fsBorrowCredential()),
            Ok(StartPollObservation::MissingResult));
        assert_eq!(recordEngine.frecordObserveBrowserStartPoll(&mut dictRegistry, &sName, sCredential),
            Ok(StartPollObservation::Owned { optionalsContainerId: Some(S_CLAIM_FIRST_ID.into()) }));
        assert!(dictRegistry.frecordCaptureOwnership(&sName, &identityResource).is_ok());
        fnRequireCanonicalBusy(&recordFixture);
        fnDisposeCanonicalStartFixture(recordFixture, recordOwner);
    }

    #[tokio::test]
    async fn fnRequireTheSameClaimTargetOnRetryAndAtCanonicalAdoption() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let recordSession = frecordCreateSession(&recordFixture);
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let recordIssued = frecordRedeemClaimFixture(&recordEngine);
        let sName = ResourceName::fsCreate("fixture-owner".into());
        let sOtherName = ResourceName::fsCreate("peer-name".into());
        let identityResource = ResourceId::fidentityCreateId("fixture-resource-id".into());
        let sCredential = recordIssued.fsBorrowCredential();
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let (listReplies, saPaths) = ftPrepareRunningClaimFixture(Some("/fixture-owner"), "/peer-name", false);
        let (recordDocker, taskProtocol) = ftStartContainerProtocolFixture(listReplies).await;
        let recordInitial = ClaimTargetObservation::frecordObserve(
            sName.clone(), ClaimProjectMode::Container(Some(recordDocker)),
        ).await.unwrap();
        fnRequireRunningClaimRequests(&flistFinishContainerProtocolFixture(taskProtocol).await, &saPaths);

        let (listReplies, saPaths) = ftPrepareRunningClaimFixture(Some("/peer-name"), "/fixture-owner", false);
        let (recordDocker, taskProtocol) = ftStartContainerProtocolFixture(listReplies).await;
        assert_eq!(recordInitial.frecordReobserve(&sName, ClaimProjectMode::Container(Some(recordDocker))).await.err(),
            Some(ClaimTargetChange::ContainerId(ClaimContainerResolution::Running(S_CLAIM_SECOND_ID.into()))));
        fnRequireRunningClaimRequests(&flistFinishContainerProtocolFixture(taskProtocol).await, &saPaths);
        assert_eq!(recordInitial.frecordReobserve(&sName, ClaimProjectMode::Container(None)).await.err(),
            Some(ClaimTargetChange::ContainerId(ClaimContainerResolution::DockerUnavailable)));
        assert_eq!(recordInitial.frecordReobserve(&sOtherName, ClaimProjectMode::Container(None)).await.err(),
            Some(ClaimTargetChange::Name));
        assert!(matches!(dictRegistry.frecordCaptureOwnership(&sName, &identityResource), Err(OwnershipRegistryError::MissingOwner)));

        let recordOther = ClaimTargetObservation::frecordObserve(sOtherName, ClaimProjectMode::Host).await.unwrap();
        let errorFailure = CanonicalJournalOwner::frecordAdoptAuthenticatedBrowserClaim(
            recordSession, &mut dictRegistry, fidentityCreateClaimFixture(recordIssued.fsBorrowSessionId(), "claim-lease"),
            &recordOther, &recordEngine, sCredential,
        ).unwrap_err();
        assert!(matches!(errorFailure.ferrorBorrowCause(), JournalOwnerError::ClaimTarget(ClaimTargetChange::Name)));
        assert!(!errorFailure.fbDidInsertRegistryRecord());
        assert!(matches!(dictRegistry.frecordCaptureOwnership(&sName, &identityResource), Err(OwnershipRegistryError::MissingOwner)));
        fnRequireCanonicalBusy(&recordFixture);

        let (listReplies, saPaths) = ftPrepareRunningClaimFixture(Some("/fixture-owner"), "/peer-name", false);
        let (recordDocker, taskProtocol) = ftStartContainerProtocolFixture(listReplies).await;
        let recordStable = recordInitial.frecordReobserve(&sName, ClaimProjectMode::Container(Some(recordDocker))).await.unwrap();
        fnRequireRunningClaimRequests(&flistFinishContainerProtocolFixture(taskProtocol).await, &saPaths);
        let recordOwner = CanonicalJournalOwner::frecordAdoptAuthenticatedBrowserClaim(
            errorFailure.frecordRecoverSession(), &mut dictRegistry,
            fidentityCreateClaimFixture(recordIssued.fsBorrowSessionId(), "claim-lease"),
            &recordStable, &recordEngine, sCredential,
        ).unwrap();
        assert!(dictRegistry.frecordCaptureOwnership(&sName, &identityResource).is_ok());
        assert_eq!(recordEngine.frecordObserveBrowserStartPoll(&mut dictRegistry, &sName, sCredential),
            Ok(StartPollObservation::Owned { optionalsContainerId: Some(S_CLAIM_FIRST_ID.into()) }));
        fnRequireCanonicalBusy(&recordFixture);
        fnDisposeCanonicalStartFixture(recordFixture, recordOwner);
    }

    #[tokio::test]
    async fn fnAdoptAHostNameOrAnUnavailableDockerClaimIdUnderItsCanonicalLock() {
        for (recordMode, optionalsExpectedId) in [(ClaimProjectMode::Host, Some("fixture-owner".into())),
            (ClaimProjectMode::Container(None), None)]
        {
            let recordFixture = JournalMutationFixture::frecordCreate();
            let recordSession = frecordCreateSession(&recordFixture);
            let recordEngine = BrowserBootstrapEngine::frecordCreate();
            let recordIssued = frecordRedeemClaimFixture(&recordEngine);
            let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
            let sName = ResourceName::fsCreate("fixture-owner".into());
            let recordClaimTarget = ClaimTargetObservation::frecordObserve(sName.clone(), recordMode).await.unwrap();
            let sCredential = recordIssued.fsBorrowCredential();
            let recordOwner = CanonicalJournalOwner::frecordAdoptAuthenticatedBrowserClaim(
                recordSession, &mut dictRegistry, fidentityCreateClaimFixture(recordIssued.fsBorrowSessionId(), "claim-lease"),
                &recordClaimTarget, &recordEngine, sCredential,
            ).unwrap();
            assert_eq!(recordEngine.frecordObserveBrowserStartPoll(&mut dictRegistry, &sName, sCredential),
                Ok(StartPollObservation::Owned { optionalsContainerId: optionalsExpectedId }));
            fnRequireCanonicalBusy(&recordFixture);
            fnDisposeCanonicalStartFixture(recordFixture, recordOwner);
        }
    }

    #[tokio::test]
    async fn fnKeepDistinctCanonicalClaimsWhenInsertionRefusesTheSecondClaim() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let recordIssued = frecordRedeemClaimFixture(&recordEngine);
        let recordPeer = frecordRedeemClaimFixture(&recordEngine);
        let sSession = recordIssued.fsBorrowSessionId();
        let sCredential = recordIssued.fsBorrowCredential();
        for bDuplicateName in [false, true] {
            let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
            let recordFirst = JournalMutationFixture::frecordCreate();
            let recordSecond = JournalMutationFixture::frecordCreate();
            let sName = ResourceName::fsCreate("fixture-owner".into());
            let recordHosted = ClaimTargetObservation::frecordObserve(sName.clone(), ClaimProjectMode::Host).await.unwrap();
            let recordUnavailable = ClaimTargetObservation::frecordObserve(
                sName.clone(), ClaimProjectMode::Container(None),
            ).await.unwrap();
            let sExistingClaimId = if bDuplicateName { "fixture-owner".into() } else { "51af".repeat(16) };
            let optionalrecordExisting = if bDuplicateName {
                Some(CanonicalJournalOwner::frecordAdoptAuthenticatedBrowserClaim(
                    frecordCreateSession(&recordFirst), &mut dictRegistry, fidentityCreateClaimFixture(sSession, "first-lease"),
                    &recordHosted, &recordEngine, sCredential,
                ).unwrap())
            } else {
                dictRegistry.fnRecordAdoptedOwnerWithContainerId(ResourceName::fsCreate("peer-name".into()),
                    ResourceId::fidentityCreateId("peer-resource-id".into()), fidentityCreateClaimFixture(sSession, "peer-lease"),
                    None, Some(sExistingClaimId.clone())).unwrap();
                None
            };
            let (sClaimant, sPresentingCredential) = if bDuplicateName {
                (recordPeer.fsBorrowSessionId(), recordPeer.fsBorrowCredential())
            } else {
                (sSession, sCredential)
            };
            let errorFailure = CanonicalJournalOwner::frecordAdoptAuthenticatedBrowserClaim(
                frecordCreateSession(&recordSecond), &mut dictRegistry, fidentityCreateClaimFixture(sClaimant, "second-lease"),
                &recordUnavailable, &recordEngine, sPresentingCredential,
            ).unwrap_err();
            let errorExpected = if bDuplicateName { OwnershipRegistryError::AlreadyOwned } else {
                OwnershipRegistryError::SessionAlreadyBound { sHeldName: ResourceName::fsCreate("peer-name".into()) }
            };
            assert!(matches!(errorFailure.ferrorBorrowCause(), JournalOwnerError::Registry(errorRegistry)
                if *errorRegistry == errorExpected));
            assert!(!errorFailure.fbDidInsertRegistryRecord());
            let sHeldName = if bDuplicateName { sName } else { ResourceName::fsCreate("peer-name".into()) };
            assert_eq!(recordEngine.frecordObserveBrowserStartPoll(&mut dictRegistry, &sHeldName, sCredential),
                Ok(StartPollObservation::Owned { optionalsContainerId: Some(sExistingClaimId) }));
            fnRequireCanonicalBusy(&recordSecond);
            recordSecond.fnDisposeUncertainLease(errorFailure.frecordRecoverSession().frecordIntoLease());
            recordSecond.fnRemove();
            if let Some(recordExisting) = optionalrecordExisting {
                fnRequireCanonicalBusy(&recordFirst);
                fnDisposeCanonicalStartFixture(recordFirst, recordExisting);
            } else {
                recordFirst.fnRemove();
            }
        }
    }

    #[tokio::test]
    async fn fnRevalidateTheCanonicalClaimBeforeCredentialInsertion() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let recordIssued = frecordRedeemClaimFixture(&recordEngine);
        let recordFixture = JournalMutationFixture::frecordCreate();
        let recordSession = frecordCreateSession(&recordFixture);
        recordFixture.fnRevoke();
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordClaimTarget = ClaimTargetObservation::frecordObserve(
            ResourceName::fsCreate("fixture-owner".into()), ClaimProjectMode::Host,
        ).await.unwrap();
        let errorFailure = CanonicalJournalOwner::frecordAdoptAuthenticatedBrowserClaim(
            recordSession, &mut dictRegistry, fidentityCreateClaimFixture(recordIssued.fsBorrowSessionId(), "fixture-lease"),
            &recordClaimTarget, &recordEngine, recordIssued.fsBorrowCredential(),
        ).unwrap_err();
        assert!(matches!(errorFailure.ferrorBorrowCause(), JournalOwnerError::Resource(errorResource)
            if errorResource.optionalerrorRefusal == Some(JournalResourceRefusal::StaleAdmission)));
        assert!(!errorFailure.fbDidInsertRegistryRecord());
        assert!(matches!(dictRegistry.frecordCaptureOwnership(&ResourceName::fsCreate("fixture-owner".into()),
            &ResourceId::fidentityCreateId("fixture-resource-id".into())), Err(OwnershipRegistryError::MissingOwner)));
        recordFixture.fnDisposeUncertainLease(errorFailure.frecordRecoverSession().frecordIntoLease());
        recordFixture.fnRemove();
    }

    #[test]
    fn fnRetainTheResolvedClaimIdSeparatelyFromCanonicalOwnership() {
        let sName = ResourceName::fsCreate("fixture-owner".into());
        let identityResource = ResourceId::fidentityCreateId("fixture-resource-id".into());
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession("literal-browser-distinct".into());
        let identitySuccessor = BrowserSessionIdentity::fidentityCreateSession("successor-browser".into());
        let identityLease = LeaseIdentity::fidentityCreateLease("literal-lease-distinct".into());
        for (optionalsResolvedId, optionalsExpectedId) in [(Some("da58".repeat(16)), Some("da58".repeat(16))),
            (Some("fixture-owner".into()), Some("fixture-owner".into())), (None, None), (Some(String::new()), None)]
        {
            let recordFixture = JournalMutationFixture::frecordCreate();
            let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
            let recordOwner = CanonicalJournalOwner::frecordAdoptCurrentSessionWithContainerId(
                frecordCreateSession(&recordFixture), &mut dictRegistry, fidentityCreateOwner(), None, optionalsResolvedId,
            ).unwrap();
            let recordSnapshot = recordOwner.frecordBorrowOwnership();
            let recordExpected = StartPollObservation::Owned { optionalsContainerId: optionalsExpectedId.clone() };
            assert!(dictRegistry.frecordCaptureOwnership(&sName, &identityResource).is_ok());
            if let Some(sClaimId) = optionalsExpectedId {
                assert!(matches!(dictRegistry.frecordCaptureOwnership(&sName, &ResourceId::fidentityCreateId(sClaimId)),
                    Err(OwnershipRegistryError::WrongResource)));
            }
            assert_eq!(dictRegistry.frecordObserveStartPoll(&ResourceName::fsCreate("fixture-resource-id".into()),
                Some(&identityBrowser)), StartPollObservation::MissingResult);
            assert_eq!(dictRegistry.fbBrowserSessionOwnsLease(recordSnapshot, &identityBrowser, &identityLease), Ok(true));
            assert_eq!(dictRegistry.frecordObserveStartPoll(&sName, Some(&identityBrowser)), recordExpected);
            assert_eq!(dictRegistry.frecordObserveStartPoll(&sName, Some(&identitySuccessor)), StartPollObservation::MissingResult);
            assert_eq!(dictRegistry.fbRefreshSameLeaseClaim(recordSnapshot, &identityBrowser, &identityLease), Ok(true));
            assert_eq!(dictRegistry.frecordObserveStartPoll(&sName, Some(&identityBrowser)), recordExpected);

            let identityNextLease = LeaseIdentity::fidentityCreateLease("successor-lease".into());
            let recordSuccessor = dictRegistry.frecordReplaceAdoptedOwnership(recordSnapshot, OwnershipIdentity::fidentityRecordOwnership(
                identityLease.clone(), identityNextLease.clone(), LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal("8").unwrap()),
                identitySuccessor.clone(),
            )).unwrap();
            assert_eq!(dictRegistry.fbBrowserSessionOwnsLease(&recordSuccessor, &identitySuccessor, &identityNextLease), Ok(true));
            assert_eq!(dictRegistry.frecordObserveStartPoll(&sName, Some(&identityBrowser)), StartPollObservation::MissingResult);
            assert_eq!(dictRegistry.frecordObserveStartPoll(&sName, Some(&identitySuccessor)), recordExpected);
            let errorFailure = recordOwner.frecordTakeCurrentSession(&dictRegistry).err().unwrap();
            assert!(matches!(errorFailure.ferrorBorrowCause(), JournalOwnerError::Registry(OwnershipRegistryError::StaleOwnership)));
            fnRequireCanonicalBusy(&recordFixture);
            recordFixture.fnDisposeUncertainLease(errorFailure.frecordRecoverSession().frecordIntoLease());
            recordFixture.fnRemove();
        }
    }

    #[test]
    fn fnRetainTheIncomingCanonicalSessionWhenAnOwnerIsAlreadyRecorded() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let recordSession = frecordCreateSession(&recordFixture);
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let sName = ResourceName::fsCreate("fixture-owner".into());
        let sExistingClaimId = "51af".repeat(16);
        dictRegistry.fnRecordAdoptedOwnerWithContainerId(sName.clone(),
            ResourceId::fidentityCreateId("fixture-resource-id".into()), fidentityCreateOwner(), None,
            Some(sExistingClaimId.clone())).unwrap();
        let errorFailure = CanonicalJournalOwner::frecordAdoptCurrentSessionWithContainerId(recordSession,
            &mut dictRegistry, fidentityCreateOwner(), None, Some("da58".repeat(16))).unwrap_err();
        assert!(matches!(errorFailure.ferrorBorrowCause(),
            JournalOwnerError::Registry(OwnershipRegistryError::AlreadyOwned)));
        assert!(!errorFailure.fbDidInsertRegistryRecord());
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession("literal-browser-distinct".into());
        assert_eq!(dictRegistry.frecordObserveStartPoll(&sName, Some(&identityBrowser)),
            StartPollObservation::Owned { optionalsContainerId: Some(sExistingClaimId) });
        fnRequireCanonicalBusy(&recordFixture);
        // Recovery returns custody; only this cfg-test parent disposes it here.
        recordFixture.fnDisposeUncertainLease(errorFailure.frecordRecoverSession().frecordIntoLease());
        recordFixture.fnRemove();
    }

    #[test]
    fn fnKeepTheCanonicalLeaseOnAConflictingBrowserSession() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let sOther = ResourceName::fsCreate("other-name".into());
        let identityOther = ResourceId::fidentityCreateId("other-id".into());
        let identityHeld = OwnershipIdentity::fidentityRecordOwnership(
            LeaseIdentity::fidentityCreateLease(S_NO_PRIOR_OWNER.into()),
            LeaseIdentity::fidentityCreateLease("other-lease".into()),
            LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal("19").unwrap()),
            BrowserSessionIdentity::fidentityCreateSession("literal-browser-distinct".into()),
        );
        dictRegistry.fnRecordAdoptedOwner(sOther.clone(), identityOther.clone(), identityHeld, None).unwrap();
        let errorFailure = CanonicalJournalOwner::frecordAdoptCurrentSessionWithContainerId(
            frecordCreateSession(&recordFixture), &mut dictRegistry, fidentityCreateOwner(), None,
            Some("da58".repeat(16))).unwrap_err();
        assert!(matches!(errorFailure.ferrorBorrowCause(),
            JournalOwnerError::Registry(OwnershipRegistryError::SessionAlreadyBound { sHeldName })
            if *sHeldName == sOther));
        assert!(!errorFailure.fbDidInsertRegistryRecord());
        assert!(dictRegistry.frecordCaptureOwnership(&sOther, &identityOther).is_ok());
        assert!(matches!(dictRegistry.frecordCaptureOwnership(&ResourceName::fsCreate("fixture-owner".into()),
            &ResourceId::fidentityCreateId("fixture-resource-id".into())), Err(OwnershipRegistryError::MissingOwner)));
        fnRequireCanonicalBusy(&recordFixture);
        errorFailure.frecordRecoverSession().frecordIntoLease().fnRelease().unwrap();
        recordFixture.frecordAcquire().unwrap().fnRelease().unwrap();
        recordFixture.fnRemove();
    }

    #[test]
    fn fnRejectAnEqualValueReplacementWithoutDroppingTheRealSession() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = CanonicalJournalOwner::frecordAdoptCurrentSession(
            frecordCreateSession(&recordFixture), &mut dictRegistry, fidentityCreateOwner(), None).unwrap();
        dictRegistry.frecordReplaceAdoptedOwnership(recordOwner.frecordBorrowOwnership(),
            fidentityCreateOwner()).unwrap();
        let resultSession = recordOwner.frecordTakeCurrentSession(&dictRegistry);
        assert!(resultSession.is_err());
        let errorFailure = resultSession.err().unwrap();
        assert!(matches!(errorFailure.ferrorBorrowCause(),
            JournalOwnerError::Registry(OwnershipRegistryError::StaleOwnership)));
        assert!(errorFailure.fbDidInsertRegistryRecord());
        fnRequireCanonicalBusy(&recordFixture);
        // Recovery returns custody; only this cfg-test parent disposes it here.
        recordFixture.fnDisposeUncertainLease(errorFailure.frecordRecoverSession().frecordIntoLease());
        recordFixture.fnRemove();
    }

    #[test]
    fn fnKeepAnEmptyPoisonPresentWithoutInventingANewTakeOrReleasePolicy() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = CanonicalJournalOwner::frecordAdoptCurrentSession(
            frecordCreateSession(&recordFixture), &mut dictRegistry, fidentityCreateOwner(),
            Some(PythonString::fsCreateFromUnicode(""))).unwrap();
        let recordSnapshot = recordOwner.frecordBorrowOwnership().clone();
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordSnapshot), Ok(true));
        let recordSession = recordOwner.frecordTakeCurrentSession(&dictRegistry)
            .unwrap_or_else(|_| panic!("currency must not invent a poison release policy"));
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordSnapshot), Ok(true));
        // Fixture disposal is not permission to release a poisoned production owner.
        recordFixture.fnDisposeUncertainLease(recordSession.frecordIntoLease());
        recordFixture.fnRemove();
    }

    #[test]
    fn fnRejectRevokedAdmissionBeforeInsertingAnOwnerAndRetainItsLease() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let recordSession = frecordCreateSession(&recordFixture);
        recordFixture.fnRevoke();
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let errorFailure = CanonicalJournalOwner::frecordAdoptCurrentSessionWithContainerId(recordSession,
            &mut dictRegistry, fidentityCreateOwner(), None, Some("da58".repeat(16))).unwrap_err();
        assert!(matches!(errorFailure.ferrorBorrowCause(), JournalOwnerError::Resource(_)));
        assert!(!errorFailure.fbDidInsertRegistryRecord());
        assert!(matches!(dictRegistry.frecordCaptureOwnership(&ResourceName::fsCreate("fixture-owner".into()),
            &ResourceId::fidentityCreateId("fixture-resource-id".into())),
            Err(OwnershipRegistryError::MissingOwner)));
        recordFixture.fnDisposeUncertainLease(errorFailure.frecordRecoverSession().frecordIntoLease());
        recordFixture.fnRemove();
    }

    #[test]
    fn fnRejectRevokedStartAdmissionAndRetainThePreparedJournal() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let (recordSession, identityOperation) = ftPrepareStartSession(&recordFixture);
        recordFixture.fnRevoke();
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let errorFailure = CanonicalJournalOwner::ftAdoptCurrentStart(
            recordSession, &mut dictRegistry, fidentityCreateOwner(), &identityOperation)
            .err().expect("revoked start admission must prevent adoption");
        assert!(matches!(errorFailure.ferrorBorrowCause(),
            JournalOwnerError::Journal(JournalSessionError::Admission(errorResource))
            if errorResource.optionalerrorRefusal == Some(JournalResourceRefusal::StaleAdmission)));
        assert!(!errorFailure.fbDidInsertRegistryRecord());
        assert!(matches!(dictRegistry.frecordCaptureOwnership(&ResourceName::fsCreate("fixture-owner".into()),
            &ResourceId::fidentityCreateId("fixture-resource-id".into())),
            Err(OwnershipRegistryError::MissingOwner)));
        let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
        let jsonPrepared: serde_json::Value = serde_json::from_slice(&fs::read(&pathJournal).unwrap()).unwrap();
        assert_eq!(jsonPrepared["dictOperations"]["fixture-start"]["sState"].as_str(), Some("PREPARED"));
        recordFixture.fnDisposeUncertainLease(errorFailure.frecordRecoverSession().frecordIntoLease());
        recordFixture.fnRemove();
    }

    #[test]
    fn fnKeepTheOwnerAndSessionWhenTheNamedCanonicalHolderIsReplaced() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = CanonicalJournalOwner::frecordAdoptCurrentSession(
            frecordCreateSession(&recordFixture), &mut dictRegistry, fidentityCreateOwner(), None).unwrap();
        let recordSnapshot = recordOwner.frecordBorrowOwnership().clone();
        let pathLock = recordFixture.pathControl.join("locks/fixture-owner.lock");
        let baHolder = fs::read(&pathLock).unwrap();
        fs::rename(&pathLock, pathLock.with_extension("old")).unwrap();
        fs::write(&pathLock, baHolder).unwrap();
        let resultSession = recordOwner.frecordTakeCurrentSession(&dictRegistry);
        assert!(resultSession.is_err());
        let errorFailure = resultSession.err().unwrap();
        assert!(matches!(errorFailure.ferrorBorrowCause(), JournalOwnerError::Resource(_)));
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordSnapshot), Ok(false));
        recordFixture.fnDisposeUncertainLease(errorFailure.frecordRecoverSession().frecordIntoLease());
        recordFixture.fnRemove();
    }
}
