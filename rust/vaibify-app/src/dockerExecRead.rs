//! Read-only exec metadata; observations grant no ownership or settlement authority.
#![forbid(unsafe_code)]

pub(crate) mod terminalGroup;

use std::collections::BTreeSet;
use std::ffi::OsString;
use bollard::Docker;
use vaibify_domain::operationJournal::{
    JournalInteger, JournalRecord, JournalV1, OperationIdentity, PythonString, RecordState,
};
use crate::dockerContainerRead::{
    DockerContainerObservation, DockerContainerReadError,
    fbIsLowercaseHexIdentifier, frecordInspectRecordedTerminalContainer,
};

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
    frecordInspectPreparedDockerExec(&recordDocker, sExecIdentifier).await
}

async fn frecordInspectPreparedDockerExec(
    recordDocker: &Docker, sExecIdentifier: &str,
) -> Result<DockerExecObservation, DockerExecReadError> {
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

#[derive(Debug, PartialEq, Eq)]
pub(crate) enum DockerTerminalReadError {
    UnsupportedKind,
    UnsupportedExecId,
    UnsupportedContainerId,
    UnobservedState(RecordState),
    Exec(DockerExecReadError),
}

#[derive(Debug, PartialEq, Eq)]
pub(crate) enum DockerTerminalFollowup {
    ExecUnconfirmed,
    GroupProbeRequired(JournalInteger),
    Container(Result<DockerContainerObservation, DockerContainerReadError>),
}

#[derive(Debug, PartialEq, Eq)]
pub(crate) enum DockerTerminalAssessment {
    PreparedBeforeLaunch,
    SettledContainerStopped,
    SettledContainerAbsent,
    Busy,
    QuarantinePermanent(DockerTerminalAssessmentDetail),
    QuarantineTransient(DockerTerminalAssessmentDetail),
    OutsideProfile(DockerTerminalAssessmentDetail),
}

#[derive(Debug, PartialEq, Eq)]
pub(crate) enum DockerTerminalAssessmentDetail {
    StoredQuarantine(Option<PythonString>),
    CancellationCleanupUnproven,
    ContainerRunning,
    ContainerStateUnknown,
    ExecStateUnanswered,
    ExecRead(DockerExecReadError),
    ContainerRead(DockerContainerReadError),
    UnsupportedRecord(DockerTerminalReadError),
    MissingExecEcho,
    MismatchedExecEcho,
    GroupProbeRequired(JournalInteger),
}

fn foptionalsReadFullDockerId(optionalsIdentifier: Option<&PythonString>) -> Option<String> {
    let sIdentifier = optionalsIdentifier?.flistBorrowCodepoints().iter().copied()
        .map(char::from_u32).collect::<Option<String>>()?;
    fbIsLowercaseHexIdentifier(&sIdentifier, 64).then_some(sIdentifier)
}

/// Observe a Docker terminal record with the selected client. A group still
/// requires its own probe after the exec ends. These reads grant no authority.
pub(crate) async fn ftObserveDockerTerminal(
    recordDocker: Docker, recordTerminal: &JournalRecord,
) -> Result<(DockerExecObservation, DockerTerminalFollowup), DockerTerminalReadError> {
    flistObserveDockerTerminals(recordDocker, std::slice::from_ref(recordTerminal)).await
        .pop().expect("one result per submitted terminal record").1
}

/// Observe terminal records in submission order using one selected client.
/// The fetched handle index lives only for this pass.
pub(crate) async fn flistObserveDockerTerminals(
    recordDocker: Docker, listTerminals: &[JournalRecord],
) -> Vec<(&OperationIdentity, Result<(DockerExecObservation, DockerTerminalFollowup), DockerTerminalReadError>)> {
    flistObserveDockerTerminalRecords(recordDocker, listTerminals.iter()).await.into_iter()
        .map(|(recordTerminal, resultObservation)| (recordTerminal.fidentityBorrowOperation(), resultObservation))
        .collect()
}

async fn flistObserveDockerTerminalRecords<'journal>(
    recordDocker: Docker, iterTerminals: impl Iterator<Item = &'journal JournalRecord>,
) -> Vec<(&'journal JournalRecord, Result<(DockerExecObservation, DockerTerminalFollowup), DockerTerminalReadError>)> {
    let mut listObservations = Vec::with_capacity(iterTerminals.size_hint().0);
    let mut setFetchedContainerIds = BTreeSet::new();
    let mut optionalresultPrepared = None;
    for recordTerminal in iterTerminals {
        let tTerminal = match ftReadDockerTerminalInput(recordTerminal) {
            Ok(tTerminal) => tTerminal,
            Err(errorRead) => {
                listObservations.push((recordTerminal, Err(errorRead)));
                continue;
            }
        };
        if optionalresultPrepared.is_none() {
            optionalresultPrepared = Some(crate::dockerDaemon::frecordPrepareDockerReadClient(recordDocker.clone()).await
                .map_err(|_| DockerExecReadError::VersionNegotiation));
        }
        let resultObservation = match optionalresultPrepared.as_ref().expect("initialized for a supported record") {
            Ok(recordPrepared) => ftObservePreparedDockerTerminal(
                recordPrepared, tTerminal, &mut setFetchedContainerIds).await,
            Err(errorExec) => Err(DockerTerminalReadError::Exec(*errorExec)),
        };
        listObservations.push((recordTerminal, resultObservation));
    }
    listObservations
}

/// Assess each operation for display in Python string order.
pub(crate) async fn flistAssessDockerTerminalJournal(
    recordDocker: Docker, journalCurrent: &JournalV1,
) -> Vec<(&OperationIdentity, DockerTerminalAssessment)> {
    let mut listTerminals: Vec<_> = journalCurrent.flistBorrowOperations().iter().collect();
    listTerminals.sort_by(|recordLeft, recordRight| recordLeft.fidentityBorrowOperation().fsBorrowOperationId()
        .cmp(recordRight.fidentityBorrowOperation().fsBorrowOperationId()));
    flistObserveDockerTerminalRecords(recordDocker, listTerminals.into_iter()).await.into_iter()
        .map(|(recordTerminal, resultObservation)| ftAssessObservedDockerTerminal(recordTerminal, resultObservation))
        .collect()
}

