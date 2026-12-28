//! Grades a rerun under the rules named `comparison-v1`: did it reproduce the published
//! files? The grade follows only from the plan and from what was observed, so the host
//! can work it out again from a report and refuse one that does not follow.
//!
//! These rules are frozen once released: a project is always graded by the rules that
//! were recorded with it. A changed rule needs a new name.
#![forbid(unsafe_code)]

use std::collections::{BTreeMap, BTreeSet};
use serde_json::{json, Map, Value};
use vaibify_runtime::workflowPlanning::fsNormalizePosixPathText;
use crate::assessmentPlan::fsClassifyOutput;
use crate::imageDeposit::fbIsBlank;

const S_RULES: &str = "comparison-v1";
const I_LEVEL_THRESHOLD: u64 = 2;
const I_NAMES_SHOWN: usize = 12;
const SA_TEST_GROUPS: [&str; 4] = ["integrity", "qualitative", "quantitative", "legacy"];
const S_FAILED: &str = "failed";
const S_AMBIGUOUS: &str = "ambiguous";
const S_DID_NOT_ASSERT: &str = "did not assert";
const S_NOT_EXECUTED: &str = "not executed";
const S_PASSED: &str = "passed";
/// How a check can end, worst first. A later pass never hides an earlier failure.
const SA_SEVERITY: [&str; 5] = [S_FAILED, S_AMBIGUOUS, S_DID_NOT_ASSERT, S_NOT_EXECUTED, S_PASSED];
pub(crate) const S_VECTOR_REMEDY: &str = "vaibify cannot assess a changed vector figure; answer \"Repeatable across computers\", add a raster companion figure, or add a quantitative standard over the plotted data";

pub(crate) fn fsRequireText<'a>(jsonParent: &'a Value, sField: &str) -> Result<&'a str, String> { jsonParent[sField].as_str().ok_or_else(|| format!("{sField} must be text")) }

pub(crate) fn flistRequire<'a>(jsonParent: &'a Value, sField: &str) -> Result<&'a Vec<Value>, String> { jsonParent[sField].as_array().ok_or_else(|| format!("{sField} must be a list")) }

pub(crate) fn fdictRequire<'a>(jsonParent: &'a Value, sField: &str) -> Result<&'a Map<String, Value>, String> { jsonParent[sField].as_object().ok_or_else(|| format!("{sField} must be an object")) }

/// Read a list of names. One that is missing or null is empty.
pub(crate) fn flistReadNames<'a>(jsonParent: &'a Value, sField: &str) -> Result<Vec<&'a str>, String> {
    if jsonParent[sField].is_null() { return Ok(Vec::new()); }
    flistRequire(jsonParent, sField)?.iter().map(|jsonName| jsonName.as_str().ok_or_else(|| format!("{sField} must hold text"))).collect()
}

/// Read how a command ended. Nothing means that it never ran.
fn foptionaliReadExit(jsonRan: &Value) -> Result<Option<i64>, String> {
    if jsonRan.get("iExitStatus").is_some_and(Value::is_null) { return Ok(None); }
    jsonRan["iExitStatus"].as_i64().map(Some).ok_or_else(|| "iExitStatus must be a whole number or null".into())
}

/// Describe every planned command in the order it runs, with what was seen of it.
fn flistDescribeCommands(jsonPlan: &Value, dictSeen: &Map<String, Value>) -> Result<Vec<Value>, String> {
    let mut listCommands = Vec::new();
    let mut setNames = BTreeSet::new();
    for jsonStep in flistRequire(jsonPlan, "listSteps")? {
        let _ = fdictRequire(jsonStep, "dictTestGroups")?;
        for sField in ["listDataInvocations", "listPlotInvocations"] { let _ = flistRequire(jsonStep, sField)?; }
        let mut listSections = vec![("data", flistReadNames(jsonStep, "listDataInvocations")?), ("plot", flistReadNames(jsonStep, "listPlotInvocations")?)];
        for sGroup in SA_TEST_GROUPS { listSections.push((sGroup, flistReadNames(&jsonStep["dictTestGroups"], sGroup)?)); }
        for (sSection, saNames) in listSections {
            for sName in saNames {
                if !setNames.insert(sName) { return Err(format!("the plan names {sName} twice")); }
                let mut jsonCommand = json!({"sInvocationId":sName, "sStepLabel":fsRequireText(jsonStep, "sStepLabel")?, "sSection":sSection,
                    "iExitStatus":null, "sReportState":"absent", "sReportDetail":"never ran", "listTestcases":[]});
                if let Some(jsonSeen) = dictSeen.get(sName) {
                    jsonCommand["iExitStatus"] = json!(foptionaliReadExit(jsonSeen)?);
                    let sState = fsRequireText(jsonSeen, "sReportState")?;
                    if !["read", "absent", "unparsable", "none expected"].contains(&sState) { return Err(format!("unknown state of a report: {sState}")); }
                    jsonCommand["sReportState"] = json!(sState);
                    jsonCommand["sReportDetail"] = json!(fsRequireText(jsonSeen, "sReportDetail")?);
                    jsonCommand["listTestcases"] = json!(flistRequire(jsonSeen, "listTestcases")?);
                }
                listCommands.push(jsonCommand);
            }
        }
    }
    Ok(listCommands)
}

fn fsNameFolder(sPath: &str) -> &str {
    let sFront = sPath.rfind('/').map_or("", |iSlash| &sPath[..=iSlash]);
    let sTrimmed = sFront.trim_end_matches('/');
    if sTrimmed.is_empty() { sFront } else { sTrimmed }
}

/// Find the file that a standard names, as the generated test opens it: from the step's
/// folder, two above the test. A name that leaves the project names nothing.
fn fsResolveTarget(sTest: &str, sTarget: &str) -> String {
    if sTarget.is_empty() || sTarget.starts_with('/') { return String::new(); }
    let sFolder = fsNameFolder(fsNameFolder(sTest));
    let sJoined = fsNormalizePosixPathText(&if sFolder.is_empty() { sTarget.to_string() } else { format!("{sFolder}/{sTarget}") });
    if sJoined == ".." || sJoined.starts_with("../") { String::new() } else { sJoined }
}

