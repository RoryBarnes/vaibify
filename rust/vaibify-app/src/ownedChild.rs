//! Direct-child ownership and bounded byte-pipe supervision, not host admission.
//! The owning engine still provides journal-before-release launch gating, current
//! resource authority, descendant/session control and the sole durable settlement.
#![deny(unsafe_code)]

use std::fs::File;
use std::io;
use std::os::fd::OwnedFd;
use std::process::{ExitStatus, Stdio};
use std::sync::{Arc, Mutex, MutexGuard, atomic::{AtomicBool, Ordering}};
use std::time::{Duration, SystemTime};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::process::{Child, ChildStdin, ChildStdout, ChildStderr, Command};
use tokio::sync::{Notify, oneshot, watch};
use tokio::time::{Instant, sleep_until};
use vaibify_domain::operationJournal::JournalRecord;
use vaibify_domain::resourceIdentity::{BrowserSessionIdentity, ResourceName};
use vaibify_runtime::ownershipRegistry::{
    OwnershipRegistryError, OwnershipSnapshot, RuntimeOwnershipRegistry, StartProgress, StartReservation,
};
use crate::browserBootstrap::fsMintStartReservationLabel;
use crate::canonicalJournalOwner::AdmittedStartLaunch;
use crate::containerMemory::{ContainerMemoryStore, ExitedMemoryEvidence};
use crate::dockerContainerRead::fbIsLowercaseHexIdentifier;
use crate::journalDiskCapture::operatingSystem;

mod claimClock;
pub(crate) mod dockerStatistics;
mod hostReap;
pub(crate) mod journalProcess;
pub(crate) mod processStartClock;
pub(crate) mod terminalSessionProbe;
pub(crate) use signalSystem::{fbProbeProcessGroupEmpty, fbProbeProcessPresence, fiReadCurrentProcessGroup};

pub(crate) fn foptionalsReadCurrentClaimIso() -> Option<String> {
    let iUnixNanoseconds = match std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH) {
        Ok(recordDuration) => i128::try_from(recordDuration.as_nanos()).ok()?,
        Err(errorBeforeEpoch) => -i128::try_from(errorBeforeEpoch.duration().as_nanos()).ok()?,
    };
    claimClock::foptionalsFormatClaimTime(iUnixNanoseconds)
}

const I_OWNED_CHILD_CHUNK_BYTES: usize = 8192;
const F_OWNED_CHILD_REAP_POLL_MILLISECONDS: u64 = 50;

struct OwnedChildIdentityState;

#[derive(Clone)]
pub(crate) struct OwnedChildIdentity { recordIdentity: Arc<OwnedChildIdentityState> }

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum OwnedChildRefusal {
    WrongChild, InputTooLarge, InvalidTiming, WrongStartReservation, StartCancelled,
    UnsettledStartChild, MissingStartChild, StartAdmissionOpen, StartAlreadyLaunched, StartControlUnavailable,
    MissingCreateChild, WrongCreatePromotion, CreateChildAlreadyDesignated,
    UnconfirmedCreateChild, FailedCreateChild, IncompleteCreateStdout, InvalidCreatedContainerId,
    MissingDesignatedStartChild, StartChildAlreadyDesignated, FailedStartChild,
}

#[derive(Debug)]
pub(crate) enum OwnedChildSpawnFailure { Refused(OwnedChildRefusal), Io(io::Error) }

pub(crate) struct OwnedChildCaptureLimits {
    pub iMaximumInputBytes: usize,
    pub iMaximumStdoutBytes: usize,
    pub iMaximumStderrBytes: usize,
}

pub(crate) struct OwnedChildTiming {
    pub optionalrecordExecutionDeadline: Option<Instant>,
    pub recordTerminateGrace: Duration,
    pub recordFinalWaitGrace: Duration,
    pub recordPipeDrainGrace: Duration,
}

struct OwnedChildRequest {
    identityChild: OwnedChildIdentity,
    recordCancelRequested: AtomicBool,
    recordWake: Notify,
}

impl OwnedChildRequest {
    fn frecordCreate() -> Arc<Self> {
        Arc::new(Self { identityChild: OwnedChildIdentity { recordIdentity: Arc::new(OwnedChildIdentityState) },
            recordCancelRequested: AtomicBool::new(false), recordWake: Notify::new() })
    }

    fn fnRequestCancel(&self) {
        self.recordCancelRequested.store(true, Ordering::Release);
        self.recordWake.notify_one();
    }
}

#[derive(Clone)]
pub(crate) struct OwnedChildCancellation { recordRequest: Arc<OwnedChildRequest> }

impl OwnedChildCancellation {
    pub(crate) fn fnRequestCancel(&self, identityExpected: &OwnedChildIdentity) -> Result<(), OwnedChildRefusal> {
        if !Arc::ptr_eq(&self.recordRequest.identityChild.recordIdentity, &identityExpected.recordIdentity) {
            return Err(OwnedChildRefusal::WrongChild);
        }
        self.recordRequest.fnRequestCancel();
        Ok(())
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum OwnedChildCloseState { Open, CheckedClosed, Uncertain }

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum OwnedChildStopReason { CancelRequested, ExecutionDeadline }

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum OwnedChildIoStage {
    WriteStdin, ReadStdout, ReadStderr, DetachStdin, DetachStdout, DetachStderr,
    CloseStdin, CloseStdout, CloseStderr, ObserveExit, Terminate, Kill, Deadline,
}

#[derive(Debug)]
pub(crate) struct OwnedChildIoIssue {
    pub recordStage: OwnedChildIoStage,
    pub errorIo: io::Error,
    pub optionaliUncertainDescriptor: Option<i32>,
}

pub(crate) struct OwnedChildCapture {
    pub baRetained: Vec<u8>,
    pub iObservedBytes: u128,
    pub bCaptureLimited: bool,
    pub bCounterOverflowed: bool,
    pub bEofObserved: bool,
    pub recordClose: OwnedChildCloseState,
    iMaximumBytes: usize,
}

impl OwnedChildCapture {
    fn frecordCreate(iMaximumBytes: usize) -> Self {
        Self { baRetained: Vec::new(), iObservedBytes: 0, bCaptureLimited: false,
            bCounterOverflowed: false, bEofObserved: false,
            recordClose: OwnedChildCloseState::Open, iMaximumBytes }
    }

    fn fnRecordBytes(&mut self, baChunk: &[u8]) {
        match self.iObservedBytes.checked_add(baChunk.len() as u128) {
            Some(iTotal) => self.iObservedBytes = iTotal,
            None => { self.iObservedBytes = u128::MAX; self.bCounterOverflowed = true; }
        }
        let iKeep = baChunk.len().min(self.iMaximumBytes.saturating_sub(self.baRetained.len()));
        self.baRetained.extend_from_slice(&baChunk[..iKeep]);
        self.bCaptureLimited |= iKeep != baChunk.len();
    }
}

pub(crate) struct OwnedChildReceipt<'a> {
    pub iSpawnedPid: u32,
    pub optionalprocessExit: Option<ExitStatus>,
    pub optionalrecordStopReason: Option<OwnedChildStopReason>,
    pub bCancelRequested: bool,
    pub bTerminateSent: bool,
    pub bKillRequested: bool,
    pub bCleanupWaitExpired: bool,
    pub bOutputAbandoned: bool,
    pub bWaitUncertain: bool,
    pub iInputBytes: usize,
    pub iInputBytesWritten: usize,
    pub recordStdinClose: OwnedChildCloseState,
    pub recordStdout: &'a OwnedChildCapture,
    pub recordStderr: &'a OwnedChildCapture,
    pub listIssues: &'a [OwnedChildIoIssue],
}

impl OwnedChildReceipt<'_> {
    fn fbIsDirectChildSettled(&self) -> bool {
        self.optionalprocessExit.is_some() && !self.bWaitUncertain
            && self.recordStdinClose == OwnedChildCloseState::CheckedClosed
            && self.recordStdout.recordClose == OwnedChildCloseState::CheckedClosed
            && self.recordStderr.recordClose == OwnedChildCloseState::CheckedClosed
    }

    fn fbWasSignalled(&self) -> bool { self.bTerminateSent || self.bKillRequested }

    fn fbStartExitedSuccessfully(&self) -> bool {
        // Cancel can observe a clean exit before sending any signal.
        self.optionalprocessExit.is_some_and(|processExit| processExit.success())
            && self.optionalrecordStopReason != Some(OwnedChildStopReason::ExecutionDeadline)
            && !self.fbWasSignalled()
    }
}

pub(crate) struct OwnedChildLaunch {
    pub recordChild: OwnedChild,
    pub identityChild: OwnedChildIdentity,
    pub recordCancellation: OwnedChildCancellation,
}

#[must_use = "Keep the owning handle until direct exit and pipe cleanup are observed; Drop is not settlement"]
pub(crate) struct OwnedChild {
    processChild: Child,
    identityChild: OwnedChildIdentity,
    recordRequest: Arc<OwnedChildRequest>,
    iSpawnedPid: u32,
    optionalfileStdin: Option<ChildStdin>,
    optionalfileStdout: Option<ChildStdout>,
    optionalfileStderr: Option<ChildStderr>,
    baInput: Vec<u8>,
    iInputBytesWritten: usize,
    recordStdinClose: OwnedChildCloseState,
    recordStdout: OwnedChildCapture,
    recordStderr: OwnedChildCapture,
    recordTiming: OwnedChildTiming,
    optionalprocessExit: Option<ExitStatus>,
    optionalrecordStopReason: Option<OwnedChildStopReason>,
    optionalrecordEscalationDeadline: Option<Instant>,
    optionalrecordFinalWaitDeadline: Option<Instant>,
    optionalrecordDrainDeadline: Option<Instant>,
    bTerminateSent: bool,
    bKillRequested: bool,
    bCleanupWaitExpired: bool,
    bOutputAbandoned: bool,
    bWaitUncertain: bool,
    bSignalUncertain: bool,
    listIssues: Vec<OwnedChildIoIssue>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum OwnedChildPipe { Stdin, Stdout, Stderr }

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum OwnedChildObservation { Stdout, Stderr, Stdin, Exit, Cancel, Clock }

enum OwnedChildPoll {
    Stdout(io::Result<usize>), Stderr(io::Result<usize>), Stdin(io::Result<usize>),
    Cancel, Clock,
}

enum OwnedChildSignal { AlreadyExited(ExitStatus), TerminateSent }

fn fnValidateChildLaunch(baInput: &[u8], recordLimits: &OwnedChildCaptureLimits, recordTiming: &OwnedChildTiming)
    -> Result<(), OwnedChildRefusal>
{
    if baInput.len() > recordLimits.iMaximumInputBytes { return Err(OwnedChildRefusal::InputTooLarge); }
    let recordNow = Instant::now();
    for recordGrace in [recordTiming.recordTerminateGrace, recordTiming.recordFinalWaitGrace, recordTiming.recordPipeDrainGrace] {
        if recordNow.checked_add(recordGrace).is_none() { return Err(OwnedChildRefusal::InvalidTiming); }
    }
    Ok(())
}

/// An internal process primitive: this does not admit a resource or journal a launch.
/// A host executor must first supply its real suspended gate and owning admission.
/// There is no constructor accepting an existing Child, PID or callback.
pub(crate) fn frecordSpawnOwnedChild(processCommand: Command, baInput: Vec<u8>, recordLimits: OwnedChildCaptureLimits, recordTiming: OwnedChildTiming) -> Result<OwnedChildLaunch, OwnedChildSpawnFailure> {
    fnValidateChildLaunch(&baInput, &recordLimits, &recordTiming).map_err(OwnedChildSpawnFailure::Refused)?;
    frecordSpawnCheckedChild(processCommand, baInput, recordLimits, recordTiming, OwnedChildRequest::frecordCreate())
        .map_err(OwnedChildSpawnFailure::Io)
}

fn frecordSpawnCheckedChild(
    mut processCommand: Command, baInput: Vec<u8>, recordLimits: OwnedChildCaptureLimits,
    recordTiming: OwnedChildTiming, recordRequest: Arc<OwnedChildRequest>,
) -> io::Result<OwnedChildLaunch> {
    processCommand.stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::piped()).kill_on_drop(false);
    let mut processChild = processCommand.spawn()?;
    // A just-created, unpolled Tokio child has its live PID and all three requested pipes.
    let iSpawnedPid = processChild.id().expect("a newly spawned child has not been reaped");
    let identityChild = recordRequest.identityChild.clone();
    let recordChild = OwnedChild {
        iSpawnedPid, optionalfileStdin: processChild.stdin.take(), optionalfileStdout: processChild.stdout.take(), optionalfileStderr: processChild.stderr.take(), processChild,
        identityChild: identityChild.clone(), recordRequest: recordRequest.clone(), baInput, iInputBytesWritten: 0,
        recordStdinClose: OwnedChildCloseState::Open, recordStdout: OwnedChildCapture::frecordCreate(recordLimits.iMaximumStdoutBytes), recordStderr: OwnedChildCapture::frecordCreate(recordLimits.iMaximumStderrBytes), recordTiming,
        optionalprocessExit: None, optionalrecordStopReason: None, optionalrecordEscalationDeadline: None,
        optionalrecordFinalWaitDeadline: None, optionalrecordDrainDeadline: None, bTerminateSent: false,
        bKillRequested: false, bCleanupWaitExpired: false, bOutputAbandoned: false, bWaitUncertain: false,
        bSignalUncertain: false, listIssues: Vec::new(),
    };
    Ok(OwnedChildLaunch { recordChild, identityChild, recordCancellation: OwnedChildCancellation { recordRequest } })
}

#[derive(Debug)]
pub(crate) enum ReservedStartIssueError {
    Entropy,
    Owner(OwnershipRegistryError),
}

