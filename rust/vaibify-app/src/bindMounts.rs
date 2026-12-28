//! Which folders of the host a container may share.
//!
//! A container that holds Docker's own socket controls the host, one that reads the login files
//! has the user's logins, and one that writes `vaibify.yml` chooses its own rights. Such a
//! folder is refused by what it is on disk and not by its spelling: a disk may ignore upper and
//! lower case, and a link may have another name. Whatever cannot be checked is refused as well.

use std::fs;
use std::os::unix::fs::{FileTypeExt, MetadataExt};
use std::path::{Component, Path, PathBuf};

use serde_json::Value;
use crate::pythonValues::{fsRepresentPythonNames, fsRepresentPythonValue};

const LIST_KEYS: [&str; 3] = ["host", "container", "readWrite"];
const LIST_DENIED: [&str; 3] = ["/var/run/docker.sock", "/etc", "/root"];
const LIST_DENIED_AT_HOME: [&str; 23] = [
    ".ssh", ".aws", ".gnupg", ".docker", ".kube", ".claude", ".codex", ".gemini", ".config", ".vaibify", ".gitconfig", ".netrc",
    ".pypirc", ".npmrc", ".zshrc", ".zshenv", ".zprofile", ".zlogin", ".bashrc", ".bash_profile", ".profile",
    "Library/LaunchAgents", "Library/Keychains",
];
const I_MOST_ENTRIES: usize = 200_000;
const I_MOST_LINKS: usize = 40;
const S_REMEDY: &str = "Grant your terminal access to that specific folder (on macOS: System Settings > Privacy & Security > \
    Files and Folders), or choose a path vaibify can read.";

/// What the host says about itself. The caller reads it, so that a test can name another home.
pub(crate) struct MountHost {
    pub(crate) pathHome: PathBuf,
    pub(crate) pathWorking: PathBuf,
    pub(crate) sDockerHost: String,
    pub(crate) pathDockerConfiguration: PathBuf,
}

impl MountHost {
    /// Follow every link of a path, also one whose target does not exist yet, because Docker may
    /// create it later. What does not exist is kept as it is written.
    fn fpathResolve(&self, pathGiven: &Path) -> PathBuf {
        let mut listPending: Vec<PathBuf> = Vec::new();
        fnPushParts(&mut listPending, pathGiven);
        if !pathGiven.is_absolute() { fnPushParts(&mut listPending, &self.pathWorking); }
        let mut pathReal = PathBuf::from("/");
        let mut iLinks = 0;
        while let Some(pathPart) = listPending.pop() {
            if pathPart == Path::new("..") { pathReal.pop(); continue; }
            let pathNext = pathReal.join(&pathPart);
            match fs::read_link(&pathNext) {
                Ok(pathTarget) if iLinks < I_MOST_LINKS => {
                    iLinks += 1;
                    if pathTarget.is_absolute() { pathReal = PathBuf::from("/"); }
                    fnPushParts(&mut listPending, &pathTarget);
                }
                _ => pathReal = pathNext,
            }
        }
        pathReal
    }

    /// Give the home folder. An empty one stands for the root, as in Python, and not for the
    /// folder in which vaibify runs.
    fn fpathReadHome(&self) -> &Path {
        if self.pathHome.as_os_str().is_empty() { Path::new("/") } else { &self.pathHome }
    }

    /// Replace a leading `~` by the home folder, as a shell does.
    fn fpathExpandHome(&self, pathGiven: &Path) -> PathBuf {
        pathGiven.strip_prefix("~").map_or_else(|_| pathGiven.to_path_buf(), |pathRest| self.fpathReadHome().join(pathRest))
    }
}

/// Put the names in a path on a stack, the first one on top.
fn fnPushParts(listPending: &mut Vec<PathBuf>, pathAdded: &Path) {
    listPending.extend(pathAdded.components().rev().filter(|recordPart| matches!(recordPart, Component::Normal(_) | Component::ParentDir))
        .map(|recordPart| PathBuf::from(recordPart.as_os_str())));
}

/// Name an error in the words of the system, without the number that Rust adds.
fn fsNameSystemError(errorRead: &std::io::Error) -> String {
    errorRead.to_string().split(" (os error ").next().unwrap_or_default().to_owned()
}

