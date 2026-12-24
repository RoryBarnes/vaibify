//! Confined-root read capture. Callers still own resource admission and locking.
#![deny(unsafe_code)]

use std::ffi::{CString, OsString};
use std::fmt;
use std::fs::File;
use std::io::{self, Read};
use std::os::fd::AsRawFd;
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::MetadataExt;
use std::path::{Component, Path, PathBuf};

use crate::journalJsonNumber::JournalIntegerDigitPolicy;
use crate::journalReadBoundary::{CapturedJournalBytes, I_MAXIMUM_JOURNAL_READ_BYTES};
use crate::journalSnapshotClassification::{
    frecordClassifyCapturedJournal, ClassifiedJournalCapture, JournalJsonDiagnosticProfile,
};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum JournalDiskPathInputError {
    RootNotAbsolute,
    RootContainsNul,
    RootContainsTraversal,
    RootNotNormalized,
    LeafEmpty,
    LeafContainsNul,
    LeafNotSingleName,
}

impl fmt::Display for JournalDiskPathInputError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(formatter, "journal disk input refused: {self:?}")
    }
}

impl std::error::Error for JournalDiskPathInputError {}

/// Resolver-selected text only. Construction neither opens nor admits a resource.
pub struct ConfiguredJournalRoot {
    sResourceId: String,
    pathRoot: PathBuf,
    listRootNames: Vec<CString>,
}

impl ConfiguredJournalRoot {
    pub fn frecordCreate(
        sResourceId: String, pathRoot: PathBuf,
    ) -> Result<Self, JournalDiskPathInputError> {
        if !pathRoot.is_absolute() {
            return Err(JournalDiskPathInputError::RootNotAbsolute);
        }
        let baRoot = pathRoot.as_os_str().as_bytes();
        if baRoot.contains(&0) {
            return Err(JournalDiskPathInputError::RootContainsNul);
        }
        if baRoot.split(|&iByte| iByte == b'/').any(|baPart| baPart == b"." || baPart == b"..") {
            return Err(JournalDiskPathInputError::RootContainsTraversal);
        }
        if baRoot.windows(2).any(|baPair| baPair == b"//")
            || (baRoot.len() > 1 && baRoot.last() == Some(&b'/'))
        {
            return Err(JournalDiskPathInputError::RootNotNormalized);
        }
        let mut listRootNames = vec![CString::new(vec![b'/'])
            .map_err(|_| JournalDiskPathInputError::RootContainsNul)?];
        for recordComponent in pathRoot.components() {
            if let Component::Normal(sName) = recordComponent {
                listRootNames.push(CString::new(sName.as_bytes())
                    .map_err(|_| JournalDiskPathInputError::RootContainsNul)?);
            }
        }
        Ok(Self { sResourceId, pathRoot, listRootNames })
    }

    pub(crate) fn fpathBorrowRoot(&self) -> &Path { &self.pathRoot }

    pub(crate) fn fsBorrowResourceId(&self) -> &str { &self.sResourceId }
}

/// One filesystem-byte leaf, already derived by the caller's journal-name resolver.
pub struct JournalDiskLeaf {
    sName: OsString,
    sNativeName: CString,
}

impl JournalDiskLeaf {
    pub fn frecordCreate(sName: OsString) -> Result<Self, JournalDiskPathInputError> {
        let baName = sName.as_os_str().as_bytes();
        if baName.is_empty() {
            return Err(JournalDiskPathInputError::LeafEmpty);
        }
        if baName.contains(&0) {
            return Err(JournalDiskPathInputError::LeafContainsNul);
        }
        if baName.contains(&b'/') || baName == b"." || baName == b".." {
            return Err(JournalDiskPathInputError::LeafNotSingleName);
        }
        let sNativeName = CString::new(baName)
            .map_err(|_| JournalDiskPathInputError::LeafContainsNul)?;
        Ok(Self { sName, sNativeName })
    }

    pub(crate) fn fsBorrowName(&self) -> &std::ffi::OsStr { &self.sName }

    pub(crate) fn fsBorrowNativeName(&self) -> &CString { &self.sNativeName }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum JournalDiskReadStage {
    OpenRoot,
    InspectRoot,
    CloseRoot,
    OpenLeaf,
    InspectLeaf,
    ReadLeaf,
    CloseLeaf,
}

/// Native errno and original operand bytes; this is not a CPython OSError renderer.
#[derive(Debug)]
pub struct JournalDiskIoIssue {
    pub recordStage: JournalDiskReadStage,
    pub pathOperand: PathBuf,
    pub errorIo: io::Error,
    pub optionaliUncertainDescriptor: Option<i32>,
}

#[derive(Debug)]
pub struct JournalDiskReadFailure {
    listIssues: Vec<JournalDiskIoIssue>,
    baObservedReadPrefix: Vec<u8>,
}

impl JournalDiskReadFailure {
    pub fn flistBorrowIssues(&self) -> &[JournalDiskIoIssue] {
        &self.listIssues
    }

    pub fn foptionalerrorBorrowPrimary(&self) -> Option<&JournalDiskIoIssue> {
        self.listIssues.last()
    }

