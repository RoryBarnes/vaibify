//! Prepared journal snapshots under one parent-admitted canonical resource lease.
#![deny(unsafe_code)]

use std::ffi::CString;
use std::fs::File;
use std::io::{self, Write};
use std::os::unix::ffi::OsStrExt;
use std::path::{Path, PathBuf};
use vaibify_domain::operationJournal::{fjournalValidateDecodedJournal, DecodedJournalValue, JournalReadRefusal};
use crate::journalDiskCapture::{ftOpenFreshRoot, operatingSystem as diskSystem, JournalDiskLeaf, JournalDiskReadFailure};
use crate::journalJsonEncoding::{fbaEncodeJournalJsonValue, JournalJsonEncodeError};
use crate::journalJsonNumber::JournalIntegerDigitPolicy;
use crate::journalResourceLease::{JournalResourceError, JournalResourceLease};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum JournalStoreStage {
    UnlinkTemporary, CreateTemporary, WriteTemporary, FlushTemporary,
    SyncTemporary, CloseTemporary, ReplaceTarget, DeleteTarget, SyncDirectory, CloseDirectory,
}

#[derive(Debug)]
pub(crate) struct JournalStoreIoIssue {
    pub recordStage: JournalStoreStage,
    pub pathOperand: PathBuf,
    pub errorIo: io::Error,
    pub optionaliUncertainDescriptor: Option<i32>,
}

#[derive(Debug, Default)]
pub(crate) struct JournalStoreReceipt {
    pub bTemporaryCreated: bool,
    pub iWrittenBytes: usize,
    pub bPublished: bool,
    pub bDeletionAttempted: bool,
    pub optionalbTargetAbsentAtUnlink: Option<bool>,
    pub bDirectorySyncAttempted: bool,
    pub bDirectorySyncSucceeded: bool,
    pub listSuppressedIoIssues: Vec<JournalStoreIoIssue>,
}

#[derive(Debug)]
pub(crate) struct JournalStoreFailure {
    pub recordObserved: JournalStoreReceipt,
    pub listIoIssues: Vec<JournalStoreIoIssue>,
}

#[derive(Debug)]
pub(crate) enum JournalStoreError {
    Admission(JournalResourceError),
    Domain(JournalReadRefusal),
    Encoding(JournalJsonEncodeError),
    OpenRoot(JournalDiskReadFailure),
    RootChanged { tExpectedRoot: (u64, u64), tObservedRoot: (u64, u64), listCloseIssues: Vec<JournalStoreIoIssue> },
    InvalidTemporaryName { listCloseIssues: Vec<JournalStoreIoIssue> },
    Io(JournalStoreFailure),
}

struct PreparedJournalSnapshot {
    bEmpty: bool,
    baEncoded: Vec<u8>,
}

impl PreparedJournalSnapshot {
    fn frecordPrepare(
        jsonPayload: &DecodedJournalValue, recordPolicy: JournalIntegerDigitPolicy,
    ) -> Result<Self, JournalStoreError> {
        let journalValidated = fjournalValidateDecodedJournal(jsonPayload).map_err(JournalStoreError::Domain)?;
        let bEmpty = journalValidated.flistBorrowOperations().is_empty();
        let baEncoded = if bEmpty { Vec::new() }
            else { fbaEncodeJournalJsonValue(jsonPayload, recordPolicy).map_err(JournalStoreError::Encoding)? };
        Ok(Self { bEmpty, baEncoded })
    }
}

fn ferrorIoIssue(
    recordStage: JournalStoreStage, pathOperand: &Path, errorIo: io::Error,
) -> JournalStoreIoIssue {
    JournalStoreIoIssue { recordStage, pathOperand: pathOperand.to_path_buf(), errorIo,
        optionaliUncertainDescriptor: None }
}

fn fnCloseStoreFile(
    fileOwned: File, recordStage: JournalStoreStage, pathOperand: &Path,
    listIssues: &mut Vec<JournalStoreIoIssue>,
) {
    if let Err((errorIo, iDescriptor)) = diskSystem::fnCloseFile(fileOwned) {
        listIssues.push(JournalStoreIoIssue { recordStage, pathOperand: pathOperand.to_path_buf(), errorIo,
            optionaliUncertainDescriptor: Some(iDescriptor) });
    }
}

