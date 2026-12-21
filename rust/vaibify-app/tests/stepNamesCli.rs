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

fn fbaProbeHeadlessBootstrap(iPort: u16) -> std::io::Result<Vec<u8>> {
    use std::io::{Read, Write};
    let mut recordSocket = std::net::TcpStream::connect_timeout(
        &std::net::SocketAddr::from(([127, 0, 0, 1], iPort)), Duration::from_secs(10))?;
    recordSocket.set_read_timeout(Some(Duration::from_secs(10)))?;
    recordSocket.set_write_timeout(Some(Duration::from_secs(10)))?;
    let baBody = b"{\"sCapability\":\"not-issued-by-this-process\"}";
    let sHeaders = format!("POST /api/bootstrap HTTP/1.1\r\nHost: 127.0.0.1:{iPort}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n", baBody.len());
    recordSocket.write_all(sHeaders.as_bytes())?;
    recordSocket.write_all(baBody)?;
    let mut baReply = Vec::new();
    recordSocket.take(65537).read_to_end(&mut baReply)?;
    if baReply.len() > 65536 { return Err(std::io::Error::other("headless reply exceeded test capture")); }
    Ok(baReply)
}

#[test]
fn fnRunTheActualHeadlessCandidateAndSettleItsOwnedChildBeforeAssertions() {
    use std::io::Read;
    let mut processCandidate = Command::new(env!("CARGO_BIN_EXE_vaibify-native-candidate"))
        .args(["bootstrap-server", "--port", "0", "--integer-digit-limit", "0", "--no-browser"])
        .stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::piped())
        .spawn().expect("the real headless candidate must start");
    let mut fileOutput = processCandidate.stdout.take().expect("owned stdout pipe");
    let (recordSend, recordRead) = std::sync::mpsc::channel();
    let taskOutput = thread::spawn(move || {
        let resultLine = (|| -> std::io::Result<Vec<u8>> {
            let mut baLine = Vec::new();
            while baLine.len() < 4097 {
                let mut baByte = [0u8; 1];
                if fileOutput.read(&mut baByte)? == 0 { break; }
                baLine.push(baByte[0]);
                if baByte[0] == b'\n' { break; }
            }
            Ok(baLine)
        })();
        let _ = recordSend.send(resultLine);
        fileOutput
    });
    let resultLine = recordRead.recv_timeout(Duration::from_secs(10));
    let resultProbe = resultLine.as_ref().ok().and_then(|resultLine| resultLine.as_ref().ok())
        .and_then(|baLine| std::str::from_utf8(baLine).ok())
        .and_then(|sLine| sLine.strip_prefix("Starting native bootstrap candidate at http://127.0.0.1:"))
        .and_then(|sPort| sPort.strip_suffix('\n'))
        .and_then(|sPort| sPort.parse::<u16>().ok()).filter(|&iPort| iPort != 0)
        .map(fbaProbeHeadlessBootstrap);
    // This is deliberately a forced-kill child cleanup observation, not graceful shutdown/G5.
    let resultKill = processCandidate.kill();
    let bSettled = fbWaitForCandidate(&mut processCandidate, 1000);
    let resultWait = if bSettled { Some(processCandidate.wait()) } else { None };
    assert!(resultKill.is_ok() && matches!(resultWait, Some(Ok(_))), "headless child cleanup is uncertain");
    let mut fileOutput = taskOutput.join().expect("stdout reader must finish after child settlement");
    let mut baTail = Vec::new();
    fileOutput.take(65537).read_to_end(&mut baTail).expect("settled stdout must reach EOF");
    let mut baError = Vec::new();
    processCandidate.stderr.take().expect("owned stderr pipe").take(65537)
        .read_to_end(&mut baError).expect("settled stderr must reach EOF");
    let baLine = resultLine.expect("headless address timed out").expect("headless address read");
    assert!(baLine.len() < 4097 && baTail.is_empty() && baError.is_empty());
    assert!(!baLine.contains(&b'#') && !baLine.windows(10).any(|baPart| baPart == b"bootstrap="));
    assert!(resultProbe.expect("only the bare actual address may be announced")
        .expect("real loopback bootstrap request").starts_with(b"HTTP/1.1 401 "));
}