/// Report whether a test's class name can mean this file. pytest gives the whole dotted
/// path or only its end, depending on the project's settings.
fn fbNamesTestFile(sClass: &str, sTest: &str) -> bool {
    let sDotted = sTest.strip_suffix(".py").unwrap_or(sTest).replace('/', ".");
    !sClass.is_empty() && (sDotted == sClass || sDotted.ends_with(&format!(".{sClass}")))
}

/// List the checks that a file of standards promises, each with whether its name is repeated.
fn flistExpectChecks(jsonSet: &Value) -> Result<Vec<(Value, bool)>, String> {
    let sState = fsRequireText(jsonSet, "sReadState")?;
    if !["read", "absent", "unparsable"].contains(&sState) { return Err(format!("unknown state of a standards file: {sState}")); }
    if sState != "read" { return Ok(Vec::new()); }
    let (sCategory, sTest) = (fsRequireText(jsonSet, "sCategory")?, fsRequireText(jsonSet, "sTestPath")?);
    let sFunction = match sCategory {
        "integrity" => "test_integrity_check", "qualitative" => "test_qualitative_check", "quantitative" => "test_quantitative_benchmark",
        _ => return Err(format!("unknown kind of standards: {sCategory}")),
    };
    let listEntries = flistRequire(jsonSet, "listEntries")?;
    listEntries.iter().map(|jsonEntry| {
        let sName = fsRequireText(jsonEntry, "sCheckName")?;
        let bRepeated = listEntries.iter().filter(|jsonOther| jsonOther["sCheckName"] == sName).count() > 1;
        Ok((json!({"sStepLabel":jsonSet["sStepLabel"], "sCategory":sCategory, "sTestPath":sTest, "sTestcaseName":format!("{sFunction}[{sName}]"),
            "sTargetPath":fsResolveTarget(sTest, fsRequireText(jsonEntry, "sTargetFile")?)}), bRepeated))
    }).collect()
}

/// Name each file of standards with its step, kind and test.
fn flistNameStandards(listSets: &[Value]) -> Vec<Value> {
    listSets.iter().map(|jsonSet| json!([jsonSet["sStepLabel"], jsonSet["sCategory"], jsonSet["sStandardsPath"], jsonSet["sTestPath"]])).collect()
}

/// Name the files of standards that the plan expects. An observation that leaves one out
/// would hide the checks that it promises.
fn flistNamePlannedStandards(listSteps: &[Value]) -> Result<Vec<Value>, String> {
    let mut listNames = Vec::new();
    for jsonStep in listSteps {
        for jsonSet in flistRequire(jsonStep, "listStandardSets")? { listNames.push(json!([jsonStep["sStepLabel"], jsonSet["sCategory"], jsonSet["sStandardsPath"], jsonSet["sTestPath"]])); }
    }
    Ok(listNames)
}

fn ftFindWorst(listFound: &[(&str, String)]) -> Result<(String, String), String> {
    let mut listRanked = Vec::new();
    for (sOutcome, sReason) in listFound {
        listRanked.push((SA_SEVERITY.iter().position(|sKnown| sKnown == sOutcome).ok_or_else(|| format!("unknown result of a test: {sOutcome}"))?, sReason));
    }
    listRanked.into_iter().min_by_key(|(iRank, _)| *iRank).map(|(iRank, sReason)| (SA_SEVERITY[iRank].to_string(), sReason.clone())).ok_or_else(|| "a check has no result".into())
}

fn ftDescribeAbsentCheck(saCommands: &[&str], dictCommands: &BTreeMap<&str, &Value>, sCategory: &str) -> (String, String) {
    let saNeverRan: Vec<&str> = saCommands.iter().copied().filter(|sName| dictCommands[sName]["iExitStatus"].is_null()).collect();
    let sReason = if saCommands.is_empty() { format!("no test command runs this step's {sCategory} tests") }
        else if saNeverRan.len() == saCommands.len() { format!("{} never ran", saNeverRan.join(", ")) }
        else { format!("absent from the reports of {}", saCommands.join(", ")) };
    (S_NOT_EXECUTED.into(), sReason)
}

/// Say what one test command shows by itself, if anything: that it never ran, or that it
/// failed in a way that no test reported.
fn foptionaljsonJudgeCommand(jsonCommand: &Value, bHasChecks: bool) -> Result<Option<Value>, String> {
    let (sOutcome, sReason) = match foptionaliReadExit(jsonCommand)? {
        None => (S_NOT_EXECUTED, "never ran".to_string()),
        Some(_) if jsonCommand["sReportState"] != "read" && bHasChecks => return Ok(None),
        Some(iExit) if jsonCommand["sReportState"] != "read" => (if iExit == 0 { S_PASSED } else { S_FAILED }, format!("judged by its exit status alone ({iExit})")),
        Some(iExit) if iExit != 0 && !flistRequire(jsonCommand, "listTestcases")?.iter().any(|jsonTest| jsonTest["sResult"] == S_FAILED) =>
            (S_DID_NOT_ASSERT, format!("exited {iExit} without reporting a failure (pytest interrupted, errored, or collected nothing)")),
        Some(_) => return Ok(None),
    };
    Ok(Some(json!({"sStepLabel":jsonCommand["sStepLabel"], "sCheck":jsonCommand["sInvocationId"], "sOutcome":sOutcome, "sReason":sReason})))
}

