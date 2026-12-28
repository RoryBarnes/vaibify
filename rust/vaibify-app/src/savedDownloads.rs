//! A partly downloaded archive on the disk, so that an interrupted download can go on. Each one has
//! a folder with the bytes so far, a description of how many of them are safe, and a lock that is
//! held as long as somebody downloads. Whoever gives up deletes the folder while the lock is still
//! held. After a crash or a power loss the lock is free and the folder is there, and that is how an
//! interrupted download is known. The rules without a disk are in `downloadPolicy`.
#![forbid(unsafe_code)]

use std::fs::{DirBuilder, File, OpenOptions, TryLockError};
use std::io;
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt};
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};
use serde_json::{json, Value};

use crate::downloadPolicy::{fbIsDownloadFolder, fjsonDescribeDownload, foptionaliFindUsableBytes, foptionaljsonReadDownload, fsClassifyDownload, fsRequireArchiveName};
use crate::durableFile::{fnMakePrivateFolder, fnSyncFile, foptionalsSyncFolder, foptionalsWriteFileDurably, fsReadOrdinaryFile};
use crate::pythonValues::fsWriteIndentedJson;
use crate::rebuildLock::ffileOpenLock;
use crate::stepRepoPaths::fsReadText;

const S_DESCRIPTION: &str = "download.json";

/// A download that this process holds. Dropping it lets go of the lock and keeps the bytes. The
/// caller writes the sentences in `saLog` to the log: a folder could not be synced to the disk.
pub(crate) struct SavedDownload { pathFolder: PathBuf, pathArchive: PathBuf, pub(crate) jsonState: Value, pub(crate) bContinued: bool, pub(crate) saLog: Vec<String>, fileLock: File }

/// A program that starts in this moment can still hold a copy of the file, and closing alone would
/// then leave the lock with it for a while.
impl Drop for SavedDownload {
    fn drop(&mut self) { let _ = self.fileLock.unlock(); }
}

fn fsDescribe(errorIo: io::Error) -> String { format!("The download could not be kept on the disk: {errorIo}") }

fn foptionaljsonReadState(pathFolder: &Path) -> Option<Value> { foptionaljsonReadDownload(&fsReadOrdinaryFile(&pathFolder.join(S_DESCRIPTION)).ok()?) }

fn flistNameFolders(pathRoot: &Path) -> Result<Vec<String>, String> {
    let mut listFolders = Vec::new();
    let iterEntries = match std::fs::read_dir(pathRoot) {
        Err(errorIo) if errorIo.kind() == io::ErrorKind::NotFound => return Ok(listFolders),
        resultEntries => resultEntries.map_err(|errorIo| format!("The saved downloads could not be listed: {errorIo}"))?,
    };
    listFolders.extend(iterEntries.flatten().filter(|recordEntry| recordEntry.path().is_dir()).filter_map(|recordEntry| recordEntry.file_name().into_string().ok()));
    listFolders.sort();
    Ok(listFolders)
}

/// The name holds the time, so that an old note about a deleted download never fits a new one.
fn fpathMakeFolder(pathRoot: &Path) -> io::Result<PathBuf> {
    loop {
        let iNanoseconds = SystemTime::now().duration_since(UNIX_EPOCH).map_err(io::Error::other)?.as_nanos();
        let pathFolder = pathRoot.join(format!("acquisition-{iNanoseconds:x}_{}", std::process::id()));
        match DirBuilder::new().mode(0o700).create(&pathFolder) {
            Err(errorIo) if errorIo.kind() == io::ErrorKind::AlreadyExists => {}
            resultMade => return resultMade.map(|()| pathFolder),
        }
    }
}

impl SavedDownload {
    /// The finished archive. Until its hash was checked the bytes are in the file with `.part` behind.
    pub(crate) fn fpathFindArchive(&self) -> &Path { &self.pathArchive }

