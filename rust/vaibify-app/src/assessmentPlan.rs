//! The plan inside `reproduce.sh`'s checker: which files a rerun makes again,
//! which it must leave alone, and what each step's commands and tests are called.
//! It is only a description: nothing here opens, changes or deletes a file.
#![forbid(unsafe_code)]

use std::collections::BTreeSet;
use serde_json::{json, Value};
use vaibify_domain::stepLabels::flistCreateStepLabels;
use vaibify_runtime::workflowPlanning::{flistCreateTestCommandGroups, flistResolveStepScratchDirs, fsNormalizePosixPathText};
use crate::imageDeposit::{fbIsBlank, fsTrim};
use crate::reproduceSteps::{fbNeedsAPerson, fjsonBuildPathVariables, fjsonFillBlankFields, fsNameTestSection, S_REPOSITORY};
use crate::stepRepoPaths::{flistReadTexts, flistResolveOutputRepoPaths, foptionalsResolveDeclarationRepoPath, fsMakeRepoRelative, fsReadText, fsResolveTestRepoPath, fsetCollectDeclaredRepoPaths};

/// The files that describe the project's environment. A rerun never makes them.
pub(crate) const LIST_ENVELOPE: [&str; 9] = ["MANIFEST.sha256", "requirements.lock", "reproduce.sh", ".vaibify/environment.json", "Dockerfile",
    "requirements.txt", "environment.yml", "pyproject.toml", ".vaibify/rerunAssessment.py"];

/// Collect what these steps write, with the declaration a person wrote.
fn fsetCollectOutputs(listSteps: &[&Value], jsonWorkflow: &Value) -> Result<BTreeSet<String>, String> {
    let mut setPaths = BTreeSet::new();
    for jsonStep in listSteps {
        setPaths.extend(flistResolveOutputRepoPaths(jsonStep, jsonWorkflow)?);
        setPaths.extend(foptionalsResolveDeclarationRepoPath(jsonStep)?);
    }
    let _ = setPaths.remove("");
    Ok(setPaths)
}

fn fsJoinNames<'a>(iterNames: impl Iterator<Item = &'a String>) -> String { iterNames.map(String::as_str).collect::<Vec<_>>().join(", ") }

/// Spell an absolute path relative to where the reader sees the project.
fn fsMakeRelativeToMount(sPath: &str) -> String {
    let sNormal = fsNormalizePosixPathText(sPath);
    let sNormal = sNormal.trim_start_matches('/');
    let sMount = S_REPOSITORY.trim_start_matches('/');
    if sNormal == sMount { return ".".into(); }
    if let Some(sInside) = sNormal.strip_prefix(&format!("{sMount}/")) { return sInside.into(); }
    if sNormal.is_empty() { "..".into() } else { format!("../{sNormal}") }
}

/// List what the rerun deletes first, what it must keep, and the working folders
/// it empties. A file that is both made again and given is an error, and so is an
/// output outside the repository: deleting either could destroy a person's file.
fn fjsonBuildClearingJob(jsonWorkflow: &Value, listSteps: &[Value], listExecuted: &[&Value], listGiven: &[&Value]) -> Result<Value, String> {
    let setProduced = fsetCollectOutputs(listExecuted, jsonWorkflow)?;
    let mut setKept = fsetCollectOutputs(listGiven, jsonWorkflow)?;
    setKept.extend(LIST_ENVELOPE.map(String::from));
    if !setProduced.is_disjoint(&setKept) {
        return Err(format!("the rerun cannot be graded: {} is declared as an output of a step the rerun executes AND is a file the rerun carries or pins as given (an interactive step's output, or an environment file). Keeping it would count a given file as regenerated; deleting it would destroy a given file. Remove the duplicate declaration.",
            fsJoinNames(setProduced.intersection(&setKept))));
    }
    let setOutside: BTreeSet<String> = setProduced.iter().filter(|sPath| sPath.starts_with('/') || fsNormalizePosixPathText(sPath).split('/').next() == Some("..")).cloned().collect();
    if !setOutside.is_empty() {
        return Err(format!("the rerun cannot be prepared: declared output(s) {} lie outside the repository.", fsJoinNames(setOutside.iter())));
    }
    setKept.extend(fsetCollectDeclaredRepoPaths(jsonWorkflow, listSteps)?.difference(&setProduced).cloned());
    let jsonVariables = fjsonBuildPathVariables(jsonWorkflow)?;
    let mut saScratch = Vec::new();
    for jsonStep in listExecuted {
        for sFolder in flistResolveStepScratchDirs(jsonStep, &jsonVariables)? {
            if !sFolder.starts_with('/') { return Err(format!("the working folder {sFolder} cannot be placed in the project: its step names no folder")); }
            let sRelative = fsMakeRelativeToMount(&sFolder);
            if !saScratch.contains(&sRelative) { saScratch.push(sRelative); }
        }
    }
    Ok(json!({"listProduced":setProduced, "listProtected":setKept, "listScratch":saScratch}))
}

