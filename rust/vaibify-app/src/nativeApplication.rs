//! Shared bootstrap lifetime and an explicit headless candidate entry.
//! Browser opening, hub slots and the complete production app remain separate duties.
#![forbid(unsafe_code)]

use std::ffi::OsString;
use std::fmt;
use std::io::{self, Write};
use std::path::{Path, PathBuf};
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::MetadataExt;
use std::sync::Arc;
use std::time::{Duration, Instant};
use tokio::net::TcpListener;
use tokio::signal::unix::{signal, SignalKind};
use tokio::sync::Mutex;
use tokio::sync::oneshot::{self, Receiver};
use crate::browserBootstrap::{BootstrapLaunchCapability, BrowserBootstrapEngine, BrowserBootstrapError};
use crate::journalDiskCapture::JournalDiskSnapshot;
use crate::journalJsonNumber::JournalIntegerDigitPolicy;
use crate::journalResourceLease::{
    JournalResourceError, JournalResourceLease, JournalResourceRefusal, ParentJournalAdmission,
    fnRequireInitialJournalSnapshotClear, foptionalerrorReadInitialJournalRefusal,
};
use crate::journalSnapshotClassification::JournalJsonDiagnosticProfile;
use crate::nativeBootstrapHttp::{fnServeBootstrapHttp, NativeBootstrapHttpError};
use crate::resourceAcquisition::{FreshStartupRootCustody, ResourceAcquisitionError};

pub enum NativeApplicationError {
    Arguments,
    Runtime(io::Error),
    Signal(io::Error),
    Listener(io::Error),
    UnexpectedListener,
    Bootstrap(BrowserBootstrapError),
    Output(io::Error),
    Serve(NativeBootstrapHttpError),
    FreshHostRoot { pathOriginal: PathBuf, optionalpathPhysical: Option<PathBuf>, errorIo: io::Error },
    FreshHost(NativeFreshStartupFailure),
    FreshHostSignalStreamEnded { optionalerrorServe: Option<NativeFreshStartupFailure> },
    SignalStreamEnded { optionalerrorServe: Option<NativeBootstrapHttpError> },
}
impl fmt::Debug for NativeApplicationError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str(match self {
            Self::Arguments => "Arguments", Self::Runtime(_) => "Runtime",
            Self::Signal(_) => "Signal", Self::Listener(_) => "Listener",
            Self::UnexpectedListener => "UnexpectedListener", Self::Bootstrap(_) => "Bootstrap",
            Self::Output(_) => "Output", Self::Serve(_) => "Serve",
            Self::FreshHostRoot { .. } => "FreshHostRoot", Self::FreshHost(_) => "FreshHost",
            Self::FreshHostSignalStreamEnded { .. } => "FreshHostSignalStreamEnded",
            Self::SignalStreamEnded { .. } => "SignalStreamEnded",
        })
    }
}
impl NativeApplicationError {
    pub fn fiReadExitCode(&self) -> i32 {
        if matches!(self, Self::Arguments) { 64 } else { 74 }
    }
}

/// Owns the retained socket and the same production issuer used by its router.
pub struct NativeBootstrapApplication {
    recordListener: TcpListener,
    recordEngine: Arc<BrowserBootstrapEngine>,
    recordPolicy: JournalIntegerDigitPolicy,
    iPort: u16,
}
impl NativeBootstrapApplication {
    pub async fn frecordBind(iRequestedPort: u16, recordPolicy: JournalIntegerDigitPolicy)
        -> Result<Self, NativeApplicationError>
    {
        let recordListener = TcpListener::bind(("127.0.0.1", iRequestedPort)).await
            .map_err(NativeApplicationError::Listener)?;
        let recordAddress = recordListener.local_addr().map_err(NativeApplicationError::Listener)?;
        if recordAddress.ip() != std::net::IpAddr::V4(std::net::Ipv4Addr::LOCALHOST) || recordAddress.port() == 0 {
            return Err(NativeApplicationError::UnexpectedListener);
        }
        Ok(Self { recordListener, recordEngine: Arc::new(BrowserBootstrapEngine::frecordCreate()),
            recordPolicy, iPort: recordAddress.port() })
    }

    pub fn fsDescribeBaseUrl(&self) -> String {
        format!("http://127.0.0.1:{}", self.iPort)
    }

    /// Suppression precedes production issuance, including entropy and capacity use.
    pub fn foptionalsIssueBrowserCapability(&self, bSuppressBrowser: bool)
        -> Result<Option<BootstrapLaunchCapability>, NativeApplicationError>
    {
        if bSuppressBrowser { return Ok(None); }
        self.recordEngine.foptionalsMintBootstrapCapability(false).map_err(NativeApplicationError::Bootstrap)
    }

    pub async fn fnServe(self, recordShutdown: Receiver<()>) -> Result<(), NativeBootstrapHttpError> {
        fnServeBootstrapHttp(self.recordListener, self.recordEngine, self.iPort,
            self.recordPolicy, recordShutdown).await
    }
}

fn ftReadHeadlessArguments(saArguments: &[OsString])
    -> Result<(u16, JournalIntegerDigitPolicy), NativeApplicationError>
{
    if saArguments.len() != 6 || saArguments[0] != "bootstrap-server"
        || saArguments[1] != "--port" || saArguments[3] != "--integer-digit-limit"
        || saArguments[5] != "--no-browser"
    { return Err(NativeApplicationError::Arguments); }
    let sPort = saArguments[2].to_str().ok_or(NativeApplicationError::Arguments)?;
    let sDigits = saArguments[4].to_str().ok_or(NativeApplicationError::Arguments)?;
    if sPort.is_empty() || sPort.len() > 5 || !sPort.bytes().all(|iByte| iByte.is_ascii_digit())
        || sDigits.is_empty() || sDigits.len() > 10 || !sDigits.bytes().all(|iByte| iByte.is_ascii_digit())
    { return Err(NativeApplicationError::Arguments); }
    let iPort = sPort.parse::<u16>().map_err(|_| NativeApplicationError::Arguments)?;
    let iDigits = sDigits.parse::<usize>().map_err(|_| NativeApplicationError::Arguments)?;
    let recordPolicy = JournalIntegerDigitPolicy::frecordCreate(iDigits)
        .map_err(|_| NativeApplicationError::Arguments)?;
    Ok((iPort, recordPolicy))
}

async fn fnRunHeadlessBootstrap(iPort: u16, recordPolicy: JournalIntegerDigitPolicy,
    optionalrecordSelection: Option<FreshHostRootSelection>) -> Result<(), NativeApplicationError>
{
    let mut recordInterrupt = signal(SignalKind::interrupt()).map_err(NativeApplicationError::Signal)?;
    let mut recordTerminate = signal(SignalKind::terminate()).map_err(NativeApplicationError::Signal)?;
    let mut recordHangup = signal(SignalKind::hangup()).map_err(NativeApplicationError::Signal)?;
    let recordApplication = NativeBootstrapApplication::frecordBind(iPort, recordPolicy).await?;
    let _ = recordApplication.foptionalsIssueBrowserCapability(true)?;
    let recordService = match optionalrecordSelection {
        Some(recordSelection) => NativeCandidateService::FreshHost(recordSelection.frecordPrepareBeforeStartup(recordApplication).await?),
        None => NativeCandidateService::Bootstrap(recordApplication),
    };
    let bFreshHost = matches!(&recordService, NativeCandidateService::FreshHost(_));
    if let Err(errorOutput) = writeln!(io::stdout(), "Starting native bootstrap candidate at {}", recordService.fsDescribeBaseUrl())
        .and_then(|_| io::stdout().flush())
    {
        return Err(match recordService {
            NativeCandidateService::Bootstrap(_) => NativeApplicationError::Output(errorOutput),
            NativeCandidateService::FreshHost(recordPrepared) => NativeApplicationError::FreshHost(NativeFreshStartupFailure {
                optionalrecordApplication: Some(recordPrepared.recordApplication), optionalrecordCustody: Some(recordPrepared.recordCustody),
                optionalrecordSelection: recordPrepared.optionalrecordSelection, optionalerrorPreparation: None,
                optionalerrorOutput: Some(errorOutput), optionalerrorServe: None }),
        });
    }
    let (recordStop, recordShutdown) = oneshot::channel();
    let futureServe = recordService.fnServe(recordShutdown);
    tokio::pin!(futureServe);
    let optionaltSignal = tokio::select! {
        resultServe = &mut futureServe => return resultServe,
        optionaltSignal = recordInterrupt.recv() => optionaltSignal,
        optionaltSignal = recordTerminate.recv() => optionaltSignal,
        optionaltSignal = recordHangup.recv() => optionaltSignal,
    };
    let _ = recordStop.send(());
    let resultServe = futureServe.await;
    if optionaltSignal.is_none() {
        return Err(match resultServe {
            Err(NativeApplicationError::Serve(errorServe)) => NativeApplicationError::SignalStreamEnded {
                optionalerrorServe: Some(errorServe) },
            Err(NativeApplicationError::FreshHost(errorServe)) => NativeApplicationError::FreshHostSignalStreamEnded {
                optionalerrorServe: Some(errorServe) },
            Err(errorServe) => errorServe,
            Ok(()) if bFreshHost => NativeApplicationError::FreshHostSignalStreamEnded { optionalerrorServe: None },
            Ok(()) => NativeApplicationError::SignalStreamEnded { optionalerrorServe: None },
        });
    }
    resultServe
}

/// Opt-in subset only; public aliases and production launch policy are unchanged.
pub fn fnRunHeadlessBootstrapCandidate(saArguments: &[OsString]) -> Result<(), NativeApplicationError> {
    let (iPort, recordPolicy, optionaltSelected) = ftReadCandidateArguments(saArguments)?;
    let optionalrecordSelection = optionaltSelected.map(|(sName, pathControl, pathProject)|
        FreshHostRootSelection::frecordCapture(sName, pathControl, pathProject)).transpose()?;
    let recordRuntime = tokio::runtime::Builder::new_current_thread().enable_all().build()
        .map_err(NativeApplicationError::Runtime)?;
    recordRuntime.block_on(fnRunHeadlessBootstrap(iPort, recordPolicy, optionalrecordSelection))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::ffi::OsStringExt;
    use std::time::Duration;
    use tokio::io::{AsyncReadExt, AsyncWriteExt};
    use tokio::net::TcpStream;

    pub(super) async fn fbaPostCapability(iPort: u16, sHost: &str, sCapability: &str) -> io::Result<Vec<u8>> {
        let mut recordSocket = TcpStream::connect(("127.0.0.1", iPort)).await?;
        let baBody = serde_json::to_vec(&serde_json::json!({"sCapability":sCapability})).map_err(io::Error::other)?;
        let sHeaders = format!("POST /api/bootstrap HTTP/1.1\r\nHost: {sHost}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n", baBody.len());
        recordSocket.write_all(sHeaders.as_bytes()).await?;
        recordSocket.write_all(&baBody).await?;
        let mut baReply = Vec::new();
        recordSocket.take(65537).read_to_end(&mut baReply).await?;
        if baReply.len() > 65536 { return Err(io::Error::other("HTTP test reply exceeded capture bound")); }
        Ok(baReply)
    }

    #[test]
    fn fnRequireExplicitHeadlessArgumentsBeforeRuntimeOrSocket() {
        for (sPort, sDigits, iExpectedPort, iExpectedDigits) in [
            ("0", "0", 0, 0), ("1", "640", 1, 640),
            ("65535", "4300", 65535, 4300), ("00000", "2147483647", 0, 2147483647),
        ] {
            let saArguments: Vec<OsString> = ["bootstrap-server", "--port", sPort,
                "--integer-digit-limit", sDigits, "--no-browser"].iter().map(OsString::from).collect();
            let (iPort, recordPolicy) = ftReadHeadlessArguments(&saArguments).unwrap();
            assert_eq!((iPort, recordPolicy.fiReadMaximumDigits()), (iExpectedPort, iExpectedDigits));
        }
        for saArguments in [
            vec![], vec!["bootstrap-server"], vec!["bootstrap-server", "--port", "0", "--no-browser"],
            vec!["bootstrap-server", "--port", "", "--integer-digit-limit", "0", "--no-browser"],
            vec!["bootstrap-server", "--port", "-1", "--integer-digit-limit", "0", "--no-browser"],
            vec!["bootstrap-server", "--port", "+1", "--integer-digit-limit", "0", "--no-browser"],
            vec!["bootstrap-server", "--port", "65536", "--integer-digit-limit", "0", "--no-browser"],
            vec!["bootstrap-server", "--port", "000000", "--integer-digit-limit", "0", "--no-browser"],
            vec!["bootstrap-server", "--port", "١", "--integer-digit-limit", "0", "--no-browser"],
            vec!["bootstrap-server", "--port", "0", "--integer-digit-limit", "639", "--no-browser"],
            vec!["bootstrap-server", "--port", "0", "--integer-digit-limit", "2147483648", "--no-browser"],
            vec!["bootstrap-server", "--port", "0", "--integer-digit-limit", "+640", "--no-browser"],
            vec!["bootstrap-server", "--port", "0", "--integer-digit-limit", "٦٤٠", "--no-browser"],
            vec!["bootstrap-server", "--port", "0", "--integer-digit-limit", "0"],
            vec!["bootstrap-server", "--port", "0", "--integer-digit-limit", "0", "--browser"],
            vec!["bootstrap-server", "--port", "0", "--integer-digit-limit", "0", "--no-browser", "extra"],
        ] {
            let saArguments: Vec<OsString> = saArguments.into_iter().map(OsString::from).collect();
            assert!(matches!(ftReadHeadlessArguments(&saArguments), Err(NativeApplicationError::Arguments)));
        }
        let mut saArguments: Vec<OsString> = ["bootstrap-server", "--port", "0", "--integer-digit-limit", "0", "--no-browser"].iter().map(OsString::from).collect();
        saArguments[2] = OsString::from_vec(vec![255]);
        assert!(matches!(ftReadHeadlessArguments(&saArguments), Err(NativeApplicationError::Arguments)));
    }

    #[tokio::test]
    async fn fnSuppressBeforeIssuanceWithoutSpendingArmedCapacity() {
        let recordApplication = NativeBootstrapApplication::frecordBind(0,
            JournalIntegerDigitPolicy::frecordCreate(0).unwrap()).await.unwrap();
        for _ in 0..65 { assert!(recordApplication.foptionalsIssueBrowserCapability(true).unwrap().is_none()); }
        assert!(recordApplication.foptionalsIssueBrowserCapability(false).unwrap().is_some());
        recordApplication.recordEngine.fnClose().unwrap();
    }

    #[tokio::test]
    async fn fnRedeemProductionIssuanceOverTheSameRealListenerAndClose() {
        let recordApplication = NativeBootstrapApplication::frecordBind(0,
            JournalIntegerDigitPolicy::frecordCreate(4300).unwrap()).await.unwrap();
        let iPort = recordApplication.iPort;
        let recordEngine = Arc::clone(&recordApplication.recordEngine);
        let sCapability = recordApplication.foptionalsIssueBrowserCapability(false).unwrap().unwrap();
        let sOtherCapability = recordApplication.foptionalsIssueBrowserCapability(false).unwrap().unwrap();
        let recordOtherApplication = NativeBootstrapApplication::frecordBind(0,
            JournalIntegerDigitPolicy::frecordCreate(0).unwrap()).await.unwrap();
        let sForeignCapability = recordOtherApplication.foptionalsIssueBrowserCapability(false).unwrap().unwrap();
        recordOtherApplication.recordEngine.fnClose().unwrap();
        let resultOverlap = NativeBootstrapApplication::frecordBind(iPort,
            JournalIntegerDigitPolicy::frecordCreate(0).unwrap()).await;
        let (recordStop, recordShutdown) = oneshot::channel();
        let taskServer = tokio::spawn(recordApplication.fnServe(recordShutdown));
        let resultWrongHost = tokio::time::timeout(Duration::from_secs(10), fbaPostCapability(iPort,
            "outside.invalid", sCapability.fsBorrowCapability())).await;
        let sHost = format!("127.0.0.1:{iPort}");
        let resultForeign = tokio::time::timeout(Duration::from_secs(10), fbaPostCapability(iPort,
            &sHost, sForeignCapability.fsBorrowCapability())).await;
        let resultFirst = tokio::time::timeout(Duration::from_secs(10), fbaPostCapability(iPort,
            &sHost, sCapability.fsBorrowCapability())).await;
        let resultReplay = tokio::time::timeout(Duration::from_secs(10), fbaPostCapability(iPort,
            &sHost, sCapability.fsBorrowCapability())).await;
        let resultOther = tokio::time::timeout(Duration::from_secs(10), fbaPostCapability(iPort,
            &sHost, sOtherCapability.fsBorrowCapability())).await;
        let resultStop = recordStop.send(());
        let resultServer = tokio::time::timeout(Duration::from_secs(10), taskServer).await;
        assert!(resultStop.is_ok() && matches!(resultServer, Ok(Ok(Ok(())))), "server shutdown did not settle");
        assert!(matches!(resultOverlap, Err(NativeApplicationError::Listener(_))));
        assert!(resultWrongHost.unwrap().unwrap().starts_with(b"HTTP/1.1 400 "));
        assert!(resultForeign.unwrap().unwrap().starts_with(b"HTTP/1.1 401 "));
        let baFirst = resultFirst.unwrap().unwrap();
        let baReplay = resultReplay.unwrap().unwrap();
        let baOther = resultOther.unwrap().unwrap();
        assert!(baFirst.starts_with(b"HTTP/1.1 200 ") && baOther.starts_with(b"HTTP/1.1 200 "));
        let iBody = baFirst.windows(4).position(|baPart| baPart == b"\r\n\r\n").unwrap() + 4;
        let iReplayBody = baReplay.windows(4).position(|baPart| baPart == b"\r\n\r\n").unwrap() + 4;
        let iOtherBody = baOther.windows(4).position(|baPart| baPart == b"\r\n\r\n").unwrap() + 4;
        let jsonFirst: serde_json::Value = serde_json::from_slice(&baFirst[iBody..]).unwrap();
        let jsonOther: serde_json::Value = serde_json::from_slice(&baOther[iOtherBody..]).unwrap();
        assert_eq!(&baFirst[iBody..], &baReplay[iReplayBody..]);
        assert_ne!(jsonFirst["sSessionId"], jsonOther["sSessionId"]);
        assert_ne!(jsonFirst["sCredential"], jsonOther["sCredential"]);
        assert_ne!(jsonFirst["sSessionId"], jsonFirst["sCredential"]);
        assert_ne!(jsonFirst["sCredential"].as_str().unwrap(), sCapability.fsBorrowCapability());
        assert!(matches!(recordEngine.foptionalsMintBootstrapCapability(false), Err(BrowserBootstrapError::Closed)));
        assert!(!recordEngine.fbValidateCredential(jsonFirst["sCredential"].as_str().unwrap()).unwrap());
    }
    fn frecordPrepareStartupFixture(recordApplication: NativeBootstrapApplication, pathControl: &std::path::Path)
        -> Result<NativeFreshStartupApplication, NativeFreshStartupFailure>
    {
        use crate::journalDiskCapture::ConfiguredJournalRoot;
        use vaibify_domain::resourceIdentity::{ResourceName, ResourceId};
        recordApplication.frecordPrepareFreshHostResource(ResourceName::fsCreate("Fresh Name".into()),
            ResourceId::fidentityCreateId("different-resource-id".into()),
            ConfiguredJournalRoot::frecordCreate("different-resource-id".into(), pathControl.into()).unwrap(),
            ConfiguredJournalRoot::frecordCreate("different-resource-id".into(), pathControl.join("project")).unwrap(),
            ConfiguredJournalRoot::frecordCreate("different-resource-id".into(), pathControl.join("journal")).unwrap(),
            ConfiguredJournalRoot::frecordCreate("different-resource-id".into(), pathControl.join("locks")).unwrap(), None)
    }

    #[tokio::test]
    async fn fnKeepPhysicalCustodyAcrossTheSameRealBootstrapListenerAndCheckedShutdown() {
        let pathControl = crate::resourceAcquisition::fpathCreateFreshStartupFixture();
        let recordApplication = NativeBootstrapApplication::frecordBind(0,
            JournalIntegerDigitPolicy::frecordCreate(0).unwrap()).await.unwrap();
        let iPort = recordApplication.iPort;
        let recordEngine = Arc::clone(&recordApplication.recordEngine);
        let sCapability = recordApplication.foptionalsIssueBrowserCapability(false).unwrap().unwrap();
        let recordPrepared = frecordPrepareStartupFixture(recordApplication, &pathControl).unwrap();
        let (recordStop, recordShutdown) = oneshot::channel();
        let taskServer = tokio::spawn(recordPrepared.fnServe(recordShutdown));
        let baReply = tokio::time::timeout(Duration::from_secs(10), fbaPostCapability(iPort,
            &format!("127.0.0.1:{iPort}"), sCapability.fsBorrowCapability())).await.unwrap().unwrap();
        recordStop.send(()).unwrap();
        let resultServer = tokio::time::timeout(Duration::from_secs(10), taskServer).await;
        assert!(matches!(resultServer, Ok(Ok(Ok(())))), "same router and directory closure must settle");
        assert!(baReply.starts_with(b"HTTP/1.1 200 "));
        assert!(matches!(recordEngine.foptionalsMintBootstrapCapability(false), Err(BrowserBootstrapError::Closed)));
        assert!(!pathControl.join("locks/Fresh Name.lock").exists(), "bootstrap success must not create ownership");
        assert_eq!(std::fs::read(pathControl.join("registry.json")).unwrap(), b"{\"listProjects\":[]}");
        std::fs::remove_dir_all(pathControl).unwrap();
    }

    #[tokio::test]
    async fn fnReturnTheUnservedApplicationAndPhysicalCustodyWhenCanonicalStateChanges() {
        use std::os::unix::fs::PermissionsExt;
        let pathControl = crate::resourceAcquisition::fpathCreateFreshStartupFixture();
        let recordApplication = NativeBootstrapApplication::frecordBind(0,
            JournalIntegerDigitPolicy::frecordCreate(0).unwrap()).await.unwrap();
        let iPort = recordApplication.iPort;
        let recordPrepared = frecordPrepareStartupFixture(recordApplication, &pathControl).unwrap();
        std::fs::write(pathControl.join("locks/Fresh Name.lock"), b"another holder").unwrap();
        std::fs::set_permissions(pathControl.join("locks/Fresh Name.lock"),
            std::fs::Permissions::from_mode(0o600)).unwrap();
        let (recordStop, recordShutdown) = oneshot::channel();
        let errorPreparation = recordPrepared.fnServe(recordShutdown).await.unwrap_err();
        let (optionalrecordApplication, optionalrecordCustody, optionalerrorPreparation, optionalerrorServe)
            = errorPreparation.ftRecover();
        assert!(optionalerrorPreparation.is_some() && optionalerrorServe.is_none());
        let recordApplication = optionalrecordApplication.unwrap();
        assert_eq!(recordApplication.iPort, iPort);
        let mut recordCustody = optionalrecordCustody.unwrap();
        recordCustody.fnClose().unwrap();
        recordApplication.recordEngine.fnClose().unwrap();
        drop(recordStop);
        drop(recordApplication);
        std::fs::remove_dir_all(pathControl).unwrap();
    }

}

