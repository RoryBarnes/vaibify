//! The list of repositories that a container clones, one on each line, as its start script reads
//! it: `name|url|branch|install_method[|destination]`.
#![forbid(unsafe_code)]

use std::io;
use std::path::{Path, PathBuf};
use serde_json::{json, Value};
use vaibify_runtime::workflowPlanning::fsNormalizePosixPathText;

use crate::durableFile::foptionalsWriteFileDurably;
use crate::levelThreeBlockers::flistSplitLines;
use crate::pythonValues::fsRepresentPythonText;

const S_HEADER: &str = "# Vaibify Repository Configuration
# Format: name|url|branch|install_method[|destination]
#
# Install methods:
#   c_and_pip    - make opt then pip install -e . --no-deps
#   pip_no_deps  - pip install -e . --no-deps (deps in Dockerfile)
#   pip_editable - pip install -e . (standalone package)
#   scripts_only - add to PYTHONPATH and PATH only
#   reference    - clone for reference, do not install
#
# destination (optional): move the repo to this path
#   after cloning (e.g. .claude to create a dot-directory)
#
# Order matters: repos are cloned and installed in this order.
# Lines starting with # are comments.
";

/// Write the list for settings that `fnCheckSettings` accepted.
pub(crate) fn fsWriteRepositoryList(jsonSettings: &Value) -> String {
    let mut sList = S_HEADER.to_owned();
    for jsonRepository in jsonSettings["repositories"].as_array().into_iter().flatten() {
        let fsRead = |sField: &str, sDefault: &str| jsonRepository[sField].as_str().filter(|sText| !sText.is_empty()).unwrap_or(sDefault).to_owned();
        let mut saFields = vec![fsRead("name", ""), fsRead("url", ""), fsRead("branch", "main"), fsRead("installMethod", "pip_editable")];
        saFields.extend(Some(fsRead("destination", "")).filter(|sPlace| !sPlace.is_empty()));
        sList += &(saFields.join("|") + "\n");
    }
    sList
}

/// Read a list back. `sSource` names it in the error.
pub(crate) fn flistReadRepositories(sList: &str, sSource: &str) -> Result<Vec<Value>, String> {
    let iterLines = flistSplitLines(sList).into_iter().map(str::trim).filter(|sLine| !sLine.is_empty() && !sLine.starts_with('#'));
    iterLines.enumerate().map(|(iLine, sLine)| {
        let saFields: Vec<&str> = sLine.split('|').map(str::trim).collect();
        if !(4..=5).contains(&saFields.len()) { return Err(format!("Expected 4-5 pipe-delimited fields in '{sSource}', line {}: '{sLine}'", iLine + 1)); }
        Ok(json!({"sName": saFields[0], "sUrl": saFields[1], "sBranch": saFields[2], "sInstallMethod": saFields[3],
            "sDestination": saFields.get(4).unwrap_or(&"")}))
    }).collect()
}

/// Take out the entry that clones the project's own repository into the folder that was copied
/// from the user's computer; it would pull the author's version over the user's copy. Only an
/// entry that installs nothing is taken out. All other lines stay as they are, to the byte.
pub(crate) fn fsRemoveOwnClone(sList: &str, sFolder: &str) -> String {
    let fbIsOwnClone = |sLine: &str| {
        // As the start script reads it: nothing is trimmed, and the last field holds the rest.
        let saFields: Vec<&str> = sLine.splitn(5, '|').collect();
        saFields.len() >= 4 && !saFields[0].is_empty() && !saFields[0].starts_with('#') && saFields[3] == "reference"
            && (saFields[0] == sFolder || saFields.get(4).is_some_and(|sPlace| fsNormalizePosixPathText(sPlace) == sFolder))
    };
    if sFolder.is_empty() { return sList.to_owned(); }
    sList.split('\n').filter(|sLine| !fbIsOwnClone(sLine)).collect::<Vec<_>>().join("\n")
}

