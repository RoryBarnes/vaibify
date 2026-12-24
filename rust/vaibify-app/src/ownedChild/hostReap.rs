//! Sole wait for a fresh standard-library host child on a blocking worker.
//! A Tokio child already has a collector and must never enter this path.
#![deny(unsafe_code)]

use std::io;
use std::os::unix::process::ExitStatusExt;
use std::process::{Child, ExitStatus};
use std::time::{Duration, Instant};

/// The host launch owner transfers the pipes before waiting. Only the
/// direct child and descendants it already collected contribute CPU time.
#[must_use]
pub(super) struct HostChildWait {
    optionalprocessChild: Option<Child>,
}

impl HostChildWait {
    /// A timeout leaves the child with this owner and supplies no CPU
    /// reading. Check for a completed exit before checking the deadline.
    pub(super) fn foptionaltAwaitExit(&mut self, optionalrecordTimeout: Option<Duration>)
        -> io::Result<Option<(ExitStatus, f64)>>
    {
        let Some(recordTimeout) = optionalrecordTimeout else { return self.foptionaltReadExit(true); };
        let recordStart = Instant::now();
        loop {
            let optionaltExit = self.foptionaltReadExit(false)?;
            if optionaltExit.is_some() || recordStart.elapsed() >= recordTimeout { return Ok(optionaltExit); }
            std::thread::sleep(Duration::from_millis(super::F_OWNED_CHILD_REAP_POLL_MILLISECONDS));
        }
    }

    fn foptionaltReadExit(&mut self, bBlocking: bool) -> io::Result<Option<(ExitStatus, f64)>> {
        let processChild = self.optionalprocessChild.as_ref()
            .ok_or_else(|| io::Error::other("Host child wait already consumed"))?;
        if processChild.stdin.is_some() || processChild.stdout.is_some() || processChild.stderr.is_some() {
            return Err(io::Error::other("Transfer the host command pipes before waiting"));
        }
        let resultWait = foptionaltWaitForUsage(processChild, bBlocking);
        if matches!(resultWait, Ok(Some(_)))
            || matches!(&resultWait, Err(errorWait) if errorWait.raw_os_error() == Some(libc::ECHILD))
        {
            self.optionalprocessChild = None;
        }
        resultWait
    }
}

fn fdReadCpuSeconds(iSeconds: i64, iMicroseconds: i64) -> f64 {
    iSeconds as f64 + iMicroseconds as f64 / 1_000_000.0
}

#[allow(unsafe_code)]
fn foptionaltWaitForUsage(processChild: &Child, bBlocking: bool) -> io::Result<Option<(ExitStatus, f64)>> {
    let iPid = libc::pid_t::try_from(processChild.id()).ok().filter(|&iValue| iValue > 0)
        .ok_or_else(|| io::Error::other("Invalid host child identity"))?;
    let iOptions = if bBlocking { 0 } else { libc::WNOHANG };
    let mut iStatus = 0;
    let mut recordUsage = std::mem::MaybeUninit::<libc::rusage>::zeroed();
    loop {
        // SAFETY: Both result buffers are live, aligned and disjoint. The
        // call waits for this owned child only. No pointer is retained.
        let iObserved = unsafe { libc::wait4(iPid, &mut iStatus, iOptions, recordUsage.as_mut_ptr()) };
        if iObserved == 0 { return Ok(None); }
        if iObserved == iPid { break; }
        let errorWait = io::Error::last_os_error();
        if errorWait.kind() != io::ErrorKind::Interrupted { return Err(errorWait); }
    }
    if !libc::WIFEXITED(iStatus) && !libc::WIFSIGNALED(iStatus) {
        return Err(io::Error::other("Host child has no final exit status"));
    }
    // SAFETY: wait4 returned this child's PID and filled its resource usage.
    let recordUsage = unsafe { recordUsage.assume_init() };
    let dUser = fdReadCpuSeconds(i64::from(recordUsage.ru_utime.tv_sec), i64::from(recordUsage.ru_utime.tv_usec));
    let dSystem = fdReadCpuSeconds(i64::from(recordUsage.ru_stime.tv_sec), i64::from(recordUsage.ru_stime.tv_usec));
    Ok(Some((ExitStatus::from_raw(iStatus), dUser + dSystem)))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::process::{Command, Stdio};

    fn frecordStartFixture(sProgram: &str) -> HostChildWait {
        let processChild = Command::new("/bin/sh").args(["-c", sProgram])
            .stdin(Stdio::piped()).stdout(Stdio::null()).stderr(Stdio::null()).spawn().unwrap();
        HostChildWait { optionalprocessChild: Some(processChild) }
    }

    #[test]
    fn fnKeepAPendingWaitAndConsumeExactlyOneStatus() {
        let mut recordWait = frecordStartFixture("read line || exit 17");
        let errorPipes = recordWait.foptionaltAwaitExit(Some(Duration::ZERO)).unwrap_err();
        assert!(errorPipes.to_string().contains("pipes"));
        let fileInput = recordWait.optionalprocessChild.as_mut().unwrap().stdin.take().unwrap();
        let recordStart = Instant::now();
        let recordTimeout = Duration::from_millis(10);
        assert!(recordWait.foptionaltAwaitExit(Some(recordTimeout)).unwrap().is_none());
        assert!(recordStart.elapsed() >= recordTimeout);
        drop(fileInput);
        let (processExit, dSeconds) = recordWait.foptionaltAwaitExit(None).unwrap().unwrap();
        assert_eq!(processExit.code(), Some(17));
        assert!(dSeconds.is_finite() && dSeconds >= 0.0);
        assert!(recordWait.optionalprocessChild.is_none());
        assert!(recordWait.foptionaltReadExit(false).unwrap_err().to_string().contains("consumed"));
    }

    #[test]
    fn fnMeasureOnlyTheSelectedChildOnceBothHaveStarted() {
        let mut recordFirst = frecordStartFixture("read line || exit 137");
        let fileFirst = recordFirst.optionalprocessChild.as_mut().unwrap().stdin.take().unwrap();
        let mut recordSecond = frecordStartFixture("i=0; while [ $i -lt 100000 ]; do i=$((i+1)); done; exit 23");
        drop(recordSecond.optionalprocessChild.as_mut().unwrap().stdin.take());
        let (processSecond, dCpu) = recordSecond.foptionaltReadExit(true).unwrap().unwrap();
        assert_eq!(processSecond.code(), Some(23));
        assert!(dCpu.is_finite() && dCpu > 0.0);
        assert!(recordFirst.foptionaltReadExit(false).unwrap().is_none());
        drop(fileFirst);
        let (processFirst, _) = recordFirst.foptionaltReadExit(true).unwrap().unwrap();
        assert_eq!(processFirst.code(), Some(137));
        assert_eq!(processFirst.signal(), None);
    }

    #[test]
    fn fnReapAnExitedChildWithoutBlocking() {
        let mut recordWait = frecordStartFixture("exit 0");
        drop(recordWait.optionalprocessChild.as_mut().unwrap().stdin.take());
        let (processExit, _) = recordWait.foptionaltAwaitExit(Some(Duration::from_secs(5))).unwrap().unwrap();
        assert!(processExit.success());
        assert!(recordWait.optionalprocessChild.is_none());
    }

    #[test]
    fn fnConvertEachUsageAtMicrosecondPrecision() {
        assert_eq!(fdReadCpuSeconds(0, 0), 0.0);
        assert_eq!(fdReadCpuSeconds(0, 1), 0.000_001);
        assert_eq!(fdReadCpuSeconds(7, 375_000), 7.375);
    }
}
