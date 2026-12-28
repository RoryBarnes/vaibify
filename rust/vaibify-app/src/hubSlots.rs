//! Which hubs and viewers of vaibify run on this computer. Each holds the lock of its own file,
//! `~/.vaibify/sessions/<process id>.slot`, as long as it lives, and the system frees the lock when
//! it ends. The lock alone says whether it lives; what stands in the file only describes it.
//! The number of them is limited, so that a script that starts vaibify in a loop does no harm.
#![forbid(unsafe_code)]

use std::fs::{File, TryLockError};
use std::io::{self, Seek, Write};
use std::path::{Path, PathBuf};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use serde_json::{json, Value};

use crate::calendarClock::{foptionaliReadUtcMicroseconds, I_UNIX_EPOCH_MICROSECONDS};
use crate::durableFile::{fnMakePrivateFolder, fsReadOrdinaryFile};
use crate::ownedChild::{foptionalsReadCurrentClaimIso, ftObserveProcessClaim, ProcessClaimObservation};
use crate::pythonValues::fsWriteIndentedJson;
use crate::rebuildLock::{fbIsStillThePath, ffileOpenLock};

const I_MAXIMUM_SESSIONS: usize = 99;
const I_ATTEMPTS: usize = 50;

/// The place of this process in the list. It is given up when this is dropped.
#[derive(Debug)]
#[must_use = "the place is given up as soon as nothing holds it"]
pub(crate) struct HubSlot { fileSlot: File, pathSlot: PathBuf }

impl Drop for HubSlot {
    fn drop(&mut self) {
        // The file goes while the lock is still held, so that it is never the file of somebody else.
        if fbIsStillThePath(&self.fileSlot, &self.pathSlot) { let _ = std::fs::remove_file(&self.pathSlot); }
    }
}

fn fpathFindFolder(pathVaibify: &Path) -> PathBuf { pathVaibify.join("sessions") }

/// List the files of all sessions by name. A folder that is missing or cannot be read has none.
fn flistFindSlots(pathVaibify: &Path) -> Vec<PathBuf> {
    let mut listSlots: Vec<PathBuf> = std::fs::read_dir(fpathFindFolder(pathVaibify)).into_iter().flatten().flatten().map(|recordEntry| recordEntry.path())
        .filter(|pathSlot| pathSlot.to_str().is_some_and(|sPath| sPath.ends_with(".slot"))).collect();
    listSlots.sort();
    listSlots
}

/// Whether a living process holds the lock. The question is asked with a shared lock, so that two
/// who ask at the same time do not take each other for a hub.
fn fbIsHeld(pathSlot: &Path) -> bool {
    ffileOpenLock(pathSlot, false).is_ok_and(|fileSlot| matches!(fileSlot.try_lock_shared(), Err(TryLockError::WouldBlock)))
}

/// Read what a session says of itself. A file that is damaged or only half written says nothing.
fn fjsonReadSlot(pathSlot: &Path) -> Value {
    fsReadOrdinaryFile(pathSlot).ok().and_then(|sContent| serde_json::from_str(&sContent).ok()).unwrap_or_default()
}

/// Read the process of a session, from the name of its file when the file does not say.
fn foptionaliReadProcess(pathSlot: &Path, jsonSlot: &Value) -> Option<i32> {
    jsonSlot["iPid"].as_i64().and_then(|iPid| i32::try_from(iPid).ok()).filter(|iPid| *iPid > 0)
        .or_else(|| pathSlot.file_stem()?.to_str()?.parse().ok().filter(|iPid| *iPid > 0))
}

/// Read when a session began. A time without an offset, as an old vaibify wrote it, counts as unknown.
fn foptionalrecordReadStart(jsonSlot: &Value) -> Option<SystemTime> {
    let iMicroseconds = foptionaliReadUtcMicroseconds(jsonSlot["sStartedIso"].as_str()?)?.checked_sub(I_UNIX_EPOCH_MICROSECONDS)?;
    UNIX_EPOCH.checked_add(Duration::from_micros(u64::try_from(iMicroseconds).ok()?))
}

/// Whether the process of a session is gone, also when its number now belongs to a process that
/// began later. In doubt it is not.
async fn fbIsLeftOver(pathSlot: &Path) -> bool {
    let jsonSlot = fjsonReadSlot(pathSlot);
    let Some(iPid) = foptionaliReadProcess(pathSlot, &jsonSlot) else { return true; };
    matches!(ftObserveProcessClaim((iPid, foptionalrecordReadStart(&jsonSlot))).await, Ok((ProcessClaimObservation::Missing | ProcessClaimObservation::LaterThanClaim, _)))
}