#[derive(Default)]
struct ReservedStartLaunchControl {
    bCancelRequested: bool,
    optionalrecordChildRequest: Option<Arc<OwnedChildRequest>>,
}

/// Shared access to the existing cancellation latch without borrowing the worker's child.
pub(crate) struct ReservedStartControl {
    recordReservation: Arc<StartReservation>,
    sName: ResourceName,
    sReservationLabel: String,
    lockLaunch: Mutex<ReservedStartLaunchControl>,
    optionalrecordCompletion: Option<watch::Receiver<bool>>,
}

impl ReservedStartControl {
    fn flockLaunch(&self) -> Result<MutexGuard<'_, ReservedStartLaunchControl>, OwnedChildRefusal> {
        self.lockLaunch.lock().map_err(|_| OwnedChildRefusal::StartControlUnavailable)
    }

    fn fnRequireReservation(&self, recordReservation: &Arc<StartReservation>) -> Result<(), OwnedChildRefusal> {
        if !Arc::ptr_eq(&self.recordReservation, recordReservation) {
            return Err(OwnedChildRefusal::WrongStartReservation);
        }
        Ok(())
    }

    pub(crate) fn fsBorrowReservationLabel(&self, recordReservation: &Arc<StartReservation>) -> Result<&str, OwnedChildRefusal> {
        self.fnRequireReservation(recordReservation)?;
        Ok(&self.sReservationLabel)
    }

    pub(crate) fn foptionalrecordCloneCompletion(&self) -> Option<watch::Receiver<bool>> {
        self.optionalrecordCompletion.clone()
    }

    pub(crate) fn foptionaltBorrowSupervisedStart(&self) -> Option<(&ResourceName, &str)> {
        self.optionalrecordCompletion.as_ref()?;
        Some((&self.sName, &self.sReservationLabel))
    }

    pub(crate) fn fnMarkCancelRequested(&self, recordReservation: &Arc<StartReservation>) -> Result<(), OwnedChildRefusal> {
        self.fnRequireReservation(recordReservation)?;
        self.flockLaunch()?.bCancelRequested = true;
        Ok(())
    }

    pub(crate) fn fnRequestCancel(&self, recordReservation: &Arc<StartReservation>) -> Result<(), OwnedChildRefusal> {
        self.fnRequireReservation(recordReservation)?;
        let optionalrecordRequest = {
            let mut lockLaunch = self.flockLaunch()?;
            lockLaunch.bCancelRequested = true;
            lockLaunch.optionalrecordChildRequest.clone()
        };
        if let Some(recordRequest) = optionalrecordRequest {
            recordRequest.fnRequestCancel();
        }
        Ok(())
    }
}

/// An expired worker still owns its observations. Its late return cannot establish success.
#[must_use]
pub(crate) enum StartLaunchOutcome<T> {
    Returned(T),
    Expired { optionalgenericLateResult: Option<T>, resultRequest: Result<(), OwnedChildRefusal> },
}

/// Owns sequential direct children for a single already admitted start attempt.
#[must_use = "Retain the start task through supervision and direct-child settlement"]
pub(crate) struct ReservedStartTask {
    optionalrecordMemory: Option<Arc<ContainerMemoryStore>>,
    optionalrecordPriorExit: Option<ExitedMemoryEvidence>,
    recordControl: Arc<ReservedStartControl>,
    optionaltCreateChild: Option<(Arc<JournalRecord>, OwnedChildIdentity)>,
    optionalidentityStartChild: Option<OwnedChildIdentity>,
    optionalsCreatedContainerId: Option<String>,
    optionalrecordLaunch: Option<OwnedChildLaunch>,
    bLaunchClockStarted: bool,
    bEarlierProcessWasSignalled: bool,
}

/// A launch that finished at its ceiling finished in time, as in Python.
fn fbFinishedInTime(recordFinished: Instant, recordDeadline: Instant) -> bool {
    recordFinished <= recordDeadline
}

impl ReservedStartTask {
    pub(crate) fn frecordIssue(
        dictRegistry: &mut RuntimeOwnershipRegistry, recordOwner: &OwnershipSnapshot,
        recordReservation: Arc<StartReservation>,
    ) -> Result<Self, ReservedStartIssueError> {
        Self::frecordIssueForInitiator(dictRegistry, recordOwner, recordReservation, None)
    }

    pub(crate) fn frecordIssueForInitiator(
        dictRegistry: &mut RuntimeOwnershipRegistry, recordOwner: &OwnershipSnapshot,
        recordReservation: Arc<StartReservation>, optionalidentityInitiator: Option<&BrowserSessionIdentity>,
    ) -> Result<Self, ReservedStartIssueError> {
        let sReservationLabel = fsMintStartReservationLabel().map_err(|_| ReservedStartIssueError::Entropy)?;
        dictRegistry.fnIssueStartTaskForInitiator(
            recordOwner, &recordReservation, &sReservationLabel, optionalidentityInitiator,
        ).map_err(ReservedStartIssueError::Owner)?;
        let recordControl = Arc::new(ReservedStartControl { recordReservation, sReservationLabel,
            sName: recordOwner.fsBorrowResourceName().clone(),
            lockLaunch: Mutex::default(), optionalrecordCompletion: None });
        Ok(Self { recordControl, optionaltCreateChild: None, optionalsCreatedContainerId: None,
            optionalidentityStartChild: None, optionalrecordLaunch: None,
            optionalrecordMemory: None, optionalrecordPriorExit: None, bLaunchClockStarted: false,
            bEarlierProcessWasSignalled: false })
    }

    fn fnRequireReservation(&self, recordReservation: &Arc<StartReservation>) -> Result<(), OwnedChildRefusal> {
        self.recordControl.fnRequireReservation(recordReservation)
    }

    pub(crate) fn fsBorrowReservationLabel(
        &self, recordReservation: &Arc<StartReservation>,
    ) -> Result<&str, OwnedChildRefusal> {
        self.recordControl.fsBorrowReservationLabel(recordReservation)
    }

    pub(crate) fn frecordBorrowControl(&self) -> &ReservedStartControl { &self.recordControl }

    pub(crate) fn frecordBindSupervisor(
        &mut self, recordTicket: watch::Receiver<bool>, recordMemory: Arc<ContainerMemoryStore>,
    ) -> Arc<ReservedStartControl> {
        let recordControl = Arc::get_mut(&mut self.recordControl).expect("first admitted registration owns its control");
        recordControl.optionalrecordCompletion = Some(recordTicket);
        self.optionalrecordMemory = Some(recordMemory);
        Arc::clone(&self.recordControl)
    }

    /// The lifecycle owner has found a stopped incarnation and still holds it by name.
    pub(crate) async fn frecordCapturePriorExit(
        &mut self, recordReservation: &Arc<StartReservation>, recordDocker: bollard::Docker,
        recordPrior: &crate::dockerContainerRead::DockerContainerSnapshot,
    ) -> Result<&ExitedMemoryEvidence, OwnedChildRefusal> {
        self.fsBorrowUnlaunchedStartLabel(recordReservation)?;
        if self.optionalrecordMemory.is_none() { return Err(OwnedChildRefusal::StartControlUnavailable); }
        if recordReservation.ftReadHeartbeat().0 != StartProgress::Reserved {
            return Err(OwnedChildRefusal::StartAlreadyLaunched);
        }
        if self.optionalrecordPriorExit.is_none() {
            let recordEvidence = ExitedMemoryEvidence::frecordRead(recordDocker, &self.recordControl.sName, recordPrior).await;
            self.optionalrecordPriorExit = Some(recordEvidence);
        }
        Ok(self.optionalrecordPriorExit.as_ref().expect("the inspection retains even an unanswered observation"))
    }

    pub(crate) fn fnRecordPriorExit(&self) {
        if let (Some(recordMemory), Some(recordEvidence)) = (&self.optionalrecordMemory, &self.optionalrecordPriorExit) {
            recordMemory.fnRecordExitedEvidence(&self.recordControl.sName, recordEvidence);
        }
    }

    /// The detached supervisor times the whole launch once, before settlement.
    /// The launch reports when it finished: at the ceiling is in time and later is
    /// not, however late the runtime woke to judge it. Expiry requests cancellation
    /// and keeps polling the same worker until it returns.
    pub(crate) async fn frecordRunStartWithCeiling<T, F>(
        &mut self, recordReservation: &Arc<StartReservation>, recordCeiling: Duration,
        recordExpired: oneshot::Sender<Result<(), OwnedChildRefusal>>, genericLaunch: F,
    ) -> Result<StartLaunchOutcome<T>, OwnedChildRefusal>
    where F: AsyncFnOnce(&mut ReservedStartTask) -> (T, Instant),
    {
        self.fsBorrowUnlaunchedStartLabel(recordReservation)?;
        if self.bLaunchClockStarted { return Err(OwnedChildRefusal::StartAlreadyLaunched); }
        if self.recordControl.optionalrecordCompletion.is_none() { return Err(OwnedChildRefusal::StartControlUnavailable); }
        let recordDeadline = Instant::now().checked_add(recordCeiling).ok_or(OwnedChildRefusal::InvalidTiming)?;
        self.bLaunchClockStarted = true;
        let recordControl = Arc::clone(&self.recordControl);
        let genericExpire = || {
            let resultRequest = recordControl.fnRequestCancel(recordReservation);
            let _ = recordExpired.send(resultRequest);
            resultRequest
        };
        if recordCeiling.is_zero() {
            return Ok(StartLaunchOutcome::Expired { optionalgenericLateResult: None, resultRequest: genericExpire() });
        }
        let futureLaunch = genericLaunch(self);
        tokio::pin!(futureLaunch);
        match tokio::time::timeout_at(recordDeadline, &mut futureLaunch).await {
            Ok((genericResult, recordFinished)) if fbFinishedInTime(recordFinished, recordDeadline) =>
                Ok(StartLaunchOutcome::Returned(genericResult)),
            Ok((genericLateResult, _)) => Ok(StartLaunchOutcome::Expired {
                optionalgenericLateResult: Some(genericLateResult), resultRequest: genericExpire() }),
            Err(_) => {
                let resultRequest = genericExpire();
                let (genericLateResult, _) = futureLaunch.await;
                Ok(StartLaunchOutcome::Expired { optionalgenericLateResult: Some(genericLateResult), resultRequest })
            }
        }
    }

    pub(crate) fn fsBorrowUnlaunchedStartLabel(
        &self, recordReservation: &Arc<StartReservation>,
    ) -> Result<&str, OwnedChildRefusal> {
        let sLabel = self.fsBorrowReservationLabel(recordReservation)?;
        if self.optionalrecordLaunch.is_some() { return Err(OwnedChildRefusal::StartAlreadyLaunched); }
        Ok(sLabel)
    }

    /// Only the child designated for this promotion can supply the ID.
    pub(crate) fn fsRecordObservedCreatedContainerId(
        &mut self, recordReservation: &Arc<StartReservation>, recordPromotion: &Arc<JournalRecord>,
    ) -> Result<&str, OwnedChildRefusal> {
        self.fnRequireReservation(recordReservation)?;
        let identityCreate = self.fidentityRequireCreatePromotion(recordPromotion)?;
        if self.optionalsCreatedContainerId.is_none() {
            let recordLaunch = self.optionalrecordLaunch.as_ref().ok_or(OwnedChildRefusal::MissingCreateChild)?;
            let recordReceipt = recordLaunch.recordChild.frecordBorrowReceipt(identityCreate)?;
            self.optionalsCreatedContainerId = Some(fsReadCreateChildContainerId(&recordReceipt)?.to_owned());
        }
        Ok(self.optionalsCreatedContainerId.as_deref().unwrap())
    }

    fn fidentityRequireCreatePromotion(&self, recordPromotion: &Arc<JournalRecord>)
        -> Result<&OwnedChildIdentity, OwnedChildRefusal>
    {
        let (recordDesignated, identityCreate) = self.optionaltCreateChild.as_ref()
            .ok_or(OwnedChildRefusal::MissingCreateChild)?;
        if !Arc::ptr_eq(recordDesignated, recordPromotion) {
            return Err(OwnedChildRefusal::WrongCreatePromotion);
        }
        Ok(identityCreate)
    }

    pub(crate) fn fsRequireCreatedStartTarget(
        &self, recordReservation: &Arc<StartReservation>, recordPromotion: &Arc<JournalRecord>,
    ) -> Result<&str, OwnedChildRefusal> {
        self.fnRequireReservation(recordReservation)?;
        if self.recordControl.flockLaunch()?.bCancelRequested {
            return Err(OwnedChildRefusal::StartCancelled);
        }
        let identityCreate = self.fidentityRequireCreatePromotion(recordPromotion)?;
        let recordLaunch = self.optionalrecordLaunch.as_ref().ok_or(OwnedChildRefusal::MissingCreateChild)?;
        recordLaunch.recordChild.fnRequireIdentity(identityCreate)?;
        self.optionalsCreatedContainerId.as_deref().ok_or(OwnedChildRefusal::UnconfirmedCreateChild)
    }

    pub(crate) fn foptionalsBorrowCreatedContainerId(
        &self, recordReservation: &Arc<StartReservation>,
    ) -> Result<Option<&str>, OwnedChildRefusal> {
        self.fnRequireReservation(recordReservation)?;
        Ok(self.optionalsCreatedContainerId.as_deref())
    }

