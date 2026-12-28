//! The file that holds the remotes a user confirmed for one project. `remoteBindings` holds the
//! rules for its content. Python reads and writes the same file under the same lock.
#![forbid(unsafe_code)]

use std::io;
use std::path::{Path, PathBuf};
use serde_json::Value;

use crate::durableFile::{ffileHoldRecordLock, foptionalsWriteFileDurably, fsReadOrdinaryFile};
use crate::pythonValues::{fsRepresentPythonText, fsWriteIndentedJson};
use crate::remoteBindings::{fjsonCreateEmptyRecord, foptionalsFindProblem};

/// Why a record was not moved aside: it can be read, so it holds answers of the user, or the
/// move did not work.
#[derive(Debug, PartialEq, Eq)]
pub(crate) enum SetAsideRefusal { StillReadable, Failed(String) }

/// The record of one project.
#[derive(Debug)]
pub(crate) struct BindingFile { pathRecord: PathBuf, sShownPath: String, sProjectUuid: String }

impl BindingFile {
    /// Name the record of a project below the home folder. Only this file is ever used.
    pub(crate) fn frecordLocate(pathHome: &Path, sProjectUuid: &str) -> Result<Self, String> {
        if sProjectUuid.is_empty() || sProjectUuid.contains('/') || sProjectUuid.starts_with('.') {
            return Err(format!("not a project identity: {}", fsRepresentPythonText(sProjectUuid)));
        }
        let sBelowHome = format!(".vaibify/bindings/{sProjectUuid}.json");
        Ok(Self { pathRecord: pathHome.join(&sBelowHome), sShownPath: format!("~/{sBelowHome}"), sProjectUuid: sProjectUuid.to_owned() })
    }

    /// Read the record. A missing file is an empty record. A damaged one is an error and never
    /// an empty record, because the next change would then erase what the user confirmed.
    pub(crate) fn fjsonRead(&self) -> Result<Value, String> {
        let fsRefuse = |sReason: String| format!(
            "The binding record {} can't be read ({sReason}). Move it aside and confirm this workflow's remotes again.", self.sShownPath);
        let sContent = match fsReadOrdinaryFile(&self.pathRecord) {
            Err(errorIo) if errorIo.kind() == io::ErrorKind::NotFound => return Ok(fjsonCreateEmptyRecord(&self.sProjectUuid)),
            resultContent => resultContent.map_err(|errorIo| fsRefuse(format!("it is not readable JSON: {errorIo}")))?,
        };
        let jsonRecord: Value = serde_json::from_str(&sContent).map_err(|errorJson| fsRefuse(format!("it is not readable JSON: {errorJson}")))?;
        match foptionalsFindProblem(&jsonRecord, &self.sProjectUuid) {
            Some(sProblem) => Err(fsRefuse(sProblem)),
            None => Ok(jsonRecord),
        }
    }

    /// Read, change and write the record while its lock is held. When the change refuses,
    /// nothing is written. Returns a sentence for the log when the folder could not be synced.
    pub(crate) fn foptionalsChange(&self, fnChange: impl Fn(&mut Value) -> Result<(), String>) -> Result<Option<String>, String> {
        let _fileLock = ffileHoldRecordLock(&self.pathRecord).map_err(|errorIo| self.fsDescribeError(&errorIo))?;
        let mut jsonRecord = self.fjsonRead()?;
        fnChange(&mut jsonRecord)?;
        foptionalsWriteFileDurably(&self.pathRecord, fsWriteIndentedJson(&jsonRecord)?.as_bytes(), 0o600).map_err(|errorIo| self.fsDescribeError(&errorIo))
    }

