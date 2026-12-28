//! The part of `reproduce.sh` that runs the project's steps. It is only text:
//! nothing here runs a command or opens a file.
#![forbid(unsafe_code)]

use std::collections::BTreeSet;
use serde_json::{json, Value};
use vaibify_domain::pythonWhitespace::fbIsPythonWhitespace;
use vaibify_domain::stepLabels::flistCreateStepLabels;
use vaibify_runtime::workflowPlanning::{fjsonCreateStepOutputVariables, flistCreateTestCommandGroups, fsResolveWorkflowVariables};
use crate::imageDeposit::{fbIsBlank, fsTrim};
use crate::reproduceScriptCheck::flistFindUnresolvedNames;

/// Where the reader's container sees the project. The script mounts it there.
pub(crate) const S_REPOSITORY: &str = "/work";

pub(crate) fn fsQuoteForShell(sText: &str) -> String { format!("'{}'", sText.replace('\'', "'\\''")) }

/// Report whether a step needs a person. Text is read as the word it spells.
pub(crate) fn fbNeedsAPerson(jsonStep: &Value) -> bool {
    match &jsonStep["bInteractive"] {
        Value::String(sFlag) => !["", "false", "0", "no", "off", "none", "null"].contains(&fsTrim(sFlag).to_lowercase().as_str()),
        jsonFlag => !fbIsBlank(jsonFlag),
    }
}

/// Make a step's name safe to print in a comment: one line, never a command.
fn fsCleanComment(sName: &str) -> String {
    let saWords: Vec<&str> = sName.split(|sCharacter| matches!(u32::from(sCharacter), 0..=31 | 127) || fbIsPythonWhitespace(u32::from(sCharacter)))
        .filter(|sWord| !sWord.is_empty()).collect();
    if saWords.is_empty() { "?".into() } else { saWords.join(" ") }
}

/// Read an optional text field. A value of another type is an error.
fn fsReadField<'a>(jsonParent: &'a Value, sField: &str, sMissing: &'a str) -> Result<&'a str, String> {
    match jsonParent.get(sField) {
        None => Ok(sMissing),
        Some(jsonField) => jsonField.as_str().ok_or_else(|| format!("{sField} must be text")),
    }
}

/// Read a step's name as Python prints it: anything but text by its value.
fn fsReadStepName(jsonStep: &Value) -> Result<String, String> {
    match jsonStep.get("sName") {
        None => Ok("?".into()),
        Some(Value::String(sName)) => Ok(sName.clone()),
        Some(Value::Null) => Ok("None".into()),
        Some(Value::Bool(bName)) => Ok(if *bName { "True" } else { "False" }.into()),
        Some(jsonName) if jsonName.is_i64() || jsonName.is_u64() => Ok(jsonName.to_string()),
        Some(_) => Err("sName must be text".into()),
    }
}

/// Stands for a null command: blank, so it writes nothing, yet unlike empty text.
/// Python keeps a null command apart from an empty one when it groups tests.
const S_NULL_COMMAND: &str = "\u{2028}";

/// Write out what Python reads as nothing: a null folder is no folder, and a
/// null test command or command list writes nothing. Two cases are errors: a null
/// folder in a step that names files, where Python fails, and a command that is
/// the very text that stands for null here.
pub(crate) fn fjsonFillBlankFields(jsonWorkflow: &Value) -> Result<Value, String> {
    let mut jsonFilled = jsonWorkflow.clone();
    for jsonStep in jsonFilled.get_mut("listSteps").and_then(Value::as_array_mut).into_iter().flatten() {
        if jsonStep.get("sDirectory").is_some_and(Value::is_null) {
            if ["saOutputDataFiles", "saPlotFiles", "saScratchDirs"].iter().any(|sField| !fbIsBlank(&jsonStep[*sField])) {
                return Err("a step that names files has a null folder".into());
            }
            jsonStep["sDirectory"] = json!("");
        }
        for sGroup in ["dictIntegrity", "dictQualitative", "dictQuantitative", ""] {
            let optionaljsonCommands = if sGroup.is_empty() { jsonStep.get_mut("saTestCommands") } else {
                jsonStep.get_mut("dictTests").and_then(|jsonTests| jsonTests.get_mut(sGroup)).and_then(|jsonTest| jsonTest.get_mut("saCommands"))
            };
            let Some(jsonCommands) = optionaljsonCommands else { continue; };
            if fbIsBlank(jsonCommands) && !sGroup.is_empty() { *jsonCommands = json!([]); }
            for jsonCommand in jsonCommands.as_array_mut().into_iter().flatten() {
                if jsonCommand == S_NULL_COMMAND { return Err("a test command is a lone line separator".into()); }
                if jsonCommand.is_null() { *jsonCommand = json!(S_NULL_COMMAND); }
            }
        }
    }
    Ok(jsonFilled)
}

