//! Which files belong to a project and so travel with it through Git: its definition, its test
//! records, the files that a rebuild needs, and everything that a step declares.
#![forbid(unsafe_code)]

use std::collections::BTreeSet;
use serde_json::{json, Value};
use vaibify_domain::stepLabels::flistCreateStepLabels;
use crate::imageDeposit::fbIsBlank;
use crate::reproduceSteps::fbNeedsAPerson;
use crate::stepRepoPaths::{flistResolveInputRepoPaths, flistResolveOutputRepoPaths, flistResolveScriptRepoPaths, flistResolveStandardRepoPaths, flistResolveTestRepoPaths, foptionalsResolveDeclarationRepoPath, fsMakeRepoRelative};

/// The patterns and names to look for in the project's folder, in the order of the list.
pub(crate) const LIST_PATTERNS: [&str; 4] = [".vaibify/projects/*.json", ".vaibify/workflows/*.json", ".vaibify/test_markers/*/*.json", ".vaibify/zenodo-refs.json"];
pub(crate) const LIST_ROOT_FILES: [&str; 14] = ["requirements.txt", "environment.yml", "Dockerfile", "pyproject.toml", "MANIFEST.sha256", "requirements.lock", "reproduce.sh", ".vaibify/rerunAssessment.py", ".vaibify/environment.json", ".vaibify/l3_attestation.json", ".vaibify/ai_provenance.json", ".vaibify/outputProvenance.json", ".vaibify/proofReceipt.json", ".gitignore"];

/// Read the list of files that the search in the container printed on its last line. An error
/// means that nobody knows; never take it for "there are none".
pub(crate) fn flistReadFound(iExitCode: i64, sOutput: &str) -> Result<Vec<String>, String> {
    let optionalsaFound = sOutput.trim().lines().last().and_then(|sLine| serde_json::from_str::<Vec<String>>(sLine).ok());
    optionalsaFound.filter(|_| iExitCode == 0).ok_or_else(|| "The files of the project could not be listed, so nobody knows which of them need a commit. Try again while the container runs.".into())
}

/// Collect the files that a reader excluded in any step.
fn fsetCollectExcluded(jsonWorkflow: &Value) -> BTreeSet<String> {
    let iterSteps = jsonWorkflow["listSteps"].as_array().into_iter().flatten();
    iterSteps.filter_map(|jsonStep| jsonStep["dictExcludedFiles"].as_object()).flatten().filter(|(_, jsonExcluded)| !fbIsBlank(jsonExcluded)).map(|(sPath, _)| fsMakeRepoRelative(sPath)).filter(|sPath| !sPath.is_empty()).collect()
}

/// List every file that a step declares, in the order of the list that a reader commits from.
fn flistReadDeclared(jsonStep: &Value, jsonFilled: &Value) -> Result<Vec<String>, String> {
    let mut saPaths = flistResolveScriptRepoPaths(jsonStep)?;
    // Older projects write an output in full, below the folder of all projects.
    saPaths.extend(flistResolveOutputRepoPaths(jsonStep, jsonFilled)?.into_iter().map(|sPath| if sPath.starts_with("/workspace/") { fsMakeRepoRelative(&sPath) } else { sPath }));
    saPaths.extend(flistResolveInputRepoPaths(jsonStep)?);
    saPaths.extend(flistResolveStandardRepoPaths(jsonStep)?);
    saPaths.extend(flistResolveTestRepoPaths(jsonStep)?);
    saPaths.extend(foptionalsResolveDeclarationRepoPath(jsonStep)?);
    Ok(saPaths)
}

fn fbLeavesProject(sPath: &str) -> bool { sPath.starts_with('/') || sPath == ".." || sPath.starts_with("../") }