/// Owns actual startup directory custody across the same listener/router lifetime.
/// This has no journal lease, canonical holder or resource-admission constructor.
pub(crate) struct NativeFreshStartupApplication {
    recordApplication: NativeBootstrapApplication,
    recordCustody: crate::resourceAcquisition::FreshStartupRootCustody,
    optionalrecordSelection: Option<FreshHostRootSelection>,
    optionalrecordCoordinatorDeadline: Option<Instant>,
}

#[must_use]
pub(crate) struct NativeFreshStartupObservation {
    optionalrecordApplication: Option<NativeBootstrapApplication>,
    recordCustody: FreshStartupRootCustody,
    optionalrecordSelection: Option<FreshHostRootSelection>,
    recordProfile: JournalJsonDiagnosticProfile,
    recordDeadline: Instant,
    optionalresultObservation: Option<Result<JournalDiskSnapshot, ResourceAcquisitionError>>,
    bHeldServeRequested: bool,
    optionalresultHeldServe: Option<Result<(), NativeFreshHeldServeError>>,
}

/// This can only be formed by the completed observation after its borrowed checks.
pub(crate) struct NativeFreshHandoff {
    recordAdmission: ParentJournalAdmission,
    recordCustody: Box<FreshStartupRootCustody>,
    recordSelection: Box<FreshHostRootSelection>,
    recordApplication: NativeBootstrapApplication,
    recordInitial: JournalDiskSnapshot,
    recordProfile: JournalJsonDiagnosticProfile,
    recordDeadline: Instant,
}

impl NativeFreshHandoff {
    pub(crate) fn frecordBorrowAdmission(&self) -> &ParentJournalAdmission {
        &self.recordAdmission
    }

    pub(crate) fn fnRevalidateHeldCustody(&self) -> Result<(), ResourceAcquisitionError> {
        self.recordSelection.fnRevalidateHeldCustody(&self.recordCustody)
    }

    pub(crate) fn ftIntoParts(self) -> (ParentJournalAdmission, Box<FreshStartupRootCustody>,
        Box<FreshHostRootSelection>, NativeBootstrapApplication, JournalDiskSnapshot, JournalJsonDiagnosticProfile)
    {
        (self.recordAdmission, self.recordCustody, self.recordSelection, self.recordApplication,
            self.recordInitial, self.recordProfile)
    }

    fn ftRecover(self) -> (Arc<Mutex<NativeFreshStartupObservation>>, ParentJournalAdmission) {
        let recordObservation = NativeFreshStartupObservation {
            optionalrecordApplication: Some(self.recordApplication), recordCustody: *self.recordCustody,
            optionalrecordSelection: Some(*self.recordSelection), recordProfile: self.recordProfile,
            recordDeadline: self.recordDeadline, optionalresultObservation: Some(Ok(self.recordInitial)),
            bHeldServeRequested: false, optionalresultHeldServe: None,
        };
        (Arc::new(Mutex::new(recordObservation)), self.recordAdmission)
    }
}

#[derive(Debug)]
pub(crate) enum NativeFreshHeldServeError {
    ObservationUnavailable,
    ParentAdmission(JournalResourceError),
    InitialObservationFailed,
    InitialJournal(JournalResourceRefusal),
    Recheck(ResourceAcquisitionError),
    RecheckedJournal(JournalResourceError),
    Serve(NativeBootstrapHttpError),
    Worker(tokio::task::JoinError),
}

impl NativeFreshStartupObservation {
    /// Recover the real custody and completed outcome. A busy handle is returned intact.
    pub(crate) fn ftRecover(lockObservation: Arc<Mutex<Self>>) -> Result<(
        FreshStartupRootCustody, Result<JournalDiskSnapshot, ResourceAcquisitionError>,
    ), Arc<Mutex<Self>>> {
        let recordObservation = Arc::try_unwrap(lockObservation)?.into_inner();
        if recordObservation.bHeldServeRequested {
            return Err(Arc::new(Mutex::new(recordObservation)));
        }
        let recordCustody = recordObservation.recordCustody;
        let resultObservation = recordObservation.optionalresultObservation.unwrap_or_else(|| Err(
            crate::resourceAcquisition::ResourceAcquisitionError::ferrorKeepFreshStartupWorkerFailure(
                recordCustody.fpathBorrowControlRoot(), io::Error::other("fresh canonical observation worker did not complete"))
        ));
        Ok((recordCustody, resultObservation))
    }

    /// Start the retained listener once after its observation, keeping the flock through shutdown.
    pub(crate) fn foptionalrecordStartHeldBootstrap(
        lockObservation: &Arc<Mutex<Self>>, recordShutdown: Receiver<()>,
    ) -> Option<Receiver<()>> {
        let mut lockWorker = Arc::clone(lockObservation).try_lock_owned().ok()?;
        if lockWorker.bHeldServeRequested || lockWorker.optionalresultObservation.is_none() {
            return None;
        }
        lockWorker.bHeldServeRequested = true;
        let taskServe = tokio::spawn(async move {
            let (mut lockWorker, resultCheck) = tokio::task::spawn_blocking(move || {
                let resultCheck = lockWorker.fnRequireFreshClearJournal();
                (lockWorker, resultCheck)
            }).await?;
            let resultServe = match resultCheck {
                Ok(()) => lockWorker.optionalrecordApplication.take().expect("ready bootstrap retains its listener")
                    .fnServe(recordShutdown).await.map_err(NativeFreshHeldServeError::Serve),
                Err(errorCheck) => Err(errorCheck),
            };
            lockWorker.optionalresultHeldServe = Some(resultServe);
            Ok::<(), tokio::task::JoinError>(())
        });
        let (recordFinished, recordWaitFinished) = oneshot::channel();
        let lockReporter = Arc::clone(lockObservation);
        tokio::spawn(async move {
            if let Ok(Err(errorWorker)) | Err(errorWorker) = taskServe.await {
                lockReporter.lock().await.optionalresultHeldServe = Some(Err(NativeFreshHeldServeError::Worker(errorWorker)));
            }
            drop(lockReporter);
            let _ = recordFinished.send(());
        });
        Some(recordWaitFinished)
    }

    pub(crate) fn ftRecoverHeldBootstrap(lockObservation: Arc<Mutex<Self>>) -> Result<(
        FreshStartupRootCustody,
        Option<Result<JournalDiskSnapshot, ResourceAcquisitionError>>,
        Option<Result<(), NativeFreshHeldServeError>>,
    ), Arc<Mutex<Self>>> {
        let recordObservation = Arc::try_unwrap(lockObservation)?.into_inner();
        Ok((recordObservation.recordCustody, recordObservation.optionalresultObservation,
            recordObservation.optionalresultHeldServe))
    }

    /// Match a completed unserved observation to an independently issued admission.
    /// The result conveys no lease and leaves both the observation and admission intact.
    pub(crate) fn fnRequireFreshParentAdmission(
        &self, recordAdmission: &ParentJournalAdmission,
    ) -> Result<(), NativeFreshHeldServeError> {
        if self.bHeldServeRequested || self.optionalrecordApplication.is_none() {
            return Err(NativeFreshHeldServeError::ObservationUnavailable);
        }
        self.fnRequireFreshClearJournal()?;
        recordAdmission.fnRequireFreshBinding(&self.recordCustody)
            .map_err(NativeFreshHeldServeError::ParentAdmission)
    }

    /// Consume an unserved observation without replacing its canonical exclusion or application.
    pub(crate) fn ftHandoffFreshParentAdmission(
        lockObservation: Arc<Mutex<Self>>, recordAdmission: ParentJournalAdmission,
    ) -> Result<(JournalResourceLease, NativeBootstrapApplication, JournalDiskSnapshot, JournalJsonDiagnosticProfile),
        (Arc<Mutex<Self>>, ParentJournalAdmission, NativeFreshHeldServeError)>
    {
        let recordHandoff = Self::frecordCheckFreshHandoff(lockObservation, recordAdmission)?;
        JournalResourceLease::ftAdoptFreshExclusion(recordHandoff).map_err(|(recordHandoff, errorAdmission)| {
            let (lockObservation, recordAdmission) = recordHandoff.ftRecover();
            (lockObservation, recordAdmission, NativeFreshHeldServeError::ParentAdmission(errorAdmission))
        })
    }

    fn frecordCheckFreshHandoff(
        lockObservation: Arc<Mutex<Self>>, recordAdmission: ParentJournalAdmission,
    ) -> Result<NativeFreshHandoff, (Arc<Mutex<Self>>, ParentJournalAdmission, NativeFreshHeldServeError)>
    {
        let mut recordObservation = match Arc::try_unwrap(lockObservation) {
            Ok(lockOwned) => lockOwned.into_inner(),
            Err(lockShared) => return Err((lockShared, recordAdmission, NativeFreshHeldServeError::ObservationUnavailable)),
        };
        if let Err(errorAdmission) = recordObservation.fnRequireFreshParentAdmission(&recordAdmission) {
            return Err((Arc::new(Mutex::new(recordObservation)), recordAdmission, errorAdmission));
        }
        let recordApplication = recordObservation.optionalrecordApplication.take().expect("checked unserved application");
        let recordSelection = recordObservation.optionalrecordSelection.take().expect("checked original selection");
        let recordInitial = recordObservation.optionalresultObservation.take().expect("checked initial observation")
            .expect("checked initial journal");
        Ok(NativeFreshHandoff { recordAdmission, recordCustody: Box::new(recordObservation.recordCustody),
            recordSelection: Box::new(recordSelection), recordApplication, recordInitial, recordProfile: recordObservation.recordProfile,
            recordDeadline: recordObservation.recordDeadline })
    }