/// Judge the tests of one step: the checks its standards promise, and everything else
/// its test commands showed. A promised check counts only from a command of its own step
/// and its own kind, so no other step's report can satisfy it.
fn ftJudgeStepTests(jsonStep: &Value, listSets: &[Value], dictCommands: &BTreeMap<&str, &Value>) -> Result<(Vec<Value>, Vec<Value>), String> {
    let sLabel = fsRequireText(jsonStep, "sStepLabel")?;
    let mut listExpected = Vec::new();
    for jsonSet in listSets.iter().filter(|jsonSet| jsonSet["sStepLabel"] == sLabel) { listExpected.extend(flistExpectChecks(jsonSet)?); }
    let setFiles: BTreeSet<&str> = listExpected.iter().filter_map(|(jsonCheck, _)| jsonCheck["sTestPath"].as_str()).collect();
    let mut listFound = vec![Vec::new(); listExpected.len()];
    let mut dictOthers: BTreeMap<String, Vec<(&str, String)>> = BTreeMap::new();
    let mut listCommandChecks = Vec::new();
    for sGroup in SA_TEST_GROUPS {
        let iaChecks: Vec<usize> = (0..listExpected.len()).filter(|iCheck| listExpected[*iCheck].0["sCategory"] == sGroup).collect();
        for sName in flistReadNames(&jsonStep["dictTestGroups"], sGroup)? {
            let jsonCommand = dictCommands[sName];
            listCommandChecks.extend(foptionaljsonJudgeCommand(jsonCommand, !iaChecks.is_empty())?);
            if jsonCommand["iExitStatus"].is_null() { continue; }
            if jsonCommand["sReportState"] != "read" {
                for iCheck in iaChecks.iter().copied() { listFound[iCheck].push((S_DID_NOT_ASSERT, format!("{sName} wrote no readable JUnit report (is pytest installed in the image, or does the command name its own --junitxml?)"))); }
                continue;
            }
            for jsonTest in flistRequire(jsonCommand, "listTestcases")? {
                let (sClass, sTest, sResult) = (fsRequireText(jsonTest, "sClassname")?, fsRequireText(jsonTest, "sName")?, fsRequireText(jsonTest, "sResult")?);
                let saFiles: Vec<&str> = setFiles.iter().copied().filter(|sFile| fbNamesTestFile(sClass, sFile)).collect();
                let mut bTaken = false;
                for iCheck in iaChecks.iter().copied() {
                    let jsonCheck = &listExpected[iCheck].0;
                    if jsonCheck["sTestcaseName"] != sTest || !saFiles.iter().any(|sFile| jsonCheck["sTestPath"] == *sFile) { continue; }
                    bTaken = saFiles.len() == 1;
                    listFound[iCheck].push(if bTaken { (sResult, format!("reported by {sName}")) } else { (S_AMBIGUOUS, format!("{sClass} in {sName} could be {}", saFiles.join(" or "))) });
                }
                if !bTaken { dictOthers.entry(format!("{sClass}::{sTest}")).or_default().push((sResult, format!("reported by {sName}"))); }
            }
        }
    }
    let mut listGraded = Vec::new();
    for ((jsonCheck, bRepeated), listResults) in listExpected.iter().zip(&listFound) {
        let sCategory = fsRequireText(jsonCheck, "sCategory")?;
        let (sOutcome, sReason) = if *bRepeated { (S_AMBIGUOUS.into(), "the standards file names this check more than once".into()) }
            else if listResults.is_empty() { ftDescribeAbsentCheck(&flistReadNames(&jsonStep["dictTestGroups"], sCategory)?, dictCommands, sCategory) }
            else { ftFindWorst(listResults)? };
        let mut jsonGraded = jsonCheck.clone();
        jsonGraded["sOutcome"] = json!(sOutcome);
        jsonGraded["sReason"] = json!(sReason);
        listGraded.push(jsonGraded);
    }
    let mut listOthers = Vec::new();
    for (sCheck, listResults) in &dictOthers {
        let (sOutcome, sReason) = ftFindWorst(listResults)?;
        listOthers.push(json!({"sStepLabel":sLabel, "sCheck":sCheck, "sOutcome":sOutcome, "sReason":sReason}));
    }
    listOthers.extend(listCommandChecks);
    Ok((listGraded, listOthers))
}

/// Say whether a step's commands of one kind all ended well: `completed`, or why not.
fn fsDescribeSection(saCommands: &[&str], dictCommands: &BTreeMap<&str, &Value>) -> Result<String, String> {
    for sName in saCommands {
        match foptionaliReadExit(dictCommands[sName])? {
            None => return Ok(format!("not run: {sName} never ran")),
            Some(0) => {}
            Some(iExit) => return Ok(format!("failed: {sName} exited {iExit}")),
        }
    }
    Ok("completed".into())
}

fn fjsonDescribeSections(jsonStep: &Value, dictCommands: &BTreeMap<&str, &Value>) -> Result<Value, String> {
    let sData = fsDescribeSection(&flistReadNames(jsonStep, "listDataInvocations")?, dictCommands)?;
    let sPlot = if sData == "completed" { fsDescribeSection(&flistReadNames(jsonStep, "listPlotInvocations")?, dictCommands)? } else { format!("not run: the data section did not complete ({sData})") };
    Ok(json!({"data":sData, "plot":sPlot}))
}

/// Grade a file whose bytes changed. Only a published comparison, or for an image vaibify's
/// own, can say that changed bytes still agree.
fn ftGradeChangedFile(jsonOutput: &Value, iComparisons: usize) -> Result<(&'static str, String), String> {
    match fsRequireText(jsonOutput, "sKind")? {
        "vector" => Ok(("insufficient evidence", S_VECTOR_REMEDY.into())),
        "raster" => {
            let jsonImage = &jsonOutput["dictImageCheck"];
            if fbIsBlank(jsonImage) { return Ok(("insufficient evidence", "cannot assess: the image check did not run".into())); }
            if !jsonImage["bRan"].as_bool().ok_or("bRan must be true or false")? { return Ok(("insufficient evidence", fsRequireText(jsonImage, "sReason")?.into())); }
            let iChange = jsonImage["iLargestLevelChange"].as_u64().ok_or("iLargestLevelChange must be a whole number")?;
            if iChange > I_LEVEL_THRESHOLD { return Ok(("insufficient evidence", format!("its largest pixel change is {iChange} levels, beyond vaibify's image-difference threshold (policy v1) of {I_LEVEL_THRESHOLD}"))); }
            Ok(("comparisons passed", "within vaibify's image-difference threshold (policy v1)".into()))
        }
        "data" if iComparisons == 0 => Ok(("insufficient evidence", "its bytes differ and no published comparison covers it (integrity and qualitative checks never establish agreement)".into())),
        "data" => Ok(("comparisons passed", format!("{iComparisons} published comparison(s) passed"))),
        sKind => Err(format!("unknown kind of file: {sKind}")),
    }
}

