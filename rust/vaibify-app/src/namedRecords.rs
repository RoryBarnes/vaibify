//! A folder in the user's home with one JSON file for each environment that something is being
//! done to: a rename that has not finished, or a change into a container that waits for its
//! image. The file outlives a crash, so that the work can be finished or undone afterwards.
#![forbid(unsafe_code)]

use std::fs::{DirBuilder, File, OpenOptions, TryLockError};
use std::io;
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt};
use std::path::{Path, PathBuf};
use serde_json::Value;

use crate::durableFile::{foptionalsSyncFolder, foptionalsWriteFileDurably, fsReadOrdinaryFile};
use crate::pythonValues::{fsRepresentPythonText, fsWriteIndentedJson};

const I_LONGEST_NAME: usize = 64;
const S_SCHEMA_VERSION: &str = "1";

/// Say whether a name can stand in a file name: letters, digits, space, dot, line and dash, and a
/// letter or digit first. It then cannot lead out of its folder.
pub(crate) fn fbIsRecordName(sName: &str) -> bool {
    sName.len() <= I_LONGEST_NAME && sName.as_bytes().first().is_some_and(u8::is_ascii_alphanumeric)
        && sName.bytes().all(|iOne| iOne.is_ascii_alphanumeric() || b" ._-".contains(&iOne))
}

/// A folder of records. Its files are open to this user alone.
#[derive(Debug)]
pub(crate) struct RecordFolder { pathFolder: PathBuf }

impl RecordFolder {
    /// Open the folder with this name in vaibify's own folder, and make it if it is missing.
    pub(crate) fn frecordOpen(pathVaibify: &Path, sFolder: &str) -> io::Result<Self> {
        let pathFolder = pathVaibify.join(sFolder);
        std::fs::create_dir_all(pathVaibify)?;
        match DirBuilder::new().mode(0o700).create(&pathFolder) {
            Err(errorIo) if errorIo.kind() != io::ErrorKind::AlreadyExists => Err(errorIo),
            _ => Ok(Self { pathFolder }),
        }
    }

    fn fpathName(&self, sName: &str) -> Result<PathBuf, String> {
        if !fbIsRecordName(sName) { return Err(format!("{} is not a registry-safe project name", fsRepresentPythonText(sName))); }
        Ok(self.pathFolder.join(format!("{sName}.json")))
    }

    /// Read a record, or nothing when there is none. A damaged one, and one that another version
    /// of vaibify wrote, is an error: work may be
    /// unfinished, and the user has to hear of it.
    pub(crate) fn foptionaljsonRead(&self, sName: &str) -> Result<Option<Value>, String> {
        let pathRecord = self.fpathName(sName)?;
        let sContent = match fsReadOrdinaryFile(&pathRecord) {
            Err(errorIo) if errorIo.kind() == io::ErrorKind::NotFound => return Ok(None),
            resultContent => resultContent.map_err(|errorIo| format!("{}: {errorIo}", pathRecord.display()))?,
        };
        let jsonRecord: Value = serde_json::from_str(&sContent).map_err(|errorJson| format!("{}: {errorJson}", pathRecord.display()))?;
        if jsonRecord["sSchemaVersion"] == S_SCHEMA_VERSION { return Ok(Some(jsonRecord)); }
        Err(format!("{}: this is not a record of version {S_SCHEMA_VERSION}", pathRecord.display()))
    }

    /// Read every record in the order of the names, each with what is wrong with it if it cannot
    /// be read. A file whose name could not belong to an environment is left out.
    pub(crate) fn flistReadAll(&self) -> io::Result<Vec<(String, Result<Value, String>)>> {
        let mut saNames = Vec::new();
        for resultEntry in std::fs::read_dir(&self.pathFolder)? {
            let sFile = resultEntry?.file_name();
            let optionalsName = sFile.to_str().and_then(|sFile| sFile.strip_suffix(".json"));
            saNames.extend(optionalsName.filter(|sName| fbIsRecordName(sName)).map(str::to_owned));
        }
        saNames.sort_by_key(|sName| format!("{sName}.json"));
        Ok(saNames.into_iter().filter_map(|sName| {
            let resultRecord = self.foptionaljsonRead(&sName).transpose()?;
            Some((sName, resultRecord))
        }).collect())
    }

    /// Replace a record so that it survives a power loss. Returns a sentence for the log when
    /// the folder could not be synced. A record that could not be read again is refused.
    pub(crate) fn foptionalsWrite(&self, sName: &str, jsonRecord: &Value) -> Result<Option<String>, String> {
        let pathRecord = self.fpathName(sName)?;
        if jsonRecord["sSchemaVersion"] != S_SCHEMA_VERSION { return Err(format!("{}: a record needs version {S_SCHEMA_VERSION}", pathRecord.display())); }
        foptionalsWriteFileDurably(&pathRecord, fsWriteIndentedJson(jsonRecord)?.as_bytes(), 0o600)
            .map_err(|errorIo| format!("{}: {errorIo}", pathRecord.display()))
    }

    /// Delete a record so that a power loss does not bring it back. One that is gone is fine.
    pub(crate) fn foptionalsRemove(&self, sName: &str) -> Result<Option<String>, String> {
        let pathRecord = self.fpathName(sName)?;
        match std::fs::remove_file(&pathRecord) {
            Err(errorIo) if errorIo.kind() == io::ErrorKind::NotFound => Ok(None),
            Err(errorIo) => Err(format!("{}: {errorIo}", pathRecord.display())),
            Ok(()) => Ok(foptionalsSyncFolder(&self.pathFolder)),
        }
    }

