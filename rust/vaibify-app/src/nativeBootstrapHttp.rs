//! Native bootstrap HTTP subset over the same production issuer/store.
//! The caller owns listener selection, launch transport and all other hub authorities.
#![forbid(unsafe_code)]

use std::fmt;
use std::io;
use std::sync::Arc;
use axum::body::to_bytes;
use axum::extract::Request;
use axum::http::{HeaderValue, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::routing::post;
use axum::{Json, Router};
use tokio::net::TcpListener;
use tokio::sync::oneshot::Receiver;
use vaibify_domain::operationJournal::DecodedJournalValue;
use crate::browserBootstrap::{BrowserBootstrapEngine, BrowserBootstrapError};
use crate::hostHeaderBoundary::fbIsAllowedHostHeader;
use crate::journalJsonNumber::JournalIntegerDigitPolicy;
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

fn fbHasPythonJsonTruth(jsonValue: &DecodedJournalValue) -> bool {
    match jsonValue {
        DecodedJournalValue::Null => false,
        DecodedJournalValue::Boolean(bValue) => *bValue,
        DecodedJournalValue::Integer(iValue) => iValue.fsBorrowCanonicalDecimal() != "0",
        DecodedJournalValue::Float(dValue) => *dValue != 0.0,
        DecodedJournalValue::String(sValue) => sValue.fiReadLength() != 0,
        DecodedJournalValue::Array(listValues) => !listValues.is_empty(),
        DecodedJournalValue::Object(dictValues) => !dictValues.flistBorrowEntries().is_empty(),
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

#[cfg(test)]
mod tests {
    use super::*;
    use crate::browserBootstrap::{BootstrapIssuedSession, BrowserConnectionError};
    use vaibify_domain::operationJournal::{JournalInteger, PythonString};
    use vaibify_domain::ownershipIdentity::{OwnershipIdentity, S_NO_PRIOR_OWNER};
    use vaibify_domain::resourceIdentity::{
        BrowserSessionIdentity, LeaseGeneration, LeaseIdentity, ResourceId, ResourceName,
    };
    use vaibify_runtime::ownershipRegistry::{
        BrowserLane, OwnershipRegistryError, OwnershipSnapshot, RuntimeOwnershipRegistry,
    };
    use std::time::Duration;
    use tokio::io::{AsyncReadExt, AsyncWriteExt};
    use tokio::net::TcpStream;
    use tokio::sync::oneshot::{self, Sender};
    use tokio::task::JoinHandle;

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
        let mut recordSocket = TcpStream::connect(("127.0.0.1", iPort)).await.unwrap();
        let mut sHeaders = format!("POST /api/bootstrap HTTP/1.1\r\nHost: {sHost}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n", baBody.len());
        for (sName, sValue) in taExtraHeaders { sHeaders.push_str(&format!("{sName}: {sValue}\r\n")); }
        sHeaders.push_str("\r\n");
        recordSocket.write_all(sHeaders.as_bytes()).await.unwrap();
        recordSocket.write_all(baBody).await.unwrap();
        let mut baResponse = Vec::new();
        let mut recordBounded = recordSocket.take(65537);
        tokio::time::timeout(Duration::from_secs(30), recordBounded.read_to_end(&mut baResponse)).await.unwrap().unwrap();
        assert!(baResponse.len() <= 65536, "test HTTP response exceeded its finite capture bound");
        let iHeaderEnd = baResponse.windows(4).position(|baPart| baPart == b"\r\n\r\n").expect("HTTP header terminator");
        let sResponseHeaders = std::str::from_utf8(&baResponse[..iHeaderEnd]).unwrap().to_owned();
        let iStatus = sResponseHeaders.split_whitespace().nth(1).unwrap().parse::<u16>().unwrap();
        (iStatus, sResponseHeaders, baResponse[iHeaderEnd + 4..].to_vec())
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
        let sName = ResourceName::fsCreate(sResource.into());
        let identityResource = ResourceId::fidentityCreateId(sId.into());
        let identityLease = LeaseIdentity::fidentityCreateLease(sLease.into());
        let identityOwner = OwnershipIdentity::fidentityRecordOwnership(
            LeaseIdentity::fidentityCreateLease(S_NO_PRIOR_OWNER.into()), identityLease.clone(),
            LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal("7").unwrap()),
            BrowserSessionIdentity::fidentityCreateSession(sSession.into()),
        );
        dictRegistry.fnRecordAdoptedOwner(sName.clone(), identityResource.clone(), identityOwner, None).unwrap();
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
            let recordSocket = recordEngine.frecordOpenBrowserConnection(&mut dictRegistry, &recordOwner,
                &recordIssued.sCredential, &identityLease, BrowserLane::Pipeline, false).unwrap();
            if bRevoked {
                assert!(recordEngine.fbRevokeSessionWithNotice(sSession, "earlier", "before").unwrap());
            }
            assert!(dictRegistry.fnRecordBrowserDisconnect(recordSocket).is_ok());
            listDetached.push((recordOwner, baBody));
        }
        let listExpired = recordEngine.flistBeginSessionSweep(&mut dictRegistry, 0.0, 0.0, 0.0, |sName| {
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
        assert!(recordEngine.foptionalrecordCommitSessionExpiry(
            &mut dictRegistry, &listExpired[0], "cap", "idle", "now").unwrap().is_some());
        assert!(!recordEngine.fbValidateCredential(&recordPicker.sCredential).unwrap());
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
        let recordPipeline = recordEngine.frecordOpenBrowserConnection(&mut dictRegistry, &recordOwner,
            sCredential, &identityLease, BrowserLane::Pipeline, false).unwrap();
        assert!(!fbOrphan(&mut dictRegistry, sSession, 0.0));
        assert!(dictRegistry.fnRecordBrowserDisconnect(recordPipeline).is_ok());
        assert!(!fbOrphan(&mut dictRegistry, sSession, 900.0));
        let recordTerminal = recordEngine.frecordOpenBrowserConnection(&mut dictRegistry, &recordOwner,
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
        let recordSocket = recordEngine.frecordOpenBrowserConnection(&mut dictRegistry, &recordOwner,
            sCredential, &identityLease, BrowserLane::Terminal, false).unwrap();
        assert!(recordEngine.foptionalrecordCommitSessionExpiry(
            &mut dictRegistry, &listIdle[0], "cap", "idle", "now").unwrap().is_none());
        assert_eq!(ftPostBody(iPort, &sHost, &[], &baBody).await.0, 200);
        assert!(recordEngine.fbAuthorizeBrowserFrame(&dictRegistry, &recordSocket, sCredential).unwrap());
        dictRegistry.fnRecordPoison(&recordOwner, PythonString::fsCreateFromUnicode("held")).unwrap();
        let recordExpired = recordEngine.foptionalrecordCommitSessionExpiry(
            &mut dictRegistry, &listCapped[0], "cap", "idle", "now").unwrap().unwrap();
        assert!(recordExpired.bReachedCap && recordExpired.optionalrecordOwner.is_some());
        assert_eq!(ftPostBody(iPort, &sHost, &[], &baBody).await.0, 401);
        assert!(!recordEngine.fbAuthorizeBrowserFrame(&dictRegistry, &recordSocket, sCredential).unwrap());
        let recordActivity = dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap();
        assert!(recordActivity.optionalrecordOrphanedSince.is_some());
        assert_eq!(recordActivity.iLiveConnectionCount, 1);
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordOwner), Ok(true));
        assert!(recordEngine.foptionalrecordCommitSessionExpiry(
            &mut dictRegistry, &listCapped[0], "cap", "idle", "later").unwrap().is_none());
        assert!(dictRegistry.fnRecordBrowserDisconnect(recordSocket).is_ok());
        let recordDrained = dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap();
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
        let (mut dictRegistry, recordOwner, identityLease) = ftBindBrowserFixture(&recordIssued.sSessionId);
        assert!(recordEngine.foptionalrecordCommitSessionExpiry(
            &mut dictRegistry, &listPicker[0], "cap", "idle", "now").unwrap().is_none());
        let listCapped = recordEngine.flistDetectSessionExpiries(&dictRegistry, 0.0, 0.0).unwrap();
        let identitySame = OwnershipIdentity::fidentityRecordOwnership(
            LeaseIdentity::fidentityCreateLease(S_NO_PRIOR_OWNER.into()), identityLease.clone(),
            LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal("7").unwrap()),
            BrowserSessionIdentity::fidentityCreateSession(recordIssued.sSessionId.clone()),
        );
        let recordSuccessor = dictRegistry.frecordReplaceAdoptedOwnership(&recordOwner, identitySame).unwrap();
        let recordSocket = recordEngine.frecordOpenBrowserConnection(&mut dictRegistry, &recordSuccessor,
            &recordIssued.sCredential, &identityLease, BrowserLane::Pipeline, false).unwrap();
        assert!(dictRegistry.fnRecordBrowserDisconnect(recordSocket).is_ok());
        assert!(!recordEngine.fbOrphanAfterDisconnect(
            &mut dictRegistry, &recordOwner, &recordIssued.sSessionId, 0.0, "stale", "now").unwrap());
        assert!(recordEngine.foptionalrecordCommitSessionExpiry(
            &mut dictRegistry, &listCapped[0], "cap", "idle", "now").unwrap().is_none());
        assert!(recordEngine.fbValidateCredential(&recordIssued.sCredential).unwrap());
        assert!(dictRegistry.frecordReadBrowserActivity(&recordSuccessor).unwrap().optionalrecordOrphanedSince.is_none());
        fnStopHttp(recordStop, taskServer).await;
    }

    #[tokio::test]
    async fn fnVetoOnlySlidingIdleForTheBrowserWithALiveSocket() {
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let recordBound = frecordRedeemBrowser(&recordEngine, iPort).await;
        let recordPicker = frecordRedeemBrowser(&recordEngine, iPort).await;
        let (mut dictRegistry, recordOwner, identityLease) = ftBindBrowserFixture(&recordBound.sSessionId);
        for recordLane in [BrowserLane::Pipeline, BrowserLane::Terminal] {
            let recordSocket = recordEngine.frecordOpenBrowserConnection(&mut dictRegistry, &recordOwner,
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
    async fn fnCheckBrowserCredentialAndBoundLeaseBeforeShutdownAndPoison() {
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let recordFirst = frecordRedeemBrowser(&recordEngine, iPort).await;
        let recordOther = frecordRedeemBrowser(&recordEngine, iPort).await;
        let (mut dictRegistry, recordOwner, identityLease) = ftBindBrowserFixture(&recordFirst.sSessionId);
        let recordPipeline = recordEngine.frecordOpenBrowserConnection(&mut dictRegistry, &recordOwner,
            &recordFirst.sCredential, &identityLease, BrowserLane::Pipeline, false).unwrap();
        let recordBefore = dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap();
        dictRegistry.fnRecordPoison(&recordOwner, PythonString::fsCreateFromUnicode("")).unwrap();
        for recordLane in [BrowserLane::Terminal, BrowserLane::Pipeline] {
            for (sCredential, errorExpected) in [
                (&recordFirst.sSessionId, BrowserConnectionError::InvalidCredential),
                (&recordOther.sCredential, BrowserConnectionError::Owner(OwnershipRegistryError::ForeignLease)),
                (&recordFirst.sCredential, BrowserConnectionError::ShuttingDown),
            ] {
                let resultOpen = recordEngine.frecordOpenBrowserConnection(&mut dictRegistry,
                    &recordOwner, sCredential, &identityLease, recordLane, true);
                assert_eq!(resultOpen.err(), Some(errorExpected));
            }
            assert!(matches!(recordEngine.frecordOpenBrowserConnection(&mut dictRegistry, &recordOwner,
                &recordOther.sCredential, &identityLease, recordLane, false),
                Err(BrowserConnectionError::Owner(OwnershipRegistryError::ForeignLease))));
        }
        assert!(matches!(recordEngine.frecordOpenBrowserConnection(&mut dictRegistry, &recordOwner,
            &recordFirst.sCredential, &identityLease, BrowserLane::Pipeline, false),
            Err(BrowserConnectionError::Owner(OwnershipRegistryError::Poisoned))));
        assert_eq!(dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap(), recordBefore);
        assert!(dictRegistry.fnRecordBrowserDisconnect(recordPipeline).is_ok());
        fnStopHttp(recordStop, taskServer).await;
    }

    #[tokio::test]
    async fn fnRefuseRevokedBrowserPipelineWhileOwnerRemainsHealthy() {
        let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
        let recordIssued = frecordRedeemBrowser(&recordEngine, iPort).await;
        let (mut dictRegistry, recordOwner, identityLease) = ftBindBrowserFixture(&recordIssued.sSessionId);
        let sCredential = recordIssued.fsBorrowCredential();
        let recordPipeline = recordEngine.frecordOpenBrowserConnection(&mut dictRegistry, &recordOwner,
            sCredential, &identityLease, BrowserLane::Pipeline, false).unwrap();
        assert!(recordEngine.fbAuthorizeBrowserFrame(&dictRegistry, &recordPipeline, sCredential).unwrap());
        assert!(recordEngine.fbRevokeSessionWithNotice(&recordIssued.sSessionId, "revoked", "").unwrap());
        assert!(!recordEngine.fbAuthorizeBrowserFrame(&dictRegistry, &recordPipeline, sCredential).unwrap());
        assert!(matches!(recordEngine.frecordOpenBrowserConnection(&mut dictRegistry, &recordOwner,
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
        let recordPipeline = recordEngine.frecordOpenBrowserConnection(&mut dictRegistry, &recordOwner,
            sCredential, &identityLease, BrowserLane::Pipeline, false).unwrap();
        let recordTerminal = recordEngine.frecordOpenBrowserConnection(&mut dictRegistry, &recordOwner,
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
        assert!(matches!(recordEngine.frecordOpenBrowserConnection(&mut dictRegistry, &recordOwner,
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
