//! Choose which files a check of GitHub, Zenodo or Overleaf compares, and count its result
//! for Level 2 alone.
#![forbid(unsafe_code)]

use std::collections::BTreeSet;
use serde_json::{json, Value};
use crate::assessmentPlan::LIST_ENVELOPE;
use crate::publishedCopies::fbBelongsToLevelTwo;
use crate::publishedEnvelope::foptionaltReadPaths;
use crate::stepRepoPaths::fsetCollectDeclaredRepoPaths;

/// Files that are compared, so that the dashboard can show the truth about them, but that no
/// level requires: the record of a rebuild and the record of AI work.
const SA_NOT_REQUIRED: [&str; 2] = [".vaibify/l3_attestation.json", ".vaibify/ai_provenance.json"];

/// Collect every file that a remote check compares, for Level 2 and Level 3 together.
/// `saProjectFiles` holds the names in `.vaibify/projects`. Some files may be missing here;
/// the caller leaves out what it cannot hash.
pub(crate) fn fsetCollectComparedPaths(jsonWorkflow: &Value, saProjectFiles: &[&str]) -> Result<BTreeSet<String>, String> {
    let listSteps = jsonWorkflow["listSteps"].as_array().ok_or("listSteps must be a list")?;
    let mut setPaths = fsetCollectDeclaredRepoPaths(jsonWorkflow, listSteps)?;
    setPaths.extend(saProjectFiles.iter().map(|sName| format!(".vaibify/projects/{sName}")));
    setPaths.retain(|sPath| fbBelongsToLevelTwo(sPath));
    setPaths.extend(LIST_ENVELOPE.iter().chain(&SA_NOT_REQUIRED).map(|sPath| sPath.to_string()));
    Ok(setPaths)
}

/// Count the files of the last check that belong to Level 2. Without this, a changed file
/// that only a rebuild needs would read as unpublished data. An old record that does not
/// name its files held only Level 2 files, so its own numbers are the answer.
pub(crate) fn fjsonCountLevelTwo(jsonStatus: &Value) -> Result<Value, String> {
    let (setCompared, setDiverged) = foptionaltReadPaths(jsonStatus).ok_or("The record of the last check names a file in a form that cannot be read")?;
    let fiRead = |sField: &str| match &jsonStatus[sField] { Value::Null => Ok(0), jsonCount => jsonCount.as_u64().ok_or(format!("The record of the last check holds no count in {sField}")) };
    if jsonStatus["listComparedPaths"].is_null() {
        let iDiverged = jsonStatus["listDiverged"].as_array().map_or(0, Vec::len);
        return Ok(json!({"iTotalFiles":fiRead("iTotalFiles")?, "iMatching":fiRead("iMatching")?, "iDivergedCount":iDiverged}));
    }
    let setLevelTwo: BTreeSet<&str> = setCompared.into_iter().filter(|sPath| fbBelongsToLevelTwo(sPath)).collect();
    let iDiverged = setLevelTwo.intersection(&setDiverged).count();
    Ok(json!({"iTotalFiles":setLevelTwo.len(), "iMatching":setLevelTwo.len() - iDiverged, "iDivergedCount":iDiverged}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnCompareTheFilesOfBothLevels() {
        let jsonWorkflow = json!({"listSteps":[{"sDirectory":"A", "saOutputDataFiles":["a.csv"], "saInputDataFiles":[".gitignore", ".vaibify/test_markers/m.json"]}]});
        let setPaths = fsetCollectComparedPaths(&jsonWorkflow, &["p.json"]).unwrap();
        for sPath in ["A/a.csv", ".vaibify/projects/p.json", "MANIFEST.sha256", ".vaibify/l3_attestation.json", ".vaibify/ai_provenance.json"] { assert!(setPaths.contains(sPath), "{sPath}"); }
        assert_eq!(setPaths.len(), 13);
        assert!(fsetCollectComparedPaths(&json!({}), &[]).is_err());
    }

    #[test]
    fn fnCountOnlyTheFilesOfLevelTwo() {
        let jsonStatus = json!({"iTotalFiles":9, "iMatching":9, "listComparedPaths":["a", "b", "reproduce.sh", ".vaibify/l3_attestation.json"], "listDiverged":[{"sPath":"b"}, {"sPath":"reproduce.sh"}, {"sPath":"z"}]});
        assert_eq!(fjsonCountLevelTwo(&jsonStatus).unwrap(), json!({"iTotalFiles":2, "iMatching":1, "iDivergedCount":1}));
        assert_eq!(fjsonCountLevelTwo(&json!({"iTotalFiles":4, "iMatching":3, "listDiverged":[{"sPath":"reproduce.sh"}]})).unwrap(), json!({"iTotalFiles":4, "iMatching":3, "iDivergedCount":1}));
        assert!(fjsonCountLevelTwo(&json!({"listComparedPaths":["a"], "listDiverged":[{}]})).is_err());
        for jsonCount in [json!(4.0), json!("4"), json!(-1)] { assert!(fjsonCountLevelTwo(&json!({"iTotalFiles":jsonCount})).is_err(), "{jsonCount}"); }
        assert_eq!(fjsonCountLevelTwo(&json!({})).unwrap()["iTotalFiles"], 0);
    }
}