    /// A cancellation request can follow a clean exit of the designated start child.
    pub(crate) fn ftRequireStartedContainer(
        &self, recordReservation: &Arc<StartReservation>, recordPromotion: &Arc<JournalRecord>,
    ) -> Result<(&str, bool), OwnedChildRefusal> {
        self.fnRequireReservation(recordReservation)?;
        self.fidentityRequireCreatePromotion(recordPromotion)?;
        let identityStart = self.optionalidentityStartChild.as_ref()
            .ok_or(OwnedChildRefusal::MissingDesignatedStartChild)?;
        let recordLaunch = self.optionalrecordLaunch.as_ref().ok_or(OwnedChildRefusal::MissingStartChild)?;
        let recordReceipt = recordLaunch.recordChild.frecordBorrowReceipt(identityStart)?;
        if !recordReceipt.fbIsDirectChildSettled() {
            return Err(OwnedChildRefusal::UnsettledStartChild);
        }
        if !recordReceipt.fbStartExitedSuccessfully() {
            return Err(OwnedChildRefusal::FailedStartChild);
        }
        let sTarget = self.optionalsCreatedContainerId.as_deref()
            .ok_or(OwnedChildRefusal::UnconfirmedCreateChild)?;
        let bCancellationRequested = self.recordControl.flockLaunch()?.bCancelRequested || recordReceipt.bCancelRequested
            || recordReceipt.optionalrecordStopReason == Some(OwnedChildStopReason::CancelRequested);
        Ok((sTarget, bCancellationRequested))
    }

    pub(crate) fn fnLaunchAdmittedStart(
        &mut self, recordLaunch: AdmittedStartLaunch<'_>,
        recordLimits: OwnedChildCaptureLimits, recordTiming: OwnedChildTiming,
    ) -> Result<(), OwnedChildSpawnFailure> {
        if self.optionalidentityStartChild.is_some() {
            return Err(OwnedChildSpawnFailure::Refused(OwnedChildRefusal::StartChildAlreadyDesignated));
        }
        let (recordReservation, processCommand) = recordLaunch.ftTakeLaunch();
        self.fnLaunchChild(recordReservation, processCommand, Vec::new(), recordLimits, recordTiming)?;
        self.optionalidentityStartChild = self.optionalrecordLaunch.as_ref()
            .map(|recordLaunch| recordLaunch.identityChild.clone());
        Ok(())
    }

    pub(crate) fn fnMarkCancelRequested(&mut self, recordReservation: &Arc<StartReservation>) -> Result<(), OwnedChildRefusal> {
        self.recordControl.fnMarkCancelRequested(recordReservation)
    }

    pub(crate) fn fnRequestCancel(&mut self, recordReservation: &Arc<StartReservation>) -> Result<(), OwnedChildRefusal> {
        self.recordControl.fnRequestCancel(recordReservation)
    }

    /// Check and adopt synchronously so an await cannot lose custody of a spawned child.
    pub(crate) fn fnLaunchChild(
        &mut self, recordReservation: &Arc<StartReservation>, processCommand: Command, baInput: Vec<u8>,
        recordLimits: OwnedChildCaptureLimits, recordTiming: OwnedChildTiming,
    ) -> Result<(), OwnedChildSpawnFailure> {
        self.fnLaunchChildWithPublication(recordReservation, processCommand, baInput, recordLimits, recordTiming, || {})
    }

    fn fnLaunchChildWithPublication<F>(
        &mut self, recordReservation: &Arc<StartReservation>, processCommand: Command, baInput: Vec<u8>,
        recordLimits: OwnedChildCaptureLimits, recordTiming: OwnedChildTiming, genericAfterPublication: F,
    ) -> Result<(), OwnedChildSpawnFailure>
    where F: FnOnce(),
    {
        self.fnRequireReservation(recordReservation).map_err(OwnedChildSpawnFailure::Refused)?;
        let resultValidation = fnValidateChildLaunch(&baInput, &recordLimits, &recordTiming);
        let recordRequest = OwnedChildRequest::frecordCreate();
        let optionalrecordPrevious = {
            let mut lockLaunch = self.recordControl.flockLaunch().map_err(OwnedChildSpawnFailure::Refused)?;
            if lockLaunch.bCancelRequested {
                return Err(OwnedChildSpawnFailure::Refused(OwnedChildRefusal::StartCancelled));
            }
            if let Some(recordLaunch) = &self.optionalrecordLaunch {
                let recordReceipt = recordLaunch.recordChild.frecordBorrowReceipt(&recordLaunch.identityChild)
                    .map_err(OwnedChildSpawnFailure::Refused)?;
                if !recordReceipt.fbIsDirectChildSettled() {
                    return Err(OwnedChildSpawnFailure::Refused(OwnedChildRefusal::UnsettledStartChild));
                }
                self.bEarlierProcessWasSignalled |= recordReceipt.fbWasSignalled();
            }
            resultValidation.map_err(OwnedChildSpawnFailure::Refused)?;
            lockLaunch.optionalrecordChildRequest.replace(Arc::clone(&recordRequest))
        };
        // Cancel can mark this exact request while spawn is in flight. Only the child owner delivers signals.
        genericAfterPublication();
        match frecordSpawnCheckedChild(processCommand, baInput, recordLimits, recordTiming, recordRequest) {
            Ok(recordLaunch) => {
                self.optionalrecordLaunch = Some(recordLaunch);
                Ok(())
            }
            Err(errorSpawn) => {
                if let Ok(mut lockLaunch) = self.recordControl.flockLaunch() {
                    lockLaunch.optionalrecordChildRequest = optionalrecordPrevious;
                }
                Err(OwnedChildSpawnFailure::Io(errorSpawn))
            }
        }
    }

    /// The fixture supplies a local command. Real Docker creation has no caller here.
    #[cfg(test)]
    pub(crate) fn fnLaunchCreateFixture(
        &mut self, recordReservation: &Arc<StartReservation>, recordPromotion: Arc<JournalRecord>,
        processCommand: Command, recordLimits: OwnedChildCaptureLimits, recordTiming: OwnedChildTiming,
    ) -> Result<(), OwnedChildSpawnFailure> {
        if self.optionaltCreateChild.is_some() {
            return Err(OwnedChildSpawnFailure::Refused(OwnedChildRefusal::CreateChildAlreadyDesignated));
        }
        self.fnLaunchChildWithPublication(recordReservation, processCommand, Vec::new(), recordLimits, recordTiming,
            || recordReservation.fnRecordStartProgress(StartProgress::Creating))?;
        let identityChild = self.optionalrecordLaunch.as_ref().unwrap().identityChild.clone();
        self.optionaltCreateChild = Some((recordPromotion, identityChild));
        Ok(())
    }

    /// The caller can drop this wait to record cancellation, then resume on the same child.
    pub(crate) async fn frecordSuperviseCurrent(
        &mut self, recordReservation: &Arc<StartReservation>,
    ) -> Result<OwnedChildReceipt<'_>, OwnedChildRefusal> {
        self.fnRequireReservation(recordReservation)?;
        let recordLaunch = self.optionalrecordLaunch.as_mut().ok_or(OwnedChildRefusal::MissingStartChild)?;
        let recordReceipt = recordLaunch.recordChild.frecordSupervise(&recordLaunch.identityChild).await?;
        if self.optionalsCreatedContainerId.is_none() && self.optionaltCreateChild.as_ref()
            .is_some_and(|(_, identityCreate)| Arc::ptr_eq(&identityCreate.recordIdentity, &recordLaunch.identityChild.recordIdentity))
        {
            self.optionalsCreatedContainerId = fsReadCreateChildContainerId(&recordReceipt).ok().map(str::to_owned);
        }
        if self.optionalidentityStartChild.as_ref()
            .is_some_and(|identityStart| Arc::ptr_eq(&identityStart.recordIdentity, &recordLaunch.identityChild.recordIdentity))
            && recordReceipt.fbIsDirectChildSettled() && recordReceipt.fbStartExitedSuccessfully()
        {
            recordReservation.fnRecordStartProgress(StartProgress::Started);
        }
        Ok(recordReceipt)
    }

    /// Return the current child's observed exit and whether any direct child was signalled.
    pub(crate) fn ftReadDirectChildFacts(
        &self, recordReservation: &Arc<StartReservation>,
    ) -> Result<(Option<ExitStatus>, bool), OwnedChildRefusal> {
        self.fnRequireReservation(recordReservation)?;
        let Some(recordLaunch) = &self.optionalrecordLaunch else { return Ok((None, false)); };
        let recordReceipt = recordLaunch.recordChild.frecordBorrowReceipt(&recordLaunch.identityChild)?;
        Ok((recordReceipt.optionalprocessExit,
            self.bEarlierProcessWasSignalled || recordReceipt.fbWasSignalled()))
    }

    /// After cancellation closes launch admission, report (directly settled, any signal sent).
    /// A task that never launched a child is directly settled once admission closes.
    pub(crate) fn ftReadCancelledDirectSettlement(
        &self, recordReservation: &Arc<StartReservation>,
    ) -> Result<(bool, bool), OwnedChildRefusal> {
        self.fnRequireReservation(recordReservation)?;
        if !self.recordControl.flockLaunch()?.bCancelRequested { return Err(OwnedChildRefusal::StartAdmissionOpen); }
        let Some(recordLaunch) = &self.optionalrecordLaunch else { return Ok((true, false)); };
        let recordReceipt = recordLaunch.recordChild.frecordBorrowReceipt(&recordLaunch.identityChild)?;
        Ok((recordReceipt.fbIsDirectChildSettled(),
            self.bEarlierProcessWasSignalled || recordReceipt.fbWasSignalled()))
    }
}

fn fsReadCreateChildContainerId<'a>(recordReceipt: &OwnedChildReceipt<'a>) -> Result<&'a str, OwnedChildRefusal> {
    if !recordReceipt.fbIsDirectChildSettled() {
        return Err(OwnedChildRefusal::UnconfirmedCreateChild);
    }
    if !recordReceipt.optionalprocessExit.is_some_and(|processExit| processExit.success()) {
        return Err(OwnedChildRefusal::FailedCreateChild);
    }
    let recordStdout = recordReceipt.recordStdout;
    if recordReceipt.bOutputAbandoned || !recordStdout.bEofObserved || recordStdout.bCaptureLimited
        || recordStdout.bCounterOverflowed || recordStdout.iObservedBytes != recordStdout.baRetained.len() as u128
    {
        return Err(OwnedChildRefusal::IncompleteCreateStdout);
    }
    let sContainerId = std::str::from_utf8(&recordStdout.baRetained)
        .map_err(|_| OwnedChildRefusal::InvalidCreatedContainerId)?.trim();
    if !fbIsLowercaseHexIdentifier(sContainerId, 64) {
        return Err(OwnedChildRefusal::InvalidCreatedContainerId);
    }
    Ok(sContainerId)
}

impl OwnedChild {
    fn fnRequireIdentity(&self, identityExpected: &OwnedChildIdentity) -> Result<(), OwnedChildRefusal> {
        if Arc::ptr_eq(&self.identityChild.recordIdentity, &identityExpected.recordIdentity) { Ok(()) }
        else { Err(OwnedChildRefusal::WrongChild) }
    }

    fn fnRecordIssue(&mut self, recordStage: OwnedChildIoStage, errorIo: io::Error, optionaliUncertainDescriptor: Option<i32>) {
        self.listIssues.push(OwnedChildIoIssue { recordStage, errorIo, optionaliUncertainDescriptor });
    }

    fn fnClosePipe(&mut self, recordPipe: OwnedChildPipe) {
        let optionalresultDescriptor: Option<io::Result<OwnedFd>> = match recordPipe {
            OwnedChildPipe::Stdin => self.optionalfileStdin.take().map(ChildStdin::into_owned_fd),
            OwnedChildPipe::Stdout => self.optionalfileStdout.take().map(ChildStdout::into_owned_fd),
            OwnedChildPipe::Stderr => self.optionalfileStderr.take().map(ChildStderr::into_owned_fd),
        };
        let Some(resultDescriptor) = optionalresultDescriptor else { return; };
        let (recordDetachStage, recordCloseStage) = match recordPipe {
            OwnedChildPipe::Stdin => (OwnedChildIoStage::DetachStdin, OwnedChildIoStage::CloseStdin),
            OwnedChildPipe::Stdout => (OwnedChildIoStage::DetachStdout, OwnedChildIoStage::CloseStdout),
            OwnedChildPipe::Stderr => (OwnedChildIoStage::DetachStderr, OwnedChildIoStage::CloseStderr),
        };
        let recordClosed = match resultDescriptor {
            Ok(fileDescriptor) => match operatingSystem::fnCloseFile(File::from(fileDescriptor)) {
                Ok(()) => OwnedChildCloseState::CheckedClosed,
                Err((errorIo, iDescriptor)) => {
                    self.fnRecordIssue(recordCloseStage, errorIo, Some(iDescriptor)); OwnedChildCloseState::Uncertain
                }
            },
            Err(errorIo) => {
                self.fnRecordIssue(recordDetachStage, errorIo, None); OwnedChildCloseState::Uncertain
            }
        };
        match recordPipe {
            OwnedChildPipe::Stdin => self.recordStdinClose = recordClosed,
            OwnedChildPipe::Stdout => self.recordStdout.recordClose = recordClosed,
            OwnedChildPipe::Stderr => self.recordStderr.recordClose = recordClosed,
        }
    }

    fn fnObserveExit(&mut self) {
        if self.optionalprocessExit.is_some() { return; }
        match self.processChild.try_wait() {
            Ok(Some(processExit)) => {
                self.optionalprocessExit = Some(processExit);
                self.fnClosePipe(OwnedChildPipe::Stdin);
                self.optionalrecordDrainDeadline = self.foptionalrecordDeadlineAfter(self.recordTiming.recordPipeDrainGrace);
            }
            Ok(None) => {},
            Err(errorIo) => { self.fnRecordIssue(OwnedChildIoStage::ObserveExit, errorIo, None); self.bWaitUncertain = true; }
        }
    }

