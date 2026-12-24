use super::*;
use crate::containerMemory::ContainerMemoryStore;

const S_NOW: &str = "2026-01-01T00:00:00+00:00";

fn frecordCreateMonitorFixture(
    recordEngine: Arc<BrowserBootstrapEngine>, lockRegistry: Arc<Mutex<RuntimeOwnershipRegistry>>,
    recordMemory: Arc<ContainerMemoryStore>, bIsHub: bool,
) -> Router {
    Router::new().route("/api/monitor/{sContainerId}/memory", axum::routing::get(
        move |pathTarget: axum::extract::Path<String>, recordRequest: Request| {
            let sId = pathTarget.0;
            let recordEngine = Arc::clone(&recordEngine);
            let lockRegistry = Arc::clone(&lockRegistry);
            let recordMemory = Arc::clone(&recordMemory);
            async move {
                let dictRegistry = lockRegistry.lock().await;
                match frecordCheckMonitorRead(&recordEngine, &dictRegistry, &recordRequest, &sId, bIsHub).unwrap() {
                    BrowserContainerRead::Owned(recordOwner) => Json(recordMemory.frecordDescribeMemoryForTarget(
                        Some(&recordOwner), &sId, S_NOW, |_| false,
                    ).unwrap()).into_response(),
                    BrowserContainerRead::Refused(recordResponse) => recordResponse,
                    BrowserContainerRead::AgentLaneRequired => panic!("browser fixture cannot serve an agent"),
                }
            }
        },
    ))
}

async fn fjsonReadMonitor(
    iPort: u16, sId: &str, sCredential: &str, sLease: &str, iExpected: u16,
) -> serde_json::Value {
    let mut listHeaders = Vec::new();
    if !sCredential.is_empty() { listHeaders.push(("X-Session-Token", sCredential)); }
    if !sLease.is_empty() { listHeaders.push(("X-Vaibify-Lease", sLease)); }
    let (iStatus, sHeaders, baReply) = ftSendToPath("GET", iPort, &format!("127.0.0.1:{iPort}"),
        &format!("/api/monitor/{sId}/memory"), &listHeaders, &[]).await;
    assert_eq!(iStatus, iExpected);
    assert!(sHeaders.to_ascii_lowercase().contains("\r\ncontent-type: application/json\r\n"));
    serde_json::from_slice(&baReply).unwrap()
}

fn fnRequireLeaseRefusal(jsonReply: serde_json::Value) {
    assert_eq!(jsonReply, serde_json::json!({
        "detail": "You do not hold this container's lease; claim or connect to it first."
    }));
}

#[tokio::test]
async fn fnRequireTheCurrentSessionAndLeaseBeforeOpeningMemory() {
    let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
    let recordIssued = frecordRedeemBrowser(&recordEngine, iPort).await;
    let recordPeer = frecordRedeemBrowser(&recordEngine, iPort).await;
    let sFirst = recordIssued.fsBorrowCredential();
    let sPeer = recordPeer.fsBorrowCredential();
    let sId = "a912".repeat(16);
    let sName = ResourceName::fsCreate("project".into());
    let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
    ftAdoptBrowserContainerFixture(&mut dictRegistry, recordIssued.fsBorrowSessionId(), "project",
        "first-record", "first-lease", Some(&sId));
    let lockRegistry = Arc::new(Mutex::new(dictRegistry));
    let recordMemory = Arc::new(ContainerMemoryStore::default());
    let (iMonitor, recordFinish, taskRouter) = ftServeFixtureRouter(frecordCreateMonitorFixture(
        Arc::clone(&recordEngine), Arc::clone(&lockRegistry), Arc::clone(&recordMemory), true,
    )).await;
    for (sCredential, sLease) in [("", "first-lease"), ("unknown", "first-lease"),
        (sPeer, "first-lease"), (sFirst, ""), (sFirst, "unrelated")] {
        fnRequireLeaseRefusal(fjsonReadMonitor(iMonitor, &sId, sCredential, sLease, 403).await);
    }
    assert!(recordMemory.foptionalrecordReadHistory(&sName).is_none());
    let recordSample = crate::cgroupMemory::frecordParseCgroupMemory(
        "@@ cgroup v2\n@@ file memory.current\n910\n@@ file memory.max\n1000\n@@ file memory.stat\ninactive_file 10\n@@ file memory.events\noom_kill 1"
    ).unwrap();
    recordMemory.fnRecordMeasurement(&sName, &sId, recordSample, (None, false), S_NOW).unwrap();
    let jsonFirst = fjsonReadMonitor(iMonitor, &sId, sFirst, "first-lease", 200).await;
    assert_eq!(jsonFirst["sContainerName"], "project");
    assert_eq!(jsonFirst["dictCurrent"]["iWorkingSetBytes"], 900);

    let sNewId = "b107".repeat(16);
    let mut dictReplacement = RuntimeOwnershipRegistry::fdictCreateEmpty();
    ftAdoptBrowserContainerFixture(&mut dictReplacement, recordPeer.fsBorrowSessionId(), "project",
        "second-record", "second-lease", Some(&sNewId));
    *lockRegistry.lock().await = dictReplacement;
    let jsonOld = fjsonReadMonitor(iMonitor, &sId, sFirst, "first-lease", 403).await;
    assert_eq!(jsonOld["detail"]["sRefusal"], "claim-required");
    for (sCredential, sLease) in [(sFirst, "first-lease"), (sFirst, "second-lease"), (sPeer, "first-lease")] {
        fnRequireLeaseRefusal(fjsonReadMonitor(iMonitor, &sNewId, sCredential, sLease, 403).await);
    }
    let jsonNext = fjsonReadMonitor(iMonitor, &sNewId, sPeer, "second-lease", 200).await;
    assert_eq!(jsonNext["sContainerName"], "project");
    assert_eq!(jsonNext["dictCurrent"]["sLevel"], "pending");
    assert!(jsonNext["dictCurrent"]["iWorkingSetBytes"].is_null());
    assert!(recordEngine.fbRevokeSessionWithNotice(recordPeer.fsBorrowSessionId(), "Ended", S_NOW).unwrap());
    fnRequireLeaseRefusal(fjsonReadMonitor(iMonitor, &sNewId, sPeer, "second-lease", 403).await);
    fnStopHttp(recordFinish, taskRouter).await;
    fnStopHttp(recordStop, taskServer).await;
}

