//! Files on this computer that survive a power loss, and the lock beside a record that two
//! writers may change. Python's `durableFile` and `lockedJsonRecord` keep the same rules.
#![deny(unsafe_code)]

use std::fs::{DirBuilder, File, OpenOptions, Permissions};
use std::io::{self, Read, Write};
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt, PermissionsExt};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};

static I_NEXT_TEMPORARY: AtomicU64 = AtomicU64::new(0);

/// A temporary file, removed when it is dropped unless it took its final name.
struct TemporaryFile { pathFile: PathBuf, bPlaced: bool }

impl Drop for TemporaryFile {
    fn drop(&mut self) { if !self.bPlaced { let _ = std::fs::remove_file(&self.pathFile); } }
}

fn fpathFindFolder(pathFile: &Path) -> &Path {
    pathFile.parent().filter(|pathFolder| !pathFolder.as_os_str().is_empty()).unwrap_or(Path::new("."))
}

/// Create a file with a name of its own beside the target. In another folder the final
/// rename could become a copy, which a reader can see half done.
fn ftCreateTemporary(pathFolder: &Path) -> io::Result<(File, TemporaryFile)> {
    loop {
        let sName = format!(".{}-{}.tmp", std::process::id(), I_NEXT_TEMPORARY.fetch_add(1, Ordering::Relaxed));
        let pathFile = pathFolder.join(sName);
        match OpenOptions::new().write(true).create_new(true).mode(0o600).open(&pathFile) {
            Err(errorIo) if errorIo.kind() == io::ErrorKind::AlreadyExists => {}
            resultFile => return Ok((resultFile?, TemporaryFile { pathFile, bPlaced: false })),
        }
    }
}

/// Force a file's bytes to the disk itself. On a Mac `sync_all` also empties the drive's own
/// cache; some file systems refuse that, and then the ordinary call has to do.
#[cfg(target_os = "macos")]
pub(crate) fn fnSyncFile(fileOpen: &File) -> io::Result<()> { fileOpen.sync_all().or_else(|_| operatingSystem::fnSyncPlainly(fileOpen)) }

/// Force a file's bytes to the disk, once. Linux reports a failed write only to the first call
/// and may answer a second one with success, although the bytes are lost.
#[cfg(not(target_os = "macos"))]
pub(crate) fn fnSyncFile(fileOpen: &File) -> io::Result<()> { operatingSystem::fnSyncPlainly(fileOpen) }

/// Force the names in a folder to the disk. A failure is returned as a sentence for the log and
/// is no error: the file is complete, and only a power loss could still undo its last rename.
pub(crate) fn foptionalsSyncFolder(pathFolder: &Path) -> Option<String> {
    let sFolder = pathFolder.display();
    let fileFolder = match File::open(pathFolder) {
        Ok(fileFolder) => fileFolder,
        Err(errorIo) => return Some(format!("Could not open {sFolder} to fsync it, so its latest rename is not guaranteed to survive a power loss: {errorIo}")),
    };
    let errorIo = operatingSystem::fnSyncPlainly(&fileFolder).err()?;
    Some(format!("Could not fsync {sFolder}, so its latest rename is not guaranteed to survive a power loss: {errorIo}"))
}

/// Replace a file so that the result survives a power loss. After an error the old file is as
/// it was. Returns a sentence for the log when the folder could not be synced.
pub(crate) fn foptionalsWriteFileDurably(pathFile: &Path, baContent: &[u8], iMode: u32) -> io::Result<Option<String>> {
    let pathFolder = fpathFindFolder(pathFile);
    let (mut fileTemporary, mut recordTemporary) = ftCreateTemporary(pathFolder)?;
    fileTemporary.write_all(baContent)?;
    fnSyncFile(&fileTemporary)?;
    drop(fileTemporary);
    std::fs::set_permissions(&recordTemporary.pathFile, Permissions::from_mode(iMode))?;
    std::fs::rename(&recordTemporary.pathFile, pathFile)?;
    recordTemporary.bPlaced = true;
    Ok(foptionalsSyncFolder(pathFolder))
}

