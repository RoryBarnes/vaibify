//! Repository paths a step declares, spelled as the manifest spells them.
//! These are names only: no file is opened and `..` is kept, so every caller that
//! opens a path must refuse one that leaves the repository.
#![forbid(unsafe_code)]

use std::collections::BTreeSet;
use serde_json::Value;
use vaibify_domain::pythonWhitespace::fbIsPythonWhitespace;
use vaibify_runtime::workflowPlanning::fsNormalizePosixPathText;
use crate::imageDeposit::fbIsBlank;

/// Read a text field, taking a missing or null one as empty.
pub(crate) fn fsReadText<'a>(jsonParent: &'a Value, sField: &str) -> Result<&'a str, String> {
    if !jsonParent.is_object() { return Err(format!("Expected an object that may hold {sField}")); }
    match &jsonParent[sField] {
        Value::Null => Ok(""),
        jsonValue => jsonValue.as_str().ok_or_else(|| format!("{sField} must be text")),
    }
}

/// Read a list of text, taking a missing or null one as empty.
pub(crate) fn flistReadTexts<'a>(jsonStep: &'a Value, sField: &str) -> Result<Vec<&'a str>, String> {
    if !jsonStep.is_object() { return Err("Expected a workflow step".into()); }
    match &jsonStep[sField] {
        Value::Null => Ok(Vec::new()),
        jsonValue => jsonValue.as_array().and_then(|listItems| listItems.iter().map(Value::as_str).collect())
            .ok_or_else(|| format!("{sField} must be a list of text")),
    }
}

/// Spell a path relative to the repository by dropping `/workspace/`, or the
/// leading slash of any other absolute path.
pub(crate) fn fsMakeRepoRelative(sPath: &str) -> String {
    if sPath.is_empty() { return String::new(); }
    let sNormal = fsNormalizePosixPathText(sPath);
    if sNormal == "/workspace" { return String::new(); }
    sNormal.strip_prefix("/workspace/").unwrap_or_else(|| sNormal.trim_start_matches('/')).to_string()
}

/// Resolve a path that a step wrote relative to its own folder.
pub(crate) fn fsResolveFromStep(sPath: &str, sDirectory: &str) -> String {
    if sPath.starts_with('/') || sDirectory.is_empty() { return fsMakeRepoRelative(sPath); }
    fsMakeRepoRelative(&format!("{sDirectory}{}{sPath}", if sDirectory.ends_with('/') { "" } else { "/" }))
}

/// Find the Python script a command runs, either after `python` and any flags or
/// as the command itself. A script named through a placeholder is left out.
fn foptionalsFindScript(sCommand: &str) -> Option<&str> {
    let mut iterWords = sCommand.split(|sCharacter| fbIsPythonWhitespace(u32::from(sCharacter))).filter(|sWord| !sWord.is_empty());
    let sFirst = iterWords.next()?;
    let sScript = if sFirst == "python" || sFirst == "python3" {
        iterWords.find(|sWord| sWord.ends_with(".py") || !sWord.starts_with('-'))?
    } else { sFirst };
    (sScript.ends_with(".py") && !sScript.contains('{')).then_some(sScript)
}

/// List the scripts a step's data and plot commands run.
pub(crate) fn flistResolveScriptRepoPaths(jsonStep: &Value) -> Result<Vec<String>, String> {
    let sDirectory = fsReadText(jsonStep, "sDirectory")?;
    let mut saCommands = flistReadTexts(jsonStep, "saDataCommands")?;
    saCommands.extend(flistReadTexts(jsonStep, "saPlotCommands")?);
    Ok(saCommands.into_iter().filter_map(foptionalsFindScript).map(|sScript| fsResolveFromStep(sScript, sDirectory)).collect())
}

