//! A checked browser-claim probe in a separately selected native fixture control root.

use super::{
    diskSystem, fbIsValidResourceName, fbSameCapturedFile, ffileCreateExclusiveLeaf,
    fnAcquireCanonicalLock, frecordReadRootIdentity, ftOpenSelectedDirectory,
    AcquisitionRootIdentity, ConfiguredJournalRoot, JournalDiskLeaf, ResourceAcquisitionError,
    ResourceAcquisitionRefusal, ResourceAcquisitionStage,
};
use std::fs::{File, Metadata};
use std::io::{self, Read, Seek, SeekFrom, Write};
use std::os::fd::AsRawFd;
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};
use vaibify_domain::resourceIdentity::ResourceName;
use crate::journalResourceLease::JournalResourceError;

const S_LIFECYCLE_DIRECTORY: &str = "lifecycleLocks";
const I_MAXIMUM_HOLDER_BYTES: u64 = 4096;
/// What can happen to a container name, as others read it while its lock is held.
pub(crate) const LIST_OPERATIONS: [&str; 18] = [
    "built", "checked", "config-patch", "containerized", "created", "deleted", "destroyed",
    "pinned", "promoted", "reconciled", "removed", "renamed", "repaired", "returned to host mode",
    "started", "stopped", "switched", "tagged",
];

#[derive(Debug)]
pub(crate) enum ClaimLifecycleLockError {
    Busy { sOperation: &'static str, iHolderPid: u32 },
    Resource(ResourceAcquisitionError),
    Canonical(JournalResourceError),
}

struct ClaimLifecycleRoot<'a> {
    recordControl: &'a ConfiguredJournalRoot,
    recordControlIdentity: AcquisitionRootIdentity,
    recordDirectoryIdentity: AcquisitionRootIdentity,
    fileDirectory: File,
    pathDirectory: PathBuf,
}

fn fgenericFinishLifecycleIo<T>(
    resultProbe: Result<T, ResourceAcquisitionError>, mut errorClose: ResourceAcquisitionError,
) -> Result<T, ResourceAcquisitionError> {
    if errorClose.listIssues.is_empty() { return resultProbe; }
    match resultProbe {
        Ok(_) => Err(errorClose),
        Err(mut errorProbe) => {
            errorProbe.listIssues.append(&mut errorClose.listIssues);
            Err(errorProbe)
        }
    }
}

fn frecordInspectLifecycleDirectory(
    fileDirectory: &File, pathDirectory: &Path, bRequirePrivate: bool,
) -> Result<AcquisitionRootIdentity, ResourceAcquisitionError> {
    let recordMetadata = fileDirectory.metadata().map_err(|errorIo|
        ResourceAcquisitionError::ferrorKeepIo(
            ResourceAcquisitionStage::InspectFile, pathDirectory, errorIo))?;
    let iMode = recordMetadata.mode() & 0o7777;
    if !recordMetadata.is_dir() || iMode & 0o7022 != 0 || (bRequirePrivate && iMode != 0o700) {
        return Err(ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::RootChanged));
    }
    Ok(frecordReadRootIdentity(&recordMetadata))
}

fn ftOpenLifecycleDirectory(
    recordControl: &ConfiguredJournalRoot, pathDirectory: &Path,
) -> Result<(File, AcquisitionRootIdentity, AcquisitionRootIdentity), ResourceAcquisitionError> {
    let pathControl = recordControl.fpathBorrowRoot();
    let (fileControl, _) = ftOpenSelectedDirectory(recordControl)?;
    let resultDirectory = frecordInspectLifecycleDirectory(&fileControl, pathControl, false)
        .and_then(|recordControlIdentity| {
            let recordLeaf = JournalDiskLeaf::frecordCreate(S_LIFECYCLE_DIRECTORY.into())
                .expect("fixed lifecycle directory leaf");
            diskSystem::ffileOpenAt(fileControl.as_raw_fd(), recordLeaf.fsBorrowNativeName(),
                libc::O_RDONLY | libc::O_DIRECTORY | libc::O_CLOEXEC | libc::O_NOFOLLOW)
                .map(|fileDirectory| (fileDirectory, recordControlIdentity))
                .map_err(|errorIo| ResourceAcquisitionError::ferrorKeepIo(
                    ResourceAcquisitionStage::OpenDirectory, pathDirectory, errorIo))
        });
    let mut errorClose = ResourceAcquisitionError::ferrorCreate();
    errorClose.fnCloseFile(fileControl, ResourceAcquisitionStage::CloseDirectory, pathControl);
    let (fileDirectory, recordControlIdentity) = match resultDirectory {
        Ok(tDirectory) if errorClose.listIssues.is_empty() => tDirectory,
        Ok((fileDirectory, _)) => {
            errorClose.fnCloseFile(fileDirectory, ResourceAcquisitionStage::CloseDirectory, pathDirectory);
            return Err(errorClose);
        }
        Err(errorOpen) => return fgenericFinishLifecycleIo(Err(errorOpen), errorClose),
    };
    let resultIdentity = frecordInspectLifecycleDirectory(&fileDirectory, pathDirectory, true)
        .and_then(|recordDirectoryIdentity| {
            if recordDirectoryIdentity.iUser != recordControlIdentity.iUser
                || recordDirectoryIdentity.iDevice != recordControlIdentity.iDevice
                || recordDirectoryIdentity == recordControlIdentity {
                return Err(ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::RootChanged));
            }
            Ok(recordDirectoryIdentity)
        });
    match resultIdentity {
        Ok(recordDirectoryIdentity) => Ok((fileDirectory, recordControlIdentity, recordDirectoryIdentity)),
        Err(mut errorInspect) => {
            errorInspect.fnCloseFile(fileDirectory, ResourceAcquisitionStage::CloseDirectory, pathDirectory);
            Err(errorInspect)
        }
    }
}

