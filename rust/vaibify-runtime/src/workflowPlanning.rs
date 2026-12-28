//! Read-only normalized workflow planning, without execution or path access.
#![forbid(unsafe_code)]

use std::collections::{BTreeMap, BTreeSet};
use serde_json::{json, Value};
use vaibify_domain::workflowDependencies::flistCreateReverseTopologicalOrder;
use vaibify_domain::pythonWhitespace::fbIsPythonWhitespace;

pub const I_MAX_WORKFLOW_INPUT_BYTES: usize = 65536;

const SA_REFERENCE_FIELDS: [&str; 8] = [
    "saDataCommands", "saPlotCommands", "saTestCommands", "saOutputDataFiles",
    "saPlotFiles", "saDependencies", "saSetupCommands", "saCommands",
];

fn flistReadFieldStrings(jsonStep: &Value, sField: &str) -> Result<Vec<String>, String> {
    let Some(jsonField) = jsonStep.get(sField) else { return Ok(Vec::new()); };
    let listValues = jsonField.as_array()
        .ok_or_else(|| format!("{sField} must be an array of strings"))?;
    listValues.iter().map(|jsonValue| jsonValue.as_str().map(String::from)
        .ok_or_else(|| format!("{sField} must be an array of strings"))).collect()
}

fn fsReadStepString(jsonStep: &Value, sField: &str) -> Result<String, String> {
    match jsonStep.get(sField) {
        None => Ok(String::new()),
        Some(jsonValue) => jsonValue.as_str().map(String::from)
            .ok_or_else(|| format!("{sField} must be a string")),
    }
}

fn flistReadPositionalReferences(sText: &str, iStepCount: usize) -> Result<Vec<usize>, String> {
    let mut listIndices = Vec::new();
    let mut iCursor = 0;
    while let Some(iOffset) = sText[iCursor..].find("{Step") {
        let iStart = iCursor + iOffset + 5;
        let sTail = &sText[iStart..];
        let iDigits = sTail.bytes().take_while(|iByte| iByte.is_ascii_digit()).count();
        if iDigits == 0 || sTail.as_bytes().get(iDigits) != Some(&b'.') {
            return Err(String::from("positional references require positive ASCII indices"));
        }
        let iNumber = sTail[..iDigits].parse::<usize>()
            .map_err(|_| String::from("positional reference is outside the candidate integer range"))?;
        if iNumber == 0 || iNumber > iStepCount {
            return Err(String::from("positional reference must name an existing positive step"));
        }
        listIndices.push(iNumber - 1);
        iCursor = iStart + iDigits + 1;
    }
    Ok(listIndices)
}

fn flistReadSymbolicReferences(sText: &str, dictIds: &BTreeMap<String, usize>) -> Vec<usize> {
    let mut listIndices = Vec::new();
    let mut iCursor = 0;
    while let Some(iOffset) = sText[iCursor..].find("{step:") {
        let iStart = iCursor + iOffset + 6;
        iCursor = iStart;
        for (iLength, sCharacter) in sText[iStart..].char_indices() {
            if sCharacter == '.' {
                if iLength > 0 {
                    if let Some(&iIndex) = dictIds.get(&sText[iStart..iStart + iLength]) {
                        listIndices.push(iIndex);
                    }
                    iCursor = iStart + iLength + 1;
                }
                break;
            }
            if sCharacter == '}' || fbIsPythonWhitespace(sCharacter as u32) {
                break;
            }
        }
    }
    listIndices
}

fn fsNormalizePath(sPath: &str) -> Result<String, String> {
    if sPath.len() > 4096 {
        return Err(String::from("workflow paths must fit the candidate 4096-byte limit"));
    }
    if sPath.starts_with("//") && !sPath.starts_with("///") {
        return Err(String::from("double-leading-slash paths are outside the normalized contract"));
    }
    let bAbsolute = sPath.starts_with('/');
    let mut listParts = Vec::new();
    for sPart in sPath.split('/') {
        match sPart {
            "" | "." => {},
            ".." if listParts.last().is_some_and(|sLast| *sLast != "..") => { let _ = listParts.pop(); },
            ".." if bAbsolute => {},
            _ => listParts.push(sPart),
        }
    }
    let sJoined = listParts.join("/");
    Ok(if bAbsolute { format!("/{sJoined}") }
        else if sJoined.is_empty() { String::from(".") } else { sJoined })
}

fn fnInsertEdge(setEdges: &mut BTreeSet<(usize, usize)>, iUpstream: usize, iDownstream: usize) -> Result<(), String> {
    let _ = setEdges.insert((iUpstream, iDownstream));
    if setEdges.len() > 4096 {
        return Err(String::from("dependency relation exceeds the candidate 4096-edge limit"));
    }
    Ok(())
}

fn fnCollectImplicitEdges(listSteps: &[Value], dictDirectories: &BTreeMap<String, usize>,
    setEdges: &mut BTreeSet<(usize, usize)>) -> Result<(), String> {
    for (iProducer, jsonStep) in listSteps.iter().enumerate() {
        let sDirectory = fsReadStepString(jsonStep, "sDirectory")?;
        if sDirectory.is_empty() { continue; }
        for sField in ["saOutputDataFiles", "saPlotFiles"] {
            for sFile in flistReadFieldStrings(jsonStep, sField)? {
                if sFile.len() > 4096 {
                    return Err(String::from("workflow paths must fit the candidate 4096-byte limit"));
                }
                if sFile.contains('{') { continue; }
                let sJoined = if sFile.starts_with('/') { sFile }
                    else { format!("{sDirectory}/{sFile}") };
                let mut sCandidate = fsNormalizePath(&sJoined)?;
                loop {
                    if let Some(&iConsumer) = dictDirectories.get(&sCandidate) {
                        if iConsumer > iProducer { fnInsertEdge(setEdges, iProducer, iConsumer)?; }
                    }
                    if sCandidate == "/" { break; }
                    sCandidate = match sCandidate.rsplit_once('/') {
                        Some(("", _)) => String::from("/"),
                        Some((sParent, _)) => String::from(sParent),
                        None => break,
                    };
                    if sCandidate == "/" { break; }
                }
            }
        }
    }
    Ok(())
}

