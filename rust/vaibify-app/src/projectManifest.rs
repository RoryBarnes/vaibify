//! What `MANIFEST.sha256` must list, how it is written, and whether it still
//! describes the project's files. Nothing here opens or hashes a file.
#![forbid(unsafe_code)]

use std::collections::{BTreeMap, BTreeSet};
use serde_json::Value;
use crate::assessmentPlan::LIST_ENVELOPE;
use crate::levelThreeBlockers::flistParseManifest;
use crate::rerunGrading::fsRequireText;
use crate::stepRepoPaths::{fsReadText, fsetCollectDeclaredRepoPaths};

const S_MANIFEST: &str = "MANIFEST.sha256";

/// Collect every path that the manifest must list: the files the project declares,
/// and those of its environment files in `setExisting`. The manifest cannot list itself.
/// If it is not known whether one of them exists, the caller must stop.
pub(crate) fn fsetSelectPathsToPin(jsonWorkflow: &Value, setExisting: &BTreeSet<String>) -> Result<BTreeSet<String>, String> {
    let listSteps = jsonWorkflow["listSteps"].as_array().ok_or("listSteps must be a list")?;
    let mut setPaths = fsetCollectDeclaredRepoPaths(jsonWorkflow, listSteps)?;
    setPaths.extend(LIST_ENVELOPE.into_iter().filter(|sPath| *sPath != S_MANIFEST && setExisting.contains(*sPath)).map(String::from));
    Ok(setPaths)
}

/// Write a path as `sha256sum` escapes it, so that it can never end the line it is on.
fn fsEscapePath(sPath: &str) -> String {
    sPath.replace('\\', "\\\\").replace('\n', "\\n")
}

/// Write one line of a manifest.
fn fsRenderEntry(sPath: &str, sHash: &str) -> String {
    let sEscaped = fsEscapePath(sPath);
    let sMark = if sEscaped == sPath { "" } else { "\\" };
    format!("{sMark}{sHash}  {sEscaped}\n")
}

/// Write the manifest of what a rerun made, in the order of the published one. A file
/// that the rerun did not make becomes a comment, never an invented hash.
pub(crate) fn fsRenderReproducedManifest(listFiles: &[Value]) -> Result<String, String> {
    let mut sText = String::from("# SHA-256 manifest of workflow artefacts as REPRODUCED by a vaibify shadow rerun; provenance in the record named beside it\n");
    for jsonFile in listFiles {
        let sPath = fsRequireText(jsonFile, "sPath")?;
        sText.push_str(&match fsReadText(jsonFile, "sObserved")? { "" => format!("# MISSING  {}\n", fsEscapePath(sPath)), sObserved => fsRenderEntry(sPath, sObserved) });
    }
    Ok(sText)
}

/// Write the text of a manifest, as `sha256sum -c` reads it. A backslash or newline
/// in a path is escaped, so that no path can add a line to what `sha256sum` reads.
/// Vaibify itself also ends a line at a few rarer characters, as Python does. The
/// caller must stop if a declared file could not be hashed: what it leaves out here is
/// simply not listed.
pub(crate) fn fsRenderManifest(dictHashes: &BTreeMap<String, String>) -> String {
    let mut sText = String::from("# SHA-256 manifest of workflow artefacts\n");
    for (sPath, sHash) in dictHashes { sText.push_str(&fsRenderEntry(sPath, sHash)); }
    sText
}

/// List the paths that the manifest must hold and does not. An error means that the
/// manifest is absent from `setExisting`, or that it or the workflow could not be read,
/// so the manifest is not complete.
pub(crate) fn flistFindUnpinnedPaths(sManifest: &str, jsonWorkflow: &Value, setExisting: &BTreeSet<String>) -> Result<Vec<String>, String> {
    if !setExisting.contains(S_MANIFEST) { return Err("The project has no MANIFEST.sha256".into()); }
    let setPinned: BTreeSet<String> = flistParseManifest(sManifest)?.into_iter().map(|(sPath, _)| sPath).collect();
    Ok(fsetSelectPathsToPin(jsonWorkflow, setExisting)?.difference(&setPinned).cloned().collect())
}

