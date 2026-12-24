//! Existing-file registry and canonical-flock preparation, without production admission.
#![forbid(unsafe_code)]

use std::fmt;
use std::fs::{self, File, Metadata};
use std::io::{self, Read, Seek, SeekFrom, Write};
use std::os::fd::{AsRawFd, IntoRawFd};
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::{Duration, Instant};
use vaibify_domain::resourceIdentity::{ResourceId, ResourceName};
use crate::browserBootstrap::{BrowserBootstrapEngine, QuitAdmissionGateError};
use crate::dockerContainerRead::{ClaimProjectMode, ClaimTargetChange, ClaimTargetObservation};
use crate::journalDiskCapture::{
    frecordCaptureFromRetainedRoot, frecordClassifyJournalSnapshot, ftOpenFreshRoot,
    operatingSystem as diskSystem, ConfiguredJournalRoot, JournalDiskCapture,
    JournalDiskLeaf, JournalDiskReadFailure, JournalDiskSnapshot,
};
use crate::journalJsonNumber::JournalIntegerDigitPolicy;
use crate::journalResourceLease::operatingSystem::fnAcquireCanonicalLock;
use crate::journalDiskStore::ffileCreateExclusiveLeaf;
use crate::journalSnapshotClassification::JournalJsonDiagnosticProfile;

pub(crate) mod lifecycleLock;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum ResourceAcquisitionRefusal {
    InvalidResource, PythonRegistered, AmbiguousRegistry, InvalidHolder,
    RootChanged, NamedFileChanged, ContentsChanged, Closed, CloseUncertain,
    CanonicalPresent, CanonicalCreationAttempted, WrongProcess, ClaimClockOutOfRange,
    CanonicalExclusionUnverified,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum ResourceAcquisitionStage {
    OpenDirectory, CloseDirectory, OpenRegistryLock, AcquireRegistryLock,
    OpenRegistry, ReadRegistry, CloseRegistry, OpenResourceLock,
    AcquireResourceLock, ReadHolder, InspectRegisteredDirectory,
    InspectFile, UnlockResource, CloseResourceLock, UnlockRegistry, CloseRegistryLock,
    FreshStartupWorker,
    CreateResourceLock, WriteHolder, FlushHolder,
}

pub(crate) struct ResourceAcquisitionIssue {
    pub recordStage: ResourceAcquisitionStage,
    pub pathOperand: PathBuf,
    pub errorIo: io::Error,
    pub optionaliUncertainDescriptor: Option<i32>,
}

pub(crate) struct ResourceAcquisitionError {
    pub optionalerrorRefusal: Option<ResourceAcquisitionRefusal>,
    pub optionalerrorRead: Option<JournalDiskReadFailure>,
    pub listIssues: Vec<ResourceAcquisitionIssue>,
    pub listRetainedExclusionDescriptors: Vec<i32>,
}

#[derive(Debug)]
pub(crate) enum ClaimCoordinatorRetryError {
    Resource(ResourceAcquisitionError),
    Target(ClaimTargetChange),
    Admission(QuitAdmissionGateError),
    QuitAdmissionsClosed,
}

impl fmt::Debug for ResourceAcquisitionError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.debug_struct("ResourceAcquisitionError")
            .field("optionalerrorRefusal", &self.optionalerrorRefusal)
            .field("iIssues", &self.listIssues.len())
            .field("iRetainedExclusions", &self.listRetainedExclusionDescriptors.len()).finish()
    }
}

impl ResourceAcquisitionError {
    fn ferrorCreate() -> Self {
        Self { optionalerrorRefusal: None, optionalerrorRead: None,
            listIssues: Vec::new(), listRetainedExclusionDescriptors: Vec::new() }
    }

    fn ferrorRefuse(errorRefusal: ResourceAcquisitionRefusal) -> Self {
        Self { optionalerrorRefusal: Some(errorRefusal), optionalerrorRead: None,
            listIssues: Vec::new(), listRetainedExclusionDescriptors: Vec::new() }
    }

    fn ferrorKeepIo(recordStage: ResourceAcquisitionStage, pathOperand: &Path, errorIo: io::Error) -> Self {
        Self { optionalerrorRefusal: None, optionalerrorRead: None,
            listIssues: vec![ResourceAcquisitionIssue { recordStage,
                pathOperand: pathOperand.to_path_buf(), errorIo, optionaliUncertainDescriptor: None }],
            listRetainedExclusionDescriptors: Vec::new() }
    }

    pub(crate) fn ferrorKeepFreshStartupWorkerFailure(pathOperand: &Path, errorIo: io::Error) -> Self {
        Self::ferrorKeepIo(ResourceAcquisitionStage::FreshStartupWorker, pathOperand, errorIo)
    }

    fn ferrorKeepRead(errorRead: JournalDiskReadFailure) -> Self {
        Self { optionalerrorRefusal: None, optionalerrorRead: Some(errorRead),
            listIssues: Vec::new(), listRetainedExclusionDescriptors: Vec::new() }
    }

    fn fnCloseFile(&mut self, fileOwned: File, recordStage: ResourceAcquisitionStage, pathOperand: &Path) {
        if let Err((errorIo, iDescriptor)) = diskSystem::fnCloseFile(fileOwned) {
            self.listIssues.push(ResourceAcquisitionIssue { recordStage,
                pathOperand: pathOperand.to_path_buf(), errorIo,
                optionaliUncertainDescriptor: Some(iDescriptor) });
        }
    }

    fn fnReleaseLock(&mut self, fileLock: File, pathLock: &Path,
        recordUnlock: ResourceAcquisitionStage, recordClose: ResourceAcquisitionStage) {
        if let Err(errorIo) = fileLock.unlock() {
            self.listIssues.push(ResourceAcquisitionIssue { recordStage: recordUnlock,
                pathOperand: pathLock.to_owned(), errorIo, optionaliUncertainDescriptor: None });
        }
        self.fnCloseFile(fileLock, recordClose, pathLock);
    }

    fn fbHasCloseUncertainty(&self) -> bool {
        self.optionalerrorRead.as_ref().is_some_and(|errorRead| errorRead.flistBorrowIssues()
            .iter().any(|errorIssue| errorIssue.optionaliUncertainDescriptor.is_some()))
            || self.listIssues.iter().any(|errorIssue| errorIssue.optionaliUncertainDescriptor.is_some()
            || matches!(errorIssue.recordStage, ResourceAcquisitionStage::UnlockResource
                | ResourceAcquisitionStage::UnlockRegistry))
    }
}

fn ffileAcquireExclusion(fileLock: File, pathLock: &Path,
    recordAcquire: ResourceAcquisitionStage, recordClose: ResourceAcquisitionStage,
) -> Result<File, ResourceAcquisitionError> {
    if let Err(errorIo) = fnAcquireCanonicalLock(&fileLock) {
        let mut errorBusy = ResourceAcquisitionError::ferrorKeepIo(recordAcquire, pathLock, errorIo);
        errorBusy.fnCloseFile(fileLock, recordClose, pathLock);
        return Err(errorBusy);
    }
    Ok(fileLock)
}

fn fgenericReleaseFreshCoordinator<T>(fileLock: File, pathLock: &Path, resultOperation: Result<T, ResourceAcquisitionError>)
    -> Result<T, ResourceAcquisitionError>
{
    let mut errorClose = ResourceAcquisitionError::ferrorCreate();
    errorClose.fnReleaseLock(fileLock, pathLock,
        ResourceAcquisitionStage::UnlockRegistry, ResourceAcquisitionStage::CloseRegistryLock);
    if errorClose.listIssues.is_empty() { return resultOperation; }
    match resultOperation {
        Err(mut errorOperation) => {
            errorOperation.listIssues.append(&mut errorClose.listIssues);
            Err(errorOperation)
        }
        Ok(_) => Err(errorClose),
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
struct AcquisitionRootIdentity { iDevice: u64, iInode: u64, iUser: u32 }

fn frecordReadRootIdentity(recordMetadata: &Metadata) -> AcquisitionRootIdentity {
    AcquisitionRootIdentity { iDevice: recordMetadata.dev(), iInode: recordMetadata.ino(),
        iUser: recordMetadata.uid() }
}

fn fbSameCapturedFile(recordBefore: &Metadata, recordAfter: &Metadata) -> bool {
    recordBefore.dev() == recordAfter.dev() && recordBefore.ino() == recordAfter.ino()
        && recordBefore.mode() == recordAfter.mode() && recordBefore.uid() == recordAfter.uid()
        && recordBefore.gid() == recordAfter.gid() && recordBefore.nlink() == recordAfter.nlink()
        && recordBefore.len() == recordAfter.len() && recordBefore.mtime() == recordAfter.mtime()
        && recordBefore.mtime_nsec() == recordAfter.mtime_nsec()
        && recordBefore.ctime() == recordAfter.ctime()
        && recordBefore.ctime_nsec() == recordAfter.ctime_nsec()
}

fn ftOpenSelectedDirectory(
    recordRoot: &ConfiguredJournalRoot,
) -> Result<(File, AcquisitionRootIdentity), ResourceAcquisitionError> {
    let pathRoot = recordRoot.fpathBorrowRoot();
    let (fileRoot, _, _) = ftOpenFreshRoot(recordRoot, pathRoot)
        .map_err(ResourceAcquisitionError::ferrorKeepRead)?;
    match fileRoot.metadata() {
        Ok(recordMetadata) => Ok((fileRoot, frecordReadRootIdentity(&recordMetadata))),
        Err(errorIo) => {
            let mut errorRead = ResourceAcquisitionError::ferrorKeepIo(
                ResourceAcquisitionStage::OpenDirectory, pathRoot, errorIo);
            errorRead.fnCloseFile(fileRoot, ResourceAcquisitionStage::CloseDirectory, pathRoot);
            Err(errorRead)
        }
    }
}

fn ffileOpenSelectedLeaf(
    recordRoot: &ConfiguredJournalRoot, sLeaf: &str, iFlags: i32,
    recordExpected: AcquisitionRootIdentity, recordStage: ResourceAcquisitionStage,
    recordCloseStage: ResourceAcquisitionStage,
) -> Result<File, ResourceAcquisitionError> {
    let pathOperand = recordRoot.fpathBorrowRoot().join(sLeaf);
    let (fileRoot, recordObserved) = ftOpenSelectedDirectory(recordRoot)?;
    if recordObserved != recordExpected {
        let mut errorChanged = ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::RootChanged);
        errorChanged.fnCloseFile(fileRoot, ResourceAcquisitionStage::CloseDirectory, &pathOperand);
        return Err(errorChanged);
    }
    let recordLeaf = JournalDiskLeaf::frecordCreate(sLeaf.into())
        .expect("fixed or validated single resource leaf");
    let resultLeaf = diskSystem::ffileOpenAt(fileRoot.as_raw_fd(), recordLeaf.fsBorrowNativeName(),
        iFlags | libc::O_NOFOLLOW | libc::O_NONBLOCK | libc::O_CLOEXEC);
    let mut errorClose = ResourceAcquisitionError::ferrorCreate();
    errorClose.fnCloseFile(fileRoot, ResourceAcquisitionStage::CloseDirectory, &pathOperand);
    if errorClose.fbHasCloseUncertainty() {
        if let Ok(fileLeaf) = resultLeaf {
            errorClose.fnCloseFile(fileLeaf, recordCloseStage, &pathOperand);
        } else if let Err(errorIo) = resultLeaf {
            errorClose.listIssues.insert(0, ResourceAcquisitionIssue { recordStage,
                pathOperand: pathOperand.clone(), errorIo, optionaliUncertainDescriptor: None });
        }
        return Err(errorClose);
    }
    let fileLeaf = resultLeaf.map_err(|errorIo|
        ResourceAcquisitionError::ferrorKeepIo(recordStage, &pathOperand, errorIo))?;
    match fileLeaf.metadata() {
        Ok(recordMetadata) if recordMetadata.is_file() && recordMetadata.nlink() == 1
            && recordMetadata.uid() == recordExpected.iUser && recordMetadata.mode() & 0o022 == 0 => Ok(fileLeaf),
        resultMetadata => {
            let mut errorInspect = match resultMetadata {
                Err(errorIo) => ResourceAcquisitionError::ferrorKeepIo(
                    ResourceAcquisitionStage::InspectFile, &pathOperand, errorIo),
                Ok(_) => ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::NamedFileChanged),
            };
            errorInspect.fnCloseFile(fileLeaf, recordCloseStage, &pathOperand);
            Err(errorInspect)
        }
    }
}

fn fbaCaptureStableFile(
    fileInput: &mut File, pathOperand: &Path, recordStage: ResourceAcquisitionStage,
) -> Result<Vec<u8>, ResourceAcquisitionError> {
    let recordBefore = fileInput.metadata().map_err(|errorIo|
        ResourceAcquisitionError::ferrorKeepIo(recordStage, pathOperand, errorIo))?;
    let iLimit = recordBefore.len().checked_add(1).ok_or_else(||
        ResourceAcquisitionError::ferrorKeepIo(recordStage, pathOperand,
            io::Error::new(io::ErrorKind::InvalidData, "source length cannot be represented")))?;
    fileInput.seek(SeekFrom::Start(0)).map_err(|errorIo|
        ResourceAcquisitionError::ferrorKeepIo(recordStage, pathOperand, errorIo))?;
    let mut baObserved = Vec::new();
    (&mut *fileInput).take(iLimit).read_to_end(&mut baObserved).map_err(|errorIo|
        ResourceAcquisitionError::ferrorKeepIo(recordStage, pathOperand, errorIo))?;
    let recordAfter = fileInput.metadata().map_err(|errorIo|
        ResourceAcquisitionError::ferrorKeepIo(recordStage, pathOperand, errorIo))?;
    if !fbSameCapturedFile(&recordBefore, &recordAfter) || baObserved.len() as u64 != recordBefore.len() {
        return Err(ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::ContentsChanged));
    }
    Ok(baObserved)
}

fn fnRefuseRegisteredRoot(
    baRegistry: &[u8], sName: &str, recordProject: AcquisitionRootIdentity,
) -> Result<(), ResourceAcquisitionError> {
    let errorAmbiguous = || ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::AmbiguousRegistry);
    let jsonRegistry: serde_json::Value = serde_json::from_slice(baRegistry).map_err(|_| errorAmbiguous())?;
    let dictRegistry = jsonRegistry.as_object().ok_or_else(errorAmbiguous)?;
    let Some(jsonProjects) = dictRegistry.get("listProjects") else { return Ok(()); };
    let listProjects = jsonProjects.as_array().ok_or_else(errorAmbiguous)?;
    for jsonEntry in listProjects {
        let dictEntry = jsonEntry.as_object().ok_or_else(errorAmbiguous)?;
        let sExistingName = dictEntry.get("sName").and_then(serde_json::Value::as_str).ok_or_else(errorAmbiguous)?;
        let sDirectory = dictEntry.get("sDirectory").and_then(serde_json::Value::as_str).ok_or_else(errorAmbiguous)?;
        if !Path::new(sDirectory).is_absolute() || sDirectory.as_bytes().contains(&0) {
            return Err(errorAmbiguous());
        }
        let recordExisting = fs::metadata(sDirectory).map_err(|errorIo|
            ResourceAcquisitionError::ferrorKeepIo(ResourceAcquisitionStage::InspectRegisteredDirectory,
                Path::new(sDirectory), errorIo))?;
        if !recordExisting.is_dir() { return Err(errorAmbiguous()); }
        if sExistingName == sName || (recordExisting.dev(), recordExisting.ino())
            == (recordProject.iDevice, recordProject.iInode)
        {
            return Err(ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::PythonRegistered));
        }
    }
    Ok(())
}

fn fiReadRecordedHolder(baHolder: &[u8], sName: &str) -> Result<u32, ResourceAcquisitionError> {
    let errorInvalid = || ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::InvalidHolder);
    let jsonHolder: serde_json::Value = serde_json::from_slice(baHolder).map_err(|_| errorInvalid())?;
    let dictHolder = jsonHolder.as_object().ok_or_else(errorInvalid)?;
    if dictHolder.get("sProjectName").and_then(serde_json::Value::as_str) != Some(sName)
        || dictHolder.get("sStartedIso").and_then(serde_json::Value::as_str).is_none_or(str::is_empty)
    { return Err(errorInvalid()); }
    let iPid = dictHolder.get("iPid").and_then(serde_json::Value::as_u64)
        .and_then(|iPid| u32::try_from(iPid).ok()).filter(|&iPid| iPid > 0).ok_or_else(errorInvalid)?;
    Ok(iPid)
}

