//! The monitor's one-shot daemon query, for an already authorized Docker ID.
#![forbid(unsafe_code)]

use std::time::Duration;
use tokio::process::Command;
use vaibify_domain::pythonWhitespace::fbIsPythonWhitespace;
use crate::dockerContainerRead::fbIsLowercaseHexIdentifier;
use crate::resourceMonitor::StatisticsReadError;
use super::{OwnedChildCapture, OwnedChildReceipt, OwnedChildStopReason};

pub(crate) fn foptionaltPrepareDockerStatistics(sContainerId: &str) -> Option<(Command, Duration)> {
    if !fbIsLowercaseHexIdentifier(sContainerId, 64) { return None; }
    let mut processCommand = Command::new("docker");
    processCommand.args(["stats", "--no-stream", "--format", "{{json .}}", sContainerId]);
    Some((processCommand, Duration::from_secs(10)))
}

fn foptionalsReadCompleteText(recordCapture: &OwnedChildCapture) -> Option<&str> {
    if !recordCapture.bEofObserved || recordCapture.bCaptureLimited || recordCapture.bCounterOverflowed
        || recordCapture.iObservedBytes != recordCapture.baRetained.len() as u128
    {
        return None;
    }
    std::str::from_utf8(&recordCapture.baRetained).ok()
}