/// Say whether one path is the other or holds it, by name or as the same file on disk.
fn fbOverlap(pathFirst: &Path, pathSecond: &Path) -> bool {
    fbHolds(pathFirst, pathSecond) || fbHolds(pathSecond, pathFirst)
}

fn fbHolds(pathOuter: &Path, pathInner: &Path) -> bool {
    if pathInner.starts_with(pathOuter) { return true; }
    let Ok(recordOuter) = fs::metadata(pathOuter) else { return false };
    pathInner.ancestors().filter_map(|pathOne| fs::metadata(pathOne).ok())
        .any(|recordOne| (recordOne.dev(), recordOne.ino()) == (recordOuter.dev(), recordOuter.ino()))
}

/// Say whether a mount may lie in an allowed folder. The root allows nothing below it: a home or
/// a repository at the root would otherwise allow the whole disk.
fn fbIsAllowedBy(pathMount: &Path, pathAllowed: &Path) -> bool {
    pathMount == pathAllowed || (pathAllowed != Path::new("/") && pathMount.starts_with(pathAllowed))
}

/// List every socket at which Docker may listen, active or not.
pub(crate) fn flistReadDockerSockets(recordHost: &MountHost) -> Vec<PathBuf> {
    let foptionalpathRead = |sAddress: &str| sAddress.strip_prefix("unix://").filter(|sPath| !sPath.is_empty())
        .map(|sPath| recordHost.fpathResolve(&recordHost.fpathExpandHome(Path::new(sPath))));
    let mut listSockets: Vec<PathBuf> = foptionalpathRead(&recordHost.sDockerHost).into_iter().collect();
    if let Ok(iterContexts) = fs::read_dir(recordHost.pathDockerConfiguration.join("contexts/meta")) {
        for recordEntry in iterContexts.flatten() {
            let Ok(baContent) = fs::read(recordEntry.path().join("meta.json")) else { continue };
            let Ok(jsonContext) = serde_json::from_slice::<Value>(&baContent) else { continue };
            listSockets.extend(jsonContext["Endpoints"]["docker"]["Host"].as_str().and_then(foptionalpathRead));
        }
    }
    listSockets.sort();
    listSockets.dedup();
    listSockets
}

/// Refuse one entry of `bindMounts` that is damaged or that would open the host.
pub(crate) fn fnCheckMount(
    jsonMount: &Value, recordHost: &MountHost, optionalpathRepository: Option<&Path>, optionalpathProject: Option<&Path>,
) -> Result<(), String> {
    let (sHost, bWritable) = ftReadEntry(jsonMount)?;
    let pathMount = recordHost.fpathResolve(Path::new(sHost));
    let pathHome = recordHost.fpathResolve(recordHost.fpathReadHome());
    let sMount = pathMount.display();
    let listDenied = LIST_DENIED.iter().map(PathBuf::from).chain(LIST_DENIED_AT_HOME.iter().map(|sName| pathHome.join(sName)));
    for pathDenied in listDenied {
        if fbOverlap(&pathMount, &pathDenied) {
            return Err(format!("bindMounts host path '{sMount}' overlaps the denied location '{}'", pathDenied.display()));
        }
    }
    for pathSocket in flistReadDockerSockets(recordHost) {
        if fbOverlap(&pathMount, &pathSocket) {
            return Err(format!("bindMounts host path '{sMount}' overlaps the Docker daemon endpoint '{}'; a container holding the \
                daemon socket controls the host", pathSocket.display()));
        }
    }
    fnRefuseSockets(&pathMount)?;
    let fbIsNamed = |pathOne: &&Path| !pathOne.as_os_str().is_empty();
    let bAllowed = fbIsAllowedBy(&pathMount, &pathHome)
        || optionalpathRepository.filter(fbIsNamed).is_some_and(|pathOne| fbIsAllowedBy(&pathMount, &recordHost.fpathResolve(pathOne)));
    if !bAllowed {
        return Err(format!("bindMounts host path '{sMount}' is outside the user's home directory and the project repo"));
    }
    if let Some(pathProject) = optionalpathProject.filter(fbIsNamed).filter(|_| bWritable) {
        let pathProject = recordHost.fpathResolve(&recordHost.fpathExpandHome(pathProject));
        if fbHolds(&pathMount, &pathProject) {
            return Err(format!("bindMounts host path '{sMount}' is mounted readWrite and covers the project directory '{}', whose \
                vaibify.yml declares this container's mounts and secrets; mount a directory below it, or drop readWrite", pathProject.display()));
        }
    }
    fnCheckTarget(jsonMount["container"].as_str().unwrap_or_default())
}

