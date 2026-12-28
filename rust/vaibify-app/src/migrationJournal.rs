//! The journal of moving a project's Zenodo logins out of its container. It holds names and
//! states, never a login. Each step looks at the logins themselves; the journal only knows which
//! places are finished and what the user decided.
#![forbid(unsafe_code)]

use std::fs::File;
use std::io;
use std::path::{Path, PathBuf};
use serde_json::{json, Map, Value};

use crate::durableFile::{ffileHoldRecordLock, foptionalsWriteFileDurably, fsReadOrdinaryFile};
use crate::pythonValues::{fsReadLooseText, fsRepresentPythonNames, fsRepresentPythonText, fsWriteIndentedJson};

const LIST_DECISIONS: [&str; 2] = ["regenerated", "kept"];

/// Say whether a place needs no further step: it was empty, or the user decided about its login.
pub(crate) fn fbIsFinishedState(sState: &str) -> bool { ["absent", "activated", "declined"].contains(&sState) }

/// The journal of one project.
pub(crate) struct MigrationJournal { pathJournal: PathBuf, sProjectUuid: String }

impl MigrationJournal {
    pub(crate) fn frecordLocate(pathHome: &Path, sProjectUuid: &str) -> Result<Self, String> {
        if sProjectUuid.is_empty() || sProjectUuid.contains('/') || sProjectUuid.starts_with('.') {
            return Err(format!("not a project identity: {}", fsRepresentPythonText(sProjectUuid)));
        }
        Ok(Self { pathJournal: pathHome.join(format!(".vaibify/migrations/zenodo-{sProjectUuid}.json")), sProjectUuid: sProjectUuid.to_owned() })
    }

    /// Hold the lock of a whole pass over the places. It is taken before the lock of a single
    /// change and never while that one is held.
    pub(crate) fn ffileHoldPassLock(&self) -> io::Result<File> {
        let mut sPass = self.pathJournal.clone().into_os_string();
        sPass.push(".pass");
        ffileHoldRecordLock(Path::new(&sPass))
    }

    /// Read the journal. A missing file is an empty journal and a damaged one is an error.
    pub(crate) fn fjsonRead(&self) -> Result<Value, String> {
        let sShown = self.pathJournal.display();
        let sContent = match fsReadOrdinaryFile(&self.pathJournal) {
            Err(errorIo) if errorIo.kind() == io::ErrorKind::NotFound => return Ok(json!({"sProjectUuid": self.sProjectUuid, "dictSlots": {}})),
            resultContent => resultContent.map_err(|errorIo| format!("{sShown}: {errorIo}"))?,
        };
        let jsonJournal: Value = serde_json::from_str(&sContent).map_err(|errorJson| format!("{sShown}: {errorJson}"))?;
        if jsonJournal["dictSlots"].is_object() { Ok(jsonJournal) } else { Err(format!("the migration journal {sShown} is not well formed")) }
    }

    /// Read, change and write the journal while its lock is held. When the change refuses,
    /// nothing is written. Returns a sentence for the log when the folder could not be synced.
    pub(crate) fn foptionalsChange(&self, fnChange: impl Fn(&mut Value) -> Result<(), String>) -> Result<Option<String>, String> {
        let fsDescribe = |errorIo: io::Error| format!("{}: {errorIo}", self.pathJournal.display());
        let _fileLock = ffileHoldRecordLock(&self.pathJournal).map_err(fsDescribe)?;
        let mut jsonJournal = self.fjsonRead()?;
        fnChange(&mut jsonJournal)?;
        foptionalsWriteFileDurably(&self.pathJournal, fsWriteIndentedJson(&jsonJournal)?.as_bytes(), 0o600).map_err(fsDescribe)
    }
}

/// Write what is new about one place, and when.
pub(crate) fn fnUpdateSlot(jsonJournal: &mut Value, sSlot: &str, dictFields: Map<String, Value>, sNow: &str) -> Result<(), String> {
    let jsonSlot = &mut jsonJournal["dictSlots"][sSlot];
    if jsonSlot.is_null() { *jsonSlot = json!({}); }
    let dictSlot = jsonSlot.as_object_mut().ok_or_else(|| format!("the migration journal holds no record at {}", fsRepresentPythonText(sSlot)))?;
    dictSlot.extend(dictFields);
    dictSlot.insert("sUpdatedAt".into(), json!(sNow));
    Ok(())
}

/// The fields for a login that was tried on the host: with what result, and on which service.
pub(crate) fn fdictDescribeValidation(sOutcome: &str, sDetail: &str, sInstance: &str, sNow: &str) -> Map<String, Value> {
    Map::from_iter([("dictValidation".to_owned(), json!({"sOutcome": sOutcome, "sDetail": sDetail, "sAt": sNow})), ("sProposedInstance".to_owned(), json!(sInstance))])
}

fn fbWasAdvised(jsonJournal: &Value) -> bool { !fsReadLooseText(&jsonJournal["bRotationAdvised"]).is_empty() }