pub fn fjsonPlanWorkflow(jsonWorkflow: &Value) -> Result<Value, String> {
    if !jsonWorkflow.is_object() {
        return Err(String::from("workflow must be a JSON object"));
    }
    let listSteps = jsonWorkflow.get("listSteps").and_then(Value::as_array)
        .ok_or_else(|| String::from("listSteps must be an array of step objects"))?;
    if listSteps.len() > 256 {
        return Err(String::from("workflow exceeds the candidate 256-step limit"));
    }
    let mut dictIds = BTreeMap::new();
    let mut dictDirectories = BTreeMap::new();
    for (iIndex, jsonStep) in listSteps.iter().enumerate() {
        if !jsonStep.is_object() { return Err(String::from("each step must be a JSON object")); }
        let sId = fsReadStepString(jsonStep, "sStepId")?;
        if !sId.is_empty() { let _ = dictIds.insert(sId, iIndex); }
        let sDirectory = fsReadStepString(jsonStep, "sDirectory")?;
        if !sDirectory.is_empty() {
            dictDirectories.entry(fsNormalizePath(&sDirectory)?).or_insert(iIndex);
        }
        for sField in SA_REFERENCE_FIELDS { let _ = flistReadFieldStrings(jsonStep, sField)?; }
    }
    let mut setEdges = BTreeSet::new();
    for (iDownstream, jsonStep) in listSteps.iter().enumerate() {
        for sField in SA_REFERENCE_FIELDS {
            for sText in flistReadFieldStrings(jsonStep, sField)? {
                let mut listUpstream = flistReadPositionalReferences(&sText, listSteps.len())?;
                listUpstream.extend(flistReadSymbolicReferences(&sText, &dictIds));
                for iUpstream in listUpstream { fnInsertEdge(&mut setEdges, iUpstream, iDownstream)?; }
            }
        }
    }
    fnCollectImplicitEdges(listSteps, &dictDirectories, &mut setEdges)?;
    let mut listChildren = vec![Vec::new(); listSteps.len()];
    let listEdges: Vec<[usize; 2]> = setEdges.iter().map(|&(iUpstream, iDownstream)| {
        listChildren[iUpstream].push(iDownstream);
        [iUpstream, iDownstream]
    }).collect();
    let listOrder = flistCreateReverseTopologicalOrder(&listChildren);
    Ok(json!({"iStepCount": listSteps.len(), "listEdges": listEdges,
        "listReverseOrder": listOrder,
        "sOrderPolicy": "ascending-adjacency-kahn-fifo-reversed"}))
}

pub fn fsPlanWorkflowText(sWorkflow: &str) -> Result<String, String> {
    if sWorkflow.len() > I_MAX_WORKFLOW_INPUT_BYTES {
        return Err(String::from("workflow input exceeds the candidate 65536-byte limit"));
    }
    let jsonWorkflow: Value = serde_json::from_str(sWorkflow)
        .map_err(|_| String::from("workflow input must be one valid JSON value"))?;
    fjsonPlanWorkflow(&jsonWorkflow).map(|jsonPlan| jsonPlan.to_string())
}

// Declared output tokens are names only; this layer never opens a path.
fn fsReadPlainOutputTokenStem(sOutputFile: &str) -> String {
    let sNormalized = sOutputFile.replace('\\', "/");
    let sBasename = sNormalized.rsplit('/').next().unwrap_or("");
    match sBasename.rfind('.') {
        Some(iDot) if sBasename[..iDot].chars().any(|sCharacter| sCharacter != '.') => {
            sBasename[..iDot].to_string()
        }
        _ => sBasename.to_string(),
    }
}

fn fsReadQualifiedOutputTokenStem(sOutputFile: &str, sStem: &str, bFullDirectory: bool) -> String {
    let sNormalized = sOutputFile.replace('\\', "/");
    let sDirectory = sNormalized.rfind('/').map(|iSlash| {
        let sPrefix = &sNormalized[..=iSlash];
        if sPrefix.chars().all(|sCharacter| sCharacter == '/') { sPrefix }
        else { sPrefix.trim_end_matches('/') }
    }).unwrap_or("");
    let sQualifier = if bFullDirectory { sDirectory }
        else { sDirectory.split('/').next().unwrap_or("") };
    let sCandidate = if sQualifier.is_empty() { sStem.to_string() }
        else { format!("{sQualifier}_{sStem}") };
    sCandidate.chars().map(|sCharacter| {
        if sCharacter.is_ascii_alphanumeric() || sCharacter == '_' { sCharacter } else { '_' }
    }).collect()
}

/// Preserve Python mapping insertion order and final values, including residual collisions.
pub fn flistCreateOutputStemEntries(saOutputFiles: &[String]) -> Vec<(String, String)> {
    let listStems: Vec<String> = saOutputFiles.iter()
        .map(|sOutput| fsReadPlainOutputTokenStem(sOutput)).collect();
    let mut dictStemCounts = BTreeMap::new();
    for sStem in &listStems { *dictStemCounts.entry(sStem.as_str()).or_insert(0usize) += 1; }
    let listQualified: Vec<String> = saOutputFiles.iter().zip(&listStems)
        .map(|(sOutput, sStem)| fsReadQualifiedOutputTokenStem(sOutput, sStem, false)).collect();
    let mut dictQualifiedCounts = BTreeMap::new();
    for (sStem, sQualified) in listStems.iter().zip(&listQualified) {
        if dictStemCounts[sStem.as_str()] > 1 {
            *dictQualifiedCounts.entry(sQualified.as_str()).or_insert(0usize) += 1;
        }
    }
    let mut listEntries: Vec<(String, String)> = Vec::new();
    let mut dictEntryIndices: BTreeMap<String, usize> = BTreeMap::new();
    for (iIndex, sOutput) in saOutputFiles.iter().enumerate() {
        let sStem = &listStems[iIndex];
        let sKey = if dictStemCounts[sStem.as_str()] <= 1 { sStem.clone() }
            else if dictQualifiedCounts[listQualified[iIndex].as_str()] > 1 {
                fsReadQualifiedOutputTokenStem(sOutput, sStem, true)
            } else { listQualified[iIndex].clone() };
        if let Some(&iEntry) = dictEntryIndices.get(&sKey) {
            listEntries[iEntry].1 = sOutput.clone();
        } else {
            let _ = dictEntryIndices.insert(sKey.clone(), listEntries.len());
            listEntries.push((sKey, sOutput.clone()));
        }
    }
    listEntries
}

/// Read only normalized JSON step/output shapes; this does not validate workflow identity or paths.
pub fn flistCreateOutputProducerEntries(jsonWorkflow: &Value) -> Result<Vec<(String, usize)>, String> {
    let dictWorkflow = jsonWorkflow.as_object().ok_or("UnsupportedWorkflowObject")?;
    let listSteps = dictWorkflow.get("listSteps").and_then(Value::as_array)
        .ok_or("UnsupportedStepsArray")?;
    let mut listEntries: Vec<(String, usize)> = Vec::new();
    let mut dictEntryIndices: BTreeMap<String, usize> = BTreeMap::new();
    for (iIndex, jsonStep) in listSteps.iter().enumerate() {
        let dictStep = jsonStep.as_object().ok_or("UnsupportedStepObject")?;
        let sStepId = match dictStep.get("sStepId") {
            None | Some(Value::Null) => "",
            Some(Value::String(sValue)) => sValue.as_str(),
            _ => return Err("UnsupportedStepId".into()),
        };
        let mut saOutputs = flistReadFieldStrings(jsonStep, "saOutputDataFiles")?;
        saOutputs.extend(flistReadFieldStrings(jsonStep, "saPlotFiles")?);
        for (sStem, _) in flistCreateOutputStemEntries(&saOutputs) {
            let mut saKeys = vec![format!("Step{:02}.{sStem}", iIndex + 1)];
            if !sStepId.is_empty() { saKeys.push(format!("step:{sStepId}.{sStem}")); }
            for sKey in saKeys {
                if let Some(&iEntry) = dictEntryIndices.get(&sKey) {
                    listEntries[iEntry].1 = iIndex + 1;
                } else {
                    let _ = dictEntryIndices.insert(sKey.clone(), listEntries.len());
                    listEntries.push((sKey, iIndex + 1));
                }
            }
        }
    }
    Ok(listEntries)
}

