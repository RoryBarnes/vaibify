//! Read-only container metadata; observations grant no ownership or settlement authority.
#![forbid(unsafe_code)]

use std::collections::{BTreeSet, HashMap};
use std::ffi::OsString;
use std::future::Future;
use std::sync::Arc;
use std::time::Duration;
use bollard::Docker;
use bollard::models::{ContainerInspectResponse, ContainerSummary};
use bollard::query_parameters::{InspectImageOptions, ListContainersOptionsBuilder};
use tokio::time::Instant;
use vaibify_domain::resourceIdentity::ResourceName;
use vaibify_runtime::ownershipRegistry::{OwnershipRegistryError, OwnershipSnapshot, RuntimeOwnershipRegistry, StartReservation};
use crate::journalJsonNumber::JournalIntegerDigitPolicy;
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
    pub bReportedExited: bool,
    pub bReportedRunning: bool,
    pub optionalbOomKilled: Option<bool>,
    pub optionaliExitCode: Option<i64>,
    pub optionalsStartedAt: Option<String>,
    pub optionalsFinishedAt: Option<String>,
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub enum DockerContainerObservation {
    Absent { sRequestedContainer: String },
    Present(DockerContainerSnapshot),
}

pub(crate) async fn frecordInspectSelectedDockerContainer(
    recordDocker: Docker,
    sContainerIdentifier: &str,
) -> Result<DockerContainerObservation, DockerContainerReadError> {
    let recordDocker = crate::dockerDaemon::frecordPrepareDockerReadClient(recordDocker).await
        .map_err(|_| DockerContainerReadError::VersionNegotiation)?;
    let optionalrecordReply = foptionalrecordInspectPreparedContainer(&recordDocker, sContainerIdentifier).await
        .map_err(DockerContainerReloadError::ferrorReadPhase)?;
    Ok(frecordDescribeContainerState(sContainerIdentifier, optionalrecordReply))
}

pub(crate) enum DockerContainerReloadError {
    Identity(DockerContainerReadError),
    Response,
    Timeout,
    Unanswered,
}

impl DockerContainerReloadError {
    pub(crate) fn ferrorReadPhase(self) -> DockerContainerReadError {
        match self {
            Self::Identity(errorRead) => errorRead,
            _ => DockerContainerReadError::Inspection,
        }
    }
}

async fn foptionalrecordInspectPreparedContainer(
    recordDocker: &Docker, sContainerIdentifier: &str,
) -> Result<Option<ContainerInspectResponse>, DockerContainerReloadError> {
    match recordDocker.inspect_container(sContainerIdentifier, None).await {
        Err(bollard::errors::Error::DockerResponseServerError { status_code: 404, .. }) => Ok(None),
        Err(bollard::errors::Error::DockerResponseServerError { .. }) => Err(DockerContainerReloadError::Response),
        Err(bollard::errors::Error::RequestTimeoutError) => Err(DockerContainerReloadError::Timeout),
        Err(_) => Err(DockerContainerReloadError::Unanswered),
        Ok(recordInspection) => Ok(Some(recordInspection)),
    }
}

