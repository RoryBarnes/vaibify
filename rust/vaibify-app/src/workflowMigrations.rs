//! The changes that bring a `project.json` of an older vaibify to the form of today. The file
//! names its version, and every change runs once, in order. A file of a newer vaibify is refused:
//! saving it here would drop the fields that this version does not know.
//! The names of old fields stand here as they were written on disk.
#![forbid(unsafe_code)]

use std::collections::BTreeSet;

use serde_json::{json, Value};
use vaibify_runtime::workflowPlanning::fsNormalizePosixPathText;

use crate::pythonValues::fsReadLooseText;
use crate::reproduceSteps::fbNeedsAPerson;

pub(crate) const I_CURRENT_VERSION: i64 = 14;
const S_VERSION: &str = "iWorkflowSchemaVersion";
const LIST_OUTPUT_FIELDS: [&str; 4] = ["saOutputFiles", "saDataFiles", "saOutputDataFiles", "saPlotFiles"];

fn fbIsNothing(jsonValue: &Value) -> bool { fsReadLooseText(jsonValue).is_empty() }

fn flistSteps(jsonWorkflow: &mut Value) -> &mut [Value] {
    jsonWorkflow.get_mut("listSteps").and_then(Value::as_array_mut).map(Vec::as_mut_slice).unwrap_or_default()
}

fn fnRemove(jsonOwner: &mut Value, sField: &str) {
    if let Some(dictOwner) = jsonOwner.as_object_mut() { let _ = dictOwner.remove(sField); }
}

fn fnSetMissing(jsonOwner: &mut Value, sField: &str, jsonDefault: Value) {
    if jsonOwner.get(sField).is_none() { jsonOwner[sField] = jsonDefault; }
}

/// Read the version of a project. One without a readable version is as old as can be.
pub(crate) fn fiReadVersion(jsonWorkflow: &Value) -> i64 {
    match &jsonWorkflow[S_VERSION] {
        Value::Bool(bValue) => i64::from(*bValue),
        Value::String(sText) => fiReadVersionText(sText.trim()),
        jsonNumber => jsonNumber.as_i64().or_else(|| jsonNumber.as_f64().map(|dValue| dValue as i64)).unwrap_or(0),
    }
}

/// Read a version as Python reads a number: `1_0` is ten. One too large to hold is still a newer one.
fn fiReadVersionText(sText: &str) -> i64 {
    if sText.split('_').any(str::is_empty) { return 0; }
    match sText.replace('_', "").parse::<i64>() {
        Ok(iVersion) => iVersion,
        Err(errorText) if *errorText.kind() == std::num::IntErrorKind::PosOverflow => i64::MAX,
        Err(_) => 0,
    }
}

/// Bring a project to the current form. `sRepository` is where the project lies in its container;
/// without it, a path that begins there is recognized only in a folder below `/workspace`.
/// After an error the project may be half changed and must not be saved.
pub(crate) fn fnMigrate(jsonWorkflow: &mut Value, sRepository: &str) -> Result<(), String> {
    let iVersion = fiReadVersion(jsonWorkflow);
    if iVersion > I_CURRENT_VERSION {
        return Err(format!("Workflow schema version {iVersion} is newer than this build understands (current {I_CURRENT_VERSION}). It was written by a newer vaibify; upgrade vaibify to open it. Refusing to downgrade it, which would drop fields this build does not recognize."));
    }
    fnCheckShape(jsonWorkflow)?;
    if iVersion <= 0 { fnLeaveVersionZero(jsonWorkflow, sRepository)?; }
    if iVersion <= 1 { fnShortenFilePaths(jsonWorkflow, sRepository)?; }
    if iVersion <= 2 { fnRemove(jsonWorkflow, "sProjectRepoPath"); }
    if iVersion <= 3 { fnRemove(jsonWorkflow, "bVaibified"); }
    if iVersion <= 4 { fnShortenTestPaths(jsonWorkflow, sRepository); }
    if iVersion <= 5 { fnNameSteps(jsonWorkflow)?; }
    if iVersion <= 6 { fnReferToStepsByName(jsonWorkflow)?; }
    if iVersion <= 7 { for (iIndex, jsonStep) in flistSteps(jsonWorkflow).iter_mut().enumerate() { fnJoinOutputFields(jsonStep, iIndex)?; } }
    for jsonStep in flistSteps(jsonWorkflow) {
        if iVersion <= 8 { for (sField, jsonDefault) in [("saInputDataFiles", json!([])), ("bNoInputData", json!(false)), ("listRemoteData", json!([]))] { fnSetMissing(jsonStep, sField, jsonDefault); } }
        if iVersion <= 9 && jsonStep.get("bInteractive").is_some() { jsonStep["bInteractive"] = json!(fbNeedsAPerson(jsonStep)); }
        if iVersion <= 11 { fnRenameDigestTimes(jsonStep); }
    }
    if iVersion <= 10 { fnRemove(jsonWorkflow, "iAICSLevel"); }
    if iVersion <= 12 { if let Some(jsonAnswers) = jsonWorkflow.get_mut("dictDeterminism") { fnAnswerFromOldValues(jsonAnswers); } }
    // From 13 to 14 nothing changes: no old answer says how much speed to give up for equal files,
    // so that question stays open.
    jsonWorkflow[S_VERSION] = json!(I_CURRENT_VERSION);
    Ok(())
}