    fn foptionalrecordDeadlineAfter(&mut self, recordGrace: Duration) -> Option<Instant> {
        let optionalrecordDeadline = Instant::now().checked_add(recordGrace);
        if optionalrecordDeadline.is_none() {
            self.fnRecordIssue(OwnedChildIoStage::Deadline, io::Error::new(io::ErrorKind::InvalidInput, "child cleanup deadline overflow"), None);
            self.bWaitUncertain = true;
        }
        optionalrecordDeadline
    }

    fn fnBeginStop(&mut self, recordReason: OwnedChildStopReason) {
        if self.optionalrecordStopReason.is_some() || self.optionalprocessExit.is_some() { return; }
        self.optionalrecordStopReason = Some(recordReason);
        self.fnClosePipe(OwnedChildPipe::Stdin);
        match signalSystem::frecordTerminateOwnChild(&mut self.processChild) {
            Ok(OwnedChildSignal::AlreadyExited(processExit)) => {
                self.optionalprocessExit = Some(processExit);
                self.optionalrecordDrainDeadline = self.foptionalrecordDeadlineAfter(self.recordTiming.recordPipeDrainGrace);
            }
            Ok(OwnedChildSignal::TerminateSent) => {
                self.bTerminateSent = true;
                self.optionalrecordEscalationDeadline = self.foptionalrecordDeadlineAfter(self.recordTiming.recordTerminateGrace);
            }
            Err((recordStage, errorIo)) => {
                self.bWaitUncertain |= recordStage == OwnedChildIoStage::ObserveExit;
                self.fnRecordIssue(recordStage, errorIo, None); self.bSignalUncertain = true;
            }
        }
    }

    fn fnEscalateIfDue(&mut self) {
        if self.optionalprocessExit.is_some() || self.bKillRequested || self.bSignalUncertain || self.bWaitUncertain { return; }
        if !self.optionalrecordEscalationDeadline.is_some_and(|recordDeadline| Instant::now() >= recordDeadline) { return; }
        self.fnObserveExit();
        if self.optionalprocessExit.is_some() || self.bWaitUncertain { return; }
        match self.processChild.start_kill() {
            Ok(()) => {
                self.bKillRequested = true;
                self.optionalrecordFinalWaitDeadline = self.foptionalrecordDeadlineAfter(self.recordTiming.recordFinalWaitGrace);
            }
            Err(errorIo) => { self.fnRecordIssue(OwnedChildIoStage::Kill, errorIo, None); self.bSignalUncertain = true; }
        }
    }

    fn fnAbandonOutput(&mut self) {
        self.bOutputAbandoned |= self.optionalfileStdout.is_some() || self.optionalfileStderr.is_some();
        self.fnClosePipe(OwnedChildPipe::Stdin);
        self.fnClosePipe(OwnedChildPipe::Stdout);
        self.fnClosePipe(OwnedChildPipe::Stderr);
    }

    pub(crate) fn frecordBorrowReceipt(&self, identityExpected: &OwnedChildIdentity) -> Result<OwnedChildReceipt<'_>, OwnedChildRefusal> {
        self.fnRequireIdentity(identityExpected)?;
        Ok(OwnedChildReceipt { iSpawnedPid: self.iSpawnedPid, optionalprocessExit: self.optionalprocessExit,
            optionalrecordStopReason: self.optionalrecordStopReason, bCancelRequested: self.recordRequest.recordCancelRequested.load(Ordering::Acquire),
            bTerminateSent: self.bTerminateSent, bKillRequested: self.bKillRequested, bCleanupWaitExpired: self.bCleanupWaitExpired,
            bOutputAbandoned: self.bOutputAbandoned, bWaitUncertain: self.bWaitUncertain || self.bSignalUncertain,
            iInputBytes: self.baInput.len(), iInputBytesWritten: self.iInputBytesWritten, recordStdinClose: self.recordStdinClose,
            recordStdout: &self.recordStdout, recordStderr: &self.recordStderr, listIssues: &self.listIssues })
    }

    /// One cancellation-safe byte-pipe observation; progress is kept in the owning object.
    pub(crate) async fn frecordObserveNext(&mut self, identityExpected: &OwnedChildIdentity) -> Result<OwnedChildObservation, OwnedChildRefusal> {
        self.fnRequireIdentity(identityExpected)?;
        let bHadExit = self.optionalprocessExit.is_some();
        self.fnObserveExit();
        if !bHadExit && self.optionalprocessExit.is_some() { return Ok(OwnedChildObservation::Exit); }
        if self.iInputBytesWritten == self.baInput.len() { self.fnClosePipe(OwnedChildPipe::Stdin); }
        let mut baStdout = [0u8; I_OWNED_CHILD_CHUNK_BYTES];
        let mut baStderr = [0u8; I_OWNED_CHILD_CHUNK_BYTES];
        let recordWake = Instant::now() + Duration::from_millis(F_OWNED_CHILD_REAP_POLL_MILLISECONDS);
        let recordRequest = self.recordRequest.clone();
        let recordEvent = tokio::select! {
            resultRead = async { self.optionalfileStdout.as_mut().unwrap().read(&mut baStdout).await }, if self.optionalfileStdout.is_some() => OwnedChildPoll::Stdout(resultRead),
            resultRead = async { self.optionalfileStderr.as_mut().unwrap().read(&mut baStderr).await }, if self.optionalfileStderr.is_some() => OwnedChildPoll::Stderr(resultRead),
            resultWrite = async { self.optionalfileStdin.as_mut().unwrap().write(&self.baInput[self.iInputBytesWritten..]).await }, if self.optionalfileStdin.is_some() && self.iInputBytesWritten < self.baInput.len() => OwnedChildPoll::Stdin(resultWrite),
            _ = fnAwaitCancellation(&recordRequest), if self.optionalrecordStopReason.is_none() => OwnedChildPoll::Cancel,
            _ = sleep_until(recordWake) => OwnedChildPoll::Clock,
        };
        match recordEvent {
            OwnedChildPoll::Stdout(Ok(0)) => { self.recordStdout.bEofObserved = true; self.fnClosePipe(OwnedChildPipe::Stdout); Ok(OwnedChildObservation::Stdout) }
            OwnedChildPoll::Stdout(Ok(iRead)) => { self.recordStdout.fnRecordBytes(&baStdout[..iRead]); Ok(OwnedChildObservation::Stdout) }
            OwnedChildPoll::Stdout(Err(errorIo)) => { self.fnRecordIssue(OwnedChildIoStage::ReadStdout, errorIo, None); self.fnClosePipe(OwnedChildPipe::Stdout); Ok(OwnedChildObservation::Stdout) }
            OwnedChildPoll::Stderr(Ok(0)) => { self.recordStderr.bEofObserved = true; self.fnClosePipe(OwnedChildPipe::Stderr); Ok(OwnedChildObservation::Stderr) }
            OwnedChildPoll::Stderr(Ok(iRead)) => { self.recordStderr.fnRecordBytes(&baStderr[..iRead]); Ok(OwnedChildObservation::Stderr) }
            OwnedChildPoll::Stderr(Err(errorIo)) => { self.fnRecordIssue(OwnedChildIoStage::ReadStderr, errorIo, None); self.fnClosePipe(OwnedChildPipe::Stderr); Ok(OwnedChildObservation::Stderr) }
            OwnedChildPoll::Stdin(Ok(0)) => { self.fnRecordIssue(OwnedChildIoStage::WriteStdin, io::Error::new(io::ErrorKind::WriteZero, "child stdin wrote no bytes"), None); self.fnClosePipe(OwnedChildPipe::Stdin); Ok(OwnedChildObservation::Stdin) }
            OwnedChildPoll::Stdin(Ok(iWritten)) => { self.iInputBytesWritten += iWritten; if self.iInputBytesWritten == self.baInput.len() { self.fnClosePipe(OwnedChildPipe::Stdin); } Ok(OwnedChildObservation::Stdin) }
            OwnedChildPoll::Stdin(Err(errorIo)) => { self.fnRecordIssue(OwnedChildIoStage::WriteStdin, errorIo, None); self.fnClosePipe(OwnedChildPipe::Stdin); Ok(OwnedChildObservation::Stdin) }
            OwnedChildPoll::Cancel => Ok(OwnedChildObservation::Cancel),
            OwnedChildPoll::Clock => Ok(OwnedChildObservation::Clock),
        }
    }

    /// Cancellation of this future leaves Child, pipes, counters and deadlines owned here.
    /// A receipt confirms only its explicit direct-child/pipe facts, never resource settlement.
    pub(crate) async fn frecordSupervise(&mut self, identityExpected: &OwnedChildIdentity) -> Result<OwnedChildReceipt<'_>, OwnedChildRefusal> {
        self.fnRequireIdentity(identityExpected)?;
        loop {
            self.fnObserveExit();
            if self.bWaitUncertain || self.bSignalUncertain { break; }
            if self.optionalprocessExit.is_some() && self.optionalfileStdout.is_none() && self.optionalfileStderr.is_none() { break; }
            if self.recordRequest.recordCancelRequested.load(Ordering::Acquire) { self.fnBeginStop(OwnedChildStopReason::CancelRequested); }
            if self.recordTiming.optionalrecordExecutionDeadline.is_some_and(|recordDeadline| Instant::now() >= recordDeadline) { self.fnBeginStop(OwnedChildStopReason::ExecutionDeadline); }
            self.fnEscalateIfDue();
            if self.bWaitUncertain || self.bSignalUncertain { break; }
            if self.optionalprocessExit.is_none() && self.optionalrecordFinalWaitDeadline.is_some_and(|recordDeadline| Instant::now() >= recordDeadline) {
                self.bCleanupWaitExpired = true; self.fnAbandonOutput(); break;
            }
            if self.optionalprocessExit.is_some() && self.optionalrecordDrainDeadline.is_some_and(|recordDeadline| Instant::now() >= recordDeadline) {
                self.fnAbandonOutput(); break;
            }
            let _ = self.frecordObserveNext(identityExpected).await?;
        }
        self.frecordBorrowReceipt(identityExpected)
    }
}

async fn fnAwaitCancellation(recordRequest: &OwnedChildRequest) {
    loop {
        let recordNotified = recordRequest.recordWake.notified();
        if recordRequest.recordCancelRequested.load(Ordering::Acquire) { return; }
        recordNotified.await;
    }
}

#[derive(Debug)]
pub(crate) enum ProcessClaimObservation {
    Missing,
    PresentWithoutClaim,
    PresentWithoutClock(processStartClock::ProcessStartClockError),
    Consistent,
    LaterThanClaim,
}

/// Observe the requested PID and compare its estimated start to an already parsed claim.
/// The optional instant is evidence from ps, independent of the initial presence check.
pub(crate) async fn ftObserveProcessClaim(
    tRequest: (i32, Option<SystemTime>),
) -> io::Result<(ProcessClaimObservation, Option<SystemTime>)> {
    let (iPid, optionalrecordClaim) = tRequest;
    if !fbProbeProcessPresence(iPid)? {
        return Ok((ProcessClaimObservation::Missing, None));
    }
    let Some(recordClaim) = optionalrecordClaim else {
        return Ok((ProcessClaimObservation::PresentWithoutClaim, None));
    };
    let recordStart = match processStartClock::ftReadProcessStartClock(iPid).await {
        Ok((recordStart, _)) => recordStart,
        Err(errorClock) => return Ok((ProcessClaimObservation::PresentWithoutClock(errorClock), None)),
    };
    let recordObservation = if processStartClock::fbIsStartClockConsistentWithClaim((recordStart, recordClaim)) {
        ProcessClaimObservation::Consistent
    } else {
        ProcessClaimObservation::LaterThanClaim
    };
    Ok((recordObservation, Some(recordStart)))
}

mod signalSystem {
    use super::{Child, OwnedChildIoStage, OwnedChildSignal};
    use std::io;

    pub(crate) fn fiReadCurrentProcessGroup() -> i32 {
        // SAFETY: getpgrp reads the caller's group and takes no arguments or pointers.
        #[allow(unsafe_code)]
        unsafe { libc::getpgrp() }
    }

    pub(crate) fn fbProbeProcessPresence(iPid: i32) -> io::Result<bool> {
        if iPid <= 0 {
            return Err(io::Error::new(io::ErrorKind::InvalidInput, "process probe requires a positive PID"));
        }
        // SAFETY: The positive PID selects one process, and signal zero only checks existence and permissions.
        #[allow(unsafe_code)]
        let iStatus = unsafe { libc::kill(iPid, 0) };
        if iStatus == 0 { return Ok(true); }
        fbClassifyProcessPresenceError(io::Error::last_os_error())
    }

    pub(crate) fn fbProbeProcessGroupEmpty(iGroup: i32) -> io::Result<bool> {
        if iGroup < 2 {
            return Err(io::Error::new(io::ErrorKind::InvalidInput, "group probe requires a group ID of at least two"));
        }
        // SAFETY: Group IDs of at least two select an explicit group, and signal zero delivers nothing.
        #[allow(unsafe_code)]
        let iStatus = unsafe { libc::killpg(iGroup, 0) };
        if iStatus == 0 { return Ok(false); }
        fbClassifyGroupEmptyError(io::Error::last_os_error())
    }

    fn fbClassifyProcessPresenceError(errorIo: io::Error) -> io::Result<bool> {
        match errorIo.raw_os_error() {
            Some(libc::ESRCH) => Ok(false),
            Some(libc::EPERM | libc::EACCES) => Ok(true),
            _ => Err(errorIo),
        }
    }

    fn fbClassifyGroupEmptyError(errorIo: io::Error) -> io::Result<bool> {
        if errorIo.raw_os_error() == Some(libc::ESRCH) { Ok(true) } else { Err(errorIo) }
    }