/// List the files of the project, each once, and then the inputs and outputs written as absolute
/// paths or outside it, which Git cannot commit and a reader must be told about. `saFound` holds
/// what the search found.
pub(crate) fn ftCollectProjectFiles(jsonWorkflow: &Value, saFound: &[String]) -> Result<(Vec<String>, Vec<String>), String> {
    let mut jsonFilled = jsonWorkflow.clone();
    for (sField, sDefault) in [("sPlotDirectory", "Plot"), ("sFigureType", "pdf")] {
        if jsonFilled[sField].is_null() { jsonFilled[sField] = json!(sDefault); }
    }
    let listSteps = match &jsonWorkflow["listSteps"] { Value::Null => &[], jsonSteps => jsonSteps.as_array().ok_or("listSteps must be a list")?.as_slice() };
    let listInteractive: Vec<bool> = listSteps.iter().map(|jsonStep| fbNeedsAPerson(jsonStep)).collect();
    let mut saPaths = saFound.to_vec();
    for (jsonStep, sLabel) in listSteps.iter().zip(flistCreateStepLabels(&listInteractive)) {
        saPaths.extend(flistReadDeclared(jsonStep, &jsonFilled).map_err(|sError| format!("Step {sLabel}: {sError}"))?);
    }
    let setExcluded = fsetCollectExcluded(jsonWorkflow);
    let mut setSeen = BTreeSet::new();
    saPaths.retain(|sPath| !sPath.is_empty() && !setExcluded.contains(&fsMakeRepoRelative(sPath)) && setSeen.insert(sPath.clone()));
    Ok(saPaths.into_iter().partition(|sPath| !fbLeavesProject(sPath)))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnNeverTakeAFailedSearchForNoFiles() {
        assert_eq!(flistReadFound(0, "noise\n[\"a\", \"b\"]\n").unwrap(), ["a", "b"]);
        assert_eq!(flistReadFound(0, "[]").unwrap(), Vec::<String>::new());
        for (iExitCode, sOutput) in [(1, "[]"), (0, ""), (0, "[1]"), (0, "[]\nerror")] { assert!(flistReadFound(iExitCode, sOutput).unwrap_err().contains("could not be listed"), "{sOutput}"); }
    }

    #[test]
    fn fnCollectEachFileOnce() {
        let jsonWorkflow = json!({"listSteps":[{"sDirectory":"A", "saOutputDataFiles":["a.csv", "secret.csv"], "saPlotFiles":["{sPlotDirectory}/p.{sFigureType}"], "saInputDataFiles":["raw/x.dat"], "dictExcludedFiles":{"A/secret.csv":true, "A/a.csv":false}}, {"sDirectory":"B", "saInputDataFiles":["A/a.csv"], "dictExcludedFiles":{"/workspace/raw/x.dat":true}}]});
        assert_eq!(ftCollectProjectFiles(&jsonWorkflow, &["MANIFEST.sha256".into(), "A/a.csv".into()]).unwrap().0, ["MANIFEST.sha256", "A/a.csv", "Plot/p.pdf"]);
        let jsonStep = json!({"sDirectory":"A", "saOutputDataFiles":["o"], "saInputDataFiles":["i"], "saDataCommands":["python s.py"], "sStepKind":"ai-declaration", "sDeclarationFile":"d", "dictTests":{"dictIntegrity":{"sFilePath":"t.py", "sStandardsPath":"e"}}});
        assert_eq!(ftCollectProjectFiles(&json!({"listSteps":[jsonStep]}), &[]).unwrap().0, ["A/s.py", "A/o", "i", "e", "A/t.py", "d"]);
        assert_eq!(ftCollectProjectFiles(&json!({}), &[]).unwrap(), (Vec::new(), Vec::new()));
        let jsonBroken = json!({"listSteps":[{"bInteractive":true}, {"saOutputDataFiles":5}]});
        assert!(ftCollectProjectFiles(&jsonBroken, &[]).unwrap_err().starts_with("Step A01: "));
    }

    #[test]
    fn fnKeepOtherFilesWhenOneIsOutside() {
        let jsonStep = json!({"sDirectory":"S", "saOutputDataFiles":["/workspace/S/a.csv", "/etc/o"], "saInputDataFiles":["../b", "../c", "/etc/d", "/etc/e", "f"], "dictExcludedFiles":{"../c":true, "/etc/e":true}});
        let (saPaths, saOutside) = ftCollectProjectFiles(&json!({"listSteps":[jsonStep]}), &[]).unwrap();
        assert_eq!((saPaths.join(" "), saOutside.join(" ")), ("S/a.csv f".into(), "/etc/o ../b /etc/d".into()));
        assert!(fbLeavesProject("..") && !fbLeavesProject("..a"));
    }
}