/// List a step's plots and then its data files. A path with a placeholder is
/// filled from the workflow's own text fields and is relative to the repository,
/// not to the step; one that cannot be filled is left out. An absolute path is
/// returned as written, so that the manifest writer refuses it. Python fills
/// placeholders in file order, which is not kept here, so a path whose result
/// could depend on that order is an error, and so is a field name with a brace.
pub(crate) fn flistResolveOutputRepoPaths(jsonStep: &Value, jsonWorkflow: &Value) -> Result<Vec<String>, String> {
    let dictWorkflow = jsonWorkflow.as_object().ok_or("Expected a workflow")?;
    let sDirectory = fsReadText(jsonStep, "sDirectory")?;
    let mut saFiles = flistReadTexts(jsonStep, "saPlotFiles")?;
    saFiles.extend(flistReadTexts(jsonStep, "saOutputDataFiles")?);
    let mut saPaths = Vec::new();
    for sFile in saFiles.into_iter().filter(|sFile| !sFile.is_empty()) {
        if !sFile.contains('{') {
            saPaths.push(if sFile.starts_with('/') { sFile.to_string() } else { fsResolveFromStep(sFile, sDirectory) });
            continue;
        }
        let mut sFilled = sFile.to_string();
        for (sKey, jsonValue) in dictWorkflow {
            let Some(sValue) = jsonValue.as_str() else { continue; };
            if sKey.contains(['{', '}']) { return Err(format!("The name {sKey} cannot be used in a path")); }
            let sPlaceholder = format!("{{{sKey}}}");
            let iWritten = sFile.matches(&sPlaceholder).count();
            if sFilled.matches(&sPlaceholder).count() != iWritten { return Err(format!("Filling {sFile} changed how often {sPlaceholder} appears")); }
            if iWritten == 0 { continue; }
            sFilled = sFilled.replace(&sPlaceholder, sValue);
        }
        if dictWorkflow.iter().any(|(sKey, jsonValue)| jsonValue.is_string() && sFilled.contains(&format!("{{{sKey}}}"))) {
            return Err(format!("Filling {sFile} made another placeholder"));
        }
        if !sFilled.contains('{') { saPaths.push(fsMakeRepoRelative(&fsNormalizePosixPathText(&sFilled))); }
    }
    Ok(saPaths)
}

/// List the files holding the expected values of a step's tests. They are
/// already relative to the repository.
pub(crate) fn flistResolveStandardRepoPaths(jsonStep: &Value) -> Result<Vec<String>, String> {
    if !jsonStep.is_object() { return Err("Expected a workflow step".into()); }
    let jsonTests = &jsonStep["dictTests"];
    if jsonTests.is_null() { return Ok(Vec::new()); }
    if !jsonTests.is_object() { return Err("dictTests must be an object".into()); }
    let mut saPaths = Vec::new();
    for sKind in ["dictQualitative", "dictQuantitative", "dictIntegrity"] {
        if jsonTests[sKind].is_null() { continue; }
        let sPath = fsReadText(&jsonTests[sKind], "sStandardsPath")?;
        if !sPath.is_empty() { saPaths.push(fsMakeRepoRelative(sPath)); }
    }
    Ok(saPaths)
}

/// Name the declaration file of an AI declaration step.
pub(crate) fn foptionalsResolveDeclarationRepoPath(jsonStep: &Value) -> Result<Option<String>, String> {
    if fsReadText(jsonStep, "sStepKind")? != "ai-declaration" { return Ok(None); }
    let sPath = fsReadText(jsonStep, "sDeclarationFile")?.trim_matches(|sCharacter| fbIsPythonWhitespace(u32::from(sCharacter)));
    Ok((!sPath.is_empty()).then(|| fsMakeRepoRelative(sPath)))
}

/// List the input files a step declares. They are relative to the repository.
pub(crate) fn flistResolveInputRepoPaths(jsonStep: &Value) -> Result<Vec<String>, String> {
    Ok(flistReadTexts(jsonStep, "saInputDataFiles")?.into_iter().filter(|sFile| !sFile.is_empty() && !sFile.contains('{'))
        .map(|sFile| if sFile.starts_with('/') { sFile.to_string() } else { fsNormalizePosixPathText(sFile) }).collect())
}

/// Resolve a test file, which some steps record from the repository and others
/// from their own folder.
pub(crate) fn fsResolveTestRepoPath(sFile: &str, sDirectory: &str) -> String {
    let sVerbatim = fsMakeRepoRelative(sFile);
    let bNamesFolder = !sDirectory.is_empty() && (sVerbatim == sDirectory || sVerbatim.starts_with(&format!("{sDirectory}/")));
    if bNamesFolder { sVerbatim } else { fsResolveFromStep(sFile, sDirectory) }
}