impl ClaimLifecycleRoot<'_> {
    fn fnVerifyNamedDirectory(&self) -> Result<(), ResourceAcquisitionError> {
        let (fileObserved, recordControlIdentity, recordDirectoryIdentity) =
            ftOpenLifecycleDirectory(self.recordControl, &self.pathDirectory)?;
        let resultDirectory = if recordControlIdentity != self.recordControlIdentity
            || recordDirectoryIdentity != self.recordDirectoryIdentity {
            Err(ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::RootChanged))
        } else { Ok(()) };
        let mut errorClose = ResourceAcquisitionError::ferrorCreate();
        errorClose.fnCloseFile(fileObserved, ResourceAcquisitionStage::CloseDirectory, &self.pathDirectory);
        fgenericFinishLifecycleIo(resultDirectory, errorClose)
    }

    fn ffileOpenNamedLeaf(&self, recordLeaf: &JournalDiskLeaf, iAccess: i32) -> io::Result<File> {
        diskSystem::ffileOpenAt(self.fileDirectory.as_raw_fd(), recordLeaf.fsBorrowNativeName(),
            iAccess | libc::O_CLOEXEC | libc::O_NOFOLLOW | libc::O_NONBLOCK)
    }

    fn ffileOpenOrCreateLock(
        &self, recordLeaf: &JournalDiskLeaf, pathLock: &Path,
    ) -> Result<File, ResourceAcquisitionError> {
        let ferrorOpen = |errorIo| ResourceAcquisitionError::ferrorKeepIo(
            ResourceAcquisitionStage::OpenResourceLock, pathLock, errorIo);
        match self.ffileOpenNamedLeaf(recordLeaf, libc::O_RDWR) {
            Err(errorIo) if errorIo.kind() == io::ErrorKind::NotFound => {
                self.fnVerifyNamedDirectory()?;
                match ffileCreateExclusiveLeaf(&self.fileDirectory, recordLeaf) {
                    Err(errorIo) if errorIo.kind() == io::ErrorKind::AlreadyExists =>
                        self.ffileOpenNamedLeaf(recordLeaf, libc::O_RDWR).map_err(ferrorOpen),
                    resultCreate => resultCreate.map_err(|errorIo| ResourceAcquisitionError::ferrorKeepIo(
                        ResourceAcquisitionStage::CreateResourceLock, pathLock, errorIo)),
                }
            }
            resultOpen => resultOpen.map_err(ferrorOpen),
        }
    }

    fn frecordInspectLifecycleLock(
        &self, fileLock: &File, pathLock: &Path,
    ) -> Result<Metadata, ResourceAcquisitionError> {
        let recordMetadata = fileLock.metadata().map_err(|errorIo| ResourceAcquisitionError::ferrorKeepIo(
            ResourceAcquisitionStage::InspectFile, pathLock, errorIo))?;
        if !recordMetadata.is_file() || recordMetadata.nlink() != 1
            || recordMetadata.uid() != self.recordDirectoryIdentity.iUser
            || recordMetadata.dev() != self.recordDirectoryIdentity.iDevice
            || recordMetadata.mode() & 0o7777 != 0o600 {
            return Err(ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::NamedFileChanged));
        }
        Ok(recordMetadata)
    }

    fn fgenericObserveVerifiedLockName<T>(
        &self, fileLock: &File, recordLeaf: &JournalDiskLeaf, pathLock: &Path,
        fgenericObserve: impl Fn(&mut File) -> T,
    ) -> Result<T, ResourceAcquisitionError> {
        self.fnVerifyNamedDirectory()?;
        let mut fileObserved = self.ffileOpenNamedLeaf(recordLeaf, libc::O_RDONLY).map_err(|errorIo|
            ResourceAcquisitionError::ferrorKeepIo(ResourceAcquisitionStage::OpenResourceLock, pathLock, errorIo))?;
        let resultObserve = (|| {
            let recordHeld = self.frecordInspectLifecycleLock(fileLock, pathLock)?;
            let recordNamed = self.frecordInspectLifecycleLock(&fileObserved, pathLock)?;
            if frecordReadRootIdentity(&recordHeld) != frecordReadRootIdentity(&recordNamed) {
                return Err(ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::NamedFileChanged));
            }
            Ok(fgenericObserve(&mut fileObserved))
        })();
        let mut errorClose = ResourceAcquisitionError::ferrorCreate();
        errorClose.fnCloseFile(fileObserved, ResourceAcquisitionStage::CloseResourceLock, pathLock);
        fgenericFinishLifecycleIo(resultObserve, errorClose)
    }

    fn fnWriteCheckedLock(
        &self, mut fileLock: &File, recordLeaf: &JournalDiskLeaf, pathLock: &Path, sName: &str,
    ) -> Result<(), ResourceAcquisitionError> {
        let sStartedIso = crate::ownedChild::foptionalsReadCurrentClaimIso().ok_or_else(||
            ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::ClaimClockOutOfRange))?;
        let baPayload = fbaEncodeHolder(std::process::id(), "checked", sName, &sStartedIso);
        self.fgenericObserveVerifiedLockName(fileLock, recordLeaf, pathLock, |_| ())?;
        fileLock.seek(SeekFrom::Start(0)).and_then(|_| fileLock.set_len(0))
            .and_then(|()| fileLock.write_all(&baPayload)).map_err(|errorIo|
            ResourceAcquisitionError::ferrorKeepIo(ResourceAcquisitionStage::WriteHolder, pathLock, errorIo))?;
        fileLock.flush().map_err(|errorIo| ResourceAcquisitionError::ferrorKeepIo(
            ResourceAcquisitionStage::FlushHolder, pathLock, errorIo))?;
        self.fgenericObserveVerifiedLockName(fileLock, recordLeaf, pathLock, |_| ())
    }

    fn foptionaltProbeLock(
        &self, fileLock: File, recordLeaf: &JournalDiskLeaf, pathLock: &Path, sName: &str,
    ) -> Result<Option<(&'static str, u32)>, ResourceAcquisitionError> {
        let resultAcquire = self.frecordInspectLifecycleLock(&fileLock, pathLock)
            .map(|_| fnAcquireCanonicalLock(&fileLock));
        let mut errorClose = ResourceAcquisitionError::ferrorCreate();
        let resultProbe = match resultAcquire {
            Ok(Ok(())) => {
                let resultWrite = self.fnWriteCheckedLock(&fileLock, recordLeaf, pathLock, sName);
                errorClose.fnReleaseLock(fileLock, pathLock,
                    ResourceAcquisitionStage::UnlockResource, ResourceAcquisitionStage::CloseResourceLock);
                return fgenericFinishLifecycleIo(resultWrite.map(|()| None), errorClose);
            }
            Ok(Err(errorIo)) if errorIo.kind() == io::ErrorKind::WouldBlock =>
                self.fgenericObserveVerifiedLockName(&fileLock, recordLeaf, pathLock, ftObserveBusyHolder).map(Some),
            Ok(Err(errorIo)) => Err(ResourceAcquisitionError::ferrorKeepIo(
                ResourceAcquisitionStage::AcquireResourceLock, pathLock, errorIo)),
            Err(errorInspect) => Err(errorInspect),
        };
        errorClose.fnCloseFile(fileLock, ResourceAcquisitionStage::CloseResourceLock, pathLock);
        fgenericFinishLifecycleIo(resultProbe, errorClose)
    }
}

