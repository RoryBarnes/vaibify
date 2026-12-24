//! Read-only host-exec and helper assessments from journal holder observations.
#![forbid(unsafe_code)]

use super::claimClock::foptionaliReadClaimMicroseconds;
use super::processStartClock::{
    fbIsStartClockConsistentWithClaim, ftReadProcessStartClock, ProcessStartClockError,
};
use super::{fbProbeProcessGroupEmpty, ftObserveProcessClaim, ProcessClaimObservation};
use std::io;
use std::time::{Duration, UNIX_EPOCH};
use vaibify_domain::operationJournal::{JournalRecord, OperationIdentity, PythonString, RecordState};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum HostProcessVerdict {
    Settled,
    Busy,
    QuarantinePermanent,
    OutsideProfile,
}

#[derive(Debug)]
pub(crate) enum HostProcessDetail {
    UnsupportedKind,
    StoredQuarantine(Option<PythonString>),
    PreparedBeforeLaunch,
    MissingHolderIdentity,
    UnsupportedHolderPid,
    UnsupportedProcessGroup,
    UnsupportedClaimTime,
    HolderPresent(i32),
    HolderClockUnavailable(i32, ProcessStartClockError),
    HolderPresenceUnconfirmed(io::Error),
    CancellationCleanupUnproven,
    GroupProbeUnconfirmed(io::Error),
    GroupClockUnconfirmed(ProcessStartClockError),
    GroupEmpty,
    GroupNumberReissued,
    GroupNonempty,
}

/// Return an observation for one journal operation with its original identity.
pub(crate) async fn ftAssessHostProcess(
    recordOperation: &JournalRecord,
) -> (&OperationIdentity, HostProcessVerdict, HostProcessDetail) {
    use HostProcessDetail::*;
    use HostProcessVerdict::*;
    let identityOperation = recordOperation.fidentityBorrowOperation();
    let sKind = recordOperation.fsBorrowKind();
    if !sKind.fbEqualsUnicode("host-exec") && !sKind.fbEqualsUnicode("helper") {
        return (identityOperation, OutsideProfile, UnsupportedKind);
    }
    let (recordVerdict, recordDetail) = match recordOperation.frecordReadState() {
        RecordState::NeedsReconciliation =>
            (QuarantinePermanent, StoredQuarantine(recordOperation.foptionalsBorrowNote().cloned())),
        RecordState::Prepared => (Settled, PreparedBeforeLaunch),
        RecordState::InFlight | RecordState::CancelRequested =>
            ftAssessRecordedHostHolder(recordOperation).await,
    };
    (identityOperation, recordVerdict, recordDetail)
}