    pub(crate) fn fpathFindPart(&self) -> PathBuf {
        let mut sPart = self.pathArchive.clone().into_os_string();
        sPart.push(".part");
        sPart.into()
    }

    pub(crate) fn fbIsComplete(&self) -> bool { self.pathArchive.is_file() }

    pub(crate) fn fiCountBytes(&self) -> u64 {
        [self.pathArchive.clone(), self.fpathFindPart()].iter().find_map(|pathBytes| std::fs::metadata(pathBytes).ok()).map_or(0, |recordFile| recordFile.len())
    }

    /// Change the description on the disk, and only then in memory.
    pub(crate) fn fnNote(&mut self, jsonChanges: &Value) -> Result<(), String> {
        let mut jsonNew = self.jsonState.clone();
        for (sField, jsonValue) in jsonChanges.as_object().into_iter().flatten() { jsonNew[sField.as_str()] = jsonValue.clone(); }
        self.saLog.extend(foptionalsWriteFileDurably(&self.pathFolder.join(S_DESCRIPTION), fsWriteIndentedJson(&jsonNew)?.as_bytes(), 0o600).map_err(fsDescribe)?);
        self.jsonState = jsonNew;
        Ok(())
    }

    /// Save the progress. The bytes reach the disk before the description says so: after a power
    /// loss it must never name bytes that did not arrive.
    pub(crate) fn fnSaveProgress(&mut self, filePart: &File, iBytes: u64, sNow: &str) -> Result<(), String> {
        fnSyncFile(filePart).map_err(fsDescribe)?;
        let iFurthest = iBytes.max(self.jsonState["iHighWaterBytes"].as_u64().unwrap_or(0));
        self.fnNote(&json!({"iDurableBytes": iBytes, "iHighWaterBytes": iFurthest, "sLastByteIso": sNow}))
    }

    /// Cut the bytes to a count, and discard a finished archive: this is how a download starts over.
    /// Missing bytes are never made up with zeros. The description is corrected before new bytes can
    /// follow. Otherwise it would call them safe as soon as they fill the gap. After an error the caller
    /// must not write more bytes.
    pub(crate) fn fnCut(&mut self, iBytes: u64) -> Result<(), String> {
        match std::fs::remove_file(&self.pathArchive) {
            Err(errorIo) if errorIo.kind() != io::ErrorKind::NotFound => return Err(fsDescribe(errorIo)),
            _ => {}
        }
        let filePart = OpenOptions::new().append(true).create(true).mode(0o600).open(self.fpathFindPart()).map_err(fsDescribe)?;
        let iLeft = iBytes.min(filePart.metadata().map_err(fsDescribe)?.len());
        filePart.set_len(iLeft).and_then(|()| fnSyncFile(&filePart)).map_err(fsDescribe)?;
        if self.jsonState["iDurableBytes"] == iLeft && self.jsonState["bComplete"] != true { return Ok(()); }
        self.fnNote(&json!({"bComplete": false, "iDurableBytes": iLeft}))
    }

    /// Give the archive its final name. The caller has saved the progress and checked the hash, and
    /// checks it again whenever a finished archive is opened later.
    pub(crate) fn fnFinish(&mut self) -> Result<(), String> {
        std::fs::rename(self.fpathFindPart(), &self.pathArchive).map_err(fsDescribe)?;
        let iExpected = self.jsonState["iExpectedBytes"].clone();
        self.fnNote(&json!({"bComplete": true, "iDurableBytes": iExpected}))
    }

    /// Give up: delete everything while the lock is still held, so that nobody takes it for an
    /// interrupted download. A sentence for the log comes back like from `foptionalsDeleteDownload`.
    pub(crate) fn foptionalsDiscard(self) -> Result<Option<String>, String> { foptionalsDeleteFolder(&self.pathFolder) }
}

fn foptionalsDeleteFolder(pathFolder: &Path) -> Result<Option<String>, String> {
    std::fs::remove_dir_all(pathFolder).map_err(|errorIo| format!("The download could not be deleted completely: {errorIo}"))?;
    Ok(pathFolder.parent().and_then(foptionalsSyncFolder))
}

