//! Whether the AI Declaration that a person signed still describes the work. Any
//! later change to another step's scripts, outputs or input data makes the sign-off
//! out of date. Nothing here opens a file or changes the workflow.
#![forbid(unsafe_code)]

use std::collections::{BTreeMap, BTreeSet};
use serde_json::{json, Value};
use vaibify_domain::pythonWhitespace::fbIsPythonWhitespace;
use crate::dependencyScan::{fsFindScriptArgument, fsNameFileLanguage, fsNameInterpreterLanguage};
use crate::stepLevelCells::fjsonReadObject;
use crate::stepRepoPaths::{flistReadTexts, flistResolveInputRepoPaths, flistResolveOutputRepoPaths, fsReadText, fsResolveFromStep};

pub(crate) fn fbIsDeclaration(jsonStep: &Value) -> bool { jsonStep["sStepKind"] == "ai-declaration" }

/// Split a command as Python's `shlex` does, or return nothing if a quotation or an escape
/// is left open.
fn foptionallistSplitShellWords(sCommand: &str) -> Option<Vec<String>> {
    let mut saWords = Vec::new();
    let mut optionalsWord: Option<String> = None;
    let mut iterCharacters = sCommand.chars();
    while let Some(sCharacter) = iterCharacters.next() {
        match sCharacter {
            ' ' | '\t' | '\r' | '\n' => saWords.extend(optionalsWord.take()),
            '\\' => optionalsWord.get_or_insert_with(String::new).push(iterCharacters.next()?),
            '\'' | '"' => {
                let sWord = optionalsWord.get_or_insert_with(String::new);
                loop {
                    let sInside = iterCharacters.next()?;
                    if sInside == sCharacter { break; }
                    if sInside != '\\' || sCharacter == '\'' { sWord.push(sInside); continue; }
                    let sEscaped = iterCharacters.next()?;
                    if !matches!(sEscaped, '"' | '\\') { sWord.push('\\'); }
                    sWord.push(sEscaped);
                }
            }
            _ => optionalsWord.get_or_insert_with(String::new).push(sCharacter),
        }
    }
    saWords.extend(optionalsWord);
    Some(saWords)
}

/// Find the script a command runs, in any language, or an empty name.
fn fsFindCoveredScript(sCommand: &str) -> String {
    let saWords = foptionallistSplitShellWords(sCommand)
        .unwrap_or_else(|| sCommand.split(|sCharacter| fbIsPythonWhitespace(u32::from(sCharacter))).filter(|sWord| !sWord.is_empty()).map(String::from).collect());
    let mut saRead: Vec<&str> = saWords.iter().map(String::as_str).collect();
    let Some(sFirst) = saRead.first() else { return String::new(); };
    let sLanguage = fsNameInterpreterLanguage(sFirst.rsplit('/').next().unwrap_or_default());
    if sLanguage.is_empty() { return saRead.iter().take(2).find(|sWord| !fsNameFileLanguage(sWord).is_empty()).map_or_else(String::new, |sWord| sWord.to_string()); }
    if sLanguage == "shell" { saRead.retain(|sWord| *sWord != "-e"); }
    fsFindScriptArgument(&saRead[1..]).to_string()
}

