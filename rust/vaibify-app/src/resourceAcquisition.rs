//! Existing-file registry and canonical-flock preparation, without production admission.
#![forbid(unsafe_code)]

use std::fmt;
use std::fs::{self, File, Metadata};
use std::io::{self, Read, Seek, SeekFrom};
use std::os::fd::{AsRawFd, IntoRawFd};
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};
use vaibify_domain::resourceIdentity::{ResourceId, ResourceName};
use crate::journalDiskCapture::{
    ftOpenFreshRoot, operatingSystem as diskSystem, ConfiguredJournalRoot,
    JournalDiskLeaf, JournalDiskReadFailure,
};
use crate::journalResourceLease::operatingSystem::fnAcquireCanonicalLock;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum ResourceAcquisitionRefusal {
    InvalidResource, PythonRegistered, AmbiguousRegistry, InvalidHolder,
    RootChanged, NamedFileChanged, ContentsChanged, Closed, CloseUncertain,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum ResourceAcquisitionStage {
    OpenDirectory, CloseDirectory, OpenRegistryLock, AcquireRegistryLock,
    OpenRegistry, ReadRegistry, CloseRegistry, OpenResourceLock,
    AcquireResourceLock, ReadHolder, InspectRegisteredDirectory,
    InspectFile, CloseResourceLock, CloseRegistryLock,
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

    fn fbHasCloseUncertainty(&self) -> bool {
        self.listIssues.iter().any(|errorIssue| errorIssue.optionaliUncertainDescriptor.is_some())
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
        let baName = sResourceName.fsBorrowName().as_bytes();
        if baName.is_empty() || baName.len() > 64 || !baName[0].is_ascii_alphanumeric()
            || !baName.iter().all(|&iByte| iByte.is_ascii_alphanumeric() || b" ._-".contains(&iByte))
            || identityResource.fsBorrowId().is_empty()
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
        self.optionalfileRegistryLock = Some(fileRegistryLock);
        fnAcquireCanonicalLock(self.optionalfileRegistryLock.as_ref().unwrap()).map_err(|errorIo|
            ResourceAcquisitionError::ferrorKeepIo(ResourceAcquisitionStage::AcquireRegistryLock,
                &pathRegistryLock, errorIo))?;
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
        self.optionalfileResourceLock = Some(fileResourceLock);
        fnAcquireCanonicalLock(self.optionalfileResourceLock.as_ref().unwrap()).map_err(|errorIo|
            ResourceAcquisitionError::ferrorKeepIo(ResourceAcquisitionStage::AcquireResourceLock,
                &pathResourceLock, errorIo))?;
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

    pub(crate) fn fnRevalidate(&self) -> Result<(), ResourceAcquisitionError> {
        if self.bCloseUncertain {
            return Err(ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::CloseUncertain));
        }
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
        if !errorClose.fbHasCloseUncertainty() {
            if let Some(fileResource) = self.optionalfileResourceLock.take() {
                errorClose.fnCloseFile(fileResource, ResourceAcquisitionStage::CloseResourceLock,
                    &self.recordLocks.fpathBorrowRoot().join(format!("{}.lock", self.sResourceName.fsBorrowName())));
            }
        }
        if !errorClose.fbHasCloseUncertainty() {
            if let Some(fileRegistry) = self.optionalfileRegistryLock.take() {
                errorClose.fnCloseFile(fileRegistry, ResourceAcquisitionStage::CloseRegistryLock,
                    &self.recordControl.fpathBorrowRoot().join("registry.lock"));
            }
        }
        if errorClose.fbHasCloseUncertainty() {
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
        recordSnapshot.fnRelease().unwrap();
        assert!(matches!(recordSnapshot.fnRevalidate().unwrap_err().optionalerrorRefusal,
            Some(ResourceAcquisitionRefusal::Closed)));
        let mut recordNext = frecordAcquireObservedFixture(&recordFixture).unwrap();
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