    fn fnRequireFreshClearJournal(&self) -> Result<(), NativeFreshHeldServeError> {
        let Some(Ok(recordInitial)) = &self.optionalresultObservation
        else { return Err(NativeFreshHeldServeError::InitialObservationFailed); };
        if let Some(errorRefusal) = foptionalerrorReadInitialJournalRefusal(recordInitial) {
            return Err(NativeFreshHeldServeError::InitialJournal(errorRefusal));
        }
        let recordReread = self.frecordReadSelectedFreshJournal().map_err(NativeFreshHeldServeError::Recheck)?;
        fnRequireInitialJournalSnapshotClear(recordReread).map_err(NativeFreshHeldServeError::RecheckedJournal)
    }

    fn frecordReadSelectedFreshJournal(&self) -> Result<JournalDiskSnapshot, ResourceAcquisitionError> {
        let recordSelection = self.optionalrecordSelection.as_ref().ok_or_else(||
            ResourceAcquisitionError::ferrorKeepFreshStartupWorkerFailure(
                self.recordCustody.fpathBorrowControlRoot(),
                io::Error::new(io::ErrorKind::InvalidInput, "fresh canonical observation requires original selected paths")))?;
        let recordApplication = self.optionalrecordApplication.as_ref().expect("unserved bootstrap retains its listener");
        self.recordCustody.fnRequireSelectedRootAssociations(&recordSelection.listRoots)?;
        let recordSnapshot = self.recordCustody.frecordReadFreshPriorJournalForSelection(
            recordApplication.recordPolicy, self.recordProfile, Some(self.recordDeadline), &recordSelection.listRoots)?;
        self.recordCustody.fnRequireSelectedRootAssociations(&recordSelection.listRoots)?;
        Ok(recordSnapshot)
    }

    fn frecordObserveFreshCanonicalJournal(&mut self) -> Result<JournalDiskSnapshot, ResourceAcquisitionError> {
        let recordSelection = self.optionalrecordSelection.as_ref().ok_or_else(||
            ResourceAcquisitionError::ferrorKeepFreshStartupWorkerFailure(
                self.recordCustody.fpathBorrowControlRoot(),
                io::Error::new(io::ErrorKind::InvalidInput, "fresh canonical observation requires original selected paths")))?;
        let iPort = self.optionalrecordApplication.as_ref().expect("unserved bootstrap retains its listener").iPort;
        self.recordCustody.fnRequireSelectedRootAssociations(&recordSelection.listRoots)?;
        self.recordCustody.fnAcquireFreshCanonicalExclusionForSelection(
            iPort, Some(self.recordDeadline), &recordSelection.listRoots)?;
        self.frecordReadSelectedFreshJournal()
    }
}

pub struct NativeFreshStartupFailure {
    optionalrecordApplication: Option<NativeBootstrapApplication>,
    optionalrecordCustody: Option<crate::resourceAcquisition::FreshStartupRootCustody>,
    optionalerrorPreparation: Option<crate::resourceAcquisition::ResourceAcquisitionError>,
    optionalrecordSelection: Option<FreshHostRootSelection>,
    optionalerrorServe: Option<NativeBootstrapHttpError>,
    optionalerrorOutput: Option<io::Error>,
}

impl fmt::Debug for NativeFreshStartupFailure {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.debug_struct("NativeFreshStartupFailure")
            .field("bUnservedApplicationRetained", &self.optionalrecordApplication.is_some())
            .field("bDirectoryCustodyRetained", &self.optionalrecordCustody.is_some())
            .field("bSelectedRootSpellingsRetained", &self.optionalrecordSelection.is_some())
            .field("optionalerrorPreparation", &self.optionalerrorPreparation)
            .field("optionalerrorOutput", &self.optionalerrorOutput)
            .field("optionalerrorServe", &self.optionalerrorServe).finish()
    }
}

impl NativeFreshStartupFailure {
    pub(crate) fn ftRecover(self) -> (Option<NativeBootstrapApplication>,
        Option<crate::resourceAcquisition::FreshStartupRootCustody>,
        Option<crate::resourceAcquisition::ResourceAcquisitionError>, Option<NativeBootstrapHttpError>)
    {
        (self.optionalrecordApplication, self.optionalrecordCustody,
            self.optionalerrorPreparation, self.optionalerrorServe)
    }
}

impl NativeBootstrapApplication {
    /// Inputs come from the app's explicit process selector or its admitted fixtures, never an HTTP setter.
    pub(crate) fn frecordPrepareFreshHostResource(self,
        sResourceName: vaibify_domain::resourceIdentity::ResourceName,
        identityResource: vaibify_domain::resourceIdentity::ResourceId,
        recordControl: crate::journalDiskCapture::ConfiguredJournalRoot,
        recordProject: crate::journalDiskCapture::ConfiguredJournalRoot,
        recordJournal: crate::journalDiskCapture::ConfiguredJournalRoot,
        recordLocks: crate::journalDiskCapture::ConfiguredJournalRoot,
        optionalrecordCoordinatorDeadline: Option<Instant>,
    ) -> Result<NativeFreshStartupApplication, NativeFreshStartupFailure> {
        match crate::resourceAcquisition::FreshStartupRootCustody::frecordCaptureWithCoordinatorDeadline(
            sResourceName, identityResource, recordControl, recordProject, recordJournal, recordLocks,
            optionalrecordCoordinatorDeadline)
        {
            Ok(recordCustody) => Ok(NativeFreshStartupApplication { recordApplication: self, recordCustody,
                optionalrecordSelection: None, optionalrecordCoordinatorDeadline }),
            Err(errorPreparation) => Err(NativeFreshStartupFailure {
                optionalrecordApplication: Some(self), optionalrecordCustody: None,
                optionalerrorPreparation: Some(errorPreparation), optionalrecordSelection: None, optionalerrorOutput: None, optionalerrorServe: None }),
        }
    }
}

impl NativeFreshStartupApplication {
    /// Submit a single explicit observation. Readiness leaves custody with the returned handle.
    pub(crate) fn ftStartFreshCanonicalObservation(
        self, recordProfile: JournalJsonDiagnosticProfile, recordCoordinatorDeadline: Instant,
    ) -> (Arc<Mutex<NativeFreshStartupObservation>>, Receiver<()>) {
        let recordDeadline = recordCoordinatorDeadline.min(Instant::now() + Duration::from_secs(1));
        let recordDeadline = self.optionalrecordCoordinatorDeadline.map_or(recordDeadline,
            |recordPrior| recordPrior.min(recordDeadline));
        let lockObservation = Arc::new(Mutex::new(NativeFreshStartupObservation {
            optionalrecordApplication: Some(self.recordApplication),
            recordCustody: self.recordCustody,
            optionalrecordSelection: self.optionalrecordSelection,
            recordProfile, recordDeadline, optionalresultObservation: None,
            bHeldServeRequested: false, optionalresultHeldServe: None,
        }));
        let mut lockWorker = Arc::clone(&lockObservation).try_lock_owned().expect("new observation handle is unlocked");
        let taskWorker = tokio::task::spawn_blocking(move || {
            let resultObservation = lockWorker.frecordObserveFreshCanonicalJournal();
            lockWorker.optionalresultObservation = Some(resultObservation);
        });
        let (recordReady, recordWaitReady) = oneshot::channel();
        let lockReporter = Arc::clone(&lockObservation);
        tokio::spawn(async move {
            if let Err(errorWorker) = taskWorker.await {
                let mut lockResult = lockReporter.lock().await;
                let pathControl = lockResult.recordCustody.fpathBorrowControlRoot();
                let errorObservation = crate::resourceAcquisition::ResourceAcquisitionError::ferrorKeepFreshStartupWorkerFailure(
                    pathControl, io::Error::other(errorWorker));
                lockResult.optionalresultObservation = Some(Err(errorObservation));
            }
            drop(lockReporter);
            let _ = recordReady.send(());
        });
        (lockObservation, recordWaitReady)
    }

    fn fnCheckSelectedRootAssociations(&self) -> Result<(), crate::resourceAcquisition::ResourceAcquisitionError> {
        if let Some(recordSelection) = &self.optionalrecordSelection {
            self.recordCustody.fnRequireSelectedRootAssociations(&recordSelection.listRoots)?;
        }
        Ok(())
    }

    fn frecordRevalidateBeforeServing(self) -> Result<Self, NativeFreshStartupFailure> {
        let resultCheck = self.fnCheckSelectedRootAssociations()
            .and_then(|_| self.recordCustody.fnRevalidateWithCoordinatorDeadline(self.optionalrecordCoordinatorDeadline))
            .and_then(|_| self.fnCheckSelectedRootAssociations());
        if let Err(errorPreparation) = resultCheck {
            return Err(NativeFreshStartupFailure { optionalrecordApplication: Some(self.recordApplication),
                optionalrecordCustody: Some(self.recordCustody),
                optionalerrorPreparation: Some(errorPreparation), optionalrecordSelection: self.optionalrecordSelection, optionalerrorOutput: None, optionalerrorServe: None });
        }
        Ok(self)
    }

    pub(crate) async fn fnServe(self, recordShutdown: Receiver<()>) -> Result<(), NativeFreshStartupFailure> {
        let pathControl = self.recordCustody.fpathBorrowControlRoot().to_path_buf();
        let mut recordReady = tokio::task::spawn_blocking(move || self.frecordRevalidateBeforeServing()).await
            .map_err(|errorWorker| NativeFreshStartupFailure { optionalrecordApplication: None,
                optionalrecordCustody: None, optionalrecordSelection: None,
                optionalerrorPreparation: Some(crate::resourceAcquisition::ResourceAcquisitionError::ferrorKeepFreshStartupWorkerFailure(
                    &pathControl, io::Error::other(errorWorker))),
                optionalerrorOutput: None, optionalerrorServe: None })??;
        let resultServe = recordReady.recordApplication.fnServe(recordShutdown).await;
        let resultClose = recordReady.recordCustody.fnClose();
        if resultServe.is_err() || resultClose.is_err() {
            return Err(NativeFreshStartupFailure { optionalrecordApplication: None,
                optionalrecordCustody: Some(recordReady.recordCustody),
                optionalerrorPreparation: resultClose.err(), optionalrecordSelection: recordReady.optionalrecordSelection, optionalerrorOutput: None, optionalerrorServe: resultServe.err() });
        }
        Ok(())
    }
}

/// Two concrete lifetimes share the single candidate listener/signal/shutdown path.
enum NativeCandidateService {
    Bootstrap(NativeBootstrapApplication),
    FreshHost(NativeFreshStartupApplication),
}
impl NativeCandidateService {
    fn fsDescribeBaseUrl(&self) -> String {
        match self {
            Self::Bootstrap(recordApplication) => recordApplication.fsDescribeBaseUrl(),
            Self::FreshHost(recordApplication) => recordApplication.recordApplication.fsDescribeBaseUrl(),
        }
    }
    async fn fnServe(self, recordShutdown: Receiver<()>) -> Result<(), NativeApplicationError> {
        match self {
            Self::Bootstrap(recordApplication) => recordApplication.fnServe(recordShutdown).await.map_err(NativeApplicationError::Serve),
            Self::FreshHost(recordApplication) => recordApplication.fnServe(recordShutdown).await.map_err(NativeApplicationError::FreshHost),
        }
    }
}

fn ftReadCandidateArguments(saArguments: &[OsString])
    -> Result<(u16, JournalIntegerDigitPolicy, Option<(String, PathBuf, PathBuf)>), NativeApplicationError>
{
    if saArguments.len() != 6 && saArguments.len() != 12 { return Err(NativeApplicationError::Arguments); }
    let (iPort, recordPolicy) = ftReadHeadlessArguments(&saArguments[..6])?;
    if saArguments.len() == 6 { return Ok((iPort, recordPolicy, None)); }
    if saArguments[6] != "--fresh-host" || saArguments[8] != "--control-directory"
        || saArguments[10] != "--project-directory"
    { return Err(NativeApplicationError::Arguments); }
    let sName = saArguments[7].to_str().ok_or(NativeApplicationError::Arguments)?;
    if !crate::resourceAcquisition::fbIsValidResourceName(sName) { return Err(NativeApplicationError::Arguments); }
    for sArgument in [&saArguments[9], &saArguments[11]] {
        if !Path::new(sArgument).is_absolute() || sArgument.as_os_str().as_bytes().contains(&0) {
            return Err(NativeApplicationError::Arguments);
        }
    }
    Ok((iPort, recordPolicy, Some((sName.to_owned(), PathBuf::from(&saArguments[9]), PathBuf::from(&saArguments[11])))))
}

/// Point-in-time selection only; the existing startup object owns the actual four directory files.
pub(crate) struct FreshHostRootSelection {
    sName: String,
    listRoots: [(PathBuf, PathBuf, (u64, u64)); 4],
}
fn ftResolveSelectedDirectory(pathOriginal: PathBuf) -> Result<(PathBuf, PathBuf, (u64, u64)), NativeApplicationError> {
    let pathPhysical = pathOriginal.canonicalize().map_err(|errorIo| NativeApplicationError::FreshHostRoot {
        pathOriginal: pathOriginal.clone(), optionalpathPhysical: None, errorIo })?;
    let recordMetadata = std::fs::metadata(&pathPhysical).map_err(|errorIo| NativeApplicationError::FreshHostRoot {
        pathOriginal: pathOriginal.clone(), optionalpathPhysical: Some(pathPhysical.clone()), errorIo })?;
    if !recordMetadata.is_dir() {
        return Err(NativeApplicationError::FreshHostRoot { pathOriginal, optionalpathPhysical: Some(pathPhysical),
            errorIo: io::Error::new(io::ErrorKind::InvalidInput, "fresh-host root is not a directory") });
    }
    Ok((pathOriginal, pathPhysical, (recordMetadata.dev(), recordMetadata.ino())))
}
impl FreshHostRootSelection {
    pub(crate) fn fnRevalidateHeldCustody(&self, recordCustody: &FreshStartupRootCustody)
        -> Result<(), ResourceAcquisitionError>
    {
        recordCustody.fnRevalidateHeldFreshSelection(&self.listRoots)
    }

    fn frecordCapture(sName: String, pathControl: PathBuf, pathProject: PathBuf) -> Result<Self, NativeApplicationError> {
        if !crate::resourceAcquisition::fbIsValidResourceName(&sName) { return Err(NativeApplicationError::Arguments); }
        let pathJournal = pathControl.join("journal");
        let pathLocks = pathControl.join("locks");
        for pathRoot in [&pathControl, &pathProject] {
            if !pathRoot.is_absolute() || pathRoot.as_os_str().as_bytes().contains(&0) {
                return Err(NativeApplicationError::Arguments);
            }
        }
        Ok(Self { sName, listRoots: [ftResolveSelectedDirectory(pathControl)?, ftResolveSelectedDirectory(pathProject)?,
            ftResolveSelectedDirectory(pathJournal)?, ftResolveSelectedDirectory(pathLocks)?] })
    }
    fn frecordConfiguredRoot(&self, iIndex: usize) -> Result<crate::journalDiskCapture::ConfiguredJournalRoot, NativeApplicationError> {
        crate::journalDiskCapture::ConfiguredJournalRoot::frecordCreate(self.sName.clone(), self.listRoots[iIndex].1.clone())
            .map_err(|errorPath| NativeApplicationError::FreshHostRoot {
                pathOriginal: self.listRoots[iIndex].0.clone(), optionalpathPhysical: Some(self.listRoots[iIndex].1.clone()),
                errorIo: io::Error::new(io::ErrorKind::InvalidInput, errorPath) })
    }
    async fn frecordPrepareBeforeStartup(self, recordApplication: NativeBootstrapApplication)
        -> Result<NativeFreshStartupApplication, NativeApplicationError>
    {
        let recordDeadline = Instant::now() + Duration::from_secs(1);
        tokio::task::spawn_blocking(move || self.frecordPrepare(recordApplication, Some(recordDeadline))).await
            .map_err(|errorWorker| NativeApplicationError::Runtime(io::Error::other(errorWorker)))?
    }