/// Read the host's path of an entry and whether the container may write there. Docker gets the
/// path exactly as it is written, so it must be whole.
fn ftReadEntry(jsonMount: &Value) -> Result<(&str, bool), String> {
    let dictMount = jsonMount.as_object().ok_or_else(|| format!("bindMounts entry must be a mapping, got {}", fsRepresentPythonValue(jsonMount)))?;
    if dictMount.contains_key("readOnly") {
        return Err("bindMounts entries are read-only unless an entry sets readWrite: true; remove 'readOnly'".into());
    }
    let mut saUnknown: Vec<&str> = dictMount.keys().map(String::as_str).filter(|sName| !LIST_KEYS.contains(sName)).collect();
    saUnknown.sort_unstable();
    if !saUnknown.is_empty() {
        return Err(format!("bindMounts entry has unknown key(s) {}; the keys are {}", fsRepresentPythonNames(&saUnknown), fsRepresentPythonNames(&LIST_KEYS)));
    }
    let bWritable = match dictMount.get("readWrite") {
        None => false,
        Some(jsonWritable) => jsonWritable.as_bool()
            .ok_or_else(|| format!("bindMounts readWrite must be true or false, got {}", fsRepresentPythonValue(jsonWritable)))?,
    };
    let sHost = jsonMount["host"].as_str().filter(|sPath| !sPath.is_empty()).ok_or("bindMounts entry missing 'host' string")?;
    if sHost.split('/').any(|sPart| sPart == "..") { return Err(format!("bindMounts host path '{sHost}' contains '..'")); }
    if !sHost.starts_with('/') {
        let sHint = if sHost.starts_with('~') { " Write the full path instead of '~'." } else { "" };
        return Err(format!("bindMounts host path '{sHost}' must be an absolute path; it is given to Docker exactly as written.{sHint}"));
    }
    for (sSide, sPath) in [("host", sHost), ("container", jsonMount["container"].as_str().unwrap_or_default())] {
        if sPath.contains('"') {
            return Err(format!("bindMounts {sSide} path '{sPath}' contains a double quote, which cannot be expressed in a docker --mount value; \
                rename the path."));
        }
    }
    Ok((sHost, bWritable))
}

/// Refuse a place in the container that is missing or not whole.
fn fnCheckTarget(sTarget: &str) -> Result<(), String> {
    if sTarget.is_empty() { return Err("bindMounts entry missing 'container' string".into()); }
    if !sTarget.starts_with('/') { return Err(format!("bindMounts container path '{sTarget}' must be absolute")); }
    if sTarget.split('/').any(|sPart| sPart == "..") { return Err(format!("bindMounts container path '{sTarget}' contains '..'")); }
    Ok(())
}