/// Existing exclusions and observed bytes only: this type cannot issue ParentJournalAdmission.
#[must_use]
pub(crate) struct AcquiredResourceSnapshot {
    sResourceName: ResourceName,
    identityResource: ResourceId,
    recordControl: ConfiguredJournalRoot,
    recordProject: ConfiguredJournalRoot,
    recordLocks: ConfiguredJournalRoot,
    recordControlIdentity: AcquisitionRootIdentity,
    recordProjectIdentity: AcquisitionRootIdentity,
    recordLocksIdentity: AcquisitionRootIdentity,
    optionalfileRegistryLock: Option<File>,
    optionalfileResourceLock: Option<File>,
    optionaltRegistryLock: Option<(u64, u64)>,
    optionaltRegistrySource: Option<(u64, u64)>,
    optionaltResourceLock: Option<(u64, u64)>,
    baRegistry: Vec<u8>,
    baHolder: Vec<u8>,
    iRecordedHolderPid: u32,
    bCloseUncertain: bool,
}

impl AcquiredResourceSnapshot {
    pub(crate) fn frecordAcquire(
        sResourceName: ResourceName, identityResource: ResourceId,
        recordControl: ConfiguredJournalRoot, recordProject: ConfiguredJournalRoot,
        recordLocks: ConfiguredJournalRoot,
    ) -> Result<Self, ResourceAcquisitionError> {
        if !fbIsValidResourceName(sResourceName.fsBorrowName()) || identityResource.fsBorrowId().is_empty()
        { return Err(ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::InvalidResource)); }
        let recordEmpty = AcquisitionRootIdentity { iDevice: 0, iInode: 0, iUser: 0 };
        let mut recordSnapshot = Self { sResourceName, identityResource, recordControl, recordProject, recordLocks,
            recordControlIdentity: recordEmpty, recordProjectIdentity: recordEmpty, recordLocksIdentity: recordEmpty,
            optionalfileRegistryLock: None, optionalfileResourceLock: None,
            optionaltRegistryLock: None, optionaltRegistrySource: None, optionaltResourceLock: None, baRegistry: Vec::new(), baHolder: Vec::new(),
            iRecordedHolderPid: 0, bCloseUncertain: false };
        if let Err(mut errorAcquire) = recordSnapshot.fnAcquireExistingFiles() {
            recordSnapshot.fnCloseOwnedExclusions(&mut errorAcquire);
            return Err(errorAcquire);
        }
        Ok(recordSnapshot)
    }

    fn fnAcquireExistingFiles(&mut self) -> Result<(), ResourceAcquisitionError> {
        for (recordRoot, recordDestination) in [
            (&self.recordControl, &mut self.recordControlIdentity),
            (&self.recordProject, &mut self.recordProjectIdentity),
            (&self.recordLocks, &mut self.recordLocksIdentity),
        ] {
            let (fileRoot, recordObserved) = ftOpenSelectedDirectory(recordRoot)?;
            let mut errorClose = ResourceAcquisitionError::ferrorCreate();
            errorClose.fnCloseFile(fileRoot, ResourceAcquisitionStage::CloseDirectory, recordRoot.fpathBorrowRoot());
            if !errorClose.listIssues.is_empty() { return Err(errorClose); }
            *recordDestination = recordObserved;
        }
        let pathRegistryLock = self.recordControl.fpathBorrowRoot().join("registry.lock");
        let fileRegistryLock = ffileOpenSelectedLeaf(&self.recordControl, "registry.lock", libc::O_RDWR,
            self.recordControlIdentity, ResourceAcquisitionStage::OpenRegistryLock,
            ResourceAcquisitionStage::CloseRegistryLock)?;
        self.optionalfileRegistryLock = Some(ffileAcquireExclusion(fileRegistryLock, &pathRegistryLock,
            ResourceAcquisitionStage::AcquireRegistryLock, ResourceAcquisitionStage::CloseRegistryLock)?);
        let recordRegistryLock = self.optionalfileRegistryLock.as_ref().unwrap().metadata().map_err(|errorIo|
            ResourceAcquisitionError::ferrorKeepIo(ResourceAcquisitionStage::InspectFile, &pathRegistryLock, errorIo))?;
        self.optionaltRegistryLock = Some((recordRegistryLock.dev(), recordRegistryLock.ino()));
        let (baRegistry, tRegistry) = self.ftReadNamed("registry.json", false, ResourceAcquisitionStage::ReadRegistry)?;
        self.baRegistry = baRegistry;
        self.optionaltRegistrySource = Some(tRegistry);
        fnRefuseRegisteredRoot(&self.baRegistry, self.sResourceName.fsBorrowName(), self.recordProjectIdentity)?;
        let sLockLeaf = format!("{}.lock", self.sResourceName.fsBorrowName());
        let pathResourceLock = self.recordLocks.fpathBorrowRoot().join(&sLockLeaf);
        let fileResourceLock = ffileOpenSelectedLeaf(&self.recordLocks, &sLockLeaf, libc::O_RDWR,
            self.recordLocksIdentity, ResourceAcquisitionStage::OpenResourceLock,
            ResourceAcquisitionStage::CloseResourceLock)?;
        self.optionalfileResourceLock = Some(ffileAcquireExclusion(fileResourceLock, &pathResourceLock,
            ResourceAcquisitionStage::AcquireResourceLock, ResourceAcquisitionStage::CloseResourceLock)?);
        let fileResourceLock = self.optionalfileResourceLock.as_mut().unwrap();
        let recordResourceLock = fileResourceLock.metadata().map_err(|errorIo|
            ResourceAcquisitionError::ferrorKeepIo(ResourceAcquisitionStage::InspectFile, &pathResourceLock, errorIo))?;
        self.optionaltResourceLock = Some((recordResourceLock.dev(), recordResourceLock.ino()));
        self.baHolder = fbaCaptureStableFile(fileResourceLock, &pathResourceLock, ResourceAcquisitionStage::ReadHolder)?;
        self.iRecordedHolderPid = fiReadRecordedHolder(&self.baHolder, self.sResourceName.fsBorrowName())?;
        self.fnRevalidate()
    }

    fn ftReadNamed(
        &self, sLeaf: &str, bResource: bool, recordStage: ResourceAcquisitionStage,
    ) -> Result<(Vec<u8>, (u64, u64)), ResourceAcquisitionError> {
        let (recordRoot, recordIdentity) = if bResource { (&self.recordLocks, self.recordLocksIdentity) }
            else { (&self.recordControl, self.recordControlIdentity) };
        let pathOperand = recordRoot.fpathBorrowRoot().join(sLeaf);
        let recordCloseStage = if bResource { ResourceAcquisitionStage::CloseResourceLock }
            else { ResourceAcquisitionStage::CloseRegistry };
        let mut fileInput = ffileOpenSelectedLeaf(recordRoot, sLeaf, libc::O_RDONLY,
            recordIdentity, recordStage, recordCloseStage)?;
        let resultBytes = fileInput.metadata().map_err(|errorIo|
            ResourceAcquisitionError::ferrorKeepIo(ResourceAcquisitionStage::InspectFile, &pathOperand, errorIo))
            .and_then(|recordMetadata| fbaCaptureStableFile(&mut fileInput, &pathOperand, recordStage)
                .map(|baBytes| (baBytes, (recordMetadata.dev(), recordMetadata.ino()))));
        let mut errorClose = ResourceAcquisitionError::ferrorCreate();
        errorClose.fnCloseFile(fileInput, recordCloseStage, &pathOperand);
        if !errorClose.listIssues.is_empty() {
            if let Err(mut errorRead) = resultBytes {
                errorRead.listIssues.append(&mut errorClose.listIssues);
                return Err(errorRead);
            }
            return Err(errorClose);
        }
        resultBytes
    }

    fn fnCheckNamedLock(
        &self, bResource: bool, tExpected: (u64, u64),
    ) -> Result<(), ResourceAcquisitionError> {
        let sLeaf = if bResource { format!("{}.lock", self.sResourceName.fsBorrowName()) }
            else { "registry.lock".to_owned() };
        let (recordRoot, recordIdentity) = if bResource { (&self.recordLocks, self.recordLocksIdentity) }
            else { (&self.recordControl, self.recordControlIdentity) };
        let pathOperand = recordRoot.fpathBorrowRoot().join(&sLeaf);
        let recordCloseStage = if bResource { ResourceAcquisitionStage::CloseResourceLock }
            else { ResourceAcquisitionStage::CloseRegistryLock };
        let fileInput = ffileOpenSelectedLeaf(recordRoot, &sLeaf, libc::O_RDONLY,
            recordIdentity, ResourceAcquisitionStage::InspectFile, recordCloseStage)?;
        let resultMetadata = fileInput.metadata();
        let mut errorClose = ResourceAcquisitionError::ferrorCreate();
        errorClose.fnCloseFile(fileInput, recordCloseStage, &pathOperand);
        match resultMetadata {
            Ok(recordMetadata) => {
                if (recordMetadata.dev(), recordMetadata.ino()) != tExpected {
                    errorClose.optionalerrorRefusal = Some(ResourceAcquisitionRefusal::NamedFileChanged);
                }
                if errorClose.optionalerrorRefusal.is_some() || errorClose.fbHasCloseUncertainty() {
                    Err(errorClose)
                } else { Ok(()) }
            }
            Err(errorIo) => {
                errorClose.listIssues.insert(0, ResourceAcquisitionIssue {
                    recordStage: ResourceAcquisitionStage::InspectFile, pathOperand,
                    errorIo, optionaliUncertainDescriptor: None });
                Err(errorClose)
            }
        }
    }

    pub(crate) fn fnRevalidate(&mut self) -> Result<(), ResourceAcquisitionError> {
        if self.bCloseUncertain {
            return Err(ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::CloseUncertain));
        }
        let resultCheck = self.fnCheckBindings();
        if let Err(errorCheck) = &resultCheck {
            self.bCloseUncertain = errorCheck.fbHasCloseUncertainty();
        }
        resultCheck
    }

    fn fnCheckBindings(&self) -> Result<(), ResourceAcquisitionError> {
        if self.optionalfileRegistryLock.is_none() || self.optionalfileResourceLock.is_none() {
            return Err(ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::Closed));
        }
        let (fileProject, recordProject) = ftOpenSelectedDirectory(&self.recordProject)?;
        let mut errorProject = ResourceAcquisitionError::ferrorCreate();
        if recordProject != self.recordProjectIdentity {
            errorProject.optionalerrorRefusal = Some(ResourceAcquisitionRefusal::RootChanged);
        }
        errorProject.fnCloseFile(fileProject, ResourceAcquisitionStage::CloseDirectory,
            self.recordProject.fpathBorrowRoot());
        if errorProject.optionalerrorRefusal.is_some() || errorProject.fbHasCloseUncertainty() { return Err(errorProject); }
        self.fnCheckNamedLock(false, self.optionaltRegistryLock.unwrap())?;
        self.fnCheckNamedLock(true, self.optionaltResourceLock.unwrap())?;
        let (baRegistry, tRegistry) = self.ftReadNamed("registry.json", false, ResourceAcquisitionStage::ReadRegistry)?;
        if Some(tRegistry) != self.optionaltRegistrySource {
            return Err(ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::NamedFileChanged));
        }
        let (baHolder, _) = self.ftReadNamed(&format!("{}.lock", self.sResourceName.fsBorrowName()),
            true, ResourceAcquisitionStage::ReadHolder)?;
        if baRegistry != self.baRegistry || baHolder != self.baHolder {
            return Err(ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::ContentsChanged));
        }
        fnRefuseRegisteredRoot(&self.baRegistry, self.sResourceName.fsBorrowName(), self.recordProjectIdentity)
    }

    pub(crate) fn fiReadRecordedHolderPid(&self) -> u32 { self.iRecordedHolderPid }
    pub(crate) fn fidentityBorrowSourceResourceId(&self) -> &ResourceId { &self.identityResource }
    pub(crate) fn fbaBorrowRegistry(&self) -> &[u8] { &self.baRegistry }
    pub(crate) fn fbaBorrowHolder(&self) -> &[u8] { &self.baHolder }

    fn fnCloseOwnedExclusions(&mut self, errorClose: &mut ResourceAcquisitionError) {
        if !self.bCloseUncertain && !errorClose.fbHasCloseUncertainty() {
            if let Some(fileResource) = self.optionalfileResourceLock.take() {
                errorClose.fnReleaseLock(fileResource,
                    &self.recordLocks.fpathBorrowRoot().join(format!("{}.lock", self.sResourceName.fsBorrowName())),
                    ResourceAcquisitionStage::UnlockResource, ResourceAcquisitionStage::CloseResourceLock);
            }
        }
        if !self.bCloseUncertain && !errorClose.fbHasCloseUncertainty() {
            if let Some(fileRegistry) = self.optionalfileRegistryLock.take() {
                errorClose.fnReleaseLock(fileRegistry, &self.recordControl.fpathBorrowRoot().join("registry.lock"),
                    ResourceAcquisitionStage::UnlockRegistry, ResourceAcquisitionStage::CloseRegistryLock);
            }
        }
        if self.bCloseUncertain || errorClose.fbHasCloseUncertainty() {
            self.bCloseUncertain = true;
            for optionalfile in [&mut self.optionalfileResourceLock, &mut self.optionalfileRegistryLock] {
                if let Some(fileRetained) = optionalfile.take() {
                    errorClose.listRetainedExclusionDescriptors.push(fileRetained.into_raw_fd());
                }
            }
        }
    }

    pub(crate) fn fnRelease(&mut self) -> Result<(), ResourceAcquisitionError> {
        self.fnRevalidate()?;
        let mut errorClose = ResourceAcquisitionError::ferrorCreate();
        self.fnCloseOwnedExclusions(&mut errorClose);
        if errorClose.fbHasCloseUncertainty() { return Err(errorClose); }
        Ok(())
    }
}

impl Drop for AcquiredResourceSnapshot {
    fn drop(&mut self) {
        // Dropping a preparation is not evidence of release or settlement.
        // Only explicit checked release closes these open-file descriptions.
        for optionalfile in [&mut self.optionalfileResourceLock, &mut self.optionalfileRegistryLock] {
            if let Some(fileRetained) = optionalfile.take() { let _ = fileRetained.into_raw_fd(); }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::{symlink, PermissionsExt};
    use crate::journalResourceLease::fixtures::JournalMutationFixture;

    fn frecordAcquireObservedFixture(
        recordFixture: &JournalMutationFixture,
    ) -> Result<AcquiredResourceSnapshot, ResourceAcquisitionError> {
        let pathControl = &recordFixture.pathControl;
        AcquiredResourceSnapshot::frecordAcquire(
            ResourceName::fsCreate("fixture-owner".to_owned()),
            ResourceId::fidentityCreateId("distinct-resource-id".to_owned()),
            ConfiguredJournalRoot::frecordCreate("distinct-resource-id".into(), pathControl.clone()).unwrap(),
            ConfiguredJournalRoot::frecordCreate("distinct-resource-id".into(), pathControl.join("project")).unwrap(),
            ConfiguredJournalRoot::frecordCreate("distinct-resource-id".into(), pathControl.join("locks")).unwrap())
    }

    #[test]
    fn fnDistinguishNestedRootCloseUncertaintyFromAnOpenFailure() {
        for bCloseFailed in [false, true] {
            let errorRead = crate::journalDiskCapture::ferrorSimulateRootFailure(bCloseFailed);
            let errorAcquire = ResourceAcquisitionError::ferrorKeepRead(errorRead);
            assert_eq!(errorAcquire.fbHasCloseUncertainty(), bCloseFailed);
        }
    }

    #[test]
    fn fnAcquireRealExistingExclusionsWithoutIssuingJournalAdmissionOrChangingBytes() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let baRegistryBefore = fs::read(recordFixture.pathControl.join("registry.json")).unwrap();
        let baHolderBefore = fs::read(recordFixture.pathControl.join("locks/fixture-owner.lock")).unwrap();
        // Fixture prepares real files; only the production acquisition factory is used.
        let mut recordSnapshot = frecordAcquireObservedFixture(&recordFixture).unwrap();
        recordSnapshot.fnRevalidate().unwrap();
        assert_eq!(recordSnapshot.fiReadRecordedHolderPid(), std::process::id());
        assert_eq!(recordSnapshot.fidentityBorrowSourceResourceId().fsBorrowId(), "distinct-resource-id");
        assert_eq!(recordSnapshot.fbaBorrowRegistry(), baRegistryBefore);
        assert_eq!(recordSnapshot.fbaBorrowHolder(), baHolderBefore);
        let errorBusy = match frecordAcquireObservedFixture(&recordFixture) {
            Err(errorBusy) => errorBusy, Ok(_) => panic!("another real registry exclusion was admitted"),
        };
        assert_eq!(errorBusy.listIssues[0].recordStage, ResourceAcquisitionStage::AcquireRegistryLock);
        assert_eq!(errorBusy.listIssues[0].errorIo.kind(), io::ErrorKind::WouldBlock);
        let fileRegistry = recordSnapshot.optionalfileRegistryLock.as_ref().unwrap().try_clone().unwrap();
        let fileResource = recordSnapshot.optionalfileResourceLock.as_ref().unwrap().try_clone().unwrap();
        recordSnapshot.fnRelease().unwrap();
        assert!(matches!(recordSnapshot.fnRevalidate().unwrap_err().optionalerrorRefusal,
            Some(ResourceAcquisitionRefusal::Closed)));
        let mut recordNext = frecordAcquireObservedFixture(&recordFixture).unwrap();
        drop((fileRegistry, fileResource));
        recordNext.fnRelease().unwrap();
        assert_eq!(fs::read(recordFixture.pathControl.join("registry.json")).unwrap(), baRegistryBefore);
        assert_eq!(fs::read(recordFixture.pathControl.join("locks/fixture-owner.lock")).unwrap(), baHolderBefore);
        recordFixture.fnRemove();
    }

    #[test]
    fn fnRefuseActualPythonRegistrationAndPhysicalAliasUnderAnotherName() {
        let mut recordFixture = JournalMutationFixture::frecordCreate();
        recordFixture.fnRegisterPython();
        let errorRegistered = match frecordAcquireObservedFixture(&recordFixture) {
            Err(errorRegistered) => errorRegistered, Ok(_) => panic!("Python registered root was admitted"),
        };
        assert_eq!(errorRegistered.optionalerrorRefusal, Some(ResourceAcquisitionRefusal::PythonRegistered));
        let pathAlias = recordFixture.pathControl.join("project-alias");
        symlink(recordFixture.pathControl.join("project"), &pathAlias).unwrap();
        fs::write(recordFixture.pathControl.join("registry.json"), serde_json::to_vec(&serde_json::json!({
            "listProjects":[{"sName":"different-name","sDirectory":pathAlias}]})).unwrap()).unwrap();
        let errorAlias = match frecordAcquireObservedFixture(&recordFixture) {
            Err(errorAlias) => errorAlias, Ok(_) => panic!("physical alias bypassed Python registration"),
        };
        assert_eq!(errorAlias.optionalerrorRefusal, Some(ResourceAcquisitionRefusal::PythonRegistered));
        recordFixture.fnRemove();
    }

    #[test]
    fn fnRefuseActualPythonCanonicalFlockWithoutReapingOrRewritingItsHolder() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let recordPython = recordFixture.frecordHoldPython();
        let baHolder = fs::read(recordFixture.pathControl.join("locks/fixture-owner.lock")).unwrap();
        let jsonHolder: serde_json::Value = serde_json::from_slice(&baHolder).unwrap();
        assert_eq!(jsonHolder["iPid"], recordPython.jsonObserved["iChildPid"]);
        assert!(jsonHolder["iPid"].as_u64().unwrap() != u64::from(std::process::id()));
        let errorBusy = match frecordAcquireObservedFixture(&recordFixture) {
            Err(errorBusy) => errorBusy, Ok(_) => panic!("Python canonical flock was bypassed"),
        };
        assert_eq!(errorBusy.listIssues[0].recordStage, ResourceAcquisitionStage::AcquireResourceLock);
        assert_eq!(errorBusy.listIssues[0].errorIo.kind(), io::ErrorKind::WouldBlock);
        assert_eq!(fs::read(recordFixture.pathControl.join("locks/fixture-owner.lock")).unwrap(), baHolder);
        recordPython.fnFinish();
        recordFixture.fnRemove();
    }

