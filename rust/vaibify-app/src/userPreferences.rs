//! What the user chose for all projects on this computer, in `~/.vaibify/preferences.json`: how
//! long vaibify stays without anybody using it, and which projects run on this computer itself
//! although vaibify warned. A project is named by its real folder and not by its name, so another
//! project that gets the same name is warned about again.
//!
//! A damaged file counts as empty, because a lost choice must not stop vaibify. It is set aside before
//! a new one takes its place, since only this program may fail to understand it. One that is there
//! and cannot be read is never replaced, since it may be whole.
#![forbid(unsafe_code)]

use std::io;
use std::path::Path;
use serde_json::{json, Value};

use crate::durableFile::{foptionalsWriteFileDurably, fsReadOrdinaryFile};
use crate::pythonValues::{fsRepresentPythonText, fsWriteIndentedJson};
use crate::rebuildLock::ffileOpenLock;
use crate::sessionTimeout::foptionaldParseTimeoutSeconds;
use vaibify_runtime::journalBridge::fsComputeJournalBytesSha256;

const S_WARNINGS: &str = "dictHostWarningAcknowledged";
/// The names of the three stored times: without a user, of a whole session, and since the last use.
pub(crate) const LIST_TIMEOUTS: [&str; 3] = ["sIdleTimeoutSeconds", "sSessionCapSeconds", "sSlidingIdleSeconds"];

/// Read the choices. The second answer says that the file is there and holds something else.
fn ftRead(pathVaibify: &Path) -> io::Result<(Value, bool)> {
    let optionalsContent = match fsReadOrdinaryFile(&pathVaibify.join("preferences.json")) {
        Err(errorIo) if errorIo.kind() == io::ErrorKind::NotFound => return Ok((json!({S_WARNINGS: {}}), false)),
        Err(errorIo) if errorIo.kind() == io::ErrorKind::InvalidData => None,
        resultContent => Some(resultContent?),
    };
    let optionaljsonRead = optionalsContent.and_then(|sContent| serde_json::from_str::<Value>(&sContent).ok()).filter(Value::is_object);
    let bDamaged = optionaljsonRead.is_none();
    let mut jsonPreferences = optionaljsonRead.unwrap_or_else(|| json!({}));
    if !jsonPreferences[S_WARNINGS].is_object() { jsonPreferences[S_WARNINGS] = json!({}); }
    Ok((jsonPreferences, bDamaged))
}

/// Read all choices. What cannot be read counts as not chosen, and nobody is told before the next change.
pub(crate) fn fjsonReadPreferences(pathVaibify: &Path) -> Value { ftRead(pathVaibify).map_or_else(|_| json!({S_WARNINGS: {}}), |(jsonPreferences, _)| jsonPreferences) }

/// Change the choices while nobody else does. Python locks the same file. This can wait for a long
/// time, so it belongs on a worker thread. A sentence for the log comes back when the old file was
/// set aside or when the folder could not be synced.
fn foptionalsChange(pathVaibify: &Path, fnChange: impl Fn(&mut Value)) -> io::Result<Option<String>> {
    std::fs::create_dir_all(pathVaibify)?;
    let fileLock = ffileOpenLock(&pathVaibify.join("preferences.lock"), true)?;
    // A signal can end the wait early, without the lock.
    while let Err(errorIo) = fileLock.lock() { if errorIo.kind() != io::ErrorKind::Interrupted { return Err(errorIo); } }
    let (mut jsonPreferences, bDamaged) = ftRead(pathVaibify)?;
    let (pathFile, mut saSentences) = (pathVaibify.join("preferences.json"), Vec::new());
    if bDamaged {
        // Python can read a few files that serde_json cannot, such as one with half a character.
        let baOld = std::fs::read(&pathFile)?;
        let sKept = format!("preferences.json.damaged-{}", &fsComputeJournalBytesSha256(&baOld)[..8]);
        saSentences.extend(foptionalsWriteFileDurably(&pathVaibify.join(&sKept), &baOld, 0o600)?);
        saSentences.push(format!("Your stored preferences could not be understood and start anew. The old file is kept as {sKept}."));
    }
    fnChange(&mut jsonPreferences);
    let sContent = fsWriteIndentedJson(&jsonPreferences).map_err(io::Error::other)? + "\n";
    saSentences.extend(foptionalsWriteFileDurably(&pathFile, sContent.as_bytes(), 0o600)?);
    Ok((!saSentences.is_empty()).then(|| saSentences.join(" ")))
}

