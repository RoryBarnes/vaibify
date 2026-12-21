//! Shared bootstrap lifetime and an explicit headless candidate entry.
//! Browser opening, hub slots and the complete production app remain separate duties.
#![forbid(unsafe_code)]

use std::ffi::OsString;
use std::fmt;
use std::io::{self, Write};
use std::sync::Arc;
use tokio::net::TcpListener;
use tokio::signal::unix::{signal, SignalKind};
use tokio::sync::oneshot::{self, Receiver};
use crate::browserBootstrap::{BootstrapLaunchCapability, BrowserBootstrapEngine, BrowserBootstrapError};
use crate::journalJsonNumber::JournalIntegerDigitPolicy;
use crate::nativeBootstrapHttp::{fnServeBootstrapHttp, NativeBootstrapHttpError};

pub enum NativeApplicationError {
    Arguments,
    Runtime(io::Error),
    Signal(io::Error),
    Listener(io::Error),
    UnexpectedListener,
    Bootstrap(BrowserBootstrapError),
    Output(io::Error),
    Serve(NativeBootstrapHttpError),
    SignalStreamEnded { optionalerrorServe: Option<NativeBootstrapHttpError> },
}
impl fmt::Debug for NativeApplicationError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str(match self {
            Self::Arguments => "Arguments", Self::Runtime(_) => "Runtime",
            Self::Signal(_) => "Signal", Self::Listener(_) => "Listener",
            Self::UnexpectedListener => "UnexpectedListener", Self::Bootstrap(_) => "Bootstrap",
            Self::Output(_) => "Output", Self::Serve(_) => "Serve",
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

async fn fnRunHeadlessBootstrap(iPort: u16, recordPolicy: JournalIntegerDigitPolicy)
    -> Result<(), NativeApplicationError>
{
    let mut recordInterrupt = signal(SignalKind::interrupt()).map_err(NativeApplicationError::Signal)?;
    let mut recordTerminate = signal(SignalKind::terminate()).map_err(NativeApplicationError::Signal)?;
    let mut recordHangup = signal(SignalKind::hangup()).map_err(NativeApplicationError::Signal)?;
    let recordApplication = NativeBootstrapApplication::frecordBind(iPort, recordPolicy).await?;
    let _ = recordApplication.foptionalsIssueBrowserCapability(true)?;
    writeln!(io::stdout(), "Starting native bootstrap candidate at {}", recordApplication.fsDescribeBaseUrl())
        .and_then(|_| io::stdout().flush()).map_err(NativeApplicationError::Output)?;
    let (recordStop, recordShutdown) = oneshot::channel();
    let futureServe = recordApplication.fnServe(recordShutdown);
    tokio::pin!(futureServe);
    let optionaltSignal = tokio::select! {
        resultServe = &mut futureServe => return resultServe.map_err(NativeApplicationError::Serve),
        optionaltSignal = recordInterrupt.recv() => optionaltSignal,
        optionaltSignal = recordTerminate.recv() => optionaltSignal,
        optionaltSignal = recordHangup.recv() => optionaltSignal,
    };
    let _ = recordStop.send(());
    let resultServe = futureServe.await;
    if optionaltSignal.is_none() {
        return Err(NativeApplicationError::SignalStreamEnded { optionalerrorServe: resultServe.err() });
    }
    resultServe.map_err(NativeApplicationError::Serve)
}

/// Opt-in subset only; public aliases and production launch policy are unchanged.
pub fn fnRunHeadlessBootstrapCandidate(saArguments: &[OsString]) -> Result<(), NativeApplicationError> {
    let (iPort, recordPolicy) = ftReadHeadlessArguments(saArguments)?;
    let recordRuntime = tokio::runtime::Builder::new_current_thread().enable_all().build()
        .map_err(NativeApplicationError::Runtime)?;
    recordRuntime.block_on(fnRunHeadlessBootstrap(iPort, recordPolicy))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::ffi::OsStringExt;
    use std::time::Duration;
    use tokio::io::{AsyncReadExt, AsyncWriteExt};
    use tokio::net::TcpStream;

    async fn fbaPostCapability(iPort: u16, sHost: &str, sCapability: &str) -> io::Result<Vec<u8>> {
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
            ConfiguredJournalRoot::frecordCreate("different-resource-id".into(), pathControl.join("locks")).unwrap())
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
}

pub(crate) struct NativeFreshStartupFailure {
    optionalrecordApplication: Option<NativeBootstrapApplication>,
    optionalrecordCustody: Option<crate::resourceAcquisition::FreshStartupRootCustody>,
    optionalerrorPreparation: Option<crate::resourceAcquisition::ResourceAcquisitionError>,
    optionalerrorServe: Option<NativeBootstrapHttpError>,
}

impl fmt::Debug for NativeFreshStartupFailure {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.debug_struct("NativeFreshStartupFailure")
            .field("bUnservedApplicationRetained", &self.optionalrecordApplication.is_some())
            .field("bDirectoryCustodyRetained", &self.optionalrecordCustody.is_some())
            .field("optionalerrorPreparation", &self.optionalerrorPreparation)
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
    /// Inputs must come from the application's future trusted root resolver, never an HTTP setter.
    pub(crate) fn frecordPrepareFreshHostResource(self,
        sResourceName: vaibify_domain::resourceIdentity::ResourceName,
        identityResource: vaibify_domain::resourceIdentity::ResourceId,
        recordControl: crate::journalDiskCapture::ConfiguredJournalRoot,
        recordProject: crate::journalDiskCapture::ConfiguredJournalRoot,
        recordJournal: crate::journalDiskCapture::ConfiguredJournalRoot,
        recordLocks: crate::journalDiskCapture::ConfiguredJournalRoot,
    ) -> Result<NativeFreshStartupApplication, NativeFreshStartupFailure> {
        match crate::resourceAcquisition::FreshStartupRootCustody::frecordCapture(
            sResourceName, identityResource, recordControl, recordProject, recordJournal, recordLocks)
        {
            Ok(recordCustody) => Ok(NativeFreshStartupApplication { recordApplication: self, recordCustody }),
            Err(errorPreparation) => Err(NativeFreshStartupFailure {
                optionalrecordApplication: Some(self), optionalrecordCustody: None,
                optionalerrorPreparation: Some(errorPreparation), optionalerrorServe: None }),
        }
    }
}

impl NativeFreshStartupApplication {
    pub(crate) async fn fnServe(mut self, recordShutdown: Receiver<()>) -> Result<(), NativeFreshStartupFailure> {
        if let Err(errorPreparation) = self.recordCustody.fnRevalidate() {
            return Err(NativeFreshStartupFailure { optionalrecordApplication: Some(self.recordApplication),
                optionalrecordCustody: Some(self.recordCustody),
                optionalerrorPreparation: Some(errorPreparation), optionalerrorServe: None });
        }
        let resultServe = self.recordApplication.fnServe(recordShutdown).await;
        let resultClose = self.recordCustody.fnClose();
        if resultServe.is_err() || resultClose.is_err() {
            return Err(NativeFreshStartupFailure { optionalrecordApplication: None,
                optionalrecordCustody: Some(self.recordCustody),
                optionalerrorPreparation: resultClose.err(), optionalerrorServe: resultServe.err() });
        }
        Ok(())
    }
}