fn fbUnlinkQuietly(
    fileRoot: &File, sLeaf: &CString, recordStage: JournalStoreStage,
    pathOperand: &Path, recordObserved: &mut JournalStoreReceipt,
) -> bool {
    match operatingSystem::fnUnlinkAt(fileRoot, sLeaf) {
        Ok(()) => true,
        Err(errorIo) if errorIo.kind() == io::ErrorKind::NotFound => true,
        Err(errorIo) => {
            recordObserved.listSuppressedIoIssues.push(ferrorIoIssue(recordStage, pathOperand, errorIo));
            false
        }
    }
}

fn fnWriteTemporary(
    fileTemporary: &mut File, baContent: &[u8], pathTemporary: &Path,
    recordObserved: &mut JournalStoreReceipt,
) -> Result<(), JournalStoreIoIssue> {
    while recordObserved.iWrittenBytes < baContent.len() {
        match fileTemporary.write(&baContent[recordObserved.iWrittenBytes..]) {
            Ok(0) => return Err(ferrorIoIssue(JournalStoreStage::WriteTemporary, pathTemporary,
                io::Error::from(io::ErrorKind::WriteZero))),
            Ok(iWritten) => recordObserved.iWrittenBytes += iWritten,
            Err(errorIo) if errorIo.kind() == io::ErrorKind::Interrupted => continue,
            Err(errorIo) => return Err(ferrorIoIssue(JournalStoreStage::WriteTemporary, pathTemporary, errorIo)),
        }
    }
    fileTemporary.flush().map_err(|errorIo|
        ferrorIoIssue(JournalStoreStage::FlushTemporary, pathTemporary, errorIo))?;
    fileTemporary.sync_all().map_err(|errorIo|
        ferrorIoIssue(JournalStoreStage::SyncTemporary, pathTemporary, errorIo))
}

