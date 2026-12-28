//! The locks that keep two operations on one container name apart. Whoever starts, stops, renames
//! or removes a container holds the first lock of its name meanwhile. A rebuild takes hours beside
//! the running container, so it holds a second one: starting and stopping go on, but nothing that
//! changes what the name stands for. Each holder looks at the other lock after taking its own, so
//! neither can slip past the other. Nobody waits. The files are never removed, because a lock on a
//! removed file excludes nobody. Python uses the same files, so the two versions exclude each other.
#![forbid(unsafe_code)]

use std::fs::{File, TryLockError};
use std::io::{self, Seek, Write};
use std::path::{Path, PathBuf};

use crate::durableFile::fnMakePrivateFolder;
use crate::ownedChild::foptionalsReadCurrentClaimIso;
use crate::pythonValues::fsRepresentPythonText;
use crate::rebuildLock::ffileOpenLock;
use crate::resourceAcquisition::fbIsValidResourceName;
use crate::resourceAcquisition::lifecycleLock::{fbaEncodeHolder, ftObserveBusyHolder, LIST_OPERATIONS};

const S_OPERATIONS: &str = "lifecycleLocks";
const S_REBUILDS: &str = "stagingLocks";
/// What must not happen to a name while it is being rebuilt.
const LIST_REFUSED_DURING_REBUILD: [&str; 11] = [
    "renamed", "deleted", "removed", "containerized", "returned to host mode", "promoted", "tagged", "switched", "reconciled", "repaired", "built",
];

/// A lock on a name. It is freed when this is dropped.
#[derive(Debug)]
#[must_use = "the lock is freed as soon as nothing holds it"]
pub(crate) struct NameLock { fileLock: File }

impl Drop for NameLock {
    // Closing the file would not free the lock while a program that is just being started still has it open.
    fn drop(&mut self) { let _ = self.fileLock.unlock(); }
}

