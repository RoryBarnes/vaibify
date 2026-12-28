//! What the builds of a project leave on this computer: the folders of failed builds, kept in
//! `~/.vaibify/build`, and a note about the last build in `~/.vaibify/cache`. This deletes files, so
//! it matters most what it leaves alone. A folder belongs to a project only when its whole name is
//! the project's name, a hyphen and the eight characters that make it unique. Otherwise the
//! project `rock` would take the folders of `rock-salt`. What another project could own stays.
//!
//! What belongs to no project in the list is only named and never deleted, because taking a
//! project off the list promises to delete nothing. The caller must not come here when the list
//! of projects could not be read or was damaged: an empty list protects nobody. The path of vaibify's
//! folder must be absolute.
#![forbid(unsafe_code)]

use std::cmp::Reverse;
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::time::SystemTime;

const S_NOTE_ENDING: &str = "-arg-hash";

fn fbIsBuildFolderOf(sEntry: &str, sProject: &str) -> bool {
    sEntry.strip_prefix(sProject).and_then(|sRest| sRest.strip_prefix('-'))
        .is_some_and(|sUnique| sUnique.len() == 8 && sUnique.bytes().all(|iByte| iByte.is_ascii_alphanumeric() || iByte == b'_'))
}

fn fbIsNoteOf(sEntry: &str, sProject: &str) -> bool { sEntry.strip_suffix(S_NOTE_ENDING) == Some(sProject) }

/// Name what lies directly in a folder. A folder that is missing or closed holds nothing for us.
fn flistNameEntries(pathFolder: &Path) -> Vec<String> {
    let mut listEntries: Vec<String> = std::fs::read_dir(pathFolder).into_iter().flatten().flatten().filter_map(|recordEntry| recordEntry.file_name().into_string().ok()).collect();
    listEntries.sort();
    listEntries
}

/// Find what the project alone owns in one folder. The second list says what was left alone.
fn ftFindOwned(pathFolder: &Path, sProject: &str, listProjects: &[String], fbBelongs: impl Fn(&str, &str) -> bool) -> (Vec<PathBuf>, Vec<String>) {
    let (mut listOwned, mut listLog) = (Vec::new(), Vec::new());
    if sProject.is_empty() { return (listOwned, listLog); }
    for sEntry in flistNameEntries(pathFolder).into_iter().filter(|sEntry| fbBelongs(sEntry, sProject)) {
        // The name of another project can look like a build folder of this one.
        let bShared = listProjects.iter().any(|sOther| sOther != sProject && (*sOther == sEntry || fbIsNoteOf(&sEntry, sOther) || fbIsBuildFolderOf(&sEntry, sOther)));
        if bShared { listLog.push(format!("Residue {sEntry} left alone: another registered project could own it.")); } else { listOwned.push(pathFolder.join(sEntry)); }
    }
    (listOwned, listLog)
}

fn ftFindBuildFolders(pathVaibify: &Path, sProject: &str, listProjects: &[String]) -> (Vec<PathBuf>, Vec<String>) {
    ftFindOwned(&pathVaibify.join("build"), sProject, listProjects, fbIsBuildFolderOf)
}

/// Find everything that the builds of a project left here. Nothing is deleted.
pub(crate) fn ftFindLeftovers(pathVaibify: &Path, sProject: &str, listProjects: &[String]) -> (Vec<PathBuf>, Vec<String>) {
    let (mut listOwned, mut listLog) = ftFindBuildFolders(pathVaibify, sProject, listProjects);
    let (listNotes, listNotesLog) = ftFindOwned(&pathVaibify.join("cache"), sProject, listProjects, fbIsNoteOf);
    listOwned.extend(listNotes);
    listLog.extend(listNotesLog);
    (listOwned, listLog)
}

/// Delete each path and return those that are gone. A link is deleted and not what it leads to.
fn flistDelete(listPaths: Vec<PathBuf>, listLog: &mut Vec<String>) -> Vec<PathBuf> {
    listPaths.into_iter().filter(|pathOwned| {
        let bFolder = std::fs::symlink_metadata(pathOwned).is_ok_and(|recordEntry| recordEntry.is_dir());
        let resultDeleted = if bFolder { std::fs::remove_dir_all(pathOwned) } else { std::fs::remove_file(pathOwned) };
        if let Err(errorIo) = &resultDeleted { listLog.push(format!("Could not remove residue {}: {errorIo}", pathOwned.display())); }
        resultDeleted.is_ok()
    }).collect()
}

/// Delete everything that the builds of a project left here. The project itself is gone by then, so
/// a failure is only told: it returns what was deleted, and sentences for the log.
pub(crate) fn ftDeleteLeftovers(pathVaibify: &Path, sProject: &str, listProjects: &[String]) -> (Vec<PathBuf>, Vec<String>) {
    let (listOwned, mut listLog) = ftFindLeftovers(pathVaibify, sProject, listProjects);
    (flistDelete(listOwned, &mut listLog), listLog)
}

/// Keep the newest folders of failed builds and delete the older ones. They are counted and not
/// judged by age, because the user wants to look at the last failures, whenever they were.
/// Each time is read once: another build may change a folder meanwhile. The folder of a build that
/// still runs looks the same, so the caller must not come here beside a build of the same project.
pub(crate) fn ftDeleteOldBuildFolders(pathVaibify: &Path, sProject: &str, iKeep: usize, listProjects: &[String]) -> (Vec<PathBuf>, Vec<String>) {
    let (mut listOwned, mut listLog) = ftFindBuildFolders(pathVaibify, sProject, listProjects);
    listOwned.sort_by_cached_key(|pathOwned| Reverse(std::fs::metadata(pathOwned).and_then(|recordEntry| recordEntry.modified()).unwrap_or(SystemTime::UNIX_EPOCH)));
    let listOld = listOwned.split_off(iKeep.min(listOwned.len()));
    (flistDelete(listOld, &mut listLog), listLog)
}