/// Grade one file that the rerun should have made again. The first rule that fits decides.
fn ftGradeOutput(jsonOutput: &Value, sSectionState: &str, listAgreement: &[&Value], listRequired: &[&Value]) -> Result<(&'static str, String), String> {
    if sSectionState != "completed" { return Ok((S_FAILED, format!("the {} section did not complete ({sSectionState})", fsRequireText(jsonOutput, "sSection")?))); }
    if jsonOutput["sObservedSha256"].is_null() { return Ok((S_FAILED, "missing: the rerun did not write it".into())); }
    let (sPublished, sSeen) = (fsRequireText(jsonOutput, "sExpectedSha256")?, fsRequireText(jsonOutput, "sObservedSha256")?);
    if sPublished.is_empty() || sSeen.is_empty() { return Err("a hash is empty, so nothing can be compared".into()); }
    let listChecks: Vec<&Value> = listAgreement.iter().chain(listRequired).copied().collect();
    if let Some(jsonCheck) = listChecks.iter().find(|jsonCheck| jsonCheck["sOutcome"] == S_FAILED) { return Ok((S_FAILED, format!("{} failed", fsRequireText(jsonCheck, "sTestcaseName")?))); }
    if let Some(jsonCheck) = listChecks.iter().find(|jsonCheck| jsonCheck["sOutcome"] != S_PASSED) {
        return Ok(("insufficient evidence", format!("{} {}: {}", fsRequireText(jsonCheck, "sTestcaseName")?, fsRequireText(jsonCheck, "sOutcome")?, fsRequireText(jsonCheck, "sReason")?)));
    }
    if sPublished == sSeen { return Ok(("byte-identical", String::new())); }
    ftGradeChangedFile(jsonOutput, listAgreement.len())
}

/// List the planned files that the manifest pins, then the files a person gave.
fn flistDescribeOutputs(jsonPlan: &Value, dictSeen: &Map<String, Value>) -> Result<Vec<Value>, String> {
    let setCarried: BTreeSet<&str> = flistReadNames(jsonPlan, "listCarriedPaths")?.into_iter().collect();
    let mut setListed = BTreeSet::new();
    let mut listOutputs = Vec::new();
    for jsonStep in flistRequire(jsonPlan, "listSteps")? {
        for jsonPlanned in flistRequire(jsonStep, "listOutputs")? {
            let sPath = fsRequireText(jsonPlanned, "sPath")?;
            if setCarried.contains(sPath) || !dictSeen.contains_key(sPath) || !setListed.insert(sPath) { continue; }
            listOutputs.push(json!({"sPath":sPath, "sRole":"output", "sStepLabel":jsonStep["sStepLabel"], "sSection":fsRequireText(jsonPlanned, "sSection")?, "sKind":fsRequireText(jsonPlanned, "sKind")?}));
        }
    }
    listOutputs.extend(setCarried.into_iter().filter(|sPath| dictSeen.contains_key(*sPath)).map(|sPath| json!({"sPath":sPath, "sRole":"carried", "sStepLabel":"", "sSection":"", "sKind":fsClassifyOutput(sPath)})));
    for jsonOutput in &mut listOutputs {
        let jsonSeen = &dictSeen[fsRequireText(jsonOutput, "sPath")?];
        for sField in ["sExpectedSha256", "sObservedSha256", "dictImageCheck"] { jsonOutput[sField] = jsonSeen.get(sField).ok_or_else(|| format!("{sField} is missing"))?.clone(); }
    }
    Ok(listOutputs)
}

fn fjsonGradeListedOutput(mut jsonOutput: Value, dictSections: &BTreeMap<&str, Value>, listChecks: &[Value], bGrade: bool) -> Result<Value, String> {
    let flistSelect = |bAgreement: bool| -> Vec<&Value> { listChecks.iter().filter(|jsonCheck| jsonCheck["sTargetPath"] == jsonOutput["sPath"] && (jsonCheck["sCategory"] == "quantitative") == bAgreement).collect() };
    let (listAgreement, listRequired) = (flistSelect(true), flistSelect(false));
    let (sState, sOutcome, sReason) = if jsonOutput["sRole"] == "carried" { ("", "carried", "given by a human step, not graded".to_string()) } else {
        let sState = fsRequireText(&dictSections[fsRequireText(&jsonOutput, "sStepLabel")?], fsRequireText(&jsonOutput, "sSection")?)?;
        let (sOutcome, sReason) = ftGradeOutput(&jsonOutput, sState, &listAgreement, &listRequired)?;
        if bGrade { (sState, sOutcome, sReason) } else { (sState, "not graded", String::new()) }
    };
    jsonOutput["listAgreementChecks"] = json!(listAgreement);
    jsonOutput["listRequiredChecks"] = json!(listRequired);
    jsonOutput["sSectionState"] = json!(sState);
    jsonOutput["sOutcome"] = json!(sOutcome);
    jsonOutput["sReason"] = json!(sReason);
    Ok(jsonOutput)
}

fn fsListNames(saNames: &[String]) -> String {
    if saNames.len() <= I_NAMES_SHOWN { return saNames.join(", "); }
    format!("{}, and {} more (see the report)", saNames[..I_NAMES_SHOWN].join(", "), saNames.len() - I_NAMES_SHOWN)
}

/// Say why the rerun cannot be graded at all, or nothing.
fn fsFindWhyNotRun(jsonSeen: &Value) -> Result<String, String> {
    let (sManifest, sLedger) = (fsRequireText(jsonSeen, "sManifestState")?, fsRequireText(jsonSeen, "sLedgerState")?);
    if sManifest != "read" { return Ok(format!("MANIFEST.sha256 missing or unreadable, or the preparation did not run ({sManifest})")); }
    if sLedger.starts_with("malformed") { return Ok(format!("the record of which commands ran is {sLedger}")); }
    if sLedger != "read" && sLedger != "absent" { return Err(format!("unknown state of the record of commands: {sLedger}")); }
    Ok(String::new())
}