/// Check that there are steps to change. The checks after the migration look at everything else.
fn fnCheckShape(jsonWorkflow: &Value) -> Result<(), String> {
    if !jsonWorkflow.is_object() { return Err("the project is not an object".into()); }
    let Some(jsonSteps) = jsonWorkflow.get("listSteps") else { return Ok(()); };
    let listSteps = jsonSteps.as_array().ok_or("'listSteps' is not a list")?;
    match listSteps.iter().position(|jsonStep| !jsonStep.is_object()) {
        Some(iIndex) => Err(format!("Step{:02} is not an object", iIndex + 1)),
        None => Ok(()),
    }
}

/// Change every text in these lists of a step. A field that is missing or empty is left alone.
fn fnChangeTexts(jsonStep: &mut Value, iIndex: usize, saFields: &[&str], fsChange: impl Fn(&str) -> String) -> Result<(), String> {
    for sField in saFields {
        let Some(jsonField) = jsonStep.get_mut(sField).filter(|jsonField| !fbIsNothing(jsonField)) else { continue; };
        let listTexts = jsonField.as_array_mut().ok_or_else(|| format!("Step{:02}: '{sField}' must be a list", iIndex + 1))?;
        for jsonText in listTexts { if let Some(sText) = jsonText.as_str() { *jsonText = json!(fsChange(sText)); } }
    }
    Ok(())
}

fn fnLeaveVersionZero(jsonWorkflow: &mut Value, sRepository: &str) -> Result<(), String> {
    let sRoot = jsonWorkflow["sProjectRepoPath"].as_str().filter(|sPath| !sPath.is_empty()).unwrap_or(sRepository).to_owned();
    for jsonStep in flistSteps(jsonWorkflow) {
        if let Some(jsonEnabled) = jsonStep.as_object_mut().and_then(|dictStep| dictStep.remove("bEnabled")) { fnSetMissing(jsonStep, "bRunEnabled", jsonEnabled); }
    }
    fnTrackArchivedFiles(jsonWorkflow, &sRoot)?;
    for (iIndex, jsonStep) in flistSteps(jsonWorkflow).iter_mut().enumerate() {
        if let Some(listFiles) = jsonStep["dictVerification"]["listModifiedFiles"].as_array().filter(|listFiles| !listFiles.is_empty()) {
            if listFiles.iter().any(|jsonFile| !jsonFile.is_string() && !fbIsNothing(jsonFile)) { return Err(format!("Step{:02}: 'listModifiedFiles' must hold only texts", iIndex + 1)); }
            let setFiles: BTreeSet<String> = listFiles.iter().filter_map(Value::as_str).filter(|sPath| !sPath.is_empty()).map(|sPath| fsMakeRelative(sPath, &sRoot)).collect();
            jsonStep["dictVerification"]["listModifiedFiles"] = json!(setFiles);
        }
        fnSortTests(jsonStep, iIndex)?;
        let saFields = ["saDataCommands", "saPlotCommands", "saTestCommands", "saSetupCommands", "saCommands", "saDependencies", "saDataFiles", "saOutputDataFiles", "saPlotFiles", "saOutputFiles"];
        fnChangeTexts(jsonStep, iIndex, &saFields, fsRenameScenes)?;
    }
    Ok(())
}