#[test]
fn fnRejectAnImplicitBootstrapIntegerPolicyThroughTheActualExecutable() {
    assert_eq!(ftRunCandidate(&["bootstrap-server", "--port", "0", "--no-browser"]),
        (Some(64), Vec::new(), b"usage: vaibify-native-candidate bootstrap-server --port <u16> --integer-digit-limit <0|640..2147483647> --no-browser\n".to_vec()));
}

#[test]
fn fnRejectDockerStatusArgumentsBeforeOpeningAnyTransport() {
    assert_eq!(ftRunCandidate(&["docker-status", "extra"]),
        (Some(64), Vec::new(), b"usage: vaibify-native-candidate docker-status\n".to_vec()));
}

#[test]
fn fnReportConfigurationFailureThroughTheActualCandidateWithoutPublishingItsEndpoint() {
    let mut processCandidate = Command::new(env!("CARGO_BIN_EXE_vaibify-native-candidate"))
        .arg("docker-status")
        .env("DOCKER_HOST", "unsupported://private-user:private-value@refused.invalid/private-path")
        .stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::piped())
        .spawn().expect("the real Docker-status candidate must start");
    if !fbWaitForCandidate(&mut processCandidate, 2000) {
        let resultKill = processCandidate.kill();
        let bSettled = fbWaitForCandidate(&mut processCandidate, 1000);
        assert!(resultKill.is_ok() && bSettled, "Docker-status child cleanup is uncertain");
        panic!("invalid Docker configuration must finish without network access");
    }
    let resultOutput = processCandidate.wait_with_output();
    assert_eq!(resultOutput.as_ref().expect("settled candidate status").status.code(), Some(0));
    assert!(resultOutput.as_ref().expect("settled candidate stderr").stderr.is_empty());
    assert_eq!(serde_json::from_slice::<serde_json::Value>(&resultOutput.as_ref().expect("settled candidate stdout").stdout).expect("closed status JSON"),
        serde_json::json!({"bAvailable": false, "sFailureStage": "configuration"}));
    assert!(!String::from_utf8_lossy(&resultOutput.as_ref().expect("settled candidate stdout").stdout).contains("private-"));
}

#[test]
fn fnRejectContainerStateArgumentsBeforeSelectingADaemon() {
    assert_eq!(ftRunCandidate(&["docker-container-state"]),
        (Some(64), Vec::new(), b"usage: vaibify-native-candidate docker-container-state <identifier>\n".to_vec()));
    assert_eq!(ftRunCandidate(&["docker-container-state", "id", "extra"]),
        (Some(64), Vec::new(), b"usage: vaibify-native-candidate docker-container-state <identifier>\n".to_vec()));
}

#[test]
fn fnRejectExecStateArgumentsBeforeSelectingADaemon() {
    assert_eq!(ftRunCandidate(&["docker-exec-state"]),
        (Some(64), Vec::new(), b"usage: vaibify-native-candidate docker-exec-state <identifier>\n".to_vec()));
    assert_eq!(ftRunCandidate(&["docker-exec-state", "id", "extra"]),
        (Some(64), Vec::new(), b"usage: vaibify-native-candidate docker-exec-state <identifier>\n".to_vec()));
}

