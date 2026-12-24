//! Production bootstrap issuance and one synchronized browser-principal store.
//! This grants no resource lease, container ownership or production activation.
#![deny(unsafe_code)]

use std::collections::{BTreeMap, BTreeSet};
use std::fmt;
use std::future::Future;
use std::io;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use tokio::sync::{broadcast, watch};
use vaibify_domain::operationJournal::JournalDecisionRefusal;
use vaibify_domain::ownershipIdentity::OwnershipIdentity;
use vaibify_domain::resourceIdentity::{BrowserSessionIdentity, LeaseGeneration, LeaseIdentity, ResourceName};
use vaibify_runtime::ownershipRegistry::{
    BrowserConnection, BrowserLane, OwnershipRegistryError, OwnershipSnapshot, RuntimeOwnershipRegistry,
    StartCancelObservation, StartCancelOutcome, StartPollObservation, StartReservation, StartResultState,
    StartRetryObservation,
};
use crate::canonicalJournalOwner::{CanonicalJournalOwner, JournalOwnerError};
use crate::containerFailure::{DockerRuntime, StartFailure, fsExplainStartFailure};
use crate::dockerContainerRead::ClaimTargetObservation;
use crate::journalDiskStore::JournalStoreReceipt;
use crate::journalSession::{JournalSession, JournalSessionError};
use crate::ownedChild::{OwnedChildRefusal, ReservedStartControl, ReservedStartIssueError, ReservedStartTask};

mod sessionEnding;
mod sessionLifetime;
mod mutationSupervisors;
pub(crate) use mutationSupervisors::DurableWork;
use mutationSupervisors::MutationSupervisor;
mod quitAdmission;
pub(crate) use quitAdmission::QuitAdmissionGateError;
use quitAdmission::QuitAdmissionGate;
pub(crate) use failedStartPhysical::FailedStartPhysicalSettlement;

mod failedStartPhysical {
    use super::{Arc, BrowserConnectionError, ReservationDaemonObservation, ReservedStartTask, StartReservation};

    /// A single physical conclusion for the bound journal and registry commits.
    pub(crate) struct FailedStartPhysicalSettlement<'a> {
        recordReservation: &'a Arc<StartReservation>,
        pub(super) bChildSettled: bool,
        optionalsUncertainty: Option<&'static str>,
    }

    impl<'a> FailedStartPhysicalSettlement<'a> {
        pub(super) fn frecordCheck(
            recordDaemon: ReservationDaemonObservation<'_>, recordTask: &ReservedStartTask,
            recordReservation: &'a Arc<StartReservation>,
        ) -> Result<Self, BrowserConnectionError> {
            let (bChildSettled, bChildSignalled) = recordTask.ftReadCancelledDirectSettlement(recordReservation)
                .map_err(BrowserConnectionError::StartTask)?;
            if !Arc::ptr_eq(recordDaemon.recordReservation, recordReservation) {
                return Err(BrowserConnectionError::WrongDaemonReservation);
            }
            let optionalsUncertainty = recordDaemon.foptionalsReadPhysicalUncertainty(bChildSettled, bChildSignalled);
            Ok(Self { recordReservation, bChildSettled, optionalsUncertainty })
        }

        pub(crate) fn frecordBorrowReservation(&self) -> &Arc<StartReservation> { self.recordReservation }

        pub(crate) fn foptionalsBorrowUncertainty(&self) -> Option<&'static str> { self.optionalsUncertainty }
    }
}

pub const I_BOOTSTRAP_TTL_SECONDS: u64 = 300;
pub const I_ARMED_BOOTSTRAP_CAP: usize = 64;
pub const I_ACTIVE_BROWSER_SESSION_CAP: usize = 64;
const I_REVOKED_RETENTION_SECONDS: u64 = 86400;

pub enum BrowserBootstrapError { Closed, PoisonedStore, Entropy(io::Error) }
impl fmt::Debug for BrowserBootstrapError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str(match self {
            Self::Closed => "Closed", Self::PoisonedStore => "PoisonedStore", Self::Entropy(_) => "Entropy",
        })
    }
}

/// Secret transport is the fragment/body path, never Debug, stdout or an environment.
pub struct BootstrapLaunchCapability { sCapability: String }
impl BootstrapLaunchCapability {
    pub fn fsBorrowCapability(&self) -> &str { &self.sCapability }
}

#[derive(Clone, serde::Serialize)]
pub struct BootstrapIssuedSession {
    pub(crate) sSessionId: String,
    pub(crate) sCredential: String,
}
impl BootstrapIssuedSession {
    pub fn fsBorrowSessionId(&self) -> &str { &self.sSessionId }
    pub fn fsBorrowCredential(&self) -> &str { &self.sCredential }
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum BootstrapCapabilityState { Armed, Redeemed, Expired }

struct BrowserBootstrapCapability {
    recordMinted: Instant,
    recordState: BootstrapCapabilityState,
    optionaltTransferTarget: Option<(ResourceName, LeaseGeneration)>,
    bRemoteSession: bool,
    optionalrecordIssued: Option<BootstrapIssuedSession>,
}

#[derive(Debug)]
pub(crate) enum HostTransferError {
    Store(BrowserBootstrapError),
    InvalidName,
    Unowned,
    InvalidGeneration,
    StaleGeneration,
    Expired,
    InsufficientHeadroom,
}

struct NativeBrowserSession {
    sSessionId: String,
    recordCreated: Instant,
    recordLastSeen: Instant,
    dReportedWarningFraction: f64,
    bActive: bool,
    bRemoteSession: bool,
    sEndedMessage: String,
    sEndedWallClockIso: String,
    recordPipelineClosure: broadcast::Sender<()>,
    recordTerminalClosure: broadcast::Sender<()>,
}

/// A sweep observation only. A bound session needs an owner transition
/// under the mutation lock, never a bare credential revocation.
pub(crate) struct BrowserSessionExpiry {
    pub(crate) sSessionId: String,
    pub(crate) optionalrecordOwner: Option<OwnershipSnapshot>,
    pub(crate) bReachedCap: bool,
    pub(crate) dAgeSeconds: f64,
    pub(crate) dIdleSeconds: f64,
    pub(crate) dReportedWarningFraction: f64,
    dCapSeconds: f64,
    dIdleLimitSeconds: f64,
}

struct BrowserBootstrapStore {
    dictCapabilities: BTreeMap<String, BrowserBootstrapCapability>,
    dictSessionsByCredential: BTreeMap<String, NativeBrowserSession>,
    optionalrecordQuitAdmissionGate: Option<QuitAdmissionGate>,
    bMutationAdmissionsClosed: bool,
    listMutationSupervisors: Vec<MutationSupervisor>,
    bClosed: bool,
}

pub struct BrowserBootstrapEngine {
    pub(crate) recordMemory: Arc<crate::containerMemory::ContainerMemoryStore>,
    lockStore: Mutex<BrowserBootstrapStore>,
    lockServingBrowserCount: Arc<Mutex<usize>>,
}

struct BrowserServingPresence { lockServingBrowserCount: Arc<Mutex<usize>> }

impl Drop for BrowserServingPresence {
    fn drop(&mut self) {
        *self.lockServingBrowserCount.lock().unwrap() -= 1;
    }
}

#[derive(Debug, PartialEq, Eq)]
pub(crate) enum BrowserConnectionError {
    CredentialStoreUnavailable,
    ReleaseActivityUnavailable,
    InvalidCredential,
    ForeignClaimSession,
    ShuttingDown,
    QuitAdmissionsClosed,
    Owner(OwnershipRegistryError),
    StartTask(OwnedChildRefusal),
    StartLabelUnavailable,
    StartSupervisorUnavailable,
    DurableTaskIdUnavailable,
    NoStartInProgress,
    ForeignStartSession,
    StaleStartLabel,
    WrongDaemonReservation,
    DaemonRecheckAlreadyRecorded,
}

/// Journal diagnostics stay available even if the later in-memory commit fails.
pub(crate) struct CanonicalFailedStartSettlement {
    pub(crate) resultJournal: Result<JournalStoreReceipt, JournalSessionError>,
    pub(crate) optionalresultOwnership: Option<Result<(bool, bool), BrowserConnectionError>>,
}

/// The exact reply to an already authorized Cancel. This receipt holds no live authority.
#[must_use]
pub(crate) struct BrowserStartCancelWait {
    sName: ResourceName,
    sReservationLabel: String,
    recordObservation: Arc<StartCancelObservation>,
    optionalrecordCompletion: Option<watch::Receiver<bool>>,
}

#[derive(Debug, PartialEq, Eq)]
pub(crate) struct BrowserStartCancelReport {
    pub(crate) sName: ResourceName,
    pub(crate) sReservationLabel: String,
    pub(crate) recordOutcome: StartCancelOutcome,
    /// The supervisor returned through caller-owned finalization. Quarantine can still retain the lock.
    pub(crate) optionalbWorkerReturned: Option<bool>,
    pub(crate) bCancelled: bool,
    pub(crate) sMessage: &'static str,
}

impl BrowserStartCancelWait {
    /// The caller has released the project/registry gates and performed its separate stop request.
    pub(crate) async fn frecordAwaitOutcome(&self, recordTimeout: Duration) -> BrowserStartCancelReport {
        let recordStarted = Instant::now();
        if !recordTimeout.is_zero() && !self.recordObservation.frecordReadOutcome().bSettled {
            let recordRemaining = recordTimeout.saturating_sub(recordStarted.elapsed());
            let _ = tokio::time::timeout(recordRemaining, self.recordObservation.fnAwaitSettlement()).await;
        }
        let optionalbWorkerReturned = if let Some(mut recordCompletion) = self.optionalrecordCompletion.clone() {
            let recordRemaining = recordTimeout.saturating_sub(recordStarted.elapsed());
            let bReturned = *recordCompletion.borrow();
            Some(bReturned || (!recordRemaining.is_zero() && matches!(
                tokio::time::timeout(recordRemaining, recordCompletion.wait_for(|bReturned| *bReturned)).await, Ok(Ok(_))
            )))
        } else { None };
        let recordOutcome = self.recordObservation.frecordReadOutcome();
        let bSettled = recordOutcome.bSettled && optionalbWorkerReturned.unwrap_or(true);
        let bCancelled = bSettled && recordOutcome.recordState == StartResultState::Failed;
        let sMessage = if recordOutcome.recordState == StartResultState::Succeeded {
            "The start succeeded. The cancellation request arrived too late."
        } else if !bSettled {
            "The start is still terminating; poll its status for the outcome."
        } else if !bCancelled {
            "The start outcome is still pending. Check its status again."
        } else {
            ""
        };
        BrowserStartCancelReport {
            sName: self.sName.clone(), sReservationLabel: self.sReservationLabel.clone(),
            recordOutcome, optionalbWorkerReturned, bCancelled, sMessage,
        }
    }
}

/// Reservation-label cleanup observations recorded in query order.
pub(crate) struct ReservationDaemonObservation<'a> {
    recordReservation: &'a Arc<StartReservation>,
    optionalsaFoundContainerIds: Option<&'a [&'a str]>,
    bChildSettledBeforeLookup: bool,
    optionaltRecheck: Option<(bool, Option<bool>)>,
}

impl<'a> ReservationDaemonObservation<'a> {
    /// Bind the simulated answer at lookup time. None means the daemon did not answer.
    pub(crate) fn frecordCapture(
        recordTask: &ReservedStartTask, recordReservation: &'a Arc<StartReservation>,
        optionalsaFoundContainerIds: Option<&'a [&'a str]>,
    ) -> Result<Self, OwnedChildRefusal> {
        let (bChildSettledBeforeLookup, _) = recordTask.ftReadCancelledDirectSettlement(recordReservation)?;
        Ok(Self { recordReservation, optionalsaFoundContainerIds, bChildSettledBeforeLookup, optionaltRecheck: None })
    }

    /// Record the result of a new query after removal. Preserve the first
    /// recheck so a different answer cannot replace it in this observation.
    pub(crate) fn fnRecordRecheck(
        &mut self, recordTask: &ReservedStartTask, recordReservation: &Arc<StartReservation>,
        optionalsaContainerIds: Option<&[&str]>,
    ) -> Result<(), BrowserConnectionError> {
        if !Arc::ptr_eq(self.recordReservation, recordReservation) {
            return Err(BrowserConnectionError::WrongDaemonReservation);
        }
        if self.optionaltRecheck.is_some() {
            return Err(BrowserConnectionError::DaemonRecheckAlreadyRecorded);
        }
        let (bChildSettledBeforeRecheck, _) = recordTask.ftReadCancelledDirectSettlement(recordReservation)
            .map_err(BrowserConnectionError::StartTask)?;
        let optionalbLabelRemains = optionalsaContainerIds.map(|saContainerIds| !saContainerIds.is_empty());
        self.optionaltRecheck = Some((bChildSettledBeforeRecheck, optionalbLabelRemains));
        Ok(())
    }

    fn foptionalsReadPhysicalUncertainty(
        &self, bChildSettled: bool, bChildSignalled: bool,
    ) -> Option<&'static str> {
        if !bChildSettled || !self.bChildSettledBeforeLookup || matches!(self.optionaltRecheck, Some((false, _))) {
            return Some("the launch process could not be confirmed exited");
        }
        let Some(saFoundContainerIds) = self.optionalsaFoundContainerIds else {
            return Some("the Docker daemon did not answer the reservation-label query");
        };
        if bChildSignalled && saFoundContainerIds.is_empty() {
            return Some(concat!("the container create was killed mid-flight and no labelled ",
                "container appeared within the settlement window; the daemon may still create one"));
        }
        match self.optionaltRecheck {
            None => Some("the reservation label was not rechecked after cleanup"),
            Some((_, None)) => Some("the Docker daemon stopped answering before the removal could be confirmed"),
            Some((_, Some(true))) => Some("a container bearing the reservation label survived removal"),
            Some((_, Some(false))) => None,
        }
    }
}

/// A synchronous observation for one named resource, taken under the mutation lock.
pub(crate) struct ReleaseActivity {
    pub(crate) bDurableTask: bool,
    pub(crate) bGuardedMutation: bool,
    pub(crate) bCouncilDriveOrLaunch: bool,
    pub(crate) bChatAnswer: bool,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum BrowserReleaseObservation {
    NotOwner, DurableTask, GuardedMutation, CouncilDrive, ChatAnswer, LiveAgent, ReadyForDrain,
}

impl BrowserBootstrapStore {
    fn fbRevokeSession(&mut self, sSessionId: &str, sMessage: &str, sWallClockIso: &str) -> bool {
        let mut bRevoked = false;
        for recordSession in self.dictSessionsByCredential.values_mut() {
            if recordSession.sSessionId == sSessionId && recordSession.bActive {
                recordSession.bActive = false;
                recordSession.sEndedMessage = sMessage.into();
                recordSession.sEndedWallClockIso = sWallClockIso.into();
                bRevoked = true;
            }
        }
        bRevoked
    }

