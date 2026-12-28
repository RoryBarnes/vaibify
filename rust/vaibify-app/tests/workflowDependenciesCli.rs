//! Exercise the real Cargo-only candidate with owned regular-file capture.
#![forbid(unsafe_code)]

use std::io::{Read, Write};
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt};
use std::path::Path;
use std::process::{Child, Command, Stdio};
use std::thread;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

const I_CAPTURE_LIMIT: u64 = 131072;

fn fiReadCaptureLength(pathCapture: &Path) -> std::io::Result<u64> {
    Ok(std::fs::metadata(pathCapture)?.len())
}

fn foptionaliWaitForCandidate(processCandidate: &mut Child,
    pathOutput: &Path, pathError: &Path, iAttempts: usize,
    iReapAttempts: usize) -> Result<Option<i32>, String> {
    let iProcessId = processCandidate.id();
    let mut sFailure = String::from("the pure candidate exceeded its bounded CLI-test wait");
    for _ in 0..iAttempts {
        match processCandidate.try_wait() {
            Ok(Some(processStatus)) => return Ok(processStatus.code()),
            Ok(None) => {},
            Err(errorWait) => { sFailure = format!("candidate status failed: {errorWait}"); break; },
        }
        let resultLengths = fiReadCaptureLength(pathOutput).and_then(|iOutput|
            fiReadCaptureLength(pathError).map(|iError| (iOutput, iError)));
        match resultLengths {
            Ok((iOutput, iError)) if iOutput <= I_CAPTURE_LIMIT && iError <= I_CAPTURE_LIMIT => {},
            Ok(_) => { sFailure = String::from("candidate capture exceeded its bound"); break; },
            Err(errorRead) => { sFailure = format!("candidate capture status failed: {errorRead}"); break; },
        }
        thread::sleep(Duration::from_millis(5));
    }
    let resultKill = processCandidate.kill();
    for _ in 0..iReapAttempts {
        match processCandidate.try_wait() {
            Ok(Some(processStatus)) => return Err(format!(
                "{sFailure}; PID={iProcessId}; kill={resultKill:?}; direct-child reap=observed ({processStatus:?})")),
            Ok(None) => thread::sleep(Duration::from_millis(5)),
            Err(errorReap) => return Err(format!(
                "{sFailure}; PID={iProcessId}; kill={resultKill:?}; direct-child reap=UNKNOWN ({errorReap})")),
        }
    }
    Err(format!("{sFailure}; PID={iProcessId}; kill={resultKill:?}; direct-child reap=UNKNOWN (poll deadline)"))
}

fn fbaReadCapture(pathCapture: &Path) -> std::io::Result<Vec<u8>> {
    let mut baBytes = Vec::new();
    std::fs::File::open(pathCapture)?.take(I_CAPTURE_LIMIT + 1).read_to_end(&mut baBytes)?;
    if baBytes.len() as u64 > I_CAPTURE_LIMIT {
        return Err(std::io::Error::new(std::io::ErrorKind::InvalidData, "candidate capture exceeds bound"));
    }
    Ok(baBytes)
}

