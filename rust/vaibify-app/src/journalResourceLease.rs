//! Canonical resource exclusion for a parent-issued journal resource binding.
#![deny(unsafe_code)]

use std::fs::File;
use std::io::{self, Read};
use std::os::fd::AsRawFd;
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex, MutexGuard};
use vaibify_domain::resourceIdentity::{BrowserSessionIdentity, LeaseIdentity, ResourceId, ResourceName};
use vaibify_runtime::ownershipRegistry::{OwnershipSnapshot, RuntimeOwnershipRegistry};
use crate::canonicalJournalOwner::JournalOwnerError;
use crate::journalDiskCapture::{
    frecordCaptureFromOpenedRoot, frecordClassifyJournalSnapshot,
    ftOpenFreshRoot, operatingSystem as diskSystem, ConfiguredJournalRoot,
    JournalDiskCapture, JournalDiskLeaf, JournalDiskReadFailure, JournalDiskSnapshot,
};
use crate::journalJsonNumber::JournalIntegerDigitPolicy;
use crate::journalSnapshotClassification::{JournalCaptureOutcome, JournalJsonDiagnosticProfile};
use crate::nativeApplication::{FreshHostRootSelection, NativeBootstrapApplication, NativeFreshHandoff};
use crate::resourceAcquisition::{FreshStartupRootCustody, ResourceAcquisitionError};
use crate::resourceAcquisition::lifecycleLock::{fnProbeBoundClaimLifecycleLock, ClaimLifecycleLockError};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum JournalResourceRefusal {
    MissingAdmission, WrongResource, StaleAdmission, PythonRegistered,
    RootChanged, LockChanged, HolderChanged, WrongProcess, Closed,
    PriorJournalUnsettled, PriorJournalRuntimeUnresolved, PriorJournalUnreadable, WriteUncertain,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum JournalResourceStage {
    OpenRegistry, InspectRegistry, ReadRegistry, CloseRegistry, CloseDirectory,
    OpenLock, AcquireLock, InspectLock, ReadHolder, Unlock, CloseLock,
}

#[derive(Debug)]
pub(crate) struct JournalResourceIoIssue {
    pub recordStage: JournalResourceStage,
    pub pathOperand: PathBuf,
    pub errorIo: io::Error,
    pub optionaliUncertainDescriptor: Option<i32>,
}

#[derive(Debug)]
pub(crate) struct JournalResourceError {
    pub optionalerrorRefusal: Option<JournalResourceRefusal>,
    pub optionalerrorRead: Option<JournalDiskReadFailure>,
    pub optionalerrorFresh: Option<Box<ResourceAcquisitionError>>,
    pub optionaltIdentityMismatch: Option<((u64, u64), (u64, u64))>,
    pub listIoIssues: Vec<JournalResourceIoIssue>,
}

impl JournalResourceError {
    fn ferrorRefuse(errorRefusal: JournalResourceRefusal) -> Self {
        Self { optionalerrorRefusal: Some(errorRefusal), optionalerrorRead: None,
            optionalerrorFresh: None, optionaltIdentityMismatch: None, listIoIssues: Vec::new() }
    }

    fn ferrorKeepIo(recordStage: JournalResourceStage, pathOperand: &Path, errorIo: io::Error) -> Self {
        Self { optionalerrorRefusal: None, optionalerrorRead: None, optionalerrorFresh: None, optionaltIdentityMismatch: None,
            listIoIssues: vec![JournalResourceIoIssue {
                recordStage, pathOperand: pathOperand.to_path_buf(), errorIo,
                optionaliUncertainDescriptor: None,
            }] }
    }

    fn ferrorKeepRead(errorRead: JournalDiskReadFailure) -> Self {
        Self { optionalerrorRefusal: None, optionalerrorRead: Some(errorRead),
            optionalerrorFresh: None, optionaltIdentityMismatch: None, listIoIssues: Vec::new() }
    }

    fn ferrorKeepFresh(errorFresh: ResourceAcquisitionError) -> Self {
        Self { optionalerrorRefusal: None, optionalerrorRead: None, optionalerrorFresh: Some(Box::new(errorFresh)),
            optionaltIdentityMismatch: None, listIoIssues: Vec::new() }
    }

    fn fnCloseFile(&mut self, fileOwned: File, recordStage: JournalResourceStage, pathOperand: &Path) {
        if let Err((errorIo, iDescriptor)) = diskSystem::fnCloseFile(fileOwned) {
            self.listIoIssues.push(JournalResourceIoIssue {
                recordStage, pathOperand: pathOperand.to_path_buf(), errorIo,
                optionaliUncertainDescriptor: Some(iDescriptor),
            });
        }
    }

    fn fnReleaseCanonicalLock(&mut self, fileLock: File, pathLock: &Path) {
        // A concurrent spawn may still hold a duplicate until exec.
        if let Err(errorIo) = fileLock.unlock() {
            self.listIoIssues.push(JournalResourceIoIssue {
                recordStage: JournalResourceStage::Unlock, pathOperand: pathLock.to_owned(),
                errorIo, optionaliUncertainDescriptor: None,
            });
        }
        self.fnCloseFile(fileLock, JournalResourceStage::CloseLock, pathLock);
    }
}

pub(crate) fn foptionalerrorReadInitialJournalRefusal(
    recordSnapshot: &JournalDiskSnapshot,
) -> Option<JournalResourceRefusal> {
    match recordSnapshot {
        JournalDiskSnapshot::Unclassified(JournalDiskCapture::Absent) => None,
        JournalDiskSnapshot::Unclassified(JournalDiskCapture::Unreadable(_)) =>
            Some(JournalResourceRefusal::PriorJournalUnreadable),
        JournalDiskSnapshot::Classified { recordCapture, .. } => match recordCapture.frecordBorrowOutcome() {
            JournalCaptureOutcome::Valid(dictOperations) if dictOperations.flistBorrowEntries().is_empty() => None,
            JournalCaptureOutcome::RuntimeUnresolved(_) => Some(JournalResourceRefusal::PriorJournalRuntimeUnresolved),
            _ => Some(JournalResourceRefusal::PriorJournalUnsettled),
        },
        _ => Some(JournalResourceRefusal::PriorJournalUnsettled),
    }
}

pub(crate) fn fnRequireInitialJournalSnapshotClear(recordSnapshot: JournalDiskSnapshot) -> Result<(), JournalResourceError> {
    let Some(errorRefusal) = foptionalerrorReadInitialJournalRefusal(&recordSnapshot) else { return Ok(()); };
    if let JournalDiskSnapshot::Unclassified(JournalDiskCapture::Unreadable(errorRead)) = recordSnapshot {
        return Err(JournalResourceError::ferrorKeepRead(errorRead));
    }
    Err(JournalResourceError::ferrorRefuse(errorRefusal))
}

struct JournalFixtureState {
    iGeneration: u64,
    bRevoked: bool,
    bPythonRegistered: bool,
}

struct JournalResourceBinding {
    sResourceName: ResourceName,
    identityResource: ResourceId,
    recordControl: ConfiguredJournalRoot,
    recordProject: ConfiguredJournalRoot,
    recordJournal: ConfiguredJournalRoot,
    recordLocks: ConfiguredJournalRoot,
    recordRegistryLeaf: JournalDiskLeaf,
    recordJournalLeaf: JournalDiskLeaf,
    recordLockLeaf: JournalDiskLeaf,
    tControl: (u64, u64),
    tProject: (u64, u64),
    tJournal: (u64, u64),
    tLocks: (u64, u64),
    tRegistry: (u64, u64),
    tLock: (u64, u64),
    baRegistry: Vec<u8>,
    baHolder: Vec<u8>,
    iOwnerPid: u32,
}

/// No public constructor, clone or deserializer. No production issuer exists yet.
pub(crate) struct ParentJournalAdmission {
    recordBinding: Arc<JournalResourceBinding>,
    lockState: Arc<Mutex<JournalFixtureState>>,
    iGeneration: u64,
}

pub(crate) struct JournalResourceLease {
    recordAdmission: ParentJournalAdmission,
    optionalrecordExclusion: Option<JournalResourceExclusion>,
    bWriteUncertain: bool,
}

enum JournalResourceExclusion {
    Parent(File),
    Fresh {
        recordCustody: Box<FreshStartupRootCustody>,
        recordSelection: Box<FreshHostRootSelection>,
    },
}

fn fnCloseChecked(
    fileOwned: File, recordStage: JournalResourceStage, pathOperand: &Path,
) -> Result<(), JournalResourceError> {
    let mut errorClose = JournalResourceError {
        optionalerrorRefusal: None, optionalerrorRead: None, optionalerrorFresh: None, optionaltIdentityMismatch: None,
        listIoIssues: Vec::new(),
    };
    errorClose.fnCloseFile(fileOwned, recordStage, pathOperand);
    if errorClose.listIoIssues.is_empty() { Ok(()) } else { Err(errorClose) }
}

fn ftOpenBoundDirectory(
    recordRoot: &ConfiguredJournalRoot, tExpected: (u64, u64), pathOperand: &Path,
) -> Result<(File, u64, u64), JournalResourceError> {
    let (fileRoot, iDevice, iInode) = ftOpenFreshRoot(recordRoot, pathOperand)
        .map_err(JournalResourceError::ferrorKeepRead)?;
    if (iDevice, iInode) != tExpected {
        let mut errorChanged = JournalResourceError::ferrorRefuse(JournalResourceRefusal::RootChanged);
        errorChanged.optionaltIdentityMismatch = Some((tExpected, (iDevice, iInode)));
        errorChanged.fnCloseFile(fileRoot, JournalResourceStage::CloseDirectory, pathOperand);
        return Err(errorChanged);
    }
    Ok((fileRoot, iDevice, iInode))
}

fn fbaReadBoundLeaf(
    recordRoot: &ConfiguredJournalRoot, recordLeaf: &JournalDiskLeaf,
    baExpected: &[u8], recordOpenStage: JournalResourceStage, recordReadStage: JournalResourceStage,
    recordCloseStage: JournalResourceStage, tExpectedRoot: (u64, u64),
    tExpectedIdentity: (u64, u64),
) -> Result<Vec<u8>, JournalResourceError> {
    let pathOperand = recordRoot.fpathBorrowRoot().join(recordLeaf.fsBorrowName());
    let (fileRoot, _, _) = ftOpenBoundDirectory(recordRoot, tExpectedRoot, &pathOperand)?;
    let resultFile = diskSystem::ffileOpenAt(fileRoot.as_raw_fd(), recordLeaf.fsBorrowNativeName(),
        libc::O_RDONLY | libc::O_NOFOLLOW | libc::O_NONBLOCK | libc::O_CLOEXEC);
    let mut fileInput = match resultFile {
        Ok(fileInput) => fileInput,
        Err(errorIo) => {
            let mut errorOpen = JournalResourceError::ferrorKeepIo(recordOpenStage, &pathOperand, errorIo);
            errorOpen.fnCloseFile(fileRoot, JournalResourceStage::CloseDirectory, &pathOperand);
            return Err(errorOpen);
        }
    };
    if let Err(mut errorClose) = fnCloseChecked(fileRoot, JournalResourceStage::CloseDirectory, &pathOperand) {
        errorClose.fnCloseFile(fileInput, recordCloseStage, &pathOperand);
        return Err(errorClose);
    }
    {
        let bLock = recordOpenStage == JournalResourceStage::OpenLock;
        match fileInput.metadata() {
            Ok(recordMetadata) if recordMetadata.is_file() && recordMetadata.nlink() == 1
                && (recordMetadata.dev(), recordMetadata.ino()) == tExpectedIdentity => {}
            Ok(recordMetadata) => {
                let mut errorChanged = JournalResourceError::ferrorRefuse(if bLock {
                    JournalResourceRefusal::LockChanged
                } else { JournalResourceRefusal::StaleAdmission });
                let tObserved = (recordMetadata.dev(), recordMetadata.ino());
                if tObserved != tExpectedIdentity {
                    errorChanged.optionaltIdentityMismatch = Some((tExpectedIdentity, tObserved));
                }
                errorChanged.fnCloseFile(fileInput, recordCloseStage, &pathOperand);
                return Err(errorChanged);
            }
            Err(errorIo) => {
                let recordInspectStage = if bLock {
                    JournalResourceStage::InspectLock
                } else { JournalResourceStage::InspectRegistry };
                let mut errorInspect = JournalResourceError::ferrorKeepIo(recordInspectStage, &pathOperand, errorIo);
                errorInspect.fnCloseFile(fileInput, recordCloseStage, &pathOperand);
                return Err(errorInspect);
            }
        }
    }
    let mut baActual = Vec::new();
    let resultRead = (&mut fileInput).take(baExpected.len() as u64 + 1).read_to_end(&mut baActual);
    if let Err(errorIo) = resultRead {
        let mut errorRead = JournalResourceError::ferrorKeepIo(recordReadStage, &pathOperand, errorIo);
        errorRead.fnCloseFile(fileInput, recordCloseStage, &pathOperand);
        return Err(errorRead);
    }
    fnCloseChecked(fileInput, recordCloseStage, &pathOperand)?;
    Ok(baActual)
}

impl ParentJournalAdmission {
    /// Join the fixture parent's independent binding to the already verified fresh custody.
    pub(crate) fn fnRequireFreshBinding(
        &self, recordCustody: &crate::resourceAcquisition::FreshStartupRootCustody,
    ) -> Result<(), JournalResourceError> {
        let recordBinding = &self.recordBinding;
        let (sName, identityResource) = recordCustody.ftBorrowResource();
        if &recordBinding.sResourceName != sName || &recordBinding.identityResource != identityResource {
            return Err(JournalResourceError::ferrorRefuse(JournalResourceRefusal::WrongResource));
        }
        if !recordCustody.fbMatchesParentRootsAndRegistry([
                (&recordBinding.recordControl, recordBinding.tControl),
                (&recordBinding.recordProject, recordBinding.tProject),
                (&recordBinding.recordJournal, recordBinding.tJournal),
                (&recordBinding.recordLocks, recordBinding.tLocks),
            ], recordBinding.tRegistry, &recordBinding.baRegistry) {
            return Err(JournalResourceError::ferrorRefuse(JournalResourceRefusal::StaleAdmission));
        }
        let (tLock, baHolder) = recordCustody.foptionaltInspectVerifiedFreshHolder().map_err(|errorIo|
            JournalResourceError::ferrorKeepIo(JournalResourceStage::InspectLock,
                &recordBinding.recordLocks.fpathBorrowRoot().join(recordBinding.recordLockLeaf.fsBorrowName()), errorIo))?
            .ok_or_else(|| JournalResourceError::ferrorRefuse(JournalResourceRefusal::StaleAdmission))?;
        if recordBinding.tLock != tLock {
            return Err(JournalResourceError::ferrorRefuse(JournalResourceRefusal::LockChanged));
        }
        if recordBinding.baHolder.as_slice() != baHolder {
            return Err(JournalResourceError::ferrorRefuse(JournalResourceRefusal::HolderChanged));
        }
        self.fnRevalidate()?;
        self.fnRequireLiveFixtureState()
    }

    fn fnRequireLiveFixtureState(&self) -> Result<(), JournalResourceError> {
        self.flockRequireLiveFixtureState().map(drop)
    }

    fn flockRequireLiveFixtureState(&self) -> Result<MutexGuard<'_, JournalFixtureState>, JournalResourceError> {
        let lockState = self.lockState.lock()
            .map_err(|_| JournalResourceError::ferrorRefuse(JournalResourceRefusal::StaleAdmission))?;
        self.fnRequireCurrentFixtureState(&lockState)?;
        Ok(lockState)
    }

    fn fnRevalidate(&self) -> Result<(), JournalResourceError> {
        let recordBinding = &self.recordBinding;
        if recordBinding.iOwnerPid != std::process::id() {
            return Err(JournalResourceError::ferrorRefuse(JournalResourceRefusal::WrongProcess));
        }
        self.fnRequireLiveFixtureState()?;
        for (recordRoot, tExpected) in [
            (&recordBinding.recordControl, recordBinding.tControl),
            (&recordBinding.recordProject, recordBinding.tProject),
            (&recordBinding.recordJournal, recordBinding.tJournal),
            (&recordBinding.recordLocks, recordBinding.tLocks),
        ] {
            let pathRoot = recordRoot.fpathBorrowRoot();
            let (fileRoot, _, _) = ftOpenBoundDirectory(recordRoot, tExpected, pathRoot)?;
            fnCloseChecked(fileRoot, JournalResourceStage::CloseDirectory, pathRoot)?;
        }
        let baActual = fbaReadBoundLeaf(&recordBinding.recordControl, &recordBinding.recordRegistryLeaf,
            &recordBinding.baRegistry, JournalResourceStage::OpenRegistry,
            JournalResourceStage::ReadRegistry, JournalResourceStage::CloseRegistry,
            recordBinding.tControl, recordBinding.tRegistry)?;
        if baActual != recordBinding.baRegistry {
            return Err(JournalResourceError::ferrorRefuse(JournalResourceRefusal::StaleAdmission));
        }
        Ok(())
    }

    fn fnRequireCurrentFixtureState(&self, recordState: &JournalFixtureState) -> Result<(), JournalResourceError> {
        if recordState.bRevoked || recordState.iGeneration != self.iGeneration {
            return Err(JournalResourceError::ferrorRefuse(JournalResourceRefusal::StaleAdmission));
        }
        if recordState.bPythonRegistered {
            return Err(JournalResourceError::ferrorRefuse(JournalResourceRefusal::PythonRegistered));
        }
        Ok(())
    }
}

