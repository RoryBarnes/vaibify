//! The lock that allows one rebuild of a project at a time, for each name it is given. A rebuild removes the containers
//! that an earlier one left behind, and could not tell them from those of a running one. The
//! system frees the lock when the process that holds it ends, however it ends. Python uses the
//! same files, so the two exclude each other.
#![forbid(unsafe_code)]

use std::fs::{DirBuilder, File, OpenOptions};
use std::io;
use std::os::unix::fs::{DirBuilderExt, MetadataExt, OpenOptionsExt};
use std::path::{Path, PathBuf};
use vaibify_runtime::journalBridge::fsComputeJournalBytesSha256;
use crate::dockerContainerRead::fbIsLowercaseHexIdentifier;
use crate::imageDeposit::fsTrim;
use crate::journalResourceLease::operatingSystem::fnAcquireCanonicalLock;

const I_ATTEMPTS: usize = 3;

/// The lock while it is held. Dropping it removes the file and then frees the lock.
#[derive(Debug)]
#[must_use = "the lock is freed as soon as nothing holds it"]
pub(crate) struct RebuildLock { fileLock: File, pathLock: PathBuf }

impl Drop for RebuildLock {
    fn drop(&mut self) {
        // The file goes while the lock is still held, so that nobody else can hold it meanwhile.
        if fbIsStillThePath(&self.fileLock, &self.pathLock) { let _ = std::fs::remove_file(&self.pathLock); }
    }
}

/// Name the lock file of a project. The name is hashed because it can be any text.
fn fsNameLockFile(sResource: &str) -> String { format!("shadow-{}.lock", &fsComputeJournalBytesSha256(sResource.as_bytes())[..16]) }

fn fbNamesRebuildLock(sName: &str) -> bool { sName.strip_prefix("shadow-").and_then(|sRest| sRest.strip_suffix(".lock")).is_some_and(|sDigest| fbIsLowercaseHexIdentifier(sDigest, 16)) }

pub(crate) fn ffileOpenLock(pathLock: &Path, bCreate: bool) -> io::Result<File> {
    OpenOptions::new().read(true).write(true).create(bCreate).truncate(false).mode(0o600).custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK | libc::O_CLOEXEC).open(pathLock)
}

/// Whether the open file is still the one at the path. A lock on a file that was removed in
/// between would exclude nobody.
pub(crate) fn fbIsStillThePath(fileLock: &File, pathLock: &Path) -> bool {
    let (Ok(recordOpen), Ok(recordNamed)) = (fileLock.metadata(), std::fs::symlink_metadata(pathLock)) else { return false };
    (recordOpen.ino(), recordOpen.dev()) == (recordNamed.ino(), recordNamed.dev())
}

/// Take the lock of a project, or say why not. It never waits, because the rebuild that holds
/// it can take hours.
pub(crate) fn frecordTakeRebuildLock(pathFolder: &Path, sResource: &str) -> Result<RebuildLock, String> {
    // Containers without a name are removed by every rebuild, whichever lock it holds.
    if fsTrim(sResource).is_empty() { return Err("The project has no name, so nothing was started.".into()); }
    let pathLock = pathFolder.join(fsNameLockFile(sResource));
    let fsDescribeError = |errorIo: io::Error| format!("The lock of the rebuild, {}, could not be taken ({errorIo}), so nothing was started.", pathLock.display());
    DirBuilder::new().recursive(true).mode(0o700).create(pathFolder).map_err(fsDescribeError)?;
    for _ in 0..I_ATTEMPTS {
        let fileLock = ffileOpenLock(&pathLock, true).map_err(fsDescribeError)?;
        match fnAcquireCanonicalLock(&fileLock) {
            Ok(()) => {}
            Err(errorIo) if errorIo.kind() == io::ErrorKind::WouldBlock => return Err("Another shadow rerun for this project is live on this machine. Two reruns of one repository would sweep each other's containers; wait for the running one to finish.".into()),
            Err(errorIo) => return Err(fsDescribeError(errorIo)),
        }
        if fbIsStillThePath(&fileLock, &pathLock) { return Ok(RebuildLock { fileLock, pathLock }); }
    }
    Err("The shadow lane lock file kept being replaced while this rerun tried to take it; try again in a moment.".into())
}