fn ftRunCandidateWithIo(saArguments: &[&str], baInput: &[u8], bDirectoryInput: bool,
    bClosedOutput: bool) -> (Option<i32>, Vec<u8>, Vec<u8>) {
    let iNonce = SystemTime::now().duration_since(UNIX_EPOCH).expect("test clock").as_nanos();
    let pathCapture = std::env::temp_dir().join(format!("vaibify-workflow-cli-{}-{iNonce}", std::process::id()));
    std::fs::DirBuilder::new().mode(0o700).create(&pathCapture).expect("exclusive private capture directory");
    let pathInput = pathCapture.join("stdin");
    let pathOutput = pathCapture.join("stdout");
    let pathError = pathCapture.join("stderr");
    let mut fileInput = std::fs::OpenOptions::new().write(true).create_new(true).mode(0o600)
        .open(&pathInput).expect("exclusive input");
    fileInput.write_all(baInput).expect("regular input write before child start");
    fileInput.flush().expect("regular input flush before child start");
    drop(fileInput);
    let fileInput = std::fs::File::open(if bDirectoryInput { &pathCapture } else { &pathInput })
        .expect("owned regular input or deliberate directory input");
    let fileOutput = std::fs::OpenOptions::new().write(true).create_new(true).mode(0o600)
        .open(&pathOutput).expect("exclusive output");
    let fileError = std::fs::OpenOptions::new().write(true).create_new(true).mode(0o600)
        .open(&pathError).expect("exclusive stderr");
    let mut processCandidate = Command::new(env!("CARGO_BIN_EXE_vaibify-native-candidate"))
        .args(saArguments).stdin(Stdio::from(fileInput))
        .stdout(if bClosedOutput { Stdio::piped() } else { Stdio::from(fileOutput) })
        .stderr(Stdio::from(fileError)).spawn().expect("the real candidate starts");
    if bClosedOutput { drop(processCandidate.stdout.take()); }
    let resultStatus = foptionaliWaitForCandidate(&mut processCandidate, &pathOutput, &pathError, 2000, 1000);
    let optionaliStatus = resultStatus.unwrap_or_else(|sError| panic!("{sError}; retained capture: {}", pathCapture.display()));
    let baOutput = fbaReadCapture(&pathOutput).unwrap_or_else(|errorRead|
        panic!("stdout capture read failed: {errorRead}; retained capture: {}", pathCapture.display()));
    let baError = fbaReadCapture(&pathError).unwrap_or_else(|errorRead|
        panic!("stderr capture read failed: {errorRead}; retained capture: {}", pathCapture.display()));
    for pathFile in [&pathInput, &pathOutput, &pathError] {
        std::fs::remove_file(pathFile).expect("remove one owned capture file");
    }
    std::fs::remove_dir(&pathCapture).expect("remove empty owned capture directory");
    (optionaliStatus, baOutput, baError)
}

fn ftRunCandidate(saArguments: &[&str], baInput: &[u8]) -> (Option<i32>, Vec<u8>, Vec<u8>) {
    ftRunCandidateWithIo(saArguments, baInput, false, false)
}

#[test]
fn fnPlanAWorkflowThroughTheRealExecutable() {
    let baInput = br#"{"listSteps":[{"sStepId":"source"},{"saCommands":["{step:source.result}"]}]}"#;
    assert_eq!(ftRunCandidate(&["workflow-dependencies"], baInput), (Some(0),
        b"{\"iStepCount\":2,\"listEdges\":[[0,1]],\"listReverseOrder\":[1,0],\"sOrderPolicy\":\"ascending-adjacency-kahn-fifo-reversed\"}\n".to_vec(),
        Vec::new()));
}