/// Remove the files of sessions that are gone. One whose lock is held stays, whatever stands in it.
async fn fnRemoveLeftOvers(pathVaibify: &Path) {
    for pathSlot in flistFindSlots(pathVaibify) {
        let optionalsJudged = fsReadOrdinaryFile(&pathSlot).ok();
        if !fbIsLeftOver(&pathSlot).await { continue; }
        let Ok(fileSlot) = ffileOpenLock(&pathSlot, false) else { continue; };
        // A hub that has just started may have written the file anew before it was locked here.
        if fileSlot.try_lock().is_ok() && fsReadOrdinaryFile(&pathSlot).ok() == optionalsJudged { drop(HubSlot { fileSlot, pathSlot }); }
    }
}

/// Take a place in the list for this process, or say why there is none.
pub(crate) async fn frecordTakeSlot(pathVaibify: &Path, sRole: &str, iPort: u16, sVersion: &str) -> Result<HubSlot, String> {
    let (pathFolder, iPid) = (fpathFindFolder(pathVaibify), std::process::id());
    let pathSlot = pathFolder.join(format!("{iPid}.slot"));
    let fsDescribe = |errorIo: io::Error| format!("The list of vaibify sessions, {}, could not be written: {errorIo}", pathFolder.display());
    fnMakePrivateFolder(&pathFolder).map_err(fsDescribe)?;
    fnRemoveLeftOvers(pathVaibify).await;
    let iActive = flistFindSlots(pathVaibify).iter().filter(|pathOther| fbIsHeld(pathOther)).count();
    if iActive >= I_MAXIMUM_SESSIONS {
        return Err(format!("Vaibify session limit reached: {iActive}/{I_MAXIMUM_SESSIONS} already running. Close an existing session or raise the limit."));
    }
    let sStartedAt = foptionalsReadCurrentClaimIso().ok_or("The clock of this computer cannot be read.")?;
    let sContent = fsWriteIndentedJson(&json!({"iPid": iPid, "sRole": sRole, "iPort": iPort, "sStartedIso": sStartedAt, "sVaibifyVersion": sVersion}))?;
    for _ in 0..I_ATTEMPTS {
        let mut fileSlot = ffileOpenLock(&pathSlot, true).map_err(fsDescribe)?;
        match fileSlot.try_lock() {
            Ok(()) => {}
            // Somebody may just be asking whether this place is taken.
            Err(TryLockError::WouldBlock) => { tokio::time::sleep(Duration::from_millis(10)).await; continue; }
            Err(TryLockError::Error(errorIo)) => return Err(fsDescribe(errorIo)),
        }
        // Another vaibify may have removed the file of an earlier process with this number.
        if !fbIsStillThePath(&fileSlot, &pathSlot) { continue; }
        fileSlot.set_len(0).and_then(|()| fileSlot.rewind()).and_then(|()| fileSlot.write_all(sContent.as_bytes())).map_err(fsDescribe)?;
        return Ok(HubSlot { fileSlot, pathSlot });
    }
    Err(format!("The place of this process in the list of vaibify sessions, {}, is already taken.", pathSlot.display()))
}

/// Describe every session that lives, in the order of the file names.
pub(crate) fn flistReadSessions(pathVaibify: &Path) -> Vec<Value> {
    flistFindSlots(pathVaibify).iter().filter(|pathSlot| fbIsHeld(pathSlot)).map(|pathSlot| {
        let jsonSlot = fjsonReadSlot(pathSlot);
        json!({"iPid": foptionaliReadProcess(pathSlot, &jsonSlot).unwrap_or(0), "sRole": jsonSlot["sRole"], "iPort": jsonSlot["iPort"], "sStartedIso": jsonSlot["sStartedIso"], "bAlive": true})
    }).collect()
}