/// Refuse a folder that is or holds a socket, and one that cannot be searched to its end. A link
/// inside the folder is not followed: in the container it points into the container.
fn fnRefuseSockets(pathMount: &Path) -> Result<(), String> {
    let sMount = pathMount.display();
    let recordMount = match fs::metadata(pathMount) {
        Ok(recordMount) => recordMount,
        Err(errorRead) if errorRead.kind() == std::io::ErrorKind::NotFound => return Ok(()),
        Err(errorRead) => return Err(format!("bindMounts host path '{sMount}' could not be inspected ({}), so it cannot be shown not \
            to be a daemon socket", fsNameSystemError(&errorRead))),
    };
    if recordMount.file_type().is_socket() {
        return Err(format!("bindMounts host path '{sMount}' is a Unix socket; sockets are never mounted into a workflow container"));
    }
    if !recordMount.is_dir() { return Ok(()); }
    let mut iSeen = 0;
    let mut listPending = vec![pathMount.to_path_buf()];
    while let Some(pathDirectory) = listPending.pop() {
        let fsExplain = |errorRead: std::io::Error| format!("bindMounts host path '{sMount}' contains '{}', which could not be read \
            ({}), so the tree cannot be shown to be free of daemon sockets. {S_REMEDY}", pathDirectory.display(), fsNameSystemError(&errorRead));
        for resultEntry in fs::read_dir(&pathDirectory).map_err(fsExplain)? {
            let pathEntry = resultEntry.map_err(fsExplain)?.path();
            iSeen += 1;
            if iSeen > I_MOST_ENTRIES {
                return Err(format!("bindMounts host path '{sMount}' holds more than {I_MOST_ENTRIES} entries, so it cannot be shown to be \
                    free of daemon sockets; mount a narrower path"));
            }
            // An entry that vanished in the meantime is an error here: the folder is changing.
            let recordType = fs::symlink_metadata(&pathEntry).map_err(|errorRead| format!("bindMounts host path '{sMount}' contains '{}', \
                which could not be inspected ({}); the tree changed or is unreadable while being checked, so it cannot be shown to be free \
                of daemon sockets", pathEntry.display(), fsNameSystemError(&errorRead)))?.file_type();
            if recordType.is_socket() {
                return Err(format!("bindMounts host path '{sMount}' contains the Unix socket '{}'; mounting the directory would grant it",
                    pathEntry.display()));
            }
            if recordType.is_dir() { listPending.push(pathEntry); }
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use std::os::unix::fs::symlink;
    use std::os::unix::net::UnixListener;

    /// Make a home with a data folder and a project, in a short path, because a socket needs one.
    fn frecordCreateHost(sName: &str) -> MountHost {
        let pathHome = fs::canonicalize(std::env::temp_dir()).unwrap().join(format!("vm{}{sName}", std::process::id()));
        let _ = fs::remove_dir_all(&pathHome);
        for sFolder in ["data/raw", "src/project", ".ssh"] { fs::create_dir_all(pathHome.join(sFolder)).unwrap(); }
        MountHost { pathDockerConfiguration: pathHome.join(".docker"), sDockerHost: String::new(), pathWorking: pathHome.join("src"), pathHome }
    }

    fn fnCheckFolder(recordHost: &MountHost, sFolder: &str, bWritable: bool) -> Result<(), String> {
        let sHost = recordHost.pathHome.join(sFolder).display().to_string();
        fnCheckMount(&json!({"host": sHost.trim_end_matches('/'), "container": "/mnt", "readWrite": bWritable}), recordHost, None,
            Some(&recordHost.pathHome.join("src/project")))
    }

    #[test]
    fn fnShareDataButNoProtectedPlace() {
        let mut recordHost = frecordCreateHost("a");
        assert_eq!(fnCheckFolder(&recordHost, "data", true), Ok(()));
        for sFolder in [".ssh", ".ssh/deeper", ""] {
            assert!(fnCheckFolder(&recordHost, sFolder, false).unwrap_err().contains("overlaps the denied location"), "{sFolder}");
        }
        symlink(recordHost.pathHome.join(".ssh"), recordHost.pathHome.join("harmless")).unwrap();
        assert!(fnCheckFolder(&recordHost, "harmless", false).unwrap_err().contains("denied location"));
        // A folder of this test, because a system folder can hold too much to be searched.
        let pathOutside = recordHost.pathHome.with_extension("outside");
        fs::create_dir_all(&pathOutside).unwrap();
        let jsonOutside = json!({"host": pathOutside, "container": "/mnt"});
        assert!(fnCheckMount(&jsonOutside, &recordHost, None, None).unwrap_err().contains("outside the user's home"));
        assert_eq!(fnCheckMount(&jsonOutside, &recordHost, Some(&pathOutside), None), Ok(()));
        recordHost.pathWorking.clone_from(&pathOutside);
        for sNothing in ["", "/"] { assert!(fnCheckMount(&jsonOutside, &recordHost, Some(Path::new(sNothing)), None).is_err(), "{sNothing:?}"); }
        let pathReal = std::mem::take(&mut recordHost.pathHome);
        assert!(fnCheckMount(&jsonOutside, &recordHost, None, None).unwrap_err().contains("outside the user's home"));
        recordHost.pathHome = pathReal;
        fs::remove_dir(&pathOutside).unwrap();
        fs::remove_dir_all(&recordHost.pathHome).unwrap();
    }

    #[test]
    fn fnFollowALinkBeforeItsTargetExists() {
        let mut recordHost = frecordCreateHost("e");
        symlink(".aws", recordHost.pathHome.join("later")).unwrap();
        symlink("/usr/notYet", recordHost.pathHome.join("away")).unwrap();
        assert!(fnCheckFolder(&recordHost, "later", false).unwrap_err().contains("denied location"));
        assert!(fnCheckFolder(&recordHost, "later/deeper", false).unwrap_err().contains("denied location"));
        assert!(fnCheckFolder(&recordHost, "away", false).unwrap_err().contains("'/usr/notYet' is outside"));
        symlink("../data/raw/docker.sock", recordHost.pathHome.join("src/link.sock")).unwrap();
        for sAddress in [format!("unix://{}/src/link.sock", recordHost.pathHome.display()), "unix://~/src/link.sock".into(), "unix://link.sock".into()] {
            recordHost.sDockerHost = sAddress;
            assert!(fnCheckFolder(&recordHost, "data", false).unwrap_err().contains("daemon endpoint"), "{}", recordHost.sDockerHost);
        }
        symlink("round", recordHost.pathHome.join("round")).unwrap();
        assert!(fnCheckFolder(&recordHost, "round", false).is_err());
        fs::remove_dir_all(&recordHost.pathHome).unwrap();
    }

    #[test]
    fn fnKeepTheProjectOutOfAWritableFolder() {
        let recordHost = frecordCreateHost("b");
        for sFolder in ["src", "src/project"] {
            assert_eq!(fnCheckFolder(&recordHost, sFolder, false), Ok(()));
            assert!(fnCheckFolder(&recordHost, sFolder, true).unwrap_err().contains("covers the project directory"));
        }
        let jsonSource = json!({"host": recordHost.pathHome.join("src/project"), "container": "/mnt", "readWrite": true});
        assert!(fnCheckMount(&jsonSource, &recordHost, None, Some(Path::new("~/src/project"))).is_err());
        let jsonWorking = json!({"host": recordHost.pathWorking, "container": "/mnt", "readWrite": true});
        assert_eq!(fnCheckMount(&jsonWorking, &recordHost, None, Some(Path::new(""))), Ok(()));
        fs::create_dir(recordHost.pathHome.join("src/project/data")).unwrap();
        assert_eq!(fnCheckFolder(&recordHost, "src/project/data", true), Ok(()));
        fs::remove_dir_all(&recordHost.pathHome).unwrap();
    }

    #[test]
    fn fnShareNoSocketAndNoFolderAroundOne() {
        let recordHost = frecordCreateHost("c");
        let _recordListener = UnixListener::bind(recordHost.pathHome.join("data/raw/s")).unwrap();
        assert!(fnCheckFolder(&recordHost, "data/raw/s", false).unwrap_err().contains("is a Unix socket"));
        assert!(fnCheckFolder(&recordHost, "data", false).unwrap_err().contains("contains the Unix socket"));
        fs::remove_dir_all(&recordHost.pathHome).unwrap();
    }

    #[test]
    fn fnRefuseADamagedEntry() {
        let recordHost = frecordCreateHost("d");
        let sGood = recordHost.pathHome.join("data").display().to_string();
        for (jsonMount, sReason) in [
            (json!([]), "bindMounts entry must be a mapping, got []"), (json!({"host": "/a", "container": "/b", "readOnly": true}), "remove 'readOnly'"),
            (json!({"host": "/a", "zone": 1, "mode": 1}), "has unknown key(s) ['mode', 'zone']; the keys are ['host', 'container', 'readWrite']"),
            (json!({"host": "/a", "container": "/b", "readWrite": "yes"}), "must be true or false, got 'yes'"),
            (json!({"host": "/a", "container": "/b", "readWrite": null}), "got None"),
            (json!({"container": "/b"}), "missing 'host'"), (json!({"host": sGood}), "missing 'container'"),
            (json!({"host": "/a/../b", "container": "/b"}), "contains '..'"), (json!({"host": sGood, "container": "/b/.."}), "contains '..'"),
            (json!({"host": "~/a", "container": "/b"}), "instead of '~'"), (json!({"host": sGood, "container": "b"}), "container path 'b' must be absolute"),
            (json!({"host": "/a\"", "container": "/b"}), "double quote"), (json!({"host": "/a", "container": "/b\""}), "container path '/b\"' contains a double"),
        ] {
            let sFound = fnCheckMount(&jsonMount, &recordHost, None, None).unwrap_err();
            assert!(sFound.contains(sReason), "{sReason} | {sFound}");
        }
        fs::remove_dir_all(&recordHost.pathHome).unwrap();
    }
}