pub(crate) fn fbaEncodeHolder(iPid: u32, sOperation: &str, sName: &str, sStartedIso: &str) -> Vec<u8> {
    // Python writes json.dumps(..., indent=2), with no trailing newline.
    format!(r#"{{
  "iPid": {iPid},
  "sOperation": "{sOperation}",
  "sStartedIso": "{sStartedIso}",
  "sProjectName": "{sName}"
}}"#).into_bytes()
}

pub(crate) fn ftObserveBusyHolder(fileObserved: &mut File) -> (&'static str, u32) {
    let optionaljsonHolder = (|| {
        let recordBefore = fileObserved.metadata().ok()?;
        if recordBefore.len() > I_MAXIMUM_HOLDER_BYTES { return None; }
        let mut baHolder = Vec::new();
        (&mut *fileObserved).take(I_MAXIMUM_HOLDER_BYTES + 1).read_to_end(&mut baHolder).ok()?;
        let recordAfter = fileObserved.metadata().ok()?;
        if baHolder.len() as u64 != recordBefore.len()
            || !fbSameCapturedFile(&recordBefore, &recordAfter) { return None; }
        serde_json::from_slice::<serde_json::Value>(&baHolder).ok()
    })();
    let Some(jsonHolder) = optionaljsonHolder else { return ("changed", 0); };
    let sOperation = jsonHolder.get("sOperation").and_then(serde_json::Value::as_str);
    // A known operation can be shown safely. Arbitrary file text never becomes a diagnostic.
    let sKnownOperation = LIST_OPERATIONS.into_iter().find(|&sKnown| sOperation == Some(sKnown)).unwrap_or("changed");
    let iHolderPid = jsonHolder.get("iPid").and_then(serde_json::Value::as_u64)
        .and_then(|iPid| i32::try_from(iPid).ok()).unwrap_or_default() as u32;
    (sKnownOperation, iHolderPid)
}