/// Name each command that is not empty, in order.
fn flistNameCommands(sLabel: &str, sSection: &str, saCommands: &[&str]) -> Vec<String> {
    let iCommands = saCommands.iter().filter(|sCommand| !fsTrim(sCommand).is_empty()).count();
    (1..=iCommands).map(|iCommand| format!("{sLabel}.{sSection}.{iCommand}")).collect()
}

/// Tell an image from a drawing or a data file by the end of its name.
pub(crate) fn fsClassifyOutput(sPath: &str) -> &'static str {
    let sName = sPath.rsplit('/').next().unwrap_or_default().trim_start_matches('.');
    match sName.rsplit_once('.').map(|(_, sEnding)| sEnding.to_lowercase()).as_deref() {
        Some("png" | "jpg" | "jpeg" | "tif" | "tiff") => "raster",
        Some("pdf" | "eps" | "svg") => "vector",
        _ => "data",
    }
}

/// Find the expected values that a generated test reads, beside the test itself.
/// A test with another name is the researcher's own and has none.
fn foptionalsPairStandards(sTest: &str, sCategory: &str) -> Option<String> {
    let (sFolder, sName) = sTest.rsplit_once('/').map_or(("", sTest), |(sFront, sLast)| (sFront, sLast));
    let sSuffix = sName.strip_prefix("test_")?.strip_prefix(sCategory)?.strip_suffix(".py")?;
    if !sSuffix.is_empty() && !sSuffix.starts_with('_') { return None; }
    Some(format!("{sFolder}{}{sCategory}_standards{sSuffix}.json", if sFolder.is_empty() { "" } else { "/" }))
}

fn flistPlanStandards(jsonStep: &Value) -> Result<Vec<Value>, String> {
    let sDirectory = fsReadText(jsonStep, "sDirectory")?;
    let mut listStandards = Vec::new();
    for (sCategory, sField) in [("integrity", "dictIntegrity"), ("qualitative", "dictQualitative"), ("quantitative", "dictQuantitative")] {
        let jsonTest = &jsonStep["dictTests"][sField];
        if jsonTest.is_null() { continue; }
        let sFile = fsReadText(jsonTest, "sFilePath")?;
        if sFile.is_empty() || sFile.contains('{') { continue; }
        let sTest = fsResolveTestRepoPath(sFile, sDirectory);
        if let Some(sStandards) = foptionalsPairStandards(&sTest, sCategory) {
            listStandards.push(json!({"sCategory":sCategory, "sStandardsPath":sStandards, "sTestPath":sTest}));
        }
    }
    Ok(listStandards)
}

/// Describe one step: the name of each command, its outputs, and its tests.
fn fjsonPlanStep(jsonStep: &Value, sLabel: &str, jsonWorkflow: &Value) -> Result<Value, String> {
    let mut listOutputs = Vec::new();
    for (sSection, sField) in [("data", "saOutputDataFiles"), ("plot", "saPlotFiles")] {
        let jsonSection = json!({"sDirectory":jsonStep["sDirectory"], sField:jsonStep[sField]});
        for sPath in flistResolveOutputRepoPaths(&jsonSection, jsonWorkflow)? {
            listOutputs.push(json!({"sKind":fsClassifyOutput(&sPath), "sPath":sPath, "sSection":sSection}));
        }
    }
    let mut jsonGroups = json!({});
    for (sGroup, saCommands) in flistCreateTestCommandGroups(jsonStep)? {
        let sSection = fsNameTestSection(&sGroup);
        jsonGroups[sSection] = json!(flistNameCommands(sLabel, sSection, &saCommands.iter().map(String::as_str).collect::<Vec<_>>()));
    }
    Ok(json!({"sStepLabel":sLabel, "sStepDirectory":fsMakeRepoRelative(fsReadText(jsonStep, "sDirectory")?),
        "listDataInvocations":flistNameCommands(sLabel, "data", &flistReadTexts(jsonStep, "saDataCommands")?),
        "listPlotInvocations":flistNameCommands(sLabel, "plot", &flistReadTexts(jsonStep, "saPlotCommands")?),
        "dictTestGroups":jsonGroups, "listOutputs":listOutputs, "listStandardSets":flistPlanStandards(jsonStep)?}))
}