    /// A partial failed read is evidence, never a complete snapshot or its digest.
    pub fn fbaBorrowObservedReadPrefix(&self) -> &[u8] {
        &self.baObservedReadPrefix
    }

    pub(crate) fn fnAppendRootFailure(&mut self, mut errorRoot: Self) {
        self.listIssues.append(&mut errorRoot.listIssues);
    }

    fn fbIsOnlyOpenNotFound(&self) -> bool {
        self.listIssues.len() == 1 && self.listIssues.first().is_some_and(|errorIssue| {
            matches!(errorIssue.recordStage, JournalDiskReadStage::OpenRoot | JournalDiskReadStage::OpenLeaf)
                && errorIssue.errorIo.kind() == io::ErrorKind::NotFound
        })
    }
}

impl fmt::Display for JournalDiskReadFailure {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self.listIssues.last() {
            Some(errorIssue) => write!(formatter, "journal disk {:?} failed: {}",
                errorIssue.recordStage, errorIssue.errorIo),
            None => write!(formatter, "journal disk read failed without an OS issue"),
        }
    }
}

impl ::std::error::Error for JournalDiskReadFailure {
    fn source(&self) -> Option<&(dyn std::error::Error + 'static)> {
        self.listIssues.last().map(|errorIssue| &errorIssue.errorIo as &(dyn std::error::Error + 'static))
    }
}

#[derive(Debug)]
pub struct JournalDiskSourceIdentity {
    pub sResourceId: String,
    pub pathRoot: PathBuf,
    pub sLeaf: OsString,
    pub iRootDevice: u64,
    pub iRootInode: u64,
    pub iFileDevice: u64,
    pub iFileInode: u64,
    pub iFileLinks: u64,
    pub iFileMode: u32,
    pub iReportedBytes: u64,
}

/// UnsupportedKind has no Python snapshot result: nonregular parity is unestablished.
pub enum JournalDiskCapture {
    Absent,
    Unreadable(JournalDiskReadFailure),
    UnsupportedKind(JournalDiskSourceIdentity),
    Oversized {
        recordSource: JournalDiskSourceIdentity,
        optionaliCapturedPrefixBytes: Option<usize>,
    },
    Captured {
        recordSource: JournalDiskSourceIdentity,
        recordBytes: CapturedJournalBytes,
    },
}

pub enum JournalDiskSnapshot {
    Unclassified(JournalDiskCapture),
    Classified {
        recordSource: JournalDiskSourceIdentity,
        recordCapture: ClassifiedJournalCapture,
    },
}

fn fnRecordIoIssue(
    listIssues: &mut Vec<JournalDiskIoIssue>, recordStage: JournalDiskReadStage,
    pathOperand: &Path, errorIo: io::Error, optionaliUncertainDescriptor: Option<i32>,
) {
    listIssues.push(JournalDiskIoIssue {
        recordStage, pathOperand: pathOperand.to_path_buf(), errorIo, optionaliUncertainDescriptor,
    });
}

fn fnCloseOwnedFile(
    fileOwned: File, recordStage: JournalDiskReadStage,
    pathOperand: &Path, listIssues: &mut Vec<JournalDiskIoIssue>,
) {
    if let Err((errorIo, iDescriptor)) = operatingSystem::fnCloseFile(fileOwned) {
        fnRecordIoIssue(listIssues, recordStage, pathOperand, errorIo, Some(iDescriptor));
    }
}

fn ferrorKeepReadFailure(listIssues: Vec<JournalDiskIoIssue>) -> JournalDiskReadFailure {
    JournalDiskReadFailure { listIssues, baObservedReadPrefix: Vec::new() }
}

#[cfg(test)]
pub(crate) fn ferrorSimulateRootFailure(bCloseFailed: bool) -> JournalDiskReadFailure {
    let pathRoot = Path::new("fixture-root");
    let mut listIssues = Vec::new();
    fnRecordIoIssue(&mut listIssues, JournalDiskReadStage::OpenRoot, pathRoot,
        io::Error::from_raw_os_error(libc::ENOENT), None);
    if bCloseFailed {
        fnRecordIoIssue(&mut listIssues, JournalDiskReadStage::CloseRoot, pathRoot,
            io::Error::from_raw_os_error(libc::EIO), Some(77));
    }
    ferrorKeepReadFailure(listIssues)
}

pub(crate) fn ftOpenFreshRoot(
    recordRoot: &ConfiguredJournalRoot, pathOperand: &Path,
) -> Result<(File, u64, u64), JournalDiskReadFailure> {
    let iFlags = libc::O_RDONLY | libc::O_DIRECTORY | libc::O_NOFOLLOW | libc::O_CLOEXEC;
    let mut listIssues = Vec::new();
    let mut fileRoot = operatingSystem::ffileOpenAt(
        libc::AT_FDCWD, &recordRoot.listRootNames[0], iFlags,
    ).map_err(|errorIo| {
        fnRecordIoIssue(&mut listIssues, JournalDiskReadStage::OpenRoot, pathOperand, errorIo, None);
        ferrorKeepReadFailure(std::mem::take(&mut listIssues))
    })?;
    for sName in recordRoot.listRootNames.iter().skip(1) {
        match operatingSystem::ffileOpenAt(fileRoot.as_raw_fd(), sName, iFlags) {
            Ok(fileNext) => {
                fnCloseOwnedFile(fileRoot, JournalDiskReadStage::CloseRoot, pathOperand, &mut listIssues);
                if !listIssues.is_empty() {
                    fnCloseOwnedFile(fileNext, JournalDiskReadStage::CloseRoot, pathOperand, &mut listIssues);
                    return Err(ferrorKeepReadFailure(listIssues));
                }
                fileRoot = fileNext;
            }
            Err(errorIo) => {
                fnRecordIoIssue(&mut listIssues, JournalDiskReadStage::OpenRoot, pathOperand, errorIo, None);
                fnCloseOwnedFile(fileRoot, JournalDiskReadStage::CloseRoot, pathOperand, &mut listIssues);
                return Err(ferrorKeepReadFailure(listIssues));
            }
        }
    }
    match fileRoot.metadata() {
        Ok(recordMetadata) => Ok((fileRoot, recordMetadata.dev(), recordMetadata.ino())),
        Err(errorIo) => {
            fnRecordIoIssue(&mut listIssues, JournalDiskReadStage::InspectRoot, pathOperand, errorIo, None);
            fnCloseOwnedFile(fileRoot, JournalDiskReadStage::CloseRoot, pathOperand, &mut listIssues);
            Err(ferrorKeepReadFailure(listIssues))
        }
    }
}

fn fbaReadBoundedLeaf(fileLeaf: &mut File) -> Result<Vec<u8>, (io::Error, Vec<u8>)> {
    let mut baContent = Vec::new();
    match fileLeaf.take((I_MAXIMUM_JOURNAL_READ_BYTES + 1) as u64).read_to_end(&mut baContent) {
        Ok(_) => Ok(baContent),
        Err(errorIo) => Err((errorIo, baContent)),
    }
}

fn frecordCaptureOpenedLeaf(
    mut fileLeaf: File, recordSource: JournalDiskSourceIdentity, pathOperand: &Path,
) -> JournalDiskCapture {
    let mut listIssues = Vec::new();
    let mut baFailedPrefix = Vec::new();
    let optionalrecordCapture = if recordSource.iFileMode & u32::from(libc::S_IFMT) != u32::from(libc::S_IFREG) {
        Some(JournalDiskCapture::UnsupportedKind(recordSource))
    } else if recordSource.iReportedBytes > I_MAXIMUM_JOURNAL_READ_BYTES as u64 {
        Some(JournalDiskCapture::Oversized { recordSource, optionaliCapturedPrefixBytes: None })
    } else {
        match fbaReadBoundedLeaf(&mut fileLeaf) {
            Ok(baContent) => match CapturedJournalBytes::frecordCapture(baContent) {
                Ok(recordBytes) => Some(JournalDiskCapture::Captured { recordSource, recordBytes }),
                Err(errorLimit) => Some(JournalDiskCapture::Oversized {
                    recordSource, optionaliCapturedPrefixBytes: Some(errorLimit.iObservedBytes),
                }),
            },
            Err((errorIo, baContent)) => {
                baFailedPrefix = baContent;
                fnRecordIoIssue(&mut listIssues, JournalDiskReadStage::ReadLeaf, pathOperand, errorIo, None);
                None
            }
        }
    };
    fnCloseOwnedFile(fileLeaf, JournalDiskReadStage::CloseLeaf, pathOperand, &mut listIssues);
    match optionalrecordCapture {
        Some(recordCapture) if listIssues.is_empty() => recordCapture,
        _ => JournalDiskCapture::Unreadable(JournalDiskReadFailure {
            listIssues, baObservedReadPrefix: baFailedPrefix,
        }),
    }
}

fn ftOpenJournalLeaf(
    fileRoot: File, iRootDevice: u64, iRootInode: u64,
    recordRoot: &ConfiguredJournalRoot, recordLeaf: &JournalDiskLeaf,
) -> Result<(File, JournalDiskSourceIdentity), JournalDiskReadFailure> {
    let pathOperand = recordRoot.pathRoot.join(&recordLeaf.sName);
    let mut listIssues = Vec::new();
    let optionalfileLeaf = match operatingSystem::ffileOpenAt(
        fileRoot.as_raw_fd(), &recordLeaf.sNativeName,
        libc::O_RDONLY | libc::O_NOFOLLOW | libc::O_CLOEXEC | libc::O_NONBLOCK,
    ) {
        Ok(fileLeaf) => Some(fileLeaf),
        Err(errorIo) => {
            fnRecordIoIssue(&mut listIssues, JournalDiskReadStage::OpenLeaf, &pathOperand, errorIo, None);
            None
        }
    };
    fnCloseOwnedFile(fileRoot, JournalDiskReadStage::CloseRoot, &pathOperand, &mut listIssues);
    let fileLeaf = match optionalfileLeaf {
        Some(fileLeaf) if listIssues.is_empty() => fileLeaf,
        Some(fileLeaf) => {
            fnCloseOwnedFile(fileLeaf, JournalDiskReadStage::CloseLeaf, &pathOperand, &mut listIssues);
            return Err(ferrorKeepReadFailure(listIssues));
        }
        None => {
            return Err(ferrorKeepReadFailure(listIssues));
        }
    };
    let recordMetadata = match fileLeaf.metadata() {
        Ok(recordMetadata) => recordMetadata,
        Err(errorIo) => {
            fnRecordIoIssue(&mut listIssues, JournalDiskReadStage::InspectLeaf, &pathOperand, errorIo, None);
            fnCloseOwnedFile(fileLeaf, JournalDiskReadStage::CloseLeaf, &pathOperand, &mut listIssues);
            return Err(ferrorKeepReadFailure(listIssues));
        }
    };
    let recordSource = JournalDiskSourceIdentity {
        sResourceId: recordRoot.sResourceId.clone(), pathRoot: recordRoot.pathRoot.clone(),
        sLeaf: recordLeaf.sName.clone(), iRootDevice, iRootInode,
        iFileDevice: recordMetadata.dev(), iFileInode: recordMetadata.ino(),
        iFileLinks: recordMetadata.nlink(), iFileMode: recordMetadata.mode(),
        iReportedBytes: recordMetadata.len(),
    };
    Ok((fileLeaf, recordSource))
}

pub(crate) fn frecordCaptureFromOpenedRoot(
    tOpened: (File, u64, u64), recordRoot: &ConfiguredJournalRoot, recordLeaf: &JournalDiskLeaf,
) -> JournalDiskCapture {
    let (fileRoot, iRootDevice, iRootInode) = tOpened;
    match ftOpenJournalLeaf(fileRoot, iRootDevice, iRootInode, recordRoot, recordLeaf) {
        Ok((fileLeaf, recordSource)) => frecordCaptureOpenedLeaf(
            fileLeaf, recordSource, &recordRoot.pathRoot.join(&recordLeaf.sName)),
        Err(errorFailure) if errorFailure.fbIsOnlyOpenNotFound() => JournalDiskCapture::Absent,
        Err(errorFailure) => JournalDiskCapture::Unreadable(errorFailure),
    }
}

/// Capture below the same directory already checked and retained by the caller.
pub(crate) fn frecordCaptureFromRetainedRoot(
    fileRoot: &File, iRootDevice: u64, iRootInode: u64,
    recordRoot: &ConfiguredJournalRoot, recordLeaf: &JournalDiskLeaf,
) -> JournalDiskCapture {
    match fileRoot.try_clone() {
        Ok(fileDuplicate) => frecordCaptureFromOpenedRoot(
            (fileDuplicate, iRootDevice, iRootInode), recordRoot, recordLeaf),
        Err(errorIo) => JournalDiskCapture::Unreadable(ferrorKeepReadFailure(vec![JournalDiskIoIssue {
            recordStage: JournalDiskReadStage::OpenRoot, pathOperand: recordRoot.pathRoot.clone(),
            errorIo, optionaliUncertainDescriptor: None,
        }])),
    }
}

/// Fresh nofollow root walk each call; no root descriptor survives this operation.
pub fn frecordCaptureJournalOnDisk(
    recordRoot: &ConfiguredJournalRoot, recordLeaf: &JournalDiskLeaf,
) -> JournalDiskCapture {
    let pathOperand = recordRoot.pathRoot.join(&recordLeaf.sName);
    match ftOpenFreshRoot(recordRoot, &pathOperand) {
        Ok(tOpened) => frecordCaptureFromOpenedRoot(tOpened, recordRoot, recordLeaf),
        Err(errorFailure) if errorFailure.fbIsOnlyOpenNotFound() => JournalDiskCapture::Absent,
        Err(errorFailure) => JournalDiskCapture::Unreadable(errorFailure),
    }
}

/// Classification starts after every opened physical descriptor was closed once.
pub fn frecordReadJournalSnapshot(
    recordRoot: &ConfiguredJournalRoot, recordLeaf: &JournalDiskLeaf,
    recordPolicy: JournalIntegerDigitPolicy, recordProfile: JournalJsonDiagnosticProfile,
) -> JournalDiskSnapshot {
    frecordClassifyJournalSnapshot(frecordCaptureJournalOnDisk(recordRoot, recordLeaf), recordPolicy, recordProfile)
}

pub(crate) fn frecordClassifyJournalSnapshot(
    recordCapture: JournalDiskCapture, recordPolicy: JournalIntegerDigitPolicy,
    recordProfile: JournalJsonDiagnosticProfile,
) -> JournalDiskSnapshot {
    match recordCapture {
        JournalDiskCapture::Captured { recordSource, recordBytes } => {
            JournalDiskSnapshot::Classified {
                recordSource,
                recordCapture: frecordClassifyCapturedJournal(recordBytes, recordPolicy, recordProfile),
            }
        }
        recordCapture => JournalDiskSnapshot::Unclassified(recordCapture),
    }
}

// The app's reviewed POSIX seam owns only openat adoption and one-shot close.
#[allow(unsafe_code)]
pub(crate) mod operatingSystem {
    use std::ffi::CString;
    use std::fs::File;
    use std::io;
    use std::os::fd::{FromRawFd, IntoRawFd};

    pub(crate) fn ffileOpenAt(iParent: i32, sName: &CString, iFlags: i32) -> io::Result<File> {
        // CString is NUL-terminated; openat borrows it only for this call.
        let iDescriptor = unsafe { libc::openat(iParent, sName.as_ptr(), iFlags) };
        if iDescriptor < 0 {
            Err(io::Error::last_os_error())
        } else {
            // A successful openat transfers one fresh descriptor into File exactly once.
            Ok(unsafe { File::from_raw_fd(iDescriptor) })
        }
    }

    pub(crate) fn fnCloseFile(fileOwned: File) -> Result<(), (io::Error, i32)> {
        let iDescriptor = fileOwned.into_raw_fd();
        // Ownership is consumed. EINTR/other failures never retry or re-adopt this number.
        if unsafe { libc::close(iDescriptor) } == 0 {
            Ok(())
        } else {
            Err((io::Error::last_os_error(), iDescriptor))
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs::{self, OpenOptions};
    use std::io::Write;
    use std::os::unix::ffi::OsStringExt;
    use std::os::unix::fs::{symlink, PermissionsExt};
    use std::sync::atomic::{AtomicUsize, Ordering};

    static I_NEXT_FIXTURE: AtomicUsize = AtomicUsize::new(0);

    struct JournalDiskFixture {
        pathFixture: PathBuf,
    }

    impl JournalDiskFixture {
        fn frecordCreate() -> Self {
            let pathFixture = std::env::temp_dir().canonicalize().unwrap().join(format!(
                "vaibify-journal-read-{}-{}", std::process::id(),
                I_NEXT_FIXTURE.fetch_add(1, Ordering::Relaxed),
            ));
            fs::create_dir(&pathFixture).unwrap();
            fs::set_permissions(&pathFixture, fs::Permissions::from_mode(0o700)).unwrap();
            fs::create_dir(pathFixture.join("root")).unwrap();
            Self { pathFixture }
        }

        fn frecordRoot(&self) -> ConfiguredJournalRoot {
            ConfiguredJournalRoot::frecordCreate(
                "resource-id-not-container-name".into(), self.pathFixture.join("root"),
            ).unwrap()
        }

        fn frecordLeaf(&self) -> JournalDiskLeaf {
            JournalDiskLeaf::frecordCreate(OsString::from("different-container.journal.json")).unwrap()
        }

        fn fpathLeaf(&self) -> PathBuf {
            self.pathFixture.join("root").join("different-container.journal.json")
        }

        fn fnWrite(&self, baContent: &[u8]) {
            fs::write(self.fpathLeaf(), baContent).unwrap();
            fs::set_permissions(self.fpathLeaf(), fs::Permissions::from_mode(0o644)).unwrap();
        }

        fn ftOpenObservedLeaf(&self) -> (File, JournalDiskSourceIdentity) {
            let recordRoot = self.frecordRoot();
            let recordLeaf = self.frecordLeaf();
            let (fileRoot, iRootDevice, iRootInode) = ftOpenFreshRoot(&recordRoot, &self.fpathLeaf()).unwrap();
            ftOpenJournalLeaf(fileRoot, iRootDevice, iRootInode, &recordRoot, &recordLeaf).unwrap()
        }
    }

    impl Drop for JournalDiskFixture {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.pathFixture);
        }
    }

    fn ftConsumeCapture(recordCapture: JournalDiskCapture) -> (Vec<u8>, JournalDiskSourceIdentity) {
        match recordCapture {
            JournalDiskCapture::Captured { recordBytes, recordSource } => {
                (recordBytes.fbaConsumeBytes(), recordSource)
            }
            _ => panic!("expected a complete regular-file capture"),
        }
    }

    #[test]
    fn fnKeepPathInputRefusalsDistinctFromOsFailures() {
        for (baName, errorExpected) in [
            (vec![], JournalDiskPathInputError::LeafEmpty),
            (vec![0], JournalDiskPathInputError::LeafContainsNul),
            (b"../other".to_vec(), JournalDiskPathInputError::LeafNotSingleName),
            (b".".to_vec(), JournalDiskPathInputError::LeafNotSingleName),
            (b"..".to_vec(), JournalDiskPathInputError::LeafNotSingleName),
        ] {
            assert!(matches!(JournalDiskLeaf::frecordCreate(OsString::from_vec(baName)),
                Err(errorInput) if errorInput == errorExpected));
        }
        for (baRoot, errorExpected) in [
            (b"relative".to_vec(), JournalDiskPathInputError::RootNotAbsolute),
            (b"/root\0other".to_vec(), JournalDiskPathInputError::RootContainsNul),
            (b"/root/../other".to_vec(), JournalDiskPathInputError::RootContainsTraversal),
            (b"/root/./other".to_vec(), JournalDiskPathInputError::RootContainsTraversal),
            (b"//root".to_vec(), JournalDiskPathInputError::RootNotNormalized),
            (b"/root//child".to_vec(), JournalDiskPathInputError::RootNotNormalized),
            (b"/root/".to_vec(), JournalDiskPathInputError::RootNotNormalized),
        ] {
            assert!(matches!(ConfiguredJournalRoot::frecordCreate(
                "opaque-resource".into(), PathBuf::from(OsString::from_vec(baRoot))),
                Err(errorInput) if errorInput == errorExpected));
        }
        let baName = b"not\\a\\separator-\xff".to_vec();
        let recordLeaf = JournalDiskLeaf::frecordCreate(OsString::from_vec(baName.clone())).unwrap();
        assert_eq!(recordLeaf.sName.as_os_str().as_bytes(), baName);
    }

    #[test]
    fn fnTreatOnlyMissingOpenAsAbsent() {
        let recordFixture = JournalDiskFixture::frecordCreate();
        assert!(matches!(frecordCaptureJournalOnDisk(&recordFixture.frecordRoot(),
            &recordFixture.frecordLeaf()), JournalDiskCapture::Absent));
        let recordMissingRoot = ConfiguredJournalRoot::frecordCreate(
            "different-resource".into(), recordFixture.pathFixture.join("missing-root"),
        ).unwrap();
        assert!(matches!(frecordCaptureJournalOnDisk(&recordMissingRoot,
            &recordFixture.frecordLeaf()), JournalDiskCapture::Absent));
        fs::write(recordFixture.pathFixture.join("ordinary-file"), b"not a directory").unwrap();
        let recordInvalidRoot = ConfiguredJournalRoot::frecordCreate(
            "different-resource".into(), recordFixture.pathFixture.join("ordinary-file").join("child"),
        ).unwrap();
        match frecordCaptureJournalOnDisk(&recordInvalidRoot, &recordFixture.frecordLeaf()) {
            JournalDiskCapture::Unreadable(errorFailure) => {
                let errorIssue = errorFailure.foptionalerrorBorrowPrimary().unwrap();
                assert_eq!(errorIssue.recordStage, JournalDiskReadStage::OpenRoot);
                assert_eq!(errorIssue.errorIo.raw_os_error(), Some(libc::ENOTDIR));
                assert_eq!(errorIssue.pathOperand, recordInvalidRoot.pathRoot.join(&recordFixture.frecordLeaf().sName));
                assert_eq!(errorFailure.flistBorrowIssues().len(), 1);
            }
            _ => panic!("ENOTDIR must remain an observed OS failure"),
        }
    }

    #[test]
    fn fnBindActualBytesAndComputedDigestAfterPhysicalCapture() {
        let recordFixture = JournalDiskFixture::frecordCreate();
        for (baContent, sExpectedState, sExpectedSha256) in [
            (&b""[..], "malformed", "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"),
            (&b"\xff"[..], "malformed", "a8100ae6aa1940d0b663bb31cd466142ebbdbd5187131b92d93818987832eb89"),
            (&b"{\"iSchemaVersion\":2,\"dictOperations\":{}}"[..], "requiresUpgrade",
                "b04bc0a8884eb3550cc5acd343da0fca2f03bda8db9e8b7c3ce7b605c2ddce78"),
            (&b"{\"iSchemaVersion\":1,\"dictOperations\":{}}"[..], "valid",
                "faaa93c73102ad95ab60312c2a5b62f953ba090b30c5e802679f13eaa975f760"),
        ] {
            recordFixture.fnWrite(baContent);
            match frecordReadJournalSnapshot(&recordFixture.frecordRoot(), &recordFixture.frecordLeaf(),
                JournalIntegerDigitPolicy::frecordCreate(0).unwrap(), JournalJsonDiagnosticProfile::Cpython313Plus)
            {
                JournalDiskSnapshot::Classified { recordCapture, recordSource } => {
                    assert_eq!(recordCapture.fbaBorrowCapturedBytes(), baContent);
                    assert_eq!(recordCapture.foptionalsReadState(), Some(sExpectedState));
                    assert_eq!(recordCapture.fsBorrowRawSha256(), sExpectedSha256);
                    assert_eq!(recordCapture.foptionalsReadSnapshotSha256(), Some(sExpectedSha256));
                    assert_eq!(recordSource.sResourceId, "resource-id-not-container-name");
                    assert_eq!(recordSource.sLeaf, "different-container.journal.json");
                }
                _ => panic!("in-limit regular bytes must reach the existing classifier"),
            }
        }
    }

    #[test]
    fn fnObserveIdentityWithoutInventingOwnerModeOrHardlinkAdmission() {
        let recordFixture = JournalDiskFixture::frecordCreate();
        recordFixture.fnWrite(b"original inode");
        fs::hard_link(recordFixture.fpathLeaf(), recordFixture.pathFixture.join("same-inode")).unwrap();
        let (baContent, recordSource) = ftConsumeCapture(frecordCaptureJournalOnDisk(
            &recordFixture.frecordRoot(), &recordFixture.frecordLeaf()));
        let recordRootMetadata = fs::metadata(recordFixture.pathFixture.join("root")).unwrap();
        let recordFileMetadata = fs::metadata(recordFixture.fpathLeaf()).unwrap();
        assert_eq!(baContent, b"original inode");
        assert_eq!((recordSource.iRootDevice, recordSource.iRootInode),
            (recordRootMetadata.dev(), recordRootMetadata.ino()));
        assert_eq!((recordSource.iFileDevice, recordSource.iFileInode),
            (recordFileMetadata.dev(), recordFileMetadata.ino()));
        assert_eq!(recordSource.iFileLinks, 2);
        assert_eq!(recordSource.iFileMode & 0o777, 0o644);
    }

    #[test]
    fn fnRefuseSymlinkLeafAndEachSymlinkRootComponent() {
        let recordFixture = JournalDiskFixture::frecordCreate();
        let pathOutside = recordFixture.pathFixture.join("outside");
        fs::write(&pathOutside, b"outside sentinel").unwrap();
        symlink(&pathOutside, recordFixture.fpathLeaf()).unwrap();
        match frecordCaptureJournalOnDisk(&recordFixture.frecordRoot(), &recordFixture.frecordLeaf()) {
            JournalDiskCapture::Unreadable(errorFailure) => {
                let errorIssue = errorFailure.foptionalerrorBorrowPrimary().unwrap();
                assert_eq!(errorIssue.recordStage, JournalDiskReadStage::OpenLeaf);
                assert_eq!(errorIssue.errorIo.raw_os_error(), Some(libc::ELOOP));
                assert_eq!(errorIssue.pathOperand, recordFixture.fpathLeaf());
            }
            _ => panic!("nofollow must refuse a symlink leaf"),
        }
        fs::remove_file(recordFixture.fpathLeaf()).unwrap();
        symlink(recordFixture.pathFixture.join("root"), recordFixture.pathFixture.join("root-link")).unwrap();
        for pathRoot in [recordFixture.pathFixture.join("root-link"),
            recordFixture.pathFixture.join("root-link").join("descendant")]
        {
            let recordRoot = ConfiguredJournalRoot::frecordCreate("resource".into(), pathRoot).unwrap();
            assert!(matches!(frecordCaptureJournalOnDisk(&recordRoot, &recordFixture.frecordLeaf()),
                JournalDiskCapture::Unreadable(_)));
        }
        assert_eq!(fs::read(pathOutside).unwrap(), b"outside sentinel");
    }

    #[test]
    fn fnKeepPinnedRootWithinOperationAndReopenItNextOperation() {
        let recordFixture = JournalDiskFixture::frecordCreate();
        recordFixture.fnWrite(b"old root bytes");
        let recordRoot = recordFixture.frecordRoot();
        let recordLeaf = recordFixture.frecordLeaf();
        let (fileRoot, iOldDevice, iOldInode) = ftOpenFreshRoot(&recordRoot, &recordFixture.fpathLeaf()).unwrap();
        fs::rename(&recordRoot.pathRoot, recordFixture.pathFixture.join("old-root")).unwrap();
        fs::create_dir(&recordRoot.pathRoot).unwrap();
        recordFixture.fnWrite(b"new root bytes");
        let (baOld, recordOldSource) = ftConsumeCapture(frecordCaptureFromOpenedRoot(
            (fileRoot, iOldDevice, iOldInode), &recordRoot, &recordLeaf));
        assert_eq!(baOld, b"old root bytes");
        assert_eq!((recordOldSource.iRootDevice, recordOldSource.iRootInode), (iOldDevice, iOldInode));
        let (baNew, recordNewSource) = ftConsumeCapture(frecordCaptureJournalOnDisk(&recordRoot, &recordLeaf));
        assert_eq!(baNew, b"new root bytes");
        assert_ne!((recordOldSource.iRootDevice, recordOldSource.iRootInode),
            (recordNewSource.iRootDevice, recordNewSource.iRootInode));
    }

    #[test]
    fn fnKeepOpenedLeafInodeWhenItsNameIsRebound() {
        let recordFixture = JournalDiskFixture::frecordCreate();
        recordFixture.fnWrite(b"old leaf bytes");
        let (fileLeaf, recordSource) = recordFixture.ftOpenObservedLeaf();
        let iOldInode = recordSource.iFileInode;
        fs::rename(recordFixture.fpathLeaf(), recordFixture.pathFixture.join("old-leaf")).unwrap();
        recordFixture.fnWrite(b"replacement bytes");
        let (baOld, recordOldSource) = ftConsumeCapture(
            frecordCaptureOpenedLeaf(fileLeaf, recordSource, &recordFixture.fpathLeaf()));
        let (baNew, recordNewSource) = ftConsumeCapture(frecordCaptureJournalOnDisk(
            &recordFixture.frecordRoot(), &recordFixture.frecordLeaf()));
        assert_eq!(baOld, b"old leaf bytes");
        assert_eq!(recordOldSource.iFileInode, iOldInode);
        assert_eq!(baNew, b"replacement bytes");
        assert_ne!(recordNewSource.iFileInode, iOldInode);
    }

    #[test]
    fn fnRespectReportedAndCapturedByteBoundaries() {
        let recordFixture = JournalDiskFixture::frecordCreate();
        recordFixture.fnWrite(&vec![b'x'; I_MAXIMUM_JOURNAL_READ_BYTES]);
        let (baContent, _) = ftConsumeCapture(frecordCaptureJournalOnDisk(
            &recordFixture.frecordRoot(), &recordFixture.frecordLeaf()));
        assert_eq!(baContent.len(), I_MAXIMUM_JOURNAL_READ_BYTES);
        recordFixture.fnWrite(&vec![b'x'; I_MAXIMUM_JOURNAL_READ_BYTES + 1]);
        match frecordCaptureJournalOnDisk(&recordFixture.frecordRoot(), &recordFixture.frecordLeaf()) {
            JournalDiskCapture::Oversized { recordSource, optionaliCapturedPrefixBytes } => {
                assert_eq!(recordSource.iReportedBytes, 262145);
                assert_eq!(optionaliCapturedPrefixBytes, None);
            }
            _ => panic!("reported oversize must refuse without reading"),
        }
    }

    #[test]
    fn fnBoundGrowthAfterRealFileInspection() {
        let recordFixture = JournalDiskFixture::frecordCreate();
        recordFixture.fnWrite(&vec![b'x'; I_MAXIMUM_JOURNAL_READ_BYTES]);
        let (fileLeaf, recordSource) = recordFixture.ftOpenObservedLeaf();
        let mut fileWriter = OpenOptions::new().append(true).open(recordFixture.fpathLeaf()).unwrap();
        fileWriter.write_all(b"growth beyond limit").unwrap();
        drop(fileWriter);
        match frecordCaptureOpenedLeaf(fileLeaf, recordSource, &recordFixture.fpathLeaf()) {
            JournalDiskCapture::Oversized { recordSource, optionaliCapturedPrefixBytes } => {
                assert_eq!(recordSource.iReportedBytes, 262144);
                assert_eq!(optionaliCapturedPrefixBytes, Some(262145));
            }
            _ => panic!("post-fstat growth must use the max-plus-one capture bound"),
        }
        for (baInitial, baReplacement) in [(&b"old"[..], &b"in-limit growth"[..]),
            (&b"initial-longer"[..], &b"short"[..])]
        {
            recordFixture.fnWrite(baInitial);
            let (fileLeaf, recordSource) = recordFixture.ftOpenObservedLeaf();
            recordFixture.fnWrite(baReplacement);
            let (baActual, _) = ftConsumeCapture(
                frecordCaptureOpenedLeaf(fileLeaf, recordSource, &recordFixture.fpathLeaf()));
            assert_eq!(baActual, baReplacement);
        }
    }

    #[test]
    fn fnKeepNonregularFilesOutsideTheClaimedPythonSnapshotBoundary() {
        let recordFixture = JournalDiskFixture::frecordCreate();
        fs::create_dir(recordFixture.fpathLeaf()).unwrap();
        match frecordReadJournalSnapshot(&recordFixture.frecordRoot(), &recordFixture.frecordLeaf(),
            JournalIntegerDigitPolicy::frecordCreate(0).unwrap(), JournalJsonDiagnosticProfile::Cpython313Plus)
        {
            JournalDiskSnapshot::Unclassified(JournalDiskCapture::UnsupportedKind(recordSource)) => {
                assert_eq!(recordSource.iFileMode & u32::from(libc::S_IFMT), u32::from(libc::S_IFDIR));
            }
            _ => panic!("a directory is unsupported, not a claimed compatible malformed snapshot"),
        }
    }

    #[test]
    fn fnRetainConstructedCloseIssuePriorityWithoutClaimingARealCloseFault() {
        let pathOperand = PathBuf::from("original-filesystem-operand");
        let mut listIssues = Vec::new();
        fnRecordIoIssue(&mut listIssues, JournalDiskReadStage::ReadLeaf, &pathOperand,
            io::Error::from_raw_os_error(libc::EIO), None);
        fnRecordIoIssue(&mut listIssues, JournalDiskReadStage::CloseLeaf, &pathOperand,
            io::Error::from_raw_os_error(libc::EINTR), Some(77));
        let errorFailure = JournalDiskReadFailure { listIssues, baObservedReadPrefix: vec![1, 2, 3] };
        assert_eq!(errorFailure.flistBorrowIssues().len(), 2);
        assert_eq!(errorFailure.flistBorrowIssues()[0].errorIo.raw_os_error(), Some(libc::EIO));
        let errorPrimary = errorFailure.foptionalerrorBorrowPrimary().unwrap();
        assert_eq!(errorPrimary.recordStage, JournalDiskReadStage::CloseLeaf);
        assert_eq!(errorPrimary.errorIo.raw_os_error(), Some(libc::EINTR));
        assert_eq!(errorPrimary.optionaliUncertainDescriptor, Some(77));
        assert_eq!(errorPrimary.pathOperand, pathOperand);
        assert_eq!(errorFailure.fbaBorrowObservedReadPrefix(), &[1, 2, 3]);
        assert!(!errorFailure.fbIsOnlyOpenNotFound());
    }
}