/// Check and release only the lifecycle lock. The caller selects a private fixture root.
pub(crate) fn fnRefuseWhileClaimLifecycleLockHeld(
    recordControl: &ConfiguredJournalRoot, sResourceName: &ResourceName,
) -> Result<(), ClaimLifecycleLockError> {
    fnProbeClaimLifecycleLock(recordControl, sResourceName, None)
}

pub(crate) fn fnProbeBoundClaimLifecycleLock(
    recordControl: &ConfiguredJournalRoot, sResourceName: &ResourceName, tExpectedControl: (u64, u64),
) -> Result<(), ClaimLifecycleLockError> {
    fnProbeClaimLifecycleLock(recordControl, sResourceName, Some(tExpectedControl))
}

fn fnProbeClaimLifecycleLock(
    recordControl: &ConfiguredJournalRoot, sResourceName: &ResourceName, optionaltExpectedControl: Option<(u64, u64)>,
) -> Result<(), ClaimLifecycleLockError> {
    let sName = sResourceName.fsBorrowName();
    if !fbIsValidResourceName(sName) {
        return Err(ClaimLifecycleLockError::Resource(ResourceAcquisitionError::ferrorRefuse(
            ResourceAcquisitionRefusal::InvalidResource)));
    }
    let pathDirectory = recordControl.fpathBorrowRoot().join(S_LIFECYCLE_DIRECTORY);
    let recordLeaf = JournalDiskLeaf::frecordCreate(format!("{sName}.lock").into())
        .expect("validated project name and fixed suffix");
    let pathLock = pathDirectory.join(recordLeaf.fsBorrowName());
    let (fileDirectory, recordControlIdentity, recordDirectoryIdentity) =
        ftOpenLifecycleDirectory(recordControl, &pathDirectory).map_err(ClaimLifecycleLockError::Resource)?;
    if optionaltExpectedControl.is_some_and(|tExpected| tExpected != (recordControlIdentity.iDevice, recordControlIdentity.iInode)) {
        let mut errorChanged = ResourceAcquisitionError::ferrorRefuse(ResourceAcquisitionRefusal::RootChanged);
        errorChanged.fnCloseFile(fileDirectory, ResourceAcquisitionStage::CloseDirectory, &pathDirectory);
        return Err(ClaimLifecycleLockError::Resource(errorChanged));
    }
    let recordRoot = ClaimLifecycleRoot { recordControl, recordControlIdentity, recordDirectoryIdentity,
        fileDirectory, pathDirectory };
    let resultProbe = recordRoot.ffileOpenOrCreateLock(&recordLeaf, &pathLock)
        .and_then(|fileLock| recordRoot.foptionaltProbeLock(fileLock, &recordLeaf, &pathLock, sName));
    let mut errorClose = ResourceAcquisitionError::ferrorCreate();
    errorClose.fnCloseFile(recordRoot.fileDirectory, ResourceAcquisitionStage::CloseDirectory, &recordRoot.pathDirectory);
    match fgenericFinishLifecycleIo(resultProbe, errorClose).map_err(ClaimLifecycleLockError::Resource)? {
        Some((sOperation, iHolderPid)) => Err(ClaimLifecycleLockError::Busy { sOperation, iHolderPid }),
        None => Ok(()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::journalResourceLease::fixtures::JournalPythonControl;
    use crate::resourceAcquisition::fpathCreateFreshStartupFixture;
    use std::fs::{self, OpenOptions};
    use std::os::unix::fs::{symlink, DirBuilderExt, OpenOptionsExt, PermissionsExt};

    fn fnCreatePrivateLifecycleDirectory(pathDirectory: &Path) {
        fs::DirBuilder::new().mode(0o700).create(pathDirectory).unwrap();
    }

    fn frecordConfigureControl(pathControl: &Path) -> ConfiguredJournalRoot {
        ConfiguredJournalRoot::frecordCreate("fixture-control".into(), pathControl.to_owned()).unwrap()
    }

    fn ffileCreateFixtureLock(pathLock: &Path, baPayload: &[u8]) -> File {
        let mut fileLock = OpenOptions::new().read(true).write(true).create_new(true)
            .mode(0o600).open(pathLock).unwrap();
        fileLock.write_all(baPayload).unwrap();
        fileLock
    }

    #[test]
    fn fnRefuseAnUnboundControlDirectoryBeforeCreatingAClaimMarker() {
        let pathOriginal = fpathCreateFreshStartupFixture();
        let pathReplacement = fpathCreateFreshStartupFixture();
        let pathDirectory = pathReplacement.join(S_LIFECYCLE_DIRECTORY);
        fnCreatePrivateLifecycleDirectory(&pathDirectory);
        let recordOriginal = fs::metadata(&pathOriginal).unwrap();
        let tExpected = (recordOriginal.dev(), recordOriginal.ino());
        let sName = ResourceName::fsCreate("fixture-owner".into());
        let recordControl = frecordConfigureControl(&pathReplacement);
        assert!(matches!(fnProbeBoundClaimLifecycleLock(&recordControl, &sName, tExpected),
            Err(ClaimLifecycleLockError::Resource(errorRoot))
                if errorRoot.optionalerrorRefusal == Some(ResourceAcquisitionRefusal::RootChanged)));
        assert!(!pathDirectory.join("fixture-owner.lock").exists());
        fs::remove_dir_all(pathOriginal).unwrap();
        fs::remove_dir_all(pathReplacement).unwrap();
    }

    #[test]
    fn fnKeepPythonLifecycleHolderIntactAndWriteCheckedPayloadAfterRelease() {
        let pathControl = fpathCreateFreshStartupFixture();
        let pathDirectory = pathControl.join(S_LIFECYCLE_DIRECTORY);
        fnCreatePrivateLifecycleDirectory(&pathDirectory);
        let recordControl = frecordConfigureControl(&pathControl);
        let sName = ResourceName::fsCreate("fixture-owner".into());
        let pathCanonical = pathControl.join("locks/fixture-owner.lock");
        let fileCanonical = ffileCreateFixtureLock(&pathCanonical, b"separate canonical lock");
        fnAcquireCanonicalLock(&fileCanonical).unwrap();
        let pathLock = pathDirectory.join("fixture-owner.lock");
        let recordPython = JournalPythonControl::frecordStart(&pathControl, "hold-lifecycle");
        let iPythonPid = recordPython.jsonObserved["iChildPid"].as_u64().unwrap() as u32;
        let baBusyHolder = fs::read(&pathLock).unwrap();
        let iOriginalInode = fs::metadata(&pathLock).unwrap().ino();
        assert!(matches!(fnRefuseWhileClaimLifecycleLockHeld(&recordControl, &sName),
            Err(ClaimLifecycleLockError::Busy { sOperation: "started", iHolderPid }) if iHolderPid == iPythonPid));
        assert_eq!(fs::read(&pathLock).unwrap(), baBusyHolder);
        assert_eq!(fs::metadata(&pathLock).unwrap().ino(), iOriginalInode);
        // The same other-process holder must still exclude a wholly new description.
        let fileContender = File::open(&pathLock).unwrap();
        assert_eq!(fnAcquireCanonicalLock(&fileContender).unwrap_err().kind(), io::ErrorKind::WouldBlock);
        recordPython.fnFinish();

        fnRefuseWhileClaimLifecycleLockHeld(&recordControl, &sName).unwrap();
        let sNative = fs::read_to_string(&pathLock).unwrap();
        let jsonNative: serde_json::Value = serde_json::from_str(&sNative).unwrap();
        assert_eq!(jsonNative["iPid"], u64::from(std::process::id()));
        assert_eq!(jsonNative["sProjectName"], "fixture-owner");
        assert_eq!(jsonNative["sOperation"], "checked");
        let sNativeClock = jsonNative["sStartedIso"].as_str().unwrap();
        let recordPython = JournalPythonControl::frecordStart(&pathControl, "check-lifecycle");
        let iPythonPid = recordPython.jsonObserved["iChildPid"].as_u64().unwrap();
        let sPythonClock = recordPython.jsonObserved["sStartedIso"].as_str().unwrap();
        let sPython = fs::read_to_string(&pathLock).unwrap();
        let sExpected = sPython.replace(&format!(r#""iPid": {iPythonPid},"#),
            &format!(r#""iPid": {},"#, std::process::id()))
            .replace(&format!(r#""sStartedIso": "{sPythonClock}""#),
                &format!(r#""sStartedIso": "{sNativeClock}""#));
        assert_eq!(sNative, sExpected);
        recordPython.fnFinish();
        assert_eq!(fs::metadata(&pathLock).unwrap().ino(), iOriginalInode);
        assert_eq!(fs::read(&pathCanonical).unwrap(), b"separate canonical lock");
        fileCanonical.unlock().unwrap();
        fs::remove_dir_all(pathControl).unwrap();
    }

    #[test]
    fn fnCreateOnlyTheNamedLifecycleLeafWithExactCheckedFields() {
        let pathControl = fpathCreateFreshStartupFixture();
        let pathDirectory = pathControl.join(S_LIFECYCLE_DIRECTORY);
        fnCreatePrivateLifecycleDirectory(&pathDirectory);
        let recordControl = frecordConfigureControl(&pathControl);
        let pathLock = pathDirectory.join("Fixture Name.lock");
        assert!(!pathLock.exists());
        fnRefuseWhileClaimLifecycleLockHeld(&recordControl,
            &ResourceName::fsCreate("Fixture Name".into())).unwrap();
        let recordMetadata = fs::metadata(&pathLock).unwrap();
        assert_eq!(recordMetadata.mode() & 0o7777, 0o600);
        assert_eq!(recordMetadata.nlink(), 1);
        let sChecked = fs::read_to_string(&pathLock).unwrap();
        let jsonChecked: serde_json::Value = serde_json::from_str(&sChecked).unwrap();
        let sStartedIso = jsonChecked["sStartedIso"].as_str().unwrap();
        assert!(sStartedIso.ends_with("+00:00"));
        assert_eq!(sChecked, format!(
            "{{\n  \"iPid\": {},\n  \"sOperation\": \"checked\",\n  \"sStartedIso\": \"{sStartedIso}\",\n  \"sProjectName\": \"Fixture Name\"\n}}",
            std::process::id()));
        assert_eq!(fs::read_dir(pathDirectory).unwrap().count(), 1);
        assert_eq!(fs::read_dir(pathControl.join("locks")).unwrap().count(), 0);
        fs::remove_dir_all(pathControl).unwrap();
    }

    #[test]
    fn fnRefuseInvalidNamesAndUnsafeLifecyclePaths() {
        let pathControl = fpathCreateFreshStartupFixture();
        let pathDirectory = pathControl.join(S_LIFECYCLE_DIRECTORY);
        let recordControl = frecordConfigureControl(&pathControl);
        let sName = ResourceName::fsCreate("fixture-owner".into());
        assert!(fnRefuseWhileClaimLifecycleLockHeld(&recordControl, &sName).is_err());
        assert!(!pathDirectory.exists());
        let pathCanonical = pathControl.join("locks/fixture-owner.lock");
        let fileCanonical = ffileCreateFixtureLock(&pathCanonical, b"canonical data");
        fs::set_permissions(pathControl.join("locks"), fs::Permissions::from_mode(0o700)).unwrap();
        symlink(pathControl.join("locks"), &pathDirectory).unwrap();
        assert!(fnRefuseWhileClaimLifecycleLockHeld(&recordControl, &sName).is_err());
        fs::remove_file(&pathDirectory).unwrap();
        fnCreatePrivateLifecycleDirectory(&pathDirectory);
        fs::set_permissions(&pathDirectory, fs::Permissions::from_mode(0o755)).unwrap();
        assert!(fnRefuseWhileClaimLifecycleLockHeld(&recordControl, &sName).is_err());
        fs::set_permissions(&pathDirectory, fs::Permissions::from_mode(0o700)).unwrap();

        let pathLock = pathDirectory.join("fixture-owner.lock");
        let pathAlias = pathControl.join("selected-alias");
        symlink(&pathControl, &pathAlias).unwrap();
        assert!(fnRefuseWhileClaimLifecycleLockHeld(&frecordConfigureControl(&pathAlias), &sName).is_err());
        for sInvalid in ["../locks/fixture-owner", "fixture/owner", "", ".hidden", "name\0tail"] {
            assert!(matches!(fnRefuseWhileClaimLifecycleLockHeld(
                &recordControl, &ResourceName::fsCreate(sInvalid.into())),
                Err(ClaimLifecycleLockError::Resource(errorProbe))
                    if errorProbe.optionalerrorRefusal == Some(ResourceAcquisitionRefusal::InvalidResource)));
        }
        assert!(!pathLock.exists());
        symlink(&pathCanonical, &pathLock).unwrap();
        assert!(fnRefuseWhileClaimLifecycleLockHeld(&recordControl, &sName).is_err());
        fs::remove_file(&pathLock).unwrap();
        fs::hard_link(&pathCanonical, &pathLock).unwrap();
        assert!(fnRefuseWhileClaimLifecycleLockHeld(&recordControl, &sName).is_err());
        fs::remove_file(&pathLock).unwrap();
        fs::create_dir(&pathLock).unwrap();
        assert!(fnRefuseWhileClaimLifecycleLockHeld(&recordControl, &sName).is_err());
        fs::remove_dir(&pathLock).unwrap();
        assert_eq!(fs::read(&pathCanonical).unwrap(), b"canonical data");
        drop(fileCanonical);
        fs::remove_dir_all(pathControl).unwrap();
    }

    #[test]
    fn fnKeepCleanupFailureAlongsideTheLifecycleVerdict() {
        let pathLock = Path::new("fixture-owner.lock");
        for bWriteFailed in [false, true] {
            let resultWrite = if bWriteFailed {
                Err(ResourceAcquisitionError::ferrorKeepIo(ResourceAcquisitionStage::WriteHolder,
                    pathLock, io::Error::other("fixture write failure")))
            } else { Ok(()) };
            let errorRelease = ResourceAcquisitionError::ferrorKeepIo(ResourceAcquisitionStage::UnlockResource,
                pathLock, io::Error::other("fixture unlock failure"));
            let errorProbe = fgenericFinishLifecycleIo(resultWrite, errorRelease).unwrap_err();
            assert!(errorProbe.fbHasCloseUncertainty());
            assert_eq!(errorProbe.listIssues.len(), if bWriteFailed { 2 } else { 1 });
            if bWriteFailed {
                assert_eq!(errorProbe.listIssues[0].recordStage, ResourceAcquisitionStage::WriteHolder);
            }
            assert_eq!(errorProbe.listIssues.last().unwrap().recordStage, ResourceAcquisitionStage::UnlockResource);
        }
    }

    #[test]
    fn fnReleaseLifecycleLockEvenWhileADuplicateDescriptorSurvives() {
        let pathControl = fpathCreateFreshStartupFixture();
        let pathDirectory = pathControl.join(S_LIFECYCLE_DIRECTORY);
        fnCreatePrivateLifecycleDirectory(&pathDirectory);
        let recordControl = frecordConfigureControl(&pathControl);
        let (fileDirectory, recordControlIdentity, recordDirectoryIdentity) =
            ftOpenLifecycleDirectory(&recordControl, &pathDirectory).unwrap();
        let recordRoot = ClaimLifecycleRoot { recordControl: &recordControl, recordControlIdentity,
            recordDirectoryIdentity, fileDirectory, pathDirectory };
        let recordLeaf = JournalDiskLeaf::frecordCreate("fixture-owner.lock".into()).unwrap();
        let pathLock = recordRoot.pathDirectory.join(recordLeaf.fsBorrowName());
        let fileRival = ffileCreateFixtureLock(&pathLock, b"original");
        for bReplaced in [false, true] {
            let fileHeld = recordRoot.ffileOpenNamedLeaf(&recordLeaf, libc::O_RDWR).unwrap();
            let fileDuplicate = fileHeld.try_clone().unwrap();
            if bReplaced {
                fs::rename(&pathLock, pathControl.join("moved.lock")).unwrap();
                drop(ffileCreateFixtureLock(&pathLock, b"new"));
            }
            let resultProbe = recordRoot.foptionaltProbeLock(fileHeld, &recordLeaf, &pathLock, "fixture-owner");
            if bReplaced {
                assert_eq!(resultProbe.unwrap_err().optionalerrorRefusal, Some(ResourceAcquisitionRefusal::NamedFileChanged));
            } else {
                assert_eq!(resultProbe.unwrap(), None);
            }
            fnAcquireCanonicalLock(&fileRival).unwrap();
            fileRival.unlock().unwrap();
            diskSystem::fnCloseFile(fileDuplicate).unwrap();
        }
        fs::remove_dir_all(pathControl).unwrap();
    }

    #[test]
    fn fnWithholdCheckedWriteWhenTheOpenedLeafWasReplaced() {
        let pathControl = fpathCreateFreshStartupFixture();
        let pathDirectory = pathControl.join(S_LIFECYCLE_DIRECTORY);
        fnCreatePrivateLifecycleDirectory(&pathDirectory);
        let recordControl = frecordConfigureControl(&pathControl);
        let (fileDirectory, recordControlIdentity, recordDirectoryIdentity) =
            ftOpenLifecycleDirectory(&recordControl, &pathDirectory).unwrap();
        let recordRoot = ClaimLifecycleRoot { recordControl: &recordControl, recordControlIdentity,
            recordDirectoryIdentity, fileDirectory, pathDirectory };
        let recordLeaf = JournalDiskLeaf::frecordCreate("fixture-owner.lock".into()).unwrap();
        let pathLock = recordRoot.pathDirectory.join(recordLeaf.fsBorrowName());
        let pathMoved = recordRoot.pathDirectory.join("moved.lock");
        let fileOriginal = ffileCreateFixtureLock(&pathLock, b"old");
        fs::rename(&pathLock, &pathMoved).unwrap();
        let fileReplacement = ffileCreateFixtureLock(&pathLock, b"new");
        let errorProbe = recordRoot.foptionaltProbeLock(fileOriginal, &recordLeaf, &pathLock, "fixture-owner").unwrap_err();
        assert_eq!(errorProbe.optionalerrorRefusal, Some(ResourceAcquisitionRefusal::NamedFileChanged));
        assert_eq!(fs::read(pathMoved).unwrap(), b"old");
        assert_eq!(fs::read(&pathLock).unwrap(), b"new");
        let pathMovedDirectory = pathControl.join("held-lifecycle");
        fs::rename(&recordRoot.pathDirectory, &pathMovedDirectory).unwrap();
        fnCreatePrivateLifecycleDirectory(&recordRoot.pathDirectory);
        let fileNewest = ffileCreateFixtureLock(&pathLock, b"new directory");
        let errorProbe = recordRoot.foptionaltProbeLock(fileReplacement, &recordLeaf, &pathLock, "fixture-owner").unwrap_err();
        assert_eq!(errorProbe.optionalerrorRefusal, Some(ResourceAcquisitionRefusal::RootChanged));
        assert_eq!(fs::read(pathMovedDirectory.join(recordLeaf.fsBorrowName())).unwrap(), b"new");
        assert_eq!(fs::read(&pathLock).unwrap(), b"new directory");
        drop(fileNewest);
        fs::remove_dir_all(pathControl).unwrap();
    }

    #[test]
    fn fnKeepBusyRefusalsBoundedAndSanitizeUnknownHolderText() {
        let pathControl = fpathCreateFreshStartupFixture();
        let pathDirectory = pathControl.join(S_LIFECYCLE_DIRECTORY);
        fnCreatePrivateLifecycleDirectory(&pathDirectory);
        let recordControl = frecordConfigureControl(&pathControl);
        let pathLock = pathDirectory.join("fixture-owner.lock");
        let sName = ResourceName::fsCreate("fixture-owner".into());
        let mut fileHolder = ffileCreateFixtureLock(&pathLock, b"");
        fnAcquireCanonicalLock(&fileHolder).unwrap();
        let baDestroyed = br#"{"iPid": 47, "sOperation": "destroyed", "sStartedIso": "2026-01-01T00:00:00+00:00", "sProjectName": "fixture-owner"}"#;
        let mut baAtLimit = baDestroyed.to_vec();
        baAtLimit.resize(4096, b' ');
        let mut baOversized = baAtLimit.clone();
        baOversized.push(b' ');
        for (baHolder, sExpectedOperation, iExpectedPid) in [
            (baDestroyed.as_slice(), "destroyed", 47),
            (baAtLimit.as_slice(), "destroyed", 47),
            (baOversized.as_slice(), "changed", 0),
            (br#"{"iPid": 45, "sOperation": "untrusted-payload-marker"}"#.as_slice(), "changed", 45),
            (br#"{"iPid": -1, "sOperation": "untrusted-payload-marker"}"#.as_slice(), "changed", 0),
            (b"partial{".as_slice(), "changed", 0),
        ] {
            fileHolder.set_len(0).unwrap();
            fileHolder.seek(SeekFrom::Start(0)).unwrap();
            fileHolder.write_all(baHolder).unwrap();
            let errorBusy = fnRefuseWhileClaimLifecycleLockHeld(&recordControl, &sName).unwrap_err();
            assert!(matches!(errorBusy, ClaimLifecycleLockError::Busy { sOperation, iHolderPid }
                if sOperation == sExpectedOperation && iHolderPid == iExpectedPid));
            assert!(!format!("{errorBusy:?}").contains("untrusted-payload-marker"));
            assert_eq!(fs::read(&pathLock).unwrap(), baHolder);
        }
        fileHolder.unlock().unwrap();
        drop(fileHolder);
        fs::remove_file(&pathLock).unwrap();
        let filePublic = ffileCreateFixtureLock(&pathLock, b"wrong permissions");
        fs::set_permissions(&pathLock, fs::Permissions::from_mode(0o644)).unwrap();
        assert!(fnRefuseWhileClaimLifecycleLockHeld(&recordControl, &sName).is_err());
        assert_eq!(fs::read(&pathLock).unwrap(), b"wrong permissions");
        drop(filePublic);
        fs::remove_dir_all(pathControl).unwrap();
    }
}