fn fsDescribe(errorIo: io::Error) -> String { format!("Your preferences could not be stored: {errorIo}") }

/// Whether the user has seen the warning for the project in this folder.
pub(crate) fn fbSawHostWarning(pathVaibify: &Path, pathProject: &Path) -> bool {
    std::fs::canonicalize(pathProject).is_ok_and(|pathReal| pathReal.to_str().is_some_and(|sReal| fjsonReadPreferences(pathVaibify)[S_WARNINGS].get(sReal).is_some()))
}

/// Note that the user has seen the warning for the project in this folder.
pub(crate) fn foptionalsNoteHostWarning(pathVaibify: &Path, pathProject: &Path, sNow: &str) -> Result<Option<String>, String> {
    let pathReal = std::fs::canonicalize(pathProject).map_err(fsDescribe)?;
    let sReal = pathReal.to_str().ok_or("Your preferences could not be stored: the name of the project's folder is not valid Unicode")?;
    foptionalsChange(pathVaibify, |jsonPreferences| jsonPreferences[S_WARNINGS][sReal] = json!(sNow)).map_err(fsDescribe)
}

/// Read one of the stored times as the user wrote it. Nothing means that none is stored.
pub(crate) fn foptionalsReadTimeout(pathVaibify: &Path, sKey: &str) -> Option<String> {
    fjsonReadPreferences(pathVaibify)[sKey].as_str().filter(|sValue| !sValue.is_empty()).map(str::to_owned)
}

