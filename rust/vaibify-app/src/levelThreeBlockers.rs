//! The reasons each step cannot be reproduced yet, judged from measured hashes.
//! Nothing here opens a file or runs a program.
#![forbid(unsafe_code)]

use std::collections::BTreeMap;
use serde_json::{json, Value};
use crate::declaredBinaries::{fbCommandNames, flistFindStepBinaries, flistReadDeclaredBinaries, flistReadStepCommands, fsReadProgramName};
use crate::imageDeposit::fbIsBlank;
use crate::stepLevelCells::fjsonReadObject;
use crate::stepRepoPaths::{flistResolveOutputRepoPaths, flistResolveScriptRepoPaths, flistResolveStandardRepoPaths, foptionalsResolveDeclarationRepoPath};

/// Say what the researcher can do about a reason.
fn fsDescribeRemedy(sReason: &str) -> &'static str {
    match sReason {
        "missing-from-manifest" => "Run 'vaibify manifest refresh' so every declared output, script, and standard appears in MANIFEST.sha256.",
        "script-not-pinned" => "Step script changed since manifest write \u{2014} rerun the step or regenerate the manifest.",
        "nondeterminism-undeclared" => "Seed every RNG explicitly or extend dictDeterminism to cover the offending step.",
        "binary-not-declared" => "Step invokes an external binary missing from listDeclaredBinaries \u{2014} open the binary-declaration modal.",
        "binary-not-captured" => "Declared binary lacks an environment.json entry \u{2014} click 'Capture version + SHA' next to it.",
        "binary-drifted" => "The binary on disk no longer matches the hash captured in .vaibify/environment.json \u{2014} it was rebuilt or replaced after the outputs were produced. Re-run the step with the current binary and re-capture, or restore the published binary.",
        "binary-uncheckable" => "The binary could not be read, so it cannot be compared with the hash captured in .vaibify/environment.json. Restore it at its declared path and check that it is readable.",
        _ => "",
    }
}

/// Split text into lines where Python does, each keeping its line ending.
pub(crate) fn flistSplitLines(sText: &str) -> Vec<&str> {
    let mut saLines = Vec::new();
    let mut iStart = 0;
    let mut iterCharacters = sText.char_indices().peekable();
    while let Some((iOffset, sCharacter)) = iterCharacters.next() {
        if !matches!(sCharacter, '\n' | '\r' | '\u{b}' | '\u{c}' | '\u{1c}'..='\u{1e}' | '\u{85}' | '\u{2028}' | '\u{2029}') { continue; }
        let mut iEnd = iOffset + sCharacter.len_utf8();
        if sCharacter == '\r' && iterCharacters.next_if(|(_, sNext)| *sNext == '\n').is_some() { iEnd += 1; }
        saLines.push(&sText[iStart..iEnd]);
        iStart = iEnd;
    }
    if iStart < sText.len() { saLines.push(&sText[iStart..]); }
    saLines
}

/// Restore the newlines and backslashes that the manifest writer escaped.
fn fsRestoreManifestPath(sEscaped: &str) -> String {
    let mut sPath = String::new();
    let mut iterCharacters = sEscaped.chars().peekable();
    while let Some(sCharacter) = iterCharacters.next() {
        let optionalsNext = if sCharacter == '\\' { iterCharacters.next_if(|sNext| matches!(sNext, 'n' | '\\')) } else { None };
        sPath.push(if optionalsNext == Some('n') { '\n' } else { sCharacter });
    }
    sPath
}

/// Read each path and its expected hash from the text of a manifest, in the order
/// written. A path that is listed twice is kept twice.
/// An error means that a line is malformed; Python then treats the manifest as
/// empty, so every file counts as missing. In a host project Python also reads
/// each `\r\n` and `\r` as `\n`, which the caller must do first.
pub(crate) fn flistParseManifest(sText: &str) -> Result<Vec<(String, String)>, String> {
    let mut listEntries = Vec::new();
    for (iLine, sLine) in flistSplitLines(sText).into_iter().enumerate() {
        let sEntry = sLine.trim_end_matches('\n');
        if sEntry.is_empty() || sEntry.starts_with('#') { continue; }
        let optionalsEscaped = sEntry.strip_prefix('\\');
        let (sHash, sPath) = optionalsEscaped.unwrap_or(sEntry).split_once("  ").ok_or_else(|| format!("malformed manifest line {}", iLine + 1))?;
        listEntries.push((if optionalsEscaped.is_some() { fsRestoreManifestPath(sPath) } else { sPath.to_string() }, sHash.to_string()));
    }
    Ok(listEntries)
}