    fn fnExpireSessionCapabilities(&mut self, sSessionId: &str) {
        for recordCapability in self.dictCapabilities.values_mut() {
            if recordCapability.optionalrecordIssued.as_ref().is_some_and(|recordIssued| recordIssued.sSessionId == sSessionId) {
                recordCapability.recordState = BootstrapCapabilityState::Expired;
            }
        }
    }

    fn fbCommitBrowserOrphan(
        &mut self, dictRegistry: &mut RuntimeOwnershipRegistry, recordOwner: &OwnershipSnapshot,
        sSessionId: &str, sMessage: &str, sWallClockIso: &str,
    ) -> bool {
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession(sSessionId.into());
        if !dictRegistry.fbMarkBrowserOrphaned(recordOwner, &identityBrowser) {
            return false;
        }
        self.fnExpireSessionCapabilities(sSessionId);
        self.fbRevokeSession(sSessionId, sMessage, sWallClockIso);
        true
    }

    fn fdictReadActiveSessionClocks(&self) -> BTreeMap<&str, (Instant, Instant, f64)> {
        let mut dictClocks = BTreeMap::new();
        for recordSession in self.dictSessionsByCredential.values().filter(|recordSession| recordSession.bActive) {
            let (recordCreated, recordLastSeen, dReportedWarningFraction) = dictClocks.entry(recordSession.sSessionId.as_str())
                .or_insert((recordSession.recordCreated, recordSession.recordLastSeen, recordSession.dReportedWarningFraction));
            *recordCreated = (*recordCreated).min(recordSession.recordCreated);
            *recordLastSeen = (*recordLastSeen).max(recordSession.recordLastSeen);
            *dReportedWarningFraction = (*dReportedWarningFraction).max(recordSession.dReportedWarningFraction);
        }
        dictClocks
    }

    fn fbObserveBrowserPresence(&self, sSessionId: &str, recordNow: Instant, dPresenceSeconds: f64) -> bool {
        !sSessionId.is_empty() && self.fdictReadActiveSessionClocks().get(sSessionId)
            .is_some_and(|(_, recordLastSeen, _)| recordNow.saturating_duration_since(*recordLastSeen).as_secs_f64() < dPresenceSeconds)
    }

    fn flistDetectSessionExpiries(
        &self, dictRegistry: &RuntimeOwnershipRegistry, recordNow: Instant,
        dCapSeconds: f64, dIdleLimitSeconds: f64,
    ) -> Vec<BrowserSessionExpiry> {
        let mut listExpired = Vec::new();
        for (sSessionId, (recordCreated, recordLastSeen, dReportedWarningFraction)) in self.fdictReadActiveSessionClocks() {
            let dAgeSeconds = recordNow.saturating_duration_since(recordCreated).as_secs_f64();
            let dIdleSeconds = recordNow.saturating_duration_since(recordLastSeen).as_secs_f64();
            let bReachedCap = dAgeSeconds >= dCapSeconds;
            let bReachedIdle = dIdleSeconds >= dIdleLimitSeconds;
            if !bReachedCap && !bReachedIdle { continue; }
            let identityBrowser = BrowserSessionIdentity::fidentityCreateSession(sSessionId.into());
            let optionaltOwner = dictRegistry.foptionaltCaptureBrowserOwner(&identityBrowser);
            if !bReachedCap && optionaltOwner.as_ref().is_some_and(|(_, recordActivity)|
                recordActivity.iLiveConnectionCount > 0)
            {
                continue;
            }
            listExpired.push(BrowserSessionExpiry {
                sSessionId: sSessionId.into(), optionalrecordOwner: optionaltOwner.map(|(recordOwner, _)| recordOwner),
                bReachedCap, dAgeSeconds, dIdleSeconds, dReportedWarningFraction, dCapSeconds, dIdleLimitSeconds,
            });
        }
        listExpired
    }

    fn foptionalrecordBorrowActiveSessionForCredential(
        &mut self, sCredential: &str,
    ) -> Option<&mut NativeBrowserSession> {
        if self.bClosed || sCredential.is_empty() { return None; }
        self.dictSessionsByCredential.get_mut(sCredential).filter(|recordSession| recordSession.bActive)
    }

    fn foptionalsAuthenticateCredential(&mut self, sCredential: &str) -> Option<String> {
        let recordSession = self.foptionalrecordBorrowActiveSessionForCredential(sCredential)?;
        recordSession.recordLastSeen = Instant::now();
        Some(recordSession.sSessionId.clone())
    }
}

fn fnSweepDeadBootstrapRecords(dictStore: &mut BrowserBootstrapStore, recordNow: Instant) {
    dictStore.dictCapabilities.retain(|_, recordCapability|
        recordNow.saturating_duration_since(recordCapability.recordMinted) <= Duration::from_secs(I_BOOTSTRAP_TTL_SECONDS));
    dictStore.dictSessionsByCredential.retain(|_, recordSession| recordSession.bActive
        || recordNow.saturating_duration_since(recordSession.recordLastSeen) <= Duration::from_secs(I_REVOKED_RETENTION_SECONDS));
}

fn fsEncodeUrlSafeBytes(baBytes: &[u8]) -> String {
    const BA_ALPHABET: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
    let mut sEncoded = String::new();
    for baBlock in baBytes.chunks(3) {
        sEncoded.push(char::from(BA_ALPHABET[usize::from(baBlock[0] >> 2)]));
        let iSecond = (baBlock[0] & 3) << 4 | baBlock.get(1).copied().unwrap_or(0) >> 4;
        sEncoded.push(char::from(BA_ALPHABET[usize::from(iSecond)]));
        if let Some(&iByte) = baBlock.get(1) {
            let iThird = (iByte & 15) << 2 | baBlock.get(2).copied().unwrap_or(0) >> 6;
            sEncoded.push(char::from(BA_ALPHABET[usize::from(iThird)]));
        }
        if let Some(&iByte) = baBlock.get(2) {
            sEncoded.push(char::from(BA_ALPHABET[usize::from(iByte & 63)]));
        }
    }
    sEncoded
}

fn fsMintUrlSafeBootstrapToken(iBytes: usize) -> io::Result<String> {
    if !matches!(iBytes, 16 | 32) {
        return Err(io::Error::new(io::ErrorKind::InvalidInput, "unsupported bootstrap token size"));
    }
    let mut baRandom = [0u8; 32];
    entropySystem::fnFillBootstrapEntropy(&mut baRandom[..iBytes])?;
    Ok(fsEncodeUrlSafeBytes(&baRandom[..iBytes]))
}

/// Mint only the lease identity for a fresh host browser claim.
pub(crate) fn fidentityMintHostClaimLease() -> io::Result<LeaseIdentity> {
    fsMintUrlSafeBootstrapToken(32).map(LeaseIdentity::fidentityCreateLease)
}

pub(crate) fn fsMintOpaqueHexIdentifier() -> io::Result<String> {
    let mut baRandom = [0u8; 16];
    entropySystem::fnFillBootstrapEntropy(&mut baRandom)?;
    Ok(format!("{:032x}", u128::from_be_bytes(baRandom)))
}

pub(crate) fn fsMintStartReservationLabel() -> io::Result<String> { fsMintOpaqueHexIdentifier() }

fn foptionalrecordRedeemBootstrapLocked(
    dictStore: &mut BrowserBootstrapStore, sCapability: &str, recordNow: Instant,
) -> Result<Option<BootstrapIssuedSession>, BrowserBootstrapError> {
    if dictStore.bClosed { return Err(BrowserBootstrapError::Closed); }
    let Some(recordCapability) = dictStore.dictCapabilities.get_mut(sCapability) else { return Ok(None); };
    if recordCapability.optionaltTransferTarget.is_some() { return Ok(None); }
    if recordNow.saturating_duration_since(recordCapability.recordMinted) > Duration::from_secs(I_BOOTSTRAP_TTL_SECONDS) {
        recordCapability.recordState = BootstrapCapabilityState::Expired;
        return Ok(None);
    }
    if recordCapability.recordState == BootstrapCapabilityState::Redeemed {
        return Ok(recordCapability.optionalrecordIssued.clone());
    }
    if recordCapability.recordState != BootstrapCapabilityState::Armed { return Ok(None); }
    let bRemoteSession = recordCapability.bRemoteSession;
    fnSweepDeadBootstrapRecords(dictStore, recordNow);
    if dictStore.dictSessionsByCredential.values().filter(|recordSession| recordSession.bActive).count() >= I_ACTIVE_BROWSER_SESSION_CAP {
        return Ok(None);
    }
    let sSessionId = fsMintUrlSafeBootstrapToken(16).map_err(BrowserBootstrapError::Entropy)?;
    let sCredential = fsMintUrlSafeBootstrapToken(32).map_err(BrowserBootstrapError::Entropy)?;
    let recordIssued = BootstrapIssuedSession { sSessionId: sSessionId.clone(), sCredential: sCredential.clone() };
    let _ = dictStore.dictSessionsByCredential.insert(sCredential, NativeBrowserSession {
        sSessionId, recordCreated: recordNow, recordLastSeen: recordNow, dReportedWarningFraction: 0.0,
        recordPipelineClosure: broadcast::channel(1).0, recordTerminalClosure: broadcast::channel(1).0,
        bActive: true, bRemoteSession, sEndedMessage: String::new(), sEndedWallClockIso: String::new(),
    });
    let recordCapability = dictStore.dictCapabilities.get_mut(sCapability).expect("unexpired bootstrap remains after dead-record sweep");
    recordCapability.recordState = BootstrapCapabilityState::Redeemed;
    recordCapability.optionalrecordIssued = Some(recordIssued.clone());
    Ok(Some(recordIssued))
}

fn foptionaltReadEligibleTransferLocked(
    dictStore: &mut BrowserBootstrapStore, sCapability: &str, recordNow: Instant, dHeadroomSeconds: f64,
) -> Result<Option<(ResourceName, LeaseGeneration)>, HostTransferError> {
    if dictStore.bClosed { return Err(HostTransferError::Store(BrowserBootstrapError::Closed)); }
    let Some(recordCapability) = dictStore.dictCapabilities.get_mut(sCapability) else { return Ok(None); };
    let Some(tTarget) = &recordCapability.optionaltTransferTarget else { return Ok(None); };
    let recordAge = recordNow.saturating_duration_since(recordCapability.recordMinted);
    let recordTtl = Duration::from_secs(I_BOOTSTRAP_TTL_SECONDS);
    if recordAge >= recordTtl {
        recordCapability.recordState = BootstrapCapabilityState::Expired;
        return Err(HostTransferError::Expired);
    }
    if recordCapability.recordState != BootstrapCapabilityState::Armed {
        return Err(HostTransferError::Expired);
    }
    if (recordTtl - recordAge).as_secs_f64() < dHeadroomSeconds {
        recordCapability.recordState = BootstrapCapabilityState::Expired;
        return Err(HostTransferError::InsufficientHeadroom);
    }
    Ok(Some(tTarget.clone()))
}

impl BrowserBootstrapEngine {
    pub fn frecordCreate() -> Self {
        Self { lockStore: Mutex::new(BrowserBootstrapStore {
            dictCapabilities: BTreeMap::new(), dictSessionsByCredential: BTreeMap::new(), bClosed: false,
            optionalrecordQuitAdmissionGate: None, bMutationAdmissionsClosed: false, listMutationSupervisors: Vec::new(),
        }), lockServingBrowserCount: Arc::new(Mutex::new(0)), recordMemory: Arc::default() }
    }

    pub(crate) fn fiReadServingBrowserCount(&self) -> usize {
        *self.lockServingBrowserCount.lock().unwrap()
    }

