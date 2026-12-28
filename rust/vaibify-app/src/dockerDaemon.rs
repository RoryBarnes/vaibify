//! Read-only Docker transport observation for the opt-in candidate.
#![forbid(unsafe_code)]

use std::ffi::OsString;
use std::time::Duration;
use bollard::Docker;

pub const I_DOCKER_CLIENT_TIMEOUT_SECONDS: u64 = 600;

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum DockerDaemonError {
    Configuration,
    VersionNegotiation,
    Ping,
}

impl DockerDaemonError {
    pub fn fsReadPhase(self) -> &'static str {
        match self {
            Self::Configuration => "configuration",
            Self::VersionNegotiation => "version-negotiation",
            Self::Ping => "ping",
        }
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct DockerDaemonStatus {
    pub iApiMajor: usize,
    pub iApiMinor: usize,
}

/// Docker context selection reads local files synchronously. Dropping this
/// future does not stop a selection already running in the blocking pool.
pub(crate) async fn frecordSelectDockerReadClient() -> Result<Docker, DockerDaemonError> {
    tokio::task::spawn_blocking(|| {
        Docker::connect_with_defaults().map_err(|_| DockerDaemonError::Configuration)
    }).await.map_err(|_| DockerDaemonError::Configuration)?
}

pub(crate) async fn frecordPrepareDockerReadClient(recordDocker: Docker) -> Result<Docker, DockerDaemonError> {
    recordDocker.with_timeout(Duration::from_secs(I_DOCKER_CLIENT_TIMEOUT_SECONDS))
        .negotiate_version().await.map_err(|_| DockerDaemonError::VersionNegotiation)
}

async fn frecordReadSelectedDockerDaemon(recordDocker: Docker) -> Result<DockerDaemonStatus, DockerDaemonError> {
    let recordDocker = frecordPrepareDockerReadClient(recordDocker).await?;
    let _ = recordDocker.ping().await.map_err(|_| DockerDaemonError::Ping)?;
    Ok(DockerDaemonStatus {
        iApiMajor: recordDocker.client_version().major_version,
        iApiMinor: recordDocker.client_version().minor_version,
    })
}

pub async fn frecordReadDockerDaemonStatus() -> Result<DockerDaemonStatus, DockerDaemonError> {
    let recordDocker = frecordSelectDockerReadClient().await?;
    frecordReadSelectedDockerDaemon(recordDocker).await
}

pub fn fsDescribeCandidateDockerStatus(saArguments: &[OsString]) -> Result<String, (i32, String)> {
    if saArguments.len() != 1 || saArguments[0] != "docker-status" {
        return Err((64, String::from("usage: vaibify-native-candidate docker-status")));
    }
    let recordRuntime = tokio::runtime::Builder::new_current_thread().enable_all().build()
        .map_err(|_| (70, String::from("could not start the native Docker status runtime")))?;
    let jsonStatus = match recordRuntime.block_on(frecordReadDockerDaemonStatus()) {
        Ok(recordStatus) => serde_json::json!({
            "bAvailable": true,
            "iApiMajor": recordStatus.iApiMajor,
            "iApiMinor": recordStatus.iApiMinor,
        }),
        Err(errorStatus) => serde_json::json!({
            "bAvailable": false,
            "sFailureStage": errorStatus.fsReadPhase(),
        }),
    };
    serde_json::to_string(&jsonStatus)
        .map_err(|_| (70, String::from("could not encode the native Docker status")))
}

#[cfg(test)]
mod tests {
    use super::*;
    use tokio::io::{AsyncReadExt, AsyncWriteExt};

    async fn ftStartDockerProtocolFixture(
        sVersionStatus: &'static str,
        sVersionBody: &'static str,
        optionaltPingReply: Option<(&'static str, &'static str)>,
    ) -> (Docker, tokio::task::JoinHandle<Vec<String>>) {
        let recordListener = tokio::net::TcpListener::bind(("127.0.0.1", 0)).await.expect("protocol listener");
        let sAddress = format!("http://{}", recordListener.local_addr().expect("actual protocol address"));
        let recordDocker = Docker::connect_with_http(&sAddress, I_DOCKER_CLIENT_TIMEOUT_SECONDS, bollard::API_DEFAULT_VERSION)
            .expect("the HTTP constructor is intentionally lazy");
        let taskProtocol = tokio::spawn(async move {
            let mut listReplies = vec![(sVersionStatus, sVersionBody)];
            if let Some(tPingReply) = optionaltPingReply { listReplies.push(tPingReply); }
            let mut saRequests = Vec::new();
            for (sStatus, sBody) in listReplies {
                let (mut recordSocket, _) = tokio::time::timeout(Duration::from_secs(5), recordListener.accept())
                    .await.expect("bounded protocol accept").expect("protocol socket");
                let mut baRequest = Vec::new();
                while !baRequest.ends_with(b"\r\n\r\n") {
                    let mut baByte = [0u8; 1];
                    let iRead = tokio::time::timeout(Duration::from_secs(5), recordSocket.read(&mut baByte))
                        .await.expect("bounded request read").expect("request read");
                    assert_eq!(iRead, 1, "the request must finish its headers");
                    baRequest.push(baByte[0]);
                    assert!(baRequest.len() <= 4096, "fixture-only header capture bound");
                }
                let sRequest = String::from_utf8(baRequest).expect("ASCII HTTP request");
                saRequests.push(sRequest.lines().next().expect("request line").to_string());
                let sReply = format!("HTTP/1.1 {sStatus}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{sBody}", sBody.len());
                tokio::time::timeout(Duration::from_secs(5), recordSocket.write_all(sReply.as_bytes()))
                    .await.expect("bounded reply write").expect("reply write");
                recordSocket.shutdown().await.expect("fixture response EOF");
            }
            saRequests
        });
        (recordDocker, taskProtocol)
    }