impl JournalResourceLease {
    /// The sealed custody comes only from the completed observation's borrowed checks.
    pub(crate) fn ftAdoptFreshExclusion(
        recordHandoff: NativeFreshHandoff,
    ) -> Result<(Self, NativeBootstrapApplication, JournalDiskSnapshot, JournalJsonDiagnosticProfile),
        (NativeFreshHandoff, JournalResourceError)>
    {
        let lockState = Arc::clone(&recordHandoff.frecordBorrowAdmission().lockState);
        let Ok(recordState) = lockState.lock() else {
            return Err((recordHandoff, JournalResourceError::ferrorRefuse(JournalResourceRefusal::StaleAdmission)));
        };
        if let Err(errorAdmission) = recordHandoff.frecordBorrowAdmission().fnRequireCurrentFixtureState(&recordState) {
            return Err((recordHandoff, errorAdmission));
        }
        // Keep the admission state fixed through the checked coordinator release and ownership move.
        if let Err(errorFresh) = recordHandoff.fnRevalidateHeldCustody() {
            return Err((recordHandoff, JournalResourceError::ferrorKeepFresh(errorFresh)));
        }
        let (recordAdmission, recordCustody, recordSelection, recordApplication, recordInitial, recordProfile) =
            recordHandoff.ftIntoParts();
        let recordLease = Self { recordAdmission,
            optionalrecordExclusion: Some(JournalResourceExclusion::Fresh { recordCustody, recordSelection }),
            bWriteUncertain: false };
        Ok((recordLease, recordApplication, recordInitial, recordProfile))
    }