    #[test]
    fn fnKeepMalformedAndUnresolvedRegistryEntriesAmbiguousRatherThanFree() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        for baRegistry in [b"{".as_slice(), b"null", b"{\"listProjects\":null}",
            b"{\"listProjects\":[null]}", b"{\"listProjects\":[{\"sName\":\"other\"}]}"]
        {
            fs::write(recordFixture.pathControl.join("registry.json"), baRegistry).unwrap();
            let errorRegistry = match frecordAcquireObservedFixture(&recordFixture) {
                Err(errorRegistry) => errorRegistry, Ok(_) => panic!("ambiguous registry was treated free"),
            };
            assert_eq!(errorRegistry.optionalerrorRefusal, Some(ResourceAcquisitionRefusal::AmbiguousRegistry));
        }
        let pathMissing = recordFixture.pathControl.join("missing-project");
        fs::write(recordFixture.pathControl.join("registry.json"), serde_json::to_vec(&serde_json::json!({
            "listProjects":[{"sName":"other","sDirectory":pathMissing}]})).unwrap()).unwrap();
        let errorMissing = match frecordAcquireObservedFixture(&recordFixture) {
            Err(errorMissing) => errorMissing, Ok(_) => panic!("unresolved registry directory was treated free"),
        };
        assert_eq!(errorMissing.listIssues[0].recordStage, ResourceAcquisitionStage::InspectRegisteredDirectory);
        assert_eq!(errorMissing.listIssues[0].errorIo.kind(), io::ErrorKind::NotFound);
        recordFixture.fnRemove();
    }

    #[test]
    fn fnRefuseWrongNameAndUnusableHolderPidWithoutClaimingLiveness() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let pathHolder = recordFixture.pathControl.join("locks/fixture-owner.lock");
        for jsonHolder in [
            serde_json::json!({"iPid":true,"sProjectName":"fixture-owner","sStartedIso":"observed"}),
            serde_json::json!({"iPid":0,"sProjectName":"fixture-owner","sStartedIso":"observed"}),
            serde_json::json!({"iPid":std::process::id(),"sProjectName":"wrong-name","sStartedIso":"observed"}),
            serde_json::json!({"iPid":std::process::id(),"sProjectName":"fixture-owner","sStartedIso":""}),
        ] {
            fs::write(&pathHolder, serde_json::to_vec(&jsonHolder).unwrap()).unwrap();
            let errorHolder = match frecordAcquireObservedFixture(&recordFixture) {
                Err(errorHolder) => errorHolder, Ok(_) => panic!("invalid holder was treated usable"),
            };
            assert_eq!(errorHolder.optionalerrorRefusal, Some(ResourceAcquisitionRefusal::InvalidHolder));
        }
        recordFixture.fnRemove();
    }

    #[test]
    fn fnRefuseReplacedRegistryInodeEvenWhenItsBytesMatch() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut recordSnapshot = frecordAcquireObservedFixture(&recordFixture).unwrap();
        let pathRegistry = recordFixture.pathControl.join("registry.json");
        let pathSaved = recordFixture.pathControl.join("registry.saved");
        fs::rename(&pathRegistry, &pathSaved).unwrap();
        fs::copy(&pathSaved, &pathRegistry).unwrap();
        assert_eq!(recordSnapshot.fnRevalidate().unwrap_err().optionalerrorRefusal,
            Some(ResourceAcquisitionRefusal::NamedFileChanged));
        fs::remove_file(&pathRegistry).unwrap();
        fs::rename(&pathSaved, &pathRegistry).unwrap();
        recordSnapshot.fnRelease().unwrap();
        recordFixture.fnRemove();
    }

    #[test]
    fn fnRefuseReplacedCanonicalInodeAndFreshProjectRoot() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut recordSnapshot = frecordAcquireObservedFixture(&recordFixture).unwrap();
        let pathLock = recordFixture.pathControl.join("locks/fixture-owner.lock");
        let pathSavedLock = recordFixture.pathControl.join("locks/old-held.lock");
        fs::rename(&pathLock, &pathSavedLock).unwrap();
        fs::copy(&pathSavedLock, &pathLock).unwrap();
        assert_eq!(recordSnapshot.fnRevalidate().unwrap_err().optionalerrorRefusal,
            Some(ResourceAcquisitionRefusal::NamedFileChanged));
        fs::remove_file(&pathLock).unwrap();
        fs::rename(&pathSavedLock, &pathLock).unwrap();
        let pathProject = recordFixture.pathControl.join("project");
        let pathSavedProject = recordFixture.pathControl.join("old-project");
        fs::rename(&pathProject, &pathSavedProject).unwrap();
        fs::create_dir(&pathProject).unwrap();
        assert_eq!(recordSnapshot.fnRevalidate().unwrap_err().optionalerrorRefusal,
            Some(ResourceAcquisitionRefusal::RootChanged));
        fs::remove_dir(&pathProject).unwrap();
        fs::rename(&pathSavedProject, &pathProject).unwrap();
        recordSnapshot.fnRelease().unwrap();
        recordFixture.fnRemove();
    }

    #[test]
    fn fnRejectSymlinkAndHardlinkedCanonicalFilesRatherThanFollowAnAlias() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let pathLock = recordFixture.pathControl.join("locks/fixture-owner.lock");
        let pathSaved = recordFixture.pathControl.join("locks/saved.lock");
        fs::rename(&pathLock, &pathSaved).unwrap();
        symlink(&pathSaved, &pathLock).unwrap();
        assert!(frecordAcquireObservedFixture(&recordFixture).is_err());
        fs::remove_file(&pathLock).unwrap();
        fs::hard_link(&pathSaved, &pathLock).unwrap();
        assert_eq!(match frecordAcquireObservedFixture(&recordFixture) {
            Err(errorAlias) => errorAlias.optionalerrorRefusal, Ok(_) => panic!("hardlinked lock accepted"),
        }, Some(ResourceAcquisitionRefusal::NamedFileChanged));
        fs::remove_file(&pathLock).unwrap();
        fs::rename(&pathSaved, &pathLock).unwrap();
        fs::set_permissions(&pathLock, fs::Permissions::from_mode(0o622)).unwrap();
        assert!(frecordAcquireObservedFixture(&recordFixture).is_err());
        fs::set_permissions(&pathLock, fs::Permissions::from_mode(0o600)).unwrap();
        recordFixture.fnRemove();
    }
}

/// Physical startup custody. Capturing roots never creates a canonical file or issues admission.
#[must_use]
pub(crate) struct FreshStartupRootCustody {
    sResourceName: ResourceName,
    identityResource: ResourceId,
    listRoots: Vec<(ConfiguredJournalRoot, AcquisitionRootIdentity, Option<File>)>,
    optionaltRegistry: Option<(u64, u64)>,
    optionaltCoordinator: Option<(u64, u64)>,
    baRegistry: Vec<u8>,
    iProcessPid: u32,
    bCanonicalCreationAttempted: bool,
    bCanonicalExclusionVerified: bool,
    optionalfileCanonicalExclusion: Option<File>,
    baCanonicalHolder: Vec<u8>,
}