/// Mark every file that was called an archive file as one that goes to Overleaf and to Zenodo.
fn fnTrackArchivedFiles(jsonWorkflow: &mut Value, sRoot: &str) -> Result<(), String> {
    if !fbIsNothing(&jsonWorkflow["bArchiveTrackingMigrated"]) { return Ok(()); }
    let mut dictStatus = match jsonWorkflow.get("dictSyncStatus") {
        None => serde_json::Map::new(),
        Some(jsonStatus) => jsonStatus.as_object().cloned().ok_or("'dictSyncStatus' must be an object")?,
    };
    for jsonStep in flistSteps(jsonWorkflow) {
        let sDirectory = jsonStep["sDirectory"].as_str().unwrap_or_default();
        for sFile in ["saDataFiles", "saOutputDataFiles", "saPlotFiles"].iter().filter_map(|sField| jsonStep[*sField].as_array()).flatten().filter_map(Value::as_str) {
            let optionaljsonKind = ["dictPlotFileCategories", "dictDataFileCategories", "dictOutputDataFileCategories"].iter().find_map(|sField| jsonStep[*sField].get(sFile));
            if optionaljsonKind.is_some_and(|jsonKind| jsonKind != "archive") { continue; }
            let sPath = if sDirectory.is_empty() || sFile.starts_with('/') { sFile.to_owned() } else { format!("{sDirectory}{}{sFile}", if sDirectory.ends_with('/') { "" } else { "/" }) };
            let sKey = if sRoot.is_empty() { sPath.as_str() } else { sPath.strip_prefix(&format!("{}/", sRoot.trim_end_matches('/'))).unwrap_or(&sPath) };
            let jsonEntry = dictStatus.entry(sKey).or_insert_with(|| json!({"bOverleaf": false, "sOverleafTimestamp": "", "sOverleafLastPushedDigest": "", "bGithub": false, "sGithubTimestamp": "",
                "bZenodo": false, "sZenodoTimestamp": "", "sZenodoLastPushedDigest": "", "sZenodoLastPushedEndpoint": ""}));
            if !jsonEntry.is_object() { return Err(format!("'dictSyncStatus' holds an entry for {sKey:?} that is not an object")); }
            for sField in ["bOverleaf", "bZenodo"] { jsonEntry[sField] = json!(true); }
        }
    }
    jsonWorkflow["dictSyncStatus"] = Value::Object(dictStatus);
    jsonWorkflow["bArchiveTrackingMigrated"] = json!(true);
    Ok(())
}

/// Spell a path relative to the project. One that lies elsewhere stays as it is.
fn fsMakeRelative(sPath: &str, sRoot: &str) -> String {
    if sRoot.is_empty() { return sPath.to_owned(); }
    let (sNormal, sNormalRoot) = (fsNormalizePosixPathText(sPath), fsNormalizePosixPathText(sRoot));
    if !sPath.starts_with('/') { return sNormal; }
    let sFolder = sNormalRoot.trim_end_matches('/');
    if sNormal == sFolder { return String::new(); }
    sNormal.strip_prefix(&format!("{sFolder}/")).unwrap_or(sPath).to_owned()
}

/// Sort the tests of a step into kinds. The old single list becomes the tests of integrity.
fn fnSortTests(jsonStep: &mut Value, iIndex: usize) -> Result<(), String> {
    if jsonStep.get("dictTests").is_some() { return Ok(()); }
    let jsonCommands = Some(&jsonStep["saTestCommands"]).filter(|jsonCommands| !fbIsNothing(jsonCommands)).cloned().unwrap_or_else(|| json!([]));
    if !jsonCommands.is_array() { return Err(format!("Step{:02}: 'saTestCommands' must be a list", iIndex + 1)); }
    jsonStep["dictTests"] = json!({"dictQualitative": {"saCommands": [], "sFilePath": ""}, "dictQuantitative": {"saCommands": [], "sFilePath": "", "sStandardsPath": ""},
        "dictIntegrity": {"saCommands": jsonCommands, "sFilePath": ""}, "listUserTests": []});
    fnSetMissing(jsonStep, "dictVerification", json!({}));
    if !jsonStep["dictVerification"].is_object() { return Err(format!("Step{:02} 'dictVerification' must be an object", iIndex + 1)); }
    for sField in ["sQualitative", "sQuantitative", "sIntegrity"] { fnSetMissing(&mut jsonStep["dictVerification"], sField, json!("untested")); }
    Ok(())
}