/// List the files the declaration describes, each with the first step that names
/// it and what it is there: every other step's scripts, outputs and input data.
pub(crate) fn fdictCollectCoveredFiles(jsonWorkflow: &Value) -> Result<BTreeMap<String, (String, &'static str)>, String> {
    let mut dictCovered = BTreeMap::new();
    for (iStep, jsonStep) in jsonWorkflow["listSteps"].as_array().ok_or("listSteps must be a list")?.iter().enumerate() {
        if fbIsDeclaration(jsonStep) { continue; }
        let fsExplain = |sError: String| format!("Step {iStep}: {sError}");
        let sDirectory = fsReadText(jsonStep, "sDirectory").map_err(fsExplain)?;
        let sStep = fsReadText(jsonStep, "sStepId").map_err(fsExplain)?;
        let mut saScripts = Vec::new();
        for sField in ["saDataCommands", "saPlotCommands"] {
            saScripts.extend(flistReadTexts(jsonStep, sField).map_err(fsExplain)?.into_iter().map(fsFindCoveredScript)
                .filter(|sScript| !sScript.is_empty() && !sScript.contains('{')).map(|sScript| fsResolveFromStep(&sScript, sDirectory)));
        }
        for (sKind, saPaths) in [("scripts", saScripts), ("outputs", flistResolveOutputRepoPaths(jsonStep, jsonWorkflow).map_err(fsExplain)?), ("input data", flistResolveInputRepoPaths(jsonStep).map_err(fsExplain)?)] {
            for sPath in saPaths.into_iter().filter(|sPath| !sPath.is_empty() && !sPath.starts_with('/') && !sPath.split('/').any(|sPart| sPart == "..")) {
                let _ = dictCovered.entry(sPath).or_insert_with(|| (if sStep.is_empty() { sDirectory } else { sStep }.to_string(), sKind));
            }
        }
    }
    Ok(dictCovered)
}

fn fjsonBuildVerdict(sVerdict: &str, listChanges: Vec<Value>, sReason: &str) -> Value {
    json!({"sVerdict":sVerdict, "listChanges":listChanges, "sReason":sReason})
}

/// Compare the files recorded at the sign-off with those covered now.
fn flistFindChanges(jsonRecorded: &Value, dictCovered: &BTreeMap<String, (String, &str)>, dictHashes: &BTreeMap<String, String>) -> Vec<Value> {
    let setPaths: BTreeSet<&String> = jsonRecorded.as_object().into_iter().flatten().map(|(sPath, _)| sPath).chain(dictCovered.keys()).collect();
    setPaths.into_iter().filter_map(|sPath| {
        let (optionaljsonBefore, optionaltOwner) = (jsonRecorded.get(sPath), dictCovered.get(sPath));
        let sBefore = optionaljsonBefore.and_then(|jsonBefore| jsonBefore["sSha256"].as_str());
        let optionalsNow = optionaltOwner.and_then(|_| dictHashes.get(sPath)).map(String::as_str);
        if optionaljsonBefore.is_some() && sBefore.is_some() && sBefore == optionalsNow { return None; }
        let sChange = match (optionaljsonBefore, optionalsNow) { (None, _) => "added", (_, None) => "no longer covered", (_, Some("")) => "deleted", _ if sBefore == Some("") => "created", _ => "changed" };
        let (jsonStep, jsonKind) = optionaltOwner.map_or_else(|| (jsonRecorded[sPath]["sStepId"].clone(), jsonRecorded[sPath]["sKind"].clone()), |(sStep, sKind)| (json!(sStep), json!(sKind)));
        Some(json!({"sPath":sPath, "sStepId":jsonStep, "sKind":jsonKind, "sChange":sChange}))
    }).collect()
}

