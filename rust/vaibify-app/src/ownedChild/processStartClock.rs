//! A standalone wall-clock estimate from one PID's elapsed-time observation.
#![forbid(unsafe_code)]

use super::{
    frecordSpawnOwnedChild, OwnedChildCaptureLimits, OwnedChildLaunch, OwnedChildReceipt,
    OwnedChildSpawnFailure, OwnedChildRefusal, OwnedChildStopReason, OwnedChildTiming,
};
use std::time::{Duration, SystemTime};
use tokio::process::Command;
use tokio::sync::oneshot;
use tokio::time::{sleep_until, Instant};

#[derive(Debug)]
pub(crate) enum ProcessStartClockError {
    InvalidProcessId,
    Worker(tokio::task::JoinError),
    WorkerLost,
    Spawn(OwnedChildSpawnFailure),
    Supervision(OwnedChildRefusal),
    Cancelled,
    TimedOut,
    UncertainChild,
    IncompleteOutput,
    MissingElapsed,
    UnsupportedElapsed,
    ElapsedOverflow,
    ClockUnderflow,
}

/// Return the estimated start instant and the observed elapsed duration.
/// A missing estimate conveys no conclusion about the process.
pub(crate) async fn ftReadProcessStartClock(iPid: i32) -> Result<(SystemTime, Duration), ProcessStartClockError> {
    if iPid <= 0 {
        return Err(ProcessStartClockError::InvalidProcessId);
    }
    let (recordWaiting, recordCancelled) = oneshot::channel::<()>();
    let (recordReply, recordResult) = oneshot::channel();
    let _taskProbe = tokio::spawn(fnRunProcessStartClock(iPid, recordCancelled, recordReply));
    let resultClock = recordResult.await.map_err(|_| ProcessStartClockError::WorkerLost)?;
    drop(recordWaiting);
    resultClock
}

fn frecordLaunchProcessStartClock(iPid: i32) -> Result<OwnedChildLaunch, ProcessStartClockError> {
    let mut processCommand = Command::new("ps");
    processCommand.args(["-o", "etime=", "-p"]).arg(iPid.to_string())
        .env_clear().env("LC_ALL", "C");
    if let Some(sPath) = std::env::var_os("PATH") {
        processCommand.env("PATH", sPath);
    }
    frecordSpawnOwnedChild(processCommand, Vec::new(),
        OwnedChildCaptureLimits { iMaximumInputBytes: 0, iMaximumStdoutBytes: 128, iMaximumStderrBytes: 4096 },
        OwnedChildTiming { optionalrecordExecutionDeadline: Some(Instant::now() + Duration::from_secs(2)),
            recordTerminateGrace: Duration::from_millis(250), recordFinalWaitGrace: Duration::from_secs(1),
            recordPipeDrainGrace: Duration::from_secs(1) },
    ).map_err(ProcessStartClockError::Spawn)
}

async fn fnRunProcessStartClock(
    iPid: i32, recordCancelled: oneshot::Receiver<()>,
    recordReply: oneshot::Sender<Result<(SystemTime, Duration), ProcessStartClockError>>,
) {
    if recordReply.is_closed() { return; }
    let recordRuntime = tokio::runtime::Handle::current();
    let resultLaunch = tokio::task::spawn_blocking(move || {
        let _recordContext = recordRuntime.enter();
        frecordLaunchProcessStartClock(iPid)
    }).await.map_err(ProcessStartClockError::Worker).and_then(|resultLaunch| resultLaunch);
    let mut recordLaunch = match resultLaunch {
        Ok(recordLaunch) => recordLaunch,
        Err(errorLaunch) => { let _ = recordReply.send(Err(errorLaunch)); return; }
    };
    let resultClock = ftSuperviseProcessStartClock(&mut recordLaunch, recordCancelled).await;
    let _ = recordReply.send(resultClock);
    if recordLaunch.recordChild.optionalprocessExit.is_none() {
        // The bounded caller receives uncertainty while we retain the same child for its final wait.
        let _ = recordLaunch.recordChild.processChild.wait().await;
    }
}

