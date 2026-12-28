//! One read-only membership observation for a positive host session leader.
use super::{
    frecordSpawnOwnedChild, OwnedChildCaptureLimits, OwnedChildLaunch, OwnedChildReceipt,
    OwnedChildSpawnFailure, OwnedChildStopReason, OwnedChildTiming,
};
use std::{io, time::Duration};
use tokio::process::Command;
use tokio::sync::oneshot;
use tokio::time::{sleep_until, Instant};

const I_MAXIMUM_STDOUT_BYTES: usize = 4 * 1024 * 1024;
const I_MAXIMUM_STDERR_BYTES: usize = 64 * 1024;

pub(crate) async fn fiaEnumerateTerminalSessionMembers(iSessionLeader: i32) -> io::Result<Vec<i32>> {
    if iSessionLeader <= 0 {
        return Err(io::Error::new(io::ErrorKind::InvalidInput, "session leader must be positive"));
    }
    let (recordWaiting, recordCancelled) = oneshot::channel::<()>();
    let (recordReply, recordResult) = oneshot::channel();
    let _taskWorker = tokio::spawn(fnRunSessionProbe(iSessionLeader, recordCancelled, recordReply));
    let resultProbe = recordResult.await.map_err(io::Error::other)?;
    drop(recordWaiting);
    resultProbe
}

fn frecordLaunchSessionProbe() -> io::Result<OwnedChildLaunch> {
    let mut processCommand = Command::new("ps");
    processCommand.args(["-axo", "pid=,pgid=,stat="]).env_clear().env("LC_ALL", "C");
    if let Some(sPath) = std::env::var_os("PATH") {
        processCommand.env("PATH", sPath);
    }
    frecordSpawnOwnedChild(processCommand, Vec::new(),
        OwnedChildCaptureLimits { iMaximumInputBytes: 0, iMaximumStdoutBytes: I_MAXIMUM_STDOUT_BYTES,
            iMaximumStderrBytes: I_MAXIMUM_STDERR_BYTES },
        OwnedChildTiming { optionalrecordExecutionDeadline: Some(Instant::now() + Duration::from_secs(10)),
            recordTerminateGrace: Duration::from_millis(250), recordFinalWaitGrace: Duration::from_secs(1),
            recordPipeDrainGrace: Duration::from_secs(1) },
    ).map_err(|errorSpawn| match errorSpawn {
        OwnedChildSpawnFailure::Io(errorIo) => errorIo,
        OwnedChildSpawnFailure::Refused(_) => io::Error::other("session probe launch was refused"),
    })
}

async fn fnRunSessionProbe(
    iSessionLeader: i32, recordCancelled: oneshot::Receiver<()>, recordReply: oneshot::Sender<io::Result<Vec<i32>>>,
) {
    if recordReply.is_closed() { return; }
    let recordRuntime = tokio::runtime::Handle::current();
    let resultLaunch = tokio::task::spawn_blocking(move || {
        let _recordContext = recordRuntime.enter();
        frecordLaunchSessionProbe()
    }).await.map_err(io::Error::other).and_then(|resultLaunch| resultLaunch);
    let mut recordLaunch = match resultLaunch {
        Ok(recordLaunch) => recordLaunch,
        Err(errorLaunch) => { let _ = recordReply.send(Err(errorLaunch)); return; }
    };
    let resultCapture = fbaSuperviseSessionProbe(&mut recordLaunch, recordCancelled).await;
    if recordLaunch.recordChild.optionalprocessExit.is_none() {
        // Return uncertainty promptly, but keep this same direct child for its final wait.
        let _ = recordReply.send(Err(io::Error::other("session probe child exit could not be confirmed")));
        let _ = recordLaunch.recordChild.processChild.wait().await;
        return;
    }
    let resultMembers = match resultCapture {
        Ok(baListing) if !recordReply.is_closed() => tokio::task::spawn_blocking(move ||
            fiaReadSessionMembership(&baListing, iSessionLeader, sessionSystem::foptionaliReadSessionId)
        ).await.map_err(io::Error::other).and_then(|resultMembers| resultMembers),
        Ok(_) => return,
        Err(errorCapture) => Err(errorCapture),
    };
    let _ = recordReply.send(resultMembers);
}