/// List the test files a step names, in its records and then in its commands. A file
/// that both name is listed once.
pub(crate) fn flistResolveTestRepoPaths(jsonStep: &Value) -> Result<Vec<String>, String> {
    let sDirectory = fsReadText(jsonStep, "sDirectory")?;
    let mut saPaths = Vec::new();
    for sKind in ["dictQualitative", "dictQuantitative", "dictIntegrity"] {
        let jsonTest = &jsonStep["dictTests"][sKind];
        if jsonTest.is_null() { continue; }
        let sFile = fsReadText(jsonTest, "sFilePath")?;
        if !sFile.is_empty() && !sFile.contains('{') { saPaths.push(fsResolveTestRepoPath(sFile, sDirectory)); }
    }
    for sCommand in flistReadTexts(jsonStep, "saTestCommands")? {
        saPaths.extend(sCommand.split(|sCharacter| fbIsPythonWhitespace(u32::from(sCharacter)))
            .filter(|sWord| sWord.ends_with(".py") && !sWord.contains('{') && !sWord.starts_with('-')).map(|sWord| fsResolveFromStep(sWord, sDirectory)));
    }
    let mut setSeen = BTreeSet::new();
    saPaths.retain(|sPath| setSeen.insert(sPath.clone()));
    Ok(saPaths)
}

/// List every file a step declares, of any kind, in the order that reports use.
pub(crate) fn flistResolvePublishedRepoPaths(jsonStep: &Value, jsonWorkflow: &Value) -> Result<Vec<String>, String> {
    let mut saPaths = flistResolveOutputRepoPaths(jsonStep, jsonWorkflow)?;
    saPaths.sort();
    saPaths.extend(flistResolveInputRepoPaths(jsonStep)?);
    saPaths.extend(flistResolveScriptRepoPaths(jsonStep)?);
    saPaths.extend(flistResolveStandardRepoPaths(jsonStep)?);
    saPaths.extend(foptionalsResolveDeclarationRepoPath(jsonStep)?);
    saPaths.extend(flistResolveTestRepoPaths(jsonStep)?);
    saPaths.retain(|sPath| !sPath.is_empty());
    Ok(saPaths)
}