/// Resolve ordered test groups without executing commands or assigning status.
/// Only exact structured-command mirrors are removed from the legacy group.
pub fn flistCreateTestCommandGroups(jsonStep: &Value) -> Result<Vec<(String, Vec<String>)>, String> {
    if !jsonStep.is_object() { return Err(String::from("step must be an object")); }
    let optionaljsonTests = jsonStep.get("dictTests");
    if optionaljsonTests.is_some_and(|jsonTests| !jsonTests.is_object()) {
        return Err(String::from("dictTests must be an object"));
    }
    let mut listGroups = Vec::new();
    let mut setStructured = BTreeSet::new();
    for sCategory in ["dictIntegrity", "dictQualitative", "dictQuantitative"] {
        let Some(jsonCategory) = optionaljsonTests.and_then(|jsonTests| jsonTests.get(sCategory)) else {
            continue;
        };
        if !jsonCategory.is_object() {
            return Err(format!("{sCategory} must be an object"));
        }
        let saCommands = flistReadFieldStrings(jsonCategory, "saCommands")
            .map_err(|sError| format!("{sCategory}.{sError}"))?;
        if !saCommands.is_empty() {
            setStructured.extend(saCommands.iter().cloned());
            listGroups.push((String::from(sCategory), saCommands));
        }
    }
    let saExtra: Vec<String> = flistReadFieldStrings(jsonStep, "saTestCommands")?.into_iter()
        .filter(|sCommand| !setStructured.contains(sCommand)).collect();
    if !saExtra.is_empty() { listGroups.push((String::from("legacy"), saExtra)); }
    Ok(listGroups)
}

/// Flatten the same ordered plan; an empty plan does not report a test verdict.
pub fn flistResolveTestCommands(jsonStep: &Value) -> Result<Vec<String>, String> {
    Ok(flistCreateTestCommandGroups(jsonStep)?.into_iter()
        .flat_map(|(_, saCommands)| saCommands).collect())
}

fn fdictReadWorkflowVariables(jsonVariables: &Value) -> Result<BTreeMap<String, String>, String> {
    let dictValues = jsonVariables.as_object()
        .ok_or("workflow variables must be an object of strings")?;
    dictValues.iter().map(|(sKey, jsonValue)| {
        jsonValue.as_str().map(|sValue| (sKey.clone(), sValue.to_string()))
            .ok_or_else(|| String::from("workflow variables must be an object of strings"))
    }).collect()
}

fn fsSubstituteWorkflowVariables(sTemplate: &str, dictVariables: &BTreeMap<String, String>) -> String {
    let mut sResolved = String::new();
    let mut iCursor = 0;
    while let Some(iOffset) = sTemplate[iCursor..].find('{') {
        let iOpening = iCursor + iOffset;
        sResolved.push_str(&sTemplate[iCursor..iOpening]);
        let Some(iOffset) = sTemplate[iOpening + 1..].find('}') else {
            sResolved.push_str(&sTemplate[iOpening..]);
            return sResolved;
        };
        let iClosing = iOpening + 1 + iOffset;
        let sKey = &sTemplate[iOpening + 1..iClosing];
        if !sKey.is_empty() {
            if let Some(sValue) = dictVariables.get(sKey) { sResolved.push_str(sValue); }
            else { sResolved.push_str(&sTemplate[iOpening..=iClosing]); }
        } else { sResolved.push_str("{}"); }
        iCursor = iClosing + 1;
    }
    sResolved.push_str(&sTemplate[iCursor..]);
    sResolved
}

/// Substitute one pass of nonempty brace tokens; unknown tokens remain literal.
/// Strings are data: this neither quotes commands nor admits filesystem paths.
pub fn fsResolveWorkflowVariables(sTemplate: &str, jsonVariables: &Value) -> Result<String, String> {
    let dictVariables = fdictReadWorkflowVariables(jsonVariables)?;
    Ok(fsSubstituteWorkflowVariables(sTemplate, &dictVariables))
}

fn fsJoinWorkflowOutputPath(sFile: &str, sDirectory: &str, dictVariables: &BTreeMap<String, String>) -> String {
    if sFile.starts_with('/') { return sFile.to_string(); }
    let sDirectory = fsSubstituteWorkflowVariables(sDirectory, dictVariables);
    let mut sPath = dictVariables.get("sRepoRoot").cloned().unwrap_or_default();
    for sPart in [sDirectory.as_str(), sFile] {
        if sPart.starts_with('/') { sPath = sPart.to_string(); }
        else {
            if !sPath.is_empty() && !sPath.ends_with('/') { sPath.push('/'); }
            sPath.push_str(sPart);
        }
    }
    sPath
}

/// Project original output stems onto substituted POSIX path text.
/// Object values match the normalized Python contract; key iteration order is not promised.
pub fn fjsonCreateStepOutputVariables(jsonWorkflow: &Value, jsonVariables: &Value) -> Result<Value, String> {
    let dictWorkflow = jsonWorkflow.as_object().ok_or("UnsupportedWorkflowObject")?;
    let listSteps = dictWorkflow.get("listSteps").and_then(Value::as_array)
        .ok_or("UnsupportedStepsArray")?;
    let dictVariables = fdictReadWorkflowVariables(jsonVariables)?;
    let mut dictStepVariables = BTreeMap::new();
    for (iIndex, jsonStep) in listSteps.iter().enumerate() {
        let dictStep = jsonStep.as_object().ok_or("UnsupportedStepObject")?;
        let sDirectory = fsReadStepString(jsonStep, "sDirectory")?;
        let sStepId = match dictStep.get("sStepId") {
            None | Some(Value::Null) => "",
            Some(Value::String(sValue)) => sValue.as_str(),
            _ => return Err("UnsupportedStepId".into()),
        };
        let mut saOutputs = flistReadFieldStrings(jsonStep, "saOutputDataFiles")?;
        saOutputs.extend(flistReadFieldStrings(jsonStep, "saPlotFiles")?);
        for (sStem, sOutput) in flistCreateOutputStemEntries(&saOutputs) {
            let sFile = fsSubstituteWorkflowVariables(&sOutput, &dictVariables);
            let sPath = fsJoinWorkflowOutputPath(&sFile, &sDirectory, &dictVariables);
            let _ = dictStepVariables.insert(format!("Step{:02}.{sStem}", iIndex + 1), sPath.clone());
            if !sStepId.is_empty() {
                let _ = dictStepVariables.insert(format!("step:{sStepId}.{sStem}"), sPath);
            }
        }
    }
    Ok(json!(dictStepVariables))
}

