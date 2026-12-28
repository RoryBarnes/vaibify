//! Native bootstrap HTTP subset over the same production issuer/store.
//! The caller owns listener selection, launch transport and all other hub authorities.
#![forbid(unsafe_code)]

use std::fmt;
use std::future::Future;
use std::io;
use std::pin::Pin;
use std::sync::Arc;
use axum::body::to_bytes;
use axum::extract::Request;
use axum::http::{HeaderValue, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::routing::post;
use axum::{Json, Router};
use tokio::net::TcpListener;
use tokio::sync::{broadcast, Mutex};
use tokio::sync::oneshot::Receiver;
use tokio::task::{JoinError, JoinHandle};
use vaibify_domain::operationJournal::DecodedJournalValue;
use vaibify_domain::resourceIdentity::{LeaseIdentity, ResourceName};
use vaibify_runtime::ownershipRegistry::{
    BrowserConnection, BrowserLane, OwnershipRegistryError, OwnershipSnapshot, RuntimeOwnershipRegistry,
};
use crate::browserBootstrap::{
    BrowserBootstrapEngine, BrowserBootstrapError, BrowserConnectionError, BrowserStartCancelReport,
};
use crate::hostHeaderBoundary::fbIsAllowedHostHeader;
use crate::journalJsonNumber::JournalIntegerDigitPolicy;
use crate::journalJsonValue::fbHasPythonJsonTruth;
use crate::requestJsonEncoding::fjsonDecodeRequestJsonBytes;

pub enum NativeBootstrapHttpError {
    Listener(io::Error),
    UnexpectedListener,
    Completion { optionalerrorServe: Option<io::Error>, optionalerrorClose: Option<BrowserBootstrapError> },
}
impl fmt::Debug for NativeBootstrapHttpError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str(match self {
            Self::Listener(_) => "Listener", Self::UnexpectedListener => "UnexpectedListener",
            Self::Completion { .. } => "Completion",
        })
    }
}

fn foptionalsReadPostedCapability(baBody: &[u8], recordPolicy: JournalIntegerDigitPolicy)
    -> Result<Option<String>, ()>
{
    let Ok(jsonBody) = fjsonDecodeRequestJsonBytes(baBody, recordPolicy) else { return Ok(None); };
    let DecodedJournalValue::Object(dictBody) = &jsonBody else {
        return if fbHasPythonJsonTruth(&jsonBody) { Err(()) } else { Ok(None) };
    };
    match dictBody.foptionaljsonFind("sCapability") {
        Some(DecodedJournalValue::String(sCapability)) => {
            if sCapability.flistBorrowCodepoints().iter().any(|&iCodepoint| iCodepoint > 127) { return Ok(None); }
            let baAscii: Vec<u8> = sCapability.flistBorrowCodepoints().iter().map(|&iCodepoint| iCodepoint as u8).collect();
            Ok(Some(String::from_utf8(baAscii).expect("checked ASCII capability")))
        }
        Some(DecodedJournalValue::Array(_)) | Some(DecodedJournalValue::Object(_)) => Err(()),
        _ => Ok(None),
    }
}

fn frecordJsonError(iStatus: u16, sDetail: &str) -> Response {
    (StatusCode::from_u16(iStatus).expect("fixed HTTP status"), Json(serde_json::json!({"detail":sDetail}))).into_response()
}

pub(crate) enum BrowserContainerRead<'read> {
    Owned { recordOwner: OwnershipSnapshot, sContainerId: &'read str },
    Refused(Response),
    AgentLaneRequired,
}

impl BrowserContainerRead<'_> {
    /// Answer from the sampler without a second owner lookup or daemon call.
    /// An agent request has no browser response.
    pub(crate) fn foptionalrecordBuildMemoryResponse(
        self, recordMemory: &crate::containerMemory::ContainerMemoryStore, sNowIso: &str,
        fbIsHostProject: impl Fn(&ResourceName) -> bool,
    ) -> Result<Option<Response>, crate::cgroupMemory::CgroupMemoryError> {
        match self {
            Self::Owned { recordOwner, sContainerId } => {
                let recordReport = recordMemory.frecordDescribeMemoryForTarget(
                    Some(&recordOwner), sContainerId, sNowIso, fbIsHostProject,
                )?;
                Ok(Some(Json(recordReport).into_response()))
            }
            Self::Refused(recordResponse) => Ok(Some(recordResponse)),
            Self::AgentLaneRequired => Ok(None),
        }
    }
}

/// Only for ordinary monitor GETs after the common request checks. An
/// agent presentation stays with its own authority even on a browser request.
pub(crate) fn frecordCheckMonitorRead<'read>(
    recordEngine: &BrowserBootstrapEngine, dictRegistry: &'read RuntimeOwnershipRegistry,
    recordRequest: &Request, sContainerId: &'read str, bIsHub: bool,
) -> Result<BrowserContainerRead<'read>, BrowserConnectionError> {
    let dictHeaders = recordRequest.headers();
    if dictHeaders.get("x-vaibify-session").is_some_and(|sValue| !sValue.as_bytes().is_empty()) {
        return Ok(BrowserContainerRead::AgentLaneRequired);
    }
    let sCredential = dictHeaders.get("x-session-token").and_then(|sValue| sValue.to_str().ok()).unwrap_or("");
    let sLease = dictHeaders.get("x-vaibify-lease").and_then(|sValue| sValue.to_str().ok()).unwrap_or("");
    let identityLease = LeaseIdentity::fidentityCreateLease(sLease.into());
    let recordRefusal = match recordEngine.foptionalrecordCheckBrowserContainerRead(
        dictRegistry, sContainerId, sCredential, &identityLease,
    ) {
        Ok(Some(recordOwner)) => return Ok(BrowserContainerRead::Owned { recordOwner, sContainerId }),
        Ok(None) if bIsHub => (StatusCode::FORBIDDEN, Json(serde_json::json!({"detail": {
            "sMessage": "This project is no longer claimed by this session. Select it again to claim it.",
            "sRefusal": "claim-required"
        }}))).into_response(),
        Ok(None) | Err(BrowserConnectionError::InvalidCredential
            | BrowserConnectionError::Owner(OwnershipRegistryError::ForeignLease)) =>
            frecordJsonError(403, "You do not hold this container's lease; claim or connect to it first."),
        Err(errorRead) => return Err(errorRead),
    };
    Ok(BrowserContainerRead::Refused(recordRefusal))
}

fn frecordBuildStartPollError(optionalsName: Option<&str>, sMessage: &str) -> Response {
    #[derive(serde::Serialize)]
    struct StartPollError<'a> {
        #[serde(rename = "sName", skip_serializing_if = "Option::is_none")]
        optionalsName: Option<&'a str>,
        #[serde(rename = "sState", skip_serializing_if = "Option::is_none")]
        optionalsState: Option<&'static str>,
        sMessage: &'a str,
        #[serde(rename = "detail")]
        jsonDetail: serde_json::Value,
    }
    let recordStatus = if optionalsName.is_some() { StatusCode::NOT_FOUND } else { StatusCode::FORBIDDEN };
    (recordStatus, Json(StartPollError { optionalsName, optionalsState: optionalsName.map(|_| "NONE"),
        sMessage, jsonDetail: serde_json::json!({"sMessage": sMessage}) })).into_response()
}

/// Render poll results that need no live lease and carry all required fields.
/// An unissued reservation has no browser-visible result yet.
pub(crate) fn foptionalrecordBuildStartPollResponse(
    sName: &ResourceName, recordPoll: &vaibify_runtime::ownershipRegistry::StartPollObservation,
) -> Option<Response> {
    use vaibify_runtime::ownershipRegistry::StartPollObservation::*;

    #[derive(serde::Serialize)]
    struct PendingStartBody<'a> {
        sName: &'a str,
        sState: &'static str,
        sReservationId: &'a str,
        bHeartbeatStale: bool,
    }
    #[derive(serde::Serialize)]
    struct FailedStartBody<'a> {
        sName: &'a str,
        sState: &'static str,
        sReservationId: &'a str,
        sError: &'a str,
        bQuarantined: bool,
    }
    #[derive(serde::Serialize)]
    struct ReleasedStartBody<'a> {
        sName: &'a str,
        sState: &'static str,
        sReservationId: &'a str,
        sContainerId: &'a str,
        sLeaseId: &'static str,
        sMessage: String,
    }

    let sName = sName.fsBorrowName();
    Some(match recordPoll {
        UnknownSession => frecordBuildStartPollError(None, "Unknown browser session."),
        Denied => frecordBuildStartPollError(None,
            &format!("The start of '{sName}' belongs to another browser session.")),
        MissingResult => frecordBuildStartPollError(Some(sName),
            &format!("No start has been requested for '{sName}'.")),
        Pending { optionalsReservationLabel: Some(sLabel), bHeartbeatStale } => Json(PendingStartBody {
            sName, sState: "PENDING", sReservationId: sLabel, bHeartbeatStale: *bHeartbeatStale,
        }).into_response(),
        SucceededReleased { sReservationLabel, sCreatedContainerId } => Json(ReleasedStartBody {
            sName, sState: "SUCCEEDED", sReservationId: sReservationLabel, sContainerId: sCreatedContainerId,
            sLeaseId: "", sMessage: format!("Container '{sName}' started, but its ownership was released before you collected the result; claim it from the dashboard."),
        }).into_response(),
        Failed { sReservationLabel, bQuarantined, optionalsSafeError: Some(sError) } => Json(FailedStartBody {
            sName, sState: "FAILED", sReservationId: sReservationLabel, sError, bQuarantined: *bQuarantined,
        }).into_response(),
        Pending { optionalsReservationLabel: None, .. } | Failed { optionalsSafeError: None, .. }
            | SucceededCurrent { .. } | Owned { .. } => return None,
    })
}

fn frecordBuildStartRefusalBody(sName: &str, sMessage: &str, optionalsAction: Option<&str>) -> Response {
    #[derive(serde::Serialize)]
    struct StartDetail<'a> {
        sMessage: &'a str,
        #[serde(rename = "sAction", skip_serializing_if = "Option::is_none")]
        optionalsAction: Option<&'a str>,
    }
    #[derive(serde::Serialize)]
    struct StartRefusal<'a> {
        sName: &'a str,
        #[serde(flatten)]
        recordFields: &'a StartDetail<'a>,
        #[serde(rename = "detail")]
        recordDetail: &'a StartDetail<'a>,
    }
    let recordDetail = StartDetail { sMessage, optionalsAction };
    Json(StartRefusal { sName, recordFields: &recordDetail, recordDetail: &recordDetail }).into_response()
}

pub(crate) fn frecordBuildDockerStartRefusal(recordRefusal: &crate::dockerContainerRead::DockerStartRefusal) -> Response {
    use crate::dockerContainerRead::DockerStartRefusal::*;
    let recordBody = match recordRefusal {
        AlreadyRunning(sName) => frecordBuildStartRefusalBody(sName.fsBorrowName(), &format!(
            "Container '{}' is already running, so there is nothing to start. Open it from the dashboard, \
             or stop it first if you mean to start a fresh one.", sName.fsBorrowName()), None),
        MissingImage(sName) => frecordBuildStartRefusalBody(sName.fsBorrowName(), &format!(
            "The image for '{}' has not been built yet, so there is nothing to start. Click its tile to build it, \
             or choose Rebuild from its ⋮ menu.", sName.fsBorrowName()), Some("build")),
    };
    (StatusCode::CONFLICT, recordBody).into_response()
}

fn frecordBuildStartAcceptance(sName: &ResourceName, sReservationId: &str, bAlreadyStarting: bool) -> Response {
    #[derive(serde::Serialize)]
    struct StartAcceptance<'a> {
        sName: &'a str,
        sReservationId: &'a str,
        sStatusPath: String,
        bAlreadyStarting: bool,
    }

    let sName = sName.fsBorrowName();
    (StatusCode::ACCEPTED, Json(StartAcceptance {
        sName, sReservationId, sStatusPath: format!("/api/containers/{sName}/start-status"), bAlreadyStarting,
    })).into_response()
}

/// Keep the accepted task's original label even if settlement precedes its first reply.
pub(crate) fn foptionalrecordBuildSupervisedStartResponse(
    recordControl: &crate::ownedChild::ReservedStartControl,
) -> Option<Response> {
    let (sName, sLabel) = recordControl.foptionaltBorrowSupervisedStart()?;
    Some(frecordBuildStartAcceptance(sName, sLabel, false))
}

/// Render only decided retry outcomes. An absent reply never authorizes a new Start.
pub(crate) fn foptionalrecordBuildStartRetryResponse(
    sName: &ResourceName, recordRetry: &vaibify_runtime::ownershipRegistry::StartRetryObservation,
) -> Option<Response> {
    use vaibify_runtime::ownershipRegistry::StartRetryObservation::*;

    let sProject = sName.fsBorrowName();
    let sMessage = match recordRetry {
        AlreadyPending { optionalsReservationLabel: Some(sLabel) } =>
            return Some(frecordBuildStartAcceptance(sName, sLabel, true)),
        ForeignPending => format!("Container '{sProject}' is in use in another browser session."),
        UnacknowledgedFailure => format!(concat!(
            "The previous start of '{sProject}' failed and has not been ",
            "acknowledged. Read its outcome from the start-status poll, then ",
            "start it again as an explicit new attempt.",
        ), sProject = sProject),
        MissingSession | NoPriorFailure | AlreadyPending { optionalsReservationLabel: None } => return None,
    };
    Some((StatusCode::CONFLICT, frecordBuildStartRefusalBody(sProject, &sMessage, None)).into_response())
}

/// Only explicit Cancel refusals have a public reply. A stale internal handle does not establish absence.
pub(crate) fn foptionalrecordBuildStartCancelRefusal(
    sName: &ResourceName, errorCancel: &BrowserConnectionError,
) -> Option<Response> {
    let sName = sName.fsBorrowName();
    let (recordStatus, sMessage) = match errorCancel {
        BrowserConnectionError::Owner(OwnershipRegistryError::ForeignLease) => {
            // The route returns json.dumps spacing and a single string detail before the handler runs.
            let sBody = r#"{"detail": "You do not hold this container's lease; claim or connect to it first."}"#;
            return Some((StatusCode::FORBIDDEN, [("content-type", "application/json")], sBody).into_response());
        }
        BrowserConnectionError::NoStartInProgress => (StatusCode::CONFLICT,
            format!("No start is in progress for '{sName}'.")),
        BrowserConnectionError::ForeignStartSession => (StatusCode::FORBIDDEN,
            "Only the session that started this container may cancel its start.".to_owned()),
        BrowserConnectionError::StaleStartLabel => (StatusCode::CONFLICT,
            "That start has already finished; a newer one is in progress and a stale cancel may not touch it.".to_owned()),
        _ => return None,
    };
    Some((recordStatus, frecordBuildStartRefusalBody(sName, &sMessage, None)).into_response())
}

/// Render the authorized reply from the original Start, even after its name is reused.
pub(crate) fn frecordBuildStartCancelResponse(recordReport: &BrowserStartCancelReport) -> Response {
    use vaibify_runtime::ownershipRegistry::StartResultState;

    #[derive(serde::Serialize)]
    struct StartCancelBody<'a> {
        sName: &'a str,
        sReservationId: &'a str,
        bCancelled: bool,
        sState: &'static str,
        sMessage: &'static str,
        bQuarantined: bool,
    }

    let sState = match recordReport.recordOutcome.recordState {
        StartResultState::Pending => "PENDING",
        StartResultState::Succeeded => "SUCCEEDED",
        StartResultState::Failed => "FAILED",
    };
    Json(StartCancelBody {
        sName: recordReport.sName.fsBorrowName(), sReservationId: &recordReport.sReservationLabel,
        bCancelled: recordReport.bCancelled, sState, sMessage: recordReport.sMessage,
        bQuarantined: recordReport.recordOutcome.bQuarantined,
    }).into_response()
}

async fn frecordRedeemBootstrapHttp(
    recordEngine: Arc<BrowserBootstrapEngine>, iExpectedPort: u16,
    recordPolicy: JournalIntegerDigitPolicy, recordRequest: Request,
) -> Response {
    let baHost = recordRequest.headers().get("host").map(|sValue| sValue.as_bytes()).unwrap_or(b"");
    if iExpectedPort == 0 || !fbIsAllowedHostHeader(baHost, iExpectedPort, recordPolicy) {
        return frecordJsonError(400, "Invalid Host header");
    }
    if recordRequest.headers().get("x-vaibify-session").is_some_and(|sValue| !sValue.as_bytes().is_empty()) {
        return frecordJsonError(403, "The in-container agent must not bootstrap a browser session.");
    }
    // Original Request.json has no application body cap. No new default is invented here.
    let baBody = match to_bytes(recordRequest.into_body(), usize::MAX).await {
        Ok(baBody) => baBody,
        Err(_) => return frecordJsonError(401, "Invalid or expired bootstrap capability."),
    };
    let sCapability = match foptionalsReadPostedCapability(&baBody, recordPolicy) {
        Ok(Some(sCapability)) => sCapability,
        Ok(None) => return frecordJsonError(401, "Invalid or expired bootstrap capability."),
        Err(()) => return frecordJsonError(500, "Pipeline action failed. Check server logs for details."),
    };
    match recordEngine.foptionalrecordRedeemCapability(&sCapability) {
        Ok(Some(recordIssued)) => Json(recordIssued).into_response(),
        Ok(None) => frecordJsonError(401, "Invalid or expired bootstrap capability."),
        Err(_) => frecordJsonError(500, "Pipeline action failed. Check server logs for details."),
    }
}

async fn frecordStampBootstrapHeaders(mut recordResponse: Response) -> Response {
    let dictHeaders = recordResponse.headers_mut();
    let _ = dictHeaders.insert("x-content-type-options", HeaderValue::from_static("nosniff"));
    let _ = dictHeaders.insert("x-frame-options", HeaderValue::from_static("DENY"));
    let _ = dictHeaders.insert("referrer-policy", HeaderValue::from_static("strict-origin-when-cross-origin"));
    let _ = dictHeaders.insert("content-security-policy", HeaderValue::from_static(
        "default-src 'self'; script-src 'self'; worker-src 'self' blob:; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; img-src 'self' data: blob:; connect-src 'self' ws://127.0.0.1:* wss://127.0.0.1:* ws://localhost:* wss://localhost:*; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"));
    recordResponse
}

pub fn frecordCreateBootstrapRouter(
    recordEngine: Arc<BrowserBootstrapEngine>, iExpectedPort: u16, recordPolicy: JournalIntegerDigitPolicy,
) -> Router {
    Router::new().route("/api/bootstrap", post(move |recordRequest: Request| {
        let recordEngine = Arc::clone(&recordEngine);
        async move { frecordRedeemBootstrapHttp(recordEngine, iExpectedPort, recordPolicy, recordRequest).await }
    })).layer(axum::middleware::map_response(frecordStampBootstrapHeaders))
}

/// Retains the actual caller-bound socket. This does not bind or activate a public CLI.
pub async fn fnServeBootstrapHttp(
    recordListener: TcpListener, recordEngine: Arc<BrowserBootstrapEngine>,
    iExpectedPort: u16, recordPolicy: JournalIntegerDigitPolicy,
    recordShutdown: Receiver<()>,
) -> Result<(), NativeBootstrapHttpError> {
    let recordAddress = recordListener.local_addr().map_err(NativeBootstrapHttpError::Listener)?;
    if !recordAddress.ip().is_loopback() || iExpectedPort == 0 || recordAddress.port() != iExpectedPort {
        return Err(NativeBootstrapHttpError::UnexpectedListener);
    }
    let recordRouter = frecordCreateBootstrapRouter(Arc::clone(&recordEngine), iExpectedPort, recordPolicy);
    let optionalerrorServe = axum::serve(recordListener, recordRouter).with_graceful_shutdown(async move { let _ = recordShutdown.await; }).await.err();
    let optionalerrorClose = recordEngine.fnClose().err();
    if optionalerrorServe.is_some() || optionalerrorClose.is_some() {
        Err(NativeBootstrapHttpError::Completion { optionalerrorServe, optionalerrorClose })
    } else { Ok(()) }
}

async fn fnSendEmptySocketClose<T>(genericWriter: &mut T, iCloseCode: u16) -> Result<(), T::Error>
where
    T: futures_util::Sink<axum::extract::ws::Message> + Unpin,
{
    use axum::extract::ws::{CloseFrame, Message};
    use futures_util::SinkExt;
    genericWriter.send(Message::Close(Some(CloseFrame { code: iCloseCode, reason: "".into() }))).await
}

#[derive(Debug)]
pub(crate) enum BrowserSocketRefusalError<E> {
    Admission(BrowserConnectionError),
    Transport(E),
}

/// Render a browser-path admission refusal after the WebSocket upgrade.
pub(crate) async fn fnCloseSocketForBrowserRefusal<T>(
    genericWriter: &mut T, errorAdmission: BrowserConnectionError,
) -> Result<(), BrowserSocketRefusalError<T::Error>>
where
    T: futures_util::Sink<axum::extract::ws::Message> + Unpin,
{
    let iCloseCode = match errorAdmission {
        BrowserConnectionError::InvalidCredential => 4401,
        BrowserConnectionError::Owner(
            OwnershipRegistryError::ForeignLease | OwnershipRegistryError::MissingOwner
            | OwnershipRegistryError::WrongResource | OwnershipRegistryError::StaleOwnership,
        ) => 4403,
        BrowserConnectionError::Owner(OwnershipRegistryError::DuplicatePipeline) => 4409,
        BrowserConnectionError::Owner(OwnershipRegistryError::Poisoned) => 4423,
        BrowserConnectionError::ShuttingDown => 4505,
        errorOther => return Err(BrowserSocketRefusalError::Admission(errorOther)),
    };
    fnSendEmptySocketClose(genericWriter, iCloseCode).await.map_err(BrowserSocketRefusalError::Transport)
}

/// Every notice on this lane requires closure. Plain sender shutdown sends no close signal.
pub(crate) async fn fbCloseSocketOnSessionSignal<T>(
    genericWriter: &mut T, mut recordClosure: tokio::sync::broadcast::Receiver<()>,
) -> Result<bool, T::Error>
where
    T: futures_util::Sink<axum::extract::ws::Message> + Unpin,
{
    if matches!(recordClosure.recv().await, Err(tokio::sync::broadcast::error::RecvError::Closed)) {
        return Ok(false);
    }
    fnSendEmptySocketClose(genericWriter, 4401).await?;
    Ok(true)
}

/// Owns one admitted socket until the serving task exits and accounting is settled.
#[must_use = "Finish the serving task and record its disconnect through this owner"]
pub(crate) struct BrowserSocketTask<T> {
    lockRegistry: Arc<Mutex<RuntimeOwnershipRegistry>>,
    optionalrecordConnection: Option<Arc<BrowserConnection>>,
    optionaltaskServe: Option<JoinHandle<T>>,
    optionalresultJoin: Option<Result<T, JoinError>>,
}

impl<T: Send + 'static> BrowserSocketTask<T> {
    /// The serving future borrows the admission and takes the original closure receiver.
    /// Supply the registry that issued the admission.
    fn frecordSpawn<F>(
        recordEngine: &BrowserBootstrapEngine, lockRegistry: Arc<Mutex<RuntimeOwnershipRegistry>>,
        recordConnection: BrowserConnection,
        recordClosure: broadcast::Receiver<()>, genericServe: F,
    ) -> Self
    where
        F: for<'a> FnOnce(&'a BrowserConnection, broadcast::Receiver<()>)
            -> Pin<Box<dyn Future<Output = T> + Send + 'a>> + Send + 'static,
    {
        let recordConnection = Arc::new(recordConnection);
        let recordServingConnection = Arc::clone(&recordConnection);
        let futureServe = async move { genericServe(recordServingConnection.as_ref(), recordClosure).await };
        let taskServe = tokio::spawn(recordEngine.ffutureTrackBrowserServing(futureServe));
        Self { lockRegistry, optionalrecordConnection: Some(recordConnection),
            optionaltaskServe: Some(taskServe), optionalresultJoin: None }
    }

    /// Request abort while retaining the task and its admission for completion.
    pub(crate) fn fnAbort(&self) {
        if let Some(taskServe) = &self.optionaltaskServe { taskServe.abort(); }
    }

    /// Save the actual join outcome before waiting for the registry. Drops of
    /// either wait leave ownership here. A subsequent finish returns None.
    pub(crate) async fn foptionaltFinish(&mut self)
        -> Option<(Result<T, JoinError>, Result<(), (OwnershipRegistryError, BrowserConnection)>)>
    {
        if let Some(taskServe) = self.optionaltaskServe.as_mut() {
            self.optionalresultJoin = Some(taskServe.await);
            self.optionaltaskServe = None;
        }
        self.optionalresultJoin.as_ref()?;
        let mut dictRegistry = self.lockRegistry.lock().await;
        let recordConnection = self.optionalrecordConnection.take()
            .and_then(Arc::into_inner).expect("the joined serving task released its borrow of the admission");
        let resultDisconnect = dictRegistry.fnRecordBrowserDisconnect(recordConnection);
        self.optionalresultJoin.take().map(|resultJoin| (resultJoin, resultDisconnect))
    }
}