    /// Exclusive owned Child, one waiter, no external reaper or borrowed PID.
    #[allow(unsafe_code)]
    pub(super) fn frecordTerminateOwnChild(processChild: &mut Child) -> Result<OwnedChildSignal, (OwnedChildIoStage, io::Error)> {
        if let Some(processExit) = processChild.try_wait().map_err(|errorIo| (OwnedChildIoStage::ObserveExit, errorIo))? { return Ok(OwnedChildSignal::AlreadyExited(processExit)); }
        let iPid = processChild.id().and_then(|iPid| i32::try_from(iPid).ok())
            .filter(|&iPid| iPid > 0).ok_or_else(|| io::Error::new(io::ErrorKind::InvalidData, "owned child has no usable unreaped PID")).map_err(|errorIo| (OwnedChildIoStage::Terminate, errorIo))?;
        // A live unreaped direct child retains its PID; this module never accepts one from a caller.
        if unsafe { libc::kill(iPid, libc::SIGTERM) } == 0 { Ok(OwnedChildSignal::TerminateSent) }
        else { Err((OwnedChildIoStage::Terminate, io::Error::last_os_error())) }
    }

    #[cfg(test)]
    mod tests {
        use super::*;

        #[test]
        fn fnDistinguishAbsentDeniedAndUnresolvedPresenceProbes() {
            assert!(!fbClassifyProcessPresenceError(io::Error::from_raw_os_error(libc::ESRCH)).unwrap());
            assert!(fbClassifyGroupEmptyError(io::Error::from_raw_os_error(libc::ESRCH)).unwrap());
            for iDenied in [libc::EPERM, libc::EACCES] {
                assert!(fbClassifyProcessPresenceError(io::Error::from_raw_os_error(iDenied)).unwrap());
                assert_eq!(fbClassifyGroupEmptyError(io::Error::from_raw_os_error(iDenied)).unwrap_err().raw_os_error(), Some(iDenied));
            }
            assert_eq!(fbClassifyProcessPresenceError(io::Error::from_raw_os_error(libc::EIO)).unwrap_err().raw_os_error(), Some(libc::EIO));
            assert_eq!(fbClassifyGroupEmptyError(io::Error::from_raw_os_error(libc::EIO)).unwrap_err().raw_os_error(), Some(libc::EIO));
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs::{self, DirBuilder};
    use std::os::fd::AsRawFd;
    use std::os::unix::fs::DirBuilderExt;
    use std::os::unix::process::{CommandExt, ExitStatusExt};
    use std::sync::atomic::AtomicU64;
    use vaibify_domain::operationJournal::{JournalInteger, PythonString};
    use vaibify_domain::ownershipIdentity::{OwnershipIdentity, S_NO_PRIOR_OWNER};
    use vaibify_domain::resourceIdentity::{
        BrowserSessionIdentity, LeaseGeneration, LeaseIdentity, ResourceId, ResourceName,
    };

    static I_NEXT_FIXTURE: AtomicU64 = AtomicU64::new(0);

    #[test]
    fn fnMatchTheParentGroupObservedByARealChild() {
        let recordOutput = std::process::Command::new("python3").args([
            "-I", "-B", "-c", "import os; print(os.getpgid(os.getppid()))",
        ]).output().unwrap();
        assert!(recordOutput.status.success());
        let iObserved = std::str::from_utf8(&recordOutput.stdout).unwrap().trim().parse::<i32>().unwrap();
        assert!(iObserved > 0);
        assert_eq!(fiReadCurrentProcessGroup(), iObserved);
    }

    #[tokio::test]
    async fn fnRefuseUnsupportedProcessAndGroupPresenceTargets() {
        for iNumber in [0, -1, i32::MIN] {
            assert_eq!(fbProbeProcessPresence(iNumber).unwrap_err().kind(), io::ErrorKind::InvalidInput);
            assert_eq!(fbProbeProcessGroupEmpty(iNumber).unwrap_err().kind(), io::ErrorKind::InvalidInput);
            assert_eq!(ftObserveProcessClaim((iNumber, None)).await.unwrap_err().kind(), io::ErrorKind::InvalidInput);
        }
        assert_eq!(fbProbeProcessGroupEmpty(1).unwrap_err().kind(), io::ErrorKind::InvalidInput);
    }

    #[tokio::test]
    async fn fnObserveTheDisposableProcessClaimAndGroupBeforeAndAfterReaping() {
        const S_WAIT: &str = "import select\nselect.select([0], [], [], 15)\n";
        let fprocessSpawnFixture = |iGroup| {
            let mut processCommand = Command::new("python3");
            processCommand.args(["-I", "-B", "-c", S_WAIT]).stdin(Stdio::piped());
            processCommand.as_std_mut().process_group(iGroup);
            processCommand.spawn().unwrap()
        };
        let mut processLeader = fprocessSpawnFixture(0);
        let iLeader = i32::try_from(processLeader.id().unwrap()).unwrap();
        let mut processMember = fprocessSpawnFixture(iLeader);
        let iMember = i32::try_from(processMember.id().unwrap()).unwrap();
        let resultProcess = fbProbeProcessPresence(iLeader);
        let resultGroup = fbProbeProcessGroupEmpty(iLeader);
        let resultWithoutClaim = ftObserveProcessClaim((iLeader, None)).await;
        processStartClock::fnWaitForFixtureElapsedSecond().await;
        let recordNow = SystemTime::now();
        let resultConsistent = tokio::time::timeout(Duration::from_secs(5),
            ftObserveProcessClaim((iLeader, Some(recordNow + Duration::from_secs(5))))).await;
        let resultLater = tokio::time::timeout(Duration::from_secs(5),
            ftObserveProcessClaim((iLeader, Some(recordNow - Duration::from_secs(30))))).await;
        let resultLeaderWaiting = processLeader.try_wait();
        let resultMemberWaiting = processMember.try_wait();
        drop(processLeader.stdin.take());
        let resultLeaderExit = tokio::time::timeout(Duration::from_secs(4), processLeader.wait()).await;
        let tSurviving = (fbProbeProcessPresence(iLeader), fbProbeProcessGroupEmpty(iLeader),
            fbProbeProcessPresence(iMember));
        drop(processMember.stdin.take());
        let resultMemberExit = tokio::time::timeout(Duration::from_secs(4), processMember.wait()).await;
        let resultEmpty = fbProbeProcessGroupEmpty(iLeader);
        let resultMissing = ftObserveProcessClaim((iMember, None)).await;

        let iTestPid = i32::try_from(std::process::id()).unwrap();
        assert_ne!(iLeader, iMember);
        assert_ne!(iLeader, iTestPid);
        assert_ne!(iMember, iTestPid);
        assert!(matches!(resultProcess, Ok(true)));
        assert!(matches!(resultGroup, Ok(false)));
        assert!(matches!(resultWithoutClaim, Ok((ProcessClaimObservation::PresentWithoutClaim, None))));
        assert!(matches!(resultConsistent, Ok(Ok((ProcessClaimObservation::Consistent, Some(_))))));
        assert!(matches!(resultLater, Ok(Ok((ProcessClaimObservation::LaterThanClaim, Some(_))))));
        assert!(matches!(resultLeaderWaiting, Ok(None)));
        assert!(matches!(resultMemberWaiting, Ok(None)));
        assert!(resultLeaderExit.unwrap().unwrap().success());
        assert!(matches!(tSurviving, (Ok(false), Ok(false), Ok(true))));
        assert!(resultMemberExit.unwrap().unwrap().success());
        assert!(matches!(resultEmpty, Ok(true)));
        assert!(matches!(resultMissing, Ok((ProcessClaimObservation::Missing, None))));
    }

    struct OwnedChildTestGuard { optionalrecordLaunch: Option<OwnedChildLaunch> }
    impl OwnedChildTestGuard {
        fn frecordCreate(sScript: &str, baInput: Vec<u8>, iMaximumStdoutBytes: usize, iMaximumStderrBytes: usize) -> Self {
            let mut processCommand = Command::new("/bin/sh");
            processCommand.args(["-c", sScript]);
            let recordLaunch = frecordSpawnOwnedChild(processCommand, baInput,
                OwnedChildCaptureLimits { iMaximumInputBytes: 2 * 1048576, iMaximumStdoutBytes, iMaximumStderrBytes }, frecordTiming()).unwrap();
            Self { optionalrecordLaunch: Some(recordLaunch) }
        }
        fn frecordBorrow(&mut self) -> &mut OwnedChildLaunch { self.optionalrecordLaunch.as_mut().unwrap() }
    }
    impl Drop for OwnedChildTestGuard {
        fn drop(&mut self) {
            if let Some(recordLaunch) = self.optionalrecordLaunch.as_mut() {
                if recordLaunch.recordChild.optionalprocessExit.is_none() {
                    // Test-failure best effort only. This is not an observed wait or D3 proof.
                    let _ = recordLaunch.recordChild.processChild.start_kill();
                }
            }
        }
    }

    fn frecordTiming() -> OwnedChildTiming {
        OwnedChildTiming { optionalrecordExecutionDeadline: Some(Instant::now() + Duration::from_secs(10)),
            recordTerminateGrace: Duration::from_secs(1), recordFinalWaitGrace: Duration::from_secs(5), recordPipeDrainGrace: Duration::from_secs(2) }
    }

    fn ftCreateStartReservation() -> (RuntimeOwnershipRegistry, OwnershipSnapshot, Arc<StartReservation>) {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let identityOwnership = OwnershipIdentity::fidentityRecordOwnership(
            LeaseIdentity::fidentityCreateLease(S_NO_PRIOR_OWNER.into()),
            LeaseIdentity::fidentityCreateLease("fixture-lease".into()),
            LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal("7").unwrap()),
            BrowserSessionIdentity::fidentityCreateSession("fixture-browser".into()),
        );
        let (recordOwner, recordReservation) = dictRegistry.ftRecordAdoptedStart(
            ResourceName::fsCreate("fixture-owner".into()),
            ResourceId::fidentityCreateId("fixture-id".into()), identityOwnership,
            PythonString::fsCreateFromUnicode("fixture-start")).unwrap();
        (dictRegistry, recordOwner, recordReservation)
    }

    fn ftIssueFixtureStartTask() -> (ReservedStartTask, Arc<StartReservation>) {
        let (mut dictRegistry, recordOwner, recordReservation) = ftCreateStartReservation();
        let recordTask = ReservedStartTask::frecordIssue(
            &mut dictRegistry, &recordOwner, Arc::clone(&recordReservation)).unwrap();
        (recordTask, recordReservation)
    }

    #[test]
    fn fnAllowAcknowledgementWithTheActualIssuedStartLabel() {
        use vaibify_runtime::ownershipRegistry::{StartResultState, StartRetryObservation};

        let (mut dictRegistry, recordOwner, recordReservation) = ftCreateStartReservation();
        let recordTask = ReservedStartTask::frecordIssue(
            &mut dictRegistry, &recordOwner, Arc::clone(&recordReservation)).unwrap();
        let sLabel = recordTask.fsBorrowReservationLabel(&recordReservation).unwrap();
        let sName = ResourceName::fsCreate("fixture-owner".into());
        let identitySession = BrowserSessionIdentity::fidentityCreateSession("fixture-browser".into());
        let identityLease = LeaseIdentity::fidentityCreateLease("fixture-lease".into());
        assert_eq!(dictRegistry.ftCheckPriorStartResult(&sName, &identitySession, Some(sLabel)),
            (StartRetryObservation::AlreadyPending { optionalsReservationLabel: Some(sLabel.into()) }, false));
        assert!(dictRegistry.ftSettleFailedStart(
            &recordOwner, &recordReservation, &identityLease, true, true).unwrap().0);
        assert_eq!(dictRegistry.foptionaltReadStartResult(&recordReservation), Some((StartResultState::Failed, false)));
        assert_eq!(dictRegistry.ftCheckPriorStartResult(&sName, &identitySession, Some("fixture-start")),
            (StartRetryObservation::UnacknowledgedFailure, false));
        assert_eq!(dictRegistry.ftCheckPriorStartResult(&sName, &identitySession, Some(sLabel)),
            (StartRetryObservation::NoPriorFailure, true));
        assert_eq!(dictRegistry.foptionaltReadStartResult(&recordReservation), None);
    }

    #[tokio::test]
    async fn fnApplyTheStartCeilingOnlyToTheSupervisedReservationAndOnlyOnce() {
        let (mut recordTask, recordStart) = ftIssueFixtureStartTask();
        let (_, recordOther) = ftIssueFixtureStartTask();
        let recordLimit = Duration::from_secs(30);
        assert!(matches!(recordTask.frecordRunStartWithCeiling(&recordStart, recordLimit, oneshot::channel().0, async |_| ((), Instant::now())).await,
            Err(OwnedChildRefusal::StartControlUnavailable)));
        let (_recordDone, recordTicket) = watch::channel(false);
        let recordControl = recordTask.frecordBindSupervisor(recordTicket, Arc::default());
        assert!(matches!(recordTask.frecordRunStartWithCeiling(&recordOther, Duration::ZERO, oneshot::channel().0, async |_| ((), Instant::now())).await,
            Err(OwnedChildRefusal::WrongStartReservation)));
        assert!(!recordControl.flockLaunch().unwrap().bCancelRequested);
        let (recordExpired, recordWait) = oneshot::channel();
        let recordOutcome = recordTask.frecordRunStartWithCeiling(&recordStart, recordLimit, recordExpired,
            async |_| (907, Instant::now())).await.unwrap();
        assert!(recordWait.await.is_err());
        assert!(matches!(recordOutcome, StartLaunchOutcome::Returned(907)));
        assert!(matches!(recordTask.frecordRunStartWithCeiling(&recordStart, Duration::ZERO, oneshot::channel().0, async |_| ((), Instant::now())).await,
            Err(OwnedChildRefusal::StartAlreadyLaunched)));
        assert!(!recordControl.flockLaunch().unwrap().bCancelRequested);
    }