/// Build the plan. A step or field of the wrong shape is an error, also where
/// Python skips it: the caller must then treat the script as not verifiable.
pub(crate) fn fjsonBuildAssessmentPlan(jsonWorkflow: &Value) -> Result<Value, String> {
    let jsonWorkflow = &fjsonFillBlankFields(jsonWorkflow)?;
    let listSteps = jsonWorkflow["listSteps"].as_array().ok_or("listSteps must be a list")?;
    if listSteps.iter().any(|jsonStep| !jsonStep.is_object()) { return Err("Expected a workflow step".into()); }
    let listInteractive = listSteps.iter().map(fbNeedsAPerson).collect::<Vec<_>>();
    let saLabels = flistCreateStepLabels(&listInteractive);
    let (listGiven, listAutomatic): (Vec<&Value>, Vec<&Value>) = listSteps.iter().partition(|jsonStep| fbNeedsAPerson(jsonStep));
    let fbIsEnabled = |jsonStep: &Value| jsonStep.get("bRunEnabled").is_none_or(|jsonEnabled| !fbIsBlank(jsonEnabled));
    let listExecuted: Vec<&Value> = listAutomatic.iter().copied().filter(|jsonStep| fbIsEnabled(jsonStep)).collect();
    let jsonClearing = fjsonBuildClearingJob(jsonWorkflow, listSteps, &listExecuted, &listGiven)?;
    let setCarried = &fsetCollectOutputs(&listGiven, jsonWorkflow)? - &fsetCollectOutputs(&listAutomatic, jsonWorkflow)?;
    let mut listPlans = Vec::new();
    for ((jsonStep, sLabel), bNeedsAPerson) in listSteps.iter().zip(&saLabels).zip(&listInteractive) {
        if !bNeedsAPerson && fbIsEnabled(jsonStep) { listPlans.push(fjsonPlanStep(jsonStep, sLabel, jsonWorkflow)?); }
    }
    Ok(json!({"iPlanSchemaVersion":1, "sComparisonPolicy":"comparison-v1", "dictClearingJob":jsonClearing, "listCarriedPaths":setCarried, "listSteps":listPlans}))
}

