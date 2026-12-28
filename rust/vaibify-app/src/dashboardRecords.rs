//! How a user last arranged the dashboard: which panes were open and what they showed. The
//! terminals belong to the environment and the rest to one project file. A record never holds a
//! state or a result, and it stands on the host, where a container cannot write.
//!
//! Two pages can save at the same time. Each save names the revision that it was based on, and
//! only the one based on the stored revision is kept; the other page takes over the newer record.
#![forbid(unsafe_code)]

use std::fs::{File, Permissions};
use std::io::{self, Read};
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use serde_json::{json, Value};
use vaibify_runtime::journalBridge::fsComputeJournalBytesSha256;

use crate::durableFile::{ffileHoldRecordLock, foptionalsWriteFileDurably};
use crate::namedRecords::fbIsRecordName;
use crate::pythonValues::{fsRepresentPythonText, fsWriteJsonText, fsWritePlainJson};

const I_MOST_BYTES: usize = 256 * 1024;
const I_LONGEST_PATH: usize = 4096;

/// What a record describes. Each kind has its own fields, and any other field is refused.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum LayoutScope { Environment, Project }

impl LayoutScope {
    fn ftDescribe(self) -> (&'static str, &'static [&'static str]) {
        match self {
            LayoutScope::Environment => ("environment", &["dictTerminals", "dictAgentCouncil"]),
            LayoutScope::Project => ("project", &["sLeftTab", "sSelectedStepId", "dictExpanded", "dictSplitters", "dictViewers", "sFilesDirectory"]),
        }
    }
}

/// Why a layout was not saved. `Conflict` holds the stored revision.
#[derive(Debug, PartialEq, Eq)]
pub(crate) enum LayoutRefusal { Conflict(i64), Content(String), Disk(String) }

/// A layout as it was stored. An unreadable one is empty and says so, so that the page can tell
/// the user that the layout was lost; the next save replaces it.
#[derive(Debug, PartialEq)]
pub(crate) struct StoredLayout { pub(crate) iRevision: i64, pub(crate) jsonState: Value, pub(crate) bUnreadable: bool }

/// The layouts of one environment.
#[derive(Debug)]
pub(crate) struct LayoutFolder { pathRoot: PathBuf, pathEnvironment: PathBuf }

impl LayoutFolder {
    pub(crate) fn frecordLocate(pathHome: &Path, sEnvironment: &str) -> Result<Self, String> {
        if !fbIsRecordName(sEnvironment) { return Err(format!("not an environment name: {}", fsRepresentPythonText(sEnvironment))); }
        let pathRoot = pathHome.join(".vaibify/dashboardState");
        Ok(Self { pathEnvironment: pathRoot.join(sEnvironment), pathRoot })
    }

    pub(crate) fn fpathNameEnvironment(&self) -> PathBuf { self.pathEnvironment.join("environment.json") }

    /// Name the record of one project file. Its name is a hash, so that no text from a page
    /// becomes part of a path. A repository can hold several project files.
    pub(crate) fn fpathNameProject(&self, sRepository: &str, sWorkflow: &str) -> Result<PathBuf, String> {
        if !fbIsWholePath(sRepository) { return Err("the project repository is not a normalized absolute path".into()); }
        if sWorkflow.is_empty() || sWorkflow.starts_with('/') || sWorkflow.split('/').any(|sPart| sPart == "..") {
            return Err("the project file cannot be attributed".into());
        }
        let sIdentity = format!("[{}, {}]", fsWriteJsonText(sRepository), fsWriteJsonText(sWorkflow));
        Ok(self.pathEnvironment.join("projects").join(format!("{}.json", &fsComputeJournalBytesSha256(sIdentity.as_bytes())[..40])))
    }

    /// Save a layout if nobody saved another one in between. Returns the new revision, and a
    /// sentence for the log when the folder could not be synced.
    pub(crate) fn ftSave(
        &self, pathRecord: &Path, recordScope: LayoutScope, iBaseRevision: i64, jsonState: &Value, jsonIdentity: &Value, sNow: &str,
    ) -> Result<(i64, Option<String>), LayoutRefusal> {
        if iBaseRevision < 0 { return Err(LayoutRefusal::Content("the base revision is not a count".into())); }
        fnCheckState(recordScope, jsonState).map_err(LayoutRefusal::Content)?;
        let recordDescribe = |errorIo: io::Error| LayoutRefusal::Disk(format!("{}: {errorIo}", pathRecord.display()));
        self.fnMakePrivateFolders(pathRecord).map_err(recordDescribe)?;
        let _fileLock = ffileHoldRecordLock(pathRecord).map_err(recordDescribe)?;
        let iStored = frecordReadLayout(pathRecord).map_err(recordDescribe)?.iRevision;
        if iStored != iBaseRevision { return Err(LayoutRefusal::Conflict(iStored)); }
        let iNext = iStored.checked_add(1).ok_or_else(|| LayoutRefusal::Content("the base revision is not a count".into()))?;
        let jsonRecord = json!({"iSchemaVersion": 1, "iRevision": iNext, "sScope": recordScope.ftDescribe().0, "dictIdentity": jsonIdentity,
            "sSavedAtUtc": sNow, "dictState": jsonState});
        let sContent = fsWritePlainJson(&jsonRecord).map_err(LayoutRefusal::Content)?;
        Ok((iNext, foptionalsWriteFileDurably(pathRecord, sContent.as_bytes(), 0o600).map_err(recordDescribe)?))
    }

