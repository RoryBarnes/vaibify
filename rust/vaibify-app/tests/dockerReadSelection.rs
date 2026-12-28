use std::fs::{self, DirBuilder};
use std::io::{self, Read, Write};
use std::os::unix::{fs::DirBuilderExt, net::UnixListener};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::thread;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

struct DockerReadTestDirectory { pathRoot: PathBuf }

impl Drop for DockerReadTestDirectory {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.pathRoot);
    }
}

fn fiReadFixtureApiMinor(sDaemon: &str) -> u16 {
    if sDaemon == "first" { 24 } else { 25 }
}

fn fsServeDockerRead<T: Read + Write>(genericSocket: &mut T, sDaemon: &str, recordDeadline: Instant) -> io::Result<String> {
    let mut baHeaders = Vec::new();
    while !baHeaders.ends_with(b"\r\n\r\n") {
        if Instant::now() >= recordDeadline || baHeaders.len() >= 8192 {
            return Err(io::Error::other("Docker request exceeded the fixture bounds"));
        }
        let mut baByte = [0u8; 1];
        genericSocket.read_exact(&mut baByte)?;
        baHeaders.push(baByte[0]);
    }
    let mut iterRequest = std::str::from_utf8(&baHeaders).map_err(io::Error::other)?
        .lines().next().unwrap_or_default().split_whitespace();
    let (Some("GET"), Some(sTarget), Some("HTTP/1.1"), None) = (
        iterRequest.next(), iterRequest.next(), iterRequest.next(), iterRequest.next(),
    ) else {
        return Err(io::Error::other("expected a read-only Docker HTTP/1.1 request"));
    };
    let iMinor = fiReadFixtureApiMinor(sDaemon);
    let sBody = if sTarget == "/version" {
        serde_json::json!({"ApiVersion": format!("1.{iMinor}")}).to_string()
    } else {
        let sPrefix = format!("/v1.{iMinor}");
        let bSecond = sDaemon == "second";
        match sTarget.strip_prefix(sPrefix.as_str()) {
            Some("/_ping") => "OK".to_string(),
            Some("/containers/fixture-name/json") => serde_json::json!({
                "Id": format!("opaque-{sDaemon}"), "Name": "/fixture-name",
                "State": {"Running": bSecond, "OOMKilled": !bSecond, "ExitCode": if bSecond { 0 } else { 137 }},
            }).to_string(),
            Some("/exec/fixture-process/json") => serde_json::json!({
                "ID": "fixture-process", "ContainerID": format!("opaque-{sDaemon}"),
                "Running": false, "ExitCode": if bSecond { 0 } else { 9 }, "Pid": 0,
            }).to_string(),
            _ => return Err(io::Error::other("unexpected Docker request target")),
        }
    };
    write!(genericSocket, "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{sBody}",
        sBody.len())?;
    Ok(sTarget.to_string())
}

fn flistServeDockerReads<'a>(
    processCandidate: &mut Child, listListeners: &[(&'a str, UnixListener)],
) -> io::Result<Vec<(&'a str, String)>> {
    let recordDeadline = Instant::now() + Duration::from_secs(6);
    let mut listRequests = Vec::new();
    while Instant::now() < recordDeadline {
        for (sDaemon, recordListener) in listListeners {
            match recordListener.accept() {
                Ok((mut recordSocket, _)) => {
                    recordSocket.set_nonblocking(false)?;
                    recordSocket.set_read_timeout(Some(Duration::from_secs(1)))?;
                    recordSocket.set_write_timeout(Some(Duration::from_secs(1)))?;
                    listRequests.push((*sDaemon, fsServeDockerRead(&mut recordSocket, sDaemon, recordDeadline)?));
                }
                Err(errorAccept) if errorAccept.kind() == io::ErrorKind::WouldBlock => {}
                Err(errorAccept) => return Err(errorAccept),
            }
        }
        if processCandidate.try_wait()?.is_some() { return Ok(listRequests); }
        thread::sleep(Duration::from_millis(2));
    }
    Err(io::Error::new(io::ErrorKind::TimedOut, "Docker read candidate exceeded its bounded wait"))
}

fn fjsonRunDockerRead(
    mut processCommand: Command, listListeners: &[(&str, UnixListener)], sExpectedDaemon: &str, sRoute: &str,
) -> serde_json::Value {
    let mut processCandidate = processCommand.stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::piped())
        .spawn().expect("start the real read-only Docker candidate");
    let resultRequests = flistServeDockerReads(&mut processCandidate, listListeners);
    if resultRequests.is_err() {
        let _ = processCandidate.kill();
        assert!(super::fbWaitForCandidate(&mut processCandidate, 1000), "candidate cleanup is uncertain");
    }
    let recordOutput = processCandidate.wait_with_output().expect("collect settled candidate output");
    let sVersionedRoute = format!("/v1.{}{sRoute}", fiReadFixtureApiMinor(sExpectedDaemon));
    assert_eq!(resultRequests.expect("bounded synthetic Docker reads"), [
        (sExpectedDaemon, "/version".to_string()), (sExpectedDaemon, sVersionedRoute),
    ]);
    assert!(listListeners.iter().all(|(_, recordListener)|
        matches!(recordListener.accept(), Err(errorAccept) if errorAccept.kind() == io::ErrorKind::WouldBlock)));
    assert!(recordOutput.status.success() && recordOutput.stderr.is_empty(), "expected a clean candidate exit");
    serde_json::from_slice(&recordOutput.stdout).expect("candidate read JSON")
}