fn ftCheckDockerExecEcho(recordExec: &DockerExecSnapshot, recordTerminal: &JournalRecord) -> (bool, bool) {
    let identityHolder = recordTerminal.fidentityBorrowHolder();
    let tExecId = (identityHolder.foptionalsBorrowDockerExecId(), recordExec.optionalsExecId.as_deref());
    let tContainerId = (identityHolder.foptionalsBorrowDockerContainerId(), recordExec.optionalsContainerId.as_deref());
    let bMissingEcho = tExecId.1.is_none() || tContainerId.1.is_none();
    let bMismatchedEcho = [tExecId, tContainerId].into_iter().any(|(optionalsRecorded, optionalsObserved)| {
        optionalsObserved.is_some_and(|sObserved| !optionalsRecorded.is_some_and(|sRecorded| sRecorded.fbEqualsUnicode(sObserved)))
    });
    (bMissingEcho, bMismatchedEcho)
}

fn ftAssessObservedDockerTerminal(
    recordTerminal: &JournalRecord,
    resultObservation: Result<(DockerExecObservation, DockerTerminalFollowup), DockerTerminalReadError>,
) -> (&OperationIdentity, DockerTerminalAssessment) {
    use DockerTerminalAssessment::*;
    use DockerTerminalAssessmentDetail::*;

    let identityOperation = recordTerminal.fidentityBorrowOperation();
    let recordState = recordTerminal.frecordReadState();
    if recordState == RecordState::NeedsReconciliation {
        return (identityOperation, QuarantinePermanent(StoredQuarantine(recordTerminal.foptionalsBorrowNote().cloned())));
    }
    if !recordTerminal.fsBorrowKind().fbEqualsUnicode("terminal") {
        return (identityOperation, OutsideProfile(UnsupportedRecord(DockerTerminalReadError::UnsupportedKind)));
    }
    if recordState == RecordState::Prepared {
        return (identityOperation, PreparedBeforeLaunch);
    }
    let (recordExec, recordFollowup) = match resultObservation {
        Ok(tObservation) => tObservation,
        Err(DockerTerminalReadError::Exec(_)) if recordState == RecordState::CancelRequested =>
            return (identityOperation, QuarantinePermanent(CancellationCleanupUnproven)),
        Err(DockerTerminalReadError::Exec(errorExec)) =>
            return (identityOperation, QuarantineTransient(ExecRead(errorExec))),
        Err(errorRead) => return (identityOperation, OutsideProfile(UnsupportedRecord(errorRead))),
    };
    if let DockerExecObservation::Present(recordExec) = &recordExec {
        let (bMissingEcho, bMismatchedEcho) = ftCheckDockerExecEcho(recordExec, recordTerminal);
        if bMismatchedEcho {
            return (identityOperation, OutsideProfile(MismatchedExecEcho));
        }
        if bMissingEcho {
            return (identityOperation, OutsideProfile(MissingExecEcho));
        }
        if recordExec.optionalbRunning == Some(true) {
            return (identityOperation, Busy);
        }
    }
    let recordAssessment = match recordFollowup {
        DockerTerminalFollowup::Container(Err(errorContainer)) if matches!(errorContainer,
            DockerContainerReadError::InspectionIdentityMissing | DockerContainerReadError::InspectionIdentityMismatch) =>
            OutsideProfile(ContainerRead(errorContainer)),
        _ if recordState == RecordState::CancelRequested => QuarantinePermanent(CancellationCleanupUnproven),
        DockerTerminalFollowup::ExecUnconfirmed => QuarantineTransient(ExecStateUnanswered),
        DockerTerminalFollowup::GroupProbeRequired(iGroup) => OutsideProfile(GroupProbeRequired(iGroup)),
        DockerTerminalFollowup::Container(Err(errorContainer)) => QuarantineTransient(ContainerRead(errorContainer)),
        DockerTerminalFollowup::Container(Ok(recordContainer)) => match recordContainer {
            DockerContainerObservation::Present(recordSnapshot) if recordSnapshot.optionalbRunning == Some(true) =>
                QuarantinePermanent(ContainerRunning),
            DockerContainerObservation::Present(recordSnapshot) if recordSnapshot.optionalbRunning.is_none() =>
                QuarantinePermanent(ContainerStateUnknown),
            DockerContainerObservation::Absent { .. } => SettledContainerAbsent,
            DockerContainerObservation::Present(_) => SettledContainerStopped,
        },
    };
    (identityOperation, recordAssessment)
}

fn ftReadDockerTerminalInput(
    recordTerminal: &JournalRecord,
) -> Result<(String, String, Option<&JournalInteger>), DockerTerminalReadError> {
    if !recordTerminal.fsBorrowKind().fbEqualsUnicode("terminal") {
        return Err(DockerTerminalReadError::UnsupportedKind);
    }
    let recordState = recordTerminal.frecordReadState();
    if matches!(recordState, RecordState::Prepared | RecordState::NeedsReconciliation) {
        return Err(DockerTerminalReadError::UnobservedState(recordState));
    }
    let identityHolder = recordTerminal.fidentityBorrowHolder();
    let sExecId = foptionalsReadFullDockerId(identityHolder.foptionalsBorrowDockerExecId())
        .ok_or(DockerTerminalReadError::UnsupportedExecId)?;
    let sContainerId = foptionalsReadFullDockerId(identityHolder.foptionalsBorrowDockerContainerId())
        .ok_or(DockerTerminalReadError::UnsupportedContainerId)?;
    let optionaliGroup = identityHolder.foptionaliBorrowHolderProcessGroup().filter(|iGroup| {
        matches!(iGroup.fsBorrowCanonicalDecimal().as_bytes().first().copied(), Some(b'1'..=b'9'))
    });
    Ok((sExecId, sContainerId, optionaliGroup))
}