impl FreshStartupRootCustody {
    /// Build the holder bytes for a future claim using the captured project name.
    pub(crate) fn fbaBuildCanonicalHolderPayload(&self, iPort: u16) -> Result<Vec<u8>, ResourceAcquisitionError> {
        let iPid = std::process::id();
        if self.iProcessPid != iPid {
            return Err(ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::WrongProcess));
        }
        let sStartedIso = crate::ownedChild::foptionalsReadCurrentClaimIso().ok_or_else(||
            ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::ClaimClockOutOfRange))?;
        Ok(self.fbaEncodeCanonicalHolderPayload(iPid, iPort, &sStartedIso))
    }

    fn fbaEncodeCanonicalHolderPayload(&self, iPid: u32, iPort: u16, sStartedIso: &str) -> Vec<u8> {
        // The captured project name and the rendered clock use JSON-safe ASCII.
        let sProjectName = self.sResourceName.fsBorrowName();
        format!(r#"{{
  "iPid": {iPid},
  "iPort": {iPort},
  "sStartedIso": "{sStartedIso}",
  "sProjectName": "{sProjectName}"
}}"#).into_bytes()
    }

    pub(crate) fn frecordCapture(
        sResourceName: ResourceName, identityResource: ResourceId,
        recordControl: ConfiguredJournalRoot, recordProject: ConfiguredJournalRoot,
        recordJournal: ConfiguredJournalRoot, recordLocks: ConfiguredJournalRoot,
    ) -> Result<Self, ResourceAcquisitionError> {
        Self::frecordCaptureWithCoordinatorDeadline(
            sResourceName, identityResource, recordControl, recordProject, recordJournal, recordLocks, None)
    }

    pub(crate) fn frecordCaptureWithCoordinatorDeadline(
        sResourceName: ResourceName, identityResource: ResourceId,
        recordControl: ConfiguredJournalRoot, recordProject: ConfiguredJournalRoot,
        recordJournal: ConfiguredJournalRoot, recordLocks: ConfiguredJournalRoot,
        optionalrecordDeadline: Option<Instant>,
    ) -> Result<Self, ResourceAcquisitionError> {
        if !fbIsValidResourceName(sResourceName.fsBorrowName()) || identityResource.fsBorrowId().is_empty()
        { return Err(ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::InvalidResource)); }
        let mut recordCustody = Self { sResourceName, identityResource, listRoots: Vec::new(),
            optionaltRegistry: None, optionaltCoordinator: None, baRegistry: Vec::new(), iProcessPid: std::process::id(),
            bCanonicalCreationAttempted: false, bCanonicalExclusionVerified: false,
            optionalfileCanonicalExclusion: None, baCanonicalHolder: Vec::new() };
        for recordRoot in [recordControl, recordProject, recordJournal, recordLocks] {
            match ftOpenSelectedDirectory(&recordRoot) {
                Ok((fileRoot, recordIdentity)) => recordCustody.listRoots.push(
                    (recordRoot, recordIdentity, Some(fileRoot))),
                Err(mut errorOpen) => {
                    recordCustody.fnCloseOwnedRoots(&mut errorOpen);
                    return Err(errorOpen);
                }
            }
        }
        match recordCustody.ftCaptureTransaction(optionalrecordDeadline) {
            Ok((baRegistry, tRegistry, tCoordinator)) => {
                recordCustody.baRegistry = baRegistry;
                recordCustody.optionaltRegistry = Some(tRegistry);
                recordCustody.optionaltCoordinator = Some(tCoordinator);
                Ok(recordCustody)
            }
            Err(mut errorCapture) => {
                recordCustody.fnCloseOwnedRoots(&mut errorCapture);
                Err(errorCapture)
            }
        }
    }

    fn fnCheckRoots(&self) -> Result<(), ResourceAcquisitionError> {
        if self.iProcessPid != std::process::id() {
            return Err(ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::WrongProcess));
        }
        if self.listRoots.len() != 4 || self.listRoots.iter().any(|(_, _, optionalfile)| optionalfile.is_none()) {
            return Err(ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::Closed));
        }
        for (recordRoot, recordExpected, optionalfile) in &self.listRoots {
            let recordHeld = optionalfile.as_ref().unwrap().metadata().map_err(|errorIo|
                ResourceAcquisitionError::ferrorKeepIo(ResourceAcquisitionStage::InspectFile,
                    recordRoot.fpathBorrowRoot(), errorIo))?;
            let (fileFresh, recordFresh) = ftOpenSelectedDirectory(recordRoot)?;
            let mut errorCheck = ResourceAcquisitionError::ferrorCreate();
            if frecordReadRootIdentity(&recordHeld) != *recordExpected || recordFresh != *recordExpected {
                errorCheck.optionalerrorRefusal = Some(ResourceAcquisitionRefusal::RootChanged);
            }
            errorCheck.fnCloseFile(fileFresh, ResourceAcquisitionStage::CloseDirectory,
                recordRoot.fpathBorrowRoot());
            if errorCheck.optionalerrorRefusal.is_some() || !errorCheck.listIssues.is_empty() {
                return Err(errorCheck);
            }
        }
        Ok(())
    }

    fn ftCaptureTransaction(&self, optionalrecordDeadline: Option<Instant>)
        -> Result<(Vec<u8>, (u64, u64), (u64, u64)), ResourceAcquisitionError>
    {
        let (fileLock, pathLock) = self.ftOpenFreshCoordinator()?;
        self.ftCaptureWithCoordinator(fileLock, &pathLock, optionalrecordDeadline)
    }

    fn ftOpenFreshCoordinator(&self) -> Result<(File, PathBuf), ResourceAcquisitionError> {
        self.fnCheckRoots()?;
        let (recordControl, recordIdentity, _) = &self.listRoots[0];
        let pathLock = recordControl.fpathBorrowRoot().join("registry.lock");
        let fileLock = ffileOpenSelectedLeaf(recordControl, "registry.lock", libc::O_RDWR,
            *recordIdentity, ResourceAcquisitionStage::OpenRegistryLock,
            ResourceAcquisitionStage::CloseRegistryLock)?;
        Ok((fileLock, pathLock))
    }

    fn ftCaptureWithCoordinator(&self, fileLock: File, pathLock: &Path, optionalrecordDeadline: Option<Instant>)
        -> Result<(Vec<u8>, (u64, u64), (u64, u64)), ResourceAcquisitionError>
    {
        let fileLock = self.ffileTakeFreshCoordinator(fileLock, pathLock, optionalrecordDeadline)?;
        let resultCapture = self.ftReadFreshSource(&fileLock, None);
        fgenericReleaseFreshCoordinator(fileLock, pathLock, resultCapture)
    }

    fn ffileTakeFreshCoordinator(&self, fileLock: File, pathLock: &Path, optionalrecordDeadline: Option<Instant>)
        -> Result<File, ResourceAcquisitionError>
    {
        let bRetried = match self.fbAcquireFreshCoordinator(&fileLock, pathLock, optionalrecordDeadline) {
            Ok(bRetried) => bRetried,
            Err(mut errorAcquire) => {
                errorAcquire.fnCloseFile(fileLock, ResourceAcquisitionStage::CloseRegistryLock, pathLock);
                return Err(errorAcquire);
            }
        };
        if bRetried {
            if let Err(errorChanged) = self.ftCheckNamedCoordinator(&fileLock) {
                return fgenericReleaseFreshCoordinator(fileLock, pathLock, Err(errorChanged));
            }
        }
        Ok(fileLock)
    }

    fn fbAcquireFreshCoordinator(&self, fileLock: &File, pathLock: &Path, optionalrecordDeadline: Option<Instant>)
        -> Result<bool, ResourceAcquisitionError>
    {
        let mut resultLock = fnAcquireCanonicalLock(fileLock);
        let mut bRetried = false;
        if let Some(recordDeadline) = optionalrecordDeadline {
            while resultLock.as_ref().is_err_and(|errorIo| errorIo.kind() == io::ErrorKind::WouldBlock) {
                if Instant::now() >= recordDeadline { break; }
                self.ftCheckNamedCoordinator(fileLock)?;
                let recordRemaining = recordDeadline.saturating_duration_since(Instant::now());
                std::thread::sleep(recordRemaining.min(Duration::from_millis(10)));
                if Instant::now() >= recordDeadline { break; }
                resultLock = fnAcquireCanonicalLock(fileLock);
                bRetried = true;
            }
        }
        resultLock.map(|()| bRetried).map_err(|errorIo|
            ResourceAcquisitionError::ferrorKeepIo(ResourceAcquisitionStage::AcquireRegistryLock, pathLock, errorIo))
    }

    fn ftReadFreshSource(&self, fileLock: &File, optionalrecordHeldLeaf: Option<&JournalDiskLeaf>)
        -> Result<(Vec<u8>, (u64, u64), (u64, u64)), ResourceAcquisitionError>
    {
        let (recordControl, recordIdentity, _) = &self.listRoots[0];
        let pathRegistry = recordControl.fpathBorrowRoot().join("registry.json");
        let mut fileRegistry = ffileOpenSelectedLeaf(recordControl, "registry.json", libc::O_RDONLY,
            *recordIdentity, ResourceAcquisitionStage::OpenRegistry, ResourceAcquisitionStage::CloseRegistry)?;
        let resultRead = fileRegistry.metadata().map_err(|errorIo|
            ResourceAcquisitionError::ferrorKeepIo(ResourceAcquisitionStage::InspectFile, &pathRegistry, errorIo))
            .and_then(|recordMetadata| fbaCaptureStableFile(&mut fileRegistry, &pathRegistry,
                ResourceAcquisitionStage::ReadRegistry).map(|baBytes|
                    (baBytes, (recordMetadata.dev(), recordMetadata.ino()))));
        let mut errorClose = ResourceAcquisitionError::ferrorCreate();
        errorClose.fnCloseFile(fileRegistry, ResourceAcquisitionStage::CloseRegistry, &pathRegistry);
        let (baRegistry, tRegistry) = match resultRead {
            Err(mut errorRead) => {
                errorRead.listIssues.append(&mut errorClose.listIssues);
                return Err(errorRead);
            }
            Ok(_) if !errorClose.listIssues.is_empty() => return Err(errorClose),
            Ok(tRead) => tRead,
        };
        fnRefuseRegisteredRoot(&baRegistry, self.sResourceName.fsBorrowName(), self.listRoots[1].1)?;
        if self.optionaltRegistry.is_some_and(|tExpected| tExpected != tRegistry)
            || (self.optionaltRegistry.is_some() && baRegistry != self.baRegistry)
        { return Err(ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::ContentsChanged)); }
        match optionalrecordHeldLeaf {
            Some(recordLeaf) => self.fnVerifyFreshCanonical(recordLeaf, &self.baCanonicalHolder)?,
            None => self.fnRequireCanonicalAbsent()?,
        }
        let tCoordinator = self.ftCheckNamedCoordinator(fileLock)?;
        self.fnCheckRoots()?;
        Ok((baRegistry, tRegistry, tCoordinator))
    }

    fn fnRequireCanonicalAbsent(&self) -> Result<(), ResourceAcquisitionError> {
        let (recordLocks, recordIdentity, _) = &self.listRoots[3];
        let sLeaf = format!("{}.lock", self.sResourceName.fsBorrowName());
        match ffileOpenSelectedLeaf(recordLocks, &sLeaf, libc::O_RDONLY, *recordIdentity,
            ResourceAcquisitionStage::OpenResourceLock, ResourceAcquisitionStage::CloseResourceLock)
        {
            Err(errorOpen) if errorOpen.optionalerrorRead.is_none()
                && errorOpen.optionalerrorRefusal.is_none() && errorOpen.listIssues.len() == 1
                && errorOpen.listIssues[0].recordStage == ResourceAcquisitionStage::OpenResourceLock
                && errorOpen.listIssues[0].errorIo.kind() == io::ErrorKind::NotFound
                && errorOpen.listIssues[0].optionaliUncertainDescriptor.is_none() => Ok(()),
            Err(errorOpen) => Err(errorOpen),
            Ok(fileExisting) => {
                let mut errorPresent = ResourceAcquisitionError::ferrorRefuse(
                    ResourceAcquisitionRefusal::CanonicalPresent);
                errorPresent.fnCloseFile(fileExisting, ResourceAcquisitionStage::CloseResourceLock,
                    &recordLocks.fpathBorrowRoot().join(&sLeaf));
                Err(errorPresent)
            }
        }
    }

    /// Acquire only a fresh canonical exclusion. This issues no admission.
    pub(crate) fn fnAcquireFreshCanonicalExclusion(&mut self, iPort: u16, optionalrecordCoordinatorDeadline: Option<Instant>)
        -> Result<(), ResourceAcquisitionError>
    {
        self.fnAcquireFreshCanonicalExclusionChecked(iPort, optionalrecordCoordinatorDeadline, |_| Ok(()))
    }

    pub(crate) fn fnAcquireFreshCanonicalExclusionForSelection(
        &mut self, iPort: u16, optionalrecordDeadline: Option<Instant>,
        listSelected: &[(PathBuf, PathBuf, (u64, u64))],
    ) -> Result<(), ResourceAcquisitionError> {
        self.fnAcquireFreshCanonicalExclusionChecked(iPort, optionalrecordDeadline,
            |recordCustody| recordCustody.fnRequireSelectedRootAssociations(listSelected))
    }

    fn fnAcquireFreshCanonicalExclusionChecked(
        &mut self, iPort: u16, optionalrecordDeadline: Option<Instant>,
        fnRequireSelection: impl Fn(&Self) -> Result<(), ResourceAcquisitionError>,
    ) -> Result<(), ResourceAcquisitionError>
    {
        if self.bCanonicalCreationAttempted {
            return Err(ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::CanonicalCreationAttempted));
        }
        let (fileCoordinator, pathCoordinator) = self.ftOpenFreshCoordinator()?;
        let fileCoordinator = self.ffileTakeFreshCoordinator(fileCoordinator, &pathCoordinator, optionalrecordDeadline)?;
        let resultAcquire = self.fnCreateFreshCanonicalUnderCoordinator(iPort, &fileCoordinator, fnRequireSelection);
        let resultRelease = fgenericReleaseFreshCoordinator(fileCoordinator, &pathCoordinator, resultAcquire);
        self.bCanonicalExclusionVerified = resultRelease.is_ok();
        resultRelease
    }

    fn fnCreateFreshCanonicalUnderCoordinator(
        &mut self, iPort: u16, fileCoordinator: &File,
        fnRequireSelection: impl Fn(&Self) -> Result<(), ResourceAcquisitionError>,
    ) -> Result<(), ResourceAcquisitionError>
    {
        self.ftReadFreshSource(fileCoordinator, None)?;
        let baHolder = self.fbaBuildCanonicalHolderPayload(iPort)?;
        let recordLeaf = self.frecordBuildFreshLeaf(".lock")?;
        fnRequireSelection(self)?;
        let (recordLocks, _, optionalfileRoot) = &self.listRoots[3];
        let pathLock = recordLocks.fpathBorrowRoot().join(recordLeaf.fsBorrowName());
        self.bCanonicalCreationAttempted = true;
        let fileLock = ffileCreateExclusiveLeaf(optionalfileRoot.as_ref().unwrap(), &recordLeaf).map_err(|errorIo|
            ResourceAcquisitionError::ferrorKeepIo(ResourceAcquisitionStage::CreateResourceLock, &pathLock, errorIo))?;
        self.optionalfileCanonicalExclusion = Some(ffileAcquireExclusion(fileLock, &pathLock,
            ResourceAcquisitionStage::AcquireResourceLock, ResourceAcquisitionStage::CloseResourceLock)?);
        self.fnVerifyFreshCanonical(&recordLeaf, &[])?;
        let fileLock = self.optionalfileCanonicalExclusion.as_mut().unwrap();
        fileLock.write_all(&baHolder).map_err(|errorIo|
            ResourceAcquisitionError::ferrorKeepIo(ResourceAcquisitionStage::WriteHolder, &pathLock, errorIo))?;
        fileLock.flush().map_err(|errorIo|
            ResourceAcquisitionError::ferrorKeepIo(ResourceAcquisitionStage::FlushHolder, &pathLock, errorIo))?;
        self.ftCheckNamedCoordinator(fileCoordinator)?;
        self.fnVerifyFreshCanonical(&recordLeaf, &baHolder)?;
        fnRequireSelection(self)?;
        self.baCanonicalHolder = baHolder;
        Ok(())
    }

    fn fnVerifyFreshCanonical(&self, recordLeaf: &JournalDiskLeaf, baExpected: &[u8])
        -> Result<(), ResourceAcquisitionError>
    {
        self.fnCheckRoots()?;
        let (recordLocks, recordIdentity, _) = &self.listRoots[3];
        let pathLock = recordLocks.fpathBorrowRoot().join(recordLeaf.fsBorrowName());
        let sLeaf = recordLeaf.fsBorrowName().to_str()
            .ok_or_else(|| ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::InvalidResource))?;
        let fileLock = self.optionalfileCanonicalExclusion.as_ref().unwrap();
        let mut fileNamed = ffileOpenSelectedLeaf(recordLocks, sLeaf, libc::O_RDONLY, *recordIdentity,
            ResourceAcquisitionStage::OpenResourceLock, ResourceAcquisitionStage::CloseResourceLock)?;
        let resultVerify = (|| {
            let ferrorInspect = |errorIo| ResourceAcquisitionError::ferrorKeepIo(ResourceAcquisitionStage::InspectFile, &pathLock, errorIo);
            let recordHeld = fileLock.metadata().map_err(ferrorInspect)?;
            let recordNamed = fileNamed.metadata().map_err(ferrorInspect)?;
            if ![&recordHeld, &recordNamed].into_iter().all(|recordMetadata| {
                recordMetadata.is_file() && recordMetadata.nlink() == 1
                    && recordMetadata.uid() == recordIdentity.iUser && recordMetadata.mode() & 0o7777 == 0o600
            }) || !fbSameCapturedFile(&recordHeld, &recordNamed)
            {
                return Err(ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::NamedFileChanged));
            }
            let mut baObserved = Vec::new();
            (&mut fileNamed).take(baExpected.len() as u64 + 1).read_to_end(&mut baObserved).map_err(|errorIo|
                ResourceAcquisitionError::ferrorKeepIo(ResourceAcquisitionStage::ReadHolder, &pathLock, errorIo))?;
            if baObserved != baExpected || !fbSameCapturedFile(&recordNamed, &fileNamed.metadata().map_err(ferrorInspect)?) {
                return Err(ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::ContentsChanged));
            }
            Ok(())
        })();
        let bVerified = resultVerify.is_ok();
        let mut errorVerify = resultVerify.err().unwrap_or_else(ResourceAcquisitionError::ferrorCreate);
        errorVerify.fnCloseFile(fileNamed, ResourceAcquisitionStage::CloseResourceLock, &pathLock);
        if !bVerified || !errorVerify.listIssues.is_empty() { return Err(errorVerify); }
        Ok(())
    }

    fn ftCheckNamedCoordinator(&self, fileLock: &File) -> Result<(u64, u64), ResourceAcquisitionError> {
        let (recordControl, recordIdentity, _) = &self.listRoots[0];
        let pathLock = recordControl.fpathBorrowRoot().join("registry.lock");
        let recordHeld = fileLock.metadata().map_err(|errorIo|
            ResourceAcquisitionError::ferrorKeepIo(ResourceAcquisitionStage::InspectFile, &pathLock, errorIo))?;
        let tHeld = (recordHeld.dev(), recordHeld.ino());
        let fileNamed = ffileOpenSelectedLeaf(recordControl, "registry.lock", libc::O_RDONLY,
            *recordIdentity, ResourceAcquisitionStage::InspectFile, ResourceAcquisitionStage::CloseRegistryLock)?;
        let resultNamed = fileNamed.metadata();
        let mut errorCheck = ResourceAcquisitionError::ferrorCreate();
        errorCheck.fnCloseFile(fileNamed, ResourceAcquisitionStage::CloseRegistryLock, &pathLock);
        match resultNamed {
            Err(errorIo) => errorCheck.listIssues.insert(0, ResourceAcquisitionIssue {
                recordStage: ResourceAcquisitionStage::InspectFile, pathOperand: pathLock,
                errorIo, optionaliUncertainDescriptor: None }),
            Ok(recordNamed) if (recordNamed.dev(), recordNamed.ino()) != tHeld
                || self.optionaltCoordinator.is_some_and(|tExpected| tExpected != tHeld) => {
                errorCheck.optionalerrorRefusal = Some(ResourceAcquisitionRefusal::NamedFileChanged);
            }
            Ok(_) => {}
        }
        if errorCheck.optionalerrorRefusal.is_some() || !errorCheck.listIssues.is_empty() {
            Err(errorCheck)
        } else { Ok(tHeld) }
    }

    pub(crate) fn fnRevalidate(&self) -> Result<(), ResourceAcquisitionError> {
        self.fnRevalidateWithCoordinatorDeadline(None)
    }

    pub(crate) fn fnRevalidateWithCoordinatorDeadline(&self, optionalrecordDeadline: Option<Instant>)
        -> Result<(), ResourceAcquisitionError>
    {
        self.ftCaptureTransaction(optionalrecordDeadline).map(|_| ())
    }

    fn fbCanRetryClaimContention(&self, errorAcquire: &ResourceAcquisitionError) -> bool {
        let [errorIssue] = errorAcquire.listIssues.as_slice() else { return false; };
        !self.bCanonicalCreationAttempted && !self.bCanonicalExclusionVerified
            && self.optionalfileCanonicalExclusion.is_none() && self.baCanonicalHolder.is_empty()
            && self.optionaltRegistry.is_some() && self.optionaltCoordinator.is_some()
            && self.listRoots.len() == 4 && self.listRoots.iter().all(|(_, _, optionalfile)| optionalfile.is_some())
            && errorAcquire.optionalerrorRefusal.is_none() && errorAcquire.optionalerrorRead.is_none()
            && errorAcquire.listRetainedExclusionDescriptors.is_empty() && errorIssue.optionaliUncertainDescriptor.is_none()
            && errorIssue.recordStage == ResourceAcquisitionStage::AcquireRegistryLock
            && errorIssue.errorIo.kind() == io::ErrorKind::WouldBlock
            && errorIssue.pathOperand == self.fpathBorrowControlRoot().join("registry.lock")
    }

    /// Call outside the claim guards. Only fresh root custody is shared with the read-only worker.
    /// The caller supplies the authoritative retry mode and enforces the deadline at final commit.
    pub(crate) async fn frecordRetryClaimAfterCoordinatorContention(
        recordCustody: &Arc<Self>, recordEngine: &BrowserBootstrapEngine,
        errorAcquire: ResourceAcquisitionError, recordPriorTarget: ClaimTargetObservation,
        recordRetryMode: ClaimProjectMode, recordDeadline: Instant,
    ) -> Result<ClaimTargetObservation, ClaimCoordinatorRetryError> {
        if !recordCustody.fbCanRetryClaimContention(&errorAcquire) || Instant::now() >= recordDeadline {
            return Err(ClaimCoordinatorRetryError::Resource(errorAcquire));
        }
        let sName = &recordCustody.sResourceName;
        recordPriorTarget.fnRequireName(sName).map_err(ClaimCoordinatorRetryError::Target)?;
        let recordWorkerCustody = Arc::clone(recordCustody);
        tokio::task::spawn_blocking(move || recordWorkerCustody.fnRevalidateWithCoordinatorDeadline(Some(recordDeadline)))
            .await.map_err(|errorWorker| ClaimCoordinatorRetryError::Resource(
                ResourceAcquisitionError::ferrorKeepFreshStartupWorkerFailure(
                    recordCustody.fpathBorrowControlRoot(), io::Error::other(errorWorker))))?
            .map_err(ClaimCoordinatorRetryError::Resource)?;
        if Instant::now() >= recordDeadline {
            return Err(ClaimCoordinatorRetryError::Resource(errorAcquire));
        }
        // An observation begun in time reports a changed target before the commit deadline check.
        let recordCurrent = recordPriorTarget.frecordReobserve(sName, recordRetryMode).await
            .map_err(ClaimCoordinatorRetryError::Target)?;
        // Python checks Quit on queue entry. Sticky teardown is checked only under both claim locks.
        if recordEngine.fbQuitAdmissionGateClosed().map_err(ClaimCoordinatorRetryError::Admission)? {
            return Err(ClaimCoordinatorRetryError::QuitAdmissionsClosed);
        }
        if Instant::now() >= recordDeadline {
            return Err(ClaimCoordinatorRetryError::Resource(errorAcquire));
        }
        Ok(recordCurrent)
    }

    /// Observe prior journal bytes while retaining the verified fresh canonical flock.
    pub(crate) fn frecordReadFreshPriorJournal(
        &self, recordPolicy: JournalIntegerDigitPolicy, recordProfile: JournalJsonDiagnosticProfile,
        optionalrecordCoordinatorDeadline: Option<Instant>,
    ) -> Result<JournalDiskSnapshot, ResourceAcquisitionError> {
        self.frecordReadFreshPriorJournalChecked(
            recordPolicy, recordProfile, optionalrecordCoordinatorDeadline, |_| Ok(()))
    }

    pub(crate) fn frecordReadFreshPriorJournalForSelection(
        &self, recordPolicy: JournalIntegerDigitPolicy, recordProfile: JournalJsonDiagnosticProfile,
        optionalrecordDeadline: Option<Instant>, listSelected: &[(PathBuf, PathBuf, (u64, u64))],
    ) -> Result<JournalDiskSnapshot, ResourceAcquisitionError> {
        self.frecordReadFreshPriorJournalChecked(recordPolicy, recordProfile, optionalrecordDeadline,
            |recordCustody| recordCustody.fnRequireSelectedRootAssociations(listSelected))
    }

    fn frecordReadFreshPriorJournalChecked(
        &self, recordPolicy: JournalIntegerDigitPolicy, recordProfile: JournalJsonDiagnosticProfile,
        optionalrecordDeadline: Option<Instant>,
        fnRequireSelection: impl Fn(&Self) -> Result<(), ResourceAcquisitionError>,
    ) -> Result<JournalDiskSnapshot, ResourceAcquisitionError> {
        if self.iProcessPid != std::process::id() {
            return Err(ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::WrongProcess));
        }
        let (recordRoot, recordIdentity, optionalfileRoot) = &self.listRoots[2];
        let fileRoot = optionalfileRoot.as_ref().ok_or_else(||
            ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::Closed))?;
        if !self.bCanonicalExclusionVerified || self.optionalfileCanonicalExclusion.is_none() {
            return Err(ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::CanonicalExclusionUnverified));
        }
        if recordRoot.fsBorrowResourceId() != self.identityResource.fsBorrowId() {
            return Err(ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::InvalidResource));
        }
        let recordHeldLeaf = self.frecordBuildFreshLeaf(".lock")?;
        let recordJournalLeaf = self.frecordBuildFreshLeaf(".operationJournal")?;
        self.fnCheckFreshJournalCustody(&recordHeldLeaf, optionalrecordDeadline, &fnRequireSelection)?;
        let recordCapture = frecordCaptureFromRetainedRoot(
            fileRoot, recordIdentity.iDevice, recordIdentity.iInode, recordRoot, &recordJournalLeaf);
        if let Err(mut errorChanged) =
            self.fnCheckFreshJournalCustody(&recordHeldLeaf, optionalrecordDeadline, &fnRequireSelection)
        {
            if let JournalDiskCapture::Unreadable(mut errorRead) = recordCapture {
                if let Some(errorRoot) = errorChanged.optionalerrorRead.take() {
                    errorRead.fnAppendRootFailure(errorRoot);
                }
                errorChanged.optionalerrorRead = Some(errorRead);
            }
            return Err(errorChanged);
        }
        Ok(frecordClassifyJournalSnapshot(recordCapture, recordPolicy, recordProfile))
    }

    fn frecordBuildFreshLeaf(&self, sSuffix: &str) -> Result<JournalDiskLeaf, ResourceAcquisitionError> {
        JournalDiskLeaf::frecordCreate(format!("{}{}", self.sResourceName.fsBorrowName(), sSuffix).into())
            .map_err(|_| ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::InvalidResource))
    }

    fn fnCheckFreshJournalCustody(&self, recordHeldLeaf: &JournalDiskLeaf,
        optionalrecordDeadline: Option<Instant>,
        fnRequireSelection: impl Fn(&Self) -> Result<(), ResourceAcquisitionError>,
    ) -> Result<(), ResourceAcquisitionError> {
        let (fileCoordinator, pathCoordinator) = self.ftOpenFreshCoordinator()?;
        let fileCoordinator = self.ffileTakeFreshCoordinator(
            fileCoordinator, &pathCoordinator, optionalrecordDeadline)?;
        let resultCheck = self.ftReadFreshSource(&fileCoordinator, Some(recordHeldLeaf))
            .and_then(|_| fnRequireSelection(self));
        fgenericReleaseFreshCoordinator(fileCoordinator, &pathCoordinator, resultCheck)
    }

    pub(crate) fn fnRevalidateHeldFreshSelection(
        &self, listSelected: &[(PathBuf, PathBuf, (u64, u64))],
    ) -> Result<(), ResourceAcquisitionError> {
        if self.iProcessPid != std::process::id() {
            return Err(ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::WrongProcess));
        }
        if !self.bCanonicalExclusionVerified || self.optionalfileCanonicalExclusion.is_none() {
            return Err(ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::CanonicalExclusionUnverified));
        }
        let recordLeaf = self.frecordBuildFreshLeaf(".lock")?;
        self.fnCheckFreshJournalCustody(&recordLeaf, None,
            |recordCustody| recordCustody.fnRequireSelectedRootAssociations(listSelected))
    }

    #[cfg(test)]
    pub(crate) fn ffileDuplicateFreshExclusionForFixture(&self) -> File {
        self.optionalfileCanonicalExclusion.as_ref().unwrap().try_clone().unwrap()
    }

    fn fnCloseOwnedRoots(&mut self, errorClose: &mut ResourceAcquisitionError) {
        for (recordRoot, _, optionalfile) in self.listRoots.iter_mut().rev() {
            if let Some(fileRoot) = optionalfile.take() {
                errorClose.fnCloseFile(fileRoot, ResourceAcquisitionStage::CloseDirectory,
                    recordRoot.fpathBorrowRoot());
            }
        }
    }

    /// Close this custody. Successful closure does not resolve any earlier uncertainty.
    pub(crate) fn fnClose(&mut self) -> Result<(), ResourceAcquisitionError> {
        let mut errorClose = ResourceAcquisitionError::ferrorCreate();
        if self.optionalfileCanonicalExclusion.is_some() && self.iProcessPid != std::process::id() {
            return Err(ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::WrongProcess));
        }
        self.bCanonicalExclusionVerified = false;
        if let Some(fileCanonical) = self.optionalfileCanonicalExclusion.take() {
            let pathLock = self.listRoots[3].0.fpathBorrowRoot().join(format!("{}.lock", self.sResourceName.fsBorrowName()));
            errorClose.fnReleaseLock(fileCanonical, &pathLock,
                ResourceAcquisitionStage::UnlockResource, ResourceAcquisitionStage::CloseResourceLock);
        }
        self.fnCloseOwnedRoots(&mut errorClose);
        if errorClose.listIssues.is_empty() { Ok(()) } else { Err(errorClose) }
    }

    pub(crate) fn ftBorrowResource(&self) -> (&ResourceName, &ResourceId) {
        (&self.sResourceName, &self.identityResource)
    }

    pub(crate) fn fbMatchesParentRootsAndRegistry(
        &self, listExpected: [(&ConfiguredJournalRoot, (u64, u64)); 4],
        tRegistry: (u64, u64), baRegistry: &[u8],
    ) -> bool {
        self.optionaltRegistry == Some(tRegistry) && self.baRegistry.as_slice() == baRegistry
            && self.listRoots.len() == listExpected.len()
            && self.listRoots.iter().zip(listExpected).all(
                |((recordRoot, recordIdentity, _), (recordExpected, tExpected))| {
                    recordRoot.fpathBorrowRoot() == recordExpected.fpathBorrowRoot()
                        && recordRoot.fsBorrowResourceId() == recordExpected.fsBorrowResourceId()
                        && (recordIdentity.iDevice, recordIdentity.iInode) == tExpected
                })
    }

    /// Inspect the same held descriptor after the selection-aware journal recheck.
    pub(crate) fn foptionaltInspectVerifiedFreshHolder(&self) -> io::Result<Option<((u64, u64), &[u8])>> {
        let Some(fileLock) = self.optionalfileCanonicalExclusion.as_ref().filter(|_| self.bCanonicalExclusionVerified)
        else { return Ok(None); };
        let recordMetadata = fileLock.metadata()?;
        Ok(Some(((recordMetadata.dev(), recordMetadata.ino()), &self.baCanonicalHolder)))
    }

    pub(crate) fn fpathBorrowControlRoot(&self) -> &Path {
        self.listRoots[0].0.fpathBorrowRoot()
    }
}