pub fn fsNormalizePosixPathText(sPath: &str) -> String {
    let iLeadingSlashes = if sPath.starts_with("//") && !sPath.starts_with("///") { 2 }
        else if sPath.starts_with('/') { 1 } else { 0 };
    let mut listParts = Vec::new();
    for sPart in sPath.split('/') {
        match sPart {
            "" | "." => {},
            ".." if listParts.last().is_some_and(|sLast| *sLast != "..") => {
                let _ = listParts.pop();
            },
            ".." if iLeadingSlashes != 0 => {},
            _ => listParts.push(sPart),
        }
    }
    let sJoined = listParts.join("/");
    if iLeadingSlashes != 0 { format!("{}{sJoined}", "/".repeat(iLeadingSlashes)) }
    else if sJoined.is_empty() { String::from(".") }
    else { sJoined }
}

fn fsResolveWorkdirText(sStepDirectory: &str, dictVariables: &BTreeMap<String, String>) -> String {
    if sStepDirectory.is_empty() || sStepDirectory.starts_with('/') {
        return sStepDirectory.to_string();
    }
    let sRepoRoot = dictVariables.get("sRepoRoot").map(String::as_str).unwrap_or("");
    if sRepoRoot.is_empty() { sStepDirectory.to_string() }
    else if sRepoRoot.ends_with('/') { format!("{sRepoRoot}{sStepDirectory}") }
    else { format!("{sRepoRoot}/{sStepDirectory}") }
}

/// Return the original string-only workdir join without expanding or opening paths.
pub fn fsResolveStepWorkdir(sStepDirectory: &str, jsonVariables: &Value) -> Result<String, String> {
    let dictVariables = fdictReadWorkflowVariables(jsonVariables)?;
    Ok(fsResolveWorkdirText(sStepDirectory, &dictVariables))
}

/// Locate a step's declared plots, then its data files, as the run writes them.
/// Absolute declarations keep their spelling. The result grants no file access.
pub fn flistResolveStepOutputPaths(
    jsonStep: &Value, jsonVariables: &Value, sWorkdir: &str,
) -> Result<Vec<String>, String> {
    if !jsonStep.is_object() { return Err("UnsupportedStepObject".into()); }
    let dictVariables = fdictReadWorkflowVariables(jsonVariables)?;
    let sDeclared = match jsonStep.get("sDirectory") {
        None => sWorkdir.to_string(),
        Some(Value::Null) => String::new(),
        Some(_) => fsReadStepString(jsonStep, "sDirectory")?,
    };
    let sDirectory = fsResolveWorkdirText(&sDeclared, &dictVariables);
    let mut saOutputs = flistReadFieldStrings(jsonStep, "saPlotFiles")?;
    saOutputs.extend(flistReadFieldStrings(jsonStep, "saOutputDataFiles")?);
    Ok(saOutputs.iter().map(|sOutput| {
        let sFile = fsSubstituteWorkflowVariables(sOutput, &dictVariables);
        if sFile.starts_with('/') || sDirectory.is_empty() { return sFile; }
        let sSeparator = if sDirectory.ends_with('/') { "" } else { "/" };
        fsNormalizePosixPathText(&format!("{sDirectory}{sSeparator}{sFile}"))
    }).collect())
}

fn fsJoinPosixPath(sBase: &str, sPath: &str) -> String {
    if sPath.starts_with('/') || sBase.is_empty() { sPath.to_string() }
    else if sBase.ends_with('/') { format!("{sBase}{sPath}") }
    else { format!("{sBase}/{sPath}") }
}

/// Locate a step's declared data outputs, plots and inputs, in that order.
/// Outputs belong to the step's directory and inputs to the repository. An
/// input that keeps a token or has no root is left out. Path spelling is
/// unchanged, and the result grants no file access.
pub fn ftResolveDeclaredPaths(jsonStep: &Value, jsonVariables: &Value) -> Result<(Vec<String>, Vec<String>, Vec<String>), String> {
    if !jsonStep.is_object() { return Err("UnsupportedStepObject".into()); }
    let dictVariables = fdictReadWorkflowVariables(jsonVariables)?;
    let sRepoRoot = dictVariables.get("sRepoRoot").map(String::as_str).unwrap_or("");
    let sDirectory = match jsonStep.get("sDirectory") {
        Some(Value::Null) => String::new(),
        _ => fsReadStepString(jsonStep, "sDirectory")?,
    };
    let fsLocateOutput = |sOutput: &String| {
        let sFile = fsSubstituteWorkflowVariables(sOutput, &dictVariables);
        fsJoinPosixPath(sRepoRoot, &fsJoinPosixPath(&sDirectory, &sFile))
    };
    let saData = flistReadFieldStrings(jsonStep, "saOutputDataFiles")?.iter().map(fsLocateOutput).collect();
    let saPlots = flistReadFieldStrings(jsonStep, "saPlotFiles")?.iter().map(fsLocateOutput).collect();
    let mut saInputs = Vec::new();
    for sInput in flistReadFieldStrings(jsonStep, "saInputDataFiles")? {
        let sFile = fsSubstituteWorkflowVariables(&sInput, &dictVariables);
        if sFile.contains('{') || (sRepoRoot.is_empty() && !sFile.starts_with('/')) { continue; }
        saInputs.push(fsJoinPosixPath(sRepoRoot, &sFile));
    }
    Ok((saData, saPlots, saInputs))
}

/// List the files whose times a check compares for each step: data outputs,
/// plots, then inputs.
pub fn flistResolveCheckedPaths(jsonWorkflow: &Value, jsonVariables: &Value) -> Result<Vec<(usize, Vec<String>)>, String> {
    let dictWorkflow = jsonWorkflow.as_object().ok_or("UnsupportedWorkflowObject")?;
    let _ = fdictReadWorkflowVariables(jsonVariables)?;
    let Some(jsonSteps) = dictWorkflow.get("listSteps") else { return Ok(Vec::new()); };
    jsonSteps.as_array().ok_or("UnsupportedStepsArray")?.iter().enumerate().map(|(iIndex, jsonStep)| {
        let (mut saPaths, saPlots, saInputs) = ftResolveDeclaredPaths(jsonStep, jsonVariables)?;
        saPaths.extend(saPlots);
        saPaths.extend(saInputs);
        Ok((iIndex, saPaths))
    }).collect()
}