/// Find the hub that lives and uses this port. Who wants the port can then tell an own hub that is
/// about to end from a foreign program.
pub(crate) fn foptionaljsonFindHub(pathVaibify: &Path, iPort: u16) -> Option<Value> {
    flistFindSlots(pathVaibify).iter().filter(|pathSlot| fbIsHeld(pathSlot)).map(|pathSlot| fjsonReadSlot(pathSlot))
        .find(|jsonSlot| jsonSlot["sRole"] == "hub" && jsonSlot["iPort"] == iPort)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::{fs::Permissions, os::unix::fs::PermissionsExt};

    fn fpathMakeVaibify(sName: &str) -> PathBuf {
        let pathVaibify = std::env::temp_dir().join(format!("hubSlots-{}-{sName}", std::process::id()));
        let _ = std::fs::remove_dir_all(&pathVaibify);
        std::fs::create_dir_all(fpathFindFolder(&pathVaibify)).unwrap();
        pathVaibify
    }

    fn ffileHold(pathVaibify: &Path, sName: &str, sContent: &str) -> File {
        let pathSlot = fpathFindFolder(pathVaibify).join(sName);
        std::fs::write(&pathSlot, sContent).unwrap();
        let fileSlot = File::open(pathSlot).unwrap();
        fileSlot.try_lock().unwrap();
        fileSlot
    }

    /// Remove leftovers until this one is gone. A computer under load may not say in time when a
    /// process began, and then the file rightly stays.
    async fn fnRemoveAtLast(pathVaibify: &Path, sName: &str) {
        for _ in 0..30 {
            fnRemoveLeftOvers(pathVaibify).await;
            if !fpathFindFolder(pathVaibify).join(sName).exists() { return; }
            tokio::time::sleep(Duration::from_millis(100)).await;
        }
    }

    #[tokio::test]
    async fn fnWaitForOneWhoOnlyAsksAndSpareAForeignFile() {
        let pathVaibify = fpathMakeVaibify("wait");
        let fileAsking = ffileHold(&pathVaibify, &format!("{}.slot", std::process::id()), &"x".repeat(999));
        let taskAsking = std::thread::spawn(move || { std::thread::sleep(Duration::from_millis(100)); fileAsking.unlock().unwrap(); });
        let recordSlot = frecordTakeSlot(&pathVaibify, "viewer", 1, "").await.unwrap();
        taskAsking.join().unwrap();
        assert_eq!(flistReadSessions(&pathVaibify)[0]["sRole"], "viewer");
        let pathSlot = recordSlot.pathSlot.clone();
        std::fs::remove_file(&pathSlot).unwrap();
        std::fs::write(&pathSlot, "of somebody else").unwrap();
        drop(recordSlot);
        assert_eq!(std::fs::read_to_string(&pathSlot).unwrap(), "of somebody else");
        std::fs::remove_dir_all(pathVaibify).unwrap();
    }

    #[tokio::test]
    async fn fnHoldAPlaceAsLongAsTheHubLives() {
        let pathVaibify = fpathMakeVaibify("own");
        std::fs::set_permissions(fpathFindFolder(&pathVaibify), Permissions::from_mode(0o755)).unwrap();
        let recordSlot = frecordTakeSlot(&pathVaibify, "hub", 8050, "2.0").await.unwrap();
        let fiReadMode = |pathFile: &Path| std::fs::metadata(pathFile).unwrap().permissions().mode() & 0o777;
        assert_eq!((fiReadMode(&fpathFindFolder(&pathVaibify)), fiReadMode(&recordSlot.pathSlot)), (0o700, 0o600));
        let listSessions = flistReadSessions(&pathVaibify);
        assert_eq!(listSessions, [json!({"iPid": std::process::id(), "sRole": "hub", "iPort": 8050, "sStartedIso": listSessions[0]["sStartedIso"], "bAlive": true})]);
        assert!(foptionalrecordReadStart(&listSessions[0]).unwrap().elapsed().unwrap() < Duration::from_secs(60));
        assert_eq!(foptionaljsonFindHub(&pathVaibify, 8050).unwrap()["sVaibifyVersion"], "2.0");
        assert!(foptionaljsonFindHub(&pathVaibify, 8051).is_none());
        assert!(frecordTakeSlot(&pathVaibify, "hub", 8050, "2.0").await.unwrap_err().ends_with("is already taken."));
        let pathSlot = recordSlot.pathSlot.clone();
        drop(recordSlot);
        assert!(!pathSlot.exists() && flistReadSessions(&pathVaibify).is_empty() && foptionaljsonFindHub(&pathVaibify, 8050).is_none());
        std::fs::remove_dir_all(pathVaibify).unwrap();
    }

    #[tokio::test]
    async fn fnRemoveOnlyWhatNobodyCanStillHold() {
        let (pathVaibify, iOwn) = (fpathMakeVaibify("gone"), std::process::id());
        let pathFolder = fpathFindFolder(&pathVaibify);
        // No system gives out a process number this high.
        let fileHeld = ffileHold(&pathVaibify, "2147483646.slot", "{}");
        for (sName, sContent) in [("2147483645.slot", String::new()), ("x.slot", "{".into()), ("note.txt", String::new()), ("a.slot", format!("{{\"iPid\": {iOwn}, \"sStartedIso\": \"2001-01-01T00:00:00+00:00\"}}")),
            ("b.slot", format!("{{\"iPid\": {iOwn}, \"sStartedIso\": \"2201-01-01T00:00:00+00:00\"}}")), ("c.slot", format!("{{\"iPid\": {iOwn}, \"sStartedIso\": \"2001-01-01T00:00:00\"}}")), ("d.slot", "{\"iPid\": 2147483645}".into())] {
            std::fs::write(pathFolder.join(sName), sContent).unwrap();
        }
        std::fs::write(pathFolder.join(format!("{iOwn}.slot")), "{\"iPid\": true}").unwrap();
        fnRemoveAtLast(&pathVaibify, "a.slot").await;
        let fsaList = || { let mut saNames: Vec<String> = std::fs::read_dir(&pathFolder).unwrap().map(|resultEntry| resultEntry.unwrap().file_name().into_string().unwrap()).collect(); saNames.sort(); saNames };
        let mut saKept = vec!["2147483646.slot".to_owned(), "b.slot".into(), "c.slot".into(), "note.txt".into(), format!("{iOwn}.slot")];
        saKept.sort();
        assert_eq!(fsaList(), saKept);
        // Dropping it is not enough: a program that another test starts may hold a copy for a moment.
        fileHeld.unlock().unwrap();
        fnRemoveAtLast(&pathVaibify, "2147483646.slot").await;
        assert!(!fsaList().contains(&"2147483646.slot".to_owned()));
        std::fs::remove_dir_all(pathVaibify).unwrap();
    }

    #[tokio::test]
    async fn fnRefuseOneSessionTooMany() {
        let pathVaibify = fpathMakeVaibify("many");
        // One locked file with many names, because a process may not be allowed a hundred open files.
        let fileHeld = ffileHold(&pathVaibify, "2147483000.slot", "");
        let fpathName = |iSlot: usize| fpathFindFolder(&pathVaibify).join(format!("{}.slot", 2_147_483_000 + iSlot));
        for iSlot in 1..I_MAXIMUM_SESSIONS { std::fs::hard_link(fpathName(0), fpathName(iSlot)).unwrap(); }
        assert_eq!(frecordTakeSlot(&pathVaibify, "hub", 1, "").await.unwrap_err(), "Vaibify session limit reached: 99/99 already running. Close an existing session or raise the limit.");
        std::fs::remove_file(fpathName(5)).unwrap();
        std::fs::write(fpathFindFolder(&pathVaibify).join("free.slot"), format!("{{\"iPid\": {}}}", std::process::id())).unwrap();
        drop(frecordTakeSlot(&pathVaibify, "hub", 1, "").await.unwrap());
        drop(fileHeld);
        std::fs::remove_dir_all(pathVaibify).unwrap();
    }

    #[test]
    fn fnTakeNobodyWhoAsksForAHub() {
        let pathVaibify = fpathMakeVaibify("ask");
        let fileSlot = ffileHold(&pathVaibify, "7.slot", "{\"sRole\": \"viewer\", \"iPort\": 5}");
        assert_eq!(flistReadSessions(&pathVaibify), [json!({"iPid": 7, "sRole": "viewer", "iPort": 5, "sStartedIso": null, "bAlive": true})]);
        std::fs::write(fpathFindFolder(&pathVaibify).join("8.slot"), "{\"sRole\": \"hub\", \"iPort\": 5}").unwrap();
        assert!(foptionaljsonFindHub(&pathVaibify, 5).is_none() && flistReadSessions(&pathVaibify).len() == 1);
        fileSlot.unlock().unwrap();
        fileSlot.try_lock_shared().unwrap();
        assert!(flistReadSessions(&pathVaibify).is_empty());
        std::fs::remove_dir_all(pathVaibify).unwrap();
    }
}