/// Interpret the caller's receipt for this query. None withholds a result.
/// The caller retains the owning handle and all cleanup obligations.
pub(crate) fn foptionalsReadDockerStatistics(
    recordReceipt: &OwnedChildReceipt<'_>,
) -> Option<Result<String, StatisticsReadError>> {
    if !recordReceipt.fbIsDirectChildSettled() || recordReceipt.bCleanupWaitExpired
        || recordReceipt.bCancelRequested || !recordReceipt.listIssues.is_empty()
    {
        return None;
    }
    if recordReceipt.optionalrecordStopReason == Some(OwnedChildStopReason::ExecutionDeadline) {
        return Some(Err(StatisticsReadError::Timeout));
    }
    if recordReceipt.optionalrecordStopReason.is_some() || recordReceipt.fbWasSignalled()
        || recordReceipt.bOutputAbandoned {
        return None;
    }
    let sStdout = foptionalsReadCompleteText(recordReceipt.recordStdout)?;
    let sStderr = foptionalsReadCompleteText(recordReceipt.recordStderr)?;
    if recordReceipt.optionalprocessExit?.success() {
        Some(Ok(sStdout.trim_matches(|sCharacter| fbIsPythonWhitespace(sCharacter as u32)).to_owned()))
    } else {
        Some(Err(StatisticsReadError::Rejected { sStderr: sStderr.to_owned() }))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use super::super::{OwnedChildCaptureLimits, OwnedChildLaunch, OwnedChildTiming, frecordSpawnOwnedChild};
    use tokio::time::Instant;

    #[test]
    fn fnPrepareOneStatisticsReadForTheExactContainer() {
        let sId = "be42".repeat(16);
        let (processQuery, recordTimeout) = foptionaltPrepareDockerStatistics(&sId).unwrap();
        assert_eq!(processQuery.as_std().get_program(), "docker");
        assert!(processQuery.as_std().get_args().eq(["stats", "--no-stream", "--format", "{{json .}}", &sId]));
        assert_eq!(recordTimeout, Duration::from_secs(10));
        for sOther in ["", "fixture-name", &sId[..63], &sId.to_uppercase(), &format!("{sId}0")] {
            assert!(foptionaltPrepareDockerStatistics(sOther).is_none());
        }
    }

    async fn frecordRunStatisticsFixture(sId: &str, iLimit: usize) -> OwnedChildLaunch {
        let (processQuery, recordTimeout) = foptionaltPrepareDockerStatistics(sId).unwrap();
        let mut processFixture = Command::new("python3");
        processFixture.args(["-I", "-B", "-c", r#"
import sys
assert sys.argv[1:5] == ["stats", "--no-stream", "--format", "{{json .}}"]
print('\x1c {"CPUPerc":"0%","MemPerc":"0%","MemUsage":"0B / 2GiB"} ')
if sys.argv[5] != "be42" * 16:
    print("No such container", file=sys.stderr)
    sys.exit(1)
"#]).args(processQuery.as_std().get_args());
        let mut recordLaunch = frecordSpawnOwnedChild(processFixture, Vec::new(), OwnedChildCaptureLimits {
            iMaximumInputBytes: 0, iMaximumStdoutBytes: iLimit, iMaximumStderrBytes: 128,
        }, OwnedChildTiming {
            optionalrecordExecutionDeadline: Some(Instant::now() + recordTimeout),
            recordTerminateGrace: Duration::from_millis(250), recordFinalWaitGrace: Duration::from_secs(1),
            recordPipeDrainGrace: Duration::from_secs(1),
        }).unwrap();
        let recordReceipt = recordLaunch.recordChild.frecordSupervise(&recordLaunch.identityChild).await.unwrap();
        assert!(recordReceipt.fbIsDirectChildSettled());
        recordLaunch
    }

    #[tokio::test]
    async fn fnReadStatisticsOnlyOnCompleteOutputAndConfirmedSuccess() {
        let sId = "be42".repeat(16);
        let recordGood = frecordRunStatisticsFixture(&sId, 128).await;
        let recordReceipt = recordGood.recordChild.frecordBorrowReceipt(&recordGood.identityChild).unwrap();
        assert!(matches!(foptionalsReadDockerStatistics(&recordReceipt), Some(Ok(sOutput))
            if sOutput == r#"{"CPUPerc":"0%","MemPerc":"0%","MemUsage":"0B / 2GiB"}"#));

        let recordFailed = frecordRunStatisticsFixture(&"dead".repeat(16), 128).await;
        let recordReceipt = recordFailed.recordChild.frecordBorrowReceipt(&recordFailed.identityChild).unwrap();
        assert!(matches!(foptionalsReadDockerStatistics(&recordReceipt),
            Some(Err(StatisticsReadError::Rejected { sStderr })) if sStderr == "No such container\n"));

        let recordShort = frecordRunStatisticsFixture(&sId, 8).await;
        let recordReceipt = recordShort.recordChild.frecordBorrowReceipt(&recordShort.identityChild).unwrap();
        assert!(recordReceipt.recordStdout.bCaptureLimited);
        assert!(foptionalsReadDockerStatistics(&recordReceipt).is_none());
    }

    #[tokio::test]
    async fn fnWithholdACompleteReadingWhenTheObservationIsUncertain() {
        let recordGood = frecordRunStatisticsFixture(&"be42".repeat(16), 128).await;
        let mut recordReceipt = recordGood.recordChild.frecordBorrowReceipt(&recordGood.identityChild).unwrap();
        recordReceipt.bWaitUncertain = true;
        assert!(foptionalsReadDockerStatistics(&recordReceipt).is_none());
        recordReceipt.bWaitUncertain = false;
        recordReceipt.bOutputAbandoned = true;
        assert!(foptionalsReadDockerStatistics(&recordReceipt).is_none());
        recordReceipt.bOutputAbandoned = false;
        recordReceipt.bCancelRequested = true;
        assert!(foptionalsReadDockerStatistics(&recordReceipt).is_none());
        recordReceipt.bCancelRequested = false;
        recordReceipt.optionalrecordStopReason = Some(OwnedChildStopReason::ExecutionDeadline);
        assert!(matches!(foptionalsReadDockerStatistics(&recordReceipt), Some(Err(StatisticsReadError::Timeout))));
        recordReceipt.bCleanupWaitExpired = true;
        assert!(foptionalsReadDockerStatistics(&recordReceipt).is_none());
    }

    #[test]
    fn fnWithholdIncompleteOrUndecodableTextFromEitherPipe() {
        let mut recordPipe = OwnedChildCapture::frecordCreate(16);
        recordPipe.fnRecordBytes(b"{}");
        assert_eq!(foptionalsReadCompleteText(&recordPipe), None);
        recordPipe.bEofObserved = true;
        assert_eq!(foptionalsReadCompleteText(&recordPipe), Some("{}"));
        recordPipe.bCounterOverflowed = true;
        assert_eq!(foptionalsReadCompleteText(&recordPipe), None);
        recordPipe.bCounterOverflowed = false;
        recordPipe.bCaptureLimited = true;
        assert_eq!(foptionalsReadCompleteText(&recordPipe), None);
        recordPipe.bCaptureLimited = false;
        recordPipe.iObservedBytes = 4;
        assert_eq!(foptionalsReadCompleteText(&recordPipe), None);
        recordPipe.iObservedBytes = 2;
        recordPipe.fnRecordBytes(b"\xff");
        assert_eq!(foptionalsReadCompleteText(&recordPipe), None);
    }
}