/// Locate the file where a step's test runs are recorded, or nothing without
/// a repository, a workflow file or a step directory. Each workflow has its own
/// folder, because two workflows can share a step directory. A slash in the
/// step directory is written `~1` and a tilde `~0`, so no two steps share a file.
pub fn foptionalsLocateTestMarker(sProjectRepoPath: &str, sWorkflowPath: &str, sStepDirectory: &str) -> Option<String> {
    let sWorkflowFile = sWorkflowPath.rsplit('/').next().unwrap_or_default();
    let sSlug = sWorkflowFile.strip_suffix(".json").unwrap_or(sWorkflowFile);
    if sProjectRepoPath.is_empty() || sSlug.is_empty() || sStepDirectory.is_empty() { return None; }
    let sMarkerName = sStepDirectory.trim_matches('/').replace('~', "~0").replace('/', "~1");
    Some(fsJoinPosixPath(sProjectRepoPath, &format!(".vaibify/test_markers/{sSlug}/{sMarkerName}.json")))
}

/// Express a path from the repository root, as the manifest records it. Any
/// other absolute path only loses its leading slashes.
fn fsReadRepositoryPath(sPath: &str) -> String {
    if sPath.is_empty() { return String::new(); }
    let sNormal = fsNormalizePosixPathText(sPath);
    if sNormal == "/workspace" { return String::new(); }
    sNormal.strip_prefix("/workspace/").unwrap_or_else(|| sNormal.trim_start_matches('/')).to_string()
}

/// Python cleans an absolute path inside the repository when it loads or saves a
/// workflow. There is no Rust loader yet, so the path is cleaned where it is read.
fn fsStripRepositoryRoot<'a>(sPath: &'a str, sRepoRoot: &str) -> &'a str {
    sPath.strip_prefix(sRepoRoot.trim_end_matches('/')).and_then(|sRest| sRest.strip_prefix('/')).unwrap_or(sPath)
}

fn fsReadTestFilePath(jsonTest: &Value) -> Result<String, String> {
    if !jsonTest.is_object() { return Err("each test entry must be an object".into()); }
    if jsonTest.get("sFilePath").is_some_and(Value::is_null) { return Ok(String::new()); }
    fsReadStepString(jsonTest, "sFilePath")
}

/// Name the test file a step's directory implies when none was recorded. The
/// directory's own name keeps test names distinct between steps.
fn fsCreateDefaultTestPath(sDirectory: &str, sCategory: &str) -> String {
    let sBase = sDirectory.trim_end_matches('/').rsplit('/').next().unwrap_or_default();
    let mut iterCharacters = sBase.chars();
    let sSuffix = match iterCharacters.next() {
        Some(sFirst) => format!("_{}{}", sFirst.to_lowercase(), iterCharacters.as_str()),
        None => String::new(),
    };
    fsJoinPosixPath(sDirectory, &format!("tests/test_{sCategory}{sSuffix}.py"))
}

/// List a step's test files with the category of each: one file for each of
/// the three standard categories, then the researcher's own tests with an
/// empty category. A recorded path wins over the implied one. A step without
/// a directory has none. The files may not exist, and the result grants no
/// file access.
pub fn flistResolveTestSourcePaths(jsonStep: &Value, jsonVariables: &Value) -> Result<Vec<(String, String)>, String> {
    if !jsonStep.is_object() { return Err("UnsupportedStepObject".into()); }
    let dictVariables = fdictReadWorkflowVariables(jsonVariables)?;
    let sRepoRoot = dictVariables.get("sRepoRoot").map(String::as_str).unwrap_or("");
    let sDirectory = match jsonStep.get("sDirectory") {
        Some(Value::Null) => String::new(),
        _ => fsReadStepString(jsonStep, "sDirectory")?,
    };
    if sDirectory.is_empty() { return Ok(Vec::new()); }
    let jsonTests = jsonStep.get("dictTests").unwrap_or(&Value::Null);
    if !jsonTests.is_null() && !jsonTests.is_object() { return Err("dictTests must be an object".into()); }
    let mut listSources = Vec::new();
    for (sCategory, sField) in [("integrity", "dictIntegrity"), ("qualitative", "dictQualitative"), ("quantitative", "dictQuantitative")] {
        let sRecorded = match jsonTests.get(sField) {
            None | Some(Value::Null) => String::new(),
            Some(jsonCategory) => fsReadTestFilePath(jsonCategory)?,
        };
        let sRecorded = if sRepoRoot.is_empty() { sRecorded.as_str() } else { fsStripRepositoryRoot(&sRecorded, sRepoRoot) };
        let sVerbatim = fsReadRepositoryPath(sRecorded);
        let sPath = if sRecorded.is_empty() || sRecorded.contains('{') { fsCreateDefaultTestPath(&sDirectory, sCategory) }
            else if sVerbatim == sDirectory || sVerbatim.starts_with(&format!("{sDirectory}/")) { sVerbatim }
            else { fsReadRepositoryPath(&fsJoinPosixPath(&sDirectory, sRecorded)) };
        listSources.push((sCategory.to_string(), fsJoinPosixPath(sRepoRoot, &sPath)));
    }
    let listNone = Vec::new();
    let listUserTests = match jsonTests.get("listUserTests") {
        None | Some(Value::Null) => &listNone,
        Some(jsonUserTests) => jsonUserTests.as_array().ok_or("listUserTests must be an array")?,
    };
    for jsonUserTest in listUserTests {
        let sFile = fsReadTestFilePath(jsonUserTest)?;
        if !sFile.is_empty() { listSources.push((String::new(), fsJoinPosixPath(sRepoRoot, &sFile))); }
    }
    Ok(listSources)
}

fn fsResolveScratchPathText(sPath: &str, sStepWorkdir: &str, dictVariables: &BTreeMap<String, String>) -> String {
    let sResolved = fsSubstituteWorkflowVariables(sPath, dictVariables);
    if sResolved.is_empty() || sResolved.starts_with('/') { return String::new(); }
    let sJoined = if sStepWorkdir.is_empty() || sStepWorkdir.ends_with('/') {
        format!("{sStepWorkdir}{sResolved}")
    } else { format!("{sStepWorkdir}/{sResolved}") };
    let sJoined = fsNormalizePosixPathText(&sJoined);
    let sWorkdirPrefix = format!("{}/", fsNormalizePosixPathText(sStepWorkdir));
    if format!("{sJoined}/").starts_with(&sWorkdirPrefix) { sJoined }
    else { String::new() }
}

/// Preserve Python's lexical prefix result, including root/empty-workdir oddities.
/// A returned string grants no filesystem, deletion, ownership, or confinement authority.
pub fn fsResolveOneScratchDir(sPath: &str, sStepWorkdir: &str, jsonVariables: &Value) -> Result<String, String> {
    let dictVariables = fdictReadWorkflowVariables(jsonVariables)?;
    Ok(fsResolveScratchPathText(sPath, sStepWorkdir, &dictVariables))
}

