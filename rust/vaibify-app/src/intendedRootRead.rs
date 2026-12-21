//! Lexical intended-root validation and regular-file streaming below a selected real root.
//! Resource/root selection, preliminary host realpath policy and route authority
//! remain with the app. An unfinished or failed stream is never a complete read.
#![deny(unsafe_code)]

use std::ffi::{CString, OsString};
use std::fs::File;
use std::io::{self, Read};
use std::os::fd::AsRawFd;
use std::os::unix::ffi::{OsStrExt, OsStringExt};
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};
use crate::journalDiskCapture::{ConfiguredJournalRoot, JournalDiskPathInputError, JournalDiskReadFailure, ftOpenFreshRoot, operatingSystem};

pub const I_CONFINED_READ_CHUNK_BYTES: usize = 1048576;
const I_MAXIMUM_FINAL_LINK_HOPS: usize = 8;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum IntendedPathRefusal { ControlCharacter, OutsideRoot }

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ConfinedReadRefusal {
    OutsideRoot, RootIsNotAFile, ParentSymlinkOrNotDirectory,
    NotRegular, TooManyLinks, RootChanged, PreviouslyFailed, ClosedBeforeEof,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ConfinedReadStage { OpenParent, CloseParent, OpenLeaf, ReadLink, InspectLeaf, Read, CloseLeaf }

#[derive(Debug)]
pub enum ConfinedReadIssue {
    InputNul { pathOperand: PathBuf },
    Refused { errorRefusal: ConfinedReadRefusal, pathOperand: PathBuf },
    Io { recordStage: ConfinedReadStage, pathOperand: PathBuf, errorIo: io::Error, optionaliUncertainDescriptor: Option<i32> },
    Root(JournalDiskReadFailure),
}

#[derive(Debug)]
pub struct ConfinedReadFailure {
    pub listIssues: Vec<ConfinedReadIssue>,
    pub iBytesDelivered: u128,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ConfinedReadCompletion { Open, Complete, Failed, ClosedBeforeEof }

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ConfinedReadSource {
    pub sResourceId: String,
    pub pathRoot: PathBuf,
    pub pathRequested: PathBuf,
    pub pathResolved: PathBuf,
    pub iRootDevice: u64,
    pub iRootInode: u64,
    pub iFileDevice: u64,
    pub iFileInode: u64,
}

/// Resolver-selected text only; construction neither opens nor admits a resource.
pub struct IntendedReadRoot { sResourceId: String, recordRoot: ConfiguredJournalRoot }
impl IntendedReadRoot {
    pub fn frecordCreate(sResourceId: String, pathRealRoot: PathBuf) -> Result<Self, JournalDiskPathInputError> {
        Ok(Self { recordRoot: ConfiguredJournalRoot::frecordCreate(sResourceId.clone(), pathRealRoot)?, sResourceId })
    }
}

pub struct ConfinedReadStream {
    optionalfileSource: Option<File>,
    pathOperand: PathBuf,
    recordSource: ConfinedReadSource,
    recordCompletion: ConfinedReadCompletion,
    iBytesDelivered: u128,
}

fn fbaNormalizePosix(baPath: &[u8]) -> Vec<u8> {
    let iLeading = if baPath.starts_with(b"//") && !baPath.starts_with(b"///") { 2 }
        else if baPath.starts_with(b"/") { 1 } else { 0 };
    let mut listNames: Vec<Vec<u8>> = Vec::new();
    for baName in baPath.split(|&iByte| iByte == b'/') {
        if baName.is_empty() || baName == b"." { continue; }
        if baName == b".." && listNames.last().is_some_and(|baPrior| baPrior.as_slice() != b"..") {
            let _ = listNames.pop();
        } else if baName != b".." || iLeading == 0 {
            listNames.push(baName.to_vec());
        }
    }
    let mut baResult = vec![b'/'; iLeading];
    for (iIndex, baName) in listNames.iter().enumerate() {
        if iIndex > 0 { baResult.push(b'/'); }
        baResult.extend_from_slice(baName);
    }
    if baResult.is_empty() { baResult.push(b'.'); }
    baResult
}

/// Exact lexical Python helper: this neither resolves links nor selects a root.
pub fn fpathValidateWithinIntendedRoot(pathResolved: &Path, pathAllowedRoot: &Path) -> Result<PathBuf, IntendedPathRefusal> {
    let baInput = pathResolved.as_os_str().as_bytes();
    if baInput.iter().any(|&iByte| iByte < 32 || iByte == 127) {
        return Err(IntendedPathRefusal::ControlCharacter);
    }
    let baNormalized = fbaNormalizePosix(baInput);
    let baRoot = fbaNormalizePosix(pathAllowedRoot.as_os_str().as_bytes());
    let mut baPrefix = baRoot.clone();
    baPrefix.push(b'/');
    if baNormalized != baRoot && !baNormalized.starts_with(&baPrefix) {
        return Err(IntendedPathRefusal::OutsideRoot);
    }
    Ok(PathBuf::from(OsString::from_vec(baNormalized)))
}

fn ferrorRefuseRead(errorRefusal: ConfinedReadRefusal, pathOperand: &Path, iBytesDelivered: u128) -> ConfinedReadFailure {
    ConfinedReadFailure { listIssues: vec![ConfinedReadIssue::Refused { errorRefusal, pathOperand: pathOperand.into() }], iBytesDelivered }
}

fn fnRecordIo(listIssues: &mut Vec<ConfinedReadIssue>, recordStage: ConfinedReadStage, pathOperand: &Path, errorIo: io::Error, optionaliUncertainDescriptor: Option<i32>) {
    listIssues.push(ConfinedReadIssue::Io { recordStage, pathOperand: pathOperand.into(), errorIo, optionaliUncertainDescriptor });
}

fn fnCloseReadFile(fileOwned: File, recordStage: ConfinedReadStage, pathOperand: &Path, listIssues: &mut Vec<ConfinedReadIssue>) {
    if let Err((errorIo, iDescriptor)) = operatingSystem::fnCloseFile(fileOwned) {
        fnRecordIo(listIssues, recordStage, pathOperand, errorIo, Some(iDescriptor));
    }
}

fn ftCreateNativeName(baName: &[u8], pathOperand: &Path, fileParent: File) -> Result<(CString, File), ConfinedReadFailure> {
    match CString::new(baName) {
        Ok(sName) => Ok((sName, fileParent)),
        Err(_) => {
            let mut listIssues = vec![ConfinedReadIssue::InputNul { pathOperand: pathOperand.into() }];
            fnCloseReadFile(fileParent, ConfinedReadStage::CloseParent, pathOperand, &mut listIssues);
            Err(ConfinedReadFailure { listIssues, iBytesDelivered: 0 })
        }
    }
}

fn ftOpenReadParent(recordRoot: &IntendedReadRoot, pathCurrent: &Path) -> Result<(File, CString, u64, u64), ConfinedReadFailure> {
    let pathRoot = recordRoot.recordRoot.fpathBorrowRoot();
    let listRoot: Vec<&[u8]> = pathRoot.as_os_str().as_bytes().split(|&iByte| iByte == b'/').filter(|baPart| !baPart.is_empty()).collect();
    let listParts: Vec<&[u8]> = pathCurrent.as_os_str().as_bytes().split(|&iByte| iByte == b'/').filter(|baPart| !baPart.is_empty()).collect();
    if !pathCurrent.is_absolute() || !listParts.starts_with(&listRoot) {
        return Err(ferrorRefuseRead(ConfinedReadRefusal::OutsideRoot, pathCurrent, 0));
    }
    if listParts.len() == listRoot.len() {
        return Err(ferrorRefuseRead(ConfinedReadRefusal::RootIsNotAFile, pathCurrent, 0));
    }
    let (mut fileParent, iRootDevice, iRootInode) = ftOpenFreshRoot(&recordRoot.recordRoot, pathCurrent)
        .map_err(|errorRoot| ConfinedReadFailure { listIssues: vec![ConfinedReadIssue::Root(errorRoot)], iBytesDelivered: 0 })?;
    for baName in &listParts[listRoot.len()..listParts.len()-1] {
        let (sName, fileOwned) = ftCreateNativeName(baName, pathCurrent, fileParent)?;
        fileParent = fileOwned;
        match operatingSystem::ffileOpenAt(fileParent.as_raw_fd(), &sName, libc::O_RDONLY | libc::O_DIRECTORY | libc::O_NOFOLLOW | libc::O_CLOEXEC) {
            Ok(fileNext) => {
                let mut listIssues = Vec::new();
                fnCloseReadFile(fileParent, ConfinedReadStage::CloseParent, pathCurrent, &mut listIssues);
                if !listIssues.is_empty() {
                    fnCloseReadFile(fileNext, ConfinedReadStage::CloseParent, pathCurrent, &mut listIssues);
                    return Err(ConfinedReadFailure { listIssues, iBytesDelivered: 0 });
                }
                fileParent = fileNext;
            }
            Err(errorIo) => {
                let mut listIssues = Vec::new();
                if matches!(errorIo.raw_os_error(), Some(libc::ELOOP) | Some(libc::ENOTDIR)) {
                    listIssues.push(ConfinedReadIssue::Refused { errorRefusal: ConfinedReadRefusal::ParentSymlinkOrNotDirectory, pathOperand: pathCurrent.into() });
                }
                fnRecordIo(&mut listIssues, ConfinedReadStage::OpenParent, pathCurrent, errorIo, None);
                fnCloseReadFile(fileParent, ConfinedReadStage::CloseParent, pathCurrent, &mut listIssues);
                return Err(ConfinedReadFailure { listIssues, iBytesDelivered: 0 });
            }
        }
    }
    let (sLeaf, fileParent) = ftCreateNativeName(listParts.last().unwrap(), pathCurrent, fileParent)?;
    Ok((fileParent, sLeaf, iRootDevice, iRootInode))
}

enum ConfinedLeafRead { Opened(ConfinedReadStream), Link(Vec<u8>) }

fn frecordOpenReadLeaf(recordRoot: &IntendedReadRoot, fileParent: File, sLeaf: CString, pathCurrent: &Path, iRootDevice: u64, iRootInode: u64) -> Result<ConfinedLeafRead, ConfinedReadFailure> {
    let mut listIssues = Vec::new();
    let fileSource = match operatingSystem::ffileOpenAt(fileParent.as_raw_fd(), &sLeaf, libc::O_RDONLY | libc::O_NOFOLLOW | libc::O_NONBLOCK | libc::O_CLOEXEC) {
        Ok(fileSource) => fileSource,
        Err(errorIo) => {
            if matches!(errorIo.raw_os_error(), Some(libc::ELOOP) | Some(libc::ENOTDIR)) {
                let optionalbaTarget = match linkSystem::fbaReadLinkAt(fileParent.as_raw_fd(), &sLeaf) {
                    Ok(baTarget) => Some(baTarget),
                    Err(errorLink) => {
                        fnRecordIo(&mut listIssues, ConfinedReadStage::ReadLink, pathCurrent, errorLink, None);
                        None
                    }
                };
                fnCloseReadFile(fileParent, ConfinedReadStage::CloseParent, pathCurrent, &mut listIssues);
                if listIssues.is_empty() {
                    return Ok(ConfinedLeafRead::Link(optionalbaTarget.unwrap()));
                }
            } else {
                fnRecordIo(&mut listIssues, ConfinedReadStage::OpenLeaf, pathCurrent, errorIo, None);
                fnCloseReadFile(fileParent, ConfinedReadStage::CloseParent, pathCurrent, &mut listIssues);
            }
            return Err(ConfinedReadFailure { listIssues, iBytesDelivered: 0 });
        }
    };
    fnCloseReadFile(fileParent, ConfinedReadStage::CloseParent, pathCurrent, &mut listIssues);
    if !listIssues.is_empty() {
        fnCloseReadFile(fileSource, ConfinedReadStage::CloseLeaf, pathCurrent, &mut listIssues);
        return Err(ConfinedReadFailure { listIssues, iBytesDelivered: 0 });
    }
    match fileSource.metadata() {
        Ok(recordMetadata) if recordMetadata.is_file() => Ok(ConfinedLeafRead::Opened(ConfinedReadStream {
            optionalfileSource: Some(fileSource), pathOperand: pathCurrent.into(),
            recordSource: ConfinedReadSource { sResourceId: recordRoot.sResourceId.clone(), pathRoot: recordRoot.recordRoot.fpathBorrowRoot().into(), pathRequested: pathCurrent.into(), pathResolved: pathCurrent.into(), iRootDevice, iRootInode, iFileDevice: recordMetadata.dev(), iFileInode: recordMetadata.ino() },
            recordCompletion: ConfinedReadCompletion::Open, iBytesDelivered: 0,
        })),
        resultMetadata => {
            match resultMetadata {
                Ok(_) => listIssues.push(ConfinedReadIssue::Refused { errorRefusal: ConfinedReadRefusal::NotRegular, pathOperand: pathCurrent.into() }),
                Err(errorIo) => fnRecordIo(&mut listIssues, ConfinedReadStage::InspectLeaf, pathCurrent, errorIo, None),
            }
            fnCloseReadFile(fileSource, ConfinedReadStage::CloseLeaf, pathCurrent, &mut listIssues);
            Err(ConfinedReadFailure { listIssues, iBytesDelivered: 0 })
        }
    }
}

/// Takes an absolute spelling already selected by the caller's host/root policy.
pub fn frecordOpenConfinedRead(recordRoot: &IntendedReadRoot, pathAbsolute: &Path) -> Result<ConfinedReadStream, ConfinedReadFailure> {
    if pathAbsolute.as_os_str().as_bytes().contains(&0) {
        return Err(ConfinedReadFailure { listIssues: vec![ConfinedReadIssue::InputNul { pathOperand: pathAbsolute.into() }], iBytesDelivered: 0 });
    }
    let mut pathCurrent = PathBuf::from(OsString::from_vec(fbaNormalizePosix(pathAbsolute.as_os_str().as_bytes())));
    let mut optionaltRootIdentity = None;
    for _ in 0..=I_MAXIMUM_FINAL_LINK_HOPS {
        let (fileParent, sLeaf, iRootDevice, iRootInode) = ftOpenReadParent(recordRoot, &pathCurrent)?;
        if optionaltRootIdentity.is_some_and(|tIdentity| tIdentity != (iRootDevice, iRootInode)) {
            let mut errorFailure = ferrorRefuseRead(ConfinedReadRefusal::RootChanged, &pathCurrent, 0);
            fnCloseReadFile(fileParent, ConfinedReadStage::CloseParent, &pathCurrent, &mut errorFailure.listIssues);
            return Err(errorFailure);
        }
        optionaltRootIdentity = Some((iRootDevice, iRootInode));
        match frecordOpenReadLeaf(recordRoot, fileParent, sLeaf, &pathCurrent, iRootDevice, iRootInode)? {
            ConfinedLeafRead::Opened(mut recordStream) => {
                recordStream.recordSource.pathRequested = pathAbsolute.into();
                return Ok(recordStream);
            }
            ConfinedLeafRead::Link(baTarget) => {
                let mut baAbsolute = if baTarget.starts_with(b"/") { Vec::new() }
                    else { pathCurrent.parent().unwrap().as_os_str().as_bytes().to_vec() };
                if !baAbsolute.is_empty() { baAbsolute.push(b'/'); }
                baAbsolute.extend_from_slice(&baTarget);
                pathCurrent = PathBuf::from(OsString::from_vec(fbaNormalizePosix(&baAbsolute)));
                let listRoot: Vec<&[u8]> = recordRoot.recordRoot.fpathBorrowRoot().as_os_str().as_bytes()
                    .split(|&iByte| iByte == b'/').filter(|baPart| !baPart.is_empty()).collect();
                let listTarget: Vec<&[u8]> = pathCurrent.as_os_str().as_bytes()
                    .split(|&iByte| iByte == b'/').filter(|baPart| !baPart.is_empty()).collect();
                if !pathCurrent.is_absolute() || !listTarget.starts_with(&listRoot) || listTarget.len() <= listRoot.len() {
                    return Err(ferrorRefuseRead(ConfinedReadRefusal::OutsideRoot, &pathCurrent, 0));
                }
            }
        }
    }
    Err(ferrorRefuseRead(ConfinedReadRefusal::TooManyLinks, pathAbsolute, 0))
}

impl ConfinedReadStream {
    pub fn frecordBorrowSource(&self) -> &ConfinedReadSource { &self.recordSource }
    pub fn fbCompletedSuccessfully(&self) -> bool { self.recordCompletion == ConfinedReadCompletion::Complete }
    pub fn fiReadDeliveredBytes(&self) -> u128 { self.iBytesDelivered }

    pub fn foptionalbaReadNext(&mut self) -> Result<Option<Vec<u8>>, ConfinedReadFailure> {
        match self.recordCompletion {
            ConfinedReadCompletion::Complete => return Ok(None),
            ConfinedReadCompletion::Failed => return Err(ferrorRefuseRead(ConfinedReadRefusal::PreviouslyFailed, &self.pathOperand, self.iBytesDelivered)),
            ConfinedReadCompletion::ClosedBeforeEof => return Err(ferrorRefuseRead(ConfinedReadRefusal::ClosedBeforeEof, &self.pathOperand, self.iBytesDelivered)),
            ConfinedReadCompletion::Open => {}
        }
        let mut baChunk = vec![0; I_CONFINED_READ_CHUNK_BYTES];
        match self.optionalfileSource.as_mut().unwrap().read(&mut baChunk) {
            Ok(0) => {
                self.fnClose()?;
                self.recordCompletion = ConfinedReadCompletion::Complete;
                Ok(None)
            }
            Ok(iRead) => {
                baChunk.truncate(iRead);
                self.iBytesDelivered += iRead as u128;
                Ok(Some(baChunk))
            }
            Err(errorIo) => {
                let mut listIssues = Vec::new();
                fnRecordIo(&mut listIssues, ConfinedReadStage::Read, &self.pathOperand, errorIo, None);
                if let Some(fileOwned) = self.optionalfileSource.take() {
                    fnCloseReadFile(fileOwned, ConfinedReadStage::CloseLeaf, &self.pathOperand, &mut listIssues);
                }
                self.recordCompletion = ConfinedReadCompletion::Failed;
                Err(ConfinedReadFailure { listIssues, iBytesDelivered: self.iBytesDelivered })
            }
        }
    }

    pub fn fnClose(&mut self) -> Result<(), ConfinedReadFailure> {
        if self.recordCompletion == ConfinedReadCompletion::Failed {
            return Err(ferrorRefuseRead(ConfinedReadRefusal::PreviouslyFailed, &self.pathOperand, self.iBytesDelivered));
        }
        if let Some(fileOwned) = self.optionalfileSource.take() {
            let mut listIssues = Vec::new();
            fnCloseReadFile(fileOwned, ConfinedReadStage::CloseLeaf, &self.pathOperand, &mut listIssues);
            self.recordCompletion = ConfinedReadCompletion::ClosedBeforeEof;
            if !listIssues.is_empty() {
                self.recordCompletion = ConfinedReadCompletion::Failed;
                return Err(ConfinedReadFailure { listIssues, iBytesDelivered: self.iBytesDelivered });
            }
        }
        Ok(())
    }
}

// Reuse the existing reviewed openat/one-shot-close seam. Only readlinkat is new.
mod linkSystem {
    use std::ffi::CString;
    use std::io;
    #[allow(unsafe_code)]
    pub(super) fn fbaReadLinkAt(iParent: i32, sName: &CString) -> io::Result<Vec<u8>> {
        let mut baTarget = vec![0u8; 1024];
        loop {
            // Parent/name are borrowed, and the Vec owns all writable bytes.
            let iRead = unsafe { libc::readlinkat(iParent, sName.as_ptr(), baTarget.as_mut_ptr().cast(), baTarget.len()) };
            if iRead < 0 { return Err(io::Error::last_os_error()); }
            if (iRead as usize) < baTarget.len() {
                baTarget.truncate(iRead as usize);
                return Ok(baTarget);
            }
            let iNext = baTarget.len().checked_mul(2).ok_or_else(|| io::Error::from_raw_os_error(libc::ENOMEM))?;
            if baTarget.try_reserve_exact(iNext - baTarget.len()).is_err() {
                return Err(io::Error::from_raw_os_error(libc::ENOMEM));
            }
            baTarget.resize(iNext, 0);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs::{self, DirBuilder, Permissions};
    use std::os::unix::fs::{DirBuilderExt, PermissionsExt, symlink};
    use std::sync::atomic::{AtomicU64, Ordering};

    static I_NEXT_FIXTURE: AtomicU64 = AtomicU64::new(0);

    struct IntendedReadFixture { pathParent: PathBuf, pathRoot: PathBuf, pathOutside: PathBuf }
    impl IntendedReadFixture {
        fn frecordCreate() -> io::Result<Self> {
            let pathTemporary = fs::canonicalize(std::env::temp_dir())?;
            for _ in 0..256 {
                let iSequence = I_NEXT_FIXTURE.fetch_add(1, Ordering::Relaxed);
                let pathParent = pathTemporary.join(format!("vaibify-intended-read-{}-{iSequence}", std::process::id()));
                match DirBuilder::new().mode(0o700).create(&pathParent) {
                    Ok(()) => {
                        let recordFixture = Self { pathRoot: pathParent.join("selected-project"), pathOutside: pathParent.join("unselected-sibling"), pathParent };
                        DirBuilder::new().mode(0o700).create(&recordFixture.pathRoot)?;
                        DirBuilder::new().mode(0o700).create(&recordFixture.pathOutside)?;
                        return Ok(recordFixture);
                    }
                    Err(errorIo) if errorIo.kind() == io::ErrorKind::AlreadyExists => continue,
                    Err(errorIo) => return Err(errorIo),
                }
            }
            Err(io::Error::new(io::ErrorKind::AlreadyExists, "no unused private read fixture name"))
        }
        fn frecordSelectRoot(&self) -> IntendedReadRoot {
            IntendedReadRoot::frecordCreate("resource-id-differs-from-directory".into(), self.pathRoot.clone()).unwrap()
        }
        fn fnRemove(self) -> io::Result<()> { fs::remove_dir_all(&self.pathParent) }
    }
    impl Drop for IntendedReadFixture {
        fn drop(&mut self) {
            // Failure cleanup only. This does not prove process or descriptor settlement.
            let _ = fs::remove_dir_all(&self.pathParent);
        }
    }

    fn ftReadAll(recordRoot: &IntendedReadRoot, pathSource: &Path) -> (Vec<u8>, ConfinedReadSource) {
        let mut recordStream = frecordOpenConfinedRead(recordRoot, pathSource).unwrap();
        let recordSource = recordStream.frecordBorrowSource().clone();
        let mut baResult = Vec::new();
        while let Some(baChunk) = recordStream.foptionalbaReadNext().unwrap() {
            assert!(!baChunk.is_empty() && baChunk.len() <= I_CONFINED_READ_CHUNK_BYTES);
            baResult.extend_from_slice(&baChunk);
        }
        assert!(recordStream.fbCompletedSuccessfully());
        assert_eq!(recordStream.fiReadDeliveredBytes(), baResult.len() as u128);
        (baResult, recordSource)
    }

    fn ferrorExpectOpenRefusal(resultStream: Result<ConfinedReadStream, ConfinedReadFailure>) -> ConfinedReadFailure {
        match resultStream {
            Err(errorFailure) => errorFailure,
            Ok(mut recordStream) => {
                recordStream.fnClose().unwrap();
                panic!("source unexpectedly opened a refused path");
            }
        }
    }

    fn fbContainsRefusal(errorFailure: &ConfinedReadFailure, errorExpected: ConfinedReadRefusal) -> bool {
        errorFailure.listIssues.iter().any(|errorIssue| matches!(errorIssue,
            ConfinedReadIssue::Refused { errorRefusal, .. } if *errorRefusal == errorExpected))
    }

    #[test]
    fn fnPreserveOriginalLexicalPathAndControlCharacterCases() {
        for (sPath, sRoot, optionalsExpected) in [
            ("/project/a", "/project", Some("/project/a")),
            ("/project/./a//b/../c", "/project/", Some("/project/a/c")),
            ("/project", "/project", Some("/project")),
            ("/project/../outside", "/project", None),
            ("/projectBackup/a", "/project", None),
            ("a", "/project", None),
            ("project/a", "project", Some("project/a")),
            ("", ".", Some(".")),
            (".", ".", Some(".")),
            ("//project/a", "/project", None),
            ("//project/a", "//project", Some("//project/a")),
            ("///project/a", "/project", Some("/project/a")),
            ("/x", "/", None),
            ("/", "/", Some("/")),
            ("/project/a\tb", "/project", None),
            ("/project/a\u{7f}b", "/project", None),
            ("/project/a\0b", "/project", None),
            ("/project/☄", "/project", Some("/project/☄")),
        ] {
            let resultPath = fpathValidateWithinIntendedRoot(Path::new(sPath), Path::new(sRoot));
            match optionalsExpected {
                Some(sExpected) => assert_eq!(resultPath.unwrap(), Path::new(sExpected)),
                None => assert!(resultPath.is_err(), "{sPath:?} below {sRoot:?}"),
            }
        }
        assert_eq!(fpathValidateWithinIntendedRoot(Path::new("/outside/a\0"), Path::new("/project")), Err(IntendedPathRefusal::ControlCharacter));
        let pathRaw = PathBuf::from(OsString::from_vec(b"/project/raw-\xff".to_vec()));
        assert_eq!(fpathValidateWithinIntendedRoot(&pathRaw, Path::new("/project")).unwrap(), pathRaw);
    }

    #[test]
    fn fnStreamOrdinaryEmptyLargeAndRawByteFilesWithActualSourceIdentity() {
        let recordFixture = IntendedReadFixture::frecordCreate().unwrap();
        let recordRoot = recordFixture.frecordSelectRoot();
        for (sName, baExpected) in [
            ("ordinary", b"inside bytes".to_vec()),
            ("empty", Vec::new()),
            ("large", (0..3 * I_CONFINED_READ_CHUNK_BYTES + 17).map(|iIndex| (iIndex % 251) as u8).collect()),
        ] {
            let pathFile = recordFixture.pathRoot.join(sName);
            fs::write(&pathFile, &baExpected).unwrap();
            let (baActual, recordSource) = ftReadAll(&recordRoot, &pathFile);
            assert_eq!(baActual, baExpected);
            assert_eq!(recordSource.sResourceId, "resource-id-differs-from-directory");
            assert_eq!(recordSource.pathRoot, recordFixture.pathRoot);
            assert_eq!(recordSource.pathRequested, pathFile);
            let recordMetadata = fs::metadata(&pathFile).unwrap();
            assert_eq!((recordSource.iFileDevice, recordSource.iFileInode), (recordMetadata.dev(), recordMetadata.ino()));
        }
        let pathRaw = recordFixture.pathRoot.join(OsString::from_vec(b"raw-\xff".to_vec()));
        fs::write(&pathRaw, b"raw-name").unwrap();
        assert_eq!(ftReadAll(&recordRoot, &pathRaw).0, b"raw-name");
        recordFixture.fnRemove().unwrap();
    }

    #[test]
    fn fnAllowFinalInsideLinksButRefuseIntermediateLinks() {
        let recordFixture = IntendedReadFixture::frecordCreate().unwrap();
        let recordRoot = recordFixture.frecordSelectRoot();
        let pathFile = recordFixture.pathRoot.join("plain");
        fs::write(&pathFile, b"inside").unwrap();
        symlink("plain", recordFixture.pathRoot.join("relative")).unwrap();
        symlink(&pathFile, recordFixture.pathRoot.join("absolute")).unwrap();
        for sName in ["relative", "absolute"] {
            let pathRequested = recordFixture.pathRoot.join(sName);
            let (baActual, recordSource) = ftReadAll(&recordRoot, &pathRequested);
            assert_eq!(baActual, b"inside");
            assert_eq!(recordSource.pathRequested, pathRequested);
            assert_eq!(recordSource.pathResolved, pathFile);
        }
        fs::create_dir(recordFixture.pathRoot.join("directory")).unwrap();
        fs::write(recordFixture.pathRoot.join("directory/file"), b"nested").unwrap();
        symlink("directory", recordFixture.pathRoot.join("linkedDirectory")).unwrap();
        symlink("linkedDirectory/file", recordFixture.pathRoot.join("throughDirectory")).unwrap();
        for sName in ["linkedDirectory/file", "throughDirectory"] {
            let errorFailure = ferrorExpectOpenRefusal(frecordOpenConfinedRead(&recordRoot, &recordFixture.pathRoot.join(sName)));
            assert!(fbContainsRefusal(&errorFailure, ConfinedReadRefusal::ParentSymlinkOrNotDirectory));
        }
        recordFixture.fnRemove().unwrap();
    }

    #[test]
    fn fnAllowExactlyEightFinalLinkHops() {
        let recordFixture = IntendedReadFixture::frecordCreate().unwrap();
        let recordRoot = recordFixture.frecordSelectRoot();
        fs::write(recordFixture.pathRoot.join("plain"), b"bounded chain").unwrap();
        for iIndex in 0..9 {
            let sTarget = if iIndex == 0 { "plain".into() } else { format!("link{}", iIndex - 1) };
            symlink(sTarget, recordFixture.pathRoot.join(format!("link{iIndex}"))).unwrap();
        }
        assert_eq!(ftReadAll(&recordRoot, &recordFixture.pathRoot.join("link7")).0, b"bounded chain");
        let errorFailure = ferrorExpectOpenRefusal(frecordOpenConfinedRead(&recordRoot, &recordFixture.pathRoot.join("link8")));
        assert!(fbContainsRefusal(&errorFailure, ConfinedReadRefusal::TooManyLinks));
        recordFixture.fnRemove().unwrap();
    }

    #[test]
    fn fnRefuseOutsideTargetsRootEqualityAndPrefixSiblings() {
        let recordFixture = IntendedReadFixture::frecordCreate().unwrap();
        let recordRoot = recordFixture.frecordSelectRoot();
        let pathOutside = recordFixture.pathOutside.join("secret");
        fs::write(&pathOutside, b"outside must never be returned").unwrap();
        symlink(&pathOutside, recordFixture.pathRoot.join("outsideAbsolute")).unwrap();
        symlink("../unselected-sibling/secret", recordFixture.pathRoot.join("outsideRelative")).unwrap();
        symlink(".", recordFixture.pathRoot.join("rootLink")).unwrap();
        for pathRefused in [pathOutside, recordFixture.pathRoot.join("outsideAbsolute"), recordFixture.pathRoot.join("outsideRelative"), recordFixture.pathRoot.join("rootLink"), recordFixture.pathParent.join("selected-project-extra/file")] {
            let errorFailure = ferrorExpectOpenRefusal(frecordOpenConfinedRead(&recordRoot, &pathRefused));
            assert!(fbContainsRefusal(&errorFailure, ConfinedReadRefusal::OutsideRoot));
            assert_eq!(errorFailure.iBytesDelivered, 0);
        }
        let errorRoot = ferrorExpectOpenRefusal(frecordOpenConfinedRead(&recordRoot, &recordFixture.pathRoot));
        assert!(fbContainsRefusal(&errorRoot, ConfinedReadRefusal::RootIsNotAFile));
        let errorRelative = ferrorExpectOpenRefusal(frecordOpenConfinedRead(&recordRoot, Path::new("plain")));
        assert!(fbContainsRefusal(&errorRelative, ConfinedReadRefusal::OutsideRoot));
        recordFixture.fnRemove().unwrap();
    }

    #[test]
    fn fnKeepMissingPermissionAndNulErrorsDistinct() {
        let recordFixture = IntendedReadFixture::frecordCreate().unwrap();
        let recordRoot = recordFixture.frecordSelectRoot();
        for sName in ["missing", "missingParent/file"] {
            let errorFailure = ferrorExpectOpenRefusal(frecordOpenConfinedRead(&recordRoot, &recordFixture.pathRoot.join(sName)));
            assert!(errorFailure.listIssues.iter().any(|errorIssue| matches!(errorIssue, ConfinedReadIssue::Io { errorIo, .. } if errorIo.raw_os_error() == Some(libc::ENOENT))));
        }
        let pathPrivate = recordFixture.pathRoot.join("permission");
        fs::write(&pathPrivate, b"unreadable").unwrap();
        fs::set_permissions(&pathPrivate, Permissions::from_mode(0)).unwrap();
        let errorPermission = ferrorExpectOpenRefusal(frecordOpenConfinedRead(&recordRoot, &pathPrivate));
        assert!(errorPermission.listIssues.iter().any(|errorIssue| matches!(errorIssue, ConfinedReadIssue::Io { errorIo, .. } if matches!(errorIo.raw_os_error(), Some(libc::EACCES) | Some(libc::EPERM)))));
        fs::set_permissions(&pathPrivate, Permissions::from_mode(0o600)).unwrap();
        for baName in [b"bad\0name".as_slice(), b"bad\0name/../permission".as_slice()] {
            let pathNul = recordFixture.pathRoot.join(OsString::from_vec(baName.to_vec()));
            let errorNul = ferrorExpectOpenRefusal(frecordOpenConfinedRead(&recordRoot, &pathNul));
            assert!(matches!(errorNul.listIssues.first(), Some(ConfinedReadIssue::InputNul { .. })));
        }
        recordFixture.fnRemove().unwrap();
    }

    #[allow(unsafe_code)]
    fn fnCreateFixtureFifo(pathFifo: &Path) -> io::Result<()> {
        let sFifo = CString::new(pathFifo.as_os_str().as_bytes()).unwrap();
        // The test owns the atomic private directory; mkfifo transfers no descriptor.
        let iStatus = unsafe { libc::mkfifo(sFifo.as_ptr(), 0o600) };
        if iStatus == 0 { Ok(()) } else { Err(io::Error::last_os_error()) }
    }

    #[test]
    fn fnRejectDirectoriesAndFifosBeforeStreaming() {
        let recordFixture = IntendedReadFixture::frecordCreate().unwrap();
        let recordRoot = recordFixture.frecordSelectRoot();
        let pathDirectory = recordFixture.pathRoot.join("directory");
        fs::create_dir(&pathDirectory).unwrap();
        let pathFifo = recordFixture.pathRoot.join("fifo");
        fnCreateFixtureFifo(&pathFifo).unwrap();
        for pathRefused in [&pathDirectory, &pathFifo] {
            let errorFailure = ferrorExpectOpenRefusal(frecordOpenConfinedRead(&recordRoot, pathRefused));
            assert!(fbContainsRefusal(&errorFailure, ConfinedReadRefusal::NotRegular));
            assert_eq!(errorFailure.iBytesDelivered, 0);
        }
        recordFixture.fnRemove().unwrap();
    }

    #[test]
    fn fnKeepOpenedParentWhenItsSpellingIsReboundOutside() {
        let recordFixture = IntendedReadFixture::frecordCreate().unwrap();
        let recordRoot = recordFixture.frecordSelectRoot();
        let pathParent = recordFixture.pathRoot.join("parent");
        fs::create_dir(&pathParent).unwrap();
        fs::write(pathParent.join("file"), b"original inode").unwrap();
        fs::write(recordFixture.pathOutside.join("file"), b"outside replacement").unwrap();
        let pathRequested = pathParent.join("file");
        let (fileParent, sLeaf, iDevice, iInode) = ftOpenReadParent(&recordRoot, &pathRequested).unwrap();
        fs::rename(&pathParent, recordFixture.pathRoot.join("parked")).unwrap();
        symlink(&recordFixture.pathOutside, &pathParent).unwrap();
        let mut recordStream = match frecordOpenReadLeaf(&recordRoot, fileParent, sLeaf, &pathRequested, iDevice, iInode).unwrap() {
            ConfinedLeafRead::Opened(recordStream) => recordStream,
            ConfinedLeafRead::Link(_) => panic!("held parent unexpectedly changed to a link"),
        };
        assert_eq!(recordStream.foptionalbaReadNext().unwrap().unwrap(), b"original inode");
        assert!(recordStream.foptionalbaReadNext().unwrap().is_none());
        assert!(recordStream.fbCompletedSuccessfully());
        let errorNewWalk = ferrorExpectOpenRefusal(frecordOpenConfinedRead(&recordRoot, &pathRequested));
        assert!(fbContainsRefusal(&errorNewWalk, ConfinedReadRefusal::ParentSymlinkOrNotDirectory));
        recordFixture.fnRemove().unwrap();
    }

    #[test]
    fn fnReopenTheCurrentRootForEverySeparateRead() {
        let recordFixture = IntendedReadFixture::frecordCreate().unwrap();
        let recordRoot = recordFixture.frecordSelectRoot();
        let pathRequested = recordFixture.pathRoot.join("file");
        fs::write(&pathRequested, b"old root").unwrap();
        let (baBefore, recordBefore) = ftReadAll(&recordRoot, &pathRequested);
        fs::rename(&recordFixture.pathRoot, recordFixture.pathParent.join("previousRoot")).unwrap();
        DirBuilder::new().mode(0o700).create(&recordFixture.pathRoot).unwrap();
        fs::write(&pathRequested, b"fresh root").unwrap();
        let (baAfter, recordAfter) = ftReadAll(&recordRoot, &pathRequested);
        assert_eq!(baBefore, b"old root");
        assert_eq!(baAfter, b"fresh root");
        assert_ne!((recordBefore.iRootDevice, recordBefore.iRootInode), (recordAfter.iRootDevice, recordAfter.iRootInode));
        recordFixture.fnRemove().unwrap();
    }

    #[test]
    fn fnKeepOpenedFileIdentityAndRequireEofBeforeCompletion() {
        let recordFixture = IntendedReadFixture::frecordCreate().unwrap();
        let recordRoot = recordFixture.frecordSelectRoot();
        let pathRequested = recordFixture.pathRoot.join("file");
        fs::write(&pathRequested, b"opened bytes").unwrap();
        let mut recordStream = frecordOpenConfinedRead(&recordRoot, &pathRequested).unwrap();
        fs::rename(&pathRequested, recordFixture.pathRoot.join("previousFile")).unwrap();
        fs::write(&pathRequested, b"replacement").unwrap();
        assert_eq!(recordStream.foptionalbaReadNext().unwrap().unwrap(), b"opened bytes");
        assert!(!recordStream.fbCompletedSuccessfully());
        recordStream.fnClose().unwrap();
        assert!(!recordStream.fbCompletedSuccessfully());
        let errorClosed = recordStream.foptionalbaReadNext().unwrap_err();
        assert!(fbContainsRefusal(&errorClosed, ConfinedReadRefusal::ClosedBeforeEof));
        assert_eq!(errorClosed.iBytesDelivered, 12);
        let (baNext, _) = ftReadAll(&recordRoot, &pathRequested);
        assert_eq!(baNext, b"replacement");
        recordFixture.fnRemove().unwrap();
    }
}