    #[tokio::test]
    async fn fnExpireAZeroStartCeilingBeforePollingTheLaunch() {
        let (mut recordTask, recordStart) = ftIssueFixtureStartTask();
        let (_recordDone, recordTicket) = watch::channel(false);
        let recordControl = recordTask.frecordBindSupervisor(recordTicket, Arc::default());
        let (recordExpired, recordWait) = oneshot::channel();
        let recordOutcome = recordTask.frecordRunStartWithCeiling(&recordStart, Duration::ZERO, recordExpired,
            async |_| -> ((), Instant) { panic!("unexpected launch under a zero ceiling") }).await.unwrap();
        assert_eq!(recordWait.await.unwrap(), Ok(()));
        assert!(matches!(recordOutcome, StartLaunchOutcome::Expired { optionalgenericLateResult: None, resultRequest: Ok(()) }));
        assert!(recordControl.flockLaunch().unwrap().bCancelRequested);
        assert_eq!(recordTask.ftReadCancelledDirectSettlement(&recordStart), Ok((true, false)));
    }

    #[tokio::test]
    async fn fnKeepALaunchThatIsReadyWhenALateRuntimeJudgesItsCeiling() {
        let (mut recordTask, recordStart) = ftIssueFixtureStartTask();
        let (_recordDone, recordTicket) = watch::channel(false);
        let recordControl = recordTask.frecordBindSupervisor(recordTicket, Arc::default());
        let (recordReady, recordWait) = oneshot::channel();
        let (recordExpired, recordNotification) = oneshot::channel();
        let futureLaunch = recordTask.frecordRunStartWithCeiling(&recordStart, Duration::from_millis(50), recordExpired,
            async |_| recordWait.await.unwrap());
        let futureBlock = async {
            recordReady.send((311, Instant::now())).unwrap();
            std::thread::sleep(Duration::from_millis(120));
        };
        let (recordOutcome, ()) = tokio::join!(futureLaunch, futureBlock);
        assert!(matches!(recordOutcome.unwrap(), StartLaunchOutcome::Returned(311)));
        assert!(recordNotification.await.is_err());
        assert!(!recordControl.flockLaunch().unwrap().bCancelRequested);
    }

    #[test]
    fn fnCountAFinishAtExactlyTheCeilingAsInTime() {
        let recordDeadline = Instant::now() + Duration::from_secs(1);
        assert!(fbFinishedInTime(recordDeadline - Duration::from_nanos(1), recordDeadline));
        assert!(fbFinishedInTime(recordDeadline, recordDeadline));
        assert!(!fbFinishedInTime(recordDeadline + Duration::from_nanos(1), recordDeadline));
    }

    #[tokio::test]
    async fn fnExpireALaunchThatFinishedAfterItsCeilingBeforeALateRuntimeLooked() {
        let (mut recordTask, recordStart) = ftIssueFixtureStartTask();
        let (_recordDone, recordTicket) = watch::channel(false);
        let recordControl = recordTask.frecordBindSupervisor(recordTicket, Arc::default());
        let (recordReady, recordWait) = oneshot::channel();
        let (recordExpired, recordNotification) = oneshot::channel();
        let futureLaunch = recordTask.frecordRunStartWithCeiling(&recordStart, Duration::from_millis(50), recordExpired,
            async |_| recordWait.await.unwrap());
        let futureBlock = async {
            std::thread::sleep(Duration::from_millis(90));
            recordReady.send((313, Instant::now())).unwrap();
            std::thread::sleep(Duration::from_millis(30));
        };
        let (recordOutcome, ()) = tokio::join!(futureLaunch, futureBlock);
        assert!(matches!(recordOutcome.unwrap(), StartLaunchOutcome::Expired {
            optionalgenericLateResult: Some(313), resultRequest: Ok(()) }));
        assert_eq!(recordNotification.await.unwrap(), Ok(()));
        assert!(recordControl.flockLaunch().unwrap().bCancelRequested);
    }

    #[tokio::test]
    async fn fnRetainTheRunningChildThroughTheStartCeilingAndExplicitCancel() {
        for bExplicit in [false, true] {
            let (mut recordTask, recordStart) = ftIssueFixtureStartTask();
            let (_recordDone, recordTicket) = watch::channel(false);
            let recordControl = recordTask.frecordBindSupervisor(recordTicket, Arc::default());
            let recordLimit = if bExplicit { Duration::from_secs(30) } else { Duration::from_millis(80) };
            let futureLaunch = recordTask.frecordRunStartWithCeiling(&recordStart, recordLimit, oneshot::channel().0, async |recordWorker| {
                fnLaunchStartFixture(recordWorker, &recordStart, "exec /bin/sleep 10").unwrap();
                if bExplicit { recordControl.fnRequestCancel(&recordStart).unwrap(); }
                let recordReceipt = recordWorker.frecordSuperviseCurrent(&recordStart).await.unwrap();
                assert!(recordReceipt.bCancelRequested && recordReceipt.fbIsDirectChildSettled());
                assert!(recordReceipt.fbWasSignalled());
                (809, Instant::now())
            });
            let recordOutcome = tokio::time::timeout(Duration::from_secs(6), futureLaunch).await.unwrap().unwrap();
            assert!(matches!((bExplicit, recordOutcome),
                (true, StartLaunchOutcome::Returned(809))
                | (false, StartLaunchOutcome::Expired { optionalgenericLateResult: Some(809), resultRequest: Ok(()) })));
            assert_eq!(recordTask.ftReadCancelledDirectSettlement(&recordStart), Ok((true, true)));
        }
    }

    fn fnLaunchStartFixture(
        recordTask: &mut ReservedStartTask, recordReservation: &Arc<StartReservation>, sScript: &str,
    ) -> Result<(), OwnedChildSpawnFailure> {
        let mut processCommand = Command::new("/bin/sh");
        processCommand.args(["-c", sScript]);
        recordTask.fnLaunchChild(recordReservation, processCommand, Vec::new(),
            OwnedChildCaptureLimits { iMaximumInputBytes: 0, iMaximumStdoutBytes: 64, iMaximumStderrBytes: 64 },
            frecordTiming())
    }

    fn fnAssertClosed(recordReceipt: &OwnedChildReceipt<'_>) {
        assert!(recordReceipt.optionalprocessExit.is_some());
        assert_eq!(recordReceipt.recordStdinClose, OwnedChildCloseState::CheckedClosed);
        assert_eq!(recordReceipt.recordStdout.recordClose, OwnedChildCloseState::CheckedClosed);
        assert_eq!(recordReceipt.recordStderr.recordClose, OwnedChildCloseState::CheckedClosed);
        assert!(recordReceipt.recordStdout.bEofObserved && recordReceipt.recordStderr.bEofObserved);
        assert!(!recordReceipt.bCleanupWaitExpired && !recordReceipt.bOutputAbandoned && !recordReceipt.bWaitUncertain);
    }

    async fn fnAwaitReady(recordLaunch: &mut OwnedChildLaunch) {
        tokio::time::timeout(Duration::from_secs(5), async {
            loop {
                let recordReceipt = recordLaunch.recordChild.frecordBorrowReceipt(&recordLaunch.identityChild).unwrap();
                if recordReceipt.recordStdout.baRetained.starts_with(b"READY") { break; }
                assert!(recordReceipt.optionalprocessExit.is_none(), "fixture exited before real readiness");
                let _ = recordLaunch.recordChild.frecordObserveNext(&recordLaunch.identityChild).await.unwrap();
            }
        }).await.unwrap();
    }

    #[tokio::test]
    async fn fnRememberCancellationBeforeTheFirstOrNextChildIsAdopted() {
        for bFirstChildRan in [false, true] {
            let (mut recordTask, recordReservation) = ftIssueFixtureStartTask();
            let optionalprocessExit = if bFirstChildRan {
                fnLaunchStartFixture(&mut recordTask, &recordReservation, "exit 0").unwrap();
                let recordReceipt = recordTask.frecordSuperviseCurrent(&recordReservation).await.unwrap();
                fnAssertClosed(&recordReceipt);
                assert_eq!(recordReceipt.optionalprocessExit.unwrap().code(), Some(0));
                recordReceipt.optionalprocessExit
            } else { None };
            assert_eq!(recordTask.ftReadCancelledDirectSettlement(&recordReservation), Err(OwnedChildRefusal::StartAdmissionOpen));
            recordTask.fnRequestCancel(&recordReservation).unwrap();
            assert!(matches!(fnLaunchStartFixture(&mut recordTask, &recordReservation, "exit 17"),
                Err(OwnedChildSpawnFailure::Refused(OwnedChildRefusal::StartCancelled))));
            assert_eq!(recordTask.ftReadDirectChildFacts(&recordReservation), Ok((optionalprocessExit, false)));
            assert_eq!(recordTask.ftReadCancelledDirectSettlement(&recordReservation), Ok((true, false)));
            if !bFirstChildRan {
                assert!(matches!(recordTask.frecordSuperviseCurrent(&recordReservation).await,
                    Err(OwnedChildRefusal::MissingStartChild)));
            }
        }
    }

    #[tokio::test]
    async fn fnDistinguishAnExitBeforeTheStopSignalFromAnExitCausedByIt() {
        use vaibify_domain::operationJournal::{JournalV1, KnownOperationKind};

        let mut journalFixture = JournalV1::fjournalCreateEmpty();
        let identityOperation = journalFixture.fidentityPrepareOperation(
            PythonString::fsCreateFromUnicode("fixture-start"), KnownOperationKind::Start,
            PythonString::fsCreateFromUnicode("fixture-owner"), PythonString::fsCreateFromUnicode("fixture-time")).unwrap();
        let recordPromotion = Arc::new(journalFixture.foptionalrecordFind(&identityOperation).unwrap().clone());
        let sCreatedId = "da58".repeat(16);
        for (recordReason, bExitedBeforeSignal) in [
            (OwnedChildStopReason::CancelRequested, true), (OwnedChildStopReason::CancelRequested, false),
            (OwnedChildStopReason::ExecutionDeadline, true), (OwnedChildStopReason::ExecutionDeadline, false),
        ] {
            let (mut recordTask, recordReservation) = ftIssueFixtureStartTask();
            let sScript = if bExitedBeforeSignal { "exit 0" }
                else { "trap 'exit 0' TERM; printf READY; while :; do :; done" };
            fnLaunchStartFixture(&mut recordTask, &recordReservation, sScript).unwrap();
            let recordLaunch = recordTask.optionalrecordLaunch.as_mut().unwrap();
            recordTask.optionaltCreateChild = Some((Arc::clone(&recordPromotion), recordLaunch.identityChild.clone()));
            recordTask.optionalidentityStartChild = Some(recordLaunch.identityChild.clone());
            recordTask.optionalsCreatedContainerId = Some(sCreatedId.clone());
            if bExitedBeforeSignal {
                // Fix the exit between the supervisor's initial wait and the pre-signal wait.
                let processExit = tokio::time::timeout(Duration::from_secs(5),
                    recordLaunch.recordChild.processChild.wait()).await.unwrap().unwrap();
                assert!(processExit.success());
                assert!(recordLaunch.recordChild.optionalprocessExit.is_none());
            } else {
                fnAwaitReady(recordLaunch).await;
            }
            recordLaunch.recordChild.fnBeginStop(recordReason);
            let recordReceipt = tokio::time::timeout(Duration::from_secs(7),
                recordTask.frecordSuperviseCurrent(&recordReservation)).await.unwrap().unwrap();
            fnAssertClosed(&recordReceipt);
            assert_eq!(recordReceipt.optionalrecordStopReason, Some(recordReason));
            assert!(recordReceipt.optionalprocessExit.unwrap().success());
            assert_eq!(recordReceipt.bTerminateSent, !bExitedBeforeSignal);
            assert!(!recordReceipt.bKillRequested);
            let resultStarted = recordTask.ftRequireStartedContainer(&recordReservation, &recordPromotion);
            if bExitedBeforeSignal && recordReason == OwnedChildStopReason::CancelRequested {
                assert_eq!(resultStarted, Ok((sCreatedId.as_str(), true)));
                recordTask.optionalrecordLaunch.as_mut().unwrap().recordChild.bSignalUncertain = true;
                assert_eq!(recordTask.ftRequireStartedContainer(&recordReservation, &recordPromotion),
                    Err(OwnedChildRefusal::UnsettledStartChild));
            } else {
                assert_eq!(resultStarted, Err(OwnedChildRefusal::FailedStartChild));
            }
        }
    }