#[cfg(test)]
pub(crate) fn fpathCreateFreshStartupFixture() -> PathBuf {
    use std::os::unix::fs::PermissionsExt;
    use std::sync::atomic::{AtomicUsize, Ordering};
    static I_NEXT_STARTUP_FIXTURE: AtomicUsize = AtomicUsize::new(0);
    let pathControl = std::env::temp_dir().canonicalize().unwrap().join(format!(
        "vaibify-fresh-startup-{}-{}", std::process::id(),
        I_NEXT_STARTUP_FIXTURE.fetch_add(1, Ordering::Relaxed)));
    fs::create_dir(&pathControl).unwrap();
    fs::set_permissions(&pathControl, fs::Permissions::from_mode(0o700)).unwrap();
    for sLeaf in ["project", "journal", "locks"] { fs::create_dir(pathControl.join(sLeaf)).unwrap(); }
    for (sLeaf, baBytes) in [("registry.json", b"{\"listProjects\":[]}".as_slice()), ("registry.lock", b"".as_slice())] {
        fs::write(pathControl.join(sLeaf), baBytes).unwrap();
        fs::set_permissions(pathControl.join(sLeaf), fs::Permissions::from_mode(0o600)).unwrap();
    }
    pathControl
}

#[cfg(test)]
mod freshStartupTests {
    use super::*;
    use crate::dockerContainerRead::ClaimContainerResolution;
    use crate::dockerContainerRead::tests::{
        flistFinishContainerProtocolFixture, ftBindContainerProtocolFixture, ftStartGatedContainerProtocolFixture,
    };
    use std::fs::OpenOptions;
    use std::os::unix::fs::{symlink, OpenOptionsExt, PermissionsExt};

    fn frecordCaptureFixture(pathControl: &Path) -> Result<FreshStartupRootCustody, ResourceAcquisitionError> {
        FreshStartupRootCustody::frecordCapture(ResourceName::fsCreate("Fresh Name".into()),
            ResourceId::fidentityCreateId("different-resource-id".into()),
            ConfiguredJournalRoot::frecordCreate("different-resource-id".into(), pathControl.into()).unwrap(),
            ConfiguredJournalRoot::frecordCreate("different-resource-id".into(), pathControl.join("project")).unwrap(),
            ConfiguredJournalRoot::frecordCreate("different-resource-id".into(), pathControl.join("journal")).unwrap(),
            ConfiguredJournalRoot::frecordCreate("different-resource-id".into(), pathControl.join("locks")).unwrap())
    }

    fn ftHoldFreshClaimRetryFixture() -> (PathBuf, Arc<FreshStartupRootCustody>, File, ResourceAcquisitionError) {
        let pathControl = fpathCreateFreshStartupFixture();
        let recordCustody = Arc::new(frecordCaptureFixture(&pathControl).unwrap());
        let filePeer = OpenOptions::new().read(true).write(true).open(pathControl.join("registry.lock")).unwrap();
        fnAcquireCanonicalLock(&filePeer).unwrap();
        let errorBusy = recordCustody.fnRevalidate().unwrap_err();
        assert_eq!(errorBusy.listIssues.len(), 1);
        assert_eq!(errorBusy.listIssues[0].recordStage, ResourceAcquisitionStage::AcquireRegistryLock);
        assert_eq!(errorBusy.listIssues[0].errorIo.kind(), io::ErrorKind::WouldBlock);
        (pathControl, recordCustody, filePeer, errorBusy)
    }

    fn fnDisposeFreshClaimRetryFixture(pathControl: PathBuf, recordCustody: Arc<FreshStartupRootCustody>) {
        assert!(!pathControl.join("locks/Fresh Name.lock").exists());
        Arc::try_unwrap(recordCustody).ok().unwrap().fnClose().unwrap();
        fs::remove_dir_all(pathControl).unwrap();
    }

    #[tokio::test]
    async fn fnReobserveAClaimOnlyAfterTheSharedCoordinatorIsReleased() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let (pathControl, recordCustody, filePeer, errorBusy) = ftHoldFreshClaimRetryFixture();
        let sName = recordCustody.ftBorrowResource().0.clone();
        let recordPrior = ClaimTargetObservation::frecordObserve(sName, ClaimProjectMode::Container(None)).await.unwrap();
        let (recordDocker, mut recordWaitRequested, recordReply, taskProtocol) = ftStartGatedContainerProtocolFixture(vec![
            Some((200, r#"{"ApiVersion":"1.24"}"#.into())), Some((200, "[]".into())),
        ]).await;
        let recordDeadline = Instant::now() + Duration::from_secs(3);
        let mut futureRetry = Box::pin(FreshStartupRootCustody::frecordRetryClaimAfterCoordinatorContention(
            &recordCustody, &recordEngine, errorBusy, recordPrior, ClaimProjectMode::Container(Some(recordDocker)), recordDeadline));
        tokio::select! {
            resultRetry = &mut futureRetry => panic!("retry returned with a contended coordinator: {resultRetry:?}"),
            _ = &mut recordWaitRequested => panic!("Docker was queried before coordinator release"),
            _ = tokio::time::sleep(Duration::from_millis(30)) => (),
        }
        filePeer.unlock().unwrap();
        let sRequest = tokio::time::timeout(Duration::from_secs(2), async {
            tokio::select! {
                resultRetry = &mut futureRetry => panic!("retry returned without reobservation: {resultRetry:?}"),
                resultRequested = recordWaitRequested => resultRequested.unwrap(),
            }
        }).await.unwrap();
        assert!(sRequest.starts_with("GET /v1.24/containers/json?"));
        fnAcquireCanonicalLock(&filePeer).unwrap();
        recordReply.send(()).unwrap();
        let recordRetry = futureRetry.as_mut().await.unwrap();
        assert_eq!(recordRetry.frecordBorrowResolution(), &ClaimContainerResolution::Absent);
        assert_eq!(recordRetry.foptionalsBorrowClaimId(), None);
        drop(futureRetry);
        assert_eq!(flistFinishContainerProtocolFixture(taskProtocol).await.len(), 2);
        filePeer.unlock().unwrap();
        diskSystem::fnCloseFile(filePeer).unwrap();
        fnDisposeFreshClaimRetryFixture(pathControl, recordCustody);
    }

    #[tokio::test]
    async fn fnRefusePersistentOrExpiredClaimCoordinatorContentionWithoutQueryingDocker() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let (pathControl, recordCustody, filePeer, _) = ftHoldFreshClaimRetryFixture();
        let (recordDocker, recordListener) = ftBindContainerProtocolFixture().await;
        for recordWait in [Duration::ZERO, Duration::from_millis(35)] {
            let mut errorBusy = recordCustody.fnRevalidate().unwrap_err();
            let sOriginalMessage = "fixture original coordinator refusal";
            errorBusy.listIssues[0].errorIo = io::Error::new(io::ErrorKind::WouldBlock, sOriginalMessage);
            let recordPrior = ClaimTargetObservation::frecordObserve(recordCustody.sResourceName.clone(),
                ClaimProjectMode::Host).await.unwrap();
            let recordDeadline = Instant::now() + recordWait;
            let resultRetry = tokio::time::timeout(Duration::from_millis(500),
                FreshStartupRootCustody::frecordRetryClaimAfterCoordinatorContention(
                    &recordCustody, &recordEngine, errorBusy, recordPrior, ClaimProjectMode::Container(Some(recordDocker.clone())), recordDeadline),
            ).await.unwrap();
            assert!(Instant::now() >= recordDeadline);
            assert!(matches!(resultRetry, Err(ClaimCoordinatorRetryError::Resource(errorRetry))
                if recordCustody.fbCanRetryClaimContention(&errorRetry)
                    && (!recordWait.is_zero() || errorRetry.listIssues[0].errorIo.to_string() == sOriginalMessage)));
        }
        let futureAccept = recordListener.accept();
        tokio::pin!(futureAccept);
        assert!(futures_util::poll!(&mut futureAccept).is_pending());
        filePeer.unlock().unwrap();
        diskSystem::fnCloseFile(filePeer).unwrap();
        fnDisposeFreshClaimRetryFixture(pathControl, recordCustody);
    }