/// Store one of the times: a number of seconds, or a word like "never". Anything else is refused.
pub(crate) fn foptionalsStoreTimeout(pathVaibify: &Path, sKey: &str, sValue: &str) -> Result<Option<String>, String> {
    if !LIST_TIMEOUTS.contains(&sKey) { return Err(format!("{} is not a stored time", fsRepresentPythonText(sKey))); }
    if foptionaldParseTimeoutSeconds(sValue).is_none() { return Err(format!("{} is neither a number of seconds nor 'never'", fsRepresentPythonText(sValue))); }
    foptionalsChange(pathVaibify, |jsonPreferences| jsonPreferences[sKey] = json!(sValue)).map_err(fsDescribe)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::{os::unix::fs::{symlink, PermissionsExt}, path::PathBuf};

    fn fpathMakeVaibify(sName: &str) -> PathBuf {
        let pathVaibify = std::env::temp_dir().join(format!("userPreferences-{}-{sName}", std::process::id()));
        let _ = std::fs::remove_dir_all(&pathVaibify);
        pathVaibify
    }

    #[test]
    fn fnKeepEveryChoiceBesideTheOthers() {
        let pathVaibify = fpathMakeVaibify("kept");
        let pathFile = pathVaibify.join("preferences.json");
        assert_eq!(fjsonReadPreferences(&pathVaibify), json!({S_WARNINGS: {}}));
        assert!(!pathVaibify.exists());
        assert_eq!(foptionalsStoreTimeout(&pathVaibify, "sSessionCapSeconds", "never"), Ok(None));
        std::fs::write(&pathFile, r#"{"sSessionCapSeconds": "never", "other": [1], "sIdleTimeoutSeconds": 7}"#).unwrap();
        assert_eq!(foptionalsStoreTimeout(&pathVaibify, "sSlidingIdleSeconds", "60"), Ok(None));
        assert_eq!(fjsonReadPreferences(&pathVaibify), json!({S_WARNINGS: {}, "sSessionCapSeconds": "never", "other": [1], "sIdleTimeoutSeconds": 7, "sSlidingIdleSeconds": "60"}));
        assert_eq!([0, 1, 2].map(|iKey| foptionalsReadTimeout(&pathVaibify, LIST_TIMEOUTS[iKey])), [None, Some("never".into()), Some("60".into())]);
        assert_eq!(std::fs::metadata(&pathFile).unwrap().permissions().mode() & 0o777, 0o600);
        for (sKey, sValue) in [("sSessionCapSeconds", "-1"), ("sSessionCapSeconds", ""), ("sSessionCapSeconds", "soon"), ("other", "60")] {
            assert!(foptionalsStoreTimeout(&pathVaibify, sKey, sValue).is_err(), "{sKey} {sValue}");
        }
        std::fs::remove_dir_all(&pathVaibify).unwrap();
    }

    #[test]
    fn fnKnowAProjectByItsRealFolder() {
        let pathVaibify = fpathMakeVaibify("warned");
        for sFolder in ["real", "other"] { std::fs::create_dir_all(pathVaibify.join(sFolder)).unwrap(); }
        symlink(pathVaibify.join("real"), pathVaibify.join("link")).unwrap();
        assert_eq!(foptionalsNoteHostWarning(&pathVaibify, &pathVaibify.join("link"), "now"), Ok(None));
        let fbSaw = |sFolder: &str| fbSawHostWarning(&pathVaibify, &pathVaibify.join(sFolder));
        assert_eq!((fbSaw("real"), fbSaw("link"), fbSaw("other/../real"), fbSaw("other"), fbSaw("gone")), (true, true, true, false, false));
        assert!(foptionalsNoteHostWarning(&pathVaibify, &pathVaibify.join("gone"), "now").is_err());
        std::fs::remove_dir_all(&pathVaibify).unwrap();
    }

    #[test]
    fn fnReplaceADamagedFileButNoneThatCannotBeRead() {
        let pathVaibify = fpathMakeVaibify("damaged");
        std::fs::create_dir_all(&pathVaibify).unwrap();
        let pathFile = pathVaibify.join("preferences.json");
        let mut setKept = std::collections::HashSet::new();
        // Python writes the last one for a folder whose name is not valid Unicode, and can read it.
        for baContent in [&b"{"[..], b"[1]", b"\xff", br#"{"sSessionCapSeconds": "never", "dictHostWarningAcknowledged": {"/a\udcff": "now"}}"#] {
            std::fs::write(&pathFile, baContent).unwrap();
            assert_eq!(fjsonReadPreferences(&pathVaibify), json!({S_WARNINGS: {}}));
            let sTold = foptionalsStoreTimeout(&pathVaibify, "sSlidingIdleSeconds", "60").unwrap().unwrap();
            let sKept = sTold.strip_suffix('.').and_then(|sStart| sStart.rsplit_once(" kept as ")).unwrap().1;
            assert!(setKept.insert(sKept.to_owned()), "{sKept}");
            assert_eq!(std::fs::read(pathVaibify.join(sKept)).unwrap(), baContent);
            assert_eq!(foptionalsStoreTimeout(&pathVaibify, "sIdleTimeoutSeconds", "9"), Ok(None));
            assert_eq!(foptionalsReadTimeout(&pathVaibify, "sSlidingIdleSeconds").as_deref(), Some("60"));
        }
        std::fs::write(&pathFile, r#"{"dictHostWarningAcknowledged": 1}"#).unwrap();
        assert_eq!(fjsonReadPreferences(&pathVaibify), json!({S_WARNINGS: {}}));
        std::fs::remove_file(&pathFile).unwrap();
        // A link to itself cannot be read, but it could be replaced.
        symlink(&pathFile, &pathFile).unwrap();
        assert_eq!(fjsonReadPreferences(&pathVaibify), json!({S_WARNINGS: {}}));
        assert!(foptionalsStoreTimeout(&pathVaibify, "sSlidingIdleSeconds", "60").is_err() && pathFile.is_symlink());
        std::fs::remove_dir_all(&pathVaibify).unwrap();
    }
}