    /// Register synchronously on admission. The future owns the presence until
    /// its serving state is dropped, even when it never receives a first poll.
    pub(crate) fn ffutureTrackBrowserServing<T: Send + 'static>(
        &self, futureServe: impl Future<Output = T> + Send + 'static,
    ) -> impl Future<Output = T> + Send + 'static {
        {
            let mut lockCount = self.lockServingBrowserCount.lock().unwrap();
            *lockCount = lockCount.checked_add(1).expect("browser serving count overflow");
        }
        let tServing = (futureServe, BrowserServingPresence {
            lockServingBrowserCount: Arc::clone(&self.lockServingBrowserCount),
        });
        async move {
            // Capture the whole tuple so an unpolled drop disposes of serving first.
            let (futureServe, recordPresence) = std::convert::identity(tServing);
            let genericOutput = futureServe.await;
            drop(recordPresence);
            genericOutput
        }
    }

    /// Same production issuer for a launcher and a future private fixed control.
    pub fn foptionalsMintBootstrapCapability(&self, bRemoteSession: bool)
        -> Result<Option<BootstrapLaunchCapability>, BrowserBootstrapError>
    {
        let mut dictStore = self.lockStore.lock().map_err(|_| BrowserBootstrapError::PoisonedStore)?;
        if dictStore.bClosed { return Err(BrowserBootstrapError::Closed); }
        let recordNow = Instant::now();
        fnSweepDeadBootstrapRecords(&mut dictStore, recordNow);
        if dictStore.dictCapabilities.values().filter(|recordCapability|
            recordCapability.recordState == BootstrapCapabilityState::Armed).count() >= I_ARMED_BOOTSTRAP_CAP
        { return Ok(None); }
        let sCapability = fsMintUrlSafeBootstrapToken(32).map_err(BrowserBootstrapError::Entropy)?;
        let _ = dictStore.dictCapabilities.insert(sCapability.clone(), BrowserBootstrapCapability {
            recordMinted: Instant::now(), recordState: BootstrapCapabilityState::Armed,
            optionaltTransferTarget: None, bRemoteSession, optionalrecordIssued: None,
        });
        Ok(Some(BootstrapLaunchCapability { sCapability }))
    }

    /// The host caller supplies the live registry. Omission describes the owner
    /// generation without creating a capability.
    pub(crate) fn ftDescribeOrMintTransferCapability(
        &self, dictRegistry: &RuntimeOwnershipRegistry, sContainerName: &ResourceName,
        optionaliExpectedGeneration: Option<&LeaseGeneration>,
    ) -> Result<(LeaseGeneration, Option<BootstrapLaunchCapability>), HostTransferError> {
        if !crate::resourceAcquisition::fbIsValidResourceName(sContainerName.fsBorrowName()) {
            return Err(HostTransferError::InvalidName);
        }
        let iCurrentGeneration = dictRegistry.foptionaliReadOwnerGeneration(sContainerName).ok_or(HostTransferError::Unowned)?;
        let mut dictStore = self.lockStore.lock().map_err(|_| HostTransferError::Store(BrowserBootstrapError::PoisonedStore))?;
        if dictStore.bClosed { return Err(HostTransferError::Store(BrowserBootstrapError::Closed)); }
        let Some(iExpectedGeneration) = optionaliExpectedGeneration else { return Ok((iCurrentGeneration.clone(), None)); };
        let sExpectedGeneration = iExpectedGeneration.fiBorrowGeneration().fsBorrowCanonicalDecimal();
        if sExpectedGeneration == "0" || sExpectedGeneration.starts_with('-') {
            return Err(HostTransferError::InvalidGeneration);
        }
        if iExpectedGeneration != iCurrentGeneration {
            return Err(HostTransferError::StaleGeneration);
        }
        // Host transfer minting shares the capability store without using bootstrap's mint cap.
        let sCapability = fsMintUrlSafeBootstrapToken(32)
            .map_err(|errorEntropy| HostTransferError::Store(BrowserBootstrapError::Entropy(errorEntropy)))?;
        let _ = dictStore.dictCapabilities.insert(sCapability.clone(), BrowserBootstrapCapability {
            recordMinted: Instant::now(), recordState: BootstrapCapabilityState::Armed,
            optionaltTransferTarget: Some((sContainerName.clone(), iCurrentGeneration.clone())),
            bRemoteSession: false, optionalrecordIssued: None,
        });
        Ok((iCurrentGeneration.clone(), Some(BootstrapLaunchCapability { sCapability })))
    }

    /// Read the bound target for a later drain recheck. Eligibility leaves the capability ARMED.
    pub(crate) fn foptionaltReadEligibleTransfer(
        &self, sCapability: &str, dHeadroomSeconds: f64,
    ) -> Result<Option<(ResourceName, LeaseGeneration)>, HostTransferError> {
        let mut dictStore = self.lockStore.lock().map_err(|_| HostTransferError::Store(BrowserBootstrapError::PoisonedStore))?;
        foptionaltReadEligibleTransferLocked(&mut dictStore, sCapability, Instant::now(), dHeadroomSeconds)
    }

    pub fn foptionalrecordRedeemCapability(&self, sCapability: &str)
        -> Result<Option<BootstrapIssuedSession>, BrowserBootstrapError>
    {
        let mut dictStore = self.lockStore.lock().map_err(|_| BrowserBootstrapError::PoisonedStore)?;
        foptionalrecordRedeemBootstrapLocked(&mut dictStore, sCapability, Instant::now())
    }

    pub fn foptionalsAuthenticateCredential(&self, sCredential: &str) -> Result<Option<String>, BrowserBootstrapError> {
        let mut dictStore = self.lockStore.lock().map_err(|_| BrowserBootstrapError::PoisonedStore)?;
        Ok(dictStore.foptionalsAuthenticateCredential(sCredential))
    }

    /// The caller has selected the browser origin and serializes admission
    /// with shutdown. Subscribe while admission and the counter update are atomic.
    pub(crate) fn ftOpenBrowserConnection(
        &self, dictRegistry: &mut RuntimeOwnershipRegistry, recordOwner: &OwnershipSnapshot,
        sCredential: &str, identityLease: &LeaseIdentity, recordLane: BrowserLane, bAdmissionClosed: bool,
    ) -> Result<(BrowserConnection, broadcast::Receiver<()>), BrowserConnectionError> {
        let mut dictStore = self.lockStore.lock().map_err(|_| BrowserConnectionError::CredentialStoreUnavailable)?;
        let sSession = dictStore.foptionalsAuthenticateCredential(sCredential)
            .ok_or(BrowserConnectionError::InvalidCredential)?;
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession(sSession);
        if bAdmissionClosed {
            if !dictRegistry.fbBrowserSessionOwnsLease(recordOwner, &identityBrowser, identityLease)
                .map_err(BrowserConnectionError::Owner)?
            {
                return Err(BrowserConnectionError::Owner(OwnershipRegistryError::ForeignLease));
            }
            return Err(BrowserConnectionError::ShuttingDown);
        }
        let recordConnection = dictRegistry.frecordOpenBrowserConnection(recordOwner, &identityBrowser, identityLease, recordLane)
            .map_err(BrowserConnectionError::Owner)?;
        let recordSession = &dictStore.dictSessionsByCredential[sCredential];
        let recordClosure = match recordLane {
            BrowserLane::Pipeline => recordSession.recordPipelineClosure.subscribe(),
            BrowserLane::Terminal => recordSession.recordTerminalClosure.subscribe(),
        };
        Ok((recordConnection, recordClosure))
    }

    /// Run on a blocking worker with exclusive registry access and the canonical
    /// owner retained. Journal IO precedes the browser store lock.
    pub(crate) fn frecordSettleCanonicalFailedStart(
        &self, dictRegistry: &mut RuntimeOwnershipRegistry, recordCanonical: &mut CanonicalJournalOwner,
        recordReservation: &Arc<StartReservation>, recordTask: &ReservedStartTask, identityLease: &LeaseIdentity,
        recordDaemon: ReservationDaemonObservation<'_>, tFailure: (StartFailure<'_>, DockerRuntime<'_>),
    ) -> Result<CanonicalFailedStartSettlement, BrowserConnectionError> {
        let recordPhysical = FailedStartPhysicalSettlement::frecordCheck(recordDaemon, recordTask, recordReservation)?;
        recordTask.fnRecordPriorExit();
        let resultJournal = recordCanonical.frecordSettleStartJournal(
            dictRegistry, identityLease, &recordPhysical,
        ).map_err(BrowserConnectionError::Owner)?;
        // A missing operation needs no write. Keep the original diagnostic in the receipt.
        let optionaltJournalSettlement = match &resultJournal {
            Ok(_) | Err(JournalSessionError::Decision(JournalDecisionRefusal::OperationMissing { .. })) => Some((true, None)),
            Err(JournalSessionError::Unwritable(_)) =>
                Some((false, Some("physical cleanup was conclusive. the operation journal is unreadable"))),
            Err(JournalSessionError::Decision(JournalDecisionRefusal::NeedsReconciliation { .. })) =>
                Some((false, Some("physical cleanup was conclusive. this start's journal record already needs reconciliation"))),
            // A store or authority failure leaves the reservation in place for recovery.
            Err(_) => None,
        };
        let optionalresultOwnership = optionaltJournalSettlement.map(|(bJournalConclusive, optionalsJournalDetail)| {
            recordCanonical.fnRequireCurrentStart(dictRegistry, recordReservation, identityLease)
                .map_err(BrowserConnectionError::Owner)?;
            let recordOwner = recordCanonical.frecordBorrowOwnership();
            let (recordFailure, recordRuntime) = tFailure;
            let sSafeError = fsExplainStartFailure(recordOwner.fsBorrowResourceName().fsBorrowName(), recordFailure,
                recordRuntime, recordPhysical.foptionalsBorrowUncertainty().or(optionalsJournalDetail));
            self.ftCommitBrowserFailedStart(dictRegistry, recordOwner,
                &recordPhysical, identityLease, bJournalConclusive, Some(sSafeError))
        });
        Ok(CanonicalFailedStartSettlement { resultJournal, optionalresultOwnership })
    }

    /// In-memory settlement for existing owners and late callbacks.
    pub(crate) fn ftSettleBrowserFailedStart(
        &self, dictRegistry: &mut RuntimeOwnershipRegistry, recordOwner: &OwnershipSnapshot,
        recordReservation: &Arc<StartReservation>, recordTask: &ReservedStartTask, identityLease: &LeaseIdentity,
        recordDaemon: ReservationDaemonObservation<'_>,
        bJournalSettlementConclusive: bool,
    ) -> Result<(bool, bool), BrowserConnectionError> {
        let recordPhysical = FailedStartPhysicalSettlement::frecordCheck(recordDaemon, recordTask, recordReservation)?;
        self.ftCommitBrowserFailedStart(dictRegistry, recordOwner, &recordPhysical, identityLease, bJournalSettlementConclusive, None)
    }

    /// Signal existing pipeline listeners in the quarantine transition without socket IO.
    fn ftCommitBrowserFailedStart(
        &self, dictRegistry: &mut RuntimeOwnershipRegistry, recordOwner: &OwnershipSnapshot,
        recordPhysical: &FailedStartPhysicalSettlement<'_>, identityLease: &LeaseIdentity,
        bJournalSettlementConclusive: bool, optionalsSafeError: Option<String>,
    ) -> Result<(bool, bool), BrowserConnectionError> {
        let recordReservation = recordPhysical.frecordBorrowReservation();
        let bPhysicalSettlementConclusive = recordPhysical.foptionalsBorrowUncertainty().is_none();
        let dictStore = self.lockStore.lock().map_err(|_| BrowserConnectionError::CredentialStoreUnavailable)?;
        let bWasPoisoned = dictRegistry.fbReadPoisonPresence(recordOwner).map_err(BrowserConnectionError::Owner)?;
        let tSettlement = dictRegistry.ftSettleFailedStartWithExplanation(
            recordOwner, recordReservation, identityLease, bPhysicalSettlementConclusive, bJournalSettlementConclusive,
            optionalsSafeError,
        ).map_err(BrowserConnectionError::Owner)?;
        if !bPhysicalSettlementConclusive && recordPhysical.bChildSettled {
            dictRegistry.fnFinishQuarantinedStartTask(recordOwner, recordReservation)
                .map_err(BrowserConnectionError::Owner)?;
        }
        if !bWasPoisoned && dictRegistry.fbReadPoisonPresence(recordOwner).map_err(BrowserConnectionError::Owner)? {
            let (_, sSessionId) = recordOwner.ftBorrowBrowserBinding();
            for recordSession in dictStore.dictSessionsByCredential.values()
                .filter(|recordSession| recordSession.sSessionId == sSessionId)
            {
                let _ = recordSession.recordPipelineClosure.send(());
            }
        }
        Ok(tSettlement)
    }

    /// Check a browser read after the ordinary session middleware. The
    /// middleware owns the activity timestamp. This grants no mutation.
    pub(crate) fn foptionalrecordCheckBrowserContainerRead(
        &self, dictRegistry: &RuntimeOwnershipRegistry, sContainerId: &str,
        sCredential: &str, identityLease: &LeaseIdentity,
    ) -> Result<Option<OwnershipSnapshot>, BrowserConnectionError> {
        let mut dictStore = self.lockStore.lock().map_err(|_| BrowserConnectionError::CredentialStoreUnavailable)?;
        let recordSession = dictStore.foptionalrecordBorrowActiveSessionForCredential(sCredential)
            .ok_or(BrowserConnectionError::InvalidCredential)?;
        let Some(recordOwner) = dictRegistry.foptionalrecordCaptureContainerOwner(sContainerId) else {
            return Ok(None);
        };
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession(recordSession.sSessionId.clone());
        if !dictRegistry.fbBrowserSessionOwnsLease(&recordOwner, &identityBrowser, identityLease)
            .map_err(BrowserConnectionError::Owner)? {
            return Err(BrowserConnectionError::Owner(OwnershipRegistryError::ForeignLease));
        }
        Ok(Some(recordOwner))
    }

    /// Check the socket's original credential immediately before dispatch.
    pub(crate) fn fbAuthorizeBrowserFrame(
        &self, dictRegistry: &RuntimeOwnershipRegistry, recordConnection: &BrowserConnection,
        sCredential: &str,
    ) -> Result<bool, BrowserBootstrapError> {
        let mut dictStore = self.lockStore.lock().map_err(|_| BrowserBootstrapError::PoisonedStore)?;
        let Some(sSession) = dictStore.foptionalsAuthenticateCredential(sCredential) else { return Ok(false); };
        Ok(dictRegistry.fbAllowBrowserFrame(recordConnection, &BrowserSessionIdentity::fidentityCreateSession(sSession)))
    }

    /// The caller retains the authorized canonical session and exclusive registry access.
    /// Revalidate custody before taking the store lock for the in-memory insertion.
    pub(crate) fn fnInsertAuthenticatedBrowserClaim(
        &self, dictRegistry: &mut RuntimeOwnershipRegistry, recordCanonicalSession: &JournalSession,
        identityOwnership: OwnershipIdentity, recordClaimTarget: &ClaimTargetObservation, sCredential: &str,
    ) -> Result<(), JournalOwnerError> {
        let (sName, _) = recordCanonicalSession.ftBorrowResourceIdentity();
        recordClaimTarget.fnRequireName(sName).map_err(JournalOwnerError::ClaimTarget)?;
        recordCanonicalSession.fnRevalidateCurrentResource().map_err(JournalOwnerError::Resource)?;
        self.fnCommitValidatedBrowserClaim(dictRegistry, recordCanonicalSession, identityOwnership, recordClaimTarget, sCredential)
    }

    /// Commit in registry, fixture admission, then browser store lock order.
    /// The caller has already checked the selected target and physical custody.
    fn fnCommitValidatedBrowserClaim(
        &self, dictRegistry: &mut RuntimeOwnershipRegistry, recordCanonicalSession: &JournalSession,
        identityOwnership: OwnershipIdentity, recordClaimTarget: &ClaimTargetObservation, sCredential: &str,
    ) -> Result<(), JournalOwnerError> {
        let (sName, identityResource) = recordCanonicalSession.ftBorrowResourceIdentity();
        recordCanonicalSession.fgenericWithCurrentClaimAdmission(|| {
            let mut lockStore = self.flockRequireOpenClaimStore().map_err(JournalOwnerError::BrowserClaim)?;
            let recordSession = lockStore.foptionalrecordBorrowActiveSessionForCredential(sCredential)
                .ok_or(JournalOwnerError::BrowserClaim(BrowserConnectionError::InvalidCredential))?;
            let identityBrowser = identityOwnership.fidentityBorrowBrowserSession();
            if identityBrowser.fbIsEmpty() || identityBrowser.fsBorrowSessionId() != recordSession.sSessionId {
                return Err(JournalOwnerError::BrowserClaim(BrowserConnectionError::ForeignClaimSession));
            }
            dictRegistry.fnRecordAdoptedOwnerWithContainerId(
                sName.clone(), identityResource.clone(), identityOwnership, None,
                recordClaimTarget.foptionalsBorrowClaimId().map(str::to_owned),
            ).map_err(JournalOwnerError::Registry)
        }).map_err(JournalOwnerError::Resource)?
    }

    /// Recheck the browser and its same-lease claim after the caller's metadata and
    /// lifecycle checks, under exclusive registry access. Request admission owns
    /// the credential's last-seen update. This only refreshes owner reconnect grace.
    pub(crate) fn fbRefreshBrowserSameLeaseClaim(
        &self, dictRegistry: &mut RuntimeOwnershipRegistry, recordOwner: &OwnershipSnapshot,
        sCredential: &str, identityLease: &LeaseIdentity,
    ) -> Result<bool, BrowserConnectionError> {
        let mut lockStore = self.flockRequireOpenClaimStore()?;
        let recordSession = lockStore.foptionalrecordBorrowActiveSessionForCredential(sCredential)
            .ok_or(BrowserConnectionError::InvalidCredential)?;
        let identitySession = BrowserSessionIdentity::fidentityCreateSession(recordSession.sSessionId.clone());
        dictRegistry.fbRefreshSameLeaseClaim(recordOwner, &identitySession, identityLease)
            .map_err(BrowserConnectionError::Owner)
    }

    /// Only the initial refusal decision. The caller must still close Council admission,
    /// settle external work, drain channels and recheck ownership before releasing.
    pub(crate) fn frecordObserveBrowserRelease<F>(
        &self, dictRegistry: &RuntimeOwnershipRegistry, recordOwner: &OwnershipSnapshot,
        sCredential: &str, identityLease: &LeaseIdentity, bForce: bool, dGraceSeconds: f64,
        genericObserve: F,
    ) -> Result<BrowserReleaseObservation, BrowserConnectionError>
    where F: FnOnce(&str) -> Option<ReleaseActivity>,
    {
        use BrowserReleaseObservation::*;
        let identityBrowser = {
            let mut lockStore = self.lockStore.lock().map_err(|_| BrowserConnectionError::CredentialStoreUnavailable)?;
            let recordSession = lockStore.foptionalrecordBorrowActiveSessionForCredential(sCredential)
                .ok_or(BrowserConnectionError::InvalidCredential)?;
            BrowserSessionIdentity::fidentityCreateSession(recordSession.sSessionId.clone())
        };
        if !dictRegistry.fbReleaseWouldBePermitted(recordOwner, &identityBrowser, identityLease)
            .map_err(BrowserConnectionError::Owner)? {
            return Ok(NotOwner);
        }
        let recordActivity = genericObserve(recordOwner.ftBorrowBrowserBinding().0)
            .ok_or(BrowserConnectionError::ReleaseActivityUnavailable)?;
        if recordActivity.bDurableTask || dictRegistry.fbHasLiveDurableTask(recordOwner)
            .map_err(BrowserConnectionError::Owner)?
        {
            return Ok(DurableTask);
        }
        if recordActivity.bGuardedMutation || self.lockStore.lock()
            .map_err(|_| BrowserConnectionError::CredentialStoreUnavailable)?
            .fbHasLiveMutationSupervisor(recordOwner.fsBorrowResourceName())
        {
            return Ok(GuardedMutation);
        }
        if recordActivity.bCouncilDriveOrLaunch { return Ok(CouncilDrive); }
        if recordActivity.bChatAnswer { return Ok(ChatAnswer); }
        if !bForce && dictRegistry.fbAgentIsLiveOnOwner(recordOwner, dGraceSeconds).map_err(BrowserConnectionError::Owner)? {
            return Ok(LiveAgent);
        }
        Ok(ReadyForDrain)
    }

    /// Check the prior outcome while the caller holds the registry lock.
    /// An acknowledgment conveys no permission to claim or launch.
    pub(crate) fn ftCheckBrowserStartRetry(
        &self, dictRegistry: &mut RuntimeOwnershipRegistry, sName: &ResourceName, sCredential: &str,
        optionalsAcknowledgement: Option<&str>,
    ) -> Result<(StartRetryObservation, bool), BrowserConnectionError> {
        let mut dictStore = self.lockStore.lock().map_err(|_| BrowserConnectionError::CredentialStoreUnavailable)?;
        let sSession = dictStore.foptionalsAuthenticateCredential(sCredential)
            .ok_or(BrowserConnectionError::InvalidCredential)?;
        let identitySession = BrowserSessionIdentity::fidentityCreateSession(sSession);
        Ok(dictRegistry.ftCheckPriorStartResult(sName, &identitySession, optionalsAcknowledgement))
    }

    /// Observe start progress while the caller holds the registry lock.
    /// An unlabeled pending observation precedes issuance and has no public result yet.
    pub(crate) fn frecordObserveBrowserStartPoll(
        &self, dictRegistry: &mut RuntimeOwnershipRegistry, sName: &ResourceName, sCredential: &str,
    ) -> Result<StartPollObservation, BrowserConnectionError> {
        let mut dictStore = self.lockStore.lock().map_err(|_| BrowserConnectionError::CredentialStoreUnavailable)?;
        let sSession = dictStore.foptionalsAuthenticateCredential(sCredential)
            .ok_or(BrowserConnectionError::InvalidCredential)?;
        let identitySession = BrowserSessionIdentity::fidentityCreateSession(sSession);
        Ok(dictRegistry.frecordObserveStartPoll(sName, Some(&identitySession)))
    }

    /// The caller holds the registry lock and has already authorized this reservation.
    /// Authenticate and attribute issuance together before any separate journal or launch work.
    pub(crate) fn frecordIssueBrowserStartTask(
        &self, dictRegistry: &mut RuntimeOwnershipRegistry, recordOwner: &OwnershipSnapshot,
        sCredential: &str, recordReservation: Arc<StartReservation>,
    ) -> Result<ReservedStartTask, BrowserConnectionError> {
        let mut dictStore = self.lockStore.lock().map_err(|_| BrowserConnectionError::CredentialStoreUnavailable)?;
        let sSession = dictStore.foptionalsAuthenticateCredential(sCredential)
            .ok_or(BrowserConnectionError::InvalidCredential)?;
        let identitySession = BrowserSessionIdentity::fidentityCreateSession(sSession);
        ReservedStartTask::frecordIssueForInitiator(dictRegistry, recordOwner, recordReservation, Some(&identitySession))
            .map_err(|errorIssue| match errorIssue {
                ReservedStartIssueError::Entropy => BrowserConnectionError::StartLabelUnavailable,
                ReservedStartIssueError::Owner(OwnershipRegistryError::ForeignStartSession) =>
                    BrowserConnectionError::ForeignStartSession,
                ReservedStartIssueError::Owner(errorOwner) => BrowserConnectionError::Owner(errorOwner),
            })
    }

    /// Check the browser lifecycle route under the registry lock. The handler rechecks the exact Start.
    pub(crate) fn fnRequireBrowserStartForCancel(
        &self, dictRegistry: &RuntimeOwnershipRegistry, sName: &ResourceName, sCredential: &str, identityLease: &LeaseIdentity,
    ) -> Result<(), BrowserConnectionError> {
        let mut dictStore = self.lockStore.lock().map_err(|_| BrowserConnectionError::CredentialStoreUnavailable)?;
        let sSession = dictStore.foptionalsAuthenticateCredential(sCredential)
            .ok_or(BrowserConnectionError::InvalidCredential)?;
        let identitySession = BrowserSessionIdentity::fidentityCreateSession(sSession);
        if !dictRegistry.fbCheckBrowserStartForCancel(sName, &identitySession, identityLease)
            .map_err(BrowserConnectionError::Owner)? {
            return Err(BrowserConnectionError::NoStartInProgress);
        }
        Ok(())
    }

    /// The caller holds the registry lock. Flag the exact task before separate journal and termination work.
    pub(crate) fn frecordMarkBrowserStartCancelRequested(
        &self, dictRegistry: &RuntimeOwnershipRegistry, recordOwner: &OwnershipSnapshot,
        sCredential: &str, recordReservation: &Arc<StartReservation>, recordTask: &mut ReservedStartTask,
        optionalsReservationLabel: Option<&str>,
    ) -> Result<BrowserStartCancelWait, BrowserConnectionError> {
        self.frecordMarkBrowserStartControlCancelRequested(dictRegistry, recordOwner, sCredential,
            recordReservation, recordTask.frecordBorrowControl(), optionalsReservationLabel)
    }

    /// The supervised worker retains the child. Cancel uses only its exact shared control.
    pub(crate) fn frecordMarkBrowserStartControlCancelRequested(
        &self, dictRegistry: &RuntimeOwnershipRegistry, recordOwner: &OwnershipSnapshot,
        sCredential: &str, recordReservation: &Arc<StartReservation>, recordControl: &ReservedStartControl,
        optionalsReservationLabel: Option<&str>,
    ) -> Result<BrowserStartCancelWait, BrowserConnectionError> {
        let mut dictStore = self.lockStore.lock().map_err(|_| BrowserConnectionError::CredentialStoreUnavailable)?;
        let sSession = dictStore.foptionalsAuthenticateCredential(sCredential)
            .ok_or(BrowserConnectionError::InvalidCredential)?;
        dictRegistry.fnRequireCurrentStartReservation(recordOwner, recordReservation)
            .map_err(BrowserConnectionError::Owner)?;
        let (_, sOwnerSession) = recordOwner.ftBorrowBrowserBinding();
        if !sOwnerSession.is_empty() && sOwnerSession != sSession {
            return Err(BrowserConnectionError::ForeignStartSession);
        }
        let sCurrentLabel = recordControl.fsBorrowReservationLabel(recordReservation)
            .map_err(BrowserConnectionError::StartTask)?;
        if optionalsReservationLabel.is_some_and(|sLabel| !sLabel.is_empty() && sLabel != sCurrentLabel) {
            return Err(BrowserConnectionError::StaleStartLabel);
        }
        let recordObservation = dictRegistry.frecordCaptureStartCancelObservation(recordOwner, recordReservation)
            .map_err(BrowserConnectionError::Owner)?;
        let sReservationLabel = sCurrentLabel.to_owned();
        recordControl.fnMarkCancelRequested(recordReservation).map_err(BrowserConnectionError::StartTask)?;
        Ok(BrowserStartCancelWait { sName: recordOwner.fsBorrowResourceName().clone(), sReservationLabel,
            recordObservation, optionalrecordCompletion: recordControl.foptionalrecordCloneCompletion() })
    }

    pub fn fbValidateCredential(&self, sCredential: &str) -> Result<bool, BrowserBootstrapError> {
        Ok(self.foptionalsAuthenticateCredential(sCredential)?.is_some())
    }

    /// The caller supplies in-memory settings and owns this future. Shutdown
    /// cancels either a sleep or a lock wait, never a synchronous commit.
    pub(crate) async fn fnRunSessionEvaluator(
        &self, lockRegistry: &tokio::sync::Mutex<RuntimeOwnershipRegistry>,
        recordShutdown: tokio::sync::oneshot::Receiver<()>, recordCadence: Duration,
        dReconnectSeconds: f64, ftReadLimits: impl Fn() -> (f64, f64),
        fsWallClockIso: impl Fn() -> String,
    ) -> Result<(), BrowserBootstrapError> {
        let futureEvaluate = async {
            loop {
                tokio::time::sleep(recordCadence).await;
                let listExpired = {
                    let mut lockHeld = lockRegistry.lock().await;
                    self.flistBeginSessionSweep(&mut lockHeld, dReconnectSeconds,
                        &ftReadLimits, sessionEnding::fsDescribeDisconnect, &fsWallClockIso())?
                };
                for recordObserved in listExpired {
                    let (sCap, sIdle) = sessionEnding::ftDescribeExpiry(&recordObserved);
                    let _ = self.foptionalrecordCommitSessionExpiry(
                        lockRegistry, &recordObserved, &sCap, &sIdle, &fsWallClockIso).await?;
                }
            }
        };
        tokio::select! {
            biased;
            _ = recordShutdown => Ok(()),
            resultEvaluation = futureEvaluate => resultEvaluation,
        }
    }

    /// End disconnected sessions first. Only the remaining expiry observations
    /// need a later commit and possible socket closure by the caller.
    pub(crate) fn flistBeginSessionSweep(
        &self, dictRegistry: &mut RuntimeOwnershipRegistry, dWindowSeconds: f64,
        ftReadLimits: impl Fn() -> (f64, f64), fsDescribeDisconnect: impl Fn(&str) -> String,
        sWallClockIso: &str,
    ) -> Result<Vec<BrowserSessionExpiry>, BrowserBootstrapError> {
        for recordOwner in dictRegistry.flistCaptureReconnectTimeouts(dWindowSeconds) {
            let (sName, sSessionId) = recordOwner.ftBorrowBrowserBinding();
            let sMessage = fsDescribeDisconnect(sName);
            self.fbOrphanAfterDisconnect(dictRegistry, &recordOwner, sSessionId, dWindowSeconds, &sMessage, sWallClockIso)?;
        }
        let (dCapSeconds, dIdleLimitSeconds) = ftReadLimits();
        self.flistDetectSessionExpiries(dictRegistry, dCapSeconds, dIdleLimitSeconds)
    }

    /// The caller supplies one pair of resolved settings for the whole pass.
    pub(crate) fn flistDetectSessionExpiries(
        &self, dictRegistry: &RuntimeOwnershipRegistry, dCapSeconds: f64, dIdleLimitSeconds: f64,
    ) -> Result<Vec<BrowserSessionExpiry>, BrowserBootstrapError> {
        let dictStore = self.lockStore.lock().map_err(|_| BrowserBootstrapError::PoisonedStore)?;
        if dictStore.bClosed { return Err(BrowserBootstrapError::Closed); }
        Ok(dictStore.flistDetectSessionExpiries(dictRegistry, Instant::now(), dCapSeconds, dIdleLimitSeconds))
    }

    /// Capture owners before the asynchronous pipeline read. Read guarded work
    /// synchronously on return. Each result describes only its captured owner.
    pub(crate) async fn flistObserveIdleSweep<F, G, T>(
        &self, lockRegistry: &tokio::sync::Mutex<RuntimeOwnershipRegistry>,
        genericReadPipelines: F, genericReadGuardedWork: G,
        dGraceSeconds: f64, dPresenceSeconds: f64,
    ) -> Vec<(OwnershipSnapshot, Result<bool, BrowserConnectionError>)>
    where F: FnOnce(Vec<ResourceName>) -> T, G: FnOnce() -> BTreeSet<ResourceName>,
          T: Future<Output = BTreeMap<ResourceName, bool>>,
    {
        let listOwners = lockRegistry.lock().await.flistCaptureIdleSweepOwners();
        let listNames = listOwners.iter().map(|recordOwner| recordOwner.fsBorrowResourceName().clone()).collect();
        let dictRunning = genericReadPipelines(listNames).await;
        let dictRegistry = lockRegistry.lock().await;
        let setGuarded = genericReadGuardedWork();
        listOwners.into_iter().map(|recordOwner| {
            let resultEligible = self.fbMayPrepareIdleReap(&dictRegistry, &recordOwner,
                &dictRunning, &setGuarded, dGraceSeconds, dPresenceSeconds);
            (recordOwner, resultEligible)
        }).collect()
    }

    /// Initial check for a hub with idle reaping enabled. The caller supplies current
    /// name-keyed work observations and must still settle terminals, check the journal
    /// and repeat eligibility and ownership checks after waits.
    pub(crate) fn fbMayPrepareIdleReap(
        &self, dictRegistry: &RuntimeOwnershipRegistry, recordOwner: &OwnershipSnapshot,
        dictPipelineRunning: &BTreeMap<ResourceName, bool>, setGuardedWork: &BTreeSet<ResourceName>,
        dGraceSeconds: f64, dPresenceSeconds: f64,
    ) -> Result<bool, BrowserConnectionError> {
        if !dictRegistry.fbOwnerIsReapable(recordOwner, dGraceSeconds).map_err(BrowserConnectionError::Owner)? {
            return Ok(false);
        }
        let sName = recordOwner.fsBorrowResourceName();
        if dictPipelineRunning.get(sName) != Some(&false) || setGuardedWork.contains(sName) {
            return Ok(false);
        }
        let recordActivity = dictRegistry.frecordReadBrowserActivity(recordOwner).map_err(BrowserConnectionError::Owner)?;
        let dictStore = self.lockStore.lock().map_err(|_| BrowserConnectionError::CredentialStoreUnavailable)?;
        if dictStore.bClosed { return Err(BrowserConnectionError::ShuttingDown); }
        if dictStore.fbHasLiveMutationSupervisor(sName) { return Ok(false); }
        let (_, sSessionId) = recordOwner.ftBorrowBrowserBinding();
        let bBeforeFirstSocket = recordActivity.optionalrecordLastChange.is_none()
            && recordActivity.optionalrecordOrphanedSince.is_none();
        Ok(!(bBeforeFirstSocket && dictStore.fbObserveBrowserPresence(sSessionId, Instant::now(), dPresenceSeconds)))
    }

    /// A reconnect or owner replacement while waiting cancels the orphan transition.
    /// The caller supplies the evaluator's window, independent of the client retry schedule.
    pub(crate) fn fbOrphanAfterDisconnect(
        &self, dictRegistry: &mut RuntimeOwnershipRegistry, recordOwner: &OwnershipSnapshot,
        sSessionId: &str, dWindowSeconds: f64, sMessage: &str, sWallClockIso: &str,
    ) -> Result<bool, BrowserBootstrapError> {
        let mut dictStore = self.lockStore.lock().map_err(|_| BrowserBootstrapError::PoisonedStore)?;
        if dictStore.bClosed { return Err(BrowserBootstrapError::Closed); }
        let Ok(recordActivity) = dictRegistry.frecordReadBrowserActivity(recordOwner) else { return Ok(false); };
        if !recordActivity.fbIsPastReconnectWindow(Instant::now(), dWindowSeconds) {
            return Ok(false);
        }
        Ok(dictStore.fbCommitBrowserOrphan(dictRegistry, recordOwner, sSessionId, sMessage, sWallClockIso))
    }

    /// Recheck under both locks. Notify only the committed session's listeners
    /// after unlocking. Each socket still owns its disconnect accounting.
    pub(crate) async fn foptionalrecordCommitSessionExpiry(
        &self, lockRegistry: &tokio::sync::Mutex<RuntimeOwnershipRegistry>, recordObserved: &BrowserSessionExpiry,
        sCapMessage: &str, sIdleMessage: &str, fsWallClockIso: impl Fn() -> String,
    ) -> Result<Option<BrowserSessionExpiry>, BrowserBootstrapError> {
        let mut dictRegistry = lockRegistry.lock().await;
        let sWallClockIso = fsWallClockIso();
        let mut dictStore = self.lockStore.lock().map_err(|_| BrowserBootstrapError::PoisonedStore)?;
        if dictStore.bClosed { return Err(BrowserBootstrapError::Closed); }
        let Some(recordCurrent) = dictStore.flistDetectSessionExpiries(
            &dictRegistry, Instant::now(), recordObserved.dCapSeconds, recordObserved.dIdleLimitSeconds,
        ).into_iter().find(|recordExpiry| recordExpiry.sSessionId == recordObserved.sSessionId)
        else { return Ok(None); };
        let sSessionId = &recordCurrent.sSessionId;
        let sMessage = if recordCurrent.bReachedCap { sCapMessage } else { sIdleMessage };
        let listSignals = match (&recordObserved.optionalrecordOwner, &recordCurrent.optionalrecordOwner) {
            (Some(recordOwner), Some(_)) => {
                if !dictStore.fbCommitBrowserOrphan(&mut dictRegistry, recordOwner, sSessionId, sMessage, &sWallClockIso) {
                    return Ok(None);
                }
                dictStore.dictSessionsByCredential.values()
                    .filter(|recordSession| recordSession.sSessionId == *sSessionId)
                    .flat_map(|recordSession| [recordSession.recordPipelineClosure.clone(),
                        recordSession.recordTerminalClosure.clone()]).collect::<Vec<_>>()
            }
            (None, None) => {
                dictStore.fbRevokeSession(sSessionId, sMessage, &sWallClockIso);
                Vec::new()
            }
            _ => return Ok(None),
        };
        drop(dictStore);
        drop(dictRegistry);
        for recordSignal in listSignals {
            let _ = recordSignal.send(());
        }
        Ok(Some(recordCurrent))
    }

    /// The lifecycle caller supplies its actual ending notice/clock; no clock policy here.
    pub fn fbRevokeSessionWithNotice(&self, sSessionId: &str, sMessage: &str, sWallClockIso: &str)
        -> Result<bool, BrowserBootstrapError>
    {
        if sSessionId.is_empty() { return Ok(false); }
        let mut dictStore = self.lockStore.lock().map_err(|_| BrowserBootstrapError::PoisonedStore)?;
        if dictStore.bClosed { return Ok(false); }
        Ok(dictStore.fbRevokeSession(sSessionId, sMessage, sWallClockIso))
    }

    pub fn fnExpireCapabilitiesForSession(&self, sSessionId: &str) -> Result<(), BrowserBootstrapError> {
        let mut dictStore = self.lockStore.lock().map_err(|_| BrowserBootstrapError::PoisonedStore)?;
        if dictStore.bClosed || sSessionId.is_empty() { return Ok(()); }
        dictStore.fnExpireSessionCapabilities(sSessionId);
        Ok(())
    }

    pub fn fbSessionIsRemote(&self, sSessionId: &str) -> Result<bool, BrowserBootstrapError> {
        let dictStore = self.lockStore.lock().map_err(|_| BrowserBootstrapError::PoisonedStore)?;
        if dictStore.bClosed { return Ok(false); }
        Ok(dictStore.dictSessionsByCredential.values().any(|recordSession|
            recordSession.sSessionId == sSessionId && recordSession.bRemoteSession))
    }

    pub fn fnClose(&self) -> Result<(), BrowserBootstrapError> {
        let mut dictStore = self.lockStore.lock().map_err(|_| BrowserBootstrapError::PoisonedStore)?;
        dictStore.bClosed = true;
        dictStore.dictCapabilities.clear();
        dictStore.dictSessionsByCredential.clear();
        Ok(())
    }
}