/// Filter normalized string entries in order; preserve duplicates and literal unknown tokens.
pub fn flistResolveStepScratchDirs(jsonStep: &Value, jsonVariables: &Value) -> Result<Vec<String>, String> {
    let dictStep = jsonStep.as_object().ok_or("scratch step must be an object")?;
    let dictVariables = fdictReadWorkflowVariables(jsonVariables)?;
    let sDirectory = fsReadStepString(jsonStep, "sDirectory")?;
    let saPaths = match dictStep.get("saScratchDirs") {
        None | Some(Value::Null) => Vec::new(),
        Some(jsonPaths) => jsonPaths.as_array()
            .ok_or("saScratchDirs must be an array of strings")?.iter()
            .map(|jsonPath| jsonPath.as_str().map(String::from)
                .ok_or_else(|| String::from("saScratchDirs must be an array of strings")))
            .collect::<Result<Vec<String>, String>>()?,
    };
    let sStepWorkdir = fsResolveWorkdirText(&sDirectory, &dictVariables);
    Ok(saPaths.iter().map(|sPath| fsResolveScratchPathText(sPath, &sStepWorkdir, &dictVariables))
        .filter(|sResolved| !sResolved.is_empty()).collect())
}


fn fjsonReadCategoryFromFields(
    jsonStep: &Value, sFilePath: &str, saFields: &[&str],
) -> Result<Value, String> {
    if !jsonStep.is_object() {
        return Err(String::from("workflow category step must be an object"));
    }
    for &sField in saFields {
        let Some(jsonCategories) = jsonStep.get(sField) else { continue; };
        let dictCategories = jsonCategories.as_object()
            .ok_or_else(|| format!("{sField} must be an object"))?;
        if let Some(jsonCategory) = dictCategories.get(sFilePath) {
            return Ok(jsonCategory.clone());
        }
    }
    Ok(Value::String(String::from("archive")))
}

/// Project category metadata only; this does not select or open an archive path.
pub fn fjsonReadFileCategory(jsonStep: &Value, sFilePath: &str) -> Result<Value, String> {
    fjsonReadCategoryFromFields(
        jsonStep, sFilePath, &["dictPlotFileCategories", "dictOutputDataFileCategories"],
    )
}

pub fn fjsonReadPlotCategory(jsonStep: &Value, sFilePath: &str) -> Result<Value, String> {
    fjsonReadCategoryFromFields(jsonStep, sFilePath, &["dictPlotFileCategories"])
}

fn flistCollectFilesOfCategory(
    jsonWorkflow: &Value, sArrayKey: &str, sCategory: &str,
) -> Result<Vec<String>, String> {
    let dictWorkflow = jsonWorkflow.as_object()
        .ok_or_else(|| String::from("workflow category input must be an object"))?;
    let Some(jsonSteps) = dictWorkflow.get("listSteps") else { return Ok(Vec::new()); };
    let listSteps = jsonSteps.as_array()
        .ok_or_else(|| String::from("workflow category listSteps must be an array of objects"))?;
    let mut saFiles = Vec::new();
    for jsonStep in listSteps {
        if !jsonStep.is_object() {
            return Err(String::from("workflow category step must be an object"));
        }
        for sFilePath in flistReadFieldStrings(jsonStep, sArrayKey)? {
            if fjsonReadFileCategory(jsonStep, &sFilePath)?.as_str() == Some(sCategory) {
                saFiles.push(sFilePath);
            }
        }
    }
    Ok(saFiles)
}

/// Preserve declared ordering and duplicates; returned text grants no file access.
pub fn flistCollectArchiveFiles(jsonWorkflow: &Value, sArrayKey: &str) -> Result<Vec<String>, String> {
    flistCollectFilesOfCategory(jsonWorkflow, sArrayKey, "archive")
}

pub fn flistCollectSupportingFiles(jsonWorkflow: &Value, sArrayKey: &str) -> Result<Vec<String>, String> {
    flistCollectFilesOfCategory(jsonWorkflow, sArrayKey, "supporting")
}

pub fn flistCollectArchivePlots(jsonWorkflow: &Value) -> Result<Vec<String>, String> {
    flistCollectArchiveFiles(jsonWorkflow, "saPlotFiles")
}

pub fn flistCollectArchiveDataFiles(jsonWorkflow: &Value) -> Result<Vec<String>, String> {
    flistCollectArchiveFiles(jsonWorkflow, "saOutputDataFiles")
}

pub fn flistCollectSupportingPlots(jsonWorkflow: &Value) -> Result<Vec<String>, String> {
    flistCollectSupportingFiles(jsonWorkflow, "saPlotFiles")
}

pub fn flistCollectSupportingDataFiles(jsonWorkflow: &Value) -> Result<Vec<String>, String> {
    flistCollectSupportingFiles(jsonWorkflow, "saOutputDataFiles")
}

/// Collect normalized reference-bearing text in the original six-field order.
/// This only projects strings; it neither parses references nor admits commands.
pub fn flistCollectReferenceStrings(jsonStep: &Value) -> Result<Vec<String>, String> {
    if !jsonStep.is_object() { return Err("UnsupportedStepObject".into()); }
    let mut saTexts = Vec::new();
    for sField in ["saDataCommands", "saTestCommands", "saPlotCommands",
        "saSetupCommands", "saCommands", "saDependencies"] {
        saTexts.extend(flistReadFieldStrings(jsonStep, sField)?);
    }
    Ok(saTexts)
}

fn flistReadCapturedReferenceRows(jsonRows: &Value, iWidth: usize) -> Result<Vec<Vec<String>>, String> {
    let listRows = jsonRows.as_array().ok_or("UnsupportedReferenceCaptureArray")?;
    listRows.iter().map(|jsonRow| {
        let listValues = jsonRow.as_array().ok_or("UnsupportedReferenceCaptureRow")?;
        if listValues.len() != iWidth { return Err("UnsupportedReferenceCaptureWidth".into()); }
        listValues.iter().map(|jsonValue| jsonValue.as_str()
            .filter(|sText| !sText.is_empty()).map(String::from)
            .ok_or_else(|| String::from("UnsupportedReferenceCaptureString"))).collect()
    }).collect()
}

fn fbIsCanonicalReferenceNumber(sNumber: &str) -> bool {
    !sNumber.is_empty() && sNumber.bytes().all(|iByte| iByte.is_ascii_digit())
        && (sNumber.len() == 1 || !sNumber.starts_with('0'))
}

fn fbIsReferenceNumberBeyond(sNumber: &str, iNumber: usize) -> bool {
    let sLimit = iNumber.to_string();
    sNumber.len() > sLimit.len() || (sNumber.len() == sLimit.len() && sNumber > sLimit.as_str())
}