    fn frecordPrepare(self, recordApplication: NativeBootstrapApplication, optionalrecordDeadline: Option<Instant>)
        -> Result<NativeFreshStartupApplication, NativeApplicationError>
    {
        let resultPrepared = recordApplication.frecordPrepareFreshHostResource(
            vaibify_domain::resourceIdentity::ResourceName::fsCreate(self.sName.clone()),
            vaibify_domain::resourceIdentity::ResourceId::fidentityCreateId(self.sName.clone()),
            self.frecordConfiguredRoot(0)?, self.frecordConfiguredRoot(1)?,
            self.frecordConfiguredRoot(2)?, self.frecordConfiguredRoot(3)?, optionalrecordDeadline);
        let mut recordPrepared = match resultPrepared {
            Ok(recordPrepared) => recordPrepared,
            Err(mut errorPreparation) => {
                errorPreparation.optionalrecordSelection = Some(self);
                return Err(NativeApplicationError::FreshHost(errorPreparation));
            }
        };
        if let Err(errorPreparation) = recordPrepared.recordCustody.fnRequireSelectedRootAssociations(&self.listRoots) {
            return Err(NativeApplicationError::FreshHost(NativeFreshStartupFailure {
                optionalrecordApplication: Some(recordPrepared.recordApplication), optionalrecordCustody: Some(recordPrepared.recordCustody),
                optionalrecordSelection: Some(self), optionalerrorPreparation: Some(errorPreparation), optionalerrorOutput: None, optionalerrorServe: None }));
        }
        recordPrepared.optionalrecordSelection = Some(self);
        Ok(recordPrepared)
    }
}

#[cfg(test)]
mod freshHostEntryTests {
    use super::*;
    use std::fs::{File, OpenOptions};
    use std::os::unix::ffi::OsStringExt;
    use std::os::unix::fs::{symlink, OpenOptionsExt};
    use std::time::Duration;
    use tokio::io::{AsyncReadExt, AsyncWriteExt};
    use tokio::net::TcpStream;

    fn ffileHoldStartupCoordinator(pathControl: &Path) -> File {
        let fileCoordinator = OpenOptions::new().read(true).write(true)
            .open(pathControl.join("registry.lock")).unwrap();
        crate::journalResourceLease::operatingSystem::fnAcquireCanonicalLock(&fileCoordinator).unwrap();
        fileCoordinator
    }

    fn frecordSelectStartupFixture(pathControl: &Path) -> FreshHostRootSelection {
        FreshHostRootSelection::frecordCapture(
            "Fresh Name".into(), pathControl.to_path_buf(), pathControl.join("project")).unwrap()
    }

    async fn flockObserveFreshParentFixture(
        pathControl: &Path, pathProject: &Path, sName: &str, sResourceId: &str, recordProfile: JournalJsonDiagnosticProfile,
    ) -> Arc<Mutex<NativeFreshStartupObservation>> {
        use crate::journalDiskCapture::ConfiguredJournalRoot;
        use vaibify_domain::resourceIdentity::{ResourceId, ResourceName};
        let recordSelection = FreshHostRootSelection::frecordCapture(
            sName.into(), pathControl.to_owned(), pathProject.to_owned()).unwrap();
        let frecordRoot = |iIndex: usize| ConfiguredJournalRoot::frecordCreate(
            sResourceId.into(), recordSelection.listRoots[iIndex].1.clone()).unwrap();
        let recordApplication = NativeBootstrapApplication::frecordBind(
            0, JournalIntegerDigitPolicy::frecordCreate(0).unwrap()).await.unwrap();
        let mut recordPrepared = recordApplication.frecordPrepareFreshHostResource(
            ResourceName::fsCreate(sName.into()), ResourceId::fidentityCreateId(sResourceId.into()),
            frecordRoot(0), frecordRoot(1), frecordRoot(2), frecordRoot(3), None,
        ).unwrap();
        recordPrepared.optionalrecordSelection = Some(recordSelection);
        let (lockObservation, recordWaitReady) = recordPrepared.ftStartFreshCanonicalObservation(
            recordProfile, Instant::now() + Duration::from_secs(1));
        tokio::time::timeout(Duration::from_secs(3), recordWaitReady).await.unwrap().unwrap();
        lockObservation
    }