/// Build the names that any path may use, with every path as the reader sees it.
pub(crate) fn fjsonBuildPathVariables(jsonWorkflow: &Value) -> Result<Value, String> {
    let sPlots = fsReadField(jsonWorkflow, "sPlotDirectory", "Plot")?;
    let sPlots = if sPlots.starts_with('/') { sPlots.to_string() } else { format!("{S_REPOSITORY}/{sPlots}") };
    let sCores = match jsonWorkflow.get("iNumberOfCores") {
        None => "-1".to_string(),
        Some(Value::Null) => "None".to_string(),
        Some(jsonCores) if jsonCores.is_i64() || jsonCores.is_u64() => jsonCores.to_string(),
        Some(_) => return Err("iNumberOfCores must be a whole number".into()),
    };
    Ok(json!({"sPlotDirectory":sPlots, "sRepoRoot":S_REPOSITORY, "iNumberOfCores":sCores,
        "sFigureType":fsReadField(jsonWorkflow, "sFigureType", "pdf")?.to_lowercase()}))
}

/// Build the names that commands may use: those, and every step's outputs.
fn fjsonBuildVariables(jsonWorkflow: &Value) -> Result<Value, String> {
    let mut jsonVariables = fjsonBuildPathVariables(jsonWorkflow)?;
    let jsonOutputs = fjsonCreateStepOutputVariables(jsonWorkflow, &jsonVariables)?;
    for (sName, jsonPath) in jsonOutputs.as_object().into_iter().flatten() { jsonVariables[sName.as_str()] = jsonPath.clone(); }
    Ok(jsonVariables)
}

/// Fill in the names in each command, leaving out empty commands. One that is
/// empty only once filled in is an error: Python then drops the last command of that part.
fn flistResolveCommands(listCommands: &[Value], jsonVariables: &Value) -> Result<Vec<String>, String> {
    let mut saResolved = Vec::new();
    for jsonCommand in listCommands.iter().filter(|jsonCommand| !jsonCommand.is_null()) {
        let sCommand = fsTrim(jsonCommand.as_str().ok_or("a command must be text")?);
        if sCommand.is_empty() { continue; }
        let sResolved = fsResolveWorkflowVariables(sCommand, jsonVariables)?;
        if fsTrim(&sResolved).is_empty() { return Err(format!("the command {sCommand} is empty once its names are filled in")); }
        saResolved.push(sResolved);
    }
    Ok(saResolved)
}

/// Write the lines that run each command and record how it ended. Every command
/// gets a fresh shell with bash's usual options, as in the original run. The
/// closing parenthesis has its own line, so a comment cannot swallow it.
fn flistRenderSection(sLabel: &str, sSection: &str, saCommands: &[String], sDirectory: &str, sGuard: &str) -> Vec<String> {
    let mut saLines = Vec::new();
    let sEnter = if sDirectory.is_empty() { String::new() } else { format!("cd {} && ", fsQuoteForShell(sDirectory)) };
    for (iCommand, sCommand) in saCommands.iter().enumerate() {
        let sName = format!("{sLabel}.{sSection}.{}", iCommand + 1);
        let sReport = if ["data", "plot"].contains(&sSection) { String::new() } else {
            format!("export PYTEST_ADDOPTS=\"--junitxml=$sVaibifyEvidence/{sName}.xml\" && ")
        };
        saLines.extend([
            format!("if [ \"${sGuard}\" = 1 ]; then"),
            format!("    if ( {sEnter}{sReport}set +e +u +o pipefail && {sCommand}"),
            "    ); then".into(), "        iVaibifyStatus=0".into(), "    else".into(), "        iVaibifyStatus=$?".into(), "    fi".into(),
            format!("    fnVaibifyRecord {} \"$iVaibifyStatus\" || {sGuard}=0", fsQuoteForShell(&sName)),
            "fi".into(),
        ]);
    }
    saLines
}

/// Name the part of a step that one group of its tests belongs to.
pub(crate) fn fsNameTestSection(sGroup: &str) -> &'static str {
    match sGroup { "dictIntegrity" => "integrity", "dictQualitative" => "qualitative", "dictQuantitative" => "quantitative", _ => "legacy" }
}