/// Judge the first declaration's sign-off. `dictHashes` holds the hash of each
/// covered file now, empty for a missing one; a file that could not be read is left
/// out, and then nothing is known. A sign-off already found out of date stays so.
pub(crate) fn fjsonJudgeDeclaration(jsonWorkflow: &Value, dictHashes: &BTreeMap<String, String>) -> Result<Value, String> {
    let Some(jsonStep) = jsonWorkflow["listSteps"].as_array().ok_or("listSteps must be a list")?.iter().find(|jsonStep| fbIsDeclaration(jsonStep)) else { return Ok(fjsonBuildVerdict("unsigned", Vec::new(), "")); };
    let jsonVerification = fjsonReadObject(jsonStep, "dictVerification")?;
    if jsonVerification["sUser"] == "stale" { return Ok(fjsonBuildVerdict("stale", jsonVerification["listDeclarationChanges"].as_array().cloned().unwrap_or_default(), "")); }
    if jsonVerification["sUser"] != "passed" { return Ok(fjsonBuildVerdict("unsigned", Vec::new(), "")); }
    let jsonBaseline = fjsonReadObject(jsonVerification, "dictDeclarationBaseline")?;
    if jsonBaseline.is_null() { return Ok(fjsonBuildVerdict("untracked", Vec::new(), "Signed before vaibify recorded what the sign-off covered; changes are tracked from your next sign-off.")); }
    let dictCovered = fdictCollectCoveredFiles(jsonWorkflow)?;
    let saUnread: Vec<&str> = dictCovered.keys().filter(|sPath| !dictHashes.contains_key(*sPath)).map(String::as_str).collect();
    if !saUnread.is_empty() {
        let sOthers = if saUnread.len() > 5 { " and others" } else { "" };
        return Ok(fjsonBuildVerdict("unknown", Vec::new(), &format!("Could not read {}{sOthers}, so vaibify cannot tell whether the work changed since the AI Declaration was signed off.", saUnread[..saUnread.len().min(5)].join(", "))));
    }
    let listChanges = flistFindChanges(fjsonReadObject(jsonBaseline, "dictCoveredFiles")?, &dictCovered, dictHashes);
    Ok(fjsonBuildVerdict(if listChanges.is_empty() { "fresh" } else { "stale" }, listChanges, ""))
}

/// Say which steps changed after the sign-off, and what to do about it.
fn fsDescribeChanges(listSteps: &[Value], saLabels: &[String], listChanges: &[Value]) -> String {
    let mut saParts: Vec<String> = Vec::new();
    for jsonChange in listChanges {
        let sOwner = listSteps.iter().position(|jsonStep| jsonStep["sStepId"] == jsonChange["sStepId"] || jsonStep["sDirectory"] == jsonChange["sStepId"])
            .map_or_else(|| "a removed step's".to_string(), |iStep| format!("{}'s", fsReadLabel(listSteps, saLabels, iStep)));
        let sPart = format!("{sOwner} {}", jsonChange["sKind"].as_str().filter(|sKind| !sKind.is_empty()).unwrap_or("files"));
        if !saParts.contains(&sPart) { saParts.push(sPart); }
    }
    let sWhat = match saParts.split_last() {
        None => "The covered files".to_string(),
        Some((sOnly, [])) => format!("Step {sOnly}"),
        Some((sLast, saOthers)) => format!("Steps {} and {sLast}", saOthers.join(", ")),
    };
    format!("{sWhat} changed after the AI Declaration was signed off \u{2014} review the declaration and sign off again.")
}

fn fsReadLabel<'a>(listSteps: &'a [Value], saLabels: &'a [String], iStep: usize) -> &'a str {
    listSteps[iStep]["sLabel"].as_str().filter(|sStored| !sStored.is_empty()).unwrap_or(&saLabels[iStep])
}