/// Take over an interrupted download of the same archive. The description is read only after the
/// lock is held, because another process may have changed it before. A missing lock is not made
/// again: somebody may just be deleting this folder, and has deleted the lock already.
fn foptionalrecordContinueDownload(pathFolder: PathBuf, sArchiveHash: &str) -> Result<Option<SavedDownload>, String> {
    let Ok(fileLock) = ffileOpenLock(&pathFolder.join("lock"), false) else { return Ok(None) };
    if fileLock.try_lock().is_err() { return Ok(None); }
    let optionaltState = foptionaljsonReadState(&pathFolder).and_then(|jsonState| Some((foptionaliFindUsableBytes(&jsonState, sArchiveHash)?, jsonState)));
    let Some((iUsable, jsonState)) = optionaltState else { let _ = fileLock.unlock(); return Ok(None) };
    let pathArchive = pathFolder.join(fsRequireArchiveName(fsReadText(&jsonState, "sTarballName")?)?);
    let mut recordDownload = SavedDownload { pathFolder, pathArchive, jsonState, bContinued: true, saLog: vec![], fileLock };
    if !recordDownload.fbIsComplete() { recordDownload.fnCut(iUsable)?; }
    Ok(Some(recordDownload))
}

/// Open a download: go on with an interrupted one of the same archive, or begin a new one.
pub(crate) fn frecordOpenDownload(pathRoot: &Path, jsonDeposit: &Value, jsonPurpose: &Value, sNow: &str) -> Result<SavedDownload, String> {
    // A deposit that is refused leaves no folder behind.
    let mut jsonState = fjsonDescribeDownload("", jsonDeposit, jsonPurpose, sNow)?;
    let sArchive = fsRequireArchiveName(fsReadText(jsonDeposit, "sTarballName")?)?;
    fnMakePrivateFolder(pathRoot).map_err(fsDescribe)?;
    for sFolder in flistNameFolders(pathRoot)?.iter().filter(|sFolder| fbIsDownloadFolder(sFolder) && sFolder.starts_with("acquisition-") && pathRoot.join(sFolder).join(S_DESCRIPTION).is_file()) {
        if let Some(recordDownload) = foptionalrecordContinueDownload(pathRoot.join(sFolder), fsReadText(jsonDeposit, "sTarballSha256")?)? { return Ok(recordDownload); }
    }
    let pathFolder = fpathMakeFolder(pathRoot).map_err(fsDescribe)?;
    let fileLock = ffileOpenLock(&pathFolder.join("lock"), true).map_err(fsDescribe)?;
    fileLock.try_lock().map_err(|_| fsDescribeHolder())?;
    jsonState["sAcquisitionId"] = json!(pathFolder.file_name().and_then(|sName| sName.to_str()));
    let mut recordDownload = SavedDownload { pathArchive: pathFolder.join(sArchive), pathFolder, jsonState, bContinued: false, saLog: vec![], fileLock };
    recordDownload.fnNote(&json!({}))?;
    Ok(recordDownload)
}

fn fsDescribeHolder() -> String { "another vaibify process is downloading into this directory".into() }

/// Describe every download on the disk. Nothing is created or deleted.
pub(crate) fn flistDescribeDownloads(pathRoot: &Path) -> Result<Vec<Value>, String> {
    Ok(flistNameFolders(pathRoot)?.into_iter().map(|sFolder| {
        let pathFolder = pathRoot.join(&sFolder);
        let optionaljsonState = foptionaljsonReadState(&pathFolder);
        let pathLock = pathFolder.join("lock");
        let optionalbLockFree = pathLock.is_file().then(|| ffileOpenLock(&pathLock, false).is_ok_and(|fileLock| fileLock.try_lock_shared().is_ok() && fileLock.unlock().is_ok()));
        let iLargest = std::fs::read_dir(&pathFolder).into_iter().flatten().flatten().filter_map(|recordEntry| std::fs::metadata(recordEntry.path()).ok()).filter(|recordFile| recordFile.is_file()).map(|recordFile| recordFile.len()).max().unwrap_or(0);
        json!({"sState": fsClassifyDownload(&sFolder, optionalbLockFree, optionaljsonState.is_some()), "sAcquisitionId": sFolder, "sDirectory": pathFolder, "iBytesOnDisk": iLargest, "dictSidecar": optionaljsonState})
    }).collect())
}