fn frecordPublishPrepared(
    recordLease: &mut JournalResourceLease, recordPrepared: PreparedJournalSnapshot,
) -> Result<JournalStoreReceipt, JournalStoreError> {
    if let Err(errorAdmission) = recordLease.fnRevalidate() {
        recordLease.fnMarkWriteUncertain();
        return Err(JournalStoreError::Admission(errorAdmission));
    }
    let recordRoot = recordLease.frecordBorrowRoot();
    let recordLeaf = recordLease.frecordBorrowLeaf();
    let pathRoot = recordRoot.fpathBorrowRoot().to_path_buf();
    let sTarget = recordLeaf.fsBorrowNativeName().clone();
    let pathTarget = pathRoot.join(recordLeaf.fsBorrowName());
    let (fileRoot, iDevice, iInode) = match ftOpenFreshRoot(recordRoot, &pathTarget) {
        Ok(tRoot) => tRoot,
        Err(errorRead) => {
            recordLease.fnMarkWriteUncertain();
            return Err(JournalStoreError::OpenRoot(errorRead));
        }
    };
    if (iDevice, iInode) != recordLease.ftBorrowRootIdentity() {
        let mut listIoIssues = Vec::new();
        fnCloseStoreFile(fileRoot, JournalStoreStage::CloseDirectory, &pathTarget, &mut listIoIssues);
        recordLease.fnMarkWriteUncertain();
        return Err(JournalStoreError::RootChanged { tExpectedRoot: recordLease.ftBorrowRootIdentity(),
            tObservedRoot: (iDevice, iInode), listCloseIssues: listIoIssues });
    }
    let mut recordObserved = JournalStoreReceipt::default();
    let mut listIoIssues = Vec::new();
    if recordPrepared.bEmpty {
        recordLease.fnMarkWriteUncertain();
        recordObserved.bDeletionAttempted = true;
        let bAbsent = fbUnlinkQuietly(&fileRoot, &sTarget,
            JournalStoreStage::DeleteTarget, &pathTarget, &mut recordObserved);
        recordObserved.optionalbTargetAbsentAtUnlink = if bAbsent { Some(true) } else { None };
        fnCloseStoreFile(fileRoot, JournalStoreStage::CloseDirectory, &pathTarget, &mut listIoIssues);
        if listIoIssues.is_empty() {
            recordLease.fnMarkWriteConclusive();
            return Ok(recordObserved);
        }
        recordLease.fnMarkWriteUncertain();
        return Err(JournalStoreError::Io(JournalStoreFailure { recordObserved, listIoIssues }));
    }
    let mut baTemporary = sTarget.as_bytes().to_vec();
    baTemporary.extend_from_slice(format!(".partialWrite.{}", std::process::id()).as_bytes());
    // The validated leaf and fixed ASCII suffix contain no NUL.
    let sTemporary = match CString::new(baTemporary) {
        Ok(sTemporary) => sTemporary,
        Err(_) => {
            fnCloseStoreFile(fileRoot, JournalStoreStage::CloseDirectory, &pathTarget, &mut listIoIssues);
            recordLease.fnMarkWriteUncertain();
            return Err(JournalStoreError::InvalidTemporaryName { listCloseIssues: listIoIssues });
        }
    };
    let pathTemporary = pathRoot.join(
        std::ffi::OsStr::from_bytes(sTemporary.as_bytes()));
    recordLease.fnMarkWriteUncertain();
    let _ = fbUnlinkQuietly(&fileRoot, &sTemporary, JournalStoreStage::UnlinkTemporary,
        &pathTemporary, &mut recordObserved);
    match operatingSystem::ffileCreateExclusive(&fileRoot, &sTemporary) {
        Ok(mut fileTemporary) => {
            recordObserved.bTemporaryCreated = true;
            if let Err(errorWrite) = fnWriteTemporary(&mut fileTemporary, &recordPrepared.baEncoded,
                &pathTemporary, &mut recordObserved)
            {
                listIoIssues.push(errorWrite);
            }
            fnCloseStoreFile(fileTemporary, JournalStoreStage::CloseTemporary, &pathTemporary, &mut listIoIssues);
        }
        Err(errorIo) => listIoIssues.push(ferrorIoIssue(JournalStoreStage::CreateTemporary, &pathTemporary, errorIo)),
    }
    if listIoIssues.is_empty() {
        match operatingSystem::fnReplaceAt(&fileRoot, &sTemporary, &sTarget) {
            Ok(()) => recordObserved.bPublished = true,
            Err(errorIo) => listIoIssues.push(ferrorIoIssue(JournalStoreStage::ReplaceTarget, &pathTarget, errorIo)),
        }
    }
    if !listIoIssues.is_empty() {
        let _ = fbUnlinkQuietly(&fileRoot, &sTemporary, JournalStoreStage::UnlinkTemporary,
            &pathTemporary, &mut recordObserved);
    } else {
        recordObserved.bDirectorySyncAttempted = true;
        match fileRoot.sync_all() {
            Ok(()) => recordObserved.bDirectorySyncSucceeded = true,
            Err(errorIo) => recordObserved.listSuppressedIoIssues.push(
                ferrorIoIssue(JournalStoreStage::SyncDirectory, &pathTarget, errorIo)),
        }
    }
    fnCloseStoreFile(fileRoot, JournalStoreStage::CloseDirectory, &pathTarget, &mut listIoIssues);
    if listIoIssues.is_empty() {
        recordLease.fnMarkWriteConclusive();
        Ok(recordObserved)
    } else {
        Err(JournalStoreError::Io(JournalStoreFailure { recordObserved, listIoIssues }))
    }
}

/// Native persistence only; no caller can obtain a lease by presenting paths/markers.
pub(crate) fn frecordStoreJournalSnapshot(
    recordLease: &mut JournalResourceLease, jsonPayload: &DecodedJournalValue,
    recordPolicy: JournalIntegerDigitPolicy,
) -> Result<JournalStoreReceipt, JournalStoreError> {
    if let Err(errorAdmission) = recordLease.fnRevalidate() {
        recordLease.fnMarkWriteUncertain();
        return Err(JournalStoreError::Admission(errorAdmission));
    }
    let recordPrepared = PreparedJournalSnapshot::frecordPrepare(jsonPayload, recordPolicy)?;
    frecordPublishPrepared(recordLease, recordPrepared)
}