/// List the paths whose file is known to differ from a hash in the manifest. A file
/// that could not be hashed must be left out of `dictActualHashes`: nobody looked, so
/// nothing is known. Python drops the whole comparison when one path is absolute or
/// leaves the repository; here the other files are still compared. The text must have the
/// line endings that `flistParseManifest` asks for.
pub(crate) fn flistFindContradictions(sManifest: &str, dictActualHashes: &BTreeMap<String, String>) -> Result<Vec<String>, String> {
    Ok(flistParseManifest(sManifest)?.into_iter().filter(|(sPath, sExpected)| dictActualHashes.get(sPath).is_some_and(|sActual| sActual != sExpected))
        .map(|(sPath, _)| sPath).collect())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn fsetMake(listPaths: &[&str]) -> BTreeSet<String> { listPaths.iter().map(ToString::to_string).collect() }

    fn fdictMake(listPairs: &[(&str, &str)]) -> BTreeMap<String, String> {
        listPairs.iter().map(|(sPath, sHash)| (sPath.to_string(), sHash.to_string())).collect()
    }

    #[test]
    fn fnPinDeclaredAndExistingEnvironmentFiles() {
        let jsonWorkflow = json!({"listSteps":[{"sDirectory":"S", "saOutputDataFiles":["o.csv"], "saDataCommands":["python run.py"]}]});
        let setExisting = fsetMake(&["Dockerfile", "reproduce.sh", "MANIFEST.sha256", "notes.txt"]);
        assert_eq!(fsetSelectPathsToPin(&jsonWorkflow, &setExisting).unwrap(), fsetMake(&["Dockerfile", "S/o.csv", "S/run.py", "reproduce.sh"]));
        assert_eq!(flistFindUnpinnedPaths("h  S/o.csv\nh  Dockerfile\nh  extra\n", &jsonWorkflow, &setExisting).unwrap(), ["S/run.py", "reproduce.sh"]);
        assert_eq!(flistFindUnpinnedPaths("h  S/o.csv\nh  S/run.py\n", &jsonWorkflow, &fsetMake(&["MANIFEST.sha256"])).unwrap(), Vec::<String>::new());
        assert!(flistFindUnpinnedPaths("h  S/o.csv\nh  S/run.py\n", &jsonWorkflow, &fsetMake(&["Dockerfile"])).is_err());
        assert!(flistFindUnpinnedPaths("h S/o.csv", &jsonWorkflow, &setExisting).is_err());
        assert!(flistFindUnpinnedPaths("", &json!({}), &setExisting).is_err());
    }

    #[test]
    fn fnWriteAManifestThatReadsBackTheSame() {
        let dictHashes = fdictMake(&[("b", "h2"), ("a b  c", "h1"), ("x\ny", "h3"), ("x\\ny", "h4")]);
        let sText = fsRenderManifest(&dictHashes);
        assert_eq!(sText, "# SHA-256 manifest of workflow artefacts\nh1  a b  c\nh2  b\n\\h3  x\\ny\n\\h4  x\\\\ny\n");
        assert_eq!(flistParseManifest(&sText).unwrap(), dictHashes.into_iter().collect::<Vec<_>>());
    }

    #[test]
    fn fnReportOnlyFilesThatAreKnownToDiffer() {
        let sManifest = "h1  a\nh2  b\nh3  c\nh4  /etc/x\n";
        for (listActual, listExpected) in [
            (vec![("a", "h1"), ("b", "h2"), ("c", "h3")], vec![]), (vec![("a", "h1"), ("b", "H2")], vec!["b"]), (vec![], vec![]), (vec![("d", "h9")], vec![]),
            (vec![("a", "h2"), ("b", "h1")], vec!["a", "b"]),
        ] {
            assert_eq!(flistFindContradictions(sManifest, &fdictMake(&listActual)).unwrap(), listExpected);
        }
        assert_eq!(flistFindContradictions("h1  a\nh2  a\n", &fdictMake(&[("a", "h2")])).unwrap(), ["a"]);
        assert!(flistFindContradictions("h1 a", &BTreeMap::new()).is_err());
    }

    #[test]
    fn fnNeverInventAHashForAMissingFile() {
        let listFiles = [json!({"sPath":"b", "sObserved":"1"}), json!({"sPath":"a\n2  c", "sObserved":null}), json!({"sPath":"x\\y", "sObserved":"3"})];
        let sText = fsRenderReproducedManifest(&listFiles).unwrap();
        assert_eq!(sText.lines().skip(1).collect::<Vec<&str>>(), ["1  b", "# MISSING  a\\n2  c", "\\3  x\\\\y"]);
        assert!(fsRenderReproducedManifest(&[json!({"sObserved":"1"})]).is_err());
    }
}