impl<T> Drop for BrowserSocketTask<T> {
    fn drop(&mut self) {
        // Abandonment requests abort without claiming a disconnect.
        if let Some(taskServe) = self.optionaltaskServe.as_ref() { taskServe.abort(); }
    }
}

/// Admit an already upgraded browser socket or send its refusal after releasing the registry.
pub(crate) async fn foptionalrecordAdmitBrowserSocket<T, U, F>(
    mut genericSocket: T, recordEngine: &BrowserBootstrapEngine,
    lockRegistry: Arc<Mutex<RuntimeOwnershipRegistry>>, recordOwner: &OwnershipSnapshot,
    sCredential: &str, identityLease: &LeaseIdentity, recordLane: BrowserLane,
    fbIsAdmissionClosed: impl Fn() -> bool, genericServe: F,
) -> Result<Option<BrowserSocketTask<U>>, BrowserSocketRefusalError<T::Error>>
where
    T: futures_util::Sink<axum::extract::ws::Message> + Unpin + Send + 'static,
    U: Send + 'static,
    F: for<'a> FnOnce(T, &'a BrowserConnection, broadcast::Receiver<()>)
        -> Pin<Box<dyn Future<Output = U> + Send + 'a>> + Send + 'static,
{
    let errorAdmission = {
        let mut dictRegistry = lockRegistry.lock().await;
        match recordEngine.ftOpenBrowserConnection(&mut dictRegistry, recordOwner, sCredential, identityLease,
            recordLane, fbIsAdmissionClosed())
        {
            Ok((recordConnection, recordClosure)) => return Ok(Some(BrowserSocketTask::frecordSpawn(
                recordEngine, Arc::clone(&lockRegistry), recordConnection, recordClosure,
                move |recordAdmission, recordClosure| genericServe(genericSocket, recordAdmission, recordClosure)))),
            Err(errorAdmission) => errorAdmission,
        }
    };
    fnCloseSocketForBrowserRefusal(&mut genericSocket, errorAdmission).await?;
    Ok(None)
}

#[cfg(test)]
pub(crate) use tests::{fnRequirePollHttpReply, fnRequireStartCancelReply, fnRequireStartPostReply, foptionaltSendToPath};

#[cfg(test)]
mod tests {
    use super::*;
    mod monitorRead;
    use crate::browserBootstrap::{BootstrapIssuedSession, ReservationDaemonObservation};
    use crate::ownedChild::{
        OwnedChildCaptureLimits, OwnedChildRefusal, OwnedChildSpawnFailure, OwnedChildTiming, ReservedStartTask,
    };
    use vaibify_domain::operationJournal::{JournalInteger, PythonString};
    use vaibify_domain::ownershipIdentity::{OwnershipIdentity, S_NO_PRIOR_OWNER};
    use vaibify_domain::resourceIdentity::{
        BrowserSessionIdentity, LeaseGeneration, ResourceId, ResourceName,
    };
    use vaibify_runtime::ownershipRegistry::{
        StartCancelOutcome, StartPollObservation, StartReservation, StartResultState, StartRetryObservation,
    };
    use std::time::{Duration, Instant};
    use tokio::io::{AsyncReadExt, AsyncWriteExt};
    use tokio::net::TcpStream;
    use tokio::process::Command;
    use tokio::sync::oneshot::{self, Sender};

    async fn ftStartHttp() -> (Arc<BrowserBootstrapEngine>, u16, Sender<()>, JoinHandle<Result<(), NativeBootstrapHttpError>>) {
        let recordListener = TcpListener::bind(("127.0.0.1", 0)).await.unwrap();
        let iPort = recordListener.local_addr().unwrap().port();
        let recordEngine = Arc::new(BrowserBootstrapEngine::frecordCreate());
        let (recordStop, recordShutdown) = oneshot::channel();
        let taskServer = tokio::spawn(fnServeBootstrapHttp(recordListener, Arc::clone(&recordEngine),
            iPort, JournalIntegerDigitPolicy::frecordCreate(4300).unwrap(), recordShutdown));
        (recordEngine, iPort, recordStop, taskServer)
    }

    async fn ftPostBody(iPort: u16, sHost: &str, taExtraHeaders: &[(&str, &str)], baBody: &[u8]) -> (u16, String, Vec<u8>) {
        ftSendToPath("POST", iPort, sHost, "/api/bootstrap", taExtraHeaders, baBody).await
    }

    async fn ftSendToPath(
        sMethod: &str, iPort: u16, sHost: &str, sPath: &str, taExtraHeaders: &[(&str, &str)], baBody: &[u8],
    ) -> (u16, String, Vec<u8>) {
        foptionaltSendToPath(sMethod, iPort, sHost, sPath, taExtraHeaders, baBody).await.expect("HTTP response")
    }

    pub(crate) async fn foptionaltSendToPath(
        sMethod: &str, iPort: u16, sHost: &str, sPath: &str, taExtraHeaders: &[(&str, &str)], baBody: &[u8],
    ) -> Option<(u16, String, Vec<u8>)> {
        let mut recordSocket = TcpStream::connect(("127.0.0.1", iPort)).await.unwrap();
        let mut sHeaders = format!("{sMethod} {sPath} HTTP/1.1\r\nHost: {sHost}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n", baBody.len());
        for (sName, sValue) in taExtraHeaders { sHeaders.push_str(&format!("{sName}: {sValue}\r\n")); }
        sHeaders.push_str("\r\n");
        recordSocket.write_all(sHeaders.as_bytes()).await.unwrap();
        recordSocket.write_all(baBody).await.unwrap();
        let mut baResponse = Vec::new();
        let mut recordBounded = recordSocket.take(65537);
        tokio::time::timeout(Duration::from_secs(30), recordBounded.read_to_end(&mut baResponse)).await.unwrap().unwrap();
        assert!(baResponse.len() <= 65536, "test HTTP response exceeded its finite capture bound");
        if baResponse.is_empty() { return None; }
        let iHeaderEnd = baResponse.windows(4).position(|baPart| baPart == b"\r\n\r\n").expect("HTTP header terminator");
        let sResponseHeaders = std::str::from_utf8(&baResponse[..iHeaderEnd]).unwrap().to_owned();
        let iStatus = sResponseHeaders.split_whitespace().nth(1).unwrap().parse::<u16>().unwrap();
        for (sKey, sValue) in sResponseHeaders.lines().filter_map(|sLine| sLine.split_once(':')) {
            if sKey.eq_ignore_ascii_case("content-length")
                && sValue.trim().parse::<usize>().ok() != Some(baResponse.len() - iHeaderEnd - 4)
            { return None; }
        }
        Some((iStatus, sResponseHeaders, baResponse[iHeaderEnd + 4..].to_vec()))
    }

    async fn fnStopHttp(recordStop: Sender<()>, taskServer: JoinHandle<Result<(), NativeBootstrapHttpError>>) {
        recordStop.send(()).expect("shutdown receiver must remain owned");
        let resultSettled = tokio::time::timeout(Duration::from_secs(30), taskServer).await;
        assert!(matches!(resultSettled, Ok(Ok(Ok(())))), "native bootstrap HTTP task did not finish successfully");
    }

    #[tokio::test]
    async fn fnRedeemRealProductionIssuedCapabilitiesThroughActualNativeHttp() {
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let sCapability = recordEngine.foptionalsMintBootstrapCapability(false).unwrap().unwrap();
        let baBody = serde_json::to_vec(&serde_json::json!({"sCapability":sCapability.fsBorrowCapability(),"bRemoteSession":true})).unwrap();
        let (iStatus, sHeaders, baReply) = ftPostBody(iPort, &format!("127.0.0.1:{iPort}"), &[], &baBody).await;
        assert_eq!(iStatus, 200);
        let jsonReply: serde_json::Value = serde_json::from_slice(&baReply).expect("redemption JSON");
        let sSessionId = jsonReply["sSessionId"].as_str().unwrap();
        let sCredential = jsonReply["sCredential"].as_str().unwrap();
        assert_eq!(jsonReply.as_object().unwrap().len(), 2);
        assert!(recordEngine.fbValidateCredential(sCredential).unwrap());
        assert!(recordEngine.foptionalsAuthenticateCredential(sCredential).unwrap().as_deref() == Some(sSessionId));
        assert!(!recordEngine.fbValidateCredential(sSessionId).unwrap());
        assert!(!recordEngine.fbSessionIsRemote(sSessionId).unwrap(), "client JSON cannot mint remote provenance");
        assert!(sCredential != sCapability.fsBorrowCapability());
        assert!(!sHeaders.to_ascii_lowercase().contains("set-cookie:"));
        assert!(!sHeaders.to_ascii_lowercase().contains("access-control-allow-origin:"));
        assert!(sHeaders.to_ascii_lowercase().contains("x-frame-options: deny"));
        let (iReplay, _, baReplay) = ftPostBody(iPort, &format!("localhost:{iPort}"), &[], &baBody).await;
        assert_eq!(iReplay, 200);
        assert!(baReplay == baReply, "bounded replay must return the same serialized principal");
        let sOtherCapability = recordEngine.foptionalsMintBootstrapCapability(false).unwrap().unwrap();
        let baOtherBody = serde_json::to_vec(&serde_json::json!({"sCapability":sOtherCapability.fsBorrowCapability()})).unwrap();
        let (iOtherStatus, _, baOtherReply) = ftPostBody(iPort, &format!("127.0.0.1:{iPort}"), &[], &baOtherBody).await;
        assert_eq!(iOtherStatus, 200);
        let jsonOther: serde_json::Value = serde_json::from_slice(&baOtherReply).unwrap();
        assert!(jsonOther["sSessionId"] != jsonReply["sSessionId"]);
        assert!(jsonOther["sCredential"] != jsonReply["sCredential"]);
        fnStopHttp(recordStop, taskServer).await;
        assert!(!recordEngine.fbValidateCredential(sCredential).unwrap());
        assert!(matches!(recordEngine.foptionalsMintBootstrapCapability(false), Err(BrowserBootstrapError::Closed)));
    }

    async fn frecordRedeemBrowser(recordEngine: &BrowserBootstrapEngine, iPort: u16) -> BootstrapIssuedSession {
        ftRedeemBrowserWithRequest(recordEngine, iPort).await.0
    }

    async fn ftRedeemBrowserWithRequest(
        recordEngine: &BrowserBootstrapEngine, iPort: u16,
    ) -> (BootstrapIssuedSession, Vec<u8>) {
        let sCapability = recordEngine.foptionalsMintBootstrapCapability(false).unwrap().unwrap();
        let baBody = serde_json::to_vec(&serde_json::json!({"sCapability":sCapability.fsBorrowCapability()})).unwrap();
        let (iStatus, _, baReply) = ftPostBody(iPort, &format!("127.0.0.1:{iPort}"), &[], &baBody).await;
        assert_eq!(iStatus, 200);
        let jsonReply: serde_json::Value = serde_json::from_slice(&baReply).unwrap();
        (BootstrapIssuedSession {
            sSessionId: jsonReply["sSessionId"].as_str().unwrap().into(),
            sCredential: jsonReply["sCredential"].as_str().unwrap().into(),
        }, baBody)
    }

    fn ftBindBrowserFixture(sSession: &str) -> (RuntimeOwnershipRegistry, OwnershipSnapshot, LeaseIdentity) {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let (recordOwner, identityLease) = ftAdoptBrowserFixture(&mut dictRegistry, sSession,
            "fixture-name", "distinct-id", "fixture-lease");
        (dictRegistry, recordOwner, identityLease)
    }

    fn ftAdoptBrowserFixture(
        dictRegistry: &mut RuntimeOwnershipRegistry, sSession: &str, sResource: &str, sId: &str, sLease: &str,
    ) -> (OwnershipSnapshot, LeaseIdentity) {
        ftAdoptBrowserContainerFixture(dictRegistry, sSession, sResource, sId, sLease, None)
    }