/// Create only an absent validated leaf under an already verified directory handle.
pub(crate) fn ffileCreateExclusiveLeaf(fileRoot: &File, recordLeaf: &JournalDiskLeaf) -> io::Result<File> {
    operatingSystem::ffileCreateExclusive(fileRoot, recordLeaf.fsBorrowNativeName())
}

#[allow(unsafe_code)]
mod operatingSystem {
    use std::ffi::CString;
    use std::fs::File;
    use std::io;
    use std::os::fd::{AsRawFd, FromRawFd};

    pub(super) fn ffileCreateExclusive(fileRoot: &File, sLeaf: &CString) -> io::Result<File> {
        // File remains live; CString is terminated. Only a new nofollow0600 leaf is admitted.
        let iDescriptor = unsafe { libc::openat(fileRoot.as_raw_fd(), sLeaf.as_ptr(),
            libc::O_WRONLY | libc::O_CREAT | libc::O_EXCL | libc::O_NOFOLLOW | libc::O_CLOEXEC,
            0o600 as libc::c_uint) };
        if iDescriptor < 0 { Err(io::Error::last_os_error()) }
        else {
            // A successful exclusive open transfers this fresh descriptor exactly once.
            Ok(unsafe { File::from_raw_fd(iDescriptor) })
        }
    }

    pub(super) fn fnUnlinkAt(fileRoot: &File, sLeaf: &CString) -> io::Result<()> {
        // No directory removal and no symlink target traversal; ownership stays with File.
        if unsafe { libc::unlinkat(fileRoot.as_raw_fd(), sLeaf.as_ptr(), 0) } == 0 { Ok(()) }
        else { Err(io::Error::last_os_error()) }
    }