fn frecordDescribeContainerState(
    sContainerIdentifier: &str, optionalrecordInspection: Option<ContainerInspectResponse>,
) -> DockerContainerObservation {
    let Some(recordInspection) = optionalrecordInspection else {
        return DockerContainerObservation::Absent { sRequestedContainer: sContainerIdentifier.to_string() };
    };
    let optionalrecordState = recordInspection.state;
    DockerContainerObservation::Present(DockerContainerSnapshot {
        sRequestedContainer: sContainerIdentifier.to_string(),
        optionalsContainerId: recordInspection.id,
        optionalsDaemonName: recordInspection.name,
        bStateBlockPresent: optionalrecordState.is_some(),
        optionalbRunning: optionalrecordState.as_ref().and_then(|recordState| recordState.running),
        bReportedRunning: optionalrecordState.as_ref().is_some_and(|recordState|
            recordState.status == Some(bollard::models::ContainerStateStatusEnum::RUNNING)),
        bReportedExited: optionalrecordState.as_ref().is_some_and(|recordState|
            recordState.status == Some(bollard::models::ContainerStateStatusEnum::EXITED)),
        optionalbOomKilled: optionalrecordState.as_ref().and_then(|recordState| recordState.oom_killed),
        optionaliExitCode: optionalrecordState.as_ref().and_then(|recordState| recordState.exit_code),
        optionalsStartedAt: optionalrecordState.as_ref().and_then(|recordState| recordState.started_at.clone()),
        optionalsFinishedAt: optionalrecordState.as_ref().and_then(|recordState| recordState.finished_at.clone()),
    })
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

pub(crate) enum ClaimProjectMode {
    Host,
    Container(Option<Docker>),
}

#[derive(Debug, PartialEq, Eq)]
pub(crate) enum ClaimContainerResolution {
    Host,
    Running(String),
    Absent,
    DockerUnavailable,
    Unanswered(DockerContainerReadError),
}

#[derive(Debug, PartialEq, Eq)]
pub(crate) enum ClaimTargetChange {
    Name,
    HostModeRequired,
    ContainerId(ClaimContainerResolution),
}

#[derive(Debug)]
pub(crate) struct ClaimTargetObservation {
    sName: ResourceName,
    recordResolution: ClaimContainerResolution,
}

impl ClaimTargetObservation {
    /// Keep the caller's authoritative mode separate from Docker availability.
    pub(crate) async fn frecordObserve(
        sName: ResourceName, recordMode: ClaimProjectMode,
    ) -> Result<Self, DockerContainerReadError> {
        if !crate::resourceAcquisition::fbIsValidResourceName(sName.fsBorrowName()) {
            return Err(DockerContainerReadError::InvalidName);
        }
        Ok(Self::frecordResolve(sName, recordMode).await)
    }

    async fn frecordResolve(sName: ResourceName, recordMode: ClaimProjectMode) -> Self {
        let recordResolution = match recordMode {
            ClaimProjectMode::Host => ClaimContainerResolution::Host,
            ClaimProjectMode::Container(None) => ClaimContainerResolution::DockerUnavailable,
            ClaimProjectMode::Container(Some(recordDocker)) =>
                match foptionalsResolveRunningContainerId(recordDocker, sName.fsBorrowName()).await {
                    Ok(Some(sContainerId)) => ClaimContainerResolution::Running(sContainerId),
                    Ok(None) => ClaimContainerResolution::Absent,
                    Err(errorRead) => ClaimContainerResolution::Unanswered(errorRead),
                },
        };
        Self { sName, recordResolution }
    }

    /// Run the retry before acquiring the claim's registry guard.
    /// Compare projected claim IDs while retaining the latest read diagnosis.
    pub(crate) async fn frecordReobserve(
        &self, sName: &ResourceName, recordMode: ClaimProjectMode,
    ) -> Result<Self, ClaimTargetChange> {
        self.fnRequireName(sName)?;
        let recordCurrent = Self::frecordResolve(self.sName.clone(), recordMode).await;
        if recordCurrent.foptionalsBorrowClaimId() != self.foptionalsBorrowClaimId() {
            return Err(ClaimTargetChange::ContainerId(recordCurrent.recordResolution));
        }
        Ok(recordCurrent)
    }

    pub(crate) fn fnRequireName(&self, sName: &ResourceName) -> Result<(), ClaimTargetChange> {
        if &self.sName != sName { return Err(ClaimTargetChange::Name); }
        Ok(())
    }

    pub(crate) fn fnRequireHostName(&self, sName: &ResourceName) -> Result<(), ClaimTargetChange> {
        self.fnRequireName(sName)?;
        if self.recordResolution != ClaimContainerResolution::Host {
            return Err(ClaimTargetChange::HostModeRequired);
        }
        Ok(())
    }

    pub(crate) fn frecordBorrowResolution(&self) -> &ClaimContainerResolution { &self.recordResolution }

    /// Python projects unanswered and absent listings to the same empty claim ID.
    pub(crate) fn foptionalsBorrowClaimId(&self) -> Option<&str> {
        match &self.recordResolution {
            ClaimContainerResolution::Host => Some(self.sName.fsBorrowName()),
            ClaimContainerResolution::Running(sContainerId) => Some(sContainerId),
            ClaimContainerResolution::Absent | ClaimContainerResolution::DockerUnavailable
            | ClaimContainerResolution::Unanswered(_) => None,
        }
    }
}

pub(crate) fn fbIsLowercaseHexIdentifier(sIdentifier: &str, iLength: usize) -> bool {
    sIdentifier.len() == iLength && sIdentifier.bytes().all(|iByte| matches!(iByte, b'0'..=b'9' | b'a'..=b'f'))
}

/// Resolve an exact running name only after the selected connection completes the full listing.
/// An answered listing without a match yields None. An incomplete listing yields an error.
pub(crate) async fn foptionalsResolveRunningContainerId(
    recordDocker: Docker, sName: &str,
) -> Result<Option<String>, DockerContainerReadError> {
    if !crate::resourceAcquisition::fbIsValidResourceName(sName) {
        return Err(DockerContainerReadError::InvalidName);
    }
    let recordDocker = frecordPrepareContainerReader(recordDocker).await?;
    foptionalsFindRunningContainerId(&recordDocker, sName).await
}

async fn frecordPrepareContainerReader(recordDocker: Docker) -> Result<Docker, DockerContainerReadError> {
    crate::dockerDaemon::frecordPrepareDockerReadClient(recordDocker).await
        .map_err(|_| DockerContainerReadError::VersionNegotiation)
}

async fn foptionalsFindRunningContainerId(
    recordDocker: &Docker, sName: &str,
) -> Result<Option<String>, DockerContainerReadError> {
    let listRunning = flistReadRunningContainerIdentities(recordDocker).await?;
    Ok(listRunning.into_iter().find_map(|(sContainerId, optionalsDaemonName)| {
        optionalsDaemonName.as_deref().is_some_and(|sDaemonName| sDaemonName.trim_start_matches('/') == sName)
            .then_some(sContainerId)
    }))
}

/// The caller supplies a current, in-memory host registry snapshot at commit.
/// An incomplete Docker listing cannot establish that a container stopped.
pub(crate) async fn fsetSweepPipelineHistory<F>(
    recordDocker: Docker, lockRegistry: &tokio::sync::Mutex<RuntimeOwnershipRegistry>,
    genericReadRegisteredHosts: F,
) -> Result<BTreeSet<String>, DockerContainerReadError>
where F: FnOnce() -> BTreeSet<String>,
{
    let listRunning = flistReadRunningContainerIdentities(&frecordPrepareContainerReader(recordDocker).await?).await?;
    let setRunning = listRunning.into_iter().map(|(sContainerId, _)| sContainerId).collect();
    let mut lockCurrent = lockRegistry.lock().await;
    let setHosts = genericReadRegisteredHosts();
    Ok(lockCurrent.fsetSweepPipelineHistory(Some(&setRunning), &setHosts))
}

/// Complete every container inspection before reading the images, as the Python SDK does.
async fn flistReadRunningContainerIdentities(
    recordDocker: &Docker,
) -> Result<Vec<(String, Option<String>)>, DockerContainerReadError> {
    let dictFilters = HashMap::from([("status", vec!["running"])]);
    let recordOptions = ListContainersOptionsBuilder::new().all(false).filters(&dictFilters).build();
    let listContainers = recordDocker.list_containers(Some(recordOptions)).await
        .map_err(|_| DockerContainerReadError::Inspection)?;
    let mut listInspections = Vec::with_capacity(listContainers.len());
    for recordContainer in listContainers {
        let sContainerId = recordContainer.id.ok_or(DockerContainerReadError::InspectionIdentityMissing)?;
        if !fbIsLowercaseHexIdentifier(&sContainerId, 64) { return Err(DockerContainerReadError::Inspection); }
        let recordInspection = recordDocker.inspect_container(&sContainerId, None).await
            .map_err(|_| DockerContainerReadError::Inspection)?;
        fnRequireExactContainerId(recordInspection.id.as_deref(), &sContainerId)?;
        // Bollard's Docker Engine inspect model supplies the digest in Image and has no ImageID field.
        listInspections.push((sContainerId, recordInspection.name, recordInspection.image));
    }

    let mut listRunning = Vec::with_capacity(listInspections.len());
    for (sContainerId, optionalsDaemonName, optionalsImageId) in listInspections {
        let sImageId = optionalsImageId.as_deref().ok_or(DockerContainerReadError::Inspection)?;
        fnRequireContainerImageReads(recordDocker, sImageId).await?;
        listRunning.push((sContainerId, optionalsDaemonName));
    }
    Ok(listRunning)
}

async fn fnRequireContainerImageReads(recordDocker: &Docker, sImageDigest: &str) -> Result<(), DockerContainerReadError> {
    let sImageId = sImageDigest.strip_prefix("sha256:").filter(|sImageId| fbIsLowercaseHexIdentifier(sImageId, 64))
        .ok_or(DockerContainerReadError::Inspection)?;
    // Python reads the tags, the display tag or short ID, and the immutable ID separately.
    let mut bUseTag = false;
    for iAccess in 0..3 {
        let recordImage = recordDocker.inspect_image(sImageId, None::<InspectImageOptions>).await
            .map_err(|_| DockerContainerReadError::Inspection)?;
        let bHasTag = recordImage.repo_tags.as_deref().is_some_and(fbHasImageTag);
        match iAccess {
            0 => bUseTag = bHasTag,
            1 if (bUseTag && !bHasTag) || (!bUseTag && recordImage.id.is_none()) =>
                return Err(DockerContainerReadError::Inspection),
            _ => (),
        }
    }
    Ok(())
}

fn fbHasImageTag(saTags: &[String]) -> bool {
    saTags.iter().any(|sTag| sTag.as_str() != "<none>:<none>")
}

#[derive(Clone, Debug, Eq, PartialEq)]
pub(crate) enum DockerStartRefusal {
    AlreadyRunning(ResourceName),
    MissingImage(ResourceName),
}

/// The selected gateway supplies the prepared client and a complete image reply
/// from that same daemon. No refusal only advances to the trust and reach checks.
pub(crate) async fn foptionalrecordProbeStartRefusal<E, F, T>(
    sName: &ResourceName, optionalrecordPrepared: Option<&Docker>,
    futureProject: impl Future<Output = Result<Option<serde_json::Value>, E>>,
    genericInspectImage: F, recordPolicy: JournalIntegerDigitPolicy,
) -> Result<Option<DockerStartRefusal>, E>
where E: From<DockerContainerReadError>, F: FnOnce(String) -> T, T: Future<Output = Option<(u16, String)>>,
{
    let sProject = sName.fsBorrowName();
    if !crate::resourceAcquisition::fbIsValidResourceName(sProject) {
        return Err(DockerContainerReadError::InvalidName.into());
    }
    if let Some(recordDocker) = optionalrecordPrepared {
        if let Ok(Some(_)) = foptionalsFindRunningContainerId(recordDocker, sProject).await {
            return Ok(Some(DockerStartRefusal::AlreadyRunning(sName.clone())));
        }
    }
    let optionaljsonProject = futureProject.await?;
    if optionalrecordPrepared.is_none() { return Ok(None); }
    let optionalsSource = optionaljsonProject.as_ref().and_then(|jsonProject| jsonProject.get("dictImageSource"))
        .and_then(|jsonSource| jsonSource.get("sSource")).and_then(serde_json::Value::as_str);
    if optionalsSource == Some("archive") { return Ok(None); }
    if let Some((404, sBody)) = genericInspectImage(format!("{sProject}:latest")).await {
        if fbReportsMissingImage(&sBody, recordPolicy) {
            return Ok(Some(DockerStartRefusal::MissingImage(sName.clone())));
        }
    }
    Ok(None)
}

/// Nesting beyond serde_json's limit is refused before the reply is read, so it
/// never offers Build. Python offers it or not according to its version.
const I_IMAGE_REPLY_DEPTH_LIMIT: usize = 127;

fn fbNestsBeyondTheReplyLimit(sBody: &str) -> bool {
    let (mut iDepth, mut bInString, mut bEscaped) = (0_usize, false, false);
    for iByte in sBody.bytes() {
        match iByte {
            _ if bEscaped => bEscaped = false,
            b'\\' if bInString => bEscaped = true,
            b'"' => bInString = !bInString,
            b'[' | b'{' if !bInString => iDepth += 1,
            b']' | b'}' if !bInString => iDepth = iDepth.saturating_sub(1),
            _ => {},
        }
        if iDepth > I_IMAGE_REPLY_DEPTH_LIMIT { return true; }
    }
    false
}

/// docker-py 7.2 uses the string message for JSON and the text for non-JSON.
/// Bollard's normalized error loses the distinction between an array and a message.
fn fbReportsMissingImage(sBody: &str, recordPolicy: JournalIntegerDigitPolicy) -> bool {
    use vaibify_domain::operationJournal::{DecodedJournalValue, PythonString};
    if fbNestsBeyondTheReplyLimit(sBody) { return false; }
    let sExplanation = match crate::journalJsonValue::fjsonDecodePythonJsonValue(
        &PythonString::fsCreateFromUnicode(sBody), recordPolicy,
    ) {
        Ok(DecodedJournalValue::Object(ref dictBody)) => match dictBody.foptionaljsonFind("message") {
            Some(DecodedJournalValue::String(sMessage)) => sMessage.flistBorrowCodepoints().iter()
                .map(|&iCodepoint| char::from_u32(iCodepoint).unwrap_or(char::REPLACEMENT_CHARACTER)).collect::<String>(),
            _ => return false,
        },
        Ok(_) => return false,
        Err(_) => sBody.to_owned(),
    }.to_lowercase();
    ["no such image", "repository does not exist", "not found: does not exist or no pull access",
     "was found but does not match the specified platform"]
        .iter().any(|sPhrase| sExplanation.contains(sPhrase))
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
        fnRequireExactContainerId(recordSnapshot.optionalsContainerId.as_deref(), sExpectedId)?;
    }
    Ok(())
}