    pub(crate) fn fnProbeBoundClaimLifecycle(&self) -> Result<(), ClaimLifecycleLockError> {
        self.fnRevalidate().map_err(ClaimLifecycleLockError::Canonical)?;
        let recordBinding = &self.recordAdmission.recordBinding;
        self.fgenericWithCurrentClaimAdmission(||
            fnProbeBoundClaimLifecycleLock(&recordBinding.recordControl, &recordBinding.sResourceName, recordBinding.tControl))
            .map_err(ClaimLifecycleLockError::Canonical)??;
        self.fnRevalidate().map_err(ClaimLifecycleLockError::Canonical)
    }

    pub(crate) fn fgenericWithCurrentClaimAdmission<T, F>(
        &self, genericCommit: F,
    ) -> Result<T, JournalResourceError>
    where F: FnOnce() -> T,
    {
        let lockState = self.recordAdmission.flockRequireLiveFixtureState()?;
        let genericResult = genericCommit();
        drop(lockState);
        Ok(genericResult)
    }

    pub(crate) fn frecordAcquire(
        optionalrecordAdmission: Option<ParentJournalAdmission>, sExpectedName: &ResourceName,
        identityExpected: &ResourceId, recordPolicy: JournalIntegerDigitPolicy,
        recordProfile: JournalJsonDiagnosticProfile,
    ) -> Result<Self, JournalResourceError> {
        let recordAdmission = optionalrecordAdmission.ok_or_else(||
            JournalResourceError::ferrorRefuse(JournalResourceRefusal::MissingAdmission))?;
        if recordAdmission.recordBinding.sResourceName != *sExpectedName
            || recordAdmission.recordBinding.identityResource != *identityExpected
        {
            return Err(JournalResourceError::ferrorRefuse(JournalResourceRefusal::WrongResource));
        }
        recordAdmission.fnRevalidate()?;
        let recordBinding = &recordAdmission.recordBinding;
        let pathLock = recordBinding.recordLocks.fpathBorrowRoot().join(recordBinding.recordLockLeaf.fsBorrowName());
        let (fileRoot, _, _) = ftOpenBoundDirectory(&recordBinding.recordLocks, recordBinding.tLocks, &pathLock)?;
        let resultLock = diskSystem::ffileOpenAt(fileRoot.as_raw_fd(),
            recordBinding.recordLockLeaf.fsBorrowNativeName(),
            libc::O_RDWR | libc::O_NOFOLLOW | libc::O_NONBLOCK | libc::O_CLOEXEC);
        let fileLock = match resultLock {
            Ok(fileLock) => fileLock,
            Err(errorIo) => {
                let mut errorOpen = JournalResourceError::ferrorKeepIo(JournalResourceStage::OpenLock, &pathLock, errorIo);
                errorOpen.fnCloseFile(fileRoot, JournalResourceStage::CloseDirectory, &pathLock);
                return Err(errorOpen);
            }
        };
        if let Err(mut errorClose) = fnCloseChecked(fileRoot, JournalResourceStage::CloseDirectory, &pathLock) {
            errorClose.fnCloseFile(fileLock, JournalResourceStage::CloseLock, &pathLock);
            return Err(errorClose);
        }
        if let Err(errorIo) = operatingSystem::fnAcquireCanonicalLock(&fileLock) {
            let mut errorBusy = JournalResourceError::ferrorKeepIo(JournalResourceStage::AcquireLock, &pathLock, errorIo);
            errorBusy.fnCloseFile(fileLock, JournalResourceStage::CloseLock, &pathLock);
            return Err(errorBusy);
        }
        let mut recordLease = Self { recordAdmission,
            optionalrecordExclusion: Some(JournalResourceExclusion::Parent(fileLock)), bWriteUncertain: false };
        let resultValidate = recordLease.fnRequireInitialJournalClear(recordPolicy, recordProfile)
            .and_then(|_| recordLease.fnRevalidate());
        if let Err(mut errorRefusal) = resultValidate {
            if let Some(JournalResourceExclusion::Parent(fileLock)) = recordLease.optionalrecordExclusion.take() {
                errorRefusal.fnReleaseCanonicalLock(fileLock, &pathLock);
            }
            return Err(errorRefusal);
        }
        Ok(recordLease)
    }

    /// Only a missing leaf under the admitted directory can establish absence.
    pub(crate) fn frecordReadBoundSnapshot(
        &self, recordPolicy: JournalIntegerDigitPolicy, recordProfile: JournalJsonDiagnosticProfile,
    ) -> Result<JournalDiskSnapshot, JournalResourceError> {
        self.fnRevalidateForRead()?;
        let recordBinding = &self.recordAdmission.recordBinding;
        let recordRoot = &recordBinding.recordJournal;
        let recordLeaf = &recordBinding.recordJournalLeaf;
        let pathOperand = recordRoot.fpathBorrowRoot().join(recordLeaf.fsBorrowName());
        let tOpened = ftOpenBoundDirectory(recordRoot, recordBinding.tJournal, &pathOperand)?;
        let recordCapture = frecordCaptureFromOpenedRoot(tOpened, recordRoot, recordLeaf);
        Ok(frecordClassifyJournalSnapshot(recordCapture, recordPolicy, recordProfile))
    }

    fn fnRequireInitialJournalClear(
        &self, recordPolicy: JournalIntegerDigitPolicy, recordProfile: JournalJsonDiagnosticProfile,
    ) -> Result<(), JournalResourceError> {
        fnRequireInitialJournalSnapshotClear(self.frecordReadBoundSnapshot(recordPolicy, recordProfile)?)
    }

    pub(crate) fn fnRevalidate(&self) -> Result<(), JournalResourceError> {
        if self.bWriteUncertain {
            return Err(JournalResourceError::ferrorRefuse(JournalResourceRefusal::WriteUncertain));
        }
        self.fnRevalidateForRead()
    }