mod entropySystem {
    use std::io;
    #[allow(unsafe_code)]
    pub(super) fn fnFillBootstrapEntropy(baTarget: &mut [u8]) -> io::Result<()> {
        if !matches!(baTarget.len(), 16 | 32) {
            return Err(io::Error::new(io::ErrorKind::InvalidInput, "unsupported bootstrap entropy size"));
        }
        // Exclusive initialized memory; OS owns no descriptor and returns no partial success.
        let iStatus = unsafe { libc::getentropy(baTarget.as_mut_ptr().cast(), baTarget.len()) };
        if iStatus == 0 { Ok(()) } else { Err(io::Error::last_os_error()) }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use vaibify_domain::operationJournal::JournalInteger;
    use vaibify_domain::ownershipIdentity::{OwnershipIdentity, S_NO_PRIOR_OWNER};
    use vaibify_domain::resourceIdentity::ResourceId;

    fn fiCreateTransferGeneration(sDecimal: &str) -> LeaseGeneration {
        LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal(sDecimal).unwrap())
    }

    fn ftCreateTransferOwner(iGeneration: &LeaseGeneration) -> (RuntimeOwnershipRegistry, ResourceName, ResourceId) {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let sName = ResourceName::fsCreate("fixture-owner".into());
        let identityResource = ResourceId::fidentityCreateId("opaque-resource-id".into());
        dictRegistry.fnRecordAdoptedOwner(sName.clone(), identityResource.clone(), OwnershipIdentity::fidentityRecordOwnership(
            LeaseIdentity::fidentityCreateLease(S_NO_PRIOR_OWNER.into()), LeaseIdentity::fidentityCreateLease("fixture-lease".into()),
            iGeneration.clone(), BrowserSessionIdentity::fidentityCreateSession("fixture-session".into()),
        ), None).unwrap();
        (dictRegistry, sName, identityResource)
    }

