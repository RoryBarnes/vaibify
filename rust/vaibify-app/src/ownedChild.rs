//! Direct-child ownership and bounded byte-pipe supervision, not host admission.
//! The owning engine still provides journal-before-release launch gating, current
//! resource authority, descendant/session control and the sole durable settlement.
#![deny(unsafe_code)]

use std::fs::File;
use std::io;
use std::os::fd::OwnedFd;
use std::process::{ExitStatus, Stdio};
use std::sync::{Arc, atomic::{AtomicBool, Ordering}};
use std::time::Duration;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::process::{Child, ChildStdin, ChildStdout, ChildStderr, Command};
use tokio::sync::Notify;
use tokio::time::{Instant, sleep_until};
use crate::journalDiskCapture::operatingSystem;

const I_OWNED_CHILD_CHUNK_BYTES: usize = 8192;
const F_OWNED_CHILD_REAP_POLL_MILLISECONDS: u64 = 50;

struct OwnedChildIdentityState;

#[derive(Clone)]
pub(crate) struct OwnedChildIdentity { recordIdentity: Arc<OwnedChildIdentityState> }

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum OwnedChildRefusal { WrongChild, InputTooLarge, InvalidTiming }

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

#[derive(Clone)]
pub(crate) struct OwnedChildCancellation { recordRequest: Arc<OwnedChildRequest> }

impl OwnedChildCancellation {
    pub(crate) fn fnRequestCancel(&self, identityExpected: &OwnedChildIdentity) -> Result<(), OwnedChildRefusal> {
        if !Arc::ptr_eq(&self.recordRequest.identityChild.recordIdentity, &identityExpected.recordIdentity) {
            return Err(OwnedChildRefusal::WrongChild);
        }
        self.recordRequest.recordCancelRequested.store(true, Ordering::Release);
        self.recordRequest.recordWake.notify_one();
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

fn fnValidateTiming(recordTiming: &OwnedChildTiming) -> Result<(), OwnedChildRefusal> {
    let recordNow = Instant::now();
    for recordGrace in [recordTiming.recordTerminateGrace, recordTiming.recordFinalWaitGrace, recordTiming.recordPipeDrainGrace] {
        if recordNow.checked_add(recordGrace).is_none() { return Err(OwnedChildRefusal::InvalidTiming); }
    }
    Ok(())
}

/// An internal process primitive: this does not admit a resource or journal a launch.
/// A host executor must first supply its real suspended gate and owning admission.
/// There is no constructor accepting an existing Child, PID or callback.
pub(crate) fn frecordSpawnOwnedChild(mut processCommand: Command, baInput: Vec<u8>, recordLimits: OwnedChildCaptureLimits, recordTiming: OwnedChildTiming) -> Result<OwnedChildLaunch, OwnedChildSpawnFailure> {
    if baInput.len() > recordLimits.iMaximumInputBytes {
        return Err(OwnedChildSpawnFailure::Refused(OwnedChildRefusal::InputTooLarge));
    }
    fnValidateTiming(&recordTiming).map_err(OwnedChildSpawnFailure::Refused)?;
    processCommand.stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::piped()).kill_on_drop(false);
    let mut processChild = processCommand.spawn().map_err(OwnedChildSpawnFailure::Io)?;
    // A just-created, unpolled Tokio child has its live PID and all three requested pipes.
    let iSpawnedPid = processChild.id().expect("a newly spawned child has not been reaped");
    let identityChild = OwnedChildIdentity { recordIdentity: Arc::new(OwnedChildIdentityState) };
    let recordRequest = Arc::new(OwnedChildRequest { identityChild: identityChild.clone(), recordCancelRequested: AtomicBool::new(false), recordWake: Notify::new() });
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

mod signalSystem {
    use super::{Child, OwnedChildIoStage, OwnedChildSignal};
    use std::io;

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
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs::{self, DirBuilder};
    use std::os::fd::AsRawFd;
    use std::os::unix::fs::DirBuilderExt;
    use std::os::unix::process::ExitStatusExt;
    use std::sync::atomic::AtomicU64;

    static I_NEXT_FIXTURE: AtomicU64 = AtomicU64::new(0);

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