/// Write one step: its data commands, its plots if those worked, then each group
/// of tests if both worked. A step with no commands writes nothing.
fn flistRenderStep(jsonStep: &Value, sLabel: &str, jsonVariables: &Value) -> Result<Vec<String>, String> {
    let mut listSections = Vec::new();
    for (sSection, sField) in [("data", "saDataCommands"), ("plot", "saPlotCommands")] {
        let listCommands = match &jsonStep[sField] {
            Value::Array(listCommands) => listCommands.as_slice(),
            jsonOther if fbIsBlank(jsonOther) => &[],
            _ => return Err(format!("{sField} must be a list")),
        };
        listSections.push((sSection, flistResolveCommands(listCommands, jsonVariables)?));
    }
    for (sGroup, saCommands) in flistCreateTestCommandGroups(jsonStep)? {
        let sSection = fsNameTestSection(&sGroup);
        let listCommands: Vec<Value> = saCommands.into_iter().map(Value::String).collect();
        listSections.push((sSection, flistResolveCommands(&listCommands, jsonVariables)?));
    }
    if listSections.iter().all(|(_, saCommands)| saCommands.is_empty()) { return Ok(Vec::new()); }
    let sDirectory = fsResolveWorkflowVariables(fsTrim(fsReadField(jsonStep, "sDirectory", "")?), jsonVariables)?;
    let sDirectory = if sDirectory == "." { "" } else { sDirectory.as_str() };
    let sPlots = jsonVariables["sPlotDirectory"].as_str().unwrap_or_default();
    let mut saLines = vec![format!("# Step: {}", fsCleanComment(&fsReadStepName(jsonStep)?)), format!("mkdir -p {}", fsQuoteForShell(sPlots)), "bVaibifyStep=1".into()];
    for (sSection, saCommands) in &listSections[..2] { saLines.extend(flistRenderSection(sLabel, sSection, saCommands, sDirectory, "bVaibifyStep")); }
    listSections.drain(..2);
    listSections.retain(|(_, saCommands)| !saCommands.is_empty());
    if listSections.is_empty() { return Ok(saLines); }
    saLines.push("if [ \"$bVaibifyStep\" = 1 ]; then".into());
    for (sSection, saCommands) in &listSections {
        saLines.push("    bVaibifyGroup=1".into());
        saLines.extend(flistRenderSection(sLabel, sSection, saCommands, sDirectory, "bVaibifyGroup").iter().map(|sLine| format!("    {sLine}")));
    }
    saLines.push("fi".into());
    Ok(saLines)
}