/// Write `{Step01.` for the older `{Scene01.`.
fn fsRenameScenes(sText: &str) -> String {
    let mut iterParts = sText.split("{Scene");
    let mut sResult = iterParts.next().unwrap_or_default().to_owned();
    for sPart in iterParts {
        let sAfter = sPart.trim_start_matches(['0', '1', '2', '3', '4', '5', '6', '7', '8', '9']);
        sResult.push_str(if sAfter.len() < sPart.len() && sAfter.starts_with('.') { "{Step" } else { "{Scene" });
        sResult.push_str(sPart);
    }
    sResult
}

/// Find where the project lies: as given, or as an old step's folder `/workspace/<project>/<step>` tells.
fn fsFindRoot(jsonStep: &Value, sRepository: &str) -> String {
    let sGiven = sRepository.trim_end_matches('/');
    if !sGiven.is_empty() { return sGiven.to_owned(); }
    match jsonStep["sDirectory"].as_str().unwrap_or_default().split('/').collect::<Vec<_>>()[..] {
        ["", "workspace", sProject, _, ..] => format!("/workspace/{sProject}").trim_end_matches('/').to_owned(),
        _ => String::new(),
    }
}

/// Take a folder off the beginning of a path. A path with `{` in it is known only at a run.
fn foptionalsTakeOff<'a>(sPath: &'a str, sFolder: &str) -> Option<&'a str> {
    if sPath.contains('{') || sFolder.is_empty() || !sPath.starts_with('/') { return None; }
    sPath.strip_prefix(sFolder).and_then(|sRest| if sRest.is_empty() { Some(sRest) } else { sRest.strip_prefix('/') })
}

fn fnShortenFilePaths(jsonWorkflow: &mut Value, sRepository: &str) -> Result<(), String> {
    for (iIndex, jsonStep) in flistSteps(jsonWorkflow).iter_mut().enumerate() {
        let sRoot = fsFindRoot(jsonStep, sRepository);
        if sRoot.is_empty() { continue; }
        if jsonStep.get("sDirectory").is_some_and(|jsonDirectory| !jsonDirectory.is_string()) { return Err(format!("Step{:02}: 'sDirectory' must be a text", iIndex + 1)); }
        let sDirectory = jsonStep["sDirectory"].as_str().unwrap_or_default().to_owned();
        jsonStep["sDirectory"] = json!(foptionalsTakeOff(&sDirectory, &sRoot).unwrap_or(&sDirectory));
        fnChangeTexts(jsonStep, iIndex, &LIST_OUTPUT_FIELDS, |sPath| {
            foptionalsTakeOff(sPath, sDirectory.trim_end_matches('/')).filter(|sRest| !sRest.is_empty() || sPath.ends_with('/')).or_else(|| foptionalsTakeOff(sPath, &sRoot)).unwrap_or(sPath).to_owned()
        })?;
    }
    Ok(())
}

/// Spell the files of the tests relative to the project. This runs at every load as well, because
/// an agent can write such a path into a project that is already current.
pub(crate) fn fnShortenTestPaths(jsonWorkflow: &mut Value, sRepository: &str) {
    for jsonStep in flistSteps(jsonWorkflow) {
        let sRoot = fsFindRoot(jsonStep, sRepository);
        let Some(dictTests) = jsonStep.get_mut("dictTests").and_then(Value::as_object_mut) else { continue; };
        for jsonTest in dictTests.values_mut() {
            for sField in ["sFilePath", "sStandardsPath"] {
                let optionalsShort = jsonTest[sField.to_owned()].as_str().and_then(|sPath| foptionalsTakeOff(sPath, &sRoot)).map(str::to_owned);
                if let Some(sShort) = optionalsShort { jsonTest[sField] = json!(sShort); }
            }
        }
    }
}