/// Say where the changed list of a project lies on the user's computer.
pub(crate) fn fpathNameRepositoryList(pathVaibify: &Path, sProject: &str) -> Result<PathBuf, String> {
    let bGood = sProject.as_bytes().first().is_some_and(u8::is_ascii_alphanumeric) && sProject.bytes().all(|iOne| iOne.is_ascii_alphanumeric() || b"_.-".contains(&iOne));
    if !bGood { return Err(format!("{} is not a registry-safe project name", fsRepresentPythonText(sProject))); }
    Ok(pathVaibify.join("repositoryLists").join(format!("{sProject}.conf")))
}

/// Save the list that a container starts with. The container's own user reads it, so it is open
/// to all; it holds nothing that the image does not hold. A running container keeps the old one.
/// Returns a sentence for the log too, when the folder could not be synced.
pub(crate) fn ftSaveRepositoryList(pathVaibify: &Path, sProject: &str, sList: &str) -> Result<(PathBuf, Option<String>), String> {
    let pathList = fpathNameRepositoryList(pathVaibify, sProject)?;
    let fsDescribe = |errorIo: io::Error| format!("{}: {errorIo}", pathList.display());
    crate::namedRecords::RecordFolder::frecordOpen(pathVaibify, "repositoryLists").map_err(fsDescribe)?;
    let optionalsWarning = foptionalsWriteFileDurably(&pathList, sList.as_bytes(), 0o644).map_err(fsDescribe)?;
    Ok((pathList, optionalsWarning))
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::MetadataExt;

    #[test]
    fn fnReadBackTheListThatWasWritten() {
        let jsonSettings = json!({"repositories": [{"name": "a", "url": "https://x/a", "destination": ".claude"}, {"name": "b", "url": "https://x/b", "branch": "v1", "installMethod": "reference"}, {"name": "c", "url": "https://x/c", "branch": "", "installMethod": ""}]});
        let sList = fsWriteRepositoryList(&jsonSettings);
        assert!(sList.ends_with("# Lines starting with # are comments.\na|https://x/a|main|pip_editable|.claude\nb|https://x/b|v1|reference\nc|https://x/c|main|pip_editable\n"));
        let listRead = flistReadRepositories(&sList, "x").unwrap();
        assert_eq!((listRead.len(), &listRead[0]["sDestination"], &listRead[1]["sBranch"]), (3, &json!(".claude"), &json!("v1")));
        assert_eq!(flistReadRepositories("# c\n\na|b|c\n", "x").unwrap_err(), "Expected 4-5 pipe-delimited fields in 'x', line 1: 'a|b|c'");
        assert!(flistReadRepositories("a|b|c|d|e|f", "x").is_err());
    }

    #[test]
    fn fnTakeOutOnlyTheProjectsOwnClone() {
        let sList = "# own|u|b|reference\n own|u|b|reference\nown|u|b|reference\nother|u|b|reference|own\nown|u|b|pip_editable\nown|u|b\nx|u|b|reference|own|y\n";
        assert_eq!(fsRemoveOwnClone(sList, "own"), "# own|u|b|reference\n own|u|b|reference\nown|u|b|pip_editable\nown|u|b\nx|u|b|reference|own|y\n");
        assert_eq!(fsRemoveOwnClone("|u|b|reference|\n", ""), "|u|b|reference|\n");
        for sPlace in ["own/", "./own", "a/../own"] { assert_eq!(fsRemoveOwnClone(&format!("x|u|b|reference|{sPlace}\n"), "own"), "", "{sPlace}"); }
    }

    #[test]
    fn fnSaveAListThatTheContainersUserCanRead() {
        let pathHome = std::env::temp_dir().join(format!("repositoryList-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&pathHome);
        let (pathList, optionalsWarning) = ftSaveRepositoryList(&pathHome, "my-project", "a").unwrap();
        assert_eq!(optionalsWarning, None);
        assert_eq!((std::fs::read_to_string(&pathList).unwrap(), std::fs::metadata(&pathList).unwrap().mode() & 0o777), ("a".into(), 0o644));
        assert_eq!(pathList, pathHome.join("repositoryLists/my-project.conf"));
        for sBad in ["", "../a", "a/b", ".a", "a b", "a\n"] { assert!(ftSaveRepositoryList(&pathHome, sBad, "a").is_err(), "{sBad:?}"); }
        std::fs::remove_dir_all(pathHome).unwrap();
    }
}