    #[tokio::test]
    async fn fnReturnTheChangedClaimTargetBeforeAnOverdueStableRetry() {
        for (bChanged, bQuit, bSticky) in [
            (true, true, false), (false, true, false), (false, false, true), (false, false, false),
        ] {
            let recordEngine = BrowserBootstrapEngine::frecordCreate();
            let (pathControl, recordCustody, filePeer, mut errorBusy) = ftHoldFreshClaimRetryFixture();
            let sOriginalMessage = "fixture original coordinator refusal";
            errorBusy.listIssues[0].errorIo = io::Error::new(io::ErrorKind::WouldBlock, sOriginalMessage);
            let recordInitialMode = if bChanged { ClaimProjectMode::Host } else { ClaimProjectMode::Container(None) };
            let recordPrior = ClaimTargetObservation::frecordObserve(recordCustody.sResourceName.clone(), recordInitialMode).await.unwrap();
            filePeer.unlock().unwrap();
            diskSystem::fnCloseFile(filePeer).unwrap();
            let (recordDocker, recordWaitRequested, recordReply, taskProtocol) = ftStartGatedContainerProtocolFixture(vec![
                Some((200, r#"{"ApiVersion":"1.24"}"#.into())), Some((200, "[]".into())),
            ]).await;
            let recordDeadline = Instant::now() + Duration::from_secs(2);
            let mut futureRetry = Box::pin(FreshStartupRootCustody::frecordRetryClaimAfterCoordinatorContention(
                &recordCustody, &recordEngine, errorBusy, recordPrior, ClaimProjectMode::Container(Some(recordDocker)), recordDeadline));
            tokio::select! {
                resultRetry = &mut futureRetry => panic!("retry returned before reobservation: {resultRetry:?}"),
                resultRequested = recordWaitRequested => assert!(resultRequested.unwrap().starts_with("GET /v1.24/containers/json?")),
            }
            if bQuit { recordEngine.fsCloseAdmissions(None).unwrap(); }
            if bSticky { recordEngine.fnCloseAppMutationAdmissions().unwrap(); }
            tokio::time::sleep_until(tokio::time::Instant::from_std(recordDeadline)).await;
            recordReply.send(()).unwrap();
            let resultRetry = futureRetry.as_mut().await;
            if bChanged {
                assert!(matches!(resultRetry, Err(ClaimCoordinatorRetryError::Target(
                    ClaimTargetChange::ContainerId(ClaimContainerResolution::Absent)))));
            } else if bQuit {
                assert!(matches!(resultRetry, Err(ClaimCoordinatorRetryError::QuitAdmissionsClosed)));
            } else {
                assert!(matches!(resultRetry, Err(ClaimCoordinatorRetryError::Resource(errorRetry))
                    if recordCustody.fbCanRetryClaimContention(&errorRetry)
                        && errorRetry.listIssues[0].errorIo.to_string() == sOriginalMessage));
            }
            drop(futureRetry);
            assert_eq!(flistFinishContainerProtocolFixture(taskProtocol).await.len(), 2);
            fnDisposeFreshClaimRetryFixture(pathControl, recordCustody);
        }
    }

    #[tokio::test]
    async fn fnRejectChangedFreshClaimRootsAfterTheCoordinatorWait() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let (pathControl, recordCustody, filePeer, errorBusy) = ftHoldFreshClaimRetryFixture();
        let recordPrior = ClaimTargetObservation::frecordObserve(recordCustody.sResourceName.clone(), ClaimProjectMode::Host).await.unwrap();
        let mut futureRetry = Box::pin(FreshStartupRootCustody::frecordRetryClaimAfterCoordinatorContention(
            &recordCustody, &recordEngine, errorBusy, recordPrior, ClaimProjectMode::Host, Instant::now() + Duration::from_secs(3)));
        tokio::select! {
            resultRetry = &mut futureRetry => panic!("retry returned with a contended coordinator: {resultRetry:?}"),
            _ = tokio::time::sleep(Duration::from_millis(30)) => (),
        }
        fs::rename(pathControl.join("project"), pathControl.join("prior-project")).unwrap();
        fs::create_dir(pathControl.join("project")).unwrap();
        filePeer.unlock().unwrap();
        diskSystem::fnCloseFile(filePeer).unwrap();
        assert!(matches!(futureRetry.as_mut().await, Err(ClaimCoordinatorRetryError::Resource(errorRetry))
            if errorRetry.optionalerrorRefusal == Some(ResourceAcquisitionRefusal::RootChanged)));
        drop(futureRetry);
        fnDisposeFreshClaimRetryFixture(pathControl, recordCustody);
    }

    #[tokio::test]
    async fn fnRejectClaimRetriesWithAnyOtherAcquisitionOrCloseIssue() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let (pathControl, recordCustody, filePeer, _) = ftHoldFreshClaimRetryFixture();
        let pathCoordinator = pathControl.join("registry.lock");
        let (recordDocker, recordListener) = ftBindContainerProtocolFixture().await;
        for sFault in ["stage", "path", "io", "close", "descriptor", "retained", "refusal"] {
            let mut errorAcquire = recordCustody.fnRevalidate().unwrap_err();
            match sFault {
                "stage" => errorAcquire.listIssues[0].recordStage = ResourceAcquisitionStage::AcquireResourceLock,
                "path" => errorAcquire.listIssues[0].pathOperand = pathControl.join("unrelated.lock"),
                "io" => errorAcquire.listIssues[0].errorIo = io::Error::from(io::ErrorKind::PermissionDenied),
                "close" => errorAcquire.listIssues.push(ResourceAcquisitionIssue {
                    recordStage: ResourceAcquisitionStage::CloseRegistryLock, pathOperand: pathCoordinator.clone(),
                    errorIo: io::Error::other("fixture close failure"), optionaliUncertainDescriptor: None,
                }),
                "descriptor" => errorAcquire.listIssues[0].optionaliUncertainDescriptor = Some(-1),
                "retained" => errorAcquire.listRetainedExclusionDescriptors.push(-1),
                _ => errorAcquire.optionalerrorRefusal = Some(ResourceAcquisitionRefusal::NamedFileChanged),
            }
            let recordPrior = ClaimTargetObservation::frecordObserve(recordCustody.sResourceName.clone(), ClaimProjectMode::Host).await.unwrap();
            let recordDeadline = Instant::now() + Duration::from_secs(3);
            let mut futureRetry = Box::pin(FreshStartupRootCustody::frecordRetryClaimAfterCoordinatorContention(
                &recordCustody, &recordEngine, errorAcquire, recordPrior, ClaimProjectMode::Container(Some(recordDocker.clone())), recordDeadline));
            assert!(matches!(futures_util::poll!(&mut futureRetry), std::task::Poll::Ready(Err(ClaimCoordinatorRetryError::Resource(errorRetry)))
                if !recordCustody.fbCanRetryClaimContention(&errorRetry)), "retry accepted {sFault}");
        }
        let futureAccept = recordListener.accept();
        tokio::pin!(futureAccept);
        assert!(futures_util::poll!(&mut futureAccept).is_pending());
        let errorBusy = recordCustody.fnRevalidate().unwrap_err();
        let recordWrongTarget = ClaimTargetObservation::frecordObserve(ResourceName::fsCreate("Different Name".into()),
            ClaimProjectMode::Host).await.unwrap();
        {
            let futureRetry = FreshStartupRootCustody::frecordRetryClaimAfterCoordinatorContention(
                &recordCustody, &recordEngine, errorBusy, recordWrongTarget, ClaimProjectMode::Host, Instant::now() + Duration::from_secs(3));
            tokio::pin!(futureRetry);
            assert!(matches!(futures_util::poll!(&mut futureRetry), std::task::Poll::Ready(Err(
                ClaimCoordinatorRetryError::Target(ClaimTargetChange::Name)))));
        }
        filePeer.unlock().unwrap();
        diskSystem::fnCloseFile(filePeer).unwrap();
        fnDisposeFreshClaimRetryFixture(pathControl, recordCustody);
    }