    #[tokio::test]
    async fn fnCancelThePublishedNextChildBeforeSpawnAndKeepThePriorChildIndependent() {
        let (mut recordTask, recordReservation) = ftIssueFixtureStartTask();
        fnLaunchStartFixture(&mut recordTask, &recordReservation, "exit 0").unwrap();
        let recordFirst = recordTask.frecordSuperviseCurrent(&recordReservation).await.unwrap();
        fnAssertClosed(&recordFirst);
        assert!(recordFirst.optionalprocessExit.unwrap().success());
        let recordControl = Arc::clone(&recordTask.recordControl);
        let recordPrevious = {
            let lockLaunch = recordControl.lockLaunch.try_lock().unwrap();
            lockLaunch.optionalrecordChildRequest.as_ref().unwrap().clone()
        };

        let resultInvalidInput = recordTask.fnLaunchChildWithPublication(
            &recordReservation, Command::new("/bin/true"), vec![1],
            OwnedChildCaptureLimits { iMaximumInputBytes: 0, iMaximumStdoutBytes: 16, iMaximumStderrBytes: 16 },
            frecordTiming(), || panic!("a refused launch must never publish a request"));
        assert!(matches!(resultInvalidInput, Err(OwnedChildSpawnFailure::Refused(OwnedChildRefusal::InputTooLarge))));
        let resultFailedSpawn = recordTask.fnLaunchChild(&recordReservation, Command::new("/"), Vec::new(),
            OwnedChildCaptureLimits { iMaximumInputBytes: 0, iMaximumStdoutBytes: 16, iMaximumStderrBytes: 16 },
            frecordTiming());
        assert!(matches!(resultFailedSpawn, Err(OwnedChildSpawnFailure::Io(_))));
        assert!(Arc::ptr_eq(recordControl.lockLaunch.try_lock().unwrap().optionalrecordChildRequest.as_ref().unwrap(), &recordPrevious));

        let mut optionalrecordPublished = None;
        let mut processCommand = Command::new("/bin/sleep");
        processCommand.arg("10");
        recordTask.fnLaunchChildWithPublication(&recordReservation, processCommand, Vec::new(),
            OwnedChildCaptureLimits { iMaximumInputBytes: 0, iMaximumStdoutBytes: 16, iMaximumStderrBytes: 16 },
            frecordTiming(), || {
                let recordPublished = {
                    let lockLaunch = recordControl.lockLaunch.try_lock().expect("spawn boundary must leave Cancel unblocked");
                    lockLaunch.optionalrecordChildRequest.as_ref().unwrap().clone()
                };
                assert!(!Arc::ptr_eq(&recordPublished, &recordPrevious));
                recordControl.fnMarkCancelRequested(&recordReservation).unwrap();
                assert!(!recordPublished.recordCancelRequested.load(Ordering::Acquire));
                recordControl.fnRequestCancel(&recordReservation).unwrap();
                assert!(recordPublished.recordCancelRequested.load(Ordering::Acquire));
                assert!(!recordPrevious.recordCancelRequested.load(Ordering::Acquire));
                optionalrecordPublished = Some(recordPublished);
            }).unwrap();

        let recordLaunch = recordTask.optionalrecordLaunch.as_ref().unwrap();
        let bAdoptedPublished = optionalrecordPublished.is_some_and(|recordPublished|
            Arc::ptr_eq(&recordLaunch.recordChild.recordRequest, &recordPublished));
        let bAdoptedCancelled = recordLaunch.recordChild.recordRequest.recordCancelRequested.load(Ordering::Acquire);
        if !bAdoptedCancelled {
            recordLaunch.recordCancellation.fnRequestCancel(&recordLaunch.identityChild).unwrap();
        }
        let recordReceipt = tokio::time::timeout(Duration::from_secs(7),
            recordTask.frecordSuperviseCurrent(&recordReservation)).await.unwrap().unwrap();
        fnAssertClosed(&recordReceipt);
        assert!(bAdoptedPublished && bAdoptedCancelled);
        assert_eq!(recordReceipt.optionalrecordStopReason, Some(OwnedChildStopReason::CancelRequested));
        assert!(recordReceipt.fbWasSignalled());
    }

    #[tokio::test]
    async fn fnResumeTheSameReservedChildAfterDroppingSupervisionAndCancelIt() {
        let (mut recordTask, recordReservation) = ftIssueFixtureStartTask();
        let (_, _, recordForeign) = ftCreateStartReservation();
        assert!(matches!(fnLaunchStartFixture(&mut recordTask, &recordForeign, "exit 17"),
            Err(OwnedChildSpawnFailure::Refused(OwnedChildRefusal::WrongStartReservation))));
        fnLaunchStartFixture(&mut recordTask, &recordReservation, "printf READY; exec /bin/sleep 10").unwrap();
        let iSpawnedPid = recordTask.optionalrecordLaunch.as_ref().unwrap().recordChild.iSpawnedPid;
        assert!(matches!(recordTask.ftReadDirectChildFacts(&recordForeign), Err(OwnedChildRefusal::WrongStartReservation)));
        assert_eq!(recordTask.ftReadCancelledDirectSettlement(&recordForeign), Err(OwnedChildRefusal::WrongStartReservation));
        assert!(matches!(recordTask.frecordSuperviseCurrent(&recordForeign).await, Err(OwnedChildRefusal::WrongStartReservation)));
        assert_eq!(recordTask.fnRequestCancel(&recordForeign), Err(OwnedChildRefusal::WrongStartReservation));

        let resultWait = tokio::time::timeout(Duration::from_millis(5),
            recordTask.frecordSuperviseCurrent(&recordReservation)).await;
        assert!(resultWait.is_err());
        assert_eq!(recordTask.ftReadDirectChildFacts(&recordReservation), Ok((None, false)));
        assert!(matches!(fnLaunchStartFixture(&mut recordTask, &recordReservation, "exit 17"),
            Err(OwnedChildSpawnFailure::Refused(OwnedChildRefusal::UnsettledStartChild))));
        fnAwaitReady(recordTask.optionalrecordLaunch.as_mut().unwrap()).await;

        recordTask.fnRequestCancel(&recordReservation).unwrap();
        assert_eq!(recordTask.ftReadDirectChildFacts(&recordReservation), Ok((None, false)));
        assert_eq!(recordTask.ftReadCancelledDirectSettlement(&recordReservation), Ok((false, false)));
        let recordReceipt = recordTask.frecordSuperviseCurrent(&recordReservation).await.unwrap();
        fnAssertClosed(&recordReceipt);
        assert_eq!(recordReceipt.iSpawnedPid, iSpawnedPid);
        assert_eq!(recordReceipt.recordStdout.baRetained, b"READY");
        assert_eq!(recordReceipt.optionalrecordStopReason, Some(OwnedChildStopReason::CancelRequested));
        assert_eq!(recordReceipt.optionalprocessExit.unwrap().signal(), Some(libc::SIGTERM));
        let optionalprocessExit = recordReceipt.optionalprocessExit;
        assert_eq!(recordTask.ftReadDirectChildFacts(&recordReservation), Ok((optionalprocessExit, true)));
        assert_eq!(recordTask.ftReadCancelledDirectSettlement(&recordReservation), Ok((true, true)));
    }

    #[tokio::test]
    async fn fnUseOnlyTheCurrentReservedChildExitAcrossSequentialLaunches() {
        let (mut recordTask, recordReservation) = ftIssueFixtureStartTask();
        fnLaunchStartFixture(&mut recordTask, &recordReservation, "printf created; exit 0").unwrap();
        let recordFirst = recordTask.frecordSuperviseCurrent(&recordReservation).await.unwrap();
        fnAssertClosed(&recordFirst);
        assert_eq!(recordFirst.optionalprocessExit.unwrap().code(), Some(0));
        assert_eq!(recordFirst.recordStdout.baRetained, b"created");

        fnLaunchStartFixture(&mut recordTask, &recordReservation, "printf started; exec /bin/sleep 10").unwrap();
        assert_eq!(recordTask.ftReadDirectChildFacts(&recordReservation), Ok((None, false)));
        assert!(matches!(fnLaunchStartFixture(&mut recordTask, &recordReservation, "exit 17"),
            Err(OwnedChildSpawnFailure::Refused(OwnedChildRefusal::UnsettledStartChild))));
        recordTask.fnRequestCancel(&recordReservation).unwrap();
        assert_eq!(recordTask.ftReadDirectChildFacts(&recordReservation), Ok((None, false)));
        assert_eq!(recordTask.ftReadCancelledDirectSettlement(&recordReservation), Ok((false, false)));
        let recordSecond = recordTask.frecordSuperviseCurrent(&recordReservation).await.unwrap();
        fnAssertClosed(&recordSecond);
        assert_eq!(recordSecond.optionalprocessExit.unwrap().signal(), Some(libc::SIGTERM));
        let optionalprocessExit = recordSecond.optionalprocessExit;
        assert_eq!(recordTask.ftReadDirectChildFacts(&recordReservation), Ok((optionalprocessExit, true)));
        assert_eq!(recordTask.ftReadCancelledDirectSettlement(&recordReservation), Ok((true, true)));
    }

    #[tokio::test]
    async fn fnRefuseDuplicateStartTasksEvenWhileTheIssuedTaskOwnsALiveChild() {
        let (mut dictRegistry, recordOwner, recordReservation) = ftCreateStartReservation();
        let mut recordTask = ReservedStartTask::frecordIssue(
            &mut dictRegistry, &recordOwner, Arc::clone(&recordReservation)).unwrap();
        fnLaunchStartFixture(&mut recordTask, &recordReservation, "printf READY; exec /bin/sleep 10").unwrap();
        fnAwaitReady(recordTask.optionalrecordLaunch.as_mut().unwrap()).await;
        assert!(matches!(ReservedStartTask::frecordIssue(
            &mut dictRegistry, &recordOwner, Arc::clone(&recordReservation)),
            Err(ReservedStartIssueError::Owner(OwnershipRegistryError::StartTaskAlreadyIssued))));
        recordTask.fnRequestCancel(&recordReservation).unwrap();
        assert_eq!(recordTask.ftReadCancelledDirectSettlement(&recordReservation), Ok((false, false)));
        fnAssertClosed(&recordTask.frecordSuperviseCurrent(&recordReservation).await.unwrap());
        assert_eq!(recordTask.ftReadCancelledDirectSettlement(&recordReservation), Ok((true, true)));
    }

    #[tokio::test]
    async fn fnKeepCancelledStartUnsettledUntilAnIgnoringChildIsReaped() {
        let (mut recordTask, recordReservation) = ftIssueFixtureStartTask();
        fnLaunchStartFixture(&mut recordTask, &recordReservation,
            "trap '' TERM; printf READY; exec /bin/sleep 10").unwrap();
        fnAwaitReady(recordTask.optionalrecordLaunch.as_mut().unwrap()).await;
        recordTask.fnRequestCancel(&recordReservation).unwrap();
        {
            let futureSupervise = recordTask.frecordSuperviseCurrent(&recordReservation);
            tokio::pin!(futureSupervise);
            assert!(futures_util::poll!(&mut futureSupervise).is_pending());
        }
        assert_eq!(recordTask.ftReadCancelledDirectSettlement(&recordReservation), Ok((false, true)));
        let recordReceipt = recordTask.frecordSuperviseCurrent(&recordReservation).await.unwrap();
        fnAssertClosed(&recordReceipt);
        assert!(recordReceipt.bTerminateSent && recordReceipt.bKillRequested);
        assert_eq!(recordReceipt.optionalprocessExit.unwrap().signal(), Some(libc::SIGKILL));
        assert_eq!(recordTask.ftReadCancelledDirectSettlement(&recordReservation), Ok((true, true)));
    }

    #[tokio::test]
    async fn fnRequirePipeClosureEvenAfterObservingTheReservedChildExit() {
        let (mut recordTask, recordReservation) = ftIssueFixtureStartTask();
        fnLaunchStartFixture(&mut recordTask, &recordReservation, "printf uncollected; exit 9").unwrap();
        let recordLaunch = recordTask.optionalrecordLaunch.as_mut().unwrap();
        tokio::time::timeout(Duration::from_secs(5), async {
            while recordLaunch.recordChild.optionalprocessExit.is_none() {
                recordLaunch.recordChild.fnObserveExit();
                tokio::time::sleep(Duration::from_millis(1)).await;
            }
        }).await.unwrap();
        assert_eq!(recordTask.ftReadDirectChildFacts(&recordReservation).unwrap().0.unwrap().code(), Some(9));
        assert!(matches!(fnLaunchStartFixture(&mut recordTask, &recordReservation, "exit 17"),
            Err(OwnedChildSpawnFailure::Refused(OwnedChildRefusal::UnsettledStartChild))));
        recordTask.fnRequestCancel(&recordReservation).unwrap();
        assert_eq!(recordTask.ftReadCancelledDirectSettlement(&recordReservation), Ok((false, false)));
        let recordReceipt = recordTask.frecordSuperviseCurrent(&recordReservation).await.unwrap();
        fnAssertClosed(&recordReceipt);
        assert_eq!(recordReceipt.recordStdout.baRetained, b"uncollected");
        assert_eq!(recordTask.ftReadCancelledDirectSettlement(&recordReservation), Ok((true, false)));
    }

    #[tokio::test]
    async fn fnKeepBinaryStreamsSeparateAndObserveTheActualNonzeroExit() {
        let mut recordGuard = OwnedChildTestGuard::frecordCreate("printf '\\000\\377\\012'; printf 'err' >&2; exit 7", Vec::new(), 64, 64);
        let recordLaunch = recordGuard.frecordBorrow();
        let recordReceipt = recordLaunch.recordChild.frecordSupervise(&recordLaunch.identityChild).await.unwrap();
        fnAssertClosed(&recordReceipt);
        assert_eq!(recordReceipt.optionalprocessExit.unwrap().code(), Some(7));
        assert_eq!(recordReceipt.recordStdout.baRetained, [0, 255, 10]);
        assert_eq!(recordReceipt.recordStderr.baRetained, b"err");
        assert_eq!((recordReceipt.recordStdout.iObservedBytes, recordReceipt.recordStderr.iObservedBytes), (3, 3));
        assert!(!recordReceipt.bTerminateSent && !recordReceipt.bKillRequested);
        assert!(recordReceipt.listIssues.is_empty());
    }