#[test]
fn fnRunTheExplicitFreshHostThroughTheActualCandidateAndSettleItsOwnedChild() {
    use std::io::{Read, Write};
    use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt};
    let iObservedTime = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos();
    let pathControl = std::env::temp_dir().canonicalize().unwrap()
        .join(format!("vaibify-explicit-host-{}-{iObservedTime}", std::process::id()));
    std::fs::DirBuilder::new().mode(0o700).create(&pathControl).unwrap();
    for sLeaf in ["project","journal","locks"] {
        std::fs::DirBuilder::new().mode(0o700).create(pathControl.join(sLeaf)).unwrap();
    }
    for (sLeaf,baBytes) in [("registry.json",b"{\"listProjects\":[]}".as_slice()),("registry.lock",b"".as_slice())] {
        let mut fileOutput = std::fs::OpenOptions::new().create_new(true).write(true).mode(0o600).open(pathControl.join(sLeaf)).unwrap();
        fileOutput.write_all(baBytes).unwrap();
    }
    let mut processCandidate = Command::new(env!("CARGO_BIN_EXE_vaibify-native-candidate"))
        .args(["bootstrap-server","--port","0","--integer-digit-limit","0","--no-browser","--fresh-host","Fresh Name","--control-directory"])
        .arg(&pathControl).arg("--project-directory").arg(pathControl.join("project"))
        .stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::piped()).spawn().expect("actual fresh-host candidate");
    let mut fileOutput = processCandidate.stdout.take().unwrap();
    let (recordSend,recordRead) = std::sync::mpsc::channel();
    let taskOutput = thread::spawn(move || {
        let resultLine = (|| -> std::io::Result<Vec<u8>> {
            let mut baLine = Vec::new();
            while baLine.len() < 4097 {
                let mut baByte = [0u8;1];
                if fileOutput.read(&mut baByte)? == 0 { break; }
                baLine.push(baByte[0]);
                if baByte[0] == b'\n' { break; }
            }
            Ok(baLine)
        })();
        let _ = recordSend.send(resultLine);
        fileOutput
    });
    let resultLine = recordRead.recv_timeout(Duration::from_secs(10));
    let resultProbe = resultLine.as_ref().ok().and_then(|resultLine| resultLine.as_ref().ok())
        .and_then(|baLine| std::str::from_utf8(baLine).ok())
        .and_then(|sLine| sLine.strip_prefix("Starting native bootstrap candidate at http://127.0.0.1:"))
        .and_then(|sPort| sPort.strip_suffix('\n')).and_then(|sPort| sPort.parse::<u16>().ok())
        .filter(|&iPort| iPort != 0).map(fbaProbeHeadlessBootstrap);
    let resultKill = processCandidate.kill();
    let bSettled = fbWaitForCandidate(&mut processCandidate,1000);
    let resultWait = if bSettled { Some(processCandidate.wait()) } else { None };
    assert!(resultKill.is_ok() && matches!(resultWait,Some(Ok(_))),"fresh-host child cleanup is uncertain");
    let mut fileOutput = taskOutput.join().expect("reader settles after owned child");
    let mut baTail = Vec::new();
    fileOutput.take(65537).read_to_end(&mut baTail).unwrap();
    let mut baError = Vec::new();
    processCandidate.stderr.take().unwrap().take(65537).read_to_end(&mut baError).unwrap();
    let baLine = resultLine.unwrap().unwrap();
    let bCanonicalAbsent = !pathControl.join("locks/Fresh Name.lock").exists();
    let baRegistry = std::fs::read(pathControl.join("registry.json")).unwrap();
    std::fs::remove_dir_all(pathControl).unwrap();
    assert!(baLine.len()<4097 && baTail.is_empty() && baError.is_empty());
    assert!(!baLine.contains(&b'#') && !baLine.windows(10).any(|baPart| baPart==b"bootstrap="));
    assert!(resultProbe.unwrap().unwrap().starts_with(b"HTTP/1.1 401 "));
    assert!(bCanonicalAbsent);
    assert_eq!(baRegistry,b"{\"listProjects\":[]}");
    // Forced-kill child settlement is not graceful-signal or production admission evidence.
}

#[test]
fn fnRefusePartialAndReorderedFreshHostSuffixThroughTheActualExecutable() {
    let baUsage = b"usage: vaibify-native-candidate bootstrap-server --port <u16> --integer-digit-limit <0|640..2147483647> --no-browser\nfresh-host suffix: --fresh-host <name> --control-directory <absolute-existing-root> --project-directory <absolute-existing-root>\n".to_vec();
    assert_eq!(ftRunCandidate(&["bootstrap-server","--port","0","--integer-digit-limit","0","--no-browser","--fresh-host","Fresh Name"]),
        (Some(64),Vec::new(),baUsage.clone()));
    assert_eq!(ftRunCandidate(&["bootstrap-server","--port","0","--integer-digit-limit","0","--no-browser","--fresh-host","Fresh Name","--project-directory","/unused","--control-directory","/unused"]),
        (Some(64),Vec::new(),baUsage));
}