    /// Lock the project that is changed. Take it before the lock of the new name, never after:
    /// two changes that take them in different orders would wait for each other.
    pub(crate) fn foptionalfileLockSource(&self, sName: &str) -> Result<Option<File>, String> { self.foptionalfileLock(sName, "") }

    /// Lock the name of the container that is made. Two projects may ask for the same name.
    pub(crate) fn foptionalfileLockDestination(&self, sName: &str) -> Result<Option<File>, String> { self.foptionalfileLock(sName, "destination-") }

    /// Take a lock without waiting. Nothing means that another change holds it. The lock ends
    /// when the file is dropped, also when this process dies.
    fn foptionalfileLock(&self, sName: &str, sPrefix: &str) -> Result<Option<File>, String> {
        self.fpathName(sName)?;
        let pathLock = self.pathFolder.join(format!("{sPrefix}{sName}.lock"));
        let fsDescribe = |errorIo: io::Error| format!("{}: {errorIo}", pathLock.display());
        let fileLock = OpenOptions::new().read(true).append(true).create(true).mode(0o600).custom_flags(libc::O_NOFOLLOW).open(&pathLock).map_err(fsDescribe)?;
        match fileLock.try_lock() {
            Ok(()) => Ok(Some(fileLock)),
            Err(TryLockError::WouldBlock) => Ok(None),
            Err(TryLockError::Error(errorIo)) => Err(fsDescribe(errorIo)),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use std::os::unix::fs::MetadataExt;

    fn ftMakeFolder(sName: &str) -> (PathBuf, RecordFolder) {
        let pathHome = std::env::temp_dir().join(format!("namedRecords-{}-{sName}", std::process::id()));
        let _ = std::fs::remove_dir_all(&pathHome);
        let recordFolder = RecordFolder::frecordOpen(&pathHome, "pending").unwrap();
        (pathHome, recordFolder)
    }

    #[test]
    fn fnKeepARecordUntilTheWorkIsDone() {
        let (pathHome, recordFolder) = ftMakeFolder("keep");
        assert_eq!(std::fs::metadata(&recordFolder.pathFolder).unwrap().mode() & 0o777, 0o700);
        assert_eq!(recordFolder.foptionaljsonRead("My Project").unwrap(), None);
        for sName in ["b", "a-1", "a"] { assert_eq!(recordFolder.foptionalsWrite(sName, &json!({"sSchemaVersion": "1", "sName": sName})).unwrap(), None); }
        std::fs::write(recordFolder.pathFolder.join("c.json"), "{").unwrap();
        std::fs::write(recordFolder.pathFolder.join(".hidden.json"), "{}").unwrap();
        let listFound = recordFolder.flistReadAll().unwrap();
        // Python sorts the names of the files, so "a-1.json" comes before "a.json".
        assert_eq!(listFound.iter().map(|(sName, resultRecord)| (sName.as_str(), resultRecord.is_ok())).collect::<Vec<_>>(),
            [("a-1", true), ("a", true), ("b", true), ("c", false)]);
        assert!(recordFolder.foptionaljsonRead("c").is_err());
        assert!(recordFolder.foptionalsWrite("d", &json!({})).unwrap_err().ends_with("a record needs version 1") && !recordFolder.pathFolder.join("d.json").exists());
        for sOther in ["[]", "{}", r#"{"sSchemaVersion": "2"}"#, r#"{"sSchemaVersion": 1}"#] {
            std::fs::write(recordFolder.pathFolder.join("c.json"), sOther).unwrap();
            assert!(recordFolder.foptionaljsonRead("c").unwrap_err().ends_with("this is not a record of version 1"), "{sOther}");
        }
        for _ in 0..2 { assert_eq!(recordFolder.foptionalsRemove("a").unwrap(), None); }
        assert_eq!(recordFolder.foptionaljsonRead("a").unwrap(), None);
        std::fs::remove_dir_all(pathHome).unwrap();
    }

    #[test]
    fn fnRefuseANameThatLeadsOutOfTheFolder() {
        let (pathHome, recordFolder) = ftMakeFolder("names");
        let sLongest = "x".repeat(64);
        for sName in ["a", "9", "My Project_1.0-b", sLongest.as_str()] { assert!(fbIsRecordName(sName), "{sName}"); }
        for sName in ["", ".", "..", "../a", "a/b", " a", "-a", "_a", "a\n", "é", "a\0", &"x".repeat(65)] {
            assert!(!fbIsRecordName(sName), "{sName:?}");
            assert!(recordFolder.foptionalsWrite(sName, &json!({"sSchemaVersion": "1"})).is_err() && recordFolder.foptionalfileLockSource(sName).is_err());
        }
        std::fs::remove_dir_all(pathHome).unwrap();
    }

    #[test]
    fn fnLetOnlyOneChangeHoldAName() {
        let (pathHome, recordFolder) = ftMakeFolder("locks");
        let optionalfileFirst = recordFolder.foptionalfileLockSource("a").unwrap();
        assert!(optionalfileFirst.is_some());
        assert!(recordFolder.foptionalfileLockSource("a").unwrap().is_none());
        assert!(recordFolder.foptionalfileLockSource("b").unwrap().is_some());
        assert!(recordFolder.foptionalfileLockDestination("a").unwrap().is_some());
        drop(optionalfileFirst);
        assert!(recordFolder.foptionalfileLockSource("a").unwrap().is_some());
        std::fs::remove_dir_all(pathHome).unwrap();
    }
}