async fn ftSuperviseProcessStartClock(
    recordLaunch: &mut OwnedChildLaunch, mut recordCancelled: oneshot::Receiver<()>,
) -> Result<(SystemTime, Duration), ProcessStartClockError> {
    let recordDeadline = recordLaunch.recordChild.recordTiming.optionalrecordExecutionDeadline
        .expect("the elapsed-time probe has an execution deadline");
    let errorStop = tokio::select! {
        biased;
        _ = &mut recordCancelled => ProcessStartClockError::Cancelled,
        _ = sleep_until(recordDeadline) => ProcessStartClockError::TimedOut,
        resultReceipt = recordLaunch.recordChild.frecordSupervise(&recordLaunch.identityChild) => {
            return ftReadClockReceipt(&resultReceipt.map_err(ProcessStartClockError::Supervision)?);
        }
    };
    recordLaunch.recordCancellation.fnRequestCancel(&recordLaunch.identityChild)
        .map_err(ProcessStartClockError::Supervision)?;
    let recordReceipt = recordLaunch.recordChild.frecordSupervise(&recordLaunch.identityChild).await
        .map_err(ProcessStartClockError::Supervision)?;
    fnRequireConfirmedProbeExit(&recordReceipt)?;
    Err(errorStop)
}

fn fnRequireConfirmedProbeExit(recordReceipt: &OwnedChildReceipt<'_>) -> Result<(), ProcessStartClockError> {
    if !recordReceipt.fbIsDirectChildSettled() || recordReceipt.bCleanupWaitExpired
        || !recordReceipt.listIssues.is_empty()
    {
        return Err(ProcessStartClockError::UncertainChild);
    }
    Ok(())
}

fn ftReadClockReceipt(recordReceipt: &OwnedChildReceipt<'_>) -> Result<(SystemTime, Duration), ProcessStartClockError> {
    fnRequireConfirmedProbeExit(recordReceipt)?;
    if recordReceipt.bCancelRequested {
        return Err(ProcessStartClockError::Cancelled);
    }
    if recordReceipt.optionalrecordStopReason == Some(OwnedChildStopReason::ExecutionDeadline) {
        return Err(ProcessStartClockError::TimedOut);
    }
    if recordReceipt.bOutputAbandoned || [recordReceipt.recordStdout, recordReceipt.recordStderr].iter()
        .any(|recordCapture| !recordCapture.bEofObserved || recordCapture.bCaptureLimited || recordCapture.bCounterOverflowed)
    {
        return Err(ProcessStartClockError::IncompleteOutput);
    }
    let recordElapsed = frecordParseElapsedTime(&recordReceipt.recordStdout.baRetained)?;
    let recordStart = frecordEstimateStartTime(SystemTime::now(), recordElapsed)?;
    Ok((recordStart, recordElapsed))
}

fn frecordEstimateStartTime(recordNow: SystemTime, recordElapsed: Duration) -> Result<SystemTime, ProcessStartClockError> {
    let recordStart = recordNow.checked_sub(recordElapsed).ok_or(ProcessStartClockError::ClockUnderflow)?;
    // SystemTime can represent instants before the first UTC date in the claim calendar.
    let recordEpochOffset = Duration::from_micros(super::claimClock::I_UNIX_EPOCH_MICROSECONDS as u64);
    if SystemTime::UNIX_EPOCH.duration_since(recordStart).is_ok_and(|recordBefore| recordBefore > recordEpochOffset) {
        return Err(ProcessStartClockError::ClockUnderflow);
    }
    Ok(recordStart)
}

fn frecordParseElapsedTime(baElapsed: &[u8]) -> Result<Duration, ProcessStartClockError> {
    let sElapsed = std::str::from_utf8(baElapsed).map_err(|_| ProcessStartClockError::UnsupportedElapsed)?
        .trim_matches(&[' ', '\t', '\n', '\r', '\x0b', '\x0c'][..]);
    if sElapsed.is_empty() { return Err(ProcessStartClockError::MissingElapsed); }
    let (sLeading, sSeconds) = sElapsed.rsplit_once(':').ok_or(ProcessStartClockError::UnsupportedElapsed)?;
    if sSeconds.len() != 2 { return Err(ProcessStartClockError::UnsupportedElapsed); }
    let (sDays, sHours, sMinutes) = match sLeading.rsplit_once(':') {
        Some((sHoursOrDayHour, sMinutes)) => {
            let (sDays, sHours) = sHoursOrDayHour.split_once('-').unwrap_or(("0", sHoursOrDayHour));
            (sDays, sHours, sMinutes)
        }
        None => ("0", "0", sLeading),
    };
    let iDays = fiParseElapsedComponent(sDays)?;
    let iHours = fiParseElapsedComponent(sHours)?;
    let iMinutes = fiParseElapsedComponent(sMinutes)?;
    let iSeconds = fiParseElapsedComponent(sSeconds)?;
    let iElapsed = iDays.checked_mul(24).and_then(|iValue| iValue.checked_add(iHours))
        .and_then(|iValue| iValue.checked_mul(60)).and_then(|iValue| iValue.checked_add(iMinutes))
        .and_then(|iValue| iValue.checked_mul(60)).and_then(|iValue| iValue.checked_add(iSeconds))
        .ok_or(ProcessStartClockError::ElapsedOverflow)?;
    Ok(Duration::from_secs(iElapsed))
}