    /// Close every folder down to the record to other users.
    fn fnMakePrivateFolders(&self, pathRecord: &Path) -> io::Result<()> {
        let pathFolder = pathRecord.parent().filter(|pathFolder| pathFolder.starts_with(&self.pathEnvironment))
            .ok_or_else(|| io::Error::other("not a record of this environment"))?;
        std::fs::create_dir_all(pathFolder)?;
        for pathOne in pathFolder.ancestors().take_while(|pathOne| pathOne.starts_with(&self.pathRoot)) {
            std::fs::set_permissions(pathOne, Permissions::from_mode(0o700))?;
        }
        Ok(())
    }

    /// Delete the layout of one project file. Says whether there was one.
    pub(crate) fn fbRemoveProject(&self, sRepository: &str, sWorkflow: &str) -> Result<bool, String> {
        let pathRecord = self.fpathNameProject(sRepository, sWorkflow)?;
        match std::fs::remove_file(&pathRecord) {
            Err(errorIo) if errorIo.kind() == io::ErrorKind::NotFound => Ok(false),
            resultRemoved => resultRemoved.map(|()| true).map_err(|errorIo| format!("{}: {errorIo}", pathRecord.display())),
        }
    }

    /// Delete every layout of the environment. Says whether there was one. A link in the place
    /// of the folder is removed itself, and never what it leads to.
    pub(crate) fn fbRemoveAll(&self) -> io::Result<bool> {
        match std::fs::symlink_metadata(&self.pathEnvironment) {
            Err(errorIo) if errorIo.kind() == io::ErrorKind::NotFound => Ok(false),
            Err(errorIo) => Err(errorIo),
            Ok(recordFile) if recordFile.is_symlink() => std::fs::remove_file(&self.pathEnvironment).map(|()| true),
            Ok(recordFile) if recordFile.is_dir() => std::fs::remove_dir_all(&self.pathEnvironment).map(|()| true),
            Ok(_) => Ok(false),
        }
    }
}

/// Say whether a path in a container is absolute and in its shortest form.
fn fbIsWholePath(sPath: &str) -> bool {
    let bShort = sPath == "/" || sPath.strip_prefix('/').is_some_and(|sRest| sRest.split('/').all(|sPart| !["", ".", ".."].contains(&sPart)));
    bShort && sPath.chars().count() <= I_LONGEST_PATH && !sPath.contains('\0')
}

fn fnCheckState(recordScope: LayoutScope, jsonState: &Value) -> Result<(), String> {
    let dictState = jsonState.as_object().ok_or("a layout record holds an object")?;
    let mut saUnknown: Vec<&str> = dictState.keys().map(String::as_str).filter(|sName| !recordScope.ftDescribe().1.contains(sName)).collect();
    saUnknown.sort_unstable();
    if !saUnknown.is_empty() { return Err(format!("a layout record does not hold {}", saUnknown.join(", "))); }
    let iBytes = fsWritePlainJson(jsonState)?.len();
    if iBytes > I_MOST_BYTES { return Err(format!("the layout is {iBytes} bytes; at most {I_MOST_BYTES} are kept")); }
    Ok(())
}

/// Read a layout. A missing file is revision 0 with nothing in it.
pub(crate) fn frecordReadLayout(pathRecord: &Path) -> io::Result<StoredLayout> {
    let recordCreate = |bUnreadable: bool| StoredLayout { iRevision: 0, jsonState: json!({}), bUnreadable };
    let fileRecord = match File::open(pathRecord) {
        Err(errorIo) if errorIo.kind() == io::ErrorKind::NotFound => return Ok(recordCreate(false)),
        resultFile => resultFile?,
    };
    let mut baContent = Vec::new();
    fileRecord.take(2 * I_MOST_BYTES as u64).read_to_end(&mut baContent)?;
    let jsonRecord: Value = serde_json::from_slice(&baContent).unwrap_or_default();
    let jsonState = &jsonRecord["dictState"];
    Ok(match jsonRecord["iRevision"].as_i64().filter(|_| jsonState.is_object()) {
        Some(iRevision) => StoredLayout { iRevision, jsonState: jsonState.clone(), bUnreadable: false },
        None => recordCreate(true),
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::{symlink, MetadataExt};

    fn ftMakeFolder(sName: &str) -> (PathBuf, LayoutFolder) {
        let pathHome = std::env::temp_dir().join(format!("dashboardRecords-{}-{sName}", std::process::id()));
        let _ = std::fs::remove_dir_all(&pathHome);
        std::fs::create_dir(&pathHome).unwrap();
        let recordFolder = LayoutFolder::frecordLocate(&pathHome, "My Project").unwrap();
        (pathHome, recordFolder)
    }

    #[test]
    fn fnKeepOnlyTheSaveThatKnewTheLastOne() {
        let (pathHome, recordFolder) = ftMakeFolder("race");
        let pathRecord = recordFolder.fpathNameProject("/workspace/a", "project.json").unwrap();
        let ftSaveTab = |iBase: i64, sTab: &str| recordFolder.ftSave(&pathRecord, LayoutScope::Project, iBase, &json!({"sLeftTab": sTab}), &json!({"a": 1}), "T");
        assert_eq!(ftSaveTab(1, "early"), Err(LayoutRefusal::Conflict(0)));
        assert_eq!(ftSaveTab(0, "first"), Ok((1, None)));
        assert_eq!(ftSaveTab(0, "second"), Err(LayoutRefusal::Conflict(1)));
        assert_eq!(frecordReadLayout(&pathRecord).unwrap(), StoredLayout { iRevision: 1, jsonState: json!({"sLeftTab": "first"}), bUnreadable: false });
        for pathOne in [pathRecord.parent().unwrap(), &recordFolder.pathEnvironment, &recordFolder.pathRoot] {
            assert_eq!(std::fs::metadata(pathOne).unwrap().mode() & 0o777, 0o700, "{pathOne:?}");
        }
        std::fs::write(&pathRecord, "{").unwrap();
        assert!(frecordReadLayout(&pathRecord).unwrap().bUnreadable);
        assert_eq!(ftSaveTab(0, "third"), Ok((1, None)));
        std::fs::remove_dir_all(pathHome).unwrap();
    }

    #[test]
    fn fnRefuseWhatIsNoLayout() {
        let (pathHome, recordFolder) = ftMakeFolder("content");
        let pathRecord = recordFolder.fpathNameEnvironment();
        for (jsonState, sReason) in [
            (json!([]), "holds an object"), (json!({"sStatus": "passed", "aName": 1, "dictTerminals": {}}), "does not hold aName, sStatus"),
            (json!({"dictTerminals": {"s": "x".repeat(I_MOST_BYTES)}}), "at most 262144 are kept"),
        ] {
            match recordFolder.ftSave(&pathRecord, LayoutScope::Environment, 0, &jsonState, &json!({}), "T") {
                Err(LayoutRefusal::Content(sFound)) => assert!(sFound.contains(sReason), "{sFound}"),
                resultOther => panic!("{resultOther:?}"),
            }
        }
        assert!(!recordFolder.pathRoot.exists());
        for sPath in ["", "a", "/a/", "/a//b", "//a", "/a/./b", "/a/../b", "/a\0"] { assert!(recordFolder.fpathNameProject(sPath, "p").is_err(), "{sPath:?}"); }
        for sWorkflow in ["", "/p", "a/../p"] { assert!(recordFolder.fpathNameProject("/a", sWorkflow).is_err(), "{sWorkflow}"); }
        assert_ne!(recordFolder.fpathNameProject("/a", "b").unwrap(), recordFolder.fpathNameProject("/a", "c").unwrap());
        for sName in ["../x", "", ".x"] { assert!(LayoutFolder::frecordLocate(&pathHome, sName).is_err()); }
        std::fs::remove_dir_all(pathHome).unwrap();
    }

    #[test]
    fn fnRemoveOnlyTheLayoutsOfThisEnvironment() {
        let (pathHome, recordFolder) = ftMakeFolder("remove");
        let pathRecord = recordFolder.fpathNameProject("/a", "p").unwrap();
        assert!(!recordFolder.fbRemoveAll().unwrap() && !recordFolder.fbRemoveProject("/a", "p").unwrap());
        recordFolder.ftSave(&pathRecord, LayoutScope::Project, 0, &json!({}), &json!({}), "T").unwrap();
        assert!(recordFolder.fbRemoveProject("/a", "p").unwrap() && !pathRecord.exists());
        assert!(recordFolder.fbRemoveAll().unwrap() && !recordFolder.pathEnvironment.exists() && recordFolder.pathRoot.exists());
        std::fs::create_dir(pathHome.join("elsewhere")).unwrap();
        symlink(pathHome.join("elsewhere"), &recordFolder.pathEnvironment).unwrap();
        assert!(recordFolder.fbRemoveAll().unwrap() && pathHome.join("elsewhere").exists());
        std::fs::remove_dir_all(pathHome).unwrap();
    }
}