fn fnRequireExactContainerId(optionalsObservedId: Option<&str>, sExpectedId: &str) -> Result<(), DockerContainerReadError> {
    let sObservedId = optionalsObservedId.ok_or(DockerContainerReadError::InspectionIdentityMissing)?;
    if sObservedId != sExpectedId {
        return Err(DockerContainerReadError::InspectionIdentityMismatch);
    }
    Ok(())
}

async fn foptionalrecordInspectExactContainer(
    recordDocker: &Docker, sContainerId: &str,
) -> Result<Option<ContainerInspectResponse>, DockerContainerReloadError> {
    let optionalrecordInspection = foptionalrecordInspectPreparedContainer(recordDocker, sContainerId).await?;
    if let Some(recordInspection) = &optionalrecordInspection {
        fnRequireExactContainerId(recordInspection.id.as_deref(), sContainerId)
            .map_err(DockerContainerReloadError::Identity)?;
    }
    Ok(optionalrecordInspection)
}

/// Fetch each exact ID once per client cache, then refresh its state on every read.
async fn foptionalrecordReloadInspection(
    recordDocker: &Docker, sContainerId: &str, setFetchedContainerIds: &mut BTreeSet<String>,
) -> Result<Option<ContainerInspectResponse>, DockerContainerReloadError> {
    if !setFetchedContainerIds.contains(sContainerId) {
        if foptionalrecordInspectExactContainer(recordDocker, sContainerId).await?.is_none() { return Ok(None); }
        setFetchedContainerIds.insert(sContainerId.to_owned());
    }
    foptionalrecordInspectExactContainer(recordDocker, sContainerId).await
}

pub(crate) async fn frecordReloadDockerContainer(
    recordDocker: &Docker, sContainerId: &str, setFetchedContainerIds: &mut BTreeSet<String>,
) -> Result<DockerContainerObservation, DockerContainerReloadError> {
    let optionalrecordReply = foptionalrecordReloadInspection(recordDocker, sContainerId, setFetchedContainerIds).await?;
    // Only the state reader evicts an absent handle. The limits reader retries its refresh.
    if optionalrecordReply.is_none() { setFetchedContainerIds.remove(sContainerId); }
    Ok(frecordDescribeContainerState(sContainerId, optionalrecordReply))
}