    /// Identity observation only; this never clears write/close uncertainty.
    pub(crate) fn fnRevalidateForRead(&self) -> Result<(), JournalResourceError> {
        self.recordAdmission.fnRevalidate()?;
        let recordExclusion = self.optionalrecordExclusion.as_ref().ok_or_else(||
            JournalResourceError::ferrorRefuse(JournalResourceRefusal::Closed))?;
        let fileLock = match recordExclusion {
            JournalResourceExclusion::Parent(fileLock) => fileLock,
            JournalResourceExclusion::Fresh { recordCustody, recordSelection } => {
                recordSelection.fnRevalidateHeldCustody(recordCustody).map_err(JournalResourceError::ferrorKeepFresh)?;
                return self.recordAdmission.fnRequireLiveFixtureState();
            }
        };
        let recordBinding = &self.recordAdmission.recordBinding;
        let pathLock = recordBinding.recordLocks.fpathBorrowRoot().join(recordBinding.recordLockLeaf.fsBorrowName());
        let recordMetadata = fileLock.metadata().map_err(|errorIo|
            JournalResourceError::ferrorKeepIo(JournalResourceStage::InspectLock, &pathLock, errorIo))?;
        if (recordMetadata.dev(), recordMetadata.ino()) != recordBinding.tLock {
            let mut errorChanged = JournalResourceError::ferrorRefuse(JournalResourceRefusal::LockChanged);
            errorChanged.optionaltIdentityMismatch = Some((recordBinding.tLock,
                (recordMetadata.dev(), recordMetadata.ino())));
            return Err(errorChanged);
        }
        let baHolder = fbaReadBoundLeaf(&recordBinding.recordLocks, &recordBinding.recordLockLeaf,
            &recordBinding.baHolder, JournalResourceStage::OpenLock,
            JournalResourceStage::ReadHolder, JournalResourceStage::CloseLock,
            recordBinding.tLocks, recordBinding.tLock)?;
        if baHolder != recordBinding.baHolder {
            return Err(JournalResourceError::ferrorRefuse(JournalResourceRefusal::HolderChanged));
        }
        Ok(())
    }

    pub(crate) fn fsBorrowResourceName(&self) -> &ResourceName {
        &self.recordAdmission.recordBinding.sResourceName
    }

    pub(crate) fn fidentityBorrowResourceId(&self) -> &ResourceId {
        &self.recordAdmission.recordBinding.identityResource
    }

    pub(crate) fn frecordBorrowRoot(&self) -> &ConfiguredJournalRoot {
        &self.recordAdmission.recordBinding.recordJournal
    }

    pub(crate) fn frecordBorrowLeaf(&self) -> &JournalDiskLeaf {
        &self.recordAdmission.recordBinding.recordJournalLeaf
    }

    pub(crate) fn ftBorrowRootIdentity(&self) -> (u64, u64) {
        self.recordAdmission.recordBinding.tJournal
    }

    pub(crate) fn fnMarkWriteUncertain(&mut self) {
        self.bWriteUncertain = true;
    }

    pub(crate) fn fnMarkWriteConclusive(&mut self) {
        self.bWriteUncertain = false;
    }

    pub(crate) fn fnRelease(&mut self) -> Result<(), JournalResourceError> {
        self.fnRevalidate()?;
        self.fnCloseValidatedExclusion()
    }

    /// The inner result describes cleanup after removal. A close error cannot restore ownership.
    pub(crate) fn fnReleaseDrainedOwner(
        &mut self, dictRegistry: &mut RuntimeOwnershipRegistry, recordOwner: &OwnershipSnapshot,
        identityBrowser: &BrowserSessionIdentity, identityLease: &LeaseIdentity,
        recordPolicy: JournalIntegerDigitPolicy, recordProfile: JournalJsonDiagnosticProfile,
    ) -> Result<Result<(), JournalResourceError>, JournalOwnerError> {
        if self.fsBorrowResourceName().fsBorrowName() != recordOwner.ftBorrowBrowserBinding().0 {
            return Err(JournalOwnerError::Resource(JournalResourceError::ferrorRefuse(JournalResourceRefusal::WrongResource)));
        }
        dictRegistry.frecordCaptureOwnership(self.fsBorrowResourceName(), self.fidentityBorrowResourceId())
            .map_err(JournalOwnerError::Registry)?;
        let mut optionallockAdmission = None;
        dictRegistry.fnCommitDrainedRelease(recordOwner, identityBrowser, identityLease, || {
            self.fnRequireInitialJournalClear(recordPolicy, recordProfile)?;
            self.fnRevalidate()?;
            optionallockAdmission = Some(self.recordAdmission.flockRequireLiveFixtureState()?);
            Ok(())
        }).map_err(JournalOwnerError::Registry)?.map_err(JournalOwnerError::Resource)?;
        drop(optionallockAdmission);
        Ok(self.fnCloseValidatedExclusion())
    }

    fn fnCloseValidatedExclusion(&mut self) -> Result<(), JournalResourceError> {
        let recordExclusion = self.optionalrecordExclusion.take().ok_or_else(||
            JournalResourceError::ferrorRefuse(JournalResourceRefusal::Closed))?;
        let fileLock = match recordExclusion {
            JournalResourceExclusion::Parent(fileLock) => fileLock,
            JournalResourceExclusion::Fresh { mut recordCustody, .. } => {
                return recordCustody.fnClose().map_err(JournalResourceError::ferrorKeepFresh);
            }
        };
        let pathLock = self.recordAdmission.recordBinding.recordLocks.fpathBorrowRoot()
            .join(self.recordAdmission.recordBinding.recordLockLeaf.fsBorrowName());
        let mut errorRelease = JournalResourceError {
            optionalerrorRefusal: None, optionalerrorRead: None, optionalerrorFresh: None, optionaltIdentityMismatch: None,
            listIoIssues: Vec::new(),
        };
        errorRelease.fnReleaseCanonicalLock(fileLock, &pathLock);
        if errorRelease.listIoIssues.is_empty() { Ok(()) } else { Err(errorRelease) }
    }
}

#[allow(unsafe_code)]
pub(crate) mod operatingSystem {
    use std::fs::File;
    use std::io;
    use std::os::fd::AsRawFd;

    pub(crate) fn fnAcquireCanonicalLock(fileLock: &File) -> io::Result<()> {
        // The live File owns this descriptor; flock never takes its ownership.
        if unsafe { libc::flock(fileLock.as_raw_fd(), libc::LOCK_EX | libc::LOCK_NB) } == 0 {
            Ok(())
        } else {
            Err(io::Error::last_os_error())
        }
    }
}

#[cfg(test)]
pub(crate) mod fixtures {
    use super::*;
    use std::fs::{self, DirBuilder};
    use std::io::Write;
    use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt};
    use std::process::{Child, Command, Stdio};
    use std::sync::atomic::{AtomicUsize, Ordering};
    use std::sync::mpsc;
    use std::thread::{self, JoinHandle};
    use std::time::{Duration, Instant};
    use serde_json::{json, Value};
    use vaibify_runtime::journalBridge::fsComputeJournalBytesSha256;

    static I_FIXTURE_SEQUENCE: AtomicUsize = AtomicUsize::new(0);
    const S_CONTROL: &str = r#"
import hashlib
import json
import os
import pathlib
import sys

dictInput = json.loads(sys.stdin.readline(4097))
pathSource = pathlib.Path(sys.argv[1]).resolve(strict=True)
pathControl = pathlib.Path(dictInput['sControl']).resolve(strict=True)
assert pathlib.Path.home() == pathControl / 'home'
assert set(dictInput) == {'sControl', 'sAction', 'sName', 'iParentPid'}
assert dictInput['iParentPid'] == os.getppid()
sys.path.insert(0, str(pathSource))
from vaibify.config import containerLock, operationJournal, pidFileRegistry
from vaibify.config import processLiveness, registryManager
listModules = [registryManager, containerLock, pidFileRegistry, processLiveness, operationJournal]
dictSources = {}
for moduleSource in listModules:
    pathModule = pathlib.Path(moduleSource.__file__).resolve(strict=True)
    assert pathModule == pathSource / pathlib.Path(*moduleSource.__name__.split('.')).with_suffix('.py')
    dictSources[moduleSource.__name__] = hashlib.sha256(pathModule.read_bytes()).hexdigest()