/// Why a name was not locked.
#[derive(Debug, PartialEq)]
pub(crate) enum NameLockError {
    InvalidName(String),
    Busy { sOperation: &'static str, iHolderPid: u32, sMessage: String },
    Failed(String),
}

fn fpathNameLock(pathVaibify: &Path, sFolder: &str, sName: &str) -> Result<PathBuf, NameLockError> {
    if !fbIsValidResourceName(sName) { return Err(NameLockError::InvalidName(format!("Invalid project name for lock: {}", fsRepresentPythonText(sName)))); }
    Ok(pathVaibify.join(sFolder).join(format!("{sName}.lock")))
}

fn ferrorDescribe(pathLock: &Path, errorIo: &io::Error) -> NameLockError {
    NameLockError::Failed(format!("The lock {} could not be taken, so nothing was changed: {errorIo}", pathLock.display()))
}

fn ferrorDescribeRebuild(sName: &str) -> NameLockError {
    NameLockError::Busy { sOperation: "rebuilt", iHolderPid: 0, sMessage: format!("A rebuild of '{sName}' is in progress.") }
}

/// Open a lock file, and say whether its lock was free and is now held.
fn ftTryLock(pathLock: &Path) -> io::Result<(File, bool)> {
    if let Some(pathFolder) = pathLock.parent() { fnMakePrivateFolder(pathFolder)?; }
    let fileLock = ffileOpenLock(pathLock, true)?;
    match fileLock.try_lock() {
        Ok(()) => Ok((fileLock, true)),
        Err(TryLockError::WouldBlock) => Ok((fileLock, false)),
        Err(TryLockError::Error(errorIo)) => Err(errorIo),
    }
}

/// Whether a rebuild of this name is running. Two who ask here at the same time do not take each other for one. Python
/// can, and a rebuild that begins just then can be refused, so this must not be asked again and again.
pub(crate) fn fbIsBeingRebuilt(pathVaibify: &Path, sName: &str) -> Result<bool, NameLockError> {
    let pathLock = fpathNameLock(pathVaibify, S_REBUILDS, sName)?;
    let fileLock = match ffileOpenLock(&pathLock, false) {
        Err(errorIo) if errorIo.kind() == io::ErrorKind::NotFound => return Ok(false),
        resultFile => resultFile.map_err(|errorIo| ferrorDescribe(&pathLock, &errorIo))?,
    };
    match fileLock.try_lock_shared() {
        Ok(()) => { drop(NameLock { fileLock }); Ok(false) }
        Err(TryLockError::WouldBlock) => Ok(true),
        Err(TryLockError::Error(errorIo)) => Err(ferrorDescribe(&pathLock, &errorIo)),
    }
}

/// Lock a name for an operation, or say what is happening to it. The operation is given as others
/// will read it: "started", "renamed".
pub(crate) fn frecordLockName(pathVaibify: &Path, sName: &str, sOperation: &'static str) -> Result<NameLock, NameLockError> {
    // A misspelled word would skip the look at the rebuild lock.
    if !LIST_OPERATIONS.contains(&sOperation) { return Err(NameLockError::Failed(format!("'{sOperation}' is no operation that vaibify knows, so nothing was changed."))); }
    let pathLock = fpathNameLock(pathVaibify, S_OPERATIONS, sName)?;
    let (mut fileLock, bFree) = ftTryLock(&pathLock).map_err(|errorIo| ferrorDescribe(&pathLock, &errorIo))?;
    if !bFree {
        let (sHolding, iHolderPid) = ftObserveBusyHolder(&mut fileLock);
        return Err(NameLockError::Busy { sOperation: sHolding, iHolderPid, sMessage: format!("'{sName}' is being {sHolding} by another vaibify process; try again when it finishes.") });
    }
    let mut recordLock = NameLock { fileLock };
    if LIST_REFUSED_DURING_REBUILD.contains(&sOperation) && fbIsBeingRebuilt(pathVaibify, sName)? { return Err(ferrorDescribeRebuild(sName)); }
    let sStartedAt = foptionalsReadCurrentClaimIso().ok_or_else(|| NameLockError::Failed("The clock of this computer cannot be read, so nothing was changed.".into()))?;
    let baHolder = fbaEncodeHolder(std::process::id(), sOperation, sName, &sStartedAt);
    let fileHeld = &mut recordLock.fileLock;
    fileHeld.set_len(0).and_then(|()| fileHeld.rewind()).and_then(|()| fileHeld.write_all(&baHolder)).map_err(|errorIo| ferrorDescribe(&pathLock, &errorIo))?;
    Ok(recordLock)
}

/// Lock several names for one operation, or none of them. A name given twice is locked once.
pub(crate) fn flistLockNames(pathVaibify: &Path, saNames: &[&str], sOperation: &'static str) -> Result<Vec<NameLock>, NameLockError> {
    saNames.iter().enumerate().filter(|(iName, sName)| !saNames[..*iName].contains(sName))
        .map(|(_, sName)| frecordLockName(pathVaibify, sName, sOperation)).collect()
}

/// Refuse while something is happening to a name, for what changes nothing but must not begin meanwhile.
pub(crate) fn fnRefuseWhileBusy(pathVaibify: &Path, sName: &str) -> Result<(), NameLockError> {
    frecordLockName(pathVaibify, sName, "checked").map(drop)
}

/// Lock a name for a rebuild beside the running container, or say what is happening to it.
pub(crate) fn frecordLockForRebuild(pathVaibify: &Path, sName: &str) -> Result<NameLock, NameLockError> {
    let pathLock = fpathNameLock(pathVaibify, S_REBUILDS, sName)?;
    let (fileLock, bFree) = ftTryLock(&pathLock).map_err(|errorIo| ferrorDescribe(&pathLock, &errorIo))?;
    if !bFree { return Err(ferrorDescribeRebuild(sName)); }
    let recordLock = NameLock { fileLock };
    // The operation in progress may be moving the very images that the rebuild is about to write beside.
    fnRefuseWhileBusy(pathVaibify, sName)?;
    Ok(recordLock)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::{fs::Permissions, os::unix::fs::{symlink, MetadataExt, PermissionsExt}};

    fn fpathMakeFolder(sLabel: &str) -> PathBuf {
        let pathVaibify = std::env::temp_dir().join(format!("nameLocks-{}-{sLabel}", std::process::id()));
        let _ = std::fs::remove_dir_all(&pathVaibify);
        pathVaibify
    }

    fn ferrorExpect(sName: &str, sOperation: &'static str) -> NameLockError {
        NameLockError::Busy { sOperation, iHolderPid: std::process::id(), sMessage: format!("'{sName}' is being {sOperation} by another vaibify process; try again when it finishes.") }
    }

    #[test]
    fn fnAllowOneOperationOnANameAtATime() {
        let pathVaibify = fpathMakeFolder("one");
        let recordHeld = frecordLockName(&pathVaibify, "my project", "started").unwrap();
        assert_eq!(frecordLockName(&pathVaibify, "my project", "stopped").unwrap_err(), ferrorExpect("my project", "started"));
        assert_eq!(fnRefuseWhileBusy(&pathVaibify, "my project"), Err(ferrorExpect("my project", "started")));
        fnRefuseWhileBusy(&pathVaibify, "other").unwrap();
        let pathLock = pathVaibify.join("lifecycleLocks/my project.lock");
        assert_eq!((std::fs::metadata(&pathLock).unwrap().mode() & 0o777, std::fs::metadata(pathLock.parent().unwrap()).unwrap().mode() & 0o777), (0o600, 0o700));
        let sContent = std::fs::read_to_string(&pathLock).unwrap();
        assert!(sContent.starts_with(&format!("{{\n  \"iPid\": {},\n  \"sOperation\": \"started\",\n  \"sStartedIso\": \"20", std::process::id())), "{sContent}");
        assert!(sContent.ends_with("\",\n  \"sProjectName\": \"my project\"\n}"), "{sContent}");
        // A program that is just being started shares the open file for a moment.
        let fileShared = recordHeld.fileLock.try_clone().unwrap();
        drop(recordHeld);
        assert!(pathLock.exists());
        drop(frecordLockName(&pathVaibify, "my project", "stopped").unwrap());
        drop(fileShared);
        // Nothing of a longer text stays behind the new one.
        std::fs::write(&pathLock, "x".repeat(999)).unwrap();
        fnRefuseWhileBusy(&pathVaibify, "my project").unwrap();
        assert!(std::fs::read_to_string(&pathLock).unwrap().ends_with("\"my project\"\n}"));
        std::fs::remove_dir_all(pathVaibify).unwrap();
    }

    #[test]
    fn fnKeepARebuildApartFromWhatChangesTheName() {
        let pathVaibify = fpathMakeFolder("rebuild");
        assert_eq!(fbIsBeingRebuilt(&pathVaibify, "a"), Ok(false));
        assert!(!pathVaibify.exists());
        let recordRebuild = frecordLockForRebuild(&pathVaibify, "a").unwrap();
        assert_eq!((fbIsBeingRebuilt(&pathVaibify, "a"), fbIsBeingRebuilt(&pathVaibify, "b")), (Ok(true), Ok(false)));
        assert!(!pathVaibify.join("stagingLocks/b.lock").exists());
        assert_eq!(frecordLockForRebuild(&pathVaibify, "a").unwrap_err(), ferrorDescribeRebuild("a"));
        for sOperation in ["renamed", "deleted", "removed", "containerized", "returned to host mode", "promoted", "tagged", "switched", "reconciled", "repaired", "built"] {
            assert_eq!(frecordLockName(&pathVaibify, "a", sOperation).unwrap_err(), ferrorDescribeRebuild("a"));
            drop(frecordLockName(&pathVaibify, "b", sOperation).unwrap());
        }
        // The refused operations hold nothing, and starting and stopping go on.
        for sOperation in ["started", "stopped", "destroyed", "pinned", "config-patch"] { drop(frecordLockName(&pathVaibify, "a", sOperation).unwrap()); }
        drop(recordRebuild);
        let fileAsked = File::open(pathVaibify.join("stagingLocks/a.lock")).unwrap();
        fileAsked.try_lock_shared().unwrap();
        assert_eq!(fbIsBeingRebuilt(&pathVaibify, "a"), Ok(false));
        fileAsked.unlock().unwrap();
        let recordRename = frecordLockName(&pathVaibify, "a", "renamed").unwrap();
        assert_eq!(frecordLockForRebuild(&pathVaibify, "a").unwrap_err(), ferrorExpect("a", "renamed"));
        assert_eq!(fbIsBeingRebuilt(&pathVaibify, "a"), Ok(false));
        drop(recordRename);
        drop(frecordLockForRebuild(&pathVaibify, "a").unwrap());
        std::fs::remove_dir_all(pathVaibify).unwrap();
    }

    #[test]
    fn fnLockAllNamesOrNone() {
        let pathVaibify = fpathMakeFolder("several");
        let listHeld = flistLockNames(&pathVaibify, &["old", "new", "old"], "renamed").unwrap();
        assert_eq!(listHeld.len(), 2);
        assert_eq!(flistLockNames(&pathVaibify, &["free", "new"], "promoted").unwrap_err(), ferrorExpect("new", "renamed"));
        fnRefuseWhileBusy(&pathVaibify, "free").unwrap();
        drop(listHeld);
        for sName in ["old", "new"] { fnRefuseWhileBusy(&pathVaibify, sName).unwrap(); }
        std::fs::remove_dir_all(pathVaibify).unwrap();
    }

    #[test]
    fn fnRefuseWhatCannotBeLocked() {
        let pathVaibify = fpathMakeFolder("refused");
        assert!(matches!(frecordLockName(&pathVaibify, "a", "rename"), Err(NameLockError::Failed(_))));
        for sName in ["", "..", "a/b", ".a", "a\n"] {
            let errorName = NameLockError::InvalidName(format!("Invalid project name for lock: {}", fsRepresentPythonText(sName)));
            assert_eq!(frecordLockName(&pathVaibify, sName, "started").unwrap_err(), errorName);
            assert_eq!(frecordLockForRebuild(&pathVaibify, sName).unwrap_err(), errorName);
            assert_eq!(fbIsBeingRebuilt(&pathVaibify, sName), Err(errorName));
        }
        assert!(!pathVaibify.exists());
        // What another program wrote into the file is not repeated.
        let recordHeld = frecordLockName(&pathVaibify, "a", "started").unwrap();
        for sContent in ["", "{", "[1]", r#"{"iPid": -4, "sOperation": "eaten"}"#] {
            std::fs::write(pathVaibify.join("lifecycleLocks/a.lock"), sContent).unwrap();
            assert!(matches!(frecordLockName(&pathVaibify, "a", "stopped"), Err(NameLockError::Busy { sOperation: "changed", iHolderPid: 0, .. })), "{sContent}");
        }
        drop(recordHeld);
        // A link instead of a lock is never followed, not even to ask whether a rebuild runs.
        std::fs::create_dir_all(pathVaibify.join("stagingLocks")).unwrap();
        std::fs::set_permissions(pathVaibify.join("stagingLocks"), Permissions::from_mode(0o755)).unwrap();
        symlink(pathVaibify.join("elsewhere"), pathVaibify.join("lifecycleLocks/b.lock")).unwrap();
        symlink(pathVaibify.join("elsewhere"), pathVaibify.join("stagingLocks/a.lock")).unwrap();
        assert!(matches!(frecordLockName(&pathVaibify, "b", "started"), Err(NameLockError::Failed(_))));
        assert!(matches!(frecordLockName(&pathVaibify, "a", "renamed"), Err(NameLockError::Failed(_))));
        assert!(matches!(frecordLockForRebuild(&pathVaibify, "a"), Err(NameLockError::Failed(_))));
        drop(frecordLockName(&pathVaibify, "a", "started").unwrap());
        assert!(!pathVaibify.join("elsewhere").exists());
        assert_eq!(std::fs::metadata(pathVaibify.join("stagingLocks")).unwrap().mode() & 0o777, 0o700);
        std::fs::remove_dir_all(pathVaibify).unwrap();
    }
}