fn fiParseElapsedComponent(sDigits: &str) -> Result<u64, ProcessStartClockError> {
    if sDigits.is_empty() || !sDigits.bytes().all(|iByte| iByte.is_ascii_digit()) {
        return Err(ProcessStartClockError::UnsupportedElapsed);
    }
    sDigits.parse().map_err(|_| ProcessStartClockError::ElapsedOverflow)
}

/// The first clock is the estimated start and the second is the supplied claim.
pub(crate) fn fbIsStartClockConsistentWithClaim(tClocks: (SystemTime, SystemTime)) -> bool {
    let (recordStart, recordClaim) = tClocks;
    recordStart.duration_since(recordClaim).map_or(true, |recordDifference|
        recordDifference <= Duration::from_secs(2))
}

/// ps reports whole seconds and can report an impossible age for a newborn child.
#[cfg(test)]
pub(crate) async fn fnWaitForFixtureElapsedSecond() {
    tokio::time::sleep(Duration::from_millis(1100)).await;
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::ownedChild::{OwnedChildCapture, OwnedChildCloseState};
    use std::os::unix::process::ExitStatusExt;
    use std::process::{ExitStatus, Stdio};
    use std::time::UNIX_EPOCH;
    use tokio::io::{AsyncBufReadExt, BufReader};
    use tokio::time::timeout;

    #[test]
    fn fnParseOnlyTheAsciiElapsedTimeProfileWithCheckedArithmetic() {
        for (baInput, iExpected) in [
            (b"05:07".as_slice(), 307),
            (b" \t00:00\r\n", 0),
            (b"01:05:07", 3907),
            (b"2-03:04:05", 183_845),
            (b"123-00:00:01", 10_627_201),
            (b"\x0b0-27:65:99\x0c", 101_199),
        ] {
            assert_eq!(frecordParseElapsedTime(baInput).unwrap(), Duration::from_secs(iExpected));
        }
        assert!(matches!(frecordParseElapsedTime(b" \t"), Err(ProcessStartClockError::MissingElapsed)));
        for baInput in [b"12".as_slice(), b"1:2", b"a:bc", b"1-2", b"1-2:03",
            b":12", b"-1:12", b"01:01\n02:02", b"+1:02", b"1:02:003", b"\xff:01", "١:٠١".as_bytes()]
        {
            assert!(matches!(frecordParseElapsedTime(baInput), Err(ProcessStartClockError::UnsupportedElapsed)));
        }
        for baInput in [b"18446744073709551616:00".as_slice(), b"18446744073709551615-00:00:00",
            b"2305843009213693952-00:00:00"]
        {
            assert!(matches!(frecordParseElapsedTime(baInput), Err(ProcessStartClockError::ElapsedOverflow)));
        }
    }

    #[test]
    fn fnKeepTheFirstRepresentableStartInstantAndRejectEarlierTimes() {
        let recordOffset = Duration::from_secs(62_135_596_800);
        assert_eq!(frecordEstimateStartTime(UNIX_EPOCH, recordOffset).unwrap(), UNIX_EPOCH - recordOffset);
        assert!(matches!(frecordEstimateStartTime(UNIX_EPOCH, recordOffset + Duration::from_secs(1)),
            Err(ProcessStartClockError::ClockUnderflow)));
        assert!(matches!(frecordEstimateStartTime(UNIX_EPOCH, Duration::MAX),
            Err(ProcessStartClockError::ClockUnderflow)));
    }

    #[test]
    fn fnAcceptCompleteStdoutFromNonzeroExitAndRefuseUncertainReceipts() {
        let mut recordStdout = OwnedChildCapture::frecordCreate(16);
        recordStdout.fnRecordBytes(b"01:02\n");
        recordStdout.recordClose = OwnedChildCloseState::CheckedClosed;
        recordStdout.bEofObserved = true;
        let mut recordStderr = OwnedChildCapture::frecordCreate(16);
        recordStderr.fnRecordBytes(b"diagnostic\n");
        recordStderr.recordClose = OwnedChildCloseState::CheckedClosed;
        recordStderr.bEofObserved = true;
        let mut recordReceipt = OwnedChildReceipt {
            iSpawnedPid: 123, optionalprocessExit: Some(ExitStatus::from_raw(23 << 8)),
            optionalrecordStopReason: None, bCancelRequested: false, bTerminateSent: false, bKillRequested: false,
            bCleanupWaitExpired: false, bOutputAbandoned: false, bWaitUncertain: false,
            iInputBytes: 0, iInputBytesWritten: 0, recordStdinClose: OwnedChildCloseState::CheckedClosed,
            recordStdout: &recordStdout, recordStderr: &recordStderr, listIssues: &[],
        };
        let (_, recordElapsed) = ftReadClockReceipt(&recordReceipt).unwrap();
        assert_eq!(recordElapsed, Duration::from_secs(62));
        let mut recordImpossible = OwnedChildCapture::frecordCreate(64);
        recordImpossible.fnRecordBytes(b"441077234-00:18:40\n");
        recordImpossible.recordClose = OwnedChildCloseState::CheckedClosed;
        recordImpossible.bEofObserved = true;
        recordReceipt.recordStdout = &recordImpossible;
        assert!(matches!(ftReadClockReceipt(&recordReceipt), Err(ProcessStartClockError::ClockUnderflow)));
        recordReceipt.recordStdout = &recordStdout;
        recordReceipt.optionalrecordStopReason = Some(OwnedChildStopReason::ExecutionDeadline);
        assert!(matches!(ftReadClockReceipt(&recordReceipt), Err(ProcessStartClockError::TimedOut)));
        recordReceipt.optionalrecordStopReason = None;
        recordReceipt.bCancelRequested = true;
        assert!(matches!(ftReadClockReceipt(&recordReceipt), Err(ProcessStartClockError::Cancelled)));
        recordReceipt.bCancelRequested = false;
        recordReceipt.bWaitUncertain = true;
        assert!(matches!(ftReadClockReceipt(&recordReceipt), Err(ProcessStartClockError::UncertainChild)));
        recordReceipt.bWaitUncertain = false;
        let mut recordClipped = OwnedChildCapture::frecordCreate(6);
        recordClipped.fnRecordBytes(b"01:02\npartial extra row\n");
        recordClipped.recordClose = OwnedChildCloseState::CheckedClosed;
        recordClipped.bEofObserved = true;
        recordReceipt.recordStdout = &recordClipped;
        assert!(matches!(ftReadClockReceipt(&recordReceipt), Err(ProcessStartClockError::IncompleteOutput)));
        let mut recordClippedStderr = OwnedChildCapture::frecordCreate(4);
        recordClippedStderr.fnRecordBytes(b"diagnostic\n");
        recordClippedStderr.recordClose = OwnedChildCloseState::CheckedClosed;
        recordClippedStderr.bEofObserved = true;
        recordReceipt.recordStdout = &recordStdout;
        recordReceipt.recordStderr = &recordClippedStderr;
        assert!(matches!(ftReadClockReceipt(&recordReceipt), Err(ProcessStartClockError::IncompleteOutput)));
    }

    #[test]
    fn fnCompareSuppliedInstantsAtBothSidesOfTheTwoSecondBoundary() {
        let recordClaim = UNIX_EPOCH + Duration::from_secs(173_000);
        assert!(fbIsStartClockConsistentWithClaim((recordClaim - Duration::from_secs(1), recordClaim)));
        assert!(fbIsStartClockConsistentWithClaim((recordClaim + Duration::from_micros(1_999_999), recordClaim)));
        assert!(fbIsStartClockConsistentWithClaim((recordClaim + Duration::from_secs(2), recordClaim)));
        assert!(!fbIsStartClockConsistentWithClaim((recordClaim + Duration::from_micros(2_000_001), recordClaim)));
    }

    #[tokio::test]
    async fn fnReadTheFixedElapsedClockForARealOwnedFixture() {
        for iPid in [0, -1] {
            assert!(matches!(ftReadProcessStartClock(iPid).await, Err(ProcessStartClockError::InvalidProcessId)));
        }
        let recordBeforeSpawn = SystemTime::now();
        let mut processFixture = Command::new("python3").args([
            "-I", "-B", "-c", "import select\nprint('ready', flush=True)\nselect.select([0], [], [], 12)\n",
        ]).stdin(Stdio::piped()).stdout(Stdio::piped()).spawn().unwrap();
        let iPid = i32::try_from(processFixture.id().unwrap()).unwrap();
        let mut iterOutput = BufReader::new(processFixture.stdout.take().unwrap());
        let mut sReady = String::new();
        let resultReady = timeout(Duration::from_secs(3), iterOutput.read_line(&mut sReady)).await;
        let optionalresultClock = if matches!(resultReady, Ok(Ok(6))) && sReady == "ready\n" {
            fnWaitForFixtureElapsedSecond().await;
            Some(timeout(Duration::from_secs(5), ftReadProcessStartClock(iPid)).await)
        } else { None };
        let recordAfter = SystemTime::now();
        let resultStillWaiting = processFixture.try_wait();
        drop(processFixture.stdin.take());
        let resultExit = timeout(Duration::from_secs(4), processFixture.wait()).await;

        let (recordStart, recordElapsed) = optionalresultClock.unwrap().unwrap().unwrap();
        assert!((Duration::from_secs(1)..Duration::from_secs(12)).contains(&recordElapsed));
        assert!(recordBeforeSpawn - Duration::from_secs(1) <= recordStart);
        assert!(recordStart <= recordBeforeSpawn + Duration::from_secs(3));
        assert!(recordStart.checked_add(recordElapsed).unwrap() <= recordAfter);
        assert!(matches!(resultStillWaiting, Ok(None)));
        assert!(resultExit.unwrap().unwrap().success());
    }

    #[tokio::test]
    async fn fnObserveCancellationAndReapOnlyTheWaitingProbeChild() {
        let mut processCommand = Command::new("/bin/sleep");
        processCommand.arg("8");
        let mut recordLaunch = frecordSpawnOwnedChild(processCommand, Vec::new(),
            OwnedChildCaptureLimits { iMaximumInputBytes: 0, iMaximumStdoutBytes: 128, iMaximumStderrBytes: 4096 },
            OwnedChildTiming { optionalrecordExecutionDeadline: Some(Instant::now() + Duration::from_secs(2)),
                recordTerminateGrace: Duration::from_millis(250), recordFinalWaitGrace: Duration::from_secs(1),
                recordPipeDrainGrace: Duration::from_secs(1) }).unwrap();
        let (recordWaiting, recordCancelled) = oneshot::channel();
        let optionalresultProbe = {
            let mut futureProbe = Box::pin(ftSuperviseProcessStartClock(&mut recordLaunch, recordCancelled));
            let bPending = timeout(Duration::from_millis(20), &mut futureProbe).await.is_err();
            drop(recordWaiting);
            if bPending { Some(timeout(Duration::from_secs(3), futureProbe).await) } else { None }
        };
        let bReapedByProbe = recordLaunch.recordChild.optionalprocessExit.is_some()
            && recordLaunch.recordChild.processChild.id().is_none();
        if !bReapedByProbe {
            recordLaunch.recordCancellation.fnRequestCancel(&recordLaunch.identityChild).unwrap();
            let _ = timeout(Duration::from_secs(3),
                recordLaunch.recordChild.frecordSupervise(&recordLaunch.identityChild)).await;
        }
        assert!(matches!(optionalresultProbe, Some(Ok(Err(ProcessStartClockError::Cancelled)))));
        assert!(bReapedByProbe);
        let recordReceipt = recordLaunch.recordChild.frecordBorrowReceipt(&recordLaunch.identityChild).unwrap();
        assert!(recordReceipt.fbIsDirectChildSettled() && recordReceipt.fbWasSignalled());
    }
}