/// Delete the lock files of rebuilds that nobody holds, and say how many. A file that is not
/// empty, is a link or has another name is left alone.
pub(crate) fn fiRemoveFreeLocks(pathFolder: &Path) -> io::Result<usize> {
    let iterEntries = match std::fs::read_dir(pathFolder) {
        Err(errorIo) if errorIo.kind() == io::ErrorKind::NotFound => return Ok(0),
        resultEntries => resultEntries?,
    };
    let mut iRemoved = 0;
    for resultEntry in iterEntries {
        let pathLock = resultEntry?.path();
        if !pathLock.file_name().and_then(|sName| sName.to_str()).is_some_and(fbNamesRebuildLock) { continue; }
        if !std::fs::symlink_metadata(&pathLock).is_ok_and(|recordFile| recordFile.is_file() && recordFile.len() == 0) { continue; }
        let Ok(fileLock) = ffileOpenLock(&pathLock, false) else { continue };
        if fnAcquireCanonicalLock(&fileLock).is_err() { continue; }
        drop(RebuildLock { fileLock, pathLock: pathLock.clone() });
        if !pathLock.exists() { iRemoved += 1; }
    }
    Ok(iRemoved)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::symlink;

    fn fpathMakeFolder(sName: &str) -> PathBuf {
        let pathFolder = std::env::temp_dir().join(format!("rebuildLock-{}-{sName}", std::process::id()));
        let _ = std::fs::remove_dir_all(&pathFolder);
        pathFolder
    }

    #[test]
    fn fnAllowOneRebuildOfAProjectAtATime() {
        let pathFolder = fpathMakeFolder("one");
        let recordFirst = frecordTakeRebuildLock(&pathFolder, "project A").unwrap();
        assert_eq!(std::fs::metadata(&pathFolder).unwrap().mode() & 0o777, 0o700);
        assert_eq!(std::fs::metadata(&recordFirst.pathLock).unwrap().mode() & 0o777, 0o600);
        assert!(frecordTakeRebuildLock(&pathFolder, "project A").unwrap_err().contains("is live on this machine"));
        drop(frecordTakeRebuildLock(&pathFolder, "project B").unwrap());
        for sBlank in ["", " \n"] { assert_eq!(frecordTakeRebuildLock(&pathFolder, sBlank).unwrap_err(), "The project has no name, so nothing was started."); }
        let pathLock = recordFirst.pathLock.clone();
        drop(recordFirst);
        assert!(!pathLock.exists());
        drop(frecordTakeRebuildLock(&pathFolder, "project A").unwrap());
        std::fs::remove_dir_all(pathFolder).unwrap();
    }

    #[test]
    fn fnNeverRemoveTheLockOfAnother() {
        let pathFolder = fpathMakeFolder("other");
        let recordFirst = frecordTakeRebuildLock(&pathFolder, "project").unwrap();
        std::fs::remove_file(&recordFirst.pathLock).unwrap();
        let recordSecond = frecordTakeRebuildLock(&pathFolder, "project").unwrap();
        assert!(!fbIsStillThePath(&recordFirst.fileLock, &recordFirst.pathLock));
        drop(recordFirst);
        assert!(recordSecond.pathLock.exists());
        assert!(frecordTakeRebuildLock(&pathFolder, "project").is_err());
        drop(recordSecond);
        std::fs::remove_dir_all(pathFolder).unwrap();
    }

    #[test]
    fn fnFollowNoLink() {
        let pathFolder = fpathMakeFolder("link");
        drop(frecordTakeRebuildLock(&pathFolder, "x").unwrap());
        let pathTarget = pathFolder.join("target");
        std::fs::write(&pathTarget, "").unwrap();
        symlink(&pathTarget, pathFolder.join(fsNameLockFile("project"))).unwrap();
        assert!(frecordTakeRebuildLock(&pathFolder, "project").unwrap_err().contains("could not be taken"));
        assert_eq!(fiRemoveFreeLocks(&pathFolder).unwrap(), 0);
        std::fs::remove_dir_all(pathFolder).unwrap();
    }

    #[test]
    fn fnRemoveOnlyFreeLocksOfRebuilds() {
        let pathFolder = fpathMakeFolder("free");
        assert_eq!(fiRemoveFreeLocks(&pathFolder).unwrap(), 0);
        let recordHeld = frecordTakeRebuildLock(&pathFolder, "held").unwrap();
        let saKept = ["state-0123456789abcdef.lock", "shadow-0123456789abcde.lock", "shadow-0123456789ABCDEF.lock", "shadow-0123456789abcdef.lock.old", "shadow-0123456789abcdef.lock\n"];
        for sName in saKept.iter().chain(&["shadow-0123456789abcdef.lock"]) { std::fs::write(pathFolder.join(sName), "").unwrap(); }
        std::fs::write(pathFolder.join("shadow-1123456789abcdef.lock"), "x").unwrap();
        assert_eq!(fiRemoveFreeLocks(&pathFolder).unwrap(), 1);
        assert!(!pathFolder.join("shadow-0123456789abcdef.lock").exists() && recordHeld.pathLock.exists());
        for sName in saKept.iter().chain(&["shadow-1123456789abcdef.lock"]) { assert!(pathFolder.join(sName).exists(), "{sName}"); }
        drop(recordHeld);
        std::fs::remove_dir_all(pathFolder).unwrap();
    }
}