async fn ftObservePreparedDockerTerminal(
    recordDocker: &Docker, tTerminal: (String, String, Option<&JournalInteger>),
    setFetchedContainerIds: &mut BTreeSet<String>,
) -> Result<(DockerExecObservation, DockerTerminalFollowup), DockerTerminalReadError> {
    let (sExecId, sContainerId, optionaliGroup) = tTerminal;
    let recordExec = frecordInspectPreparedDockerExec(recordDocker, &sExecId).await
        .map_err(DockerTerminalReadError::Exec)?;
    if matches!(&recordExec, DockerExecObservation::Present(recordSnapshot) if recordSnapshot.optionalbRunning != Some(false)) {
        return Ok((recordExec, DockerTerminalFollowup::ExecUnconfirmed));
    }
    if let Some(iGroup) = optionaliGroup {
        return Ok((recordExec, DockerTerminalFollowup::GroupProbeRequired(iGroup.clone())));
    }
    let resultContainer = frecordInspectRecordedTerminalContainer(
        recordDocker, &sContainerId, setFetchedContainerIds).await;
    Ok((recordExec, DockerTerminalFollowup::Container(resultContainer)))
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
    use crate::journalJsonNumber::JournalIntegerDigitPolicy;
    use crate::journalJsonValue::fjsonDecodeJournalJsonValue;
    use tokio::io::{AsyncReadExt, AsyncWriteExt};
    use vaibify_domain::operationJournal::fjournalValidateDecodedJournal;

    const S_TERMINAL_EXEC_ID: &str = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    const S_TERMINAL_CONTAINER_ID: &str = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
    const S_TERMINAL_TARGET: &str = "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc";
    const S_PEER_CONTAINER_ID: &str = "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd";
    const S_EXEC_PATH: &str = "/v1.24/exec/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/json";
    const S_CONTAINER_PATH: &str = "/v1.24/containers/bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb/json";
    const S_PEER_CONTAINER_PATH: &str = "/v1.24/containers/dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd/json";
    const S_TERMINAL_SENTINEL: &str = "terminal-inspection-fixture-finished";

    async fn ftStartExecProtocolFixture(
        jsonCase: &serde_json::Value,
    ) -> (Docker, tokio::task::JoinHandle<Vec<String>>) {
        let mut listReplies = vec![(jsonCase["iVersionStatus"].as_u64().expect("version status"),
            jsonCase["sVersionBody"].as_str().expect("version body").to_string())];
        if jsonCase["bExpectInspectRequest"].as_bool().expect("explicit request expectation") {
            listReplies.push((jsonCase["iInspectStatus"].as_u64().expect("inspect status"),
                jsonCase["sInspectBody"].as_str().expect("inspect body").to_string()));
        }
        ftServeExecProtocolReplies(listReplies, None).await
    }

    async fn ftServeExecProtocolReplies(
        listReplies: Vec<(u64, String)>, optionalsaExpected: Option<Vec<String>>,
    )
        -> (Docker, tokio::task::JoinHandle<Vec<String>>)
    {
        let recordListener = tokio::net::TcpListener::bind(("127.0.0.1", 0)).await.expect("inspection protocol listener");
        let sAddress = format!("http://{}", recordListener.local_addr().expect("actual inspection protocol address"));
        let recordDocker = Docker::connect_with_http(&sAddress, I_DOCKER_CLIENT_TIMEOUT_SECONDS, bollard::API_DEFAULT_VERSION)
            .expect("lazy inspection protocol client");
        let taskProtocol = tokio::spawn(async move {
            let mut saRequests = Vec::new();
            for (iIndex, (iStatus, sBody)) in listReplies.into_iter().enumerate() {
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
                if let Some(saExpected) = &optionalsaExpected {
                    assert_eq!(sRequestLine, saExpected[iIndex], "inspection request {}", iIndex + 1);
                }
                saRequests.push(sRequestLine.to_string());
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

    fn frecordNormalizeTerminal(
        sKind: &str, optionalsExecId: Option<&str>, optionalsContainerId: Option<&str>, optionalsGroup: Option<&str>,
    ) -> JournalRecord {
        frecordNormalizeTerminalState("terminal-operation", "IN_FLIGHT", sKind, optionalsExecId, optionalsContainerId, optionalsGroup)
    }

    fn frecordNormalizeTerminalState(
        sOperationId: &str, sState: &str, sKind: &str,
        optionalsExecId: Option<&str>, optionalsContainerId: Option<&str>, optionalsGroup: Option<&str>,
    ) -> JournalRecord {
        let mut jsonRecord = serde_json::json!({
            "sState": sState, "sKind": sKind, "sTarget": S_TERMINAL_TARGET,
            "sPreparedIso": "2001-02-03T04:05:06+00:00", "sInFlightIso": "2001-02-03T04:05:07+00:00",
        });
        if optionalsExecId.is_none() && optionalsContainerId.is_none() { jsonRecord["iHolderPid"] = 17.into(); }
        if let Some(sExecId) = optionalsExecId { jsonRecord["sDockerExecId"] = sExecId.into(); }
        if let Some(sContainerId) = optionalsContainerId { jsonRecord["sDockerContainerId"] = sContainerId.into(); }
        let sRecord = jsonRecord.to_string();
        let sGroup = optionalsGroup.map_or(String::new(), |sGroup| format!(r#","iHolderProcessGroup":{sGroup}"#));
        let sJournal = format!(
            r#"{{"iSchemaVersion":1,"dictOperations":{{"{sOperationId}":{}{sGroup}}}}}}}"#,
            sRecord.strip_suffix('}').unwrap());
        fjournalReadFixtureJournal(&sJournal).flistBorrowOperations()[0].clone()
    }

    fn fjournalReadFixtureJournal(sJournal: &str) -> JournalV1 {
        let jsonJournal = fjsonDecodeJournalJsonValue(
            sJournal.as_bytes(), JournalIntegerDigitPolicy::frecordCreate(4300).unwrap()).unwrap();
        fjournalValidateDecodedJournal(&jsonJournal).unwrap()
    }

    async fn ftObserveFixtureTerminal(
        recordTerminal: &JournalRecord, listReplies: Vec<(&str, u64, String)>,
    ) -> Result<(DockerExecObservation, DockerTerminalFollowup), DockerTerminalReadError> {
        let (recordDocker, taskProtocol) = ftStartTerminalFixture(listReplies).await;
        let resultObservation = tokio::time::timeout(Duration::from_secs(5),
            ftObserveDockerTerminal(recordDocker.clone(), recordTerminal)).await;
        fnFinishTerminalFixture(recordDocker, taskProtocol).await;
        resultObservation.unwrap()
    }

    async fn ftStartTerminalFixture(listReplies: Vec<(&str, u64, String)>)
        -> (Docker, tokio::task::JoinHandle<Vec<String>>)
    {
        let mut saExpected = Vec::new();
        let mut listWireReplies = Vec::new();
        for (sPath, iStatus, sBody) in listReplies {
            saExpected.push(format!("GET {sPath} HTTP/1.1"));
            listWireReplies.push((iStatus, sBody));
        }
        saExpected.push(format!("GET /v{}.{}/_ping HTTP/1.1",
            bollard::API_DEFAULT_VERSION.major_version, bollard::API_DEFAULT_VERSION.minor_version));
        listWireReplies.push((200, S_TERMINAL_SENTINEL.into()));
        ftServeExecProtocolReplies(listWireReplies, Some(saExpected)).await
    }

    async fn fnFinishTerminalFixture(recordDocker: Docker, taskProtocol: tokio::task::JoinHandle<Vec<String>>) {
        let resultSentinel = tokio::time::timeout(Duration::from_secs(5), recordDocker.ping()).await;
        flistFinishExecProtocolFixture(taskProtocol).await;
        assert_eq!(resultSentinel.unwrap().unwrap(), S_TERMINAL_SENTINEL);
    }

    fn fsDescribeFixtureExecState(optionalbRunning: Option<bool>) -> String {
        serde_json::json!({
            "ID": S_TERMINAL_EXEC_ID, "ContainerID": S_TERMINAL_CONTAINER_ID, "Running": optionalbRunning,
        }).to_string()
    }

    fn fsDescribeFixtureContainerState(optionalbRunning: Option<bool>) -> String {
        match optionalbRunning {
            Some(bRunning) => serde_json::json!({"Id": S_TERMINAL_CONTAINER_ID, "State": {"Running": bRunning}}),
            None => serde_json::json!({"Id": S_TERMINAL_CONTAINER_ID}),
        }.to_string()
    }

    #[tokio::test]
    async fn fnAssessTheMixedPythonJournalInOperationOrderWithoutReorderingStorage() {
        use DockerTerminalAssessment::*;
        use DockerTerminalAssessmentDetail::*;

        let taCases = [
            ("PREPARED", 0, vec![], PreparedBeforeLaunch),
            ("NEEDS_RECONCILIATION", 0, vec![], QuarantinePermanent(StoredQuarantine(Some(
                PythonString::fsCreateFromUnicode("prior quarantine"))))),
            ("IN_FLIGHT", 200, vec![(200, false), (200, true)], QuarantinePermanent(ContainerRunning)),
            ("IN_FLIGHT", 404, vec![(200, true), (200, false)], SettledContainerStopped),
            ("IN_FLIGHT", 200, vec![(200, false)], SettledContainerStopped),
            ("IN_FLIGHT", 404, vec![(404, false)], SettledContainerAbsent),
            ("IN_FLIGHT", 200, vec![(200, true), (500, false)], QuarantineTransient(ContainerRead(DockerContainerReadError::Inspection))),
            ("CANCEL_REQUESTED", 404, vec![(200, false)], QuarantinePermanent(CancellationCleanupUnproven)),
            ("CANCEL_REQUESTED", 200, vec![], Busy),
            ("IN_FLIGHT", 503, vec![], QuarantineTransient(ExecRead(DockerExecReadError::Inspection))),
        ];
        let mut saRecords = Vec::new();
        let mut listExpected = Vec::new();
        let mut listReplies = vec![("/version".to_owned(), 200, r#"{"ApiVersion":"1.24"}"#.into())];
        for (iIndex, (sState, iExecStatus, listStates, recordAssessment)) in taCases.into_iter().enumerate() {
            let sOperationId = format!("{iIndex:02x}").repeat(16);
            let sExecId = sOperationId.repeat(2);
            let (sContainerId, sPath) = if matches!(iIndex, 3 | 5 | 6) {
                (S_PEER_CONTAINER_ID, S_PEER_CONTAINER_PATH)
            } else {
                (S_TERMINAL_CONTAINER_ID, S_CONTAINER_PATH)
            };
            let mut jsonRecord = serde_json::json!({
                "sState": sState, "sKind": "terminal", "sTarget": S_TERMINAL_TARGET,
                "sPreparedIso": "2001-02-03T04:05:06+00:00",
            });
            if iIndex == 1 { jsonRecord["sNote"] = "prior quarantine".into(); }
            if iIndex >= 2 {
                jsonRecord["sDockerExecId"] = sExecId.as_str().into();
                jsonRecord["sDockerContainerId"] = sContainerId.into();
                jsonRecord["sInFlightIso"] = "2001-02-03T04:05:07+00:00".into();
                let sExecReply = if iExecStatus == 200 {
                    serde_json::json!({"ID":sExecId,"ContainerID":sContainerId,"Running":iIndex == 8}).to_string()
                } else { r#"{"message":"fixture exec refusal"}"#.into() };
                listReplies.push((format!("/v1.24/exec/{sExecId}/json"), iExecStatus, sExecReply));
            }
            for (iStatus, bRunning) in listStates {
                let sContainerReply = if iStatus == 200 {
                    serde_json::json!({"Id":sContainerId,"State":{"Running":bRunning}}).to_string()
                } else { r#"{"message":"fixture container refusal"}"#.into() };
                listReplies.push((sPath.into(), iStatus, sContainerReply));
            }
            saRecords.push(format!(r#""{sOperationId}":{jsonRecord}"#));
            listExpected.push((PythonString::fsCreateFromUnicode(&sOperationId), recordAssessment));
        }
        saRecords.reverse();
        let journalCurrent = fjournalReadFixtureJournal(&format!(
            r#"{{"iSchemaVersion":1,"dictOperations":{{{}}}}}"#, saRecords.join(",")));
        let (recordDocker, taskProtocol) = ftStartTerminalFixture(listReplies.iter()
            .map(|(sPath, iStatus, sBody)| (sPath.as_str(), *iStatus, sBody.clone())).collect()).await;
        let resultAssessment = tokio::time::timeout(Duration::from_secs(5),
            flistAssessDockerTerminalJournal(recordDocker.clone(), &journalCurrent)).await;
        fnFinishTerminalFixture(recordDocker, taskProtocol).await;
        let listObserved: Vec<_> = resultAssessment.unwrap().into_iter().map(|(identityOperation, recordAssessment)|
            (identityOperation.fsBorrowOperationId().clone(), recordAssessment)).collect();
        assert_eq!(listObserved, listExpected);
        assert!(journalCurrent.flistBorrowOperations().iter().zip(listExpected.iter().rev())
            .all(|(recordOperation, (sExpectedId, _))| recordOperation.fidentityBorrowOperation().fsBorrowOperationId() == sExpectedId));
    }

    #[tokio::test]
    async fn fnAssessCancellationAndIncompleteTerminalEvidenceConservatively() {
        use DockerTerminalAssessment::*;
        use DockerTerminalAssessmentDetail::*;

        let sGroup = "9223372036854775808123";
        let sMismatchedExec = serde_json::json!({
            "ID":S_TERMINAL_TARGET, "ContainerID":S_TERMINAL_CONTAINER_ID, "Running":false,
        }).to_string();
        let taCases = [
            ("CANCEL_REQUESTED", None, 503, "{}".into(), vec![], QuarantinePermanent(CancellationCleanupUnproven)),
            ("IN_FLIGHT", None, 200, fsDescribeFixtureExecState(None), vec![], QuarantineTransient(ExecStateUnanswered)),
            ("IN_FLIGHT", None, 200, fsDescribeFixtureExecState(Some(false)),
                vec![fsDescribeFixtureContainerState(Some(false)), fsDescribeFixtureContainerState(None)],
                QuarantinePermanent(ContainerStateUnknown)),
            ("IN_FLIGHT", None, 200, r#"{"Running":false}"#.into(),
                vec![fsDescribeFixtureContainerState(Some(false)), fsDescribeFixtureContainerState(Some(false))],
                OutsideProfile(MissingExecEcho)),
            ("IN_FLIGHT", None, 200, sMismatchedExec.clone(),
                vec![fsDescribeFixtureContainerState(Some(false)), fsDescribeFixtureContainerState(Some(false))],
                OutsideProfile(MismatchedExecEcho)),
            ("CANCEL_REQUESTED", None, 200, sMismatchedExec,
                vec![fsDescribeFixtureContainerState(Some(false)), fsDescribeFixtureContainerState(Some(false))],
                OutsideProfile(MismatchedExecEcho)),
            ("CANCEL_REQUESTED", None, 200, r#"{"Running":true}"#.into(),
                vec![], OutsideProfile(MissingExecEcho)),
            ("IN_FLIGHT", Some(sGroup), 404, "{}".into(), vec![],
                OutsideProfile(GroupProbeRequired(JournalInteger::fiCreateFromDecimal(sGroup).unwrap()))),
        ];
        for (sState, optionalsGroup, iExecStatus, sExecBody, listContainers, recordExpected) in taCases {
            let recordTerminal = frecordNormalizeTerminalState(
                "evidence", sState, "terminal", Some(S_TERMINAL_EXEC_ID), Some(S_TERMINAL_CONTAINER_ID), optionalsGroup);
            let mut listReplies = vec![
                ("/version", 200, r#"{"ApiVersion":"1.24"}"#.into()), (S_EXEC_PATH, iExecStatus, sExecBody),
            ];
            listReplies.extend(listContainers.into_iter().map(|sBody| (S_CONTAINER_PATH, 200, sBody)));
            let resultObserved = ftObserveFixtureTerminal(&recordTerminal, listReplies).await;
            let (identityOperation, recordAssessment) = ftAssessObservedDockerTerminal(&recordTerminal, resultObserved);
            assert!(identityOperation.fsBorrowOperationId().fbEqualsUnicode("evidence"));
            assert_eq!(recordAssessment, recordExpected);
        }
    }

    #[tokio::test]
    async fn fnAssessJournalOnlyStatesBeforeReadingPhysicalHolderHints() {
        use DockerTerminalAssessment::*;
        use DockerTerminalAssessmentDetail::*;

        for (sState, sKind, recordExpected) in [
            ("CANCEL_REQUESTED", "terminal", OutsideProfile(UnsupportedRecord(DockerTerminalReadError::UnsupportedExecId))),
            ("PREPARED", "terminal", PreparedBeforeLaunch),
            ("NEEDS_RECONCILIATION", "terminal", QuarantinePermanent(StoredQuarantine(None))),
            ("PREPARED", "exec", OutsideProfile(UnsupportedRecord(DockerTerminalReadError::UnsupportedKind))),
        ] {
            let recordTerminal = frecordNormalizeTerminalState("host", sState, sKind, None, None, Some("17"));
            let resultObserved = ftObserveFixtureTerminal(&recordTerminal, Vec::new()).await;
            let (_, recordAssessment) = ftAssessObservedDockerTerminal(&recordTerminal, resultObserved);
            assert_eq!(recordAssessment, recordExpected);
        }
    }

    #[tokio::test]
    async fn fnKeepOnlyExactHandlesAcrossMixedTerminalReadsInOnePass() {
        let taStates = [
            ("prepared", "PREPARED", "terminal", Some(S_TERMINAL_EXEC_ID), S_TERMINAL_CONTAINER_ID),
            ("quarantined", "NEEDS_RECONCILIATION", "terminal", Some(S_TERMINAL_EXEC_ID), S_TERMINAL_CONTAINER_ID),
            ("non-terminal", "IN_FLIGHT", "exec", Some(S_TERMINAL_EXEC_ID), S_TERMINAL_CONTAINER_ID),
            ("unsupported", "IN_FLIGHT", "terminal", None, S_TERMINAL_CONTAINER_ID),
        ];
        let mut listTerminals = Vec::new();
        for (sOperation, sState, sKind, optionalsExecId, sId) in taStates {
            listTerminals.push(frecordNormalizeTerminalState(sOperation, sState, sKind, optionalsExecId, Some(sId), None));
        }
        let taSteps = [
            ("cold", S_TERMINAL_CONTAINER_ID, S_CONTAINER_PATH, vec![(200, false), (200, true)], (200, true)),
            ("peer", S_PEER_CONTAINER_ID, S_PEER_CONTAINER_PATH, vec![(200, true), (503, true)], (503, true)),
            ("warm", S_TERMINAL_CONTAINER_ID, S_CONTAINER_PATH, vec![(200, false)], (200, false)),
            ("peer-warm", S_PEER_CONTAINER_ID, S_PEER_CONTAINER_PATH, vec![(200, false)], (200, false)),
            ("unanswered", S_TERMINAL_CONTAINER_ID, S_CONTAINER_PATH, vec![(503, true)], (503, true)),
            ("warm-after-error", S_TERMINAL_CONTAINER_ID, S_CONTAINER_PATH, vec![(200, true)], (200, true)),
            ("gone", S_TERMINAL_CONTAINER_ID, S_CONTAINER_PATH, vec![(404, true)], (404, true)),
            ("still-gone", S_TERMINAL_CONTAINER_ID, S_CONTAINER_PATH, vec![(404, true)], (404, true)),
            ("recold", S_TERMINAL_CONTAINER_ID, S_CONTAINER_PATH, vec![(200, true), (200, false)], (200, false)),
        ];
        let mut listExpected = Vec::new();
        let mut listRequests = vec![("/version".to_owned(), 200, r#"{"ApiVersion":"1.24"}"#.into())];
        for (iIndex, (sOperation, sContainerId, sPath, listStates, tExpected)) in taSteps.into_iter().enumerate() {
            let sExecId = format!("{:064x}", iIndex + 1);
            listTerminals.push(frecordNormalizeTerminalState(
                sOperation, "IN_FLIGHT", "terminal", Some(&sExecId), Some(sContainerId), None));
            listRequests.push((format!("/v1.24/exec/{sExecId}/json"), 404, r#"{"message":"exec absent"}"#.into()));
            for (iStatus, bRunning) in listStates {
                let sBody = if iStatus == 200 {
                    serde_json::json!({"Id":sContainerId,"State":{"Running":bRunning}}).to_string()
                } else {
                    r#"{"message":"fixture refusal"}"#.into()
                };
                listRequests.push((sPath.into(), iStatus, sBody));
            }
            listExpected.push((sOperation, sExecId, sContainerId, tExpected));
        }
        let (recordDocker, taskProtocol) = ftStartTerminalFixture(listRequests.iter()
            .map(|(sPath, iStatus, sBody)| (sPath.as_str(), *iStatus, sBody.clone())).collect()).await;
        let resultObservations = tokio::time::timeout(Duration::from_secs(5),
            flistObserveDockerTerminals(recordDocker.clone(), &listTerminals)).await;
        fnFinishTerminalFixture(recordDocker, taskProtocol).await;
        let listObservations = resultObservations.unwrap();
        assert_eq!(listObservations.len(), listTerminals.len());
        for ((identityOperation, resultObservation), (sExpected, errorExpected)) in listObservations.iter().zip([
            ("prepared", DockerTerminalReadError::UnobservedState(RecordState::Prepared)),
            ("quarantined", DockerTerminalReadError::UnobservedState(RecordState::NeedsReconciliation)),
            ("non-terminal", DockerTerminalReadError::UnsupportedKind),
            ("unsupported", DockerTerminalReadError::UnsupportedExecId),
        ]) {
            assert!(identityOperation.fsBorrowOperationId().fbEqualsUnicode(sExpected));
            assert_eq!(resultObservation.as_ref().unwrap_err(), &errorExpected);
        }
        for ((identityOperation, resultObservation), (sExpected, sExecId, sContainerId, (iStatus, bRunning)))
            in listObservations.into_iter().skip(4).zip(listExpected)
        {
            assert!(identityOperation.fsBorrowOperationId().fbEqualsUnicode(sExpected));
            let (recordExec, recordFollowup) = resultObservation.unwrap();
            assert_eq!(recordExec, DockerExecObservation::Absent { sRequestedExec: sExecId });
            match iStatus {
                200 => assert!(matches!(recordFollowup,
                    DockerTerminalFollowup::Container(Ok(DockerContainerObservation::Present(recordContainer)))
                    if recordContainer.sRequestedContainer == sContainerId && recordContainer.optionalbRunning == Some(bRunning))),
                404 => assert_eq!(recordFollowup, DockerTerminalFollowup::Container(Ok(
                    DockerContainerObservation::Absent { sRequestedContainer: sContainerId.into() }))),
                _ => assert_eq!(recordFollowup, DockerTerminalFollowup::Container(Err(DockerContainerReadError::Inspection))),
            }
        }
    }

    #[tokio::test]
    async fn fnKeepSkippedPassesOfflineAndFreshClientsCold() {
        let listSkipped = [
            frecordNormalizeTerminalState("prepared", "PREPARED", "terminal",
                Some(S_TERMINAL_EXEC_ID), Some(S_TERMINAL_CONTAINER_ID), None),
            frecordNormalizeTerminalState("quarantined", "NEEDS_RECONCILIATION", "terminal",
                Some(S_TERMINAL_EXEC_ID), Some(S_TERMINAL_CONTAINER_ID), None),
        ];
        let (recordDocker, taskProtocol) = ftStartTerminalFixture(Vec::new()).await;
        let resultSkipped = tokio::time::timeout(Duration::from_secs(5),
            flistObserveDockerTerminals(recordDocker.clone(), &listSkipped)).await;
        fnFinishTerminalFixture(recordDocker, taskProtocol).await;
        let listObserved = resultSkipped.unwrap();
        assert!(matches!(&listObserved[0].1, Err(DockerTerminalReadError::UnobservedState(RecordState::Prepared))));
        assert!(matches!(&listObserved[1].1, Err(DockerTerminalReadError::UnobservedState(RecordState::NeedsReconciliation))));

        let listTerminals = [frecordNormalizeTerminalState("cancelled", "CANCEL_REQUESTED", "terminal",
            Some(S_TERMINAL_EXEC_ID), Some(S_TERMINAL_CONTAINER_ID), None)];
        for bRunning in [false, true] {
            let (recordDocker, taskProtocol) = ftStartTerminalFixture(vec![
                ("/version", 200, r#"{"ApiVersion":"1.24"}"#.into()),
                (S_EXEC_PATH, 404, r#"{"message":"exec absent"}"#.into()),
                (S_CONTAINER_PATH, 200, fsDescribeFixtureContainerState(Some(!bRunning))),
                (S_CONTAINER_PATH, 200, fsDescribeFixtureContainerState(Some(bRunning))),
            ]).await;
            let resultObserved = tokio::time::timeout(Duration::from_secs(5),
                flistObserveDockerTerminals(recordDocker.clone(), &listTerminals)).await;
            fnFinishTerminalFixture(recordDocker, taskProtocol).await;
            let listObserved = resultObserved.unwrap();
            assert!(matches!(&listObserved[0].1,
                Ok((DockerExecObservation::Absent { .. }, DockerTerminalFollowup::Container(Ok(
                    DockerContainerObservation::Present(recordContainer)))))
                if recordContainer.optionalbRunning == Some(bRunning)));
        }
    }

    #[tokio::test]
    async fn fnRetainVersionFailureForEachSupportedRecordInThePass() {
        let listTerminals = [
            frecordNormalizeTerminalState("first", "IN_FLIGHT", "terminal",
                Some(S_TERMINAL_EXEC_ID), Some(S_TERMINAL_CONTAINER_ID), None),
            frecordNormalizeTerminalState("second", "IN_FLIGHT", "terminal",
                Some(S_TERMINAL_EXEC_ID), Some(S_PEER_CONTAINER_ID), None),
        ];
        let (recordDocker, taskProtocol) = ftStartTerminalFixture(vec![
            ("/version", 503, r#"{"message":"daemon unavailable"}"#.into()),
        ]).await;
        let resultObserved = tokio::time::timeout(Duration::from_secs(5),
            flistObserveDockerTerminals(recordDocker.clone(), &listTerminals)).await;
        fnFinishTerminalFixture(recordDocker, taskProtocol).await;
        let listObserved = resultObserved.unwrap();
        assert_eq!(listObserved.len(), 2);
        for (identityOperation, resultObservation) in listObserved {
            assert!(listTerminals.iter().any(|recordTerminal| recordTerminal.fidentityBorrowOperation() == identityOperation));
            assert_eq!(resultObservation, Err(DockerTerminalReadError::Exec(DockerExecReadError::VersionNegotiation)));
        }
    }

    #[tokio::test]
    async fn fnRefuseUnsupportedTerminalRecordsBeforeAnyDaemonRead() {
        let sUppercase = S_TERMINAL_EXEC_ID.to_ascii_uppercase();
        for (sKind, optionalsExecId, optionalsContainerId, errorExpected) in [
            ("exec", Some(S_TERMINAL_EXEC_ID), Some(S_TERMINAL_CONTAINER_ID), DockerTerminalReadError::UnsupportedKind),
            ("terminal", None, None, DockerTerminalReadError::UnsupportedExecId),
            ("terminal", Some(sUppercase.as_str()), Some(S_TERMINAL_CONTAINER_ID), DockerTerminalReadError::UnsupportedExecId),
            ("terminal", Some("aaaa"), Some(S_TERMINAL_CONTAINER_ID), DockerTerminalReadError::UnsupportedExecId),
            ("terminal", Some(S_TERMINAL_EXEC_ID), None, DockerTerminalReadError::UnsupportedContainerId),
            ("terminal", Some(S_TERMINAL_EXEC_ID), Some("alias/path"), DockerTerminalReadError::UnsupportedContainerId),
        ] {
            let recordTerminal = frecordNormalizeTerminal(sKind, optionalsExecId, optionalsContainerId, Some("17"));
            assert_eq!(ftObserveFixtureTerminal(&recordTerminal, Vec::new()).await, Err(errorExpected));
        }
    }

    #[tokio::test]
    async fn fnStopOnUnresolvedExecAndRequireTheRecordedGroupAfterExit() {
        let sGroup = "9223372036854775808123";
        let recordTerminal = frecordNormalizeTerminal(
            "terminal", Some(S_TERMINAL_EXEC_ID), Some(S_TERMINAL_CONTAINER_ID), Some(sGroup));
        for (iStatus, sBody, optionalbRunning) in [
            (200, fsDescribeFixtureExecState(Some(true)), Some(true)),
            (200, r#"{"ExitCode":0}"#.into(), None),
            (200, fsDescribeFixtureExecState(Some(false)), Some(false)),
            (404, r#"{"message":"exec absent"}"#.into(), None),
            (503, r#"{"message":"backend unavailable"}"#.into(), None),
        ] {
            let resultObservation = ftObserveFixtureTerminal(&recordTerminal, vec![
                ("/version", 200, r#"{"ApiVersion":"1.24"}"#.into()), (S_EXEC_PATH, iStatus, sBody),
            ]).await;
            match iStatus {
                404 => assert!(matches!(resultObservation,
                    Ok((DockerExecObservation::Absent { sRequestedExec },
                        DockerTerminalFollowup::GroupProbeRequired(iGroup)))
                    if sRequestedExec == S_TERMINAL_EXEC_ID && iGroup.fsBorrowCanonicalDecimal() == sGroup)),
                503 => assert_eq!(resultObservation, Err(DockerTerminalReadError::Exec(DockerExecReadError::Inspection))),
                _ => match resultObservation.unwrap() {
                    (DockerExecObservation::Present(recordExec), DockerTerminalFollowup::GroupProbeRequired(iGroup)) => {
                        assert_eq!(optionalbRunning, Some(false));
                        assert_eq!(recordExec.optionalbRunning, Some(false));
                        assert_eq!(recordExec.optionalsExecId.as_deref(), Some(S_TERMINAL_EXEC_ID));
                        assert_eq!(recordExec.optionalsContainerId.as_deref(), Some(S_TERMINAL_CONTAINER_ID));
                        assert_eq!(iGroup.fsBorrowCanonicalDecimal(), sGroup);
                    }
                    (DockerExecObservation::Present(recordExec), DockerTerminalFollowup::ExecUnconfirmed) => {
                        assert_ne!(optionalbRunning, Some(false));
                        assert_eq!(recordExec.optionalbRunning, optionalbRunning);
                    }
                    (recordExec, recordFollowup) => panic!("unexpected observations: {recordExec:?} {recordFollowup:?}"),
                },
            }
        }
    }

    #[tokio::test]
    async fn fnObserveTheDecisiveColdReloadOfTheRecordedContainer() {
        for (optionalsGroup, optionalbFirst, optionalbReloaded) in [
            (None, Some(false), Some(true)),
            (Some("0"), Some(true), Some(false)),
            (Some("-1"), Some(false), None),
        ] {
            let recordTerminal = frecordNormalizeTerminal(
                "terminal", Some(S_TERMINAL_EXEC_ID), Some(S_TERMINAL_CONTAINER_ID), optionalsGroup);
            let (recordExec, recordFollowup) = ftObserveFixtureTerminal(&recordTerminal, vec![
                ("/version", 200, r#"{"ApiVersion":"1.24"}"#.into()),
                (S_EXEC_PATH, 404, r#"{"message":"exec absent"}"#.into()),
                (S_CONTAINER_PATH, 200, fsDescribeFixtureContainerState(optionalbFirst)),
                (S_CONTAINER_PATH, 200, fsDescribeFixtureContainerState(optionalbReloaded)),
            ]).await.unwrap();
            assert!(matches!(recordExec, DockerExecObservation::Absent { .. }));
            assert!(matches!(recordFollowup,
                DockerTerminalFollowup::Container(Ok(DockerContainerObservation::Present(recordContainer)))
                if recordContainer.sRequestedContainer == S_TERMINAL_CONTAINER_ID
                    && recordContainer.optionalsContainerId.as_deref() == Some(S_TERMINAL_CONTAINER_ID)
                    && recordContainer.optionalbRunning == optionalbReloaded));
        }
    }

    #[tokio::test]
    async fn fnDistinguishContainerDisappearanceFailuresAndUnboundReplies() {
        let recordTerminal = frecordNormalizeTerminal("terminal", Some(S_TERMINAL_EXEC_ID), Some(S_TERMINAL_CONTAINER_ID), None);
        for (iStatus, sBody, optionalerrorExpected) in [
            (404, r#"{"message":"container absent"}"#.into(), None),
            (503, r#"{"message":"backend unavailable"}"#.into(), Some(DockerContainerReadError::Inspection)),
            (200, r#"{"State":{"Running":false}}"#.into(), Some(DockerContainerReadError::InspectionIdentityMissing)),
            (200, serde_json::json!({"Id": S_TERMINAL_TARGET, "State": {"Running": false}}).to_string(),
                Some(DockerContainerReadError::InspectionIdentityMismatch)),
        ] {
            for bAtReload in [false, true] {
                let mut listReplies = vec![
                    ("/version", 200, r#"{"ApiVersion":"1.24"}"#.into()),
                    (S_EXEC_PATH, 200, fsDescribeFixtureExecState(Some(false))),
                ];
                if bAtReload {
                    listReplies.push((S_CONTAINER_PATH, 200, fsDescribeFixtureContainerState(Some(true))));
                }
                listReplies.push((S_CONTAINER_PATH, iStatus, sBody.clone()));
                let (_, recordFollowup) = ftObserveFixtureTerminal(&recordTerminal, listReplies).await.unwrap();
                let resultExpected = match optionalerrorExpected {
                    Some(errorExpected) => Err(errorExpected),
                    None => Ok(DockerContainerObservation::Absent { sRequestedContainer: S_TERMINAL_CONTAINER_ID.into() }),
                };
                assert_eq!(recordFollowup, DockerTerminalFollowup::Container(resultExpected));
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