/// Name the published files that changed under the rerun.
fn flistNameChangedInputs(jsonIntegrity: &Value) -> Result<Vec<String>, String> {
    let mut saNames: Vec<String> = flistReadNames(jsonIntegrity, "listChangedInputs")?.into_iter().map(String::from).collect();
    saNames.extend(flistReadNames(jsonIntegrity, "listMissingInputs")?.into_iter().map(|sPath| format!("{sPath} (missing)")));
    if !fbIsBlank(&jsonIntegrity["bManifestMoved"]) { saNames.push("MANIFEST.sha256 (changed during the rerun)".into()); }
    Ok(saNames)
}

/// Report whether the published files stayed as they were. A record that leaves out one
/// of its parts says nothing, so it is an error.
fn fbKeptInputs(jsonIntegrity: &Value) -> Result<bool, String> {
    for sField in ["listChangedInputs", "listMissingInputs"] { let _ = flistRequire(jsonIntegrity, sField)?; }
    if !jsonIntegrity["bManifestMoved"].is_boolean() { return Err("bManifestMoved must be true or false".into()); }
    Ok(flistNameChangedInputs(jsonIntegrity)?.is_empty())
}

/// Decide a rerun that could be graded: any failure first, then any missing evidence.
fn ftRollUp(listOutputs: &[&Value], listStepChecks: &[Value]) -> Result<(&'static str, String), String> {
    let (mut saFailed, mut saLacking, mut iDiffering) = (Vec::new(), Vec::new(), 0);
    for jsonOutput in listOutputs {
        let (sPath, sReason) = (fsRequireText(jsonOutput, "sPath")?, fsRequireText(jsonOutput, "sReason")?);
        match fsRequireText(jsonOutput, "sOutcome")? {
            S_FAILED => saFailed.push(format!("{sPath} ({sReason})")),
            "insufficient evidence" => saLacking.push(sPath.to_string()),
            "comparisons passed" => iDiffering += 1,
            "byte-identical" => {}
            sOutcome => return Err(format!("{sPath} has the outcome {sOutcome}")),
        }
    }
    for jsonCheck in listStepChecks {
        let sName = format!("step {} check {}", fsRequireText(jsonCheck, "sStepLabel")?, fsRequireText(jsonCheck, "sCheck")?);
        match fsRequireText(jsonCheck, "sOutcome")? {
            S_FAILED => saFailed.push(format!("{sName} ({})", fsRequireText(jsonCheck, "sReason")?)),
            S_PASSED => {}
            _ => saLacking.push(sName),
        }
    }
    Ok(if !saFailed.is_empty() { ("not-reproduced", format!("Not reproduced: {} failed", fsListNames(&saFailed))) }
        else if !saLacking.is_empty() { ("insufficient-evidence", format!("Not enough evidence: {} were not assessed", fsListNames(&saLacking))) }
        else if iDiffering > 0 { ("comparisons-passed", format!("Reproduced: published comparisons passed; {iDiffering} of {} files differ in their bytes", listOutputs.len())) }
        else { ("byte-identical", "Reproduced: every file byte-identical".into()) })
}

/// Decide the verdict: could not run, then changed inputs, then the grades.
fn ftDecideVerdict(jsonSeen: &Value, jsonIntegrity: &Value, listOutputs: &[Value], listStepChecks: &[Value]) -> Result<(&'static str, String), String> {
    let sNotRun = fsFindWhyNotRun(jsonSeen)?;
    if !sNotRun.is_empty() { return Ok(("could-not-run", format!("Could not run: {sNotRun}"))); }
    if jsonIntegrity["bInputsUnchanged"] != true { return Ok(("inputs-changed", format!("Published inputs changed: {}", fsListNames(&flistNameChangedInputs(jsonIntegrity)?)))); }
    if jsonSeen["sLedgerState"] == "absent" && !fdictRequire(jsonSeen, "dictInvocations")?.is_empty() {
        return Ok(("could-not-run", "Could not run: there is no record of which commands ran (the invocation ledger is absent)".into()));
    }
    let listGraded: Vec<&Value> = listOutputs.iter().filter(|jsonOutput| jsonOutput["sRole"] == "output").collect();
    if listGraded.is_empty() {
        return Ok(("could-not-run", "Could not run: no declared output of a step the rerun executes is pinned in MANIFEST.sha256, so the rerun has nothing it could have regenerated and compared".into()));
    }
    ftRollUp(&listGraded, listStepChecks)
}

fn fjsonCountOutcomes(listOutputs: &[Value], listStepChecks: &[Value]) -> Value {
    let fiCount = |listEntries: &[Value], sField: &str, sWanted: &str| listEntries.iter().filter(|jsonEntry| jsonEntry[sField] == sWanted).count();
    let (iPassed, iFailed) = (fiCount(listStepChecks, "sOutcome", S_PASSED), fiCount(listStepChecks, "sOutcome", S_FAILED));
    json!({"iOutputsGraded":fiCount(listOutputs, "sRole", "output"), "iByteIdentical":fiCount(listOutputs, "sOutcome", "byte-identical"),
        "iComparisonsPassed":fiCount(listOutputs, "sOutcome", "comparisons passed"), "iFailed":fiCount(listOutputs, "sOutcome", S_FAILED),
        "iInsufficientEvidence":fiCount(listOutputs, "sOutcome", "insufficient evidence"), "iNotGraded":fiCount(listOutputs, "sOutcome", "not graded"),
        "iCarried":fiCount(listOutputs, "sOutcome", "carried"), "iStepLevelPassed":iPassed, "iStepLevelFailed":iFailed, "iStepLevelLackingEvidence":listStepChecks.len() - iPassed - iFailed})
}

