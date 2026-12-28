//! Whether each step declares every read of another step's output that the scan
//! of its scripts found, and whether that scan still describes the files. A scan
//! is evidence only while what it examined is unchanged; after that nothing is
//! known, which is neither a pass nor a failure. Nothing here opens a file.
#![forbid(unsafe_code)]

use std::collections::{BTreeMap, BTreeSet};
use serde_json::{json, Value};
use vaibify_domain::pythonWhitespace::fbIsPythonWhitespace;
use crate::stepLevelCells::fjsonReadObject;
use crate::stepRepoPaths::{flistReadTexts, fsReadText};

const LIST_SCANNED_COMMANDS: [&str; 4] = ["saDataCommands", "saPlotCommands", "saSetupCommands", "saCommands"];

pub(crate) fn fsNameInterpreterLanguage(sProgram: &str) -> &'static str {
    match sProgram {
        "python" | "python3" => "python", "Rscript" => "r", "julia" => "julia", "matlab" => "matlab", "perl" => "perl", "bash" | "sh" => "shell", "node" => "javascript",
        "gfortran" => "fortran", "gcc" | "g++" => "c", "rustc" | "cargo" => "rust", "go" => "go", "ruby" => "ruby", "php" => "php", _ => "",
    }
}

pub(crate) fn fsNameFileLanguage(sFile: &str) -> &'static str {
    let sName = sFile.rsplit('/').next().unwrap_or_default().trim_start_matches('.');
    match sName.rsplit_once('.').map_or("", |(_, sEnding)| sEnding) {
        "py" => "python", "R" | "r" => "r", "c" | "cpp" | "h" | "hpp" => "c", "f90" | "f" | "f95" => "fortran", "rs" => "rust", "js" | "ts" => "javascript", "pl" | "pm" => "perl",
        "sh" | "bash" => "shell", "jl" => "julia", "m" => "matlab", "go" => "go", "json" => "json", "yaml" | "yml" => "yaml", _ => "",
    }
}

/// Find the script among an interpreter's arguments, or nothing if it runs none.
pub(crate) fn fsFindScriptArgument<'a>(saArguments: &[&'a str]) -> &'a str {
    let mut iterWords = saArguments.iter();
    while let Some(sWord) = iterWords.next() {
        match *sWord {
            "-c" | "-m" | "-e" => return "",
            "-W" | "-X" | "--check-hash-based-pycs" => { let _ = iterWords.next(); }
            sFlag if sFlag.starts_with('-') => {}
            sScript => return sScript,
        }
    }
    ""
}

/// Find the script a command runs, and its language. A command that runs none,
/// such as `python -c ...`, gives an empty script.
pub(crate) fn ftFindScript(sCommand: &str) -> (&str, &'static str) {
    let saWords: Vec<&str> = sCommand.split(|sCharacter| fbIsPythonWhitespace(u32::from(sCharacter))).filter(|sWord| !sWord.is_empty()).collect();
    let Some(sFirst) = saWords.first() else { return ("", "unknown"); };
    let sLanguage = fsNameInterpreterLanguage(sFirst);
    if !sLanguage.is_empty() { return (fsFindScriptArgument(&saWords[1..]), sLanguage); }
    saWords.iter().take(2).map(|sWord| (*sWord, fsNameFileLanguage(sWord))).find(|(_, sFound)| !sFound.is_empty()).unwrap_or(("", "unknown"))
}

fn flistReadOutputs(jsonStep: &Value) -> Result<Vec<&str>, String> {
    let mut saOutputs = flistReadTexts(jsonStep, "saOutputDataFiles")?;
    saOutputs.extend(flistReadTexts(jsonStep, "saPlotFiles")?);
    Ok(saOutputs)
}