/// Name what is left of projects that are not in the list, by project. The user decides about it.
pub(crate) fn fdictFindAbandoned(pathVaibify: &Path, listProjects: &[String]) -> BTreeMap<String, Vec<PathBuf>> {
    let (pathCache, pathBuild) = (pathVaibify.join("cache"), pathVaibify.join("build"));
    let mut dictAbandoned = BTreeMap::new();
    for sEntry in flistNameEntries(&pathCache) {
        let Some(sProject) = sEntry.strip_suffix(S_NOTE_ENDING).filter(|sProject| !listProjects.iter().any(|sKnown| sKnown == sProject)) else { continue };
        dictAbandoned.insert(sProject.to_owned(), vec![pathCache.join(&sEntry)]);
    }
    for sEntry in flistNameEntries(&pathBuild) {
        if let Some((_, listPaths)) = dictAbandoned.iter_mut().find(|(sProject, _)| fbIsBuildFolderOf(&sEntry, sProject)) { listPaths.push(pathBuild.join(&sEntry)); }
    }
    dictAbandoned
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::symlink;
    use std::time::Duration;

    fn fpathMakeLeftovers(sName: &str, listFolders: &[&str]) -> PathBuf {
        let pathVaibify = std::env::temp_dir().join(format!("buildLeftovers-{}-{sName}", std::process::id()));
        let _ = std::fs::remove_dir_all(&pathVaibify);
        for sFolder in ["cache", "build"] { std::fs::create_dir_all(pathVaibify.join(sFolder)).unwrap(); }
        for (iAge, sFolder) in listFolders.iter().enumerate() {
            let pathFolder = pathVaibify.join("build").join(sFolder);
            std::fs::create_dir(&pathFolder).unwrap();
            std::fs::write(pathFolder.join("Dockerfile"), "text").unwrap();
            std::fs::File::open(&pathFolder).unwrap().set_modified(SystemTime::UNIX_EPOCH + Duration::from_secs(1000 - iAge as u64)).unwrap();
        }
        pathVaibify
    }

    #[test]
    fn fnLeaveTheFoldersOfOtherProjectsAlone() {
        let pathVaibify = fpathMakeLeftovers("others", &["rock-2it2ks98", "rock-salt-2it2ks98", "rock-abc_EF12", "rock-short", "rock-toolong123", "rock-new\u{e9}aaa", "rock", "xrock-2it2ks98"]);
        for sNote in ["rock-arg-hash", "rock-salt-arg-hash"] { std::fs::write(pathVaibify.join("cache").join(sNote), "").unwrap(); }
        let listProjects: Vec<String> = ["rock", "rock-abc_EF12"].map(str::to_owned).to_vec();
        let (listDeleted, listLog) = ftDeleteLeftovers(&pathVaibify, "rock", &listProjects);
        assert_eq!(listDeleted, [pathVaibify.join("build/rock-2it2ks98"), pathVaibify.join("cache/rock-arg-hash")]);
        assert_eq!(listLog, ["Residue rock-abc_EF12 left alone: another registered project could own it."]);
        assert_eq!(flistNameEntries(&pathVaibify.join("build")), ["rock", "rock-abc_EF12", "rock-new\u{e9}aaa", "rock-salt-2it2ks98", "rock-short", "rock-toolong123", "xrock-2it2ks98"]);
        assert_eq!(flistNameEntries(&pathVaibify.join("cache")), ["rock-salt-arg-hash"]);
        assert_eq!(fdictFindAbandoned(&pathVaibify, &listProjects), BTreeMap::from([("rock-salt".to_owned(), vec![pathVaibify.join("cache/rock-salt-arg-hash"), pathVaibify.join("build/rock-salt-2it2ks98")])]));
        assert!(fdictFindAbandoned(&pathVaibify, &["rock-salt".to_owned()]).is_empty());
        // These would belong to a project without a name.
        std::fs::create_dir(pathVaibify.join("build/-2it2ks98")).unwrap();
        std::fs::write(pathVaibify.join("cache/-arg-hash"), "").unwrap();
        assert_eq!(ftDeleteLeftovers(&pathVaibify, "", &[]), (vec![], vec![]));
        std::fs::remove_dir_all(&pathVaibify).unwrap();
    }

    #[test]
    fn fnKeepTheNewestFailedBuildsAndWhatALinkLeadsTo() {
        let pathVaibify = fpathMakeLeftovers("newest", &["rock-zzzzzzz1", "rock-aaaaaaa2", "rock-mmmmmmm3"]);
        std::fs::create_dir(pathVaibify.join("precious")).unwrap();
        std::fs::write(pathVaibify.join("precious/data"), "").unwrap();
        symlink("../gone", pathVaibify.join("build/rock-linkgone")).unwrap();
        let fsaDelete = |iKeep: usize| ftDeleteOldBuildFolders(&pathVaibify, "rock", iKeep, &[]).0.iter().map(|pathOld| pathOld.file_name().unwrap().to_str().unwrap().to_owned()).collect::<Vec<String>>();
        assert_eq!(fsaDelete(9), [""; 0]);
        assert_eq!(fsaDelete(2), ["rock-mmmmmmm3", "rock-linkgone"]);
        symlink("../precious", pathVaibify.join("build/rock-precious")).unwrap();
        assert_eq!(fsaDelete(0).len(), 3);
        assert!(pathVaibify.join("precious/data").exists() && flistNameEntries(&pathVaibify.join("build")).is_empty());
        std::fs::remove_dir_all(&pathVaibify).unwrap();
    }
}
