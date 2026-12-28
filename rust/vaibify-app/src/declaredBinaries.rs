//! Programs a workflow declares, and the steps whose outputs are older than one.
#![forbid(unsafe_code)]

use std::collections::{BTreeMap, BTreeSet};
use serde_json::Value;
use vaibify_domain::pythonWhitespace::fbIsPythonWhitespace;

/// Read a list that may be missing or null, from an object that may be null.
/// Any other type is an error.
fn flistReadOptional<'a>(jsonParent: &'a Value, sField: &str) -> Result<&'a [Value], String> {
    if !jsonParent.is_object() && !jsonParent.is_null() { return Err(format!("Expected an object that may hold {sField}")); }
    match jsonParent.get(sField) {
        None | Some(Value::Null) => Ok(&[]),
        Some(jsonField) => jsonField.as_array().map(Vec::as_slice).ok_or_else(|| format!("{sField} must be a list")),
    }
}

/// List the path of every fully declared program, sorted and without repeats.
/// An entry missing its path, purpose or version is left out, as in Python; the
/// reproducibility check reports it.
pub(crate) fn flistReadDeclaredBinaries(jsonWorkflow: &Value) -> Result<Vec<String>, String> {
    let fbIsFilled = |jsonEntry: &Value, sKey: &str| jsonEntry.get(sKey).and_then(Value::as_str)
        .is_some_and(|sValue| !sValue.chars().all(|sCharacter| fbIsPythonWhitespace(u32::from(sCharacter))));
    let setPaths: BTreeSet<String> = flistReadOptional(jsonWorkflow, "listDeclaredBinaries")?.iter()
        .filter(|jsonEntry| ["sBinaryPath", "sPurpose", "sExpectedVersion"].iter().all(|sKey| fbIsFilled(jsonEntry, sKey)))
        .filter_map(|jsonEntry| jsonEntry["sBinaryPath"].as_str().map(String::from)).collect();
    Ok(setPaths.into_iter().collect())
}

pub(crate) fn fsReadProgramName(sBinaryPath: &str) -> &str {
    sBinaryPath.rsplit('/').find(|sPart| !sPart.is_empty() && *sPart != ".").unwrap_or_default()
}

/// Find a name in a command with no letter, digit or underscore against either
/// end, as Python does, so a name that ends in a symbol, such as `g++`, is
/// found too.
pub(crate) fn fbCommandNames(sCommand: &str, sName: &str) -> bool {
    let fbIsWord = |sCharacter| char::is_alphanumeric(sCharacter) || sCharacter == '_';
    (0..=sCommand.len()).filter(|&iOffset| sCommand.is_char_boundary(iOffset)).any(|iOffset| {
        !sCommand[..iOffset].chars().next_back().is_some_and(fbIsWord)
            && sCommand[iOffset..].strip_prefix(sName).is_some_and(|sAfter| !sAfter.chars().next().is_some_and(fbIsWord))
    })
}

/// List the data and then the plot commands of a step, leaving out empty ones.
pub(crate) fn flistReadStepCommands(jsonStep: &Value) -> Result<Vec<&str>, String> {
    if !jsonStep.is_object() { return Err("Expected a workflow step".into()); }
    let listData = flistReadOptional(jsonStep, "saDataCommands")?;
    let listPlots = flistReadOptional(jsonStep, "saPlotCommands")?;
    Ok(listData.iter().chain(listPlots).filter_map(Value::as_str).filter(|sCommand| !sCommand.is_empty()).collect())
}

/// List the declared programs a step uses: those its data or plot commands
/// name, and those it lists by path or file name.
pub(crate) fn flistFindStepBinaries<'a>(jsonStep: &Value, saDeclared: &'a [String]) -> Result<Vec<&'a str>, String> {
    let saCommands = flistReadStepCommands(jsonStep)?;
    let listListed = flistReadOptional(jsonStep, "saBinaryDependencies")?;
    let saListed: Vec<&str> = listListed.iter().filter_map(Value::as_str).filter(|sName| !sName.is_empty()).collect();
    Ok(saDeclared.iter().map(String::as_str).filter(|sPath| {
        let sName = fsReadProgramName(sPath);
        saListed.contains(sPath) || saListed.contains(&sName)
            || saCommands.iter().any(|sCommand| sCommand.contains(sPath) || fbCommandNames(sCommand, sName))
    }).collect())
}