fn fsRenderTally(jsonTally: &Value) -> String {
    if jsonTally["iNotGraded"] != 0 { return format!("Tally: {} regenerated outputs not graded; {} carried as given.", jsonTally["iNotGraded"], jsonTally["iCarried"]); }
    format!("Tally: {} regenerated outputs: {} byte-identical, {} comparisons passed, {} failed, {} not enough evidence; {} carried as given; step-level checks: {} passed, {} failed, {} without evidence.",
        jsonTally["iOutputsGraded"], jsonTally["iByteIdentical"], jsonTally["iComparisonsPassed"], jsonTally["iFailed"], jsonTally["iInsufficientEvidence"], jsonTally["iCarried"],
        jsonTally["iStepLevelPassed"], jsonTally["iStepLevelFailed"], jsonTally["iStepLevelLackingEvidence"])
}

/// Grade a rerun and write the whole report. Damaged observations are an error and never
/// a grade.
pub(crate) fn fjsonGradeRerun(jsonPlan: &Value, jsonSeen: &Value) -> Result<Value, String> {
    let listCommands = flistDescribeCommands(jsonPlan, fdictRequire(jsonSeen, "dictInvocations")?)?;
    let dictCommands: BTreeMap<&str, &Value> = listCommands.iter().filter_map(|jsonCommand| Some((jsonCommand["sInvocationId"].as_str()?, jsonCommand))).collect();
    let (listSteps, listSets) = (flistRequire(jsonPlan, "listSteps")?, flistRequire(jsonSeen, "listStandardSets")?);
    if jsonSeen["sManifestState"] == "read" && flistNamePlannedStandards(listSteps)? != flistNameStandards(listSets) { return Err("the standards files are not the planned ones".into()); }
    let (mut listChecks, mut listStepChecks, mut dictSections) = (Vec::new(), Vec::new(), BTreeMap::new());
    for jsonStep in listSteps {
        let (listExpected, listOthers) = ftJudgeStepTests(jsonStep, listSets, &dictCommands)?;
        listChecks.extend(listExpected);
        listStepChecks.extend(listOthers);
        if dictSections.insert(fsRequireText(jsonStep, "sStepLabel")?, fjsonDescribeSections(jsonStep, &dictCommands)?).is_some() { return Err("the plan names a step twice".into()); }
    }
    for jsonSet in listSets {
        if jsonSet["sReadState"] == "unparsable" {
            listStepChecks.push(json!({"sStepLabel":jsonSet["sStepLabel"], "sCheck":format!("standards file {}", fsRequireText(jsonSet, "sStandardsPath")?), "sOutcome":S_DID_NOT_ASSERT,
                "sReason":format!("the standards file could not be read: {}", fsRequireText(jsonSet, "sReadDetail")?)}));
        }
    }
    let mut jsonIntegrity = json!(fdictRequire(jsonSeen, "dictIntegrity")?);
    let bUnchanged = !fbIsBlank(&jsonIntegrity) && fbKeptInputs(&jsonIntegrity)?;
    jsonIntegrity["bInputsUnchanged"] = json!(bUnchanged);
    let bGrade = bUnchanged && fsFindWhyNotRun(jsonSeen)?.is_empty();
    let mut listOutputs = Vec::new();
    for jsonOutput in flistDescribeOutputs(jsonPlan, fdictRequire(jsonSeen, "dictOutputs")?)? { listOutputs.push(fjsonGradeListedOutput(jsonOutput, &dictSections, &listChecks, bGrade)?); }
    for jsonCheck in &listChecks {
        if listOutputs.iter().any(|jsonOutput| jsonOutput["sRole"] == "output" && jsonOutput["sPath"] == jsonCheck["sTargetPath"]) { continue; }
        listStepChecks.push(json!({"sStepLabel":jsonCheck["sStepLabel"], "sCheck":format!("{}::{}", fsRequireText(jsonCheck, "sTestPath")?, fsRequireText(jsonCheck, "sTestcaseName")?), "sOutcome":jsonCheck["sOutcome"], "sReason":jsonCheck["sReason"]}));
    }
    let (sVerdict, sSentence) = ftDecideVerdict(jsonSeen, &jsonIntegrity, &listOutputs, &listStepChecks)?;
    let jsonTally = fjsonCountOutcomes(&listOutputs, &listStepChecks);
    let iExitCode = match sVerdict { "byte-identical" | "comparisons-passed" => 0, "not-reproduced" => 1, "inputs-changed" => 3, "insufficient-evidence" => 5, _ => 4 };
    Ok(json!({"iSchemaVersion":1, "sComparisonPolicy":S_RULES, "sComparisonPolicySource":fsRequireText(jsonSeen, "sComparisonPolicySource")?, "sManifestState":jsonSeen["sManifestState"],
        "sLedgerState":jsonSeen["sLedgerState"], "dictIntegrity":jsonIntegrity, "listInvocations":listCommands, "listStandardSets":listSets, "listOutputs":listOutputs, "listStepLevelChecks":listStepChecks,
        "dictContexts":fdictRequire(jsonSeen, "dictContexts")?, "sTallyRendered":fsRenderTally(&jsonTally), "dictTally":jsonTally, "sVerdict":sVerdict, "sVerdictRendered":sSentence, "iExitCode":iExitCode}))
}

/// List the parts of a report that do not follow from what the report says was observed.
/// A report under other rules, or one that cannot be graded again, is an error.
pub(crate) fn flistFindReportConflicts(jsonReport: &Value, jsonPlan: &Value) -> Result<Vec<String>, String> {
    if jsonReport["sComparisonPolicy"] != S_RULES { return Err(format!("this project was assessed under {}, which this version of vaibify does not include; upgrade vaibify.", jsonReport["sComparisonPolicy"].as_str().unwrap_or("no named rules"))); }
    let mut jsonSeen = json!({"dictInvocations":{}, "dictOutputs":{}});
    for sField in ["sComparisonPolicySource", "sManifestState", "sLedgerState", "dictIntegrity", "listStandardSets", "dictContexts"] { jsonSeen[sField] = jsonReport[sField].clone(); }
    for (sFrom, sName, sTo) in [("listInvocations", "sInvocationId", "dictInvocations"), ("listOutputs", "sPath", "dictOutputs")] {
        for jsonEntry in flistRequire(jsonReport, sFrom)? { jsonSeen[sTo][fsRequireText(jsonEntry, sName)?] = jsonEntry.clone(); }
    }
    let jsonAgain = fjsonGradeRerun(jsonPlan, &jsonSeen)?;
    let setFields: BTreeSet<&String> = jsonReport.as_object().into_iter().chain(jsonAgain.as_object()).flat_map(Map::keys).collect();
    Ok(setFields.into_iter().filter(|sField| jsonReport.get(sField.as_str()) != jsonAgain.get(sField.as_str())).cloned().collect())
}