registryManager._S_REGISTRY_DIRECTORY = str(pathControl)
registryManager._S_REGISTRY_PATH = str(pathControl / 'registry.json')
registryManager._S_LOCK_PATH = str(pathControl / 'registry.lock')
containerLock._S_LOCK_DIRECTORY = str(pathControl / 'locks')
containerLock._S_LIFECYCLE_LOCK_DIRECTORY = str(pathControl / 'lifecycleLocks')
operationJournal._S_JOURNAL_DIRECTORY = str(pathControl / 'journal')
sAction = dictInput['sAction']
sName = dictInput['sName']
if sAction == 'seed':
    registryManager.fnSaveRegistry({'listProjects': []})
    sStartedIso = processLiveness.fsNowClaimIso()
    with pidFileRegistry.ffileOpenNoFollow(containerLock.fsLockPathFor(sName)) as fileLock:
        pidFileRegistry.fnWritePayload(fileLock, {'iPid': os.getppid(), 'iPort': 0,
            'sStartedIso': sStartedIso, 'sProjectName': sName})
elif sAction == 'register':
    registryManager.fnAddProject(str(pathControl / 'project'), 'container')
    sStartedIso = ''
elif sAction == 'hold':
    fileLock = containerLock.ffileAcquireContainerLock(sName, 0)
    sStartedIso = pidFileRegistry.fdictReadPayload(containerLock.fsLockPathFor(sName))['sStartedIso']
elif sAction == 'hold-lifecycle':
    fileLock = containerLock.ffileTakeLifecycleLock(sName, 'started')
    sStartedIso = pidFileRegistry.fdictReadPayload(containerLock.fsLifecycleLockPathFor(sName))['sStartedIso']
elif sAction == 'check-lifecycle':
    containerLock.fnRefuseWhileLifecycleLockHeld(sName)
    sStartedIso = pidFileRegistry.fdictReadPayload(containerLock.fsLifecycleLockPathFor(sName))['sStartedIso']
elif sAction == 'reference':
    operationJournal._fnStoreJournalPayload(sName, {'iSchemaVersion': 1, 'sContainerName': sName,
        'dictOperations': {'operation-one': {'sState': 'PREPARED', 'sKind': 'run',
            'sTarget': 'artifact', 'sPreparedIso': 'literal-case'}}})
    sStartedIso = ''
else:
    raise ValueError('unknown fixed fixture action')
print(json.dumps({'iParentPid': os.getppid(), 'iChildPid': os.getpid(),
    'sInterpreter': sys.executable, 'sVersion': sys.version, 'dictSources': dictSources,
    'sStartedIso': sStartedIso, 'sAction': sAction}), flush=True)
if sAction in ('hold', 'hold-lifecycle'):
    try:
        assert sys.stdin.readline(32) == 'release\n'
    finally:
        if sAction == 'hold':
            containerLock.fnReleaseContainerLock(fileLock)
        else:
            containerLock.fnReleaseLifecycleLock(fileLock)
