//! Current name-keyed ownership observations; no lease issuance or physical release.
//! The app retains canonical exclusion and serializes adoption, supersession,
//! poison fencing and eventual settlement around this safe runtime state.
#![forbid(unsafe_code)]

use std::cmp::Reverse;
use std::collections::{BTreeMap, BTreeSet};
use std::sync::{Arc, Mutex, MutexGuard, OnceLock, PoisonError, Weak};
use std::task::{Poll, Waker};
use std::time::Instant;
use vaibify_domain::operationJournal::PythonString;
use vaibify_domain::ownershipIdentity::OwnershipIdentity;
use vaibify_domain::resourceIdentity::{BrowserSessionIdentity, LeaseGeneration, LeaseIdentity, ResourceId, ResourceName};

mod durableTask;
pub use durableTask::{DurableTaskMember, PipelineRun, S_JOINABLE_PIPELINE_WORK};
use durableTask::DurableTaskGroup;

const I_SETTLED_START_RESULT_CAP_TOTAL: usize = 64;
const I_SETTLED_START_RESULT_CAP_PER_SESSION: usize = 8;

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum OwnershipRegistryError {
    MissingOwner,
    WrongResource,
    StaleOwnership,
    AlreadyOwned,
    SessionAlreadyBound { sHeldName: ResourceName },
    ForeignLease,
    DuplicatePipeline,
    ConnectionCountOverflow,
    Poisoned,
    StaleStartReservation,
    ForeignStartSession,
    StartTaskAlreadyIssued,
    StartTaskAlreadyRegistered,
    InvalidStartReservationLabel,
    StartReservationLabelInUse,
    AgentActivityUnavailable,
    AgentRequestCountOverflow,
    InvalidDurableTaskId,
    DurableTaskBusy { sTaskId: String, sOperation: String },
    StaleDurableTaskMember,
    ReleaseLiveDurableTask,
    ReleaseStartPending,
    ReleaseLiveBrowserConnections,
    ReleaseLiveTerminalRecords,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum OwnershipMaintenanceFailure {
    JournalBackend,
    TerminalDrain,
}

/// An opaque handle for one in-memory start attempt, shared by cloning its Arc.
/// The allocation carries an owner only when created together with that adoption.
pub struct StartReservation {
    identityResource: Arc<ResourceId>,
    sOperationId: PythonString,
    optionalidentityEstablished: Option<Arc<OwnershipIdentity>>,
    recordCreated: Instant,
    lockHeartbeat: Mutex<(StartProgress, Instant)>,
    // Each allocation also serves as a lease-free identity after settlement.
    iCreationOrder: Arc<u128>,
    lockCancelObservation: OnceLock<Arc<StartCancelObservation>>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum StartProgress {
    Reserved,
    Creating,
    ContainerIdAmended,
    Started,
}

impl StartReservation {
    /// A repeated observation of the same completed work is not progress.
    pub fn fnRecordStartProgress(&self, recordProgress: StartProgress) {
        let mut lockHeartbeat = self.lockHeartbeat.lock().unwrap_or_else(PoisonError::into_inner);
        if recordProgress > lockHeartbeat.0 {
            *lockHeartbeat = (recordProgress, Instant::now());
        }
    }

    pub fn ftReadHeartbeat(&self) -> (StartProgress, Instant) {
        *self.lockHeartbeat.lock().unwrap_or_else(PoisonError::into_inner)
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum StartResultState {
    Pending,
    Succeeded,
    Failed,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct StartCancelOutcome {
    pub recordState: StartResultState,
    pub bQuarantined: bool,
    pub bSettled: bool,
}

impl Default for StartCancelOutcome {
    fn default() -> Self {
        Self { recordState: StartResultState::Pending, bQuarantined: false, bSettled: false }
    }
}

/// Retained facts about one authorized cancellation, independent of polling retention.
/// This stores no reservation, owner, credential or lease.
#[derive(Default)]
pub struct StartCancelObservation {
    lockState: Mutex<StartCancelState>,
}

#[derive(Default)]
struct StartCancelState {
    recordOutcome: StartCancelOutcome,
    listWaiters: Vec<Weak<Waker>>,
}

impl StartCancelObservation {
    fn flockBorrowState(&self) -> MutexGuard<'_, StartCancelState> {
        self.lockState.lock().unwrap_or_else(PoisonError::into_inner)
    }

    pub fn frecordReadOutcome(&self) -> StartCancelOutcome {
        self.flockBorrowState().recordOutcome
    }

    /// Only the live future retains its waker. Waiting leaves the blocking pool free for journal work.
    pub async fn fnAwaitSettlement(&self) {
        let mut optionalrecordWaiter = None;
        std::future::poll_fn(|recordContext| {
            let recordWaiter = optionalrecordWaiter.insert(Arc::new(recordContext.waker().clone()));
            let mut lockState = self.flockBorrowState();
            if lockState.recordOutcome.bSettled { return Poll::Ready(()); }
            lockState.listWaiters.retain(|recordPrior| recordPrior.strong_count() > 0);
            lockState.listWaiters.push(Arc::downgrade(recordWaiter));
            Poll::Pending
        }).await
    }

    fn fnWakeSettledWaiters(mut lockState: MutexGuard<'_, StartCancelState>) {
        let listWaiters = std::mem::take(&mut lockState.listWaiters);
        drop(lockState);
        for recordWaiter in listWaiters.iter().filter_map(Weak::upgrade) {
            recordWaiter.wake_by_ref();
        }
    }

    fn fnPublishOutcome(&self, tOutcome: (StartResultState, bool), bSettled: bool) {
        let (recordState, bQuarantined) = tOutcome;
        let mut lockState = self.flockBorrowState();
        lockState.recordOutcome = StartCancelOutcome { recordState, bQuarantined, bSettled };
        if bSettled { Self::fnWakeSettledWaiters(lockState); }
    }

    fn fnFinishQuarantinedOutcome(&self) {
        let mut lockState = self.flockBorrowState();
        if lockState.recordOutcome.recordState == StartResultState::Failed && lockState.recordOutcome.bQuarantined {
            lockState.recordOutcome.bSettled = true;
            Self::fnWakeSettledWaiters(lockState);
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum StartRetryObservation {
    NoPriorFailure,
    AlreadyPending { optionalsReservationLabel: Option<String> },
    ForeignPending,
    UnacknowledgedFailure,
    MissingSession,
}

/// A name-keyed poll for an authenticated session, without a lease or canonical resource ID.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum StartPollObservation {
    UnknownSession,
    MissingResult,
    Denied,
    /// A live reservation can precede issuance of its browser-visible label.
    Pending { optionalsReservationLabel: Option<String>, bHeartbeatStale: bool },
    Failed { sReservationLabel: String, bQuarantined: bool, optionalsSafeError: Option<String> },
    /// The current owner record may still have a legacy empty session binding.
    SucceededCurrent { sReservationLabel: String, optionalsContainerId: Option<String> },
    SucceededReleased { sReservationLabel: String, sCreatedContainerId: String },
    Owned { optionalsContainerId: Option<String> },
}

// Exact settlement leaves timing and session attribution without retaining leases.
struct SettledStartRetention {
    sName: ResourceName,
    identitySession: BrowserSessionIdentity,
    recordCreated: Instant,
    iCreationOrder: Arc<u128>,
    recordSettled: Instant,
    tOutcome: (StartResultState, bool),
    optionalsReservationLabel: Option<String>,
    optionalsCreatedContainerId: Option<String>,
    optionalsSafeError: Option<String>,
}

struct LiveStartReservation {
    recordReservation: Arc<StartReservation>,
    optionalsReservationLabel: Option<String>,
    identityInitiatingSession: BrowserSessionIdentity,
    optionalrecordDurableMember: Option<DurableTaskMember>,
}

struct OwnershipRegistryRecord {
    iAdoptionOrder: u128,
    // The allocation distinguishes equal IDs across records and survives an ownership transfer.
    identityResource: Arc<ResourceId>,
    identityOwnership: Arc<OwnershipIdentity>,
    optionalsContainerId: Option<String>,
    recordActivity: BrowserActivity,
    recordLastSeenBeforeSocket: Instant,
    lockAgentActivity: Arc<Mutex<AgentActivity>>,
    optionalrecordStartReservation: Option<LiveStartReservation>,
    // Quarantine closes polling but keeps physical work accounted for.
    optionalrecordUnconfirmedDurableStart: Option<LiveStartReservation>,
    optionalrecordDurableTask: Option<DurableTaskGroup>,
    optionalsPoison: Option<PythonString>,
    optionalerrorLastMaintenanceFailure: Option<OwnershipMaintenanceFailure>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum BrowserLane {
    Pipeline,
    Terminal,
}

/// No timestamp means this owner has never had a browser socket.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct BrowserActivity {
    pub iLiveConnectionCount: usize,
    pub bPipelineConnected: bool,
    pub optionalrecordLastChange: Option<Instant>,
    pub optionalrecordOrphanedSince: Option<Instant>,
}

impl BrowserActivity {
    /// Count from the final disconnect or a more recent ownership refresh.
    pub fn fbIsPastReconnectWindow(&self, recordNow: Instant, dWindowSeconds: f64) -> bool {
        self.optionalrecordOrphanedSince.is_none() && self.iLiveConnectionCount == 0
            && self.optionalrecordLastChange.and_then(|recordClosed| recordNow.checked_duration_since(recordClosed))
                .is_some_and(|recordElapsed| recordElapsed.as_secs_f64() >= dWindowSeconds)
    }
}

#[derive(Default)]
struct AgentActivity {
    iInFlightAgentRequests: usize,
    optionalrecordLastChange: Option<Instant>,
}

impl AgentActivity {
    fn fbIsLiveAt(&self, recordNow: Instant, dGraceSeconds: f64) -> bool {
        self.iInFlightAgentRequests > 0 || self.optionalrecordLastChange.is_some_and(|recordLastChange|
            recordNow.saturating_duration_since(recordLastChange).as_secs_f64() < dGraceSeconds)
    }
}

/// Keep this guard for the full lifetime of work admitted by the caller.
#[must_use]
pub struct AdmittedAgentRequest {
    lockAgentActivity: Arc<Mutex<AgentActivity>>,
}

impl Drop for AdmittedAgentRequest {
    fn drop(&mut self) {
        let mut lockActivity = self.lockAgentActivity.lock().unwrap_or_else(|errorPoison| errorPoison.into_inner());
        lockActivity.iInFlightAgentRequests = lockActivity.iInFlightAgentRequests.saturating_sub(1);
        lockActivity.optionalrecordLastChange = Some(Instant::now());
    }
}

/// Only an explicit disconnect ends the accounting for this socket.
#[must_use]
pub struct BrowserConnection {
    recordOwnership: OwnershipSnapshot,
    recordLane: BrowserLane,
}

/// An opaque observation, never a lease or proof of physical settlement.
#[derive(Clone)]
pub struct OwnershipSnapshot {
    sName: ResourceName,
    identityResource: Arc<ResourceId>,
    identityOwnership: Arc<OwnershipIdentity>,
}

impl OwnershipSnapshot {
    pub fn fsBorrowResourceName(&self) -> &ResourceName { &self.sName }

    /// The row survives a same-resource transfer, but never a new adoption.
    pub fn fbSharesResourceRow(&self, recordOther: &Self) -> bool {
        self.sName == recordOther.sName && Arc::ptr_eq(&self.identityResource, &recordOther.identityResource)
    }

    pub fn ftBorrowBrowserBinding(&self) -> (&str, &str) {
        (self.sName.fsBorrowName(), self.identityOwnership.fidentityBorrowBrowserSession().fsBorrowSessionId())
    }
}

impl OwnershipRegistryRecord {
    fn frecordCreateAdopted(
        identityResource: ResourceId, identityOwnership: OwnershipIdentity, optionalsPoison: Option<PythonString>,
        optionalsContainerId: Option<String>, iAdoptionOrder: u128,
    ) -> Self {
        Self {
            iAdoptionOrder,
            identityResource: Arc::new(identityResource), identityOwnership: Arc::new(identityOwnership),
            optionalsContainerId,
            recordActivity: BrowserActivity::default(), optionalrecordStartReservation: None,
            recordLastSeenBeforeSocket: Instant::now(),
            optionalrecordUnconfirmedDurableStart: None,
            optionalrecordDurableTask: None,
            lockAgentActivity: Arc::new(Mutex::new(AgentActivity::default())),
            optionalsPoison, optionalerrorLastMaintenanceFailure: None,
        }
    }

    fn fnRefreshActiveClock(&mut self, recordNow: Instant) {
        if let Some(recordLastChange) = &mut self.recordActivity.optionalrecordLastChange {
            *recordLastChange = recordNow;
        } else {
            self.recordLastSeenBeforeSocket = recordNow;
        }
    }

    fn fbMatchesStartReservation(&self, recordReservation: &Arc<StartReservation>) -> bool {
        self.optionalrecordStartReservation.as_ref().is_some_and(|recordCurrent|
            Arc::ptr_eq(&recordCurrent.recordReservation, recordReservation))
    }

    fn ftTakeSettledStartAttribution(
        &mut self, bPhysicalSettlementConclusive: bool,
    ) -> (Option<String>, BrowserSessionIdentity) {
        let recordStart = self.optionalrecordStartReservation.take().expect("matching start remains in its slot");
        if !bPhysicalSettlementConclusive && recordStart.optionalrecordDurableMember.is_some() {
            let tAttribution = (recordStart.optionalsReservationLabel.clone(), recordStart.identityInitiatingSession.clone());
            self.optionalrecordUnconfirmedDurableStart = Some(recordStart);
            return tAttribution;
        }
        if let Some(recordMember) = recordStart.optionalrecordDurableMember {
            self.fbFinishDurableMemberOnRow(&recordMember);
        }
        (recordStart.optionalsReservationLabel, recordStart.identityInitiatingSession)
    }

    fn frecordCaptureOwnership(&self, sName: &ResourceName) -> OwnershipSnapshot {
        OwnershipSnapshot {
            sName: sName.clone(), identityResource: Arc::clone(&self.identityResource),
            identityOwnership: Arc::clone(&self.identityOwnership),
        }
    }
}

pub struct RuntimeOwnershipRegistry {
    dictOwners: BTreeMap<ResourceName, OwnershipRegistryRecord>,
    dictLastRunByProject: BTreeMap<String, BTreeMap<String, (String, String)>>,
    dictLiveTerminalIds: BTreeMap<ResourceName, BTreeSet<PythonString>>,
    listSettledStartResults: Vec<SettledStartRetention>,
    iNextAdoptionOrder: u128,
    iNextStartCreationOrder: u128,
    iNextDurableTaskRegistrationOrder: u128,
    dStartResultLifetimeSeconds: f64,
    dFailedStartResultLifetimeSeconds: f64,
    dHeartbeatStaleSeconds: f64,
}

impl RuntimeOwnershipRegistry {
    pub fn fdictCreateEmpty() -> Self {
        Self::fdictCreateWithStartResultLifetimes(900.0, 1800.0)
    }

    pub fn fdictCreateWithStartResultLifetimes(
        dStartResultLifetimeSeconds: f64, dFailedStartResultLifetimeSeconds: f64,
    ) -> Self {
        Self::fdictCreateWithStartTimings(dStartResultLifetimeSeconds, dFailedStartResultLifetimeSeconds, 120.0)
    }

    pub fn fdictCreateWithStartTimings(
        dStartResultLifetimeSeconds: f64, dFailedStartResultLifetimeSeconds: f64, dHeartbeatStaleSeconds: f64,
    ) -> Self {
        Self { dictOwners: BTreeMap::new(), dictLiveTerminalIds: BTreeMap::new(),
            dictLastRunByProject: BTreeMap::new(),
            listSettledStartResults: Vec::new(), iNextAdoptionOrder: 0,
            iNextStartCreationOrder: 0, iNextDurableTaskRegistrationOrder: 0,
            dStartResultLifetimeSeconds, dFailedStartResultLifetimeSeconds, dHeartbeatStaleSeconds }
    }

    /// Record an already observed terminal execution. It survives browser disconnects.
    pub fn fnRecordLiveTerminal(&mut self, sName: ResourceName, sOperationId: PythonString) {
        self.dictLiveTerminalIds.entry(sName).or_default().insert(sOperationId);
    }

    pub fn foptionalsetBorrowLiveTerminalIds(&self, sName: &ResourceName) -> Option<&BTreeSet<PythonString>> {
        self.dictLiveTerminalIds.get(sName)
    }

    /// Snapshot the names whose terminal records still require retention at shutdown.
    pub fn fsetReadNamesWithLiveTerminalRecords(&self) -> BTreeSet<ResourceName> {
        self.dictLiveTerminalIds.keys().cloned().collect()
    }

    fn foptionaltFindBrowserOwner(
        &self, identityBrowser: &BrowserSessionIdentity,
    ) -> Option<(&ResourceName, &OwnershipRegistryRecord)> {
        if identityBrowser.fbIsEmpty() {
            return None;
        }
        self.dictOwners.iter().find(|(_, recordOwner)|
            recordOwner.identityOwnership.fidentityBorrowBrowserSession() == identityBrowser)
    }

    /// Capture activity and its exact owner together, including poisoned owners.
    pub fn foptionaltCaptureBrowserOwner(
        &self, identityBrowser: &BrowserSessionIdentity,
    ) -> Option<(OwnershipSnapshot, BrowserActivity)> {
        let (sName, recordOwner) = self.foptionaltFindBrowserOwner(identityBrowser)?;
        Some((recordOwner.frecordCaptureOwnership(sName), recordOwner.recordActivity))
    }

    /// A read by container ID addresses the first matching adopted owner.
    pub fn foptionalrecordCaptureContainerOwner(&self, sContainerId: &str) -> Option<OwnershipSnapshot> {
        if sContainerId.is_empty() { return None; }
        let (sName, recordOwner) = self.dictOwners.iter()
            .filter(|(_, recordOwner)| recordOwner.optionalsContainerId.as_deref() == Some(sContainerId))
            .min_by_key(|(_, recordOwner)| recordOwner.iAdoptionOrder)?;
        Some(recordOwner.frecordCaptureOwnership(sName))
    }

    /// Sample in Python's owner insertion order. A transfer preserves the row.
    /// The caller resolves project mode after dropping the registry guard.
    pub fn flistCaptureMemoryTargets(&self) -> Vec<(ResourceName, String)> {
        let mut listOwners: Vec<_> = self.dictOwners.iter().collect();
        listOwners.sort_unstable_by_key(|(_, recordOwner)| recordOwner.iAdoptionOrder);
        listOwners.into_iter().map(|(sName, recordOwner)|
            (sName.clone(), recordOwner.optionalsContainerId.clone().unwrap_or_default())).collect()
    }

    /// Pin each owner before dispatching the named pipeline checks.
    pub fn flistCaptureIdleSweepOwners(&self) -> Vec<OwnershipSnapshot> {
        self.dictOwners.iter().map(|(sName, recordOwner)| recordOwner.frecordCaptureOwnership(sName)).collect()
    }

    /// A disconnected owner can outlive the credential that opened its socket.
    pub fn flistCaptureReconnectTimeouts(&self, dWindowSeconds: f64) -> Vec<OwnershipSnapshot> {
        let recordNow = Instant::now();
        self.dictOwners.iter()
            .filter(|(_, recordOwner)| recordOwner.recordActivity.fbIsPastReconnectWindow(recordNow, dWindowSeconds))
            .map(|(sName, recordOwner)| recordOwner.frecordCaptureOwnership(sName))
            .collect()
    }

    /// Check the current owners before a claim. A later adoption repeats the
    /// check under exclusive access, including when a poisoned owner remains.
    pub fn fnRequireSessionAvailable(
        &self, identityBrowser: &BrowserSessionIdentity, sName: &ResourceName,
    ) -> Result<(), OwnershipRegistryError> {
        if let Some((sHeldName, _)) = self.foptionaltFindBrowserOwner(identityBrowser) {
            if sHeldName != sName {
                return Err(OwnershipRegistryError::SessionAlreadyBound { sHeldName: sHeldName.clone() });
            }
        }
        Ok(())
    }

    /// Records facts only after the app has adopted the canonical resource lease.
    /// This method acquires no resource, issues no admission and mints no identity.
    pub fn fnRecordAdoptedOwner(
        &mut self, sName: ResourceName, identityResource: ResourceId,
        identityOwnership: OwnershipIdentity, optionalsPoison: Option<PythonString>,
    ) -> Result<(), OwnershipRegistryError> {
        self.fnRecordAdoptedOwnerWithContainerId(sName, identityResource, identityOwnership, optionalsPoison, None)
    }

    /// Store the separately resolved claim ID as a fact of an already authorized adoption.
    pub fn fnRecordAdoptedOwnerWithContainerId(
        &mut self, sName: ResourceName, identityResource: ResourceId, identityOwnership: OwnershipIdentity,
        optionalsPoison: Option<PythonString>, optionalsContainerId: Option<String>,
    ) -> Result<(), OwnershipRegistryError> {
        let optionalsContainerId = optionalsContainerId.filter(|sContainerId| !sContainerId.is_empty());
        self.fnInsertAdoptedOwner(sName, OwnershipRegistryRecord::frecordCreateAdopted(
            identityResource, identityOwnership, optionalsPoison, optionalsContainerId, self.iNextAdoptionOrder))
    }

    /// Record an already authorized acquisition and its first start as one adoption.
    /// Only this path captures which ownership the attempt established.
    pub fn ftRecordAdoptedStart(
        &mut self, sName: ResourceName, identityResource: ResourceId, identityOwnership: OwnershipIdentity,
        sOperationId: PythonString,
    ) -> Result<(OwnershipSnapshot, Arc<StartReservation>), OwnershipRegistryError> {
        let mut recordOwner = OwnershipRegistryRecord::frecordCreateAdopted(
            identityResource, identityOwnership, None, None, self.iNextAdoptionOrder);
        let recordCreated = Instant::now();
        let recordReservation = Arc::new(StartReservation {
            identityResource: Arc::clone(&recordOwner.identityResource), sOperationId,
            optionalidentityEstablished: Some(Arc::clone(&recordOwner.identityOwnership)),
            recordCreated, iCreationOrder: Arc::new(self.iNextStartCreationOrder),
            lockHeartbeat: Mutex::new((StartProgress::Reserved, recordCreated)),
            lockCancelObservation: OnceLock::new(),
        });
        let recordSnapshot = recordOwner.frecordCaptureOwnership(&sName);
        recordOwner.optionalrecordStartReservation = Some(LiveStartReservation {
            recordReservation: Arc::clone(&recordReservation), optionalsReservationLabel: None,
            identityInitiatingSession: recordOwner.identityOwnership.fidentityBorrowBrowserSession().clone(),
            optionalrecordDurableMember: None,
        });
        self.fnInsertAdoptedOwner(sName, recordOwner)?;
        self.fnAdvanceStartCreationOrder(recordReservation.recordCreated);
        Ok((recordSnapshot, recordReservation))
    }

    fn fnInsertAdoptedOwner(
        &mut self, sName: ResourceName, recordOwner: OwnershipRegistryRecord,
    ) -> Result<(), OwnershipRegistryError> {
        self.fnRequireSessionAvailable(recordOwner.identityOwnership.fidentityBorrowBrowserSession(), &sName)?;
        if self.dictOwners.contains_key(&sName) {
            return Err(OwnershipRegistryError::AlreadyOwned);
        }
        self.iNextAdoptionOrder = self.iNextAdoptionOrder.checked_add(1).expect("owner adoption order overflow");
        self.dictOwners.insert(sName, recordOwner);
        Ok(())
    }

    fn frecordReadOwnerForResource(
        &self, sName: &ResourceName, identityResource: &ResourceId,
    ) -> Result<&OwnershipRegistryRecord, OwnershipRegistryError> {
        let recordOwner = self.dictOwners.get(sName).ok_or(OwnershipRegistryError::MissingOwner)?;
        if recordOwner.identityResource.as_ref() != identityResource {
            return Err(OwnershipRegistryError::WrongResource);
        }
        Ok(recordOwner)
    }

    pub fn frecordCaptureOwnership(
        &self, sName: &ResourceName, identityResource: &ResourceId,
    ) -> Result<OwnershipSnapshot, OwnershipRegistryError> {
        let recordOwner = self.frecordReadOwnerForResource(sName, identityResource)?;
        Ok(recordOwner.frecordCaptureOwnership(sName))
    }

    pub fn foptionaliReadOwnerGeneration(&self, sName: &ResourceName) -> Option<&LeaseGeneration> {
        self.dictOwners.get(sName).map(|recordOwner| recordOwner.identityOwnership.fiBorrowOwnerGeneration())
    }

    fn frecordReadCurrentOwner(
        &self, recordSnapshot: &OwnershipSnapshot,
    ) -> Result<&OwnershipRegistryRecord, OwnershipRegistryError> {
        let recordOwner = self.frecordReadOwnerForResource(
            &recordSnapshot.sName, &recordSnapshot.identityResource,
        )?;
        if !Arc::ptr_eq(&recordSnapshot.identityOwnership, &recordOwner.identityOwnership)
            || !recordSnapshot.identityOwnership.fbOwnershipIdentityStillHolds(
                Some(recordOwner.identityOwnership.as_ref()),
            )
        {
            return Err(OwnershipRegistryError::StaleOwnership);
        }
        Ok(recordOwner)
    }

    fn frecordReadCurrentOwnerMut(
        &mut self, recordSnapshot: &OwnershipSnapshot,
    ) -> Result<&mut OwnershipRegistryRecord, OwnershipRegistryError> {
        self.frecordReadCurrentOwner(recordSnapshot)?;
        self.dictOwners.get_mut(&recordSnapshot.sName).ok_or(OwnershipRegistryError::MissingOwner)
    }

    /// Detach browser counts on supersession and retain the live start and agent activity.
    /// The app still owns credential transfer and physical closure of detached sockets.
    pub fn frecordReplaceAdoptedOwnership(
        &mut self, recordSnapshot: &OwnershipSnapshot, identitySuccessor: OwnershipIdentity,
    ) -> Result<OwnershipSnapshot, OwnershipRegistryError> {
        let resultSession = self.fnRequireSessionAvailable(
            identitySuccessor.fidentityBorrowBrowserSession(), &recordSnapshot.sName);
        let recordOwner = self.frecordReadCurrentOwnerMut(recordSnapshot)?;
        resultSession?;
        if recordOwner.optionalsPoison.is_some() {
            return Err(OwnershipRegistryError::Poisoned);
        }
        let identitySession = identitySuccessor.fidentityBorrowBrowserSession().clone();
        recordOwner.identityOwnership = Arc::new(identitySuccessor);
        recordOwner.recordActivity = BrowserActivity::default();
        recordOwner.recordLastSeenBeforeSocket = Instant::now();
        recordOwner.optionalerrorLastMaintenanceFailure = None;
        if !identitySession.fbIsEmpty() {
            if let Some(recordStart) = &mut recordOwner.optionalrecordStartReservation {
                recordStart.identityInitiatingSession = identitySession.clone();
            }
        }
        let recordSuccessor = recordOwner.frecordCaptureOwnership(&recordSnapshot.sName);
        if !identitySession.fbIsEmpty() {
            for recordResult in self.listSettledStartResults.iter_mut().filter(|recordResult|
                recordResult.sName == recordSnapshot.sName)
            {
                recordResult.identitySession = identitySession.clone();
            }
        }
        Ok(recordSuccessor)
    }

    /// Record already admitted work on the exact current owner.
    /// Completion tracks the same row across browser lease transfer.
    pub fn frecordBeginAdmittedAgentRequest(
        &mut self, recordSnapshot: &OwnershipSnapshot,
    ) -> Result<AdmittedAgentRequest, OwnershipRegistryError> {
        let recordOwner = self.frecordReadCurrentOwner(recordSnapshot)?;
        let mut lockActivity = recordOwner.lockAgentActivity.lock()
            .map_err(|_| OwnershipRegistryError::AgentActivityUnavailable)?;
        lockActivity.iInFlightAgentRequests = lockActivity.iInFlightAgentRequests.checked_add(1)
            .ok_or(OwnershipRegistryError::AgentRequestCountOverflow)?;
        lockActivity.optionalrecordLastChange = Some(Instant::now());
        Ok(AdmittedAgentRequest { lockAgentActivity: Arc::clone(&recordOwner.lockAgentActivity) })
    }

    /// Observe current activity for callers that own release or orphan arbitration.
    pub fn fbAgentIsLiveOnOwner(
        &self, recordSnapshot: &OwnershipSnapshot, dGraceSeconds: f64,
    ) -> Result<bool, OwnershipRegistryError> {
        let recordOwner = self.frecordReadCurrentOwner(recordSnapshot)?;
        let lockActivity = recordOwner.lockAgentActivity.lock()
            .map_err(|_| OwnershipRegistryError::AgentActivityUnavailable)?;
        Ok(lockActivity.fbIsLiveAt(Instant::now(), dGraceSeconds))
    }

    /// Observe record-level idle eligibility. The caller checks external work and owns settlement.
    pub fn fbOwnerIsReapable(
        &self, recordSnapshot: &OwnershipSnapshot, dGraceSeconds: f64,
    ) -> Result<bool, OwnershipRegistryError> {
        self.fbOwnerIsReapableAt(recordSnapshot, dGraceSeconds, Instant::now())
    }

    fn fbOwnerIsReapableAt(
        &self, recordSnapshot: &OwnershipSnapshot, dGraceSeconds: f64, recordNow: Instant,
    ) -> Result<bool, OwnershipRegistryError> {
        let recordOwner = self.frecordReadCurrentOwner(recordSnapshot)?;
        if recordOwner.optionalsPoison.is_some() || recordOwner.optionalrecordStartReservation.is_some()
            || recordOwner.optionalrecordDurableTask.is_some()
            || recordOwner.recordActivity.iLiveConnectionCount != 0
        {
            return Ok(false);
        }
        let recordLastSeen = if let Some(recordOrphaned) = recordOwner.recordActivity.optionalrecordOrphanedSince {
            let lockActivity = recordOwner.lockAgentActivity.lock()
                .map_err(|_| OwnershipRegistryError::AgentActivityUnavailable)?;
            if lockActivity.fbIsLiveAt(recordNow, dGraceSeconds) { return Ok(false); }
            recordOrphaned
        } else {
            recordOwner.recordActivity.optionalrecordLastChange.unwrap_or(recordOwner.recordLastSeenBeforeSocket)
        };
        Ok(recordNow.checked_duration_since(recordLastSeen)
            .is_some_and(|recordElapsed| recordElapsed.as_secs_f64() >= dGraceSeconds))
    }

    pub fn frecordReadBrowserActivity(
        &self, recordSnapshot: &OwnershipSnapshot,
    ) -> Result<BrowserActivity, OwnershipRegistryError> {
        Ok(self.frecordReadCurrentOwner(recordSnapshot)?.recordActivity)
    }

    /// Only the idempotent reclaim branch. Never grant a new lease or
    /// change the session binding on a mismatched or transitional claim.
    pub fn fbRefreshSameLeaseClaim(
        &mut self, recordSnapshot: &OwnershipSnapshot,
        identityBrowser: &BrowserSessionIdentity, identityLease: &LeaseIdentity,
    ) -> Result<bool, OwnershipRegistryError> {
        self.fnRequireSessionAvailable(identityBrowser, &recordSnapshot.sName)?;
        let recordOwner = self.frecordReadCurrentOwnerMut(recordSnapshot)?;
        if recordOwner.optionalsPoison.is_some() {
            return Err(OwnershipRegistryError::Poisoned);
        }
        if !recordOwner.identityOwnership.fbMatchesPresentedLease(identityBrowser, identityLease) {
            return Ok(false);
        }
        recordOwner.fnRefreshActiveClock(Instant::now());
        Ok(true)
    }

    /// Attach one authorized attempt to an already adopted owner. An occupied slot returns None.
    /// The returned handle is compared by object identity during settlement.
    pub fn foptionalrecordReserveStart(
        &mut self, recordSnapshot: &OwnershipSnapshot, sOperationId: PythonString,
    ) -> Result<Option<Arc<StartReservation>>, OwnershipRegistryError> {
        let iCreationOrder = self.iNextStartCreationOrder;
        let recordOwner = self.frecordReadCurrentOwnerMut(recordSnapshot)?;
        if recordOwner.optionalrecordStartReservation.is_some() { return Ok(None); }
        let recordCreated = Instant::now();
        let recordReservation = Arc::new(StartReservation {
            identityResource: Arc::clone(&recordOwner.identityResource), sOperationId, optionalidentityEstablished: None,
            recordCreated, iCreationOrder: Arc::new(iCreationOrder),
            lockHeartbeat: Mutex::new((StartProgress::Reserved, recordCreated)),
            lockCancelObservation: OnceLock::new(),
        });
        recordOwner.optionalrecordStartReservation = Some(LiveStartReservation {
            recordReservation: Arc::clone(&recordReservation), optionalsReservationLabel: None,
            identityInitiatingSession: recordOwner.identityOwnership.fidentityBorrowBrowserSession().clone(),
            optionalrecordDurableMember: None,
        });
        self.fnAdvanceStartCreationOrder(recordReservation.recordCreated);
        Ok(Some(recordReservation))
    }

    fn fnAdvanceStartCreationOrder(&mut self, recordCreated: Instant) {
        self.iNextStartCreationOrder = self.iNextStartCreationOrder.checked_add(1)
            .expect("start reservation creation order overflow");
        self.fnPruneSettledStartResults(recordCreated);
    }

    fn fnRetainSettledStart(
        &mut self, sName: &ResourceName, tAttribution: (Option<String>, BrowserSessionIdentity),
        recordReservation: &StartReservation, tOutcome: (StartResultState, bool), recordSettled: Instant,
        optionalsCreatedContainerId: Option<String>, optionalsSafeError: Option<String>,
    ) {
        let (optionalsReservationLabel, identitySession) = tAttribution;
        self.listSettledStartResults.push(SettledStartRetention { sName: sName.clone(), identitySession,
            recordCreated: recordReservation.recordCreated, iCreationOrder: Arc::clone(&recordReservation.iCreationOrder),
            recordSettled, tOutcome, optionalsReservationLabel, optionalsCreatedContainerId, optionalsSafeError });
        // A retry can acknowledge this result before the next open or poll enforces the caps.
    }

    /// Observe one exact reservation's retained status and quarantine flag.
    /// Delivery authorization and lease selection remain with the caller.
    pub fn foptionaltReadStartResult(
        &mut self, recordReservation: &Arc<StartReservation>,
    ) -> Option<(StartResultState, bool)> {
        self.foptionaltReadStartResultAt(recordReservation, Instant::now())
    }

    fn foptionaltReadStartResultAt(
        &mut self, recordReservation: &Arc<StartReservation>, recordNow: Instant,
    ) -> Option<(StartResultState, bool)> {
        self.fnPruneSettledStartResults(recordNow);
        if self.dictOwners.values().any(|recordOwner| recordOwner.fbMatchesStartReservation(recordReservation)) {
            return Some((StartResultState::Pending, false));
        }
        self.listSettledStartResults.iter().find(|recordResult|
            Arc::ptr_eq(&recordResult.iCreationOrder, &recordReservation.iCreationOrder))
            .map(|recordResult| recordResult.tOutcome)
    }

    /// The caller supplies the authenticated session or None for an unknown session.
    /// Repeated polls are observations. They apply retention and carry no ownership authority.
    pub fn frecordObserveStartPoll(
        &mut self, sName: &ResourceName, optionalidentitySession: Option<&BrowserSessionIdentity>,
    ) -> StartPollObservation {
        self.frecordObserveStartPollAt(sName, optionalidentitySession, Instant::now())
    }

    fn frecordObserveStartPollAt(
        &mut self, sName: &ResourceName, optionalidentitySession: Option<&BrowserSessionIdentity>,
        recordNow: Instant,
    ) -> StartPollObservation {
        use StartPollObservation::*;

        let Some(identitySession) = optionalidentitySession.filter(|identitySession| !identitySession.fbIsEmpty())
        else {
            return UnknownSession;
        };
        self.fnPruneSettledStartResults(recordNow);
        let optionalrecordOwner = self.dictOwners.get(sName);
        let optionalidentityCurrent = optionalrecordOwner.map(|recordOwner|
            recordOwner.identityOwnership.fidentityBorrowBrowserSession());
        let optionaltSettled = self.foptionaltFindLatestPublishedStartResult(sName);
        if let Some(recordStart) = optionalrecordOwner.and_then(|recordOwner| recordOwner.optionalrecordStartReservation.as_ref()) {
            let recordReservation = &recordStart.recordReservation;
            if optionaltSettled.is_none_or(|(recordResult, _)| {
                // Python's max preserves the first insertion when creation times tie.
                (recordReservation.recordCreated, Reverse(*recordReservation.iCreationOrder))
                    > (recordResult.recordCreated, Reverse(*recordResult.iCreationOrder))
            }) {
                return if &recordStart.identityInitiatingSession == identitySession || optionalidentityCurrent == Some(identitySession) {
                    let (_, recordHeartbeat) = recordReservation.ftReadHeartbeat();
                    let dAgeSeconds = recordNow.saturating_duration_since(recordHeartbeat).as_secs_f64();
                    Pending { optionalsReservationLabel: recordStart.optionalsReservationLabel.clone(),
                        bHeartbeatStale: dAgeSeconds >= self.dHeartbeatStaleSeconds }
                } else {
                    Denied
                };
            }
        }
        let Some((recordResult, sReservationLabel)) = optionaltSettled else {
            return match optionalrecordOwner {
                Some(recordOwner) if optionalidentityCurrent == Some(identitySession) => Owned {
                    optionalsContainerId: recordOwner.optionalsContainerId.clone(),
                },
                _ => MissingResult,
            };
        };
        match recordResult.tOutcome {
            (StartResultState::Failed, bQuarantined) if &recordResult.identitySession == identitySession =>
                Failed { sReservationLabel: sReservationLabel.to_owned(), bQuarantined,
                    optionalsSafeError: recordResult.optionalsSafeError.clone() },
            (StartResultState::Succeeded, _) => match optionalrecordOwner {
                Some(recordOwner) if optionalidentityCurrent.is_some_and(|identityCurrent|
                    identityCurrent.fbIsEmpty() || identityCurrent == identitySession) =>
                    SucceededCurrent {
                        sReservationLabel: sReservationLabel.to_owned(),
                        optionalsContainerId: recordOwner.optionalsContainerId.clone(),
                    },
                None if &recordResult.identitySession == identitySession =>
                    recordResult.optionalsCreatedContainerId.as_ref().map_or(Denied, |sCreatedContainerId|
                        SucceededReleased { sReservationLabel: sReservationLabel.to_owned(), sCreatedContainerId: sCreatedContainerId.clone() }),
                _ => Denied,
            },
            _ => Denied,
        }
    }

    fn foptionaltFindLatestPublishedStartResult(
        &self, sName: &ResourceName,
    ) -> Option<(&SettledStartRetention, &str)> {
        self.listSettledStartResults.iter().filter(|recordResult| &recordResult.sName == sName)
            .filter_map(|recordResult| recordResult.optionalsReservationLabel.as_deref()
                .map(|sReservationLabel| (recordResult, sReservationLabel)))
            .max_by_key(|(recordResult, _)| (recordResult.recordCreated, Reverse(*recordResult.iCreationOrder)))
    }

    /// A caller supplies its authenticated session. Only the exact prior result can be acknowledged.
    /// Neither the observation nor acknowledgement authorizes a new start.
    pub fn ftCheckPriorStartResult(
        &mut self, sName: &ResourceName, identityInitiatingSession: &BrowserSessionIdentity,
        optionalsAcknowledgement: Option<&str>,
    ) -> (StartRetryObservation, bool) {
        if identityInitiatingSession.fbIsEmpty() {
            return (StartRetryObservation::MissingSession, false);
        }
        if let Some((recordOwner, recordStart)) = self.dictOwners.get(sName).and_then(|recordOwner|
            recordOwner.optionalrecordStartReservation.as_ref().map(|recordStart| (recordOwner, recordStart)))
        {
            let identityCurrentSession = recordOwner.identityOwnership.fidentityBorrowBrowserSession();
            let recordObservation = if identityCurrentSession.fbIsEmpty() || identityCurrentSession == identityInitiatingSession {
                StartRetryObservation::AlreadyPending { optionalsReservationLabel: recordStart.optionalsReservationLabel.clone() }
            } else {
                StartRetryObservation::ForeignPending
            };
            return (recordObservation, false);
        }
        let optionaliAcknowledged = optionalsAcknowledgement.filter(|sLabel| !sLabel.is_empty()).and_then(|sLabel|
            self.listSettledStartResults.iter().position(|recordResult| &recordResult.sName == sName
                && &recordResult.identitySession == identityInitiatingSession
                && recordResult.optionalsReservationLabel.as_deref() == Some(sLabel)));
        if let Some(iAcknowledged) = optionaliAcknowledged {
            self.listSettledStartResults.remove(iAcknowledged);
        }
        self.fnPruneSettledStartResults(Instant::now());
        let bHasPriorFailure = self.foptionaltFindLatestPublishedStartResult(sName)
            .is_some_and(|(recordResult, _)| recordResult.tOutcome.0 == StartResultState::Failed
                && &recordResult.identitySession == identityInitiatingSession);
        let recordObservation = if bHasPriorFailure {
            StartRetryObservation::UnacknowledgedFailure
        } else {
            StartRetryObservation::NoPriorFailure
        };
        (recordObservation, optionaliAcknowledged.is_some())
    }

    fn fnPruneSettledStartResults(&mut self, recordNow: Instant) {
        self.listSettledStartResults.retain(|recordResult| {
            let dLifetimeSeconds = if recordResult.tOutcome.0 == StartResultState::Failed {
                self.dFailedStartResultLifetimeSeconds
            } else {
                self.dStartResultLifetimeSeconds
            };
            let dAgeSeconds = recordNow.saturating_duration_since(recordResult.recordSettled).as_secs_f64();
            dAgeSeconds.partial_cmp(&dLifetimeSeconds).is_none_or(|recordOrder| recordOrder.is_lt())
        });
        // Session caps keep the earlier insertion when both timestamps tie.
        self.listSettledStartResults.sort_by(|recordLeft, recordRight|
            recordRight.recordSettled.cmp(&recordLeft.recordSettled)
                .then_with(|| recordRight.recordCreated.cmp(&recordLeft.recordCreated))
                .then_with(|| recordLeft.iCreationOrder.cmp(&recordRight.iCreationOrder)));
        let mut dictCountBySession = BTreeMap::new();
        self.listSettledStartResults.retain(|recordResult| {
            let iCount = dictCountBySession.entry(recordResult.identitySession.fsBorrowSessionId().to_owned()).or_insert(0);
            *iCount += 1;
            *iCount <= I_SETTLED_START_RESULT_CAP_PER_SESSION
        });
        let iExcess = self.listSettledStartResults.len().saturating_sub(I_SETTLED_START_RESULT_CAP_TOTAL);
        if iExcess != 0 {
            // Hub eviction drops the earlier insertion when both timestamps tie.
            self.listSettledStartResults.sort_by(|recordLeft, recordRight|
                recordLeft.recordSettled.cmp(&recordRight.recordSettled)
                    .then_with(|| recordLeft.recordCreated.cmp(&recordRight.recordCreated))
                    .then_with(|| recordLeft.iCreationOrder.cmp(&recordRight.iCreationOrder)));
            drop(self.listSettledStartResults.drain(..iExcess));
        }
    }

    /// Mirror the Cancel route's lifecycle check. A live Start precedes lease delivery.
    pub fn fbCheckBrowserStartForCancel(
        &self, sName: &ResourceName, identitySession: &BrowserSessionIdentity, identityLease: &LeaseIdentity,
    ) -> Result<bool, OwnershipRegistryError> {
        if identitySession.fbIsEmpty() { return Err(OwnershipRegistryError::ForeignLease); }
        let Some(recordOwner) = self.dictOwners.get(sName) else { return Ok(false); };
        let identityCurrent = recordOwner.identityOwnership.fidentityBorrowBrowserSession();
        if recordOwner.optionalrecordStartReservation.is_some()
            && (identityCurrent.fbIsEmpty() || identityCurrent == identitySession)
        {
            return Ok(true);
        }
        if !recordOwner.identityOwnership.fbBrowserSessionOwnsLease(identitySession, identityLease) {
            return Err(OwnershipRegistryError::ForeignLease);
        }
        Ok(false)
    }

    /// Require the live owner and exact reservation allocation without changing either.
    pub fn fnRequireCurrentStartReservation(
        &self, recordSnapshot: &OwnershipSnapshot, recordReservation: &Arc<StartReservation>,
    ) -> Result<(), OwnershipRegistryError> {
        let recordOwner = self.frecordReadCurrentOwner(recordSnapshot)?;
        if !recordOwner.fbMatchesStartReservation(recordReservation) {
            return Err(OwnershipRegistryError::StaleStartReservation);
        }
        Ok(())
    }

    /// Capture the exact reservation's observation while the app authorizes cancellation.
    pub fn frecordCaptureStartCancelObservation(
        &self, recordSnapshot: &OwnershipSnapshot, recordReservation: &Arc<StartReservation>,
    ) -> Result<Arc<StartCancelObservation>, OwnershipRegistryError> {
        self.fnRequireCurrentStartReservation(recordSnapshot, recordReservation)?;
        Ok(Arc::clone(recordReservation.lockCancelObservation.get_or_init(Arc::default)))
    }

    /// Issue the sole task for the current reservation. The issuance stays with the
    /// reservation across ownership transfer and is never reset on that allocation.
    pub fn fnIssueStartTask(
        &mut self, recordSnapshot: &OwnershipSnapshot, recordReservation: &Arc<StartReservation>,
        sReservationLabel: &str,
    ) -> Result<(), OwnershipRegistryError> {
        self.fnIssueStartTaskForInitiator(recordSnapshot, recordReservation, sReservationLabel, None)
    }

    /// Issue an already authorized task. A browser supplies its authenticated identity.
    /// An empty legacy owner binding attributes the outcome to that caller.
    pub fn fnIssueStartTaskForInitiator(
        &mut self, recordSnapshot: &OwnershipSnapshot, recordReservation: &Arc<StartReservation>,
        sReservationLabel: &str, optionalidentityInitiator: Option<&BrowserSessionIdentity>,
    ) -> Result<(), OwnershipRegistryError> {
        let recordOwner = self.frecordReadCurrentOwner(recordSnapshot)?;
        let Some(recordCurrent) = &recordOwner.optionalrecordStartReservation
        else { return Err(OwnershipRegistryError::StaleStartReservation); };
        if !Arc::ptr_eq(&recordCurrent.recordReservation, recordReservation) {
            return Err(OwnershipRegistryError::StaleStartReservation);
        }
        let identityOwner = recordOwner.identityOwnership.fidentityBorrowBrowserSession();
        let identityInitiatingSession = match optionalidentityInitiator {
            Some(identityInitiator) if identityInitiator.fbIsEmpty()
                || (!identityOwner.fbIsEmpty() && identityOwner != identityInitiator) =>
                return Err(OwnershipRegistryError::ForeignStartSession),
            Some(identityInitiator) if identityOwner.fbIsEmpty() => identityInitiator,
            _ => identityOwner,
        }.clone();
        if recordCurrent.optionalsReservationLabel.is_some() {
            return Err(OwnershipRegistryError::StartTaskAlreadyIssued);
        }
        if sReservationLabel.len() != 32 || !sReservationLabel.bytes().all(|iByte| matches!(iByte, b'0'..=b'9' | b'a'..=b'f')) {
            return Err(OwnershipRegistryError::InvalidStartReservationLabel);
        }
        if self.dictOwners.values().flat_map(|recordOther| [
            recordOther.optionalrecordStartReservation.as_ref(),
            recordOther.optionalrecordUnconfirmedDurableStart.as_ref(),
        ].into_iter().flatten())
            .any(|recordOther| recordOther.optionalsReservationLabel.as_deref() == Some(sReservationLabel))
            || self.listSettledStartResults.iter().any(|recordResult|
                recordResult.optionalsReservationLabel.as_deref() == Some(sReservationLabel))
        {
            return Err(OwnershipRegistryError::StartReservationLabelInUse);
        }
        let recordOwner = self.frecordReadCurrentOwnerMut(recordSnapshot)?;
        let recordStart = recordOwner.optionalrecordStartReservation.as_mut().expect("matched start slot remains current");
        recordStart.optionalsReservationLabel = Some(sReservationLabel.into());
        recordStart.identityInitiatingSession = identityInitiatingSession;
        Ok(())
    }

    /// Commit the confirmed Docker ID to the owner and the exact successful attempt.
    /// The caller supplies the full ID from the settled create child and confirmed journal.
    pub fn fbSettleSuccessfulStart(
        &mut self, recordSnapshot: &OwnershipSnapshot, recordReservation: &Arc<StartReservation>,
        sCreatedContainerId: &str,
    ) -> Result<bool, OwnershipRegistryError> {
        let recordOwner = self.frecordReadCurrentOwnerMut(recordSnapshot)?;
        if !recordOwner.fbMatchesStartReservation(recordReservation) { return Ok(false); }
        recordOwner.fnRefreshActiveClock(Instant::now());
        recordOwner.optionalsContainerId = Some(sCreatedContainerId.to_owned());
        let tAttribution = recordOwner.ftTakeSettledStartAttribution(true);
        let tOutcome = (StartResultState::Succeeded, false);
        self.fnRetainSettledStart(&recordSnapshot.sName, tAttribution, recordReservation,
            tOutcome, Instant::now(), Some(sCreatedContainerId.to_owned()), None);
        if let Some(recordObservation) = recordReservation.lockCancelObservation.get() {
            recordObservation.fnPublishOutcome(tOutcome, true);
        }
        Ok(true)
    }

    /// Fence unresolved work and clear the matching failed attempt. Return (cleared, may release).
    /// The caller supplies both settlement facts and retains the mutation lock through any release.
    /// Conclusive physical settlement requires launch exit and confirmed container cleanup.
    pub fn ftSettleFailedStart(
        &mut self, recordSnapshot: &OwnershipSnapshot, recordReservation: &Arc<StartReservation>,
        identityLease: &LeaseIdentity, bPhysicalSettlementConclusive: bool, bJournalSettlementConclusive: bool,
    ) -> Result<(bool, bool), OwnershipRegistryError> {
        self.ftSettleFailedStartWithExplanation(recordSnapshot, recordReservation, identityLease,
            bPhysicalSettlementConclusive, bJournalSettlementConclusive, None)
    }

    /// Publish only the caller's display-safe failure alongside the matching reservation's outcome.
    pub fn ftSettleFailedStartWithExplanation(
        &mut self, recordSnapshot: &OwnershipSnapshot, recordReservation: &Arc<StartReservation>,
        identityLease: &LeaseIdentity, bPhysicalSettlementConclusive: bool, bJournalSettlementConclusive: bool,
        optionalsSafeError: Option<String>,
    ) -> Result<(bool, bool), OwnershipRegistryError> {
        let recordOwner = self.frecordReadCurrentOwnerMut(recordSnapshot)?;
        if !Arc::ptr_eq(&recordOwner.identityResource, &recordReservation.identityResource) {
            return Ok((false, false));
        }
        let bMatchesStart = recordOwner.fbMatchesStartReservation(recordReservation);
        if !bPhysicalSettlementConclusive || (bMatchesStart && !bJournalSettlementConclusive) {
            recordOwner.optionalsPoison = Some(recordReservation.sOperationId.clone());
        }
        if !bMatchesStart {
            if bPhysicalSettlementConclusive {
                recordOwner.fnFinishUnconfirmedDurableStart(recordReservation);
                if let Some(recordObservation) = recordReservation.lockCancelObservation.get() {
                    recordObservation.fnFinishQuarantinedOutcome();
                }
            }
            return Ok((false, false));
        }
        let tAttribution = recordOwner.ftTakeSettledStartAttribution(bPhysicalSettlementConclusive);
        let bMayRelease = bPhysicalSettlementConclusive && bJournalSettlementConclusive
            && recordOwner.optionalrecordDurableTask.is_none()
            && recordReservation.optionalidentityEstablished.as_ref().is_some_and(|identityAdopted|
                Arc::ptr_eq(identityAdopted, &recordOwner.identityOwnership) && identityAdopted.fbDidEstablishOwnership())
            && recordOwner.identityOwnership.fbReleaseWouldBePermitted(
                recordOwner.optionalsPoison.is_some(),
                recordOwner.identityOwnership.fidentityBorrowBrowserSession(), identityLease,
            );
        let tOutcome = (StartResultState::Failed, !bPhysicalSettlementConclusive || !bJournalSettlementConclusive);
        self.fnRetainSettledStart(&recordSnapshot.sName, tAttribution, recordReservation,
            tOutcome, Instant::now(), None, optionalsSafeError);
        if let Some(recordObservation) = recordReservation.lockCancelObservation.get() {
            recordObservation.fnPublishOutcome(tOutcome, bPhysicalSettlementConclusive);
        }
        Ok((true, bMayRelease))
    }

    /// Retain the current lease, poison and live counts until their own settlement.
    pub fn fbMarkBrowserOrphaned(
        &mut self, recordSnapshot: &OwnershipSnapshot, identityBrowser: &BrowserSessionIdentity,
    ) -> bool {
        let Ok(recordOwner) = self.frecordReadCurrentOwnerMut(recordSnapshot) else { return false; };
        if identityBrowser.fbIsEmpty() || recordOwner.identityOwnership.fidentityBorrowBrowserSession() != identityBrowser
            || recordOwner.recordActivity.optionalrecordOrphanedSince.is_some()
        {
            return false;
        }
        recordOwner.recordActivity.optionalrecordOrphanedSince = Some(Instant::now());
        true
    }

    /// The app checks origin, browser credential and bound lease before shutdown
    /// admission. Recheck the pair here when counting the browser socket.
    pub fn frecordOpenBrowserConnection(
        &mut self, recordSnapshot: &OwnershipSnapshot, identityBrowser: &BrowserSessionIdentity,
        identityLease: &LeaseIdentity, recordLane: BrowserLane,
    ) -> Result<BrowserConnection, OwnershipRegistryError> {
        let recordOwner = self.frecordReadCurrentOwnerMut(recordSnapshot)?;
        if recordOwner.recordActivity.optionalrecordOrphanedSince.is_some()
            || !recordOwner.identityOwnership.fbBrowserSessionOwnsLease(identityBrowser, identityLease)
        {
            return Err(OwnershipRegistryError::ForeignLease);
        }
        let recordActivity = &mut recordOwner.recordActivity;
        if recordLane == BrowserLane::Pipeline {
            if recordOwner.optionalsPoison.is_some() {
                return Err(OwnershipRegistryError::Poisoned);
            }
            if recordActivity.bPipelineConnected {
                return Err(OwnershipRegistryError::DuplicatePipeline);
            }
        }
        recordActivity.iLiveConnectionCount = recordActivity.iLiveConnectionCount.checked_add(1)
            .ok_or(OwnershipRegistryError::ConnectionCountOverflow)?;
        recordActivity.bPipelineConnected |= recordLane == BrowserLane::Pipeline;
        recordActivity.optionalrecordLastChange = Some(Instant::now());
        Ok(BrowserConnection { recordOwnership: recordSnapshot.clone(), recordLane })
    }

    /// The terminal input loop checks only its original session. Pipeline
    /// frames also need the current, unpoisoned owner on every dispatch.
    pub fn fbAllowBrowserFrame(
        &self, recordConnection: &BrowserConnection, identityBrowser: &BrowserSessionIdentity,
    ) -> bool {
        let recordAccepted = &recordConnection.recordOwnership;
        if recordAccepted.identityOwnership.fidentityBorrowBrowserSession() != identityBrowser {
            return false;
        }
        recordConnection.recordLane == BrowserLane::Terminal
            || self.frecordReadCurrentOwner(recordAccepted)
                .is_ok_and(|recordOwner| recordOwner.optionalsPoison.is_none()
                    && recordOwner.recordActivity.optionalrecordOrphanedSince.is_none())
    }

    /// Consume one unique record. A detached socket cannot change its successor's clock.
    pub fn fnRecordBrowserDisconnect(
        &mut self, recordConnection: BrowserConnection,
    ) -> Result<(), (OwnershipRegistryError, BrowserConnection)> {
        let recordOwner = match self.frecordReadCurrentOwnerMut(&recordConnection.recordOwnership) {
            Ok(recordOwner) => recordOwner,
            Err(errorOwner) => return Err((errorOwner, recordConnection)),
        };
        let recordActivity = &mut recordOwner.recordActivity;
        recordActivity.iLiveConnectionCount -= 1;
        if recordConnection.recordLane == BrowserLane::Pipeline {
            recordActivity.bPipelineConnected = false;
        }
        recordActivity.optionalrecordLastChange = Some(Instant::now());
        Ok(())
    }

    /// Identity binding only; mutation admission must also inspect current poison.
    pub fn fbBrowserSessionOwnsLease(
        &self, recordSnapshot: &OwnershipSnapshot,
        identityBrowser: &BrowserSessionIdentity, identityLease: &LeaseIdentity,
    ) -> Result<bool, OwnershipRegistryError> {
        let recordOwner = self.frecordReadCurrentOwner(recordSnapshot)?;
        Ok(recordOwner.identityOwnership.fbBrowserSessionOwnsLease(identityBrowser, identityLease))
    }

    /// This is arbitration only: true never removes an owner or frees a lock.
    pub fn fbReleaseWouldBePermitted(
        &self, recordSnapshot: &OwnershipSnapshot,
        identityBrowser: &BrowserSessionIdentity, identityLease: &LeaseIdentity,
    ) -> Result<bool, OwnershipRegistryError> {
        let recordOwner = self.frecordReadCurrentOwner(recordSnapshot)?;
        Ok(recordOwner.identityOwnership.fbReleaseWouldBePermitted(
            recordOwner.optionalsPoison.is_some(), identityBrowser, identityLease,
        ))
    }

    /// Commit a release after the caller has authorized and completed the external drain.
    /// The caller owns all journal, terminal, agent, channel and Council settlement.
    /// The preflight verifies readiness without closing. Only its success removes the owner.
    /// The caller then closes the held exclusion under the same exclusive access.
    pub fn fnCommitDrainedRelease<E, F>(
        &mut self, recordSnapshot: &OwnershipSnapshot, identityBrowser: &BrowserSessionIdentity,
        identityLease: &LeaseIdentity, genericRecheck: F,
    ) -> Result<Result<(), E>, OwnershipRegistryError>
    where F: FnOnce() -> Result<(), E>,
    {
        let recordOwner = self.frecordReadCurrentOwner(recordSnapshot)?;
        let bPoisoned = recordOwner.optionalsPoison.is_some();
        if !recordOwner.identityOwnership.fbReleaseWouldBePermitted(bPoisoned, identityBrowser, identityLease) {
            return Err(if bPoisoned && recordOwner.identityOwnership.fbMatchesPresentedLease(identityBrowser, identityLease) {
                OwnershipRegistryError::Poisoned
            } else { OwnershipRegistryError::ForeignLease });
        }
        if recordOwner.optionalrecordDurableTask.is_some() {
            return Err(OwnershipRegistryError::ReleaseLiveDurableTask);
        }
        if recordOwner.optionalrecordStartReservation.is_some() {
            return Err(OwnershipRegistryError::ReleaseStartPending);
        }
        if recordOwner.recordActivity.iLiveConnectionCount != 0 {
            return Err(OwnershipRegistryError::ReleaseLiveBrowserConnections);
        }
        if self.foptionalsetBorrowLiveTerminalIds(&recordSnapshot.sName).is_some() {
            return Err(OwnershipRegistryError::ReleaseLiveTerminalRecords);
        }
        let resultRecheck = genericRecheck();
        if resultRecheck.is_ok() { drop(self.dictOwners.remove(&recordSnapshot.sName)); }
        Ok(resultRecheck)
    }

    pub fn fbReadPoisonPresence(
        &self, recordSnapshot: &OwnershipSnapshot,
    ) -> Result<bool, OwnershipRegistryError> {
        Ok(self.frecordReadCurrentOwner(recordSnapshot)?.optionalsPoison.is_some())
    }

    /// The app must fence channels with this transition under its existing lock.
    /// There is no clear-poison operation before reconciliation is implemented.
    pub fn fnRecordPoison(
        &mut self, recordSnapshot: &OwnershipSnapshot, sPoison: PythonString,
    ) -> Result<(), OwnershipRegistryError> {
        self.frecordReadCurrentOwnerMut(recordSnapshot)?.optionalsPoison = Some(sPoison);
        Ok(())
    }

    /// A failed observation retains this owner and touches no other resource.
    pub fn fnRetainAfterMaintenanceFailure(
        &mut self, recordSnapshot: &OwnershipSnapshot, errorFailure: OwnershipMaintenanceFailure,
    ) -> Result<(), OwnershipRegistryError> {
        self.frecordReadCurrentOwnerMut(recordSnapshot)?.optionalerrorLastMaintenanceFailure = Some(errorFailure);
        Ok(())
    }

    /// The last observed failure is a report, not a new release/admission rule.
    pub fn foptionalerrorReadLastMaintenanceFailure(
        &self, recordSnapshot: &OwnershipSnapshot,
    ) -> Result<Option<OwnershipMaintenanceFailure>, OwnershipRegistryError> {
        Ok(self.frecordReadCurrentOwner(recordSnapshot)?.optionalerrorLastMaintenanceFailure)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::Duration;
    use vaibify_domain::operationJournal::JournalInteger;
    use vaibify_domain::resourceIdentity::LeaseGeneration;

    fn fidentityCreateFixture(sLease: &str, sGeneration: &str, sBrowser: &str) -> OwnershipIdentity {
        OwnershipIdentity::fidentityRecordOwnership(
            LeaseIdentity::fidentityCreateLease(String::from("<no prior owner>")),
            LeaseIdentity::fidentityCreateLease(String::from(sLease)),
            LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal(sGeneration).unwrap()),
            BrowserSessionIdentity::fidentityCreateSession(String::from(sBrowser)),
        )
    }

    fn frecordAdoptFixture(
        dictRegistry: &mut RuntimeOwnershipRegistry, sName: &str, sId: &str,
        sLease: &str, sGeneration: &str, sBrowser: &str,
    ) -> OwnershipSnapshot {
        let sResourceName = ResourceName::fsCreate(String::from(sName));
        let identityResource = ResourceId::fidentityCreateId(String::from(sId));
        dictRegistry.fnRecordAdoptedOwner(
            sResourceName.clone(), identityResource.clone(),
            fidentityCreateFixture(sLease, sGeneration, sBrowser), None,
        ).unwrap();
        dictRegistry.frecordCaptureOwnership(&sResourceName, &identityResource).unwrap()
    }

    #[test]
    fn fnKeepMemoryTargetsInAdoptionOrderThroughTransferAndReplacement() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let sFirst = ResourceName::fsCreate("zulu".into());
        let sNext = ResourceName::fsCreate("alpha".into());
        let identityFirst = ResourceId::fidentityCreateId("first-resource".into());
        dictRegistry.fnRecordAdoptedOwnerWithContainerId(sFirst.clone(), identityFirst.clone(),
            fidentityCreateFixture("lease-A", "7", "browser-A"), None, Some(S_FIRST_CREATED_CONTAINER_ID.into())).unwrap();
        let recordFirst = dictRegistry.frecordCaptureOwnership(&sFirst, &identityFirst).unwrap();
        let (recordNext, recordStart) = dictRegistry.ftRecordAdoptedStart(
            sNext.clone(), ResourceId::fidentityCreateId("second-resource".into()),
            fidentityCreateFixture("lease-B", "1", "browser-B"), PythonString::fsCreateFromUnicode("second-start")).unwrap();
        let listBefore = dictRegistry.flistCaptureMemoryTargets();
        assert_eq!(listBefore, vec![
            (sFirst.clone(), S_FIRST_CREATED_CONTAINER_ID.into()), (sNext.clone(), String::new())]);
        let recordTransferred = dictRegistry.frecordReplaceAdoptedOwnership(
            &recordFirst, fidentityCreateFixture("lease-C", "8", "browser-C")).unwrap();
        assert_eq!(dictRegistry.flistCaptureMemoryTargets(), listBefore);
        dictRegistry.fnIssueStartTask(&recordNext, &recordStart, S_FIRST_START_LABEL).unwrap();
        assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordNext, &recordStart, S_SECOND_CREATED_CONTAINER_ID), Ok(true));
        assert!(listBefore[1].1.is_empty());
        assert_eq!(dictRegistry.flistCaptureMemoryTargets()[1].1, S_SECOND_CREATED_CONTAINER_ID);
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession("browser-C".into());
        let identityLease = LeaseIdentity::fidentityCreateLease("lease-C".into());
        assert_eq!(dictRegistry.fnCommitDrainedRelease(
            &recordTransferred, &identityBrowser, &identityLease, || Ok::<(), ()>(())), Ok(Ok(())));
        dictRegistry.fnRecordAdoptedOwner(sFirst.clone(), identityFirst,
            fidentityCreateFixture("lease-D", "9", "browser-D"), None).unwrap();
        assert_eq!(dictRegistry.flistCaptureMemoryTargets(), vec![
            (sNext, S_SECOND_CREATED_CONTAINER_ID.into()), (sFirst, String::new())]);
    }

    #[test]
    fn fnStampAdmittedAgentEntryAndCancellationAndApplyStrictGrace() {
        use std::future::Future;
        use std::task::{Context, Waker};
        use std::time::Duration;

        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "alpha-id", "lease-A", "7", "browser-A");
        let lockAgentActivity = Arc::clone(&dictRegistry.frecordReadCurrentOwner(&recordOwner).unwrap().lockAgentActivity);
        assert_eq!(dictRegistry.fbAgentIsLiveOnOwner(&recordOwner, f64::INFINITY), Ok(false));
        let recordBeforeEntry = Instant::now();
        let recordRequest = dictRegistry.frecordBeginAdmittedAgentRequest(&recordOwner).unwrap();
        let recordBeforeCancellation = {
            let mut lockActivity = lockAgentActivity.lock().unwrap();
            assert_eq!(lockActivity.iInFlightAgentRequests, 1);
            let recordEntered = lockActivity.optionalrecordLastChange.unwrap();
            assert!((recordBeforeEntry..=Instant::now()).contains(&recordEntered));
            // Give a missed exit stamp a deterministically distinguishable value.
            lockActivity.optionalrecordLastChange = recordEntered.checked_sub(Duration::from_millis(1));
            Instant::now()
        };
        {
            let mut futureRequest = std::pin::pin!(async move {
                std::future::pending::<()>().await;
                drop(recordRequest);
            });
            let mut recordContext = Context::from_waker(Waker::noop());
            assert!(futureRequest.as_mut().poll(&mut recordContext).is_pending());
            assert_eq!(dictRegistry.fbAgentIsLiveOnOwner(&recordOwner, f64::NAN), Ok(true));
        }
        let lockActivity = lockAgentActivity.lock().unwrap();
        assert_eq!(lockActivity.iInFlightAgentRequests, 0);
        let recordChanged = lockActivity.optionalrecordLastChange.unwrap();
        assert!((recordBeforeCancellation..=Instant::now()).contains(&recordChanged));
        let recordDeadline = recordChanged + Duration::from_millis(15250);
        assert!(lockActivity.fbIsLiveAt(recordDeadline - Duration::from_nanos(1), 15.25));
        assert!(!lockActivity.fbIsLiveAt(recordDeadline, 15.25));
        assert!(!lockActivity.fbIsLiveAt(recordDeadline + Duration::from_nanos(1), 15.25));
        assert!(lockActivity.fbIsLiveAt(recordDeadline, f64::INFINITY));
        assert!(!lockActivity.fbIsLiveAt(recordDeadline, f64::NAN));
        assert!(!lockActivity.fbIsLiveAt(recordDeadline, f64::NEG_INFINITY));
        drop(lockActivity);
        assert_eq!(dictRegistry.fbAgentIsLiveOnOwner(&recordOwner, f64::INFINITY), Ok(true));
        assert_eq!(dictRegistry.fbAgentIsLiveOnOwner(&recordOwner, 0.0), Ok(false));
    }

    #[test]
    fn fnRetainOverlappingAgentRequestsAcrossTheSameRowTransfer() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "alpha-id", "lease-A", "7", "browser-A");
        let recordFirst = dictRegistry.frecordBeginAdmittedAgentRequest(&recordOwner).unwrap();
        let recordSecond = dictRegistry.frecordBeginAdmittedAgentRequest(&recordOwner).unwrap();
        let recordSuccessor = dictRegistry.frecordReplaceAdoptedOwnership(
            &recordOwner, fidentityCreateFixture("lease-B", "8", "browser-B")).unwrap();
        assert!(matches!(dictRegistry.frecordBeginAdmittedAgentRequest(&recordOwner), Err(OwnershipRegistryError::StaleOwnership)));
        assert_eq!(dictRegistry.fbAgentIsLiveOnOwner(&recordOwner, f64::INFINITY), Err(OwnershipRegistryError::StaleOwnership));
        assert_eq!(dictRegistry.fbAgentIsLiveOnOwner(&recordSuccessor, 0.0), Ok(true));

        drop(recordFirst);
        assert_eq!(dictRegistry.fbAgentIsLiveOnOwner(&recordSuccessor, 0.0), Ok(true));
        drop(recordSecond);
        assert_eq!(dictRegistry.fbAgentIsLiveOnOwner(&recordSuccessor, 0.0), Ok(false));
        assert_eq!(dictRegistry.fbAgentIsLiveOnOwner(&recordSuccessor, f64::INFINITY), Ok(true));
    }

    #[test]
    fn fnConfineAgentCompletionToItsAdoptionAfterEqualValueReplacement() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "alpha-id", "lease-A", "7", "browser-A");
        let recordOldRequest = dictRegistry.frecordBeginAdmittedAgentRequest(&recordOwner).unwrap();
        let lockOldActivity = Arc::clone(&recordOldRequest.lockAgentActivity);
        // This test replaces the fixture row directly to separate accounting from release policy.
        drop(dictRegistry.dictOwners.remove(&recordOwner.sName).unwrap());
        assert!(matches!(dictRegistry.frecordBeginAdmittedAgentRequest(&recordOwner), Err(OwnershipRegistryError::MissingOwner)));
        let recordReplacement = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "alpha-id", "lease-A", "7", "browser-A");
        assert!(recordOwner.identityOwnership.fbOwnershipIdentityStillHolds(Some(recordReplacement.identityOwnership.as_ref())));
        assert!(matches!(dictRegistry.frecordBeginAdmittedAgentRequest(&recordOwner), Err(OwnershipRegistryError::StaleOwnership)));
        assert_eq!(dictRegistry.fbAgentIsLiveOnOwner(&recordReplacement, f64::INFINITY), Ok(false));
        let recordNewRequest = dictRegistry.frecordBeginAdmittedAgentRequest(&recordReplacement).unwrap();
        let lockNewActivity = Arc::clone(&dictRegistry.frecordReadCurrentOwner(&recordReplacement).unwrap().lockAgentActivity);
        let optionalrecordNewStamp = lockNewActivity.lock().unwrap().optionalrecordLastChange;

        drop(recordOldRequest);
        assert_eq!(lockOldActivity.lock().unwrap().iInFlightAgentRequests, 0);
        {
            let lockActivity = lockNewActivity.lock().unwrap();
            assert_eq!(lockActivity.iInFlightAgentRequests, 1);
            assert_eq!(lockActivity.optionalrecordLastChange, optionalrecordNewStamp);
        }
        assert_eq!(dictRegistry.fbAgentIsLiveOnOwner(&recordReplacement, 0.0), Ok(true));
        drop(recordNewRequest);
        assert_eq!(dictRegistry.fbAgentIsLiveOnOwner(&recordReplacement, 0.0), Ok(false));
    }

    #[test]
    fn fnRefuseUncertainAgentActivityAndCompleteOutstandingAccounting() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "alpha-id", "lease-A", "7", "browser-A");
        let lockAgentActivity = Arc::clone(&dictRegistry.frecordReadCurrentOwner(&recordOwner).unwrap().lockAgentActivity);
        lockAgentActivity.lock().unwrap().iInFlightAgentRequests = usize::MAX;
        assert!(matches!(dictRegistry.frecordBeginAdmittedAgentRequest(&recordOwner), Err(OwnershipRegistryError::AgentRequestCountOverflow)));
        {
            let mut lockActivity = lockAgentActivity.lock().unwrap();
            assert_eq!(lockActivity.iInFlightAgentRequests, usize::MAX);
            assert!(lockActivity.optionalrecordLastChange.is_none());
            lockActivity.iInFlightAgentRequests = 0;
        }
        let recordRequest = dictRegistry.frecordBeginAdmittedAgentRequest(&recordOwner).unwrap();
        let resultPanic = std::panic::catch_unwind(|| {
            let lockActivity = lockAgentActivity.lock().unwrap();
            assert_eq!(lockActivity.iInFlightAgentRequests, 1);
            panic!("fixture poisons the agent activity lock");
        });
        assert!(resultPanic.is_err());
        assert_eq!(dictRegistry.fbAgentIsLiveOnOwner(&recordOwner, f64::INFINITY), Err(OwnershipRegistryError::AgentActivityUnavailable));
        assert!(matches!(dictRegistry.frecordBeginAdmittedAgentRequest(&recordOwner), Err(OwnershipRegistryError::AgentActivityUnavailable)));
        drop(recordRequest);
        let lockActivity = lockAgentActivity.lock().err().unwrap().into_inner();
        assert_eq!(lockActivity.iInFlightAgentRequests, 0);
        assert_eq!(dictRegistry.frecordReadBrowserActivity(&recordOwner), Ok(BrowserActivity::default()));
    }

    #[test]
    fn fnMeasureActiveIdleEligibilityFromAdoptionAndBrowserEvents() {
        use std::time::Duration;
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordBeforeAdoption = Instant::now();
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "alpha-id", "lease-A", "7", "browser-A");
        let recordAdopted = dictRegistry.frecordReadCurrentOwner(&recordOwner).unwrap().recordLastSeenBeforeSocket;
        assert!((recordBeforeAdoption..=Instant::now()).contains(&recordAdopted));
        let recordGrace = Duration::from_millis(15250);
        let recordDeadline = recordAdopted + recordGrace;
        assert_eq!(dictRegistry.fbOwnerIsReapableAt(&recordOwner, 15.25, recordDeadline - Duration::from_nanos(1)), Ok(false));
        assert_eq!(dictRegistry.fbOwnerIsReapableAt(&recordOwner, 15.25, recordDeadline), Ok(true));
        assert_eq!(dictRegistry.fbOwnerIsReapable(&recordOwner, f64::INFINITY), Ok(false));
        assert_eq!(dictRegistry.fbOwnerIsReapable(&recordOwner, f64::NAN), Ok(false));
        assert!(dictRegistry.flistCaptureReconnectTimeouts(0.0).is_empty());

        let recordRequest = dictRegistry.frecordBeginAdmittedAgentRequest(&recordOwner).unwrap();
        assert_eq!(dictRegistry.fbOwnerIsReapableAt(&recordOwner, 15.25, recordDeadline), Ok(true));
        drop(recordRequest);
        let recordOld = recordAdopted - recordGrace;
        let recordCurrent = dictRegistry.frecordReadCurrentOwnerMut(&recordOwner).unwrap();
        recordCurrent.recordLastSeenBeforeSocket = recordOld;
        let recordAgentChanged = recordCurrent.lockAgentActivity.lock().unwrap().optionalrecordLastChange.unwrap();
        assert_eq!(dictRegistry.fbOwnerIsReapableAt(&recordOwner, 15.25, recordAgentChanged), Ok(true));
        let recordConnection = frecordOpenFixture(&mut dictRegistry, &recordOwner, BrowserLane::Pipeline).unwrap();
        let recordCurrent = dictRegistry.frecordReadCurrentOwner(&recordOwner).unwrap();
        assert_eq!(recordCurrent.recordLastSeenBeforeSocket, recordOld);
        assert!(recordCurrent.recordActivity.optionalrecordLastChange.unwrap() > recordOld);
        assert_eq!(dictRegistry.fbOwnerIsReapableAt(&recordOwner, 15.25, recordDeadline), Ok(false));

        dictRegistry.frecordReadCurrentOwnerMut(&recordOwner).unwrap().recordActivity.optionalrecordLastChange = Some(recordOld);
        assert!(dictRegistry.fnRecordBrowserDisconnect(recordConnection).is_ok());
        let recordCurrent = dictRegistry.frecordReadCurrentOwner(&recordOwner).unwrap();
        assert_eq!(recordCurrent.recordLastSeenBeforeSocket, recordOld);
        assert!(recordCurrent.recordActivity.optionalrecordLastChange.unwrap() > recordOld);
        let recordDeadline = recordCurrent.recordActivity.optionalrecordLastChange.unwrap() + recordGrace;
        assert_eq!(dictRegistry.fbOwnerIsReapableAt(&recordOwner, 15.25, recordDeadline - Duration::from_nanos(1)), Ok(false));
        assert_eq!(dictRegistry.fbOwnerIsReapableAt(&recordOwner, 15.25, recordDeadline), Ok(true));
        assert_eq!(dictRegistry.flistCaptureReconnectTimeouts(0.0).len(), 1);
    }

    #[test]
    fn fnRefreshActiveEligibilityOnTransferReclaimAndSuccessfulStartBeforeAnySocket() {
        use std::time::Duration;
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "alpha-id", "lease-A", "7", "browser-A");
        let recordOld = Instant::now() - Duration::from_secs(60);
        dictRegistry.frecordReadCurrentOwnerMut(&recordOwner).unwrap().recordLastSeenBeforeSocket = recordOld;
        let recordBeforeTransfer = Instant::now();
        let recordCurrent = dictRegistry.frecordReplaceAdoptedOwnership(
            &recordOwner, fidentityCreateFixture("lease-B", "8", "browser-B")).unwrap();
        assert_eq!(dictRegistry.fbOwnerIsReapable(&recordOwner, 0.0), Err(OwnershipRegistryError::StaleOwnership));
        let recordTransferred = dictRegistry.frecordReadCurrentOwner(&recordCurrent).unwrap();
        assert!((recordBeforeTransfer..=Instant::now()).contains(&recordTransferred.recordLastSeenBeforeSocket));
        assert_eq!(recordTransferred.recordActivity, BrowserActivity::default());

        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession("browser-B".into());
        let identityLease = LeaseIdentity::fidentityCreateLease("lease-B".into());
        for bStart in [false, true] {
            dictRegistry.frecordReadCurrentOwnerMut(&recordCurrent).unwrap().recordLastSeenBeforeSocket = recordOld;
            let recordBefore = Instant::now();
            assert_eq!(dictRegistry.fbOwnerIsReapableAt(&recordCurrent, 15.25, recordBefore), Ok(true));
            if bStart {
                let recordStart = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordCurrent).unwrap().unwrap();
                assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordCurrent, &recordStart, S_FIRST_CREATED_CONTAINER_ID), Ok(true));
            } else {
                assert_eq!(dictRegistry.fbRefreshSameLeaseClaim(&recordCurrent, &identityBrowser, &identityLease), Ok(true));
            }
            let recordRefreshed = dictRegistry.frecordReadCurrentOwner(&recordCurrent).unwrap();
            assert!((recordBefore..=Instant::now()).contains(&recordRefreshed.recordLastSeenBeforeSocket));
            assert!(recordRefreshed.recordActivity.optionalrecordLastChange.is_none());
            assert_eq!(dictRegistry.fbOwnerIsReapableAt(&recordCurrent, 15.25, recordRefreshed.recordLastSeenBeforeSocket), Ok(false));
            assert!(dictRegistry.flistCaptureReconnectTimeouts(0.0).is_empty());
        }
    }

    #[test]
    fn fnApplyOrphanAgeAndPinOrphansWithLiveOrRecentAgentActivity() {
        use std::time::Duration;
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "alpha-id", "lease-A", "7", "browser-A");
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession("browser-A".into());
        let recordGrace = Duration::from_millis(15250);
        dictRegistry.frecordReadCurrentOwnerMut(&recordOwner).unwrap().recordLastSeenBeforeSocket = Instant::now() - Duration::from_secs(60);
        assert!(dictRegistry.fbMarkBrowserOrphaned(&recordOwner, &identityBrowser));
        let recordOrphaned = dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap().optionalrecordOrphanedSince.unwrap();
        let recordDeadline = recordOrphaned + recordGrace;
        assert_eq!(dictRegistry.fbOwnerIsReapableAt(&recordOwner, 15.25, recordDeadline - Duration::from_nanos(1)), Ok(false));
        assert_eq!(dictRegistry.fbOwnerIsReapableAt(&recordOwner, 15.25, recordDeadline), Ok(true));
        dictRegistry.frecordReadCurrentOwnerMut(&recordOwner).unwrap().recordLastSeenBeforeSocket = recordDeadline;
        assert_eq!(dictRegistry.fbOwnerIsReapableAt(&recordOwner, 15.25, recordDeadline), Ok(true));

        let recordRequest = dictRegistry.frecordBeginAdmittedAgentRequest(&recordOwner).unwrap();
        assert_eq!(dictRegistry.fbOwnerIsReapableAt(&recordOwner, 15.25, recordDeadline + recordGrace), Ok(false));
        drop(recordRequest);
        let recordCurrent = dictRegistry.frecordReadCurrentOwner(&recordOwner).unwrap();
        let recordAgentChanged = recordCurrent.lockAgentActivity.lock().unwrap().optionalrecordLastChange.unwrap();
        let recordAgentDeadline = recordAgentChanged + recordGrace;
        assert_eq!(dictRegistry.fbOwnerIsReapableAt(&recordOwner, 15.25, recordAgentDeadline - Duration::from_nanos(1)), Ok(false));
        assert_eq!(dictRegistry.fbOwnerIsReapableAt(&recordOwner, 15.25, recordAgentDeadline), Ok(true));

        let recordOwner = dictRegistry.frecordReadCurrentOwner(&recordOwner).unwrap();
        assert_eq!(recordOwner.recordActivity.optionalrecordOrphanedSince, Some(recordOrphaned));
    }

    #[test]
    fn fnRefuseTrackedIdleBlockersWithoutRefreshingOnFailedStart() {
        use std::time::Duration;
        for bOrphaned in [false, true] {
            let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
            let recordOwner = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "alpha-id", "lease-A", "7", "browser-A");
            let identityBrowser = BrowserSessionIdentity::fidentityCreateSession("browser-A".into());
            let identityLease = LeaseIdentity::fidentityCreateLease("lease-A".into());
            let recordConnection = frecordOpenFixture(&mut dictRegistry, &recordOwner, BrowserLane::Terminal).unwrap();
            if bOrphaned { assert!(dictRegistry.fbMarkBrowserOrphaned(&recordOwner, &identityBrowser)); }
            let recordAfterGrace = Instant::now() + Duration::from_secs(60);
            assert_eq!(dictRegistry.fbOwnerIsReapableAt(&recordOwner, 15.25, recordAfterGrace), Ok(false));
            assert!(dictRegistry.fnRecordBrowserDisconnect(recordConnection).is_ok());
            let recordBefore = dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap();
            let recordBeforeSocket = dictRegistry.frecordReadCurrentOwner(&recordOwner).unwrap().recordLastSeenBeforeSocket;
            let recordStart = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOwner).unwrap().unwrap();
            assert_eq!(dictRegistry.fbOwnerIsReapableAt(&recordOwner, 15.25, recordAfterGrace), Ok(false));
            assert_eq!(dictRegistry.ftSettleFailedStart(&recordOwner, &recordStart, &identityLease, true, true), Ok((true, false)));
            assert_eq!(dictRegistry.frecordReadBrowserActivity(&recordOwner), Ok(recordBefore));
            assert_eq!(dictRegistry.frecordReadCurrentOwner(&recordOwner).unwrap().recordLastSeenBeforeSocket, recordBeforeSocket);
            assert_eq!(dictRegistry.fbOwnerIsReapableAt(&recordOwner, 15.25, recordAfterGrace), Ok(true));

            dictRegistry.fnRecordPoison(&recordOwner, PythonString::fsCreateFromUnicode("")).unwrap();
            assert_eq!(dictRegistry.fbOwnerIsReapableAt(&recordOwner, 15.25, recordAfterGrace), Ok(false));
        }
    }

    #[test]
    fn fnMeasureReconnectGraceFromTheFinalDisconnect() {
        use std::time::Duration;
        let recordClosed = Instant::now();
        let mut recordActivity = BrowserActivity::default();
        assert!(!recordActivity.fbIsPastReconnectWindow(recordClosed, 0.0));
        recordActivity.optionalrecordLastChange = Some(recordClosed);
        let recordDeadline = recordClosed + Duration::from_millis(15250);
        assert!(!recordActivity.fbIsPastReconnectWindow(recordDeadline - Duration::from_nanos(1), 15.25));
        assert!(recordActivity.fbIsPastReconnectWindow(recordDeadline, 15.25));
        assert!(!recordActivity.fbIsPastReconnectWindow(recordDeadline, f64::INFINITY));
        recordActivity.optionalrecordLastChange = Some(recordDeadline);
        assert!(!recordActivity.fbIsPastReconnectWindow(recordClosed, 0.0));
        assert!(!recordActivity.fbIsPastReconnectWindow(recordDeadline, 15.25));
        assert!(recordActivity.fbIsPastReconnectWindow(recordDeadline, 0.0));
        recordActivity.optionalrecordOrphanedSince = Some(recordDeadline);
        assert!(!recordActivity.fbIsPastReconnectWindow(recordDeadline, 0.0));
    }

    #[test]
    fn fnKeepAnExpiryObservationBoundToTheExactBrowserOwner() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordFirst = frecordAdoptFixture(&mut dictRegistry, "alpha", "opaque", "lease", "7", "session");
        let recordOther = frecordAdoptFixture(&mut dictRegistry, "opaque", "alpha", "other", "8", "");
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession("session".into());
        let identityEmpty = BrowserSessionIdentity::fidentityCreateSession(String::new());
        assert!(dictRegistry.foptionaltCaptureBrowserOwner(&identityEmpty).is_none());
        let (recordObserved, recordActivity) = dictRegistry.foptionaltCaptureBrowserOwner(&identityBrowser).unwrap();
        assert_eq!(recordObserved.sName, recordFirst.sName);
        assert_eq!(recordObserved.identityResource, recordFirst.identityResource);
        assert_eq!(recordActivity, BrowserActivity::default());
        let recordReplaced = dictRegistry.frecordReplaceAdoptedOwnership(
            &recordFirst, fidentityCreateFixture("lease", "7", "session")).unwrap();
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordObserved), Err(OwnershipRegistryError::StaleOwnership));
        dictRegistry.frecordReplaceAdoptedOwnership(
            &recordReplaced, fidentityCreateFixture("new", "8", "successor")).unwrap();
        assert!(dictRegistry.foptionaltCaptureBrowserOwner(&identityBrowser).is_none());
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordOther), Ok(false));
    }

    #[test]
    fn fnKeepResourceNamesAndIdsDistinct() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "opaque-alpha-id", "lease-A", "7", "browser-A");
        assert!(matches!(dictRegistry.frecordCaptureOwnership(
            &ResourceName::fsCreate(String::from("opaque-alpha-id")),
            &ResourceId::fidentityCreateId(String::from("opaque-alpha-id")),
        ), Err(OwnershipRegistryError::MissingOwner)));
        assert!(matches!(dictRegistry.frecordCaptureOwnership(
            &ResourceName::fsCreate(String::from("alpha-name")),
            &ResourceId::fidentityCreateId(String::from("opaque-beta-id")),
        ), Err(OwnershipRegistryError::WrongResource)));
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordOwner), Ok(false));
        assert_eq!(dictRegistry.fnRecordAdoptedOwner(
            ResourceName::fsCreate(String::from("alpha-name")),
            ResourceId::fidentityCreateId(String::from("opaque-other-id")),
            fidentityCreateFixture("foreign", "9", "other"), None,
        ), Err(OwnershipRegistryError::AlreadyOwned));
    }

    #[test]
    fn fnRefuseASecondResourceForTheSameBoundBrowserBeforeChangingOwners() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordFirst = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "opaque-id", "lease-A", "7", "browser-A");
        let sSecond = ResourceName::fsCreate("opaque-id".into());
        let identitySecond = ResourceId::fidentityCreateId("alpha-name".into());
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession("browser-A".into());
        let errorExpected = OwnershipRegistryError::SessionAlreadyBound {
            sHeldName: ResourceName::fsCreate("alpha-name".into()),
        };
        assert_eq!(dictRegistry.fnRequireSessionAvailable(&identityBrowser, &recordFirst.sName), Ok(()));
        assert_eq!(dictRegistry.fnRequireSessionAvailable(&identityBrowser, &sSecond), Err(errorExpected.clone()));
        assert_eq!(dictRegistry.fnRecordAdoptedOwner(sSecond.clone(), identitySecond.clone(),
            fidentityCreateFixture("lease-B", "19", "browser-A"), None), Err(errorExpected.clone()));
        assert!(matches!(dictRegistry.frecordCaptureOwnership(&sSecond, &identitySecond),
            Err(OwnershipRegistryError::MissingOwner)));
        let recordSecond = frecordAdoptFixture(&mut dictRegistry, "opaque-id", "alpha-name", "lease-B", "19", "browser-B");
        assert_eq!(dictRegistry.fnRecordAdoptedOwner(sSecond, identitySecond,
            fidentityCreateFixture("lease-C", "21", "browser-A"), None), Err(errorExpected));
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordFirst), Ok(false));
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordSecond), Ok(false));
    }

    #[test]
    fn fnKeepBrowserBindingsCurrentAcrossFailedAndSuccessfulSupersession() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordFirst = frecordAdoptFixture(&mut dictRegistry, "alpha", "id-A", "lease-A", "7", "browser-A");
        let recordOther = frecordAdoptFixture(&mut dictRegistry, "beta", "id-B", "lease-B", "19", "browser-B");
        dictRegistry.fnRecordPoison(&recordOther, PythonString::fsCreateFromUnicode("")).unwrap();
        assert!(matches!(dictRegistry.frecordReplaceAdoptedOwnership(
            &recordOther, fidentityCreateFixture("lease-C", "20", "browser-A")),
            Err(OwnershipRegistryError::SessionAlreadyBound { sHeldName }) if sHeldName.fsBorrowName() == "alpha"));
        let resultConflict = dictRegistry.frecordReplaceAdoptedOwnership(
            &recordFirst, fidentityCreateFixture("lease-C", "8", "browser-B"));
        assert!(matches!(resultConflict, Err(OwnershipRegistryError::SessionAlreadyBound { sHeldName })
            if sHeldName.fsBorrowName() == "beta"));
        let recordNext = dictRegistry.frecordReplaceAdoptedOwnership(
            &recordFirst, fidentityCreateFixture("lease-D", "8", "browser-D")).unwrap();
        let identityNew = BrowserSessionIdentity::fidentityCreateSession("browser-D".into());
        assert!(matches!(dictRegistry.fnRequireSessionAvailable(&identityNew, &recordOther.sName),
            Err(OwnershipRegistryError::SessionAlreadyBound { sHeldName }) if sHeldName.fsBorrowName() == "alpha"));
        let recordThird = frecordAdoptFixture(&mut dictRegistry, "gamma", "id-C", "lease-E", "1", "browser-A");
        assert!(matches!(dictRegistry.frecordReplaceAdoptedOwnership(
            &recordFirst, fidentityCreateFixture("lease-F", "9", "browser-B")),
            Err(OwnershipRegistryError::StaleOwnership)));
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordNext), Ok(false));
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordThird), Ok(false));
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordOther), Ok(true));
    }

    #[test]
    fn fnAllowMultipleUnboundResourcesWithoutGrantingBrowserAuthority() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordFirst = frecordAdoptFixture(&mut dictRegistry, "alpha", "id-A", "lease-A", "7", "");
        let recordOther = frecordAdoptFixture(&mut dictRegistry, "beta", "id-B", "lease-B", "19", "");
        let identityEmpty = BrowserSessionIdentity::fidentityCreateSession(String::new());
        for (recordOwner, sLease) in [(recordFirst, "lease-A"), (recordOther, "lease-B")] {
            assert_eq!(dictRegistry.fbBrowserSessionOwnsLease(&recordOwner, &identityEmpty,
                &LeaseIdentity::fidentityCreateLease(sLease.into())), Ok(false));
        }
    }

    #[test]
    fn fnRejectEverySupersededIdentityAndRepeatedValueRecord() {
        for (sLease, sGeneration, sBrowser) in [
            ("lease-B", "7", "browser-A"), ("lease-A", "8", "browser-A"),
            ("lease-A", "7", "browser-B"), ("lease-A", "7", "browser-A"),
        ] {
            let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
            let recordOld = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "opaque-alpha-id", "lease-A", "7", "browser-A");
            let recordNew = dictRegistry.frecordReplaceAdoptedOwnership(
                &recordOld, fidentityCreateFixture(sLease, sGeneration, sBrowser),
            ).unwrap();
            assert_eq!(dictRegistry.fbReadPoisonPresence(&recordOld), Err(OwnershipRegistryError::StaleOwnership));
            assert_eq!(dictRegistry.fbReadPoisonPresence(&recordNew), Ok(false));
            assert_eq!(dictRegistry.fnRecordPoison(
                &recordOld, PythonString::fsCreateFromUnicode("old-failure"),
            ), Err(OwnershipRegistryError::StaleOwnership));
            assert_eq!(dictRegistry.fnRetainAfterMaintenanceFailure(
                &recordOld, OwnershipMaintenanceFailure::JournalBackend,
            ), Err(OwnershipRegistryError::StaleOwnership));
            assert_eq!(dictRegistry.foptionalerrorReadLastMaintenanceFailure(&recordNew), Ok(None));
        }
    }

    #[test]
    fn fnRetainTheFaultedOwnerWhileTheOtherOwnerProgresses() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordFaulted = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "opaque-alpha-id", "lease-A", "7", "browser-A");
        let recordReady = frecordAdoptFixture(&mut dictRegistry, "beta-name", "opaque-beta-id", "lease-B", "19", "browser-B");
        dictRegistry.fnRetainAfterMaintenanceFailure(&recordFaulted, OwnershipMaintenanceFailure::JournalBackend).unwrap();
        let recordSuccessor = dictRegistry.frecordReplaceAdoptedOwnership(
            &recordReady, fidentityCreateFixture("lease-C", "20", "browser-C"),
        ).unwrap();
        assert_eq!(dictRegistry.foptionalerrorReadLastMaintenanceFailure(&recordFaulted), Ok(Some(OwnershipMaintenanceFailure::JournalBackend)));
        assert_eq!(dictRegistry.foptionalerrorReadLastMaintenanceFailure(&recordSuccessor), Ok(None));
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordFaulted), Ok(false));
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordReady), Err(OwnershipRegistryError::StaleOwnership));
    }

    #[test]
    fn fnTreatEmptyPoisonAsPresentAndKeepTheOtherOwnerIndependent() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordPoisoned = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "opaque-alpha-id", "lease-A", "7", "browser-A");
        let recordOther = frecordAdoptFixture(&mut dictRegistry, "beta-name", "opaque-beta-id", "lease-B", "19", "browser-B");
        dictRegistry.fnRecordPoison(&recordPoisoned, PythonString::fsCreateFromUnicode("")).unwrap();
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordPoisoned), Ok(true));
        assert_eq!(dictRegistry.fbReleaseWouldBePermitted(
            &recordPoisoned, &BrowserSessionIdentity::fidentityCreateSession(String::from("browser-A")),
            &LeaseIdentity::fidentityCreateLease(String::from("lease-A")),
        ), Ok(false));
        assert!(matches!(dictRegistry.frecordReplaceAdoptedOwnership(
            &recordPoisoned, fidentityCreateFixture("replacement", "8", "new-browser"),
        ), Err(OwnershipRegistryError::Poisoned)));
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordOther), Ok(false));
    }

    #[test]
    fn fnKeepBrowserPairArbitrationSeparateFromPhysicalRelease() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordBound = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "opaque-alpha-id", "lease-A", "7", "browser-A");
        let recordUnbound = frecordAdoptFixture(&mut dictRegistry, "beta-name", "opaque-beta-id", "lease-B", "19", "");
        let identityForeignBrowser = BrowserSessionIdentity::fidentityCreateSession(String::from("browser-other"));
        assert_eq!(dictRegistry.fbBrowserSessionOwnsLease(
            &recordBound, &identityForeignBrowser, &LeaseIdentity::fidentityCreateLease(String::from("lease-A")),
        ), Ok(false));
        assert_eq!(dictRegistry.fbReleaseWouldBePermitted(
            &recordBound, &identityForeignBrowser, &LeaseIdentity::fidentityCreateLease(String::from("lease-A")),
        ), Ok(false));
        assert_eq!(dictRegistry.fbBrowserSessionOwnsLease(
            &recordUnbound, &identityForeignBrowser, &LeaseIdentity::fidentityCreateLease(String::from("lease-B")),
        ), Ok(false));
        assert_eq!(dictRegistry.fbReleaseWouldBePermitted(
            &recordUnbound, &identityForeignBrowser, &LeaseIdentity::fidentityCreateLease(String::from("lease-B")),
        ), Ok(true));
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordUnbound), Ok(false));
    }

    #[test]
    fn fnDeriveRunDirectoryFromTheLoadedWorkflowPath() {
        for (sPath, sExpected) in [
            ("/α/.vaibify/projects/sub/.vaibify/projects/x.json", "/α/.vaibify/projects/sub"),
            ("/work/.vaibify/projects/sub/.vaibify/workflows/y.json", "/work"),
            ("/old/.vaibify/workflows/z.json", "/old"),
            ("/.vaibify/workflows/project.json", ""),
            ("/.vaibify/projects/sub/.vaibify/workflows/project.json", "/.vaibify/projects/sub"),
            ("/work///project.json", "/work"), ("a/../b/project.json", "a/../b"),
            ("/project.json", "/"), ("//project.json", "//"), ("project.json", ""),
            ("folder/notproject.json", ""), ("/work/other.json", ""), ("", ""),
        ] {
            let recordRun = PipelineRun { sWorkflowPath: sPath.into(), sProjectRepoPath: "/elsewhere".into(),
                sWorkflowName: "same".into(), sRunId: "test".into() };
            assert_eq!(recordRun.fsDeriveProjectDirectory(), sExpected, "{sPath:?}");
        }
    }

    fn frecordAdoptPipelineFixture(dictRegistry: &mut RuntimeOwnershipRegistry) -> OwnershipSnapshot {
        let sName = ResourceName::fsCreate("first".into());
        let identityResource = ResourceId::fidentityCreateId("resource".into());
        let sId = S_FIRST_CREATED_CONTAINER_ID;
        dictRegistry.fnRecordAdoptedOwnerWithContainerId(sName.clone(), identityResource.clone(),
            fidentityCreateFixture("lease-A", "7", "browser-A"), None, Some(sId.into())).unwrap();
        dictRegistry.frecordCaptureOwnership(&sName, &identityResource).unwrap()
    }

    #[test]
    fn fnSelectRunStateByRecordedDirectoryThenOpenProjectThenOnlyLiveRun() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let sId = S_FIRST_CREATED_CONTAINER_ID;
        let recordOwner = frecordAdoptPipelineFixture(&mut dictRegistry);
        let recordRun = PipelineRun { sWorkflowPath: "/alpha/project.json".into(), sProjectRepoPath: "/first-output".into(),
            sWorkflowName: "first".into(), sRunId: "first-run".into() };
        let recordFirst = dictRegistry.frecordBeginPipelineRun(&recordOwner, "first".into(), &recordRun).unwrap();
        let recordNext = PipelineRun { sWorkflowPath: "/beta/project.json".into(), sProjectRepoPath: "/second-output".into(),
            sWorkflowName: "second".into(), sRunId: "second-run".into() };
        let recordSecond = dictRegistry.frecordBeginPipelineRun(&recordOwner, "second".into(), &recordNext).unwrap();
        let sOpen = "/alpha/./.vaibify/projects/open.json";
        for (optionalsOpen, sPath, sDeclared, optionalsExpected) in [
            (None, "", "", None),
            (Some("/open"), sOpen, "", Some("/open")),
            (Some(""), sOpen, "", Some("")),
            (Some("/open"), sOpen, "/alpha//../alpha/.", Some("/open")),
            (Some("/open"), sOpen, "/beta/", Some("/second-output")),
            (Some("/open"), sOpen, "/missing", None),
            (Some("/open"), "/plain/unrecognized.json", "/beta", Some("/open")),
            (Some("/open"), "", "///alpha", Some("/first-output")),
            (None, "", "//alpha", None),
        ] {
            let optionalsResult = dictRegistry.foptionalsSelectRunStateProject(
                &recordOwner, sId, optionalsOpen, sPath, sDeclared).unwrap();
            assert_eq!(optionalsResult.as_deref(), optionalsExpected, "{sPath:?} {sDeclared:?}");
        }
        recordFirst.fnRecordWorkerFinished();
        assert_eq!(dictRegistry.foptionalsSelectRunStateProject(&recordOwner, sId, None, "", "").unwrap().as_deref(),
            Some("/second-output"));
        assert_eq!(dictRegistry.foptionalsSelectRunStateProject(&recordOwner, sId, Some("/open"), "", "/alpha")
            .unwrap().as_deref(), Some("/first-output"));
        assert_eq!(dictRegistry.foptionalsSelectRunStateProject(&recordOwner, S_SECOND_CREATED_CONTAINER_ID,
            Some("/open"), "", ""), Err(OwnershipRegistryError::WrongResource));
        assert!(dictRegistry.fbFinishDurableTaskMember(&recordSecond));
        assert_eq!(dictRegistry.foptionalsSelectRunStateProject(&recordOwner, sId, None, "", ""), Ok(None));
        assert!(dictRegistry.fbFinishDurableTaskMember(&recordFirst));
    }

    #[test]
    fn fnRememberOnlyRegisteredRunsByContainerAndLoadedDirectory() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let sId = S_FIRST_CREATED_CONTAINER_ID;
        let recordOwner = frecordAdoptPipelineFixture(&mut dictRegistry);
        let recordRun = PipelineRun { sWorkflowPath: "/input/project.json".into(), sProjectRepoPath: "/output".into(),
            sWorkflowName: "same".into(), sRunId: "test".into() };
        let recordFirst = dictRegistry.frecordBeginPipelineRun(&recordOwner, "first".into(), &recordRun).unwrap();
        let mut recordNext = PipelineRun { sWorkflowPath: "/input/.vaibify/projects/next.json".into(), ..recordRun };
        assert!(matches!(dictRegistry.frecordBeginPipelineRun(&recordOwner, "busy".into(), &recordNext),
            Err(OwnershipRegistryError::DurableTaskBusy { .. })));
        assert_eq!(dictRegistry.foptionaltBorrowLastPipelineRun(sId, "/input"), Some(("/output", "/input/project.json")));
        assert_eq!(dictRegistry.foptionaltBorrowLastPipelineRun(sId, "/output"), None);
        assert_eq!(dictRegistry.foptionaltBorrowLastPipelineRun(S_SECOND_CREATED_CONTAINER_ID, "/input"), None);
        recordNext.sProjectRepoPath = "/second".into();
        let recordSecond = dictRegistry.frecordBeginPipelineRun(&recordOwner, "second".into(), &recordNext).unwrap();
        assert!(dictRegistry.fbFinishDurableTaskMember(&recordSecond));
        assert!(dictRegistry.fbFinishDurableTaskMember(&recordFirst));
        dictRegistry.fnCommitDrainedRelease(&recordOwner, &BrowserSessionIdentity::fidentityCreateSession("browser-A".into()),
            &LeaseIdentity::fidentityCreateLease("lease-A".into()), || Ok::<_, ()>(())).unwrap().unwrap();
        assert_eq!(dictRegistry.foptionaltBorrowLastPipelineRun(sId, "/input"),
            Some(("/second", "/input/.vaibify/projects/next.json")));
        assert_eq!(RuntimeOwnershipRegistry::fdictCreateEmpty().foptionaltBorrowLastPipelineRun(sId, "/input"), None);
    }

    #[test]
    fn fnSweepOnlyAbsentRunHistoryOnConfirmedInventory() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let mut listMembers = Vec::new();
        for sId in ["active", "stopped", "host"] {
            let sName = ResourceName::fsCreate(format!("name-{sId}"));
            let identityResource = ResourceId::fidentityCreateId(format!("resource-{sId}"));
            dictRegistry.fnRecordAdoptedOwnerWithContainerId(sName.clone(), identityResource.clone(),
                fidentityCreateFixture("lease", "7", &format!("browser-{sId}")), None, Some(sId.into())).unwrap();
            let recordOwner = dictRegistry.frecordCaptureOwnership(&sName, &identityResource).unwrap();
            let recordRun = PipelineRun { sWorkflowPath: "/input/project.json".into(),
                sProjectRepoPath: format!("/output/{sId}"), sWorkflowName: "same".into(), sRunId: "test".into() };
            listMembers.push(dictRegistry.frecordBeginPipelineRun(&recordOwner, "group".into(), &recordRun).unwrap());
        }
        let setRunning = BTreeSet::from(["active".into()]);
        let setHosts = BTreeSet::from(["host".into()]);
        assert!(dictRegistry.fsetSweepPipelineHistory(None, &setHosts).is_empty());
        assert_eq!(dictRegistry.foptionaltBorrowLastPipelineRun("stopped", "/input"),
            Some(("/output/stopped", "/input/project.json")));
        assert_eq!(dictRegistry.fsetSweepPipelineHistory(Some(&setRunning), &setHosts), BTreeSet::from(["stopped".into()]));
        assert!(dictRegistry.fsetSweepPipelineHistory(Some(&BTreeSet::from(["active".into(), "stopped".into()])),
            &setHosts).is_empty());
        assert_eq!(dictRegistry.foptionaltBorrowLastPipelineRun("stopped", "/input"), None);
        assert_eq!(dictRegistry.foptionaltBorrowLastPipelineRun("active", "/input"),
            Some(("/output/active", "/input/project.json")));
        assert_eq!(dictRegistry.foptionaltBorrowLastPipelineRun("host", "/input"),
            Some(("/output/host", "/input/project.json")));
        for recordMember in listMembers { assert!(dictRegistry.fbFinishDurableTaskMember(&recordMember)); }
        assert_eq!(dictRegistry.fsetSweepPipelineHistory(Some(&BTreeSet::new()), &BTreeSet::new()),
            BTreeSet::from(["active".into(), "host".into()]));
    }

    #[test]
    fn fnOmitRunsWithoutAContainerOrKnownWorkflowLayout() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "name", "id", "lease-A", "7", "browser-A");
        let mut recordRun = PipelineRun { sWorkflowPath: "/input/project.json".into(), sProjectRepoPath: "/output".into(),
            sWorkflowName: "same".into(), sRunId: "test".into() };
        let recordFirst = dictRegistry.frecordBeginPipelineRun(&recordOwner, "first".into(), &recordRun).unwrap();
        assert!(dictRegistry.fbFinishDurableTaskMember(&recordFirst));
        assert!(dictRegistry.dictLastRunByProject.is_empty());
        dictRegistry.dictOwners.get_mut(&recordOwner.sName).unwrap().optionalsContainerId = Some("selected".into());
        recordRun.sWorkflowPath = "/input/unrecognized.json".into();
        let recordNext = dictRegistry.frecordBeginPipelineRun(&recordOwner, "next".into(), &recordRun).unwrap();
        assert!(dictRegistry.fbFinishDurableTaskMember(&recordNext));
        assert!(dictRegistry.dictLastRunByProject.is_empty());
    }

    #[test]
    fn fnAvoidAttributingAnEarlierRunToAReplacementContainer() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let sName = ResourceName::fsCreate("fixture".into());
        let identityResource = ResourceId::fidentityCreateId("project".into());
        dictRegistry.fnRecordAdoptedOwnerWithContainerId(sName.clone(), identityResource.clone(),
            fidentityCreateFixture("lease-A", "7", "browser-A"), None, Some(S_FIRST_CREATED_CONTAINER_ID.into())).unwrap();
        let recordOwner = dictRegistry.frecordCaptureOwnership(&sName, &identityResource).unwrap();
        let recordFirst = dictRegistry.frecordBeginDurableTaskMember(
            &recordOwner, "group".into(), "run".into(), "pipeline-runs", "/first").unwrap();
        assert_eq!(dictRegistry.flistCaptureContainerProjects(&recordOwner, S_FIRST_CREATED_CONTAINER_ID).unwrap(),
            [(String::new(), "/first".into())]);
        dictRegistry.dictOwners.get_mut(&sName).unwrap().optionalsContainerId = Some(S_SECOND_CREATED_CONTAINER_ID.into());
        assert_eq!(dictRegistry.flistCaptureContainerProjects(&recordOwner, S_FIRST_CREATED_CONTAINER_ID),
            Err(OwnershipRegistryError::WrongResource));
        assert!(dictRegistry.flistCaptureContainerProjects(&recordOwner, S_SECOND_CREATED_CONTAINER_ID).unwrap().is_empty());
        assert!(dictRegistry.fbFinishDurableTaskMember(&recordFirst));
    }

    #[test]
    fn fnKeepPipelineSlotsInDispatchOrderAcrossTransferAndLateCompletion() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "alpha-id", "lease-A", "7", "browser-A");
        let mut recordFirst = PipelineRun {
            sProjectRepoPath: "/z".into(), sWorkflowName: "Same".into(),
            sWorkflowPath: "/z/.vaibify/projects/first.json".into(), sRunId: "old".into(),
        };
        let recordSecond = PipelineRun {
            sProjectRepoPath: "/a".into(), sWorkflowName: "Same".into(),
            sWorkflowPath: "/a/project.json".into(), sRunId: "peer".into(),
        };
        let recordOld = dictRegistry.frecordBeginPipelineRun(&recordOwner, "group".into(), &recordFirst).unwrap();
        let recordPeer = dictRegistry.frecordBeginPipelineRun(&recordOwner, "second".into(), &recordSecond).unwrap();
        assert_eq!(dictRegistry.flistBorrowPipelineRuns(&recordOwner).unwrap(), [&recordFirst, &recordSecond]);
        assert_eq!(recordPeer.fsBorrowTaskId(), "group");
        recordFirst.sWorkflowName = "Renamed".into();
        recordFirst.sRunId = "new".into();
        assert!(matches!(dictRegistry.frecordBeginPipelineRun(&recordOwner, "another".into(), &recordFirst),
            Err(OwnershipRegistryError::DurableTaskBusy { sTaskId, sOperation })
                if sTaskId == "group" && sOperation == "a pipeline run"));
        let recordNext = dictRegistry.frecordReplaceAdoptedOwnership(
            &recordOwner, fidentityCreateFixture("lease-B", "8", "browser-B")).unwrap();
        assert_eq!(dictRegistry.flistBorrowPipelineRuns(&recordOwner), Err(OwnershipRegistryError::StaleOwnership));
        assert_eq!(dictRegistry.flistBorrowPipelineRuns(&recordNext).unwrap()[0].sRunId, "old");
        assert_eq!(dictRegistry.fiRequireDurableMemberGeneration(&recordOld).unwrap()
            .fiBorrowGeneration().fsBorrowCanonicalDecimal(), "8");
        assert!(dictRegistry.fbFinishDurableTaskMember(&recordOld));
        let recordNew = dictRegistry.frecordBeginPipelineRun(&recordNext, "next".into(), &recordFirst).unwrap();
        assert!(!dictRegistry.fbFinishDurableTaskMember(&recordOld));
        assert_eq!(dictRegistry.flistBorrowPipelineRuns(&recordNext).unwrap(), [&recordSecond, &recordFirst]);
        assert!(dictRegistry.fbFinishDurableTaskMember(&recordNew));
        assert_eq!(dictRegistry.flistBorrowPipelineRuns(&recordNext).unwrap(), [&recordSecond]);
        assert!(dictRegistry.fbFinishDurableTaskMember(&recordPeer));
        assert!(dictRegistry.flistBorrowPipelineRuns(&recordNext).unwrap().is_empty());
    }

    #[test]
    fn fnSeparatePipelineRunsByResourceAndExcludeOtherDurableKinds() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "alpha-id", "lease-A", "7", "browser-A");
        let recordOther = frecordAdoptFixture(&mut dictRegistry, "beta-name", "beta-id", "lease-B", "3", "browser-B");
        let recordFirst = dictRegistry.frecordBeginDurableTaskMember(
            &recordOwner, "one".into(), "run".into(), "pipeline-runs", "/same").unwrap();
        let recordPeer = dictRegistry.frecordBeginDurableTaskMember(
            &recordOther, "two".into(), "other".into(), "unrelated", "/same").unwrap();
        let listRuns = dictRegistry.flistBorrowPipelineRuns(&recordOwner).unwrap();
        assert_eq!(listRuns.len(), 1);
        assert_eq!(listRuns[0].sProjectRepoPath, "/same");
        assert_eq!(listRuns[0].sWorkflowName, "");
        assert!(dictRegistry.flistBorrowPipelineRuns(&recordOther).unwrap().is_empty());
        assert!(dictRegistry.fbFinishDurableTaskMember(&recordPeer));
        assert!(dictRegistry.fbFinishDurableTaskMember(&recordFirst));
    }

    #[test]
    fn fnShareOneDurableTaskAcrossDistinctLiveKeysAndPreserveItsOriginalDescription() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "alpha-id", "lease-A", "7", "browser-A");
        let recordOther = frecordAdoptFixture(&mut dictRegistry, "beta-name", "beta-id", "lease-B", "19", "browser-B");
        let recordFirst = dictRegistry.frecordBeginDurableTaskMember(
            &recordOwner, "task-first".into(), "original operation".into(), "pipeline", "project-A").unwrap();
        let recordSecond = dictRegistry.frecordBeginDurableTaskMember(
            &recordOwner, "task-proposal".into(), "joining operation".into(), "pipeline", "project-B").unwrap();
        assert_eq!(recordSecond.fsBorrowTaskId(), recordFirst.fsBorrowTaskId());
        assert_eq!(recordSecond.fsBorrowTaskId(), "task-first");

        for (sKind, sKey) in [("pipeline", "project-A"), ("pipeline", "project-B"), ("Pipeline", "project-C"), ("", "project-C")] {
            assert!(matches!(dictRegistry.frecordBeginDurableTaskMember(
                &recordOwner, "task-foreign".into(), "other operation".into(), sKind, sKey),
                Err(OwnershipRegistryError::DurableTaskBusy { sTaskId, sOperation })
                    if sTaskId == "task-first" && sOperation == "original operation"));
        }
        let recordUnrelated = dictRegistry.frecordBeginDurableTaskMember(
            &recordOther, "task-other".into(), "other operation".into(), "", "project-A").unwrap();
        assert_eq!(dictRegistry.fsetReadNamesWithLiveDurableTasks(), BTreeSet::from([recordOwner.sName.clone(), recordOther.sName.clone()]));

        assert!(dictRegistry.fbFinishDurableTaskMember(&recordFirst));
        assert_eq!(dictRegistry.fbHasLiveDurableTask(&recordOwner), Ok(true));
        let recordRejoined = dictRegistry.frecordBeginDurableTaskMember(
            &recordOwner, String::new(), "later operation".into(), "pipeline", "project-A").unwrap();
        assert_eq!(recordRejoined.fsBorrowTaskId(), "task-first");
        assert!(!dictRegistry.fbFinishDurableTaskMember(&recordFirst));
        assert!(dictRegistry.foptionaliReadDurableMemberGeneration(&recordFirst).is_none());
        assert!(dictRegistry.foptionaliReadDurableMemberGeneration(&recordRejoined).is_some());
        assert!(dictRegistry.fbFinishDurableTaskMember(&recordSecond));
        assert_eq!(dictRegistry.fbHasLiveDurableTask(&recordOwner), Ok(true));
        assert!(dictRegistry.fbFinishDurableTaskMember(&recordRejoined));
        assert_eq!(dictRegistry.fbHasLiveDurableTask(&recordOwner), Ok(false));
        assert_eq!(dictRegistry.fbOwnerIsReapable(&recordOwner, 0.0), Ok(true));
        assert_eq!(dictRegistry.fsetReadNamesWithLiveDurableTasks(), BTreeSet::from([recordOther.sName.clone()]));
        assert!(dictRegistry.fbFinishDurableTaskMember(&recordUnrelated));
        assert!(dictRegistry.fsetReadNamesWithLiveDurableTasks().is_empty());
    }

    #[test]
    fn fnCarryDurableMembersThroughTransferAndRejectEqualValueReAdoption() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "alpha-id", "lease-A", "7", "browser-A");
        let recordMember = dictRegistry.frecordBeginDurableTaskMember(
            &recordOwner, "task-id".into(), "original operation".into(), "pipeline", "project-A").unwrap();
        assert_eq!(dictRegistry.foptionaliReadDurableMemberGeneration(&recordMember).unwrap()
            .fiBorrowGeneration().fsBorrowCanonicalDecimal(), "7");

        let recordSuccessor = dictRegistry.frecordReplaceAdoptedOwnership(
            &recordOwner, fidentityCreateFixture("lease-B", "8", "browser-B")).unwrap();
        assert!(recordOwner.fbSharesResourceRow(&recordSuccessor));
        assert!(recordMember.fbBelongsToOwnershipRow(&recordOwner));
        assert!(recordMember.fbBelongsToOwnershipRow(&recordSuccessor));
        assert_eq!(dictRegistry.fbHasLiveDurableTask(&recordOwner), Err(OwnershipRegistryError::StaleOwnership));
        assert!(matches!(dictRegistry.frecordBeginDurableTaskMember(
            &recordOwner, "later-proposal".into(), "later operation".into(), "pipeline", "project-B"),
            Err(OwnershipRegistryError::StaleOwnership)));
        assert!(matches!(dictRegistry.frecordBeginDurableTaskMember(
            &recordOwner, "later-proposal".into(), "later operation".into(), "", "project-B"),
            Err(OwnershipRegistryError::DurableTaskBusy { sTaskId, sOperation })
                if sTaskId == "task-id" && sOperation == "original operation"));
        let mut dictOther = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordWrongResource = frecordAdoptFixture(
            &mut dictOther, "alpha-name", "foreign-id", "lease-B", "8", "browser-B");
        assert!(matches!(dictRegistry.frecordBeginDurableTaskMember(
            &recordWrongResource, "later-proposal".into(), "later operation".into(), "", "project-B"),
            Err(OwnershipRegistryError::WrongResource)));
        let recordJoined = dictRegistry.frecordBeginDurableTaskMember(
            &recordSuccessor, "later-proposal".into(), "later operation".into(), "pipeline", "project-B").unwrap();
        for recordCurrent in [&recordMember, &recordJoined] {
            assert_eq!(dictRegistry.foptionaliReadDurableMemberGeneration(recordCurrent).unwrap()
                .fiBorrowGeneration().fsBorrowCanonicalDecimal(), "8");
        }
        assert!(dictRegistry.fbFinishDurableTaskMember(&recordJoined));
        assert_eq!(dictRegistry.fbHasLiveDurableTask(&recordSuccessor), Ok(true));
        assert!(dictRegistry.fbFinishDurableTaskMember(&recordMember));
        assert_eq!(dictRegistry.fbHasLiveDurableTask(&recordSuccessor), Ok(false));

        assert_eq!(dictRegistry.fnCommitDrainedRelease(&recordSuccessor,
            &BrowserSessionIdentity::fidentityCreateSession("browser-B".into()),
            &LeaseIdentity::fidentityCreateLease("lease-B".into()), || Ok::<(), ()>(())), Ok(Ok(())));
        let recordReadopted = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "alpha-id", "lease-B", "8", "browser-B");
        assert!(!recordSuccessor.fbSharesResourceRow(&recordReadopted));
        assert!(!recordMember.fbBelongsToOwnershipRow(&recordReadopted));
        let recordNew = dictRegistry.frecordBeginDurableTaskMember(
            &recordReadopted, "task-id".into(), "original operation".into(), "pipeline", "project-A").unwrap();
        assert_eq!(recordNew.fsBorrowTaskId(), recordMember.fsBorrowTaskId());
        assert!(matches!(dictRegistry.fiRequireDurableMemberGeneration(&recordMember),
            Err(OwnershipRegistryError::StaleDurableTaskMember)));
        assert!(dictRegistry.foptionaliReadDurableMemberGeneration(&recordMember).is_none());
        assert!(!dictRegistry.fbFinishDurableTaskMember(&recordMember));
        assert_eq!(dictRegistry.fbHasLiveDurableTask(&recordReadopted), Ok(true));
        assert!(dictRegistry.fbFinishDurableTaskMember(&recordNew));
    }

    #[test]
    fn fnKeepExclusiveDurableWorkLiveWhenItsReceiptIsDropped() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "alpha-id", "lease-A", "7", "browser-A");
        assert!(matches!(dictRegistry.frecordBeginDurableTaskMember(
            &recordOwner, String::new(), "no task id".into(), "", ""),
            Err(OwnershipRegistryError::InvalidDurableTaskId)));
        assert!(!dictRegistry.fbHasLiveDurableTask(&recordOwner).unwrap());
        let recordMember = dictRegistry.frecordBeginDurableTaskMember(
            &recordOwner, "exclusive-task".into(), "exclusive operation".into(), "", "").unwrap();
        drop(recordMember);
        for sKind in ["", "pipeline"] {
            assert!(matches!(dictRegistry.frecordBeginDurableTaskMember(
                &recordOwner, "other-task".into(), "other operation".into(), sKind, "other-key"),
                Err(OwnershipRegistryError::DurableTaskBusy { sTaskId, sOperation })
                    if sTaskId == "exclusive-task" && sOperation == "exclusive operation"));
        }
        assert_eq!(dictRegistry.fsetReadNamesWithLiveDurableTasks(), BTreeSet::from([recordOwner.sName.clone()]));
        assert_eq!(dictRegistry.fbOwnerIsReapable(&recordOwner, 0.0), Ok(false));
    }

    #[test]
    fn fnRequireDurableSettlementForIdleAndDrainedReleaseAndKeepPoisonIndependent() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "alpha-id", "lease-A", "7", "browser-A");
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession("browser-A".into());
        let identityLease = LeaseIdentity::fidentityCreateLease("lease-A".into());
        let recordMember = dictRegistry.frecordBeginDurableTaskMember(
            &recordOwner, "task-id".into(), "operation".into(), "pipeline", "project-A").unwrap();
        assert_eq!(dictRegistry.fbOwnerIsReapable(&recordOwner, 0.0), Ok(false));
        assert_eq!(dictRegistry.fnCommitDrainedRelease(&recordOwner, &identityBrowser, &identityLease,
            fnRejectUnexpectedDrainedReleaseRecheck), Err(OwnershipRegistryError::ReleaseLiveDurableTask));
        let recordStart = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOwner).unwrap().unwrap();
        assert_eq!(dictRegistry.fnCommitDrainedRelease(&recordOwner, &identityBrowser, &identityLease,
            fnRejectUnexpectedDrainedReleaseRecheck), Err(OwnershipRegistryError::ReleaseLiveDurableTask));
        assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordOwner, &recordStart, S_FIRST_CREATED_CONTAINER_ID), Ok(true));

        dictRegistry.fnRecordPoison(&recordOwner, PythonString::fsCreateFromUnicode("")).unwrap();
        assert!(matches!(dictRegistry.frecordBeginDurableTaskMember(
            &recordOwner, "task-new".into(), "operation".into(), "pipeline", "project-B"),
            Err(OwnershipRegistryError::Poisoned)));
        assert!(dictRegistry.foptionaliReadDurableMemberGeneration(&recordMember).is_none());
        assert_eq!(dictRegistry.fnCommitDrainedRelease(&recordOwner, &identityBrowser, &identityLease,
            fnRejectUnexpectedDrainedReleaseRecheck), Err(OwnershipRegistryError::Poisoned));
        assert!(dictRegistry.fbFinishDurableTaskMember(&recordMember));
        assert!(dictRegistry.fsetReadNamesWithLiveDurableTasks().is_empty());
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordOwner), Ok(true));
    }

    fn fnRejectUnexpectedDrainedReleaseRecheck() -> Result<(), ()> {
        panic!("a refused drained release must not run the caller's preflight")
    }

    #[test]
    fn fnCommitOnlyTheDrainedOwnerAndPreserveSettledStartAttribution() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "alpha-id", "lease-A", "7", "browser-A");
        let recordOther = frecordAdoptFixture(&mut dictRegistry, "beta-name", "beta-id", "lease-B", "19", "browser-B");
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession("browser-A".into());
        let identityOther = BrowserSessionIdentity::fidentityCreateSession("browser-B".into());
        let identityLease = LeaseIdentity::fidentityCreateLease("lease-A".into());
        let sOtherTerminal = PythonString::fsCreateFromUnicode("peer-terminal");
        dictRegistry.fnRecordLiveTerminal(recordOther.sName.clone(), sOtherTerminal.clone());

        let recordStart = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOwner).unwrap().unwrap();
        dictRegistry.fnIssueStartTask(&recordOwner, &recordStart, S_FIRST_START_LABEL).unwrap();
        assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordOwner, &recordStart, S_FIRST_CREATED_CONTAINER_ID), Ok(true));
        let sNext = ResourceName::fsCreate("gamma-name".into());
        let mut iRechecks = 0;
        assert_eq!(dictRegistry.fnCommitDrainedRelease(&recordOwner, &identityBrowser, &identityLease, || {
            iRechecks += 1;
            Err("fixture preflight refusal")
        }), Ok(Err("fixture preflight refusal")));
        assert_eq!(dictRegistry.fbBrowserSessionOwnsLease(&recordOwner, &identityBrowser, &identityLease), Ok(true));
        assert_eq!(dictRegistry.fnRequireSessionAvailable(&identityBrowser, &sNext),
            Err(OwnershipRegistryError::SessionAlreadyBound { sHeldName: recordOwner.sName.clone() }));
        assert_eq!(dictRegistry.frecordObserveStartPoll(&recordOwner.sName, Some(&identityBrowser)),
            StartPollObservation::SucceededCurrent { sReservationLabel: S_FIRST_START_LABEL.into(),
                optionalsContainerId: Some(S_FIRST_CREATED_CONTAINER_ID.into()) });

        assert_eq!(dictRegistry.fnCommitDrainedRelease(&recordOwner, &identityBrowser, &identityLease, || {
            iRechecks += 1;
            Ok::<(), &str>(())
        }), Ok(Ok(())));
        assert_eq!(iRechecks, 2);
        assert_eq!(dictRegistry.fnCommitDrainedRelease(&recordOwner, &identityBrowser, &identityLease,
            fnRejectUnexpectedDrainedReleaseRecheck), Err(OwnershipRegistryError::MissingOwner));
        assert_eq!(dictRegistry.fbBrowserSessionOwnsLease(&recordOther, &identityOther,
            &LeaseIdentity::fidentityCreateLease("lease-B".into())), Ok(true));
        assert_eq!(dictRegistry.foptionalsetBorrowLiveTerminalIds(&recordOther.sName), Some(&BTreeSet::from([sOtherTerminal])));
        assert_eq!(dictRegistry.foptionaltReadStartResult(&recordStart), Some((StartResultState::Succeeded, false)));
        assert_eq!(dictRegistry.frecordObserveStartPoll(&recordOwner.sName, Some(&identityBrowser)),
            StartPollObservation::SucceededReleased { sReservationLabel: S_FIRST_START_LABEL.into(),
                sCreatedContainerId: S_FIRST_CREATED_CONTAINER_ID.into() });
        assert_eq!(dictRegistry.frecordObserveStartPoll(&recordOwner.sName, Some(&identityOther)),
            StartPollObservation::Denied);

        let recordNext = frecordAdoptFixture(&mut dictRegistry, sNext.fsBorrowName(), "gamma-id", "lease-C", "1", "browser-A");
        assert_eq!(dictRegistry.fbBrowserSessionOwnsLease(&recordNext, &identityBrowser,
            &LeaseIdentity::fidentityCreateLease("lease-C".into())), Ok(true));
    }

    #[test]
    fn fnRefuseDrainedReleaseOfAnEqualValueReplacementOrDifferentResource() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let mut dictOther = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "alpha-id", "lease-A", "7", "browser-A");
        let recordForeign = frecordAdoptFixture(&mut dictOther, "alpha-name", "foreign-id", "lease-A", "7", "browser-A");
        let recordSuccessor = dictRegistry.frecordReplaceAdoptedOwnership(
            &recordOwner, fidentityCreateFixture("lease-A", "7", "browser-A")).unwrap();
        assert!(recordOwner.identityOwnership.fbOwnershipIdentityStillHolds(Some(recordSuccessor.identityOwnership.as_ref())));
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession("browser-A".into());
        let identityLease = LeaseIdentity::fidentityCreateLease("lease-A".into());
        assert_eq!(dictRegistry.fnCommitDrainedRelease(&recordOwner, &identityBrowser, &identityLease,
            fnRejectUnexpectedDrainedReleaseRecheck), Err(OwnershipRegistryError::StaleOwnership));
        assert_eq!(dictRegistry.fnCommitDrainedRelease(&recordForeign, &identityBrowser, &identityLease,
            fnRejectUnexpectedDrainedReleaseRecheck), Err(OwnershipRegistryError::WrongResource));
        assert_eq!(dictRegistry.fbBrowserSessionOwnsLease(&recordSuccessor, &identityBrowser, &identityLease), Ok(true));
        assert_eq!(dictRegistry.fnCommitDrainedRelease(&recordSuccessor, &identityBrowser, &identityLease,
            || Ok::<(), ()>(())), Ok(Ok(())));
    }

    #[test]
    fn fnRefuseForeignAndPoisonedDrainedReleasesAndHonorTheTransitionalLease() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordBound = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "alpha-id", "lease-A", "7", "browser-A");
        let recordUnbound = frecordAdoptFixture(&mut dictRegistry, "beta-name", "beta-id", "lease-B", "19", "");
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession("browser-A".into());
        let identityForeign = BrowserSessionIdentity::fidentityCreateSession("browser-B".into());
        let identityEmpty = BrowserSessionIdentity::fidentityCreateSession(String::new());
        let identityLease = LeaseIdentity::fidentityCreateLease("lease-A".into());
        let identityUnbound = LeaseIdentity::fidentityCreateLease("lease-B".into());
        let identityEmptyLease = LeaseIdentity::fidentityCreateLease(String::new());
        for (recordOwner, identityPresented, identityPresentedLease) in [
            (&recordBound, &identityForeign, &identityLease),
            (&recordBound, &identityEmpty, &identityLease),
            (&recordBound, &identityBrowser, &identityUnbound),
            (&recordUnbound, &identityForeign, &identityEmptyLease),
        ] {
            assert_eq!(dictRegistry.fnCommitDrainedRelease(recordOwner, identityPresented, identityPresentedLease,
                fnRejectUnexpectedDrainedReleaseRecheck), Err(OwnershipRegistryError::ForeignLease));
        }
        dictRegistry.fnRecordPoison(&recordBound, PythonString::fsCreateFromUnicode("")).unwrap();
        assert_eq!(dictRegistry.fnCommitDrainedRelease(&recordBound, &identityBrowser, &identityLease,
            fnRejectUnexpectedDrainedReleaseRecheck), Err(OwnershipRegistryError::Poisoned));
        assert_eq!(dictRegistry.fnCommitDrainedRelease(&recordBound, &identityForeign, &identityLease,
            fnRejectUnexpectedDrainedReleaseRecheck), Err(OwnershipRegistryError::ForeignLease));
        assert_eq!(dictRegistry.fnCommitDrainedRelease(&recordUnbound, &identityForeign, &identityUnbound,
            || Ok::<(), ()>(())), Ok(Ok(())));
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordBound), Ok(true));
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordUnbound), Err(OwnershipRegistryError::MissingOwner));
    }

    #[test]
    fn fnRequireTrackedStartSocketsAndTerminalRecordsDrainedBeforeRelease() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "alpha-id", "lease-A", "7", "browser-A");
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession("browser-A".into());
        let identityLease = LeaseIdentity::fidentityCreateLease("lease-A".into());
        let recordStart = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOwner).unwrap().unwrap();
        assert_eq!(dictRegistry.fnCommitDrainedRelease(&recordOwner, &identityBrowser, &identityLease,
            fnRejectUnexpectedDrainedReleaseRecheck), Err(OwnershipRegistryError::ReleaseStartPending));
        assert_eq!(dictRegistry.fnRequireCurrentStartReservation(&recordOwner, &recordStart), Ok(()));
        assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordOwner, &recordStart, S_FIRST_CREATED_CONTAINER_ID), Ok(true));
        for recordLane in [BrowserLane::Pipeline, BrowserLane::Terminal] {
            let recordConnection = frecordOpenFixture(&mut dictRegistry, &recordOwner, recordLane).unwrap();
            let recordActivity = dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap();
            assert_eq!(dictRegistry.fnCommitDrainedRelease(&recordOwner, &identityBrowser, &identityLease,
                fnRejectUnexpectedDrainedReleaseRecheck), Err(OwnershipRegistryError::ReleaseLiveBrowserConnections));
            assert_eq!(dictRegistry.frecordReadBrowserActivity(&recordOwner), Ok(recordActivity));
            assert!(dictRegistry.fnRecordBrowserDisconnect(recordConnection).is_ok());
        }

        let sTerminal = PythonString::fsCreateFromUnicode("retained-terminal");
        dictRegistry.fnRecordLiveTerminal(recordOwner.sName.clone(), sTerminal.clone());
        assert_eq!(dictRegistry.fnCommitDrainedRelease(&recordOwner, &identityBrowser, &identityLease,
            fnRejectUnexpectedDrainedReleaseRecheck), Err(OwnershipRegistryError::ReleaseLiveTerminalRecords));
        assert_eq!(dictRegistry.foptionalsetBorrowLiveTerminalIds(&recordOwner.sName), Some(&BTreeSet::from([sTerminal])));
        assert_eq!(dictRegistry.fbBrowserSessionOwnsLease(&recordOwner, &identityBrowser, &identityLease), Ok(true));
    }

    fn frecordOpenFixture(
        dictRegistry: &mut RuntimeOwnershipRegistry, recordOwner: &OwnershipSnapshot, recordLane: BrowserLane,
    ) -> Result<BrowserConnection, OwnershipRegistryError> {
        dictRegistry.frecordOpenBrowserConnection(recordOwner,
            &BrowserSessionIdentity::fidentityCreateSession("browser-A".into()),
            &LeaseIdentity::fidentityCreateLease("lease-A".into()), recordLane)
    }

    #[test]
    fn fnRefreshGraceOnlyForTheOwningClaimOrASuccessfulStart() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "opaque-id", "lease-A", "7", "browser-A");
        let identityLease = LeaseIdentity::fidentityCreateLease("lease-A".into());
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession("browser-A".into());
        let identityPeer = BrowserSessionIdentity::fidentityCreateSession("browser-B".into());
        assert_eq!(dictRegistry.fbRefreshSameLeaseClaim(&recordOwner, &identityBrowser, &identityLease), Ok(true));
        let recordReservation = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOwner).unwrap().unwrap();
        assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordOwner, &recordReservation, S_FIRST_CREATED_CONTAINER_ID), Ok(true));
        assert!(dictRegistry.flistCaptureReconnectTimeouts(0.0).is_empty());
        let recordSocket = frecordOpenFixture(&mut dictRegistry, &recordOwner, BrowserLane::Pipeline).unwrap();
        assert!(dictRegistry.fnRecordBrowserDisconnect(recordSocket).is_ok());
        for bStart in [false, true] {
            let recordOld = Instant::now() - std::time::Duration::from_secs(60);
            let recordCurrent = dictRegistry.frecordReadCurrentOwnerMut(&recordOwner).unwrap();
            let recordBeforeSocket = recordCurrent.recordLastSeenBeforeSocket;
            recordCurrent.recordActivity.optionalrecordLastChange = Some(recordOld);
            assert_eq!(dictRegistry.fbRefreshSameLeaseClaim(&recordOwner, &identityPeer, &identityLease), Ok(false));
            assert_eq!(dictRegistry.fbRefreshSameLeaseClaim(&recordOwner, &identityBrowser,
                &LeaseIdentity::fidentityCreateLease("wrong".into())), Ok(false));
            assert_eq!(dictRegistry.flistCaptureReconnectTimeouts(15.0).len(), 1);
            assert_eq!(dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap().optionalrecordLastChange, Some(recordOld));
            let recordBefore = Instant::now();
            if bStart {
                let recordReservation = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOwner).unwrap().unwrap();
                assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordOwner, &recordReservation, S_FIRST_CREATED_CONTAINER_ID), Ok(true));
            } else {
                assert_eq!(dictRegistry.fbRefreshSameLeaseClaim(&recordOwner, &identityBrowser, &identityLease), Ok(true));
            }
            let recordCurrent = dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap();
            assert!((recordBefore..=Instant::now()).contains(&recordCurrent.optionalrecordLastChange.unwrap()));
            assert_eq!(dictRegistry.frecordReadCurrentOwner(&recordOwner).unwrap().recordLastSeenBeforeSocket, recordBeforeSocket);
            assert!(dictRegistry.flistCaptureReconnectTimeouts(15.0).is_empty());
        }
        dictRegistry.fnRecordPoison(&recordOwner, PythonString::fsCreateFromUnicode("held")).unwrap();
        let recordBefore = dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap();
        assert_eq!(dictRegistry.fbRefreshSameLeaseClaim(&recordOwner, &identityBrowser, &identityLease),
            Err(OwnershipRegistryError::Poisoned));
        assert_eq!(dictRegistry.frecordReadBrowserActivity(&recordOwner), Ok(recordBefore));
    }

    #[test]
    fn fnProtectUnboundAndReplacedOwnersDuringClockRefresh() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOld = frecordAdoptFixture(&mut dictRegistry, "first", "opaque-a", "lease-A", "7", "");
        let identityLease = LeaseIdentity::fidentityCreateLease("lease-A".into());
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession("browser-B".into());
        assert_eq!(dictRegistry.fbRefreshSameLeaseClaim(&recordOld, &identityBrowser, &identityLease), Ok(true));
        assert!(dictRegistry.foptionaltCaptureBrowserOwner(&identityBrowser).is_none());
        let recordReservation = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOld).unwrap().unwrap();
        let recordCurrent = dictRegistry.frecordReplaceAdoptedOwnership(
            &recordOld, fidentityCreateFixture("lease-A", "7", "")).unwrap();
        assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordOld, &recordReservation, S_FIRST_CREATED_CONTAINER_ID), Err(OwnershipRegistryError::StaleOwnership));
        assert!(matches!(foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOld), Err(OwnershipRegistryError::StaleOwnership)));
        assert!(foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordCurrent).unwrap().is_none());
        assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordCurrent, &recordReservation, S_FIRST_CREATED_CONTAINER_ID), Ok(true));
        assert_eq!(dictRegistry.fbRefreshSameLeaseClaim(&recordOld, &identityBrowser, &identityLease),
            Err(OwnershipRegistryError::StaleOwnership));
        let recordOther = frecordAdoptFixture(&mut dictRegistry, "second", "opaque-b", "lease-B", "8", "browser-B");
        assert_eq!(dictRegistry.fbRefreshSameLeaseClaim(&recordCurrent, &identityBrowser, &identityLease),
            Err(OwnershipRegistryError::SessionAlreadyBound { sHeldName: recordOther.sName }));
        assert_eq!(dictRegistry.frecordReadBrowserActivity(&recordCurrent), Ok(BrowserActivity::default()));
    }

    #[test]
    fn fnKeepTheStartReservationAcrossTransferToANewSessionAndGeneration() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordPrior = frecordAdoptFixture(&mut dictRegistry, "first", "opaque-a", "lease-A", "7", "browser-A");
        let recordReservation = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordPrior).unwrap().unwrap();
        let recordSuccessor = dictRegistry.frecordReplaceAdoptedOwnership(
            &recordPrior, fidentityCreateFixture("lease-B", "8", "browser-B")).unwrap();
        assert_eq!(recordSuccessor.ftBorrowBrowserBinding(), ("first", "browser-B"));
        assert!(foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordSuccessor).unwrap().is_none());
        let identityPriorLease = LeaseIdentity::fidentityCreateLease("lease-A".into());
        assert_eq!(dictRegistry.ftSettleFailedStart(&recordPrior, &recordReservation, &identityPriorLease, true, true),
            Err(OwnershipRegistryError::StaleOwnership));
        assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordPrior, &recordReservation, S_FIRST_CREATED_CONTAINER_ID),
            Err(OwnershipRegistryError::StaleOwnership));
        assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordSuccessor, &recordReservation, S_FIRST_CREATED_CONTAINER_ID), Ok(true));
        assert!(foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordSuccessor).unwrap().is_some());
    }

    #[test]
    fn fnSettleOnlyTheCurrentAttemptOnItsOwnResource() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "first", "opaque-a", "lease-A", "7", "browser-A");
        let recordOther = frecordAdoptFixture(&mut dictRegistry, "second", "opaque-b", "lease-B", "8", "browser-B");
        let mut dictForeignRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordWrongResource = frecordAdoptFixture(&mut dictForeignRegistry, "first", "opaque-b", "lease-A", "7", "browser-A");
        let recordSocket = frecordOpenFixture(&mut dictRegistry, &recordOwner, BrowserLane::Pipeline).unwrap();
        assert!(dictRegistry.fnRecordBrowserDisconnect(recordSocket).is_ok());
        let recordOld = Instant::now() - std::time::Duration::from_secs(60);
        dictRegistry.frecordReadCurrentOwnerMut(&recordOwner).unwrap().recordActivity.optionalrecordLastChange = Some(recordOld);

        let recordFirst = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOwner).unwrap().unwrap();
        let recordOtherReservation = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOther).unwrap().unwrap();
        assert!(foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOwner).unwrap().is_none());
        assert!(matches!(foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordWrongResource), Err(OwnershipRegistryError::WrongResource)));
        assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordWrongResource, &recordFirst, S_FIRST_CREATED_CONTAINER_ID), Err(OwnershipRegistryError::WrongResource));
        assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordOwner, &recordOtherReservation, S_FIRST_CREATED_CONTAINER_ID), Ok(false));
        let identityLease = LeaseIdentity::fidentityCreateLease("lease-A".into());
        assert_eq!(dictRegistry.ftSettleFailedStart(&recordOwner, &recordFirst, &identityLease, true, true),
            Ok((true, false)));
        assert!(dictRegistry.frecordReadCurrentOwner(&recordOwner).unwrap().optionalrecordStartReservation.is_none(),
            "matching failed settlement must clear the live reservation");
        let recordSecond = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOwner).unwrap().unwrap();
        assert_eq!(dictRegistry.ftSettleFailedStart(&recordOwner, &recordFirst, &identityLease, true, true),
            Ok((false, false)));
        assert!(foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOwner).unwrap().is_none());
        assert_eq!(dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap().optionalrecordLastChange, Some(recordOld));
        assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordOwner, &recordFirst, S_FIRST_CREATED_CONTAINER_ID), Ok(false));
        assert!(dictRegistry.frecordReadCurrentOwner(&recordOwner).unwrap().optionalsContainerId.is_none());
        assert!(foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOwner).unwrap().is_none());
        assert_eq!(dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap().optionalrecordLastChange, Some(recordOld));
        let recordBefore = Instant::now();
        assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordOwner, &recordSecond.clone(), S_FIRST_CREATED_CONTAINER_ID), Ok(true));
        assert!(dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap().optionalrecordLastChange
            .is_some_and(|recordRefresh| (recordBefore..=Instant::now()).contains(&recordRefresh)));
        assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordOwner, &recordSecond, S_SECOND_CREATED_CONTAINER_ID), Ok(false));
        assert_eq!(dictRegistry.frecordReadCurrentOwner(&recordOwner).unwrap().optionalsContainerId.as_deref(),
            Some(S_FIRST_CREATED_CONTAINER_ID));
        let identityOtherLease = LeaseIdentity::fidentityCreateLease("lease-B".into());
        assert_eq!(dictRegistry.ftSettleFailedStart(&recordOther, &recordOtherReservation, &identityOtherLease, true, true),
            Ok((true, false)));
    }

    fn foptionalrecordReserveFixtureStart(
        dictRegistry: &mut RuntimeOwnershipRegistry, recordOwner: &OwnershipSnapshot,
    ) -> Result<Option<Arc<StartReservation>>, OwnershipRegistryError> {
        dictRegistry.foptionalrecordReserveStart(recordOwner, PythonString::fsCreateFromUnicode("fixture-start"))
    }

    const S_FIRST_START_LABEL: &str = "11111111111111111111111111111111";
    const S_SECOND_START_LABEL: &str = "22222222222222222222222222222222";
    const S_FIRST_CREATED_CONTAINER_ID: &str = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";
    const S_SECOND_CREATED_CONTAINER_ID: &str = "fedcba9876543210fedcba9876543210fedcba9876543210fedcba9876543210";

    #[test]
    fn fnRegisterOnlyTheExactIssuedStartAndCarryItThroughTransfer() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "alpha-id", "lease-A", "7", "browser-A");
        let recordOther = frecordAdoptFixture(&mut dictRegistry, "beta-name", "beta-id", "lease-B", "19", "browser-B");
        let recordStart = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOwner).unwrap().unwrap();
        let recordOtherStart = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOther).unwrap().unwrap();
        assert_eq!(dictRegistry.fnRegisterDurableStart(&recordOwner, &recordStart, S_FIRST_START_LABEL, "start-task".into()),
            Err(OwnershipRegistryError::InvalidStartReservationLabel));
        dictRegistry.fnIssueStartTask(&recordOwner, &recordStart, S_FIRST_START_LABEL).unwrap();
        dictRegistry.fnIssueStartTask(&recordOther, &recordOtherStart, S_SECOND_START_LABEL).unwrap();
        assert_eq!(dictRegistry.fbDurableStartIsCurrent(&recordOwner, &recordStart), Ok(false));
        assert!(dictRegistry.fsetReadNamesWithLiveDurableTasks().is_empty());
        assert_eq!(dictRegistry.fnRegisterDurableStart(&recordOwner, &recordOtherStart, S_SECOND_START_LABEL, "start-task".into()),
            Err(OwnershipRegistryError::StaleStartReservation));
        assert_eq!(dictRegistry.fnRegisterDurableStart(&recordOwner, &recordStart, S_SECOND_START_LABEL, "start-task".into()),
            Err(OwnershipRegistryError::InvalidStartReservationLabel));
        assert_eq!(dictRegistry.fnRegisterDurableStart(&recordOwner, &recordStart, S_FIRST_START_LABEL, String::new()),
            Err(OwnershipRegistryError::InvalidDurableTaskId));
        dictRegistry.fnRegisterDurableStart(&recordOwner, &recordStart, S_FIRST_START_LABEL, "start-task".into()).unwrap();
        assert_eq!(dictRegistry.fbDurableStartIsCurrent(&recordOwner, &recordStart), Ok(true));
        assert_eq!(dictRegistry.fbDurableStartIsCurrent(&recordOwner, &recordOtherStart), Ok(false));
        assert!(matches!(dictRegistry.frecordBeginDurableTaskMember(
            &recordOwner, "run-task".into(), "the pipeline run".into(), "pipeline", "project-A"),
            Err(OwnershipRegistryError::DurableTaskBusy { sTaskId, sOperation })
                if sTaskId == "start-task" && sOperation == "the container start"));

        let recordSuccessor = dictRegistry.frecordReplaceAdoptedOwnership(
            &recordOwner, fidentityCreateFixture("lease-C", "8", "browser-C")).unwrap();
        assert_eq!(dictRegistry.fbDurableStartIsCurrent(&recordOwner, &recordStart), Err(OwnershipRegistryError::StaleOwnership));
        assert_eq!(dictRegistry.fnRegisterDurableStart(&recordOwner, &recordStart, S_FIRST_START_LABEL, "start-task".into()),
            Err(OwnershipRegistryError::StaleOwnership));
        assert_eq!(dictRegistry.fnRegisterDurableStart(&recordSuccessor, &recordStart, S_FIRST_START_LABEL, "another-task".into()),
            Err(OwnershipRegistryError::StartTaskAlreadyRegistered));
        assert_eq!(dictRegistry.fbDurableStartIsCurrent(&recordSuccessor, &recordStart), Ok(true));
        assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordOwner, &recordStart, S_FIRST_CREATED_CONTAINER_ID),
            Err(OwnershipRegistryError::StaleOwnership));
        assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordSuccessor, &recordOtherStart, S_SECOND_CREATED_CONTAINER_ID), Ok(false));
        assert_eq!(dictRegistry.fbDurableStartIsCurrent(&recordSuccessor, &recordStart), Ok(true));
        assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordSuccessor, &recordStart, S_FIRST_CREATED_CONTAINER_ID), Ok(true));
        assert_eq!(dictRegistry.fbDurableStartIsCurrent(&recordSuccessor, &recordStart), Ok(false));
        let recordRun = dictRegistry.frecordBeginDurableTaskMember(
            &recordSuccessor, "run-task".into(), "the pipeline run".into(), "pipeline", "project-A").unwrap();
        assert_eq!(dictRegistry.fnRegisterDurableStart(&recordSuccessor, &recordStart, S_FIRST_START_LABEL, "start-task".into()),
            Err(OwnershipRegistryError::StaleStartReservation));
        assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordSuccessor, &recordStart, S_SECOND_CREATED_CONTAINER_ID), Ok(false));
        assert_eq!(dictRegistry.fbHasLiveDurableTask(&recordSuccessor), Ok(true));
        assert!(dictRegistry.fbFinishDurableTaskMember(&recordRun));
    }

    #[test]
    fn fnSettleARefusedDurableStartWithoutFreeingTheOtherTaskOrItsOwner() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let (recordOwner, recordStart) = ftAdoptStartFixture(&mut dictRegistry,
            LeaseIdentity::fidentityCreateLease(vaibify_domain::ownershipIdentity::S_NO_PRIOR_OWNER.into()), "lease-A", "browser-A");
        let recordRun = dictRegistry.frecordBeginDurableTaskMember(
            &recordOwner, "run-task".into(), "the pipeline run".into(), "pipeline", "project-A").unwrap();
        dictRegistry.fnIssueStartTask(&recordOwner, &recordStart, S_FIRST_START_LABEL).unwrap();
        assert!(matches!(dictRegistry.fnRegisterDurableStart(&recordOwner, &recordStart, S_FIRST_START_LABEL, "start-task".into()),
            Err(OwnershipRegistryError::DurableTaskBusy { sTaskId, sOperation })
                if sTaskId == "run-task" && sOperation == "the pipeline run"));
        assert_eq!(dictRegistry.fbDurableStartIsCurrent(&recordOwner, &recordStart), Ok(false));
        let identityLease = LeaseIdentity::fidentityCreateLease("lease-A".into());
        assert_eq!(dictRegistry.ftSettleFailedStart(&recordOwner, &recordStart, &identityLease, true, true), Ok((true, false)));
        assert_eq!(dictRegistry.fbHasLiveDurableTask(&recordOwner), Ok(true));
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordOwner), Ok(false));
        assert!(dictRegistry.fbFinishDurableTaskMember(&recordRun));
        assert_eq!(dictRegistry.fbHasLiveDurableTask(&recordOwner), Ok(false));
    }

    #[test]
    fn fnSettlePhysicallyConclusiveDurableStartFailureWithIndependentJournalPoison() {
        for bJournal in [false, true] {
            let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
            let (recordOwner, recordStart) = ftAdoptStartFixture(&mut dictRegistry,
                LeaseIdentity::fidentityCreateLease(vaibify_domain::ownershipIdentity::S_NO_PRIOR_OWNER.into()), "lease-A", "browser-A");
            dictRegistry.fnIssueStartTask(&recordOwner, &recordStart, S_FIRST_START_LABEL).unwrap();
            dictRegistry.fnRegisterDurableStart(&recordOwner, &recordStart, S_FIRST_START_LABEL, "start-task".into()).unwrap();
            let identityLease = LeaseIdentity::fidentityCreateLease("lease-A".into());
            assert_eq!(dictRegistry.ftSettleFailedStart(&recordOwner, &recordStart, &identityLease, true, bJournal),
                Ok((true, bJournal)));
            assert_eq!(dictRegistry.fbDurableStartIsCurrent(&recordOwner, &recordStart), Ok(false));
            assert_eq!(dictRegistry.fbHasLiveDurableTask(&recordOwner), Ok(false));
            assert_eq!(dictRegistry.fbReadPoisonPresence(&recordOwner), Ok(!bJournal));
            if !bJournal {
                let recordLater = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOwner).unwrap().unwrap();
                dictRegistry.fnIssueStartTask(&recordOwner, &recordLater, S_SECOND_START_LABEL).unwrap();
                assert_eq!(dictRegistry.fnRegisterDurableStart(&recordOwner, &recordLater, S_SECOND_START_LABEL, "task-later".into()),
                    Err(OwnershipRegistryError::Poisoned));
            }
        }
    }

    #[test]
    fn fnRetainAnUnconfirmedDurableStartUntilItsExactPhysicalSettlement() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "alpha-id", "lease-A", "7", "browser-A");
        let recordOther = frecordAdoptFixture(&mut dictRegistry, "beta-name", "beta-id", "lease-B", "19", "browser-B");
        let recordStart = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOwner).unwrap().unwrap();
        dictRegistry.fnIssueStartTask(&recordOwner, &recordStart, S_FIRST_START_LABEL).unwrap();
        dictRegistry.fnRegisterDurableStart(&recordOwner, &recordStart, S_FIRST_START_LABEL, "start-task".into()).unwrap();
        let identityLease = LeaseIdentity::fidentityCreateLease("lease-A".into());
        assert_eq!(dictRegistry.ftSettleFailedStart(&recordOwner, &recordStart, &identityLease, false, false), Ok((true, false)));
        assert_eq!(dictRegistry.fbDurableStartIsCurrent(&recordOwner, &recordStart), Ok(false));
        assert_eq!(dictRegistry.fbHasLiveDurableTask(&recordOwner), Ok(true));
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordOwner), Ok(true));
        assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordOwner, &recordStart, S_FIRST_CREATED_CONTAINER_ID), Ok(false));
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession("browser-A".into());
        assert_eq!(dictRegistry.frecordObserveStartPoll(&recordOwner.sName, Some(&identityBrowser)),
            StartPollObservation::Failed { sReservationLabel: S_FIRST_START_LABEL.into(), bQuarantined: true, optionalsSafeError: None });

        dictRegistry.listSettledStartResults.clear();
        let recordOtherStart = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOther).unwrap().unwrap();
        assert_eq!(dictRegistry.fnIssueStartTask(&recordOther, &recordOtherStart, S_FIRST_START_LABEL),
            Err(OwnershipRegistryError::StartReservationLabelInUse));
        let recordLater = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOwner).unwrap().unwrap();
        dictRegistry.fnIssueStartTask(&recordOwner, &recordLater, S_SECOND_START_LABEL).unwrap();
        assert!(matches!(dictRegistry.fnRegisterDurableStart(&recordOwner, &recordLater, S_SECOND_START_LABEL, "task-later".into()),
            Err(OwnershipRegistryError::DurableTaskBusy { sTaskId, sOperation })
                if sTaskId == "start-task" && sOperation == "the container start"));
        assert_eq!(dictRegistry.ftSettleFailedStart(&recordOther, &recordStart, &identityLease, true, true), Ok((false, false)));
        assert_eq!(dictRegistry.ftSettleFailedStart(&recordOwner, &recordLater, &identityLease, true, true), Ok((true, false)));
        assert_eq!(dictRegistry.fbHasLiveDurableTask(&recordOwner), Ok(true));
        assert_eq!(dictRegistry.ftSettleFailedStart(&recordOwner, &recordStart, &identityLease, true, false), Ok((false, false)));
        assert_eq!(dictRegistry.fbHasLiveDurableTask(&recordOwner), Ok(false));
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordOwner), Ok(true));
        assert_eq!(dictRegistry.fbOwnerIsReapable(&recordOwner, 0.0), Ok(false));
    }

    #[test]
    fn fnRetainTheOldestLiveStartThroughHubPressureAndItsLaterSettlement() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let (recordLiveOwner, recordLive) = dictRegistry.ftRecordAdoptedStart(
            ResourceName::fsCreate("live-project".into()), ResourceId::fidentityCreateId("opaque-live-id".into()),
            fidentityCreateFixture("live-lease", "7", "live-session"), PythonString::fsCreateFromUnicode("live-start"),
        ).unwrap();
        dictRegistry.fnIssueStartTask(&recordLiveOwner, &recordLive, S_FIRST_START_LABEL).unwrap();
        let mut listPeers = Vec::new();
        for iIndex in 0..I_SETTLED_START_RESULT_CAP_TOTAL {
            let recordPeerOwner = frecordAdoptFixture(&mut dictRegistry, &format!("peer-project-{iIndex}"),
                &format!("opaque-peer-id-{iIndex}"), "peer-lease", "7", &format!("peer-session-{iIndex}"));
            let recordPeer = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordPeerOwner).unwrap().unwrap();
            assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordPeerOwner, &recordPeer, S_FIRST_CREATED_CONTAINER_ID), Ok(true));
            listPeers.push(recordPeer);
        }
        assert_eq!(dictRegistry.listSettledStartResults.len(), I_SETTLED_START_RESULT_CAP_TOTAL);
        assert_eq!(dictRegistry.foptionaltReadStartResult(&recordLive), Some((StartResultState::Pending, false)));
        assert_eq!(dictRegistry.foptionaltReadStartResult(&listPeers[0]), Some((StartResultState::Succeeded, false)));
        assert_eq!(dictRegistry.fnRequireCurrentStartReservation(&recordLiveOwner, &recordLive), Ok(()));
        assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordLiveOwner, &listPeers[0], S_SECOND_CREATED_CONTAINER_ID), Ok(false));
        assert_eq!(dictRegistry.fnRequireCurrentStartReservation(&recordLiveOwner, &recordLive), Ok(()));
        assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordLiveOwner, &recordLive, S_FIRST_CREATED_CONTAINER_ID), Ok(true));
        for _ in 0..2 {
            assert_eq!(dictRegistry.foptionaltReadStartResult(&recordLive), Some((StartResultState::Succeeded, false)));
            assert_eq!(dictRegistry.listSettledStartResults.len(), I_SETTLED_START_RESULT_CAP_TOTAL);
        }
        assert_eq!(dictRegistry.foptionaltReadStartResult(&listPeers[0]), None);
    }

    #[test]
    fn fnKeepThePerSessionCapacityIndependentFromTheLiveSlotAcrossTransfer() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "sequential-name", "opaque-id", "lease-A", "7", "browser-A");
        let mut listStarts = Vec::new();
        for _ in 0..I_SETTLED_START_RESULT_CAP_PER_SESSION {
            let recordStart = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOwner).unwrap().unwrap();
            assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordOwner, &recordStart, S_FIRST_CREATED_CONTAINER_ID), Ok(true));
            listStarts.push(recordStart);
        }
        let recordLive = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOwner).unwrap().unwrap();
        assert_eq!(dictRegistry.listSettledStartResults.len(), I_SETTLED_START_RESULT_CAP_PER_SESSION);
        assert_eq!(dictRegistry.foptionaltReadStartResult(&recordLive), Some((StartResultState::Pending, false)));
        let recordSuccessor = dictRegistry.frecordReplaceAdoptedOwnership(
            &recordOwner, fidentityCreateFixture("lease-B", "8", "browser-B")).unwrap();
        assert_eq!(dictRegistry.foptionaltReadStartResult(&recordLive), Some((StartResultState::Pending, false)));
        assert_eq!(dictRegistry.fnRequireCurrentStartReservation(&recordSuccessor, &recordLive), Ok(()));
        assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordOwner, &recordLive, S_FIRST_CREATED_CONTAINER_ID), Err(OwnershipRegistryError::StaleOwnership));
        assert!(dictRegistry.listSettledStartResults.iter().all(|recordResult|
            recordResult.identitySession.fsBorrowSessionId() == "browser-B"));
        let identityLease = LeaseIdentity::fidentityCreateLease("lease-B".into());
        assert_eq!(dictRegistry.ftSettleFailedStart(&recordSuccessor, &recordLive, &identityLease, true, true),
            Ok((true, false)));
        for _ in 0..2 {
            assert_eq!(dictRegistry.foptionaltReadStartResult(&recordLive), Some((StartResultState::Failed, false)));
            assert_eq!(dictRegistry.listSettledStartResults.len(), I_SETTLED_START_RESULT_CAP_PER_SESSION);
        }
        assert_eq!(dictRegistry.foptionaltReadStartResult(&listStarts[0]), None);
    }

    #[test]
    fn fnExpireSettledStartResultsAtTheirOwnBoundariesAndKeepTheLiveSlot() {
        use std::time::Duration;
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateWithStartResultLifetimes(5.0, 10.0);
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "alpha", "opaque-id", "lease-A", "7", "browser-A");
        let recordSuccess = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOwner).unwrap().unwrap();
        assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordOwner, &recordSuccess, S_FIRST_CREATED_CONTAINER_ID), Ok(true));
        let recordSucceeded = dictRegistry.listSettledStartResults[0].recordSettled;
        let recordFailure = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOwner).unwrap().unwrap();
        let identityLease = LeaseIdentity::fidentityCreateLease("lease-A".into());
        assert_eq!(dictRegistry.ftSettleFailedStart(&recordOwner, &recordFailure, &identityLease, true, true),
            Ok((true, false)));
        let recordFailed = dictRegistry.listSettledStartResults.iter().find(|recordResult|
            recordResult.tOutcome.0 == StartResultState::Failed).unwrap().recordSettled;
        let recordLive = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOwner).unwrap().unwrap();
        assert_eq!(dictRegistry.foptionaltReadStartResultAt(&recordSuccess, recordSucceeded + Duration::from_millis(4999)),
            Some((StartResultState::Succeeded, false)));
        assert_eq!(dictRegistry.foptionaltReadStartResultAt(&recordSuccess, recordSucceeded + Duration::from_secs(5)), None);
        assert_eq!(dictRegistry.foptionaltReadStartResultAt(&recordFailure, recordFailed + Duration::from_millis(9999)),
            Some((StartResultState::Failed, false)));
        assert_eq!(dictRegistry.foptionaltReadStartResultAt(&recordFailure, recordFailed + Duration::from_secs(10)), None);
        assert_eq!(dictRegistry.foptionaltReadStartResultAt(&recordLive, recordFailed + Duration::from_secs(100)),
            Some((StartResultState::Pending, false)));
        assert_eq!(dictRegistry.fnRequireCurrentStartReservation(&recordOwner, &recordLive), Ok(()));
    }

    #[test]
    fn fnKeepIdenticalStartKeysIsolatedAcrossRegistriesAndReportTheFailedQuarantine() {
        let mut dictFirst = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let mut dictSecond = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordFirst = frecordAdoptFixture(&mut dictFirst, "name", "opaque-id", "lease-A", "7", "browser-A");
        let recordSecond = frecordAdoptFixture(&mut dictSecond, "name", "opaque-id", "lease-A", "7", "browser-A");
        let recordFirstStart = foptionalrecordReserveFixtureStart(&mut dictFirst, &recordFirst).unwrap().unwrap();
        let recordSecondStart = foptionalrecordReserveFixtureStart(&mut dictSecond, &recordSecond).unwrap().unwrap();
        assert_eq!(recordFirstStart.iCreationOrder, recordSecondStart.iCreationOrder);
        assert_eq!(dictFirst.foptionaltReadStartResult(&recordFirstStart), Some((StartResultState::Pending, false)));
        assert_eq!(dictSecond.foptionaltReadStartResult(&recordSecondStart), Some((StartResultState::Pending, false)));
        assert_eq!(dictFirst.foptionaltReadStartResult(&recordSecondStart), None);
        assert_eq!(dictSecond.foptionaltReadStartResult(&recordFirstStart), None);
        assert_eq!(dictFirst.fbSettleSuccessfulStart(&recordFirst, &recordFirstStart, S_FIRST_CREATED_CONTAINER_ID), Ok(true));
        let identityLease = LeaseIdentity::fidentityCreateLease("lease-A".into());
        assert_eq!(dictSecond.ftSettleFailedStart(&recordSecond, &recordSecondStart, &identityLease, true, false),
            Ok((true, false)));
        assert_eq!(dictSecond.fbReadPoisonPresence(&recordSecond), Ok(true));
        for _ in 0..2 {
            assert_eq!(dictFirst.foptionaltReadStartResult(&recordFirstStart), Some((StartResultState::Succeeded, false)));
            assert_eq!(dictSecond.foptionaltReadStartResult(&recordSecondStart), Some((StartResultState::Failed, true)));
            assert_eq!(dictFirst.foptionaltReadStartResult(&recordSecondStart), None);
            assert_eq!(dictSecond.foptionaltReadStartResult(&recordFirstStart), None);
        }
    }

    #[test]
    fn fnKeepStableSessionAndHubEvictionOrderWhenSettlementAndCreationTie() {
        for bHubPressure in [false, true] {
            let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
            let recordSerialOwner = frecordAdoptFixture(&mut dictRegistry,
                "serial", "opaque-serial", "lease-A", "7", "serial-session");
            let iLimit = if bHubPressure { I_SETTLED_START_RESULT_CAP_TOTAL } else { I_SETTLED_START_RESULT_CAP_PER_SESSION };
            let mut listResults = Vec::new();
            let recordSharedTime = Instant::now();
            for iIndex in 0..=iLimit {
                let recordOwner = if bHubPressure {
                    frecordAdoptFixture(&mut dictRegistry, &format!("peer-{iIndex}"),
                        &format!("opaque-peer-{iIndex}"), "lease-A", "7", &format!("session-{iIndex}"))
                } else {
                    recordSerialOwner.clone()
                };
                let recordStart = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOwner).unwrap().unwrap();
                assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordOwner, &recordStart, S_FIRST_CREATED_CONTAINER_ID), Ok(true));
                let mut recordResult = dictRegistry.listSettledStartResults.pop().unwrap();
                recordResult.recordCreated = recordSharedTime;
                recordResult.recordSettled = recordSharedTime;
                listResults.push(recordResult);
            }
            dictRegistry.listSettledStartResults = listResults;
            dictRegistry.fnPruneSettledStartResults(recordSharedTime);
            assert_eq!(dictRegistry.listSettledStartResults.len(), iLimit);
            let iEvicted = if bHubPressure { 0 } else { iLimit as u128 };
            assert!(dictRegistry.listSettledStartResults.iter().all(|recordResult|
                *recordResult.iCreationOrder != iEvicted));
        }
    }

    #[test]
    fn fnIssueEachCurrentStartTaskOnceAcrossOwnershipTransfer() {
        for bIssuedBeforeTransfer in [false, true] {
            let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
            let recordPrior = frecordAdoptFixture(&mut dictRegistry, "first", "opaque-a", "lease-A", "7", "browser-A");
            let recordReservation = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordPrior).unwrap().unwrap();
            let mut dictForeign = RuntimeOwnershipRegistry::fdictCreateEmpty();
            let recordForeign = frecordAdoptFixture(&mut dictForeign, "first", "opaque-a", "lease-A", "7", "browser-A");
            let recordForeignReservation = foptionalrecordReserveFixtureStart(&mut dictForeign, &recordForeign).unwrap().unwrap();
            assert_eq!(dictRegistry.fnRequireCurrentStartReservation(&recordPrior, &recordReservation), Ok(()));
            assert_eq!(dictRegistry.fnRequireCurrentStartReservation(&recordPrior, &recordForeignReservation),
                Err(OwnershipRegistryError::StaleStartReservation));
            assert_eq!(dictRegistry.fnIssueStartTask(&recordPrior, &recordForeignReservation, S_FIRST_START_LABEL),
                Err(OwnershipRegistryError::StaleStartReservation));
            assert_eq!(dictRegistry.fnIssueStartTask(&recordForeign, &recordReservation, S_FIRST_START_LABEL),
                Err(OwnershipRegistryError::StaleOwnership));
            assert_eq!(dictForeign.fnIssueStartTask(&recordForeign, &recordForeignReservation, S_FIRST_START_LABEL), Ok(()));
            if bIssuedBeforeTransfer {
                assert_eq!(dictRegistry.fnIssueStartTask(&recordPrior, &recordReservation, S_FIRST_START_LABEL), Ok(()));
            }
            let recordSuccessor = dictRegistry.frecordReplaceAdoptedOwnership(
                &recordPrior, fidentityCreateFixture("lease-B", "8", "browser-B")).unwrap();
            assert_eq!(dictRegistry.fnRequireCurrentStartReservation(&recordPrior, &recordReservation),
                Err(OwnershipRegistryError::StaleOwnership));
            assert_eq!(dictRegistry.fnRequireCurrentStartReservation(&recordSuccessor, &recordReservation), Ok(()));
            assert_eq!(dictRegistry.fnIssueStartTask(&recordPrior, &recordReservation, S_FIRST_START_LABEL),
                Err(OwnershipRegistryError::StaleOwnership));
            let resultIssue = dictRegistry.fnIssueStartTask(&recordSuccessor, &recordReservation, S_FIRST_START_LABEL);
            assert_eq!(resultIssue, if bIssuedBeforeTransfer { Err(OwnershipRegistryError::StartTaskAlreadyIssued) } else { Ok(()) });
            assert_eq!(dictRegistry.fnIssueStartTask(&recordSuccessor, &Arc::clone(&recordReservation), S_SECOND_START_LABEL),
                Err(OwnershipRegistryError::StartTaskAlreadyIssued));
            assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordSuccessor, &recordReservation, S_FIRST_CREATED_CONTAINER_ID), Ok(true));
            let recordNewer = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordSuccessor).unwrap().unwrap();
            assert_eq!(dictRegistry.fnRequireCurrentStartReservation(&recordSuccessor, &recordReservation),
                Err(OwnershipRegistryError::StaleStartReservation));
            assert_eq!(dictRegistry.fnIssueStartTask(&recordSuccessor, &recordReservation, S_SECOND_START_LABEL),
                Err(OwnershipRegistryError::StaleStartReservation));
            assert_eq!(dictRegistry.fnIssueStartTask(&recordSuccessor, &recordNewer, S_SECOND_START_LABEL), Ok(()));
        }
    }

    #[test]
    fn fnRequireTheExactNameLabelAndSessionBeforeAcknowledgingAcrossTransfer() {
        use StartRetryObservation::*;

        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "target-name", "peer-name", "lease-A", "7", "browser-A");
        let recordPeer = frecordAdoptFixture(&mut dictRegistry, "peer-name", "target-name", "peer-lease", "7", "peer-browser");
        let identityOriginal = BrowserSessionIdentity::fidentityCreateSession("browser-A".into());
        let identitySuccessor = BrowserSessionIdentity::fidentityCreateSession("browser-B".into());
        let identityMissing = BrowserSessionIdentity::fidentityCreateSession(String::new());
        let identityLease = LeaseIdentity::fidentityCreateLease("lease-A".into());
        let recordFailure = dictRegistry.foptionalrecordReserveStart(
            &recordOwner, PythonString::fsCreateFromUnicode(S_SECOND_START_LABEL)).unwrap().unwrap();
        assert_eq!(dictRegistry.fnIssueStartTask(&recordOwner, &recordFailure, "invalid"),
            Err(OwnershipRegistryError::InvalidStartReservationLabel));
        dictRegistry.fnIssueStartTask(&recordOwner, &recordFailure, S_FIRST_START_LABEL).unwrap();
        assert_eq!(dictRegistry.ftSettleFailedStart(&recordOwner, &recordFailure, &identityLease, true, true), Ok((true, false)));
        assert_eq!(dictRegistry.ftCheckPriorStartResult(&recordPeer.sName, &identityOriginal, Some(S_FIRST_START_LABEL)),
            (NoPriorFailure, false));
        assert_eq!(dictRegistry.ftCheckPriorStartResult(&recordOwner.sName, &identitySuccessor, Some(S_FIRST_START_LABEL)),
            (NoPriorFailure, false));
        assert_eq!(dictRegistry.ftCheckPriorStartResult(&recordOwner.sName, &identityMissing, Some(S_FIRST_START_LABEL)),
            (MissingSession, false));
        assert_eq!(dictRegistry.ftCheckPriorStartResult(&recordOwner.sName, &identityOriginal, Some(S_SECOND_START_LABEL)),
            (UnacknowledgedFailure, false));

        let recordNewer = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOwner).unwrap().unwrap();
        assert_eq!(dictRegistry.fnIssueStartTask(&recordOwner, &recordNewer, S_FIRST_START_LABEL),
            Err(OwnershipRegistryError::StartReservationLabelInUse));
        dictRegistry.fnIssueStartTask(&recordOwner, &recordNewer, S_SECOND_START_LABEL).unwrap();
        assert_eq!(dictRegistry.ftCheckPriorStartResult(&recordOwner.sName, &identityOriginal, Some(S_FIRST_START_LABEL)),
            (AlreadyPending { optionalsReservationLabel: Some(S_SECOND_START_LABEL.into()) }, false));
        assert_eq!(dictRegistry.ftCheckPriorStartResult(&recordOwner.sName, &identitySuccessor, Some(S_FIRST_START_LABEL)),
            (ForeignPending, false));
        let recordSuccessor = dictRegistry.frecordReplaceAdoptedOwnership(
            &recordOwner, fidentityCreateFixture("lease-B", "8", "browser-B")).unwrap();
        assert_eq!(dictRegistry.ftCheckPriorStartResult(&recordSuccessor.sName, &identitySuccessor, Some(S_SECOND_START_LABEL)),
            (AlreadyPending { optionalsReservationLabel: Some(S_SECOND_START_LABEL.into()) }, false));
        assert_eq!(dictRegistry.foptionaltReadStartResult(&recordFailure), Some((StartResultState::Failed, false)));
        assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordSuccessor, &recordNewer, S_FIRST_CREATED_CONTAINER_ID), Ok(true));
        assert_eq!(dictRegistry.ftCheckPriorStartResult(&recordSuccessor.sName, &identitySuccessor, None),
            (NoPriorFailure, false));
        assert_eq!(dictRegistry.ftCheckPriorStartResult(&recordSuccessor.sName, &identityOriginal, Some(S_FIRST_START_LABEL)),
            (NoPriorFailure, false));
        assert_eq!(dictRegistry.ftCheckPriorStartResult(&recordSuccessor.sName, &identitySuccessor, Some(S_FIRST_START_LABEL)),
            (NoPriorFailure, true));
        assert_eq!(dictRegistry.foptionaltReadStartResult(&recordFailure), None);
        assert_eq!(dictRegistry.ftCheckPriorStartResult(&recordSuccessor.sName, &identitySuccessor, Some(S_SECOND_START_LABEL)),
            (NoPriorFailure, true));
        assert_eq!(dictRegistry.foptionaltReadStartResult(&recordNewer), None);
    }

    #[test]
    fn fnAcknowledgeBeforeApplyingTheHubLimit() {
        use StartRetryObservation::{NoPriorFailure, UnacknowledgedFailure};
        for bPollFirst in [false, true] {
            let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
            let identityLease = LeaseIdentity::fidentityCreateLease("fixture-lease".into());
            for iIndex in 0..=64 {
                let recordOwner = frecordAdoptFixture(&mut dictRegistry, &format!("project-{iIndex}"),
                    &format!("opaque-{iIndex}"), "fixture-lease", "7", &format!("session-{iIndex}"));
                let recordStart = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOwner).unwrap().unwrap();
                dictRegistry.fnIssueStartTask(&recordOwner, &recordStart, &format!("{iIndex:032x}")).unwrap();
                assert_eq!(dictRegistry.ftSettleFailedStart(&recordOwner, &recordStart, &identityLease, true, true),
                    Ok((true, false)));
                if bPollFirst && iIndex == 64 {
                    let identitySession = BrowserSessionIdentity::fidentityCreateSession("session-64".into());
                    assert_eq!(dictRegistry.frecordObserveStartPoll(&recordOwner.sName, Some(&identitySession)),
                        StartPollObservation::Failed { sReservationLabel: format!("{iIndex:032x}"), bQuarantined: false, optionalsSafeError: None });
                    assert_eq!(dictRegistry.foptionaltReadStartResult(&recordStart), Some((StartResultState::Failed, false)));
                }
            }
            let sLast = ResourceName::fsCreate("project-64".into());
            let identityLast = BrowserSessionIdentity::fidentityCreateSession("session-64".into());
            assert_eq!(dictRegistry.ftCheckPriorStartResult(&sLast, &identityLast, Some(&format!("{:032x}", 64))),
                (NoPriorFailure, true));
            let sFirst = ResourceName::fsCreate("project-0".into());
            let identityFirst = BrowserSessionIdentity::fidentityCreateSession("session-0".into());
            assert_eq!(dictRegistry.ftCheckPriorStartResult(&sFirst, &identityFirst, None),
                (if bPollFirst { NoPriorFailure } else { UnacknowledgedFailure }, false));
        }
    }

    #[test]
    fn fnUseCreationOrderForTheLatestFailureEvenWhenSettlementsAreReordered() {
        use StartRetryObservation::*;
        use std::time::Duration;

        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "target-name", "opaque-id", "lease-A", "7", "browser-A");
        let identitySession = BrowserSessionIdentity::fidentityCreateSession("browser-A".into());
        let identityLease = LeaseIdentity::fidentityCreateLease("lease-A".into());
        let recordOlder = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOwner).unwrap().unwrap();
        dictRegistry.fnIssueStartTask(&recordOwner, &recordOlder, S_FIRST_START_LABEL).unwrap();
        assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordOwner, &recordOlder, S_FIRST_CREATED_CONTAINER_ID), Ok(true));
        let recordNewer = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOwner).unwrap().unwrap();
        dictRegistry.fnIssueStartTask(&recordOwner, &recordNewer, S_SECOND_START_LABEL).unwrap();
        assert_eq!(dictRegistry.ftSettleFailedStart(&recordOwner, &recordNewer, &identityLease, true, true), Ok((true, false)));
        let recordNow = Instant::now();
        for recordResult in &mut dictRegistry.listSettledStartResults {
            recordResult.recordCreated = recordNow - Duration::from_secs(2);
            recordResult.recordSettled = if recordResult.tOutcome.0 == StartResultState::Succeeded {
                recordNow
            } else {
                recordNow - Duration::from_secs(1)
            };
        }
        assert_eq!(dictRegistry.ftCheckPriorStartResult(&recordOwner.sName, &identitySession, None),
            (NoPriorFailure, false));
        assert_eq!(dictRegistry.frecordObserveStartPoll(&recordOwner.sName, Some(&identitySession)),
            StartPollObservation::SucceededCurrent {
                sReservationLabel: S_FIRST_START_LABEL.into(), optionalsContainerId: Some(S_FIRST_CREATED_CONTAINER_ID.into()),
            });
        let recordLatest = dictRegistry.listSettledStartResults.iter_mut().find(|recordResult|
            recordResult.tOutcome.0 == StartResultState::Failed).unwrap();
        recordLatest.recordCreated = recordNow - Duration::from_secs(1);
        assert_eq!(dictRegistry.ftCheckPriorStartResult(&recordOwner.sName, &identitySession, None),
            (UnacknowledgedFailure, false));
        assert_eq!(dictRegistry.frecordObserveStartPoll(&recordOwner.sName, Some(&identitySession)),
            StartPollObservation::Failed { sReservationLabel: S_SECOND_START_LABEL.into(), bQuarantined: false, optionalsSafeError: None });
        assert_eq!(dictRegistry.ftCheckPriorStartResult(&recordOwner.sName, &identitySession, Some(S_FIRST_START_LABEL)),
            (UnacknowledgedFailure, true));
        assert_eq!(dictRegistry.ftCheckPriorStartResult(&recordOwner.sName, &identitySession, Some(S_FIRST_START_LABEL)),
            (UnacknowledgedFailure, false));
        assert_eq!(dictRegistry.ftCheckPriorStartResult(&recordOwner.sName, &identitySession, Some(S_SECOND_START_LABEL)),
            (NoPriorFailure, true));
        assert_eq!(dictRegistry.frecordObserveStartPoll(&recordOwner.sName, Some(&identitySession)),
            StartPollObservation::Owned { optionalsContainerId: Some(S_FIRST_CREATED_CONTAINER_ID.into()) });
        assert!(dictRegistry.frecordReadCurrentOwner(&recordOwner).is_ok());
    }

    #[test]
    fn fnKeepUnboundIssuanceFromAttributingAnOutcomeToAPeer() {
        use StartRetryObservation::*;

        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "legacy", "opaque-id", "lease-A", "7", "");
        let identitySession = BrowserSessionIdentity::fidentityCreateSession("browser-A".into());
        let identityEmpty = BrowserSessionIdentity::fidentityCreateSession(String::new());
        let identityLease = LeaseIdentity::fidentityCreateLease("lease-A".into());
        let recordStart = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOwner).unwrap().unwrap();
        assert_eq!(dictRegistry.fnIssueStartTaskForInitiator(
            &recordOwner, &recordStart, S_FIRST_START_LABEL, Some(&identityEmpty)),
            Err(OwnershipRegistryError::ForeignStartSession));
        dictRegistry.fnIssueStartTask(&recordOwner, &recordStart, S_FIRST_START_LABEL).unwrap();
        assert_eq!(dictRegistry.ftCheckPriorStartResult(&recordOwner.sName, &identitySession, Some(S_FIRST_START_LABEL)),
            (AlreadyPending { optionalsReservationLabel: Some(S_FIRST_START_LABEL.into()) }, false));
        assert_eq!(dictRegistry.ftSettleFailedStart(&recordOwner, &recordStart, &identityLease, true, true), Ok((true, false)));
        assert_eq!(dictRegistry.ftCheckPriorStartResult(&recordOwner.sName, &identitySession, Some(S_FIRST_START_LABEL)),
            (NoPriorFailure, false));
        let recordBound = dictRegistry.frecordReplaceAdoptedOwnership(
            &recordOwner, fidentityCreateFixture("lease-B", "8", "browser-A")).unwrap();
        assert_eq!(dictRegistry.ftCheckPriorStartResult(&recordBound.sName, &identitySession, None),
            (UnacknowledgedFailure, false));
        assert_eq!(dictRegistry.ftCheckPriorStartResult(&recordBound.sName, &identitySession, Some(S_FIRST_START_LABEL)),
            (NoPriorFailure, true));
    }

    #[test]
    fn fnForgetDroppedCancelWaitersAndRetainOnlyTheLastPollOfEach() {
        use std::future::Future;
        use std::task::Context;

        let recordObservation = StartCancelObservation::default();
        let mut recordContext = Context::from_waker(Waker::noop());
        for _ in 0..16 {
            let mut futureWait = Box::pin(recordObservation.fnAwaitSettlement());
            for _ in 0..3 {
                assert!(futureWait.as_mut().poll(&mut recordContext).is_pending());
                let lockState = recordObservation.flockBorrowState();
                assert_eq!(lockState.listWaiters.len(), 1);
                assert!(lockState.listWaiters[0].upgrade().is_some());
            }
            drop(futureWait);
            assert!(recordObservation.flockBorrowState().listWaiters[0].upgrade().is_none());
        }
        recordObservation.fnPublishOutcome((StartResultState::Succeeded, false), true);
        assert!(recordObservation.flockBorrowState().listWaiters.is_empty());
        let mut futureLate = Box::pin(recordObservation.fnAwaitSettlement());
        assert!(futureLate.as_mut().poll(&mut recordContext).is_ready());
    }

    #[test]
    fn fnReportAStaleStartAcrossTransferWithoutChangingTheLiveAttempt() {
        use StartPollObservation::*;

        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordPrior = frecordAdoptFixture(&mut dictRegistry, "first", "opaque-a", "lease-A", "7", "browser-A");
        let recordStart = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordPrior).unwrap().unwrap();
        dictRegistry.fnIssueStartTask(&recordPrior, &recordStart, S_FIRST_START_LABEL).unwrap();
        let recordWait = dictRegistry.frecordCaptureStartCancelObservation(&recordPrior, &recordStart).unwrap();
        let recordProgress = recordStart.recordCreated + Duration::from_secs(150);
        *recordStart.lockHeartbeat.lock().unwrap() = (StartProgress::Creating, recordProgress);
        let recordBoundary = recordProgress + Duration::from_secs(120);
        let identityPrior = BrowserSessionIdentity::fidentityCreateSession("browser-A".into());
        let identityNext = BrowserSessionIdentity::fidentityCreateSession("browser-B".into());
        let recordStale = Pending { optionalsReservationLabel: Some(S_FIRST_START_LABEL.into()), bHeartbeatStale: true };
        assert_eq!(dictRegistry.frecordObserveStartPollAt(&recordPrior.sName, Some(&identityPrior),
            recordBoundary - Duration::from_nanos(1)),
            Pending { optionalsReservationLabel: Some(S_FIRST_START_LABEL.into()), bHeartbeatStale: false });
        assert_eq!(dictRegistry.frecordObserveStartPollAt(&recordPrior.sName, Some(&identityPrior), recordBoundary), recordStale);
        assert_eq!(dictRegistry.frecordObserveStartPollAt(&recordPrior.sName, Some(&identityNext), recordBoundary), Denied);
        let recordSuccessor = dictRegistry.frecordReplaceAdoptedOwnership(
            &recordPrior, fidentityCreateFixture("lease-B", "8", "browser-B")).unwrap();
        assert_eq!(recordStart.ftReadHeartbeat(), (StartProgress::Creating, recordProgress));
        assert_eq!(dictRegistry.frecordObserveStartPollAt(&recordPrior.sName, Some(&identityNext), recordBoundary), recordStale);
        assert_eq!(dictRegistry.frecordObserveStartPollAt(&recordPrior.sName, Some(&identityPrior), recordBoundary), Denied);
        assert_eq!(dictRegistry.fnRequireCurrentStartReservation(&recordSuccessor, &recordStart), Ok(()));
        assert_eq!(recordWait.frecordReadOutcome(), StartCancelOutcome::default());
    }

    #[test]
    fn fnKeepHeartbeatProgressWithTheExactStartAcrossNameReuse() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateWithStartTimings(900.0, 1800.0, 0.25);
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "first", "opaque-a", "lease-A", "7", "browser-A");
        let identityReader = BrowserSessionIdentity::fidentityCreateSession("browser-A".into());
        let recordFirst = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOwner).unwrap().unwrap();
        dictRegistry.fnIssueStartTask(&recordOwner, &recordFirst, S_FIRST_START_LABEL).unwrap();
        assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordOwner, &recordFirst, S_FIRST_CREATED_CONTAINER_ID), Ok(true));
        let recordNext = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOwner).unwrap().unwrap();
        dictRegistry.fnIssueStartTask(&recordOwner, &recordNext, S_SECOND_START_LABEL).unwrap();
        dictRegistry.listSettledStartResults[0].recordCreated = recordNext.recordCreated - Duration::from_nanos(1);
        let recordBefore = Instant::now();
        *recordNext.lockHeartbeat.lock().unwrap() = (StartProgress::Creating, recordBefore - Duration::from_secs(1));
        recordNext.fnRecordStartProgress(StartProgress::ContainerIdAmended);
        let (recordPhase, recordProgress) = recordNext.ftReadHeartbeat();
        assert_eq!(recordPhase, StartProgress::ContainerIdAmended);
        assert!((recordBefore..=Instant::now()).contains(&recordProgress));
        recordFirst.fnRecordStartProgress(StartProgress::Started);
        recordNext.fnRecordStartProgress(StartProgress::ContainerIdAmended);
        recordNext.fnRecordStartProgress(StartProgress::Creating);
        assert_eq!(recordNext.ftReadHeartbeat(), (StartProgress::ContainerIdAmended, recordProgress));
        for (iMillis, bHeartbeatStale) in [(249, false), (250, true)] {
            let recordNow = recordProgress + Duration::from_millis(iMillis);
            assert_eq!(dictRegistry.frecordObserveStartPollAt(&recordOwner.sName, Some(&identityReader), recordNow),
                StartPollObservation::Pending { optionalsReservationLabel: Some(S_SECOND_START_LABEL.into()), bHeartbeatStale });
        }
    }

    #[test]
    fn fnObservePendingStartByNameForItsInitiatorAndCurrentOwner() {
        use StartPollObservation::*;

        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "target-name", "peer-name", "lease-A", "7", "browser-A");
        let recordPeer = frecordAdoptFixture(&mut dictRegistry, "peer-name", "target-name", "lease-B", "8", "browser-B");
        let identityOwner = BrowserSessionIdentity::fidentityCreateSession("browser-A".into());
        let identityPeer = BrowserSessionIdentity::fidentityCreateSession("browser-B".into());
        let identityInitiator = BrowserSessionIdentity::fidentityCreateSession("browser-C".into());
        let identityEmpty = BrowserSessionIdentity::fidentityCreateSession(String::new());
        let recordStart = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOwner).unwrap().unwrap();
        assert_eq!(dictRegistry.frecordObserveStartPoll(&recordOwner.sName, Some(&identityOwner)),
            Pending { optionalsReservationLabel: None, bHeartbeatStale: false });
        dictRegistry.fnIssueStartTask(&recordOwner, &recordStart, S_FIRST_START_LABEL).unwrap();
        dictRegistry.frecordReadCurrentOwnerMut(&recordOwner).unwrap().optionalrecordStartReservation.as_mut()
            .unwrap().identityInitiatingSession = identityInitiator.clone();

        for identityReader in [&identityOwner, &identityInitiator, &identityInitiator] {
            assert_eq!(dictRegistry.frecordObserveStartPoll(&recordOwner.sName, Some(identityReader)),
                Pending { optionalsReservationLabel: Some(S_FIRST_START_LABEL.into()), bHeartbeatStale: false });
        }
        assert_eq!(dictRegistry.frecordObserveStartPoll(&recordOwner.sName, None), UnknownSession);
        assert_eq!(dictRegistry.frecordObserveStartPoll(&recordOwner.sName, Some(&identityEmpty)), UnknownSession);
        assert_eq!(dictRegistry.frecordObserveStartPoll(&recordOwner.sName, Some(&identityPeer)), Denied);
        assert_eq!(dictRegistry.frecordObserveStartPoll(&recordPeer.sName, Some(&identityPeer)), Owned { optionalsContainerId: None });
        assert_eq!(dictRegistry.frecordObserveStartPoll(&recordPeer.sName, Some(&identityOwner)), MissingResult);
        assert_eq!(dictRegistry.fnRequireCurrentStartReservation(&recordOwner, &recordStart), Ok(()));
    }

    #[test]
    fn fnObserveSuccessfulStartForTheCurrentBindingOrReleasedInitiator() {
        use StartPollObservation::*;

        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "target-name", "opaque-id", "lease-A", "7", "browser-A");
        let identityOriginal = BrowserSessionIdentity::fidentityCreateSession("browser-A".into());
        let identitySuccessor = BrowserSessionIdentity::fidentityCreateSession("browser-B".into());
        let recordStart = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOwner).unwrap().unwrap();
        dictRegistry.fnIssueStartTask(&recordOwner, &recordStart, S_FIRST_START_LABEL).unwrap();
        assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordOwner, &recordStart, S_FIRST_CREATED_CONTAINER_ID), Ok(true));
        let recordCurrent = SucceededCurrent {
            sReservationLabel: S_FIRST_START_LABEL.into(), optionalsContainerId: Some(S_FIRST_CREATED_CONTAINER_ID.into()),
        };

        assert_eq!(dictRegistry.frecordObserveStartPoll(&recordOwner.sName, Some(&identityOriginal)), recordCurrent);
        assert_eq!(dictRegistry.frecordObserveStartPoll(&recordOwner.sName, Some(&identitySuccessor)), Denied);
        let recordTransferred = dictRegistry.frecordReplaceAdoptedOwnership(
            &recordOwner, fidentityCreateFixture("lease-B", "8", "browser-B")).unwrap();
        assert_eq!(dictRegistry.frecordObserveStartPoll(&recordTransferred.sName, Some(&identityOriginal)), Denied);
        assert_eq!(dictRegistry.frecordObserveStartPoll(&recordTransferred.sName, Some(&identitySuccessor)), recordCurrent);
        // Seed the legacy empty binding directly in the registry fixture.
        dictRegistry.frecordReadCurrentOwnerMut(&recordTransferred).unwrap().identityOwnership =
            Arc::new(fidentityCreateFixture("lease-unbound", "9", ""));
        for identityReader in [&identityOriginal, &identitySuccessor] {
            assert_eq!(dictRegistry.frecordObserveStartPoll(&recordTransferred.sName, Some(identityReader)), recordCurrent);
        }
        drop(dictRegistry.dictOwners.remove(&recordTransferred.sName).unwrap());
        assert_eq!(dictRegistry.frecordObserveStartPoll(&recordTransferred.sName, Some(&identitySuccessor)),
            SucceededReleased { sReservationLabel: S_FIRST_START_LABEL.into(), sCreatedContainerId: S_FIRST_CREATED_CONTAINER_ID.into() });
        assert_eq!(dictRegistry.frecordObserveStartPoll(&recordTransferred.sName, Some(&identityOriginal)), Denied);

        let recordReplacement = frecordAdoptFixture(&mut dictRegistry, "target-name", "replacement-id", "lease-C", "10", "browser-A");
        assert_eq!(dictRegistry.frecordObserveStartPoll(&recordReplacement.sName, Some(&identitySuccessor)), Denied);
        assert_eq!(dictRegistry.frecordObserveStartPoll(&recordReplacement.sName, Some(&identityOriginal)),
            SucceededCurrent { sReservationLabel: S_FIRST_START_LABEL.into(), optionalsContainerId: None });
    }

    #[test]
    fn fnObservePendingAndFailedStartsAfterEntitlementRebinds() {
        use StartPollObservation::*;

        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "target-name", "opaque-id", "lease-A", "7", "browser-A");
        let identityOriginal = BrowserSessionIdentity::fidentityCreateSession("browser-A".into());
        let identitySuccessor = BrowserSessionIdentity::fidentityCreateSession("browser-B".into());
        let identityNext = BrowserSessionIdentity::fidentityCreateSession("browser-C".into());
        let identityLease = LeaseIdentity::fidentityCreateLease("lease-B".into());
        let recordStart = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOwner).unwrap().unwrap();
        dictRegistry.fnIssueStartTask(&recordOwner, &recordStart, S_FIRST_START_LABEL).unwrap();
        let recordSuccessor = dictRegistry.frecordReplaceAdoptedOwnership(
            &recordOwner, fidentityCreateFixture("lease-B", "8", "browser-B")).unwrap();
        assert_eq!(dictRegistry.frecordObserveStartPoll(&recordOwner.sName, Some(&identityOriginal)), Denied);
        assert_eq!(dictRegistry.frecordObserveStartPoll(&recordOwner.sName, Some(&identitySuccessor)),
            Pending { optionalsReservationLabel: Some(S_FIRST_START_LABEL.into()), bHeartbeatStale: false });
        assert_eq!(dictRegistry.ftSettleFailedStartWithExplanation(&recordSuccessor, &recordStart, &identityLease,
            true, true, Some("original launch failed".into())), Ok((true, false)));
        let recordNext = dictRegistry.frecordReplaceAdoptedOwnership(
            &recordSuccessor, fidentityCreateFixture("lease-C", "9", "browser-C")).unwrap();
        let recordFailed = Failed { sReservationLabel: S_FIRST_START_LABEL.into(), bQuarantined: false,
            optionalsSafeError: Some("original launch failed".into()) };
        for identityFormer in [&identityOriginal, &identitySuccessor] {
            assert_eq!(dictRegistry.frecordObserveStartPoll(&recordNext.sName, Some(identityFormer)), Denied);
        }
        assert_eq!(dictRegistry.frecordObserveStartPoll(&recordNext.sName, Some(&identityNext)), recordFailed);
        drop(dictRegistry.dictOwners.remove(&recordNext.sName).unwrap());
        assert_eq!(dictRegistry.frecordObserveStartPoll(&recordNext.sName, Some(&identityNext)), recordFailed);
        let recordIndependent = frecordAdoptFixture(&mut dictRegistry, "target-name", "independent-id", "new-lease", "10", "browser-A");
        assert_eq!(dictRegistry.frecordObserveStartPoll(&recordIndependent.sName, Some(&identityOriginal)), Denied);
        assert_eq!(dictRegistry.frecordObserveStartPoll(&recordIndependent.sName, Some(&identityNext)), recordFailed);
        let recordLater = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordIndependent).unwrap().unwrap();
        dictRegistry.fnIssueStartTask(&recordIndependent, &recordLater, S_SECOND_START_LABEL).unwrap();
        let identityIndependent = LeaseIdentity::fidentityCreateLease("new-lease".into());
        assert_eq!(dictRegistry.ftSettleFailedStartWithExplanation(&recordIndependent, &recordLater, &identityIndependent,
            true, true, Some("replacement launch failed".into())), Ok((true, false)));
        let recordUnrelated = frecordAdoptFixture(&mut dictRegistry, "other-name", "other-id", "other-lease", "1", "browser-D");
        let recordOtherStart = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordUnrelated).unwrap().unwrap();
        dictRegistry.fnIssueStartTask(&recordUnrelated, &recordOtherStart, "33333333333333333333333333333333").unwrap();
        let identityOther = LeaseIdentity::fidentityCreateLease("other-lease".into());
        assert_eq!(dictRegistry.ftSettleFailedStartWithExplanation(&recordUnrelated, &recordOtherStart, &identityOther,
            true, true, Some("unrelated launch failed".into())), Ok((true, false)));
        assert_eq!(dictRegistry.frecordObserveStartPoll(&recordIndependent.sName, Some(&identityNext)), Denied);
        assert_eq!(dictRegistry.frecordObserveStartPoll(&recordIndependent.sName, Some(&identityOriginal)), Failed {
            sReservationLabel: S_SECOND_START_LABEL.into(), bQuarantined: false,
            optionalsSafeError: Some("replacement launch failed".into()),
        });
    }

    #[test]
    fn fnObserveTheLatestStartByCreationAndFirstInsertionOnTies() {
        use StartPollObservation::*;
        use std::time::Duration;

        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        dictRegistry.iNextStartCreationOrder = 7;
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "target-name", "opaque-id", "lease-A", "7", "browser-A");
        let identityOwner = BrowserSessionIdentity::fidentityCreateSession("browser-A".into());
        let recordEarlier = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOwner).unwrap().unwrap();
        dictRegistry.fnIssueStartTask(&recordOwner, &recordEarlier, S_FIRST_START_LABEL).unwrap();
        assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordOwner, &recordEarlier, S_FIRST_CREATED_CONTAINER_ID), Ok(true));
        let recordLater = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOwner).unwrap().unwrap();
        dictRegistry.fnIssueStartTask(&recordOwner, &recordLater, S_SECOND_START_LABEL).unwrap();
        assert_eq!(dictRegistry.listSettledStartResults.len(), 1);
        dictRegistry.listSettledStartResults[0].recordCreated = recordLater.recordCreated;
        assert_eq!(dictRegistry.frecordObserveStartPoll(&recordOwner.sName, Some(&identityOwner)),
            SucceededCurrent {
                sReservationLabel: S_FIRST_START_LABEL.into(), optionalsContainerId: Some(S_FIRST_CREATED_CONTAINER_ID.into()),
            });
        dictRegistry.listSettledStartResults[0].recordCreated = recordLater.recordCreated - Duration::from_nanos(1);
        let recordLongAfterCreation = recordLater.recordCreated + Duration::from_secs(3600);
        assert_eq!(dictRegistry.frecordObserveStartPoll(&recordOwner.sName, Some(&identityOwner)),
            Pending { optionalsReservationLabel: Some(S_SECOND_START_LABEL.into()), bHeartbeatStale: false });
        assert_eq!(dictRegistry.frecordObserveStartPollAt(&recordOwner.sName, Some(&identityOwner), recordLongAfterCreation),
            Pending { optionalsReservationLabel: Some(S_SECOND_START_LABEL.into()), bHeartbeatStale: true });
    }

    #[test]
    fn fnSelectTheEarlierInsertionWhenBothSettledStartsHaveEqualTimestamps() {
        use StartPollObservation::*;

        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "target-name", "opaque-id", "lease-A", "7", "browser-A");
        let identityOwner = BrowserSessionIdentity::fidentityCreateSession("browser-A".into());
        for (sLabel, sCreatedContainerId) in [(S_FIRST_START_LABEL, S_FIRST_CREATED_CONTAINER_ID),
            (S_SECOND_START_LABEL, S_SECOND_CREATED_CONTAINER_ID)]
        {
            let recordStart = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOwner).unwrap().unwrap();
            dictRegistry.fnIssueStartTask(&recordOwner, &recordStart, sLabel).unwrap();
            assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordOwner, &recordStart, sCreatedContainerId), Ok(true));
        }
        assert_eq!(dictRegistry.listSettledStartResults.len(), 2);
        let recordNow = Instant::now();
        dictRegistry.listSettledStartResults[0].recordCreated = recordNow - std::time::Duration::from_secs(1);
        dictRegistry.listSettledStartResults[1].recordCreated = recordNow;
        assert_eq!(dictRegistry.frecordObserveStartPoll(&recordOwner.sName, Some(&identityOwner)),
            SucceededCurrent {
                sReservationLabel: S_SECOND_START_LABEL.into(), optionalsContainerId: Some(S_SECOND_CREATED_CONTAINER_ID.into()),
            });
        for recordResult in &mut dictRegistry.listSettledStartResults {
            recordResult.recordCreated = recordNow;
            recordResult.recordSettled = recordNow;
        }
        assert_eq!(dictRegistry.frecordObserveStartPoll(&recordOwner.sName, Some(&identityOwner)),
            SucceededCurrent {
                sReservationLabel: S_FIRST_START_LABEL.into(), optionalsContainerId: Some(S_SECOND_CREATED_CONTAINER_ID.into()),
            });
        drop(dictRegistry.dictOwners.remove(&recordOwner.sName).unwrap());
        assert_eq!(dictRegistry.frecordObserveStartPoll(&recordOwner.sName, Some(&identityOwner)),
            SucceededReleased { sReservationLabel: S_FIRST_START_LABEL.into(), sCreatedContainerId: S_FIRST_CREATED_CONTAINER_ID.into() });
    }

    #[test]
    fn fnObserveExpiryFromSettlementAndKeepTheCurrentOwnerAfterward() {
        use StartPollObservation::*;
        use std::time::Duration;

        for bQuarantined in [false, true] {
            let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateWithStartResultLifetimes(5.0, 10.0);
            let recordOwner = frecordAdoptFixture(&mut dictRegistry, "target-name", "opaque-id", "lease-A", "7", "browser-A");
            let identityOwner = BrowserSessionIdentity::fidentityCreateSession("browser-A".into());
            let identityPeer = BrowserSessionIdentity::fidentityCreateSession("browser-B".into());
            let identityLease = LeaseIdentity::fidentityCreateLease("lease-A".into());
            let recordStart = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOwner).unwrap().unwrap();
            dictRegistry.fnIssueStartTask(&recordOwner, &recordStart, S_FIRST_START_LABEL).unwrap();
            let (recordExpected, iWindowSeconds, optionalsContainerId) = if bQuarantined {
                assert_eq!(dictRegistry.ftSettleFailedStart(&recordOwner, &recordStart, &identityLease, true, false), Ok((true, false)));
                (Failed { sReservationLabel: S_FIRST_START_LABEL.into(), bQuarantined: true, optionalsSafeError: None }, 10, None)
            } else {
                assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordOwner, &recordStart, S_FIRST_CREATED_CONTAINER_ID), Ok(true));
                (SucceededCurrent {
                    sReservationLabel: S_FIRST_START_LABEL.into(), optionalsContainerId: Some(S_FIRST_CREATED_CONTAINER_ID.into()),
                }, 5, Some(S_FIRST_CREATED_CONTAINER_ID.into()))
            };
            let recordResult = &mut dictRegistry.listSettledStartResults[0];
            recordResult.recordSettled += Duration::from_secs(60);
            let recordSettled = recordResult.recordSettled;
            let recordExpiry = recordSettled + Duration::from_secs(iWindowSeconds);
            let recordBefore = recordExpiry - Duration::from_millis(1);
            assert_eq!(dictRegistry.frecordObserveStartPollAt(&recordOwner.sName, Some(&identityOwner), recordBefore), recordExpected);
            assert_eq!(dictRegistry.frecordObserveStartPollAt(&recordOwner.sName, Some(&identityPeer), recordBefore), Denied);
            assert_eq!(dictRegistry.frecordObserveStartPollAt(&recordOwner.sName, None, recordExpiry), UnknownSession);
            assert_eq!(dictRegistry.listSettledStartResults.len(), 1);
            assert_eq!(dictRegistry.frecordObserveStartPollAt(&recordOwner.sName, Some(&identityPeer), recordExpiry), MissingResult);
            assert_eq!(dictRegistry.frecordObserveStartPollAt(&recordOwner.sName, Some(&identityOwner), recordExpiry),
                Owned { optionalsContainerId });
            assert_eq!(dictRegistry.fbReadPoisonPresence(&recordOwner), Ok(bQuarantined));
            if !bQuarantined {
                drop(dictRegistry.dictOwners.remove(&recordOwner.sName).unwrap());
                assert_eq!(dictRegistry.frecordObserveStartPollAt(&recordOwner.sName, Some(&identityOwner), recordExpiry),
                    MissingResult);
            }
        }
    }

    fn ftAdoptStartFixture(
        dictRegistry: &mut RuntimeOwnershipRegistry, identityPriorLease: LeaseIdentity, sLease: &str, sBrowser: &str,
    ) -> (OwnershipSnapshot, Arc<StartReservation>) {
        let identityOwnership = OwnershipIdentity::fidentityRecordOwnership(
            identityPriorLease, LeaseIdentity::fidentityCreateLease(sLease.into()),
            LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal("7").unwrap()),
            BrowserSessionIdentity::fidentityCreateSession(sBrowser.into()),
        );
        dictRegistry.ftRecordAdoptedStart(ResourceName::fsCreate("first".into()),
            ResourceId::fidentityCreateId("opaque-a".into()), identityOwnership,
            PythonString::fsCreateFromUnicode("fixture-start")).unwrap()
    }

    #[test]
    fn fnAllowFailedStartReleaseOnlyWithFreshAdoptionAndNoPriorLease() {
        let identityLease = LeaseIdentity::fidentityCreateLease("lease-A".into());
        for (sPriorLease, bMayRelease) in [(vaibify_domain::ownershipIdentity::S_NO_PRIOR_OWNER, true), ("lease-existing", false)] {
            let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
            let (recordOwner, recordFresh) = ftAdoptStartFixture(
                &mut dictRegistry, LeaseIdentity::fidentityCreateLease(sPriorLease.into()), "lease-A", "browser-A");
            assert_eq!(dictRegistry.ftSettleFailedStart(&recordOwner, &recordFresh, &identityLease, true, true),
                Ok((true, bMayRelease)));
            let recordNext = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOwner).unwrap().unwrap();
            assert_eq!(dictRegistry.ftSettleFailedStart(&recordOwner, &recordFresh, &identityLease, true, true),
                Ok((false, false)));
            assert_eq!(dictRegistry.ftSettleFailedStart(&recordOwner, &recordNext, &identityLease, true, true),
                Ok((true, false)));
        }
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordExisting = frecordAdoptFixture(&mut dictRegistry, "first", "opaque-a", "lease-A", "7", "browser-A");
        let recordAttached = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordExisting).unwrap().unwrap();
        assert!(matches!(dictRegistry.ftRecordAdoptedStart(recordExisting.sName.clone(),
            recordExisting.identityResource.as_ref().clone(), recordExisting.identityOwnership.as_ref().clone(),
            PythonString::fsCreateFromUnicode("duplicate-start")),
            Err(OwnershipRegistryError::AlreadyOwned)));
        assert_eq!(dictRegistry.ftSettleFailedStart(&recordExisting, &recordAttached, &identityLease, true, true),
            Ok((true, false)));
    }

    #[test]
    fn fnFailClosedOnUnsettledPoisonedOrForeignLeaseFailedStarts() {
        for (bPhysical, bJournal, bPoisoned, sLease, optionalsExpectedPoison) in [
            (false, true, false, "lease-A", Some("fixture-start")),
            (true, false, false, "lease-A", Some("fixture-start")),
            (true, true, true, "lease-A", Some("held")),
            (true, true, false, "foreign-lease", None),
            (true, true, false, "", None),
        ] {
            let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
            let (recordOwner, recordReservation) = ftAdoptStartFixture(
                &mut dictRegistry, LeaseIdentity::fidentityCreateLease(vaibify_domain::ownershipIdentity::S_NO_PRIOR_OWNER.into()), "lease-A", "browser-A");
            if bPoisoned {
                dictRegistry.fnRecordPoison(&recordOwner, PythonString::fsCreateFromUnicode("held")).unwrap();
            }
            assert_eq!(dictRegistry.ftSettleFailedStart(&recordOwner, &recordReservation,
                &LeaseIdentity::fidentityCreateLease(sLease.into()), bPhysical, bJournal), Ok((true, false)));
            let recordCurrent = dictRegistry.frecordReadCurrentOwner(&recordOwner).unwrap();
            assert!(recordCurrent.optionalrecordStartReservation.is_none());
            assert_eq!(recordCurrent.optionalsPoison,
                optionalsExpectedPoison.map(PythonString::fsCreateFromUnicode));
        }
    }

    #[test]
    fn fnFenceOnlyPipelineFramesAndKeepNewerReservationsDuringFailedStartSettlement() {
        for (bPhysical, bJournal, bNewer, bPoison) in [
            (false, false, false, true), (true, false, false, true), (true, true, false, false),
            (false, false, true, true), (true, false, true, false), (true, true, true, false),
        ] {
            let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
            let recordOwner = frecordAdoptFixture(&mut dictRegistry, "first", "opaque-a", "lease-A", "7", "browser-A");
            let sOperationId = PythonString::fsCreateFromUnicode("failed-start");
            let recordFailed = dictRegistry.foptionalrecordReserveStart(&recordOwner, sOperationId.clone()).unwrap().unwrap();
            let optionalrecordNewer = if bNewer {
                dictRegistry.frecordReadCurrentOwnerMut(&recordOwner).unwrap().optionalrecordStartReservation = None;
                dictRegistry.foptionalrecordReserveStart(&recordOwner, PythonString::fsCreateFromUnicode("newer-start")).unwrap()
            } else { None };
            assert_eq!(optionalrecordNewer.is_some(), bNewer);
            let recordPipeline = frecordOpenFixture(&mut dictRegistry, &recordOwner, BrowserLane::Pipeline).unwrap();
            let recordTerminal = frecordOpenFixture(&mut dictRegistry, &recordOwner, BrowserLane::Terminal).unwrap();
            let identityBrowser = BrowserSessionIdentity::fidentityCreateSession("browser-A".into());
            let identityLease = LeaseIdentity::fidentityCreateLease("lease-A".into());
            let recordBefore = dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap();
            assert!(dictRegistry.fbAllowBrowserFrame(&recordPipeline, &identityBrowser));
            assert!(dictRegistry.fbAllowBrowserFrame(&recordTerminal, &identityBrowser));

            assert_eq!(dictRegistry.ftSettleFailedStart(&recordOwner, &recordFailed, &identityLease, bPhysical, bJournal),
                Ok((!bNewer, false)));
            let recordCurrent = dictRegistry.frecordReadCurrentOwner(&recordOwner).unwrap();
            assert_eq!(recordCurrent.optionalsPoison, bPoison.then_some(sOperationId));
            if let Some(recordNewer) = optionalrecordNewer {
                assert!(recordCurrent.fbMatchesStartReservation(&recordNewer));
            } else {
                assert!(recordCurrent.optionalrecordStartReservation.is_none());
            }
            assert_eq!(dictRegistry.fbAllowBrowserFrame(&recordPipeline, &identityBrowser), !bPoison);
            assert!(dictRegistry.fbAllowBrowserFrame(&recordTerminal, &identityBrowser));
            assert_eq!(dictRegistry.frecordReadBrowserActivity(&recordOwner), Ok(recordBefore));
        }
    }

    #[test]
    fn fnRefuseFailedStartHandlesFromOtherResourcesAndRegistries() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "first", "opaque-a", "lease-A", "7", "browser-A");
        let recordOwnReservation = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOwner).unwrap().unwrap();
        let recordOther = frecordAdoptFixture(&mut dictRegistry, "second", "opaque-a", "lease-B", "8", "browser-B");
        let recordOtherReservation = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordOther).unwrap().unwrap();
        let mut dictForeign = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordForeign = frecordAdoptFixture(&mut dictForeign, "first", "opaque-a", "lease-A", "7", "browser-A");
        let recordForeignReservation = foptionalrecordReserveFixtureStart(&mut dictForeign, &recordForeign).unwrap().unwrap();
        let identityLease = LeaseIdentity::fidentityCreateLease("lease-A".into());

        for recordReservation in [recordOtherReservation, recordForeignReservation] {
            assert_eq!(dictRegistry.ftSettleFailedStart(&recordOwner, &recordReservation, &identityLease, false, false),
                Ok((false, false)));
            let recordCurrent = dictRegistry.frecordReadCurrentOwner(&recordOwner).unwrap();
            assert!(recordCurrent.optionalsPoison.is_none());
            assert!(recordCurrent.fbMatchesStartReservation(&recordOwnReservation));
        }
    }

    #[test]
    fn fnApplyLatePhysicalUncertaintyToTheCurrentOwnerAfterTransfer() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordPrior = frecordAdoptFixture(&mut dictRegistry, "first", "opaque-a", "lease-A", "7", "browser-A");
        let recordFailed = foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordPrior).unwrap().unwrap();
        let recordSuccessor = dictRegistry.frecordReplaceAdoptedOwnership(
            &recordPrior, fidentityCreateFixture("lease-B", "8", "browser-B")).unwrap();
        assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordSuccessor, &recordFailed, S_FIRST_CREATED_CONTAINER_ID), Ok(true));
        let recordNewer = dictRegistry.foptionalrecordReserveStart(
            &recordSuccessor, PythonString::fsCreateFromUnicode("successor-start")).unwrap().unwrap();
        let identityPriorLease = LeaseIdentity::fidentityCreateLease("lease-A".into());
        let identityCurrentLease = LeaseIdentity::fidentityCreateLease("lease-B".into());
        assert_eq!(dictRegistry.ftSettleFailedStart(&recordPrior, &recordFailed, &identityPriorLease, false, false),
            Err(OwnershipRegistryError::StaleOwnership));
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordSuccessor), Ok(false));
        assert_eq!(dictRegistry.ftSettleFailedStart(&recordSuccessor, &recordFailed, &identityCurrentLease, false, false),
            Ok((false, false)));
        let recordCurrent = dictRegistry.frecordReadCurrentOwner(&recordSuccessor).unwrap();
        assert_eq!(recordCurrent.optionalsPoison, Some(PythonString::fsCreateFromUnicode("fixture-start")));
        assert!(recordCurrent.fbMatchesStartReservation(&recordNewer));
    }

    #[test]
    fn fnClearTransferredFailedStartWithoutAllowingReleaseOfTheSuccessor() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let (recordPrior, recordReservation) = ftAdoptStartFixture(
            &mut dictRegistry, LeaseIdentity::fidentityCreateLease(vaibify_domain::ownershipIdentity::S_NO_PRIOR_OWNER.into()), "lease-A", "browser-A");
        let recordSuccessor = dictRegistry.frecordReplaceAdoptedOwnership(
            &recordPrior, fidentityCreateFixture("lease-B", "8", "browser-B")).unwrap();
        let identityPriorLease = LeaseIdentity::fidentityCreateLease("lease-A".into());
        let identityCurrentLease = LeaseIdentity::fidentityCreateLease("lease-B".into());
        assert_eq!(dictRegistry.ftSettleFailedStart(&recordPrior, &recordReservation, &identityPriorLease, true, true),
            Err(OwnershipRegistryError::StaleOwnership));
        assert!(foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordSuccessor).unwrap().is_none());
        assert_eq!(dictRegistry.ftSettleFailedStart(&recordSuccessor, &recordReservation, &identityCurrentLease, true, true),
            Ok((true, false)));
        assert!(foptionalrecordReserveFixtureStart(&mut dictRegistry, &recordSuccessor).unwrap().is_some());
    }

    #[test]
    fn fnRefuseFailedStartReleaseAfterAnExactValueOwnershipReplacement() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let (recordPrior, recordReservation) = ftAdoptStartFixture(
            &mut dictRegistry, LeaseIdentity::fidentityCreateLease(vaibify_domain::ownershipIdentity::S_NO_PRIOR_OWNER.into()),
            "lease-A", "browser-A");
        let recordSuccessor = dictRegistry.frecordReplaceAdoptedOwnership(
            &recordPrior, recordPrior.identityOwnership.as_ref().clone()).unwrap();
        assert!(recordPrior.identityOwnership.fbOwnershipIdentityStillHolds(Some(recordSuccessor.identityOwnership.as_ref())));
        assert!(!Arc::ptr_eq(&recordPrior.identityOwnership, &recordSuccessor.identityOwnership));
        let identityLease = LeaseIdentity::fidentityCreateLease("lease-A".into());
        assert_eq!(dictRegistry.fbReleaseWouldBePermitted(&recordSuccessor,
            &BrowserSessionIdentity::fidentityCreateSession("browser-A".into()), &identityLease), Ok(true));
        assert_eq!(dictRegistry.ftSettleFailedStart(&recordSuccessor, &recordReservation, &identityLease, true, true),
            Ok((true, false)));
    }

    #[test]
    fn fnAllowAnUnboundFailedStartOnlyWithANonemptyCurrentLease() {
        for (sLease, bMayRelease) in [("lease-A", true), ("", false)] {
            let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
            let (recordOwner, recordReservation) = ftAdoptStartFixture(
                &mut dictRegistry, LeaseIdentity::fidentityCreateLease(vaibify_domain::ownershipIdentity::S_NO_PRIOR_OWNER.into()),
                sLease, "");
            let identityLease = LeaseIdentity::fidentityCreateLease(sLease.into());
            assert_eq!(dictRegistry.ftSettleFailedStart(&recordOwner, &recordReservation, &identityLease, true, true),
                Ok((true, bMayRelease)));
        }
    }

    #[test]
    fn fnScopeLiveTerminalIdsByHubAndResourceName() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let mut dictOtherHub = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let sFirst = ResourceName::fsCreate("alpha-name".into());
        let sSecond = ResourceName::fsCreate("opaque-id".into());
        let sSharedOperation = PythonString::fsCreateFromUnicode("shared-terminal-operation");
        let sFirstOperation = PythonString::fsCreateFromUnicode("additional-terminal-operation");
        dictRegistry.fnRecordLiveTerminal(sFirst.clone(), sSharedOperation.clone());
        dictRegistry.fnRecordLiveTerminal(sFirst.clone(), sFirstOperation.clone());
        assert_eq!(dictRegistry.fsetReadNamesWithLiveTerminalRecords(), BTreeSet::from([sFirst.clone()]));
        assert!(dictRegistry.foptionalsetBorrowLiveTerminalIds(&sSecond).is_none());
        assert!(dictOtherHub.fsetReadNamesWithLiveTerminalRecords().is_empty());
        dictRegistry.fnRecordLiveTerminal(sSecond.clone(), sSharedOperation.clone());
        dictOtherHub.fnRecordLiveTerminal(sFirst.clone(), sSharedOperation.clone());
        dictRegistry.fnRecordLiveTerminal(sFirst.clone(), sSharedOperation.clone());
        assert_eq!(dictRegistry.foptionalsetBorrowLiveTerminalIds(&sFirst),
            Some(&BTreeSet::from([sSharedOperation.clone(), sFirstOperation])));
        assert_eq!(dictRegistry.foptionalsetBorrowLiveTerminalIds(&sSecond),
            Some(&BTreeSet::from([sSharedOperation.clone()])));
        assert_eq!(dictOtherHub.foptionalsetBorrowLiveTerminalIds(&sFirst), Some(&BTreeSet::from([sSharedOperation])));
        assert_eq!(dictRegistry.fsetReadNamesWithLiveTerminalRecords(), BTreeSet::from([sFirst.clone(), sSecond]));
        assert_eq!(dictOtherHub.fsetReadNamesWithLiveTerminalRecords(), BTreeSet::from([sFirst]));
    }

    #[test]
    fn fnKeepOnePipelineAndMultipleTerminalsForTheCurrentOwner() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "opaque-id", "lease-A", "7", "browser-A");
        let recordFirst = frecordOpenFixture(&mut dictRegistry, &recordOwner, BrowserLane::Terminal).unwrap();
        let recordPipeline = frecordOpenFixture(&mut dictRegistry, &recordOwner, BrowserLane::Pipeline).unwrap();
        let recordSecond = frecordOpenFixture(&mut dictRegistry, &recordOwner, BrowserLane::Terminal).unwrap();
        let recordBefore = dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap();
        assert_eq!(recordBefore.iLiveConnectionCount, 3);
        assert!(recordBefore.bPipelineConnected);
        assert!(matches!(frecordOpenFixture(&mut dictRegistry, &recordOwner, BrowserLane::Pipeline),
            Err(OwnershipRegistryError::DuplicatePipeline)));
        assert_eq!(dictRegistry.frecordReadBrowserActivity(&recordOwner), Ok(recordBefore));
        assert!(dictRegistry.fnRecordBrowserDisconnect(recordSecond).is_ok());
        assert!(dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap().bPipelineConnected);
        assert!(dictRegistry.fnRecordBrowserDisconnect(recordPipeline).is_ok());
        let recordRemaining = dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap();
        assert!(!recordRemaining.bPipelineConnected);
        assert_eq!(recordRemaining.iLiveConnectionCount, 1);
        let recordClosing = Instant::now();
        dictRegistry.frecordReadCurrentOwnerMut(&recordOwner).unwrap().recordActivity.optionalrecordLastChange =
            Some(recordClosing - std::time::Duration::from_millis(1));
        assert!(dictRegistry.fnRecordBrowserDisconnect(recordFirst).is_ok());
        let recordIdle = dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap();
        assert_eq!(recordIdle.iLiveConnectionCount, 0);
        assert!((recordClosing..=Instant::now()).contains(&recordIdle.optionalrecordLastChange.unwrap()));
    }

    #[test]
    fn fnKeepTerminalFrameChecksBoundToTheOriginalSessionAcrossRotation() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOld = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "opaque-id", "lease-A", "7", "browser-A");
        let recordTerminal = frecordOpenFixture(&mut dictRegistry, &recordOld, BrowserLane::Terminal).unwrap();
        let recordPipeline = frecordOpenFixture(&mut dictRegistry, &recordOld, BrowserLane::Pipeline).unwrap();
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession("browser-A".into());
        let recordNew = dictRegistry.frecordReplaceAdoptedOwnership(
            &recordOld, fidentityCreateFixture("lease-B", "8", "browser-B")).unwrap();
        assert!(dictRegistry.fbAllowBrowserFrame(&recordTerminal, &identityBrowser));
        assert!(!dictRegistry.fbAllowBrowserFrame(&recordTerminal,
            &BrowserSessionIdentity::fidentityCreateSession("browser-B".into())));
        assert!(!dictRegistry.fbAllowBrowserFrame(&recordPipeline, &identityBrowser));
        for recordDetached in [recordPipeline, recordTerminal] {
            assert!(matches!(dictRegistry.fnRecordBrowserDisconnect(recordDetached),
                Err((OwnershipRegistryError::StaleOwnership, _))));
        }
        assert_eq!(dictRegistry.frecordReadBrowserActivity(&recordNew), Ok(BrowserActivity::default()));
    }

    #[test]
    fn fnIgnoreLateDisconnectEvenWhenTheSuccessorReusesEveryIdentityValue() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOld = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "opaque-id", "lease-A", "7", "browser-A");
        let recordDetached = frecordOpenFixture(&mut dictRegistry, &recordOld, BrowserLane::Pipeline).unwrap();
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession("browser-A".into());
        assert!(dictRegistry.fbAllowBrowserFrame(&recordDetached, &identityBrowser));
        let recordNew = dictRegistry.frecordReplaceAdoptedOwnership(
            &recordOld, fidentityCreateFixture("lease-A", "7", "browser-A")).unwrap();
        assert!(!dictRegistry.fbAllowBrowserFrame(&recordDetached, &identityBrowser));
        assert_eq!(dictRegistry.frecordReadBrowserActivity(&recordNew), Ok(BrowserActivity::default()));
        let recordCurrent = frecordOpenFixture(&mut dictRegistry, &recordNew, BrowserLane::Pipeline).unwrap();
        let recordBefore = dictRegistry.frecordReadBrowserActivity(&recordNew).unwrap();
        assert!(matches!(dictRegistry.fnRecordBrowserDisconnect(recordDetached),
            Err((OwnershipRegistryError::StaleOwnership, _))));
        assert_eq!(dictRegistry.frecordReadBrowserActivity(&recordNew), Ok(recordBefore));
        assert!(dictRegistry.fnRecordBrowserDisconnect(recordCurrent).is_ok());
    }

    #[test]
    fn fnRefuseForeignPairsBeforePoisonAndKeepTerminalAccountingIndependent() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "opaque-id", "lease-A", "7", "browser-A");
        let recordPipeline = frecordOpenFixture(&mut dictRegistry, &recordOwner, BrowserLane::Pipeline).unwrap();
        let recordBefore = dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap();
        dictRegistry.fnRecordPoison(&recordOwner, PythonString::fsCreateFromUnicode("")).unwrap();
        for (sBrowser, sLease) in [("browser-B", "lease-A"), ("browser-A", "lease-B"), ("", "lease-A")] {
            for recordLane in [BrowserLane::Pipeline, BrowserLane::Terminal] {
                assert!(matches!(dictRegistry.frecordOpenBrowserConnection(
                    &recordOwner, &BrowserSessionIdentity::fidentityCreateSession(sBrowser.into()),
                    &LeaseIdentity::fidentityCreateLease(sLease.into()), recordLane),
                    Err(OwnershipRegistryError::ForeignLease)));
            }
        }
        assert!(matches!(frecordOpenFixture(&mut dictRegistry, &recordOwner, BrowserLane::Pipeline),
            Err(OwnershipRegistryError::Poisoned)));
        assert_eq!(dictRegistry.frecordReadBrowserActivity(&recordOwner), Ok(recordBefore));
        assert!(dictRegistry.fnRecordBrowserDisconnect(recordPipeline).is_ok());
        assert!(matches!(frecordOpenFixture(&mut dictRegistry, &recordOwner, BrowserLane::Pipeline),
            Err(OwnershipRegistryError::Poisoned)));
        let recordTerminal = frecordOpenFixture(&mut dictRegistry, &recordOwner, BrowserLane::Terminal).unwrap();
        assert!(dictRegistry.fnRecordBrowserDisconnect(recordTerminal).is_ok());
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordOwner), Ok(true));
    }
}