async fn ftAssessRecordedHostHolder(recordOperation: &JournalRecord) -> (HostProcessVerdict, HostProcessDetail) {
    use HostProcessDetail::*;
    use HostProcessVerdict::*;
    let bCancelled = recordOperation.frecordReadState() == RecordState::CancelRequested;
    let recordUnusableIdentity = if bCancelled { CancellationCleanupUnproven } else { MissingHolderIdentity };
    let identityHolder = recordOperation.fidentityBorrowHolder();
    let (Some(iHolderPid), Some(iHolderGroup)) =
        (identityHolder.foptionaliBorrowHolderPid(), identityHolder.foptionaliBorrowHolderProcessGroup())
    else {
        return (QuarantinePermanent, recordUnusableIdentity);
    };
    let sHolderPid = iHolderPid.fsBorrowCanonicalDecimal();
    let sHolderGroup = iHolderGroup.fsBorrowCanonicalDecimal();
    if [sHolderPid, sHolderGroup].into_iter().any(|sNumber| sNumber == "0" || sNumber.starts_with('-')) {
        return (QuarantinePermanent, recordUnusableIdentity);
    }
    let Ok(iPid) = sHolderPid.parse::<i32>() else {
        return (OutsideProfile, UnsupportedHolderPid);
    };
    let Ok(iGroup) = sHolderGroup.parse::<i32>() else {
        return (OutsideProfile, UnsupportedProcessGroup);
    };
    if iGroup < 2 { return (OutsideProfile, UnsupportedProcessGroup); }
    let optionalrecordClaim = foptionaliReadRecordClaim(recordOperation).and_then(|iMicros| {
        let recordOffset = Duration::from_micros(iMicros.unsigned_abs());
        if iMicros < 0 { UNIX_EPOCH.checked_sub(recordOffset) } else { UNIX_EPOCH.checked_add(recordOffset) }
    });
    match ftObserveProcessClaim((iPid, optionalrecordClaim)).await {
        Ok((ProcessClaimObservation::Consistent, _)) => return (Busy, HolderPresent(iPid)),
        Ok((ProcessClaimObservation::PresentWithoutClock(errorClock), _)) =>
            return (Busy, HolderClockUnavailable(iPid, errorClock)),
        Ok((ProcessClaimObservation::PresentWithoutClaim, _)) => return (OutsideProfile, UnsupportedClaimTime),
        Ok((ProcessClaimObservation::Missing | ProcessClaimObservation::LaterThanClaim, _)) => {}
        Err(errorProbe) => return (OutsideProfile, HolderPresenceUnconfirmed(errorProbe)),
    }
    if bCancelled {
        return (QuarantinePermanent, CancellationCleanupUnproven);
    }
    match fbProbeProcessGroupEmpty(iGroup) {
        Ok(true) => return (Settled, GroupEmpty),
        Ok(false) => {}
        Err(errorProbe) => return (OutsideProfile, GroupProbeUnconfirmed(errorProbe)),
    }
    let Some(recordClaim) = optionalrecordClaim else { return (OutsideProfile, UnsupportedClaimTime); };
    match ftReadProcessStartClock(iGroup).await {
        Ok((recordStart, _)) if !fbIsStartClockConsistentWithClaim((recordStart, recordClaim)) =>
            (Settled, GroupNumberReissued),
        Ok(_) | Err(ProcessStartClockError::MissingElapsed) => (QuarantinePermanent, GroupNonempty),
        Err(errorClock) => (OutsideProfile, GroupClockUnconfirmed(errorClock)),
    }
}