    #[tokio::test]
    async fn fnKeepAnExistingCanonicalFlockOutsideTheClaimRetryWorker() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let (pathControl, recordCustody, filePeer, errorBusy) = ftHoldFreshClaimRetryFixture();
        filePeer.unlock().unwrap();
        diskSystem::fnCloseFile(filePeer).unwrap();
        let mut recordCustody = Arc::try_unwrap(recordCustody).ok().unwrap();
        let pathCanonical = pathControl.join("locks/Fresh Name.lock");
        let baHolder = b"fixture holder bytes";
        fs::write(&pathCanonical, baHolder).unwrap();
        fs::set_permissions(&pathCanonical, fs::Permissions::from_mode(0o600)).unwrap();
        let fileCanonical = OpenOptions::new().read(true).write(true).open(&pathCanonical).unwrap();
        fnAcquireCanonicalLock(&fileCanonical).unwrap();
        recordCustody.bCanonicalCreationAttempted = true;
        recordCustody.bCanonicalExclusionVerified = true;
        recordCustody.optionalfileCanonicalExclusion = Some(fileCanonical);
        recordCustody.baCanonicalHolder = baHolder.to_vec();
        let recordCustody = Arc::new(recordCustody);
        let recordPrior = ClaimTargetObservation::frecordObserve(recordCustody.sResourceName.clone(), ClaimProjectMode::Host).await.unwrap();
        let resultRetry = FreshStartupRootCustody::frecordRetryClaimAfterCoordinatorContention(
            &recordCustody, &recordEngine, errorBusy, recordPrior, ClaimProjectMode::Host, Instant::now() + Duration::from_secs(3)).await;
        assert!(matches!(resultRetry, Err(ClaimCoordinatorRetryError::Resource(errorRetry))
            if errorRetry.listIssues.len() == 1 && errorRetry.listIssues[0].recordStage == ResourceAcquisitionStage::AcquireRegistryLock));
        let fileRival = OpenOptions::new().read(true).write(true).open(&pathCanonical).unwrap();
        assert_eq!(fnAcquireCanonicalLock(&fileRival).unwrap_err().kind(), io::ErrorKind::WouldBlock);
        assert_eq!(fs::read(&pathCanonical).unwrap(), baHolder);
        diskSystem::fnCloseFile(fileRival).unwrap();
        Arc::try_unwrap(recordCustody).ok().unwrap().fnClose().unwrap();
        fs::remove_dir_all(pathControl).unwrap();
    }

    #[tokio::test]
    async fn fnKeepFreshRootsWithTheCallerWhenTheClaimRetryIsCanceled() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let (pathControl, recordCustody, filePeer, errorBusy) = ftHoldFreshClaimRetryFixture();
        let (recordDocker, recordListener) = ftBindContainerProtocolFixture().await;
        let recordPrior = ClaimTargetObservation::frecordObserve(recordCustody.sResourceName.clone(), ClaimProjectMode::Host).await.unwrap();
        let mut futureRetry = Box::pin(FreshStartupRootCustody::frecordRetryClaimAfterCoordinatorContention(
            &recordCustody, &recordEngine, errorBusy, recordPrior, ClaimProjectMode::Container(Some(recordDocker)),
            Instant::now() + Duration::from_secs(3)));
        assert!(futures_util::poll!(&mut futureRetry).is_pending());
        assert_eq!(Arc::strong_count(&recordCustody), 2);
        drop(futureRetry);
        filePeer.unlock().unwrap();
        diskSystem::fnCloseFile(filePeer).unwrap();
        tokio::time::timeout(Duration::from_secs(2), async {
            while Arc::strong_count(&recordCustody) != 1 { tokio::time::sleep(Duration::from_millis(10)).await; }
        }).await.unwrap();
        let futureAccept = recordListener.accept();
        tokio::pin!(futureAccept);
        assert!(futures_util::poll!(&mut futureAccept).is_pending());
        recordCustody.fnRevalidate().unwrap();
        fnDisposeFreshClaimRetryFixture(pathControl, recordCustody);
    }

    fn frecordObserveFixturePriorJournal(recordCustody: &FreshStartupRootCustody)
        -> Result<JournalDiskSnapshot, ResourceAcquisitionError>
    {
        recordCustody.frecordReadFreshPriorJournal(JournalIntegerDigitPolicy::frecordCreate(4300).unwrap(),
            JournalJsonDiagnosticProfile::Cpython313Plus, None)
    }

    fn flistSelectFixtureRoots(pathControl: &Path, pathProjectAlias: &Path)
        -> Vec<(PathBuf, PathBuf, (u64, u64))>
    {
        symlink(pathControl.join("project"), pathProjectAlias).unwrap();
        [pathControl.to_owned(), pathProjectAlias.to_owned(), pathControl.join("journal"), pathControl.join("locks")]
            .into_iter().map(|pathOriginal| {
                let pathPhysical = pathOriginal.canonicalize().unwrap();
                let recordMetadata = fs::metadata(&pathPhysical).unwrap();
                (pathOriginal, pathPhysical, (recordMetadata.dev(), recordMetadata.ino()))
            }).collect()
    }

    fn fnRetargetFixtureProjectAlias(pathControl: &Path, pathProjectAlias: &Path) {
        fs::remove_file(pathProjectAlias).unwrap();
        symlink(pathControl.join("journal"), pathProjectAlias).unwrap();
    }

    #[test]
    fn fnRefuseChangedOrEmptySelectionWithoutCreatingCanonicalMetadata() {
        let pathControl = fpathCreateFreshStartupFixture();
        let pathProjectAlias = pathControl.join("project-alias");
        let pathCanonical = pathControl.join("locks/Fresh Name.lock");
        let pathRegistry = pathControl.join("registry.json");
        let baRegistry = fs::read(&pathRegistry).unwrap();
        let listSelected = flistSelectFixtureRoots(&pathControl, &pathProjectAlias);
        let mut recordCustody = frecordCaptureFixture(&pathControl).unwrap();
        recordCustody.fnRequireSelectedRootAssociations(&listSelected).unwrap();
        fnRetargetFixtureProjectAlias(&pathControl, &pathProjectAlias);
        for listAttempt in [listSelected.as_slice(), &[]] {
            assert!(matches!(recordCustody.fnAcquireFreshCanonicalExclusionForSelection(4711, None, listAttempt),
                Err(errorChanged) if errorChanged.optionalerrorRefusal == Some(ResourceAcquisitionRefusal::RootChanged)));
            assert!(!recordCustody.bCanonicalCreationAttempted);
            assert!(!pathCanonical.exists());
        }
        assert_eq!(fs::read(&pathRegistry).unwrap(), baRegistry);
        fs::remove_file(&pathProjectAlias).unwrap();
        symlink(pathControl.join("project"), &pathProjectAlias).unwrap();
        recordCustody.fnAcquireFreshCanonicalExclusionForSelection(4711, None, &listSelected).unwrap();
        let recordPolicy = JournalIntegerDigitPolicy::frecordCreate(4300).unwrap();
        let recordProfile = JournalJsonDiagnosticProfile::Cpython313Plus;
        assert!(matches!(recordCustody.frecordReadFreshPriorJournalForSelection(recordPolicy, recordProfile, None, &listSelected),
            Ok(JournalDiskSnapshot::Unclassified(JournalDiskCapture::Absent))));
        fnRetargetFixtureProjectAlias(&pathControl, &pathProjectAlias);
        for listAttempt in [listSelected.as_slice(), &[]] {
            assert!(matches!(recordCustody.frecordReadFreshPriorJournalForSelection(recordPolicy, recordProfile, None, listAttempt),
                Err(errorChanged) if errorChanged.optionalerrorRefusal == Some(ResourceAcquisitionRefusal::RootChanged)));
        }
        recordCustody.fnClose().unwrap();
        fs::remove_dir_all(pathControl).unwrap();
    }

    #[test]
    fn fnRecheckSelectedAliasAfterClaimWhileCoordinatorIsHeld() {
        let pathControl = fpathCreateFreshStartupFixture();
        let pathProjectAlias = pathControl.join("project-alias");
        let pathCanonical = pathControl.join("locks/Fresh Name.lock");
        let listSelected = flistSelectFixtureRoots(&pathControl, &pathProjectAlias);
        let mut recordCustody = frecordCaptureFixture(&pathControl).unwrap();
        let filePeerCoordinator = OpenOptions::new().read(true).write(true)
            .open(pathControl.join("registry.lock")).unwrap();
        let recordChecks = std::cell::Cell::new(0);
        let errorChanged = recordCustody.fnAcquireFreshCanonicalExclusionChecked(4711, None, |recordCustody| {
            assert_eq!(fnAcquireCanonicalLock(&filePeerCoordinator).unwrap_err().kind(), io::ErrorKind::WouldBlock);
            let iCheck = recordChecks.get();
            assert_eq!(pathCanonical.exists(), iCheck == 1);
            if iCheck == 1 { fnRetargetFixtureProjectAlias(&pathControl, &pathProjectAlias); }
            recordChecks.set(iCheck + 1);
            recordCustody.fnRequireSelectedRootAssociations(&listSelected)
        }).unwrap_err();
        assert_eq!(errorChanged.optionalerrorRefusal, Some(ResourceAcquisitionRefusal::RootChanged));
        assert_eq!(recordChecks.get(), 2);
        assert!(!recordCustody.bCanonicalExclusionVerified);
        let filePeerCanonical = OpenOptions::new().read(true).write(true).open(&pathCanonical).unwrap();
        assert_eq!(fnAcquireCanonicalLock(&filePeerCanonical).unwrap_err().kind(), io::ErrorKind::WouldBlock);
        diskSystem::fnCloseFile(filePeerCanonical).unwrap();
        diskSystem::fnCloseFile(filePeerCoordinator).unwrap();
        recordCustody.fnClose().unwrap();
        fs::remove_dir_all(pathControl).unwrap();
    }

    #[test]
    fn fnRejectCapturedJournalWhenSelectedAliasChangesBeforeThePostcheck() {
        let pathControl = fpathCreateFreshStartupFixture();
        let pathProjectAlias = pathControl.join("project-alias");
        let pathJournal = pathControl.join("journal/Fresh Name.operationJournal");
        let listSelected = flistSelectFixtureRoots(&pathControl, &pathProjectAlias);
        let baOriginal = br#"{"iSchemaVersion":1,"dictOperations":{}}"#;
        fs::write(&pathJournal, baOriginal).unwrap();
        let mut recordCustody = frecordCaptureFixture(&pathControl).unwrap();
        recordCustody.fnAcquireFreshCanonicalExclusionForSelection(4711, None, &listSelected).unwrap();
        let filePeerCoordinator = OpenOptions::new().read(true).write(true)
            .open(pathControl.join("registry.lock")).unwrap();
        let recordChecks = std::cell::Cell::new(0);
        let resultRead = recordCustody.frecordReadFreshPriorJournalChecked(
            JournalIntegerDigitPolicy::frecordCreate(4300).unwrap(),
            JournalJsonDiagnosticProfile::Cpython313Plus, None, |recordCustody| {
                assert_eq!(fnAcquireCanonicalLock(&filePeerCoordinator).unwrap_err().kind(), io::ErrorKind::WouldBlock);
                let iCheck = recordChecks.get();
                if iCheck == 1 { fnRetargetFixtureProjectAlias(&pathControl, &pathProjectAlias); }
                recordChecks.set(iCheck + 1);
                recordCustody.fnRequireSelectedRootAssociations(&listSelected)
            });
        assert!(matches!(resultRead, Err(errorChanged)
            if errorChanged.optionalerrorRefusal == Some(ResourceAcquisitionRefusal::RootChanged)));
        assert_eq!(recordChecks.get(), 2);
        assert_eq!(fs::read(&pathJournal).unwrap(), baOriginal);
        diskSystem::fnCloseFile(filePeerCoordinator).unwrap();
        recordCustody.fnClose().unwrap();
        fs::remove_dir_all(pathControl).unwrap();
    }

    #[test]
    fn fnObservePriorJournalByNameAndBindBytesToDistinctResourceId() {
        use crate::journalReadBoundary::I_MAXIMUM_JOURNAL_READ_BYTES;

        let pathControl = fpathCreateFreshStartupFixture();
        let pathJournal = pathControl.join("journal/Fresh Name.operationJournal");
        let pathDecoy = pathControl.join("journal/different-resource-id.operationJournal");
        let baDecoy = b"unrelated bytes for a different name";
        fs::write(&pathDecoy, baDecoy).unwrap();
        let mut recordCustody = frecordCaptureFixture(&pathControl).unwrap();
        recordCustody.fnAcquireFreshCanonicalExclusion(4711, None).unwrap();
        assert!(matches!(frecordObserveFixturePriorJournal(&recordCustody).unwrap(),
            JournalDiskSnapshot::Unclassified(JournalDiskCapture::Absent)));
        let baNonempty = br#"{
            "iSchemaVersion":1,
            "dictOperations":{"operation-a":{
                "sState":"PREPARED","sKind":"exec","sTarget":"job","sPreparedIso":"2001-02-03T04:05:06+00:00"
            }}
        }"#;
        let recordRootMetadata = fs::metadata(pathControl.join("journal")).unwrap();
        for (baExpected, sState, bHasOperation) in [
            (br#"{"iSchemaVersion":1,"dictOperations":{}}"#.as_slice(), "valid", false),
            (baNonempty.as_slice(), "valid", true),
            (b"{unclosed".as_slice(), "malformed", false),
        ] {
            fs::write(&pathJournal, baExpected).unwrap();
            let JournalDiskSnapshot::Classified { recordSource, recordCapture } =
                frecordObserveFixturePriorJournal(&recordCustody).unwrap()
            else { panic!("regular journal bytes must reach the snapshot classifier"); };
            assert_eq!(recordSource.sResourceId, "different-resource-id");
            assert_eq!(recordSource.sLeaf, "Fresh Name.operationJournal");
            assert_eq!((recordSource.iRootDevice, recordSource.iRootInode),
                (recordRootMetadata.dev(), recordRootMetadata.ino()));
            assert_eq!(recordCapture.foptionalsReadState(), Some(sState));
            assert_eq!(recordCapture.foptionaldictCreateOutcomeOperations().unwrap()
                .foptionaljsonFind("operation-a").is_some(), bHasOperation);
            assert_eq!(recordCapture.fbaBorrowCapturedBytes(), baExpected);
            assert_eq!(fs::read(&pathJournal).unwrap(), baExpected);
        }
        let baOversized = vec![b'x'; I_MAXIMUM_JOURNAL_READ_BYTES + 1];
        fs::write(&pathJournal, &baOversized).unwrap();
        assert!(matches!(frecordObserveFixturePriorJournal(&recordCustody).unwrap(),
            JournalDiskSnapshot::Unclassified(JournalDiskCapture::Oversized { .. })));
        assert_eq!(fs::read(&pathJournal).unwrap(), baOversized);
        fs::remove_file(&pathJournal).unwrap();
        symlink(&pathDecoy, &pathJournal).unwrap();
        assert!(matches!(frecordObserveFixturePriorJournal(&recordCustody).unwrap(),
            JournalDiskSnapshot::Unclassified(JournalDiskCapture::Unreadable(errorRead))
            if errorRead.foptionalerrorBorrowPrimary().is_some_and(|errorIssue|
                errorIssue.recordStage == crate::journalDiskCapture::JournalDiskReadStage::OpenLeaf
                    && errorIssue.errorIo.raw_os_error() == Some(libc::ELOOP))));
        let pathCanonical = pathControl.join("locks/Fresh Name.lock");
        let filePeer = OpenOptions::new().read(true).write(true).open(&pathCanonical).unwrap();
        assert_eq!(fnAcquireCanonicalLock(&filePeer).unwrap_err().kind(), io::ErrorKind::WouldBlock);
        diskSystem::fnCloseFile(filePeer).unwrap();
        assert_eq!(fs::read(&pathCanonical).unwrap(), recordCustody.baCanonicalHolder);
        assert_eq!(fs::read(&pathDecoy).unwrap(), baDecoy);
        recordCustody.fnClose().unwrap();
        fs::remove_dir_all(pathControl).unwrap();
    }

    #[test]
    fn fnRefusePriorJournalUntilExclusionAcquisitionAndCoordinatorReleaseComplete() {
        let pathControl = fpathCreateFreshStartupFixture();
        let mut recordCustody = frecordCaptureFixture(&pathControl).unwrap();
        assert!(matches!(frecordObserveFixturePriorJournal(&recordCustody), Err(errorMissing)
            if errorMissing.optionalerrorRefusal == Some(ResourceAcquisitionRefusal::CanonicalExclusionUnverified)));
        let (fileCoordinator, pathCoordinator) = recordCustody.ftOpenFreshCoordinator().unwrap();
        let fileCoordinator = recordCustody.ffileTakeFreshCoordinator(fileCoordinator, &pathCoordinator, None).unwrap();
        recordCustody.fnCreateFreshCanonicalUnderCoordinator(4711, &fileCoordinator, |_| Ok(())).unwrap();
        fgenericReleaseFreshCoordinator(fileCoordinator, &pathCoordinator, Ok(())).unwrap();
        assert!(recordCustody.optionalfileCanonicalExclusion.is_some());
        assert!(!recordCustody.baCanonicalHolder.is_empty());
        assert!(matches!(frecordObserveFixturePriorJournal(&recordCustody), Err(errorUnverified)
            if errorUnverified.optionalerrorRefusal == Some(ResourceAcquisitionRefusal::CanonicalExclusionUnverified)));
        recordCustody.fnClose().unwrap();
        assert!(matches!(frecordObserveFixturePriorJournal(&recordCustody), Err(errorClosed)
            if errorClosed.optionalerrorRefusal == Some(ResourceAcquisitionRefusal::Closed)));
        fs::remove_dir_all(pathControl).unwrap();
    }

    #[test]
    fn fnRefusePriorJournalWhenRegistryOrCanonicalHolderChangedAfterClaim() {
        for sChange in ["alias", "registry-bytes", "holder-bytes", "holder-inode"] {
            let pathControl = fpathCreateFreshStartupFixture();
            let pathJournal = pathControl.join("journal/Fresh Name.operationJournal");
            let baBefore = br#"{"iSchemaVersion":1,"dictOperations":{}}"#;
            fs::write(&pathJournal, baBefore).unwrap();
            let mut recordCustody = frecordCaptureFixture(&pathControl).unwrap();
            recordCustody.fnAcquireFreshCanonicalExclusion(4711, None).unwrap();
            let pathCanonical = pathControl.join("locks/Fresh Name.lock");
            let errorExpected = match sChange {
                "alias" => {
                    let pathAlias = pathControl.join("registered-alias");
                    symlink(pathControl.join("project"), &pathAlias).unwrap();
                    let jsonRegistry = serde_json::json!({"listProjects":[{
                        "sName":"a distinct name", "sDirectory":pathAlias, "sMode":"native",
                    }]});
                    fs::write(pathControl.join("registry.json"), serde_json::to_vec(&jsonRegistry).unwrap()).unwrap();
                    ResourceAcquisitionRefusal::PythonRegistered
                }
                "registry-bytes" => {
                    fs::write(pathControl.join("registry.json"), b"{\"listProjects\": []}").unwrap();
                    ResourceAcquisitionRefusal::ContentsChanged
                }
                "holder-bytes" => {
                    fs::write(&pathCanonical, b"changed bytes in the held inode").unwrap();
                    ResourceAcquisitionRefusal::ContentsChanged
                }
                _ => {
                    fs::rename(&pathCanonical, pathControl.join("locks/retained-old-inode")).unwrap();
                    fs::write(&pathCanonical, &recordCustody.baCanonicalHolder).unwrap();
                    fs::set_permissions(&pathCanonical, fs::Permissions::from_mode(0o600)).unwrap();
                    ResourceAcquisitionRefusal::NamedFileChanged
                }
            };
            assert!(matches!(frecordObserveFixturePriorJournal(&recordCustody), Err(errorChanged)
                if errorChanged.optionalerrorRefusal == Some(errorExpected)));
            assert_eq!(fs::read(&pathJournal).unwrap(), baBefore);
            recordCustody.fnClose().unwrap();
            fs::remove_dir_all(pathControl).unwrap();
        }
    }

    #[test]
    fn fnRefuseMissingReplacedOrCrossedPriorJournalRoot() {
        let pathControl = fpathCreateFreshStartupFixture();
        let mut recordCustody = frecordCaptureFixture(&pathControl).unwrap();
        recordCustody.fnAcquireFreshCanonicalExclusion(4711, None).unwrap();
        recordCustody.iProcessPid = 0;
        assert!(matches!(frecordObserveFixturePriorJournal(&recordCustody), Err(errorForeign)
            if errorForeign.optionalerrorRefusal == Some(ResourceAcquisitionRefusal::WrongProcess)));
        recordCustody.iProcessPid = std::process::id();
        let pathJournalRoot = pathControl.join("journal");
        let pathRenamedRoot = pathControl.join("retained-journal-root");
        fs::rename(&pathJournalRoot, &pathRenamedRoot).unwrap();
        assert!(matches!(frecordObserveFixturePriorJournal(&recordCustody), Err(errorMissing)
            if errorMissing.optionalerrorRead.is_some()));
        fs::create_dir(&pathJournalRoot).unwrap();
        assert!(matches!(frecordObserveFixturePriorJournal(&recordCustody), Err(errorReplaced)
            if errorReplaced.optionalerrorRefusal == Some(ResourceAcquisitionRefusal::RootChanged)));
        fs::remove_dir(&pathJournalRoot).unwrap();
        fs::rename(&pathRenamedRoot, &pathJournalRoot).unwrap();
        recordCustody.listRoots[2].0 =
            ConfiguredJournalRoot::frecordCreate("crossed-resource-id".into(), pathJournalRoot).unwrap();
        assert!(matches!(frecordObserveFixturePriorJournal(&recordCustody), Err(errorCrossed)
            if errorCrossed.optionalerrorRefusal == Some(ResourceAcquisitionRefusal::InvalidResource)));
        recordCustody.fnClose().unwrap();
        fs::remove_dir_all(pathControl).unwrap();
    }

    #[test]
    fn fnRetainOnlyTheFreshCanonicalExclusionUntilCheckedClose() {
        let pathControl = fpathCreateFreshStartupFixture();
        let pathRegistry = pathControl.join("registry.json");
        let baRegistry = fs::read(&pathRegistry).unwrap();
        let pathCanonical = pathControl.join("locks/Fresh Name.lock");
        let pathOther = pathControl.join("locks/other-name.lock");
        fs::write(&pathOther, b"other holder bytes").unwrap();
        let mut recordCustody = frecordCaptureFixture(&pathControl).unwrap();
        assert!(!pathCanonical.exists());
        recordCustody.fnAcquireFreshCanonicalExclusion(4711, None).unwrap();
        let baHolder = fs::read(&pathCanonical).unwrap();
        assert_eq!(baHolder, recordCustody.baCanonicalHolder);
        let jsonHolder: serde_json::Value = serde_json::from_slice(&baHolder).unwrap();
        assert_eq!(jsonHolder["iPid"], std::process::id());
        assert_eq!(jsonHolder["iPort"], 4711);
        assert_eq!(jsonHolder["sProjectName"], "Fresh Name");
        assert!(jsonHolder["sStartedIso"].as_str().is_some_and(|sStartedIso| !sStartedIso.is_empty()));
        assert_eq!(fs::metadata(&pathCanonical).unwrap().mode() & 0o7777, 0o600);
        assert_eq!(fs::metadata(&pathCanonical).unwrap().nlink(), 1);

        let filePeer = OpenOptions::new().read(true).write(true).open(&pathCanonical).unwrap();
        assert_eq!(fnAcquireCanonicalLock(&filePeer).unwrap_err().kind(), io::ErrorKind::WouldBlock);
        let fileCoordinator = OpenOptions::new().read(true).write(true).open(pathControl.join("registry.lock")).unwrap();
        fnAcquireCanonicalLock(&fileCoordinator).unwrap();
        fileCoordinator.unlock().unwrap();
        diskSystem::fnCloseFile(fileCoordinator).unwrap();
        assert!(matches!(recordCustody.fnAcquireFreshCanonicalExclusion(4913, None), Err(errorRepeat)
            if errorRepeat.optionalerrorRefusal == Some(ResourceAcquisitionRefusal::CanonicalCreationAttempted)));

        recordCustody.fnClose().unwrap();
        fnAcquireCanonicalLock(&filePeer).unwrap();
        filePeer.unlock().unwrap();
        diskSystem::fnCloseFile(filePeer).unwrap();
        assert_eq!(fs::read(&pathCanonical).unwrap(), baHolder);
        assert_eq!(fs::read(&pathRegistry).unwrap(), baRegistry);
        assert_eq!(fs::read(&pathOther).unwrap(), b"other holder bytes");
        fs::remove_dir_all(pathControl).unwrap();
    }

    #[test]
    fn fnKeepTheFlockWhenCanonicalReadbackDiffersAndCloseWithoutRewriting() {
        let pathControl = fpathCreateFreshStartupFixture();
        let pathCanonical = pathControl.join("locks/Fresh Name.lock");
        let mut recordCustody = frecordCaptureFixture(&pathControl).unwrap();
        recordCustody.fnAcquireFreshCanonicalExclusion(4711, None).unwrap();
        let recordLeaf = JournalDiskLeaf::frecordCreate("Fresh Name.lock".into()).unwrap();
        assert!(matches!(recordCustody.fnVerifyFreshCanonical(&recordLeaf, &[]), Err(errorVerify)
            if errorVerify.optionalerrorRefusal == Some(ResourceAcquisitionRefusal::ContentsChanged)));
        fs::write(&pathCanonical, b"altered holder bytes").unwrap();
        assert!(matches!(recordCustody.fnVerifyFreshCanonical(&recordLeaf, &recordCustody.baCanonicalHolder), Err(errorVerify)
            if errorVerify.optionalerrorRefusal == Some(ResourceAcquisitionRefusal::ContentsChanged)));
        let filePeer = OpenOptions::new().read(true).write(true).open(&pathCanonical).unwrap();
        assert_eq!(fnAcquireCanonicalLock(&filePeer).unwrap_err().kind(), io::ErrorKind::WouldBlock);
        recordCustody.fnClose().unwrap();
        fnAcquireCanonicalLock(&filePeer).unwrap();
        filePeer.unlock().unwrap();
        diskSystem::fnCloseFile(filePeer).unwrap();
        assert_eq!(fs::read(pathCanonical).unwrap(), b"altered holder bytes");
        fs::remove_dir_all(pathControl).unwrap();
    }

    #[test]
    fn fnLeaveTheCanonicalNameAbsentWhenTheMetadataCoordinatorIsHeld() {
        let pathControl = fpathCreateFreshStartupFixture();
        let mut recordCustody = frecordCaptureFixture(&pathControl).unwrap();
        let fileCoordinator = OpenOptions::new().read(true).write(true).open(pathControl.join("registry.lock")).unwrap();
        fnAcquireCanonicalLock(&fileCoordinator).unwrap();
        let errorBusy = recordCustody.fnAcquireFreshCanonicalExclusion(4711, None).unwrap_err();
        assert_eq!(errorBusy.listIssues[0].recordStage, ResourceAcquisitionStage::AcquireRegistryLock);
        assert_eq!(errorBusy.listIssues[0].errorIo.kind(), io::ErrorKind::WouldBlock);
        assert!(!recordCustody.bCanonicalCreationAttempted);
        assert!(!pathControl.join("locks/Fresh Name.lock").exists());
        fileCoordinator.unlock().unwrap();
        diskSystem::fnCloseFile(fileCoordinator).unwrap();
        recordCustody.fnClose().unwrap();
        fs::remove_dir_all(pathControl).unwrap();
    }

    #[test]
    fn fnRefuseNewRegistrationsAndExistingUnlockedCanonicalMetadataWithoutWriting() {
        for sCase in ["registered-name", "registered-alias", "unlocked", "linked"] {
            let pathControl = fpathCreateFreshStartupFixture();
            let mut recordCustody = frecordCaptureFixture(&pathControl).unwrap();
            let pathCanonical = pathControl.join("locks/Fresh Name.lock");
            let pathOther = pathControl.join("unrelated");
            fs::write(&pathOther, b"unrelated bytes").unwrap();
            match sCase {
                "registered-name" | "registered-alias" => {
                    let bSameName = sCase == "registered-name";
                    let pathAlias = pathControl.join("registered-alias");
                    symlink(pathControl.join("project"), &pathAlias).unwrap();
                    let jsonRegistry = serde_json::json!({"listProjects":[{
                        "sName": if bSameName { "Fresh Name" } else { "other-name" },
                        "sDirectory": if bSameName { pathControl.join("journal") } else { pathAlias },
                        "sMode": "native",
                    }]});
                    fs::write(pathControl.join("registry.json"), serde_json::to_vec(&jsonRegistry).unwrap()).unwrap();
                }
                "unlocked" => {
                    let mut filePrior = OpenOptions::new().write(true).create_new(true).mode(0o600).open(&pathCanonical).unwrap();
                    filePrior.write_all(b"unlocked prior holder").unwrap();
                }
                _ => symlink(&pathOther, &pathCanonical).unwrap(),
            }
            let baRegistry = fs::read(pathControl.join("registry.json")).unwrap();
            let errorAcquire = recordCustody.fnAcquireFreshCanonicalExclusion(4711, None).unwrap_err();
            assert!(recordCustody.optionalfileCanonicalExclusion.is_none());
            assert!(!recordCustody.bCanonicalCreationAttempted);
            match sCase {
                "registered-name" | "registered-alias" => {
                    assert_eq!(errorAcquire.optionalerrorRefusal, Some(ResourceAcquisitionRefusal::PythonRegistered));
                    assert!(!pathCanonical.exists());
                }
                "unlocked" => {
                    assert_eq!(errorAcquire.optionalerrorRefusal, Some(ResourceAcquisitionRefusal::CanonicalPresent));
                    assert_eq!(fs::read(&pathCanonical).unwrap(), b"unlocked prior holder");
                }
                _ => assert_eq!(fs::read_link(&pathCanonical).unwrap(), pathOther),
            }
            recordCustody.fnClose().unwrap();
            assert_eq!(fs::read(pathControl.join("registry.json")).unwrap(), baRegistry);
            assert_eq!(fs::read(&pathOther).unwrap(), b"unrelated bytes");
            fs::remove_dir_all(pathControl).unwrap();
        }
    }

    #[test]
    fn fnBuildPythonHolderBytesFromTheCapturedNameAndLiveProcess() {
        let pathControl = fpathCreateFreshStartupFixture();
        let mut recordCustody = frecordCaptureFixture(&pathControl).unwrap();
        let baLiteral = recordCustody.fbaEncodeCanonicalHolderPayload(4321, 65535, "2000-02-29T00:00:00.000001+00:00");
        assert_eq!(baLiteral.as_slice(), br#"{
  "iPid": 4321,
  "iPort": 65535,
  "sStartedIso": "2000-02-29T00:00:00.000001+00:00",
  "sProjectName": "Fresh Name"
}"#);

        let iPort = 49152;
        let sBefore = crate::ownedChild::foptionalsReadCurrentClaimIso().unwrap();
        let baLive = recordCustody.fbaBuildCanonicalHolderPayload(iPort).unwrap();
        let sAfter = crate::ownedChild::foptionalsReadCurrentClaimIso().unwrap();
        let jsonHolder: serde_json::Value = serde_json::from_slice(&baLive).unwrap();
        assert_eq!(jsonHolder["iPid"].as_u64(), Some(u64::from(std::process::id())));
        assert_eq!(jsonHolder["iPort"].as_u64(), Some(u64::from(iPort)));
        assert_eq!(jsonHolder["sProjectName"].as_str(), Some("Fresh Name"));
        let sStartedIso = jsonHolder["sStartedIso"].as_str().unwrap();
        assert!(sBefore.as_str() <= sStartedIso && sStartedIso <= sAfter.as_str());
        assert!(!pathControl.join("locks/Fresh Name.lock").exists());
        recordCustody.fnClose().unwrap();
        fs::remove_dir_all(pathControl).unwrap();
    }

    #[test]
    fn fnRetainFourRealDirectoriesWithoutHoldingTheRegistryCoordinator() {
        let pathControl = fpathCreateFreshStartupFixture();
        let baBefore = fs::read(pathControl.join("registry.json")).unwrap();
        let mut recordCustody = frecordCaptureFixture(&pathControl).unwrap();
        assert_eq!(recordCustody.ftBorrowResource().0.fsBorrowName(), "Fresh Name");
        assert_eq!(recordCustody.ftBorrowResource().1.fsBorrowId(), "different-resource-id");
        let fileOther = OpenOptions::new().read(true).write(true).open(pathControl.join("registry.lock")).unwrap();
        fnAcquireCanonicalLock(&fileOther).unwrap();
        assert!(recordCustody.fnRevalidate().is_err(), "real coordinator contention must refuse");
        fileOther.unlock().unwrap();
        diskSystem::fnCloseFile(fileOther).unwrap();
        recordCustody.fnRevalidate().unwrap();
        assert_eq!(recordCustody.listRoots.iter().filter(|(_, _, optionalfile)| optionalfile.is_some()).count(), 4);
        assert!(!pathControl.join("locks/Fresh Name.lock").exists());
        assert_eq!(fs::read(pathControl.join("registry.json")).unwrap(), baBefore);
        recordCustody.fnClose().unwrap();
        assert!(matches!(recordCustody.fnRevalidate(), Err(errorClosed)
            if errorClosed.optionalerrorRefusal == Some(ResourceAcquisitionRefusal::Closed)));
        fs::remove_dir_all(pathControl).unwrap();
    }

    #[test]
    fn fnReleaseRegistryDespiteADuplicateDescriptorOnSuccessAndRefusal() {
        let pathControl = fpathCreateFreshStartupFixture();
        let pathLock = pathControl.join("registry.lock");
        let mut recordCustody = frecordCaptureFixture(&pathControl).unwrap();
        let fileOther = OpenOptions::new().read(true).write(true).open(&pathLock).unwrap();
        for bMalformed in [false, true] {
            if bMalformed { fs::write(pathControl.join("registry.json"), b"not JSON").unwrap(); }
            let fileLock = OpenOptions::new().read(true).write(true).open(&pathLock).unwrap();
            let fileDuplicate = fileLock.try_clone().unwrap();
            let resultRead = recordCustody.ftCaptureWithCoordinator(fileLock, &pathLock, None);
            if bMalformed {
                assert_eq!(resultRead.unwrap_err().optionalerrorRefusal,
                    Some(ResourceAcquisitionRefusal::AmbiguousRegistry));
            } else {
                resultRead.unwrap();
            }
            fnAcquireCanonicalLock(&fileOther).unwrap();
            fileOther.unlock().unwrap();
            diskSystem::fnCloseFile(fileDuplicate).unwrap();
        }
        diskSystem::fnCloseFile(fileOther).unwrap();
        recordCustody.fnClose().unwrap();
        fs::remove_dir_all(pathControl).unwrap();
    }

    #[test]
    fn fnRefuseEveryLegacyNameOrPhysicalRootRegardlessOfBackendLabel() {
        for bSameName in [false, true] {
            let pathControl = fpathCreateFreshStartupFixture();
            let pathAlias = pathControl.join("alias");
            symlink(pathControl.join("project"), &pathAlias).unwrap();
            let jsonRegistry = serde_json::json!({"listProjects":[{
                "sName":if bSameName { "Fresh Name" } else { "different legacy name" },
                "sDirectory":if bSameName { pathControl.join("journal") } else { pathAlias },
                "sMode":"native", "bNative":true}]});
            let baRegistry = serde_json::to_vec(&jsonRegistry).unwrap();
            fs::write(pathControl.join("registry.json"), &baRegistry).unwrap();
            assert!(matches!(frecordCaptureFixture(&pathControl), Err(errorRegistered)
                if errorRegistered.optionalerrorRefusal == Some(ResourceAcquisitionRefusal::PythonRegistered)));
            assert_eq!(fs::read(pathControl.join("registry.json")).unwrap(), baRegistry);
            fs::remove_dir_all(pathControl).unwrap();
        }
    }

    #[test]
    fn fnRefuseExistingCanonicalBytesDirectoryAndSymlinkWithoutReaping() {
        for iCase in 0..3 {
            let pathControl = fpathCreateFreshStartupFixture();
            let pathCanonical = pathControl.join("locks/Fresh Name.lock");
            match iCase {
                0 => { fs::write(&pathCanonical, b"old or incomplete holder").unwrap();
                    fs::set_permissions(&pathCanonical, fs::Permissions::from_mode(0o600)).unwrap(); }
                1 => fs::create_dir(&pathCanonical).unwrap(),
                _ => symlink(pathControl.join("registry.lock"), &pathCanonical).unwrap(),
            }
            let recordBefore = fs::symlink_metadata(&pathCanonical).unwrap();
            assert!(frecordCaptureFixture(&pathControl).is_err());
            let recordAfter = fs::symlink_metadata(&pathCanonical).unwrap();
            assert_eq!((recordBefore.dev(), recordBefore.ino()), (recordAfter.dev(), recordAfter.ino()));
            fs::remove_dir_all(pathControl).unwrap();
        }
    }

    #[test]
    fn fnRefuseMalformedRegistryRatherThanTreatItAsFresh() {
        for baRegistry in [b"not JSON".as_slice(), b"[]", b"{\"listProjects\":false}",
            b"{\"listProjects\":[{\"sName\":\"another\",\"sDirectory\":\"relative\"}]}"] {
            let pathControl = fpathCreateFreshStartupFixture();
            fs::write(pathControl.join("registry.json"), baRegistry).unwrap();
            assert!(frecordCaptureFixture(&pathControl).is_err());
            assert_eq!(fs::read(pathControl.join("registry.json")).unwrap(), baRegistry);
            fs::remove_dir_all(pathControl).unwrap();
        }
    }

    #[test]
    fn fnRefuseRootOrRegistryReplacementAndNewCanonicalAppearance() {
        for iCase in 0..3 {
            let pathControl = fpathCreateFreshStartupFixture();
            let mut recordCustody = frecordCaptureFixture(&pathControl).unwrap();
            match iCase {
                0 => { fs::rename(pathControl.join("project"), pathControl.join("old-project")).unwrap();
                    fs::create_dir(pathControl.join("project")).unwrap(); }
                1 => { fs::rename(pathControl.join("registry.json"), pathControl.join("old-registry")).unwrap();
                    fs::write(pathControl.join("registry.json"), b"{\"listProjects\":[]}").unwrap();
                    fs::set_permissions(pathControl.join("registry.json"), fs::Permissions::from_mode(0o600)).unwrap(); }
                _ => { fs::write(pathControl.join("locks/Fresh Name.lock"), b"new holder").unwrap();
                    fs::set_permissions(pathControl.join("locks/Fresh Name.lock"), fs::Permissions::from_mode(0o600)).unwrap(); }
            }
            assert!(recordCustody.fnRevalidate().is_err());
            recordCustody.fnClose().unwrap();
            fs::remove_dir_all(pathControl).unwrap();
        }
    }

    #[test]
    fn fnRefuseCoordinatorReplacementAndChangedRegistryBytes() {
        for bReplaceCoordinator in [false, true] {
            let pathControl = fpathCreateFreshStartupFixture();
            let mut recordCustody = frecordCaptureFixture(&pathControl).unwrap();
            if bReplaceCoordinator {
                fs::rename(pathControl.join("registry.lock"), pathControl.join("old-coordinator")).unwrap();
                fs::write(pathControl.join("registry.lock"), b"").unwrap();
                fs::set_permissions(pathControl.join("registry.lock"), fs::Permissions::from_mode(0o600)).unwrap();
            } else {
                fs::write(pathControl.join("registry.json"), b"{\"listProjects\":[],\"another\":1}").unwrap();
            }
            assert!(recordCustody.fnRevalidate().is_err());
            recordCustody.fnClose().unwrap();
            fs::remove_dir_all(pathControl).unwrap();
        }
    }
}