    #[tokio::test]
    async fn fnDrainPastCaptureLimitsWithoutInventingCapturedBytesOrKilling() {
        let mut recordGuard = OwnedChildTestGuard::frecordCreate("printf abcdefgh; printf 12345 >&2", Vec::new(), 3, 2);
        let recordLaunch = recordGuard.frecordBorrow();
        let recordReceipt = recordLaunch.recordChild.frecordSupervise(&recordLaunch.identityChild).await.unwrap();
        fnAssertClosed(&recordReceipt);
        assert_eq!(recordReceipt.recordStdout.baRetained, b"abc");
        assert_eq!(recordReceipt.recordStderr.baRetained, b"12");
        assert_eq!((recordReceipt.recordStdout.iObservedBytes, recordReceipt.recordStderr.iObservedBytes), (8, 5));
        assert!(recordReceipt.recordStdout.bCaptureLimited && recordReceipt.recordStderr.bCaptureLimited);
        assert!(!recordReceipt.bTerminateSent && !recordReceipt.bKillRequested);
        assert_eq!(recordReceipt.optionalprocessExit.unwrap().code(), Some(0));
    }

    #[tokio::test]
    async fn fnFeedBeyondPipeCapacityWhileBothOutputPipesAreDrained() {
        let baExpected: Vec<u8> = (0..1048576 + 17).map(|iIndex| (iIndex % 251) as u8).collect();
        let mut recordGuard = OwnedChildTestGuard::frecordCreate("exec /bin/cat", baExpected.clone(), baExpected.len(), 64);
        let recordLaunch = recordGuard.frecordBorrow();
        let recordReceipt = recordLaunch.recordChild.frecordSupervise(&recordLaunch.identityChild).await.unwrap();
        fnAssertClosed(&recordReceipt);
        assert_eq!(recordReceipt.iInputBytesWritten, baExpected.len());
        assert_eq!(recordReceipt.recordStdout.baRetained, baExpected);
        assert_eq!(recordReceipt.optionalprocessExit.unwrap().code(), Some(0));
        let mut recordGuard = OwnedChildTestGuard::frecordCreate("i=0; while [ $i -lt 2048 ]; do printf OOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOO; printf EEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEEE >&2; i=$((i+1)); done", Vec::new(), 131072, 131072);
        let recordLaunch = recordGuard.frecordBorrow();
        let recordReceipt = recordLaunch.recordChild.frecordSupervise(&recordLaunch.identityChild).await.unwrap();
        fnAssertClosed(&recordReceipt);
        assert_eq!(recordReceipt.recordStdout.baRetained, vec![b'O'; 131072]);
        assert_eq!(recordReceipt.recordStderr.baRetained, vec![b'E'; 131072]);
    }

    #[tokio::test]
    async fn fnRejectForeignAndStaleIdentitiesBeforeCancelReadOrSignal() {
        let mut recordFirstGuard = OwnedChildTestGuard::frecordCreate("printf READY; while :; do :; done", Vec::new(), 64, 64);
        let mut recordSecondGuard = OwnedChildTestGuard::frecordCreate("printf READY; while :; do :; done", Vec::new(), 64, 64);
        let recordFirst = recordFirstGuard.frecordBorrow();
        let recordSecond = recordSecondGuard.frecordBorrow();
        fnAwaitReady(recordFirst).await; fnAwaitReady(recordSecond).await;
        assert!(!Arc::ptr_eq(&recordFirst.identityChild.recordIdentity, &recordSecond.identityChild.recordIdentity));
        assert!(matches!(recordSecond.recordCancellation.fnRequestCancel(&recordFirst.identityChild), Err(OwnedChildRefusal::WrongChild)));
        assert!(matches!(recordSecond.recordChild.frecordObserveNext(&recordFirst.identityChild).await, Err(OwnedChildRefusal::WrongChild)));
        assert!(matches!(recordSecond.recordChild.frecordBorrowReceipt(&recordFirst.identityChild), Err(OwnedChildRefusal::WrongChild)));
        assert!(recordSecond.recordChild.optionalprocessExit.is_none());
        assert!(!recordSecond.recordChild.recordRequest.recordCancelRequested.load(Ordering::Acquire));
        recordFirst.recordCancellation.fnRequestCancel(&recordFirst.identityChild).unwrap();
        let recordFirstReceipt = recordFirst.recordChild.frecordSupervise(&recordFirst.identityChild).await.unwrap();
        fnAssertClosed(&recordFirstReceipt);
        assert!(recordSecond.recordChild.processChild.try_wait().unwrap().is_none(), "unrelated owned sibling was touched");
        assert!(matches!(recordSecond.recordChild.frecordSupervise(&recordFirst.identityChild).await, Err(OwnedChildRefusal::WrongChild)));
        recordSecond.recordCancellation.fnRequestCancel(&recordSecond.identityChild).unwrap();
        fnAssertClosed(&recordSecond.recordChild.frecordSupervise(&recordSecond.identityChild).await.unwrap());
    }

    #[tokio::test]
    async fn fnCancelThroughTheActualReadyChildAndConfirmItsExit() {
        let mut recordGuard = OwnedChildTestGuard::frecordCreate("trap 'exit 23' TERM; printf READY; while :; do :; done", Vec::new(), 64, 64);
        let recordLaunch = recordGuard.frecordBorrow(); fnAwaitReady(recordLaunch).await;
        recordLaunch.recordCancellation.fnRequestCancel(&recordLaunch.identityChild).unwrap();
        let recordReceipt = recordLaunch.recordChild.frecordSupervise(&recordLaunch.identityChild).await.unwrap();
        fnAssertClosed(&recordReceipt);
        assert_eq!(recordReceipt.optionalprocessExit.unwrap().code(), Some(23));
        assert_eq!(recordReceipt.optionalrecordStopReason, Some(OwnedChildStopReason::CancelRequested));
        assert!(recordReceipt.bTerminateSent && !recordReceipt.bKillRequested);
    }

    #[tokio::test]
    async fn fnEscalateAnIgnoringChildButNeverTreatSignalDeliveryAsReaping() {
        let mut recordGuard = OwnedChildTestGuard::frecordCreate("trap '' TERM; printf READY; printf partial >&2; while :; do :; done", Vec::new(), 64, 64);
        let recordLaunch = recordGuard.frecordBorrow(); fnAwaitReady(recordLaunch).await;
        recordLaunch.recordCancellation.fnRequestCancel(&recordLaunch.identityChild).unwrap();
        assert!(recordLaunch.recordChild.frecordBorrowReceipt(&recordLaunch.identityChild).unwrap().optionalprocessExit.is_none());
        let recordReceipt = recordLaunch.recordChild.frecordSupervise(&recordLaunch.identityChild).await.unwrap();
        fnAssertClosed(&recordReceipt);
        assert_eq!(recordReceipt.optionalprocessExit.unwrap().signal(), Some(libc::SIGKILL));
        assert!(recordReceipt.bTerminateSent && recordReceipt.bKillRequested);
        assert_eq!(recordReceipt.recordStderr.baRetained, b"partial");
    }

    #[tokio::test]
    async fn fnKeepDeadlineCauseAndActualExitSeparateWithPartialOutput() {
        let mut recordGuard = OwnedChildTestGuard::frecordCreate("trap '' TERM; printf READY; while :; do :; done", Vec::new(), 64, 64);
        let recordLaunch = recordGuard.frecordBorrow(); fnAwaitReady(recordLaunch).await;
        recordLaunch.recordChild.recordTiming.optionalrecordExecutionDeadline = Some(Instant::now());
        let recordReceipt = recordLaunch.recordChild.frecordSupervise(&recordLaunch.identityChild).await.unwrap();
        fnAssertClosed(&recordReceipt);
        assert_eq!(recordReceipt.optionalrecordStopReason, Some(OwnedChildStopReason::ExecutionDeadline));
        assert_eq!(recordReceipt.optionalprocessExit.unwrap().signal(), Some(libc::SIGKILL));
        assert_eq!(recordReceipt.recordStdout.baRetained, b"READY");
        assert!(!recordReceipt.bCancelRequested);
    }

    #[tokio::test]
    async fn fnKeepOwnershipAndProgressWhenAnObservationFutureIsDropped() {
        let mut recordGuard = OwnedChildTestGuard::frecordCreate("trap 'exit 0' TERM; printf READY; while :; do :; done", Vec::new(), 64, 64);
        let recordLaunch = recordGuard.frecordBorrow(); fnAwaitReady(recordLaunch).await;
        let resultObserved = tokio::time::timeout(Duration::from_millis(1), async {
            loop { let _ = recordLaunch.recordChild.frecordObserveNext(&recordLaunch.identityChild).await.unwrap(); }
        }).await;
        assert!(resultObserved.is_err());
        let recordReceipt = recordLaunch.recordChild.frecordBorrowReceipt(&recordLaunch.identityChild).unwrap();
        assert!(recordReceipt.optionalprocessExit.is_none());
        assert_eq!(recordReceipt.recordStdout.baRetained, b"READY");
        recordLaunch.recordCancellation.fnRequestCancel(&recordLaunch.identityChild).unwrap();
        fnAssertClosed(&recordLaunch.recordChild.frecordSupervise(&recordLaunch.identityChild).await.unwrap());
    }

    #[tokio::test]
    async fn fnUseActuallyHighOwnedPipeDescriptorsWithoutASelectFdSet() {
        // Parallel tests can free low descriptors between filling the table and spawning.
        let saArguments = ["--exact", "ownedChild::tests::fnUseActuallyHighOwnedPipeDescriptorsWithoutASelectFdSet", "--nocapture"];
        if !std::env::args_os().skip(1).eq(saArguments) {
            let recordOutput = Command::new(std::env::current_exe().unwrap())
                .args(saArguments).output().await.unwrap();
            assert!(recordOutput.status.success(), "{recordOutput:?}");
            assert!(String::from_utf8_lossy(&recordOutput.stdout).contains("verified both high pipes"),
                "the isolated descriptor test did not reach its assertions: {recordOutput:?}");
            return;
        }
        let mut listFiles = Vec::new();
        loop {
            let fileExtra = File::open("/dev/null").unwrap();
            let bHigh = fileExtra.as_raw_fd() >= 1024;
            listFiles.push(fileExtra);
            if bHigh { break; }
        }
        let mut recordGuard = OwnedChildTestGuard::frecordCreate("printf highfd; printf errorfd >&2", Vec::new(), 64, 64);
        let recordLaunch = recordGuard.frecordBorrow();
        assert!(recordLaunch.recordChild.optionalfileStdout.as_ref().unwrap().as_raw_fd() >= 1024);
        assert!(recordLaunch.recordChild.optionalfileStderr.as_ref().unwrap().as_raw_fd() >= 1024);
        let recordReceipt = recordLaunch.recordChild.frecordSupervise(&recordLaunch.identityChild).await.unwrap();
        fnAssertClosed(&recordReceipt);
        assert_eq!(recordReceipt.recordStdout.baRetained, b"highfd");
        assert_eq!(recordReceipt.recordStderr.baRetained, b"errorfd");
        drop(listFiles);
        println!("verified both high pipes");
    }

    #[tokio::test]
    async fn fnRefuseOversizedInputBeforeARealChildCanCreateItsSentinel() {
        let pathTemporary = fs::canonicalize(std::env::temp_dir()).unwrap();
        let iSequence = I_NEXT_FIXTURE.fetch_add(1, Ordering::Relaxed);
        let pathFixture = pathTemporary.join(format!("vaibify-owned-child-{}-{iSequence}", std::process::id()));
        DirBuilder::new().mode(0o700).create(&pathFixture).unwrap();
        let pathSentinel = pathFixture.join("must-not-exist");
        let mut processCommand = Command::new("/bin/sh");
        processCommand.args(["-c", "printf unexpected >\"$1\"", "sentinel-owner"]).arg(&pathSentinel);
        let resultSpawn = frecordSpawnOwnedChild(processCommand, vec![1, 2], OwnedChildCaptureLimits { iMaximumInputBytes: 1, iMaximumStdoutBytes: 16, iMaximumStderrBytes: 16 }, frecordTiming());
        match resultSpawn {
            Err(OwnedChildSpawnFailure::Refused(OwnedChildRefusal::InputTooLarge)) => {},
            Err(errorOther) => panic!("unexpected refusal {errorOther:?}"),
            Ok(recordLaunch) => {
                let mut recordGuard = OwnedChildTestGuard { optionalrecordLaunch: Some(recordLaunch) };
                let recordLaunch = recordGuard.frecordBorrow();
                recordLaunch.recordCancellation.fnRequestCancel(&recordLaunch.identityChild).unwrap();
                let _ = recordLaunch.recordChild.frecordSupervise(&recordLaunch.identityChild).await;
                panic!("input refusal unexpectedly launched a child");
            }
        }
        assert!(!pathSentinel.exists());
        let mut processCommand = Command::new("/bin/sh");
        processCommand.args(["-c", "printf unexpected >\"$1\"", "sentinel-owner"]).arg(&pathSentinel);
        let mut recordTiming = frecordTiming();
        recordTiming.recordTerminateGrace = Duration::MAX;
        let resultSpawn = frecordSpawnOwnedChild(processCommand, Vec::new(), OwnedChildCaptureLimits { iMaximumInputBytes: 1, iMaximumStdoutBytes: 16, iMaximumStderrBytes: 16 }, recordTiming);
        match resultSpawn {
            Err(OwnedChildSpawnFailure::Refused(OwnedChildRefusal::InvalidTiming)) => {},
            Err(errorOther) => panic!("unexpected timing refusal {errorOther:?}"),
            Ok(recordLaunch) => {
                let mut recordGuard = OwnedChildTestGuard { optionalrecordLaunch: Some(recordLaunch) };
                let recordLaunch = recordGuard.frecordBorrow();
                recordLaunch.recordCancellation.fnRequestCancel(&recordLaunch.identityChild).unwrap();
                let _ = recordLaunch.recordChild.frecordSupervise(&recordLaunch.identityChild).await;
                panic!("timing refusal unexpectedly launched a child");
            }
        }
        assert!(!pathSentinel.exists());
        fs::remove_dir(&pathFixture).unwrap();
    }
}