    #[test]
    fn fnDescribeTheNamedOwnerAndMintOnlyForItsExactLiveGeneration() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let iGeneration = fiCreateTransferGeneration("1208925819614629174706176");
        let iSuccessor = fiCreateTransferGeneration("1208925819614629174706177");
        let (mut dictRegistry, sName, identityResource) = ftCreateTransferOwner(&iGeneration);
        let (iDescribedGeneration, optionalsCapability) = recordEngine.ftDescribeOrMintTransferCapability(
            &dictRegistry, &sName, None).unwrap();
        assert_eq!(iDescribedGeneration, iGeneration);
        assert!(optionalsCapability.is_none());
        assert!(matches!(recordEngine.ftDescribeOrMintTransferCapability(
            &dictRegistry, &ResourceName::fsCreate("../fixture-owner".into()), None), Err(HostTransferError::InvalidName)));
        assert!(matches!(recordEngine.ftDescribeOrMintTransferCapability(
            &dictRegistry, &ResourceName::fsCreate(identityResource.fsBorrowId().into()), None), Err(HostTransferError::Unowned)));
        for sInvalid in ["0", "-1", "-1208925819614629174706177"] {
            assert!(matches!(recordEngine.ftDescribeOrMintTransferCapability(
                &dictRegistry, &sName, Some(&fiCreateTransferGeneration(sInvalid))), Err(HostTransferError::InvalidGeneration)));
        }
        assert!(matches!(recordEngine.ftDescribeOrMintTransferCapability(
            &dictRegistry, &sName, Some(&iSuccessor)), Err(HostTransferError::StaleGeneration)));
        assert!(recordEngine.lockStore.lock().unwrap().dictCapabilities.is_empty());