/// Read a manifest as one hash for each path. When a path is listed twice, the
/// last hash counts.
pub(crate) fn fdictParseManifest(sText: &str) -> Result<BTreeMap<String, String>, String> {
    let mut dictHashes = BTreeMap::new();
    dictHashes.extend(flistParseManifest(sText)?);
    Ok(dictHashes)
}

/// Read the hash recorded for each program, and whether any of its records holds
/// one. A record with no hash proves nothing, so it is left out. A hash that is
/// not text is kept as empty text, which matches no program. The last one counts.
fn fdictReadCapturedHashes(jsonEnvironment: &Value) -> BTreeMap<&str, (&str, bool)> {
    let optionallistNested = jsonEnvironment["dictHostBinaries"]["listBinaries"].as_array();
    let optionallistRecords = optionallistNested.or_else(|| jsonEnvironment["listBinaries"].as_array());
    let mut dictCaptured = BTreeMap::new();
    for jsonRecord in optionallistRecords.into_iter().flatten().filter(|jsonRecord| !fbIsBlank(&jsonRecord["sSha256"])) {
        let Some(sPath) = jsonRecord["sBinaryPath"].as_str().filter(|sPath| !sPath.is_empty()) else { continue; };
        let sHash = jsonRecord["sSha256"].as_str().unwrap_or_default();
        let tCaptured = dictCaptured.entry(sPath).or_insert((sHash, false));
        *tCaptured = (sHash, tCaptured.1 || !sHash.is_empty());
    }
    dictCaptured
}

/// List the files a step must have in the manifest: its outputs, its scripts,
/// the expected values of its tests if those are archived, and its declaration.
fn flistListDeclaredPaths(jsonStep: &Value, jsonWorkflow: &Value, bArchiveTests: bool) -> Result<Vec<String>, String> {
    let mut saPaths = flistResolveOutputRepoPaths(jsonStep, jsonWorkflow)?;
    saPaths.sort();
    saPaths.extend(flistResolveScriptRepoPaths(jsonStep)?);
    if bArchiveTests { saPaths.extend(flistResolveStandardRepoPaths(jsonStep)?); }
    saPaths.extend(foptionalsResolveDeclarationRepoPath(jsonStep)?);
    Ok(saPaths.into_iter().filter(|sPath| !sPath.is_empty()).collect())
}

