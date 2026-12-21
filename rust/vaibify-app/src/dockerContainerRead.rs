//! Read-only container metadata; observations grant no ownership or settlement authority.
#![forbid(unsafe_code)]

use std::ffi::OsString;
use std::time::Duration;
use bollard::Docker;
use crate::dockerDaemon::I_DOCKER_CLIENT_TIMEOUT_SECONDS;

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum DockerContainerReadError {
    Configuration,
    VersionNegotiation,
    Inspection,
}

impl DockerContainerReadError {
    pub fn fsReadPhase(self) -> &'static str {
        match self {
            Self::Configuration => "configuration",
            Self::VersionNegotiation => "version-negotiation",
            Self::Inspection => "inspection",
        }
    }
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct DockerContainerSnapshot {
    pub sRequestedContainer: String,
    pub optionalsContainerId: Option<String>,
    pub optionalsDaemonName: Option<String>,
    pub bStateBlockPresent: bool,
    pub optionalbRunning: Option<bool>,
    pub optionalbOomKilled: Option<bool>,
    pub optionaliExitCode: Option<i64>,
    pub optionalsFinishedAt: Option<String>,
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub enum DockerContainerObservation {
    Absent { sRequestedContainer: String },
    Present(DockerContainerSnapshot),
}

async fn frecordInspectSelectedDockerContainer(
    recordDocker: Docker,
    sContainerIdentifier: &str,
) -> Result<DockerContainerObservation, DockerContainerReadError> {
    let recordDocker = recordDocker.negotiate_version().await
        .map_err(|_| DockerContainerReadError::VersionNegotiation)?;
    match recordDocker.inspect_container(sContainerIdentifier, None).await {
        Err(bollard::errors::Error::DockerResponseServerError { status_code: 404, .. }) => {
            Ok(DockerContainerObservation::Absent { sRequestedContainer: sContainerIdentifier.to_string() })
        }
        Err(_) => Err(DockerContainerReadError::Inspection),
        Ok(recordInspection) => {
            let optionalrecordState = recordInspection.state;
            Ok(DockerContainerObservation::Present(DockerContainerSnapshot {
                sRequestedContainer: sContainerIdentifier.to_string(),
                optionalsContainerId: recordInspection.id,
                optionalsDaemonName: recordInspection.name,
                bStateBlockPresent: optionalrecordState.is_some(),
                optionalbRunning: optionalrecordState.as_ref().and_then(|recordState| recordState.running),
                optionalbOomKilled: optionalrecordState.as_ref().and_then(|recordState| recordState.oom_killed),
                optionaliExitCode: optionalrecordState.as_ref().and_then(|recordState| recordState.exit_code),
                optionalsFinishedAt: optionalrecordState.as_ref().and_then(|recordState| recordState.finished_at.clone()),
            }))
        }
    }
}

pub async fn frecordReadDockerContainerState(
    sContainerIdentifier: &str,
) -> Result<DockerContainerObservation, DockerContainerReadError> {
    let recordDocker = Docker::connect_with_defaults()
        .map_err(|_| DockerContainerReadError::Configuration)?
        .with_timeout(Duration::from_secs(I_DOCKER_CLIENT_TIMEOUT_SECONDS));
    frecordInspectSelectedDockerContainer(recordDocker, sContainerIdentifier).await
}

fn fjsonDescribeDockerContainerObservation(recordObservation: DockerContainerObservation) -> serde_json::Value {
    match recordObservation {
        DockerContainerObservation::Absent { sRequestedContainer } => serde_json::json!({
            "sOutcome": "absent", "sRequestedContainer": sRequestedContainer,
        }),
        DockerContainerObservation::Present(recordSnapshot) => serde_json::json!({
            "sOutcome": "present",
            "sRequestedContainer": recordSnapshot.sRequestedContainer,
            "optionalsContainerId": recordSnapshot.optionalsContainerId,
            "optionalsDaemonName": recordSnapshot.optionalsDaemonName,
            "bStateBlockPresent": recordSnapshot.bStateBlockPresent,
            "dictState": {
                "Running": recordSnapshot.optionalbRunning,
                "OOMKilled": recordSnapshot.optionalbOomKilled,
                "ExitCode": recordSnapshot.optionaliExitCode,
                "FinishedAt": recordSnapshot.optionalsFinishedAt,
            },
        }),
    }
}

pub fn fsDescribeCandidateDockerContainerState(saArguments: &[OsString]) -> Result<String, (i32, String)> {
    let sUsage = "usage: vaibify-native-candidate docker-container-state <identifier>";
    if saArguments.len() != 2 || saArguments[0] != "docker-container-state" {
        return Err((64, sUsage.to_string()));
    }
    let sContainerIdentifier = saArguments[1].to_str().ok_or_else(|| (64, sUsage.to_string()))?;
    let recordRuntime = tokio::runtime::Builder::new_current_thread().enable_all().build()
        .map_err(|_| (70, String::from("could not start the native container-state runtime")))?;
    let jsonObservation = match recordRuntime.block_on(frecordReadDockerContainerState(sContainerIdentifier)) {
        Ok(recordObservation) => fjsonDescribeDockerContainerObservation(recordObservation),
        Err(errorRead) => serde_json::json!({
            "sOutcome": "unanswered", "sRequestedContainer": sContainerIdentifier,
            "sFailureStage": errorRead.fsReadPhase(),
        }),
    };
    serde_json::to_string(&jsonObservation)
        .map_err(|_| (70, String::from("could not encode the native container state")))
}

#[cfg(test)]
mod tests {
    use super::*;
    use tokio::io::{AsyncReadExt, AsyncWriteExt};

    async fn ftStartContainerProtocolFixture(
        jsonCase: &serde_json::Value,
    ) -> (Docker, tokio::task::JoinHandle<Vec<String>>) {
        let recordListener = tokio::net::TcpListener::bind(("127.0.0.1", 0)).await.expect("inspection protocol listener");
        let sAddress = format!("http://{}", recordListener.local_addr().expect("actual inspection protocol address"));
        let recordDocker = Docker::connect_with_http(&sAddress, 2, bollard::API_DEFAULT_VERSION)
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

    async fn flistFinishContainerProtocolFixture(mut taskProtocol: tokio::task::JoinHandle<Vec<String>>) -> Vec<String> {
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
    async fn fnKeepAbsentUnansweredAndObservedStateDistinctThroughActualBollardTransport() {
        let jsonCorpus: serde_json::Value = serde_json::from_str(include_str!(
            "../../../tests/fixtures/dockerContainerReadCases.json")).expect("independent literal inspection cases");
        for jsonCase in jsonCorpus["listCases"].as_array().expect("inspection case list") {
            let sIdentifier = jsonCase["sContainerIdentifier"].as_str().expect("requested identifier");
            let (recordDocker, taskProtocol) = ftStartContainerProtocolFixture(jsonCase).await;
            let resultObservation = tokio::time::timeout(Duration::from_secs(10),
                frecordInspectSelectedDockerContainer(recordDocker, sIdentifier)).await;
            let saRequests = flistFinishContainerProtocolFixture(taskProtocol).await;
            assert_eq!(saRequests[0], "GET /version HTTP/1.1");
            if jsonCase["bExpectInspectRequest"] == true {
                assert_eq!(saRequests, ["GET /version HTTP/1.1".to_string(),
                    format!("GET /v1.24/containers/{sIdentifier}/json HTTP/1.1")]);
            } else { assert_eq!(saRequests.len(), 1); }
            let jsonObserved = match resultObservation.expect("bounded actual inspect transport") {
                Ok(recordObservation) => fjsonDescribeDockerContainerObservation(recordObservation),
                Err(errorRead) => serde_json::json!({"sOutcome":"unanswered",
                    "sRequestedContainer":sIdentifier,"sFailureStage":errorRead.fsReadPhase()}),
            };
            assert_eq!(jsonObserved, jsonCase["dictExpected"], "{}", jsonCase["sCase"]);
        }
    }

    #[test]
    fn fnRejectInspectionArgumentsBeforeConfigurationAndKeepFailurePhasesClosed() {
        for saArguments in [Vec::<OsString>::new(), vec![OsString::from("docker-container-state")],
            vec![OsString::from("docker-container-state"), OsString::from("id"), OsString::from("extra")]] {
            assert_eq!(fsDescribeCandidateDockerContainerState(&saArguments),
                Err((64, String::from("usage: vaibify-native-candidate docker-container-state <identifier>"))));
        }
        assert_eq!(DockerContainerReadError::Configuration.fsReadPhase(), "configuration");
        assert_eq!(DockerContainerReadError::VersionNegotiation.fsReadPhase(), "version-negotiation");
        assert_eq!(DockerContainerReadError::Inspection.fsReadPhase(), "inspection");
    }
}