/// Give every step without an identity one, made from its name. An identity never changes again,
/// so that a step can be renamed or moved and every reference to it holds.
pub(crate) fn fnNameSteps(jsonWorkflow: &mut Value) -> Result<(), String> {
    let listSteps = flistSteps(jsonWorkflow);
    let mut setUsed: BTreeSet<String> = listSteps.iter().filter_map(|jsonStep| jsonStep["sStepId"].as_str()).filter(|sId| !sId.is_empty()).map(str::to_owned).collect();
    for (iIndex, jsonStep) in listSteps.iter_mut().enumerate() {
        if !jsonStep.is_object() || !fbIsNothing(&jsonStep["sStepId"]) { continue; }
        if !fbIsNothing(&jsonStep["sName"]) && !jsonStep["sName"].is_string() { return Err(format!("Step{:02}: 'sName' must be a text", iIndex + 1)); }
        let sName = jsonStep["sName"].as_str().unwrap_or_default().to_lowercase();
        let sSpaced: String = sName.chars().map(|sOne| if sOne.is_ascii_lowercase() || sOne.is_ascii_digit() { sOne } else { ' ' }).collect();
        let saWords: Vec<&str> = sSpaced.split(' ').filter(|sWord| !sWord.is_empty()).collect();
        let sBase = if saWords.is_empty() { format!("step-{}", iIndex + 1) } else { saWords.join("-") };
        let mut sId = sBase.clone();
        let mut iSuffix = 2;
        while !setUsed.insert(sId.clone()) { sId = format!("{sBase}-{iSuffix}"); iSuffix += 1; }
        jsonStep["sStepId"] = json!(sId);
    }
    Ok(())
}

/// Write `{step:<identity>.x}` for `{Step01.x}`. A number that belongs to no step stays.
pub(crate) fn fnReferToStepsByName(jsonWorkflow: &mut Value) -> Result<(), String> {
    let listIds: Vec<Value> = flistSteps(jsonWorkflow).iter().map(|jsonStep| jsonStep["sStepId"].clone()).collect();
    fnChangeReferences(jsonWorkflow, |iNumber| foptionalsNameStep(iNumber, &listIds))
}

fn foptionalsNameStep(iNumber: usize, listIds: &[Value]) -> Option<String> {
    listIds.get(iNumber.checked_sub(1)?)?.as_str().filter(|sId| !sId.is_empty()).map(|sId| format!("{{step:{sId}"))
}

/// Replace the part before the point in every `{Step01.x}` for which `foptionalsName` has another.
pub(crate) fn fnChangeReferences(jsonWorkflow: &mut Value, foptionalsName: impl Fn(usize) -> Option<String>) -> Result<(), String> {
    let saFields = ["saDataCommands", "saTestCommands", "saPlotCommands", "saPlotFiles", "saDependencies", "saSetupCommands", "saCommands", "saOutputFiles"];
    for (iIndex, jsonStep) in flistSteps(jsonWorkflow).iter_mut().enumerate() { fnChangeTexts(jsonStep, iIndex, &saFields, |sText| fsReplaceNumbers(sText, &foptionalsName))?; }
    Ok(())
}

fn fsReplaceNumbers(sText: &str, foptionalsName: &impl Fn(usize) -> Option<String>) -> String {
    let (mut sResult, mut sLeft) = (String::new(), sText);
    while let Some(iStart) = sLeft.find("{Step") {
        let sAfter = &sLeft[iStart + 5..];
        let iDigits = sAfter.bytes().take_while(u8::is_ascii_digit).count();
        let optionaliEnd = sAfter[iDigits..].strip_prefix('.').filter(|_| iDigits > 0).and_then(|sRest| sRest.find('}')).filter(|iLength| *iLength > 0).map(|iLength| iDigits + 1 + iLength + 1);
        let sWhole = &sLeft[iStart..iStart + 5 + optionaliEnd.unwrap_or_default()];
        sResult.push_str(&sLeft[..iStart]);
        match sAfter[..iDigits].parse().ok().filter(|_| optionaliEnd.is_some()).and_then(foptionalsName) {
            Some(sName) => sResult.push_str(&format!("{sName}{}", &sWhole[5 + iDigits..])),
            None => sResult.push_str(sWhole),
        }
        sLeft = &sLeft[iStart + sWhole.len()..];
    }
    sResult + sLeft
}