async fn fbaSuperviseSessionProbe(
    recordLaunch: &mut OwnedChildLaunch, mut recordCancelled: oneshot::Receiver<()>,
) -> io::Result<Vec<u8>> {
    let ferrorRefused = |_| io::Error::other("session probe child supervision was refused");
    let recordDeadline = recordLaunch.recordChild.recordTiming.optionalrecordExecutionDeadline
        .expect("session probe always has an execution deadline");
    let bTimedOut = tokio::select! {
        biased;
        _ = &mut recordCancelled => false,
        _ = sleep_until(recordDeadline) => true,
        resultReceipt = recordLaunch.recordChild.frecordSupervise(&recordLaunch.identityChild) => {
            return fbaReadCheckedListing(&resultReceipt.map_err(ferrorRefused)?);
        }
    };
    recordLaunch.recordCancellation.fnRequestCancel(&recordLaunch.identityChild).map_err(ferrorRefused)?;
    let recordReceipt = recordLaunch.recordChild.frecordSupervise(&recordLaunch.identityChild).await.map_err(ferrorRefused)?;
    fbaReadCheckedListing(&recordReceipt).map_err(|errorCapture| {
        if bTimedOut && errorCapture.kind() == io::ErrorKind::Interrupted {
            io::Error::new(io::ErrorKind::TimedOut, "session probe timed out")
        } else { errorCapture }
    })
}

fn fbaReadCheckedListing(recordReceipt: &OwnedChildReceipt<'_>) -> io::Result<Vec<u8>> {
    if !recordReceipt.fbIsDirectChildSettled() || !recordReceipt.listIssues.is_empty()
        || recordReceipt.bCleanupWaitExpired
    {
        return Err(io::Error::other("session probe cleanup could not be confirmed"));
    }
    if recordReceipt.optionalrecordStopReason == Some(OwnedChildStopReason::ExecutionDeadline) {
        return Err(io::Error::new(io::ErrorKind::TimedOut, "session probe timed out"));
    }
    if recordReceipt.bCancelRequested {
        return Err(io::Error::new(io::ErrorKind::Interrupted, "session probe was cancelled"));
    }
    if !recordReceipt.optionalprocessExit.is_some_and(|processExit| processExit.success()) {
        return Err(io::Error::other("session probe exited unsuccessfully"));
    }
    if recordReceipt.bOutputAbandoned || [recordReceipt.recordStdout, recordReceipt.recordStderr].iter()
        .any(|recordCapture| recordCapture.bCaptureLimited || recordCapture.bCounterOverflowed || !recordCapture.bEofObserved)
    {
        return Err(io::Error::new(io::ErrorKind::InvalidData, "session probe output was incomplete"));
    }
    Ok(recordReceipt.recordStdout.baRetained.clone())
}

fn fiaReadSessionMembership(
    baListing: &[u8], iSessionLeader: i32,
    foptionaliReadSessionId: impl Fn(i32) -> Result<Option<i32>, io::Error>,
) -> io::Result<Vec<i32>> {
    let sListing = std::str::from_utf8(baListing)
        .map_err(|errorEncoding| io::Error::new(io::ErrorKind::InvalidData, errorEncoding))?;
    let mut iaMembers = Vec::new();
    let mut bSawProcessRow = false;
    for sLine in sListing.lines() {
        let mut iterFields = sLine.split_ascii_whitespace();
        let (Some(sPid), Some(sGroup), Some(sState)) = (iterFields.next(), iterFields.next(), iterFields.next()) else { continue; };
        let (Ok(iPid), Ok(iGroup)) = (sPid.parse::<i32>(), sGroup.parse::<i32>()) else { continue; };
        if iPid <= 0 { continue; }
        bSawProcessRow = true;
        if sState.starts_with('Z') { continue; }
        if let Some(iSession) = foptionaliReadSessionId(iPid)? {
            if iSession == iSessionLeader || iGroup == iSessionLeader {
                iaMembers.push(iPid);
            }
        }
    }
    if !bSawProcessRow {
        return Err(io::Error::new(io::ErrorKind::InvalidData, "session probe returned no process rows"));
    }
    Ok(iaMembers)
}