/// Shared grammar for acquisition, physical startup and its explicit CLI selector.
pub(crate) fn fbIsValidResourceName(sName: &str) -> bool {
    let baName = sName.as_bytes();
    !baName.is_empty() && baName.len() <= 64 && baName[0].is_ascii_alphanumeric()
        && baName.iter().all(|&iByte| iByte.is_ascii_alphanumeric() || b" ._-".contains(&iByte))
}

impl FreshStartupRootCustody {
    /// Join original CLI spellings to the captured physical directories, without claiming lifetime alias immutability.
    pub(crate) fn fnRequireSelectedRootAssociations(&self, listSelected: &[(PathBuf, PathBuf, (u64, u64))])
        -> Result<(), ResourceAcquisitionError>
    {
        if listSelected.len() != 4 || self.listRoots.len() != 4 {
            return Err(ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::RootChanged));
        }
        for ((pathOriginal, pathPhysical, tExpected), (recordRoot, recordHeld, _)) in listSelected.iter().zip(&self.listRoots) {
            let pathObserved = pathOriginal.canonicalize().map_err(|errorIo|
                ResourceAcquisitionError::ferrorKeepIo(ResourceAcquisitionStage::InspectFile, pathOriginal, errorIo))?;
            let recordObserved = fs::metadata(pathOriginal).map_err(|errorIo|
                ResourceAcquisitionError::ferrorKeepIo(ResourceAcquisitionStage::InspectFile, pathOriginal, errorIo))?;
            if &pathObserved != pathPhysical || recordRoot.fpathBorrowRoot() != pathPhysical
                || !recordObserved.is_dir() || (recordObserved.dev(), recordObserved.ino()) != *tExpected
                || (recordHeld.iDevice, recordHeld.iInode) != *tExpected
            { return Err(ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::RootChanged)); }
        }
        self.fnCheckRoots()
    }
}