/// Join the two older lists of output files with the list of today.
fn fnJoinOutputFields(jsonStep: &mut Value, iIndex: usize) -> Result<(), String> {
    let mut listFiles: Vec<Value> = Vec::new();
    for sField in ["saOutputDataFiles", "saDataFiles", "saOutputFiles"] {
        let jsonField = jsonStep.as_object_mut().and_then(|dictStep| dictStep.remove(sField)).filter(|jsonField| !fbIsNothing(jsonField)).unwrap_or_else(|| json!([]));
        let Value::Array(listOlder) = jsonField else { return Err(format!("Step{:02}: '{sField}' must be a list", iIndex + 1)); };
        for jsonFile in listOlder { if sField == "saOutputDataFiles" || !listFiles.contains(&jsonFile) { listFiles.push(jsonFile); } }
    }
    jsonStep["saOutputDataFiles"] = json!(listFiles);
    if let Some(jsonKinds) = jsonStep.as_object_mut().and_then(|dictStep| dictStep.remove("dictDataFileCategories")) { jsonStep["dictOutputDataFileCategories"] = jsonKinds; }
    Ok(())
}

/// Give the time beside a fetched file its true name: when its hash became the current one.
fn fnRenameDigestTimes(jsonStep: &mut Value) {
    for dictRemote in jsonStep.get_mut("listRemoteData").and_then(Value::as_array_mut).into_iter().flatten().filter_map(Value::as_object_mut) {
        let Some(jsonTime) = dictRemote.remove("sRetrievedUtc").filter(|jsonTime| !jsonTime.is_null()) else { continue; };
        if dictRemote.get("sDigestBecameCurrentUtc").is_none_or(fbIsNothing) { let _ = dictRemote.insert("sDigestBecameCurrentUtc".into(), jsonTime); }
    }
}