/// Note that a login stood in the container, where others may have read it: the user should make
/// a new one. A login found after the user's answer asks again.
pub(crate) fn fnAdviseRotation(jsonJournal: &mut Value, sNow: &str) {
    if !fbWasAdvised(jsonJournal) {
        jsonJournal["bRotationAdvised"] = json!(true);
        jsonJournal["sRotationAdvisedAt"] = json!(sNow);
    }
    jsonJournal["sLastTokenFoundAt"] = json!(sNow);
}

/// Record that the user made new logins, or keeps the old ones.
pub(crate) fn fnDecideRotation(jsonJournal: &mut Value, sDecision: &str, sNow: &str) -> Result<(), String> {
    if !LIST_DECISIONS.contains(&sDecision) {
        return Err(format!("{} is not a rotation decision; the decisions are {}", fsRepresentPythonText(sDecision), fsRepresentPythonNames(&LIST_DECISIONS)));
    }
    if !fbWasAdvised(jsonJournal) { return Err("No token was found in this project's container, so there is no rotation to decide.".into()); }
    jsonJournal["sRotationDecision"] = json!(sDecision);
    jsonJournal["sRotationDecidedAt"] = json!(sNow);
    Ok(())
}

/// Say whether the user still has to answer: no answer yet, or a login was found after it.
pub(crate) fn fbIsRotationOpen(jsonJournal: &Value) -> bool {
    let sDecided = jsonJournal["sRotationDecidedAt"].as_str().unwrap_or_default();
    fbWasAdvised(jsonJournal) && (sDecided.is_empty() || jsonJournal["sLastTokenFoundAt"].as_str().unwrap_or_default() > sDecided)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnAskAgainForALoginFoundAfterTheAnswer() {
        let mut jsonJournal = json!({"dictSlots": {}});
        assert!(!fbIsRotationOpen(&jsonJournal));
        assert!(fnDecideRotation(&mut jsonJournal, "kept", "1").unwrap_err().starts_with("No token was found"));
        fnAdviseRotation(&mut jsonJournal, "2");
        assert!(fbIsRotationOpen(&jsonJournal));
        assert!(fnDecideRotation(&mut jsonJournal, "later", "3").unwrap_err().contains("['regenerated', 'kept']"));
        fnDecideRotation(&mut jsonJournal, "kept", "3").unwrap();
        assert!(!fbIsRotationOpen(&jsonJournal));
        fnAdviseRotation(&mut jsonJournal, "4");
        assert!(fbIsRotationOpen(&jsonJournal));
        assert_eq!(jsonJournal["sRotationAdvisedAt"], "2");
    }

    #[test]
    fn fnKeepTheStatesOfAllPlaces() {
        let pathHome = std::env::temp_dir().join(format!("migrationJournal-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&pathHome);
        std::fs::create_dir(&pathHome).unwrap();
        let recordJournal = MigrationJournal::frecordLocate(&pathHome, "u1").unwrap();
        // The lock of the pass is held during the changes, so the two locks must not be one file.
        let filePass = recordJournal.ffileHoldPassLock().unwrap();
        for (sSlot, sState) in [("one", "staged"), ("two", "absent"), ("one", "removed")] {
            let dictFields = json!({"sState": sState, "sReason": ""}).as_object().unwrap().clone();
            assert_eq!(recordJournal.foptionalsChange(|jsonJournal| fnUpdateSlot(jsonJournal, sSlot, dictFields.clone(), "T")).unwrap(), None);
        }
        drop(filePass);
        recordJournal.foptionalsChange(|jsonJournal| fnUpdateSlot(jsonJournal, "one", fdictDescribeValidation("accepted", "", "sandbox", "U"), "U")).unwrap();
        let jsonJournal = recordJournal.fjsonRead().unwrap();
        assert_eq!(jsonJournal["dictSlots"], json!({"two": {"sState": "absent", "sReason": "", "sUpdatedAt": "T"}, "one": {"sState": "removed", "sReason": "",
            "dictValidation": {"sOutcome": "accepted", "sDetail": "", "sAt": "U"}, "sProposedInstance": "sandbox", "sUpdatedAt": "U"}}));
        assert_eq!(["one", "two"].map(|sSlot| fbIsFinishedState(jsonJournal["dictSlots"][sSlot]["sState"].as_str().unwrap())), [false, true]);
        assert!(recordJournal.foptionalsChange(|_| Err("no".into())).is_err());
        std::fs::write(&recordJournal.pathJournal, r#"{"dictSlots": []}"#).unwrap();
        assert!(recordJournal.fjsonRead().unwrap_err().ends_with("is not well formed"));
        assert!(recordJournal.foptionalsChange(|_| Ok(())).is_err());
        for sIdentity in ["", "a/b", ".x"] { assert!(MigrationJournal::frecordLocate(&pathHome, sIdentity).is_err()); }
        std::fs::remove_dir_all(pathHome).unwrap();
    }
}