    /// Delete the record and name the services it held. A damaged record goes too, because its
    /// project is going away; it names no service.
    pub(crate) fn flistDelete(&self) -> Result<Vec<String>, String> {
        if !self.pathRecord.exists() { return Ok(Vec::new()); }
        let _fileLock = ffileHoldRecordLock(&self.pathRecord).map_err(|errorIo| self.fsDescribeError(&errorIo))?;
        let jsonRecord = self.fjsonRead().unwrap_or_default();
        let mut saServices: Vec<String> = jsonRecord["dictWorkflows"].as_object().into_iter().flat_map(|dictWorkflows| dictWorkflows.values())
            .filter_map(|jsonWorkflow| jsonWorkflow["dictServices"].as_object()).flat_map(|dictServices| dictServices.keys().cloned()).collect();
        saServices.sort();
        saServices.dedup();
        match std::fs::remove_file(&self.pathRecord) {
            Err(errorIo) if errorIo.kind() != io::ErrorKind::NotFound => Err(self.fsDescribeError(&errorIo)),
            _ => Ok(saServices),
        }
    }

    /// Rename a damaged record, so that the user can confirm again and loses nothing. A link, a
    /// folder and a name that is taken are refused. Returns the new name.
    pub(crate) fn fsSetAside(&self, sUtcStamp: &str) -> Result<String, SetAsideRefusal> {
        let recordDescribe = |errorIo: io::Error| SetAsideRefusal::Failed(self.fsDescribeError(&errorIo));
        let _fileLock = ffileHoldRecordLock(&self.pathRecord).map_err(recordDescribe)?;
        if self.fjsonRead().is_ok() { return Err(SetAsideRefusal::StillReadable); }
        let recordFile = std::fs::symlink_metadata(&self.pathRecord).map_err(recordDescribe)?;
        if recordFile.is_symlink() { return Err(SetAsideRefusal::Failed(format!("{} is a symbolic link", self.sShownPath))); }
        if !recordFile.is_file() { return Err(SetAsideRefusal::Failed(format!("{} is not a regular file", self.sShownPath))); }
        let sNewName = format!("{}.json.unreadable-{sUtcStamp}", self.sProjectUuid);
        let pathNew = self.pathRecord.with_file_name(&sNewName);
        if std::fs::symlink_metadata(&pathNew).is_ok() { return Err(SetAsideRefusal::Failed(format!("~/.vaibify/bindings/{sNewName} already exists"))); }
        std::fs::rename(&self.pathRecord, &pathNew).map_err(recordDescribe)?;
        Ok(sNewName)
    }

    fn fsDescribeError(&self, errorIo: &io::Error) -> String { format!("{}: {errorIo}", self.sShownPath) }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::{MetadataExt, symlink};
    use serde_json::json;
    use crate::remoteBindings::{fnConfirm, foptionaljsonFindEntry, BindingPlace};

    fn ftMakeHome(sName: &str) -> (PathBuf, BindingFile) {
        let pathHome = std::env::temp_dir().join(format!("bindingRecords-{}-{sName}", std::process::id()));
        let _ = std::fs::remove_dir_all(&pathHome);
        std::fs::create_dir(&pathHome).unwrap();
        let recordFile = BindingFile::frecordLocate(&pathHome, "u1").unwrap();
        (pathHome, recordFile)
    }

    fn fnConfirmOverleaf(recordFile: &BindingFile, sWorkflow: &str) {
        let optionalsWarning = recordFile.foptionalsChange(|jsonRecord| fnConfirm(jsonRecord, (sWorkflow, "é\u{7f}\u{1f600}\u{1}", ""), BindingPlace::Overleaf,
            &json!({"sProjectId": "mine"}), ("user", "2026-01-01T00:00:00+00:00", &json!({})))).unwrap();
        assert_eq!(optionalsWarning, None);
    }

