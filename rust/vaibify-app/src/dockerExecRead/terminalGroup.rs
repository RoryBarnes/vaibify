//! Fixed Linux process-group count script and its canonical reply profile.
#![forbid(unsafe_code)]

use vaibify_domain::operationJournal::JournalInteger;

const S_COUNT_SCRIPT: &str = r#"iCount=0
for sStatPath in /proc/[0-9]*/stat; do
  sStatContent=$(cat "$sStatPath" 2>/dev/null) || continue
  sStatTail="${sStatContent##*) }"
  set -- $sStatTail
  [ "$3" = "IGROUPTARGET" ] || [ "$4" = "IGROUPTARGET" ] || continue
  [ "$1" = "Z" ] && continue
  iMemberPid="${sStatPath#/proc/}"
  iMemberPid="${iMemberPid%/stat}"
  [ "$iMemberPid" = "$$" ] && continue
  iCount=$((iCount+1))
  :
done
printf 'iMembers=%s\n' "$iCount"
"#;

pub(crate) fn foptionalsBuildTerminalGroupCountScript(iProcessGroup: &JournalInteger) -> Option<String> {
    let sGroup = iProcessGroup.fsBorrowCanonicalDecimal();
    if sGroup == "0" || sGroup.starts_with('-') {
        return None;
    }
    Some(S_COUNT_SCRIPT.replace("IGROUPTARGET", sGroup))
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum TerminalGroupCountRefusal {
    ExitUnavailable,
    NonzeroExit { iExitCode: i64 },
    OutOfProfile,
    CountOverflow,
}

/// Interpret only the fixed script's one canonical line and a confirmed zero exit.
pub(crate) fn fiReadTerminalGroupCount(
    optionaliExitCode: Option<i64>, baOutput: &[u8],
) -> Result<u64, TerminalGroupCountRefusal> {
    match optionaliExitCode {
        None => return Err(TerminalGroupCountRefusal::ExitUnavailable),
        Some(0) => {}
        Some(iExitCode) => return Err(TerminalGroupCountRefusal::NonzeroExit { iExitCode }),
    }
    let baCount = baOutput.strip_prefix(b"iMembers=").and_then(|baLine| baLine.strip_suffix(b"\n"))
        .ok_or(TerminalGroupCountRefusal::OutOfProfile)?;
    if baCount.is_empty() || (baCount.len() > 1 && baCount[0] == b'0')
        || !baCount.iter().all(u8::is_ascii_digit)
    {
        return Err(TerminalGroupCountRefusal::OutOfProfile);
    }
    let sCount = std::str::from_utf8(baCount).map_err(|_| TerminalGroupCountRefusal::OutOfProfile)?;
    sCount.parse().map_err(|_| TerminalGroupCountRefusal::CountOverflow)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnBuildTheExactReadOnlyScriptAndKeepAllPositiveGroupDigits() {
        let iProcessGroup = JournalInteger::fiCreateFromDecimal("4294967311").unwrap();
        let sScript = foptionalsBuildTerminalGroupCountScript(&iProcessGroup).unwrap();
        assert_eq!(sScript, r#"iCount=0
for sStatPath in /proc/[0-9]*/stat; do
  sStatContent=$(cat "$sStatPath" 2>/dev/null) || continue
  sStatTail="${sStatContent##*) }"
  set -- $sStatTail
  [ "$3" = "4294967311" ] || [ "$4" = "4294967311" ] || continue
  [ "$1" = "Z" ] && continue
  iMemberPid="${sStatPath#/proc/}"
  iMemberPid="${iMemberPid%/stat}"
  [ "$iMemberPid" = "$$" ] && continue
  iCount=$((iCount+1))
  :
done
printf 'iMembers=%s\n' "$iCount"
"#);
        let sHuge = "1234567890".repeat(30);
        let iHuge = JournalInteger::fiCreateFromDecimal(&sHuge).unwrap();
        let sHugeScript = foptionalsBuildTerminalGroupCountScript(&iHuge).unwrap();
        assert_eq!(sHugeScript.matches(sHuge.as_str()).count(), 2);
        for sNonpositive in ["-1", "0", "-0"] {
            let iNonpositive = JournalInteger::fiCreateFromDecimal(sNonpositive).unwrap();
            assert!(foptionalsBuildTerminalGroupCountScript(&iNonpositive).is_none());
        }
    }

    #[test]
    fn fnReadOnlyCanonicalCountsOnConfirmedSuccess() {
        assert_eq!(fiReadTerminalGroupCount(Some(0), b"iMembers=0\n"), Ok(0));
        assert_eq!(fiReadTerminalGroupCount(Some(0), b"iMembers=18446744073709551615\n"), Ok(u64::MAX));
        assert_eq!(fiReadTerminalGroupCount(Some(0), b"iMembers=18446744073709551616\n"),
            Err(TerminalGroupCountRefusal::CountOverflow));
        assert_eq!(fiReadTerminalGroupCount(None, b"iMembers=0\n"), Err(TerminalGroupCountRefusal::ExitUnavailable));
        assert_eq!(fiReadTerminalGroupCount(Some(1), b"iMembers=0\n"),
            Err(TerminalGroupCountRefusal::NonzeroExit { iExitCode: 1 }));
        for baInvalid in [b"".as_slice(), b"iMembers=0", b"iMembers=\n", b"iMembers=00\n",
            b"iMembers=-1\n", b"iMembers=+1\n", b"iMembers=0 \n", b"iMembers=0\r\n", b"iMembers=\xff\n",
            b"warning\niMembers=0\n", b"iMembers=0\niMembers=1\n"]
        {
            assert_eq!(fiReadTerminalGroupCount(Some(0), baInvalid), Err(TerminalGroupCountRefusal::OutOfProfile));
        }
    }

    #[cfg(target_os = "linux")]
    async fn foptionaliObserveLinuxFixtureGroup(iGroup: u32) -> Option<u64> {
        use crate::ownedChild::{frecordSpawnOwnedChild, OwnedChildCaptureLimits, OwnedChildTiming};
        use std::time::Duration;
        use tokio::process::Command;
        use tokio::time::Instant;

        let iGroup = JournalInteger::fiCreateFromDecimal(&iGroup.to_string()).ok()?;
        let sScript = foptionalsBuildTerminalGroupCountScript(&iGroup)?;
        let mut processCommand = Command::new("/bin/sh");
        processCommand.args(["-c", sScript.as_str()]);
        let mut recordLaunch = frecordSpawnOwnedChild(processCommand, Vec::new(),
            OwnedChildCaptureLimits { iMaximumInputBytes: 0, iMaximumStdoutBytes: 256, iMaximumStderrBytes: 256 },
            OwnedChildTiming { optionalrecordExecutionDeadline: Some(Instant::now() + Duration::from_secs(4)),
                recordTerminateGrace: Duration::from_millis(250), recordFinalWaitGrace: Duration::from_secs(1),
                recordPipeDrainGrace: Duration::from_secs(1) }).ok()?;
        let recordReceipt = recordLaunch.recordChild.frecordSupervise(&recordLaunch.identityChild).await.ok()?;
        if recordReceipt.bWaitUncertain || recordReceipt.bOutputAbandoned || !recordReceipt.listIssues.is_empty()
            || recordReceipt.recordStdout.bCaptureLimited || !recordReceipt.recordStdout.bEofObserved
            || !recordReceipt.recordStderr.baRetained.is_empty() || !recordReceipt.recordStderr.bEofObserved
        {
            return None;
        }
        let optionaliExitCode = recordReceipt.optionalprocessExit.and_then(|processExit| processExit.code()).map(i64::from);
        fiReadTerminalGroupCount(optionaliExitCode, &recordReceipt.recordStdout.baRetained).ok()
    }

    #[cfg(target_os = "linux")]
    #[tokio::test]
    async fn fnCountOnlyTheDisposableLinuxGroup() {
        use std::{process::Stdio, time::Duration};
        use tokio::io::{AsyncBufReadExt, BufReader};
        use tokio::process::Command;
        use tokio::time::timeout;

        const S_FIXTURE: &str = r#"
import os
import select
os.setsid()
ready_read, ready_write = os.pipe()
job = os.fork()
if job == 0:
    os.close(ready_read)
    os.setpgid(0, 0)
    os.write(ready_write, b"R")
    os.close(ready_write)
    select.select([0], [], [], 10)
    os._exit(0)
os.close(ready_write)
try:
    if not select.select([ready_read], [], [], 2)[0] or os.read(ready_read, 1) != b"R":
        raise RuntimeError("job group did not start")
    assert os.getpgid(job) == job and os.getsid(job) == os.getpid()
    print(os.getpgrp(), flush=True)
    select.select([0], [], [], 12)
finally:
    os.close(ready_read)
    os.waitpid(job, 0)
"#;
        let mut processFixture = Command::new("python3").args(["-I", "-B", "-c", S_FIXTURE])
            .stdin(Stdio::piped()).stdout(Stdio::piped()).spawn().unwrap();
        let optionaliFixturePid = processFixture.id();
        let mut iterOutput = BufReader::new(processFixture.stdout.take().unwrap());
        let mut sGroup = String::new();
        let resultReady = timeout(Duration::from_secs(3), iterOutput.read_line(&mut sGroup)).await;
        let optionaliGroup = sGroup.strip_suffix('\n').and_then(|sGroup| sGroup.parse::<u32>().ok());
        let optionaliOwnedGroup = optionaliGroup.filter(|&iGroup| Some(iGroup) == optionaliFixturePid);
        let optionaliCount = match optionaliOwnedGroup {
            Some(iGroup) => foptionaliObserveLinuxFixtureGroup(iGroup).await,
            None => None,
        };
        drop(processFixture.stdin.take());
        let resultFixtureExit = timeout(Duration::from_secs(4), processFixture.wait()).await;
        let optionaliCountAfterExit = match (optionaliOwnedGroup, &resultFixtureExit) {
            (Some(iGroup), Ok(Ok(processExit))) if processExit.success() => foptionaliObserveLinuxFixtureGroup(iGroup).await,
            _ => None,
        };

        assert!(matches!(resultReady, Ok(Ok(1..))));
        assert!(optionaliGroup.is_some());
        assert_eq!(optionaliGroup, optionaliFixturePid);
        assert_eq!(optionaliCount, Some(2));
        assert!(resultFixtureExit.unwrap().unwrap().success());
        assert_eq!(optionaliCountAfterExit, Some(0));
    }
}