fn flistCreatePositionalReferenceWarningGroups(listRows: &[Vec<String>], sStepLabel: &str,
    iNumber: usize, iStepCount: usize, dictRegistry: &BTreeMap<String, usize>) -> Vec<Value> {
    let mut dictGroups = BTreeMap::new();
    for saRow in listRows {
        let tRawReference = (saRow[0].clone(), saRow[2].clone());
        if dictGroups.contains_key(&tRawReference) { continue; }
        let sNumber = &saRow[1];
        let sVariable = &saRow[2];
        let sRefKey = format!("Step{sNumber:0>2}.{sVariable}");
        let mut saWarnings = vec![format!("{sStepLabel}: reference {{{sRefKey}}} uses the deprecated positional form — migrate to the symbolic {{step:<id>.{sVariable}}} form")];
        let sSuffix = if fbIsReferenceNumberBeyond(sNumber, iStepCount) {
            String::from("points beyond the last step")
        } else if !dictRegistry.contains_key(&sRefKey) {
            format!("has no matching output file in Step{sNumber:0>2}")
        } else if sNumber == &iNumber.to_string() || fbIsReferenceNumberBeyond(sNumber, iNumber) {
            String::from("points to a later step (circular dependency)")
        } else { String::new() };
        if !sSuffix.is_empty() { saWarnings.push(format!("{sStepLabel}: reference {{{sRefKey}}} {sSuffix}")); }
        let _ = dictGroups.insert(tRawReference, json!({"saCapture": saRow, "saWarnings": saWarnings}));
    }
    // Normalize only Python's set-element order; each warning group stays intact.
    dictGroups.into_values().collect()
}

fn flistCreateSymbolicReferenceWarnings(listRows: &[Vec<String>], sStepLabel: &str,
    iNumber: usize, dictRegistry: &BTreeMap<String, usize>, dictIds: &BTreeMap<String, usize>) -> Vec<String> {
    let mut saWarnings = Vec::new();
    for saRow in listRows {
        let sId = &saRow[0];
        let sRefKey = format!("step:{sId}.{}", saRow[1]);
        let sSuffix = match dictIds.get(sId) {
            None => "names no step id",
            Some(_) if !dictRegistry.contains_key(&sRefKey) => "has no matching output file in that step",
            Some(&iIndex) if iIndex + 1 >= iNumber => "points to a later step (circular dependency)",
            _ => "",
        };
        if !sSuffix.is_empty() { saWarnings.push(format!("{sStepLabel}: reference {{{sRefKey}}} {sSuffix}")); }
    }
    saWarnings
}

fn fjsonCreateReferenceTextReport(jsonCapture: &Value, sText: &str, iIndex: usize,
    iStepCount: usize, dictRegistry: &BTreeMap<String, usize>, dictIds: &BTreeMap<String, usize>) -> Result<Value, String> {
    let dictCapture = jsonCapture.as_object().ok_or("UnsupportedReferenceCaptureObject")?;
    if dictCapture.len() != 3 || !["sText", "listPositional", "listSymbolic"].iter()
        .all(|sKey| dictCapture.contains_key(*sKey)) { return Err("UnsupportedReferenceCaptureKeys".into()); }
    if dictCapture["sText"].as_str() != Some(sText) { return Err("ReferenceCaptureTextMismatch".into()); }
    let listPositional = flistReadCapturedReferenceRows(&dictCapture["listPositional"], 3)?;
    let listSymbolic = flistReadCapturedReferenceRows(&dictCapture["listSymbolic"], 2)?;
    for saRow in &listPositional {
        if !fbIsCanonicalReferenceNumber(&saRow[1]) || saRow[2].contains('}') {
            return Err("UnsupportedPositionalReferenceCapture".into());
        }
    }
    for saRow in &listSymbolic {
        let bFirst = saRow[0].bytes().next().is_some_and(|iByte| iByte.is_ascii_lowercase() || iByte.is_ascii_digit());
        if !bFirst || !saRow[0].bytes().all(|iByte| iByte.is_ascii_lowercase() || iByte.is_ascii_digit() || iByte == b'-')
            || saRow[1].contains('}') { return Err("UnsupportedSymbolicReferenceCapture".into()); }
    }
    let sStepLabel = format!("Step{:02}", iIndex + 1);
    let listPositionalWarningGroups = flistCreatePositionalReferenceWarningGroups(&listPositional,
        &sStepLabel, iIndex + 1, iStepCount, dictRegistry);
    let saSymbolicWarnings = flistCreateSymbolicReferenceWarnings(&listSymbolic,
        &sStepLabel, iIndex + 1, dictRegistry, dictIds);
    let mut saResiduals: Vec<String> = listPositional.iter()
        .map(|saRow| format!("{{Step{}.{}}}", saRow[0], saRow[2])).collect();
    saResiduals.extend(listSymbolic.iter().map(|saRow| format!("{{step:{}.{}}}", saRow[0], saRow[1])));
    let mut saWorkflowResiduals = saResiduals.clone();
    for sName in ["sPlotDirectory", "sRepoRoot", "iNumberOfCores", "sFigureType"] {
        let sToken = format!("{{{sName}}}");
        if sText.contains(&sToken) { saWorkflowResiduals.push(sToken); }
    }
    Ok(json!({"iStepIndex": iIndex, "sText": sText,
        "listPositionalWarningGroups": listPositionalWarningGroups, "listSymbolicWarnings": saSymbolicWarnings,
        "listResidualStepTokens": saResiduals, "listResidualWorkflowTokens": saWorkflowResiduals}))
}

/// Diagnose caller-captured references without recognizing raw Python regex tokens.
/// Capture origin and Unicode-digit canonicalization remain caller obligations;
/// shape acceptance cannot establish source validity, dependency safety or permission.
pub fn fjsonPlanReferenceDiagnostics(jsonRequest: &Value) -> Result<Value, String> {
    let dictRequest = jsonRequest.as_object().ok_or("UnsupportedReferenceRequestObject")?;
    if dictRequest.len() != 2 || !dictRequest.contains_key("dictWorkflow")
        || !dictRequest.contains_key("listCaptures") { return Err("UnsupportedReferenceRequestKeys".into()); }
    let jsonWorkflow = &dictRequest["dictWorkflow"];
    let dictRegistry: BTreeMap<String, usize> = flistCreateOutputProducerEntries(jsonWorkflow)?.into_iter().collect();
    let listSteps = jsonWorkflow["listSteps"].as_array().ok_or("UnsupportedStepsArray")?;
    let listCaptures = dictRequest["listCaptures"].as_array().ok_or("UnsupportedReferenceCaptureArray")?;
    let mut dictIds = BTreeMap::new();
    for (iIndex, jsonStep) in listSteps.iter().enumerate() {
        if let Some(sId) = jsonStep.get("sStepId").and_then(Value::as_str).filter(|sId| !sId.is_empty()) {
            let _ = dictIds.insert(sId.to_string(), iIndex);
        }
    }
    let mut listReports = Vec::new();
    let mut saWarnings = Vec::new();
    for (iIndex, jsonStep) in listSteps.iter().enumerate() {
        for sText in flistCollectReferenceStrings(jsonStep)? {
            let jsonCapture = listCaptures.get(listReports.len()).ok_or("ReferenceCaptureCountMismatch")?;
            let jsonReport = fjsonCreateReferenceTextReport(jsonCapture, &sText, iIndex,
                listSteps.len(), &dictRegistry, &dictIds)?;
            for jsonGroup in jsonReport["listPositionalWarningGroups"].as_array().ok_or("InvalidReferenceReport")? {
                saWarnings.extend(jsonGroup["saWarnings"].as_array().ok_or("InvalidReferenceReport")?.iter()
                    .map(|jsonWarning| jsonWarning.as_str().unwrap_or("").to_string()));
            }
            saWarnings.extend(jsonReport["listSymbolicWarnings"].as_array().ok_or("InvalidReferenceReport")?.iter()
                .map(|jsonWarning| jsonWarning.as_str().unwrap_or("").to_string()));
            listReports.push(jsonReport);
        }
    }
    if listCaptures.len() != listReports.len() { return Err("ReferenceCaptureCountMismatch".into()); }
    Ok(json!({"listTextReports": listReports, "listWarnings": saWarnings}))
}