/// Describe what a step's scan matches its scripts against: the scripts its
/// commands name and every step's outputs, in step order. The scan records this
/// text, so any change here makes earlier scans out of date. Scans are never
/// saved, so the text need not equal Python's.
pub(crate) fn fsDescribeScanInputs(jsonWorkflow: &Value, jsonStep: &Value) -> Result<String, String> {
    let mut listScripts = Vec::new();
    for sField in LIST_SCANNED_COMMANDS { listScripts.extend(flistReadTexts(jsonStep, sField)?.into_iter().map(ftFindScript)); }
    let listOutputs: Vec<(&str, Vec<&str>)> = jsonWorkflow["listSteps"].as_array().ok_or("listSteps must be a list")?.iter()
        .map(|jsonOther| Ok((fsReadText(jsonOther, "sStepId")?, flistReadOutputs(jsonOther)?))).collect::<Result<_, String>>()?;
    Ok(json!([fsReadText(jsonWorkflow, "sProjectRepoPath")?, fsReadText(jsonStep, "sDirectory")?, listScripts, listOutputs]).to_string())
}

/// List the scripts whose present hashes the verdicts need.
pub(crate) fn fsetCollectScannedScripts(jsonWorkflow: &Value) -> Result<BTreeSet<String>, String> {
    let mut setScripts = BTreeSet::new();
    for jsonStep in jsonWorkflow["listSteps"].as_array().ok_or("listSteps must be a list")? {
        let jsonScan = fjsonReadObject(jsonStep, "dictDependencyScan")?;
        setScripts.extend(fjsonReadObject(jsonScan, "dictScriptSha256")?.as_object().into_iter().flatten().map(|(sScript, _)| sScript.clone()));
        for jsonFinding in jsonScan["listFindings"].as_array().into_iter().flatten() { setScripts.insert(fsReadText(jsonFinding, "sScriptPath")?.to_string()); }
    }
    let _ = setScripts.remove("");
    Ok(setScripts)
}

/// Say why a scan no longer describes the workflow and files, or nothing if it
/// still does. A script whose hash is unknown counts as changed.
fn foptionalsExplainOldScan(jsonWorkflow: &Value, listSteps: &[Value], jsonStep: &Value, jsonScan: &Value, dictHashes: &BTreeMap<String, String>) -> Result<Option<String>, String> {
    for jsonFinding in jsonScan["listFindings"].as_array().ok_or("A dependency scan needs its findings")? {
        let (sUpstream, sOutput) = (fsReadText(jsonFinding, "sUpstreamStepId")?, fsReadText(jsonFinding, "sMatchedOutput")?);
        let Some(jsonUpstream) = listSteps.iter().rfind(|jsonOther| !sUpstream.is_empty() && jsonOther["sStepId"] == sUpstream) else { return Ok(Some(format!("step '{sUpstream}' no longer exists"))); };
        if !flistReadOutputs(jsonUpstream)?.contains(&sOutput) { return Ok(Some(format!("step '{sUpstream}' no longer declares {sOutput}"))); }
    }
    let mut listRecorded: Vec<(&String, &Value)> = fjsonReadObject(jsonScan, "dictScriptSha256")?.as_object().into_iter().flatten().collect();
    listRecorded.sort_by_key(|(sScript, _)| *sScript);
    if let Some((sScript, _)) = listRecorded.iter().find(|(sScript, jsonHash)| dictHashes.get(*sScript).is_none_or(|sHash| **jsonHash != *sHash)) {
        return Ok(Some(format!("{sScript} changed since the dependency scan")));
    }
    if jsonScan["sScanInputsFingerprint"] != fsDescribeScanInputs(jsonWorkflow, jsonStep)? {
        return Ok(Some("the step's scripts, or the workflow's steps and their declared outputs, changed since the dependency scan".into()));
    }
    Ok(None)
}

/// Report whether the researcher dismissed a finding for the script as it is now.
fn fbIsDismissed(jsonStep: &Value, jsonFinding: &Value, dictHashes: &BTreeMap<String, String>) -> bool {
    let Some(sHash) = jsonFinding["sScriptPath"].as_str().and_then(|sScript| dictHashes.get(sScript)).filter(|sHash| !sHash.is_empty()) else { return false; };
    jsonStep["listDismissedDependencyFindings"].as_array().into_iter().flatten().any(|jsonDismissal| {
        jsonDismissal["sScannedPath"] == jsonFinding["sScannedPath"] && jsonDismissal["sUpstreamStepId"] == jsonFinding["sUpstreamStepId"] && jsonDismissal["sScriptSha256"] == *sHash
    })
}

