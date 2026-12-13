//! The actual opt-in executable owns argv, stdout, stderr and exit status.
#![forbid(unsafe_code)]

use std::process::{Child, Command, Stdio};
use std::thread;
use std::time::Duration;

fn fbWaitForCandidate(processCandidate: &mut Child, iAttempts: usize) -> bool {
    for _ in 0..iAttempts {
        if processCandidate.try_wait().expect("candidate status").is_some() {
            return true;
        }
        thread::sleep(Duration::from_millis(5));
    }
    false
}

fn ftRunCandidate(saArguments: &[&str]) -> (Option<i32>, Vec<u8>, Vec<u8>) {
    let mut processCandidate = Command::new(env!("CARGO_BIN_EXE_vaibify-native-candidate"))
        .args(saArguments).stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::piped())
        .spawn().expect("the real candidate must start");
    if !fbWaitForCandidate(&mut processCandidate, 2000) {
        let resultKill = processCandidate.kill();
        let bSettled = fbWaitForCandidate(&mut processCandidate, 1000);
        assert!(resultKill.is_ok() && bSettled, "timed-out candidate cleanup is uncertain");
        panic!("the pure candidate exceeded its bounded CLI-test wait");
    }
    let resultOutput = processCandidate.wait_with_output();
    assert!(resultOutput.is_ok(), "candidate pipes must reach EOF");
    (resultOutput.as_ref().expect("candidate status").status.code(),
        resultOutput.as_ref().expect("candidate stdout").stdout.clone(),
        resultOutput.as_ref().expect("candidate stderr").stderr.clone())
}

#[test]
fn fnDescribeANameThroughTheActualExecutable() {
    assert_eq!(ftRunCandidate(&["step-name", "  ab cDef  "]),
        (Some(0), b"ab cDef\nAbCDef\n".to_vec(), Vec::new()));
    assert_eq!(ftRunCandidate(&["step-name", "\u{1c}a\u{1f}"]),
        (Some(0), b"a\nA\n".to_vec(), Vec::new()));
}

#[test]
fn fnRefuseAnInvalidNameThroughTheActualExecutable() {
    assert_eq!(ftRunCandidate(&["step-name", "---"]),
        (Some(64), Vec::new(), b"Step names need at least one letter or digit\n".to_vec()));
    assert_eq!(ftRunCandidate(&["step-name"]),
        (Some(64), Vec::new(), b"usage: vaibify-native-candidate step-name <name>\n".to_vec()));
}

#[test]
fn fnPreserveTheExistingLabelsAndUnknownRoute() {
    assert_eq!(ftRunCandidate(&["step-labels", "A", "I", "A"]),
        (Some(0), b"A01 I01 A02\n".to_vec(), Vec::new()));
    assert_eq!(ftRunCandidate(&["unknown"]),
        (Some(64), Vec::new(), b"usage: vaibify-native-candidate step-labels [A|I ...]\n".to_vec()));
}