/// List what the AI Declaration gives against Level 2, on the step's own row, or on
/// the project when it has no such step. `jsonVerdict` comes from
/// `fjsonJudgeDeclaration`.
pub(crate) fn flistBuildDeclarationBlockers(jsonWorkflow: &Value, saLabels: &[String], jsonVerdict: &Value) -> Result<Vec<Value>, String> {
    let listSteps = jsonWorkflow["listSteps"].as_array().ok_or("listSteps must be a list")?;
    if saLabels.len() != listSteps.len() { return Err("Expected one label for each step".into()); }
    if !listSteps.iter().any(fbIsDeclaration) {
        return Ok(vec![json!({"iLevel":2, "iStepIndex":-1, "sStepLabel":"(workflow)", "sScope":"workflow", "sCriterion":"missing-ai-declaration-step", "listOffendingFiles":[], "listOffendingUpstreamSteps":[], "sRemediationHint":"Add an AI declaration step to record agent involvement"})]);
    }
    let listChanges = jsonVerdict["listChanges"].as_array().map_or(&[][..], Vec::as_slice);
    let mut listBlockers = Vec::new();
    for (iStep, jsonStep) in listSteps.iter().enumerate().filter(|(_, jsonStep)| fbIsDeclaration(jsonStep)) {
        let sUser = fjsonReadObject(jsonStep, "dictVerification")?["sUser"].as_str().unwrap_or_default();
        let (sReason, sRemedy, saFiles) = match jsonVerdict["sVerdict"].as_str().ok_or("Expected a verdict on the declaration")? {
            _ if sUser != "passed" && sUser != "stale" => ("ai-declaration-unattested", "Attest the AI Declaration step \u{2014} open it and verify the declaration".to_string(), Vec::new()),
            "fresh" | "untracked" => continue,
            "stale" => ("ai-declaration-stale", fsDescribeChanges(listSteps, saLabels, listChanges), listChanges.iter().map(|jsonChange| &jsonChange["sPath"]).collect()),
            _ => ("ai-declaration-uncheckable", format!("{} Level 2 stays blocked until it can be checked.", jsonVerdict["sReason"].as_str().filter(|sWhy| !sWhy.is_empty()).unwrap_or("Could not check the AI Declaration's coverage.")), Vec::new()),
        };
        listBlockers.push(json!({"iLevel":2, "iStepIndex":iStep, "sStepLabel":fsReadLabel(listSteps, saLabels, iStep), "sScope":"step", "sCriterion":sReason, "listOffendingFiles":saFiles, "listOffendingUpstreamSteps":[], "sRemediationHint":sRemedy}));
    }
    Ok(listBlockers)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A signed declaration beside one step that has a script, an output and an input.
    fn fjsonMakeProject() -> Value {
        json!({"listSteps":[{"sStepId":"fit", "sDirectory":"F", "saDataCommands":["bash -e run.sh"], "saOutputDataFiles":["o.csv"], "saInputDataFiles":["raw/in.csv"]},
            {"sStepId":"ai", "sStepKind":"ai-declaration", "sDeclarationFile":"AI.md", "dictVerification":{"sUser":"passed", "dictDeclarationBaseline":{"dictCoveredFiles":{
                "F/run.sh":{"sStepId":"fit", "sKind":"scripts", "sSha256":"1"}, "F/o.csv":{"sStepId":"fit", "sKind":"outputs", "sSha256":"2"}, "raw/in.csv":{"sStepId":"fit", "sKind":"input data", "sSha256":""}}}}}]})
    }

    fn fdictMakeHashes(sScript: &str, sOutput: &str, sInput: &str) -> BTreeMap<String, String> {
        [("F/run.sh", sScript), ("F/o.csv", sOutput), ("raw/in.csv", sInput)].into_iter().map(|(sPath, sHash)| (sPath.to_string(), sHash.to_string())).collect()
    }

    /// Give the verdict, what changed, and the reason that Level 2 would report.
    fn fsJudge(jsonWorkflow: &Value, dictHashes: &BTreeMap<String, String>) -> String {
        let jsonVerdict = fjsonJudgeDeclaration(jsonWorkflow, dictHashes).unwrap();
        let saChanges: Vec<String> = jsonVerdict["listChanges"].as_array().unwrap().iter().map(|jsonChange| format!("{} {}", jsonChange["sPath"].as_str().unwrap(), jsonChange["sChange"].as_str().unwrap_or("-"))).collect();
        let listBlockers = flistBuildDeclarationBlockers(jsonWorkflow, &["A01".into(), "I01".into()], &jsonVerdict).unwrap();
        format!("{} [{}] {}", jsonVerdict["sVerdict"].as_str().unwrap(), saChanges.join(", "), listBlockers.first().map_or("none", |jsonBlocker| jsonBlocker["sCriterion"].as_str().unwrap()))
    }

    #[test]
    fn fnFindTheScriptThatAShellWouldRun() {
        for (sCommand, sScript) in [
            ("bash -e run.sh", "run.sh"), ("bash -c 'run.sh'", ""), ("perl -e run.pl", ""), ("/usr/bin/python3 -u 'my run.py' x", "my run.py"), ("python my\\ run.py", "my run.py"),
            ("python \"a\\\"b\\c.py\"", "a\"b\\c.py"), ("python 'a\\b.py'", "a\\b.py"), ("python '' run.py", ""), ("python it's.py", "it's.py"), ("python run.py\\", "run.py\\"), ("time ./fit.jl", "./fit.jl"), ("nice time fit.jl", ""), ("", ""),
        ] {
            assert_eq!(fsFindCoveredScript(sCommand), sScript, "{sCommand}");
        }
    }

    #[test]
    fn fnCallASignOffOldWhenAnotherStepChanges() {
        let jsonWorkflow = fjsonMakeProject();
        for (sScript, sOutput, sInput, sExpected) in [
            ("1", "2", "", "fresh [] none"), ("9", "2", "", "stale [F/run.sh changed] ai-declaration-stale"), ("1", "", "", "stale [F/o.csv deleted] ai-declaration-stale"), ("1", "2", "3", "stale [raw/in.csv created] ai-declaration-stale"),
        ] {
            assert_eq!(fsJudge(&jsonWorkflow, &fdictMakeHashes(sScript, sOutput, sInput)), sExpected);
        }
        let mut jsonMore = jsonWorkflow.clone();
        jsonMore["listSteps"][0]["saOutputDataFiles"] = json!(["n.csv", "../../away.csv", "o.csv"]);
        let mut dictHashes = fdictMakeHashes("1", "2", "");
        dictHashes.insert("F/n.csv".into(), "4".into());
        assert_eq!(fsJudge(&jsonMore, &dictHashes), "stale [F/n.csv added] ai-declaration-stale");
        jsonMore["listSteps"][0]["saOutputDataFiles"] = json!([]);
        assert_eq!(fsJudge(&jsonMore, &dictHashes), "stale [F/o.csv no longer covered] ai-declaration-stale");
    }

    #[test]
    fn fnKeepUnknownApartFromUnchanged() {
        let mut jsonWorkflow = fjsonMakeProject();
        assert_eq!(fsJudge(&jsonWorkflow, &BTreeMap::new()), "unknown [] ai-declaration-uncheckable");
        jsonWorkflow["listSteps"][1]["dictVerification"]["dictDeclarationBaseline"] = Value::Null;
        assert_eq!(fsJudge(&jsonWorkflow, &BTreeMap::new()), "untracked [] none");
        jsonWorkflow["listSteps"][1]["dictVerification"] = json!({"sUser":"stale", "listDeclarationChanges":[{"sPath":"F/o.csv"}]});
        assert_eq!(fsJudge(&jsonWorkflow, &fdictMakeHashes("1", "2", "")), "stale [F/o.csv -] ai-declaration-stale");
        for jsonUser in [Value::Null, json!("failed"), json!(3)] {
            jsonWorkflow["listSteps"][1]["dictVerification"] = json!({"sUser":jsonUser});
            assert_eq!(fsJudge(&jsonWorkflow, &BTreeMap::new()), "unsigned [] ai-declaration-unattested");
        }
        jsonWorkflow["listSteps"][1]["sStepKind"] = json!("data");
        assert_eq!(fsJudge(&jsonWorkflow, &BTreeMap::new()), "unsigned [] missing-ai-declaration-step");
    }

    #[test]
    fn fnNameTheStepsThatChanged() {
        let listSteps = [json!({"sStepId":"a"}), json!({"sStepId":"b", "sLabel":"Q7"})];
        let fsDescribe = |listChanges: &[Value]| fsDescribeChanges(&listSteps, &["A01".into(), "A02".into()], listChanges).split(" changed after").next().unwrap().to_string();
        let fjsonChange = |sStep: &str, sKind: &str| json!({"sStepId":sStep, "sKind":sKind});
        assert_eq!(fsDescribe(&[]), "The covered files");
        assert_eq!(fsDescribe(&[fjsonChange("a", "outputs"), fjsonChange("a", "outputs")]), "Step A01's outputs");
        assert_eq!(fsDescribe(&[fjsonChange("a", "outputs"), fjsonChange("b", "scripts"), fjsonChange("gone", "")]), "Steps A01's outputs, Q7's scripts and a removed step's files");
    }
}