/// Judge each scanned step; one with no scan is left out, since nothing is
/// claimed about it. `dictUpstream` holds the steps each step declares it reads
/// from. `dictHashes` holds the present hash of each script, empty for a missing
/// one; a script that could not be read is left out.
pub(crate) fn fdictJudgeScans(jsonWorkflow: &Value, dictUpstream: &BTreeMap<usize, BTreeSet<usize>>, dictHashes: &BTreeMap<String, String>) -> Result<BTreeMap<usize, Value>, String> {
    let listSteps = jsonWorkflow["listSteps"].as_array().ok_or("listSteps must be a list")?;
    let mut dictStates = BTreeMap::new();
    for (iStep, jsonStep) in listSteps.iter().enumerate() {
        let jsonScan = fjsonReadObject(jsonStep, "dictDependencyScan").map_err(|sError| format!("Step {iStep}: {sError}"))?;
        let sReason = match jsonScan["sState"].as_str() {
            _ if jsonScan.is_null() => continue,
            Some("failed") => Some(format!("the last dependency scan of this step failed ({})", jsonScan["sError"].as_str().filter(|sError| !sError.is_empty()).unwrap_or("no reason recorded"))),
            Some("scanned") => foptionalsExplainOldScan(jsonWorkflow, listSteps, jsonStep, jsonScan, dictHashes).map_err(|sError| format!("Step {iStep}: {sError}"))?,
            _ => return Err(format!("Step {iStep}: unknown scan state {}", jsonScan["sState"])),
        };
        let fbIsDeclared = |jsonFinding: &Value| listSteps.iter().rposition(|jsonOther| jsonOther["sStepId"] == jsonFinding["sUpstreamStepId"])
            .is_some_and(|iUpstream| dictUpstream.get(&iStep).is_some_and(|setDeclared| setDeclared.contains(&iUpstream)));
        let listHidden: Vec<&Value> = if sReason.is_some() { Vec::new() } else {
            jsonScan["listFindings"].as_array().into_iter().flatten().filter(|jsonFinding| !fbIsDeclared(jsonFinding) && !fbIsDismissed(jsonStep, jsonFinding, dictHashes)).collect()
        };
        let sState = if sReason.is_some() { "not-current" } else if listHidden.is_empty() { "reconciled" } else { "unreconciled" };
        let _ = dictStates.insert(iStep, json!({"sState":sState, "listFindings":listHidden, "sReason":sReason.unwrap_or_default()}));
    }
    Ok(dictStates)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnFindTheScriptACommandRuns() {
        for (sCommand, sScript, sLanguage) in [
            ("python -W ignore -u run.py a.py", "run.py", "python"), ("python3 -c 'x.py'", "", "python"), ("Rscript fit.R", "fit.R", "r"), ("python", "", "python"), ("bash -e go.sh", "", "shell"),
            ("./go.sh now", "./go.sh", "shell"), ("time run.jl", "run.jl", "julia"), ("nice time run.jl", "", "unknown"), ("  ", "", "unknown"), ("tool .py", "", "unknown"), ("a.b/run x", "", "unknown"),
        ] {
            assert_eq!(ftFindScript(sCommand), (sScript, sLanguage), "{sCommand}");
        }
    }

    /// Two steps whose second one reads the first one's output without saying so.
    fn fjsonMakeWorkflow() -> Value {
        let mut jsonWorkflow = json!({"listSteps":[{"sStepId":"a", "saOutputDataFiles":["o.csv"]}, {"sStepId":"b", "saDataCommands":["python fit.py"],
            "dictDependencyScan":{"sState":"scanned", "sError":"", "dictScriptSha256":{"fit.py":"h1"}, "listFindings":[{"sUpstreamStepId":"a", "sMatchedOutput":"o.csv", "sScannedPath":"../o.csv", "sScriptPath":"fit.py"}]}}]});
        let sInputs = fsDescribeScanInputs(&jsonWorkflow, &jsonWorkflow["listSteps"][1]).unwrap();
        jsonWorkflow["listSteps"][1]["dictDependencyScan"]["sScanInputsFingerprint"] = json!(sInputs);
        jsonWorkflow
    }

    fn fsJudge(jsonWorkflow: &Value, bDeclared: bool, optionalsHash: Option<&str>) -> String {
        let dictUpstream = if bDeclared { BTreeMap::from([(1, BTreeSet::from([0]))]) } else { BTreeMap::new() };
        let dictStates = fdictJudgeScans(jsonWorkflow, &dictUpstream, &optionalsHash.map(|sHash| ("fit.py".to_string(), sHash.to_string())).into_iter().collect()).unwrap();
        assert_eq!(dictStates.keys().copied().collect::<Vec<_>>(), [1]);
        format!("{} {} {}", dictStates[&1]["sState"].as_str().unwrap(), dictStates[&1]["listFindings"].as_array().unwrap().len(), dictStates[&1]["sReason"].as_str().unwrap())
    }

    #[test]
    fn fnReportAnUndeclaredReadUntilItIsSettled() {
        let mut jsonWorkflow = fjsonMakeWorkflow();
        assert_eq!(fsetCollectScannedScripts(&jsonWorkflow), Ok(BTreeSet::from(["fit.py".to_string()])));
        assert_eq!(fsJudge(&jsonWorkflow, false, Some("h1")), "unreconciled 1 ");
        assert_eq!(fsJudge(&jsonWorkflow, true, Some("h1")), "reconciled 0 ");
        for (sField, sValue, sExpected) in [("sScriptSha256", "h1", "reconciled 0 "), ("sScriptSha256", "h0", "unreconciled 1 "), ("sScannedPath", "p", "unreconciled 1 "), ("sUpstreamStepId", "c", "unreconciled 1 ")] {
            let mut jsonDismissal = json!({"sScannedPath":"../o.csv", "sUpstreamStepId":"a", "sScriptSha256":"h1"});
            jsonDismissal[sField] = json!(sValue);
            jsonWorkflow["listSteps"][1]["listDismissedDependencyFindings"] = json!([jsonDismissal]);
            assert_eq!(fsJudge(&jsonWorkflow, false, Some("h1")), sExpected, "{sField} {sValue}");
        }
    }

    #[test]
    fn fnCallAScanOldWhenAnythingItReadChanges() {
        let jsonWorkflow = fjsonMakeWorkflow();
        for optionalsHash in [Some("h2"), Some(""), None] { assert_eq!(fsJudge(&jsonWorkflow, true, optionalsHash), "not-current 0 fit.py changed since the dependency scan"); }
        for (sPath, jsonValue, sExpected) in [
            ("/listSteps/0/sStepId", json!("z"), "not-current 0 step 'a' no longer exists"), ("/listSteps/0/saOutputDataFiles", json!([]), "not-current 0 step 'a' no longer declares o.csv"),
            ("/listSteps/0/saOutputDataFiles", json!(["o.csv", "n.csv"]), "not-current 0 the step's scripts, or the workflow's steps and their declared outputs, changed since the dependency scan"),
            ("/listSteps/1/saDataCommands", json!(["bash fit.py"]), "not-current 0 the step's scripts, or the workflow's steps and their declared outputs, changed since the dependency scan"),
            ("/listSteps/1/saDataCommands", json!(["python fit.py --more"]), "reconciled 0 "),
            ("/listSteps/1/dictDependencyScan", json!({"sState":"failed", "sError":"no file"}), "not-current 0 the last dependency scan of this step failed (no file)"),
        ] {
            let mut jsonChanged = jsonWorkflow.clone();
            *jsonChanged.pointer_mut(sPath).unwrap() = jsonValue;
            assert_eq!(fsJudge(&jsonChanged, true, Some("h1")), sExpected, "{sPath}");
        }
        for (sPath, jsonValue) in [("/listSteps/1/dictDependencyScan/sState", json!("odd")), ("/listSteps/1/dictDependencyScan/listFindings", json!(null)), ("/listSteps/1/dictDependencyScan", json!([]))] {
            let mut jsonChanged = jsonWorkflow.clone();
            *jsonChanged.pointer_mut(sPath).unwrap() = jsonValue;
            assert!(fdictJudgeScans(&jsonChanged, &BTreeMap::new(), &BTreeMap::from([("fit.py".into(), "h1".into())])).is_err(), "{sPath}");
        }
    }
}