fn flistBorrowIdentityEntries<'a>(jsonParent: &'a Value, sField: &str) -> Result<&'a [Value], String> {
    match jsonParent.get(sField) {
        None | Some(Value::Null) => Ok(&[]),
        Some(Value::Array(listValues)) => Ok(listValues),
        _ => Err(format!("{sField} must be an array or null")),
    }
}

/// Find the original first ID conflict as metadata, without merging or attributing results.
/// General Python repr presentation and non-array collection behavior remain unported.
pub fn fjsonFindStepIdentityConflict(jsonWorkflow: &Value, bRequirePresent: bool) -> Result<Value, String> {
    if !jsonWorkflow.is_object() { return Err("workflow must be an object".into()); }
    let listSteps = flistBorrowIdentityEntries(jsonWorkflow, "listSteps")?;
    let mut dictSeenAt = BTreeMap::new();
    for (iIndex, jsonStep) in listSteps.iter().enumerate() {
        let Some(dictStep) = jsonStep.as_object() else { continue; };
        let jsonId = dictStep.get("sStepId").unwrap_or(&Value::Null);
        if jsonId.is_null() || jsonId.as_str() == Some("") {
            if bRequirePresent {
                return Ok(json!({"sKind": "MissingStepId", "iStepIndex": iIndex}));
            }
            continue;
        }
        let Some(sId) = jsonId.as_str() else {
            return Ok(json!({"sKind": "NonStringStepId", "iStepIndex": iIndex, "jsonStepId": jsonId}));
        };
        if let Some(&iFirst) = dictSeenAt.get(sId) {
            return Ok(json!({"sKind": "DuplicateStepId", "iFirstStepIndex": iFirst,
                "iSecondStepIndex": iIndex, "sStepId": sId}));
        }
        let _ = dictSeenAt.insert(sId.to_string(), iIndex);
    }
    Ok(Value::Null)
}

/// Find a lexical per-step record-path collision; this does not establish file identity,
/// confinement, existence, permissions, provenance validity or authority to merge a digest.
pub fn fjsonFindRemoteDataIdentityConflict(jsonWorkflow: &Value) -> Result<Value, String> {
    if !jsonWorkflow.is_object() { return Err("workflow must be an object".into()); }
    for (iIndex, jsonStep) in flistBorrowIdentityEntries(jsonWorkflow, "listSteps")?.iter().enumerate() {
        if !jsonStep.is_object() { continue; }
        let mut setSeen = BTreeSet::new();
        for jsonRemote in flistBorrowIdentityEntries(jsonStep, "listRemoteData")? {
            let Some(sPath) = jsonRemote.as_object().and_then(|dictRemote| dictRemote.get("sPath"))
                .and_then(Value::as_str) else { continue; };
            if sPath.is_empty() || sPath.contains('{') { continue; }
            let sNormalized = fsNormalizePosixPathText(sPath);
            if !setSeen.insert(sNormalized.clone()) {
                return Ok(json!({"sKind": "DuplicateRemoteDataPath", "iStepIndex": iIndex,
                    "sNormalizedPath": sNormalized}));
            }
        }
    }
    Ok(Value::Null)
}

fn fsReadDirectoryContractString<'a>(jsonStep: &'a Value, sField: &str) -> Result<&'a str, String> {
    match jsonStep.get(sField) {
        None | Some(Value::Null) => Ok(""),
        Some(Value::String(sValue)) => Ok(sValue.as_str()),
        _ => Err(format!("{sField} must be a string or null")),
    }
}

fn fsCreateDirectoryContractSlug(sName: &str) -> String {
    let sName = vaibify_domain::operationJournal::PythonString::fsCreateFromUnicode(sName);
    let sSlug = vaibify_domain::stepNames::fsCreateRawStepSlug(&sName);
    sSlug.flistBorrowCodepoints().iter().map(|iCodepoint|
        char::from_u32(*iCodepoint).expect("scalar source and fixed uppercase mappings remain scalar"),
    ).collect()
}

/// Lexical name/directory comparison only; no normalization, access or rename authority.
pub fn fbStepDirectoryConforms(jsonStep: &Value) -> Result<bool, String> {
    if !jsonStep.is_object() { return Ok(true); }
    let sDirectory = fsReadDirectoryContractString(jsonStep, "sDirectory")?.trim_matches('/');
    if sDirectory.is_empty() || sDirectory.contains('{') { return Ok(true); }
    let sName = fsReadDirectoryContractString(jsonStep, "sName")?;
    let sBasename = sDirectory.rsplit('/').next().unwrap_or("");
    Ok(sBasename == fsCreateDirectoryContractSlug(sName))
}

/// Ordered diagnostic text, not confinement, filesystem identity or workflow admission.
pub fn flistDirectoryContractWarnings(jsonWorkflow: &Value) -> Result<Vec<String>, String> {
    if !jsonWorkflow.is_object() { return Err("workflow must be an object".into()); }
    let mut listWarnings = Vec::new();
    for (iIndex, jsonStep) in flistBorrowIdentityEntries(jsonWorkflow, "listSteps")?.iter().enumerate() {
        if fbStepDirectoryConforms(jsonStep)? { continue; }
        let sLabel = fsReadDirectoryContractString(jsonStep, "sLabel")?;
        let sLabel = if sLabel.is_empty() { format!("Step{:02}", iIndex + 1) } else { sLabel.to_string() };
        let sDirectory = fsReadDirectoryContractString(jsonStep, "sDirectory")?;
        let sName = fsReadDirectoryContractString(jsonStep, "sName")?;
        let sSlug = fsCreateDirectoryContractSlug(sName);
        listWarnings.push(format!("{sLabel}: directory '{sDirectory}' does not match the step name — the contract derives '{sSlug}'. Rename the step or run align-step-directories."));
    }
    Ok(listWarnings)
}