/// Report, for each step in order, whether a declared program it uses is newer
/// than its newest output. Newest output times are keyed by step number. A step
/// with no output, or a program with no measured time, gives no warning. This
/// is advice for the researcher and must not decide a level.
pub(crate) fn flistFindOutdatedByBinary(
    jsonWorkflow: &Value, dictModTimes: &BTreeMap<String, i64>, dictNewestOutputs: &BTreeMap<usize, i64>,
) -> Result<Vec<bool>, String> {
    let saDeclared = flistReadDeclaredBinaries(jsonWorkflow)?;
    flistReadOptional(jsonWorkflow, "listSteps")?.iter().enumerate().map(|(iIndex, jsonStep)| {
        let saUsed = flistFindStepBinaries(jsonStep, &saDeclared)?;
        Ok(dictNewestOutputs.get(&iIndex).is_some_and(|iNewest| {
            saUsed.iter().filter_map(|sPath| dictModTimes.get(*sPath)).any(|iTime| iTime > iNewest)
        }))
    }).collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn fjsonDeclare(sPath: &str) -> Value { json!({"sBinaryPath":sPath, "sPurpose":"model", "sExpectedVersion":"1"}) }

    #[test]
    fn fnWarnOnlyWhenAUsedProgramIsNewer() {
        let jsonStep = json!({"saDataCommands":["first in"], "saBinaryDependencies":["second"]});
        let jsonWorkflow = json!({"listDeclaredBinaries":[fjsonDeclare("/b/first"), fjsonDeclare("/b/second"), fjsonDeclare("/b/third")],
            "listSteps":[jsonStep, jsonStep, jsonStep, {"saPlotCommands":["third"]}, {}]});
        let dictModTimes = BTreeMap::from([("/b/second".to_string(), 100), ("/b/third".to_string(), 900)]);
        let dictNewest = BTreeMap::from([(0, 99), (1, 100), (3, 899), (4, 1)]);
        assert_eq!(flistFindOutdatedByBinary(&jsonWorkflow, &dictModTimes, &dictNewest).unwrap(), [true, false, false, true, false]);
        assert_eq!(flistFindOutdatedByBinary(&json!({"listSteps":null}), &dictModTimes, &dictNewest).unwrap(), [false; 0]);
    }

    #[test]
    fn fnListOnlyFullyDeclaredPrograms() {
        let jsonWorkflow = json!({"listDeclaredBinaries":[fjsonDeclare("/b/z"), fjsonDeclare("/b/a"), fjsonDeclare("/b/z"), fjsonDeclare(" \u{1c}"),
            {"sBinaryPath":"/b/c", "sPurpose":"model"}, {"sBinaryPath":"/b/d", "sPurpose":"", "sExpectedVersion":"1"}, 3]});
        assert_eq!(flistReadDeclaredBinaries(&jsonWorkflow).unwrap(), ["/b/a", "/b/z"]);
        for jsonEmpty in [json!({"listDeclaredBinaries":null}), json!({}), Value::Null] {
            assert!(flistReadDeclaredBinaries(&jsonEmpty).unwrap().is_empty());
        }
        for jsonWrong in [json!([]), json!(3), json!("text")] { assert!(flistReadDeclaredBinaries(&jsonWrong).is_err()); }
        assert_eq!(flistReadDeclaredBinaries(&json!({"listDeclaredBinaries":{}})).unwrap_err(), "listDeclaredBinaries must be a list");
    }

    #[test]
    fn fnMatchAProgramNameAsAWholeWord() {
        for (sCommand, sPath, bExpected) in [
            ("run -x", "/b/run", true), ("./run.sh", "/b/run/", true), ("rerun", "/b/run", false), ("run_all; run", "/b/run", true),
            ("run_all", "/b/run", false), ("Run", "/b/run", false), ("\u{e9}run", "/b/run", false), ("x/b/runs", "/b/run", true),
            ("g++ a.c", "/b/g++", true), ("clang++ a.c", "/b/g++", false), ("g++x", "/b/g++", false), ("aaa", "/b/aa", false), ("run", "/b/run/.", true),
            ("ls", "/", false), ("--", "/", true), ("ls", "/b/run/", false),
        ] {
            let saDeclared = [sPath.to_string()];
            assert_eq!(!flistFindStepBinaries(&json!({"saDataCommands":[sCommand]}), &saDeclared).unwrap().is_empty(), bExpected, "{sCommand} {sPath}");
        }
        let saDeclared = ["/b/g++".to_string()];
        for sListed in ["g++", "/b/g++"] {
            assert_eq!(flistFindStepBinaries(&json!({"saBinaryDependencies":[7, sListed]}), &saDeclared).unwrap(), ["/b/g++"]);
        }
        assert!(flistFindStepBinaries(&json!({"saBinaryDependencies":"g++"}), &saDeclared).is_err());
        for jsonWrong in [json!(3), Value::Null] { assert!(flistFindStepBinaries(&jsonWrong, &saDeclared).is_err()); }
    }
}