    pub(super) fn fnReplaceAt(fileRoot: &File, sOld: &CString, sNew: &CString) -> io::Result<()> {
        // Both names are validated leaves under the same live verified directory descriptor.
        if unsafe { libc::renameat(fileRoot.as_raw_fd(), sOld.as_ptr(), fileRoot.as_raw_fd(), sNew.as_ptr()) } == 0 { Ok(()) }
        else { Err(io::Error::last_os_error()) }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use std::os::unix::fs::{symlink, PermissionsExt};
    use crate::journalDiskCapture::{frecordReadJournalSnapshot, JournalDiskCapture, JournalDiskSnapshot};
    use crate::journalJsonValue::fjsonDecodeJournalJsonValue;
    use crate::journalResourceLease::fixtures::JournalMutationFixture;
    use crate::journalResourceLease::JournalResourceRefusal;
    use crate::journalSnapshotClassification::{JournalCaptureOutcome, JournalJsonDiagnosticProfile};

    const BA_INPUT: &[u8] = br#"{"iSchemaVersion":1,"sContainerName":"fixture-owner","dictOperations":{"operation-one":{"sState":"PREPARED","sKind":"run","sTarget":"artifact","sPreparedIso":"literal-case"}}}"#;
    const BA_EXPECTED: &[u8] = b"{\n  \"dictOperations\": {\n    \"operation-one\": {\n      \"sKind\": \"run\",\n      \"sPreparedIso\": \"literal-case\",\n      \"sState\": \"PREPARED\",\n      \"sTarget\": \"artifact\"\n    }\n  },\n  \"iSchemaVersion\": 1,\n  \"sContainerName\": \"fixture-owner\"\n}";
    const BA_EMPTY: &[u8] = br#"{"iSchemaVersion":1,"dictOperations":{}}"#;

    fn frecordPolicy() -> JournalIntegerDigitPolicy {
        JournalIntegerDigitPolicy::frecordCreate(0).unwrap()
    }

    fn fjsonPayload(baInput: &[u8]) -> DecodedJournalValue {
        fjsonDecodeJournalJsonValue(baInput, frecordPolicy()).unwrap()
    }

    #[test]
    fn fnPersistExactPythonReferenceBytesAndKeepTheCanonicalLeaseLive() {
        let recordReference = JournalMutationFixture::frecordCreate();
        assert_eq!(recordReference.fbaWritePythonReference(), BA_EXPECTED);
        recordReference.fnRemove();
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut recordLease = recordFixture.frecordAcquire().unwrap();
        let recordObserved = frecordStoreJournalSnapshot(&mut recordLease, &fjsonPayload(BA_INPUT), frecordPolicy()).unwrap();
        assert!(recordObserved.bPublished);
        assert!(recordObserved.bTemporaryCreated);
        assert_eq!(recordObserved.iWrittenBytes, BA_EXPECTED.len());
        let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
        assert_eq!(fs::read(&pathJournal).unwrap(), BA_EXPECTED);
        assert_eq!(fs::metadata(&pathJournal).unwrap().permissions().mode() & 0o777, 0o600);
        assert_ne!(BA_EXPECTED.last(), Some(&b'\n'));
        match frecordReadJournalSnapshot(recordLease.frecordBorrowRoot(), recordLease.frecordBorrowLeaf(),
            frecordPolicy(), JournalJsonDiagnosticProfile::Cpython313Plus)
        {
            JournalDiskSnapshot::Classified { recordCapture, .. } => {
                assert_eq!(recordCapture.fbaBorrowCapturedBytes(), BA_EXPECTED);
                assert!(matches!(recordCapture.frecordBorrowOutcome(), JournalCaptureOutcome::Valid(_)));
                assert_eq!(recordCapture.fsBorrowRawSha256(),
                    vaibify_runtime::journalBridge::fsComputeJournalBytesSha256(BA_EXPECTED));
            }
            _ => panic!("stored bytes did not pass the real read/classification boundary"),
        }
        recordLease.fnRevalidate().unwrap();
        recordLease.fnRelease().unwrap();
        recordFixture.fnRemove();
    }

    #[test]
    fn fnReplaceThenQuietlyDeleteUnderTheSameLiveOwner() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut recordLease = recordFixture.frecordAcquire().unwrap();
        frecordStoreJournalSnapshot(&mut recordLease, &fjsonPayload(BA_INPUT), frecordPolicy()).unwrap();
        let sLater = String::from_utf8(BA_INPUT.to_vec()).unwrap().replace("artifact", "later-artifact");
        frecordStoreJournalSnapshot(&mut recordLease, &fjsonPayload(sLater.as_bytes()), frecordPolicy()).unwrap();
        let pathJournal = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
        assert_eq!(fs::read(&pathJournal).unwrap(),
            String::from_utf8(BA_EXPECTED.to_vec()).unwrap().replace("artifact", "later-artifact").as_bytes());
        for _ in 0..2 {
            let recordDeleted = frecordStoreJournalSnapshot(&mut recordLease, &fjsonPayload(BA_EMPTY), frecordPolicy()).unwrap();
            assert!(recordDeleted.bDeletionAttempted);
            assert!(!recordDeleted.bTemporaryCreated);
            assert!(!recordDeleted.bDirectorySyncAttempted);
            assert_eq!(recordDeleted.optionalbTargetAbsentAtUnlink, Some(true));
            assert!(!pathJournal.exists());
        }
        recordLease.fnRelease().unwrap();
        recordFixture.fnRemove();
    }