/// Read only for an already selected container. Let runs finish or join during
/// inspection, then recheck the owner and report only the projects still live.
pub(crate) async fn foptionaljsonReadConcurrentRunNotice(
    recordDocker: &Docker, sContainerId: &str, setFetchedContainerIds: &mut BTreeSet<String>,
    lockRegistry: &tokio::sync::Mutex<RuntimeOwnershipRegistry>, recordOwner: &OwnershipSnapshot, sRunProject: &str,
) -> Result<Option<serde_json::Value>, OwnershipRegistryError> {
    let listBefore = lockRegistry.lock().await.flistCaptureContainerProjects(recordOwner, sContainerId)?;
    if !listBefore.iter().any(|(_, sPath)| sPath != sRunProject) { return Ok(None); }
    let optionalrecordReply = if fbIsLowercaseHexIdentifier(sContainerId, 64) {
        foptionalrecordReloadInspection(recordDocker, sContainerId, setFetchedContainerIds).await.ok().flatten()
    } else { None };
    let listCurrent = lockRegistry.lock().await.flistCaptureContainerProjects(recordOwner, sContainerId)?;
    let listProjects: Vec<_> = listCurrent.iter().map(|(sName, sPath)| (sName.as_str(), sPath.as_str())).collect();
    Ok(crate::containerLimits::concurrentRun::foptionaljsonDescribeConcurrentRun(
        &listProjects, sRunProject, async || optionalrecordReply).await)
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
    use vaibify_runtime::ownershipRegistry::{DurableTaskMember, PipelineRun};

    const S_CREATED_CONTAINER_ID: &str = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";

    #[test]
    fn fnRequireHostModeEvenWhenAContainerIdEqualsTheProjectName() {
        let sName = ResourceName::fsCreate("4a".repeat(32));
        let recordHost = ClaimTargetObservation { sName: sName.clone(), recordResolution: ClaimContainerResolution::Host };
        let recordContainer = ClaimTargetObservation { sName: sName.clone(),
            recordResolution: ClaimContainerResolution::Running(sName.fsBorrowName().into()) };
        assert_eq!(recordHost.foptionalsBorrowClaimId(), recordContainer.foptionalsBorrowClaimId());
        assert_eq!(recordHost.fnRequireHostName(&sName), Ok(()));
        assert_eq!(recordContainer.fnRequireHostName(&sName), Err(ClaimTargetChange::HostModeRequired));
        assert_eq!(recordHost.fnRequireHostName(&ResourceName::fsCreate("another-project".into())),
            Err(ClaimTargetChange::Name));
    }

    pub(crate) fn ftAddLiveProject(
        dictRegistry: &mut RuntimeOwnershipRegistry, sId: &str, sName: &str, sRepo: &str,
    ) -> (OwnershipSnapshot, DurableTaskMember) {
        let sResource = ResourceName::fsCreate(sName.into());
        let identityResource = ResourceId::fidentityCreateId(format!("resource-{sName}"));
        let identityOwner = OwnershipIdentity::fidentityRecordOwnership(
            LeaseIdentity::fidentityCreateLease(S_NO_PRIOR_OWNER.into()),
            LeaseIdentity::fidentityCreateLease(format!("lease-{sName}")),
            LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal("7").unwrap()),
            BrowserSessionIdentity::fidentityCreateSession(format!("browser-{sName}")),
        );
        dictRegistry.fnRecordAdoptedOwnerWithContainerId(sResource.clone(), identityResource.clone(),
            identityOwner, None, Some(sId.to_owned())).unwrap();
        let recordOwner = dictRegistry.frecordCaptureOwnership(&sResource, &identityResource).unwrap();
        let recordMember = dictRegistry.frecordBeginPipelineRun(&recordOwner, format!("task-{sName}"), &PipelineRun {
            sProjectRepoPath: sRepo.into(), sWorkflowName: format!("workflow-{sName}"),
            sWorkflowPath: format!("{sRepo}/project.json"), sRunId: format!("marker-{sName}"),
        }).unwrap();
        (recordOwner, recordMember)
    }

    #[test]
    fn fnReserveOneLiveSlotPerContainerAndRepositoryAcrossOwnerRows() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let sId = "d4".repeat(32);
        let (recordOwner, recordFirst) = ftAddLiveProject(&mut dictRegistry, &sId, "one", "/shared");
        let (recordPeer, _) = ftAddLiveProject(&mut dictRegistry, &sId, "two", "/distinct");
        let _ = ftAddLiveProject(&mut dictRegistry, &"a6".repeat(32), "elsewhere", "/shared");
        let recordRetry = PipelineRun {
            sProjectRepoPath: "/shared".into(), sWorkflowName: "changed".into(),
            sWorkflowPath: "/shared/project.json".into(), sRunId: "retry".into(),
        };
        assert!(matches!(dictRegistry.frecordBeginPipelineRun(&recordPeer, "proposal".into(), &recordRetry),
            Err(OwnershipRegistryError::DurableTaskBusy { .. })));
        assert!(matches!(dictRegistry.frecordBeginDurableTaskMember(
            &recordPeer, "proposal".into(), "run".into(), "pipeline-runs", "/shared"),
            Err(OwnershipRegistryError::DurableTaskBusy { .. })));
        assert_eq!(dictRegistry.flistCaptureContainerProjects(&recordOwner, &sId).unwrap().len(), 2);
        assert!(dictRegistry.fbFinishDurableTaskMember(&recordFirst));
        let recordNext = dictRegistry.frecordBeginPipelineRun(&recordPeer, "proposal".into(), &recordRetry).unwrap();
        assert!(!dictRegistry.fbFinishDurableTaskMember(&recordFirst));
        assert_eq!(dictRegistry.flistCaptureContainerProjects(&recordOwner, &sId).unwrap(), [
            ("workflow-two".into(), "/distinct".into()), ("changed".into(), "/shared".into()),
        ]);
        assert!(dictRegistry.fbFinishDurableTaskMember(&recordNext));
    }

    #[test]
    fn fnKeepOnlyProjectsFromTheSelectedContainerInRegistrationOrder() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let sId = "63".repeat(32);
        let sOther = "24".repeat(32);
        let (recordOwner, recordFirst) = ftAddLiveProject(&mut dictRegistry, &sId, "zulu", "/z");
        let (recordPeer, _) = ftAddLiveProject(&mut dictRegistry, &sId, "alpha", "/a");
        let _ = ftAddLiveProject(&mut dictRegistry, &sOther, &sId, "/unrelated");
        assert_eq!(dictRegistry.flistCaptureContainerProjects(&recordOwner, &sOther),
            Err(OwnershipRegistryError::WrongResource));
        assert_eq!(dictRegistry.flistCaptureContainerProjects(&recordOwner, &sId).unwrap(), [
            ("workflow-zulu".into(), "/z".into()), ("workflow-alpha".into(), "/a".into()),
        ]);
        assert!(dictRegistry.fbFinishDurableTaskMember(&recordFirst));
        assert_eq!(dictRegistry.flistCaptureContainerProjects(&recordPeer, &sId).unwrap(), [
            ("workflow-alpha".into(), "/a".into()),
        ]);
    }

    #[tokio::test]
    async fn fnRecheckSharingAndTheOwnerAfterTheInspection() {
        let sId = "c3".repeat(32);
        for sChange in ["finish", "replace", "transfer"] {
            let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
            let (recordOwner, recordMember) = ftAddLiveProject(&mut dictRegistry, &sId, "old", "/old");
            let lockRegistry = tokio::sync::Mutex::new(dictRegistry);
            let mut setFetched = BTreeSet::from([sId.clone()]);
            let (recordClient, recordEntered, recordRelease, taskProtocol) = ftStartGatedContainerProtocolFixture(vec![
                Some((200, r#"{"ApiVersion":"1.24"}"#.into())),
                Some((200, serde_json::json!({"Id":sId, "HostConfig":{"NanoCpus":500000000}}).to_string())),
            ]).await;
            let recordDocker = crate::dockerDaemon::frecordPrepareDockerReadClient(recordClient).await.unwrap();
            let mut futureNotice = std::pin::pin!(foptionaljsonReadConcurrentRunNotice(
                &recordDocker, &sId, &mut setFetched, &lockRegistry, &recordOwner, "/new"));
            tokio::select! {
                resultRequest = recordEntered => assert_eq!(resultRequest.unwrap(),
                    format!("GET /v1.24/containers/{sId}/json HTTP/1.1")),
                _ = &mut futureNotice => panic!("notice returned before refresh"),
            }
            {
                let mut lockCurrent = lockRegistry.try_lock().expect("inspection must leave the registry available");
                if sChange == "transfer" {
                    let identityNext = OwnershipIdentity::fidentityRecordOwnership(
                        LeaseIdentity::fidentityCreateLease("lease-old".into()),
                        LeaseIdentity::fidentityCreateLease("lease-next".into()),
                        LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal("8").unwrap()),
                        BrowserSessionIdentity::fidentityCreateSession("next-browser".into()),
                    );
                    lockCurrent.frecordReplaceAdoptedOwnership(&recordOwner, identityNext).unwrap();
                } else {
                    assert!(lockCurrent.fbFinishDurableTaskMember(&recordMember));
                    if sChange == "replace" {
                        let _ = ftAddLiveProject(&mut lockCurrent, &sId, "peer", "/peer");
                    }
                }
            }
            recordRelease.send(()).unwrap();
            let resultNotice = futureNotice.await;
            match sChange {
                "finish" => assert_eq!(resultNotice, Ok(None)),
                "transfer" => assert_eq!(resultNotice, Err(OwnershipRegistryError::StaleOwnership)),
                _ => {
                    let jsonNotice = resultNotice.unwrap().unwrap();
                    assert_eq!(jsonNotice["listRunningProjects"], serde_json::json!([
                        {"sWorkflowName":"workflow-peer","sProjectRepoPath":"/peer"}]));
                    assert_eq!(jsonNotice["dictContainerLimits"]["fCpuLimit"], 0.5);
                }
            }
            assert_eq!(flistFinishContainerProtocolFixture(taskProtocol).await.len(), 2);
        }
    }

    #[tokio::test]
    async fn fnShowOnlyFreshLimitsAcrossNoticeAndStateReads() {
        let sId = "19fa".repeat(16);
        let listReplies = vec![
            Some((200, r#"{"ApiVersion":"1.24"}"#.into())),
            Some((200, serde_json::json!({"Id":sId, "HostConfig":{"NanoCpus":3000000000_i64}}).to_string())),
            Some((200, serde_json::json!({"Id":sId, "HostConfig":{
                "CpuQuota":150000, "CpuPeriod":100000, "Memory":1342177280, "Binds":["unused"]}}).to_string())),
            Some((200, serde_json::json!({"Id":sId, "State":{"Running":true,"Status":"running"}}).to_string())),
            Some((200, serde_json::json!({"Id":sId, "HostConfig":{"NanoCpus":500000000}}).to_string())),
        ];
        let (recordClient, taskProtocol) = ftStartContainerProtocolFixture(listReplies).await;
        let recordDocker = crate::dockerDaemon::frecordPrepareDockerReadClient(recordClient).await.unwrap();
        let mut setFetched = BTreeSet::new();
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let (recordOwner, _) = ftAddLiveProject(&mut dictRegistry, &sId, "live", "/live");
        let (recordOther, _) = ftAddLiveProject(&mut dictRegistry, "name", "short", "/short");
        let lockRegistry = tokio::sync::Mutex::new(dictRegistry);
        assert!(foptionaljsonReadConcurrentRunNotice(
            &recordDocker, &sId, &mut setFetched, &lockRegistry, &recordOwner, "/live").await.unwrap().is_none());
        assert!(setFetched.is_empty());
        let jsonUnknown = foptionaljsonReadConcurrentRunNotice(
            &recordDocker, "name", &mut setFetched, &lockRegistry, &recordOther, "/new").await.unwrap().unwrap();
        assert_eq!(jsonUnknown["dictContainerLimits"], serde_json::json!({"fCpuLimit":null,"fMemoryGigabytes":null}));
        assert!(setFetched.is_empty());
        let jsonFirst = foptionaljsonReadConcurrentRunNotice(
            &recordDocker, &sId, &mut setFetched, &lockRegistry, &recordOwner, "/new").await.unwrap().unwrap();
        assert_eq!(jsonFirst["dictContainerLimits"], serde_json::json!({"fCpuLimit":1.5, "fMemoryGigabytes":1.25}));
        assert!(!jsonFirst.to_string().contains("unused"));
        assert!(setFetched.contains(&sId));
        let recordState = frecordReloadDockerContainer(&recordDocker, &sId, &mut setFetched).await.ok().unwrap();
        assert!(matches!(recordState, DockerContainerObservation::Present(recordSnapshot) if recordSnapshot.bReportedRunning));
        let jsonNext = foptionaljsonReadConcurrentRunNotice(
            &recordDocker, &sId, &mut setFetched, &lockRegistry, &recordOwner, "/new").await.unwrap().unwrap();
        assert_eq!(jsonNext["dictContainerLimits"], serde_json::json!({"fCpuLimit":0.5, "fMemoryGigabytes":null}));
        let saRequests = flistFinishContainerProtocolFixture(taskProtocol).await;
        assert_eq!(saRequests[1..], vec![format!("GET /v1.24/containers/{sId}/json HTTP/1.1"); 4]);
    }

    #[tokio::test]
    async fn fnKeepTheNoticeAndWithholdUnconfirmedLimitsAtBothInspections() {
        let sId = "1a".repeat(32);
        let sOther = "2b".repeat(32);
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let (recordOwner, _) = ftAddLiveProject(&mut dictRegistry, &sId, "other", "/other");
        let lockRegistry = tokio::sync::Mutex::new(dictRegistry);
        let sCurrent = serde_json::json!({"Id":sId, "HostConfig":{"Memory":1073741824}}).to_string();
        for (iStatus, sReply) in [
            (200, serde_json::json!({"Id":sOther,"HostConfig":{"Memory":1073741824}}).to_string()),
            (200, r#"{"HostConfig":{"NanoCpus":500000000}}"#.to_owned()),
            (404, r#"{"message":"gone"}"#.to_owned()), (500, r#"{"message":"unavailable"}"#.to_owned()),
        ] {
            for bOnRefresh in [false, true] {
                let mut listReplies = vec![Some((200, r#"{"ApiVersion":"1.24"}"#.into()))];
                if bOnRefresh { listReplies.push(Some((200, sCurrent.clone()))); }
                listReplies.push(Some((iStatus, sReply.clone())));
                let (recordClient, taskProtocol) = ftStartContainerProtocolFixture(listReplies).await;
                let recordDocker = crate::dockerDaemon::frecordPrepareDockerReadClient(recordClient).await.unwrap();
                let mut setFetched = BTreeSet::new();
                let jsonNotice = foptionaljsonReadConcurrentRunNotice(
                    &recordDocker, &sId, &mut setFetched, &lockRegistry, &recordOwner, "/new").await.unwrap().unwrap();
                assert_eq!(jsonNotice["dictContainerLimits"], serde_json::json!({"fCpuLimit":null,"fMemoryGigabytes":null}));
                assert_eq!(jsonNotice["iRunningProjectCount"], 1);
                assert_eq!(setFetched.contains(&sId), bOnRefresh);
                let saRequests = flistFinishContainerProtocolFixture(taskProtocol).await;
                assert_eq!(saRequests[1..], vec![format!("GET /v1.24/containers/{sId}/json HTTP/1.1");
                    1 + usize::from(bOnRefresh)]);
            }
        }
    }

    #[tokio::test]
    async fn fnRefreshAfterAMissingLimitReplyButFetchAgainAfterAMissingState() {
        let sId = "a2".repeat(32);
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let (recordOwner, _) = ftAddLiveProject(&mut dictRegistry, &sId, "other", "/other");
        let lockRegistry = tokio::sync::Mutex::new(dictRegistry);
        let sCurrent = serde_json::json!({"Id":sId, "HostConfig":{"NanoCpus":2000000000}}).to_string();
        let sMissing = r#"{"message":"gone"}"#;
        let (recordClient, taskProtocol) = ftStartContainerProtocolFixture(vec![
            Some((200, r#"{"ApiVersion":"1.24"}"#.into())),
            Some((200, sCurrent.clone())), Some((404, sMissing.into())),
            Some((200, sCurrent.clone())), Some((404, sMissing.into())),
            Some((200, sCurrent.clone())), Some((200, sCurrent)),
        ]).await;
        let recordDocker = crate::dockerDaemon::frecordPrepareDockerReadClient(recordClient).await.unwrap();
        let mut setFetched = BTreeSet::new();
        for (iIndex, jsonExpected) in [serde_json::Value::Null, serde_json::json!(2.0), serde_json::json!(2.0)]
            .into_iter().enumerate()
        {
            let jsonNotice = foptionaljsonReadConcurrentRunNotice(
                &recordDocker, &sId, &mut setFetched, &lockRegistry, &recordOwner, "/new").await.unwrap().unwrap();
            assert_eq!(jsonNotice["dictContainerLimits"]["fCpuLimit"], jsonExpected);
            if iIndex == 1 {
                assert!(matches!(frecordReloadDockerContainer(&recordDocker, &sId, &mut setFetched).await,
                    Ok(DockerContainerObservation::Absent { .. })));
                assert!(setFetched.is_empty());
            }
        }
        let saRequests = flistFinishContainerProtocolFixture(taskProtocol).await;
        assert_eq!(saRequests[1..], vec![format!("GET /v1.24/containers/{sId}/json HTTP/1.1"); 6]);
    }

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
        let (recordDocker, _, taskProtocol) = ftStartContainerProtocolWithOptions(listReplies, false, None, None).await;
        (recordDocker, taskProtocol)
    }

    pub(crate) async fn ftStartGatedContainerProtocolFixture(
        listReplies: Vec<Option<(u64, String)>>,
    ) -> (Docker, oneshot::Receiver<String>, oneshot::Sender<()>, tokio::task::JoinHandle<Vec<String>>) {
        let (recordEntered, recordWaitEntered) = oneshot::channel();
        let (recordRelease, recordWaitRelease) = oneshot::channel();
        let (recordDocker, _, taskProtocol) =
            ftStartContainerProtocolWithOptions(listReplies, false, Some((recordEntered, recordWaitRelease)), None).await;
        (recordDocker, recordWaitEntered, recordRelease, taskProtocol)
    }

    async fn ftStartContainerProtocolWithOptions(
        listReplies: Vec<Option<(u64, String)>>, bTruncateFinalBody: bool,
        mut optionaltFinalReplyGate: Option<(oneshot::Sender<String>, oneshot::Receiver<()>)>,
        mut optionalrecordClaimFinished: Option<oneshot::Receiver<()>>,
    ) -> (Docker, u16, tokio::task::JoinHandle<Vec<String>>) {
        let (recordDocker, recordListener) = ftBindContainerProtocolFixture().await;
        let iPort = recordListener.local_addr().unwrap().port();
        let taskProtocol = tokio::spawn(async move {
            let mut saRequests = Vec::new();
            let iReplyCount = listReplies.len();
            for (iIndex, optionaltReply) in listReplies.into_iter().enumerate() {
                let futureAccept = tokio::time::timeout(Duration::from_secs(5), recordListener.accept());
                let resultAccept = if let Some(recordClaimFinished) = optionalrecordClaimFinished.as_mut() {
                    tokio::select! {
                        biased;
                        resultAccept = futureAccept => resultAccept,
                        resultFinished = recordClaimFinished => {
                            resultFinished.expect("claim observation completed");
                            return saRequests;
                        }
                    }
                } else {
                    futureAccept.await
                };
                let (mut recordSocket, _) = resultAccept.expect("bounded inspection accept").expect("inspection socket");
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
            if let Some(recordClaimFinished) = optionalrecordClaimFinished {
                tokio::select! {
                    biased;
                    _ = recordListener.accept() => panic!("a claim sent an unexpected request"),
                    resultFinished = recordClaimFinished => resultFinished.expect("claim observation completed"),
                }
            }
            saRequests
        });
        (recordDocker, iPort, taskProtocol)
    }

    pub(crate) const S_CLAIM_FIRST_ID: &str = "a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4a4";
    pub(crate) const S_CLAIM_SECOND_ID: &str = "b5b5b5b5b5b5b5b5b5b5b5b5b5b5b5b5b5b5b5b5b5b5b5b5b5b5b5b5b5b5b5b5";
    const S_CLAIM_FIRST_IMAGE_ID: &str = "c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6c6";
    const S_CLAIM_SECOND_IMAGE_ID: &str = "d7d7d7d7d7d7d7d7d7d7d7d7d7d7d7d7d7d7d7d7d7d7d7d7d7d7d7d7d7d7d7d7";

    async fn ftObserveRunningClaimFixture(
        listReplies: Vec<Option<(u64, String)>>,
    ) -> (Result<Option<String>, DockerContainerReadError>, Vec<String>) {
        let (recordFinished, recordWaitFinished) = oneshot::channel();
        let (recordDocker, _, taskProtocol) = ftStartContainerProtocolWithOptions(
            listReplies, false, None, Some(recordWaitFinished)).await;
        let resultClaim = tokio::time::timeout(Duration::from_secs(10),
            foptionalsResolveRunningContainerId(recordDocker, "fixture.claim")).await.unwrap();
        let _ = recordFinished.send(());
        (resultClaim, flistFinishContainerProtocolFixture(taskProtocol).await)
    }

    pub(crate) fn ftPrepareRunningClaimFixture(
        optionalsFirstName: Option<&str>, sSecondName: &str, bUntagged: bool,
    ) -> (Vec<Option<(u64, String)>>, Vec<String>) {
        let mut listReplies = vec![
            Some((200, r#"{"ApiVersion":"1.24"}"#.into())),
            Some((200, serde_json::json!([
                {"Id": S_CLAIM_FIRST_ID, "Names": ["/fixtureXclaim"], "ImageID": "unused-first-image"},
                {"Id": S_CLAIM_SECOND_ID, "Names": ["/fixture.claim"], "ImageID": "unused-second-image"},
            ]).to_string())),
        ];
        let mut saPaths = Vec::new();
        for (sContainerId, optionalsName, sImageId) in [(S_CLAIM_FIRST_ID, optionalsFirstName, S_CLAIM_FIRST_IMAGE_ID),
            (S_CLAIM_SECOND_ID, Some(sSecondName), S_CLAIM_SECOND_IMAGE_ID)]
        {
            saPaths.push(format!("/containers/{sContainerId}/json"));
            listReplies.push(Some((200, serde_json::json!({"Id": sContainerId, "Name": optionalsName,
                "Image": format!("sha256:{sImageId}")}).to_string())));
        }
        for sImageId in [S_CLAIM_FIRST_IMAGE_ID, S_CLAIM_SECOND_IMAGE_ID] {
            let saTags = if bUntagged { Vec::new() } else { vec!["fixture:latest"] };
            let sReply = serde_json::json!({"Id": format!("sha256:{sImageId}"), "RepoTags": saTags}).to_string();
            for _ in 0..3 {
                saPaths.push(format!("/images/{sImageId}/json"));
                listReplies.push(Some((200, sReply.clone())));
            }
        }
        (listReplies, saPaths)
    }

    pub(crate) fn fnRequireRunningClaimRequests(saRequests: &[String], saPaths: &[String]) {
        assert_eq!(saRequests.len(), saPaths.len() + 2);
        assert_eq!(saRequests[0], "GET /version HTTP/1.1");
        let mut iterRequest = saRequests[1].split_whitespace();
        assert_eq!(iterRequest.next(), Some("GET"));
        let recordUri = iterRequest.next().unwrap().parse().unwrap();
        assert_eq!(iterRequest.next(), Some("HTTP/1.1"));
        let axum::extract::Query(dictQuery) = axum::extract::Query::<HashMap<String, String>>::try_from_uri(&recordUri).unwrap();
        assert_eq!(recordUri.path(), "/v1.24/containers/json");
        assert_eq!(dictQuery.get("all").map(String::as_str), Some("false"));
        let jsonFilters: serde_json::Value = serde_json::from_str(&dictQuery["filters"]).unwrap();
        assert_eq!(jsonFilters, serde_json::json!({"status": ["running"]}));
        for (sRequest, sPath) in saRequests[2..].iter().zip(saPaths) {
            assert_eq!(*sRequest, format!("GET /v1.24{sPath} HTTP/1.1"));
        }
    }

    #[tokio::test]
    async fn fnSweepHistoryOnlyAfterTheFinalImageAndCurrentHostLookup() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let _ = ftAddLiveProject(&mut dictRegistry, S_CLAIM_FIRST_ID, "first", "/one");
        let _ = ftAddLiveProject(&mut dictRegistry, S_CLAIM_SECOND_ID, "second", "/two");
        let sAbsent = "31".repeat(32);
        let sHost = "82".repeat(32);
        let (_, recordMember) = ftAddLiveProject(&mut dictRegistry, &sAbsent, "stopped", "/old");
        let _ = ftAddLiveProject(&mut dictRegistry, &sHost, "host", "/host");
        let lockRegistry = tokio::sync::Mutex::new(dictRegistry);
        let (listReplies, saPaths) = ftPrepareRunningClaimFixture(Some("/first"), "/second", false);
        let (recordDocker, recordEntered, recordRelease, taskProtocol) = ftStartGatedContainerProtocolFixture(listReplies).await;
        let (recordSendHosts, mut recordHosts) = oneshot::channel();
        let mut futureSweep = std::pin::pin!(fsetSweepPipelineHistory(recordDocker, &lockRegistry,
            || recordHosts.try_recv().expect("host lookup must follow the complete inventory")));
        tokio::select! {
            resultRequest = recordEntered => assert_eq!(resultRequest.unwrap(),
                format!("GET /v1.24/images/{S_CLAIM_SECOND_IMAGE_ID}/json HTTP/1.1")),
            _ = &mut futureSweep => panic!("sweep returned before final image inspection"),
        }
        {
            let lockCurrent = lockRegistry.try_lock().expect("Docker read must leave registry available");
            assert_eq!(lockCurrent.foptionaltBorrowLastPipelineRun(&sAbsent, "/old"), Some(("/old", "/old/project.json")));
        }
        recordSendHosts.send(BTreeSet::from([sHost.clone()])).unwrap();
        recordRelease.send(()).unwrap();
        assert_eq!(futureSweep.await, Ok(BTreeSet::from([sAbsent.clone()])));
        fnRequireRunningClaimRequests(&flistFinishContainerProtocolFixture(taskProtocol).await, &saPaths);
        let mut lockCurrent = lockRegistry.lock().await;
        assert_eq!(lockCurrent.foptionaltBorrowLastPipelineRun(&sAbsent, "/old"), None);
        assert_eq!(lockCurrent.foptionaltBorrowLastPipelineRun(&sHost, "/host"), Some(("/host", "/host/project.json")));
        assert!(lockCurrent.fbFinishDurableTaskMember(&recordMember));
    }

    #[tokio::test]
    async fn fnLeaveHistoryIntactOnFailedListingsAndClearItOnConfirmedAbsence() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let (_, recordMember) = ftAddLiveProject(&mut dictRegistry, S_CREATED_CONTAINER_ID, "stopped", "/old");
        assert!(dictRegistry.fbFinishDurableTaskMember(&recordMember));
        let lockRegistry = tokio::sync::Mutex::new(dictRegistry);
        let (mut listReplies, saPaths) = ftPrepareRunningClaimFixture(None, "/second", true);
        *listReplies.last_mut().unwrap() = Some((500, r#"{"message":"unavailable"}"#.into()));
        let (recordDocker, taskProtocol) = ftStartContainerProtocolFixture(listReplies).await;
        assert_eq!(fsetSweepPipelineHistory(recordDocker, &lockRegistry, BTreeSet::new).await,
            Err(DockerContainerReadError::Inspection));
        fnRequireRunningClaimRequests(&flistFinishContainerProtocolFixture(taskProtocol).await, &saPaths);
        for (sReply, bComplete) in [("[", false), ("[]", true)] {
            assert_eq!(lockRegistry.lock().await.foptionaltBorrowLastPipelineRun(S_CREATED_CONTAINER_ID, "/old"),
                Some(("/old", "/old/project.json")));
            let (recordDocker, taskProtocol) = ftStartContainerProtocolFixture(vec![
                Some((200, r#"{"ApiVersion":"1.24"}"#.into())), Some((200, sReply.into())),
            ]).await;
            let resultSweep = fsetSweepPipelineHistory(recordDocker, &lockRegistry, BTreeSet::new).await;
            if bComplete {
                assert_eq!(resultSweep, Ok(BTreeSet::from([S_CREATED_CONTAINER_ID.to_owned()])));
            } else {
                assert_eq!(resultSweep, Err(DockerContainerReadError::Inspection));
            }
            fnRequireRunningClaimRequests(&flistFinishContainerProtocolFixture(taskProtocol).await, &[]);
        }
        assert_eq!(lockRegistry.lock().await.foptionaltBorrowLastPipelineRun(S_CREATED_CONTAINER_ID, "/old"), None);
    }

    #[tokio::test]
    async fn fnRefuseRunningStartBeforeReadingTheProjectOrItsBuildTag() {
        let sName = ResourceName::fsCreate("fixture.claim".into());
        let (listReplies, saPaths) = ftPrepareRunningClaimFixture(Some("/fixtureXclaim"), "/fixture.claim", false);
        let (recordFinished, recordWait) = oneshot::channel();
        let (recordDocker, _, taskProtocol) = ftStartContainerProtocolWithOptions(listReplies, false, None, Some(recordWait)).await;
        let recordPrepared = crate::dockerDaemon::frecordPrepareDockerReadClient(recordDocker).await.unwrap();
        let recordRefusal = foptionalrecordProbeStartRefusal::<DockerContainerReadError, _, _>(
            &sName, Some(&recordPrepared), async { panic!("unexpected project lookup") },
            foptionaltRejectImageLookup, JournalIntegerDigitPolicy::frecordCreate(4300).unwrap(),
        ).await.unwrap().unwrap();
        let _ = recordFinished.send(());
        fnRequireRunningClaimRequests(&flistFinishContainerProtocolFixture(taskProtocol).await, &saPaths);
        assert_eq!(recordRefusal, DockerStartRefusal::AlreadyRunning(sName));
        let sMessage = "Container 'fixture.claim' is already running, so there is nothing to start. \
            Open it from the dashboard, or stop it first if you mean to start a fresh one.";
        crate::nativeBootstrapHttp::fnRequireStartPostReply("", move ||
            crate::nativeBootstrapHttp::frecordBuildDockerStartRefusal(&recordRefusal), "fixture.claim", 409,
            serde_json::json!({"sName":"fixture.claim", "sMessage":sMessage, "detail":{"sMessage":sMessage}})).await;
    }

    async fn foptionaltRejectImageLookup(sTag: String) -> Option<(u16, String)> {
        panic!("unexpected image lookup for {sTag}")
    }

    #[tokio::test]
    async fn fnOfferBuildOnStartOnlyForAnExplicitlyMissingLocalImage() {
        let sName = ResourceName::fsCreate("fixture.claim".into());
        let sMessage = "The image for 'fixture.claim' has not been built yet, so there is nothing to start. \
            Click its tile to build it, or choose Rebuild from its ⋮ menu.";
        for (bListAnswered, optionaltImage, bTruncate, bMissing) in [
            (false, None, false, false),
            (true, Some((404, r#"{"message":"No such object"}"#)), false, false),
            (true, Some((404, r#"{"message":"fixture.claim: No such image"}"#)), false, true),
            (true, Some((404, r#"{"message":"not found: does not exist or no pull access"}"#)), false, true),
            (true, Some((404, r#"{"message":"repository does not exist"}"#)), false, true),
            (true, Some((404, r#"{"message":"was found but does not match the specified platform"}"#)), false, true),
            (true, Some((500, r#"{"message":"No such image"}"#)), false, false),
            (true, Some((200, r#"{"RepoTags":["fixture.claim:latest"]}"#)), false, false),
            (false, Some((404, r#"{"message":"No such image: fixture.claim:latest"}"#)), false, true),
            (true, Some((404, r#"{"error":"No such image"}"#)), false, false),
            (true, Some((404, r#"{"message":"{\"error\":\"No such image\"}"}"#)), false, true),
            (true, Some((404, r#"["No such image"]"#)), false, false),
            (true, Some((404, r#"{"message":"No such image"}"#)), false, true),
            (true, Some((404, r#"{"message":["No such image"]}"#)), false, false),
            (true, Some((404, "NO SUCH IMAGE")), false, true),
            (true, Some((404, r#"{"message":"No such image"}"#)), true, false),
        ] {
            let listReplies = vec![Some((200, r#"{"ApiVersion":"1.24"}"#.into())),
                bListAnswered.then(|| (200, "[]".into())), optionaltImage.map(|(iCode, sBody)| (iCode, sBody.into()))];
            let (recordDocker, iPort, taskProtocol) = ftStartContainerProtocolWithOptions(listReplies, bTruncate, None, None).await;
            let recordPrepared = crate::dockerDaemon::frecordPrepareDockerReadClient(recordDocker).await.unwrap();
            let optionalrecordRefusal = foptionalrecordProbeStartRefusal::<DockerContainerReadError, _, _>(
                &sName, Some(&recordPrepared), async { Ok(Some(serde_json::json!({"sMode":"container"}))) },
                |sTag| async move {
                    let (iStatus, _, baBody) = crate::nativeBootstrapHttp::foptionaltSendToPath("GET", iPort,
                        &format!("127.0.0.1:{iPort}"), &format!("/v1.24/images/{sTag}/json"), &[], &[]).await?;
                    Some((iStatus, String::from_utf8(baBody).unwrap()))
                }, JournalIntegerDigitPolicy::frecordCreate(4300).unwrap(),
            ).await.unwrap();
            fnRequireRunningClaimRequests(&flistFinishContainerProtocolFixture(taskProtocol).await,
                &["/images/fixture.claim:latest/json".into()]);
            assert_eq!(optionalrecordRefusal, bMissing.then(|| DockerStartRefusal::MissingImage(sName.clone())),
                "{optionaltImage:?}");
            if let Some(recordRefusal) = optionalrecordRefusal {
                crate::nativeBootstrapHttp::fnRequireStartPostReply("", move ||
                    crate::nativeBootstrapHttp::frecordBuildDockerStartRefusal(&recordRefusal), "fixture.claim", 409,
                    serde_json::json!({"sName":"fixture.claim", "sMessage":sMessage, "sAction":"build",
                        "detail":{"sMessage":sMessage, "sAction":"build"}})).await;
            }
        }
    }

    #[test]
    fn fnNeverOfferBuildForAReplyNestedBeyondTheLimit() {
        let recordPolicy = JournalIntegerDigitPolicy::frecordCreate(4300).unwrap();
        let fsNest = |iArrays: usize| format!(
            r#"{{"message":"No such image","detail":{}{}}}"#, "[".repeat(iArrays), "]".repeat(iArrays));
        assert!(fbReportsMissingImage(&fsNest(126), recordPolicy));
        for iArrays in [127, 975, 2000] { assert!(!fbReportsMissingImage(&fsNest(iArrays), recordPolicy), "{iArrays}"); }
        assert!(serde_json::from_str::<serde_json::Value>(&fsNest(126)).is_ok());
        assert!(serde_json::from_str::<serde_json::Value>(&fsNest(127)).is_err());
        assert!(!fbReportsMissingImage(&format!("No such image {}", "[".repeat(200)), recordPolicy));
        let sQuoted = format!(r#"{{"message":"No such image \"{}"}}"#, "[".repeat(500));
        assert!(fbReportsMissingImage(&sQuoted, recordPolicy));
    }

    #[tokio::test]
    async fn fnSkipStartBuildLookupForArchiveAndUnavailableDaemonAndPropagateRegistryErrors() {
        let sName = ResourceName::fsCreate("fixture.claim".into());
        let (recordFinished, recordWait) = oneshot::channel();
        let (recordDocker, _, taskProtocol) = ftStartContainerProtocolWithOptions(
            vec![Some((200, r#"{"ApiVersion":"1.24"}"#.into())), Some((200, "[]".into()))], false, None, Some(recordWait)).await;
        let recordPrepared = crate::dockerDaemon::frecordPrepareDockerReadClient(recordDocker).await.unwrap();
        let recordPolicy = JournalIntegerDigitPolicy::frecordCreate(4300).unwrap();
        let resultArchive = foptionalrecordProbeStartRefusal::<DockerContainerReadError, _, _>(
            &sName, Some(&recordPrepared), async { Ok(Some(serde_json::json!({"dictImageSource":{"sSource":"archive"}}))) },
            foptionaltRejectImageLookup, recordPolicy,
        ).await;
        let _ = recordFinished.send(());
        fnRequireRunningClaimRequests(&flistFinishContainerProtocolFixture(taskProtocol).await, &[]);
        assert_eq!(resultArchive, Ok(None));
        assert_eq!(foptionalrecordProbeStartRefusal::<DockerContainerReadError, _, _>(
            &sName, None, async { Ok(None) }, foptionaltRejectImageLookup, recordPolicy).await, Ok(None));
        assert_eq!(foptionalrecordProbeStartRefusal(&sName, None, async { Err(DockerContainerReadError::Configuration) },
            foptionaltRejectImageLookup, recordPolicy).await, Err(DockerContainerReadError::Configuration));
        assert_eq!(foptionalrecordProbeStartRefusal::<DockerContainerReadError, _, _>(
            &ResourceName::fsCreate("bad/name".into()), None, async { panic!("unexpected registry lookup") },
            foptionaltRejectImageLookup, recordPolicy).await,
            Err(DockerContainerReadError::InvalidName));
    }

    #[tokio::test]
    async fn fnRejectAContainerAppearingOrDisappearingDuringAClaimRetry() {
        let sName = ResourceName::fsCreate("fixture.claim".into());
        for (sBefore, sAfter, recordExpected) in [
            ("/peer", "/fixture.claim", ClaimContainerResolution::Running(S_CLAIM_FIRST_ID.into())),
            ("/fixture.claim", "/peer", ClaimContainerResolution::Absent),
        ] {
            let (listReplies, saPaths) = ftPrepareRunningClaimFixture(Some(sBefore), "/fixtureXclaim", false);
            let (recordDocker, taskProtocol) = ftStartContainerProtocolFixture(listReplies).await;
            let recordInitial = ClaimTargetObservation::frecordObserve(
                sName.clone(), ClaimProjectMode::Container(Some(recordDocker)),
            ).await.unwrap();
            fnRequireRunningClaimRequests(&flistFinishContainerProtocolFixture(taskProtocol).await, &saPaths);

            let (listReplies, saPaths) = ftPrepareRunningClaimFixture(Some(sAfter), "/fixtureXclaim", false);
            let (recordDocker, taskProtocol) = ftStartContainerProtocolFixture(listReplies).await;
            let errorChange = recordInitial.frecordReobserve(
                &sName, ClaimProjectMode::Container(Some(recordDocker)),
            ).await.unwrap_err();
            assert_eq!(errorChange, ClaimTargetChange::ContainerId(recordExpected));
            fnRequireRunningClaimRequests(&flistFinishContainerProtocolFixture(taskProtocol).await, &saPaths);
        }
    }

    #[tokio::test]
    async fn fnKeepDifferentDiagnosesForTheEmptyClaimIdAcrossARetry() {
        let sName = ResourceName::fsCreate("fixture.claim".into());
        let recordUnavailable = ClaimTargetObservation::frecordObserve(
            sName.clone(), ClaimProjectMode::Container(None),
        ).await.unwrap();
        assert_eq!(recordUnavailable.frecordBorrowResolution(), &ClaimContainerResolution::DockerUnavailable);
        for (iStatus, sReply, recordExpected) in [
            (200, "[]", ClaimContainerResolution::Absent),
            (500, r#"{"message":"fixture unavailable"}"#, ClaimContainerResolution::Unanswered(DockerContainerReadError::Inspection)),
        ] {
            let (recordDocker, taskProtocol) = ftStartContainerProtocolFixture(vec![
                Some((200, r#"{"ApiVersion":"1.24"}"#.into())), Some((iStatus, sReply.into())),
            ]).await;
            let recordCurrent = recordUnavailable.frecordReobserve(
                &sName, ClaimProjectMode::Container(Some(recordDocker)),
            ).await.unwrap();
            assert_eq!(recordCurrent.frecordBorrowResolution(), &recordExpected);
            assert_eq!(recordCurrent.foptionalsBorrowClaimId(), None);
            fnRequireRunningClaimRequests(&flistFinishContainerProtocolFixture(taskProtocol).await, &[]);
        }
    }

    #[tokio::test]
    async fn fnResolveTheFirstLiteralClaimNameAfterReadingEveryRunningContainerAndImage() {
        for (optionalsFirstName, sSecondName, bUntagged, optionalsExpected) in [
            (Some("/fixture.claim"), "/fixtureXclaim", false, Some(S_CLAIM_FIRST_ID)),
            (Some("/fixtureXclaim"), "fixture.claim", false, Some(S_CLAIM_SECOND_ID)),
            (Some("/fixture.claim"), "/fixture.claim", false, Some(S_CLAIM_FIRST_ID)),
            (Some("/fixture.claim"), "/fixtureXclaim", true, Some(S_CLAIM_FIRST_ID)),
            (None, "/fixture.claim", false, Some(S_CLAIM_SECOND_ID)),
            (Some("/fixture.claim.more"), "/fixtureXclaim", false, None),
        ] {
            let (listReplies, saPaths) = ftPrepareRunningClaimFixture(optionalsFirstName, sSecondName, bUntagged);
            let (resultClaim, saRequests) = ftObserveRunningClaimFixture(listReplies).await;
            assert_eq!(resultClaim, Ok(optionalsExpected.map(str::to_owned)));
            fnRequireRunningClaimRequests(&saRequests, &saPaths);
        }
    }

    #[tokio::test]
    async fn fnWithholdTheClaimIdWhenTheRunningListingCannotComplete() {
        for (iFailure, iStatus) in [(2, 404), (3, 404), (4, 404), (5, 500), (6, 500), (7, 500), (8, 500), (9, 500)] {
            let (mut listReplies, saPaths) = ftPrepareRunningClaimFixture(Some("/fixture.claim"), "/fixtureXclaim", false);
            listReplies.truncate(iFailure + 1);
            listReplies[iFailure] = Some((iStatus, r#"{"message":"fixture unavailable"}"#.into()));
            let (resultClaim, saRequests) = ftObserveRunningClaimFixture(listReplies).await;
            assert_eq!(resultClaim, Err(DockerContainerReadError::Inspection));
            fnRequireRunningClaimRequests(&saRequests, &saPaths[..iFailure - 1]);
        }
        for (optionaltReply, resultExpected) in [(Some((200, "[]".into())), Ok(None)),
            (Some((200, "null".into())), Err(DockerContainerReadError::Inspection)),
            (Some((500, r#"{"message":"fixture unavailable"}"#.into())), Err(DockerContainerReadError::Inspection)),
            (None, Err(DockerContainerReadError::Inspection))]
        {
            let (resultClaim, saRequests) = ftObserveRunningClaimFixture(vec![
                Some((200, r#"{"ApiVersion":"1.24"}"#.into())), optionaltReply,
            ]).await;
            assert_eq!(resultClaim, resultExpected);
            fnRequireRunningClaimRequests(&saRequests, &[]);
        }
    }

    #[tokio::test]
    async fn fnRefuseMissingOrChangedRunningContainerIdsBeforeReadingImages() {
        for (optionalsListedId, optionalsInspectedId, errorExpected) in [
            (None, None, DockerContainerReadError::InspectionIdentityMissing),
            (Some(""), None, DockerContainerReadError::Inspection),
            (Some("../other"), None, DockerContainerReadError::Inspection),
            (Some(&S_CLAIM_FIRST_ID[..63]), None, DockerContainerReadError::Inspection),
            (Some(S_CLAIM_FIRST_ID), None, DockerContainerReadError::InspectionIdentityMissing),
            (Some(S_CLAIM_FIRST_ID), Some(S_CLAIM_SECOND_ID), DockerContainerReadError::InspectionIdentityMismatch),
        ] {
            let mut listReplies = vec![Some((200, r#"{"ApiVersion":"1.24"}"#.into())),
                Some((200, serde_json::json!([{"Id": optionalsListedId}]).to_string()))];
            let mut saPaths = Vec::new();
            if optionalsListedId == Some(S_CLAIM_FIRST_ID) {
                saPaths.push(format!("/containers/{S_CLAIM_FIRST_ID}/json"));
                listReplies.push(Some((200, serde_json::json!({"Id": optionalsInspectedId, "Name": "/fixture.claim",
                    "Image": format!("sha256:{S_CLAIM_FIRST_IMAGE_ID}")}).to_string())));
            }
            let (resultClaim, saRequests) = ftObserveRunningClaimFixture(listReplies).await;
            assert_eq!(resultClaim, Err(errorExpected));
            fnRequireRunningClaimRequests(&saRequests, &saPaths);
        }
    }

    #[tokio::test]
    async fn fnRefuseUnsafeClaimImageReferencesAndMissingDisplayFacts() {
        for (iChangedReply, iLastReply, jsonReply, bUntagged) in [
            (2, 3, serde_json::json!({"Id": S_CLAIM_FIRST_ID, "Name": "/fixture.claim", "Image": "sha256:../../other"}), false),
            (2, 3, serde_json::json!({"Id": S_CLAIM_FIRST_ID, "Name": "/fixture.claim", "Image": S_CLAIM_FIRST_IMAGE_ID}), false),
            (2, 3, serde_json::json!({"Id": S_CLAIM_FIRST_ID, "Name": "/fixture.claim"}), false),
            (5, 5, serde_json::json!({"Id": S_CLAIM_FIRST_IMAGE_ID, "RepoTags": []}), false),
            (5, 5, serde_json::json!({"RepoTags": []}), true),
        ] {
            let (mut listReplies, saPaths) = ftPrepareRunningClaimFixture(Some("/fixture.claim"), "/fixtureXclaim", bUntagged);
            listReplies.truncate(iLastReply + 1);
            listReplies[iChangedReply] = Some((200, jsonReply.to_string()));
            let (resultClaim, saRequests) = ftObserveRunningClaimFixture(listReplies).await;
            assert_eq!(resultClaim, Err(DockerContainerReadError::Inspection));
            fnRequireRunningClaimRequests(&saRequests, &saPaths[..iLastReply - 1]);
        }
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
        let (recordDocker, _, taskProtocol) = ftStartContainerProtocolWithOptions(vec![
            Some((200, r#"{"ApiVersion":"1.24"}"#.into())), Some((200, "[]".into())),
        ], true, None, None).await;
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
            let futureClaim = foptionalsResolveRunningContainerId(recordDocker.clone(), sInvalid);
            tokio::pin!(futureClaim);
            assert_eq!(futures_util::poll!(&mut futureClaim),
                std::task::Poll::Ready(Err(DockerContainerReadError::InvalidName)));
            for recordMode in [ClaimProjectMode::Host, ClaimProjectMode::Container(None),
                ClaimProjectMode::Container(Some(recordDocker.clone()))]
            {
                let futureTarget = ClaimTargetObservation::frecordObserve(ResourceName::fsCreate(sInvalid.into()), recordMode);
                tokio::pin!(futureTarget);
                assert!(matches!(futures_util::poll!(&mut futureTarget),
                    std::task::Poll::Ready(Err(DockerContainerReadError::InvalidName))));
            }
        }
        let recordClaimTarget = ClaimTargetObservation::frecordObserve(
            ResourceName::fsCreate("fixture.claim".into()), ClaimProjectMode::Host,
        ).await.unwrap();
        let sOtherName = ResourceName::fsCreate("other-claim".into());
        let futureRetry = recordClaimTarget.frecordReobserve(&sOtherName, ClaimProjectMode::Container(Some(recordDocker)));
        tokio::pin!(futureRetry);
        assert!(matches!(futures_util::poll!(&mut futureRetry), std::task::Poll::Ready(Err(ClaimTargetChange::Name))));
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