/// Delete a download that the user no longer wants. One that somebody is downloading is refused. A
/// missing lock is made first: somebody may have made the folder a moment ago and take it next.
pub(crate) fn foptionalsDeleteDownload(pathRoot: &Path, sFolder: &str) -> Result<Option<String>, String> {
    if !fbIsDownloadFolder(sFolder) { return Err("this is not the name of a download".into()); }
    let pathFolder = pathRoot.join(sFolder);
    if !pathFolder.is_dir() { return Ok(None); }
    let fsDescribe = |errorIo: io::Error| format!("The download could not be deleted: {errorIo}");
    let fileLock = ffileOpenLock(&pathFolder.join("lock"), true).map_err(fsDescribe)?;
    match fileLock.try_lock() {
        Err(TryLockError::WouldBlock) => Err(fsDescribeHolder()),
        Err(TryLockError::Error(errorIo)) => Err(fsDescribe(errorIo)),
        Ok(()) => foptionalsDeleteFolder(&pathFolder),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;

    /// The folder above is made here too: should `..` ever be accepted, it deletes only that.
    fn fpathMakeRoot(sName: &str) -> PathBuf {
        let pathAbove = std::env::temp_dir().join(format!("savedDownloads-{}-{sName}", std::process::id()));
        let _ = std::fs::remove_dir_all(&pathAbove);
        pathAbove.join("downloads")
    }

    fn fjsonMakeDeposit(sHash: &str) -> Value { json!({"sTarballName": "image.tar.zst", "sTarballSha256": sHash, "iTarballBytes": 10, "sVersionDoi": "", "sZenodoService": ""}) }

    fn frecordOpenPlain(pathRoot: &Path, sHash: &str) -> SavedDownload { frecordOpenDownload(pathRoot, &fjsonMakeDeposit(sHash), &json!({}), "now").unwrap() }

    fn fnAppend(recordDownload: &mut SavedDownload, baBytes: &[u8], bSave: bool) {
        let mut filePart = OpenOptions::new().append(true).create(true).open(recordDownload.fpathFindPart()).unwrap();
        filePart.write_all(baBytes).unwrap();
        let iBytes = filePart.metadata().unwrap().len();
        if bSave { recordDownload.fnSaveProgress(&filePart, iBytes, "later").unwrap(); }
    }

    fn fsClassify(pathRoot: &Path) -> String { flistDescribeDownloads(pathRoot).unwrap().iter().map(|jsonDownload| jsonDownload["sState"].as_str().unwrap()).collect::<Vec<&str>>().join(" ") }

    #[test]
    fn fnContinueAnInterruptedDownloadWithItsSafeBytes() {
        let pathRoot = fpathMakeRoot("continued");
        let mut recordFirst = frecordOpenPlain(&pathRoot, "a");
        fnAppend(&mut recordFirst, b"12345", true);
        fnAppend(&mut recordFirst, b"67", false);
        assert_eq!((recordFirst.bContinued, recordFirst.fiCountBytes(), fsClassify(&pathRoot).as_str()), (false, 7, "live"));
        // Another download of the same archive must not take over one that is held.
        let recordSecond = frecordOpenPlain(&pathRoot, "a");
        assert!(!recordSecond.bContinued && recordSecond.pathFolder != recordFirst.pathFolder);
        assert_eq!(recordSecond.foptionalsDiscard(), Ok(None));
        let pathFirst = recordFirst.pathFolder.clone();
        drop(recordFirst);
        assert_eq!(fsClassify(&pathRoot), "interrupted");
        assert!(!frecordOpenPlain(&pathRoot, "b").bContinued);
        let recordThird = frecordOpenPlain(&pathRoot, "a");
        assert_eq!((recordThird.bContinued, &recordThird.pathFolder, std::fs::read(recordThird.fpathFindPart()).unwrap()), (true, &pathFirst, b"12345".to_vec()));
        std::fs::write(recordThird.fpathFindPart(), "123").unwrap();
        drop(recordThird);
        let recordShort = frecordOpenPlain(&pathRoot, "a");
        assert_eq!((recordShort.fiCountBytes(), &recordShort.jsonState["iDurableBytes"]), (3, &json!(3)));
        drop(recordShort);
        // Somebody deletes the folder just now, and the lock is gone already.
        std::fs::remove_file(pathFirst.join("lock")).unwrap();
        assert!(!frecordOpenPlain(&pathRoot, "a").bContinued);
        std::fs::remove_dir_all(pathRoot.parent().unwrap()).unwrap();
    }

    #[test]
    fn fnKeepAFinishedArchiveUntilItIsCut() {
        let pathRoot = fpathMakeRoot("finished");
        let mut recordDownload = frecordOpenPlain(&pathRoot, "a");
        fnAppend(&mut recordDownload, b"1234567890", false);
        assert_eq!(recordDownload.fnFinish(), Ok(()));
        assert_eq!((recordDownload.jsonState["bComplete"].clone(), recordDownload.jsonState["iDurableBytes"].clone()), (json!(true), json!(10)));
        drop(recordDownload);
        let mut recordAgain = frecordOpenPlain(&pathRoot, "a");
        assert!(recordAgain.fbIsComplete() && recordAgain.fpathFindArchive().ends_with("image.tar.zst") && recordAgain.fiCountBytes() == 10);
        assert_eq!(recordAgain.fnCut(4), Ok(()));
        assert!(!recordAgain.fbIsComplete() && recordAgain.fiCountBytes() == 0);
        std::fs::remove_dir_all(pathRoot.parent().unwrap()).unwrap();
    }

    #[test]
    fn fnDeleteOnlyWhatNobodyDownloads() {
        let pathRoot = fpathMakeRoot("deleted");
        assert!(frecordOpenDownload(&pathRoot, &json!({"sTarballName": "lock"}), &json!({}), "now").is_err() && !pathRoot.exists());
        let recordLive = frecordOpenPlain(&pathRoot, "a");
        let sLive = recordLive.jsonState["sAcquisitionId"].as_str().unwrap().to_owned();
        std::fs::create_dir(pathRoot.join("tmpold")).unwrap();
        assert_eq!(fsClassify(&pathRoot), "live legacy");
        assert_eq!(foptionalsDeleteDownload(&pathRoot, &sLive), Err(fsDescribeHolder()));
        assert!(["..", "", ".", "other"].iter().all(|sFolder| foptionalsDeleteDownload(&pathRoot, sFolder).is_err()));
        assert_eq!((foptionalsDeleteDownload(&pathRoot, "tmpold"), foptionalsDeleteDownload(&pathRoot, "tmpgone")), (Ok(None), Ok(None)));
        std::fs::write(recordLive.pathFolder.join(S_DESCRIPTION), "{").unwrap();
        drop(recordLive);
        assert_eq!(fsClassify(&pathRoot), "unusable");
        assert!(!frecordOpenPlain(&pathRoot, "a").bContinued);
        assert_eq!(foptionalsDeleteDownload(&pathRoot, &sLive), Ok(None));
        assert_eq!(fsClassify(&pathRoot), "interrupted");
        std::fs::remove_dir_all(pathRoot.parent().unwrap()).unwrap();
    }
}
