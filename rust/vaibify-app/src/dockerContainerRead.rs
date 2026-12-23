//! Read-only container metadata; observations grant no ownership or settlement authority.
#![forbid(unsafe_code)]

use std::collections::{BTreeSet, HashMap};
use std::ffi::OsString;
use std::sync::Arc;
use std::time::Duration;
use bollard::Docker;
use bollard::models::ContainerSummary;
use bollard::query_parameters::ListContainersOptionsBuilder;
use tokio::time::Instant;
use vaibify_runtime::ownershipRegistry::StartReservation;
use crate::ownedChild::{OwnedChildRefusal, ReservedStartTask};

const I_CONTAINER_LIST_PROBE_TIMEOUT_SECONDS: u64 = 10;
const I_LATE_RESERVATION_WINDOW_SECONDS: u64 = 3;
const I_LATE_RESERVATION_POLL_MILLISECONDS: u64 = 250;
const S_RESERVATION_LABEL: &str = "vaibify.reservation";

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum DockerContainerReadError {
    Configuration,
    VersionNegotiation,
    Inspection,
    InvalidReservation,
    InvalidName,
    InvalidCreatedContainerId,
    InspectionIdentityMissing,
    InspectionIdentityMismatch,
}

impl DockerContainerReadError {
    pub fn fsReadPhase(self) -> &'static str {
        match self {
            Self::Configuration => "configuration",
            Self::VersionNegotiation => "version-negotiation",
            Self::Inspection => "inspection",
            Self::InvalidReservation => "invalid-reservation",
            Self::InvalidName => "invalid-name",
            Self::InvalidCreatedContainerId => "invalid-created-container-id",
            Self::InspectionIdentityMissing => "inspection-identity-missing",
            Self::InspectionIdentityMismatch => "inspection-identity-mismatch",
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
    let recordDocker = crate::dockerDaemon::frecordPrepareDockerReadClient(recordDocker).await
        .map_err(|_| DockerContainerReadError::VersionNegotiation)?;
    frecordInspectPreparedDockerContainer(&recordDocker, sContainerIdentifier).await
}

async fn frecordInspectPreparedDockerContainer(
    recordDocker: &Docker, sContainerIdentifier: &str,
) -> Result<DockerContainerObservation, DockerContainerReadError> {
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
    let recordDocker = crate::dockerDaemon::frecordSelectDockerReadClient().await
        .map_err(|_| DockerContainerReadError::Configuration)?;
    frecordInspectSelectedDockerContainer(recordDocker, sContainerIdentifier).await
}

async fn foptionallistReadFilteredContainers(
    recordDocker: Docker, sFilter: &str, sFilterValue: String,
) -> Option<Vec<ContainerSummary>> {
    tokio::time::timeout(Duration::from_secs(I_CONTAINER_LIST_PROBE_TIMEOUT_SECONDS), async {
        let recordDocker = crate::dockerDaemon::frecordPrepareDockerReadClient(recordDocker).await.ok()?;
        let dictFilters = HashMap::from([(sFilter, vec![sFilterValue])]);
        let recordOptions = ListContainersOptionsBuilder::new().all(true).filters(&dictFilters).build();
        recordDocker.list_containers(Some(recordOptions)).await.ok()
    }).await.unwrap_or(None)
}

fn fbIsUsableContainerId(sId: &str) -> bool {
    !sId.is_empty() && !sId.chars().any(|sCharacter| sCharacter.is_whitespace() || sCharacter.is_control())
}

pub(crate) fn fbIsLowercaseHexIdentifier(sIdentifier: &str, iLength: usize) -> bool {
    sIdentifier.len() == iLength && sIdentifier.bytes().all(|iByte| matches!(iByte, b'0'..=b'9' | b'a'..=b'f'))
}

/// Probe the same anchored Docker filter as Python. The filter can match more
/// than the literal name, so this observation cannot establish exact identity.
pub(crate) async fn foptionalbProbeContainerPresence(
    recordDocker: Docker, sName: &str,
) -> Result<Option<bool>, DockerContainerReadError> {
    if !crate::resourceAcquisition::fbIsValidResourceName(sName) {
        return Err(DockerContainerReadError::InvalidName);
    }
    let optionallistContainers = foptionallistReadFilteredContainers(recordDocker, "name", format!("^{sName}$")).await;
    Ok(optionallistContainers.and_then(|listContainers| {
        listContainers.iter().all(|recordContainer| recordContainer.id.as_deref().is_some_and(fbIsUsableContainerId))
            .then_some(!listContainers.is_empty())
    }))
}

/// None means the name filter was unanswered. An answered filter, including
/// an empty one, leads to inspection of only the supplied create ID.
pub(crate) async fn foptionalrecordObserveCreatedContainer(
    recordDocker: Docker, sName: &str, sCreatedContainerId: &str,
) -> Result<Option<DockerContainerObservation>, DockerContainerReadError> {
    if !fbIsLowercaseHexIdentifier(sCreatedContainerId, 64) {
        return Err(DockerContainerReadError::InvalidCreatedContainerId);
    }
    if foptionalbProbeContainerPresence(recordDocker.clone(), sName).await?.is_none() {
        return Ok(None);
    }
    let recordObservation = frecordInspectSelectedDockerContainer(recordDocker, sCreatedContainerId).await?;
    fnRequireExactContainerInspection(&recordObservation, sCreatedContainerId)?;
    Ok(Some(recordObservation))
}

fn fnRequireExactContainerInspection(
    recordObservation: &DockerContainerObservation, sExpectedId: &str,
) -> Result<(), DockerContainerReadError> {
    if let DockerContainerObservation::Present(recordSnapshot) = recordObservation {
        let sObservedId = recordSnapshot.optionalsContainerId.as_deref()
            .ok_or(DockerContainerReadError::InspectionIdentityMissing)?;
        if sObservedId != sExpectedId {
            return Err(DockerContainerReadError::InspectionIdentityMismatch);
        }
    }
    Ok(())
}

/// Fetch an exact handle once per pass, and always reload its state.
pub(crate) async fn frecordInspectRecordedTerminalContainer(
    recordDocker: &Docker, sContainerId: &str, setFetchedContainerIds: &mut BTreeSet<String>,
) -> Result<DockerContainerObservation, DockerContainerReadError> {
    if !setFetchedContainerIds.contains(sContainerId) {
        let recordInitial = frecordInspectPreparedDockerContainer(recordDocker, sContainerId).await?;
        fnRequireExactContainerInspection(&recordInitial, sContainerId)?;
        if matches!(&recordInitial, DockerContainerObservation::Absent { .. }) {
            return Ok(recordInitial);
        }
        setFetchedContainerIds.insert(sContainerId.to_owned());
    }
    let recordReloaded = frecordInspectPreparedDockerContainer(recordDocker, sContainerId).await?;
    fnRequireExactContainerInspection(&recordReloaded, sContainerId)?;
    if matches!(&recordReloaded, DockerContainerObservation::Absent { .. }) {
        setFetchedContainerIds.remove(sContainerId);
    }
    Ok(recordReloaded)
}

/// An empty successful list is an answered observation. None is inconclusive.
/// The caller supplies the selected connection and retains authority over effects.
async fn foptionallistFindContainersForReservation(
    recordDocker: Docker, sReservationId: &str,
) -> Result<Option<Vec<String>>, DockerContainerReadError> {
    if !fbIsLowercaseHexIdentifier(sReservationId, 32) {
        return Err(DockerContainerReadError::InvalidReservation);
    }
    let optionallistContainers = foptionallistReadFilteredContainers(
        recordDocker, "label", format!("{S_RESERVATION_LABEL}={sReservationId}")).await;
    Ok(optionallistContainers.and_then(|listContainers| {
        listContainers.into_iter().map(|recordContainer| {
            let dictLabels = recordContainer.labels?;
            if dictLabels.get(S_RESERVATION_LABEL).map(String::as_str) != Some(sReservationId) {
                return None;
            }
            recordContainer.id.filter(|sId| fbIsUsableContainerId(sId))
        }).collect()
    }))
}

/// Observe a label after the exact start task has closed launch admission and settled its child.
/// None means the first probe was unanswered. An empty list after a signalled child
/// means the window elapsed without a match and remains inconclusive for settlement.
/// This observation grants no authority over any later daemon or journal settlement.
pub(crate) async fn foptionallistObserveCancelledReservation(
    recordDocker: Docker, recordTask: &ReservedStartTask, recordReservation: &Arc<StartReservation>,
) -> Result<Result<Option<Vec<String>>, DockerContainerReadError>, OwnedChildRefusal> {
    let (bDirectSettlementConclusive, bWasSignalled) = recordTask.ftReadCancelledDirectSettlement(recordReservation)?;
    if !bDirectSettlementConclusive { return Err(OwnedChildRefusal::UnsettledStartChild); }
    let sReservationId = recordTask.fsBorrowReservationLabel(recordReservation)?;
    let resultFirst = foptionallistFindContainersForReservation(recordDocker.clone(), sReservationId).await;
    if bWasSignalled && matches!(&resultFirst, Ok(Some(listContainerIds)) if listContainerIds.is_empty()) {
        let recordDeadline = Instant::now() + Duration::from_secs(I_LATE_RESERVATION_WINDOW_SECONDS);
        return Ok(flistAwaitLateReservationContainer(recordDocker, sReservationId, recordDeadline).await.map(Some));
    }
    Ok(resultFirst)
}

async fn flistAwaitLateReservationContainer(
    recordDocker: Docker, sReservationId: &str, recordDeadline: Instant,
) -> Result<Vec<String>, DockerContainerReadError> {
    while Instant::now() < recordDeadline {
        tokio::time::sleep(Duration::from_millis(I_LATE_RESERVATION_POLL_MILLISECONDS)).await;
        let optionallistContainerIds = foptionallistFindContainersForReservation(recordDocker.clone(), sReservationId).await?;
        if let Some(listContainerIds) = optionallistContainerIds {
            if !listContainerIds.is_empty() { return Ok(listContainerIds); }
        }
    }
    Ok(Vec::new())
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
pub(crate) mod tests {
    use super::*;
    use crate::browserBootstrap::{BrowserBootstrapEngine, ReservationDaemonObservation};
    use crate::dockerDaemon::I_DOCKER_CLIENT_TIMEOUT_SECONDS;
    use crate::ownedChild::{OwnedChildCaptureLimits, OwnedChildTiming};
    use std::os::unix::process::ExitStatusExt;
    use tokio::io::{AsyncReadExt, AsyncWriteExt};
    use tokio::net::TcpListener;
    use tokio::process::Command;
    use tokio::sync::oneshot;
    use vaibify_domain::operationJournal::{JournalInteger, PythonString};
    use vaibify_domain::ownershipIdentity::{OwnershipIdentity, S_NO_PRIOR_OWNER};
    use vaibify_domain::resourceIdentity::{
        BrowserSessionIdentity, LeaseGeneration, LeaseIdentity, ResourceId, ResourceName,
    };
    use vaibify_runtime::ownershipRegistry::{OwnershipSnapshot, RuntimeOwnershipRegistry};

    const S_CREATED_CONTAINER_ID: &str = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";

    pub(crate) async fn ftBindContainerProtocolFixture() -> (Docker, TcpListener) {
        let recordListener = TcpListener::bind(("127.0.0.1", 0)).await.expect("container protocol listener");
        let sAddress = format!("http://{}", recordListener.local_addr().expect("actual inspection protocol address"));
        let recordDocker = Docker::connect_with_http(&sAddress, I_DOCKER_CLIENT_TIMEOUT_SECONDS, bollard::API_DEFAULT_VERSION)
            .expect("lazy inspection protocol client");
        (recordDocker, recordListener)
    }

    pub(crate) async fn ftStartContainerProtocolFixture(
        listReplies: Vec<Option<(u64, String)>>,
    ) -> (Docker, tokio::task::JoinHandle<Vec<String>>) {
        ftStartContainerProtocolWithOptions(listReplies, false, None).await
    }

    pub(crate) async fn ftStartGatedContainerProtocolFixture(
        listReplies: Vec<Option<(u64, String)>>,
    ) -> (Docker, oneshot::Receiver<String>, oneshot::Sender<()>, tokio::task::JoinHandle<Vec<String>>) {
        let (recordEntered, recordWaitEntered) = oneshot::channel();
        let (recordRelease, recordWaitRelease) = oneshot::channel();
        let (recordDocker, taskProtocol) =
            ftStartContainerProtocolWithOptions(listReplies, false, Some((recordEntered, recordWaitRelease))).await;
        (recordDocker, recordWaitEntered, recordRelease, taskProtocol)
    }

    async fn ftStartContainerProtocolWithOptions(
        listReplies: Vec<Option<(u64, String)>>, bTruncateFinalBody: bool,
        mut optionaltFinalReplyGate: Option<(oneshot::Sender<String>, oneshot::Receiver<()>)>,
    ) -> (Docker, tokio::task::JoinHandle<Vec<String>>) {
        let (recordDocker, recordListener) = ftBindContainerProtocolFixture().await;
        let taskProtocol = tokio::spawn(async move {
            let mut saRequests = Vec::new();
            let iReplyCount = listReplies.len();
            for (iIndex, optionaltReply) in listReplies.into_iter().enumerate() {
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
                let sRequestLine = sRequest.lines().next().expect("inspection request line");
                saRequests.push(sRequestLine.to_owned());
                if iIndex + 1 == iReplyCount {
                    if let Some((recordEntered, recordWaitRelease)) = optionaltFinalReplyGate.take() {
                        recordEntered.send(sRequestLine.to_owned()).expect("gate observer still waiting");
                        tokio::time::timeout(Duration::from_secs(5), recordWaitRelease)
                            .await.expect("bounded wait for final reply release").expect("gate observer released reply");
                    }
                }
                let Some((iStatus, sBody)) = optionaltReply else { continue; };
                let iContentLength = sBody.len() + usize::from(bTruncateFinalBody && iIndex + 1 == iReplyCount);
                let sReply = format!("HTTP/1.1 {iStatus} Fixture\r\nContent-Type: application/json\r\nContent-Length: {iContentLength}\r\nConnection: close\r\n\r\n{sBody}");
                tokio::time::timeout(Duration::from_secs(5), recordSocket.write_all(sReply.as_bytes()))
                    .await.expect("bounded inspection reply").expect("inspection reply write");
                recordSocket.shutdown().await.expect("inspection fixture EOF");
            }
            saRequests
        });
        (recordDocker, taskProtocol)
    }

    #[tokio::test]
    async fn fnObserveNameFilterMatchesIncludingStoppedAndRegexMatchesThroughBollard() {
        const S_NAME: &str = "fixture.name";
        let sStopped = r#"[{"Id":"opaque-stopped-id","Names":["/fixtureXname"],"State":"exited"}]"#;
        let sMultiple = r#"[{"Id":"opaque-stopped-id","Names":["/fixtureXname"],"State":"exited"},{"Id":"opaque-running-id","Names":["/fixture.name"],"State":"running"}]"#;
        for (optionaltReply, optionalbExpected) in [
            (Some((200, sStopped)), Some(true)),
            (Some((200, sMultiple)), Some(true)),
            (Some((200, "[]")), Some(false)),
            (Some((200, "null")), None),
            (Some((200, "[")), None),
            (Some((200, r#"[{"Id":"valid-id"},{}]"#)), None),
            (Some((200, r#"[{"Id":""}]"#)), None),
            (Some((200, r#"[{"Id":"first second"}]"#)), None),
            (Some((500, r#"{"message":"unavailable"}"#)), None),
            (None, None),
        ] {
            let (recordDocker, taskProtocol) = ftStartContainerProtocolFixture(vec![
                Some((200, r#"{"ApiVersion":"1.24"}"#.into())),
                optionaltReply.map(|(iStatus, sBody)| (iStatus, sBody.to_string())),
            ]).await;
            assert_eq!(foptionalbProbeContainerPresence(recordDocker, S_NAME).await, Ok(optionalbExpected));
            fnRequireReadOnlyContainerListRequests(&flistFinishContainerProtocolFixture(taskProtocol).await, 1,
                &serde_json::json!({"name": ["^fixture.name$"]}));
        }
    }

    #[tokio::test]
    async fn fnLeaveNamePresenceUnansweredWhenTheResponseBodyIsIncomplete() {
        let (recordDocker, taskProtocol) = ftStartContainerProtocolWithOptions(vec![
            Some((200, r#"{"ApiVersion":"1.24"}"#.into())), Some((200, "[]".into())),
        ], true, None).await;
        assert_eq!(foptionalbProbeContainerPresence(recordDocker, "fixture.name").await, Ok(None));
        fnRequireReadOnlyContainerListRequests(&flistFinishContainerProtocolFixture(taskProtocol).await, 1,
            &serde_json::json!({"name": ["^fixture.name$"]}));
    }

    #[tokio::test]
    async fn fnRefuseInvalidContainerNamesBeforeTheFirstRequest() {
        let (recordDocker, recordListener) = ftBindContainerProtocolFixture().await;
        for sInvalid in ["", ".leading", "fixture/name", "fixture.*", "fixture$",
            "fixture\nname", "fixtureé", "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"] {
            let futureProbe = foptionalbProbeContainerPresence(recordDocker.clone(), sInvalid);
            tokio::pin!(futureProbe);
            assert_eq!(futures_util::poll!(&mut futureProbe),
                std::task::Poll::Ready(Err(DockerContainerReadError::InvalidName)));
        }
        let futureAccept = recordListener.accept();
        tokio::pin!(futureAccept);
        assert!(futures_util::poll!(&mut futureAccept).is_pending());
    }

    fn fnRequireCreatedContainerInspectionRequests(saRequests: &[String]) {
        assert_eq!(saRequests.len(), 4);
        fnRequireReadOnlyContainerListRequests(&saRequests[..2], 1, &serde_json::json!({"name": ["^fixture.name$"]}));
        assert_eq!(saRequests[2], "GET /version HTTP/1.1");
        assert_eq!(saRequests[3], format!("GET /v1.24/containers/{S_CREATED_CONTAINER_ID}/json HTTP/1.1"));
    }

    #[tokio::test]
    async fn fnInspectTheCreatedIdAfterEitherAnsweredNameResult() {
        let sOlderContainer = r#"[{"Id":"listed-older-id","Names":["/fixture.name"]}]"#;
        for (sList, optionaljsonState, optionalbRunning) in [
            (sOlderContainer, Some(serde_json::json!({"Running": true})), Some(true)),
            (sOlderContainer, Some(serde_json::json!({"Running": false})), Some(false)),
            ("[]", Some(serde_json::json!({"Running": true})), Some(true)),
            ("[]", Some(serde_json::json!({"Running": false})), Some(false)),
            ("[]", Some(serde_json::json!({})), None),
            ("[]", None, None),
        ] {
            let (recordDocker, taskProtocol) = ftStartContainerProtocolFixture(vec![
                Some((200, r#"{"ApiVersion":"1.24"}"#.into())), Some((200, sList.into())),
                Some((200, r#"{"ApiVersion":"1.24"}"#.into())),
                Some((200, serde_json::json!({"Id": S_CREATED_CONTAINER_ID, "State": optionaljsonState}).to_string())),
            ]).await;
            let resultObservation = foptionalrecordObserveCreatedContainer(recordDocker, "fixture.name", S_CREATED_CONTAINER_ID).await;
            let Ok(Some(DockerContainerObservation::Present(recordSnapshot))) = resultObservation else {
                panic!("expected an inspection of the supplied create ID");
            };
            assert_eq!(recordSnapshot.sRequestedContainer, S_CREATED_CONTAINER_ID);
            assert_eq!(recordSnapshot.optionalsContainerId.as_deref(), Some(S_CREATED_CONTAINER_ID));
            assert_eq!(recordSnapshot.bStateBlockPresent, optionaljsonState.is_some());
            assert_eq!(recordSnapshot.optionalbRunning, optionalbRunning);
            fnRequireCreatedContainerInspectionRequests(&flistFinishContainerProtocolFixture(taskProtocol).await);
        }
    }

    #[tokio::test]
    async fn fnSkipCreatedIdInspectionWhenNamePresenceIsUnanswered() {
        for optionaltListReply in [Some((200, "{".into())), Some((503, r#"{"message":"unavailable"}"#.into())), None] {
            let (recordDocker, taskProtocol) = ftStartContainerProtocolFixture(vec![
                Some((200, r#"{"ApiVersion":"1.24"}"#.into())), optionaltListReply,
                Some((200, r#"{"ApiVersion":"1.24"}"#.into())),
                Some((200, serde_json::json!({"Id": S_CREATED_CONTAINER_ID, "State": {"Running": true}}).to_string())),
            ]).await;
            assert_eq!(foptionalrecordObserveCreatedContainer(recordDocker.clone(), "fixture.name", S_CREATED_CONTAINER_ID).await,
                Ok(None));
            assert!(matches!(frecordInspectSelectedDockerContainer(recordDocker, S_CREATED_CONTAINER_ID).await,
                Ok(DockerContainerObservation::Present(recordSnapshot)) if recordSnapshot.optionalbRunning == Some(true)));
            fnRequireCreatedContainerInspectionRequests(&flistFinishContainerProtocolFixture(taskProtocol).await);
        }
    }

    #[tokio::test]
    async fn fnKeepAbsentFailedAndWrongIdentityInspectionsDistinctForACreatedContainer() {
        for (optionaltInspectReply, resultExpected) in [
            (Some((404, r#"{"message":"not found"}"#.into())),
                Ok(Some(DockerContainerObservation::Absent { sRequestedContainer: S_CREATED_CONTAINER_ID.into() }))),
            (None, Err(DockerContainerReadError::Inspection)),
            (Some((200, r#"{"State":{"Running":true}}"#.into())), Err(DockerContainerReadError::InspectionIdentityMissing)),
            (Some((200, r#"{"Id":"fedcba9876543210fedcba9876543210fedcba9876543210fedcba9876543210","State":{"Running":true}}"#.into())),
                Err(DockerContainerReadError::InspectionIdentityMismatch)),
        ] {
            let (recordDocker, taskProtocol) = ftStartContainerProtocolFixture(vec![
                Some((200, r#"{"ApiVersion":"1.24"}"#.into())), Some((200, "[]".into())),
                Some((200, r#"{"ApiVersion":"1.24"}"#.into())), optionaltInspectReply,
            ]).await;
            assert_eq!(foptionalrecordObserveCreatedContainer(recordDocker, "fixture.name", S_CREATED_CONTAINER_ID).await,
                resultExpected);
            fnRequireCreatedContainerInspectionRequests(&flistFinishContainerProtocolFixture(taskProtocol).await);
        }
    }

    #[tokio::test]
    async fn fnRefuseInvalidCreatedContainerIdsBeforeConnecting() {
        let (recordDocker, recordListener) = ftBindContainerProtocolFixture().await;
        let sUppercase = S_CREATED_CONTAINER_ID.to_ascii_uppercase();
        for sInvalid in ["", "fixture.name", "path/to/container", &S_CREATED_CONTAINER_ID[..63], &sUppercase] {
            let futureObserve = foptionalrecordObserveCreatedContainer(recordDocker.clone(), "fixture.name", sInvalid);
            tokio::pin!(futureObserve);
            assert_eq!(futures_util::poll!(&mut futureObserve),
                std::task::Poll::Ready(Err(DockerContainerReadError::InvalidCreatedContainerId)));
        }
        let futureAccept = recordListener.accept();
        tokio::pin!(futureAccept);
        assert!(futures_util::poll!(&mut futureAccept).is_pending());
    }

    pub(crate) async fn flistFinishContainerProtocolFixture(mut taskProtocol: tokio::task::JoinHandle<Vec<String>>) -> Vec<String> {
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
            let mut listReplies = vec![Some((jsonCase["iVersionStatus"].as_u64().expect("version status"),
                jsonCase["sVersionBody"].as_str().expect("version body").to_string()))];
            if jsonCase["bExpectInspectRequest"].as_bool().expect("explicit request expectation") {
                listReplies.push(Some((jsonCase["iInspectStatus"].as_u64().expect("inspect status"),
                    jsonCase["sInspectBody"].as_str().expect("inspect body").to_string())));
            }
            let (recordDocker, taskProtocol) = ftStartContainerProtocolFixture(listReplies).await;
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

    #[tokio::test]
    async fn fnReadOnlyTheExactReservationThroughActualBollardTransport() {
        const S_RESERVATION_ID: &str = "0123456789abcdef0123456789abcdef";
        const S_STOPPED_ID: &str = "fixture-common-container-id-0123456789abcdef-stopped";
        const S_RUNNING_ID: &str = "fixture-common-container-id-0123456789abcdef-running";
        let jsonMatching = serde_json::json!([
            {"Id": S_STOPPED_ID, "State": "exited", "Labels": {"vaibify.reservation": S_RESERVATION_ID}},
            {"Id": S_RUNNING_ID, "State": "running", "Labels": {"vaibify.reservation": S_RESERVATION_ID, "other": "label"}},
        ]);
        let jsonPartlyForeign = serde_json::json!([jsonMatching[0].clone(),
            {"Id": "foreign", "Labels": {"vaibify.reservation": "fedcba9876543210fedcba9876543210"}}]);
        for (optionaltListReply, optionalsaExpected) in [
            (Some((200, jsonMatching.to_string())), Some(vec![S_STOPPED_ID.to_string(), S_RUNNING_ID.to_string()])),
            (Some((200, "[]".into())), Some(Vec::new())),
            (Some((200, "{".into())), None),
            (Some((200, "null".into())), None),
            (Some((200, jsonPartlyForeign.to_string())), None),
            (Some((200, r#"[{"Id":"other","Labels":{"other":"label"}}]"#.into())), None),
            (Some((200, r#"[{"Id":"other"}]"#.into())), None),
            (Some((200, serde_json::json!([{"Labels": {"vaibify.reservation": S_RESERVATION_ID}}]).to_string())), None),
            (Some((200, serde_json::json!([{"Id": "", "Labels": {"vaibify.reservation": S_RESERVATION_ID}}]).to_string())), None),
            (Some((200, serde_json::json!([{"Id": "  ", "Labels": {"vaibify.reservation": S_RESERVATION_ID}}]).to_string())), None),
            (Some((200, serde_json::json!([{"Id": "first second", "Labels": {"vaibify.reservation": S_RESERVATION_ID}}]).to_string())), None),
            (Some((404, r#"{"message":"not found"}"#.into())), None),
            (None, None),
        ] {
            let (recordDocker, taskProtocol) = ftStartContainerProtocolFixture(vec![
                Some((200, r#"{"ApiVersion":"1.24"}"#.into())), optionaltListReply,
            ]).await;
            assert_eq!(foptionallistFindContainersForReservation(recordDocker, S_RESERVATION_ID).await,
                Ok(optionalsaExpected));
            fnRequireReadOnlyReservationRequests(&flistFinishContainerProtocolFixture(taskProtocol).await, 1, S_RESERVATION_ID);
        }
    }

    #[tokio::test]
    async fn fnRejectUnmintedReservationLabelsBeforeConnecting() {
        let (recordDocker, recordListener) = ftBindContainerProtocolFixture().await;
        for sInvalid in ["", "a", "0123456789abcdef0123456789abcdeF",
            "0123456789abcdef0123456789abcdef\n", "0123456789abcdef0123456789abcdeg"] {
            let futureProbe = foptionallistFindContainersForReservation(recordDocker.clone(), sInvalid);
            tokio::pin!(futureProbe);
            assert_eq!(futures_util::poll!(&mut futureProbe), std::task::Poll::Ready(Err(DockerContainerReadError::InvalidReservation)));
        }
        let futureAccept = recordListener.accept();
        tokio::pin!(futureAccept);
        assert!(futures_util::poll!(&mut futureAccept).is_pending());
    }

    #[tokio::test]
    async fn fnLeaveTheReservationProbeUnansweredAfterFailedNegotiation() {
        let (recordDocker, taskProtocol) = ftStartContainerProtocolFixture(vec![Some((200, "{}".into()))]).await;
        assert_eq!(foptionallistFindContainersForReservation(recordDocker, "0123456789abcdef0123456789abcdef").await,
            Ok(None));
        assert_eq!(flistFinishContainerProtocolFixture(taskProtocol).await, ["GET /version HTTP/1.1"]);
    }

    fn ftIssueReservationObservationFixture()
        -> (RuntimeOwnershipRegistry, OwnershipSnapshot, ReservedStartTask, Arc<StartReservation>)
    {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let identityOwner = OwnershipIdentity::fidentityRecordOwnership(
            LeaseIdentity::fidentityCreateLease(S_NO_PRIOR_OWNER.into()),
            LeaseIdentity::fidentityCreateLease("fixture-lease".into()),
            LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal("7").unwrap()),
            BrowserSessionIdentity::fidentityCreateSession("fixture-browser".into()),
        );
        let (recordOwner, recordReservation) = dictRegistry.ftRecordAdoptedStart(
            ResourceName::fsCreate("fixture-owner".into()), ResourceId::fidentityCreateId("fixture-id".into()),
            identityOwner, PythonString::fsCreateFromUnicode("fixture-operation")).unwrap();
        let recordTask = ReservedStartTask::frecordIssue(
            &mut dictRegistry, &recordOwner, Arc::clone(&recordReservation)).unwrap();
        (dictRegistry, recordOwner, recordTask, recordReservation)
    }

    fn fnLaunchReservationObservationFixture(recordTask: &mut ReservedStartTask, recordReservation: &Arc<StartReservation>) {
        let mut processCommand = Command::new("/bin/sleep");
        processCommand.arg("10");
        recordTask.fnLaunchChild(recordReservation, processCommand, Vec::new(),
            OwnedChildCaptureLimits { iMaximumInputBytes: 0, iMaximumStdoutBytes: 0, iMaximumStderrBytes: 0 },
            OwnedChildTiming { optionalrecordExecutionDeadline: Some(Instant::now() + Duration::from_secs(10)),
                recordTerminateGrace: Duration::from_secs(1), recordFinalWaitGrace: Duration::from_secs(2),
                recordPipeDrainGrace: Duration::from_secs(1) }).unwrap();
    }

    fn fnRequireReadOnlyReservationRequests(saRequests: &[String], iProbeCount: usize, sReservationId: &str) {
        fnRequireReadOnlyContainerListRequests(saRequests, iProbeCount,
            &serde_json::json!({"label": [format!("vaibify.reservation={sReservationId}")]}));
    }

    pub(crate) fn fnRequireReadOnlyContainerListRequests(
        saRequests: &[String], iProbeCount: usize, jsonExpectedFilters: &serde_json::Value,
    ) {
        assert_eq!(saRequests.len(), iProbeCount * 2);
        for saPair in saRequests.chunks_exact(2) {
            assert_eq!(saPair[0], "GET /version HTTP/1.1");
            let mut iterRequest = saPair[1].split_whitespace();
            assert_eq!(iterRequest.next(), Some("GET"));
            let recordUri = iterRequest.next().unwrap().parse().unwrap();
            assert_eq!(iterRequest.next(), Some("HTTP/1.1"));
            let axum::extract::Query(dictQuery) =
                axum::extract::Query::<HashMap<String, String>>::try_from_uri(&recordUri).unwrap();
            assert_eq!(recordUri.path(), "/v1.24/containers/json");
            assert_eq!(dictQuery.get("all").map(String::as_str), Some("true"));
            let jsonFilters: serde_json::Value = serde_json::from_str(&dictQuery["filters"]).unwrap();
            assert!(jsonFilters == *jsonExpectedFilters, "the container list must use the expected exact filter");
        }
    }

    #[tokio::test]
    async fn fnObserveALateLabelAfterAnActuallySignalledChildAndAnUnavailableIntermediateReply() {
        let (_, _, mut recordTask, recordReservation) = ftIssueReservationObservationFixture();
        fnLaunchReservationObservationFixture(&mut recordTask, &recordReservation);
        recordTask.fnRequestCancel(&recordReservation).unwrap();
        let recordReceipt = recordTask.frecordSuperviseCurrent(&recordReservation).await.unwrap();
        assert!(recordReceipt.bTerminateSent);
        assert_eq!(recordReceipt.optionalprocessExit.unwrap().signal(), Some(libc::SIGTERM));
        assert_eq!(recordTask.ftReadCancelledDirectSettlement(&recordReservation), Ok((true, true)));
        let sReservationId = recordTask.fsBorrowReservationLabel(&recordReservation).unwrap();
        let tVersion = (200, r#"{"ApiVersion":"1.24"}"#.to_string());
        let tFound = (200, serde_json::json!([
            {"Id": "late-container-id", "Labels": {"vaibify.reservation": sReservationId}},
        ]).to_string());
        for (listReplies, optionalsaExpected) in [
            (vec![Some(tVersion.clone()), Some((503, r#"{"message":"offline"}"#.into()))], None),
            (vec![Some(tVersion.clone()), Some(tFound.clone())], Some(vec!["late-container-id".into()])),
            (vec![Some(tVersion.clone()), Some((200, "[]".into())),
                Some(tVersion.clone()), None, Some(tVersion.clone()), Some(tFound.clone())],
                Some(vec!["late-container-id".into()])),
        ] {
            let iProbeCount = listReplies.len() / 2;
            let (recordDocker, taskProtocol) = ftStartContainerProtocolFixture(listReplies).await;
            assert_eq!(foptionallistObserveCancelledReservation(
                recordDocker, &recordTask, &recordReservation).await, Ok(Ok(optionalsaExpected)));
            fnRequireReadOnlyReservationRequests(&flistFinishContainerProtocolFixture(taskProtocol).await, iProbeCount, sReservationId);
        }
    }

    #[tokio::test]
    async fn fnReturnAnAnsweredEmptyReservationImmediatelyWithoutASignal() {
        const S_SENTINEL_ID: &str = "fixture-container-visible-only-on-next-probe";
        let (_, _, mut recordTask, recordReservation) = ftIssueReservationObservationFixture();
        recordTask.fnRequestCancel(&recordReservation).unwrap();
        let sReservationId = recordTask.fsBorrowReservationLabel(&recordReservation).unwrap();
        let tVersion = (200, r#"{"ApiVersion":"1.24"}"#.to_string());
        let sNextReply = serde_json::json!([
            {"Id": S_SENTINEL_ID, "Labels": {"vaibify.reservation": sReservationId}},
        ]).to_string();
        let (recordDocker, taskProtocol) = ftStartContainerProtocolFixture(vec![
            Some(tVersion.clone()), Some((200, "[]".into())),
            Some(tVersion), Some((200, sNextReply)),
        ]).await;
        assert_eq!(foptionallistObserveCancelledReservation(
            recordDocker.clone(), &recordTask, &recordReservation).await,
            Ok(Ok(Some(Vec::new()))));
        assert_eq!(foptionallistFindContainersForReservation(recordDocker, sReservationId).await,
            Ok(Some(vec![S_SENTINEL_ID.to_string()])));
        fnRequireReadOnlyReservationRequests(&flistFinishContainerProtocolFixture(taskProtocol).await, 2, sReservationId);
    }

    #[tokio::test]
    async fn fnKeepSameKeyReservationLabelsDistinctAcrossTasksAndDaemonReplies() {
        let (_, _, mut recordFirstTask, recordFirstReservation) = ftIssueReservationObservationFixture();
        let (_, _, mut recordSecondTask, recordSecondReservation) = ftIssueReservationObservationFixture();
        let sFirst = recordFirstTask.fsBorrowReservationLabel(&recordFirstReservation).unwrap().to_owned();
        let sSecond = recordSecondTask.fsBorrowReservationLabel(&recordSecondReservation).unwrap().to_owned();
        assert!(sFirst != sSecond, "different attempts must have different labels");
        for sLabel in [&sFirst, &sSecond] {
            assert_eq!(sLabel.len(), 32);
            assert!(sLabel.bytes().all(|iByte| matches!(iByte, b'0'..=b'9' | b'a'..=b'f')));
        }
        assert!(matches!(recordFirstTask.fsBorrowReservationLabel(&recordSecondReservation),
            Err(OwnedChildRefusal::WrongStartReservation)));
        recordFirstTask.fnRequestCancel(&recordFirstReservation).unwrap();
        recordSecondTask.fnRequestCancel(&recordSecondReservation).unwrap();
        assert!(recordFirstTask.fsBorrowReservationLabel(&Arc::clone(&recordFirstReservation)).unwrap() == sFirst);
        assert!(recordSecondTask.fsBorrowReservationLabel(&recordSecondReservation).unwrap() == sSecond);

        let sReply = serde_json::json!([
            {"Id": "second-task-container", "Labels": {"vaibify.reservation": sSecond}},
        ]).to_string();
        for (recordTask, recordReservation, sExpectedLabel, optionalsaExpected) in [
            (&recordFirstTask, &recordFirstReservation, &sFirst, None),
            (&recordSecondTask, &recordSecondReservation, &sSecond, Some(vec!["second-task-container".to_string()])),
        ] {
            let (recordDocker, taskProtocol) = ftStartContainerProtocolFixture(vec![
                Some((200, r#"{"ApiVersion":"1.24"}"#.into())), Some((200, sReply.clone())),
            ]).await;
            assert_eq!(foptionallistObserveCancelledReservation(recordDocker, recordTask, recordReservation).await,
                Ok(Ok(optionalsaExpected)));
            fnRequireReadOnlyReservationRequests(
                &flistFinishContainerProtocolFixture(taskProtocol).await, 1, sExpectedLabel);
        }
    }

    #[tokio::test]
    async fn fnRefuseForeignOrUnsettledReservationObservationBeforeProbing() {
        let (_, _, mut recordTask, recordReservation) = ftIssueReservationObservationFixture();
        let (_, _, _, recordForeign) = ftIssueReservationObservationFixture();
        let (recordDocker, recordListener) = ftBindContainerProtocolFixture().await;
        assert_eq!(foptionallistObserveCancelledReservation(
            recordDocker.clone(), &recordTask, &recordForeign).await,
            Err(OwnedChildRefusal::WrongStartReservation));
        assert_eq!(foptionallistObserveCancelledReservation(
            recordDocker.clone(), &recordTask, &recordReservation).await,
            Err(OwnedChildRefusal::StartAdmissionOpen));
        fnLaunchReservationObservationFixture(&mut recordTask, &recordReservation);
        recordTask.fnRequestCancel(&recordReservation).unwrap();
        assert_eq!(foptionallistObserveCancelledReservation(
            recordDocker, &recordTask, &recordReservation).await,
            Err(OwnedChildRefusal::UnsettledStartChild));
        let recordReceipt = recordTask.frecordSuperviseCurrent(&recordReservation).await.unwrap();
        assert!(recordReceipt.optionalprocessExit.is_some());
        let futureAccept = recordListener.accept();
        tokio::pin!(futureAccept);
        assert!(futures_util::poll!(&mut futureAccept).is_pending());
    }

    #[tokio::test]
    async fn fnKeepAnExpiredLateReservationWindowInconclusiveWithoutProbingAgain() {
        let (mut dictRegistry, recordOwner, mut recordTask, recordReservation) = ftIssueReservationObservationFixture();
        fnLaunchReservationObservationFixture(&mut recordTask, &recordReservation);
        recordTask.fnRequestCancel(&recordReservation).unwrap();
        let recordReceipt = recordTask.frecordSuperviseCurrent(&recordReservation).await.unwrap();
        assert!(recordReceipt.bTerminateSent);
        let (recordDocker, recordListener) = ftBindContainerProtocolFixture().await;
        let futureObserve = flistAwaitLateReservationContainer(
            recordDocker, recordTask.fsBorrowReservationLabel(&recordReservation).unwrap(), Instant::now());
        tokio::pin!(futureObserve);
        let std::task::Poll::Ready(Ok(listFoundContainerIds)) = futures_util::poll!(&mut futureObserve) else {
            panic!("the expired window must return without another query");
        };
        let saFound = listFoundContainerIds.iter().map(String::as_str).collect::<Vec<_>>();
        assert!(saFound.is_empty());
        let futureAccept = recordListener.accept();
        tokio::pin!(futureAccept);
        assert!(futures_util::poll!(&mut futureAccept).is_pending());

        let mut recordDaemon = ReservationDaemonObservation::frecordCapture(
            &recordTask, &recordReservation, Some(&saFound)).unwrap();
        recordDaemon.fnRecordRecheck(&recordTask, &recordReservation, Some(&[])).unwrap();
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        assert_eq!(recordEngine.ftSettleBrowserFailedStart(
            &mut dictRegistry, &recordOwner, &recordReservation, &recordTask,
            &LeaseIdentity::fidentityCreateLease("fixture-lease".into()), recordDaemon, true), Ok((true, false)));
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordOwner), Ok(true));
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