mod sessionSystem {
    use std::io;

    #[allow(unsafe_code)]
    pub(super) fn foptionaliReadSessionId(iPid: i32) -> io::Result<Option<i32>> {
        if iPid <= 0 {
            return Err(io::Error::new(io::ErrorKind::InvalidInput, "session lookup requires a positive PID"));
        }
        // getsid borrows no memory and only reads the session of this positive PID.
        let iSession = unsafe { libc::getsid(iPid) };
        if iSession >= 0 { return Ok(Some(iSession)); }
        let errorIo = io::Error::last_os_error();
        match errorIo.raw_os_error() {
            Some(libc::ESRCH | libc::EPERM | libc::EACCES) => Ok(None),
            _ => Err(errorIo),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::ownedChild::{OwnedChildCapture, OwnedChildCloseState};
    use std::os::unix::process::ExitStatusExt;
    use std::process::{ExitStatus, Stdio};
    use tokio::io::{AsyncBufReadExt, AsyncReadExt, BufReader};
    use tokio::time::{sleep, timeout};

    #[test]
    fn fnMatchSessionOrGroupAndSkipZombieMalformedAndVanishedRows() {
        let baListing = b" 10 90 S+\n 11 42 S\n 12 42 Z+\n 13 42 S\n 14 90 S\nno row\n 0 42 R\n";
        let resultMembers = fiaReadSessionMembership(baListing, 42, |iPid| match iPid {
            10 => Ok(Some(42)),
            11 | 14 => Ok(Some(90)),
            13 => Ok(None),
            _ => panic!("nonpositive, malformed and zombie rows must not reach getsid"),
        });
        assert_eq!(resultMembers.unwrap(), vec![10, 11]);
        assert!(fiaReadSessionMembership(b"10 90 S\n", 42, |_| Ok(Some(90))).unwrap().is_empty());
        assert_eq!(fiaReadSessionMembership(b"10 90 S", 42, |_| Ok(Some(42))).unwrap(), vec![10]);
        assert!(fiaReadSessionMembership(b"10 90 S\n", 42,
            |_| Err(io::Error::from_raw_os_error(libc::EIO))).is_err());
        assert!(fiaReadSessionMembership(b"12 42 Z\n", 42, |_| Ok(Some(42))).unwrap().is_empty());
        for baInvalid in [b"".as_slice(), b"\xff", b"malformed\n", b"0 42 Z\n", b"-7 42 S\n"] {
            assert_eq!(fiaReadSessionMembership(baInvalid, 42, |_| Ok(Some(90))).unwrap_err().kind(),
                io::ErrorKind::InvalidData);
        }
    }

    #[tokio::test]
    async fn fnRejectNonpositiveLeaders() {
        for iLeader in [0, -1] {
            assert_eq!(fiaEnumerateTerminalSessionMembers(iLeader).await.unwrap_err().kind(),
                io::ErrorKind::InvalidInput);
        }
    }

    #[tokio::test]
    async fn fnReapTheOwnedProbeWhenTheWaitingCallerDrops() {
        let mut processCommand = Command::new("/bin/sleep");
        processCommand.arg("8");
        let mut recordLaunch = frecordSpawnOwnedChild(processCommand, Vec::new(),
            OwnedChildCaptureLimits { iMaximumInputBytes: 0, iMaximumStdoutBytes: 64, iMaximumStderrBytes: 64 },
            OwnedChildTiming { optionalrecordExecutionDeadline: Some(Instant::now() + Duration::from_secs(10)),
                recordTerminateGrace: Duration::from_millis(250), recordFinalWaitGrace: Duration::from_secs(1),
                recordPipeDrainGrace: Duration::from_secs(1) }).unwrap();
        let (recordWaiting, recordCancelled) = oneshot::channel();
        let optionalresultCapture = {
            let mut futureCapture = Box::pin(fbaSuperviseSessionProbe(&mut recordLaunch, recordCancelled));
            let bWasWaiting = timeout(Duration::from_millis(20), &mut futureCapture).await.is_err();
            drop(recordWaiting);
            if bWasWaiting { Some(timeout(Duration::from_secs(3), futureCapture).await) } else { None }
        };
        let bReapedByProbe = recordLaunch.recordChild.optionalprocessExit.is_some()
            && recordLaunch.recordChild.processChild.id().is_none();
        if !bReapedByProbe {
            recordLaunch.recordCancellation.fnRequestCancel(&recordLaunch.identityChild).unwrap();
            let _ = timeout(Duration::from_secs(3),
                recordLaunch.recordChild.frecordSupervise(&recordLaunch.identityChild)).await;
        }
        assert_eq!(optionalresultCapture.unwrap().unwrap().unwrap_err().kind(), io::ErrorKind::Interrupted);
        assert!(bReapedByProbe);
        let recordReceipt = recordLaunch.recordChild.frecordBorrowReceipt(&recordLaunch.identityChild).unwrap();
        assert!(recordReceipt.fbIsDirectChildSettled() && recordReceipt.fbWasSignalled());
    }

    #[test]
    fn fnRefuseAClippedOrUncertainCaptureEvenWithSuccessfulExit() {
        let mut recordStdout = OwnedChildCapture::frecordCreate(8);
        recordStdout.fnRecordBytes(b"10 90 S\n");
        recordStdout.recordClose = OwnedChildCloseState::CheckedClosed;
        recordStdout.bEofObserved = true;
        let mut recordStderr = OwnedChildCapture::frecordCreate(8);
        recordStderr.recordClose = OwnedChildCloseState::CheckedClosed;
        recordStderr.bEofObserved = true;
        let mut recordReceipt = OwnedChildReceipt {
            iSpawnedPid: 99, optionalprocessExit: Some(ExitStatus::from_raw(0)),
            optionalrecordStopReason: None, bCancelRequested: false, bTerminateSent: false, bKillRequested: false,
            bCleanupWaitExpired: false, bOutputAbandoned: false, bWaitUncertain: false,
            iInputBytes: 0, iInputBytesWritten: 0, recordStdinClose: OwnedChildCloseState::CheckedClosed,
            recordStdout: &recordStdout, recordStderr: &recordStderr, listIssues: &[],
        };
        assert_eq!(fbaReadCheckedListing(&recordReceipt).unwrap(), b"10 90 S\n");
        let mut recordClipped = OwnedChildCapture::frecordCreate(4);
        recordClipped.fnRecordBytes(b"10 90 S\n");
        recordClipped.recordClose = OwnedChildCloseState::CheckedClosed;
        recordClipped.bEofObserved = true;
        recordReceipt.recordStdout = &recordClipped;
        assert_eq!(fbaReadCheckedListing(&recordReceipt).unwrap_err().kind(), io::ErrorKind::InvalidData);
        recordReceipt.recordStdout = &recordStdout;
        recordReceipt.optionalprocessExit = Some(ExitStatus::from_raw(1 << 8));
        assert!(fbaReadCheckedListing(&recordReceipt).is_err());
        recordReceipt.optionalprocessExit = Some(ExitStatus::from_raw(0));
        recordReceipt.bWaitUncertain = true;
        assert!(fbaReadCheckedListing(&recordReceipt).is_err());
        recordReceipt.bWaitUncertain = false;
        recordReceipt.bCancelRequested = true;
        assert_eq!(fbaReadCheckedListing(&recordReceipt).unwrap_err().kind(), io::ErrorKind::Interrupted);
        recordReceipt.bCancelRequested = false;
        recordReceipt.optionalrecordStopReason = Some(OwnedChildStopReason::ExecutionDeadline);
        assert_eq!(fbaReadCheckedListing(&recordReceipt).unwrap_err().kind(), io::ErrorKind::TimedOut);
    }

    #[tokio::test]
    async fn fnObserveARealSeparateGroupAndExcludeTheUnreapedLeader() {
        const S_FIXTURE: &str = r#"
import os
import select
os.setsid()
ready_read, ready_write = os.pipe()
stop_read, stop_write = os.pipe()
job = os.fork()
if job == 0:
    os.close(ready_read)
    os.close(stop_write)
    os.setpgid(0, 0)
    os.write(ready_write, b"R")
    os.close(ready_write)
    select.select([stop_read], [], [], 14)
    os._exit(0)
os.close(ready_write)
os.close(stop_read)
try:
    if not select.select([ready_read], [], [], 3)[0] or os.read(ready_read, 1) != b"R":
        raise RuntimeError("job did not create its group")
    assert os.getpgid(job) == job and os.getsid(job) == os.getpid()
    print(os.getpid(), job, flush=True)
    select.select([0], [], [], 18)
finally:
    os.close(stop_write)
    os.waitpid(job, 0)
"#;
        let mut processFixture = Command::new("python3").args(["-c", S_FIXTURE])
            .stdin(Stdio::piped()).stdout(Stdio::piped()).spawn().unwrap();
        let mut iterOutput = BufReader::new(processFixture.stdout.take().unwrap());
        let mut sReady = String::new();
        let resultReady = timeout(Duration::from_secs(4), iterOutput.read_line(&mut sReady)).await;
        let mut iterIds = sReady.split_ascii_whitespace();
        let optionaltIds = iterIds.next().and_then(|sId| sId.parse::<i32>().ok())
            .zip(iterIds.next().and_then(|sId| sId.parse::<i32>().ok()));
        let optionalresultLive = if let Some((iLeader, _)) = optionaltIds {
            Some(timeout(Duration::from_secs(13), fiaEnumerateTerminalSessionMembers(iLeader)).await)
        } else { None };
        drop(processFixture.stdin.take());
        let mut baRemaining = Vec::new();
        let resultClosed = timeout(Duration::from_secs(4), iterOutput.read_to_end(&mut baRemaining)).await;
        let optionalresultUnreaped = if let Some((iLeader, _)) = optionaltIds {
            Some(timeout(Duration::from_secs(5), async {
                loop {
                    let iaMembers = fiaEnumerateTerminalSessionMembers(iLeader).await?;
                    if iaMembers.is_empty() { return Ok::<(), io::Error>(()); }
                    sleep(Duration::from_millis(20)).await;
                }
            }).await)
        } else { None };
        let resultExit = timeout(Duration::from_secs(4), processFixture.wait()).await;

        assert!(matches!(resultReady, Ok(Ok(1..))));
        let (iLeader, iJob) = optionaltIds.unwrap();
        assert_ne!(iLeader, iJob);
        let mut iaMembers = optionalresultLive.unwrap().unwrap().unwrap();
        iaMembers.sort_unstable();
        let mut iaExpected = vec![iLeader, iJob];
        iaExpected.sort_unstable();
        assert_eq!(iaMembers, iaExpected);
        resultClosed.unwrap().unwrap();
        optionalresultUnreaped.unwrap().unwrap().unwrap();
        assert!(resultExit.unwrap().unwrap().success());
    }
}