/// List, for each step that cannot be reproduced yet, its main reason and every
/// other one, most important first. `saLabels` gives one label for each step; a
/// label stored in the step replaces it. The hashes are those of the files and
/// programs as they are now: a script with no hash counts as changed, and a
/// captured program with none as unchecked, never as unchanged.
/// A workflow or step of the wrong shape is an error, where Python skips it.
pub(crate) fn flistBuildLevelThreeBlockers(
    jsonWorkflow: &Value, saLabels: &[String], saKnownPrograms: &[&str], jsonEnvironment: &Value,
    dictManifest: &BTreeMap<String, String>, dictScriptHashes: &BTreeMap<String, String>, dictProgramHashes: &BTreeMap<String, String>,
) -> Result<Vec<Value>, String> {
    let listSteps = jsonWorkflow["listSteps"].as_array().ok_or("listSteps must be a list")?;
    if saLabels.len() != listSteps.len() { return Err("Expected one label for each step".into()); }
    let bArchiveTests = match jsonWorkflow.get("bArchiveTests") {
        None => true,
        Some(jsonArchive) => jsonArchive.as_bool().ok_or("bArchiveTests must be true or false")?,
    };
    let saDeclared = flistReadDeclaredBinaries(jsonWorkflow)?;
    let dictCaptured = fdictReadCapturedHashes(jsonEnvironment);
    let fbDiffers = |dictNow: &BTreeMap<String, String>, sPath: &str, sExpected: &str| dictNow.get(sPath).is_none_or(|sHash| sHash.is_empty() || sHash != sExpected);
    let mut listBlockers = Vec::new();
    for (iStep, jsonStep) in listSteps.iter().enumerate() {
        let fsNameStep = |sError: String| format!("Step {iStep}: {sError}");
        let saPaths = flistListDeclaredPaths(jsonStep, jsonWorkflow, bArchiveTests).map_err(fsNameStep)?;
        let saScripts = flistResolveScriptRepoPaths(jsonStep).map_err(fsNameStep)?;
        let saCommands = flistReadStepCommands(jsonStep).map_err(fsNameStep)?;
        let saUsed = flistFindStepBinaries(jsonStep, &saDeclared).map_err(fsNameStep)?;
        let bUnseeded = fjsonReadObject(jsonStep, "dictVerification").map_err(fsNameStep)?["bUnseededRandomnessWarning"] == true;
        let fbIsUnchecked = |sPath: &str| dictCaptured.contains_key(sPath) && dictProgramHashes.get(sPath).is_none_or(String::is_empty);
        let mut listReasons: Vec<(&str, bool, Vec<&str>)> = vec![
            ("missing-from-manifest", false, saPaths.iter().map(String::as_str).filter(|sPath| !dictManifest.contains_key(*sPath)).collect()),
            ("script-not-pinned", false, saScripts.iter().map(String::as_str)
                .filter(|sPath| dictManifest.get(*sPath).is_some_and(|sExpected| fbDiffers(dictScriptHashes, sPath, sExpected))).collect()),
            ("nondeterminism-undeclared", bUnseeded, Vec::new()),
            ("binary-not-declared", false, saKnownPrograms.iter().copied()
                .filter(|sName| !saDeclared.iter().any(|sPath| fsReadProgramName(sPath) == *sName))
                .filter(|sName| saCommands.iter().any(|sCommand| fbCommandNames(sCommand, sName))).collect()),
            ("binary-not-captured", false, saUsed.iter().copied().filter(|sPath| !dictCaptured.get(sPath).is_some_and(|(_, bHasHash)| *bHasHash)).collect()),
            ("binary-drifted", false, saUsed.iter().copied()
                .filter(|sPath| !fbIsUnchecked(sPath) && dictCaptured.get(sPath).is_some_and(|(sExpected, _)| fbDiffers(dictProgramHashes, sPath, sExpected))).collect()),
            ("binary-uncheckable", false, saUsed.iter().copied().filter(|sPath| fbIsUnchecked(sPath)).collect()),
        ];
        listReasons.retain(|(_, bAlways, saOffenders)| *bAlways || !saOffenders.is_empty());
        let Some((sMain, _, saOffenders)) = listReasons.first() else { continue; };
        let sLabel = jsonStep["sLabel"].as_str().filter(|sStored| !sStored.is_empty()).unwrap_or(&saLabels[iStep]);
        listBlockers.push(json!({
            "iLevel": 3, "iStepIndex": iStep, "sStepLabel": sLabel, "sScope": "step", "sCriterion": sMain, "listOffendingFiles": saOffenders,
            "listOffendingUpstreamSteps": [], "sRemediationHint": fsDescribeRemedy(sMain),
            "listFailingCriteria": listReasons.iter().map(|(sReason, _, _)| *sReason).collect::<Vec<_>>(),
        }));
    }
    Ok(listBlockers)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fdictMake(listPairs: &[(&str, &str)]) -> BTreeMap<String, String> {
        listPairs.iter().map(|(sPath, sHash)| (sPath.to_string(), sHash.to_string())).collect()
    }

    /// Judge one step whose script `a.py` and program `/b/model` are unchanged
    /// unless the case says otherwise, and list each reason and the main files.
    fn fsSummarize(jsonStep: &Value, sManifest: &str, listScripts: &[(&str, &str)], jsonRecords: Value, listPrograms: &[(&str, &str)]) -> String {
        let jsonWorkflow = json!({"listSteps":[jsonStep], "listDeclaredBinaries":[{"sBinaryPath":"/b/model", "sPurpose":"p", "sExpectedVersion":"1"}]});
        let listBlockers = flistBuildLevelThreeBlockers(&jsonWorkflow, &["A01".to_string()], &["common", "model"], &json!({"listBinaries":jsonRecords}),
            &fdictParseManifest(sManifest).unwrap(), &fdictMake(listScripts), &fdictMake(listPrograms)).unwrap();
        listBlockers.iter().map(|jsonBlocker| format!("{} {}", jsonBlocker["listFailingCriteria"], jsonBlocker["listOffendingFiles"])).collect()
    }

    #[test]
    fn fnNameEveryReasonMostImportantFirst() {
        let jsonStep = json!({"saDataCommands":["python a.py", "model in"], "saOutputDataFiles":["o.csv"]});
        let jsonRecords = json!([{"sBinaryPath":"/b/model", "sSha256":"m1"}]);
        let sManifest = "s1  a.py\nx  o.csv\n";
        for (sText, listScripts, jsonRecorded, listPrograms, sExpected) in [
            (sManifest, vec![("a.py", "s1")], jsonRecords.clone(), vec![("/b/model", "m1")], ""),
            ("", vec![("a.py", "s1")], jsonRecords.clone(), vec![("/b/model", "m1")], r#"["missing-from-manifest"] ["o.csv","a.py"]"#),
            (sManifest, vec![("a.py", "s2")], jsonRecords.clone(), vec![("/b/model", "m1")], r#"["script-not-pinned"] ["a.py"]"#),
            (sManifest, vec![], jsonRecords.clone(), vec![("/b/model", "m1")], r#"["script-not-pinned"] ["a.py"]"#),
            (sManifest, vec![("a.py", "s1")], json!([]), vec![("/b/model", "m1")], r#"["binary-not-captured"] ["/b/model"]"#),
            (sManifest, vec![("a.py", "s1")], json!([{"sBinaryPath":"/b/model", "sSha256":null}]), vec![("/b/model", "m1")], r#"["binary-not-captured"] ["/b/model"]"#),
            (sManifest, vec![("a.py", "s1")], jsonRecords.clone(), vec![("/b/model", "m2")], r#"["binary-drifted"] ["/b/model"]"#),
            (sManifest, vec![("a.py", "s1")], jsonRecords.clone(), vec![], r#"["binary-uncheckable"] ["/b/model"]"#),
            (sManifest, vec![("a.py", "s1")], jsonRecords.clone(), vec![("/b/model", "")], r#"["binary-uncheckable"] ["/b/model"]"#),
            (sManifest, vec![("a.py", "s1")], json!([{"sBinaryPath":"/b/model", "sSha256":5}]), vec![("/b/model", "m1")], r#"["binary-not-captured","binary-drifted"] ["/b/model"]"#),
            (sManifest, vec![("a.py", "s1")], json!([{"sBinaryPath":"/b/model", "sSha256":5}]), vec![], r#"["binary-not-captured","binary-uncheckable"] ["/b/model"]"#),
            (sManifest, vec![("a.py", "s1")], json!([{"sBinaryPath":"/b/model", "sSha256":"m1"}, {"sBinaryPath":"/b/model", "sSha256":5}]), vec![("/b/model", "m1")], r#"["binary-drifted"] ["/b/model"]"#),
            ("  a.py\nx  o.csv\n", vec![("a.py", "")], jsonRecords.clone(), vec![("/b/model", "m1")], r#"["script-not-pinned"] ["a.py"]"#),
            ("s1  a.py", vec![("a.py", "s2")], jsonRecords, vec![("/b/model", "m2")], r#"["missing-from-manifest","script-not-pinned","binary-drifted"] ["o.csv"]"#),
        ] {
            assert_eq!(fsSummarize(&jsonStep, sText, &listScripts, jsonRecorded.clone(), &listPrograms), sExpected, "{sText:?} {listScripts:?} {jsonRecorded} {listPrograms:?}");
        }
        assert_eq!(fsSummarize(&json!({"dictVerification":{"bUnseededRandomnessWarning":true}, "saPlotCommands":["common in; model"]}), "", &[], json!([]), &[]),
            r#"["nondeterminism-undeclared","binary-not-declared","binary-not-captured"] []"#);
        assert_eq!(fsSummarize(&json!({"dictVerification":{"bUnseededRandomnessWarning":1}, "saPlotCommands":["commonly"]}), "", &[], json!([]), &[]), "");
    }

    #[test]
    fn fnDescribeEachBlockedStep() {
        let jsonWorkflow = json!({"bArchiveTests":false, "listSteps":[{"dictTests":{"dictIntegrity":{"sStandardsPath":"i.json"}}}, {"sLabel":"", "saPlotFiles":["p.pdf"], "saOutputDataFiles":["b.csv", "a.csv"], "dictTests":{"dictIntegrity":{"sStandardsPath":"/workspace"}}},
            {"sLabel":"Mine", "sStepKind":"ai-declaration", "sDeclarationFile":"ai.md"}]});
        let saLabels = ["A01", "I01", "A02"].map(String::from);
        let dictNone = BTreeMap::new();
        let listBlockers = flistBuildLevelThreeBlockers(&jsonWorkflow, &saLabels, &[], &Value::Null, &dictNone, &dictNone, &dictNone).unwrap();
        assert_eq!(listBlockers.len(), 2);
        assert_eq!(listBlockers[0], json!({"iLevel":3, "iStepIndex":1, "sStepLabel":"I01", "sScope":"step", "sCriterion":"missing-from-manifest", "listOffendingFiles":["a.csv","b.csv","p.pdf"],
            "listOffendingUpstreamSteps":[], "listFailingCriteria":["missing-from-manifest"],
            "sRemediationHint":"Run 'vaibify manifest refresh' so every declared output, script, and standard appears in MANIFEST.sha256."}));
        assert_eq!((&listBlockers[1]["sStepLabel"], &listBlockers[1]["listOffendingFiles"]), (&json!("Mine"), &json!(["ai.md"])));
        let mut jsonArchived = jsonWorkflow.clone();
        jsonArchived["bArchiveTests"] = json!(true);
        let listArchived = flistBuildLevelThreeBlockers(&jsonArchived, &saLabels, &[], &Value::Null, &dictNone, &dictNone, &dictNone).unwrap();
        assert_eq!((&listArchived[0]["listOffendingFiles"], &listArchived[1]["listOffendingFiles"]), (&json!(["i.json"]), &json!(["a.csv", "b.csv", "p.pdf"])));
    }

    #[test]
    fn fnReadAManifestAsPythonDoes() {
        for (sText, listExpected) in [
            ("", vec![]), ("# note\n\nh1  a\n", vec![("a", "h1")]), ("h1  a b  c", vec![("a b  c", "h1")]), ("h1  a\nh2  a\n", vec![("a", "h2")]),
            ("\\h1  a\\nb\\\\n\\t\\\n", vec![("a\nb\\n\\t\\", "h1")]), ("h1  a\\nb\n", vec![("a\\nb", "h1")]), ("h1  a\r\nh2  b\n", vec![("a\r", "h1"), ("b", "h2")]),
            ("h1  a\rh2  b", vec![("a\r", "h1"), ("b", "h2")]), ("h1  a\u{2028}h2  b", vec![("a\u{2028}", "h1"), ("b", "h2")]), ("  a", vec![("a", "")]), (" # x  a", vec![("a", " # x")]),
        ] {
            assert_eq!(fdictParseManifest(sText).unwrap(), fdictMake(&listExpected), "{sText:?}");
        }
        for (sText, iLine) in [("h1 a", 1), ("h1  a\n\n\r\n", 3), ("h1  a\u{b}b", 2)] {
            assert_eq!(fdictParseManifest(sText).unwrap_err(), format!("malformed manifest line {iLine}"), "{sText:?}");
        }
    }

    #[test]
    fn fnPreferTheNestedProgramRecords() {
        let jsonRecord = |sHash: &str| json!([{"sBinaryPath":"/b/a", "sSha256":sHash}, 3, {"sBinaryPath":"/b/a", "sSha256":""}]);
        for (jsonEnvironment, sExpected) in [
            (json!({"dictHostBinaries":{"listBinaries":jsonRecord("in")}, "listBinaries":jsonRecord("out")}), "in"),
            (json!({"dictHostBinaries":{"listBinaries":null}, "listBinaries":jsonRecord("out")}), "out"), (json!({"dictHostBinaries":{"listBinaries":[]}, "listBinaries":jsonRecord("out")}), ""),
        ] {
            assert_eq!(fdictReadCapturedHashes(&jsonEnvironment).get("/b/a").map_or("", |(sHash, _)| *sHash), sExpected, "{jsonEnvironment}");
        }
    }

    #[test]
    fn fnRefuseAWorkflowThatCannotBeJudged() {
        let dictNone = BTreeMap::new();
        for (jsonWorkflow, sExpected) in [
            (json!({}), "listSteps must be a list"), (json!({"listSteps":[]}), "Expected one label for each step"), (json!({"listSteps":[3]}), "Step 0: "),
            (json!({"listSteps":[{}], "bArchiveTests":1}), "bArchiveTests must be true or false"), (json!({"listSteps":[{"dictVerification":3}]}), "Step 0: dictVerification must be an object"),
        ] {
            let sError = flistBuildLevelThreeBlockers(&jsonWorkflow, &["A01".to_string()], &[], &Value::Null, &dictNone, &dictNone, &dictNone).unwrap_err();
            assert!(sError.starts_with(sExpected), "{sError}");
        }
    }
}