#[tokio::test]
async fn fnOfferReclaimOnlyInTheHubToAnAuthenticatedBrowser() {
    let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
    let recordIssued = frecordRedeemBrowser(&recordEngine, iPort).await;
    for bIsHub in [false, true] {
        let (iMonitor, recordFinish, taskRouter) = ftServeFixtureRouter(frecordCreateMonitorFixture(
            Arc::clone(&recordEngine), Arc::new(Mutex::new(RuntimeOwnershipRegistry::fdictCreateEmpty())),
            Arc::new(ContainerMemoryStore::default()), bIsHub,
        )).await;
        fnRequireLeaseRefusal(fjsonReadMonitor(iMonitor, "missing", "unknown", "", 403).await);
        let jsonReply = fjsonReadMonitor(iMonitor, "missing", recordIssued.fsBorrowCredential(), "", 403).await;
        if bIsHub {
            assert_eq!(jsonReply, serde_json::json!({"detail": {
                "sMessage": "This project is no longer claimed by this session. Select it again to claim it.",
                "sRefusal": "claim-required"
            }}));
        } else {
            fnRequireLeaseRefusal(jsonReply);
        }
        fnStopHttp(recordFinish, taskRouter).await;
    }
    fnStopHttp(recordStop, taskServer).await;
}

#[tokio::test]
async fn fnSelectTheFirstAdoptedOwnerAndKeepAgentRequestsSeparate() {
    let (recordEngine, iPort, recordStop, taskServer) = ftStartHttp().await;
    let recordIssued = frecordRedeemBrowser(&recordEngine, iPort).await;
    let recordPeer = frecordRedeemBrowser(&recordEngine, iPort).await;
    let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
    ftAdoptBrowserContainerFixture(&mut dictRegistry, recordIssued.fsBorrowSessionId(), "zulu",
        "first-record", "first-lease", Some("shared"));
    ftAdoptBrowserContainerFixture(&mut dictRegistry, recordPeer.fsBorrowSessionId(), "alpha",
        "second-record", "second-lease", Some("shared"));
    let recordRequest = Request::builder().header("X-Vaibify-Session", "agent-fixture")
        .header("X-Session-Token", recordIssued.fsBorrowCredential()).header("X-Vaibify-Lease", "first-lease")
        .body(axum::body::Body::empty()).unwrap();
    assert!(matches!(frecordCheckMonitorRead(&recordEngine, &dictRegistry, &recordRequest, "shared", true),
        Ok(BrowserContainerRead::AgentLaneRequired)));
    let (iMonitor, recordFinish, taskRouter) = ftServeFixtureRouter(frecordCreateMonitorFixture(
        Arc::clone(&recordEngine), Arc::new(Mutex::new(dictRegistry)), Arc::new(ContainerMemoryStore::default()), true,
    )).await;
    let jsonReply = fjsonReadMonitor(iMonitor, "shared", recordIssued.fsBorrowCredential(), "first-lease", 200).await;
    assert_eq!(jsonReply["sContainerName"], "zulu");
    fnRequireLeaseRefusal(fjsonReadMonitor(iMonitor, "shared", recordPeer.fsBorrowCredential(), "second-lease", 403).await);
    fnStopHttp(recordFinish, taskRouter).await;
    fnStopHttp(recordStop, taskServer).await;
}