/// Collect every file the project declares, which is what its manifest pins.
/// Files that a reproduction writes are left out: they would grade themselves.
pub(crate) fn fsetCollectDeclaredRepoPaths(jsonWorkflow: &Value, listSteps: &[Value]) -> Result<BTreeSet<String>, String> {
    let bWithTests = jsonWorkflow.get("bArchiveTests").is_none_or(|jsonAnswer| !fbIsBlank(jsonAnswer));
    let mut setPaths = BTreeSet::new();
    for jsonStep in listSteps {
        setPaths.extend(flistResolveOutputRepoPaths(jsonStep, jsonWorkflow)?);
        setPaths.extend(flistResolveInputRepoPaths(jsonStep)?);
        setPaths.extend(flistResolveScriptRepoPaths(jsonStep)?);
        setPaths.extend(foptionalsResolveDeclarationRepoPath(jsonStep)?);
        if bWithTests {
            setPaths.extend(flistResolveStandardRepoPaths(jsonStep)?);
            setPaths.extend(flistResolveTestRepoPaths(jsonStep)?);
        }
    }
    setPaths.retain(|sPath| !sPath.is_empty() && sPath != "REPRODUCED.sha256" && !sPath.starts_with(".vaibify/reproducedManifests/") && !sPath.starts_with(".vaibify/reproductions/"));
    Ok(setPaths)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn fnCollectEveryKindOfDeclaredFile() {
        let mut jsonWorkflow = json!({"listSteps":[{"sDirectory":"S", "saOutputDataFiles":["o.csv"], "saInputDataFiles":["raw/in.csv", "REPRODUCED.sha256", ".vaibify/reproductions/r.json", ".vaibify/reproducedManifests/m", "{x}/a"],
            "saDataCommands":["python run.py"], "sStepKind":"ai-declaration", "sDeclarationFile":" AI.md ", "saTestCommands":["pytest t.py --x.py"],
            "dictTests":{"dictIntegrity":{"sFilePath":"S/tests/i.py", "sStandardsPath":"S/tests/s.json"}, "dictQualitative":null}}]});
        let fsCollect = |jsonProject: &Value| fsetCollectDeclaredRepoPaths(jsonProject, jsonProject["listSteps"].as_array().unwrap()).unwrap().into_iter().collect::<Vec<_>>().join(" ");
        assert_eq!(fsCollect(&jsonWorkflow), "AI.md S/o.csv S/run.py S/t.py S/tests/i.py S/tests/s.json raw/in.csv");
        jsonWorkflow["bArchiveTests"] = json!(false);
        assert_eq!(fsCollect(&jsonWorkflow), "AI.md S/o.csv S/run.py raw/in.csv");
    }

    #[test]
    fn fnRefuseAPlaceholderNameThatHoldsABrace() {
        for sKey in ["x{sB", "x}y"] {
            assert!(flistResolveOutputRepoPaths(&json!({"saPlotFiles":["{sB}"]}), &json!({"sB":"v", sKey:"Plot/a.csv"})).is_err(), "{sKey}");
        }
        assert_eq!(flistResolveOutputRepoPaths(&json!({"saPlotFiles":["a.csv"]}), &json!({"x{sB":"v"})).unwrap(), ["a.csv"]);
    }

    #[test]
    fn fnFindTheScriptEachCommandRuns() {
        for (sCommand, sExpected) in [
            ("python run.py a.py", "S/run.py"), ("python3 -u -W x.py run.py", "S/x.py"), ("run.py --fast", "S/run.py"), ("python /workspace/R/run.py", "R/run.py"),
            ("python ../run.py", "run.py"), ("python ../../run.py", "../run.py"), ("python\u{1c}run.py", "S/run.py"), ("python -m module run.py", ""),
            ("python {sDir}/run.py", ""), ("bash run.py", ""), ("python", ""), ("", ""),
        ] {
            let saExpected: Vec<&str> = if sExpected.is_empty() { Vec::new() } else { vec![sExpected] };
            assert_eq!(flistResolveScriptRepoPaths(&json!({"sDirectory":"S", "saPlotCommands":[sCommand]})).unwrap(), saExpected, "{sCommand}");
        }
        assert_eq!(flistResolveScriptRepoPaths(&json!({"saPlotCommands":["b.py"], "saDataCommands":["a.py"]})).unwrap(), ["a.py", "b.py"]);
    }

    #[test]
    fn fnSpellOutputsAsTheManifestDoes() {
        let jsonWorkflow = json!({"sPlotDirectory":"Plot", "sFigureType":"png", "sNested":"{sFigureType}", "iCount":3});
        for (sFile, sExpected) in [
            ("a.csv", "S/a.csv"), ("./b//a.csv", "S/b/a.csv"), ("../a.csv", "a.csv"), ("/workspace/S/a.csv", "/workspace/S/a.csv"), ("", ""),
            ("{sPlotDirectory}/fig.{sFigureType}", "Plot/fig.png"), ("/workspace/{sPlotDirectory}/a", "Plot/a"), ("/{sPlotDirectory}/a", "Plot/a"),
            ("{sMissing}/a", ""), ("{iCount}/a", ""),
        ] {
            let saExpected: Vec<&str> = if sExpected.is_empty() { Vec::new() } else { vec![sExpected] };
            assert_eq!(flistResolveOutputRepoPaths(&json!({"sDirectory":"S", "saPlotFiles":[sFile]}), &jsonWorkflow).unwrap(), saExpected, "{sFile}");
        }
        assert_eq!(flistResolveOutputRepoPaths(&json!({"saOutputDataFiles":["d"], "saPlotFiles":["p"]}), &jsonWorkflow).unwrap(), ["p", "d"]);
        assert!(flistResolveOutputRepoPaths(&json!({"saPlotFiles":["{sOpen}"]}), &json!({"sOpen":"{sMissing}"})).unwrap().is_empty());
        assert_eq!(flistResolveOutputRepoPaths(&json!({"sDirectory":"/", "saPlotFiles":["workspace/a"]}), &jsonWorkflow).unwrap(), ["a"]);
    }

    #[test]
    fn fnRefuseAPathThatDependsOnFillingOrder() {
        for (sFile, jsonWorkflow) in [
            ("{sNested}", json!({"sNested":"{sType}", "sType":"png"})), ("{s{sB}}", json!({"sA":"Plot/a.pdf", "sB":"A"})),
            ("{s{sA}}", json!({"sA":"B", "sB":"Plot/a.pdf"})), ("{{sA}}{sB}", json!({"sA":"sB", "sB":"sB"})),
        ] {
            assert!(flistResolveOutputRepoPaths(&json!({"saPlotFiles":[sFile]}), &jsonWorkflow).is_err(), "{sFile}");
        }
    }

    #[test]
    fn fnListStandardsAndTheDeclaration() {
        let jsonStep = json!({"sDirectory":"S", "dictTests":{"dictIntegrity":{"sStandardsPath":"S/tests/i.json"}, "dictQualitative":{"sStandardsPath":"/workspace/S/q.json"}, "dictQuantitative":null}});
        assert_eq!(flistResolveStandardRepoPaths(&jsonStep).unwrap(), ["S/q.json", "S/tests/i.json"]);
        for (jsonDeclaration, optionalsExpected) in [
            (json!({"sStepKind":"ai-declaration", "sDeclarationFile":" /workspace/ai.md\u{1c}"}), Some("ai.md")), (json!({"sStepKind":"data", "sDeclarationFile":"ai.md"}), None),
            (json!({"sStepKind":"ai-declaration", "sDeclarationFile":" "}), None), (json!({"sStepKind":"ai-declaration"}), None),
        ] {
            assert_eq!(foptionalsResolveDeclarationRepoPath(&jsonDeclaration).unwrap().as_deref(), optionalsExpected);
        }
    }

    #[test]
    fn fnListOutputsInOrderBeforeOtherFiles() {
        let jsonStep = json!({"sDirectory":"S", "saPlotFiles":["z.pdf", "b.pdf"], "saOutputDataFiles":["c.csv"], "saInputDataFiles":["a.csv"]});
        assert_eq!(flistResolvePublishedRepoPaths(&jsonStep, &json!({})).unwrap()[..4], ["S/b.pdf", "S/c.csv", "S/z.pdf", "a.csv"]);
        let jsonStep = json!({"sDirectory":"S", "dictTests":{"dictIntegrity":{"sFilePath":"S/tests/i.py"}}, "saTestCommands":["python -m pytest tests/i.py", "pytest tests/u.py"]});
        assert_eq!(flistResolvePublishedRepoPaths(&jsonStep, &json!({})).unwrap(), ["S/tests/i.py", "S/tests/u.py"]);
    }

    #[test]
    fn fnRefuseAStepWhosePathsCannotBeRead() {
        for jsonWrong in [json!([]), json!({"sDirectory":3}), json!({"saDataCommands":"a.py"}), json!({"saPlotCommands":[3]})] {
            assert!(flistResolveScriptRepoPaths(&jsonWrong).is_err(), "{jsonWrong}");
        }
        for jsonWrong in [json!(null), json!({"sDirectory":3}), json!({"saPlotFiles":[3]}), json!({"saOutputDataFiles":{}})] {
            assert!(flistResolveOutputRepoPaths(&jsonWrong, &json!({})).is_err(), "{jsonWrong}");
        }
        for jsonWrong in [json!(null), json!({"dictTests":[]}), json!({"dictTests":{"dictIntegrity":3}}), json!({"dictTests":{"dictIntegrity":{"sStandardsPath":3}}})] {
            assert!(flistResolveStandardRepoPaths(&jsonWrong).is_err(), "{jsonWrong}");
        }
        assert!(foptionalsResolveDeclarationRepoPath(&json!({"sStepKind":"ai-declaration", "sDeclarationFile":3})).is_err());
        assert!(flistResolveOutputRepoPaths(&json!({}), &json!([])).is_err());
    }
}