/// Read the answers that old settings imply beyond doubt. A `false` says nothing: the old form
/// wrote it both for "no" and for no answer, so that question stays open.
fn fnAnswerFromOldValues(jsonAnswers: &mut Value) {
    if !jsonAnswers.is_object() { return; }
    for (sField, bImplied, sAnswer) in [
        ("sBlasVarianceAnswer", jsonAnswers["bAcceptBlasVariance"] == true, "accepted"),
        ("sOmpThreadsAnswer", !jsonAnswers["dOmpNumThreads"].is_null(), "pinned"),
        ("sMklModeAnswer", !fbIsNothing(&jsonAnswers["sMklCbwr"]), "pinned"),
    ] {
        if bImplied && fbIsNothing(&jsonAnswers[sField]) { jsonAnswers[sField] = json!(sAnswer); }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fjsonMigrate(mut jsonWorkflow: Value, sRepository: &str) -> Value {
        fnMigrate(&mut jsonWorkflow, sRepository).unwrap();
        jsonWorkflow
    }

    #[test]
    fn fnBringTheOldestFormToTheCurrentOne() {
        let jsonNew = fjsonMigrate(json!({"bVaibified": true, "iAICSLevel": 3, "listSteps": [
            {"sName": "Fit the Data!", "sDirectory": "/workspace/p/fit", "bEnabled": false, "saDataFiles": ["/workspace/p/fit/a.csv", "b.csv"], "saOutputFiles": ["b.csv", "/workspace/p/c"], "dictDataFileCategories": {"b.csv": "supporting"},
                "saTestCommands": ["pytest"], "dictVerification": {"listModifiedFiles": ["/workspace/p/z", "./a", "", "a"]}},
            {"sName": "Fit the data", "sDirectory": "plot", "saPlotCommands": ["python p.py {Scene01.a} {Step9.x}"], "bInteractive": " No "}]}), "/workspace/p");
        let (jsonFirst, jsonSecond) = (&jsonNew["listSteps"][0], &jsonNew["listSteps"][1]);
        assert_eq!((&jsonNew["iWorkflowSchemaVersion"], &jsonNew["bVaibified"], &jsonNew["iAICSLevel"]), (&json!(14), &Value::Null, &Value::Null));
        assert_eq!((&jsonFirst["sStepId"], &jsonSecond["sStepId"]), (&json!("fit-the-data"), &json!("fit-the-data-2")));
        assert_eq!((&jsonFirst["sDirectory"], &jsonFirst["bRunEnabled"], jsonFirst.get("bEnabled")), (&json!("fit"), &json!(false), None));
        assert_eq!((&jsonFirst["saOutputDataFiles"], jsonFirst.get("saDataFiles"), jsonFirst.get("saOutputFiles")), (&json!(["a.csv", "b.csv", "c"]), None, None));
        assert_eq!((&jsonFirst["dictOutputDataFileCategories"], &jsonFirst["dictTests"]["dictIntegrity"]["saCommands"]), (&json!({"b.csv": "supporting"}), &json!(["pytest"])));
        assert_eq!((&jsonFirst["dictVerification"]["listModifiedFiles"], &jsonFirst["dictVerification"]["sIntegrity"]), (&json!(["a", "z"]), &json!("untested")));
        assert_eq!((&jsonSecond["saPlotCommands"], &jsonSecond["bInteractive"]), (&json!(["python p.py {step:fit-the-data.a} {Step9.x}"]), &json!(false)));
        assert_eq!((&jsonSecond["saInputDataFiles"], &jsonSecond["bNoInputData"], &jsonSecond["listRemoteData"]), (&json!([]), &json!(false), &json!([])));
        let dictStatus = jsonNew["dictSyncStatus"].as_object().unwrap();
        assert_eq!(dictStatus.keys().collect::<Vec<_>>(), ["fit/a.csv"]);
        assert_eq!((&dictStatus["fit/a.csv"]["bOverleaf"], &dictStatus["fit/a.csv"]["bZenodo"], &dictStatus["fit/a.csv"]["bGithub"]), (&json!(true), &json!(true), &json!(false)));
    }

    #[test]
    fn fnRunOnlyTheChangesThatAreDue() {
        let jsonCurrent = json!({"iWorkflowSchemaVersion": 14, "bVaibified": true, "iAICSLevel": 1, "listSteps": [{"bEnabled": 1, "saDataFiles": ["a"], "saPlotCommands": ["{Step1.a}"]}]});
        assert_eq!(fjsonMigrate(jsonCurrent.clone(), "/workspace/p"), jsonCurrent);
        let jsonEleven = fjsonMigrate(json!({"iWorkflowSchemaVersion": "11", "iAICSLevel": 1, "listSteps": [{"listRemoteData": [{"sRetrievedUtc": "A"}, {"sRetrievedUtc": "B", "sDigestBecameCurrentUtc": "C"}, {"sRetrievedUtc": null}]}]}), "");
        assert_eq!(jsonEleven, json!({"iWorkflowSchemaVersion": 14, "iAICSLevel": 1, "listSteps": [{"listRemoteData": [{"sDigestBecameCurrentUtc": "A"}, {"sDigestBecameCurrentUtc": "C"}, {}]}]}));
        for (jsonVersion, iVersion) in [(json!(null), 0), (json!("x"), 0), (json!(true), 1), (json!(3.9), 3), (json!([2]), 0), (json!(" 7 "), 7), (json!("1_0"), 10), (json!("1__0"), 0), (json!("99999999999999999999"), i64::MAX)] { assert_eq!(fiReadVersion(&json!({"iWorkflowSchemaVersion": jsonVersion})), iVersion); }
    }

    #[test]
    fn fnRefuseANewerOrBrokenProject() {
        let fsRefuse = |mut jsonWorkflow: Value| fnMigrate(&mut jsonWorkflow, "").unwrap_err();
        assert!(fsRefuse(json!({"iWorkflowSchemaVersion": 15})).starts_with("Workflow schema version 15 is newer than this build understands (current 14)."));
        assert_eq!(fsRefuse(json!({"listSteps": null})), "'listSteps' is not a list");
        assert_eq!(fsRefuse(json!({"listSteps": [{}, 7]})), "Step02 is not an object");
        assert_eq!(fsRefuse(json!({"listSteps": [{"saPlotFiles": "abc"}]})), "Step01: 'saPlotFiles' must be a list");
        assert_eq!(fsRefuse(json!({"iWorkflowSchemaVersion": 7, "listSteps": [{"saDataFiles": "abc"}]})), "Step01: 'saDataFiles' must be a list");
        assert_eq!(fsRefuse(json!({"iWorkflowSchemaVersion": 5, "listSteps": [{"sName": 7}]})), "Step01: 'sName' must be a text");
        assert_eq!(fsRefuse(json!({"listSteps": [{"sDirectory": "/workspace/p/a"}, {"dictVerification": {"listModifiedFiles": [null, 7]}}]})), "Step02: 'listModifiedFiles' must hold only texts");
        let mut jsonNoText = json!({"iWorkflowSchemaVersion": 1, "listSteps": [{"sDirectory": ["fit"]}]});
        assert_eq!(fnMigrate(&mut jsonNoText, "/workspace/p").unwrap_err(), "Step01: 'sDirectory' must be a text");
        assert_eq!(jsonNoText["listSteps"][0]["sDirectory"], json!(["fit"]));
        assert_eq!(fsRefuse(json!({"dictSyncStatus": 7, "listSteps": []})), "'dictSyncStatus' must be an object");
    }

    #[test]
    fn fnNeverAnswerForTheResearcher() {
        let fjsonAnswer = |jsonOld: Value| fjsonMigrate(json!({"iWorkflowSchemaVersion": 12, "dictDeterminism": jsonOld}), "")["dictDeterminism"].take();
        assert_eq!(fjsonAnswer(json!({"bAcceptBlasVariance": false, "sMklCbwr": ""})), json!({"bAcceptBlasVariance": false, "sMklCbwr": ""}));
        assert_eq!(fjsonAnswer(json!({"bAcceptBlasVariance": true, "dOmpNumThreads": 0, "sMklCbwr": "C", "sMklModeAnswer": "rejected"})),
            json!({"bAcceptBlasVariance": true, "dOmpNumThreads": 0, "sMklCbwr": "C", "sMklModeAnswer": "rejected", "sBlasVarianceAnswer": "accepted", "sOmpThreadsAnswer": "pinned"}));
        assert_eq!(fjsonMigrate(json!({"iWorkflowSchemaVersion": 12}), "").get("dictDeterminism"), None);
    }

    #[test]
    fn fnShortenOnlyPathsInTheProject() {
        let mut jsonWorkflow = json!({"listSteps": [{"sDirectory": "/workspace/p/a", "dictTests": {"dictIntegrity": {"sFilePath": "/workspace/p/a/t.py", "sStandardsPath": "/workspace/pq/s"}, "listUserTests": []}}]});
        fnShortenTestPaths(&mut jsonWorkflow, "");
        assert_eq!(jsonWorkflow["listSteps"][0]["dictTests"]["dictIntegrity"], json!({"sFilePath": "a/t.py", "sStandardsPath": "/workspace/pq/s"}));
        for (sPath, optionalsShort) in [("/r/a", Some("a")), ("/r", Some("")), ("/ra", None), ("/r/{x}", None), ("a", None)] { assert_eq!(foptionalsTakeOff(sPath, "/r"), optionalsShort, "{sPath}"); }
    }

    #[test]
    fn fnReplaceOnlyNumbersOfSteps() {
        let listIds = [json!("a"), Value::Null];
        for (sText, sNew) in [("x{Step01.b}y{Step1.c}", "x{step:a.b}y{step:a.c}"), ("{Step2.b}{Step3.b}{Step0.b}", "{Step2.b}{Step3.b}{Step0.b}"), ("{Step1.}{Step.b}{Step1b}", "{Step1.}{Step.b}{Step1b}"),
            ("{Step1.é{Step1.x}", "{step:a.é{Step1.x}"), ("{Step1.b", "{Step1.b"), ("{step:a.b}", "{step:a.b}")] { assert_eq!(fsReplaceNumbers(sText, &|iNumber| foptionalsNameStep(iNumber, &listIds)), sNew, "{sText}"); }
        assert_eq!(fsRenameScenes("{Scene01.a}{Scene.b}{Scene1b}{Scene2.c"), "{Step01.a}{Scene.b}{Scene1b}{Step2.c");
    }
}