fn foptionaliReadRecordClaim(recordOperation: &JournalRecord) -> Option<i64> {
    let sClaim = recordOperation.foptionalsBorrowInFlightIso()?.flistBorrowCodepoints()
        .iter().map(|&iCodepoint| char::from_u32(iCodepoint)).collect::<Option<String>>()?;
    foptionaliReadClaimMicroseconds(&sClaim)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::journalJsonNumber::JournalIntegerDigitPolicy;
    use crate::journalJsonValue::fjsonDecodeJournalJsonValue;
    use std::os::unix::process::CommandExt;
    use std::process::Stdio;
    use tokio::process::Command;
    use tokio::time::timeout;
    use vaibify_domain::operationJournal::fjournalValidateDecodedJournal;

    fn frecordCreateHostRecord(sKind: &str, sState: &str, sFields: &str) -> JournalRecord {
        let sRecord = format!(r#"{{"sKind":"{sKind}","sState":"{sState}","sTarget":"fixture-target",
            "sPreparedIso":"2001-02-03T04:05:06+00:00"{sFields}}}"#);
        let sJournal = format!(r#"{{"iSchemaVersion":1,"dictOperations":{{"fixture-operation":{sRecord}}}}}"#);
        let jsonJournal = fjsonDecodeJournalJsonValue(
            sJournal.as_bytes(), JournalIntegerDigitPolicy::frecordCreate(4300).unwrap()).unwrap();
        fjournalValidateDecodedJournal(&jsonJournal).unwrap().flistBorrowOperations()[0].clone()
    }

    fn frecordCreateHostHolder(sKind: &str, sState: &str, iPid: i32, iGroup: i32, sClaim: &str) -> JournalRecord {
        let sFields = format!(r#","iHolderPid":{iPid},"iHolderProcessGroup":{iGroup},"sInFlightIso":"{sClaim}""#);
        frecordCreateHostRecord(sKind, sState, &sFields)
    }

    #[tokio::test]
    async fn fnKeepStoredNotesAndRefuseUnsupportedRecordsBeforeAnyProcessObservation() {
        use HostProcessDetail::*;
        use HostProcessVerdict::*;
        let recordPrepared = frecordCreateHostRecord("helper", "PREPARED", "");
        let (identityOperation, recordVerdict, recordDetail) = ftAssessHostProcess(&recordPrepared).await;
        assert!(std::ptr::eq(identityOperation, recordPrepared.fidentityBorrowOperation()));
        assert_eq!(recordVerdict, Settled);
        assert!(matches!(recordDetail, PreparedBeforeLaunch));

        let recordQuarantined = frecordCreateHostRecord("host-exec", "NEEDS_RECONCILIATION",
            r#","sNote":"stored \ud800 note","iHolderPid":18446744073709551616"#);
        assert!(matches!(ftAssessHostProcess(&recordQuarantined).await,
            (_, QuarantinePermanent, StoredQuarantine(Some(sNote)))
            if Some(&sNote) == recordQuarantined.foptionalsBorrowNote()));
        let recordTerminal = frecordCreateHostRecord("terminal", "PREPARED", "");
        assert!(matches!(ftAssessHostProcess(&recordTerminal).await, (_, OutsideProfile, UnsupportedKind)));
        for (sIdentity, bCancelled) in [
            ("", false), ("", true), (r#","iHolderPid":6"#, true),
            (r#","iHolderPid":0,"iHolderProcessGroup":6"#, false),
            (r#","iHolderPid":-1,"iHolderProcessGroup":6"#, true),
            (r#","iHolderPid":6,"iHolderProcessGroup":0"#, true),
            (r#","iHolderPid":6,"iHolderProcessGroup":-1"#, false),
        ] {
            let sFields = format!(r#"{sIdentity},"sInFlightIso":"2001-02-03T04:05:07+00:00""#);
            let sState = if bCancelled { "CANCEL_REQUESTED" } else { "IN_FLIGHT" };
            let recordUnusable = frecordCreateHostRecord("host-exec", sState, &sFields);
            let tAssessment = ftAssessHostProcess(&recordUnusable).await;
            if bCancelled {
                assert!(matches!(tAssessment, (_, QuarantinePermanent, CancellationCleanupUnproven)));
            } else {
                assert!(matches!(tAssessment, (_, QuarantinePermanent, MissingHolderIdentity)));
            }
        }
        let recordHuge = frecordCreateHostRecord("helper", "IN_FLIGHT",
            r#","iHolderPid":18446744073709551616,"iHolderProcessGroup":4,"sInFlightIso":"2001-02-03T04:05:07+00:00""#);
        assert!(matches!(ftAssessHostProcess(&recordHuge).await, (_, OutsideProfile, UnsupportedHolderPid)));
        let recordSpecialGroup = frecordCreateHostHolder("helper", "IN_FLIGHT", 1, 1, "2001-02-03T04:05:07+00:00");
        assert!(matches!(ftAssessHostProcess(&recordSpecialGroup).await, (_, OutsideProfile, UnsupportedProcessGroup)));
    }

    #[tokio::test]
    async fn fnAssessOwnedHostHoldersThroughGroupReissueCancellationAndMemberExit() {
        use HostProcessDetail::*;
        use HostProcessVerdict::*;
        const S_WAIT: &str = "import select\nselect.select([0], [], [], 20)\n";
        const S_FUTURE_CLAIM: &str = "2099-02-03T04:05:07+00:00";
        const S_OLD_CLAIM: &str = "2001-02-03T04:05:07.000001+00:00";
        const S_UNSUPPORTED_CLAIM: &str = "not an in-flight clock";
        let fprocessSpawnWaiting = |iGroup| {
            let mut processCommand = Command::new("python3");
            processCommand.args(["-I", "-B", "-c", S_WAIT]).stdin(Stdio::piped());
            processCommand.as_std_mut().process_group(iGroup);
            processCommand.spawn().unwrap()
        };
        let mut processLeader = fprocessSpawnWaiting(0);
        let iLeader = i32::try_from(processLeader.id().unwrap()).unwrap();
        let mut processMember = fprocessSpawnWaiting(iLeader);
        let iMember = i32::try_from(processMember.id().unwrap()).unwrap();
        super::super::processStartClock::fnWaitForFixtureElapsedSecond().await;
        let recordLive = frecordCreateHostHolder("helper", "IN_FLIGHT", iLeader, iLeader, S_FUTURE_CLAIM);
        let recordCancelled = frecordCreateHostHolder("host-exec", "CANCEL_REQUESTED", iMember, iLeader, S_FUTURE_CLAIM);
        let recordOlder = frecordCreateHostHolder("host-exec", "IN_FLIGHT", iMember, iLeader, S_OLD_CLAIM);
        let recordOlderCancelled = frecordCreateHostHolder("helper", "CANCEL_REQUESTED", iMember, iLeader, S_OLD_CLAIM);
        let recordUnsupportedTime = frecordCreateHostHolder("helper", "IN_FLIGHT", iMember, iLeader, S_UNSUPPORTED_CLAIM);
        let tInitial = (
            ftAssessHostProcess(&recordLive).await, ftAssessHostProcess(&recordCancelled).await,
            ftAssessHostProcess(&recordOlder).await, ftAssessHostProcess(&recordOlderCancelled).await,
            ftAssessHostProcess(&recordUnsupportedTime).await,
        );
        let resultLeaderWaiting = processLeader.try_wait();
        let resultMemberWaiting = processMember.try_wait();
        drop(processLeader.stdin.take());
        let resultLeaderExit = timeout(Duration::from_secs(4), processLeader.wait()).await;
        let tMemberOnly = (
            ftAssessHostProcess(&recordLive).await, ftAssessHostProcess(&recordCancelled).await,
            ftAssessHostProcess(&recordOlder).await,
        );
        drop(processMember.stdin.take());
        let resultMemberExit = timeout(Duration::from_secs(4), processMember.wait()).await;
        let tReaped = (
            ftAssessHostProcess(&recordLive).await, ftAssessHostProcess(&recordCancelled).await,
            ftAssessHostProcess(&recordUnsupportedTime).await,
        );

        assert_ne!(iLeader, iMember);
        assert!(matches!(resultLeaderWaiting, Ok(None)));
        assert!(matches!(resultMemberWaiting, Ok(None)));
        assert!(resultLeaderExit.unwrap().unwrap().success());
        assert!(resultMemberExit.unwrap().unwrap().success());
        assert!(matches!(tInitial.0, (_, Busy, HolderPresent(iPid)) if iPid == iLeader));
        assert!(matches!(tInitial.1, (_, Busy, HolderPresent(iPid)) if iPid == iMember));
        assert!(matches!(tInitial.2, (_, Settled, GroupNumberReissued)));
        assert!(matches!(tInitial.3, (_, QuarantinePermanent, CancellationCleanupUnproven)));
        assert!(matches!(tInitial.4, (_, OutsideProfile, UnsupportedClaimTime)));
        assert!(matches!(tMemberOnly.0, (_, QuarantinePermanent, GroupNonempty)));
        assert!(matches!(tMemberOnly.1, (_, Busy, HolderPresent(iPid)) if iPid == iMember));
        assert!(matches!(tMemberOnly.2, (_, QuarantinePermanent, GroupNonempty)));
        assert!(matches!(tReaped.0, (_, Settled, GroupEmpty)));
        assert!(matches!(tReaped.1, (_, QuarantinePermanent, CancellationCleanupUnproven)));
        assert!(matches!(tReaped.2, (_, Settled, GroupEmpty)));
    }
}