#[cfg(test)]
mod tests {
    use super::*;

    const S_BENCHMARK: &str = "test_quantitative_benchmark[mean]";

    /// A step that writes a data file and a figure, with one published comparison of the data.
    fn fjsonMakePlan() -> Value {
        json!({"listCarriedPaths":["given.csv"], "listSteps":[{"sStepLabel":"A01", "listStandardSets":[{"sCategory":"quantitative", "sStandardsPath":"One/tests/s.json", "sTestPath":"One/tests/test_quantitative.py"}], "listDataInvocations":["d"], "listPlotInvocations":["p"], "dictTestGroups":{"quantitative":["q"], "integrity":["i"]},
            "listOutputs":[{"sPath":"One/a.csv", "sSection":"data", "sKind":"data"}, {"sPath":"One/f.png", "sSection":"plot", "sKind":"raster"}]}]})
    }

    fn fjsonMakeSeen() -> Value {
        let fjsonCommand = |sState: &str, jsonTests: Value| json!({"iExitStatus":0, "sReportState":sState, "sReportDetail":"", "listTestcases":jsonTests});
        json!({"sComparisonPolicySource":"recorded", "sManifestState":"read", "sLedgerState":"read", "dictIntegrity":{"listChangedInputs":[], "listMissingInputs":[], "bManifestMoved":false}, "dictContexts":{},
            "dictInvocations":{"d":fjsonCommand("none expected", json!([])), "p":fjsonCommand("none expected", json!([])), "i":fjsonCommand("read", json!([{"sClassname":"tests.test_integrity", "sName":"own", "sResult":"passed"}])),
                "q":fjsonCommand("read", json!([{"sClassname":"tests.test_quantitative", "sName":S_BENCHMARK, "sResult":"passed"}]))},
            "listStandardSets":[{"sStepLabel":"A01", "sCategory":"quantitative", "sStandardsPath":"One/tests/s.json", "sTestPath":"One/tests/test_quantitative.py", "sReadState":"read", "sReadDetail":"", "listEntries":[{"sCheckName":"mean", "sTargetFile":"a.csv"}]}],
            "dictOutputs":{"One/a.csv":{"sExpectedSha256":"1", "sObservedSha256":"1", "dictImageCheck":null}, "One/f.png":{"sExpectedSha256":"2", "sObservedSha256":"2", "dictImageCheck":null}, "given.csv":{"sExpectedSha256":"3", "sObservedSha256":"3", "dictImageCheck":null}}})
    }

    /// Grade the sample rerun after changing one observation.
    fn fjsonGradeWith(sPointer: &str, jsonValue: Value) -> Value {
        let mut jsonSeen = fjsonMakeSeen();
        *jsonSeen.pointer_mut(sPointer).unwrap() = jsonValue;
        fjsonGradeRerun(&fjsonMakePlan(), &jsonSeen).unwrap()
    }

    #[test]
    fn fnGradeInOrderOfPrecedence() {
        for (sPointer, jsonValue, sVerdict, iExit) in [
            ("/sLedgerState", json!("read"), "byte-identical", 0), ("/dictOutputs/One~1a.csv/sObservedSha256", json!("9"), "comparisons-passed", 0),
            ("/dictInvocations/q/listTestcases/0/sResult", json!("failed"), "not-reproduced", 1), ("/dictInvocations/d/iExitStatus", json!(2), "not-reproduced", 1),
            ("/dictOutputs/One~1a.csv/sObservedSha256", Value::Null, "not-reproduced", 1), ("/dictIntegrity/listChangedInputs", json!(["x"]), "inputs-changed", 3),
            ("/dictIntegrity/listMissingInputs", json!(["x"]), "inputs-changed", 3), ("/dictIntegrity/bManifestMoved", json!(true), "inputs-changed", 3), ("/dictIntegrity", json!({}), "inputs-changed", 3),
            ("/sManifestState", json!("missing"), "could-not-run", 4), ("/sLedgerState", json!("malformed: x"), "could-not-run", 4), ("/sLedgerState", json!("absent"), "could-not-run", 4), ("/dictOutputs", json!({}), "could-not-run", 4),
            ("/dictOutputs/One~1f.png/sObservedSha256", json!("9"), "insufficient-evidence", 5), ("/dictInvocations/q/iExitStatus", json!(null), "insufficient-evidence", 5),
            ("/dictInvocations/q/sReportState", json!("absent"), "insufficient-evidence", 5), ("/dictInvocations/i/iExitStatus", json!(2), "insufficient-evidence", 5), ("/listStandardSets/0/sReadState", json!("unparsable"), "insufficient-evidence", 5),
        ] {
            let jsonReport = fjsonGradeWith(sPointer, jsonValue.clone());
            assert_eq!((&jsonReport["sVerdict"], &jsonReport["iExitCode"]), (&json!(sVerdict), &json!(iExit)), "{sPointer} {jsonValue}: {jsonReport}");
        }
        assert_eq!(fjsonGradeWith("/dictOutputs/One~1a.csv/sObservedSha256", json!("9"))["sVerdictRendered"], "Reproduced: published comparisons passed; 1 of 2 files differ in their bytes");
    }

    #[test]
    fn fnJudgeAChangedFigureByItsPixels() {
        for (iChange, sOutcome) in [(1, "comparisons passed"), (2, "comparisons passed"), (3, "insufficient evidence")] {
            let jsonOutput = json!({"sKind":"raster", "dictImageCheck":{"bRan":true, "iLargestLevelChange":iChange}});
            assert_eq!(ftGradeChangedFile(&jsonOutput, 0).unwrap().0, sOutcome, "{iChange}");
        }
        assert_eq!(ftGradeChangedFile(&json!({"sKind":"raster", "dictImageCheck":{"bRan":false, "sReason":"why"}}), 5).unwrap(), ("insufficient evidence", "why".into()));
        assert_eq!(ftGradeChangedFile(&json!({"sKind":"vector"}), 5).unwrap().0, "insufficient evidence");
        assert_eq!((ftGradeChangedFile(&json!({"sKind":"data"}), 0).unwrap().0, ftGradeChangedFile(&json!({"sKind":"data"}), 1).unwrap().0), ("insufficient evidence", "comparisons passed"));
    }