/// Write the line of the checker that holds the plan, with the bytes Python
/// writes: sorted names, one space of indent, only ASCII, inside a quoted string.
pub(crate) fn fsRenderPlanLine(jsonPlan: &Value) -> Result<String, String> {
    let mut baJson = Vec::new();
    let mut recordWriter = serde_json::Serializer::with_formatter(&mut baJson, serde_json::ser::PrettyFormatter::with_indent(b" "));
    serde::Serialize::serialize(jsonPlan, &mut recordWriter).map_err(|error| error.to_string())?;
    let sJson = String::from_utf8(baJson).map_err(|error| error.to_string())?;
    let mut sQuoted = String::new();
    for sCharacter in sJson.chars() {
        match sCharacter {
            '\\' => sQuoted.push_str("\\\\"),
            '\'' => sQuoted.push_str("\\'"),
            '\n' => sQuoted.push_str("\\n"),
            ' '..='~' => sQuoted.push(sCharacter),
            _ => for iUnit in sCharacter.encode_utf16(&mut [0; 2]) { sQuoted.push_str(&format!("\\\\u{iUnit:04x}")); },
        }
    }
    Ok(format!("DICT_ASSESSMENT_PLAN = json.loads('{sQuoted}')"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnDescribeEveryPartOfAPlan() {
        let jsonWorkflow = json!({"sPlotDirectory":"Plot", "listSteps":[
            {"sName":"Ask", "sDirectory":"ask", "bInteractive":true, "saOutputDataFiles":["given.csv"], "saDataCommands":["ask"]},
            {"sName":"Fit", "sDirectory":"/workspace/fit", "saDataCommands":["python run.py", " "], "saPlotCommands":["draw"], "saInputDataFiles":["./raw//in.csv"], "saScratchDirs":["tmp", "./tmp", "../up"],
             "saOutputDataFiles":["o.csv", "a.PNG"], "saPlotFiles":["{sPlotDirectory}/p.pdf"], "saTestCommands":["pytest tests/test_own.py -k.py"],
             "dictTests":{"dictIntegrity":{"saCommands":["pytest i"], "sFilePath":"tests/test_integrity_fit.py", "sStandardsPath":"fit/tests/integrity_standards_fit.json"}, "dictQualitative":{"sFilePath":"tests/test_mine.py"}}},
            {"sName":"Off", "sDirectory":"off", "bRunEnabled":false, "saOutputDataFiles":["old.csv"]}]});
        assert_eq!(fjsonBuildAssessmentPlan(&jsonWorkflow).unwrap(), json!({"iPlanSchemaVersion":1, "sComparisonPolicy":"comparison-v1", "listCarriedPaths":["ask/given.csv"],
            "dictClearingJob":{"listProduced":["Plot/p.pdf", "fit/a.PNG", "fit/o.csv"], "listScratch":["../workspace/fit/tmp"],
                "listProtected":[".vaibify/environment.json", ".vaibify/rerunAssessment.py", "Dockerfile", "MANIFEST.sha256", "ask/given.csv", "environment.yml", "fit/run.py", "fit/tests/integrity_standards_fit.json",
                    "fit/tests/test_integrity_fit.py", "fit/tests/test_mine.py", "fit/tests/test_own.py", "off/old.csv", "pyproject.toml", "raw/in.csv", "reproduce.sh", "requirements.lock", "requirements.txt"]},
            "listSteps":[{"sStepLabel":"A01", "sStepDirectory":"fit", "listDataInvocations":["A01.data.1"], "listPlotInvocations":["A01.plot.1"], "dictTestGroups":{"integrity":["A01.integrity.1"], "legacy":["A01.legacy.1"]},
                "listOutputs":[{"sKind":"data", "sPath":"fit/o.csv", "sSection":"data"}, {"sKind":"raster", "sPath":"fit/a.PNG", "sSection":"data"}, {"sKind":"vector", "sPath":"Plot/p.pdf", "sSection":"plot"}],
                "listStandardSets":[{"sCategory":"integrity", "sStandardsPath":"fit/tests/integrity_standards_fit.json", "sTestPath":"fit/tests/test_integrity_fit.py"}]}]}));
    }

    #[test]
    fn fnRefuseAPlanThatCouldDestroyAFile() {
        assert!(fjsonBuildAssessmentPlan(&json!({"listSteps":[{"saScratchDirs":["."]}]})).unwrap_err().ends_with("its step names no folder"));
        let fsRefuse = |sGiven: &str, sMade: &str| fjsonBuildAssessmentPlan(&json!({"listSteps":[{"bInteractive":true, "saOutputDataFiles":[sGiven]}, {"saOutputDataFiles":[sMade]}]})).unwrap_err();
        for (sGiven, sMade) in [("a.csv", "./a.csv"), ("a.csv", "Dockerfile")] {
            assert!(fsRefuse(sGiven, sMade).starts_with(&format!("the rerun cannot be graded: {} is declared", sMade.trim_start_matches("./"))));
        }
        for sMade in ["/etc/a", "../a", "x/../../a"] {
            assert!(fsRefuse("a.csv", sMade).ends_with(" lie outside the repository."), "{sMade}");
        }
        for jsonWrong in [json!({}), json!({"listSteps":[3]}), json!({"listSteps":[{"saDataCommands":"run"}]}), json!({"listSteps":[{"dictTests":[]}]})] {
            assert!(fjsonBuildAssessmentPlan(&jsonWrong).is_err(), "{jsonWrong}");
        }
    }

    #[test]
    fn fnWriteThePlanAsPythonDoes() {
        assert_eq!(fsRenderPlanLine(&json!({"b":[], "a":["it's \"\\ \u{e9}\u{7f}\u{1f600}\n\u{1}"]})).unwrap(),
            "DICT_ASSESSMENT_PLAN = json.loads('{\\n \"a\": [\\n  \"it\\'s \\\\\"\\\\\\\\ \\\\u00e9\\\\u007f\\\\ud83d\\\\ude00\\\\n\\\\u0001\"\\n ],\\n \"b\": []\\n}')");
    }

    #[test]
    fn fnReadFileNamesAsPythonDoes() {
        for (sPath, sExpected) in [("a/b.TIFF", "raster"), (".png", "data"), ("a/..svg", "data"), ("a.b/c", "data"), ("x.eps", "vector"), ("png", "data"), ("a.png.csv", "data")] {
            assert_eq!(fsClassifyOutput(sPath), sExpected, "{sPath}");
        }
        for (sTest, optionalsExpected) in [("t/test_integrity.py", Some("t/integrity_standards.json")), ("test_integrity_a.py", Some("integrity_standards_a.json")), ("t/test_integrityA.py", None), ("t/test_other.py", None), ("t/test_integrity_a.txt", None)] {
            assert_eq!(foptionalsPairStandards(sTest, "integrity").as_deref(), optionalsExpected, "{sTest}");
        }
    }
}