/// Wait for the lock of a record and hold it until the returned file is dropped. The lock is the
/// file `<record>.lock`, and the folder of the record is closed to other users. The lock file
/// stays: if it were deleted while another writer waits, the next one would lock a new file and
/// the two would not exclude each other. A link in its place is refused. This can wait for a
/// long time, so it belongs on a worker thread, and never twice in one operation.
pub(crate) fn ffileHoldRecordLock(pathRecord: &Path) -> io::Result<File> {
    let pathFolder = pathRecord.parent().filter(|pathFolder| !pathFolder.as_os_str().is_empty())
        .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidInput, "a record needs a folder of its own"))?;
    let mut sLock = pathRecord.as_os_str().to_owned();
    sLock.push(".lock");
    if let Some(pathOuter) = pathFolder.parent() { std::fs::create_dir_all(pathOuter)?; }
    match DirBuilder::new().mode(0o700).create(pathFolder) {
        Err(errorIo) if errorIo.kind() != io::ErrorKind::AlreadyExists => return Err(errorIo),
        _ if pathFolder.is_dir() => std::fs::set_permissions(pathFolder, Permissions::from_mode(0o700))?,
        _ => return Err(io::ErrorKind::NotADirectory.into()),
    }
    let fileLock = OpenOptions::new().read(true).write(true).create(true).truncate(false).mode(0o600)
        .custom_flags(libc::O_NOFOLLOW | libc::O_CLOEXEC).open(PathBuf::from(sLock))?;
    operatingSystem::fnWaitForLock(&fileLock)?;
    Ok(fileLock)
}

/// Make a folder that is closed to other users, or close the one that is there. One that belongs to
/// somebody else stays as it is.
pub(crate) fn fnMakePrivateFolder(pathFolder: &Path) -> io::Result<()> {
    DirBuilder::new().recursive(true).mode(0o700).create(pathFolder)?;
    let _ = std::fs::set_permissions(pathFolder, Permissions::from_mode(0o700));
    Ok(())
}

/// Read a text file. Opening never waits, so that a pipe at this place cannot stop vaibify.
pub(crate) fn fsReadOrdinaryFile(pathFile: &Path) -> io::Result<String> {
    let mut fileOpen = OpenOptions::new().read(true).custom_flags(libc::O_NONBLOCK | libc::O_CLOEXEC).open(pathFile)?;
    if !fileOpen.metadata()?.is_file() { return Err(io::Error::other("not a regular file")); }
    let mut sContent = String::new();
    fileOpen.read_to_string(&mut sContent)?;
    Ok(sContent)
}

#[allow(unsafe_code)]
mod operatingSystem {
    use std::{fs::File, io, os::fd::AsRawFd};

    pub(super) fn fnSyncPlainly(fileOpen: &File) -> io::Result<()> {
        // SAFETY: the descriptor belongs to a file that stays open during the call.
        if unsafe { libc::fsync(fileOpen.as_raw_fd()) } == 0 { Ok(()) } else { Err(io::Error::last_os_error()) }
    }