/// Write the commands of every step that can run without a person, in order.
/// A name that no step's output provides is an error: such a script cannot run.
/// So is a field of the wrong type, where Python fails or skips the entry, and a
/// step that is not an object, which Python skips. An error never means that the
/// script on disk is current: the caller must not count it as a pass.
pub(crate) fn flistRenderStepCommands(jsonWorkflow: &Value) -> Result<Vec<String>, String> {
    let jsonWorkflow = &fjsonFillBlankFields(jsonWorkflow)?;
    let listSteps = jsonWorkflow["listSteps"].as_array().ok_or("listSteps must be a list")?;
    let jsonVariables = fjsonBuildVariables(jsonWorkflow)?;
    let listInteractive = listSteps.iter().map(fbNeedsAPerson).collect::<Vec<_>>();
    let mut saLines = Vec::new();
    for ((jsonStep, sLabel), bNeedsAPerson) in listSteps.iter().zip(flistCreateStepLabels(&listInteractive)).zip(&listInteractive) {
        let bEnabled = jsonStep.get("bRunEnabled").is_none_or(|jsonEnabled| !fbIsBlank(jsonEnabled));
        if bEnabled && !bNeedsAPerson { saLines.extend(flistRenderStep(jsonStep, &sLabel, &jsonVariables)?); }
    }
    let setUnresolved: BTreeSet<String> = saLines.iter().flat_map(|sLine| flistFindUnresolvedNames(sLine)).collect();
    if setUnresolved.is_empty() { return Ok(saLines); }
    let sNames = setUnresolved.into_iter().collect::<Vec<_>>().join(", ");
    Err(format!("reproduce.sh commands carry unresolved tokens {sNames}; every cross-step reference must name a declared output (see resolve-commands)."))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnReadBlankFieldsAsPythonDoes() {
        let fsRender = |jsonStep: Value| flistRenderStepCommands(&json!({"iNumberOfCores":null, "listSteps":[jsonStep]})).unwrap().join("\n");
        let sLines = fsRender(json!({"sDirectory":null, "sName":null, "saDataCommands":["run {iNumberOfCores}"], "saTestCommands":[null, "pytest"], "dictTests":{"dictIntegrity":{"saCommands":null}, "dictQualitative":{"saCommands":[null, "check"]}}}));
        for sExpected in ["# Step: None\n", "if ( set +e +u +o pipefail && run None\n", "'A01.legacy.1'", "&& pytest\n", "'A01.qualitative.1'", "&& check\n"] {
            assert!(sLines.contains(sExpected), "{sExpected} is not in {sLines}");
        }
        assert!(!sLines.contains("integrity") && !sLines.contains(".2'"));
        for (jsonName, sExpected) in [(json!(4), "# Step: 4\n"), (json!(true), "# Step: True\n"), (json!(false), "# Step: False\n")] {
            assert!(fsRender(json!({"sName":jsonName, "saDataCommands":["run"]})).starts_with(sExpected), "{sExpected}");
        }
        for jsonStep in [json!({"sDirectory":null, "saOutputDataFiles":["a.csv"]}), json!({"sDirectory":null, "saScratchDirs":["tmp"]}), json!({"saTestCommands":["\u{2028}"]})] {
            assert!(flistRenderStepCommands(&json!({"listSteps":[jsonStep]})).is_err(), "{jsonStep}");
        }
        assert_eq!(flistRenderStepCommands(&json!({"sFigureType":" ", "listSteps":[{"saDataCommands":["{sFigureType}", "run"]}]})).unwrap_err(), "the command {sFigureType} is empty once its names are filled in");
    }

    #[test]
    fn fnRunEachCommandInItsOwnGuardedShell() {
        let jsonWorkflow = json!({"listSteps":[{"sStepId":"fit", "sName":"Fit\nrm -rf x", "sDirectory":"a'b", "saOutputDataFiles":["o.csv"], "saDataCommands":[" run {iNumberOfCores} # note ", "", null]},
            {"sName":"Ask", "bInteractive":"Yes", "saDataCommands":["ask"]}, {"sName":"Off", "bRunEnabled":false, "saDataCommands":["off"]}, {"sName":"Empty"},
            {"sName":"", "sDirectory":".", "saPlotCommands":["plot {step:fit.o} {sPlotDirectory}"], "saTestCommands":["pytest"]}]});
        let sExpected = concat!("# Step: Fit rm -rf x\nmkdir -p '/work/Plot'\nbVaibifyStep=1\nif [ \"$bVaibifyStep\" = 1 ]; then\n",
            "    if ( cd 'a'\\''b' && set +e +u +o pipefail && run -1 # note\n    ); then\n        iVaibifyStatus=0\n    else\n        iVaibifyStatus=$?\n    fi\n",
            "    fnVaibifyRecord 'A01.data.1' \"$iVaibifyStatus\" || bVaibifyStep=0\nfi\n",
            "# Step: ?\nmkdir -p '/work/Plot'\nbVaibifyStep=1\nif [ \"$bVaibifyStep\" = 1 ]; then\n",
            "    if ( set +e +u +o pipefail && plot /work/a'b/o.csv /work/Plot\n    ); then\n        iVaibifyStatus=0\n    else\n        iVaibifyStatus=$?\n    fi\n",
            "    fnVaibifyRecord 'A04.plot.1' \"$iVaibifyStatus\" || bVaibifyStep=0\nfi\n",
            "if [ \"$bVaibifyStep\" = 1 ]; then\n    bVaibifyGroup=1\n    if [ \"$bVaibifyGroup\" = 1 ]; then\n",
            "        if ( export PYTEST_ADDOPTS=\"--junitxml=$sVaibifyEvidence/A04.legacy.1.xml\" && set +e +u +o pipefail && pytest\n        ); then\n",
            "            iVaibifyStatus=0\n        else\n            iVaibifyStatus=$?\n        fi\n",
            "        fnVaibifyRecord 'A04.legacy.1' \"$iVaibifyStatus\" || bVaibifyGroup=0\n    fi\nfi");
        assert_eq!(flistRenderStepCommands(&jsonWorkflow).unwrap().join("\n"), sExpected);
    }

    #[test]
    fn fnRefuseACommandThatCannotRun() {
        let jsonWorkflow = json!({"listSteps":[{"saDataCommands":["b {step:none.o} {Step02.x} {print $1}", "a {step:none.o}"]}]});
        assert_eq!(flistRenderStepCommands(&jsonWorkflow).unwrap_err(),
            "reproduce.sh commands carry unresolved tokens {Step02.x}, {step:none.o}; every cross-step reference must name a declared output (see resolve-commands).");
        for jsonWrong in [json!({}), json!({"listSteps":[3]}), json!({"listSteps":[{"saDataCommands":[3]}]}), json!({"listSteps":[{"saDataCommands":"run"}]}),
            json!({"iNumberOfCores":1.5, "listSteps":[]}), json!({"listSteps":[{"sName":4.5, "saDataCommands":["run"]}]})] {
            assert!(flistRenderStepCommands(&jsonWrong).is_err(), "{jsonWrong}");
        }
        assert_eq!(flistRenderStepCommands(&json!({"listSteps":[]})), Ok(Vec::new()));
    }

    #[test]
    fn fnReadTheInteractiveFlagAsAWord() {
        for (jsonFlag, bExpected) in [(json!(true), true), (json!(false), false), (Value::Null, false), (json!(" FALSE "), false), (json!("off"), false), (json!("yes"), true), (json!(1), true), (json!(""), false)] {
            assert_eq!(fbNeedsAPerson(&json!({"bInteractive":jsonFlag})), bExpected, "{jsonFlag}");
        }
    }
}