#[test]
fn fnRefuseMalformedAndOutOfDomainStdin() {
    assert_eq!(ftRunCandidate(&["workflow-dependencies"], b"!"), (Some(65), Vec::new(),
        b"workflow input must be one valid JSON value\n".to_vec()));
    assert_eq!(ftRunCandidate(&["workflow-dependencies"], &[0xff]), (Some(65), Vec::new(),
        b"workflow input must be valid UTF8\n".to_vec()));
    assert_eq!(ftRunCandidate(&["workflow-dependencies"], br#"{"listSteps":[{"saCommands":["{Step0.x}"]}]}"#),
        (Some(65), Vec::new(), b"positional reference must name an existing positive step\n".to_vec()));
}

#[test]
fn fnExerciseTheExactStdinLimitAndPreserveExistingCommands() {
    let mut baInput = br#"{"listSteps":[]}"#.to_vec();
    baInput.resize(65536, b' ');
    assert_eq!(ftRunCandidate(&["workflow-dependencies"], &baInput).0, Some(0));
    baInput.push(b' ');
    assert_eq!(ftRunCandidate(&["workflow-dependencies"], &baInput), (Some(65), Vec::new(),
        b"workflow input exceeds the candidate 65536-byte limit\n".to_vec()));
    assert_eq!(ftRunCandidate(&["step-labels", "A", "I", "A"], b""),
        (Some(0), b"A01 I01 A02\n".to_vec(), Vec::new()));
    assert_eq!(ftRunCandidate(&["step-name", "  ab cDef  "], b""),
        (Some(0), b"ab cDef\nAbCDef\n".to_vec(), Vec::new()));
    assert_eq!(ftRunCandidate(&["workflow-dependencies", "extra"], b"").0, Some(64));
}

#[test]
fn fnReportReadAndOutputErrorsAsIoFailures() {
    assert_eq!(ftRunCandidateWithIo(&["workflow-dependencies"], b"", true, false),
        (Some(74), Vec::new(), b"could not read workflow JSON from stdin\n".to_vec()));
    assert_eq!(ftRunCandidateWithIo(&["workflow-dependencies"], br#"{"listSteps":[]}"#, false, true).0,
        Some(74));
}

#[test]
fn fnCaptureTheIndependentLargeValidRelationWithoutPipeCapacityAssumptions() {
    let sReferences = (129..193).map(|iIndex| format!("{{Step{iIndex}.x}}"))
        .collect::<Vec<_>>().join(" ");
    let sSteps = (0..256).map(|iIndex| if iIndex < 192 { String::from("{}") }
        else { format!("{{\"saCommands\":[\"{sReferences}\"]}}") }).collect::<Vec<_>>().join(",");
    let sInput = format!("{{\"listSteps\":[{sSteps}]}}\n");
    let sEdges = (128..192).flat_map(|iSource| (192..256).map(move |iTarget|
        format!("[{iSource},{iTarget}]"))).collect::<Vec<_>>().join(",");
    let sOrder = (0..256).rev().map(|iIndex| iIndex.to_string()).collect::<Vec<_>>().join(",");
    let sExpected = format!("{{\"iStepCount\":256,\"listEdges\":[{sEdges}],\"listReverseOrder\":[{sOrder}],\"sOrderPolicy\":\"ascending-adjacency-kahn-fifo-reversed\"}}\n");
    assert_eq!(sInput.len(), 50960);
    assert_eq!(sExpected.len(), 41984);
    assert_eq!(ftRunCandidate(&["workflow-dependencies"], sInput.as_bytes()),
        (Some(0), sExpected.into_bytes(), Vec::new()));
}


#[test]
fn fnBoundTheTimeoutAndObserveDirectReapWithAnOpenInputPipe() {
    let iNonce = SystemTime::now().duration_since(UNIX_EPOCH).expect("test clock").as_nanos();
    let pathCapture = std::env::temp_dir().join(format!("vaibify-workflow-timeout-{}-{iNonce}", std::process::id()));
    std::fs::DirBuilder::new().mode(0o700).create(&pathCapture).expect("exclusive timeout capture directory");
    let pathOutput = pathCapture.join("stdout");
    let pathError = pathCapture.join("stderr");
    let fileOutput = std::fs::OpenOptions::new().write(true).create_new(true).mode(0o600)
        .open(&pathOutput).expect("exclusive timeout output");
    let fileError = std::fs::OpenOptions::new().write(true).create_new(true).mode(0o600)
        .open(&pathError).expect("exclusive timeout stderr");
    let mut processCandidate = Command::new(env!("CARGO_BIN_EXE_vaibify-native-candidate"))
        .arg("workflow-dependencies").stdin(Stdio::piped())
        .stdout(Stdio::from(fileOutput)).stderr(Stdio::from(fileError))
        .spawn().expect("the real candidate starts with an intentionally open input pipe");
    let resultTimeout = foptionaliWaitForCandidate(&mut processCandidate, &pathOutput, &pathError, 2, 1000);
    drop(processCandidate.stdin.take());
    let sFailure = match resultTimeout {
        Err(sFailure) => sFailure,
        Ok(optionaliStatus) => panic!("open-input candidate exited {optionaliStatus:?}; retained capture: {}", pathCapture.display()),
    };
    assert!(sFailure.contains("exceeded its bounded CLI-test wait")
        && sFailure.contains("direct-child reap=observed"), "{sFailure}; retained capture: {}", pathCapture.display());
    for pathFile in [&pathOutput, &pathError] {
        std::fs::remove_file(pathFile).expect("remove one owned timeout capture file");
    }
    std::fs::remove_dir(&pathCapture).expect("remove empty owned timeout capture directory");
}