    /// A signal can end the wait early without the lock, so the wait starts again.
    pub(super) fn fnWaitForLock(fileLock: &File) -> io::Result<()> {
        loop {
            // SAFETY: the descriptor belongs to a file that stays open during the call.
            if unsafe { libc::flock(fileLock.as_raw_fd(), libc::LOCK_EX) } == 0 { return Ok(()); }
            let errorIo = io::Error::last_os_error();
            if errorIo.kind() != io::ErrorKind::Interrupted { return Err(errorIo); }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::{MetadataExt, symlink};

    fn fpathMakeFolder(sName: &str) -> PathBuf {
        let pathFolder = std::env::temp_dir().join(format!("durableFile-{}-{sName}", std::process::id()));
        let _ = std::fs::remove_dir_all(&pathFolder);
        std::fs::create_dir(&pathFolder).unwrap();
        pathFolder
    }

    fn fiCountEntries(pathFolder: &Path) -> usize { std::fs::read_dir(pathFolder).unwrap().count() }

    #[test]
    fn fnReplaceAFileAndLeaveNothingElse() {
        let pathFolder = fpathMakeFolder("replace");
        let pathFile = pathFolder.join("record.json");
        for (baContent, iMode) in [(&b"first"[..], 0o600), (&b"\x00\xff"[..], 0o644), (&b""[..], 0o600)] {
            assert_eq!(foptionalsWriteFileDurably(&pathFile, baContent, iMode).unwrap(), None);
            assert_eq!((std::fs::read(&pathFile).unwrap().as_slice(), std::fs::metadata(&pathFile).unwrap().mode() & 0o777), (baContent, iMode));
        }
        assert_eq!(fiCountEntries(&pathFolder), 1);
        std::fs::remove_dir_all(pathFolder).unwrap();
    }

    #[test]
    fn fnKeepTheOldFileWhenTheNewOneFails() {
        let pathFolder = fpathMakeFolder("keep");
        let pathTaken = pathFolder.join("taken");
        std::fs::create_dir(&pathTaken).unwrap();
        std::fs::write(pathTaken.join("inside"), "x").unwrap();
        assert!(foptionalsWriteFileDurably(&pathTaken, b"new", 0o600).is_err());
        assert_eq!((fiCountEntries(&pathFolder), std::fs::read(pathTaken.join("inside")).unwrap()), (1, b"x".to_vec()));
        assert_eq!(foptionalsWriteFileDurably(&pathFolder.join("missing/file"), b"new", 0o600).unwrap_err().kind(), io::ErrorKind::NotFound);
        std::fs::remove_dir_all(pathFolder).unwrap();
    }

    #[test]
    fn fnReplaceALinkAndNotItsTarget() {
        let pathFolder = fpathMakeFolder("link");
        std::fs::write(pathFolder.join("target"), "old").unwrap();
        symlink("target", pathFolder.join("record")).unwrap();
        foptionalsWriteFileDurably(&pathFolder.join("record"), b"new", 0o600).unwrap();
        assert_eq!((std::fs::read(pathFolder.join("target")).unwrap(), std::fs::read(pathFolder.join("record")).unwrap()), (b"old".to_vec(), b"new".to_vec()));
        std::fs::remove_file(pathFolder.join("record")).unwrap();
        symlink("target", pathFolder.join("record.lock")).unwrap();
        assert_eq!(ffileHoldRecordLock(&pathFolder.join("record")).unwrap_err().raw_os_error(), Some(libc::ELOOP));
        std::fs::remove_dir_all(pathFolder).unwrap();
    }

    #[test]
    fn fnCloseTheFolderOfARecordToOthers() {
        let pathFolder = fpathMakeFolder("open");
        std::fs::set_permissions(&pathFolder, Permissions::from_mode(0o755)).unwrap();
        drop(ffileHoldRecordLock(&pathFolder.join("record")).unwrap());
        assert_eq!(std::fs::metadata(&pathFolder).unwrap().mode() & 0o777, 0o700);
        std::fs::remove_dir_all(pathFolder).unwrap();
    }

    #[test]
    fn fnSayThatAFolderCouldNotBeSynced() {
        let pathMissing = std::env::temp_dir().join("durableFile-missing");
        assert!(foptionalsSyncFolder(&pathMissing).unwrap().starts_with(&format!("Could not open {} to fsync it, so its latest rename", pathMissing.display())));
        assert!(ffileHoldRecordLock(Path::new("record")).is_err());
        let pathFile = std::env::temp_dir().join(format!("durableFile-{}-file", std::process::id()));
        std::fs::write(&pathFile, "").unwrap();
        std::fs::set_permissions(&pathFile, Permissions::from_mode(0o644)).unwrap();
        assert_eq!(ffileHoldRecordLock(&pathFile.join("record")).unwrap_err().kind(), io::ErrorKind::NotADirectory);
        assert_eq!(std::fs::metadata(&pathFile).unwrap().mode() & 0o777, 0o644);
        std::fs::remove_file(pathFile).unwrap();
        assert_eq!((fpathFindFolder(Path::new("record")), fpathFindFolder(Path::new("a/record"))), (Path::new("."), Path::new("a")));
    }

    #[test]
    fn fnLoseNoChangeOfTwoWriters() {
        let pathFolder = fpathMakeFolder("lock").join("outer/new");
        let pathRecord = pathFolder.join("record");
        drop(ffileHoldRecordLock(&pathRecord).unwrap());
        std::fs::write(&pathRecord, "0").unwrap();
        std::thread::scope(|recordScope| {
            for _ in 0..4 {
                recordScope.spawn(|| for _ in 0..50 {
                    let _fileLock = ffileHoldRecordLock(&pathRecord).unwrap();
                    let iCount: u32 = std::fs::read_to_string(&pathRecord).unwrap().parse().unwrap();
                    foptionalsWriteFileDurably(&pathRecord, (iCount + 1).to_string().as_bytes(), 0o600).unwrap();
                });
            }
        });
        assert_eq!(std::fs::read_to_string(&pathRecord).unwrap(), "200");
        let iFolderMode = std::fs::metadata(&pathFolder).unwrap().mode() & 0o777;
        assert_ne!(std::fs::metadata(pathFolder.parent().unwrap()).unwrap().mode() & 0o777, 0o700);
        assert_eq!((iFolderMode, std::fs::metadata(pathFolder.join("record.lock")).unwrap().mode() & 0o777), (0o700, 0o600));
        std::fs::remove_dir_all(pathFolder.parent().unwrap().parent().unwrap()).unwrap();
    }
}