    #[test]
    fn fnDoNotTurnTheReadCaptureLimitIntoAWriteLimit() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut recordLease = recordFixture.frecordAcquire().unwrap();
        let mut dictOperations = serde_json::Map::new();
        for iIndex in 0..128 {
            dictOperations.insert(format!("operation-{iIndex}"), serde_json::json!({
                "sState": "PREPARED", "sKind": "k".repeat(512), "sTarget": "t".repeat(512),
                "sPreparedIso": "p".repeat(512), "sNote": "n".repeat(512)}));
        }
        let baInput = serde_json::to_vec(&serde_json::json!({
            "iSchemaVersion":1, "dictOperations":dictOperations})).unwrap();
        let jsonPayload = fjsonPayload(&baInput);
        let baExpected = fbaEncodeJournalJsonValue(&jsonPayload, frecordPolicy()).unwrap();
        assert!(baExpected.len() > 262144);
        let recordObserved = frecordStoreJournalSnapshot(&mut recordLease, &jsonPayload, frecordPolicy()).unwrap();
        assert_eq!(recordObserved.iWrittenBytes, baExpected.len());
        assert_eq!(fs::read(recordFixture.pathControl.join("journal/fixture-owner.operationJournal")).unwrap(), baExpected);
        assert!(matches!(frecordReadJournalSnapshot(recordLease.frecordBorrowRoot(), recordLease.frecordBorrowLeaf(),
            frecordPolicy(), JournalJsonDiagnosticProfile::Cpython313Plus),
            JournalDiskSnapshot::Unclassified(JournalDiskCapture::Oversized { .. })));
        recordLease.fnRelease().unwrap();
        recordFixture.fnRemove();
    }

    #[test]
    fn fnQuietlyRemoveTheTemporarySymlinkWithoutTouchingItsOutsideTarget() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut recordLease = recordFixture.frecordAcquire().unwrap();
        let pathOutside = recordFixture.pathControl.join("outside-content");
        fs::write(&pathOutside, b"outside must remain exact").unwrap();
        let pathTemporary = recordFixture.pathControl.join(format!(
            "journal/fixture-owner.operationJournal.partialWrite.{}", std::process::id()));
        symlink(&pathOutside, &pathTemporary).unwrap();
        frecordStoreJournalSnapshot(&mut recordLease, &fjsonPayload(BA_INPUT), frecordPolicy()).unwrap();
        assert_eq!(fs::read(&pathOutside).unwrap(), b"outside must remain exact");
        assert!(!pathTemporary.exists());
        recordLease.fnRelease().unwrap();
        recordFixture.fnRemove();
    }

    #[test]
    fn fnKeepRealRenameFailureAndCleanupSeparateFromSettlement() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut recordLease = recordFixture.frecordAcquire().unwrap();
        let pathTarget = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
        fs::create_dir(&pathTarget).unwrap();
        let errorWrite = frecordStoreJournalSnapshot(&mut recordLease, &fjsonPayload(BA_INPUT), frecordPolicy()).unwrap_err();
        match errorWrite {
            JournalStoreError::Io(errorFailure) => {
                assert!(errorFailure.recordObserved.bTemporaryCreated);
                assert!(!errorFailure.recordObserved.bPublished);
                assert_eq!(errorFailure.listIoIssues[0].recordStage, JournalStoreStage::ReplaceTarget);
                assert!(errorFailure.listIoIssues[0].errorIo.raw_os_error().is_some());
            }
            _ => panic!("expected real rename errno"),
        }
        assert!(pathTarget.is_dir());
        assert_eq!(fs::read_dir(recordFixture.pathControl.join("journal")).unwrap().count(), 1);
        assert_eq!(recordLease.fnRevalidate().unwrap_err().optionalerrorRefusal,
            Some(JournalResourceRefusal::WriteUncertain));
        recordFixture.fnDisposeUncertainLease(recordLease);
        recordFixture.fnRemove();
    }

    #[test]
    fn fnKeepQuietDeletionFailureVisibleWithoutClaimingAbsence() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut recordLease = recordFixture.frecordAcquire().unwrap();
        let pathTarget = recordFixture.pathControl.join("journal/fixture-owner.operationJournal");
        fs::create_dir(&pathTarget).unwrap();
        let recordObserved = frecordStoreJournalSnapshot(&mut recordLease, &fjsonPayload(BA_EMPTY), frecordPolicy()).unwrap();
        assert_eq!(recordObserved.optionalbTargetAbsentAtUnlink, None);
        assert_eq!(recordObserved.listSuppressedIoIssues.len(), 1);
        assert_eq!(recordObserved.listSuppressedIoIssues[0].recordStage, JournalStoreStage::DeleteTarget);
        assert!(pathTarget.is_dir());
        recordLease.fnRelease().unwrap();
        recordFixture.fnRemove();
    }

    #[test]
    fn fnRefuseInvalidPayloadBeforeCreatingAnyJournalOrTemporaryFile() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut recordLease = recordFixture.frecordAcquire().unwrap();
        assert!(matches!(frecordStoreJournalSnapshot(&mut recordLease, &fjsonPayload(b"null"), frecordPolicy()),
            Err(JournalStoreError::Domain(_))));
        assert!(fs::read_dir(recordFixture.pathControl.join("journal")).unwrap().next().is_none());
        recordLease.fnRevalidate().unwrap();
        recordLease.fnRelease().unwrap();
        recordFixture.fnRemove();
    }
}