        let (iMintedGeneration, optionalsCapability) = recordEngine.ftDescribeOrMintTransferCapability(
            &dictRegistry, &sName, Some(&iGeneration)).unwrap();
        let sCapability = optionalsCapability.unwrap();
        assert_eq!(iMintedGeneration, iGeneration);
        let recordPrior = dictRegistry.frecordCaptureOwnership(&sName, &identityResource).unwrap();
        dictRegistry.frecordReplaceAdoptedOwnership(&recordPrior, OwnershipIdentity::fidentityRecordOwnership(
            LeaseIdentity::fidentityCreateLease("fixture-lease".into()),
            LeaseIdentity::fidentityCreateLease("successor-lease".into()),
            iSuccessor.clone(), BrowserSessionIdentity::fidentityCreateSession("successor-session".into()),
        )).unwrap();
        assert!(matches!(recordEngine.ftDescribeOrMintTransferCapability(
            &dictRegistry, &sName, Some(&iGeneration)), Err(HostTransferError::StaleGeneration)));
        assert_eq!(recordEngine.ftDescribeOrMintTransferCapability(&dictRegistry, &sName, None).unwrap().0, iSuccessor);
        assert_eq!(recordEngine.foptionaltReadEligibleTransfer(sCapability.fsBorrowCapability(), 0.0).unwrap(),
            Some((sName, iGeneration)));
        assert_eq!(recordEngine.lockStore.lock().unwrap().dictCapabilities.len(), 1);
    }

    #[test]
    fn fnRequireArmedTransferTimeWithoutConsumingTheEligibleCapability() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let iGeneration = fiCreateTransferGeneration("7");
        let (dictRegistry, sName, _) = ftCreateTransferOwner(&iGeneration);
        let sBootstrap = recordEngine.foptionalsMintBootstrapCapability(false).unwrap().unwrap();
        assert!(recordEngine.foptionaltReadEligibleTransfer(sBootstrap.fsBorrowCapability(), f64::INFINITY).unwrap().is_none());
        assert!(recordEngine.foptionaltReadEligibleTransfer("fixture-unknown", 30.0).unwrap().is_none());
        assert!(recordEngine.foptionalrecordRedeemCapability(sBootstrap.fsBorrowCapability()).unwrap().is_some());

        for (recordAge, dHeadroom, bExpired, bInsufficient) in [
            (Duration::from_secs(270) - Duration::from_nanos(1), 30.0, false, false),
            (Duration::from_secs(270), 30.0, false, false),
            (Duration::from_secs(270) + Duration::from_nanos(1), 30.0, false, true),
            (Duration::from_secs(300) - Duration::from_nanos(1), 0.0, false, false),
            (Duration::from_secs(300), 0.0, true, false),
            (Duration::from_secs(300), f64::NAN, true, false),
            (Duration::ZERO, f64::INFINITY, false, true),
            (Duration::ZERO, 1.0e300, false, true),
            (Duration::from_secs(299), f64::NEG_INFINITY, false, false),
            (Duration::from_secs(299), -1.0, false, false),
            (Duration::from_secs(299), f64::NAN, false, false),
        ] {
            let (_, optionalsCapability) = recordEngine.ftDescribeOrMintTransferCapability(
                &dictRegistry, &sName, Some(&iGeneration)).unwrap();
            let sCapability = optionalsCapability.unwrap();
            assert_eq!(sCapability.fsBorrowCapability().len(), 43);
            assert!(recordEngine.foptionalrecordRedeemCapability(sCapability.fsBorrowCapability()).unwrap().is_none());
            let mut dictStore = recordEngine.lockStore.lock().unwrap();
            let sCapability = sCapability.fsBorrowCapability();
            let recordMinted = dictStore.dictCapabilities[sCapability].recordMinted;
            let resultEligible = foptionaltReadEligibleTransferLocked(
                &mut dictStore, sCapability, recordMinted + recordAge, dHeadroom);
            if bExpired || bInsufficient {
                assert!(matches!(&resultEligible, Err(HostTransferError::Expired) if bExpired)
                    || matches!(&resultEligible, Err(HostTransferError::InsufficientHeadroom) if bInsufficient));
                assert!(dictStore.dictCapabilities[sCapability].recordState == BootstrapCapabilityState::Expired);
                assert!(matches!(foptionaltReadEligibleTransferLocked(&mut dictStore, sCapability, recordMinted, 0.0),
                    Err(HostTransferError::Expired)));
            } else {
                let tTarget = (sName.clone(), iGeneration.clone());
                assert_eq!(resultEligible.unwrap().as_ref(), Some(&tTarget));
                assert_eq!(foptionaltReadEligibleTransferLocked(
                    &mut dictStore, sCapability, recordMinted + recordAge, dHeadroom).unwrap(), Some(tTarget));
                assert!(dictStore.dictCapabilities[sCapability].recordState == BootstrapCapabilityState::Armed);
            }
        }
    }

    #[test]
    fn fnCountArmedTransfersAgainstBootstrapCapacityButKeepTheHostMintPath() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let iGeneration = fiCreateTransferGeneration("1");
        let (dictRegistry, sName, _) = ftCreateTransferOwner(&iGeneration);
        for _ in 1..I_ARMED_BOOTSTRAP_CAP {
            assert!(recordEngine.foptionalsMintBootstrapCapability(false).unwrap().is_some());
        }
        let (_, optionalsFirst) = recordEngine.ftDescribeOrMintTransferCapability(
            &dictRegistry, &sName, Some(&iGeneration)).unwrap();
        assert!(recordEngine.foptionalsMintBootstrapCapability(false).unwrap().is_none());
        let (_, optionalsSecond) = recordEngine.ftDescribeOrMintTransferCapability(
            &dictRegistry, &sName, Some(&iGeneration)).unwrap();
        let sFirst = optionalsFirst.unwrap();
        let sSecond = optionalsSecond.unwrap();
        assert!(sFirst.fsBorrowCapability() != sSecond.fsBorrowCapability());
        assert!(matches!(recordEngine.foptionaltReadEligibleTransfer(sFirst.fsBorrowCapability(), f64::INFINITY),
            Err(HostTransferError::InsufficientHeadroom)));
        assert!(recordEngine.foptionalsMintBootstrapCapability(false).unwrap().is_none());
        assert!(matches!(recordEngine.foptionaltReadEligibleTransfer(sSecond.fsBorrowCapability(), f64::INFINITY),
            Err(HostTransferError::InsufficientHeadroom)));
        assert!(recordEngine.foptionalsMintBootstrapCapability(false).unwrap().is_some());
    }

    #[test]
    fn fnDetectInclusiveExpiryUsingOnlyTheOldestAndFreshestActiveClocks() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordStart = Instant::now();
        let recordNow = recordStart + Duration::from_secs(12);
        let mut dictStore = recordEngine.lockStore.lock().unwrap();
        for (iIndex, iCreated, iSeen, bActive, dReportedWarningFraction) in [
            (0, 3000, 4000, true, 0.90), (1, 1500, 5000, true, 0.75),
            (2, 2000, 9250, true, 0.0), (3, 0, 12000, false, 0.95),
        ] {
            dictStore.dictSessionsByCredential.insert(format!("fixture-{iIndex}"), NativeBrowserSession {
                sSessionId: "shared".into(), bActive, bRemoteSession: true, dReportedWarningFraction,
                recordPipelineClosure: broadcast::channel(1).0, recordTerminalClosure: broadcast::channel(1).0,
                recordCreated: recordStart + Duration::from_millis(iCreated),
                recordLastSeen: recordStart + Duration::from_millis(iSeen),
                sEndedMessage: String::new(), sEndedWallClockIso: String::new(),
            });
        }
        let recordBefore = recordNow - Duration::from_nanos(1);
        assert!(dictStore.flistDetectSessionExpiries(&dictRegistry, recordBefore, 10.5, 2.75).is_empty());
        for (dCap, dIdle, bReachedCap) in [
            (10.5, f64::INFINITY, true), (f64::INFINITY, 2.75, false), (10.5, 2.75, true),
        ] {
            let listExpired = dictStore.flistDetectSessionExpiries(&dictRegistry, recordNow, dCap, dIdle);
            assert_eq!(listExpired.len(), 1);
            let recordExpiry = &listExpired[0];
            assert!(recordExpiry.sSessionId == "shared" && recordExpiry.optionalrecordOwner.is_none());
            assert_eq!(recordExpiry.bReachedCap, bReachedCap);
            assert_eq!((recordExpiry.dAgeSeconds, recordExpiry.dIdleSeconds), (10.5, 2.75));
            assert_eq!(recordExpiry.dReportedWarningFraction, 0.90);
        }
    }

    #[tokio::test]
    async fn fnAdoptAnAuthenticatedClaimWithoutRefreshingCredentialLifetime() {
        use crate::dockerContainerRead::ClaimProjectMode;
        use crate::journalJsonNumber::JournalIntegerDigitPolicy;
        use crate::journalResourceLease::fixtures::JournalMutationFixture;
        use crate::journalSession::JournalSession;
        use crate::journalSnapshotClassification::JournalJsonDiagnosticProfile;

        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let recordCapability = recordEngine.foptionalsMintBootstrapCapability(false).unwrap().unwrap();
        let recordIssued = recordEngine.foptionalrecordRedeemCapability(recordCapability.fsBorrowCapability()).unwrap().unwrap();
        let sCredential = recordIssued.fsBorrowCredential();
        let recordLastSeen = Instant::now() - Duration::from_secs(10);
        let recordCreated = recordLastSeen - Duration::from_secs(60);
        {
            let mut dictStore = recordEngine.lockStore.lock().unwrap();
            let recordBrowser = dictStore.dictSessionsByCredential.get_mut(sCredential).unwrap();
            recordBrowser.recordCreated = recordCreated;
            recordBrowser.recordLastSeen = recordLastSeen;
            recordBrowser.dReportedWarningFraction = 0.75;
        }
        let recordFixture = JournalMutationFixture::frecordCreate();
        let recordSession = JournalSession::frecordCreate(recordFixture.frecordAcquire().unwrap(),
            JournalIntegerDigitPolicy::frecordCreate(4300).unwrap(), JournalJsonDiagnosticProfile::Cpython313Plus);
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let identityOwnership = OwnershipIdentity::fidentityRecordOwnership(
            LeaseIdentity::fidentityCreateLease(S_NO_PRIOR_OWNER.into()),
            LeaseIdentity::fidentityCreateLease("fixture-lease".into()), fiCreateTransferGeneration("7"),
            BrowserSessionIdentity::fidentityCreateSession(recordIssued.fsBorrowSessionId().into()),
        );
        let sName = recordSession.ftBorrowResourceIdentity().0.clone();
        let recordHosted = ClaimTargetObservation::frecordObserve(sName.clone(), ClaimProjectMode::Host).await.unwrap();
        let recordUnavailable = ClaimTargetObservation::frecordObserve(
            sName.clone(), ClaimProjectMode::Container(None),
        ).await.unwrap();
        let recordOwner = CanonicalJournalOwner::frecordAdoptAuthenticatedBrowserClaim(
            recordSession, &mut dictRegistry, identityOwnership.clone(), &recordHosted, &recordEngine, sCredential,
        ).unwrap();
        let recordObserved = recordEngine.foptionalrecordCheckBrowserContainerRead(
            &dictRegistry, sName.fsBorrowName(), sCredential,
            &LeaseIdentity::fidentityCreateLease("fixture-lease".into()),
        ).unwrap().unwrap();
        assert_eq!(recordObserved.fsBorrowResourceName(), &sName);
        let recordSession = recordOwner.frecordTakeCurrentSession(&dictRegistry).unwrap();
        let errorDuplicate = CanonicalJournalOwner::frecordAdoptAuthenticatedBrowserClaim(
            recordSession, &mut dictRegistry, identityOwnership, &recordUnavailable, &recordEngine, sCredential,
        ).unwrap_err();
        assert!(!errorDuplicate.fbDidInsertRegistryRecord());
        let dictStore = recordEngine.lockStore.lock().unwrap();
        let recordBrowser = &dictStore.dictSessionsByCredential[sCredential];
        assert_eq!((recordBrowser.recordCreated, recordBrowser.recordLastSeen, recordBrowser.dReportedWarningFraction),
            (recordCreated, recordLastSeen, 0.75));
        drop(dictStore);
        recordFixture.fnDisposeUncertainLease(errorDuplicate.frecordRecoverSession().frecordIntoLease());
        recordFixture.fnRemove();
    }

    #[tokio::test]
    async fn fnRefuseFirstClaimWhenAdmissionIsRevokedAfterPhysicalValidation() {
        use crate::dockerContainerRead::ClaimProjectMode;
        use crate::journalJsonNumber::JournalIntegerDigitPolicy;
        use crate::journalResourceLease::{
            fixtures::JournalMutationFixture, operatingSystem::fnAcquireCanonicalLock, JournalResourceRefusal,
        };
        use crate::journalSnapshotClassification::JournalJsonDiagnosticProfile;

        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let recordCapability = recordEngine.foptionalsMintBootstrapCapability(false).unwrap().unwrap();
        let recordIssued = recordEngine.foptionalrecordRedeemCapability(recordCapability.fsBorrowCapability()).unwrap().unwrap();
        let sCredential = recordIssued.fsBorrowCredential();
        let identityOwnership = OwnershipIdentity::fidentityRecordOwnership(
            LeaseIdentity::fidentityCreateLease(S_NO_PRIOR_OWNER.into()),
            LeaseIdentity::fidentityCreateLease("fixture-lease".into()), fiCreateTransferGeneration("1"),
            BrowserSessionIdentity::fidentityCreateSession(recordIssued.fsBorrowSessionId().into()),
        );
        let recordFixture = JournalMutationFixture::frecordCreate();
        let recordSession = JournalSession::frecordCreate(recordFixture.frecordAcquire().unwrap(),
            JournalIntegerDigitPolicy::frecordCreate(4300).unwrap(), JournalJsonDiagnosticProfile::Cpython313Plus);
        let (sName, identityResource) = recordSession.ftBorrowResourceIdentity();
        let recordTarget = ClaimTargetObservation::frecordObserve(sName.clone(), ClaimProjectMode::Host).await.unwrap();
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let fileContender = std::fs::File::open(recordFixture.pathControl.join("locks/fixture-owner.lock")).unwrap();

        recordTarget.fnRequireName(sName).unwrap();
        recordSession.fnRevalidateCurrentResource().unwrap();
        recordFixture.fnRevoke();
        let resultClaim = recordEngine.fnCommitValidatedBrowserClaim(
            &mut dictRegistry, &recordSession, identityOwnership, &recordTarget, sCredential,
        );
        assert!(matches!(resultClaim, Err(JournalOwnerError::Resource(errorResource))
            if errorResource.optionalerrorRefusal == Some(JournalResourceRefusal::StaleAdmission)));
        assert!(matches!(dictRegistry.frecordCaptureOwnership(sName, identityResource), Err(OwnershipRegistryError::MissingOwner)));
        assert_eq!(fnAcquireCanonicalLock(&fileContender).unwrap_err().kind(), io::ErrorKind::WouldBlock);
        recordFixture.fnDisposeUncertainLease(recordSession.frecordIntoLease());
        recordFixture.fnRemove();
    }

    fn ftCreateBoundBrowserOwner() -> (BrowserBootstrapEngine, BootstrapIssuedSession,
        RuntimeOwnershipRegistry, OwnershipSnapshot, LeaseIdentity) {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let sCapability = recordEngine.foptionalsMintBootstrapCapability(false).unwrap().unwrap();
        let recordIssued = recordEngine.foptionalrecordRedeemCapability(sCapability.fsBorrowCapability()).unwrap().unwrap();
        let (mut dictRegistry, sName, identityResource) = ftCreateTransferOwner(&fiCreateTransferGeneration("7"));
        let recordPrior = dictRegistry.frecordCaptureOwnership(&sName, &identityResource).unwrap();
        let identityLease = LeaseIdentity::fidentityCreateLease("fixture-lease".into());
        let recordOwner = dictRegistry.frecordReplaceAdoptedOwnership(&recordPrior, OwnershipIdentity::fidentityRecordOwnership(
            identityLease.clone(), identityLease.clone(), fiCreateTransferGeneration("8"),
            BrowserSessionIdentity::fidentityCreateSession(recordIssued.fsBorrowSessionId().into()),
        )).unwrap();
        (recordEngine, recordIssued, dictRegistry, recordOwner, identityLease)
    }

    #[test]
    fn fnReadTheLatestActivePresenceWithoutRefreshingAnyCredential() {
        let (recordEngine, recordIssued, _, _, _) = ftCreateBoundBrowserOwner();
        let sCapability = recordEngine.foptionalsMintBootstrapCapability(false).unwrap().unwrap();
        let recordOther = recordEngine.foptionalrecordRedeemCapability(sCapability.fsBorrowCapability()).unwrap().unwrap();
        let sSessionId = recordIssued.fsBorrowSessionId();
        let mut dictStore = recordEngine.lockStore.lock().unwrap();
        let recordSeen = Instant::now();
        let recordDeadline = recordSeen + Duration::from_millis(15250);
        dictStore.dictSessionsByCredential.get_mut(recordIssued.fsBorrowCredential()).unwrap().recordLastSeen = recordSeen;
        assert!(dictStore.fbObserveBrowserPresence(sSessionId, recordDeadline - Duration::from_nanos(1), 15.25));
        assert!(!dictStore.fbObserveBrowserPresence(sSessionId, recordDeadline, 15.25));
        assert_eq!(dictStore.dictSessionsByCredential[recordIssued.fsBorrowCredential()].recordLastSeen, recordSeen);
        let recordPeer = dictStore.dictSessionsByCredential.get_mut(recordOther.fsBorrowCredential()).unwrap();
        recordPeer.recordLastSeen = recordDeadline;
        assert!(!dictStore.fbObserveBrowserPresence(sSessionId, recordDeadline, 15.25));
        dictStore.dictSessionsByCredential.get_mut(recordOther.fsBorrowCredential()).unwrap().sSessionId = sSessionId.into();
        assert!(dictStore.fbObserveBrowserPresence(sSessionId, recordDeadline, 15.25));
        dictStore.dictSessionsByCredential.get_mut(recordOther.fsBorrowCredential()).unwrap().bActive = false;
        assert!(!dictStore.fbObserveBrowserPresence(sSessionId, recordDeadline, 15.25));
        dictStore.dictSessionsByCredential.get_mut(recordIssued.fsBorrowCredential()).unwrap().sSessionId.clear();
        assert!(!dictStore.fbObserveBrowserPresence("", recordSeen, 15.25));
    }

    #[test]
    fn fnRequireCurrentIdleWorkObservationsForTheExactProjectName() {
        let (recordEngine, recordIssued, mut dictRegistry, recordOwner, _) = ftCreateBoundBrowserOwner();
        let sName = ResourceName::fsCreate("fixture-owner".into());
        let sOther = ResourceName::fsCreate("opaque-resource-id".into());
        let mut dictRunning = BTreeMap::from([(sOther.clone(), false)]);
        let mut setGuarded = BTreeSet::new();
        assert_eq!(recordEngine.fbMayPrepareIdleReap(&dictRegistry, &recordOwner, &dictRunning, &setGuarded, 0.0, 0.0), Ok(false));
        dictRunning.insert(sName.clone(), true);
        assert_eq!(recordEngine.fbMayPrepareIdleReap(&dictRegistry, &recordOwner, &dictRunning, &setGuarded, 0.0, 0.0), Ok(false));
        dictRunning.insert(sName.clone(), false);
        setGuarded.insert(sName.clone());
        assert_eq!(recordEngine.fbMayPrepareIdleReap(&dictRegistry, &recordOwner, &dictRunning, &setGuarded, 0.0, 0.0), Ok(false));
        setGuarded.remove(&sName);
        setGuarded.insert(sOther.clone());
        dictRunning.insert(sOther, true);
        assert_eq!(recordEngine.fbMayPrepareIdleReap(&dictRegistry, &recordOwner, &dictRunning, &setGuarded, 0.0, 0.0), Ok(true));
        assert_eq!(recordEngine.fbMayPrepareIdleReap(&dictRegistry, &recordOwner, &dictRunning, &setGuarded, 0.0, 30.0), Ok(false));
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession(recordIssued.fsBorrowSessionId().into());
        assert!(dictRegistry.fbMarkBrowserOrphaned(&recordOwner, &identityBrowser));
        assert_eq!(recordEngine.fbMayPrepareIdleReap(&dictRegistry, &recordOwner, &dictRunning, &setGuarded, 0.0, 30.0), Ok(true));
        let recordRequest = dictRegistry.frecordBeginAdmittedAgentRequest(&recordOwner).unwrap();
        assert_eq!(recordEngine.fbMayPrepareIdleReap(&dictRegistry, &recordOwner, &dictRunning, &setGuarded, 0.0, 30.0), Ok(false));
        drop(recordRequest);
        recordEngine.fnClose().unwrap();
        assert_eq!(recordEngine.fbMayPrepareIdleReap(&dictRegistry, &recordOwner, &dictRunning, &setGuarded, 0.0, 0.0),
            Err(BrowserConnectionError::ShuttingDown));
    }

    #[test]
    fn fnReassessSameLeaseClaimsWithoutChangingCredentialClocks() {
        let (recordEngine, recordIssued, mut dictRegistry, recordOwner, identityLease) = ftCreateBoundBrowserOwner();
        let sCredential = recordIssued.fsBorrowCredential();
        let recordLastSeen = Instant::now() - Duration::from_secs(10);
        let recordCreated = recordLastSeen - Duration::from_secs(60);
        {
            let mut dictStore = recordEngine.lockStore.lock().unwrap();
            let recordSession = dictStore.dictSessionsByCredential.get_mut(sCredential).unwrap();
            recordSession.recordLastSeen = recordLastSeen;
            recordSession.recordCreated = recordCreated;
        }
        assert_eq!(recordEngine.fbRefreshBrowserSameLeaseClaim(&mut dictRegistry, &recordOwner, sCredential, &identityLease),
            Ok(true));
        let identityWrongLease = LeaseIdentity::fidentityCreateLease("wrong-lease".into());
        assert_eq!(recordEngine.fbRefreshBrowserSameLeaseClaim(&mut dictRegistry, &recordOwner, sCredential, &identityWrongLease),
            Ok(false));
        assert!(recordEngine.fbRevokeSessionWithNotice(recordIssued.fsBorrowSessionId(), "ended while waiting", "").unwrap());
        assert_eq!(recordEngine.fbRefreshBrowserSameLeaseClaim(&mut dictRegistry, &recordOwner, sCredential, &identityLease),
            Err(BrowserConnectionError::InvalidCredential));
        let dictStore = recordEngine.lockStore.lock().unwrap();
        let recordSession = &dictStore.dictSessionsByCredential[sCredential];
        assert_eq!((recordSession.recordCreated, recordSession.recordLastSeen), (recordCreated, recordLastSeen));
    }

    #[test]
    fn fnRefuseAnUnauthorizedReleaseBeforeObservingActivity() {
        let (recordEngine, recordIssued, mut dictRegistry, recordOwner, identityLease) = ftCreateBoundBrowserOwner();
        let sCapability = recordEngine.foptionalsMintBootstrapCapability(false).unwrap().unwrap();
        let recordOther = recordEngine.foptionalrecordRedeemCapability(sCapability.fsBorrowCapability()).unwrap().unwrap();
        let sCredential = recordIssued.fsBorrowCredential();
        let identityForeign = LeaseIdentity::fidentityCreateLease("foreign".into());
        for (sPresented, identityPresented) in [(sCredential, &identityForeign), (recordOther.fsBorrowCredential(), &identityLease)] {
            assert_eq!(recordEngine.frecordObserveBrowserRelease(&dictRegistry, &recordOwner, sPresented,
                identityPresented, true, 30.0, |_| panic!("foreign release saw activity")), Ok(BrowserReleaseObservation::NotOwner));
        }
        assert_eq!(recordEngine.frecordObserveBrowserRelease(&dictRegistry, &recordOwner, sCredential,
            &identityLease, true, 30.0, |_| None), Err(BrowserConnectionError::ReleaseActivityUnavailable));
        dictRegistry.fnRecordPoison(&recordOwner, vaibify_domain::operationJournal::PythonString::fsCreateFromUnicode("")).unwrap();
        assert_eq!(recordEngine.frecordObserveBrowserRelease(&dictRegistry, &recordOwner, sCredential,
            &identityLease, true, 30.0, |_| panic!("poisoned release saw activity")), Ok(BrowserReleaseObservation::NotOwner));
        assert!(recordEngine.fbRevokeSessionWithNotice(recordIssued.fsBorrowSessionId(), "ended", "").unwrap());
        assert_eq!(recordEngine.frecordObserveBrowserRelease(&dictRegistry, &recordOwner, sCredential,
            &identityLease, true, 30.0, |_| panic!("revoked release saw activity")), Err(BrowserConnectionError::InvalidCredential));
    }

    #[test]
    fn fnHonorReleaseRefusalPriorityAndForceOnlyTheAgentCheck() {
        use BrowserReleaseObservation::*;
        let (recordEngine, recordIssued, mut dictRegistry, recordOwner, identityLease) = ftCreateBoundBrowserOwner();
        let sCredential = recordIssued.fsBorrowCredential();
        let recordBefore = recordEngine.lockStore.lock().unwrap().dictSessionsByCredential[sCredential].recordLastSeen;
        let recordRequest = dictRegistry.frecordBeginAdmittedAgentRequest(&recordOwner).unwrap();
        let listPriority = [DurableTask, GuardedMutation, CouncilDrive, ChatAnswer];
        for iMask in 0u32..16 {
            for bForce in [false, true] {
                let recordExpected = listPriority.get(iMask.trailing_zeros() as usize).copied()
                    .unwrap_or(if bForce { ReadyForDrain } else { LiveAgent });
                assert_eq!(recordEngine.frecordObserveBrowserRelease(&dictRegistry, &recordOwner, sCredential,
                    &identityLease, bForce, 0.0, |sName| {
                        assert_eq!(sName, "fixture-owner");
                        assert!(recordEngine.lockStore.try_lock().is_ok());
                        Some(ReleaseActivity { bDurableTask: iMask & 1 != 0, bGuardedMutation: iMask & 2 != 0,
                            bCouncilDriveOrLaunch: iMask & 4 != 0, bChatAnswer: iMask & 8 != 0 })
                    }), Ok(recordExpected), "activity mask {iMask}, force {bForce}");
            }
        }
        drop(recordRequest);
        for (dGrace, recordExpected) in [(0.0, ReadyForDrain), (30.0, LiveAgent)] {
            assert_eq!(recordEngine.frecordObserveBrowserRelease(&dictRegistry, &recordOwner, sCredential,
                &identityLease, false, dGrace, |_| Some(ReleaseActivity { bDurableTask: false, bGuardedMutation: false,
                    bCouncilDriveOrLaunch: false, bChatAnswer: false })), Ok(recordExpected));
        }
        assert_eq!(recordEngine.lockStore.lock().unwrap().dictSessionsByCredential[sCredential].recordLastSeen, recordBefore);
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordOwner), Ok(false));
    }

    #[tokio::test]
    async fn fnHoldDurableAndSupervisedOwnersThroughDrainUntilEachWorkerSettles() {
        use BrowserReleaseObservation::*;
        let (recordEngine, recordIssued, mut dictRegistry, recordOwner, identityLease) = ftCreateBoundBrowserOwner();
        let recordEngine = Arc::new(recordEngine);
        let sName = recordOwner.fsBorrowResourceName().clone();
        let sPeer = ResourceName::fsCreate("separate-worker".into());
        let frecordRegister = |dictRegistry: &mut RuntimeOwnershipRegistry, sKey: &str| {
            recordEngine.frecordRegisterAdmittedDurableMember(dictRegistry, &recordOwner,
                "durable-id".into(), DurableWork::Other("fixture operation".into(), "pipeline", sKey))
        };
        let frecordRelease = |dictRegistry: &RuntimeOwnershipRegistry, bForce| {
            recordEngine.frecordObserveBrowserRelease(
                dictRegistry, &recordOwner, recordIssued.fsBorrowCredential(), &identityLease, bForce, 0.0,
                |_| Some(ReleaseActivity { bDurableTask: false, bGuardedMutation: false,
                    bCouncilDriveOrLaunch: false, bChatAnswer: false }),
            ).unwrap()
        };
        let sGate = recordEngine.fsCloseAdmissions(None).unwrap();
        assert!(matches!(frecordRegister(&mut dictRegistry, "project-A"), Err(BrowserConnectionError::QuitAdmissionsClosed)));
        recordEngine.fnReopenAdmissions(&sGate).unwrap();
        let recordFirst = frecordRegister(&mut dictRegistry, "project-A").unwrap();
        let recordSecond = frecordRegister(&mut dictRegistry, "project-B").unwrap();
        let (recordFinish, recordWait) = tokio::sync::oneshot::channel();
        let (recordReady, recordStarted) = tokio::sync::oneshot::channel();
        let taskWorker = tokio::task::spawn_blocking(move || {
            recordReady.send(()).unwrap();
            recordWait.blocking_recv().unwrap()
        });
        tokio::time::timeout(Duration::from_secs(5), recordStarted).await.unwrap().unwrap();
        let (recordFinishPeer, recordPeer) = tokio::sync::oneshot::channel();
        let recordOther = recordEngine.frecordSuperviseAdmittedMutation(
            sPeer.clone(), async move { recordPeer.await.unwrap() }).unwrap();
        let (recordFinishLocal, recordLocal) = tokio::sync::oneshot::channel();
        let recordLocalReply = recordEngine.frecordSuperviseAdmittedMutation(
            sName.clone(), async move { recordLocal.await.unwrap() }).unwrap();
        assert_eq!(recordEngine.flistDescribeEveryLiveMutation(&dictRegistry).unwrap(), vec![
            (sPeer.clone(), "a guarded operation".to_owned()), (sName.clone(), "a guarded operation".to_owned()),
            (sName.clone(), "fixture operation".to_owned()),
        ]);
        for bForce in [false, true] {
            assert_eq!(frecordRelease(&dictRegistry, bForce), DurableTask);
        }
        assert!(dictRegistry.fbFinishDurableTaskMember(&recordFirst));
        let mut lockRegistry = tokio::sync::Mutex::new(dictRegistry);
        let lockHeld = lockRegistry.lock().await;
        assert_eq!(recordEngine.fsetDrainMutationSupervisors(&lockRegistry, Duration::ZERO).await,
            Err(BrowserConnectionError::ReleaseActivityUnavailable));
        drop(lockHeld);
        assert!(matches!(frecordRegister(lockRegistry.get_mut(), "project-C"), Err(BrowserConnectionError::ShuttingDown)));
        recordFinishLocal.send(()).unwrap();
        recordLocalReply.await.unwrap();
        assert_eq!(recordEngine.fsetDrainMutationSupervisors(&lockRegistry, Duration::ZERO).await.unwrap(),
            BTreeSet::from([sName.clone(), sPeer]));
        recordFinishPeer.send(()).unwrap();
        recordOther.await.unwrap();
        assert_eq!(recordEngine.fsetDrainMutationSupervisors(&lockRegistry, Duration::from_secs(5)).await.unwrap(),
            BTreeSet::from([sName.clone()]));
        assert_eq!(frecordRelease(lockRegistry.get_mut(), true), DurableTask);
        assert!(!taskWorker.is_finished());
        assert_eq!(recordEngine.flistDescribeEveryLiveMutation(lockRegistry.get_mut()).unwrap(),
            vec![(sName, "fixture operation".to_owned())]);
        recordFinish.send(29).unwrap();
        assert_eq!(taskWorker.await.unwrap(), 29);
        assert!(lockRegistry.get_mut().fbFinishDurableTaskMember(&recordSecond));
        assert!(recordEngine.fsetDrainMutationSupervisors(&lockRegistry, Duration::ZERO).await.unwrap().is_empty());
        assert!(recordEngine.flistDescribeEveryLiveMutation(lockRegistry.get_mut()).unwrap().is_empty());
        assert_eq!(frecordRelease(lockRegistry.get_mut(), true), ReadyForDrain);
    }

    #[test]
    fn fnRefuseDurableRegistrationOnAClosedEngine() {
        let (recordClosed, _, mut dictFresh, recordFresh, _) = ftCreateBoundBrowserOwner();
        recordClosed.fnClose().unwrap();
        assert!(matches!(recordClosed.frecordRegisterAdmittedDurableMember(&mut dictFresh, &recordFresh,
            "closed-id".into(), DurableWork::Other("fixture operation".into(), "", "")), Err(BrowserConnectionError::ShuttingDown)));
    }

    #[tokio::test]
    async fn fnCountRegisteredSupervisorsForBothIdleAndExplicitRelease() {
        use BrowserReleaseObservation::*;
        let (recordEngine, recordIssued, dictRegistry, recordOwner, identityLease) = ftCreateBoundBrowserOwner();
        let recordEngine = Arc::new(recordEngine);
        let sName = recordOwner.fsBorrowResourceName().clone();
        let dictStopped = BTreeMap::from([(sName.clone(), false)]);
        let fbIdle = || recordEngine.fbMayPrepareIdleReap(
            &dictRegistry, &recordOwner, &dictStopped, &BTreeSet::new(), 0.0, 0.0).unwrap();
        let frecordRelease = |bDurableTask, bCouncilDriveOrLaunch| recordEngine.frecordObserveBrowserRelease(
            &dictRegistry, &recordOwner, recordIssued.fsBorrowCredential(), &identityLease, true, 0.0,
            |_| Some(ReleaseActivity { bDurableTask, bGuardedMutation: false, bCouncilDriveOrLaunch, bChatAnswer: false }),
        ).unwrap();
        let (recordFinishPeer, recordPeer) = tokio::sync::oneshot::channel();
        let recordOther = recordEngine.frecordSuperviseAdmittedMutation(
            ResourceName::fsCreate("another-owner".into()), async move { recordPeer.await.unwrap() }).unwrap();
        assert!(fbIdle());
        assert_eq!(frecordRelease(false, false), ReadyForDrain);
        let (recordFinish, recordWait) = tokio::sync::oneshot::channel();
        let recordOutcome = recordEngine.frecordSuperviseAdmittedMutation(sName, async move { recordWait.await.unwrap() }).unwrap();
        assert!(!fbIdle());
        assert_eq!(frecordRelease(false, false), GuardedMutation);
        assert_eq!(frecordRelease(false, true), GuardedMutation);
        assert_eq!(frecordRelease(true, true), DurableTask);
        recordFinish.send(()).unwrap();
        recordOutcome.await.unwrap();
        assert!(fbIdle());
        assert_eq!(frecordRelease(false, true), CouncilDrive);
        recordFinishPeer.send(()).unwrap();
        recordOther.await.unwrap();
    }

    #[test]
    fn fnRenewOnlyThePresentingActiveCredentialWithoutRefreshingIdleTime() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let sCapability = recordEngine.foptionalsMintBootstrapCapability(true).unwrap().unwrap();
        let recordIssued = recordEngine.foptionalrecordRedeemCapability(sCapability.fsBorrowCapability()).unwrap().unwrap();
        let sCredential = recordIssued.fsBorrowCredential();
        let sSession = recordIssued.fsBorrowSessionId();
        let sOtherCapability = recordEngine.foptionalsMintBootstrapCapability(true).unwrap().unwrap();
        let recordOther = recordEngine.foptionalrecordRedeemCapability(sOtherCapability.fsBorrowCapability()).unwrap().unwrap();
        let recordOld = Instant::now() - Duration::from_secs(1);
        {
            let mut dictStore = recordEngine.lockStore.lock().unwrap();
            for recordSession in dictStore.dictSessionsByCredential.values_mut() {
                recordSession.sSessionId = sSession.into();
                recordSession.recordCreated = recordOld;
                recordSession.recordLastSeen = recordOld;
            }
        }
        let dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        assert_eq!(recordEngine.ftRenewSessionExpiry(sSession, 60.0).unwrap().0["bRenewed"].as_bool(), Some(false));
        assert!(recordEngine.flistDetectSessionExpiries(&dictRegistry, 1.0, f64::INFINITY).unwrap()[0].bReachedCap);
        let recordBefore = Instant::now();
        assert_eq!(recordEngine.ftRenewSessionExpiry(sCredential, 60.0).unwrap().0["bRenewed"].as_bool(), Some(true));
        {
            let dictStore = recordEngine.lockStore.lock().unwrap();
            let recordSession = &dictStore.dictSessionsByCredential[sCredential];
            assert!(recordSession.recordCreated >= recordBefore);
            assert_eq!(recordSession.recordLastSeen, recordOld);
            let recordPeer = &dictStore.dictSessionsByCredential[recordOther.fsBorrowCredential()];
            assert_eq!((recordPeer.recordCreated, recordPeer.recordLastSeen), (recordOld, recordOld));
        }
        assert!(recordEngine.fbRevokeSessionWithNotice(sSession, "ended", "").unwrap());
        assert_eq!(recordEngine.ftRenewSessionExpiry(sCredential, 60.0).unwrap().0["bRenewed"].as_bool(), Some(false));
        assert!(recordEngine.flistDetectSessionExpiries(&dictRegistry, 0.0, 0.0).unwrap().is_empty());
        recordEngine.fnClose().unwrap();
        assert_eq!(recordEngine.ftRenewSessionExpiry(sCredential, 60.0).unwrap().0["bRenewed"].as_bool(), Some(false));
        assert!(matches!(recordEngine.flistDetectSessionExpiries(&dictRegistry, 0.0, 0.0),
            Err(BrowserBootstrapError::Closed)));
    }

    #[tokio::test]
    async fn fnRecheckBothClocksBeforeRevokingAnOwnerlessSession() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let mut lockRegistry = tokio::sync::Mutex::new(RuntimeOwnershipRegistry::fdictCreateEmpty());
        let sCapability = recordEngine.foptionalsMintBootstrapCapability(false).unwrap().unwrap();
        let recordIssued = recordEngine.foptionalrecordRedeemCapability(sCapability.fsBorrowCapability()).unwrap().unwrap();
        let sCredential = recordIssued.fsBorrowCredential();
        for bCap in [true, false] {
            {
                let mut dictStore = recordEngine.lockStore.lock().unwrap();
                let recordSession = dictStore.dictSessionsByCredential.get_mut(sCredential).unwrap();
                let recordOld = Instant::now() - Duration::from_secs(120);
                if bCap { recordSession.recordCreated = recordOld; } else { recordSession.recordLastSeen = recordOld; }
            }
            let listExpired = recordEngine.flistDetectSessionExpiries(lockRegistry.get_mut(), 60.0, 60.0).unwrap();
            assert_eq!(listExpired[0].bReachedCap, bCap);
            let lockHeld = lockRegistry.lock().await;
            let futureCommit = recordEngine.foptionalrecordCommitSessionExpiry(
                &lockRegistry, &listExpired[0], "cap", "idle", || "now".into());
            tokio::pin!(futureCommit);
            assert!(futures_util::poll!(&mut futureCommit).is_pending());
            if bCap {
                let (jsonRenewal, _) = recordEngine.ftRenewSessionExpiry(sCredential, 60.0).unwrap();
                assert_eq!(jsonRenewal["bRenewed"].as_bool(), Some(true));
            } else {
                assert!(recordEngine.fbValidateCredential(sCredential).unwrap());
            }
            drop(lockHeld);
            assert!(futureCommit.await.unwrap().is_none());
            assert!(recordEngine.fbValidateCredential(sCredential).unwrap());
        }
        let listIdle = recordEngine.flistDetectSessionExpiries(lockRegistry.get_mut(), f64::INFINITY, 0.0).unwrap();
        let recordExpired = recordEngine.foptionalrecordCommitSessionExpiry(
            &lockRegistry, &listIdle[0], "cap", "idle", || "now".into()).await.unwrap().unwrap();
        assert!(recordExpired.optionalrecordOwner.is_none());
        assert!(!recordEngine.fbValidateCredential(sCredential).unwrap());
        let dictStore = recordEngine.lockStore.lock().unwrap();
        assert_eq!(dictStore.dictSessionsByCredential[sCredential].sEndedMessage, "idle");
    }

    #[test]
    fn fnKeepPublicEncodingVectorsWithoutAssumingRandomnessFromThem() {
        for (iLength, sExpected) in [
            (1, "AA"), (2, "AAE"), (3, "AAEC"),
            (16, "AAECAwQFBgcICQoLDA0ODw"),
            (32, "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"),
        ] {
            let baPublic: Vec<u8> = (0..iLength).map(|iIndex| iIndex as u8).collect();
            assert_eq!(fsEncodeUrlSafeBytes(&baPublic), sExpected);
        }
    }

    #[test]
    fn fnIssueAndRedeemThroughTheProductionIssuerWithoutPresetCredentials() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let sCapability = recordEngine.foptionalsMintBootstrapCapability(true).unwrap().unwrap();
        assert_eq!(sCapability.fsBorrowCapability().len(), 43);
        let recordIssued = recordEngine.foptionalrecordRedeemCapability(sCapability.fsBorrowCapability()).unwrap().unwrap();
        assert_eq!(recordIssued.fsBorrowSessionId().len(), 22);
        assert_eq!(recordIssued.fsBorrowCredential().len(), 43);
        assert!(recordIssued.fsBorrowCredential() != sCapability.fsBorrowCapability(), "capability and credential must be distinct observations");
        assert!(recordIssued.fsBorrowSessionId() != recordIssued.fsBorrowCredential(), "identity is not a credential");
        assert!(recordEngine.fbValidateCredential(recordIssued.fsBorrowCredential()).unwrap());
        assert!(recordEngine.foptionalsAuthenticateCredential(recordIssued.fsBorrowCredential()).unwrap().as_deref() == Some(recordIssued.fsBorrowSessionId()));
        assert!(!recordEngine.fbValidateCredential(recordIssued.fsBorrowSessionId()).unwrap());
        assert!(recordEngine.fbSessionIsRemote(recordIssued.fsBorrowSessionId()).unwrap());
        let recordReplay = recordEngine.foptionalrecordRedeemCapability(sCapability.fsBorrowCapability()).unwrap().unwrap();
        assert!(recordReplay.fsBorrowSessionId() == recordIssued.fsBorrowSessionId());
        assert!(recordReplay.fsBorrowCredential() == recordIssued.fsBorrowCredential());
        assert_eq!(recordEngine.lockStore.lock().unwrap().dictSessionsByCredential.len(), 1);
        recordEngine.fnClose().unwrap();
    }

    #[test]
    fn fnRetainTheStrictGreaterThanTtlAndSameTupleReplayBoundary() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let sCapability = recordEngine.foptionalsMintBootstrapCapability(false).unwrap().unwrap();
        let mut dictStore = recordEngine.lockStore.lock().unwrap();
        let recordMinted = dictStore.dictCapabilities[sCapability.fsBorrowCapability()].recordMinted;
        let recordAtBoundary = recordMinted + Duration::from_secs(300);
        let recordFirst = foptionalrecordRedeemBootstrapLocked(&mut dictStore, sCapability.fsBorrowCapability(), recordAtBoundary).unwrap().unwrap();
        let recordReplay = foptionalrecordRedeemBootstrapLocked(&mut dictStore, sCapability.fsBorrowCapability(), recordAtBoundary).unwrap().unwrap();
        assert!(recordFirst.fsBorrowCredential() == recordReplay.fsBorrowCredential());
        assert!(foptionalrecordRedeemBootstrapLocked(&mut dictStore, sCapability.fsBorrowCapability(), recordAtBoundary + Duration::from_nanos(1)).unwrap().is_none());
        assert!(dictStore.dictCapabilities[sCapability.fsBorrowCapability()].recordState == BootstrapCapabilityState::Expired);
        assert_eq!(dictStore.dictSessionsByCredential.len(), 1);
        drop(dictStore);
        recordEngine.fnClose().unwrap();
    }

    #[test]
    fn fnRefuseCapacityWithoutEvictingAnActivePrincipalOrConsumingTheArmedCapability() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let mut listCapabilities = Vec::new();
        for _ in 0..64 {
            listCapabilities.push(recordEngine.foptionalsMintBootstrapCapability(false).unwrap().unwrap());
        }
        assert!(recordEngine.foptionalsMintBootstrapCapability(false).unwrap().is_none());
        let mut listIssued = Vec::new();
        for sCapability in &listCapabilities {
            listIssued.push(recordEngine.foptionalrecordRedeemCapability(sCapability.fsBorrowCapability()).unwrap().unwrap());
        }
        let sWaiting = recordEngine.foptionalsMintBootstrapCapability(false).unwrap().unwrap();
        assert!(recordEngine.foptionalrecordRedeemCapability(sWaiting.fsBorrowCapability()).unwrap().is_none());
        assert_eq!(recordEngine.lockStore.lock().unwrap().dictSessionsByCredential.len(), 64);
        assert!(recordEngine.lockStore.lock().unwrap().dictCapabilities[sWaiting.fsBorrowCapability()].recordState == BootstrapCapabilityState::Armed);
        assert!(recordEngine.fbValidateCredential(listIssued[0].fsBorrowCredential()).unwrap());
        recordEngine.fbRevokeSessionWithNotice(listIssued[0].fsBorrowSessionId(), "caller ended session", "caller-clock").unwrap();
        assert!(recordEngine.foptionalrecordRedeemCapability(sWaiting.fsBorrowCapability()).unwrap().is_some());
        assert!(!recordEngine.fbValidateCredential(listIssued[0].fsBorrowCredential()).unwrap());
        recordEngine.fnClose().unwrap();
    }

    #[test]
    fn fnKeepRevocationAndCapabilityExpirationSeparateWithoutRefreshingARevokedSession() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let sCapability = recordEngine.foptionalsMintBootstrapCapability(false).unwrap().unwrap();
        let recordIssued = recordEngine.foptionalrecordRedeemCapability(sCapability.fsBorrowCapability()).unwrap().unwrap();
        let recordLastSeen = recordEngine.lockStore.lock().unwrap().dictSessionsByCredential[recordIssued.fsBorrowCredential()].recordLastSeen;
        assert!(recordEngine.fbRevokeSessionWithNotice(recordIssued.fsBorrowSessionId(), "caller supplied reason", "caller supplied wall clock").unwrap());
        assert!(!recordEngine.fbValidateCredential(recordIssued.fsBorrowCredential()).unwrap());
        {
            let dictStore = recordEngine.lockStore.lock().unwrap();
            let recordSession = &dictStore.dictSessionsByCredential[recordIssued.fsBorrowCredential()];
            assert_eq!(recordSession.recordLastSeen, recordLastSeen);
            assert_eq!(recordSession.sEndedMessage, "caller supplied reason");
        }
        let recordReplay = recordEngine.foptionalrecordRedeemCapability(sCapability.fsBorrowCapability()).unwrap().unwrap();
        assert!(recordReplay.fsBorrowCredential() == recordIssued.fsBorrowCredential());
        recordEngine.fnExpireCapabilitiesForSession(recordIssued.fsBorrowSessionId()).unwrap();
        assert!(recordEngine.foptionalrecordRedeemCapability(sCapability.fsBorrowCapability()).unwrap().is_none());
        recordEngine.fnClose().unwrap();
    }

    #[test]
    fn fnSweepOnlyAlreadyDeadRecordsAndKeepRemoteAndLocalFactsDistinct() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let sCapability = recordEngine.foptionalsMintBootstrapCapability(false).unwrap().unwrap();
        let recordIssued = recordEngine.foptionalrecordRedeemCapability(sCapability.fsBorrowCapability()).unwrap().unwrap();
        assert!(!recordEngine.fbSessionIsRemote(recordIssued.fsBorrowSessionId()).unwrap());
        let recordStart = Instant::now();
        let recordNow = recordStart + Duration::from_secs(86402);
        {
            let mut dictStore = recordEngine.lockStore.lock().unwrap();
            dictStore.dictCapabilities.get_mut(sCapability.fsBorrowCapability()).unwrap().recordMinted = recordStart;
            let recordSession = dictStore.dictSessionsByCredential.get_mut(recordIssued.fsBorrowCredential()).unwrap();
            recordSession.recordLastSeen = recordStart;
            fnSweepDeadBootstrapRecords(&mut dictStore, recordNow);
            assert!(dictStore.dictCapabilities.is_empty());
            assert_eq!(dictStore.dictSessionsByCredential.len(), 1);
        }
        assert!(recordEngine.fbRevokeSessionWithNotice(recordIssued.fsBorrowSessionId(), "ended", "caller clock").unwrap());
        {
            let mut dictStore = recordEngine.lockStore.lock().unwrap();
            fnSweepDeadBootstrapRecords(&mut dictStore, recordNow);
            assert!(dictStore.dictSessionsByCredential.is_empty());
        }
        recordEngine.fnClose().unwrap();
    }

    #[test]
    fn fnRefuseTransferKindUnsupportedEntropySizesAndAnExplicitlyClosedEngine() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let iGeneration = fiCreateTransferGeneration("1");
        let (dictRegistry, sName, _) = ftCreateTransferOwner(&iGeneration);
        let (_, optionalsCapability) = recordEngine.ftDescribeOrMintTransferCapability(
            &dictRegistry, &sName, Some(&iGeneration)).unwrap();
        let sCapability = optionalsCapability.unwrap();
        assert!(recordEngine.foptionalrecordRedeemCapability(sCapability.fsBorrowCapability()).unwrap().is_none());
        assert_eq!(entropySystem::fnFillBootstrapEntropy(&mut [0u8; 15]).unwrap_err().kind(), io::ErrorKind::InvalidInput);
        recordEngine.fnClose().unwrap();
        assert!(matches!(recordEngine.foptionalsMintBootstrapCapability(false), Err(BrowserBootstrapError::Closed)));
        assert!(matches!(recordEngine.ftDescribeOrMintTransferCapability(&dictRegistry, &sName, Some(&iGeneration)),
            Err(HostTransferError::Store(BrowserBootstrapError::Closed))));
        assert!(matches!(recordEngine.foptionaltReadEligibleTransfer(sCapability.fsBorrowCapability(), 30.0),
            Err(HostTransferError::Store(BrowserBootstrapError::Closed))));
        assert!(!recordEngine.fbValidateCredential("unknown").unwrap());
        assert!(matches!(recordEngine.foptionalrecordRedeemCapability(sCapability.fsBorrowCapability()), Err(BrowserBootstrapError::Closed)));
    }

    #[test]
    fn fnRedactEntropyDiagnosticsRatherThanPrintASecretBearingInnerError() {
        let errorObserved = BrowserBootstrapError::Entropy(io::Error::other("private diagnostic content"));
        assert_eq!(format!("{errorObserved:?}"), "Entropy");
    }
}