    async fn frecordRedeemFreshBrowser(iPort: u16, sCapability: &str) -> crate::browserBootstrap::BootstrapIssuedSession {
        let baReply = tokio::time::timeout(Duration::from_secs(3), super::tests::fbaPostCapability(
            iPort, &format!("127.0.0.1:{iPort}"), sCapability)).await.unwrap().unwrap();
        assert!(baReply.starts_with(b"HTTP/1.1 200 "));
        let iBody = baReply.windows(4).position(|baPart| baPart == b"\r\n\r\n").unwrap() + 4;
        let jsonReply: serde_json::Value = serde_json::from_slice(&baReply[iBody..]).ok().expect("bootstrap JSON");
        crate::browserBootstrap::BootstrapIssuedSession {
            sSessionId: jsonReply["sSessionId"].as_str().expect("bootstrap session").into(),
            sCredential: jsonReply["sCredential"].as_str().expect("bootstrap credential").into(),
        }
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnReconnectTheBrowserRedeemedOnTheHandedOffFreshListener() {
        use crate::canonicalJournalOwner::{CanonicalJournalOwner, JournalOwnerError};
        use crate::dockerContainerRead::{ClaimProjectMode, ClaimTargetObservation};
        use crate::journalDiskCapture::{JournalDiskCapture, operatingSystem::fnCloseFile};
        use crate::journalResourceLease::{fixtures::JournalMutationFixture, operatingSystem::fnAcquireCanonicalLock};
        use crate::journalSession::JournalSession;
        use vaibify_domain::resourceIdentity::{BrowserSessionIdentity, ResourceId, ResourceName};
        use vaibify_runtime::ownershipRegistry::{BrowserLane, OwnershipRegistryError, RuntimeOwnershipRegistry};

        let mut recordFixture = JournalMutationFixture::frecordCreateFresh();
        let pathControl = &recordFixture.pathControl;
        let sName = ResourceName::fsCreate("fixture-owner".into());
        let identityResource = ResourceId::fidentityCreateId("fixture-resource-id".into());
        let recordExpectedProfile = JournalJsonDiagnosticProfile::Cpython311To312;
        let lockObservation = flockObserveFreshParentFixture(pathControl, &pathControl.join("project"),
            sName.fsBorrowName(), identityResource.fsBorrowId(), recordExpectedProfile).await;
        let (iPort, recordEngine, recordExpectedPolicy, sCapability, sPeerCapability) = {
            let lockCurrent = lockObservation.lock().await;
            let recordApplication = lockCurrent.optionalrecordApplication.as_ref().unwrap();
            (recordApplication.iPort, Arc::clone(&recordApplication.recordEngine), recordApplication.recordPolicy,
                recordApplication.foptionalsIssueBrowserCapability(false).unwrap().unwrap(),
                recordApplication.foptionalsIssueBrowserCapability(false).unwrap().unwrap())
        };
        let fileContender = File::open(pathControl.join("locks/fixture-owner.lock")).unwrap();
        assert_eq!(fnAcquireCanonicalLock(&fileContender).unwrap_err().kind(), io::ErrorKind::WouldBlock);
        recordFixture.fnBindParentState();
        let Ok((recordLease, recordApplication, recordInitial, recordProfile)) =
            NativeFreshStartupObservation::ftHandoffFreshParentAdmission(lockObservation, recordFixture.frecordIssue())
        else { panic!("fresh exclusion and listener should hand off together"); };
        assert!(matches!(recordInitial, JournalDiskSnapshot::Unclassified(JournalDiskCapture::Absent)));
        assert_eq!(recordProfile, recordExpectedProfile);
        let recordPolicy = recordApplication.recordPolicy;
        assert_eq!(recordPolicy, recordExpectedPolicy);
        assert_eq!(recordApplication.iPort, iPort);
        assert!(Arc::ptr_eq(&recordApplication.recordEngine, &recordEngine));
        assert_eq!(fnAcquireCanonicalLock(&fileContender).unwrap_err().kind(), io::ErrorKind::WouldBlock);

        let (recordStop, recordShutdown) = oneshot::channel();
        let taskServer = tokio::spawn(recordApplication.fnServe(recordShutdown));
        let recordIssued = frecordRedeemFreshBrowser(iPort, sCapability.fsBorrowCapability()).await;
        let recordPeer = frecordRedeemFreshBrowser(iPort, sPeerCapability.fsBorrowCapability()).await;
        let sCredential = recordIssued.fsBorrowCredential();
        let sPeerCredential = recordPeer.fsBorrowCredential();
        let sAuthenticated = recordEngine.foptionalsAuthenticateCredential(sCredential).unwrap().unwrap();
        assert!(sAuthenticated == recordIssued.fsBorrowSessionId() && sCredential != sPeerCredential);
        assert!(recordPeer.fsBorrowSessionId() != sAuthenticated.as_str());
        assert!(recordEngine.foptionalsAuthenticateCredential(sPeerCredential).unwrap().as_deref()
            == Some(recordPeer.fsBorrowSessionId()));
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession(sAuthenticated);

        let recordSession = JournalSession::frecordCreate(recordLease, recordPolicy, recordProfile);
        assert_eq!(recordSession.ftBorrowResourceIdentity(), (&sName, &identityResource));
        assert!(matches!(recordSession.frecordInspect().unwrap(), JournalDiskSnapshot::Unclassified(JournalDiskCapture::Absent)));
        let recordTarget = ClaimTargetObservation::frecordObserve(sName.clone(), ClaimProjectMode::Host).await.unwrap();
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let (recordOwner, identityLease) = CanonicalJournalOwner::ftAdoptAuthenticatedHostClaim(
            recordSession, &mut dictRegistry, &identityBrowser, &recordTarget, &recordEngine, sCredential,
        ).unwrap();
        let recordExpected = recordOwner.frecordBorrowOwnership().clone();
        let (recordConnection, _) = recordEngine.ftOpenBrowserConnection(&mut dictRegistry, &recordExpected,
            sCredential, &identityLease, BrowserLane::Pipeline, false).unwrap();
        assert!(dictRegistry.fnRecordBrowserDisconnect(recordConnection).is_ok());
        let recordDisconnected = dictRegistry.frecordReadBrowserActivity(&recordExpected).unwrap();
        let lockProject = Arc::new(Mutex::new(recordOwner));
        let lockRegistry = Arc::new(Mutex::new(dictRegistry));
        let resultPeer = CanonicalJournalOwner::fnClaimWithSameBrowserLease(
            &lockProject, &lockRegistry, &recordExpected, &recordEngine, sPeerCredential, &identityLease, None,
        ).await;
        assert!(matches!(resultPeer, Err(JournalOwnerError::Registry(OwnershipRegistryError::ForeignLease))));
        assert_eq!(lockRegistry.lock().await.frecordReadBrowserActivity(&recordExpected), Ok(recordDisconnected));

        tokio::time::sleep(Duration::from_millis(2)).await;
        CanonicalJournalOwner::fnClaimWithSameBrowserLease(
            &lockProject, &lockRegistry, &recordExpected, &recordEngine, sCredential, &identityLease, None,
        ).await.unwrap();
        let mut dictRegistry = Arc::try_unwrap(lockRegistry).ok().unwrap().into_inner();
        let recordRefreshed = dictRegistry.frecordReadBrowserActivity(&recordExpected).unwrap();
        assert!(recordRefreshed.optionalrecordLastChange > recordDisconnected.optionalrecordLastChange);
        assert_eq!(dictRegistry.fbBrowserSessionOwnsLease(&recordExpected, &identityBrowser, &identityLease), Ok(true));

        recordStop.send(()).unwrap();
        assert!(matches!(tokio::time::timeout(Duration::from_secs(3), taskServer).await, Ok(Ok(Ok(())))));
        assert!(!recordEngine.fbValidateCredential(sCredential).unwrap());
        assert_eq!(fnAcquireCanonicalLock(&fileContender).unwrap_err().kind(), io::ErrorKind::WouldBlock);
        let recordOwner = Arc::try_unwrap(lockProject).ok().unwrap().into_inner();
        recordOwner.fnReleaseDrainedFixture(&mut dictRegistry, &identityBrowser, &identityLease).unwrap().unwrap();
        assert!(matches!(dictRegistry.frecordCaptureOwnership(&sName, &identityResource),
            Err(OwnershipRegistryError::MissingOwner)));
        assert!(dictRegistry.foptionaltCaptureBrowserOwner(&identityBrowser).is_none());
        fnAcquireCanonicalLock(&fileContender).unwrap();
        fileContender.unlock().unwrap();
        fnCloseFile(fileContender).unwrap();
        recordFixture.fnRemove();
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnHandoffTheExistingFreshFlockAndReleaseItWithADuplicateOpen() {
        use crate::journalDiskCapture::JournalDiskCapture;
        use crate::journalResourceLease::{fixtures::JournalMutationFixture, operatingSystem::fnAcquireCanonicalLock};
        use crate::resourceAcquisition::ResourceAcquisitionRefusal;

        let mut recordFixture = JournalMutationFixture::frecordCreateFresh();
        let pathControl = recordFixture.pathControl.clone();
        let pathProject = pathControl.join("project");
        let pathAlias = pathControl.join("selected-project");
        symlink(&pathProject, &pathAlias).unwrap();
        let pathCanonical = pathControl.join("locks/fixture-owner.lock");
        let lockObservation = flockObserveFreshParentFixture(&pathControl, &pathAlias,
            "fixture-owner", "fixture-resource-id", JournalJsonDiagnosticProfile::Cpython311To312).await;
        recordFixture.fnBindParentState();
        let recordAdmission = recordFixture.frecordIssue();
        let (fileDuplicate, recordEngine, recordAddress) = {
            let lockCurrent = lockObservation.lock().await;
            let recordApplication = lockCurrent.optionalrecordApplication.as_ref().unwrap();
            (lockCurrent.recordCustody.ffileDuplicateFreshExclusionForFixture(),
                Arc::clone(&recordApplication.recordEngine), recordApplication.recordListener.local_addr().unwrap())
        };
        let fileContender = File::open(&pathCanonical).unwrap();
        let baHolder = std::fs::read(&pathCanonical).unwrap();
        let iHeldInode = fileContender.metadata().unwrap().ino();
        assert_eq!(fnAcquireCanonicalLock(&fileContender).unwrap_err().kind(), io::ErrorKind::WouldBlock);

        let Ok((mut recordLease, recordApplication, recordInitial, recordProfile)) =
            NativeFreshStartupObservation::ftHandoffFreshParentAdmission(lockObservation, recordAdmission)
        else { panic!("unserved observation and independent admission must hand off"); };
        assert!(matches!(recordInitial, JournalDiskSnapshot::Unclassified(JournalDiskCapture::Absent)));
        assert_eq!(recordProfile, JournalJsonDiagnosticProfile::Cpython311To312);
        assert!(Arc::ptr_eq(&recordApplication.recordEngine, &recordEngine));
        assert_eq!(recordApplication.recordListener.local_addr().unwrap(), recordAddress);
        assert_eq!(recordLease.fsBorrowResourceName().fsBorrowName(), "fixture-owner");
        assert_eq!(recordLease.fidentityBorrowResourceId().fsBorrowId(), "fixture-resource-id");
        assert_eq!(std::fs::read(&pathCanonical).unwrap(), baHolder);
        assert_eq!(std::fs::metadata(&pathCanonical).unwrap().ino(), iHeldInode);
        assert_eq!(fnAcquireCanonicalLock(&fileContender).unwrap_err().kind(), io::ErrorKind::WouldBlock);
        assert!(matches!(recordLease.frecordReadBoundSnapshot(JournalIntegerDigitPolicy::frecordCreate(0).unwrap(),
            recordProfile).unwrap(),
            JournalDiskSnapshot::Unclassified(JournalDiskCapture::Absent)));

        let pathCoordinator = pathControl.join("registry.lock");
        let pathHeldCoordinator = pathControl.join("held-registry.lock");
        std::fs::rename(&pathCoordinator, &pathHeldCoordinator).unwrap();
        OpenOptions::new().write(true).create_new(true).mode(0o600).open(&pathCoordinator).unwrap();
        let errorCoordinator = recordLease.fnRevalidateForRead().unwrap_err();
        assert!(errorCoordinator.optionalerrorFresh.is_some_and(|errorFresh|
            errorFresh.optionalerrorRefusal == Some(ResourceAcquisitionRefusal::NamedFileChanged)));
        std::fs::rename(&pathHeldCoordinator, &pathCoordinator).unwrap();

        std::fs::remove_file(&pathAlias).unwrap();
        symlink(pathControl.join("locks"), &pathAlias).unwrap();
        let errorAlias = recordLease.fnRelease().unwrap_err();
        assert!(errorAlias.optionalerrorFresh.is_some_and(|errorFresh|
            errorFresh.optionalerrorRefusal == Some(ResourceAcquisitionRefusal::RootChanged)));
        assert_eq!(fnAcquireCanonicalLock(&fileContender).unwrap_err().kind(), io::ErrorKind::WouldBlock);
        std::fs::remove_file(&pathAlias).unwrap();
        symlink(&pathProject, &pathAlias).unwrap();

        recordLease.fnRelease().unwrap();
        fnAcquireCanonicalLock(&fileContender).unwrap();
        fileContender.unlock().unwrap();
        crate::journalDiskCapture::operatingSystem::fnCloseFile(fileDuplicate).unwrap();
        assert_eq!(recordLease.fnRevalidateForRead().unwrap_err().optionalerrorRefusal, Some(JournalResourceRefusal::Closed));
        assert_eq!(std::fs::read(&pathCanonical).unwrap(), baHolder);
        drop(recordApplication);
        recordFixture.fnRemove();
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnRecheckAdmissionAtTheFreshHandoffAndRetainCustodyOnRefusal() {
        use crate::journalResourceLease::{fixtures::JournalMutationFixture, operatingSystem::fnAcquireCanonicalLock};
        for errorExpected in [JournalResourceRefusal::StaleAdmission, JournalResourceRefusal::PythonRegistered] {
            let mut recordFixture = JournalMutationFixture::frecordCreateFresh();
            let pathControl = &recordFixture.pathControl;
            let lockObservation = flockObserveFreshParentFixture(pathControl, &pathControl.join("project"),
                "fixture-owner", "fixture-resource-id", JournalJsonDiagnosticProfile::Cpython313Plus).await;
            let fileContender = File::open(pathControl.join("locks/fixture-owner.lock")).unwrap();
            recordFixture.fnBindParentState();
            let Ok(recordHandoff) = NativeFreshStartupObservation::frecordCheckFreshHandoff(
                lockObservation, recordFixture.frecordIssue())
            else { panic!("the borrowed handoff checks should pass before authority changes"); };
            match errorExpected {
                JournalResourceRefusal::StaleAdmission => recordFixture.fnRevoke(),
                JournalResourceRefusal::PythonRegistered => recordFixture.fnRegisterPython(),
                _ => unreachable!(),
            }
            let Err((recordHandoff, errorAdmission)) = JournalResourceLease::ftAdoptFreshExclusion(recordHandoff)
            else { panic!("the final handoff decision ignored the changed authority"); };
            assert_eq!(errorAdmission.optionalerrorRefusal, Some(errorExpected));
            let (lockObservation, recordAdmission) = recordHandoff.ftRecover();
            let mut lockCurrent = lockObservation.lock().await;
            assert!(lockCurrent.optionalrecordApplication.is_some());
            assert!(matches!(lockCurrent.optionalresultObservation, Some(Ok(_))));
            assert!(lockCurrent.fnRequireFreshParentAdmission(&recordAdmission).is_err());
            assert_eq!(fnAcquireCanonicalLock(&fileContender).unwrap_err().kind(), io::ErrorKind::WouldBlock);
            lockCurrent.recordCustody.fnClose().unwrap();
            fnAcquireCanonicalLock(&fileContender).unwrap();
            fileContender.unlock().unwrap();
            drop(lockCurrent);
            recordFixture.fnRemove();
        }
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnRefuseFreshHandoffAfterIndependentRegistrationOrCoordinatorContention() {
        use crate::journalResourceLease::{fixtures::JournalMutationFixture, operatingSystem::fnAcquireCanonicalLock};
        use crate::resourceAcquisition::{ResourceAcquisitionRefusal, ResourceAcquisitionStage};
        for bRegistered in [true, false] {
            let mut recordFixture = JournalMutationFixture::frecordCreateFresh();
            let lockObservation = flockObserveFreshParentFixture(&recordFixture.pathControl,
                &recordFixture.pathControl.join("project"), "fixture-owner", "fixture-resource-id",
                JournalJsonDiagnosticProfile::Cpython313Plus).await;
            let fileContender = File::open(recordFixture.pathControl.join("locks/fixture-owner.lock")).unwrap();
            recordFixture.fnBindParentState();
            let Ok(recordHandoff) = NativeFreshStartupObservation::frecordCheckFreshHandoff(
                lockObservation, recordFixture.frecordIssue())
            else { panic!("the selected unregistered fixture should pass the borrowed checks"); };
            let optionalfileCoordinator = if bRegistered {
                recordFixture.fnRegisterPythonWithoutRefreshingAdmission();
                None
            } else {
                Some(ffileHoldStartupCoordinator(&recordFixture.pathControl))
            };
            let Err((recordHandoff, errorAdmission)) = JournalResourceLease::ftAdoptFreshExclusion(recordHandoff)
            else { panic!("final handoff ignored the on-disk coordinator state"); };
            let errorFresh = errorAdmission.optionalerrorFresh.expect("refusal must come from the final disk check");
            assert_eq!(fnAcquireCanonicalLock(&fileContender).unwrap_err().kind(), io::ErrorKind::WouldBlock);
            if let Some(fileCoordinator) = optionalfileCoordinator {
                assert!(errorFresh.listIssues.iter().any(|errorIssue|
                    errorIssue.recordStage == ResourceAcquisitionStage::AcquireRegistryLock
                    && errorIssue.errorIo.kind() == io::ErrorKind::WouldBlock));
                fileCoordinator.unlock().unwrap();
                crate::journalDiskCapture::operatingSystem::fnCloseFile(fileCoordinator).unwrap();
                let Ok((mut recordLease, recordApplication, _, _)) = JournalResourceLease::ftAdoptFreshExclusion(recordHandoff)
                else { panic!("release of the coordinator should permit the same sealed handoff"); };
                recordLease.fnRelease().unwrap();
                drop(recordApplication);
            } else {
                assert_eq!(errorFresh.optionalerrorRefusal, Some(ResourceAcquisitionRefusal::PythonRegistered));
                let (lockObservation, _recordAdmission) = recordHandoff.ftRecover();
                let mut lockCurrent = lockObservation.lock().await;
                assert!(lockCurrent.optionalrecordApplication.is_some());
                assert!(matches!(lockCurrent.optionalresultObservation, Some(Ok(_))));
                lockCurrent.recordCustody.fnClose().unwrap();
            }
            fnAcquireCanonicalLock(&fileContender).unwrap();
            fileContender.unlock().unwrap();
            recordFixture.fnRemove();
        }
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnRefuseHandoffDuringAndAfterServingTheOriginalListener() {
        use crate::journalResourceLease::{fixtures::JournalMutationFixture, operatingSystem::fnAcquireCanonicalLock};
        let mut recordFixture = JournalMutationFixture::frecordCreateFresh();
        let lockObservation = flockObserveFreshParentFixture(&recordFixture.pathControl, &recordFixture.pathControl.join("project"),
            "fixture-owner", "fixture-resource-id", JournalJsonDiagnosticProfile::Cpython313Plus).await;
        let fileContender = File::open(recordFixture.pathControl.join("locks/fixture-owner.lock")).unwrap();
        recordFixture.fnBindParentState();
        let (iPort, recordCapability) = {
            let lockCurrent = lockObservation.lock().await;
            let recordApplication = lockCurrent.optionalrecordApplication.as_ref().unwrap();
            (recordApplication.iPort, recordApplication.foptionalsIssueBrowserCapability(false).unwrap().unwrap())
        };
        let (recordStop, recordShutdown) = oneshot::channel();
        let recordFinished = NativeFreshStartupObservation::foptionalrecordStartHeldBootstrap(
            &lockObservation, recordShutdown).unwrap();
        let baReply = tokio::time::timeout(Duration::from_secs(3), super::tests::fbaPostCapability(
            iPort, &format!("127.0.0.1:{iPort}"), recordCapability.fsBorrowCapability())).await.unwrap().unwrap();
        assert!(baReply.starts_with(b"HTTP/1.1 200 "));
        let Err((lockObservation, recordAdmission, NativeFreshHeldServeError::ObservationUnavailable)) =
            NativeFreshStartupObservation::ftHandoffFreshParentAdmission(lockObservation, recordFixture.frecordIssue())
        else { panic!("a serving observation cannot transfer its exclusion"); };
        recordStop.send(()).unwrap();
        tokio::time::timeout(Duration::from_secs(3), recordFinished).await.unwrap().unwrap();
        let Err((lockObservation, _, NativeFreshHeldServeError::ObservationUnavailable)) =
            NativeFreshStartupObservation::ftHandoffFreshParentAdmission(lockObservation, recordAdmission)
        else { panic!("a previously served observation cannot transfer its exclusion"); };
        let Ok((mut recordCustody, Some(Ok(_)), Some(Ok(())))) =
            NativeFreshStartupObservation::ftRecoverHeldBootstrap(lockObservation)
        else { panic!("served custody should remain available for checked recovery"); };
        assert_eq!(fnAcquireCanonicalLock(&fileContender).unwrap_err().kind(), io::ErrorKind::WouldBlock);
        recordCustody.fnClose().unwrap();
        fnAcquireCanonicalLock(&fileContender).unwrap();
        fileContender.unlock().unwrap();
        recordFixture.fnRemove();
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnDisposeAFreshFixtureLeaseAfterItsAuthorityChanges() {
        use crate::journalResourceLease::{fixtures::JournalMutationFixture, operatingSystem::fnAcquireCanonicalLock};
        use crate::resourceAcquisition::ResourceAcquisitionRefusal;
        for bRevoke in [false, true] {
            let mut recordFixture = JournalMutationFixture::frecordCreateFresh();
            let pathAlias = recordFixture.pathControl.join("selected-project");
            symlink(recordFixture.pathControl.join("project"), &pathAlias).unwrap();
            let lockObservation = flockObserveFreshParentFixture(&recordFixture.pathControl, &pathAlias,
                "fixture-owner", "fixture-resource-id", JournalJsonDiagnosticProfile::Cpython313Plus).await;
            let fileContender = File::open(recordFixture.pathControl.join("locks/fixture-owner.lock")).unwrap();
            recordFixture.fnBindParentState();
            let Ok((mut recordLease, recordApplication, _, _)) = NativeFreshStartupObservation::ftHandoffFreshParentAdmission(
                lockObservation, recordFixture.frecordIssue())
            else { panic!("current admission should hand off"); };
            if bRevoke {
                recordFixture.fnRevoke();
                assert_eq!(recordLease.fnRelease().unwrap_err().optionalerrorRefusal, Some(JournalResourceRefusal::StaleAdmission));
            } else {
                std::fs::remove_file(&pathAlias).unwrap();
                symlink(recordFixture.pathControl.join("locks"), &pathAlias).unwrap();
                let errorAlias = recordLease.fnRelease().unwrap_err();
                assert!(errorAlias.optionalerrorFresh.is_some_and(|errorFresh|
                    errorFresh.optionalerrorRefusal == Some(ResourceAcquisitionRefusal::RootChanged)));
            }
            assert_eq!(fnAcquireCanonicalLock(&fileContender).unwrap_err().kind(), io::ErrorKind::WouldBlock);
            recordFixture.fnDisposeUncertainLease(recordLease);
            fnAcquireCanonicalLock(&fileContender).unwrap();
            fileContender.unlock().unwrap();
            drop(recordApplication);
            recordFixture.fnRemove();
        }
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnRetainFreshObservationAndAdmissionOnHandoffRefusal() {
        use crate::journalResourceLease::{fixtures::JournalMutationFixture, operatingSystem::fnAcquireCanonicalLock};
        use crate::resourceAcquisition::ResourceAcquisitionRefusal;
        let baUnsettled = br#"{"iSchemaVersion":1,"dictOperations":{"old":{
            "sState":"PREPARED","sKind":"exec","sTarget":"prior","sPreparedIso":"before"
        }}}"#;
        let recordOther = JournalMutationFixture::frecordCreate();
        for sCase in ["stale", "foreign", "alias", "initial", "prior", "shared"] {
            let mut recordFixture = JournalMutationFixture::frecordCreateFresh();
            let pathControl = recordFixture.pathControl.clone();
            let pathAlias = pathControl.join("selected-project");
            let pathJournal = pathControl.join("journal/fixture-owner.operationJournal");
            let pathCanonical = pathControl.join("locks/fixture-owner.lock");
            symlink(pathControl.join("project"), &pathAlias).unwrap();
            if sCase == "initial" { std::fs::write(&pathJournal, baUnsettled).unwrap(); }
            let lockObservation = flockObserveFreshParentFixture(&pathControl, &pathAlias,
                "fixture-owner", "fixture-resource-id", JournalJsonDiagnosticProfile::Cpython313Plus).await;
            recordFixture.fnBindParentState();
            let recordAdmission = if sCase == "foreign" { recordOther.frecordIssue() } else { recordFixture.frecordIssue() };
            let optionallockShared = (sCase == "shared").then(|| Arc::clone(&lockObservation));
            match sCase {
                "stale" => recordFixture.fnRevoke(),
                "alias" => {
                    std::fs::remove_file(&pathAlias).unwrap();
                    symlink(pathControl.join("locks"), &pathAlias).unwrap();
                }
                "initial" => std::fs::remove_file(&pathJournal).unwrap(),
                "prior" => std::fs::write(&pathJournal, baUnsettled).unwrap(),
                _ => (),
            }
            let fileContender = File::open(&pathCanonical).unwrap();
            let Err((lockObservation, recordAdmission, errorHandoff)) =
                NativeFreshStartupObservation::ftHandoffFreshParentAdmission(lockObservation, recordAdmission)
            else { panic!("invalid {sCase} handoff was issued"); };
            match (sCase, errorHandoff) {
                ("stale" | "foreign", NativeFreshHeldServeError::ParentAdmission(errorAdmission))
                    if errorAdmission.optionalerrorRefusal == Some(JournalResourceRefusal::StaleAdmission) => (),
                ("alias", NativeFreshHeldServeError::Recheck(errorAlias))
                    if errorAlias.optionalerrorRefusal == Some(ResourceAcquisitionRefusal::RootChanged) => (),
                ("initial", NativeFreshHeldServeError::InitialJournal(JournalResourceRefusal::PriorJournalUnsettled)) => (),
                ("prior", NativeFreshHeldServeError::RecheckedJournal(errorJournal))
                    if errorJournal.optionalerrorRefusal == Some(JournalResourceRefusal::PriorJournalUnsettled) => (),
                ("shared", NativeFreshHeldServeError::ObservationUnavailable) => (),
                _ => panic!("unexpected {sCase} handoff refusal"),
            }
            drop(optionallockShared);
            assert_eq!(fnAcquireCanonicalLock(&fileContender).unwrap_err().kind(), io::ErrorKind::WouldBlock);
            {
                let mut lockCurrent = lockObservation.lock().await;
                assert!(lockCurrent.optionalrecordApplication.is_some());
                assert!(matches!(lockCurrent.optionalresultObservation, Some(Ok(_))));
                if sCase == "shared" { lockCurrent.fnRequireFreshParentAdmission(&recordAdmission).unwrap(); }
                lockCurrent.recordCustody.fnClose().unwrap();
            }
            fnAcquireCanonicalLock(&fileContender).unwrap();
            fileContender.unlock().unwrap();
            recordFixture.fnRemove();
        }
        recordOther.fnRemove();
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnBorrowFreshParentAdmissionWithoutUnlockingOrChangingTheHolder() {
        use crate::journalResourceLease::{fixtures::JournalMutationFixture, operatingSystem::fnAcquireCanonicalLock};
        let mut recordFixture = JournalMutationFixture::frecordCreateFresh();
        let pathControl = &recordFixture.pathControl;
        let pathCanonical = pathControl.join("locks/fixture-owner.lock");
        let pathRegistry = pathControl.join("registry.json");
        let pathSaved = pathControl.join("locks/held.lock");
        assert!(!pathCanonical.exists());
        let lockObservation = flockObserveFreshParentFixture(pathControl, &pathControl.join("project"),
            "fixture-owner", "fixture-resource-id", JournalJsonDiagnosticProfile::Cpython313Plus).await;
        let mut lockObservation = lockObservation.lock().await;
        let fileContender = File::open(&pathCanonical).unwrap();
        let baHolder = std::fs::read(&pathCanonical).unwrap();
        let baRegistry = std::fs::read(&pathRegistry).unwrap();
        let iHeldInode = fileContender.metadata().unwrap().ino();
        recordFixture.fnBindParentState();
        let recordAdmission = recordFixture.frecordIssue();
        lockObservation.fnRequireFreshParentAdmission(&recordAdmission).unwrap();

        for (pathChanged, baOriginal, errorExpected) in [
            (&pathCanonical, &baHolder, JournalResourceRefusal::HolderChanged),
            (&pathRegistry, &baRegistry, JournalResourceRefusal::StaleAdmission),
        ] {
            let mut baDifferent = baOriginal.clone();
            baDifferent.push(b'\n');
            std::fs::write(pathChanged, baDifferent).unwrap();
            recordFixture.fnBindParentState();
            let recordDifferent = recordFixture.frecordIssue();
            std::fs::write(pathChanged, baOriginal).unwrap();
            assert!(matches!(lockObservation.fnRequireFreshParentAdmission(&recordDifferent),
                Err(NativeFreshHeldServeError::ParentAdmission(errorAdmission))
                    if errorAdmission.optionalerrorRefusal == Some(errorExpected)));
        }

        // Independently capture another inode with the exact same claim bytes, then restore the held file.
        std::fs::rename(&pathCanonical, &pathSaved).unwrap();
        OpenOptions::new().write(true).create_new(true).mode(0o600).open(&pathCanonical)
            .unwrap().write_all(&baHolder).unwrap();
        recordFixture.fnBindParentState();
        let recordOtherInode = recordFixture.frecordIssue();
        std::fs::rename(&pathSaved, &pathCanonical).unwrap();
        assert!(matches!(lockObservation.fnRequireFreshParentAdmission(&recordOtherInode),
            Err(NativeFreshHeldServeError::ParentAdmission(errorAdmission))
                if errorAdmission.optionalerrorRefusal == Some(JournalResourceRefusal::LockChanged)));
        lockObservation.fnRequireFreshParentAdmission(&recordAdmission).unwrap();

        let fileCoordinator = ffileHoldStartupCoordinator(&recordFixture.pathControl);
        lockObservation.recordDeadline = Instant::now();
        assert!(matches!(lockObservation.fnRequireFreshParentAdmission(&recordAdmission),
            Err(NativeFreshHeldServeError::Recheck(errorCheck)) if errorCheck.listIssues.iter().any(|errorIssue|
                errorIssue.recordStage == crate::resourceAcquisition::ResourceAcquisitionStage::AcquireRegistryLock
                    && errorIssue.errorIo.kind() == io::ErrorKind::WouldBlock)));
        fileCoordinator.unlock().unwrap();
        crate::journalDiskCapture::operatingSystem::fnCloseFile(fileCoordinator).unwrap();
        lockObservation.fnRequireFreshParentAdmission(&recordAdmission).unwrap();
        recordFixture.fnRevoke();
        assert!(matches!(lockObservation.fnRequireFreshParentAdmission(&recordAdmission),
            Err(NativeFreshHeldServeError::ParentAdmission(errorAdmission))
                if errorAdmission.optionalerrorRefusal == Some(JournalResourceRefusal::StaleAdmission)));
        assert_eq!(std::fs::read(&pathCanonical).unwrap(), baHolder);
        assert_eq!(std::fs::metadata(&pathCanonical).unwrap().ino(), iHeldInode);
        assert_eq!(fnAcquireCanonicalLock(&fileContender).unwrap_err().kind(), io::ErrorKind::WouldBlock);
        lockObservation.recordCustody.fnClose().unwrap();
        fnAcquireCanonicalLock(&fileContender).unwrap();
        fileContender.unlock().unwrap();
        recordFixture.fnRemove();
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnRefuseFreshParentAdmissionForWrongResourceOrSelectedRoots() {
        use crate::journalResourceLease::{fixtures::JournalMutationFixture, operatingSystem::fnAcquireCanonicalLock};
        use crate::resourceAcquisition::ResourceAcquisitionRefusal;

        let recordOther = JournalMutationFixture::frecordCreate();
        let recordOtherAdmission = recordOther.frecordIssue();
        for (sName, sResourceId, errorExpected) in [
            ("fixture-owner", "foreign-resource-id", JournalResourceRefusal::WrongResource),
            ("foreign-project", "fixture-resource-id", JournalResourceRefusal::WrongResource),
            ("fixture-owner", "fixture-resource-id", JournalResourceRefusal::StaleAdmission),
        ] {
            let mut recordFixture = JournalMutationFixture::frecordCreateFresh();
            let pathControl = &recordFixture.pathControl;
            let pathAlias = pathControl.join("selected-project");
            symlink(pathControl.join("project"), &pathAlias).unwrap();
            let pathCanonical = pathControl.join("locks").join(format!("{sName}.lock"));
            let lockObservation = flockObserveFreshParentFixture(pathControl, &pathAlias, sName, sResourceId,
                JournalJsonDiagnosticProfile::Cpython313Plus).await;
            let mut lockObservation = lockObservation.lock().await;
            assert!(matches!(lockObservation.fnRequireFreshParentAdmission(&recordOtherAdmission),
                Err(NativeFreshHeldServeError::ParentAdmission(errorAdmission))
                    if errorAdmission.optionalerrorRefusal == Some(errorExpected)));
            if errorExpected == JournalResourceRefusal::StaleAdmission {
                recordFixture.fnBindParentState();
                let recordAdmission = recordFixture.frecordIssue();
                lockObservation.fnRequireFreshParentAdmission(&recordAdmission).unwrap();
                std::fs::remove_file(&pathAlias).unwrap();
                symlink(recordFixture.pathControl.join("locks"), &pathAlias).unwrap();
                assert!(matches!(lockObservation.fnRequireFreshParentAdmission(&recordAdmission),
                    Err(NativeFreshHeldServeError::Recheck(errorCheck))
                        if errorCheck.optionalerrorRefusal == Some(ResourceAcquisitionRefusal::RootChanged)));
            }
            let fileContender = File::open(&pathCanonical).unwrap();
            assert_eq!(fnAcquireCanonicalLock(&fileContender).unwrap_err().kind(), io::ErrorKind::WouldBlock);
            lockObservation.recordCustody.fnClose().unwrap();
            recordFixture.fnRemove();
        }
        recordOther.fnRemove();
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnRequireBothInitialAndCurrentJournalClearForFreshParentAdmission() {
        use crate::journalResourceLease::{fixtures::JournalMutationFixture, operatingSystem::fnAcquireCanonicalLock};
        let baNonempty = br#"{"iSchemaVersion":1,"dictOperations":{"old":{
            "sState":"PREPARED","sKind":"exec","sTarget":"prior","sPreparedIso":"before"
        }}}"#;
        for bInitialUnsettled in [true, false] {
            let mut recordFixture = JournalMutationFixture::frecordCreateFresh();
            let pathControl = &recordFixture.pathControl;
            let pathJournal = pathControl.join("journal/fixture-owner.operationJournal");
            if bInitialUnsettled { std::fs::write(&pathJournal, baNonempty).unwrap(); }
            let lockObservation = flockObserveFreshParentFixture(pathControl, &pathControl.join("project"),
                "fixture-owner", "fixture-resource-id", JournalJsonDiagnosticProfile::Cpython313Plus).await;
            recordFixture.fnBindParentState();
            let recordAdmission = recordFixture.frecordIssue();
            if bInitialUnsettled {
                std::fs::remove_file(&pathJournal).unwrap();
            } else {
                std::fs::write(&pathJournal, baNonempty).unwrap();
            }
            let mut lockObservation = lockObservation.lock().await;
            let errorPreflight = lockObservation.fnRequireFreshParentAdmission(&recordAdmission).unwrap_err();
            if bInitialUnsettled {
                assert!(matches!(errorPreflight,
                    NativeFreshHeldServeError::InitialJournal(JournalResourceRefusal::PriorJournalUnsettled)));
            } else {
                assert!(matches!(errorPreflight, NativeFreshHeldServeError::RecheckedJournal(errorJournal)
                    if errorJournal.optionalerrorRefusal == Some(JournalResourceRefusal::PriorJournalUnsettled)));
            }
            let fileContender = File::open(recordFixture.pathControl.join("locks/fixture-owner.lock")).unwrap();
            assert_eq!(fnAcquireCanonicalLock(&fileContender).unwrap_err().kind(), io::ErrorKind::WouldBlock);
            lockObservation.recordCustody.fnClose().unwrap();
            recordFixture.fnRemove();
        }
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnRefuseParentAdmissionAfterARejectedBootstrapRetainsItsListener() {
        use crate::journalResourceLease::{fixtures::JournalMutationFixture, operatingSystem::fnAcquireCanonicalLock};
        let mut recordFixture = JournalMutationFixture::frecordCreateFresh();
        let pathControl = &recordFixture.pathControl;
        let pathCanonical = pathControl.join("locks/fixture-owner.lock");
        let pathJournal = pathControl.join("journal/fixture-owner.operationJournal");
        let lockObservation = flockObserveFreshParentFixture(pathControl, &pathControl.join("project"),
            "fixture-owner", "fixture-resource-id", JournalJsonDiagnosticProfile::Cpython313Plus).await;
        recordFixture.fnBindParentState();
        let recordAdmission = recordFixture.frecordIssue();
        lockObservation.lock().await.fnRequireFreshParentAdmission(&recordAdmission).unwrap();

        symlink(&pathCanonical, &pathJournal).unwrap();
        let (recordStop, recordShutdown) = oneshot::channel();
        let recordFinished = NativeFreshStartupObservation::foptionalrecordStartHeldBootstrap(
            &lockObservation, recordShutdown).unwrap();
        tokio::time::timeout(Duration::from_secs(3), recordFinished).await.unwrap().unwrap();
        drop(recordStop);
        std::fs::remove_file(&pathJournal).unwrap();
        let mut lockObservation = lockObservation.lock().await;
        assert!(matches!(&lockObservation.optionalresultHeldServe,
            Some(Err(NativeFreshHeldServeError::RecheckedJournal(_)))));
        assert!(lockObservation.optionalrecordApplication.is_some());
        lockObservation.fnRequireFreshClearJournal().unwrap();
        assert!(matches!(lockObservation.fnRequireFreshParentAdmission(&recordAdmission),
            Err(NativeFreshHeldServeError::ObservationUnavailable)));
        let fileContender = File::open(&pathCanonical).unwrap();
        assert_eq!(fnAcquireCanonicalLock(&fileContender).unwrap_err().kind(), io::ErrorKind::WouldBlock);
        lockObservation.recordCustody.fnClose().unwrap();
        fnAcquireCanonicalLock(&fileContender).unwrap();
        fileContender.unlock().unwrap();
        recordFixture.fnRemove();
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnServeTheRetainedBootstrapUnderTheFreshExclusionAfterObserverCancellation() {
        use crate::journalResourceLease::operatingSystem::fnAcquireCanonicalLock;
        for bInitiallyEmpty in [false, true] {
            let pathControl = crate::resourceAcquisition::fpathCreateFreshStartupFixture();
            let pathJournal = pathControl.join("journal/Fresh Name.operationJournal");
            let baEmpty = br#"{"iSchemaVersion":1,"dictOperations":{}}"#;
            if bInitiallyEmpty { std::fs::write(&pathJournal, baEmpty).unwrap(); }
            let recordApplication = NativeBootstrapApplication::frecordBind(
                0, JournalIntegerDigitPolicy::frecordCreate(0).unwrap()).await.unwrap();
            let iPort = recordApplication.iPort;
            let sCapability = recordApplication.foptionalsIssueBrowserCapability(false).unwrap().unwrap();
            let recordPrepared = frecordSelectStartupFixture(&pathControl)
                .frecordPrepareBeforeStartup(recordApplication).await.unwrap();
            let fileCoordinator = ffileHoldStartupCoordinator(&pathControl);
            let (lockObservation, recordWaitReady) = recordPrepared.ftStartFreshCanonicalObservation(
                JournalJsonDiagnosticProfile::Cpython313Plus, Instant::now() + Duration::from_secs(4));
            drop(recordWaitReady);
            tokio::task::yield_now().await;
            fileCoordinator.unlock().unwrap();
            drop(fileCoordinator);
            {
                let lockCurrent = tokio::time::timeout(Duration::from_secs(3), lockObservation.lock()).await.unwrap();
                assert!(matches!(&lockCurrent.optionalresultObservation, Some(Ok(_))));
            }
            let (recordStop, recordShutdown) = oneshot::channel();
            let recordFinished = NativeFreshStartupObservation::foptionalrecordStartHeldBootstrap(
                &lockObservation, recordShutdown).expect("completed observation owns the original listener");
            let pathCanonical = pathControl.join("locks/Fresh Name.lock");
            let filePeer = OpenOptions::new().read(true).write(true).open(&pathCanonical).unwrap();
            let baHolder = std::fs::read(&pathCanonical).unwrap();
            let resultReply = tokio::time::timeout(Duration::from_secs(4), super::tests::fbaPostCapability(
                iPort, &format!("127.0.0.1:{iPort}"), sCapability.fsBorrowCapability())).await;
            let resultPeerWhileServing = fnAcquireCanonicalLock(&filePeer);
            let resultRecoveryWhileServing = NativeFreshStartupObservation::ftRecoverHeldBootstrap(lockObservation);
            let resultStop = recordStop.send(());
            let resultFinished = tokio::time::timeout(Duration::from_secs(3), recordFinished).await;
            assert!(resultStop.is_ok());
            resultFinished.unwrap().unwrap();
            assert!(resultReply.unwrap().unwrap().starts_with(b"HTTP/1.1 200 "));
            assert_eq!(resultPeerWhileServing.unwrap_err().kind(), io::ErrorKind::WouldBlock);
            let Err(lockObservation) = resultRecoveryWhileServing else { panic!("server still owned the exclusion"); };
            let Ok((mut recordCustody, optionalresultInitial, optionalresultServe)) =
                NativeFreshStartupObservation::ftRecoverHeldBootstrap(lockObservation)
            else { panic!("shutdown permits recovery"); };
            assert!(matches!(optionalresultInitial, Some(Ok(_))));
            assert!(matches!(optionalresultServe, Some(Ok(()))));
            assert_eq!(fnAcquireCanonicalLock(&filePeer).unwrap_err().kind(), io::ErrorKind::WouldBlock);
            recordCustody.fnClose().unwrap();
            fnAcquireCanonicalLock(&filePeer).unwrap();
            filePeer.unlock().unwrap();
            assert_eq!(std::fs::read(&pathCanonical).unwrap(), baHolder);
            if bInitiallyEmpty {
                assert_eq!(std::fs::read(&pathJournal).unwrap(), baEmpty);
            } else {
                assert!(!pathJournal.exists());
            }
            std::fs::remove_dir_all(pathControl).unwrap();
        }
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnKeepTheExclusionWhenInitialOrFreshChecksRefuseHeldServing() {
        use crate::journalResourceLease::operatingSystem::fnAcquireCanonicalLock;
        use crate::resourceAcquisition::ResourceAcquisitionRefusal;
        let baNonempty = br#"{"iSchemaVersion":1,"dictOperations":{"old":{
            "sState":"PREPARED","sKind":"exec","sTarget":"prior","sPreparedIso":"before"
        }}}"#;
        for sChange in ["initial", "initial-unreadable", "journal", "unreadable", "alias", "holder"] {
            let pathControl = crate::resourceAcquisition::fpathCreateFreshStartupFixture();
            let pathAlias = pathControl.join("selected-project");
            symlink(pathControl.join("project"), &pathAlias).unwrap();
            let pathJournal = pathControl.join("journal/Fresh Name.operationJournal");
            let pathCanonical = pathControl.join("locks/Fresh Name.lock");
            if sChange == "initial" { std::fs::write(&pathJournal, baNonempty).unwrap(); }
            if sChange == "initial-unreadable" { symlink(&pathCanonical, &pathJournal).unwrap(); }
            let recordApplication = NativeBootstrapApplication::frecordBind(
                0, JournalIntegerDigitPolicy::frecordCreate(0).unwrap()).await.unwrap();
            let recordPrepared = FreshHostRootSelection::frecordCapture(
                "Fresh Name".into(), pathControl.clone(), pathAlias.clone()).unwrap()
                .frecordPrepareBeforeStartup(recordApplication).await.unwrap();
            let (lockObservation, recordWaitReady) = recordPrepared.ftStartFreshCanonicalObservation(
                JournalJsonDiagnosticProfile::Cpython313Plus, Instant::now() + Duration::from_secs(4));
            tokio::time::timeout(Duration::from_secs(3), recordWaitReady).await.unwrap().unwrap();
            match sChange {
                "initial" | "initial-unreadable" => std::fs::remove_file(&pathJournal).unwrap(),
                "journal" => std::fs::write(&pathJournal, baNonempty).unwrap(),
                "unreadable" => symlink(&pathCanonical, &pathJournal).unwrap(),
                "alias" => {
                    std::fs::remove_file(&pathAlias).unwrap();
                    symlink(pathControl.join("locks"), &pathAlias).unwrap();
                }
                _ => std::fs::write(&pathCanonical, b"changed holder").unwrap(),
            }
            let (recordStop, recordShutdown) = oneshot::channel();
            let recordFinished = NativeFreshStartupObservation::foptionalrecordStartHeldBootstrap(
                &lockObservation, recordShutdown).unwrap();
            tokio::time::timeout(Duration::from_secs(3), recordFinished).await.unwrap().unwrap();
            assert!(lockObservation.lock().await.optionalrecordApplication.is_some());
            drop(recordStop);
            let Ok((mut recordCustody, optionalresultInitial, optionalresultServe)) =
                NativeFreshStartupObservation::ftRecoverHeldBootstrap(lockObservation)
            else { panic!("refusal permits recovery"); };
            let errorServe = optionalresultServe.unwrap().unwrap_err();
            match sChange {
                "initial" => {
                    assert!(matches!(errorServe, NativeFreshHeldServeError::InitialJournal(
                        JournalResourceRefusal::PriorJournalUnsettled)));
                    assert!(matches!(optionalresultInitial, Some(Ok(JournalDiskSnapshot::Classified { recordCapture, .. }))
                        if recordCapture.fbaBorrowCapturedBytes() == baNonempty));
                }
                "initial-unreadable" => {
                    assert!(matches!(errorServe, NativeFreshHeldServeError::InitialJournal(
                        JournalResourceRefusal::PriorJournalUnreadable)));
                    assert!(matches!(optionalresultInitial, Some(Ok(JournalDiskSnapshot::Unclassified(
                        crate::journalDiskCapture::JournalDiskCapture::Unreadable(errorRead)))) if
                        errorRead.foptionalerrorBorrowPrimary().is_some()));
                }
                "journal" => assert!(matches!(errorServe, NativeFreshHeldServeError::RecheckedJournal(errorRead)
                    if errorRead.optionalerrorRefusal == Some(JournalResourceRefusal::PriorJournalUnsettled))),
                "unreadable" => assert!(matches!(errorServe, NativeFreshHeldServeError::RecheckedJournal(errorRead)
                    if errorRead.optionalerrorRead.is_some())),
                "alias" => assert!(matches!(errorServe, NativeFreshHeldServeError::Recheck(errorCheck)
                    if errorCheck.optionalerrorRefusal == Some(ResourceAcquisitionRefusal::RootChanged))),
                _ => assert!(matches!(errorServe, NativeFreshHeldServeError::Recheck(errorCheck)
                    if errorCheck.optionalerrorRefusal == Some(ResourceAcquisitionRefusal::ContentsChanged))),
            }
            let filePeer = OpenOptions::new().read(true).write(true).open(&pathCanonical).unwrap();
            assert_eq!(fnAcquireCanonicalLock(&filePeer).unwrap_err().kind(), io::ErrorKind::WouldBlock);
            recordCustody.fnClose().unwrap();
            fnAcquireCanonicalLock(&filePeer).unwrap();
            filePeer.unlock().unwrap();
            if sChange == "journal" { assert_eq!(std::fs::read(&pathJournal).unwrap(), baNonempty); }
            if sChange == "holder" { assert_eq!(std::fs::read(&pathCanonical).unwrap(), b"changed holder"); }
            std::fs::remove_dir_all(pathControl).unwrap();
        }
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnRetainAFreshObservationAfterTheWaitingObserverIsCanceled() {
        use crate::journalSnapshotClassification::JournalCaptureOutcome;
        use crate::journalResourceLease::operatingSystem::fnAcquireCanonicalLock;
        let pathControl = crate::resourceAcquisition::fpathCreateFreshStartupFixture();
        let pathJournal = pathControl.join("journal/Fresh Name.operationJournal");
        let baJournal = format!(r#"{{"iSchemaVersion":1,"dictOperations":{{"prior":{{
            "sState":"PREPARED","sKind":"exec","sTarget":"a","sPreparedIso":"before","iHolderPid":{}
        }}}}}}"#, "1".repeat(641)).into_bytes();
        std::fs::write(&pathJournal, &baJournal).unwrap();
        let recordApplication = NativeBootstrapApplication::frecordBind(
            0, JournalIntegerDigitPolicy::frecordCreate(640).unwrap()).await.unwrap();
        let iPort = recordApplication.recordListener.local_addr().unwrap().port();
        let recordEngine = Arc::clone(&recordApplication.recordEngine);
        let recordDeadline = Instant::now() + Duration::from_secs(4);
        let recordPrepared = frecordSelectStartupFixture(&pathControl)
            .frecordPrepareBeforeStartup(recordApplication).await.unwrap();
        let fileCoordinator = ffileHoldStartupCoordinator(&pathControl);
        let (lockObservation, recordWaitReady) = recordPrepared.ftStartFreshCanonicalObservation(
            JournalJsonDiagnosticProfile::Cpython39To310, recordDeadline);
        let taskObserver = tokio::spawn(recordWaitReady);
        let Err(mut lockObservation) = NativeFreshStartupObservation::ftRecover(lockObservation) else {
            panic!("the occupied handle must remain with the caller");
        };
        tokio::time::sleep(Duration::from_millis(40)).await;
        let pathCanonical = pathControl.join("locks/Fresh Name.lock");
        assert!(!pathCanonical.exists());
        assert!(!taskObserver.is_finished());
        assert!(Arc::strong_count(&recordEngine) > 1);
        assert_eq!(std::net::TcpListener::bind(("127.0.0.1", iPort)).unwrap_err().kind(), io::ErrorKind::AddrInUse);
        taskObserver.abort();
        assert!(taskObserver.await.unwrap_err().is_cancelled());
        fileCoordinator.unlock().unwrap();
        drop(fileCoordinator);

        let (mut recordCustody, resultObservation) = tokio::time::timeout(Duration::from_secs(3), async {
            loop {
                match NativeFreshStartupObservation::ftRecover(lockObservation) {
                    Ok(tRecovered) => break tRecovered,
                    Err(lockPending) => lockObservation = lockPending,
                }
                tokio::task::yield_now().await;
            }
        }).await.unwrap();
        let JournalDiskSnapshot::Classified { recordCapture, .. } = resultObservation.unwrap()
        else { panic!("expected the original journal bytes"); };
        assert_eq!(Arc::strong_count(&recordEngine), 1);
        // A concurrent child can briefly inherit the listener until exec.
        let recordDeadline = Instant::now() + Duration::from_secs(3);
        loop {
            match std::net::TcpListener::bind(("127.0.0.1", iPort)) {
                Ok(_) => break,
                Err(errorBind) if errorBind.kind() == io::ErrorKind::AddrInUse && Instant::now() < recordDeadline =>
                    tokio::time::sleep(Duration::from_millis(10)).await,
                Err(errorBind) => panic!("could not rebind the recovered listener port {iPort}: {errorBind}"),
            }
        }
        assert_eq!(recordCapture.fbaBorrowCapturedBytes(), baJournal.as_slice());
        assert!(matches!(recordCapture.frecordBorrowOutcome(), JournalCaptureOutcome::MalformedJson(sDetail)
            if sDetail.fbEqualsUnicode(
                "journal is not valid JSON: Exceeds the limit (640) for integer string conversion: value has 641 digits; use sys.set_int_max_str_digits() to increase the limit")));
        let baHolder = std::fs::read(&pathCanonical).unwrap();
        let jsonHolder: serde_json::Value = serde_json::from_slice(&baHolder).unwrap();
        assert_eq!(jsonHolder["iPort"].as_u64(), Some(u64::from(iPort)));
        assert_eq!(jsonHolder["sProjectName"], "Fresh Name");
        let filePeer = OpenOptions::new().read(true).write(true).open(&pathCanonical).unwrap();
        assert_eq!(fnAcquireCanonicalLock(&filePeer).unwrap_err().kind(), io::ErrorKind::WouldBlock);
        recordCustody.fnClose().unwrap();
        fnAcquireCanonicalLock(&filePeer).unwrap();
        filePeer.unlock().unwrap();
        assert_eq!(std::fs::read(&pathCanonical).unwrap(), baHolder);
        assert_eq!(std::fs::read(&pathJournal).unwrap(), baJournal);
        std::fs::remove_dir_all(pathControl).unwrap();
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnRefuseRetargetedOriginalPathsWithoutCreatingACanonicalFile() {
        use crate::resourceAcquisition::ResourceAcquisitionRefusal;
        use std::os::unix::fs::symlink;
        for bRetargetDuringWait in [false, true] {
            let pathControl = crate::resourceAcquisition::fpathCreateFreshStartupFixture();
            let pathAlias = pathControl.join("original-project");
            symlink(pathControl.join("project"), &pathAlias).unwrap();
            let recordSelection = FreshHostRootSelection::frecordCapture(
                "Fresh Name".into(), pathControl.clone(), pathAlias.clone()).unwrap();
            let recordApplication = NativeBootstrapApplication::frecordBind(
                0, JournalIntegerDigitPolicy::frecordCreate(0).unwrap()).await.unwrap();
            let recordDeadline = Instant::now() + Duration::from_secs(4);
            let recordPrepared = recordSelection.frecordPrepareBeforeStartup(recordApplication).await.unwrap();
            let fnRetarget = || {
                std::fs::remove_file(&pathAlias).unwrap();
                symlink(pathControl.join("journal"), &pathAlias).unwrap();
            };
            let optionalfileCoordinator = bRetargetDuringWait.then(|| ffileHoldStartupCoordinator(&pathControl));
            if !bRetargetDuringWait { fnRetarget(); }
            let (lockObservation, mut recordWaitReady) = recordPrepared.ftStartFreshCanonicalObservation(
                JournalJsonDiagnosticProfile::Cpython313Plus, recordDeadline);
            if let Some(fileCoordinator) = optionalfileCoordinator {
                tokio::time::sleep(Duration::from_millis(40)).await;
                assert!(matches!(recordWaitReady.try_recv(), Err(oneshot::error::TryRecvError::Empty)));
                fnRetarget();
                fileCoordinator.unlock().unwrap();
            }
            tokio::time::timeout(Duration::from_secs(3), recordWaitReady).await.unwrap().unwrap();
            let Ok((mut recordCustody, resultObservation)) = NativeFreshStartupObservation::ftRecover(lockObservation)
            else { panic!("readiness must permit recovery"); };
            assert!(matches!(resultObservation, Err(errorObservation)
                if errorObservation.optionalerrorRefusal == Some(ResourceAcquisitionRefusal::RootChanged)));
            assert!(!pathControl.join("locks/Fresh Name.lock").exists());
            assert!(!pathControl.join("journal/Fresh Name.operationJournal").exists());
            recordCustody.fnClose().unwrap();
            std::fs::remove_dir_all(pathControl).unwrap();
        }
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnBoundTheCoordinatorWaitWithoutARetainedStartupDeadline() {
        use crate::resourceAcquisition::ResourceAcquisitionStage;

        let pathControl = crate::resourceAcquisition::fpathCreateFreshStartupFixture();
        let recordApplication = NativeBootstrapApplication::frecordBind(
            0, JournalIntegerDigitPolicy::frecordCreate(0).unwrap()).await.unwrap();
        let recordPrepared = frecordSelectStartupFixture(&pathControl).frecordPrepare(recordApplication, None).unwrap();
        let fileCoordinator = ffileHoldStartupCoordinator(&pathControl);
        let (lockObservation, recordWaitReady) = recordPrepared.ftStartFreshCanonicalObservation(
            JournalJsonDiagnosticProfile::Cpython313Plus, Instant::now() + Duration::from_secs(10));
        let taskHeartbeat = tokio::spawn(tokio::time::sleep(Duration::from_millis(40)));
        tokio::time::timeout(Duration::from_secs(2), recordWaitReady).await.unwrap().unwrap();
        assert!(taskHeartbeat.is_finished());
        let Ok((mut recordCustody, resultObservation)) = NativeFreshStartupObservation::ftRecover(lockObservation)
        else { panic!("readiness must permit recovery"); };
        assert!(matches!(resultObservation, Err(errorObservation) if errorObservation.listIssues.iter().any(|errorIssue|
            errorIssue.recordStage == ResourceAcquisitionStage::AcquireRegistryLock
                && errorIssue.errorIo.kind() == io::ErrorKind::WouldBlock)));
        assert!(!pathControl.join("locks/Fresh Name.lock").exists());
        fileCoordinator.unlock().unwrap();
        drop(fileCoordinator);
        recordCustody.fnClose().unwrap();
        std::fs::remove_dir_all(pathControl).unwrap();
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnWaitOffLoopForTransientCoordinatorContentionDuringBothStartupReads() {
        let pathControl = crate::resourceAcquisition::fpathCreateFreshStartupFixture();
        let recordApplication = NativeBootstrapApplication::frecordBind(0, JournalIntegerDigitPolicy::frecordCreate(0).unwrap()).await.unwrap();
        let fileCoordinator = ffileHoldStartupCoordinator(&pathControl);
        let taskRelease = tokio::spawn(async move {
            tokio::time::sleep(Duration::from_millis(60)).await;
            fileCoordinator.unlock().unwrap();
        });
        let recordPrepared = tokio::time::timeout(Duration::from_secs(2),
            frecordSelectStartupFixture(&pathControl).frecordPrepareBeforeStartup(recordApplication)).await.unwrap().unwrap();
        taskRelease.await.unwrap();

        let fileCoordinator = ffileHoldStartupCoordinator(&pathControl);
        let taskRelease = tokio::spawn(async move {
            tokio::time::sleep(Duration::from_millis(60)).await;
            fileCoordinator.unlock().unwrap();
        });
        let (recordStop, recordShutdown) = oneshot::channel();
        recordStop.send(()).unwrap();
        tokio::time::timeout(Duration::from_secs(2), recordPrepared.fnServe(recordShutdown)).await.unwrap().unwrap();
        taskRelease.await.unwrap();
        assert!(!pathControl.join("locks/Fresh Name.lock").exists());
        assert_eq!(std::fs::read(pathControl.join("registry.json")).unwrap(), b"{\"listProjects\":[]}");
        std::fs::remove_dir_all(pathControl).unwrap();
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnKeepTheLoopAvailableWhilePersistentCoordinatorContentionExpires() {
        let pathControl = crate::resourceAcquisition::fpathCreateFreshStartupFixture();
        let fileCoordinator = ffileHoldStartupCoordinator(&pathControl);
        let recordApplication = NativeBootstrapApplication::frecordBind(0, JournalIntegerDigitPolicy::frecordCreate(0).unwrap()).await.unwrap();
        let taskHeartbeat = tokio::spawn(tokio::time::sleep(Duration::from_millis(40)));
        let recordStarted = Instant::now();
        let resultPrepared = tokio::time::timeout(Duration::from_secs(2),
            frecordSelectStartupFixture(&pathControl).frecordPrepareBeforeStartup(recordApplication)).await.unwrap();
        assert!(taskHeartbeat.is_finished(), "the current-thread loop was blocked by the coordinator wait");
        assert!(recordStarted.elapsed() >= Duration::from_millis(900));
        let Err(NativeApplicationError::FreshHost(errorPreparation)) = resultPrepared else {
            panic!("the held metadata coordinator is still busy");
        };
        let (optionalrecordApplication, optionalrecordCustody, optionalerrorPreparation, _) = errorPreparation.ftRecover();
        let errorPreparation = optionalerrorPreparation.unwrap();
        assert_eq!(errorPreparation.listIssues[0].recordStage, crate::resourceAcquisition::ResourceAcquisitionStage::AcquireRegistryLock);
        assert_eq!(errorPreparation.listIssues[0].errorIo.kind(), io::ErrorKind::WouldBlock);
        assert!(optionalrecordCustody.is_none());
        optionalrecordApplication.unwrap().recordEngine.fnClose().unwrap();
        assert!(!pathControl.join("locks/Fresh Name.lock").exists());
        fileCoordinator.unlock().unwrap();
        drop(fileCoordinator);
        std::fs::remove_dir_all(pathControl).unwrap();
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnSpendNoNewWaitBudgetAtRevalidationButStillTryAnUncontendedCoordinator() {
        for bContended in [false, true] {
            let pathControl = crate::resourceAcquisition::fpathCreateFreshStartupFixture();
            let recordApplication = NativeBootstrapApplication::frecordBind(0,
                JournalIntegerDigitPolicy::frecordCreate(0).unwrap()).await.unwrap();
            let recordPrepared = frecordSelectStartupFixture(&pathControl).frecordPrepare(
                recordApplication, Some(Instant::now())).unwrap();
            let optionalfileCoordinator = bContended.then(|| ffileHoldStartupCoordinator(&pathControl));
            let (recordStop, recordShutdown) = oneshot::channel();
            recordStop.send(()).unwrap();
            let resultServe = tokio::time::timeout(Duration::from_millis(500), recordPrepared.fnServe(recordShutdown)).await.unwrap();
            if let Some(fileCoordinator) = optionalfileCoordinator {
                let (optionalrecordApplication, optionalrecordCustody, optionalerrorPreparation, _) = resultServe.unwrap_err().ftRecover();
                assert_eq!(optionalerrorPreparation.unwrap().listIssues[0].errorIo.kind(), io::ErrorKind::WouldBlock);
                optionalrecordApplication.unwrap().recordEngine.fnClose().unwrap();
                optionalrecordCustody.unwrap().fnClose().unwrap();
                fileCoordinator.unlock().unwrap();
            } else {
                resultServe.unwrap();
            }
            std::fs::remove_dir_all(pathControl).unwrap();
        }
    }

    #[tokio::test(flavor = "current_thread")]
    async fn fnRefuseNewCanonicalMetadataAfterAContendedRevalidation() {
        use crate::resourceAcquisition::ResourceAcquisitionRefusal;
        for bReplaceCoordinator in [false, true] {
            let pathControl = crate::resourceAcquisition::fpathCreateFreshStartupFixture();
            let recordApplication = NativeBootstrapApplication::frecordBind(0,
                JournalIntegerDigitPolicy::frecordCreate(0).unwrap()).await.unwrap();
            let recordPrepared = frecordSelectStartupFixture(&pathControl)
                .frecordPrepareBeforeStartup(recordApplication).await.unwrap();
            let fileCoordinator = ffileHoldStartupCoordinator(&pathControl);
            let pathChanged = pathControl.clone();
            let taskChange = tokio::spawn(async move {
                tokio::time::sleep(Duration::from_millis(60)).await;
                let optionalfileProject = if bReplaceCoordinator {
                    let pathReplacement = pathChanged.join("replacement.lock");
                    OpenOptions::new().write(true).create_new(true).mode(0o600)
                        .open(&pathReplacement).unwrap();
                    std::fs::rename(pathReplacement, pathChanged.join("registry.lock")).unwrap();
                    None
                } else {
                    let mut fileProject = OpenOptions::new().read(true).write(true).create_new(true).mode(0o600)
                        .open(pathChanged.join("locks/Fresh Name.lock")).unwrap();
                    crate::journalResourceLease::operatingSystem::fnAcquireCanonicalLock(&fileProject).unwrap();
                    fileProject.write_all(b"existing holder").unwrap();
                    Some(fileProject)
                };
                fileCoordinator.unlock().unwrap();
                optionalfileProject
            });
            let (recordStop, recordShutdown) = oneshot::channel();
            recordStop.send(()).unwrap();
            let errorServe = tokio::time::timeout(Duration::from_secs(2), recordPrepared.fnServe(recordShutdown)).await.unwrap().unwrap_err();
            let optionalfileProject = taskChange.await.unwrap();
            let (optionalrecordApplication, optionalrecordCustody, optionalerrorPreparation, _) = errorServe.ftRecover();
            let errorExpected = if bReplaceCoordinator { ResourceAcquisitionRefusal::NamedFileChanged }
                else { ResourceAcquisitionRefusal::CanonicalPresent };
            assert_eq!(optionalerrorPreparation.unwrap().optionalerrorRefusal, Some(errorExpected));
            optionalrecordApplication.unwrap().recordEngine.fnClose().unwrap();
            optionalrecordCustody.unwrap().fnClose().unwrap();
            if let Some(fileProject) = optionalfileProject {
                assert_eq!(std::fs::read(pathControl.join("locks/Fresh Name.lock")).unwrap(), b"existing holder");
                fileProject.unlock().unwrap();
            }
            assert_eq!(std::fs::read(pathControl.join("registry.json")).unwrap(), b"{\"listProjects\":[]}");
            std::fs::remove_dir_all(pathControl).unwrap();
        }
    }

    fn flistArguments(sName: &str, pathControl: &Path, pathProject: &Path) -> Vec<OsString> {
        let mut saArguments: Vec<OsString> = ["bootstrap-server", "--port", "0", "--integer-digit-limit", "0", "--no-browser",
            "--fresh-host", sName, "--control-directory"].iter().map(OsString::from).collect();
        saArguments.push(pathControl.as_os_str().to_owned());
        saArguments.push(OsString::from("--project-directory"));
        saArguments.push(pathProject.as_os_str().to_owned());
        saArguments
    }

    #[test]
    fn fnPreserveSixArgumentsAndRequireExactlyTheOrderedFreshSuffix() {
        let saArguments = flistArguments("Fresh Name", Path::new("/control"), Path::new("/project"));
        let (iPort, recordPolicy, optionaltSelected) = ftReadCandidateArguments(&saArguments[..6]).unwrap();
        assert_eq!((iPort, recordPolicy.fiReadMaximumDigits()), (0, 0));
        assert!(optionaltSelected.is_none());
        let (_, _, optionaltSelected) = ftReadCandidateArguments(&saArguments).unwrap();
        let (sName, pathControl, pathProject) = optionaltSelected.unwrap();
        assert_eq!((sName.as_str(), pathControl.as_path(), pathProject.as_path()),
            ("Fresh Name", Path::new("/control"), Path::new("/project")));
        for iLength in 7..12 {
            assert!(matches!(ftReadCandidateArguments(&saArguments[..iLength]), Err(NativeApplicationError::Arguments)));
        }
        for (iIndex, sInvalid) in [(6,"--project-directory"),(8,"--fresh-host"),(10,"--control-directory"),
            (7,""),(7,".hidden"),(7,"bad/name"),(7,"bad\nname"),(7,"naïve"),(9,"relative"),(11,"relative")] {
            let mut saInvalid = saArguments.clone();
            saInvalid[iIndex] = OsString::from(sInvalid);
            assert!(matches!(ftReadCandidateArguments(&saInvalid), Err(NativeApplicationError::Arguments)));
        }
        let mut saInvalid = saArguments.clone();
        saInvalid.push(OsString::from("extra"));
        assert!(matches!(ftReadCandidateArguments(&saInvalid), Err(NativeApplicationError::Arguments)));
        saInvalid = saArguments.clone();
        saInvalid[7] = OsString::from("a".repeat(65));
        assert!(matches!(ftReadCandidateArguments(&saInvalid), Err(NativeApplicationError::Arguments)));
        for iIndex in [7,9,11] {
            saInvalid = saArguments.clone();
            saInvalid[iIndex] = OsString::from_vec(if iIndex == 7 { vec![255] } else { b"/root\0tail".to_vec() });
            assert!(matches!(ftReadCandidateArguments(&saInvalid), Err(NativeApplicationError::Arguments)));
        }
        let mut saRaw = saArguments;
        saRaw[9] = OsString::from_vec(b"/raw-\xff".to_vec());
        assert!(ftReadCandidateArguments(&saRaw).is_ok(), "filesystem path bytes must not be forced through UTF8");
    }

    #[test]
    fn fnBindInitialAliasesAndRawFilesystemNamesToTheActualFourRoots() {
        let pathControl = crate::resourceAcquisition::fpathCreateFreshStartupFixture();
        let pathProject = pathControl.join("project");
        let pathRaw = pathControl.join(OsString::from_vec(b"raw-\xff".to_vec()));
        std::fs::rename(&pathProject, &pathRaw).unwrap();
        symlink(&pathRaw, &pathProject).unwrap();
        let recordSelection = FreshHostRootSelection::frecordCapture("Fresh Name".into(), pathControl.clone(), pathProject.clone()).unwrap();
        assert_eq!(recordSelection.listRoots[1].0, pathProject);
        assert_eq!(recordSelection.listRoots[1].1, pathRaw);
        assert_eq!(recordSelection.listRoots[2].1, pathControl.join("journal"));
        assert_eq!(recordSelection.listRoots[3].1, pathControl.join("locks"));
        assert!(!pathControl.join("locks/Fresh Name.lock").exists());
        std::fs::remove_dir_all(pathControl).unwrap();
    }

    #[tokio::test]
    async fn fnPrepareTheDerivedHostIdentityAndServeTheExistingRealRouter() {
        let pathControl = crate::resourceAcquisition::fpathCreateFreshStartupFixture();
        let saArguments = flistArguments("Fresh Name", &pathControl, &pathControl.join("project"));
        let (_, recordPolicy, optionaltSelected) = ftReadCandidateArguments(&saArguments).unwrap();
        let (sName, pathSelectedControl, pathSelectedProject) = optionaltSelected.unwrap();
        let recordSelection = FreshHostRootSelection::frecordCapture(sName, pathSelectedControl, pathSelectedProject).unwrap();
        let recordApplication = NativeBootstrapApplication::frecordBind(0, recordPolicy).await.unwrap();
        let iPort = recordApplication.iPort;
        let recordEngine = Arc::clone(&recordApplication.recordEngine);
        let recordPrepared = recordSelection.frecordPrepare(recordApplication, None).unwrap();
        let (sResourceName, identityResource) = recordPrepared.recordCustody.ftBorrowResource();
        assert_eq!(sResourceName.fsBorrowName(), "Fresh Name");
        assert_eq!(identityResource.fsBorrowId(), "Fresh Name");
        let (recordStop, recordShutdown) = oneshot::channel();
        let taskServer = tokio::spawn(NativeCandidateService::FreshHost(recordPrepared).fnServe(recordShutdown));
        let resultReply = tokio::time::timeout(Duration::from_secs(10), async {
            let mut recordSocket = TcpStream::connect(("127.0.0.1", iPort)).await?;
            let baBody = b"{\"sCapability\":\"not-issued\"}";
            let sHeaders = format!("POST /api/bootstrap HTTP/1.1\r\nHost: 127.0.0.1:{iPort}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",baBody.len());
            recordSocket.write_all(sHeaders.as_bytes()).await?;
            recordSocket.write_all(baBody).await?;
            let mut baReply = Vec::new();
            recordSocket.take(65537).read_to_end(&mut baReply).await?;
            Ok::<_,io::Error>(baReply)
        }).await;
        let bSent = recordStop.send(()).is_ok();
        let resultSettled = tokio::time::timeout(Duration::from_secs(10), taskServer).await;
        assert!(bSent && matches!(resultSettled, Ok(Ok(Ok(())))), "actual prepared router did not settle");
        let baReply = resultReply.unwrap().unwrap();
        assert!(baReply.len() <= 65536 && baReply.starts_with(b"HTTP/1.1 401 "));
        assert!(!pathControl.join("locks/Fresh Name.lock").exists());
        assert_eq!(std::fs::read(pathControl.join("registry.json")).unwrap(), b"{\"listProjects\":[]}");
        assert!(matches!(recordEngine.foptionalsMintBootstrapCapability(false), Err(BrowserBootstrapError::Closed)));
        std::fs::remove_dir_all(pathControl).unwrap();
    }

    #[tokio::test]
    async fn fnRefuseRetargetedSelectionBeforeServingAndRetainActualCustody() {
        let pathControl = crate::resourceAcquisition::fpathCreateFreshStartupFixture();
        let pathAlias = pathControl.join("project-alias");
        symlink(pathControl.join("project"), &pathAlias).unwrap();
        let recordSelection = FreshHostRootSelection::frecordCapture("Fresh Name".into(), pathControl.clone(), pathAlias.clone()).unwrap();
        let recordApplication = NativeBootstrapApplication::frecordBind(0, JournalIntegerDigitPolicy::frecordCreate(0).unwrap()).await.unwrap();
        let iPort = recordApplication.iPort;
        let recordPrepared = recordSelection.frecordPrepare(recordApplication, None).unwrap();
        std::fs::remove_file(&pathAlias).unwrap();
        symlink(pathControl.join("journal"), &pathAlias).unwrap();
        let (recordStop, recordShutdown) = oneshot::channel();
        let errorPreparation = recordPrepared.fnServe(recordShutdown).await.unwrap_err();
        assert!(errorPreparation.optionalrecordSelection.is_some());
        assert!(matches!(errorPreparation.optionalerrorPreparation.as_ref().unwrap().optionalerrorRefusal,
            Some(crate::resourceAcquisition::ResourceAcquisitionRefusal::RootChanged)));
        let (optionalrecordApplication, optionalrecordCustody, _, optionalerrorServe) = errorPreparation.ftRecover();
        assert!(optionalerrorServe.is_none());
        let recordApplication = optionalrecordApplication.unwrap();
        assert_eq!(recordApplication.iPort, iPort);
        optionalrecordCustody.unwrap().fnClose().unwrap();
        recordApplication.recordEngine.fnClose().unwrap();
        drop(recordStop);
        drop(recordApplication);
        std::fs::remove_dir_all(pathControl).unwrap();
    }

    #[tokio::test]
    async fn fnKeepRegisteredNamePhysicalAliasAndCanonicalPresenceRefusals() {
        for iCase in 0..3 {
            let pathControl = crate::resourceAcquisition::fpathCreateFreshStartupFixture();
            if iCase < 2 {
                let sRegisteredName = if iCase == 0 { "Fresh Name" } else { "different-name" };
                let pathRegistered = if iCase == 0 { pathControl.join("journal") } else { pathControl.join("project") };
                std::fs::write(pathControl.join("registry.json"), serde_json::to_vec(&serde_json::json!({
                    "listProjects":[{"sName":sRegisteredName,"sDirectory":pathRegistered,"sMode":"native"}]})).unwrap()).unwrap();
            } else {
                std::fs::write(pathControl.join("locks/Fresh Name.lock"), b"existing").unwrap();
                use std::os::unix::fs::PermissionsExt;
                std::fs::set_permissions(pathControl.join("locks/Fresh Name.lock"), std::fs::Permissions::from_mode(0o600)).unwrap();
            }
            let recordSelection = FreshHostRootSelection::frecordCapture("Fresh Name".into(), pathControl.clone(), pathControl.join("project")).unwrap();
            let recordApplication = NativeBootstrapApplication::frecordBind(0, JournalIntegerDigitPolicy::frecordCreate(0).unwrap()).await.unwrap();
            let errorPreparation = match recordSelection.frecordPrepare(recordApplication, None) {
                Err(NativeApplicationError::FreshHost(errorPreparation)) => errorPreparation,
                _ => panic!("existing G2 refusal was bypassed"),
            };
            let errorExpected = if iCase < 2 { crate::resourceAcquisition::ResourceAcquisitionRefusal::PythonRegistered }
                else { crate::resourceAcquisition::ResourceAcquisitionRefusal::CanonicalPresent };
            assert_eq!(errorPreparation.optionalerrorPreparation.as_ref().unwrap().optionalerrorRefusal, Some(errorExpected));
            let (optionalrecordApplication, _, _, _) = errorPreparation.ftRecover();
            optionalrecordApplication.unwrap().recordEngine.fnClose().unwrap();
            std::fs::remove_dir_all(pathControl).unwrap();
        }
    }
}

#[cfg(test)]
mod freshHostRootRefusalTests {
    use super::*;
    #[test]
    fn fnRefuseMissingAndNonDirectoryRootsWithoutCreatingThem() {
        let pathControl = crate::resourceAcquisition::fpathCreateFreshStartupFixture();
        let pathJournal = pathControl.join("journal");
        std::fs::remove_dir(&pathJournal).unwrap();
        let resultMissing = FreshHostRootSelection::frecordCapture("Fresh Name".into(),pathControl.clone(),pathControl.join("project"));
        assert!(matches!(resultMissing, Err(NativeApplicationError::FreshHostRoot { ref errorIo, .. }) if errorIo.kind()==io::ErrorKind::NotFound));
        assert!(!pathJournal.exists());
        std::fs::write(&pathJournal,b"not a directory").unwrap();
        let resultFile = FreshHostRootSelection::frecordCapture("Fresh Name".into(),pathControl.clone(),pathControl.join("project"));
        assert!(matches!(resultFile, Err(NativeApplicationError::FreshHostRoot { ref errorIo, .. }) if errorIo.kind()==io::ErrorKind::InvalidInput));
        std::fs::remove_dir_all(pathControl).unwrap();
    }
}