#[test]
fn fnSelectOnlyTheConfiguredOrOverriddenUnixDaemonThroughTheActualCandidate() {
    let iNonce = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos();
    let pathRoot = PathBuf::from("/tmp").join(format!("vd-{}-{iNonce:x}", std::process::id()));
    DirBuilder::new().mode(0o700).create(&pathRoot).unwrap();
    let recordDirectory = DockerReadTestDirectory { pathRoot };
    let pathConfig = recordDirectory.pathRoot.join("config");
    let mut listListeners = Vec::new();
    let mut dictHosts = std::collections::HashMap::new();
    for (sDaemon, sSocket, sMetadataDirectory) in [
        ("first", "a.sock", "a7937b64b8caa58f03721bb6bacf5c78cb235febe0e70b1b84cd99541461a08e"),
        ("second", "b.sock", "16367aacb67a4a017c8da8ab95682ccb390863780f7114dda0a0e0c55644c7c4"),
    ] {
        let pathSocket = recordDirectory.pathRoot.join(sSocket);
        let recordListener = UnixListener::bind(&pathSocket).unwrap();
        recordListener.set_nonblocking(true).unwrap();
        let sEndpoint = format!("unix://{}", pathSocket.display());
        let pathMeta = pathConfig.join("contexts/meta").join(sMetadataDirectory);
        fs::create_dir_all(&pathMeta).unwrap();
        fs::write(pathMeta.join("meta.json"), serde_json::json!({
            "Name": sDaemon, "Endpoints": {"docker": {"Host": sEndpoint}},
        }).to_string()).unwrap();
        dictHosts.insert(sDaemon, sEndpoint);
        listListeners.push((sDaemon, recordListener));
    }

    for (sConfigured, optionalsNamed, optionalsDirect, sExpectedDaemon) in [
        ("first", None, None, "first"), ("second", None, None, "second"),
        ("first", Some("second"), None, "second"), ("second", Some("first"), None, "first"),
        ("second", Some("second"), Some("first"), "first"),
    ] {
        fs::write(pathConfig.join("config.json"), serde_json::json!({"currentContext": sConfigured}).to_string()).unwrap();
        let bSecond = sExpectedDaemon == "second";
        for (saArguments, sRoute, jsonExpected) in [
            (&["docker-status"][..], "/_ping", serde_json::json!({
                "bAvailable": true, "iApiMajor": 1, "iApiMinor": fiReadFixtureApiMinor(sExpectedDaemon),
            })),
            (&["docker-container-state", "fixture-name"][..], "/containers/fixture-name/json", serde_json::json!({
                "sOutcome": "present", "sRequestedContainer": "fixture-name",
                "optionalsContainerId": format!("opaque-{sExpectedDaemon}"), "optionalsDaemonName": "/fixture-name",
                "bStateBlockPresent": true,
                "dictState": {"Running": bSecond, "OOMKilled": !bSecond, "ExitCode": if bSecond { 0 } else { 137 }, "FinishedAt": null},
            })),
            (&["docker-exec-state", "fixture-process"][..], "/exec/fixture-process/json", serde_json::json!({
                "sOutcome": "present", "sRequestedExec": "fixture-process",
                "dictExec": {"ID":"fixture-process", "ContainerID": format!("opaque-{sExpectedDaemon}"), "Running": false,
                    "ExitCode": if bSecond { 0 } else { 9 }, "Pid": 0},
            })),
        ] {
            let mut processCommand = Command::new(env!("CARGO_BIN_EXE_vaibify-native-candidate"));
            processCommand.env_clear().env("DOCKER_CONFIG", &pathConfig).current_dir(&recordDirectory.pathRoot).args(saArguments);
            if let Some(sNamed) = optionalsNamed { processCommand.env("DOCKER_CONTEXT", sNamed); }
            if let Some(sDirect) = optionalsDirect { processCommand.env("DOCKER_HOST", &dictHosts[sDirect]); }
            assert_eq!(fjsonRunDockerRead(processCommand, &listListeners, sExpectedDaemon, sRoute), jsonExpected);
        }
    }
}