    #[test]
    fn fnKeepWhatTheUserConfirmed() {
        let (pathHome, recordFile) = ftMakeHome("keep");
        assert_eq!(recordFile.fjsonRead().unwrap(), fjsonCreateEmptyRecord("u1"));
        assert_eq!(recordFile.flistDelete().unwrap(), Vec::<String>::new());
        assert!(!pathHome.join(".vaibify").exists());
        fnConfirmOverleaf(&recordFile, "a::é");
        fnConfirmOverleaf(&recordFile, "b::x");
        assert_eq!(std::fs::metadata(&recordFile.pathRecord).unwrap().mode() & 0o777, 0o600);
        let sText = std::fs::read_to_string(&recordFile.pathRecord).unwrap();
        assert!(sText.is_ascii() && sText.contains(r#""sWorkflowName": "\u00e9\u007f\ud83d\ude00\u0001""#) && !sText.ends_with('\n'), "{sText}");
        let jsonRecord = recordFile.fjsonRead().unwrap();
        assert!(["a::é", "b::x"].iter().all(|sKey| foptionaljsonFindEntry(&jsonRecord, sKey, BindingPlace::Overleaf).is_some()));
        assert_eq!(recordFile.foptionalsChange(|_| Err("no".into())).unwrap_err(), "no");
        assert_eq!(std::fs::read_to_string(&recordFile.pathRecord).unwrap(), sText);
        assert_eq!(recordFile.flistDelete().unwrap(), ["overleaf"]);
        assert!(!recordFile.pathRecord.exists());
        std::fs::remove_dir_all(pathHome).unwrap();
    }

    #[test]
    fn fnNeverOverwriteADamagedRecord() {
        let (pathHome, recordFile) = ftMakeHome("damaged");
        fnConfirmOverleaf(&recordFile, "a::x");
        assert_eq!(recordFile.fsSetAside("T1"), Err(SetAsideRefusal::StillReadable));
        for sDamaged in ["", "{", "[]", r#"{"iSchemaVersion": 1}"#] {
            std::fs::write(&recordFile.pathRecord, sDamaged).unwrap();
            assert!(recordFile.fjsonRead().unwrap_err().starts_with("The binding record ~/.vaibify/bindings/u1.json can't be read (it"));
            assert!(recordFile.foptionalsChange(|_| Ok(())).is_err());
            assert_eq!(std::fs::read_to_string(&recordFile.pathRecord).unwrap(), sDamaged);
        }
        assert_eq!(recordFile.fsSetAside("T1").unwrap(), "u1.json.unreadable-T1");
        assert_eq!(recordFile.fjsonRead().unwrap(), fjsonCreateEmptyRecord("u1"));
        std::fs::write(&recordFile.pathRecord, "{").unwrap();
        assert_eq!(recordFile.fsSetAside("T1"), Err(SetAsideRefusal::Failed("~/.vaibify/bindings/u1.json.unreadable-T1 already exists".into())));
        assert_eq!(recordFile.flistDelete().unwrap(), Vec::<String>::new());
        assert!(!recordFile.pathRecord.exists());
        std::fs::remove_dir_all(pathHome).unwrap();
    }

    #[test]
    fn fnMoveOnlyAnOrdinaryFileAside() {
        let (pathHome, recordFile) = ftMakeHome("kinds");
        std::fs::create_dir_all(&recordFile.pathRecord).unwrap();
        assert!(recordFile.fjsonRead().unwrap_err().contains("not a regular file"));
        assert_eq!(recordFile.fsSetAside("T1"), Err(SetAsideRefusal::Failed("~/.vaibify/bindings/u1.json is not a regular file".into())));
        std::fs::remove_dir(&recordFile.pathRecord).unwrap();
        std::fs::write(pathHome.join("elsewhere"), "{").unwrap();
        symlink(pathHome.join("elsewhere"), &recordFile.pathRecord).unwrap();
        assert_eq!(recordFile.fsSetAside("T1"), Err(SetAsideRefusal::Failed("~/.vaibify/bindings/u1.json is a symbolic link".into())));
        for sIdentity in ["", "../x", "a/b", ".hidden"] { assert!(BindingFile::frecordLocate(&pathHome, sIdentity).unwrap_err().starts_with("not a project identity")); }
        std::fs::remove_dir_all(pathHome).unwrap();
    }
}