    fn ftAdoptBrowserContainerFixture(
        dictRegistry: &mut RuntimeOwnershipRegistry, sSession: &str, sResource: &str, sId: &str,
        sLease: &str, optionalsContainerId: Option<&str>,
    ) -> (OwnershipSnapshot, LeaseIdentity) {
        let sName = ResourceName::fsCreate(sResource.into());
        let identityResource = ResourceId::fidentityCreateId(sId.into());
        let identityLease = LeaseIdentity::fidentityCreateLease(sLease.into());
        let identityOwner = OwnershipIdentity::fidentityRecordOwnership(
            LeaseIdentity::fidentityCreateLease(S_NO_PRIOR_OWNER.into()), identityLease.clone(),
            LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal("7").unwrap()),
            BrowserSessionIdentity::fidentityCreateSession(sSession.into()),
        );
        dictRegistry.fnRecordAdoptedOwnerWithContainerId(sName.clone(), identityResource.clone(),
            identityOwner, None, optionalsContainerId.map(str::to_owned)).unwrap();
        let recordOwner = dictRegistry.frecordCaptureOwnership(&sName, &identityResource).unwrap();
        (recordOwner, identityLease)
    }

    #[tokio::test]
    async fn fnSweepDisconnectedOwnersBeforeActiveSessionsEvenAfterRevocation() {
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let sHost = format!("127.0.0.1:{iPort}");
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordPicker = frecordRedeemBrowser(&recordEngine, iPort).await;
        let mut listDetached = Vec::new();
        for (sName, sId, sLease, bRevoked) in [
            ("first", "opaque-a", "lease-a", false), ("second", "opaque-b", "lease-b", true),
        ] {
            let (recordIssued, baBody) = ftRedeemBrowserWithRequest(&recordEngine, iPort).await;
            let sSession = recordIssued.fsBorrowSessionId();
            let (recordOwner, identityLease) = ftAdoptBrowserFixture(&mut dictRegistry, sSession, sName, sId, sLease);
            let (recordSocket, _) = recordEngine.ftOpenBrowserConnection(&mut dictRegistry, &recordOwner,
                &recordIssued.sCredential, &identityLease, BrowserLane::Pipeline, false).unwrap();
            if bRevoked {
                assert!(recordEngine.fbRevokeSessionWithNotice(sSession, "earlier", "before").unwrap());
            }
            assert!(dictRegistry.fnRecordBrowserDisconnect(recordSocket).is_ok());
            listDetached.push((recordOwner, baBody));
        }
        let listExpired = recordEngine.flistBeginSessionSweep(&mut dictRegistry, 0.0, || (0.0, 0.0), |sName| {
            assert!(matches!(sName, "first" | "second"));
            format!("disconnected from {sName}")
        }, "now").unwrap();
        for (recordOwner, baBody) in listDetached {
            assert!(dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap().optionalrecordOrphanedSince.is_some());
            assert_eq!(ftPostBody(iPort, &sHost, &[], &baBody).await.0, 401);
        }
        assert_eq!(listExpired.len(), 1);
        assert!(listExpired[0].sSessionId == recordPicker.sSessionId && listExpired[0].bReachedCap);
        assert!(recordEngine.fbValidateCredential(&recordPicker.sCredential).unwrap());
        let lockRegistry = tokio::sync::Mutex::new(dictRegistry);
        assert!(recordEngine.foptionalrecordCommitSessionExpiry(
            &lockRegistry, &listExpired[0], "cap", "idle", || "now".into()).await.unwrap().is_some());
        assert!(!recordEngine.fbValidateCredential(&recordPicker.sCredential).unwrap());
        fnStopHttp(recordStop, taskServer).await;
    }

    #[tokio::test]
    async fn fnApplyFreshSessionLimitsOnTheNextTickToEveryRemainingSession() {
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let (recordGone, baGone) = ftRedeemBrowserWithRequest(&recordEngine, iPort).await;
        let (recordLive, baLive) = ftRedeemBrowserWithRequest(&recordEngine, iPort).await;
        let recordPicker = frecordRedeemBrowser(&recordEngine, iPort).await;
        let (mut dictRegistry, recordOwner, identityLease) = ftBindBrowserFixture(&recordGone.sSessionId);
        let (recordOther, identityOther) = ftAdoptBrowserFixture(&mut dictRegistry, &recordLive.sSessionId,
            "connected", "second-id", "second-lease");
        let (recordSocket, _) = recordEngine.ftOpenBrowserConnection(&mut dictRegistry,
            &recordOwner, &recordGone.sCredential, &identityLease, BrowserLane::Pipeline, false).unwrap();
        assert!(dictRegistry.fnRecordBrowserDisconnect(recordSocket).is_ok());
        let (recordConnected, mut recordNotice) = recordEngine.ftOpenBrowserConnection(&mut dictRegistry,
            &recordOther, &recordLive.sCredential, &identityOther, BrowserLane::Terminal, false).unwrap();
        let mut lockRegistry = tokio::sync::Mutex::new(dictRegistry);
        let (recordCancel, recordShutdown) = oneshot::channel();
        let recordReads = std::cell::Cell::new(0);
        let ftResolve = || {
            recordReads.set(recordReads.get() + 1);
            assert!(!recordEngine.fbValidateCredential(&recordGone.sCredential).unwrap());
            if recordReads.get() == 1 { return (f64::INFINITY, f64::INFINITY); }
            assert_eq!(recordReads.get(), 2);
            assert!(recordEngine.fbValidateCredential(&recordLive.sCredential).unwrap());
            assert!(recordEngine.fbValidateCredential(&recordPicker.sCredential).unwrap());
            (0.0, f64::INFINITY)
        };
        let futureRun = recordEngine.fnRunSessionEvaluator(&lockRegistry, recordShutdown,
            Duration::from_millis(5), 0.0, ftResolve, || "now".into());
        tokio::time::timeout(Duration::from_secs(5), async {
            let futureStop = async {
                recordNotice.recv().await.unwrap();
                recordCancel.send(()).unwrap();
            };
            let ((), resultRun) = tokio::join!(biased; futureStop, futureRun);
            resultRun.unwrap();
        }).await.unwrap();
        assert_eq!(recordReads.get(), 2);
        assert!(!recordEngine.fbValidateCredential(&recordPicker.sCredential).unwrap());
        for (recordRevoked, sExpected) in [
            (&recordGone, concat!(
                "This browser session ended because its dashboard stopped answering. ",
                "Container 'fixture-name' kept running, and its work and its lock were retained; ",
                "run 'vaibify open' to attach a fresh tab.",
            )),
            (&recordLive, concat!(
                "This browser session reached its maximum lifetime (0h) and ended. ",
                "Container 'connected' kept running and its pipeline work was retained, ",
                "but any terminal this tab had open was closed, which stopped everything started in it. ",
                "Run 'vaibify open' for a fresh tab, or raise the session cap in Settings.",
            )),
            (&recordPicker, concat!(
                "This browser session reached its maximum lifetime (0h) and ended. ",
                "No container was held by it. Run 'vaibify open' for a fresh tab, or raise the session cap in Settings.",
            )),
        ] {
            let jsonNotice = recordEngine.foptionaljsonReadEndingNotice(recordRevoked.fsBorrowCredential())
                .unwrap().expect("revoked credential has an ending notice");
            assert!(jsonNotice["sEndedMessage"].as_str() == Some(sExpected),
                "ending notice differs from the expected message: {sExpected}");
            assert!(jsonNotice["sEndedWallClockIso"].as_str() == Some("now"));
        }
        for baBody in [baGone, baLive] {
            assert_eq!(ftPostBody(iPort, &format!("127.0.0.1:{iPort}"), &[], &baBody).await.0, 401);
        }
        assert!(lockRegistry.get_mut().fnRecordBrowserDisconnect(recordConnected).is_ok());
        fnStopHttp(recordStop, taskServer).await;
    }

    #[tokio::test]
    async fn fnHonorACapRaisedDuringTheReconnectWait() {
        let recordCap = std::cell::Cell::new(0.0);
        fnCheckCapRaisedDuringTheReconnectWait(
            || recordCap.get(), || recordCap.set(f64::INFINITY),
        ).await;
    }

    #[tokio::test]
    async fn fnHonorTimeoutTextDuringTheReconnectWait() {
        let recordCapPreference = std::cell::Cell::new("\u{10d40}");
        let fdReadCap = || crate::sessionTimeout::fdResolveTimeoutSeconds(
            Some("1__0"), Some(recordCapPreference.get()), 60.0);
        assert_eq!(fdReadCap(), 0.0);
        fnCheckCapRaisedDuringTheReconnectWait(
            fdReadCap, || recordCapPreference.set("never"),
        ).await;
    }

    async fn fnCheckCapRaisedDuringTheReconnectWait(
        fdReadCap: impl Fn() -> f64, fnRaiseCap: impl Fn(),
    ) {
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let (recordIssued, baBody) = ftRedeemBrowserWithRequest(&recordEngine, iPort).await;
        let (mut dictRegistry, recordOwner, identityLease) = ftBindBrowserFixture(&recordIssued.sSessionId);
        let (recordSocket, mut recordNotice) = recordEngine.ftOpenBrowserConnection(&mut dictRegistry,
            &recordOwner, &recordIssued.sCredential, &identityLease, BrowserLane::Pipeline, false).unwrap();
        let lockRegistry = tokio::sync::Mutex::new(dictRegistry);
        let (recordCancel, recordShutdown) = oneshot::channel();
        let recordReads = std::cell::Cell::new(0);
        let futureRun = recordEngine.fnRunSessionEvaluator(&lockRegistry, recordShutdown,
            Duration::from_millis(5), 0.0, || {
                recordReads.set(recordReads.get() + 1);
                (fdReadCap(), f64::INFINITY)
            }, || "now".into());
        tokio::pin!(futureRun);
        assert!(futures_util::poll!(&mut futureRun).is_pending());
        assert!(lockRegistry.try_lock().is_ok());
        let lockHeld = lockRegistry.lock().await;
        tokio::time::sleep(Duration::from_millis(10)).await;
        assert!(futures_util::poll!(&mut futureRun).is_pending());
        fnRaiseCap();
        drop(lockHeld);
        assert!(lockRegistry.try_lock().is_err(), "the queued evaluator must be first in line");
        assert!(futures_util::poll!(&mut futureRun).is_pending());
        assert_eq!(recordReads.get(), 1);
        recordCancel.send(()).unwrap();
        tokio::time::timeout(Duration::from_secs(5), futureRun).await.unwrap().unwrap();
        assert_eq!(ftPostBody(iPort, &format!("127.0.0.1:{iPort}"), &[], &baBody).await.0, 200);
        assert!(matches!(recordNotice.try_recv(), Err(tokio::sync::broadcast::error::TryRecvError::Empty)));
        let (jsonLifetime, optionalsWarningPrefix) = recordEngine.ftReadSessionExpiryView(
            &recordIssued.sCredential, fdReadCap()).unwrap();
        assert_eq!(jsonLifetime, serde_json::json!({
            "bSessionKnown": true, "bNeverExpires": true, "fSecondsUntilSessionCap": null,
            "fCapSeconds": null, "fElapsedFraction": null, "fWarningFraction": null,
            "bExpiringSoon": false, "bFinalWarning": false,
        }));
        assert!(optionalsWarningPrefix.is_none());
        let mut lockHeld = lockRegistry.lock().await;
        assert!(recordEngine.fbAuthorizeBrowserFrame(&lockHeld, &recordSocket, &recordIssued.sCredential).unwrap());
        assert!(lockHeld.fnRecordBrowserDisconnect(recordSocket).is_ok());
        drop(lockHeld);
        fnStopHttp(recordStop, taskServer).await;
    }

    #[tokio::test]
    async fn fnStopTheEvaluatorDuringAnOwnershipWait() {
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let recordIssued = frecordRedeemBrowser(&recordEngine, iPort).await;
        let lockRegistry = tokio::sync::Mutex::new(RuntimeOwnershipRegistry::fdictCreateEmpty());
        let lockHeld = lockRegistry.lock().await;
        let (recordCancel, recordShutdown) = oneshot::channel();
        let futureRun = recordEngine.fnRunSessionEvaluator(&lockRegistry, recordShutdown,
            Duration::from_millis(5), 0.0, || unreachable!(), || unreachable!());
        tokio::pin!(futureRun);
        assert!(futures_util::poll!(&mut futureRun).is_pending());
        tokio::time::sleep(Duration::from_millis(10)).await;
        assert!(futures_util::poll!(&mut futureRun).is_pending());
        recordCancel.send(()).unwrap();
        tokio::time::timeout(Duration::from_secs(5), futureRun).await.unwrap().unwrap();
        drop(lockHeld);
        assert!(recordEngine.fbValidateCredential(&recordIssued.sCredential).unwrap());
        fnStopHttp(recordStop, taskServer).await;
    }

    #[tokio::test]
    async fn fnKeepIdleObservationsOnTheOriginalOwnersAcrossThePipelineWait() {
        use std::collections::{BTreeMap, BTreeSet};
        use std::sync::atomic::{AtomicBool, Ordering};
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let (recordOwner, identityLease) = ftAdoptBrowserFixture(&mut dictRegistry, "first", "replaced", "id-A", "lease-A");
        for sName in ["guarded", "idle", "unknown"] {
            let _ = ftAdoptBrowserFixture(&mut dictRegistry, sName, sName, &format!("id-{sName}"), "other-lease");
        }
        let lockRegistry = Mutex::new(dictRegistry);
        let (recordAnswer, recordRead) = oneshot::channel();
        let recordGuarded = AtomicBool::new(false);
        let futureSweep = recordEngine.flistObserveIdleSweep(&lockRegistry, |listNames| async move {
            assert_eq!(listNames.iter().map(ResourceName::fsBorrowName).collect::<Vec<_>>(),
                ["guarded", "idle", "replaced", "unknown"]);
            recordRead.await.unwrap()
        }, || {
            assert!(lockRegistry.try_lock().is_err());
            assert!(recordGuarded.load(Ordering::Relaxed));
            BTreeSet::from([ResourceName::fsCreate("guarded".into())])
        }, 0.0, 0.0);
        tokio::pin!(futureSweep);
        assert!(futures_util::poll!(&mut futureSweep).is_pending());
        let mut lockHeld = lockRegistry.try_lock().unwrap();
        let recordSuccessor = lockHeld.frecordReplaceAdoptedOwnership(&recordOwner, OwnershipIdentity::fidentityRecordOwnership(
            LeaseIdentity::fidentityCreateLease(S_NO_PRIOR_OWNER.into()), identityLease,
            LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal("7").unwrap()),
            BrowserSessionIdentity::fidentityCreateSession("first".into()))).unwrap();
        let _ = ftAdoptBrowserFixture(&mut lockHeld, "new", "added", "id-E", "lease-E");
        recordAnswer.send(BTreeMap::from(["guarded", "idle", "replaced", "added"].map(|sName|
            (ResourceName::fsCreate(sName.into()), false)))).unwrap();
        assert!(futures_util::poll!(&mut futureSweep).is_pending());
        drop(lockHeld);
        recordGuarded.store(true, Ordering::Relaxed);
        let dictResults: BTreeMap<_, _> = futureSweep.await.into_iter().map(|(recordSeen, resultEligible)|
            (recordSeen.fsBorrowResourceName().clone(), resultEligible)).collect();
        assert_eq!(dictResults.len(), 4);
        assert_eq!(dictResults[recordSuccessor.fsBorrowResourceName()], Err(BrowserConnectionError::Owner(OwnershipRegistryError::StaleOwnership)));
        assert_eq!(dictResults[&ResourceName::fsCreate("guarded".into())], Ok(false));
        assert_eq!(dictResults[&ResourceName::fsCreate("idle".into())], Ok(true));
        assert_eq!(dictResults[&ResourceName::fsCreate("unknown".into())], Ok(false));
        assert_eq!(lockRegistry.try_lock().unwrap().fbReadPoisonPresence(&recordSuccessor), Ok(false));
    }

    #[tokio::test]
    async fn fnObservePresenceOnlyForTheClaimingBrowserBeforeItsFirstSocket() {
        use std::collections::{BTreeMap, BTreeSet};
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let recordIssued = frecordRedeemBrowser(&recordEngine, iPort).await;
        let recordOther = frecordRedeemBrowser(&recordEngine, iPort).await;
        let (mut dictRegistry, recordOwner, identityLease) = ftBindBrowserFixture(recordIssued.fsBorrowSessionId());
        let dictRunning = BTreeMap::from([(ResourceName::fsCreate("fixture-name".into()), false)]);
        let setGuarded = BTreeSet::new();
        let fbEligible = |dictOwners: &RuntimeOwnershipRegistry| recordEngine.fbMayPrepareIdleReap(
            dictOwners, &recordOwner, &dictRunning, &setGuarded, 0.0, 30.0);
        assert_eq!(fbEligible(&dictRegistry), Ok(false));
        let (recordSocket, _) = recordEngine.ftOpenBrowserConnection(&mut dictRegistry, &recordOwner,
            recordIssued.fsBorrowCredential(), &identityLease, BrowserLane::Pipeline, false).unwrap();
        assert_eq!(fbEligible(&dictRegistry), Ok(false));
        assert!(dictRegistry.fnRecordBrowserDisconnect(recordSocket).is_ok());
        assert_eq!(fbEligible(&dictRegistry), Ok(true));
        let (dictOther, recordOtherOwner, _) = ftBindBrowserFixture(recordIssued.fsBorrowSessionId());
        assert!(recordEngine.fbRevokeSessionWithNotice(recordIssued.fsBorrowSessionId(), "ended", "").unwrap());
        assert!(recordEngine.fbValidateCredential(recordOther.fsBorrowCredential()).unwrap());
        assert_eq!(recordEngine.fbMayPrepareIdleReap(&dictOther, &recordOtherOwner,
            &dictRunning, &setGuarded, 0.0, 30.0), Ok(true));
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordOwner), Ok(false));
        fnStopHttp(recordStop, taskServer).await;
    }

    #[tokio::test]
    async fn fnOrphanOnlyAfterTheLastSocketAndRevokeOnlyItsBrowser() {
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let (recordIssued, baBody) = ftRedeemBrowserWithRequest(&recordEngine, iPort).await;
        let recordPeer = frecordRedeemBrowser(&recordEngine, iPort).await;
        let sSession = recordIssued.fsBorrowSessionId();
        let sCredential = recordIssued.fsBorrowCredential();
        let (mut dictRegistry, recordOwner, identityLease) = ftBindBrowserFixture(sSession);
        let fbOrphan = |dictOwners: &mut RuntimeOwnershipRegistry, sBrowser: &str, dWindow: f64|
            recordEngine.fbOrphanAfterDisconnect(dictOwners, &recordOwner, sBrowser, dWindow, "disconnected", "now").unwrap();
        assert!(!fbOrphan(&mut dictRegistry, sSession, 0.0));
        let (recordPipeline, _) = recordEngine.ftOpenBrowserConnection(&mut dictRegistry, &recordOwner,
            sCredential, &identityLease, BrowserLane::Pipeline, false).unwrap();
        assert!(!fbOrphan(&mut dictRegistry, sSession, 0.0));
        assert!(dictRegistry.fnRecordBrowserDisconnect(recordPipeline).is_ok());
        assert!(!fbOrphan(&mut dictRegistry, sSession, 900.0));
        let (recordTerminal, _) = recordEngine.ftOpenBrowserConnection(&mut dictRegistry, &recordOwner,
            sCredential, &identityLease, BrowserLane::Terminal, false).unwrap();
        assert!(!fbOrphan(&mut dictRegistry, sSession, 0.0));
        assert!(dictRegistry.fnRecordBrowserDisconnect(recordTerminal).is_ok());
        assert!(!fbOrphan(&mut dictRegistry, recordPeer.fsBorrowSessionId(), 0.0));
        let sHost = format!("127.0.0.1:{iPort}");
        assert_eq!(ftPostBody(iPort, &sHost, &[], &baBody).await.0, 200);
        dictRegistry.fnRecordPoison(&recordOwner, PythonString::fsCreateFromUnicode("held")).unwrap();
        assert!(fbOrphan(&mut dictRegistry, sSession, 0.0));
        assert!(!fbOrphan(&mut dictRegistry, sSession, 0.0));
        assert!(!recordEngine.fbValidateCredential(sCredential).unwrap());
        assert!(recordEngine.fbValidateCredential(recordPeer.fsBorrowCredential()).unwrap());
        assert_eq!(ftPostBody(iPort, &sHost, &[], &baBody).await.0, 401);
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordOwner), Ok(true));
        assert!(dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap().optionalrecordOrphanedSince.is_some());
        fnStopHttp(recordStop, taskServer).await;
    }

    #[tokio::test]
    async fn fnCancelIdleExpiryAfterReconnectButOrphanAtTheCapWithoutReleasing() {
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let (recordIssued, baBody) = ftRedeemBrowserWithRequest(&recordEngine, iPort).await;
        let sHost = format!("127.0.0.1:{iPort}");
        let sCredential = recordIssued.fsBorrowCredential();
        let (mut dictRegistry, recordOwner, identityLease) = ftBindBrowserFixture(&recordIssued.sSessionId);
        let listIdle = recordEngine.flistDetectSessionExpiries(&dictRegistry, f64::INFINITY, 0.0).unwrap();
        let listCapped = recordEngine.flistDetectSessionExpiries(&dictRegistry, 0.0, 0.0).unwrap();
        let (recordSocket, _) = recordEngine.ftOpenBrowserConnection(&mut dictRegistry, &recordOwner,
            sCredential, &identityLease, BrowserLane::Terminal, false).unwrap();
        let mut lockRegistry = tokio::sync::Mutex::new(dictRegistry);
        assert!(recordEngine.foptionalrecordCommitSessionExpiry(
            &lockRegistry, &listIdle[0], "cap", "idle", || "now".into()).await.unwrap().is_none());
        assert_eq!(ftPostBody(iPort, &sHost, &[], &baBody).await.0, 200);
        assert!(recordEngine.fbAuthorizeBrowserFrame(lockRegistry.get_mut(), &recordSocket, sCredential).unwrap());
        lockRegistry.get_mut().fnRecordPoison(&recordOwner, PythonString::fsCreateFromUnicode("held")).unwrap();
        let recordExpired = recordEngine.foptionalrecordCommitSessionExpiry(
            &lockRegistry, &listCapped[0], "cap", "idle", || "now".into()).await.unwrap().unwrap();
        assert!(recordExpired.bReachedCap && recordExpired.optionalrecordOwner.is_some());
        assert_eq!(ftPostBody(iPort, &sHost, &[], &baBody).await.0, 401);
        assert!(!recordEngine.fbAuthorizeBrowserFrame(lockRegistry.get_mut(), &recordSocket, sCredential).unwrap());
        let recordActivity = lockRegistry.get_mut().frecordReadBrowserActivity(&recordOwner).unwrap();
        assert!(recordActivity.optionalrecordOrphanedSince.is_some());
        assert_eq!(recordActivity.iLiveConnectionCount, 1);
        assert_eq!(lockRegistry.get_mut().fbReadPoisonPresence(&recordOwner), Ok(true));
        assert!(recordEngine.foptionalrecordCommitSessionExpiry(
            &lockRegistry, &listCapped[0], "cap", "idle", || "later".into()).await.unwrap().is_none());
        assert!(lockRegistry.get_mut().fnRecordBrowserDisconnect(recordSocket).is_ok());
        let recordDrained = lockRegistry.get_mut().frecordReadBrowserActivity(&recordOwner).unwrap();
        assert_eq!(recordDrained.optionalrecordOrphanedSince, recordActivity.optionalrecordOrphanedSince);
        assert_eq!(recordDrained.iLiveConnectionCount, 0);
        fnStopHttp(recordStop, taskServer).await;
    }

    #[tokio::test]
    async fn fnRejectExpiryAfterClaimOrEqualValueReplacement() {
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let recordIssued = frecordRedeemBrowser(&recordEngine, iPort).await;
        let listPicker = recordEngine.flistDetectSessionExpiries(
            &RuntimeOwnershipRegistry::fdictCreateEmpty(), 0.0, 0.0).unwrap();
        let (dictRegistry, recordOwner, identityLease) = ftBindBrowserFixture(&recordIssued.sSessionId);
        let mut lockRegistry = tokio::sync::Mutex::new(dictRegistry);
        assert!(recordEngine.foptionalrecordCommitSessionExpiry(
            &lockRegistry, &listPicker[0], "cap", "idle", || "now".into()).await.unwrap().is_none());
        let listCapped = recordEngine.flistDetectSessionExpiries(lockRegistry.get_mut(), 0.0, 0.0).unwrap();
        let identitySame = OwnershipIdentity::fidentityRecordOwnership(
            LeaseIdentity::fidentityCreateLease(S_NO_PRIOR_OWNER.into()), identityLease.clone(),
            LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal("7").unwrap()),
            BrowserSessionIdentity::fidentityCreateSession(recordIssued.sSessionId.clone()),
        );
        let recordSuccessor = {
            let mut lockHeld = lockRegistry.lock().await;
            let futureCommit = recordEngine.foptionalrecordCommitSessionExpiry(
                &lockRegistry, &listCapped[0], "cap", "idle", || "now".into());
            tokio::pin!(futureCommit);
            assert!(futures_util::poll!(&mut futureCommit).is_pending());
            let recordSuccessor = lockHeld.frecordReplaceAdoptedOwnership(&recordOwner, identitySame).unwrap();
            drop(lockHeld);
            assert!(futureCommit.await.unwrap().is_none());
            recordSuccessor
        };
        let (recordSocket, _) = recordEngine.ftOpenBrowserConnection(lockRegistry.get_mut(), &recordSuccessor,
            &recordIssued.sCredential, &identityLease, BrowserLane::Pipeline, false).unwrap();
        assert!(lockRegistry.get_mut().fnRecordBrowserDisconnect(recordSocket).is_ok());
        assert!(!recordEngine.fbOrphanAfterDisconnect(
            lockRegistry.get_mut(), &recordOwner, &recordIssued.sSessionId, 0.0, "stale", "now").unwrap());
        assert!(recordEngine.fbValidateCredential(&recordIssued.sCredential).unwrap());
        assert!(lockRegistry.get_mut().frecordReadBrowserActivity(&recordSuccessor).unwrap().optionalrecordOrphanedSince.is_none());
        fnStopHttp(recordStop, taskServer).await;
    }

    async fn ftOpenLoopbackSocket() -> (TcpStream, axum::extract::ws::WebSocket) {
        use axum::extract::ws::WebSocketUpgrade;
        use axum::extract::FromRequestParts;
        let recordListener = TcpListener::bind(("127.0.0.1", 0)).await.unwrap();
        let iPort = recordListener.local_addr().unwrap().port();
        let (recordSender, mut recordReceiver) = tokio::sync::mpsc::channel(1);
        let recordRouter = Router::new().route("/", axum::routing::get(move |recordRequest: Request| {
            let recordSender = recordSender.clone();
            async move {
                let (mut recordParts, _) = recordRequest.into_parts();
                let recordUpgrade = WebSocketUpgrade::from_request_parts(&mut recordParts, &()).await.unwrap();
                recordUpgrade.on_upgrade(move |recordSocket| async move {
                    let _ = recordSender.send(recordSocket).await;
                })
            }
        }));
        let (recordStop, recordShutdown) = oneshot::channel();
        let taskServer = tokio::spawn(async move {
            axum::serve(recordListener, recordRouter).with_graceful_shutdown(async move {
                let _ = recordShutdown.await;
            }).await.unwrap();
        });
        let mut recordClient = TcpStream::connect(("127.0.0.1", iPort)).await.unwrap();
        let sHandshake = format!("GET / HTTP/1.1\r\nHost: 127.0.0.1:{iPort}\r\nConnection: Upgrade\r\nUpgrade: websocket\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n");
        recordClient.write_all(sHandshake.as_bytes()).await.unwrap();
        let recordSocket = recordReceiver.recv().await.unwrap();
        recordStop.send(()).unwrap();
        taskServer.await.unwrap();
        (recordClient, recordSocket)
    }

    async fn fnExpectLoopbackUnauthorizedClose<T>(
        recordClient: TcpStream, mut genericWriter: T,
        recordClosure: tokio::sync::broadcast::Receiver<()>,
    )
    where
        T: futures_util::Sink<axum::extract::ws::Message> + Unpin,
        T::Error: std::fmt::Debug,
    {
        assert!(tokio::time::timeout(Duration::from_secs(5),
            fbCloseSocketOnSessionSignal(&mut genericWriter, recordClosure)).await.unwrap().unwrap());
        drop(genericWriter);
        fnExpectLoopbackEmptyClose(recordClient, 4401).await;
    }

    async fn fnExpectLoopbackEmptyClose(recordClient: TcpStream, iCloseCode: u16) {
        let mut baResponse = Vec::new();
        tokio::time::timeout(Duration::from_secs(5), recordClient.take(4096).read_to_end(&mut baResponse)).await.unwrap().unwrap();
        assert!(baResponse.starts_with(b"HTTP/1.1 101 "));
        let iFrame = baResponse.windows(4).position(|baPart| baPart == b"\r\n\r\n").unwrap() + 4;
        let [iCodeHigh, iCodeLow] = iCloseCode.to_be_bytes();
        assert_eq!(&baResponse[iFrame..], &[0x88, 0x02, iCodeHigh, iCodeLow]);
    }

    async fn fnExpectLoopbackBrowserRefusal(errorAdmission: BrowserConnectionError, iCloseCode: u16) {
        let (recordClient, mut recordWriter) = tokio::time::timeout(Duration::from_secs(10),
            ftOpenLoopbackSocket()).await.unwrap();
        tokio::time::timeout(Duration::from_secs(5),
            fnCloseSocketForBrowserRefusal(&mut recordWriter, errorAdmission)).await.unwrap().unwrap();
        drop(recordWriter);
        fnExpectLoopbackEmptyClose(recordClient, iCloseCode).await;
    }

    fn ffutureRejectUnexpectedServe<T>(
        _: T, _: &BrowserConnection, _: broadcast::Receiver<()>,
    ) -> Pin<Box<dyn Future<Output = ()> + Send + '_>> {
        panic!("a refused or canceled browser socket must not run its serving body");
    }

    #[tokio::test]
    async fn fnDropABrowserSocketWhileAdmissionIsStillQueued() {
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let recordIssued = frecordRedeemBrowser(&recordEngine, iPort).await;
        let (dictRegistry, recordOwner, identityLease) = ftBindBrowserFixture(&recordIssued.sSessionId);
        let lockRegistry = Arc::new(Mutex::new(dictRegistry));
        let (recordClient, recordSocket) = tokio::time::timeout(Duration::from_secs(10),
            ftOpenLoopbackSocket()).await.unwrap();
        let lockHeld = lockRegistry.lock().await;
        let recordGateRead = std::cell::Cell::new(false);
        {
            let futureAdmission = foptionalrecordAdmitBrowserSocket(
                recordSocket, &recordEngine, Arc::clone(&lockRegistry), &recordOwner,
                &recordIssued.sCredential, &identityLease, BrowserLane::Pipeline,
                || { recordGateRead.set(true); false }, ffutureRejectUnexpectedServe);
            tokio::pin!(futureAdmission);
            assert!(futures_util::poll!(&mut futureAdmission).is_pending());
        }
        assert!(!recordGateRead.get());
        assert_eq!(recordEngine.fiReadServingBrowserCount(), 0);
        assert_eq!(lockHeld.frecordReadBrowserActivity(&recordOwner).unwrap().iLiveConnectionCount, 0);
        drop(lockHeld);
        let mut baResponse = Vec::new();
        tokio::time::timeout(Duration::from_secs(5), recordClient.take(4096).read_to_end(&mut baResponse)).await.unwrap().unwrap();
        assert!(baResponse.starts_with(b"HTTP/1.1 101 "));
        let iHeaderEnd = baResponse.windows(4).position(|baPart| baPart == b"\r\n\r\n").unwrap() + 4;
        assert_eq!(baResponse.len(), iHeaderEnd);
        fnStopHttp(recordStop, taskServer).await;
    }

    #[tokio::test]
    async fn fnRecheckQueuedBrowserAdmissionAgainstShutdownOwnershipAndRevocation() {
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        for (bCloseGate, bReplaceOwner, bRevoke, iCode) in [
            (true, false, false, 4505), (false, true, false, 4403), (false, false, true, 4401),
        ] {
            let recordIssued = frecordRedeemBrowser(&recordEngine, iPort).await;
            let (dictRegistry, recordOwner, identityLease) = ftBindBrowserFixture(&recordIssued.sSessionId);
            let lockRegistry = Arc::new(Mutex::new(dictRegistry));
            let (recordClient, recordSocket) = tokio::time::timeout(Duration::from_secs(10),
                ftOpenLoopbackSocket()).await.unwrap();
            let mut lockHeld = lockRegistry.lock().await;
            let recordGateClosed = std::cell::Cell::new(false);
            let recordGateReads = std::cell::Cell::new(0);
            let futureAdmission = foptionalrecordAdmitBrowserSocket(
                recordSocket, &recordEngine, Arc::clone(&lockRegistry), &recordOwner,
                &recordIssued.sCredential, &identityLease, BrowserLane::Pipeline,
                || { recordGateReads.set(recordGateReads.get() + 1); recordGateClosed.get() },
                ffutureRejectUnexpectedServe);
            tokio::pin!(futureAdmission);
            assert!(futures_util::poll!(&mut futureAdmission).is_pending());
            assert_eq!(recordGateReads.get(), 0);
            recordGateClosed.set(bCloseGate);
            if bRevoke {
                assert!(recordEngine.fbRevokeSessionWithNotice(recordIssued.fsBorrowSessionId(), "revoked", "now").unwrap());
            }
            let recordCurrent = if bReplaceOwner {
                lockHeld.frecordReplaceAdoptedOwnership(&recordOwner, OwnershipIdentity::fidentityRecordOwnership(
                    LeaseIdentity::fidentityCreateLease(S_NO_PRIOR_OWNER.into()), identityLease.clone(),
                    LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal("8").unwrap()),
                    BrowserSessionIdentity::fidentityCreateSession(recordIssued.sSessionId.clone()),
                )).unwrap()
            } else { recordOwner.clone() };
            let recordBefore = lockHeld.frecordReadBrowserActivity(&recordCurrent).unwrap();
            drop(lockHeld);
            assert!(tokio::time::timeout(Duration::from_secs(5), futureAdmission).await.unwrap().unwrap().is_none());
            assert_eq!(recordGateReads.get(), 1);
            assert_eq!(recordEngine.fiReadServingBrowserCount(), 0);
            fnExpectLoopbackEmptyClose(recordClient, iCode).await;
            assert_eq!(lockRegistry.lock().await.frecordReadBrowserActivity(&recordCurrent), Ok(recordBefore));
        }
        fnStopHttp(recordStop, taskServer).await;
    }

    #[tokio::test]
    async fn fnReleaseTheRegistryBeforeWritingABrowserAdmissionRefusal() {
        use axum::extract::ws::Message;
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let recordIssued = frecordRedeemBrowser(&recordEngine, iPort).await;
        let (mut dictRegistry, recordOwner, identityLease) = ftBindBrowserFixture(&recordIssued.sSessionId);
        let (recordCurrent, _) = recordEngine.ftOpenBrowserConnection(&mut dictRegistry, &recordOwner,
            &recordIssued.sCredential, &identityLease, BrowserLane::Pipeline, false).unwrap();
        let recordBefore = dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap();
        let lockRegistry = Arc::new(Mutex::new(dictRegistry));
        let (recordClose, mut recordObserved) = oneshot::channel::<Message>();
        let (recordResume, recordWait) = oneshot::channel();
        let recordWriter = Box::pin(futures_util::sink::unfold(Some((recordClose, recordWait)),
            |optionaltWrite, recordMessage| async move {
                let (recordClose, recordWait) = optionaltWrite.unwrap();
                recordClose.send(recordMessage).unwrap();
                recordWait.await.unwrap();
                Ok::<_, io::Error>(None)
            }));
        let futureAdmission = foptionalrecordAdmitBrowserSocket(
            recordWriter, &recordEngine, Arc::clone(&lockRegistry), &recordOwner,
            &recordIssued.sCredential, &identityLease, BrowserLane::Pipeline, || false,
            ffutureRejectUnexpectedServe);
        tokio::pin!(futureAdmission);
        assert!(futures_util::poll!(&mut futureAdmission).is_pending());
        assert!(matches!(recordObserved.try_recv(), Ok(Message::Close(Some(recordFrame)))
            if recordFrame.code == 4409 && recordFrame.reason.is_empty()));
        assert_eq!(recordEngine.fiReadServingBrowserCount(), 0);
        {
            let dictRegistry = lockRegistry.try_lock().expect("the connection registry must be free during socket writes");
            assert_eq!(dictRegistry.frecordReadBrowserActivity(&recordOwner), Ok(recordBefore));
        }
        recordResume.send(()).unwrap();
        assert!(tokio::time::timeout(Duration::from_secs(5), futureAdmission).await.unwrap().unwrap().is_none());
        assert!(lockRegistry.lock().await.fnRecordBrowserDisconnect(recordCurrent).is_ok());
        fnStopHttp(recordStop, taskServer).await;
    }

    #[tokio::test]
    async fn fnKeepTheServingBrowserSocketAcrossCanceledJoinAndDisconnectWaits() {
        use axum::extract::ws::Message;
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let recordIssued = frecordRedeemBrowser(&recordEngine, iPort).await;
        let (dictRegistry, recordOwner, identityLease) = ftBindBrowserFixture(&recordIssued.sSessionId);
        let (mut recordClient, recordSocket) = tokio::time::timeout(Duration::from_secs(10),
            ftOpenLoopbackSocket()).await.unwrap();
        let lockRegistry = Arc::new(Mutex::new(dictRegistry));
        let lockServeRegistry = Arc::clone(&lockRegistry);
        let recordServeEngine = Arc::clone(&recordEngine);
        let sCredential = recordIssued.sCredential.clone();
        let (recordAllowExit, recordWaitExit) = oneshot::channel();
        let mut recordSocketTask = foptionalrecordAdmitBrowserSocket(
            recordSocket, &recordEngine, Arc::clone(&lockRegistry), &recordOwner,
            &recordIssued.sCredential, &identityLease, BrowserLane::Pipeline, || false,
            move |mut recordSocket, recordAdmission, recordClosure| Box::pin(async move {
                let recordFrame = recordSocket.recv().await.unwrap().unwrap();
                let bAuthorized = {
                    let dictRegistry = lockServeRegistry.lock().await;
                    recordServeEngine.fbAuthorizeBrowserFrame(&dictRegistry, recordAdmission, &sCredential).unwrap()
                };
                assert!(bAuthorized);
                assert!(matches!(&recordFrame, Message::Binary(baInput) if baInput.as_ref() == b"x"));
                recordSocket.send(recordFrame).await.unwrap();
                assert!(fbCloseSocketOnSessionSignal(&mut recordSocket, recordClosure).await.unwrap());
                recordWaitExit.await.unwrap();
                7u16
            })).await.unwrap().unwrap();
        assert_eq!(recordEngine.fiReadServingBrowserCount(), 1);
        let (recordDuplicateClient, recordDuplicateSocket) = tokio::time::timeout(Duration::from_secs(10),
            ftOpenLoopbackSocket()).await.unwrap();
        assert!(tokio::time::timeout(Duration::from_secs(5), foptionalrecordAdmitBrowserSocket(
            recordDuplicateSocket, &recordEngine, Arc::clone(&lockRegistry), &recordOwner,
            &recordIssued.sCredential, &identityLease, BrowserLane::Pipeline, || false,
            ffutureRejectUnexpectedServe)).await.unwrap().unwrap().is_none());
        fnExpectLoopbackEmptyClose(recordDuplicateClient, 4409).await;
        assert_eq!(recordEngine.fiReadServingBrowserCount(), 1);

        let (mut recordTerminalClient, recordTerminalSocket) = tokio::time::timeout(Duration::from_secs(10),
            ftOpenLoopbackSocket()).await.unwrap();
        let mut recordTerminalTask = tokio::time::timeout(Duration::from_secs(5), foptionalrecordAdmitBrowserSocket(
            recordTerminalSocket, &recordEngine, Arc::clone(&lockRegistry), &recordOwner,
            &recordIssued.sCredential, &identityLease, BrowserLane::Terminal, || false,
            |mut recordSocket, _, _| Box::pin(async move { recordSocket.recv().await }),
        )).await.unwrap().unwrap().unwrap();
        let recordBoth = lockRegistry.lock().await.frecordReadBrowserActivity(&recordOwner).unwrap();
        assert_eq!(recordBoth.iLiveConnectionCount, 2);
        assert!(recordBoth.bPipelineConnected);
        assert_eq!(recordEngine.fiReadServingBrowserCount(), 2);
        tokio::time::timeout(Duration::from_secs(5),
            recordTerminalClient.write_all(&[0x82, 0x81, b'a', b'b', b'c', b'd', b't' ^ b'a'])).await.unwrap().unwrap();
        let (resultTerminal, resultTerminalDisconnect) = tokio::time::timeout(Duration::from_secs(5),
            recordTerminalTask.foptionaltFinish()).await.unwrap().unwrap();
        assert!(matches!(resultTerminal, Ok(Some(Ok(Message::Binary(baInput)))) if baInput.as_ref() == b"t"));
        assert!(resultTerminalDisconnect.is_ok());
        let recordOnlyPipeline = lockRegistry.lock().await.frecordReadBrowserActivity(&recordOwner).unwrap();
        assert_eq!(recordOnlyPipeline.iLiveConnectionCount, 1);
        assert!(recordOnlyPipeline.bPipelineConnected);
        assert_eq!(recordEngine.fiReadServingBrowserCount(), 1);
        {
            let futureFinish = recordSocketTask.foptionaltFinish();
            tokio::pin!(futureFinish);
            assert!(futures_util::poll!(&mut futureFinish).is_pending());
        }
        tokio::time::timeout(Duration::from_secs(5), async {
            let mut baUpgrade = Vec::new();
            while !baUpgrade.ends_with(b"\r\n\r\n") {
                assert!(baUpgrade.len() < 4096);
                let mut baByte = [0u8; 1];
                recordClient.read_exact(&mut baByte).await.unwrap();
                baUpgrade.push(baByte[0]);
            }
            assert!(baUpgrade.starts_with(b"HTTP/1.1 101 "));
            recordClient.write_all(&[0x82, 0x81, b'a', b'b', b'c', b'd', b'x' ^ b'a']).await.unwrap();
            let mut baEcho = [0u8; 3];
            recordClient.read_exact(&mut baEcho).await.unwrap();
            assert_eq!(baEcho, [0x82, 0x01, b'x']);
        }).await.unwrap();
        let listExpired = {
            let dictRegistry = lockRegistry.lock().await;
            assert_eq!(dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap().iLiveConnectionCount, 1);
            recordEngine.flistDetectSessionExpiries(&dictRegistry, 0.0, 0.0).unwrap()
        };
        assert!(recordEngine.foptionalrecordCommitSessionExpiry(&lockRegistry, &listExpired[0],
            "cap", "idle", || "now".into()).await.unwrap().is_some());
        assert_eq!(recordEngine.fiReadServingBrowserCount(), 1);
        recordAllowExit.send(()).unwrap();
        let mut baClose = Vec::new();
        tokio::time::timeout(Duration::from_secs(5), recordClient.take(5).read_to_end(&mut baClose)).await.unwrap().unwrap();
        assert_eq!(baClose, b"\x88\x02\x11\x31");
        tokio::time::timeout(Duration::from_secs(5), async {
            while !recordSocketTask.optionaltaskServe.as_ref().unwrap().is_finished() {
                tokio::task::yield_now().await;
            }
        }).await.unwrap();

        let lockHeld = lockRegistry.lock().await;
        {
            let futureFinish = recordSocketTask.foptionaltFinish();
            tokio::pin!(futureFinish);
            assert!(futures_util::poll!(&mut futureFinish).is_pending());
        }
        assert!(recordSocketTask.optionaltaskServe.is_none());
        assert!(matches!(recordSocketTask.optionalresultJoin.as_ref(), Some(Ok(7))));
        assert_eq!(recordEngine.fiReadServingBrowserCount(), 0);
        assert_eq!(lockHeld.frecordReadBrowserActivity(&recordOwner).unwrap().iLiveConnectionCount, 1);
        drop(lockHeld);
        let (resultJoin, resultDisconnect) = tokio::time::timeout(Duration::from_secs(5),
            recordSocketTask.foptionaltFinish()).await.unwrap().unwrap();
        assert_eq!(resultJoin.unwrap(), 7);
        assert!(resultDisconnect.is_ok());
        let recordFinal = lockRegistry.lock().await.frecordReadBrowserActivity(&recordOwner).unwrap();
        assert_eq!(recordFinal.iLiveConnectionCount, 0);
        assert!(!recordFinal.bPipelineConnected);
        assert!(recordSocketTask.foptionaltFinish().await.is_none());
        assert_eq!(lockRegistry.lock().await.frecordReadBrowserActivity(&recordOwner), Ok(recordFinal));
        fnStopHttp(recordStop, taskServer).await;
    }

    #[tokio::test]
    async fn fnPreserveSocketAbortAndPanicWithoutTouchingASuccessorsAdmission() {
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let recordIssued = frecordRedeemBrowser(&recordEngine, iPort).await;
        let recordSuccessor = frecordRedeemBrowser(&recordEngine, iPort).await;
        for bAbort in [false, true] {
            let (mut dictRegistry, recordOwner, identityLease) = ftBindBrowserFixture(&recordIssued.sSessionId);
            let (recordConnection, recordClosure) = recordEngine.ftOpenBrowserConnection(&mut dictRegistry,
                &recordOwner, &recordIssued.sCredential, &identityLease, BrowserLane::Pipeline, false).unwrap();
            let (recordClient, recordSocket) = tokio::time::timeout(Duration::from_secs(10),
                ftOpenLoopbackSocket()).await.unwrap();
            let (recordReady, recordStarted) = oneshot::channel();
            let (recordProceed, recordHold) = oneshot::channel();
            let lockRegistry = Arc::new(Mutex::new(dictRegistry));
            let mut recordSocketTask: BrowserSocketTask<()> = BrowserSocketTask::frecordSpawn(
                &recordEngine, Arc::clone(&lockRegistry), recordConnection, recordClosure,
                move |_, recordClosure| Box::pin(async move {
                    recordReady.send(()).unwrap();
                    recordHold.await.unwrap();
                    drop(recordSocket);
                    drop(recordClosure);
                    panic!("fixture browser serving panic");
                }));
            tokio::time::timeout(Duration::from_secs(5), recordStarted).await.unwrap().unwrap();
            let identitySuccessorLease = LeaseIdentity::fidentityCreateLease("replacement-lease".into());
            let mut dictRegistry = lockRegistry.lock().await;
            let recordCurrent = dictRegistry.frecordReplaceAdoptedOwnership(&recordOwner, OwnershipIdentity::fidentityRecordOwnership(
                identityLease, identitySuccessorLease.clone(),
                LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal("8").unwrap()),
                BrowserSessionIdentity::fidentityCreateSession(recordSuccessor.sSessionId.clone()),
            )).unwrap();
            drop(dictRegistry);
            let (recordNewClient, recordNewSocket) = tokio::time::timeout(Duration::from_secs(10),
                ftOpenLoopbackSocket()).await.unwrap();
            let mut recordNewTask = foptionalrecordAdmitBrowserSocket(
                recordNewSocket, &recordEngine, Arc::clone(&lockRegistry), &recordCurrent,
                &recordSuccessor.sCredential, &identitySuccessorLease, BrowserLane::Pipeline, || false,
                |mut recordSocket, _, _| Box::pin(async move { recordSocket.recv().await }),
            ).await.unwrap().unwrap();
            let recordBefore = lockRegistry.lock().await.frecordReadBrowserActivity(&recordCurrent).unwrap();
            assert_eq!(recordEngine.fiReadServingBrowserCount(), 2);
            if bAbort { recordSocketTask.fnAbort(); } else { recordProceed.send(()).unwrap(); }
            tokio::time::timeout(Duration::from_secs(5), async {
                while !recordSocketTask.optionaltaskServe.as_ref().unwrap().is_finished() {
                    tokio::task::yield_now().await;
                }
            }).await.unwrap();
            assert_eq!(recordEngine.fiReadServingBrowserCount(), 1);
            let (resultJoin, resultDisconnect) = tokio::time::timeout(Duration::from_secs(5),
                recordSocketTask.foptionaltFinish()).await.unwrap().unwrap();
            let errorJoin = resultJoin.unwrap_err();
            assert_eq!(errorJoin.is_cancelled(), bAbort);
            assert_eq!(errorJoin.is_panic(), !bAbort);
            let Err((OwnershipRegistryError::StaleOwnership, recordRefusedConnection)) = resultDisconnect else {
                panic!("a stale disconnect must retain its original admission in the refusal");
            };
            assert!(recordSocketTask.foptionaltFinish().await.is_none());
            let mut dictRegistry = lockRegistry.lock().await;
            assert!(matches!(dictRegistry.fnRecordBrowserDisconnect(recordRefusedConnection),
                Err((OwnershipRegistryError::StaleOwnership, _))));
            assert_eq!(dictRegistry.frecordReadBrowserActivity(&recordCurrent), Ok(recordBefore));
            drop(dictRegistry);
            recordNewTask.fnAbort();
            let (resultNewJoin, resultNewDisconnect) = tokio::time::timeout(Duration::from_secs(5),
                recordNewTask.foptionaltFinish()).await.unwrap().unwrap();
            assert!(resultNewJoin.unwrap_err().is_cancelled() && resultNewDisconnect.is_ok());
            assert_eq!(recordEngine.fiReadServingBrowserCount(), 0);
            drop(recordClient);
            drop(recordNewClient);
        }
        fnStopHttp(recordStop, taskServer).await;
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnKeepHubCountsIndependentAndReleaseAnAbortBeforeTheFirstPoll() {
        let (recordFirstEngine, iFirstPort, recordFirstStop, taskFirstServer) = ftStartHttp().await;
        let (recordSecondEngine, iSecondPort, recordSecondStop, taskSecondServer) = ftStartHttp().await;
        let mut listSockets = Vec::new();
        for (recordEngine, iPort) in [(&recordFirstEngine, iFirstPort), (&recordSecondEngine, iSecondPort)] {
            let recordIssued = frecordRedeemBrowser(recordEngine, iPort).await;
            let (dictRegistry, recordOwner, identityLease) = ftBindBrowserFixture(&recordIssued.sSessionId);
            let lockRegistry = Arc::new(Mutex::new(dictRegistry));
            let (recordClient, recordSocket) = tokio::time::timeout(Duration::from_secs(10),
                ftOpenLoopbackSocket()).await.unwrap();
            let (recordStarted, recordPolled) = oneshot::channel();
            let recordSocketTask = foptionalrecordAdmitBrowserSocket(
                recordSocket, recordEngine, Arc::clone(&lockRegistry), &recordOwner,
                &recordIssued.sCredential, &identityLease, BrowserLane::Pipeline, || false,
                move |mut recordSocket, _, _| Box::pin(async move {
                    recordStarted.send(()).unwrap();
                    recordSocket.recv().await
                }),
            ).await.unwrap().unwrap();
            listSockets.push((recordSocketTask, recordClient, recordPolled, lockRegistry, recordOwner));
        }
        assert_eq!(recordFirstEngine.fiReadServingBrowserCount(), 1);
        assert_eq!(recordSecondEngine.fiReadServingBrowserCount(), 1);
        let (mut recordSecondTask, recordSecondClient, mut recordSecondPolled, lockSecondRegistry, recordSecondOwner) =
            listSockets.pop().unwrap();
        assert!(matches!(recordSecondPolled.try_recv(), Err(oneshot::error::TryRecvError::Empty)));
        recordSecondTask.fnAbort();
        assert!(tokio::time::timeout(Duration::from_secs(5), recordSecondPolled).await.unwrap().is_err());
        tokio::time::timeout(Duration::from_secs(5), async {
            while !recordSecondTask.optionaltaskServe.as_ref().unwrap().is_finished() {
                tokio::task::yield_now().await;
            }
        }).await.unwrap();
        assert_eq!(recordSecondEngine.fiReadServingBrowserCount(), 0);
        assert_eq!(recordFirstEngine.fiReadServingBrowserCount(), 1);
        assert_eq!(lockSecondRegistry.lock().await.frecordReadBrowserActivity(&recordSecondOwner).unwrap().iLiveConnectionCount, 1);
        let (resultSecondJoin, resultSecondDisconnect) = tokio::time::timeout(Duration::from_secs(5),
            recordSecondTask.foptionaltFinish()).await.unwrap().unwrap();
        assert!(resultSecondJoin.unwrap_err().is_cancelled() && resultSecondDisconnect.is_ok());
        drop(recordSecondClient);

        let (mut recordFirstTask, recordFirstClient, recordFirstPolled, _, _) = listSockets.pop().unwrap();
        tokio::time::timeout(Duration::from_secs(5), recordFirstPolled).await.unwrap().unwrap();
        recordFirstTask.fnAbort();
        let (resultFirstJoin, resultFirstDisconnect) = tokio::time::timeout(Duration::from_secs(5),
            recordFirstTask.foptionaltFinish()).await.unwrap().unwrap();
        assert!(resultFirstJoin.unwrap_err().is_cancelled() && resultFirstDisconnect.is_ok());
        assert_eq!(recordFirstEngine.fiReadServingBrowserCount(), 0);
        drop(recordFirstClient);
        fnStopHttp(recordFirstStop, taskFirstServer).await;
        fnStopHttp(recordSecondStop, taskSecondServer).await;
    }

    #[tokio::test]
    async fn fnFreeTheCurrentPipelineSlotAfterAbortOnlyOnce() {
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let recordIssued = frecordRedeemBrowser(&recordEngine, iPort).await;
        let (mut dictRegistry, recordOwner, identityLease) = ftBindBrowserFixture(&recordIssued.sSessionId);
        let (recordConnection, recordClosure) = recordEngine.ftOpenBrowserConnection(&mut dictRegistry,
            &recordOwner, &recordIssued.sCredential, &identityLease, BrowserLane::Pipeline, false).unwrap();
        let (recordClient, recordSocket) = tokio::time::timeout(Duration::from_secs(10),
            ftOpenLoopbackSocket()).await.unwrap();
        let lockRegistry = Arc::new(Mutex::new(dictRegistry));
        let (recordReady, recordStarted) = oneshot::channel();
        let mut recordSocketTask = BrowserSocketTask::frecordSpawn(
            &recordEngine, Arc::clone(&lockRegistry), recordConnection, recordClosure,
            move |_, recordClosure| Box::pin(async move {
                recordReady.send(()).unwrap();
                std::future::pending::<()>().await;
                drop(recordSocket);
                drop(recordClosure);
            }));
        tokio::time::timeout(Duration::from_secs(5), recordStarted).await.unwrap().unwrap();
        assert_eq!(lockRegistry.lock().await.frecordReadBrowserActivity(&recordOwner).unwrap().iLiveConnectionCount, 1);
        recordSocketTask.fnAbort();
        let (resultJoin, resultDisconnect) = tokio::time::timeout(Duration::from_secs(5),
            recordSocketTask.foptionaltFinish()).await.unwrap().unwrap();
        assert!(resultJoin.unwrap_err().is_cancelled());
        assert!(resultDisconnect.is_ok());
        let mut baResponse = Vec::new();
        tokio::time::timeout(Duration::from_secs(5), recordClient.take(4096).read_to_end(&mut baResponse)).await.unwrap().unwrap();
        assert!(baResponse.starts_with(b"HTTP/1.1 101 "));

        let (recordNext, recordNextActivity) = {
            let mut dictRegistry = lockRegistry.lock().await;
            let recordSettled = dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap();
            assert_eq!(recordSettled.iLiveConnectionCount, 0);
            assert!(!recordSettled.bPipelineConnected);
            let (recordNext, _) = recordEngine.ftOpenBrowserConnection(&mut dictRegistry,
                &recordOwner, &recordIssued.sCredential, &identityLease, BrowserLane::Pipeline, false).unwrap();
            let recordNextActivity = dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap();
            assert_eq!(recordNextActivity.iLiveConnectionCount, 1);
            assert!(recordNextActivity.bPipelineConnected);
            (recordNext, recordNextActivity)
        };
        assert!(tokio::time::timeout(Duration::from_secs(5), recordSocketTask.foptionaltFinish()).await.unwrap().is_none());
        let mut dictRegistry = lockRegistry.lock().await;
        assert_eq!(dictRegistry.frecordReadBrowserActivity(&recordOwner), Ok(recordNextActivity));
        assert!(dictRegistry.fnRecordBrowserDisconnect(recordNext).is_ok());
        drop(dictRegistry);
        fnStopHttp(recordStop, taskServer).await;
    }

    #[tokio::test]
    async fn fnAbortAnAbandonedSocketTaskWithoutClaimingItsDisconnect() {
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let recordIssued = frecordRedeemBrowser(&recordEngine, iPort).await;
        let (mut dictRegistry, recordOwner, identityLease) = ftBindBrowserFixture(&recordIssued.sSessionId);
        let (recordConnection, recordClosure) = recordEngine.ftOpenBrowserConnection(&mut dictRegistry,
            &recordOwner, &recordIssued.sCredential, &identityLease, BrowserLane::Pipeline, false).unwrap();
        let (recordClient, recordSocket) = tokio::time::timeout(Duration::from_secs(10), ftOpenLoopbackSocket()).await.unwrap();
        let (recordReady, recordStarted) = oneshot::channel();
        let (recordLifetime, recordAborted) = oneshot::channel();
        let lockRegistry = Arc::new(Mutex::new(dictRegistry));
        let recordSocketTask = BrowserSocketTask::frecordSpawn(&recordEngine, Arc::clone(&lockRegistry), recordConnection, recordClosure,
            move |_, recordClosure| Box::pin(async move {
                recordReady.send(()).unwrap();
                std::future::pending::<()>().await;
                drop(recordSocket);
                drop(recordClosure);
                let _ = recordLifetime.send(());
            }));
        tokio::time::timeout(Duration::from_secs(5), recordStarted).await.unwrap().unwrap();
        assert_eq!(recordEngine.fiReadServingBrowserCount(), 1);
        drop(recordSocketTask);
        assert!(tokio::time::timeout(Duration::from_secs(5), recordAborted).await.unwrap().is_err());
        tokio::time::timeout(Duration::from_secs(5), async {
            while recordEngine.fiReadServingBrowserCount() != 0 { tokio::task::yield_now().await; }
        }).await.unwrap();
        let mut dictRegistry = lockRegistry.lock().await;
        assert_eq!(dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap().iLiveConnectionCount, 1);
        assert!(matches!(recordEngine.ftOpenBrowserConnection(&mut dictRegistry, &recordOwner,
            &recordIssued.sCredential, &identityLease, BrowserLane::Pipeline, false),
            Err(BrowserConnectionError::Owner(OwnershipRegistryError::DuplicatePipeline))));
        drop(dictRegistry);
        drop(recordClient);
        fnStopHttp(recordStop, taskServer).await;
    }

    async fn fnConfirmLoopbackSocketAcceptsInput<T, E>(
        recordClient: &mut TcpStream, genericReader: &mut T,
    )
    where
        T: futures_util::Stream<Item = Result<axum::extract::ws::Message, E>> + Unpin,
    {
        use futures_util::StreamExt;

        let baClientFrame = [0x82, 0x81, b'a', b'b', b'c', b'd', b'x' ^ b'a'];
        recordClient.write_all(&baClientFrame).await.unwrap();
        let recordFrame = tokio::time::timeout(Duration::from_secs(5), genericReader.next()).await.unwrap();
        assert!(matches!(recordFrame, Some(Ok(axum::extract::ws::Message::Binary(baInput)))
            if baInput.as_ref() == b"x"));
    }

    #[tokio::test]
    async fn fnCloseOnlyTheExpiredBrowsersPipelineAndTerminal() {
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let recordIssued = frecordRedeemBrowser(&recordEngine, iPort).await;
        let recordPeer = frecordRedeemBrowser(&recordEngine, iPort).await;
        let (mut dictRegistry, recordOwner, identityLease) = ftBindBrowserFixture(&recordIssued.sSessionId);
        let (recordOther, identityOther) = ftAdoptBrowserFixture(&mut dictRegistry, &recordPeer.sSessionId,
            "other-name", "other-id", "other-lease");
        let (recordUntouched, mut recordNotice) = recordEngine.ftOpenBrowserConnection(&mut dictRegistry,
            &recordOther, &recordPeer.sCredential, &identityOther, BrowserLane::Pipeline, false).unwrap();
        let mut listSockets = Vec::new();
        for recordLane in [BrowserLane::Pipeline, BrowserLane::Terminal] {
            let (recordClient, recordWriter) = tokio::time::timeout(Duration::from_secs(10),
                ftOpenLoopbackSocket()).await.unwrap();
            let (recordConnection, recordExpiry) = recordEngine.ftOpenBrowserConnection(&mut dictRegistry,
                &recordOwner, &recordIssued.sCredential, &identityLease, recordLane, false).unwrap();
            listSockets.push((recordConnection, recordExpiry, recordClient, recordWriter));
        }
        let listExpired = recordEngine.flistDetectSessionExpiries(&dictRegistry, 0.0, 0.0).unwrap();
        let recordObserved = listExpired.iter().find(|recordExpiry| recordExpiry.sSessionId == recordIssued.sSessionId).unwrap();
        let mut lockRegistry = tokio::sync::Mutex::new(dictRegistry);
        assert!(recordEngine.foptionalrecordCommitSessionExpiry(&lockRegistry, recordObserved,
            "cap", "idle", || "now".into()).await.unwrap().is_some());
        assert!(!recordEngine.fbValidateCredential(&recordIssued.sCredential).unwrap());
        assert_eq!(lockRegistry.get_mut().frecordReadBrowserActivity(&recordOwner).unwrap().iLiveConnectionCount, 2);
        for (recordConnection, recordExpiry, recordClient, recordWriter) in listSockets {
            fnExpectLoopbackUnauthorizedClose(recordClient, recordWriter, recordExpiry).await;
            assert!(lockRegistry.get_mut().fnRecordBrowserDisconnect(recordConnection).is_ok());
        }
        assert_eq!(lockRegistry.get_mut().frecordReadBrowserActivity(&recordOwner).unwrap().iLiveConnectionCount, 0);
        assert!(matches!(recordNotice.try_recv(), Err(tokio::sync::broadcast::error::TryRecvError::Empty)));
        assert!(recordEngine.fbAuthorizeBrowserFrame(lockRegistry.get_mut(), &recordUntouched, &recordPeer.sCredential).unwrap());
        assert!(lockRegistry.get_mut().fnRecordBrowserDisconnect(recordUntouched).is_ok());
        fnStopHttp(recordStop, taskServer).await;
    }

    #[tokio::test]
    async fn fnFenceOnlyTheQuarantinedPipelineAfterFailedStartSettlement() {
        use tokio::sync::broadcast::error::TryRecvError;
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        for (bDaemonAnswered, bJournal, bNewer, bPoison) in [
            (false, false, false, true), (true, false, false, true), (true, true, false, false),
            (false, false, true, true), (true, false, true, false), (true, true, true, false),
        ] {
            let recordIssued = frecordRedeemBrowser(&recordEngine, iPort).await;
            let recordPeer = frecordRedeemBrowser(&recordEngine, iPort).await;
            let (mut dictRegistry, recordOwner, identityLease) = ftBindBrowserFixture(&recordIssued.sSessionId);
            let (recordOther, identityOther) = ftAdoptBrowserFixture(&mut dictRegistry, &recordPeer.sSessionId,
                "other-name", "other-id", "other-lease");
            let (recordPeerConnection, mut recordPeerNotice) = recordEngine.ftOpenBrowserConnection(&mut dictRegistry,
                &recordOther, &recordPeer.sCredential, &identityOther, BrowserLane::Pipeline, false).unwrap();
            let (recordPipeline, mut recordPipelineNotice) = recordEngine.ftOpenBrowserConnection(&mut dictRegistry,
                &recordOwner, &recordIssued.sCredential, &identityLease, BrowserLane::Pipeline, false).unwrap();
            let (recordTerminal, mut recordTerminalNotice) = recordEngine.ftOpenBrowserConnection(&mut dictRegistry,
                &recordOwner, &recordIssued.sCredential, &identityLease, BrowserLane::Terminal, false).unwrap();
            let (mut recordPipelineClient, mut recordPipelineSocket) = tokio::time::timeout(
                Duration::from_secs(10), ftOpenLoopbackSocket()).await.unwrap();
            let (mut recordTerminalClient, mut recordTerminalSocket) = tokio::time::timeout(
                Duration::from_secs(10), ftOpenLoopbackSocket()).await.unwrap();
            let (mut recordPeerClient, mut recordPeerSocket) = tokio::time::timeout(
                Duration::from_secs(10), ftOpenLoopbackSocket()).await.unwrap();

            let recordFailed = dictRegistry.foptionalrecordReserveStart(
                &recordOwner, PythonString::fsCreateFromUnicode("failed-start")).unwrap().unwrap();
            let mut recordTask = ReservedStartTask::frecordIssue(
                &mut dictRegistry, &recordOwner, Arc::clone(&recordFailed)).unwrap();
            recordTask.fnRequestCancel(&recordFailed).unwrap();
            let optionalrecordNewer = if bNewer {
                assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordOwner, &recordFailed, S_FIRST_CREATED_CONTAINER_ID), Ok(true));
                Some(dictRegistry.foptionalrecordReserveStart(
                    &recordOwner, PythonString::fsCreateFromUnicode("newer-start")).unwrap().unwrap())
            } else { None };
            assert!(recordEngine.fbAuthorizeBrowserFrame(&dictRegistry, &recordPipeline,
                &recordIssued.sCredential).unwrap());
            let mut recordDaemon = ReservationDaemonObservation::frecordCapture(
                &recordTask, &recordFailed, bDaemonAnswered.then_some(&[])).unwrap();
            recordDaemon.fnRecordRecheck(&recordTask, &recordFailed, Some(&[])).unwrap();
            assert_eq!(recordEngine.ftSettleBrowserFailedStart(&mut dictRegistry, &recordOwner,
                &recordFailed, &recordTask, &identityLease, recordDaemon, bJournal), Ok((!bNewer, false)));
            assert!(recordEngine.fbValidateCredential(&recordIssued.sCredential).unwrap());
            assert_eq!(recordEngine.fbAuthorizeBrowserFrame(&dictRegistry, &recordPipeline,
                &recordIssued.sCredential).unwrap(), !bPoison);
            if bPoison {
                fnExpectLoopbackUnauthorizedClose(recordPipelineClient, recordPipelineSocket, recordPipelineNotice).await;
            } else {
                assert!(matches!(recordPipelineNotice.try_recv(), Err(TryRecvError::Empty)));
                fnConfirmLoopbackSocketAcceptsInput(&mut recordPipelineClient, &mut recordPipelineSocket).await;
            }
            assert!(matches!(recordTerminalNotice.try_recv(), Err(TryRecvError::Empty)));
            assert!(recordEngine.fbAuthorizeBrowserFrame(&dictRegistry, &recordTerminal, &recordIssued.sCredential).unwrap());
            fnConfirmLoopbackSocketAcceptsInput(&mut recordTerminalClient, &mut recordTerminalSocket).await;
            assert!(matches!(recordPeerNotice.try_recv(), Err(TryRecvError::Empty)));
            assert!(recordEngine.fbAuthorizeBrowserFrame(&dictRegistry, &recordPeerConnection, &recordPeer.sCredential).unwrap());
            fnConfirmLoopbackSocketAcceptsInput(&mut recordPeerClient, &mut recordPeerSocket).await;
            if let Some(recordNewer) = optionalrecordNewer {
                assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordOwner, &recordNewer, S_FIRST_CREATED_CONTAINER_ID), Ok(true));
            }
            for recordConnection in [recordPipeline, recordTerminal, recordPeerConnection] {
                assert!(dictRegistry.fnRecordBrowserDisconnect(recordConnection).is_ok());
            }
        }
        fnStopHttp(recordStop, taskServer).await;
    }

    fn ftIssueFreshStartFixture() -> (RuntimeOwnershipRegistry, OwnershipSnapshot, LeaseIdentity, Arc<StartReservation>, ReservedStartTask) {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let identityLease = LeaseIdentity::fidentityCreateLease("fixture-lease".into());
        let identityOwnership = OwnershipIdentity::fidentityRecordOwnership(
            LeaseIdentity::fidentityCreateLease(S_NO_PRIOR_OWNER.into()), identityLease.clone(),
            LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal("7").unwrap()),
            BrowserSessionIdentity::fidentityCreateSession("fixture-browser".into()),
        );
        let (recordOwner, recordReservation) = dictRegistry.ftRecordAdoptedStart(
            ResourceName::fsCreate("fixture-name".into()), ResourceId::fidentityCreateId("distinct-id".into()),
            identityOwnership, PythonString::fsCreateFromUnicode("fixture-start")).unwrap();
        let recordTask = ReservedStartTask::frecordIssue(&mut dictRegistry, &recordOwner, Arc::clone(&recordReservation)).unwrap();
        (dictRegistry, recordOwner, identityLease, recordReservation, recordTask)
    }

    fn fnLaunchSettlementFixture(recordTask: &mut ReservedStartTask, recordReservation: &Arc<StartReservation>, bWait: bool) {
        let mut processCommand = if bWait { Command::new("/bin/sleep") } else { Command::new("/bin/sh") };
        if bWait { processCommand.arg("10"); } else { processCommand.args(["-c", "exit 17"]); }
        recordTask.fnLaunchChild(recordReservation, processCommand, Vec::new(),
            OwnedChildCaptureLimits { iMaximumInputBytes: 0, iMaximumStdoutBytes: 64, iMaximumStderrBytes: 64 },
            OwnedChildTiming { optionalrecordExecutionDeadline: None,
                recordTerminateGrace: Duration::from_secs(1), recordFinalWaitGrace: Duration::from_secs(3),
                recordPipeDrainGrace: Duration::from_secs(1) }).unwrap();
    }

    #[tokio::test]
    async fn fnRequireTheInitiatingBrowserAndIssuedLabelToAcknowledgeAFailedStart() {
        use StartRetryObservation::{AlreadyPending, ForeignPending, NoPriorFailure, UnacknowledgedFailure};
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let recordIssued = frecordRedeemBrowser(&recordEngine, iPort).await;
        let recordPeer = frecordRedeemBrowser(&recordEngine, iPort).await;
        let (mut dictRegistry, recordOwner, identityLease) = ftBindBrowserFixture(&recordIssued.sSessionId);
        let sName = ResourceName::fsCreate("fixture-name".into());
        let sOperation = "0123456789abcdef0123456789abcdef";
        let recordStart = dictRegistry.foptionalrecordReserveStart(
            &recordOwner, PythonString::fsCreateFromUnicode(sOperation)).unwrap().unwrap();
        let mut recordTask = ReservedStartTask::frecordIssue(
            &mut dictRegistry, &recordOwner, Arc::clone(&recordStart)).unwrap();
        let sLabel = recordTask.fsBorrowReservationLabel(&recordStart).unwrap().to_owned();
        assert!(sLabel != sOperation);
        let sCredential = recordIssued.fsBorrowCredential();
        let sOther = recordPeer.fsBorrowCredential();
        assert_eq!(recordEngine.ftCheckBrowserStartRetry(&mut dictRegistry, &sName, sCredential, Some(&sLabel)),
            Ok((AlreadyPending { optionalsReservationLabel: Some(sLabel.clone()) }, false)));
        assert_eq!(recordEngine.ftCheckBrowserStartRetry(&mut dictRegistry, &sName, sOther, Some(&sLabel)),
            Ok((ForeignPending, false)));
        recordTask.fnRequestCancel(&recordStart).unwrap();
        let recordDaemon = ReservationDaemonObservation::frecordCapture(&recordTask, &recordStart, None).unwrap();
        assert_eq!(recordEngine.ftSettleBrowserFailedStart(&mut dictRegistry, &recordOwner,
            &recordStart, &recordTask, &identityLease, recordDaemon, false), Ok((true, false)));
        drop(recordTask);
        assert_eq!(recordEngine.ftCheckBrowserStartRetry(&mut dictRegistry, &sName, recordIssued.fsBorrowSessionId(),
            Some(&sLabel)), Err(BrowserConnectionError::InvalidCredential));
        assert_eq!(recordEngine.ftCheckBrowserStartRetry(&mut dictRegistry, &sName, sOther, Some(&sLabel)),
            Ok((NoPriorFailure, false)));
        for optionalsLabel in [Some(sOperation), Some(""), None] {
            assert_eq!(recordEngine.ftCheckBrowserStartRetry(&mut dictRegistry, &sName, sCredential, optionalsLabel),
                Ok((UnacknowledgedFailure, false)));
        }
        for bAcknowledged in [true, false] {
            assert_eq!(recordEngine.ftCheckBrowserStartRetry(&mut dictRegistry, &sName, sCredential, Some(&sLabel)),
                Ok((NoPriorFailure, bAcknowledged)));
            assert_eq!(dictRegistry.fbReadPoisonPresence(&recordOwner), Ok(true));
        }
        fnStopHttp(recordStop, taskServer).await;
    }

    const S_FIRST_CREATED_CONTAINER_ID: &str = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";

    #[tokio::test]
    async fn fnIssueOnlyTheCurrentStartForItsBoundBrowser() {
        use StartPollObservation::Pending;

        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let recordOriginal = frecordRedeemBrowser(&recordEngine, iPort).await;
        let recordSuccessor = frecordRedeemBrowser(&recordEngine, iPort).await;
        let recordRevoked = frecordRedeemBrowser(&recordEngine, iPort).await;
        let sOriginalCredential = recordOriginal.fsBorrowCredential();
        let sSuccessorCredential = recordSuccessor.fsBorrowCredential();
        assert!(sOriginalCredential != sSuccessorCredential);
        assert!(recordEngine.fbRevokeSessionWithNotice(recordRevoked.fsBorrowSessionId(), "revoked", "").unwrap());
        let (mut dictRegistry, recordOwner, identityLease) = ftBindBrowserFixture(recordOriginal.fsBorrowSessionId());
        let recordReservation = dictRegistry.foptionalrecordReserveStart(&recordOwner,
            PythonString::fsCreateFromUnicode("fixture-start")).unwrap().unwrap();
        let (recordPeer, _) = ftAdoptBrowserFixture(&mut dictRegistry, "", "peer-name", "peer-id", "peer-lease");
        let recordForeign = dictRegistry.foptionalrecordReserveStart(&recordPeer,
            PythonString::fsCreateFromUnicode("fixture-start")).unwrap().unwrap();
        for sInvalidCredential in ["", "wrong-credential", "fixture-lease", recordOriginal.fsBorrowSessionId(),
            recordRevoked.fsBorrowCredential()]
        {
            assert_eq!(recordEngine.frecordIssueBrowserStartTask(&mut dictRegistry, &recordOwner, sInvalidCredential,
                Arc::clone(&recordReservation)).err(), Some(BrowserConnectionError::InvalidCredential));
        }
        assert_eq!(recordEngine.frecordIssueBrowserStartTask(&mut dictRegistry, &recordOwner, sSuccessorCredential,
            Arc::clone(&recordReservation)).err(), Some(BrowserConnectionError::ForeignStartSession));
        assert_eq!(recordEngine.frecordIssueBrowserStartTask(&mut dictRegistry, &recordOwner, sOriginalCredential,
            recordForeign).err(), Some(BrowserConnectionError::Owner(OwnershipRegistryError::StaleStartReservation)));

        let recordTransferred = dictRegistry.frecordReplaceAdoptedOwnership(&recordOwner,
            OwnershipIdentity::fidentityRecordOwnership(identityLease, LeaseIdentity::fidentityCreateLease("new-lease".into()),
                LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal("8").unwrap()),
                BrowserSessionIdentity::fidentityCreateSession(recordSuccessor.fsBorrowSessionId().into()))).unwrap();
        assert_eq!(recordEngine.frecordIssueBrowserStartTask(&mut dictRegistry, &recordOwner, sOriginalCredential,
            Arc::clone(&recordReservation)).err(), Some(BrowserConnectionError::Owner(OwnershipRegistryError::StaleOwnership)));
        assert_eq!(recordEngine.frecordIssueBrowserStartTask(&mut dictRegistry, &recordTransferred, sOriginalCredential,
            Arc::clone(&recordReservation)).err(), Some(BrowserConnectionError::ForeignStartSession));
        let sName = ResourceName::fsCreate("fixture-name".into());
        assert_eq!(recordEngine.frecordObserveBrowserStartPoll(&mut dictRegistry, &sName, sSuccessorCredential),
            Ok(Pending { optionalsReservationLabel: None, bHeartbeatStale: false }));
        let recordTask = recordEngine.frecordIssueBrowserStartTask(&mut dictRegistry, &recordTransferred, sSuccessorCredential,
            Arc::clone(&recordReservation)).unwrap();
        let sLabel = recordTask.fsBorrowReservationLabel(&recordReservation).unwrap();
        assert_eq!(recordEngine.frecordIssueBrowserStartTask(&mut dictRegistry, &recordTransferred, sSuccessorCredential,
            recordReservation).err(), Some(BrowserConnectionError::Owner(OwnershipRegistryError::StartTaskAlreadyIssued)));
        assert_eq!(recordEngine.frecordObserveBrowserStartPoll(&mut dictRegistry, &sName, sSuccessorCredential),
            Ok(Pending { optionalsReservationLabel: Some(sLabel.into()), bHeartbeatStale: false }));
        fnStopHttp(recordStop, taskServer).await;
    }

    #[tokio::test]
    async fn fnKeepLegacyUnboundStartOutcomeWithTheAuthenticatedInitiator() {
        use StartPollObservation::{Denied, Failed, Pending};

        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let recordInitiator = frecordRedeemBrowser(&recordEngine, iPort).await;
        let recordPeer = frecordRedeemBrowser(&recordEngine, iPort).await;
        let sCredential = recordInitiator.fsBorrowCredential();
        let sPeerCredential = recordPeer.fsBorrowCredential();
        assert!(sCredential != sPeerCredential);
        let (mut dictRegistry, recordOwner, identityLease) = ftBindBrowserFixture("");
        let sName = ResourceName::fsCreate("fixture-name".into());
        let recordReservation = dictRegistry.foptionalrecordReserveStart(&recordOwner,
            PythonString::fsCreateFromUnicode("fixture-start")).unwrap().unwrap();
        assert_eq!(recordEngine.frecordObserveBrowserStartPoll(&mut dictRegistry, &sName, sCredential), Ok(Denied));
        let recordTask = recordEngine.frecordIssueBrowserStartTask(&mut dictRegistry, &recordOwner, sCredential,
            Arc::clone(&recordReservation)).unwrap();
        let sLabel = recordTask.fsBorrowReservationLabel(&recordReservation).unwrap();
        assert_eq!(recordEngine.frecordIssueBrowserStartTask(&mut dictRegistry, &recordOwner, sPeerCredential,
            Arc::clone(&recordReservation)).err(), Some(BrowserConnectionError::Owner(OwnershipRegistryError::StartTaskAlreadyIssued)));
        assert_eq!(recordOwner.ftBorrowBrowserBinding(), ("fixture-name", ""));
        let identityInitiator = BrowserSessionIdentity::fidentityCreateSession(recordInitiator.fsBorrowSessionId().into());
        assert_eq!(dictRegistry.fbBrowserSessionOwnsLease(&recordOwner, &identityInitiator, &identityLease), Ok(false));
        assert_eq!(recordEngine.frecordObserveBrowserStartPoll(&mut dictRegistry, &sName, sCredential),
            Ok(Pending { optionalsReservationLabel: Some(sLabel.into()), bHeartbeatStale: false }));
        assert_eq!(recordEngine.frecordObserveBrowserStartPoll(&mut dictRegistry, &sName, sPeerCredential), Ok(Denied));
        assert_eq!(dictRegistry.ftSettleFailedStart(&recordOwner, &recordReservation, &identityLease, true, true),
            Ok((true, false)));
        assert_eq!(recordEngine.frecordObserveBrowserStartPoll(&mut dictRegistry, &sName, sPeerCredential), Ok(Denied));
        assert_eq!(recordEngine.frecordObserveBrowserStartPoll(&mut dictRegistry, &sName, sCredential),
            Ok(Failed { sReservationLabel: sLabel.into(), bQuarantined: false, optionalsSafeError: None }));
        fnStopHttp(recordStop, taskServer).await;
    }

    #[tokio::test]
    async fn fnObserveStartProgressOnlyWithAnActiveEntitledBrowserCredential() {
        use StartPollObservation::{Denied, MissingResult, Owned, Pending, SucceededCurrent};

        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let recordIssued = frecordRedeemBrowser(&recordEngine, iPort).await;
        let recordSuccessor = frecordRedeemBrowser(&recordEngine, iPort).await;
        let recordPeer = frecordRedeemBrowser(&recordEngine, iPort).await;
        let sCredential = recordIssued.fsBorrowCredential();
        let sSuccessorCredential = recordSuccessor.fsBorrowCredential();
        let sPeerCredential = recordPeer.fsBorrowCredential();
        assert!(sCredential != sSuccessorCredential && sCredential != sPeerCredential
            && sSuccessorCredential != sPeerCredential);
        let (mut dictRegistry, recordOwner, identityLease) = ftBindBrowserFixture(recordIssued.fsBorrowSessionId());
        let sName = ResourceName::fsCreate("fixture-name".into());
        let sWrongName = ResourceName::fsCreate("distinct-id".into());
        let recordStart = dictRegistry.foptionalrecordReserveStart(&recordOwner,
            PythonString::fsCreateFromUnicode("fixture-operation")).unwrap().unwrap();
        assert_eq!(recordEngine.frecordObserveBrowserStartPoll(&mut dictRegistry, &sName, sCredential),
            Ok(Pending { optionalsReservationLabel: None, bHeartbeatStale: false }));
        assert_eq!(recordEngine.frecordObserveBrowserStartPoll(&mut dictRegistry, &sName, sPeerCredential), Ok(Denied));
        let recordTask = ReservedStartTask::frecordIssue(&mut dictRegistry, &recordOwner, Arc::clone(&recordStart)).unwrap();
        let sLabel = recordTask.fsBorrowReservationLabel(&recordStart).unwrap();
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession(recordIssued.fsBorrowSessionId().into());
        let recordPending = Pending { optionalsReservationLabel: Some(sLabel.into()), bHeartbeatStale: false };
        assert_eq!(dictRegistry.frecordObserveStartPoll(&sName, Some(&identityBrowser)), recordPending);

        for sWrongCredential in ["", "wrong-credential", "fixture-lease", recordIssued.fsBorrowSessionId(),
            recordSuccessor.fsBorrowSessionId(), sLabel]
        {
            assert_eq!(recordEngine.frecordObserveBrowserStartPoll(&mut dictRegistry, &sName, sWrongCredential),
                Err(BrowserConnectionError::InvalidCredential));
        }
        assert_eq!(recordEngine.frecordObserveBrowserStartPoll(&mut dictRegistry, &sWrongName, sCredential), Ok(MissingResult));
        for (sReader, recordExpected) in [(sCredential, recordPending.clone()),
            (sCredential, recordPending), (sPeerCredential, Denied)]
        {
            assert_eq!(recordEngine.frecordObserveBrowserStartPoll(&mut dictRegistry, &sName, sReader), Ok(recordExpected));
        }
        assert_eq!(dictRegistry.fbBrowserSessionOwnsLease(&recordOwner, &identityBrowser, &identityLease), Ok(true));
        assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordOwner, &recordStart, S_FIRST_CREATED_CONTAINER_ID), Ok(true));
        let recordSettled = SucceededCurrent {
            sReservationLabel: sLabel.into(), optionalsContainerId: Some(S_FIRST_CREATED_CONTAINER_ID.into()),
        };
        assert_eq!(recordEngine.frecordObserveBrowserStartPoll(&mut dictRegistry, &sName, sCredential), Ok(recordSettled.clone()));

        let identityNextLease = LeaseIdentity::fidentityCreateLease("replacement-lease".into());
        let identitySuccessor = BrowserSessionIdentity::fidentityCreateSession(recordSuccessor.fsBorrowSessionId().into());
        let recordNext = dictRegistry.frecordReplaceAdoptedOwnership(&recordOwner, OwnershipIdentity::fidentityRecordOwnership(
            identityLease, identityNextLease.clone(), LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal("8").unwrap()),
            identitySuccessor.clone(),
        )).unwrap();
        for (sReader, recordExpected) in [(sCredential, Denied), (sPeerCredential, Denied),
            (sSuccessorCredential, recordSettled.clone()), (sSuccessorCredential, recordSettled)]
        {
            assert_eq!(recordEngine.frecordObserveBrowserStartPoll(&mut dictRegistry, &sName, sReader), Ok(recordExpected));
        }
        assert!(recordEngine.fbRevokeSessionWithNotice(recordSuccessor.fsBorrowSessionId(), "revoked", "").unwrap());
        assert_eq!(recordEngine.frecordObserveBrowserStartPoll(&mut dictRegistry, &sName, sSuccessorCredential),
            Err(BrowserConnectionError::InvalidCredential));
        assert_eq!(dictRegistry.fbBrowserSessionOwnsLease(&recordNext, &identitySuccessor, &identityNextLease), Ok(true));

        let sOtherName = ResourceName::fsCreate("other-name".into());
        let _ = ftAdoptBrowserFixture(&mut dictRegistry, recordPeer.fsBorrowSessionId(), "other-name", "other-id", "other-lease");
        assert_eq!(recordEngine.frecordObserveBrowserStartPoll(&mut dictRegistry, &sOtherName, sPeerCredential),
            Ok(Owned { optionalsContainerId: None }));
        assert_eq!(recordEngine.frecordObserveBrowserStartPoll(&mut dictRegistry, &sOtherName, sCredential), Ok(MissingResult));
        fnStopHttp(recordStop, taskServer).await;
    }

    #[tokio::test]
    async fn fnObserveAFailedStartWithoutConsumingItsAcknowledgement() {
        use StartPollObservation::{Denied, Failed};
        use StartRetryObservation::{NoPriorFailure, UnacknowledgedFailure};

        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let recordIssued = frecordRedeemBrowser(&recordEngine, iPort).await;
        let recordPeer = frecordRedeemBrowser(&recordEngine, iPort).await;
        let sCredential = recordIssued.fsBorrowCredential();
        let (mut dictRegistry, recordOwner, identityLease) = ftBindBrowserFixture(recordIssued.fsBorrowSessionId());
        let sName = ResourceName::fsCreate("fixture-name".into());
        let recordStart = dictRegistry.foptionalrecordReserveStart(&recordOwner,
            PythonString::fsCreateFromUnicode("fixture-operation")).unwrap().unwrap();
        let recordTask = ReservedStartTask::frecordIssue(&mut dictRegistry, &recordOwner, Arc::clone(&recordStart)).unwrap();
        let sLabel = recordTask.fsBorrowReservationLabel(&recordStart).unwrap();
        assert_eq!(dictRegistry.ftSettleFailedStart(&recordOwner, &recordStart, &identityLease, false, false), Ok((true, false)));
        for _ in 0..2 {
            assert_eq!(recordEngine.frecordObserveBrowserStartPoll(&mut dictRegistry, &sName, sCredential),
                Ok(Failed { sReservationLabel: sLabel.into(), bQuarantined: true, optionalsSafeError: None }));
            assert_eq!(recordEngine.frecordObserveBrowserStartPoll(&mut dictRegistry, &sName, recordPeer.fsBorrowCredential()), Ok(Denied));
            assert_eq!(recordEngine.ftCheckBrowserStartRetry(&mut dictRegistry, &sName, sCredential, None),
                Ok((UnacknowledgedFailure, false)));
        }
        assert_eq!(recordEngine.ftCheckBrowserStartRetry(&mut dictRegistry, &sName, sCredential, Some(sLabel)),
            Ok((NoPriorFailure, true)));
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordOwner), Ok(true));
        fnStopHttp(recordStop, taskServer).await;
    }

    #[tokio::test]
    async fn fnAuthorizeExactStartCancellationBeforeSignallingTheHeldChild() {
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let recordIssued = frecordRedeemBrowser(&recordEngine, iPort).await;
        let recordPeer = frecordRedeemBrowser(&recordEngine, iPort).await;
        assert!(recordPeer.sCredential != recordIssued.sCredential && recordPeer.sSessionId != recordIssued.sSessionId);
        let (mut dictRegistry, recordOwner, _) = ftBindBrowserFixture(&recordIssued.sSessionId);
        let recordReservation = dictRegistry.foptionalrecordReserveStart(
            &recordOwner, PythonString::fsCreateFromUnicode("fixture-operation")).unwrap().unwrap();
        let mut recordTask = ReservedStartTask::frecordIssue(
            &mut dictRegistry, &recordOwner, Arc::clone(&recordReservation)).unwrap();
        fnLaunchSettlementFixture(&mut recordTask, &recordReservation, true);
        let sLabel = recordTask.fsBorrowReservationLabel(&recordReservation).unwrap().to_owned();
        for (sCredential, optionalsLabel, errorExpected) in [
            (recordIssued.fsBorrowSessionId(), Some(sLabel.as_str()), BrowserConnectionError::InvalidCredential),
            (recordPeer.fsBorrowCredential(), Some(sLabel.as_str()), BrowserConnectionError::ForeignStartSession),
            (recordPeer.fsBorrowCredential(), Some("stale"), BrowserConnectionError::ForeignStartSession),
            (recordPeer.fsBorrowCredential(), None, BrowserConnectionError::ForeignStartSession),
            (recordIssued.fsBorrowCredential(), Some("stale"), BrowserConnectionError::StaleStartLabel),
            (recordIssued.fsBorrowCredential(), Some("fixture-operation"), BrowserConnectionError::StaleStartLabel),
        ] {
            assert_eq!(recordEngine.frecordMarkBrowserStartCancelRequested(&dictRegistry, &recordOwner,
                sCredential, &recordReservation, &mut recordTask, optionalsLabel).err(), Some(errorExpected));
            assert_eq!(recordTask.ftReadCancelledDirectSettlement(&recordReservation), Err(OwnedChildRefusal::StartAdmissionOpen));
        }
        let (_, _, _, recordOtherReservation, mut recordOtherTask) = ftIssueFreshStartFixture();
        assert_eq!(recordEngine.frecordMarkBrowserStartCancelRequested(&dictRegistry, &recordOwner,
            recordIssued.fsBorrowCredential(), &recordReservation, &mut recordOtherTask, Some(&sLabel)).err(),
            Some(BrowserConnectionError::StartTask(OwnedChildRefusal::WrongStartReservation)));
        assert_eq!(recordOtherTask.ftReadCancelledDirectSettlement(&recordOtherReservation), Err(OwnedChildRefusal::StartAdmissionOpen));

        let recordSuccessor = dictRegistry.frecordReplaceAdoptedOwnership(&recordOwner, OwnershipIdentity::fidentityRecordOwnership(
            LeaseIdentity::fidentityCreateLease("fixture-lease".into()),
            LeaseIdentity::fidentityCreateLease("replacement-lease".into()),
            LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal("8").unwrap()),
            BrowserSessionIdentity::fidentityCreateSession(recordIssued.sSessionId.clone()),
        )).unwrap();
        assert_eq!(recordEngine.frecordMarkBrowserStartCancelRequested(&dictRegistry, &recordOwner,
            recordIssued.fsBorrowCredential(), &recordReservation, &mut recordTask, Some(&sLabel)).err(),
            Some(BrowserConnectionError::Owner(OwnershipRegistryError::StaleOwnership)));
        assert_eq!(recordTask.ftReadCancelledDirectSettlement(&recordReservation), Err(OwnedChildRefusal::StartAdmissionOpen));
        let recordWait = recordEngine.frecordMarkBrowserStartCancelRequested(&dictRegistry, &recordSuccessor,
            recordIssued.fsBorrowCredential(), &recordReservation, &mut recordTask, Some(&sLabel)).unwrap();
        assert!(matches!(recordTask.fnLaunchChild(&recordReservation, Command::new("/bin/true"), Vec::new(),
            OwnedChildCaptureLimits { iMaximumInputBytes: 0, iMaximumStdoutBytes: 0, iMaximumStderrBytes: 0 },
            OwnedChildTiming { optionalrecordExecutionDeadline: None,
                recordTerminateGrace: Duration::from_secs(1), recordFinalWaitGrace: Duration::from_secs(3),
                recordPipeDrainGrace: Duration::from_secs(1) }),
            Err(OwnedChildSpawnFailure::Refused(OwnedChildRefusal::StartCancelled))));
        {
            let futureSupervise = recordTask.frecordSuperviseCurrent(&recordReservation);
            tokio::pin!(futureSupervise);
            assert!(futures_util::poll!(&mut futureSupervise).is_pending());
        }
        assert_eq!(recordTask.ftReadCancelledDirectSettlement(&recordReservation), Ok((false, false)));
        recordTask.fnRequestCancel(&recordReservation).unwrap();
        let recordExit = tokio::time::timeout(Duration::from_secs(7),
            recordTask.frecordSuperviseCurrent(&recordReservation)).await.unwrap().unwrap();
        assert!(recordExit.optionalprocessExit.is_some() && recordExit.bTerminateSent);
        let recordReport = recordWait.frecordAwaitOutcome(Duration::ZERO).await;
        assert_eq!(recordReport.recordOutcome.recordState, StartResultState::Pending);
        assert_eq!(recordReport.optionalbWorkerReturned, None);
        assert!(!recordReport.bCancelled && !recordReport.recordOutcome.bSettled);
        fnStopHttp(recordStop, taskServer).await;
    }

    #[tokio::test]
    async fn fnRequireTheCurrentStartWithAnOmittedLabelOrAnUnboundOwner() {
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let recordIssued = frecordRedeemBrowser(&recordEngine, iPort).await;
        for (sOwnerSession, optionalsLabel) in [
            (recordIssued.fsBorrowSessionId(), None), ("", None), ("", Some("")),
        ] {
            let (mut dictRegistry, recordOwner, _) = ftBindBrowserFixture(sOwnerSession);
            let sOperationId = PythonString::fsCreateFromUnicode("fixture-operation");
            let recordExpired = dictRegistry.foptionalrecordReserveStart(&recordOwner, sOperationId.clone()).unwrap().unwrap();
            let mut recordExpiredTask = ReservedStartTask::frecordIssue(
                &mut dictRegistry, &recordOwner, Arc::clone(&recordExpired)).unwrap();
            assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordOwner, &recordExpired, S_FIRST_CREATED_CONTAINER_ID), Ok(true));
            assert_eq!(recordEngine.frecordMarkBrowserStartCancelRequested(&dictRegistry, &recordOwner,
                recordIssued.fsBorrowCredential(), &recordExpired, &mut recordExpiredTask, optionalsLabel).err(),
                Some(BrowserConnectionError::Owner(OwnershipRegistryError::StaleStartReservation)));
            let recordCurrent = dictRegistry.foptionalrecordReserveStart(&recordOwner, sOperationId).unwrap().unwrap();
            let mut recordCurrentTask = ReservedStartTask::frecordIssue(
                &mut dictRegistry, &recordOwner, Arc::clone(&recordCurrent)).unwrap();
            assert_eq!(recordEngine.frecordMarkBrowserStartCancelRequested(&dictRegistry, &recordOwner,
                recordIssued.fsBorrowCredential(), &recordExpired, &mut recordExpiredTask, optionalsLabel).err(),
                Some(BrowserConnectionError::Owner(OwnershipRegistryError::StaleStartReservation)));
            assert_eq!(recordExpiredTask.ftReadCancelledDirectSettlement(&recordExpired), Err(OwnedChildRefusal::StartAdmissionOpen));
            let sExpiredLabel = recordExpiredTask.fsBorrowReservationLabel(&recordExpired).unwrap();
            assert_eq!(recordEngine.frecordMarkBrowserStartCancelRequested(&dictRegistry, &recordOwner,
                recordIssued.fsBorrowCredential(), &recordCurrent, &mut recordCurrentTask, Some(sExpiredLabel)).err(),
                Some(BrowserConnectionError::StaleStartLabel));
            assert_eq!(recordCurrentTask.ftReadCancelledDirectSettlement(&recordCurrent), Err(OwnedChildRefusal::StartAdmissionOpen));
            let recordWait = recordEngine.frecordMarkBrowserStartCancelRequested(&dictRegistry, &recordOwner,
                recordIssued.fsBorrowCredential(), &recordCurrent, &mut recordCurrentTask, optionalsLabel).unwrap();
            assert_eq!(recordCurrentTask.ftReadCancelledDirectSettlement(&recordCurrent), Ok((true, false)));
            assert_eq!(recordWait.frecordAwaitOutcome(Duration::ZERO).await.recordOutcome.recordState, StartResultState::Pending);
        }
        fnStopHttp(recordStop, taskServer).await;
    }

    #[tokio::test]
    async fn fnRenderOnlyTheExplicitStartCancelRefusals() {
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let recordIssued = frecordRedeemBrowser(&recordEngine, iPort).await;
        let recordPeer = frecordRedeemBrowser(&recordEngine, iPort).await;
        let (mut dictRegistry, recordOwner, identityLease) = ftBindBrowserFixture(recordIssued.fsBorrowSessionId());
        let sName = recordOwner.fsBorrowResourceName();
        let sCredential = recordIssued.fsBorrowCredential();
        let identityEmpty = LeaseIdentity::fidentityCreateLease(String::new());
        let errorInvalid = recordEngine.fnRequireBrowserStartForCancel(&dictRegistry, sName,
            recordIssued.fsBorrowSessionId(), &identityEmpty).unwrap_err();
        assert_eq!(errorInvalid, BrowserConnectionError::InvalidCredential);
        assert!(foptionalrecordBuildStartCancelRefusal(sName, &errorInvalid).is_none());
        let errorAbsent = recordEngine.fnRequireBrowserStartForCancel(&dictRegistry, sName, sCredential, &identityLease).unwrap_err();
        let sOther = ResourceName::fsCreate("another-name".into());
        let recordReservation = dictRegistry.foptionalrecordReserveStart(
            &recordOwner, PythonString::fsCreateFromUnicode("fixture-operation")).unwrap().unwrap();
        assert_eq!(recordEngine.fnRequireBrowserStartForCancel(&dictRegistry, sName, sCredential, &identityEmpty), Ok(()));
        assert_eq!(recordEngine.fnRequireBrowserStartForCancel(&dictRegistry, &sOther, sCredential, &identityEmpty),
            Err(BrowserConnectionError::NoStartInProgress));
        let errorRoute = recordEngine.fnRequireBrowserStartForCancel(&dictRegistry, sName,
            recordPeer.fsBorrowCredential(), &identityEmpty).unwrap_err();
        assert_eq!(errorRoute, BrowserConnectionError::Owner(OwnershipRegistryError::ForeignLease));
        assert_eq!(recordEngine.fnRequireBrowserStartForCancel(&dictRegistry, sName,
            recordPeer.fsBorrowCredential(), &identityLease), Err(BrowserConnectionError::Owner(OwnershipRegistryError::ForeignLease)));
        let mut recordTask = ReservedStartTask::frecordIssue(
            &mut dictRegistry, &recordOwner, Arc::clone(&recordReservation)).unwrap();
        let errorForeign = recordEngine.frecordMarkBrowserStartCancelRequested(&dictRegistry, &recordOwner,
            recordPeer.fsBorrowCredential(), &recordReservation, &mut recordTask, Some("older")).err().unwrap();
        let errorStale = recordEngine.frecordMarkBrowserStartCancelRequested(&dictRegistry, &recordOwner,
            sCredential, &recordReservation, &mut recordTask, Some("older")).err().unwrap();
        assert_eq!(recordTask.ftReadCancelledDirectSettlement(&recordReservation), Err(OwnedChildRefusal::StartAdmissionOpen));
        assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordOwner, &recordReservation, S_FIRST_CREATED_CONTAINER_ID), Ok(true));
        let errorHandle = recordEngine.frecordMarkBrowserStartCancelRequested(&dictRegistry, &recordOwner,
            sCredential, &recordReservation, &mut recordTask, None).err().unwrap();
        assert_eq!(errorHandle, BrowserConnectionError::Owner(OwnershipRegistryError::StaleStartReservation));
        assert!(foptionalrecordBuildStartCancelRefusal(sName, &errorHandle).is_none());
        assert_eq!(recordEngine.fnRequireBrowserStartForCancel(&dictRegistry, sName, sCredential, &identityEmpty),
            Err(BrowserConnectionError::Owner(OwnershipRegistryError::ForeignLease)));
        assert_eq!(recordEngine.fnRequireBrowserStartForCancel(&dictRegistry, sName, sCredential, &identityLease),
            Err(BrowserConnectionError::NoStartInProgress));
        fnStopHttp(recordStop, taskServer).await;
        let errorRoute = Arc::new(errorRoute);
        let sTarget = sName.clone();
        fnRequireStartPostReply("/cancel", move || foptionalrecordBuildStartCancelRefusal(&sTarget, &errorRoute).unwrap(),
            "fixture-name", 403, serde_json::json!({"detail": "You do not hold this container's lease; claim or connect to it first."})).await;
        for (errorCancel, iStatus, sMessage) in [
            (errorAbsent, 409, "No start is in progress for 'fixture-name'."),
            (errorForeign, 403, "Only the session that started this container may cancel its start."),
            (errorStale, 409, "That start has already finished; a newer one is in progress and a stale cancel may not touch it."),
        ] {
            let errorCancel = Arc::new(errorCancel);
            let sName = sName.clone();
            fnRequireStartPostReply("/cancel", move || foptionalrecordBuildStartCancelRefusal(&sName, &errorCancel).unwrap(),
                "fixture-name", iStatus, serde_json::json!({"sName": "fixture-name", "sMessage": sMessage, "detail": {"sMessage": sMessage}})).await;
        }
    }

    /// Exercise the response over loopback. The fixture owns no Start or mutation handler.
    pub(crate) async fn fnRequireStartCancelReply(recordReport: BrowserStartCancelReport, jsonExpected: serde_json::Value) {
        let recordReport = Arc::new(recordReport);
        let sName = recordReport.sName.clone();
        fnRequireStartPostReply("/cancel", move || frecordBuildStartCancelResponse(&recordReport),
            sName.fsBorrowName(), 200, jsonExpected).await;
    }

    pub(crate) async fn fnRequireStartPostReply<F>(
        sSuffix: &str, genericReply: F, sName: &str, iExpectedStatus: u16, jsonExpected: serde_json::Value,
    )
    where
        F: Fn() -> Response + Clone + Send + Sync + 'static,
    {
        let sPath = format!("/api/containers/{sName}/start{sSuffix}");
        let recordRouter = Router::new().route(&sPath, post(move || std::future::ready(genericReply())));
        fnRequireStartHttpReply("POST", &sPath, recordRouter, iExpectedStatus, jsonExpected).await;
    }

    pub(crate) async fn fnRequirePollHttpReply(
        sName: &ResourceName, recordPoll: StartPollObservation, iExpectedStatus: u16, jsonExpected: serde_json::Value,
    ) {
        let sPath = format!("/api/containers/{}/start-status", sName.fsBorrowName());
        let sName = sName.clone();
        let recordRouter = Router::new().route(&sPath, axum::routing::get(move || std::future::ready(
            foptionalrecordBuildStartPollResponse(&sName, &recordPoll).unwrap())));
        fnRequireStartHttpReply("GET", &sPath, recordRouter, iExpectedStatus, jsonExpected).await;
    }

    async fn ftServeFixtureRouter(recordRouter: Router)
        -> (u16, Sender<()>, JoinHandle<Result<(), NativeBootstrapHttpError>>) {
        let recordListener = TcpListener::bind(("127.0.0.1", 0)).await.unwrap();
        let iPort = recordListener.local_addr().unwrap().port();
        let (recordStop, recordShutdown) = oneshot::channel();
        let taskServer = tokio::spawn(async move {
            axum::serve(recordListener, recordRouter)
                .with_graceful_shutdown(async move { let _ = recordShutdown.await; })
                .await.map_err(NativeBootstrapHttpError::Listener)
        });
        (iPort, recordStop, taskServer)
    }

    async fn fnRequireStartHttpReply(
        sMethod: &str, sPath: &str, recordRouter: Router, iExpectedStatus: u16, jsonExpected: serde_json::Value,
    ) {
        let (iPort, recordStop, taskServer) = ftServeFixtureRouter(recordRouter).await;
        let (iStatus, sHeaders, baReply) = ftSendToPath(sMethod, iPort, &format!("127.0.0.1:{iPort}"), sPath, &[], &[]).await;
        fnStopHttp(recordStop, taskServer).await;
        assert_eq!(iStatus, iExpectedStatus);
        assert!(sHeaders.to_ascii_lowercase().contains("\r\ncontent-type: application/json\r\n"));
        assert_eq!(serde_json::from_slice::<serde_json::Value>(&baReply).unwrap(), jsonExpected);
    }

    #[tokio::test]
    async fn fnWithholdStartAcceptanceUntilAReservationHasBeenIssued() {
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let recordIssued = frecordRedeemBrowser(&recordEngine, iPort).await;
        let (mut dictRegistry, recordOwner, _) = ftBindBrowserFixture(recordIssued.fsBorrowSessionId());
        let sName = recordOwner.fsBorrowResourceName();
        let sCredential = recordIssued.fsBorrowCredential();
        let (recordAvailable, _) = recordEngine.ftCheckBrowserStartRetry(&mut dictRegistry, sName, sCredential, None).unwrap();
        assert_eq!(recordAvailable, StartRetryObservation::NoPriorFailure);
        assert!(foptionalrecordBuildStartRetryResponse(sName, &recordAvailable).is_none());
        assert!(foptionalrecordBuildStartRetryResponse(sName, &StartRetryObservation::MissingSession).is_none());
        let recordStart = dictRegistry.foptionalrecordReserveStart(&recordOwner,
            PythonString::fsCreateFromUnicode("fixture-operation")).unwrap().unwrap();
        let (recordUnissued, _) = recordEngine.ftCheckBrowserStartRetry(&mut dictRegistry, sName, sCredential, None).unwrap();
        assert_eq!(recordUnissued, StartRetryObservation::AlreadyPending { optionalsReservationLabel: None });
        assert!(foptionalrecordBuildStartRetryResponse(sName, &recordUnissued).is_none());
        let recordTask = ReservedStartTask::frecordIssue(&mut dictRegistry, &recordOwner, recordStart).unwrap();
        assert!(foptionalrecordBuildSupervisedStartResponse(recordTask.frecordBorrowControl()).is_none());
        fnStopHttp(recordStop, taskServer).await;
    }

    #[tokio::test]
    async fn fnRenderStartPollRefusalsWithoutImplyingOwnership() {
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let recordIssued = frecordRedeemBrowser(&recordEngine, iPort).await;
        let sName = ResourceName::fsCreate("fixture-name".into());
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordUnknown = dictRegistry.frecordObserveStartPoll(&sName, None);
        fnRequirePollHttpReply(&sName, recordUnknown, 403, serde_json::json!({
            "sMessage": "Unknown browser session.", "detail": {"sMessage": "Unknown browser session."},
        })).await;
        let recordMissing = recordEngine.frecordObserveBrowserStartPoll(
            &mut dictRegistry, &sName, recordIssued.fsBorrowCredential()).unwrap();
        let sMessage = "No start has been requested for 'fixture-name'.";
        fnRequirePollHttpReply(&sName, recordMissing, 404, serde_json::json!({
            "sName": "fixture-name", "sState": "NONE", "sMessage": sMessage, "detail": {"sMessage": sMessage},
        })).await;
        fnStopHttp(recordStop, taskServer).await;
    }

    #[tokio::test]
    async fn fnRenderStartPollProgressAndReleasedSuccessOnlyForTheInitiator() {
        const S_LABEL: &str = "11111111111111111111111111111111";
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let recordIssued = frecordRedeemBrowser(&recordEngine, iPort).await;
        let recordPeer = frecordRedeemBrowser(&recordEngine, iPort).await;
        let sName = ResourceName::fsCreate("fixture-name".into());
        let sCredential = recordIssued.fsBorrowCredential();
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession(recordIssued.fsBorrowSessionId().into());
        let sMessage = "The start of 'fixture-name' belongs to another browser session.";
        for (dThreshold, bStale) in [(120.0, false), (0.0, true)] {
            let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateWithStartTimings(900.0, 1800.0, dThreshold);
            let (recordOwner, identityLease) = ftAdoptBrowserFixture(&mut dictRegistry,
                recordIssued.fsBorrowSessionId(), "fixture-name", "distinct-id", "fixture-lease");
            let recordStart = dictRegistry.foptionalrecordReserveStart(&recordOwner,
                PythonString::fsCreateFromUnicode("fixture-operation")).unwrap().unwrap();
            let recordUnissued = recordEngine.frecordObserveBrowserStartPoll(&mut dictRegistry, &sName, sCredential).unwrap();
            assert!(foptionalrecordBuildStartPollResponse(&sName, &recordUnissued).is_none());
            dictRegistry.fnIssueStartTask(&recordOwner, &recordStart, S_LABEL).unwrap();
            let recordPending = recordEngine.frecordObserveBrowserStartPoll(&mut dictRegistry, &sName, sCredential).unwrap();
            fnRequirePollHttpReply(&sName, recordPending, 200, serde_json::json!({
                "sName": "fixture-name", "sState": "PENDING", "sReservationId": S_LABEL, "bHeartbeatStale": bStale,
            })).await;
            let recordDenied = recordEngine.frecordObserveBrowserStartPoll(
                &mut dictRegistry, &sName, recordPeer.fsBorrowCredential()).unwrap();
            fnRequirePollHttpReply(&sName, recordDenied, 403, serde_json::json!({
                "sMessage": sMessage, "detail": {"sMessage": sMessage},
            })).await;
            assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordOwner, &recordStart, S_FIRST_CREATED_CONTAINER_ID), Ok(true));
            let recordCurrent = recordEngine.frecordObserveBrowserStartPoll(&mut dictRegistry, &sName, sCredential).unwrap();
            assert!(foptionalrecordBuildStartPollResponse(&sName, &recordCurrent).is_none());
            assert_eq!(dictRegistry.fnCommitDrainedRelease(&recordOwner, &identityBrowser, &identityLease,
                || Ok::<(), ()>(())), Ok(Ok(())));
            for _ in 0..2 {
                let recordReleased = recordEngine.frecordObserveBrowserStartPoll(&mut dictRegistry, &sName, sCredential).unwrap();
                fnRequirePollHttpReply(&sName, recordReleased, 200, serde_json::json!({
                    "sName": "fixture-name", "sState": "SUCCEEDED", "sReservationId": S_LABEL,
                    "sContainerId": S_FIRST_CREATED_CONTAINER_ID, "sLeaseId": "",
                    "sMessage": "Container 'fixture-name' started, but its ownership was released before you collected the result; claim it from the dashboard.",
                })).await;
            }
        }
        fnStopHttp(recordStop, taskServer).await;
    }

    #[test]
    fn fnWithholdIncompleteStartPollReplies() {
        let sName = ResourceName::fsCreate("fixture-name".into());
        for recordPoll in [
            StartPollObservation::Failed { sReservationLabel: "fixture-label".into(), bQuarantined: true, optionalsSafeError: None },
            StartPollObservation::Owned { optionalsContainerId: Some(S_FIRST_CREATED_CONTAINER_ID.into()) },
        ] {
            assert!(foptionalrecordBuildStartPollResponse(&sName, &recordPoll).is_none());
        }
    }

    #[tokio::test]
    async fn fnKeepStartQuarantineSeparateFromCancelCompletionInTheReply() {
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let recordIssued = frecordRedeemBrowser(&recordEngine, iPort).await;
        for bExited in [false, true] {
            let (mut dictRegistry, recordOwner, identityLease) = ftBindBrowserFixture(recordIssued.fsBorrowSessionId());
            let recordStart = dictRegistry.foptionalrecordReserveStart(&recordOwner,
                PythonString::fsCreateFromUnicode("fixture-operation")).unwrap().unwrap();
            let mut recordTask = recordEngine.frecordIssueBrowserStartTask(
                &mut dictRegistry, &recordOwner, recordIssued.fsBorrowCredential(), Arc::clone(&recordStart)).unwrap();
            let sLabel = recordTask.fsBorrowReservationLabel(&recordStart).unwrap().to_owned();
            let recordWait = recordEngine.frecordMarkBrowserStartCancelRequested(&dictRegistry, &recordOwner,
                recordIssued.fsBorrowCredential(), &recordStart, &mut recordTask, Some(&sLabel)).unwrap();
            assert_eq!(dictRegistry.ftSettleFailedStart(&recordOwner, &recordStart, &identityLease, bExited, false),
                Ok((true, false)));
            let sMessage = if bExited { "" } else { "The start is still terminating; poll its status for the outcome." };
            fnRequireStartCancelReply(recordWait.frecordAwaitOutcome(Duration::ZERO).await, serde_json::json!({
                "sName": "fixture-name", "sReservationId": sLabel, "bCancelled": bExited,
                "sState": "FAILED", "sMessage": sMessage, "bQuarantined": true,
            })).await;
        }
        fnStopHttp(recordStop, taskServer).await;
    }

    #[tokio::test]
    async fn fnReportOnlyTheCancelledStartWhileAnAuthenticatedSameNameRetryRuns() {
        use StartPollObservation::{Failed, Owned, Pending};
        use StartRetryObservation::NoPriorFailure;

        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let recordIssued = frecordRedeemBrowser(&recordEngine, iPort).await;
        let sCredential = recordIssued.fsBorrowCredential();
        let sName = ResourceName::fsCreate("fixture-name".into());
        for (bExpireOnPoll, bHeartbeatStale) in [(false, false), (false, true), (true, false), (true, true)] {
            let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateWithStartTimings(
                900.0, if bExpireOnPoll { 0.0 } else { 1800.0 }, if bHeartbeatStale { 0.0 } else { 120.0 });
            let (recordOwner, identityLease) = ftAdoptBrowserFixture(&mut dictRegistry,
                recordIssued.fsBorrowSessionId(), "fixture-name", "distinct-id", "fixture-lease");
            let recordFirst = dictRegistry.foptionalrecordReserveStart(&recordOwner,
                PythonString::fsCreateFromUnicode("first-operation")).unwrap().unwrap();
            let mut recordTask = recordEngine.frecordIssueBrowserStartTask(
                &mut dictRegistry, &recordOwner, sCredential, Arc::clone(&recordFirst)).unwrap();
            let sFirstLabel = recordTask.fsBorrowReservationLabel(&recordFirst).unwrap().to_owned();
            dictRegistry.fnRegisterDurableStart(&recordOwner, &recordFirst, &sFirstLabel, "first-durable-task".into()).unwrap();
            fnLaunchSettlementFixture(&mut recordTask, &recordFirst, false);
            let recordWait = recordEngine.frecordMarkBrowserStartCancelRequested(&dictRegistry,
                &recordOwner, sCredential, &recordFirst, &mut recordTask, Some(&sFirstLabel)).unwrap();
            let recordExit = tokio::time::timeout(Duration::from_secs(7),
                recordTask.frecordSuperviseCurrent(&recordFirst)).await.unwrap().unwrap();
            assert_eq!(recordExit.optionalprocessExit.unwrap().code(), Some(17));
            let mut recordDaemon = ReservationDaemonObservation::frecordCapture(&recordTask, &recordFirst, Some(&[])).unwrap();
            recordDaemon.fnRecordRecheck(&recordTask, &recordFirst, Some(&[])).unwrap();
            assert_eq!(recordEngine.ftSettleBrowserFailedStart(&mut dictRegistry, &recordOwner, &recordFirst,
                &recordTask, &identityLease, recordDaemon, true), Ok((true, false)));

            let recordExpected = if bExpireOnPoll {
                Owned { optionalsContainerId: None }
            } else {
                Failed { sReservationLabel: sFirstLabel.clone(), bQuarantined: false, optionalsSafeError: None }
            };
            assert_eq!(recordEngine.frecordObserveBrowserStartPoll(&mut dictRegistry, &sName, sCredential), Ok(recordExpected));
            assert_eq!(recordEngine.ftCheckBrowserStartRetry(&mut dictRegistry, &sName, sCredential, Some(&sFirstLabel)),
                Ok((NoPriorFailure, !bExpireOnPoll)));
            assert_eq!(dictRegistry.foptionaltReadStartResult(&recordFirst), None);
            let recordSecond = dictRegistry.foptionalrecordReserveStart(&recordOwner,
                PythonString::fsCreateFromUnicode("second-operation")).unwrap().unwrap();
            let mut recordSecondTask = recordEngine.frecordIssueBrowserStartTask(
                &mut dictRegistry, &recordOwner, sCredential, Arc::clone(&recordSecond)).unwrap();
            let sSecondLabel = recordSecondTask.fsBorrowReservationLabel(&recordSecond).unwrap().to_owned();
            assert_ne!(sFirstLabel, sSecondLabel);
            dictRegistry.fnRegisterDurableStart(&recordOwner, &recordSecond, &sSecondLabel, "second-durable-task".into()).unwrap();
            fnLaunchSettlementFixture(&mut recordSecondTask, &recordSecond, true);

            let resultReport = tokio::time::timeout(Duration::from_secs(2), recordWait.frecordAwaitOutcome(Duration::from_secs(5))).await;
            let resultPoll = recordEngine.frecordObserveBrowserStartPoll(&mut dictRegistry, &sName, sCredential);
            let resultSecond = recordSecondTask.ftReadCancelledDirectSettlement(&recordSecond);
            let resultCurrent = dictRegistry.fbDurableStartIsCurrent(&recordOwner, &recordSecond);
            let bSecondStillRunning = {
                let mut futureSecond = Box::pin(recordSecondTask.frecordSuperviseCurrent(&recordSecond));
                futures_util::poll!(&mut futureSecond).is_pending()
            };
            recordSecondTask.fnRequestCancel(&recordSecond).unwrap();
            let recordExit = tokio::time::timeout(Duration::from_secs(7),
                recordSecondTask.frecordSuperviseCurrent(&recordSecond)).await.unwrap().unwrap();
            assert!(recordExit.optionalprocessExit.is_some());

            let recordReport = resultReport.unwrap();
            assert_eq!(recordReport.sName, sName);
            assert_eq!(recordReport.sReservationLabel, sFirstLabel);
            assert_eq!(recordReport.recordOutcome, StartCancelOutcome {
                recordState: StartResultState::Failed, bQuarantined: false, bSettled: true,
            });
            assert!(recordReport.bCancelled);
            assert_eq!(recordReport.sMessage, "");
            assert_eq!(resultPoll, Ok(Pending {
                optionalsReservationLabel: Some(sSecondLabel), bHeartbeatStale,
            }));
            assert_eq!(resultSecond, Err(OwnedChildRefusal::StartAdmissionOpen));
            assert_eq!(resultCurrent, Ok(true));
            assert!(bSecondStillRunning);
            fnRequireStartCancelReply(recordReport, serde_json::json!({
                "sName": "fixture-name", "sReservationId": sFirstLabel, "bCancelled": true,
                "sState": "FAILED", "sMessage": "", "bQuarantined": false,
            })).await;
        }
        fnStopHttp(recordStop, taskServer).await;
    }

    #[tokio::test]
    async fn fnBoundTheCancelWaitAndReportAnExactLateSuccess() {
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let recordIssued = frecordRedeemBrowser(&recordEngine, iPort).await;
        let sCredential = recordIssued.fsBorrowCredential();
        let (mut dictRegistry, recordOwner, _) = ftBindBrowserFixture(recordIssued.fsBorrowSessionId());
        let recordStart = dictRegistry.foptionalrecordReserveStart(&recordOwner,
            PythonString::fsCreateFromUnicode("start-operation")).unwrap().unwrap();
        let mut recordTask = recordEngine.frecordIssueBrowserStartTask(
            &mut dictRegistry, &recordOwner, sCredential, Arc::clone(&recordStart)).unwrap();
        let sLabel = recordTask.fsBorrowReservationLabel(&recordStart).unwrap().to_owned();
        let recordWait = recordEngine.frecordMarkBrowserStartCancelRequested(&dictRegistry,
            &recordOwner, sCredential, &recordStart, &mut recordTask, None).unwrap();
        let mut futureLong = Box::pin(recordWait.frecordAwaitOutcome(Duration::from_secs(5)));
        assert!(futures_util::poll!(&mut futureLong).is_pending());
        let recordPending = tokio::time::timeout(Duration::from_secs(2), recordWait.frecordAwaitOutcome(Duration::from_millis(25)))
            .await.unwrap();
        assert_eq!(recordPending.sReservationLabel, sLabel);
        assert_eq!(recordPending.recordOutcome, StartCancelOutcome::default());
        assert!(!recordPending.bCancelled);
        assert_eq!(recordPending.sMessage, "The start is still terminating; poll its status for the outcome.");
        assert!(futures_util::poll!(&mut futureLong).is_pending());

        assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordOwner, &recordStart, S_FIRST_CREATED_CONTAINER_ID), Ok(true));
        let recordReport = tokio::time::timeout(Duration::from_secs(2), futureLong).await.unwrap();
        assert_eq!(recordReport.sReservationLabel, sLabel);
        assert_eq!(recordReport.recordOutcome, StartCancelOutcome {
            recordState: StartResultState::Succeeded, bQuarantined: false, bSettled: true,
        });
        assert!(!recordReport.bCancelled);
        assert_eq!(recordReport.sMessage, "The start succeeded. The cancellation request arrived too late.");
        fnRequireStartCancelReply(recordPending, serde_json::json!({
            "sName": "fixture-name", "sReservationId": sLabel, "bCancelled": false,
            "sState": "PENDING", "sMessage": "The start is still terminating; poll its status for the outcome.",
            "bQuarantined": false,
        })).await;
        fnRequireStartCancelReply(recordReport, serde_json::json!({
            "sName": "fixture-name", "sReservationId": sLabel, "bCancelled": false,
            "sState": "SUCCEEDED", "sMessage": "The start succeeded. The cancellation request arrived too late.",
            "bQuarantined": false,
        })).await;
        fnStopHttp(recordStop, taskServer).await;
    }

    #[tokio::test]
    async fn fnHoldFreshOwnershipUntilChildExitLabelAbsenceAndJournalSettlementAgree() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let saAbsent: [&str; 0] = [];
        let saFound = ["labelled-container"];
        let optionalsaAbsent = Some(saAbsent.as_slice());
        let optionalsaFound = Some(saFound.as_slice());
        for (bSignalChild, bEarlierLookup, optionalsaLookup, bRechecked, optionalsaRecheck, bJournal, bMayRelease) in [
            (false, false, optionalsaAbsent, true, optionalsaAbsent, true, true),
            (true, false, optionalsaAbsent, true, optionalsaAbsent, true, false),
            (true, false, optionalsaFound, true, optionalsaAbsent, true, true),
            (true, true, optionalsaFound, true, optionalsaAbsent, true, false),
            (true, false, None, true, optionalsaAbsent, true, false),
            (true, false, optionalsaFound, false, None, true, false),
            (true, false, optionalsaFound, true, None, true, false),
            (true, false, optionalsaFound, true, optionalsaFound, true, false),
            (true, false, optionalsaFound, true, optionalsaAbsent, false, false),
        ] {
            let (mut dictRegistry, recordOwner, identityLease, recordReservation, mut recordTask) = ftIssueFreshStartFixture();
            fnLaunchSettlementFixture(&mut recordTask, &recordReservation, bSignalChild);
            if bSignalChild {
                recordTask.fnRequestCancel(&recordReservation).unwrap();
            }
            let optionalrecordEarlierLookup = bEarlierLookup.then(|| ReservationDaemonObservation::frecordCapture(
                &recordTask, &recordReservation, optionalsaLookup).unwrap());
            let recordExit = tokio::time::timeout(Duration::from_secs(7),
                recordTask.frecordSuperviseCurrent(&recordReservation)).await.unwrap().unwrap();
            assert!(recordExit.optionalprocessExit.is_some());
            assert_eq!(recordExit.bTerminateSent || recordExit.bKillRequested, bSignalChild);
            if !bSignalChild {
                assert_eq!(recordExit.optionalprocessExit.unwrap().code(), Some(17));
                recordTask.fnRequestCancel(&recordReservation).unwrap();
            }
            let mut recordDaemon = optionalrecordEarlierLookup.unwrap_or_else(||
                ReservationDaemonObservation::frecordCapture(&recordTask, &recordReservation, optionalsaLookup).unwrap());
            if bRechecked {
                recordDaemon.fnRecordRecheck(&recordTask, &recordReservation, optionalsaRecheck).unwrap();
                assert_eq!(recordDaemon.fnRecordRecheck(&recordTask, &recordReservation, optionalsaAbsent),
                    Err(BrowserConnectionError::DaemonRecheckAlreadyRecorded));
            }
            assert_eq!(recordEngine.ftSettleBrowserFailedStart(&mut dictRegistry, &recordOwner, &recordReservation,
                &recordTask, &identityLease, recordDaemon, bJournal), Ok((true, bMayRelease)));
            assert_eq!(dictRegistry.fbReadPoisonPresence(&recordOwner), Ok(!bMayRelease));
        }
    }

    #[tokio::test]
    async fn fnHoldFreshOwnershipWhileChildExitIsUnconfirmed() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let (mut dictRegistry, recordOwner, identityLease, recordReservation, mut recordTask) = ftIssueFreshStartFixture();
        fnLaunchSettlementFixture(&mut recordTask, &recordReservation, true);
        recordTask.fnRequestCancel(&recordReservation).unwrap();
        let tChildBefore = recordTask.ftReadCancelledDirectSettlement(&recordReservation);
        let mut recordDaemon = ReservationDaemonObservation::frecordCapture(&recordTask, &recordReservation, Some(&[])).unwrap();
        recordDaemon.fnRecordRecheck(&recordTask, &recordReservation, Some(&[])).unwrap();
        let resultSettlement = recordEngine.ftSettleBrowserFailedStart(&mut dictRegistry, &recordOwner, &recordReservation,
            &recordTask, &identityLease, recordDaemon, true);
        let recordExit = tokio::time::timeout(Duration::from_secs(7),
            recordTask.frecordSuperviseCurrent(&recordReservation)).await.unwrap().unwrap();
        assert!(recordExit.optionalprocessExit.is_some());
        assert_eq!(tChildBefore, Ok((false, false)));
        assert_eq!(resultSettlement, Ok((true, false)));
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordOwner), Ok(true));
    }

    #[test]
    fn fnRefuseOpenAdmissionForeignTasksAndForeignDaemonObservationsBeforeMutation() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let (mut dictRegistry, recordOwner, identityLease, recordReservation, mut recordTask) = ftIssueFreshStartFixture();
        let (_, _, _, recordForeign, mut recordForeignTask) = ftIssueFreshStartFixture();
        recordForeignTask.fnRequestCancel(&recordForeign).unwrap();
        let frecordObserveForeign = || ReservationDaemonObservation::frecordCapture(&recordForeignTask, &recordForeign, Some(&[])).unwrap();
        assert_eq!(recordEngine.ftSettleBrowserFailedStart(&mut dictRegistry, &recordOwner, &recordReservation, &recordTask,
            &identityLease, frecordObserveForeign(), false),
            Err(BrowserConnectionError::StartTask(OwnedChildRefusal::StartAdmissionOpen)));
        assert_eq!(recordEngine.ftSettleBrowserFailedStart(&mut dictRegistry, &recordOwner, &recordReservation, &recordForeignTask,
            &identityLease, frecordObserveForeign(), false),
            Err(BrowserConnectionError::StartTask(OwnedChildRefusal::WrongStartReservation)));
        recordTask.fnRequestCancel(&recordReservation).unwrap();
        assert_eq!(recordEngine.ftSettleBrowserFailedStart(&mut dictRegistry, &recordOwner, &recordReservation,
            &recordTask, &identityLease, frecordObserveForeign(), false), Err(BrowserConnectionError::WrongDaemonReservation));
        let mut recordDaemon = ReservationDaemonObservation::frecordCapture(&recordTask, &recordReservation, Some(&[])).unwrap();
        assert_eq!(recordDaemon.fnRecordRecheck(&recordForeignTask, &recordForeign, Some(&[])),
            Err(BrowserConnectionError::WrongDaemonReservation));
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordOwner), Ok(false));
        assert!(dictRegistry.foptionalrecordReserveStart(&recordOwner,
            PythonString::fsCreateFromUnicode("unexpected-start")).unwrap().is_none());
        recordDaemon.fnRecordRecheck(&recordTask, &recordReservation, Some(&[])).unwrap();
        assert_eq!(recordEngine.ftSettleBrowserFailedStart(&mut dictRegistry, &recordOwner, &recordReservation, &recordTask,
            &identityLease, recordDaemon, true), Ok((true, true)));
    }

    #[tokio::test]
    async fn fnCloseLaggedPipelineAndLaterTerminalWhenQuarantinePrecedesExpiry() {
        use tokio::sync::broadcast::error::TryRecvError;
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let recordIssued = frecordRedeemBrowser(&recordEngine, iPort).await;
        let (mut dictRegistry, recordOwner, identityLease) = ftBindBrowserFixture(&recordIssued.sSessionId);
        let (recordPipelineClient, recordPipelineSocket) = tokio::time::timeout(
            Duration::from_secs(10), ftOpenLoopbackSocket()).await.unwrap();
        let (recordPipeline, recordPipelineNotice) = recordEngine.ftOpenBrowserConnection(&mut dictRegistry,
            &recordOwner, &recordIssued.sCredential, &identityLease, BrowserLane::Pipeline, false).unwrap();
        let recordFailed = dictRegistry.foptionalrecordReserveStart(
            &recordOwner, PythonString::fsCreateFromUnicode("failed-start")).unwrap().unwrap();
        let mut recordTask = ReservedStartTask::frecordIssue(
            &mut dictRegistry, &recordOwner, Arc::clone(&recordFailed)).unwrap();
        recordTask.fnRequestCancel(&recordFailed).unwrap();
        let mut recordDaemon = ReservationDaemonObservation::frecordCapture(&recordTask, &recordFailed, None).unwrap();
        recordDaemon.fnRecordRecheck(&recordTask, &recordFailed, None).unwrap();
        assert_eq!(recordEngine.ftSettleBrowserFailedStart(&mut dictRegistry, &recordOwner,
            &recordFailed, &recordTask, &identityLease, recordDaemon, false), Ok((true, false)));
        let mut recordPipelineProbe = recordPipelineNotice.resubscribe();
        assert!(matches!(recordPipelineProbe.try_recv(), Err(TryRecvError::Empty)));
        let (recordTerminalClient, recordTerminalSocket) = tokio::time::timeout(
            Duration::from_secs(10), ftOpenLoopbackSocket()).await.unwrap();
        let (recordTerminal, mut recordTerminalNotice) = recordEngine.ftOpenBrowserConnection(&mut dictRegistry,
            &recordOwner, &recordIssued.sCredential, &identityLease, BrowserLane::Terminal, false).unwrap();
        assert!(matches!(recordTerminalNotice.try_recv(), Err(TryRecvError::Empty)));
        assert!(matches!(recordEngine.ftOpenBrowserConnection(&mut dictRegistry,
            &recordOwner, &recordIssued.sCredential, &identityLease, BrowserLane::Pipeline, false),
            Err(BrowserConnectionError::Owner(OwnershipRegistryError::Poisoned))));
        let listExpired = recordEngine.flistDetectSessionExpiries(&dictRegistry, 0.0, 0.0).unwrap();
        let recordObserved = listExpired.iter().find(|recordExpiry| recordExpiry.sSessionId == recordIssued.sSessionId).unwrap();
        let mut lockRegistry = tokio::sync::Mutex::new(dictRegistry);
        assert!(recordEngine.foptionalrecordCommitSessionExpiry(&lockRegistry, recordObserved,
            "cap", "idle", || "now".into()).await.unwrap().is_some());
        assert!(!recordEngine.fbValidateCredential(&recordIssued.sCredential).unwrap());
        assert!(matches!(recordPipelineProbe.try_recv(), Ok(())));
        assert_eq!(recordPipelineNotice.len(), 2);
        for (recordConnection, recordClosure, recordClient, recordWriter) in [
            (recordPipeline, recordPipelineNotice, recordPipelineClient, recordPipelineSocket),
            (recordTerminal, recordTerminalNotice, recordTerminalClient, recordTerminalSocket),
        ] {
            fnExpectLoopbackUnauthorizedClose(recordClient, recordWriter, recordClosure).await;
            assert!(lockRegistry.get_mut().fnRecordBrowserDisconnect(recordConnection).is_ok());
        }
        fnStopHttp(recordStop, taskServer).await;
    }

    #[tokio::test]
    async fn fnDiscardQueuedExpiryOnShutdown() {
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let recordIssued = frecordRedeemBrowser(&recordEngine, iPort).await;
        let (mut dictRegistry, recordOwner, identityLease) = ftBindBrowserFixture(&recordIssued.sSessionId);
        let (recordConnection, recordExpiry) = recordEngine.ftOpenBrowserConnection(&mut dictRegistry,
            &recordOwner, &recordIssued.sCredential, &identityLease, BrowserLane::Pipeline, false).unwrap();
        let listExpired = recordEngine.flistDetectSessionExpiries(&dictRegistry, 0.0, 0.0).unwrap();
        let lockRegistry = tokio::sync::Mutex::new(dictRegistry);
        let lockHeld = lockRegistry.lock().await;
        let futureCommit = recordEngine.foptionalrecordCommitSessionExpiry(
            &lockRegistry, &listExpired[0], "cap", "idle", || "now".into());
        tokio::pin!(futureCommit);
        assert!(futures_util::poll!(&mut futureCommit).is_pending());
        fnStopHttp(recordStop, taskServer).await;
        drop(lockHeld);
        assert!(matches!(futureCommit.await, Err(BrowserBootstrapError::Closed)));
        let mut recordWriter = futures_util::sink::drain();
        assert!(!tokio::time::timeout(Duration::from_secs(5),
            fbCloseSocketOnSessionSignal(&mut recordWriter, recordExpiry)).await.unwrap().unwrap());
        let mut lockHeld = lockRegistry.lock().await;
        assert!(lockHeld.frecordReadBrowserActivity(&recordOwner).unwrap().optionalrecordOrphanedSince.is_none());
        assert!(lockHeld.fnRecordBrowserDisconnect(recordConnection).is_ok());
    }

    #[tokio::test]
    async fn fnVetoOnlySlidingIdleForTheBrowserWithALiveSocket() {
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let recordBound = frecordRedeemBrowser(&recordEngine, iPort).await;
        let recordPicker = frecordRedeemBrowser(&recordEngine, iPort).await;
        let (mut dictRegistry, recordOwner, identityLease) = ftBindBrowserFixture(&recordBound.sSessionId);
        for recordLane in [BrowserLane::Pipeline, BrowserLane::Terminal] {
            let (recordSocket, _) = recordEngine.ftOpenBrowserConnection(&mut dictRegistry, &recordOwner,
                &recordBound.sCredential, &identityLease, recordLane, false).unwrap();
            let listIdle = recordEngine.flistDetectSessionExpiries(&dictRegistry, f64::INFINITY, 0.0).unwrap();
            assert_eq!(listIdle.len(), 1);
            assert!(listIdle[0].sSessionId == recordPicker.sSessionId && listIdle[0].optionalrecordOwner.is_none());
            let listCapped = recordEngine.flistDetectSessionExpiries(&dictRegistry, 0.0, 0.0).unwrap();
            assert_eq!(listCapped.len(), 2);
            let recordBoundExpiry = listCapped.iter().find(|recordExpiry|
                recordExpiry.sSessionId == recordBound.sSessionId).unwrap();
            assert!(recordBoundExpiry.bReachedCap);
            let recordObserved = recordBoundExpiry.optionalrecordOwner.as_ref().unwrap();
            assert_eq!(dictRegistry.frecordReadBrowserActivity(recordObserved).unwrap().iLiveConnectionCount, 1);
            assert!(recordEngine.fbAuthorizeBrowserFrame(&dictRegistry, &recordSocket, &recordBound.sCredential).unwrap());
            assert!(dictRegistry.fnRecordBrowserDisconnect(recordSocket).is_ok());
        }
        dictRegistry.fnRecordPoison(&recordOwner, PythonString::fsCreateFromUnicode("")).unwrap();
        let listIdle = recordEngine.flistDetectSessionExpiries(&dictRegistry, f64::INFINITY, 0.0).unwrap();
        assert_eq!(listIdle.len(), 2);
        let recordExpired = listIdle.iter().find(|recordExpiry| recordExpiry.sSessionId == recordBound.sSessionId).unwrap();
        assert!(!recordExpired.bReachedCap);
        assert_eq!(dictRegistry.fbReadPoisonPresence(recordExpired.optionalrecordOwner.as_ref().unwrap()), Ok(true));
        fnStopHttp(recordStop, taskServer).await;
    }

    #[tokio::test]
    async fn fnRefreshOnlyTheMatchingActiveBrowserClaim() {
        use StartPollObservation::Owned;

        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let recordIssued = frecordRedeemBrowser(&recordEngine, iPort).await;
        let recordPeer = frecordRedeemBrowser(&recordEngine, iPort).await;
        let sCredential = recordIssued.fsBorrowCredential();
        let sPeerCredential = recordPeer.fsBorrowCredential();
        assert!(sCredential != sPeerCredential);
        let (mut dictRegistry, recordOwner, identityLease) = ftBindBrowserFixture(recordIssued.fsBorrowSessionId());
        let sName = ResourceName::fsCreate("fixture-name".into());
        let identityResource = ResourceId::fidentityCreateId("distinct-id".into());
        let identitySession = BrowserSessionIdentity::fidentityCreateSession(recordIssued.fsBorrowSessionId().into());
        let recordReservation = dictRegistry.foptionalrecordReserveStart(&recordOwner,
            PythonString::fsCreateFromUnicode("fixture-start")).unwrap().unwrap();
        assert_eq!(dictRegistry.fbSettleSuccessfulStart(&recordOwner, &recordReservation, S_FIRST_CREATED_CONTAINER_ID), Ok(true));
        let recordSocket = dictRegistry.frecordOpenBrowserConnection(
            &recordOwner, &identitySession, &identityLease, BrowserLane::Pipeline).unwrap();
        assert!(dictRegistry.fnRecordBrowserDisconnect(recordSocket).is_ok());
        let recordDisconnected = dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap();
        tokio::time::sleep(Duration::from_millis(2)).await;
        let identityWrongLease = LeaseIdentity::fidentityCreateLease("wrong-lease".into());
        let identityEmptyLease = LeaseIdentity::fidentityCreateLease(String::new());
        for (sPresentedCredential, identityPresentedLease, resultExpected) in [
            ("", &identityLease, Err(BrowserConnectionError::InvalidCredential)),
            (recordIssued.fsBorrowSessionId(), &identityLease, Err(BrowserConnectionError::InvalidCredential)),
            (sPeerCredential, &identityLease, Ok(false)),
            (sCredential, &identityWrongLease, Ok(false)),
            (sCredential, &identityEmptyLease, Ok(false)),
        ] {
            assert_eq!(recordEngine.fbRefreshBrowserSameLeaseClaim(
                &mut dictRegistry, &recordOwner, sPresentedCredential, identityPresentedLease), resultExpected);
            assert_eq!(dictRegistry.frecordReadBrowserActivity(&recordOwner), Ok(recordDisconnected));
        }
        let recordBefore = Instant::now();
        assert_eq!(recordEngine.fbRefreshBrowserSameLeaseClaim(&mut dictRegistry, &recordOwner, sCredential, &identityLease),
            Ok(true));
        let recordRefreshed = dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap();
        assert!(recordRefreshed.optionalrecordLastChange.unwrap() >= recordBefore);
        assert!(recordRefreshed.optionalrecordLastChange > recordDisconnected.optionalrecordLastChange);
        assert_eq!(recordRefreshed.iLiveConnectionCount, 0);
        assert!(!recordRefreshed.bPipelineConnected);
        assert_eq!(recordRefreshed.optionalrecordOrphanedSince, recordDisconnected.optionalrecordOrphanedSince);
        assert_eq!(recordOwner.ftBorrowBrowserBinding(), ("fixture-name", recordIssued.fsBorrowSessionId()));
        assert!(dictRegistry.frecordCaptureOwnership(&sName, &identityResource).is_ok());
        assert_eq!(dictRegistry.foptionaliReadOwnerGeneration(&sName),
            Some(&LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal("7").unwrap())));
        assert_eq!(dictRegistry.fbBrowserSessionOwnsLease(&recordOwner, &identitySession, &identityLease), Ok(true));
        assert_eq!(recordEngine.frecordObserveBrowserStartPoll(&mut dictRegistry, &sName, sCredential),
            Ok(Owned { optionalsContainerId: Some(S_FIRST_CREATED_CONTAINER_ID.into()) }));
        assert!(recordEngine.fbRevokeSessionWithNotice(recordIssued.fsBorrowSessionId(), "ended while waiting", "").unwrap());
        assert_eq!(recordEngine.fbRefreshBrowserSameLeaseClaim(&mut dictRegistry, &recordOwner, sCredential, &identityLease),
            Err(BrowserConnectionError::InvalidCredential));
        assert_eq!(dictRegistry.frecordReadBrowserActivity(&recordOwner), Ok(recordRefreshed));
        fnStopHttp(recordStop, taskServer).await;
    }

    #[tokio::test]
    async fn fnRefreshAnUnboundClaimWithoutBypassingCardinalityOrPoison() {
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let recordIssued = frecordRedeemBrowser(&recordEngine, iPort).await;
        let recordPeer = frecordRedeemBrowser(&recordEngine, iPort).await;
        let sCredential = recordIssued.fsBorrowCredential();
        let sPeerCredential = recordPeer.fsBorrowCredential();
        assert!(sCredential != sPeerCredential);
        let (mut dictRegistry, recordOwner, identityLease) = ftBindBrowserFixture("");
        let identitySession = BrowserSessionIdentity::fidentityCreateSession(recordIssued.fsBorrowSessionId().into());
        let (recordElsewhere, identityOtherLease) = ftAdoptBrowserFixture(&mut dictRegistry, recordPeer.fsBorrowSessionId(),
            "peer-name", "peer-id", "peer-lease");
        let recordBefore = dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap();
        assert_eq!(recordEngine.fbRefreshBrowserSameLeaseClaim(&mut dictRegistry, &recordOwner, sPeerCredential, &identityLease),
            Err(BrowserConnectionError::Owner(OwnershipRegistryError::SessionAlreadyBound {
                sHeldName: ResourceName::fsCreate("peer-name".into()),
            })));
        assert_eq!(recordEngine.fbRefreshBrowserSameLeaseClaim(&mut dictRegistry, &recordOwner, sCredential, &identityLease),
            Ok(true));
        assert_eq!(dictRegistry.frecordReadBrowserActivity(&recordOwner), Ok(recordBefore));
        assert_eq!(recordOwner.ftBorrowBrowserBinding(), ("fixture-name", ""));
        assert_eq!(dictRegistry.fbBrowserSessionOwnsLease(&recordOwner, &identitySession, &identityLease), Ok(false));
        assert_eq!(dictRegistry.fbBrowserSessionOwnsLease(&recordElsewhere,
            &BrowserSessionIdentity::fidentityCreateSession(recordPeer.fsBorrowSessionId().into()), &identityOtherLease), Ok(true));

        let identityNewLease = LeaseIdentity::fidentityCreateLease("new-fixture-lease".into());
        let recordCurrent = dictRegistry.frecordReplaceAdoptedOwnership(&recordOwner, OwnershipIdentity::fidentityRecordOwnership(
            identityLease.clone(), identityNewLease.clone(), LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal("8").unwrap()),
            identitySession.clone(),
        )).unwrap();
        assert_eq!(recordEngine.fbRefreshBrowserSameLeaseClaim(&mut dictRegistry, &recordOwner, sCredential, &identityLease),
            Err(BrowserConnectionError::Owner(OwnershipRegistryError::StaleOwnership)));
        dictRegistry.fnRecordPoison(&recordCurrent, PythonString::fsCreateFromUnicode("held")).unwrap();
        assert_eq!(recordEngine.fbRefreshBrowserSameLeaseClaim(&mut dictRegistry, &recordCurrent, sCredential, &identityNewLease),
            Err(BrowserConnectionError::Owner(OwnershipRegistryError::Poisoned)));
        assert_eq!(dictRegistry.frecordReadBrowserActivity(&recordCurrent), Ok(recordBefore));
        assert_eq!(dictRegistry.fbBrowserSessionOwnsLease(&recordCurrent, &identitySession, &identityNewLease), Ok(true));
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordCurrent), Ok(true));
        fnStopHttp(recordStop, taskServer).await;
    }

    #[tokio::test]
    async fn fnCheckBrowserCredentialAndBoundLeaseBeforeShutdownAndPoison() {
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let recordFirst = frecordRedeemBrowser(&recordEngine, iPort).await;
        let recordOther = frecordRedeemBrowser(&recordEngine, iPort).await;
        let (mut dictRegistry, recordOwner, identityLease) = ftBindBrowserFixture(&recordFirst.sSessionId);
        let (recordPipeline, _) = recordEngine.ftOpenBrowserConnection(&mut dictRegistry, &recordOwner,
            &recordFirst.sCredential, &identityLease, BrowserLane::Pipeline, false).unwrap();
        let recordBefore = dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap();
        let errorDuplicate = recordEngine.ftOpenBrowserConnection(&mut dictRegistry, &recordOwner,
            &recordFirst.sCredential, &identityLease, BrowserLane::Pipeline, false).err().unwrap();
        assert_eq!(errorDuplicate, BrowserConnectionError::Owner(OwnershipRegistryError::DuplicatePipeline));
        fnExpectLoopbackBrowserRefusal(errorDuplicate, 4409).await;
        dictRegistry.fnRecordPoison(&recordOwner, PythonString::fsCreateFromUnicode("")).unwrap();
        let identityWrongLease = LeaseIdentity::fidentityCreateLease("wrong-fixture-lease".into());
        for recordLane in [BrowserLane::Terminal, BrowserLane::Pipeline] {
            for (sCredential, identityPresentedLease, errorExpected, iCloseCode) in [
                (&recordFirst.sSessionId, &identityLease, BrowserConnectionError::InvalidCredential, 4401),
                (&recordOther.sCredential, &identityLease, BrowserConnectionError::Owner(OwnershipRegistryError::ForeignLease), 4403),
                (&recordFirst.sCredential, &identityWrongLease, BrowserConnectionError::Owner(OwnershipRegistryError::ForeignLease), 4403),
                (&recordFirst.sCredential, &identityLease, BrowserConnectionError::ShuttingDown, 4505),
            ] {
                let errorAdmission = recordEngine.ftOpenBrowserConnection(&mut dictRegistry,
                    &recordOwner, sCredential, identityPresentedLease, recordLane, true).err().unwrap();
                assert_eq!(errorAdmission, errorExpected);
                fnExpectLoopbackBrowserRefusal(errorAdmission, iCloseCode).await;
            }
            let errorForeign = recordEngine.ftOpenBrowserConnection(&mut dictRegistry, &recordOwner,
                &recordOther.sCredential, &identityLease, recordLane, false).err().unwrap();
            assert_eq!(errorForeign, BrowserConnectionError::Owner(OwnershipRegistryError::ForeignLease));
            fnExpectLoopbackBrowserRefusal(errorForeign, 4403).await;
        }
        let errorPoison = recordEngine.ftOpenBrowserConnection(&mut dictRegistry, &recordOwner,
            &recordFirst.sCredential, &identityLease, BrowserLane::Pipeline, false).err().unwrap();
        assert_eq!(errorPoison, BrowserConnectionError::Owner(OwnershipRegistryError::Poisoned));
        fnExpectLoopbackBrowserRefusal(errorPoison, 4423).await;
        assert_eq!(dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap(), recordBefore);

        let mut listTerminals = Vec::new();
        for _ in 0..2 {
            let (mut recordClient, mut recordSocket) = tokio::time::timeout(Duration::from_secs(10),
                ftOpenLoopbackSocket()).await.unwrap();
            let (recordTerminal, mut recordNotice) = recordEngine.ftOpenBrowserConnection(&mut dictRegistry,
                &recordOwner, &recordFirst.sCredential, &identityLease, BrowserLane::Terminal, false).unwrap();
            assert!(matches!(recordNotice.try_recv(), Err(tokio::sync::broadcast::error::TryRecvError::Empty)));
            assert!(recordEngine.fbAuthorizeBrowserFrame(&dictRegistry, &recordTerminal, &recordFirst.sCredential).unwrap());
            fnConfirmLoopbackSocketAcceptsInput(&mut recordClient, &mut recordSocket).await;
            listTerminals.push((recordTerminal, recordClient, recordSocket));
        }
        assert_eq!(dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap().iLiveConnectionCount, 3);
        for (recordTerminal, _, _) in listTerminals {
            assert!(dictRegistry.fnRecordBrowserDisconnect(recordTerminal).is_ok());
        }
        assert!(dictRegistry.fnRecordBrowserDisconnect(recordPipeline).is_ok());
        assert_eq!(dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap().iLiveConnectionCount, 0);
        fnStopHttp(recordStop, taskServer).await;
    }

    #[tokio::test]
    async fn fnCloseForMissingWrongAndStaleOwnershipWithoutCountingTheSocket() {
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let recordIssued = frecordRedeemBrowser(&recordEngine, iPort).await;
        let (mut dictRegistry, recordOwner, identityLease) = ftBindBrowserFixture(&recordIssued.sSessionId);
        let mut dictForeign = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let (recordMissing, _) = ftAdoptBrowserFixture(&mut dictForeign, "", "missing-name", "missing-id", "missing-lease");
        let (recordWrong, _) = ftAdoptBrowserFixture(&mut dictForeign, &recordIssued.sSessionId,
            "fixture-name", "wrong-id", "fixture-lease");
        let recordCurrent = dictRegistry.frecordReplaceAdoptedOwnership(&recordOwner, OwnershipIdentity::fidentityRecordOwnership(
            LeaseIdentity::fidentityCreateLease(S_NO_PRIOR_OWNER.into()), identityLease.clone(),
            LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal("8").unwrap()),
            BrowserSessionIdentity::fidentityCreateSession(recordIssued.sSessionId.clone()),
        )).unwrap();
        let recordBefore = dictRegistry.frecordReadBrowserActivity(&recordCurrent).unwrap();
        for (recordSnapshot, errorExpected) in [
            (recordMissing, OwnershipRegistryError::MissingOwner),
            (recordWrong, OwnershipRegistryError::WrongResource),
            (recordOwner, OwnershipRegistryError::StaleOwnership),
        ] {
            let errorAdmission = recordEngine.ftOpenBrowserConnection(&mut dictRegistry, &recordSnapshot,
                &recordIssued.sCredential, &identityLease, BrowserLane::Pipeline, true).err().unwrap();
            assert_eq!(errorAdmission, BrowserConnectionError::Owner(errorExpected));
            fnExpectLoopbackBrowserRefusal(errorAdmission, 4403).await;
        }
        assert_eq!(dictRegistry.frecordReadBrowserActivity(&recordCurrent).unwrap(), recordBefore);
        fnStopHttp(recordStop, taskServer).await;
    }

    #[tokio::test]
    async fn fnPreserveUnexpectedBrowserRefusalsAndCloseTransportFailures() {
        let recordWriter = futures_util::sink::unfold((), |(), _: axum::extract::ws::Message| async {
            Err::<(), _>(io::ErrorKind::BrokenPipe)
        });
        tokio::pin!(recordWriter);
        for ferrorCreateAdmission in [
            (|| BrowserConnectionError::CredentialStoreUnavailable) as fn() -> BrowserConnectionError,
            || BrowserConnectionError::Owner(OwnershipRegistryError::ConnectionCountOverflow),
            || BrowserConnectionError::StaleStartLabel,
        ] {
            let resultClose = fnCloseSocketForBrowserRefusal(&mut recordWriter, ferrorCreateAdmission()).await;
            assert!(matches!(resultClose, Err(BrowserSocketRefusalError::Admission(errorObserved))
                if errorObserved == ferrorCreateAdmission()));
        }
        assert!(matches!(fnCloseSocketForBrowserRefusal(
            &mut recordWriter, BrowserConnectionError::InvalidCredential).await,
            Err(BrowserSocketRefusalError::Transport(io::ErrorKind::BrokenPipe))));
    }

    #[tokio::test]
    async fn fnRefuseRevokedBrowserPipelineWhileOwnerRemainsHealthy() {
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let recordIssued = frecordRedeemBrowser(&recordEngine, iPort).await;
        let (mut dictRegistry, recordOwner, identityLease) = ftBindBrowserFixture(&recordIssued.sSessionId);
        let sCredential = recordIssued.fsBorrowCredential();
        let (recordPipeline, _) = recordEngine.ftOpenBrowserConnection(&mut dictRegistry, &recordOwner,
            sCredential, &identityLease, BrowserLane::Pipeline, false).unwrap();
        assert!(recordEngine.fbAuthorizeBrowserFrame(&dictRegistry, &recordPipeline, sCredential).unwrap());
        assert!(recordEngine.fbRevokeSessionWithNotice(&recordIssued.sSessionId, "revoked", "").unwrap());
        assert!(!recordEngine.fbAuthorizeBrowserFrame(&dictRegistry, &recordPipeline, sCredential).unwrap());
        assert!(matches!(recordEngine.ftOpenBrowserConnection(&mut dictRegistry, &recordOwner,
            sCredential, &identityLease, BrowserLane::Pipeline, false), Err(BrowserConnectionError::InvalidCredential)));
        assert!(dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap().bPipelineConnected);
        assert!(dictRegistry.fnRecordBrowserDisconnect(recordPipeline).is_ok());
        fnStopHttp(recordStop, taskServer).await;
    }

    #[tokio::test]
    async fn fnRecheckBrowserFramesAfterPoisonAndRevocation() {
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let recordFirst = frecordRedeemBrowser(&recordEngine, iPort).await;
        let recordOther = frecordRedeemBrowser(&recordEngine, iPort).await;
        let (mut dictRegistry, recordOwner, identityLease) = ftBindBrowserFixture(&recordFirst.sSessionId);
        let sCredential = recordFirst.fsBorrowCredential();
        let (recordPipeline, _) = recordEngine.ftOpenBrowserConnection(&mut dictRegistry, &recordOwner,
            sCredential, &identityLease, BrowserLane::Pipeline, false).unwrap();
        let (recordTerminal, _) = recordEngine.ftOpenBrowserConnection(&mut dictRegistry, &recordOwner,
            sCredential, &identityLease, BrowserLane::Terminal, false).unwrap();
        for recordConnection in [&recordPipeline, &recordTerminal] {
            assert!(recordEngine.fbAuthorizeBrowserFrame(&dictRegistry, recordConnection, sCredential).unwrap());
            assert!(!recordEngine.fbAuthorizeBrowserFrame(&dictRegistry, recordConnection, &recordOther.sCredential).unwrap());
        }
        dictRegistry.fnRecordPoison(&recordOwner, PythonString::fsCreateFromUnicode("")).unwrap();
        assert!(!recordEngine.fbAuthorizeBrowserFrame(&dictRegistry, &recordPipeline, sCredential).unwrap());
        assert!(recordEngine.fbAuthorizeBrowserFrame(&dictRegistry, &recordTerminal, sCredential).unwrap());
        assert!(recordEngine.fbRevokeSessionWithNotice(&recordFirst.sSessionId, "revoked", "").unwrap());
        assert!(!recordEngine.fbAuthorizeBrowserFrame(&dictRegistry, &recordTerminal, sCredential).unwrap());
        assert!(matches!(recordEngine.ftOpenBrowserConnection(&mut dictRegistry, &recordOwner,
            sCredential, &identityLease, BrowserLane::Terminal, false), Err(BrowserConnectionError::InvalidCredential)));
        assert!(recordEngine.fbValidateCredential(&recordOther.sCredential).unwrap());
        assert!(dictRegistry.fnRecordBrowserDisconnect(recordTerminal).is_ok());
        assert!(dictRegistry.fnRecordBrowserDisconnect(recordPipeline).is_ok());
        fnStopHttp(recordStop, taskServer).await;
    }

    #[tokio::test]
    async fn fnPreserveActualBodyRefusalsHostPriorityAgentRefusalAndOriginScope() {
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let sHost = format!("127.0.0.1:{iPort}");
        for (sBody, iExpected) in [
            ("{",401), ("null",401), ("false",401), ("0",401), ("\"\"",401), ("[]",401),
            ("true",500), ("1",500), ("\"x\"",500), ("[1]",500), ("{}",401),
            ("{\"sCapability\":null}",401), ("{\"sCapability\":[]}",500),
            ("{\"sCapability\":{}}",500), ("{\"sCapability\":\"unknown\"}",401),
        ] {
            let (iObserved, sHeaders, baReply) = ftPostBody(iPort, &sHost, &[], sBody.as_bytes()).await;
            assert_eq!(iObserved, iExpected, "source-derived body shape refusal");
            if iExpected == 500 {
                assert!(sHeaders.to_ascii_lowercase().contains("content-type: application/json"));
                assert_eq!(baReply.as_slice(), b"{\"detail\":\"Pipeline action failed. Check server logs for details.\"}");
            }
        }
        let sCapability = recordEngine.foptionalsMintBootstrapCapability(false).unwrap().unwrap();
        let baBody = serde_json::to_vec(&serde_json::json!({"sCapability":sCapability.fsBorrowCapability()})).unwrap();
        let (iHost, _, _) = ftPostBody(iPort, "outside.invalid", &[("X-Vaibify-Session","agent")], b"{").await;
        assert_eq!(iHost, 400);
        let (iAgent, _, baAgent) = ftPostBody(iPort, &sHost, &[("X-Vaibify-Session","agent")], &baBody).await;
        assert_eq!(iAgent, 403);
        let jsonAgent: serde_json::Value = serde_json::from_slice(&baAgent).unwrap();
        assert_eq!(jsonAgent["detail"], "The in-container agent must not bootstrap a browser session.");
        let (iOrigin, sHeaders, _) = ftPostBody(iPort, &sHost, &[("Origin","https://outside.invalid")], &baBody).await;
        assert_eq!(iOrigin, 200, "original endpoint has no additional Origin predicate");
        assert!(!sHeaders.to_ascii_lowercase().contains("access-control-allow-origin:"));
        fnStopHttp(recordStop, taskServer).await;
    }

    #[tokio::test]
    async fn fnPreservePythonByteEncodedShapeErrorsThroughRealHttp() {
        use crate::requestJsonEncoding::tests::{fbaReadEncodingCase, fjsonReadRequestEncodingCases};
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let jsonCases = fjsonReadRequestEncodingCases();
        for jsonCase in jsonCases["listCases"].as_array().unwrap() {
            let baBody = fbaReadEncodingCase(jsonCase["sInputHex"].as_str().unwrap());
            let sShape = jsonCase["sSourceShape"].as_str().unwrap();
            let iExpected = if sShape.contains("500_JSON") { 500 } else { 401 };
            let (iStatus, sHeaders, baReply) = ftPostBody(iPort, &format!("127.0.0.1:{iPort}"), &[], &baBody).await;
            assert_eq!(iStatus, iExpected, "{}", jsonCase["sName"]);
            if iExpected == 500 {
                assert!(sHeaders.to_ascii_lowercase().contains("content-type: application/json"));
                assert_eq!(baReply.as_slice(), b"{\"detail\":\"Pipeline action failed. Check server logs for details.\"}");
            }
        }
        assert!(!recordEngine.fbValidateCredential("known").unwrap());
        fnStopHttp(recordStop, taskServer).await;
    }

    fn fbaEncodeAsciiFixtureToken(sText: &str, iWidth: usize, bLittleEndian: bool) -> Vec<u8> {
        assert!(sText.is_ascii());
        let mut baOutput = Vec::new();
        for iByte in sText.bytes() {
            for iPart in 0..iWidth {
                baOutput.push(if (bLittleEndian && iPart == 0) || (!bLittleEndian && iPart + 1 == iWidth) { iByte } else { 0 });
            }
        }
        baOutput
    }

    #[tokio::test]
    async fn fnRedeemSameProductionIssuerAcrossAllPythonByteEncodings() {
        use crate::requestJsonEncoding::tests::{fbaReadEncodingCase, fjsonReadRequestEncodingCases};
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let jsonCases = fjsonReadRequestEncodingCases();
        for (sName, iWidth, bLittleEndian) in [
            ("utf-8-no-bom", 1, true), ("utf-8-bom", 1, true),
            ("utf-16-le-no-bom", 2, true), ("utf-16-le-bom", 2, true),
            ("utf-16-be-no-bom", 2, false), ("utf-16-be-bom", 2, false),
            ("utf-32-le-no-bom", 4, true), ("utf-32-le-bom", 4, true),
            ("utf-32-be-no-bom", 4, false), ("utf-32-be-bom", 4, false),
        ] {
            let jsonCase = jsonCases["listCases"].as_array().unwrap().iter().find(|jsonCase| jsonCase["sName"] == sName).unwrap();
            let mut baBody = fbaReadEncodingCase(jsonCase["sInputHex"].as_str().unwrap());
            let baKnown = fbaEncodeAsciiFixtureToken("known", iWidth, bLittleEndian);
            let listOffsets: Vec<usize> = baBody.windows(baKnown.len()).enumerate().filter_map(|(iIndex, baPart)| (baPart == baKnown).then_some(iIndex)).collect();
            assert_eq!(listOffsets.len(), 1, "one independent literal capability placeholder");
            let sCapability = recordEngine.foptionalsMintBootstrapCapability(false).unwrap().unwrap();
            let baCapability = fbaEncodeAsciiFixtureToken(sCapability.fsBorrowCapability(), iWidth, bLittleEndian);
            let _ = baBody.splice(listOffsets[0]..listOffsets[0] + baKnown.len(), baCapability);
            let (iStatus, _, baReply) = ftPostBody(iPort, &format!("127.0.0.1:{iPort}"), &[], &baBody).await;
            assert_eq!(iStatus, 200, "{sName}");
            let jsonReply: serde_json::Value = serde_json::from_slice(&baReply).unwrap();
            assert!(recordEngine.fbValidateCredential(jsonReply["sCredential"].as_str().unwrap()).unwrap());
        }
        fnStopHttp(recordStop, taskServer).await;
    }

    #[tokio::test]
    async fn fnKeepConcurrentRedemptionsAtomicAndRejectAnotherEngineRealm() {
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let (recordOtherEngine, iOtherPort, recordOtherStop, taskOtherServer) = ftStartHttp().await;
        let sCapability = recordEngine.foptionalsMintBootstrapCapability(true).unwrap().unwrap();
        let baBody = serde_json::to_vec(&serde_json::json!({"sCapability":sCapability.fsBorrowCapability()})).unwrap();
        let (iForeign, _, _) = ftPostBody(iOtherPort, &format!("127.0.0.1:{iOtherPort}"), &[], &baBody).await;
        assert_eq!(iForeign, 401);
        let sHost = format!("127.0.0.1:{iPort}");
        let (tFirst, tSecond) = tokio::join!(ftPostBody(iPort, &sHost, &[], &baBody), ftPostBody(iPort, &sHost, &[], &baBody));
        assert_eq!(tFirst.0, 200);
        assert_eq!(tSecond.0, 200);
        assert!(tFirst.2 == tSecond.2, "simultaneous redemptions must preserve one issued principal");
        let jsonIssued: serde_json::Value = serde_json::from_slice(&tFirst.2).unwrap();
        assert!(recordEngine.fbSessionIsRemote(jsonIssued["sSessionId"].as_str().unwrap()).unwrap());
        assert!(!recordOtherEngine.fbValidateCredential(jsonIssued["sCredential"].as_str().unwrap()).unwrap());
        fnStopHttp(recordStop, taskServer).await;
        fnStopHttp(recordOtherStop, taskOtherServer).await;
    }
}