    async fn flistFinishDockerProtocolFixture(mut taskProtocol: tokio::task::JoinHandle<Vec<String>>) -> Vec<String> {
        match tokio::time::timeout(Duration::from_secs(10), &mut taskProtocol).await {
            Ok(resultRequests) => resultRequests.expect("protocol task must complete"),
            Err(_) => {
                taskProtocol.abort();
                let resultCancelled = taskProtocol.await;
                assert!(matches!(resultCancelled, Err(ref errorTask) if errorTask.is_cancelled()),
                    "timed-out protocol task cleanup is uncertain");
                panic!("the protocol fixture exceeded its bounded completion wait");
            }
        }
    }

    #[tokio::test]
    async fn fnObserveActualBollardVersionThenPingBeforeReportingAvailable() {
        let (recordDocker, taskProtocol) = ftStartDockerProtocolFixture(
            "200 OK", r#"{"ApiVersion":"1.24"}"#, Some(("200 OK", "OK"))).await;
        let resultStatus = tokio::time::timeout(Duration::from_secs(10), frecordReadSelectedDockerDaemon(recordDocker)).await;
        let saRequests = flistFinishDockerProtocolFixture(taskProtocol).await;
        assert_eq!(saRequests, ["GET /version HTTP/1.1", "GET /v1.24/_ping HTTP/1.1"]);
        assert_eq!(resultStatus.expect("bounded actual transport"), Ok(DockerDaemonStatus { iApiMajor: 1, iApiMinor: 24 }));
    }

    #[tokio::test]
    async fn fnRefuseInvalidVersionMetadataWithoutClaimingPing() {
        for sVersionBody in ["{}", r#"{"ApiVersion":"not-a-version"}"#] {
            let (recordDocker, taskProtocol) = ftStartDockerProtocolFixture("200 OK", sVersionBody, None).await;
            let resultStatus = tokio::time::timeout(Duration::from_secs(10), frecordReadSelectedDockerDaemon(recordDocker)).await;
            let saRequests = flistFinishDockerProtocolFixture(taskProtocol).await;
            assert_eq!(saRequests, ["GET /version HTTP/1.1"]);
            assert_eq!(resultStatus.expect("bounded invalid version"), Err(DockerDaemonError::VersionNegotiation));
        }
    }

    #[tokio::test]
    async fn fnDistinguishVersionAndPingFailuresWithoutPublishingServerDetails() {
        for (sVersionStatus, sVersionBody, optionaltPingReply, errorExpected) in [
            ("500 Internal Server Error", r#"{"message":"private endpoint detail"}"#, None, DockerDaemonError::VersionNegotiation),
            ("200 OK", r#"{"ApiVersion":"1.24"}"#, Some(("500 Internal Server Error", r#"{"message":"private ping detail"}"#)), DockerDaemonError::Ping),
        ] {
            let (recordDocker, taskProtocol) = ftStartDockerProtocolFixture(sVersionStatus, sVersionBody, optionaltPingReply).await;
            let resultStatus = tokio::time::timeout(Duration::from_secs(10), frecordReadSelectedDockerDaemon(recordDocker)).await;
            let saRequests = flistFinishDockerProtocolFixture(taskProtocol).await;
            assert_eq!(resultStatus.expect("bounded failed transport"), Err(errorExpected));
            assert_eq!(saRequests.len(), if errorExpected == DockerDaemonError::Ping { 2 } else { 1 });
            assert_eq!(saRequests[0], "GET /version HTTP/1.1");
            if errorExpected == DockerDaemonError::Ping { assert_eq!(saRequests[1], "GET /v1.24/_ping HTTP/1.1"); }
        }
    }

    #[tokio::test]
    async fn fnPreserveTheExistingNonexceptionPingReachabilityMeaning() {
        let (recordDocker, taskProtocol) = ftStartDockerProtocolFixture(
            "200 OK", r#"{"ApiVersion":"1.24"}"#, Some(("200 OK", "a completed ping response"))).await;
        let resultStatus = tokio::time::timeout(Duration::from_secs(10), frecordReadSelectedDockerDaemon(recordDocker)).await;
        let saRequests = flistFinishDockerProtocolFixture(taskProtocol).await;
        assert_eq!(saRequests, ["GET /version HTTP/1.1", "GET /v1.24/_ping HTTP/1.1"]);
        assert_eq!(resultStatus.expect("bounded nonexception ping"), Ok(DockerDaemonStatus { iApiMajor: 1, iApiMinor: 24 }));
    }

    #[test]
    fn fnKeepTheExistingBackendTimeoutAndRejectArgumentsBeforeConfiguration() {
        assert_eq!(I_DOCKER_CLIENT_TIMEOUT_SECONDS, 600);
        for saArguments in [Vec::<OsString>::new(), vec![OsString::from("docker-status"), OsString::from("extra")]] {
            assert_eq!(fsDescribeCandidateDockerStatus(&saArguments),
                Err((64, String::from("usage: vaibify-native-candidate docker-status"))));
        }
        assert_eq!(DockerDaemonError::Configuration.fsReadPhase(), "configuration");
        assert_eq!(DockerDaemonError::VersionNegotiation.fsReadPhase(), "version-negotiation");
        assert_eq!(DockerDaemonError::Ping.fsReadPhase(), "ping");
    }
}