    #[test]
    fn fnCountOnlyTheChecksOfTheirOwnStepAndKind() {
        let jsonTest = json!({"sClassname":"tests.test_quantitative", "sName":S_BENCHMARK, "sResult":"passed"});
        let mut jsonSeen = fjsonMakeSeen();
        jsonSeen["dictInvocations"]["q"]["listTestcases"] = json!([]);
        jsonSeen["dictInvocations"]["i"]["listTestcases"] = json!([jsonTest]);
        let jsonReport = fjsonGradeRerun(&fjsonMakePlan(), &jsonSeen).unwrap();
        assert_eq!((&jsonReport["sVerdict"], &jsonReport["listOutputs"][0]["listAgreementChecks"][0]["sReason"]), (&json!("insufficient-evidence"), &json!("absent from the reports of q")));
        let mut jsonFailed = jsonTest.clone();
        jsonFailed["sResult"] = json!("failed");
        assert_eq!(fjsonGradeWith("/dictInvocations/q/listTestcases", json!([jsonFailed, jsonTest]))["sVerdict"], "not-reproduced");
        let jsonEntry = json!({"sCheckName":"mean", "sTargetFile":"a.csv"});
        assert_eq!(fjsonGradeWith("/listStandardSets/0/listEntries", json!([jsonEntry, jsonEntry]))["sVerdict"], "insufficient-evidence");
        let jsonStray = fjsonGradeWith("/listStandardSets/0/listEntries/0/sTargetFile", json!("../../x.csv"));
        assert_eq!((&jsonStray["listOutputs"][0]["listAgreementChecks"], &jsonStray["listStepLevelChecks"][1]["sOutcome"]), (&json!([]), &json!("passed")), "{jsonStray}");
    }

    #[test]
    fn fnMatchTestFilesAndTargets() {
        for (sClass, bExpected) in [("One.tests.test_x", true), ("tests.test_x", true), ("test_x", true), ("st_x", false), ("", false), ("Two.tests.test_x", false)] { assert_eq!(fbNamesTestFile(sClass, "One/tests/test_x.py"), bExpected, "{sClass}"); }
        for (sTest, sTarget, sExpected) in [("One/tests/t.py", "a", "One/a"), ("One/tests/t.py", "../b/a", "b/a"), ("One/tests/t.py", "../../a", ""), ("One/tests/t.py", "/a", ""), ("One/tests/t.py", "", ""), ("tests/t.py", "a", "a")] {
            assert_eq!(fsResolveTarget(sTest, sTarget), sExpected, "{sTest} {sTarget}");
        }
    }

    #[test]
    fn fnRefuseDamagedObservations() {
        for (sPointer, jsonValue) in [("/dictInvocations/q/listTestcases/0/sResult", json!("fine")), ("/dictInvocations/d/iExitStatus", json!("0")), ("/dictInvocations/d", json!({})), ("/sLedgerState", json!("odd")),
            ("/listStandardSets/0/sReadState", json!("odd")), ("/listStandardSets/0/sStepLabel", json!("A09")), ("/listStandardSets", json!([])), ("/listStandardSets/0/sCategory", json!("integrity")), ("/listStandardSets/0/sStandardsPath", json!("x")), ("/listStandardSets/0/sTestPath", json!("x")), ("/dictInvocations/i/sReportState", json!("odd")), ("/dictOutputs/One~1a.csv", json!({"sExpectedSha256":"1"})), ("/dictIntegrity/listChangedInputs", Value::Null), ("/dictIntegrity/listMissingInputs", Value::Null), ("/dictIntegrity/bManifestMoved", Value::Null),
            ("/dictOutputs/One~1a.csv", json!({"sExpectedSha256":"", "sObservedSha256":"", "dictImageCheck":null})), ("/dictOutputs/One~1f.png", json!({"sExpectedSha256":"1", "sObservedSha256":"2", "dictImageCheck":{"bRan":true}}))] {
            let mut jsonSeen = fjsonMakeSeen();
            *jsonSeen.pointer_mut(sPointer).unwrap() = jsonValue;
            assert!(fjsonGradeRerun(&fjsonMakePlan(), &jsonSeen).is_err(), "{sPointer}");
        }
        for sField in ["listDataInvocations", "listPlotInvocations", "listStandardSets"] {
            let mut jsonShort = fjsonMakePlan();
            let _ = jsonShort["listSteps"][0].as_object_mut().unwrap().remove(sField);
            assert!(fjsonGradeRerun(&jsonShort, &fjsonMakeSeen()).is_err(), "{sField}");
        }
        let mut jsonPlan = fjsonMakePlan();
        jsonPlan["listSteps"][0]["listPlotInvocations"] = json!(["d"]);
        assert!(fjsonGradeRerun(&jsonPlan, &fjsonMakeSeen()).is_err());
    }

    #[test]
    fn fnFindWhatAReportCannotSupport() {
        let mut jsonReport = fjsonGradeWith("/dictOutputs/One~1f.png/sObservedSha256", json!("9"));
        assert_eq!(flistFindReportConflicts(&jsonReport, &fjsonMakePlan()).unwrap(), Vec::<String>::new());
        jsonReport["sVerdict"] = json!("byte-identical");
        jsonReport["sExtra"] = json!(1);
        assert_eq!(flistFindReportConflicts(&jsonReport, &fjsonMakePlan()).unwrap(), ["sExtra", "sVerdict"]);
        jsonReport["sComparisonPolicy"] = json!("comparison-v2");
        assert!(flistFindReportConflicts(&jsonReport, &fjsonMakePlan()).unwrap_err().contains("comparison-v2"));
    }
}
