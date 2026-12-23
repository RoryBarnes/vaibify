//! Read-only exec metadata; observations grant no ownership or settlement authority.
#![forbid(unsafe_code)]

use std::ffi::OsString;
use bollard::Docker;

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum DockerExecReadError {
    Configuration,
    VersionNegotiation,
    Inspection,
}

impl DockerExecReadError {
    pub fn fsReadPhase(self) -> &'static str {
        match self {
            Self::Configuration => "configuration",
            Self::VersionNegotiation => "version-negotiation",
            Self::Inspection => "inspection",
        }
    }
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct DockerExecSnapshot {
    pub sRequestedExec: String,
    pub optionalsExecId: Option<String>,
    pub optionalsContainerId: Option<String>,
    pub optionalbRunning: Option<bool>,
    pub optionaliExitCode: Option<i64>,
    pub optionaliPid: Option<i64>,
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub enum DockerExecObservation {
    Absent { sRequestedExec: String },
    Present(DockerExecSnapshot),
}

async fn frecordInspectSelectedDockerExec(
    recordDocker: Docker,
    sExecIdentifier: &str,
) -> Result<DockerExecObservation, DockerExecReadError> {
    let recordDocker = crate::dockerDaemon::frecordPrepareDockerReadClient(recordDocker).await
        .map_err(|_| DockerExecReadError::VersionNegotiation)?;
    match recordDocker.inspect_exec(sExecIdentifier).await {
        Err(bollard::errors::Error::DockerResponseServerError { status_code: 404, .. }) => {
            Ok(DockerExecObservation::Absent { sRequestedExec: sExecIdentifier.to_string() })
        }
        Err(_) => Err(DockerExecReadError::Inspection),
        Ok(recordInspection) => Ok(DockerExecObservation::Present(DockerExecSnapshot {
            sRequestedExec: sExecIdentifier.to_string(),
            optionalsExecId: recordInspection.id,
            optionalsContainerId: recordInspection.container_id,
            optionalbRunning: recordInspection.running,
            optionaliExitCode: recordInspection.exit_code,
            optionaliPid: recordInspection.pid,
        })),
    }
}

pub async fn frecordReadDockerExecState(
    sExecIdentifier: &str,
) -> Result<DockerExecObservation, DockerExecReadError> {
    let recordDocker = crate::dockerDaemon::frecordSelectDockerReadClient().await
        .map_err(|_| DockerExecReadError::Configuration)?;
    frecordInspectSelectedDockerExec(recordDocker, sExecIdentifier).await
}

fn fjsonDescribeDockerExecObservation(recordObservation: DockerExecObservation) -> serde_json::Value {
    match recordObservation {
        DockerExecObservation::Absent { sRequestedExec } => serde_json::json!({
            "sOutcome": "absent", "sRequestedExec": sRequestedExec,
        }),
        DockerExecObservation::Present(recordSnapshot) => serde_json::json!({
            "sOutcome": "present",
            "sRequestedExec": recordSnapshot.sRequestedExec,
            "dictExec": {
                "ID": recordSnapshot.optionalsExecId,
                "ContainerID": recordSnapshot.optionalsContainerId,
                "Running": recordSnapshot.optionalbRunning,
                "ExitCode": recordSnapshot.optionaliExitCode,
                "Pid": recordSnapshot.optionaliPid,
            },
        }),
    }
}

pub fn fsDescribeCandidateDockerExecState(saArguments: &[OsString]) -> Result<String, (i32, String)> {
    let sUsage = "usage: vaibify-native-candidate docker-exec-state <identifier>";
    if saArguments.len() != 2 || saArguments[0] != "docker-exec-state" {
        return Err((64, sUsage.to_string()));
    }
    let sExecIdentifier = saArguments[1].to_str().ok_or_else(|| (64, sUsage.to_string()))?;
    let recordRuntime = tokio::runtime::Builder::new_current_thread().enable_all().build()
        .map_err(|_| (70, String::from("could not start the native exec-state runtime")))?;
    let jsonObservation = match recordRuntime.block_on(frecordReadDockerExecState(sExecIdentifier)) {
        Ok(recordObservation) => fjsonDescribeDockerExecObservation(recordObservation),
        Err(errorRead) => serde_json::json!({
            "sOutcome": "unanswered", "sRequestedExec": sExecIdentifier,
            "sFailureStage": errorRead.fsReadPhase(),
        }),
    };
    serde_json::to_string(&jsonObservation)
        .map_err(|_| (70, String::from("could not encode the native exec state")))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::Duration;
    use crate::dockerDaemon::I_DOCKER_CLIENT_TIMEOUT_SECONDS;
    use tokio::io::{AsyncReadExt, AsyncWriteExt};

    async fn ftStartExecProtocolFixture(
        jsonCase: &serde_json::Value,
    ) -> (Docker, tokio::task::JoinHandle<Vec<String>>) {
        let recordListener = tokio::net::TcpListener::bind(("127.0.0.1", 0)).await.expect("inspection protocol listener");
        let sAddress = format!("http://{}", recordListener.local_addr().expect("actual inspection protocol address"));
        let recordDocker = Docker::connect_with_http(&sAddress, I_DOCKER_CLIENT_TIMEOUT_SECONDS, bollard::API_DEFAULT_VERSION)
            .expect("lazy inspection protocol client");
        let mut listReplies = vec![(jsonCase["iVersionStatus"].as_u64().expect("version status"),
            jsonCase["sVersionBody"].as_str().expect("version body").to_string())];
        if jsonCase["bExpectInspectRequest"].as_bool().expect("explicit request expectation") {
            listReplies.push((jsonCase["iInspectStatus"].as_u64().expect("inspect status"),
                jsonCase["sInspectBody"].as_str().expect("inspect body").to_string()));
        }
        let taskProtocol = tokio::spawn(async move {
            let mut saRequests = Vec::new();
            for (iStatus, sBody) in listReplies {
                let (mut recordSocket, _) = tokio::time::timeout(Duration::from_secs(5), recordListener.accept())
                    .await.expect("bounded inspection accept").expect("inspection socket");
                let mut baRequest = Vec::new();
                while !baRequest.ends_with(b"\r\n\r\n") {
                    let mut baByte = [0u8; 1];
                    let iRead = tokio::time::timeout(Duration::from_secs(5), recordSocket.read(&mut baByte))
                        .await.expect("bounded inspection read").expect("inspection request read");
                    assert_eq!(iRead, 1, "the inspection request must finish its headers");
                    baRequest.push(baByte[0]);
                    assert!(baRequest.len() <= 4096, "fixture-only inspection header bound");
                }
                let sRequest = String::from_utf8(baRequest).expect("HTTP request bytes");
                saRequests.push(sRequest.lines().next().expect("inspection request line").to_string());
                let sReply = format!("HTTP/1.1 {iStatus} Fixture\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{sBody}", sBody.len());
                tokio::time::timeout(Duration::from_secs(5), recordSocket.write_all(sReply.as_bytes()))
                    .await.expect("bounded inspection reply").expect("inspection reply write");
                recordSocket.shutdown().await.expect("inspection fixture EOF");
            }
            saRequests
        });
        (recordDocker, taskProtocol)
    }

    async fn flistFinishExecProtocolFixture(mut taskProtocol: tokio::task::JoinHandle<Vec<String>>) -> Vec<String> {
        match tokio::time::timeout(Duration::from_secs(10), &mut taskProtocol).await {
            Ok(resultRequests) => resultRequests.expect("inspection protocol task completed"),
            Err(_) => {
                taskProtocol.abort();
                let resultCancelled = taskProtocol.await;
                assert!(matches!(resultCancelled, Err(ref errorTask) if errorTask.is_cancelled()),
                    "inspection protocol task cleanup is uncertain");
                panic!("the inspection protocol fixture exceeded its bounded wait");
            }
        }
    }

    #[tokio::test]
    async fn fnKeepExecAbsentUnansweredAndRootStateDistinctThroughActualBollardTransport() {
        let jsonCorpus: serde_json::Value = serde_json::from_str(include_str!(
            "../../../tests/fixtures/dockerExecReadCases.json")).expect("independent literal inspection cases");
        for jsonCase in jsonCorpus["listCases"].as_array().expect("inspection case list") {
            let sIdentifier = jsonCase["sExecIdentifier"].as_str().expect("requested identifier");
            let (recordDocker, taskProtocol) = ftStartExecProtocolFixture(jsonCase).await;
            let resultObservation = tokio::time::timeout(Duration::from_secs(10),
                frecordInspectSelectedDockerExec(recordDocker, sIdentifier)).await;
            let saRequests = flistFinishExecProtocolFixture(taskProtocol).await;
            assert_eq!(saRequests[0], "GET /version HTTP/1.1");
            if jsonCase["bExpectInspectRequest"] == true {
                assert_eq!(saRequests, ["GET /version HTTP/1.1".to_string(),
                    format!("GET /v1.24/exec/{sIdentifier}/json HTTP/1.1")]);
            } else { assert_eq!(saRequests.len(), 1); }
            let jsonObserved = match resultObservation.expect("bounded actual inspect transport") {
                Ok(recordObservation) => fjsonDescribeDockerExecObservation(recordObservation),
                Err(errorRead) => serde_json::json!({"sOutcome":"unanswered",
                    "sRequestedExec":sIdentifier,"sFailureStage":errorRead.fsReadPhase()}),
            };
            assert_eq!(jsonObserved, jsonCase["dictExpected"], "{}", jsonCase["sCase"]);
        }
    }

    #[test]
    fn fnRejectInspectionArgumentsBeforeConfigurationAndKeepFailurePhasesClosed() {
        for saArguments in [Vec::<OsString>::new(), vec![OsString::from("docker-exec-state")],
            vec![OsString::from("docker-exec-state"), OsString::from("id"), OsString::from("extra")]] {
            assert_eq!(fsDescribeCandidateDockerExecState(&saArguments),
                Err((64, String::from("usage: vaibify-native-candidate docker-exec-state <identifier>"))));
        }
        assert_eq!(DockerExecReadError::Configuration.fsReadPhase(), "configuration");
        assert_eq!(DockerExecReadError::VersionNegotiation.fsReadPhase(), "version-negotiation");
        assert_eq!(DockerExecReadError::Inspection.fsReadPhase(), "inspection");
    }
}