"#;

    pub(crate) struct JournalPythonControl {
        processOwned: Child,
        optionaltaskStdout: Option<JoinHandle<Result<Vec<u8>, (io::Error, Vec<u8>)>>>,
        optionaltaskStderr: Option<JoinHandle<Result<Vec<u8>, (io::Error, Vec<u8>)>>>,
        pub jsonObserved: Value,
    }

    fn fbaCollectControlOutput<T: Read>(
        mut genericInput: T, fnSendReady: impl Fn(Vec<u8>),
    ) -> Result<Vec<u8>, (io::Error, Vec<u8>)> {
        let mut baOutput = Vec::new();
        let mut baByte = [0_u8; 1];
        let mut bReadySent = false;
        while genericInput.read(&mut baByte).map_err(|errorIo| (errorIo, baOutput.clone()))? != 0 {
            baOutput.push(baByte[0]);
            if baOutput.len() > 32768 {
                return Err((io::Error::new(io::ErrorKind::InvalidData, "fixture child output limit"), baOutput));
            }
            if !bReadySent && baByte[0] == b'\n' {
                fnSendReady(baOutput.clone());
                bReadySent = true;
            }
        }
        Ok(baOutput)
    }

    impl JournalPythonControl {
        pub(crate) fn frecordStart(pathControl: &Path, sAction: &str) -> Self {
            assert!(matches!(sAction, "seed" | "register" | "hold" | "reference"
                | "hold-lifecycle" | "check-lifecycle"));
            let pathSource = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..").canonicalize().unwrap();
            let baInput = serde_json::to_vec(&json!({"sControl": pathControl,
                "sAction": sAction, "sName": "fixture-owner", "iParentPid": std::process::id()})).unwrap();
            assert!(baInput.len() < 4096);
            let mut processOwned = Command::new("python3").args(["-I", "-B", "-c", S_CONTROL])
                .arg(&pathSource).env_clear()
                .env("PATH", std::env::var_os("PATH").expect("CI Python tool path"))
                .env("HOME", pathControl.join("home")).env("PYTHONDONTWRITEBYTECODE", "1")
                .stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::piped()).spawn().unwrap();
            let (recordSenderReady, recordReceiverReady) = mpsc::channel::<Vec<u8>>();
            let fileStdout = processOwned.stdout.take().unwrap();
            let fileStderr = processOwned.stderr.take().unwrap();
            let taskStdout = thread::spawn(move || fbaCollectControlOutput(fileStdout, |baReady| {
                recordSenderReady.send(baReady).expect("parent fixture readiness receiver");
            }));
            let taskStderr = thread::spawn(move || fbaCollectControlOutput(fileStderr, |_| {}));
            let mut recordControl = Self { processOwned, optionaltaskStdout: Some(taskStdout),
                optionaltaskStderr: Some(taskStderr), jsonObserved: Value::Null };
            let fileInput = recordControl.processOwned.stdin.as_mut().unwrap();
            fileInput.write_all(&baInput).unwrap();
            fileInput.write_all(b"\n").unwrap();
            let baReady = match recordReceiverReady.recv_timeout(Duration::from_secs(30)) {
                Ok(baReady) => baReady,
                Err(errorReceive) => {
                    let _ = recordControl.processOwned.kill();
                    let resultSettlement = recordControl.processOwned.wait();
                    let resultStdout = recordControl.optionaltaskStdout.take().unwrap().join();
                    let resultStderr = recordControl.optionaltaskStderr.take().unwrap().join();
                    panic!("fixture readiness {errorReceive}; settlement {resultSettlement:?}; stdout {resultStdout:?}; stderr {resultStderr:?}");
                }
            };
            recordControl.jsonObserved = serde_json::from_slice(&baReady).unwrap();
            assert_eq!(recordControl.jsonObserved["iParentPid"], u64::from(std::process::id()));
            assert_eq!(recordControl.jsonObserved["iChildPid"], u64::from(recordControl.processOwned.id()));
            assert!(!recordControl.jsonObserved["sInterpreter"].as_str().unwrap().is_empty());
            let listSources: [(&str, &[u8]); 5] = [
                ("registryManager", include_bytes!("../../../vaibify/config/registryManager.py")),
                ("containerLock", include_bytes!("../../../vaibify/config/containerLock.py")),
                ("pidFileRegistry", include_bytes!("../../../vaibify/config/pidFileRegistry.py")),
                ("processLiveness", include_bytes!("../../../vaibify/config/processLiveness.py")),
                ("operationJournal", include_bytes!("../../../vaibify/config/operationJournal.py")),
            ];
            for (sModule, baExpected) in listSources {
                assert_eq!(recordControl.jsonObserved["dictSources"][format!("vaibify.config.{sModule}")],
                    fsComputeJournalBytesSha256(baExpected));
            }
            eprintln!("journal fixture control observed {}", recordControl.jsonObserved);
            recordControl
        }

        pub(crate) fn fnFinish(mut self) {
            if matches!(self.jsonObserved["sAction"].as_str(), Some("hold" | "hold-lifecycle")) {
                self.processOwned.stdin.as_mut().unwrap().write_all(b"release\n").unwrap();
            }
            drop(self.processOwned.stdin.take());
            let recordDeadline = Instant::now() + Duration::from_secs(30);
            let processStatus = loop {
                if let Some(processStatus) = self.processOwned.try_wait().unwrap() { break processStatus; }
                if Instant::now() >= recordDeadline {
                    let _ = self.processOwned.kill();
                    let resultSettlement = self.processOwned.wait();
                    let resultStdout = self.optionaltaskStdout.take().unwrap().join();
                    let resultStderr = self.optionaltaskStderr.take().unwrap().join();
                    panic!("fixture settlement timeout {resultSettlement:?}; stdout {resultStdout:?}; stderr {resultStderr:?}");
                }
                thread::sleep(Duration::from_millis(10));
            };
            let baStdout = self.optionaltaskStdout.take().unwrap().join().unwrap().unwrap();
            let baStderr = self.optionaltaskStderr.take().unwrap().join().unwrap().unwrap();
            assert!(processStatus.success(), "fixture child failed: {}", String::from_utf8_lossy(&baStderr));
            assert!(baStderr.is_empty(), "fixture stderr: {}", String::from_utf8_lossy(&baStderr));
            assert_eq!(baStdout.iter().filter(|&&iByte| iByte == b'\n').count(), 1);
            eprintln!("journal fixture child {} explicitly reaped {processStatus}", self.processOwned.id());
        }
    }

    impl Drop for JournalPythonControl {
        fn drop(&mut self) {
            // Emergency fixture cleanup only; fnFinish supplies normal settlement evidence.
            if self.processOwned.try_wait().ok().flatten().is_none() {
                let _ = self.processOwned.kill();
                let _ = self.processOwned.wait();
            }
        }
    }

    pub(crate) struct JournalMutationFixture {
        pub pathControl: PathBuf,
        optionalrecordBinding: Option<Arc<JournalResourceBinding>>,
        lockState: Arc<Mutex<JournalFixtureState>>,
    }

    fn ftInspectPrivateDirectory(pathRoot: &Path) -> (u64, u64) {
        let recordMetadata = fs::symlink_metadata(pathRoot).unwrap();
        assert!(recordMetadata.is_dir());
        assert_eq!(recordMetadata.mode() & 0o777, 0o700);
        (recordMetadata.dev(), recordMetadata.ino())
    }

    impl JournalMutationFixture {
        pub(crate) fn frecordCreate() -> Self {
            let mut recordFixture = Self::frecordCreateDirectories();
            let recordControl = JournalPythonControl::frecordStart(&recordFixture.pathControl, "seed");
            assert!(!recordControl.jsonObserved["sStartedIso"].as_str().unwrap().is_empty());
            recordControl.fnFinish();
            recordFixture.fnBindParentState();
            recordFixture
        }

        pub(crate) fn frecordCreateFresh() -> Self {
            let recordFixture = Self::frecordCreateDirectories();
            for (sLeaf, baBytes) in [("registry.json", br#"{"listProjects":[]}"#.as_slice()), ("registry.lock", b"".as_slice())] {
                fs::OpenOptions::new().write(true).create_new(true).mode(0o600)
                    .open(recordFixture.pathControl.join(sLeaf)).unwrap().write_all(baBytes).unwrap();
            }
            recordFixture
        }

        fn frecordCreateDirectories() -> Self {
            let pathTemporary = std::env::temp_dir().canonicalize().unwrap();
            let pathControl = pathTemporary.join(format!("vaibify-journal-fixture-{}-{}",
                std::process::id(), I_FIXTURE_SEQUENCE.fetch_add(1, Ordering::Relaxed)));
            DirBuilder::new().mode(0o700).create(&pathControl).unwrap();
            for sLeaf in ["home", "project", "journal", "locks", "lifecycleLocks"] {
                DirBuilder::new().mode(0o700).create(pathControl.join(sLeaf)).unwrap();
            }
            fs::write(pathControl.join("project/vaibify.yml"), b"projectName: fixture-owner\n").unwrap();
            Self { pathControl, optionalrecordBinding: None,
                lockState: Arc::new(Mutex::new(JournalFixtureState {
                    iGeneration: 1, bRevoked: false, bPythonRegistered: false,
                })) }
        }

        pub(crate) fn fnBindParentState(&mut self) {
            let pathControl = &self.pathControl;
            let mut fileRegistry = File::open(pathControl.join("registry.json")).unwrap();
            let recordRegistry = fileRegistry.metadata().unwrap();
            assert!(recordRegistry.is_file());
            assert_eq!(recordRegistry.nlink(), 1);
            let mut baRegistry = Vec::new();
            fileRegistry.read_to_end(&mut baRegistry).unwrap();
            let jsonRegistry: Value = serde_json::from_slice(&baRegistry).expect("strict parent registry parse");
            let listProjects = jsonRegistry.as_object().unwrap().get("listProjects").unwrap().as_array().unwrap();
            let tProject = ftInspectPrivateDirectory(&pathControl.join("project"));
            let mut bPythonRegistered = false;
            for jsonProject in listProjects {
                let sDirectory = jsonProject.as_object().unwrap().get("sDirectory").unwrap().as_str().unwrap();
                let recordMetadata = fs::metadata(sDirectory).expect("unresolved registration is not free");
                if (recordMetadata.dev(), recordMetadata.ino()) == tProject { bPythonRegistered = true; }
            }
            let pathLock = pathControl.join("locks/fixture-owner.lock");
            let recordMetadata = fs::symlink_metadata(&pathLock).unwrap();
            assert!(recordMetadata.is_file());
            assert_eq!(recordMetadata.mode() & 0o777, 0o600);
            assert_eq!(recordMetadata.nlink(), 1);
            assert_eq!(recordMetadata.uid(), fs::metadata(pathControl).unwrap().uid());
            let baHolder = fs::read(&pathLock).unwrap();
            let jsonHolder: Value = serde_json::from_slice(&baHolder).unwrap();
            assert_eq!(jsonHolder["iPid"], u64::from(std::process::id()));
            assert_eq!(jsonHolder["sProjectName"], "fixture-owner");
            assert!(!jsonHolder["sStartedIso"].as_str().unwrap().is_empty());
            self.optionalrecordBinding = Some(Arc::new(JournalResourceBinding {
                sResourceName: ResourceName::fsCreate("fixture-owner".to_owned()),
                identityResource: ResourceId::fidentityCreateId("fixture-resource-id".to_owned()),
                recordControl: ConfiguredJournalRoot::frecordCreate("fixture-resource-id".into(), pathControl.clone()).unwrap(),
                recordProject: ConfiguredJournalRoot::frecordCreate("fixture-resource-id".into(), pathControl.join("project")).unwrap(),
                recordJournal: ConfiguredJournalRoot::frecordCreate("fixture-resource-id".into(), pathControl.join("journal")).unwrap(),
                recordLocks: ConfiguredJournalRoot::frecordCreate("fixture-resource-id".into(), pathControl.join("locks")).unwrap(),
                recordRegistryLeaf: JournalDiskLeaf::frecordCreate("registry.json".into()).unwrap(),
                recordJournalLeaf: JournalDiskLeaf::frecordCreate("fixture-owner.operationJournal".into()).unwrap(),
                recordLockLeaf: JournalDiskLeaf::frecordCreate("fixture-owner.lock".into()).unwrap(),
                tControl: ftInspectPrivateDirectory(pathControl), tProject,
                tJournal: ftInspectPrivateDirectory(&pathControl.join("journal")),
                tLocks: ftInspectPrivateDirectory(&pathControl.join("locks")),
                tRegistry: (recordRegistry.dev(), recordRegistry.ino()),
                tLock: (recordMetadata.dev(), recordMetadata.ino()), baRegistry, baHolder,
                iOwnerPid: std::process::id(),
            }));
            self.lockState.lock().unwrap().bPythonRegistered = bPythonRegistered;
            let recordBinding = self.optionalrecordBinding.as_ref().unwrap();
            eprintln!("journal parent fixture observed {}", json!({
                "iNativePid": std::process::id(), "sResourceName": recordBinding.sResourceName.fsBorrowName(),
                "sResourceId": recordBinding.identityResource.fsBorrowId(),
                "tControl": recordBinding.tControl, "tProject": recordBinding.tProject,
                "tJournal": recordBinding.tJournal, "tLocks": recordBinding.tLocks,
                "tRegistry": recordBinding.tRegistry, "tLock": recordBinding.tLock,
                "iGeneration": self.lockState.lock().unwrap().iGeneration,
                "bPythonRegistered": bPythonRegistered,
                "sRegistrySha256": fsComputeJournalBytesSha256(&recordBinding.baRegistry),
                "sHolderSha256": fsComputeJournalBytesSha256(&recordBinding.baHolder)
            }));
        }

        pub(crate) fn frecordIssue(&self) -> ParentJournalAdmission {
            ParentJournalAdmission { recordBinding: Arc::clone(self.optionalrecordBinding.as_ref().unwrap()),
                lockState: Arc::clone(&self.lockState), iGeneration: self.lockState.lock().unwrap().iGeneration }
        }

        pub(crate) fn frecordAcquire(&self) -> Result<JournalResourceLease, JournalResourceError> {
            JournalResourceLease::frecordAcquire(Some(self.frecordIssue()),
                &ResourceName::fsCreate("fixture-owner".to_owned()),
                &ResourceId::fidentityCreateId("fixture-resource-id".to_owned()),
                JournalIntegerDigitPolicy::frecordCreate(0).unwrap(), JournalJsonDiagnosticProfile::Cpython313Plus)
        }

        pub(crate) fn fnRegisterPython(&mut self) {
            self.fnRegisterPythonWithoutRefreshingAdmission();
            self.fnBindParentState();
        }

        pub(crate) fn fnRegisterPythonWithoutRefreshingAdmission(&self) {
            JournalPythonControl::frecordStart(&self.pathControl, "register").fnFinish();
        }

        pub(crate) fn frecordHoldPython(&self) -> JournalPythonControl {
            JournalPythonControl::frecordStart(&self.pathControl, "hold")
        }

        pub(crate) fn fbaWritePythonReference(&self) -> Vec<u8> {
            JournalPythonControl::frecordStart(&self.pathControl, "reference").fnFinish();
            fs::read(self.pathControl.join("journal/fixture-owner.operationJournal")).unwrap()
        }

        pub(crate) fn fnRevoke(&self) { self.lockState.lock().unwrap().bRevoked = true; }

        pub(crate) fn fbIsAdmissionHeld(&self) -> bool {
            matches!(self.lockState.try_lock(), Err(std::sync::TryLockError::WouldBlock))
        }

        pub(crate) fn fnDisposeUncertainLease(&self, mut recordLease: JournalResourceLease) {
            match recordLease.optionalrecordExclusion.take().expect("fixture retains its exclusion") {
                JournalResourceExclusion::Parent(fileLock) => fnCloseChecked(fileLock, JournalResourceStage::CloseLock,
                    &self.pathControl.join("locks/fixture-owner.lock")).expect("explicit fixture-only owner disposal"),
                JournalResourceExclusion::Fresh { mut recordCustody, .. } => recordCustody.fnClose().unwrap(),
            }
        }

        pub(crate) fn fnRemove(self) {
            fs::remove_dir_all(&self.pathControl).expect("explicit parent fixture removal");
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use super::fixtures::JournalMutationFixture;
    use std::fs;
    use std::os::unix::fs::symlink;

    fn ferrorRequireRefusal(resultLease: Result<JournalResourceLease, JournalResourceError>) -> JournalResourceError {
        match resultLease { Err(errorRefusal) => errorRefusal, Ok(_) => panic!("unexpected native admission") }
    }

    #[test]
    fn fnRefuseMissingAdmissionDespiteCallerMarkerAndDistinctLabels() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        fs::write(recordFixture.pathControl.join("project/native-admitted.json"), b"{\"native\":true}").unwrap();
        let errorMissing = ferrorRequireRefusal(JournalResourceLease::frecordAcquire(None,
            &ResourceName::fsCreate("fixture-owner".into()), &ResourceId::fidentityCreateId("fixture-resource-id".into()),
            JournalIntegerDigitPolicy::frecordCreate(0).unwrap(), JournalJsonDiagnosticProfile::Cpython313Plus));
        assert_eq!(errorMissing.optionalerrorRefusal, Some(JournalResourceRefusal::MissingAdmission));
        let errorCrossed = ferrorRequireRefusal(JournalResourceLease::frecordAcquire(Some(recordFixture.frecordIssue()),
            &ResourceName::fsCreate("fixture-resource-id".into()), &ResourceId::fidentityCreateId("fixture-owner".into()),
            JournalIntegerDigitPolicy::frecordCreate(0).unwrap(), JournalJsonDiagnosticProfile::Cpython313Plus));
        assert_eq!(errorCrossed.optionalerrorRefusal, Some(JournalResourceRefusal::WrongResource));
        assert!(!recordFixture.pathControl.join("journal/fixture-owner.operationJournal").exists());
        recordFixture.fnRemove();
    }

    #[test]
    fn fnReleaseTheCanonicalLockWhileADuplicateDescriptorSurvives() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut recordLease = recordFixture.frecordAcquire().unwrap();
        let Some(JournalResourceExclusion::Parent(fileLock)) = recordLease.optionalrecordExclusion.as_ref()
        else { panic!("fixture expected a parent-acquired descriptor"); };
        let fileDuplicate = fileLock.try_clone().unwrap();
        let errorBusy = ferrorRequireRefusal(recordFixture.frecordAcquire());
        assert_eq!(errorBusy.listIoIssues[0].recordStage, JournalResourceStage::AcquireLock);
        recordLease.fnRelease().unwrap();
        let mut recordSuccessor = recordFixture.frecordAcquire().unwrap();
        drop(fileDuplicate);
        let errorBusy = ferrorRequireRefusal(recordFixture.frecordAcquire());
        assert_eq!(errorBusy.listIoIssues[0].recordStage, JournalResourceStage::AcquireLock);
        recordSuccessor.fnRelease().unwrap();
        recordFixture.fnRemove();
    }

    #[test]
    fn fnHoldTheSameCanonicalResourceAgainstNativeAndPythonContenders() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut recordLease = recordFixture.frecordAcquire().unwrap();
        let errorBusy = ferrorRequireRefusal(recordFixture.frecordAcquire());
        assert_eq!(errorBusy.listIoIssues[0].recordStage, JournalResourceStage::AcquireLock);
        assert!(matches!(errorBusy.listIoIssues[0].errorIo.raw_os_error(), Some(libc::EAGAIN)));
        recordLease.fnRelease().unwrap();
        let recordPythonOwner = recordFixture.frecordHoldPython();
        let baHolder = fs::read(recordFixture.pathControl.join("locks/fixture-owner.lock")).unwrap();
        let jsonHolder: serde_json::Value = serde_json::from_slice(&baHolder).unwrap();
        assert_eq!(jsonHolder["iPid"], recordPythonOwner.jsonObserved["iChildPid"]);
        let errorBusy = ferrorRequireRefusal(recordFixture.frecordAcquire());
        assert_eq!(errorBusy.listIoIssues[0].recordStage, JournalResourceStage::AcquireLock);
        recordPythonOwner.fnFinish();
        recordFixture.fnRemove();
    }

    #[test]
    fn fnRefuseRealPythonRegistrationEvenWhenTheCanonicalLockIsFree() {
        let mut recordFixture = JournalMutationFixture::frecordCreate();
        recordFixture.fnRegisterPython();
        let errorRegistered = ferrorRequireRefusal(recordFixture.frecordAcquire());
        assert_eq!(errorRegistered.optionalerrorRefusal, Some(JournalResourceRefusal::PythonRegistered));
        recordFixture.fnRemove();
    }

    #[test]
    fn fnRefuseRegistryChangeCorruptionAndRevokedPositiveState() {
        for baRegistry in [b"not JSON".as_slice(), b"{\"listProjects\":[] ,\"changed\":true}".as_slice()] {
            let recordFixture = JournalMutationFixture::frecordCreate();
            fs::write(recordFixture.pathControl.join("registry.json"), baRegistry).unwrap();
            let errorStale = ferrorRequireRefusal(recordFixture.frecordAcquire());
            assert_eq!(errorStale.optionalerrorRefusal, Some(JournalResourceRefusal::StaleAdmission));
            recordFixture.fnRemove();
        }
        let recordFixture = JournalMutationFixture::frecordCreate();
        recordFixture.fnRevoke();
        assert_eq!(ferrorRequireRefusal(recordFixture.frecordAcquire()).optionalerrorRefusal,
            Some(JournalResourceRefusal::StaleAdmission));
        recordFixture.fnRemove();
    }

    #[test]
    fn fnRefuseMissingRegistryRatherThanTreatItAsAnEmptyFreeRegistry() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        fs::remove_file(recordFixture.pathControl.join("registry.json")).unwrap();
        let errorRegistry = ferrorRequireRefusal(recordFixture.frecordAcquire());
        assert_eq!(errorRegistry.listIoIssues[0].recordStage, JournalResourceStage::OpenRegistry);
        assert_eq!(errorRegistry.listIoIssues[0].errorIo.kind(), io::ErrorKind::NotFound);
        recordFixture.fnRemove();
    }

    #[test]
    fn fnAcceptAnInitiallyValidEmptyJournalWithoutRewritingIt() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
        let baEmpty = br#"{"iSchemaVersion":1,"dictOperations":{}}"#;
        fs::write(&pathJournal, baEmpty).unwrap();
        let mut recordLease = recordFixture.frecordAcquire().unwrap();
        assert_eq!(fs::read(&pathJournal).unwrap(), baEmpty);
        recordLease.fnRelease().unwrap();
        recordFixture.fnRemove();
    }

    #[test]
    fn fnRefuseAMissingJournalRootAtTheInitialRead() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut recordLease = recordFixture.frecordAcquire().unwrap();
        let pathJournal = recordFixture.pathControl.join("journal");
        let pathPrior = recordFixture.pathControl.join("prior");
        fs::rename(&pathJournal, &pathPrior).unwrap();
        let resultRead = recordLease.fnRequireInitialJournalClear(
            JournalIntegerDigitPolicy::frecordCreate(0).unwrap(), JournalJsonDiagnosticProfile::Cpython313Plus);
        fs::rename(&pathPrior, &pathJournal).unwrap();
        recordLease.fnRelease().unwrap();
        recordFixture.fnRemove();
        let errorRead = resultRead.unwrap_err().optionalerrorRead.unwrap();
        let errorIssue = errorRead.foptionalerrorBorrowPrimary().unwrap();
        assert_eq!(errorIssue.recordStage, crate::journalDiskCapture::JournalDiskReadStage::OpenRoot);
        assert_eq!(errorIssue.errorIo.kind(), io::ErrorKind::NotFound);
    }

    #[test]
    fn fnRefuseAReplacementJournalRootBeforeAcceptingAnEmptyJournal() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut recordLease = recordFixture.frecordAcquire().unwrap();
        let pathJournal = recordFixture.pathControl.join("journal");
        let pathPrior = recordFixture.pathControl.join("prior");
        let tExpected = recordLease.ftBorrowRootIdentity();
        fs::rename(&pathJournal, &pathPrior).unwrap();
        fs::create_dir(&pathJournal).unwrap();
        let recordReplacement = fs::metadata(&pathJournal).unwrap();
        let tObserved = (recordReplacement.dev(), recordReplacement.ino());
        assert_ne!(tExpected, tObserved);
        let pathLeaf = pathJournal.join("fixture-owner.operationJournal");
        let baEmpty = br#"{"iSchemaVersion":1,"dictOperations":{}}"#;
        fs::write(&pathLeaf, baEmpty).unwrap();
        let resultRead = recordLease.fnRequireInitialJournalClear(
            JournalIntegerDigitPolicy::frecordCreate(0).unwrap(), JournalJsonDiagnosticProfile::Cpython313Plus);
        assert_eq!(fs::read(&pathLeaf).unwrap(), baEmpty);
        fs::rename(&pathJournal, recordFixture.pathControl.join("replacement")).unwrap();
        fs::rename(&pathPrior, &pathJournal).unwrap();
        recordLease.fnRelease().unwrap();
        recordFixture.fnRemove();
        let errorChanged = resultRead.unwrap_err();
        assert_eq!(errorChanged.optionalerrorRefusal, Some(JournalResourceRefusal::RootChanged));
        assert_eq!(errorChanged.optionaltIdentityMismatch, Some((tExpected, tObserved)));
    }

    #[test]
    fn fnRefuseReboundRootsAndSymlinksWithoutAdoptingThem() {
        for bSymlink in [false, true] {
            let recordFixture = JournalMutationFixture::frecordCreate();
            let pathRoot = recordFixture.pathControl.join("journal");
            let pathOriginal = recordFixture.pathControl.join("journal-original");
            fs::rename(&pathRoot, &pathOriginal).unwrap();
            if bSymlink { symlink(&pathOriginal, &pathRoot).unwrap(); }
            else { fs::create_dir(&pathRoot).unwrap(); }
            let errorChanged = ferrorRequireRefusal(recordFixture.frecordAcquire());
            assert!(errorChanged.optionalerrorRefusal == Some(JournalResourceRefusal::RootChanged)
                || errorChanged.optionalerrorRead.is_some());
            assert!(fs::read_dir(&pathOriginal).unwrap().next().is_none());
            recordFixture.fnRemove();
        }
    }

    #[test]
    fn fnKeepTheCanonicalLockWhenAnAdmissionFileGainsAnAlias() {
        for (sLeaf, errorExpected) in [
            ("locks/fixture-owner.lock", JournalResourceRefusal::LockChanged),
            ("registry.json", JournalResourceRefusal::StaleAdmission),
        ] {
            let recordFixture = JournalMutationFixture::frecordCreate();
            let mut recordLease = recordFixture.frecordAcquire().unwrap();
            let pathAlias = recordFixture.pathControl.join("alias");
            let pathLock = recordFixture.pathControl.join("locks/fixture-owner.lock");
            fs::hard_link(recordFixture.pathControl.join(sLeaf), &pathAlias).unwrap();
            let resultRelease = recordLease.fnRelease();
            let fileContender = File::open(&pathLock).unwrap();
            let resultContender = operatingSystem::fnAcquireCanonicalLock(&fileContender);
            drop(fileContender);
            fs::remove_file(&pathAlias).unwrap();
            if resultRelease.is_err() { recordLease.fnRelease().unwrap(); }
            recordFixture.fnRemove();
            let errorChanged = resultRelease.unwrap_err();
            assert_eq!(errorChanged.optionalerrorRefusal, Some(errorExpected));
            assert_eq!(errorChanged.optionaltIdentityMismatch, None);
            assert_eq!(resultContender.unwrap_err().kind(), io::ErrorKind::WouldBlock);
        }
    }

    #[test]
    fn fnRefuseChangedNamedLockAndHolderWhileRetainingTheOldOwner() {
        for bReplaceInode in [false, true] {
            let recordFixture = JournalMutationFixture::frecordCreate();
            let recordLease = recordFixture.frecordAcquire().unwrap();
            let pathLock = recordFixture.pathControl.join("locks/fixture-owner.lock");
            let baOriginal = fs::read(&pathLock).unwrap();
            if bReplaceInode {
                fs::rename(&pathLock, recordFixture.pathControl.join("locks/old-owned.lock")).unwrap();
                fs::write(&pathLock, &baOriginal).unwrap();
            } else { fs::write(&pathLock, b"different actual holder bytes").unwrap(); }
            let errorChanged = recordLease.fnRevalidate().unwrap_err();
            assert_eq!(errorChanged.optionalerrorRefusal, Some(if bReplaceInode {
                JournalResourceRefusal::LockChanged
            } else { JournalResourceRefusal::HolderChanged }));
            recordFixture.fnDisposeUncertainLease(recordLease);
            recordFixture.fnRemove();
        }
    }

    #[test]
    fn fnRefusePriorMalformedUpgradeAndUnsettledJournals() {
        for baJournal in [b"{".as_slice(), b"{\"iSchemaVersion\":2,\"dictOperations\":{}}".as_slice(),
            br#"{"iSchemaVersion":1,"dictOperations":{"old":{"sState":"PREPARED","sKind":"run","sTarget":"slot","sPreparedIso":"literal"}}}"#.as_slice()]
        {
            let recordFixture = JournalMutationFixture::frecordCreate();
            fs::write(recordFixture.pathControl.join("journal/fixture-owner.operationJournal"), baJournal).unwrap();
            let errorPrior = ferrorRequireRefusal(recordFixture.frecordAcquire());
            assert_eq!(errorPrior.optionalerrorRefusal, Some(JournalResourceRefusal::PriorJournalUnsettled));
            assert_eq!(fs::read(recordFixture.pathControl.join("journal/fixture-owner.operationJournal")).unwrap(), baJournal);
            recordFixture.fnRemove();
        }
    }
}
