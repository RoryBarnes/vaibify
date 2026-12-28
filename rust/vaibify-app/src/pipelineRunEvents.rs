//! Messages for the authorized pipeline caller. These observations do not grant admission.
#![forbid(unsafe_code)]

use std::collections::BTreeSet;
use crate::browserBootstrap::{BrowserBootstrapEngine, BrowserConnectionError, QuitAdmissionGateError};
use vaibify_domain::operationJournal::{DecodedJournalObject, DecodedJournalValue, JournalInteger, PythonString};
use vaibify_runtime::ownershipRegistry::{OwnershipSnapshot, RuntimeOwnershipRegistry, S_JOINABLE_PIPELINE_WORK};

fn fnInsertText(dictEvent: &mut DecodedJournalObject, sKey: &str, sValue: &str) {
    dictEvent.fnInsertDecoded(PythonString::fsCreateFromUnicode(sKey),
        DecodedJournalValue::String(PythonString::fsCreateFromUnicode(sValue)));
}

fn fdictBeginRefusal(sAction: &str, dictRequest: &DecodedJournalObject) -> DecodedJournalObject {
    let mut dictEvent = DecodedJournalObject::fdictCreateEmpty();
    fnInsertText(&mut dictEvent, "sType", "runRefused");
    fnInsertText(&mut dictEvent, "sAction", sAction);
    let jsonIndices = dictRequest.foptionaljsonFind("listStepIndices").cloned()
        .unwrap_or_else(|| DecodedJournalValue::Array(Vec::new()));
    dictEvent.fnInsertDecoded(PythonString::fsCreateFromUnicode("listStepIndices"), jsonIndices);
    dictEvent
}

fn fdictRefuseBusyRun(
    sAction: &str, dictRequest: &DecodedJournalObject, sBusyDescription: &str, sHolderProject: &str,
) -> DecodedJournalObject {
    let mut dictEvent = fdictBeginRefusal(sAction, dictRequest);
    fnInsertText(&mut dictEvent, "sHolderProject", sHolderProject);
    let sMessage = if !sBusyDescription.is_empty() {
        format!("Refused '{sAction}': {sBusyDescription} is still running in this container and holds it \
            until it finishes. Retry when it does.")
    } else {
        let sHolder = if sHolderProject.is_empty() { "a pipeline action" } else { sHolderProject };
        let sVerb = if sHolderProject.is_empty() { "is already running" } else { "is already running a pipeline" };
        format!("Refused '{sAction}': {sHolder} {sVerb} in this container. Wait for it to finish, \
            or stop it with the Kill button, then retry.")
    };
    fnInsertText(&mut dictEvent, "sMessage", &sMessage);
    dictEvent
}

impl BrowserBootstrapEngine {
    /// Check the project's own slot before any other work blocking a join.
    pub(crate) fn foptionaldictRefuseBlockedRun(
        &self, dictRegistry: &RuntimeOwnershipRegistry, recordOwner: &OwnershipSnapshot,
        sContainerId: &str, sRunProject: &str, sAction: &str, dictRequest: &DecodedJournalObject,
    ) -> Result<Option<DecodedJournalObject>, BrowserConnectionError> {
        let listLive = dictRegistry.flistCaptureContainerProjects(recordOwner, sContainerId)
            .map_err(BrowserConnectionError::Owner)?;
        if let Some((sName, sPath)) = listLive.iter().find(|(_, sPath)| sPath == sRunProject) {
            let sHolder = if sPath.is_empty() { String::new() } else { format!("project '{sName}' ({sPath})") };
            return Ok(Some(fdictRefuseBusyRun(sAction, dictRequest, "", &sHolder)));
        }
        let sBusy = self.fsDescribeWorkBlockingAJoin(
            dictRegistry, recordOwner.fsBorrowResourceName(), S_JOINABLE_PIPELINE_WORK)?;
        Ok((!sBusy.is_empty()).then(|| fdictRefuseBusyRun(sAction, dictRequest, &sBusy, "")))
    }

    /// Describe a failed launch using the Quit gate as observed at refusal.
    pub(crate) fn fdictDescribeLaunchRefusal(
        &self, sAction: &str, dictRequest: &DecodedJournalObject,
    ) -> Result<DecodedJournalObject, QuitAdmissionGateError> {
        if !self.fbQuitAdmissionGateClosed()? { return Ok(fdictRefuseBusyRun(sAction, dictRequest, "", "")); }
        let mut dictEvent = fdictBeginRefusal(sAction, dictRequest);
        fnInsertText(&mut dictEvent, "sHolderProject", "");
        fnInsertText(&mut dictEvent, "sMessage", &format!("Refused '{sAction}': vaibify is shutting down and admits \
            no new work; if the Quit is refused, try again in a moment."));
        Ok(dictEvent)
    }
}

/// Report other live projects to an authorized dashboard poll using only
/// the selected container's registry. The open repository can be empty.
pub(crate) fn fjsonDescribeOtherProjectRuns(
    dictRegistry: &RuntimeOwnershipRegistry, recordOwner: &OwnershipSnapshot,
    sContainerId: &str, sOpenProject: &str,
) -> Result<serde_json::Value, vaibify_runtime::ownershipRegistry::OwnershipRegistryError> {
    let listLive = dictRegistry.flistBorrowContainerPipelineRuns(recordOwner, sContainerId)?;
    let listOther: Vec<_> = listLive.into_iter().filter(|recordRun| recordRun.sProjectRepoPath != sOpenProject)
        .map(|recordRun| serde_json::json!({
            "sWorkflowName": recordRun.sWorkflowName,
            "sProjectRepoPath": recordRun.sProjectRepoPath,
            "sWorkflowPath": recordRun.sWorkflowPath,
        })).collect();
    if listOther.is_empty() { return Ok(serde_json::json!({})); }
    Ok(serde_json::json!({"iRunningProjectCount": listOther.len(), "listRunningProjects": listOther}))
}

/// Only the requesting socket receives its own frame for confirmation. A
/// warning must never repeat those fields or count as permission to launch.
pub(crate) fn fdictBuildSharingEvent(
    sAction: &str, dictRequest: &DecodedJournalObject, jsonNotice: &serde_json::Value,
    recordPolicy: crate::journalJsonNumber::JournalIntegerDigitPolicy,
) -> Result<DecodedJournalObject, &'static str> {
    let bAcknowledged = dictRequest.foptionaljsonFind("bAcknowledgeConcurrentRun")
        .is_some_and(crate::journalJsonValue::fbHasPythonJsonTruth);
    let sMessage = jsonNotice["sMessage"].as_str().ok_or("Missing concurrent run message")?;
    let mut dictEvent = if bAcknowledged {
        let mut dictWarning = DecodedJournalObject::fdictCreateEmpty();
        fnInsertText(&mut dictWarning, "sType", "concurrentRunWarning");
        dictWarning
    } else {
        let mut dictRefusal = fdictBeginRefusal(sAction, dictRequest);
        fnInsertText(&mut dictRefusal, "sReason", "concurrentRun");
        dictRefusal.fnInsertDecoded(PythonString::fsCreateFromUnicode("dictOriginalRequest"),
            DecodedJournalValue::Object(dictRequest.clone()));
        dictRefusal
    };
    // Only the generated notice crosses from serde. Keep original request
    // integers, strings and nested data in their lossless representation.
    let jsonFields = crate::journalJsonValue::fjsonDecodeJournalJsonValue(jsonNotice.to_string().as_bytes(), recordPolicy)
        .map_err(|_| "Invalid concurrent run notice")?;
    let DecodedJournalValue::Object(dictNotice) = &jsonFields else { return Err("Expected a concurrent run notice"); };
    for sKey in ["iRunningProjectCount", "listRunningProjects", "dictContainerLimits"] {
        let jsonField = dictNotice.foptionaljsonFind(sKey).ok_or("Incomplete concurrent run notice")?;
        dictEvent.fnInsertDecoded(PythonString::fsCreateFromUnicode(sKey), jsonField.clone());
    }
    let sSuffix = if bAcknowledged { "" } else { " Nothing was started; confirm to run it anyway." };
    fnInsertText(&mut dictEvent, "sMessage", &format!("{sMessage}{sSuffix}"));
    Ok(dictEvent)
}

pub(crate) fn fjsonCreateStepOutput(sLine: PythonString) -> DecodedJournalValue {
    let mut dictOutput = DecodedJournalObject::fdictCreateEmpty();
    fnInsertText(&mut dictOutput, "sType", "output");
    dictOutput.fnInsertDecoded(PythonString::fsCreateFromUnicode("sLine"), DecodedJournalValue::String(sLine));
    DecodedJournalValue::Object(dictOutput)
}

// The loader requires a name but leaves its JSON type unchanged.
// Python displays top-level strings directly and quotes strings inside collections.
pub(crate) fn fsDisplayStepName(jsonName: &DecodedJournalValue) -> std::io::Result<PythonString> {
    use crate::pythonCharacters::fsQuotePythonString;
    if let DecodedJournalValue::String(sName) = jsonName { return Ok(sName.clone()); }
    let mut sDisplay = String::new();
    let mut listPending = vec![(jsonName, 0usize)];
    while let Some((jsonValue, iIndex)) = listPending.pop() {
        match jsonValue {
            DecodedJournalValue::Null => sDisplay.push_str("None"),
            DecodedJournalValue::Boolean(bValue) => sDisplay.push_str(if *bValue { "True" } else { "False" }),
            DecodedJournalValue::Integer(iValue) => sDisplay.push_str(iValue.fsBorrowCanonicalDecimal()),
            DecodedJournalValue::Float(dValue) if dValue.is_nan() => sDisplay.push_str("nan"),
            DecodedJournalValue::Float(dValue) if dValue.is_infinite() => sDisplay.push_str(
                if dValue.is_sign_negative() { "-inf" } else { "inf" }),
            DecodedJournalValue::Float(dValue) => sDisplay.push_str(
                &crate::journalJsonEncoding::fsFormatJournalPythonFloat(*dValue).map_err(std::io::Error::other)?),
            DecodedJournalValue::String(sValue) => sDisplay.push_str(&fsQuotePythonString(sValue)),
            DecodedJournalValue::Array(listItems) => {
                if iIndex == 0 { sDisplay.push('['); }
                let Some(jsonItem) = listItems.get(iIndex) else { sDisplay.push(']'); continue; };
                if iIndex != 0 { sDisplay.push_str(", "); }
                listPending.push((jsonValue, iIndex + 1));
                listPending.push((jsonItem, 0));
            }
            DecodedJournalValue::Object(dictItems) => {
                if iIndex == 0 { sDisplay.push('{'); }
                let Some((sKey, jsonItem)) = dictItems.flistBorrowEntries().get(iIndex) else {
                    sDisplay.push('}'); continue;
                };
                if iIndex != 0 { sDisplay.push_str(", "); }
                sDisplay.push_str(&fsQuotePythonString(sKey));
                sDisplay.push_str(": ");
                listPending.push((jsonValue, iIndex + 1));
                listPending.push((jsonItem, 0));
            }
        }
    }
    Ok(PythonString::fsCreateFromUnicode(&sDisplay))
}

pub(crate) fn flistBuildStepBanner(
    sStepLabel: &str, sName: &PythonString, optionalsMissing: Option<&PythonString>,
) -> Vec<PythonString> {
    let mut iaBanner: Vec<u32> = format!("Step {sStepLabel} - ").chars().map(u32::from).collect();
    iaBanner.extend_from_slice(sName.flistBorrowCodepoints());
    if let Some(sMissing) = optionalsMissing {
        let mut iaLine: Vec<u32> = "SKIPPED: ".chars().map(u32::from).collect();
        iaLine.extend(iaBanner);
        iaLine.extend(" (dependency not found: ".chars().map(u32::from));
        iaLine.extend_from_slice(sMissing.flistBorrowCodepoints());
        iaLine.push(u32::from(b')'));
        return vec![PythonString::fsCreateFromCodepoints(iaLine).expect("decoded dependency message")];
    }
    let sRule = PythonString::fsCreateFromUnicode(&"=".repeat(iaBanner.len()));
    let sBlank = PythonString::fsCreateFromUnicode("");
    let sBanner = PythonString::fsCreateFromCodepoints(iaBanner).expect("decoded step banner");
    vec![sBlank.clone(), sRule.clone(), sBanner, sRule, sBlank]
}

/// Prepare a selected automatic step. The caller supplies its authorized
/// file check. Only a delivered start event allows execution to proceed.
pub(crate) async fn fbPrepareAutomaticStep<F, G>(
    dictWorkflow: &DecodedJournalObject, iIndex: usize, sStepLabel: &str, dictVariables: &DecodedJournalObject,
    mut genericIsFile: F, mut genericDeliver: G,
) -> std::io::Result<bool>
where
    F: AsyncFnMut(&PythonString) -> std::io::Result<bool>,
    G: AsyncFnMut(DecodedJournalValue) -> std::io::Result<()>,
{
    let dictStep = crate::pipelineState::fdictReadAutomaticStep(dictWorkflow, iIndex).map_err(std::io::Error::other)?;
    let jsonStart = crate::pipelineState::fjsonBuildAutomaticStepEvent(dictWorkflow, iIndex)
        .map_err(std::io::Error::other)?;
    let sName = match dictStep.foptionaljsonFind("sName") {
        None => PythonString::fsCreateFromUnicode(&format!("Step {}", iIndex + 1)),
        Some(jsonName) => fsDisplayStepName(jsonName)?,
    };
    let mut optionalsMissing = None;
    for sPath in crate::pipelineSteps::fsaCollectStepDependencies(dictStep, dictVariables).map_err(std::io::Error::other)? {
        if !genericIsFile(&sPath).await? {
            optionalsMissing = Some(sPath);
            break;
        }
    }
    for sLine in flistBuildStepBanner(sStepLabel, &sName, optionalsMissing.as_ref()) {
        genericDeliver(fjsonCreateStepOutput(sLine)).await?;
    }
    let jsonStatus = if optionalsMissing.is_some() {
        serde_json::json!({"sType":"stepFail", "iStepNumber":iIndex + 1, "iExitCode":1})
    } else { jsonStart };
    let recordPolicy = crate::journalJsonNumber::JournalIntegerDigitPolicy::frecordCreate(0).expect("generated numbers");
    let jsonEvent = crate::journalJsonValue::fjsonDecodeJournalJsonValue(jsonStatus.to_string().as_bytes(), recordPolicy)
        .map_err(std::io::Error::other)?;
    genericDeliver(jsonEvent).await?;
    Ok(optionalsMissing.is_none())
}

/// Drive an admitted run in workflow order. Each handler takes the original
/// zero-based index. The caller owns execution, recording and interactive replies.
pub(crate) async fn fiDispatchSelectedSteps<F, G, H, J>(
    dictWorkflow: &DecodedJournalObject, dictVariables: &DecodedJournalObject,
    iStartStep: usize, optionalsetRunStepIndices: Option<&BTreeSet<usize>>,
    mut genericIsFile: F, mut genericDeliver: G, mut genericAutomatic: H, mut genericInteractive: J,
) -> std::io::Result<i64>
where
    F: AsyncFnMut(&PythonString) -> std::io::Result<bool>,
    G: AsyncFnMut(DecodedJournalValue) -> std::io::Result<()>,
    H: AsyncFnMut(usize, &str) -> std::io::Result<i64>,
    J: AsyncFnMut(usize) -> std::io::Result<i64>,
{
    let Some(DecodedJournalValue::Array(listSteps)) = dictWorkflow.foptionaljsonFind("listSteps") else {
        return Err(std::io::Error::other("Missing workflow steps"));
    };
    let listSelected = crate::pipelineSteps::flistSelectRunSteps(listSteps, iStartStep, optionalsetRunStepIndices)
        .map_err(std::io::Error::other)?;
    let mut iFinalExitCode = 0;
    for (iIndex, sLabel, bInteractive) in listSelected {
        let iExitCode = if bInteractive {
            genericInteractive(iIndex).await?
        } else if fbPrepareAutomaticStep(
            dictWorkflow, iIndex, &sLabel, dictVariables, &mut genericIsFile, &mut genericDeliver,
        ).await? {
            genericAutomatic(iIndex, &sLabel).await?
        } else {
            1
        };
        if iExitCode != 0 { iFinalExitCode = iExitCode; }
    }
    Ok(iFinalExitCode)
}

/// Report names from two successful snapshots. These are display strings,
/// never an authorization to open the files.
pub(crate) fn foptionaldictDescribeDiscoveredOutputs(
    dictStep: &DecodedJournalObject, iStepNumber: usize, sDirectory: &PythonString,
    setBefore: &BTreeSet<PythonString>, setAfter: &BTreeSet<PythonString>,
) -> Result<Option<DecodedJournalObject>, &'static str> {
    let mut setExpected = BTreeSet::new();
    for sField in ["saOutputDataFiles", "saPlotFiles"] {
        let Some(jsonFiles) = dictStep.foptionaljsonFind(sField) else { continue; };
        let DecodedJournalValue::Array(listFiles) = jsonFiles else { return Err("Expected an output file list"); };
        for jsonFile in listFiles {
            let DecodedJournalValue::String(sFile) = jsonFile else { return Err("Expected an output filename"); };
            let _ = setExpected.insert(sFile.flistBorrowCodepoints());
        }
    }
    let mut iaPrefix = sDirectory.flistBorrowCodepoints().to_vec();
    iaPrefix.push(u32::from(b'/'));
    let mut iTotal = 0usize;
    let mut listDiscovered = Vec::new();
    for sFile in setAfter.difference(setBefore) {
        let iaFull = sFile.flistBorrowCodepoints();
        let iaRelative = iaFull.strip_prefix(iaPrefix.as_slice()).unwrap_or(iaFull);
        if setExpected.contains(iaRelative) || setExpected.contains(iaFull) { continue; }
        iTotal += 1;
        if iTotal > 5 { continue; }
        let mut dictFile = DecodedJournalObject::fdictCreateEmpty();
        let sRelative = PythonString::fsCreateFromCodepoints(iaRelative.to_vec()).expect("decoded filename");
        dictFile.fnInsertDecoded(PythonString::fsCreateFromUnicode("sFilePath"), DecodedJournalValue::String(sRelative));
        dictFile.fnInsertDecoded(PythonString::fsCreateFromUnicode("bExpected"), DecodedJournalValue::Boolean(false));
        listDiscovered.push(DecodedJournalValue::Object(dictFile));
    }
    if iTotal == 0 { return Ok(None); }
    let mut dictEvent = DecodedJournalObject::fdictCreateEmpty();
    fnInsertText(&mut dictEvent, "sType", "discoveredOutputs");
    for (sField, iValue) in [("iStepNumber", iStepNumber), ("iTotalDiscovered", iTotal)] {
        let iNumber = JournalInteger::fiCreateFromDecimal(&iValue.to_string()).expect("unsigned decimal");
        dictEvent.fnInsertDecoded(PythonString::fsCreateFromUnicode(sField), DecodedJournalValue::Integer(iNumber));
    }
    dictEvent.fnInsertDecoded(PythonString::fsCreateFromUnicode("listDiscovered"), DecodedJournalValue::Array(listDiscovered));
    Ok(Some(dictEvent))
}

const RECORD_OUTPUT_CHECK_LIMIT: std::time::Duration = std::time::Duration::from_secs(30);

fn fsQuoteStepName(dictStep: &DecodedJournalObject) -> std::io::Result<String> {
    let jsonName = match dictStep.foptionaljsonFind("sName") {
        None => return Ok("'?'".to_owned()),
        Some(DecodedJournalValue::String(sText)) => return Ok(crate::pythonCharacters::fsQuotePythonString(sText)),
        Some(jsonName) => jsonName,
    };
    let sDisplay = fsDisplayStepName(jsonName)?;
    Ok(sDisplay.flistBorrowCodepoints().iter().filter_map(|&iPoint| char::from_u32(iPoint)).collect())
}

pub(crate) fn fjsonCopyStepFields(dictStep: &DecodedJournalObject, saFields: &[&str]) -> std::io::Result<serde_json::Value> {
    let recordPolicy = crate::journalJsonNumber::JournalIntegerDigitPolicy::frecordCreate(0).expect("decoded step");
    let mut jsonStep = serde_json::json!({});
    for &sField in saFields {
        let Some(jsonField) = dictStep.foptionaljsonFind(sField) else { continue; };
        let baField = crate::journalJsonEncoding::fbaEncodeJournalJsonValue(jsonField, recordPolicy)
            .map_err(std::io::Error::other)?;
        jsonStep[sField] = serde_json::from_slice(&baField)?;
    }
    Ok(jsonStep)
}

fn fsaReadDeclaredOutputs(
    dictStep: &DecodedJournalObject, jsonVariables: &serde_json::Value, sWorkdir: &str,
) -> std::io::Result<Vec<String>> {
    let jsonStep = fjsonCopyStepFields(dictStep, &["sDirectory", "saPlotFiles", "saOutputDataFiles"])?;
    vaibify_runtime::workflowPlanning::flistResolveStepOutputPaths(&jsonStep, jsonVariables, sWorkdir)
        .map_err(|sReason| std::io::Error::new(std::io::ErrorKind::InvalidInput, sReason))
}

// A failed or misaligned read reports the first declared path as missing.
// Dropping a late read leaves its physical work with the supplied reader.
async fn fbCheckStepOutputs<F, G>(
    dictStep: &DecodedJournalObject, jsonVariables: &serde_json::Value, sWorkdir: &str,
    recordLimit: std::time::Duration, genericReadExists: &mut F, genericDeliver: &mut G,
) -> std::io::Result<bool>
where
    F: AsyncFnMut(&[String]) -> std::io::Result<Vec<bool>>,
    G: AsyncFnMut(serde_json::Value) -> std::io::Result<()>,
{
    let saPaths = fsaReadDeclaredOutputs(dictStep, jsonVariables, sWorkdir)?;
    if saPaths.is_empty() { return Ok(true); }
    let Ok(resultRead) = tokio::time::timeout(recordLimit, genericReadExists(&saPaths)).await else {
        let sLine = format!("Verification timed out checking outputs for step {} after {}s — reporting it \
            unverified rather than hanging.", fsQuoteStepName(dictStep)?, recordLimit.as_secs());
        genericDeliver(serde_json::json!({"sType":"verifyTimeout", "sLine":sLine})).await?;
        return Ok(false);
    };
    let optionaliMissing = match resultRead {
        Ok(baExists) if baExists.len() == saPaths.len() => baExists.iter().position(|bExists| !bExists),
        _ => Some(0),
    };
    let Some(iMissing) = optionaliMissing else { return Ok(true); };
    genericDeliver(serde_json::json!({"sType":"output", "sLine":format!("Missing: {}", saPaths[iMissing])})).await?;
    Ok(false)
}

/// Report whether each step's declared outputs exist, without running a step.
/// The variables are the run's own. Presence says nothing about file contents.
pub(crate) async fn fiReportDeclaredOutputs<F, G>(
    dictWorkflow: &DecodedJournalObject, jsonVariables: &serde_json::Value, sWorkdir: &str,
    mut genericReadExists: F, mut genericDeliver: G,
) -> std::io::Result<i64>
where
    F: AsyncFnMut(&[String]) -> std::io::Result<Vec<bool>>,
    G: AsyncFnMut(serde_json::Value) -> std::io::Result<()>,
{
    use serde_json::json;
    genericDeliver(json!({"sType":"started", "sCommand":"verify"})).await?;
    let ferrorRefuse = |sReason| std::io::Error::new(std::io::ErrorKind::InvalidInput, sReason);
    let Some(DecodedJournalValue::Array(listSteps)) = dictWorkflow.foptionaljsonFind("listSteps") else {
        return Err(ferrorRefuse("Missing workflow steps"));
    };
    let mut iFinalExitCode = 0;
    for (iIndex, jsonStep) in listSteps.iter().enumerate() {
        let DecodedJournalValue::Object(dictStep) = jsonStep else { return Err(ferrorRefuse("Expected a workflow step")); };
        let bPresent = fbCheckStepOutputs(dictStep, jsonVariables, sWorkdir, RECORD_OUTPUT_CHECK_LIMIT,
            &mut genericReadExists, &mut genericDeliver).await?;
        let (sType, iExitCode) = if bPresent { ("stepPass", 0) } else { ("stepFail", 1) };
        genericDeliver(json!({"sType":sType, "iStepNumber":iIndex + 1, "iExitCode":iExitCode})).await?;
        if !bPresent { iFinalExitCode = 1; }
    }
    let sType = if iFinalExitCode == 0 { "completed" } else { "failed" };
    genericDeliver(json!({"sType":sType, "iExitCode":iFinalExitCode})).await?;
    Ok(iFinalExitCode)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::Arc;
    use crate::dockerContainerRead::tests::ftAddLiveProject;
    use crate::journalJsonEncoding::fbaEncodeJournalJsonValue;
    use crate::journalJsonNumber::JournalIntegerDigitPolicy;
    use crate::journalJsonValue::fjsonDecodeJournalJsonValue;
    use serde_json::{Value, json};
    use vaibify_runtime::ownershipRegistry::OwnershipRegistryError;

    #[test]
    fn fnPollOnlyOtherLiveProjectsInDispatchOrder() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let sId = "b9".repeat(32);
        let sOther = "c7".repeat(32);
        let (recordOwner, _) = ftAddLiveProject(&mut dictRegistry, &sId, "open", "/open");
        let _ = ftAddLiveProject(&mut dictRegistry, &sOther, "foreign", "/z");
        let (recordPeer, recordFirst) = ftAddLiveProject(&mut dictRegistry, &sId, "zulu", "/z");
        let (_, recordSecond) = ftAddLiveProject(&mut dictRegistry, &sId, "alpha", "/a");
        assert!(matches!(fjsonDescribeOtherProjectRuns(&dictRegistry, &recordOwner, &sOther, "/open"),
            Err(OwnershipRegistryError::WrongResource)));
        let jsonFirst = json!({"sWorkflowName": "workflow-zulu", "sProjectRepoPath": "/z", "sWorkflowPath": "/z/project.json"});
        let jsonSecond = json!({"sWorkflowName": "workflow-alpha", "sProjectRepoPath": "/a", "sWorkflowPath": "/a/project.json"});
        assert_eq!(fjsonDescribeOtherProjectRuns(&dictRegistry, &recordOwner, &sId, "/open").unwrap(),
            json!({"iRunningProjectCount": 2, "listRunningProjects": [jsonFirst, jsonSecond]}));
        assert!(dictRegistry.fbFinishDurableTaskMember(&recordFirst));
        assert_eq!(fjsonDescribeOtherProjectRuns(&dictRegistry, &recordPeer, &sId, "/open").unwrap(),
            json!({"iRunningProjectCount": 1, "listRunningProjects": [jsonSecond]}));
        assert!(dictRegistry.fbFinishDurableTaskMember(&recordSecond));
        assert_eq!(fjsonDescribeOtherProjectRuns(&dictRegistry, &recordOwner, &sId, "/open").unwrap(), json!({}));
        let _ = ftAddLiveProject(&mut dictRegistry, &sId, "legacy", "");
        assert_eq!(fjsonDescribeOtherProjectRuns(&dictRegistry, &recordOwner, &sId, "").unwrap(),
            json!({"iRunningProjectCount": 1, "listRunningProjects": [
                {"sWorkflowName": "workflow-open", "sProjectRepoPath": "/open", "sWorkflowPath": "/open/project.json"}
            ]}));
    }

    fn fdictReadRequest(sRequest: &str) -> DecodedJournalObject {
        let recordPolicy = JournalIntegerDigitPolicy::frecordCreate(0).unwrap();
        let jsonRequest = fjsonDecodeJournalJsonValue(sRequest.as_bytes(), recordPolicy).unwrap();
        let DecodedJournalValue::Object(dictRequest) = &jsonRequest else { panic!("expected a request object") };
        dictRequest.clone()
    }

    fn fjsonReadEvent(dictEvent: DecodedJournalObject) -> Value {
        fjsonReadDecodedEvent(&DecodedJournalValue::Object(dictEvent))
    }

    fn fjsonReadDecodedEvent(jsonEvent: &DecodedJournalValue) -> Value {
        let recordPolicy = JournalIntegerDigitPolicy::frecordCreate(0).unwrap();
        let baEvent = fbaEncodeJournalJsonValue(jsonEvent, recordPolicy).unwrap();
        serde_json::from_slice(&baEvent).unwrap()
    }

    #[tokio::test]
    async fn fnPreferTheExactLiveProjectAndKeepOtherWorkDistinct() {
        let recordEngine = Arc::new(BrowserBootstrapEngine::frecordCreate());
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let sId = "a4".repeat(32);
        let (recordOwner, recordFirst) = ftAddLiveProject(&mut dictRegistry, &sId, "current", "/other");
        let (_, recordSecond) = ftAddLiveProject(&mut dictRegistry, &sId, "peer", "/target");
        let _ = ftAddLiveProject(&mut dictRegistry, &"d7".repeat(32), "unrelated", "/selected");
        let dictRequest = fdictReadRequest(r#"{"listStepIndices":[4,1,4],"extra":"request only"}"#);
        let foptionaljsonObserve = |dictRegistry: &RuntimeOwnershipRegistry, sProject: &str| {
            recordEngine.foptionaldictRefuseBlockedRun(dictRegistry, &recordOwner, &sId, sProject,
                "runSelected", &dictRequest).unwrap().map(fjsonReadEvent)
        };
        assert!(foptionaljsonObserve(&dictRegistry, "/selected").is_none());
        let (recordRelease, recordWait) = tokio::sync::oneshot::channel();
        let recordReply = recordEngine.frecordSuperviseAdmittedMutationWithDescription(
            recordOwner.fsBorrowResourceName().clone(), "checking", "input",
            async move { recordWait.await.unwrap() }).unwrap();
        assert_eq!(foptionaljsonObserve(&dictRegistry, "/target").unwrap(), json!({
            "sType":"runRefused", "sAction":"runSelected", "listStepIndices":[4,1,4],
            "sHolderProject":"project 'workflow-peer' (/target)",
            "sMessage":"Refused 'runSelected': project 'workflow-peer' (/target) is already running a pipeline in this container. Wait for it to finish, or stop it with the Kill button, then retry."
        }));
        assert!(dictRegistry.fbFinishDurableTaskMember(&recordSecond));
        assert_eq!(foptionaljsonObserve(&dictRegistry, "/target").unwrap(), json!({
            "sType":"runRefused", "sAction":"runSelected", "listStepIndices":[4,1,4], "sHolderProject":"",
            "sMessage":"Refused 'runSelected': checking on input is still running in this container and holds it until it finishes. Retry when it does."
        }));
        recordRelease.send(()).unwrap();
        recordReply.await.unwrap();
        assert!(foptionaljsonObserve(&dictRegistry, "/target").is_none());
        assert!(dictRegistry.fbFinishDurableTaskMember(&recordFirst));
        let recordWork = dictRegistry.frecordBeginDurableTaskMember(
            &recordOwner, "work".into(), "copy".into(), "other", "key").unwrap();
        assert!(foptionaljsonObserve(&dictRegistry, "/other").unwrap()["sMessage"].as_str().unwrap()
            .contains("a long-running task is still running"));
        assert!(dictRegistry.fbFinishDurableTaskMember(&recordWork));
    }

    #[test]
    fn fnRejectTheWrongResourceAndHandleAnUnnamedSlot() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let (recordOwner, _) = ftAddLiveProject(&mut dictRegistry, "selected", "owner", "");
        let dictRequest = fdictReadRequest(r#"{"listStepIndices":null}"#);
        assert!(matches!(recordEngine.foptionaldictRefuseBlockedRun(
            &dictRegistry, &recordOwner, "different", "", "runAll", &dictRequest),
            Err(BrowserConnectionError::Owner(OwnershipRegistryError::WrongResource))));
        let dictEvent = recordEngine.foptionaldictRefuseBlockedRun(
            &dictRegistry, &recordOwner, "selected", "", "runAll", &dictRequest).unwrap().unwrap();
        assert_eq!(fjsonReadEvent(dictEvent), json!({
            "sType":"runRefused","sAction":"runAll","listStepIndices":null,"sHolderProject":"",
            "sMessage":"Refused 'runAll': a pipeline action is already running in this container. Wait for it to finish, or stop it with the Kill button, then retry."
        }));
    }

    #[test]
    fn fnDistinguishQuitFromBusyWhenTheLaunchFails() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let dictRequest = DecodedJournalObject::fdictCreateEmpty();
        let fjsonRefusal = || fjsonReadEvent(recordEngine.fdictDescribeLaunchRefusal("runFrom", &dictRequest).unwrap());
        let jsonBusy = fjsonRefusal();
        assert!(jsonBusy["sMessage"].as_str().unwrap().contains("a pipeline action is already running"));
        let sGateId = recordEngine.fsCloseAdmissions(None).unwrap();
        assert_eq!(fjsonRefusal(), json!({
            "sType":"runRefused","sAction":"runFrom","listStepIndices":[],"sHolderProject":"",
            "sMessage":"Refused 'runFrom': vaibify is shutting down and admits no new work; if the Quit is refused, try again in a moment."
        }));
        recordEngine.fnReopenAdmissions(&sGateId).unwrap();
        assert_eq!(fjsonRefusal(), jsonBusy);
    }

    #[tokio::test]
    async fn fnEchoTheOriginalOnlyWhenRequestingConfirmation() {
        let recordPolicy = JournalIntegerDigitPolicy::frecordCreate(640).unwrap();
        let recordInspection = serde_json::from_value(json!({"HostConfig":{
            "NanoCpus":750000000, "Memory":1342177280
        }})).unwrap();
        let jsonNotice = crate::containerLimits::concurrentRun::foptionaljsonDescribeConcurrentRun(
            &[("peer", "/other"), ("mine", "/mine")], "/mine", async || Some(recordInspection)).await.unwrap();
        let sMessage = jsonNotice["sMessage"].as_str().unwrap();
        for (sFlag, bWarning) in [
            ("false", false), ("null", false), ("0", false), ("-0.0", false),
            (r#""""#, false), ("[]", false), ("{}", false), ("true", true), ("-1", true),
            (r#""false""#, true), ("[0]", true), (r#"{"b":false}"#, true),
        ] {
            let sRequest = format!(r#"{{"sAction":"runSelected","listStepIndices":[5,0,5],"nested":{{"field":1}},"bAcknowledgeConcurrentRun":{sFlag}}}"#);
            let dictRequest = fdictReadRequest(&sRequest);
            let jsonReply = fjsonReadEvent(fdictBuildSharingEvent("runSelected", &dictRequest, &jsonNotice,
                recordPolicy).unwrap());
            let mut jsonExpected = jsonNotice.clone();
            if bWarning {
                jsonExpected["sType"] = json!("concurrentRunWarning");
            } else {
                jsonExpected["sType"] = json!("runRefused");
                jsonExpected["sReason"] = json!("concurrentRun");
                jsonExpected["sAction"] = json!("runSelected");
                jsonExpected["listStepIndices"] = json!([5,0,5]);
                jsonExpected["dictOriginalRequest"] = serde_json::from_str(&sRequest).unwrap();
                jsonExpected["sMessage"] = json!(format!("{sMessage} Nothing was started; confirm to run it anyway."));
            }
            assert_eq!(jsonReply, jsonExpected, "{sFlag}");
        }
    }

    #[test]
    fn fnKeepOriginalValuesOutsideTheNativeNumberAndStringRange() {
        let recordPolicy = JournalIntegerDigitPolicy::frecordCreate(640).unwrap();
        let sRequest = r#"{"extra":[18446744073709551617123,"\ud800"],"sAction":"runAll"}"#;
        let dictRequest = fdictReadRequest(sRequest);
        let mut jsonNotice = json!({"sMessage":"Sharing", "iRunningProjectCount":1,
            "listRunningProjects":[{"sWorkflowName":"other","sProjectRepoPath":"/peer"}],
            "dictContainerLimits":{"fCpuLimit":null,"fMemoryGigabytes":null}});
        let dictReply = fdictBuildSharingEvent("runAll", &dictRequest, &jsonNotice, recordPolicy).unwrap();
        let jsonOriginal = dictReply.foptionaljsonFind("dictOriginalRequest").unwrap();
        let baOriginal = fbaEncodeJournalJsonValue(jsonOriginal, recordPolicy).unwrap();
        assert_eq!(baOriginal, fbaEncodeJournalJsonValue(&DecodedJournalValue::Object(dictRequest.clone()),
            recordPolicy).unwrap());
        assert!(matches!(dictReply.foptionaljsonFind("listStepIndices"),
            Some(DecodedJournalValue::Array(listIndices)) if listIndices.is_empty()));
        let _ = jsonNotice.as_object_mut().unwrap().remove("dictContainerLimits");
        assert!(fdictBuildSharingEvent("runAll", &dictRequest, &jsonNotice, recordPolicy).is_err());
    }

    #[tokio::test]
    async fn fnStopAtTheFirstNonFileAndReportOnlyThatDependency() {
        let dictWorkflow = fdictReadRequest(r#"{"listSteps":[{"bInteractive":true}, {
            "sName":"build", "saDataCommands":["{step:a.x} {step:a.x} {Step2.y} {Step9.z}"]
        }]}"#);
        let dictVariables = fdictReadRequest(r#"{"step:a.x":"Cargo.toml","Step2.y":"src","Step9.z":"later"}"#);
        let mut saChecks = Vec::new();
        let mut listEvents = Vec::new();
        let bReady = fbPrepareAutomaticStep(&dictWorkflow, 1, "A01", &dictVariables,
            async |sPath| {
                let sFile = crate::pythonCharacters::foptionalsReadUnicode(sPath).unwrap();
                assert!(matches!(sFile.as_str(), "Cargo.toml" | "src"));
                let pathFixture = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join(&sFile);
                saChecks.push(sFile);
                Ok(tokio::fs::metadata(pathFixture).await?.is_file())
            },
            async |jsonEvent| { listEvents.push(fjsonReadDecodedEvent(&jsonEvent)); Ok(()) },
        ).await.unwrap();
        assert!(!bReady);
        assert_eq!(saChecks, ["Cargo.toml", "src"]);
        assert_eq!(listEvents, vec![
            json!({"sType":"output","sLine":"SKIPPED: Step A01 - build (dependency not found: src)"}),
            json!({"sType":"stepFail","iStepNumber":2,"iExitCode":1}),
        ]);
    }

    #[tokio::test]
    async fn fnEmitTheCompleteBannerBeforeStartingTheSelectedStep() {
        let dictWorkflow = fdictReadRequest(r#"{"fDefaultWallClockBudgetSeconds":2.5,
            "listSteps":[{},{"bInteractive":true},{"sName":"α🎯","saPlotCommands":["{Step1.x}"]}]}"#);
        let dictVariables = fdictReadRequest(r#"{"Step1.x":"input"}"#);
        let mut listEvents = Vec::new();
        let bReady = fbPrepareAutomaticStep(&dictWorkflow, 2, "A02", &dictVariables,
            async |sPath| { assert!(sPath.fbEqualsUnicode("input")); Ok(true) },
            async |jsonEvent| { listEvents.push(fjsonReadDecodedEvent(&jsonEvent)); Ok(()) },
        ).await.unwrap();
        assert!(bReady);
        let mut listExpected: Vec<_> = ["", "=============", "Step A02 - α🎯", "=============", ""]
            .into_iter().map(|sLine| json!({"sType":"output","sLine":sLine})).collect();
        listExpected.push(json!({"sType":"stepStarted","iStepNumber":3,"fWallClockBudgetSeconds":2.5}));
        assert_eq!(listEvents, listExpected);
        let jsonUpdate = crate::pipelineState::fjsonBuildStepUpdateFromEvent(&listEvents[5], "now").unwrap();
        assert_eq!(jsonUpdate["iActiveStep"], 3);
        assert_eq!(jsonUpdate["fActiveStepBudgetSeconds"], 2.5);
    }

    #[tokio::test]
    async fn fnPropagateCheckAndDeliveryErrorsWithoutApprovingExecution() {
        let dictWorkflow = fdictReadRequest(r#"{"listSteps":[{"saCommands":["{Step1.x}"]},{"bInteractive":"yes"}]}"#);
        let dictVariables = fdictReadRequest(r#"{"Step1.x":"input"}"#);
        let errorCheck = fbPrepareAutomaticStep(&dictWorkflow, 0, "A01", &dictVariables,
            async |_| Err(std::io::Error::other("unavailable")), async |_| panic!("unexpected event"),
        ).await.unwrap_err();
        assert_eq!(errorCheck.to_string(), "unavailable");
        for iFailed in 1..=6 {
            let mut iCalls = 0;
            let errorSend = fbPrepareAutomaticStep(&dictWorkflow, 0, "A01", &dictVariables, async |_| Ok(true),
                async |_| {
                    iCalls += 1;
                    if iCalls == iFailed { return Err(std::io::Error::other("disconnected")); }
                    Ok(())
                },
            ).await.unwrap_err();
            assert_eq!(errorSend.to_string(), "disconnected");
            assert_eq!(iCalls, iFailed);
        }
        for iIndex in [1, 2] {
            assert!(fbPrepareAutomaticStep(&dictWorkflow, iIndex, "A02", &dictVariables,
                async |_| panic!("unexpected check"), async |_| panic!("unexpected event"),
            ).await.is_err());
        }
    }

    #[test]
    fn fnKeepUnpairedSurrogatesInStepOutput() {
        let sName = PythonString::fsCreateFromCodepoints(vec![0xd800]).unwrap();
        let sPath = PythonString::fsCreateFromCodepoints(vec![0xdc80]).unwrap();
        let listLines = flistBuildStepBanner("A01", &sName, Some(&sPath));
        let dictExpected = fdictReadRequest(r#"{"sLine":"SKIPPED: Step A01 - \ud800 (dependency not found: \udc80)"}"#);
        let Some(DecodedJournalValue::String(sExpected)) = dictExpected.foptionaljsonFind("sLine") else { panic!() };
        assert_eq!(listLines, [sExpected.clone()]);
    }

    #[tokio::test]
    async fn fnDisplayTheDecodedNameEvenWhenItIsNotText() {
        let dictWorkflow = fdictReadRequest(r#"{"listSteps":[
            {"sName":null, "saDataCommands":["{Step1.x}"]}, {"sName":42}, {"sName":false},
            {"sName":{"z":[null, true, 2.0, -0.0, 1e-8, "don't", "\udc80"],"a":{}}}, {}
        ]}"#);
        let dictVariables = fdictReadRequest(r#"{"Step1.x":"absent"}"#);
        let saNames = ["None", "42", "False", r#"{'z': [None, True, 2.0, -0.0, 1e-08, "don't", '\udc80'], 'a': {}}"#, "Step 5"];
        for (iIndex, sExpected) in saNames.into_iter().enumerate() {
            let mut listEvents = Vec::new();
            let sLabel = format!("A{:02}", iIndex + 1);
            let bReady = fbPrepareAutomaticStep(&dictWorkflow, iIndex, &sLabel, &dictVariables, async |_| Ok(false),
                async |jsonEvent| { listEvents.push(fjsonReadDecodedEvent(&jsonEvent)); Ok(()) },
            ).await.unwrap();
            assert_eq!(bReady, iIndex != 0);
            if iIndex == 0 {
                assert_eq!(listEvents[0]["sLine"], "SKIPPED: Step A01 - None (dependency not found: absent)");
                assert_eq!(listEvents[1]["sType"], "stepFail");
            } else {
                assert_eq!(listEvents[2]["sLine"], format!("Step {sLabel} - {sExpected}"));
                assert_eq!(listEvents[5]["sType"], "stepStarted");
            }
        }
    }

    #[test]
    fn fnFilterBothFormsOfDeclaredOutputsBeforeCappingInSnapshotOrder() {
        let dictStep = fdictReadRequest(r#"{"saOutputDataFiles":["a"], "saPlotFiles":["dir/b"]}"#);
        let sDirectory = PythonString::fsCreateFromUnicode("dir");
        let setBefore = ["dir/c", "dir/removed"].into_iter().map(PythonString::fsCreateFromUnicode).collect();
        let setAfter = ["dir/e", "dir2/a", "dir/a", "dir/b", "dir/c", "dir/d", "dir//f", "dir/z/α",
            "dir/h", "dir/g", "dir/d", "outside"].into_iter().map(PythonString::fsCreateFromUnicode).collect();
        let dictEvent = foptionaldictDescribeDiscoveredOutputs(&dictStep, 7, &sDirectory, &setBefore, &setAfter)
            .unwrap().unwrap();
        assert_eq!(fjsonReadEvent(dictEvent), json!({
            "sType":"discoveredOutputs", "iStepNumber":7, "iTotalDiscovered":8,
            "listDiscovered":[
                {"sFilePath":"/f", "bExpected":false}, {"sFilePath":"d", "bExpected":false},
                {"sFilePath":"e", "bExpected":false}, {"sFilePath":"g", "bExpected":false},
                {"sFilePath":"h", "bExpected":false}
            ]
        }));
        let setKnown = ["dir/c", "dir/a", "dir/b"].into_iter().map(PythonString::fsCreateFromUnicode).collect();
        assert!(foptionaldictDescribeDiscoveredOutputs(&dictStep, 7, &sDirectory, &setBefore, &setKnown)
            .unwrap().is_none());
    }

    #[test]
    fn fnStripOnlyAnExactDirectoryPrefixAndKeepDistinctSourceEntries() {
        let sDirectory = PythonString::fsCreateFromUnicode("dir");
        let setAfter = ["dir/x", "dir2/z", "x", "dir/α"].into_iter().map(PythonString::fsCreateFromUnicode).collect();
        let dictEvent = foptionaldictDescribeDiscoveredOutputs(&fdictReadRequest("{}"), 1, &sDirectory,
            &BTreeSet::new(), &setAfter).unwrap().unwrap();
        let jsonEvent = fjsonReadEvent(dictEvent);
        let listPaths: Vec<_> = jsonEvent["listDiscovered"].as_array().unwrap().iter()
            .map(|jsonEntry| jsonEntry["sFilePath"].as_str().unwrap()).collect();
        assert_eq!(listPaths, ["x", "α", "dir2/z", "x"]);
        assert_eq!(jsonEvent["iTotalDiscovered"], 4);
        for sInvalid in [r#"{"saPlotFiles":"x"}"#, r#"{"saOutputDataFiles":[null]}"#] {
            assert!(foptionaldictDescribeDiscoveredOutputs(&fdictReadRequest(sInvalid), 1, &sDirectory,
                &BTreeSet::new(), &setAfter).is_err());
        }
    }

    #[tokio::test]
    async fn fnKeepTheLastNonzeroExitAcrossMixedStepsAndLaterSuccess() {
        let dictWorkflow = fdictReadRequest(r#"{"fDefaultWallClockBudgetSeconds":2.5,"listSteps":[
            {}, {"bInteractive":true}, {"bRunEnabled":false}, {"saDataCommands":["{Step1.out}"]},
            {"bInteractive":"yes","saCommands":["{Step1.out}"]}, {"fWallClockBudgetSeconds":4}
        ]}"#);
        let dictVariables = fdictReadRequest(r#"{"Step1.out":"missing"}"#);
        let setSelected = BTreeSet::from([0, 2, 3, 4, 5]);
        let recordTrace = std::cell::RefCell::new(Vec::new());
        let iResult = fiDispatchSelectedSteps(&dictWorkflow, &dictVariables, 2, Some(&setSelected),
            async |sPath| {
                assert!(sPath.fbEqualsUnicode("missing"));
                recordTrace.borrow_mut().push(json!("missing"));
                Ok(false)
            },
            async |jsonEvent| {
                let jsonMessage = fjsonReadDecodedEvent(&jsonEvent);
                if jsonMessage["sType"] != "output" { recordTrace.borrow_mut().push(jsonMessage); }
                Ok(())
            },
            async |iIndex, sLabel: &str| {
                recordTrace.borrow_mut().push(json!([iIndex, sLabel]));
                let (iExit, _) = crate::commandStatus::ftRunOrdinaryStepSections("dataOnly", false, false,
                    async |_| Ok((if iIndex == 2 { 23 } else { 0 }, Some(0.25))),
                    async |_| Ok(()), async || panic!("unexpected tests"), async |_| panic!("unexpected message"),
                ).await?;
                Ok(iExit)
            },
            async |iIndex| { recordTrace.borrow_mut().push(json!(["interactive", iIndex])); Ok(-17) },
        ).await.unwrap();
        assert_eq!(recordTrace.into_inner(), vec![
            json!({"sType":"stepStarted","iStepNumber":3,"fWallClockBudgetSeconds":2.5}), json!([2,"A02"]),
            json!("missing"), json!({"sType":"stepFail","iStepNumber":4,"iExitCode":1}),
            json!(["interactive",4]),
            json!({"sType":"stepStarted","iStepNumber":6,"fWallClockBudgetSeconds":4.0}), json!([5,"A04"]),
        ]);
        assert_eq!(iResult, -17);
    }

    #[tokio::test]
    async fn fnKeepMissingInputFailureAfterLaterSuccessAndAcceptAnEmptySelection() {
        let dictWorkflow = fdictReadRequest(r#"{"listSteps":[{"saCommands":["{Step2.item}"]},{},{"bRunEnabled":false}]}"#);
        let dictVariables = fdictReadRequest(r#"{"Step2.item":"unavailable"}"#);
        for (optionalsetIndices, iaExpected, iExpected) in [
            (None, vec![1], 1), (Some(BTreeSet::new()), vec![], 0), (Some(BTreeSet::from([1])), vec![1], 0),
        ] {
            let mut iaExecuted = Vec::new();
            let iResult = fiDispatchSelectedSteps(&dictWorkflow, &dictVariables, 1, optionalsetIndices.as_ref(),
                async |_| Ok(false), async |_| Ok(()),
                async |iIndex, _| { iaExecuted.push(iIndex); Ok(0) }, async |_| panic!("unexpected interactive step"),
            ).await.unwrap();
            assert_eq!(iaExecuted, iaExpected);
            assert_eq!(iResult, iExpected);
        }
    }

    #[tokio::test]
    async fn fnStopDispatchOnAnErrorFromAnyHandler() {
        let dictVariables = fdictReadRequest(r#"{"Step1.input":"item"}"#);
        for sFailed in ["lookup", "event", "automatic", "interactive"] {
            let dictWorkflow = fdictReadRequest(r#"{"listSteps":[
                {"saCommands":["{Step1.input}"]}, {"bInteractive":true}, {}
            ]}"#);
            let errorRun = fiDispatchSelectedSteps(&dictWorkflow, &dictVariables, 1, None,
                async |_| if sFailed == "lookup" { Err(std::io::Error::other("lookup")) } else { Ok(true) },
                async |_| if sFailed == "event" { Err(std::io::Error::other("event")) } else { Ok(()) },
                async |iIndex, _| {
                    assert_eq!(iIndex, 0);
                    if sFailed == "automatic" { Err(std::io::Error::other("automatic")) } else { Ok(0) }
                },
                async |_| Err(std::io::Error::other("interactive")),
            ).await.unwrap_err();
            assert_eq!(errorRun.to_string(), sFailed);
        }
    }

    #[tokio::test]
    async fn fnReportTheFirstMissingOutputOfEachStepAndContinue() {
        let jsonWorkflow = json!({"listSteps":[
            {"sDirectory":"one", "saOutputDataFiles":["data.csv"], "saPlotFiles":["{sPlotDirectory}/fig.{sFigureType}", "../b.pdf"]},
            {"sDirectory":"empty"},
            {"saOutputDataFiles":["x", "/kept//raw", "y"]},
            {"sDirectory":"/abs/", "saPlotFiles":["here.pdf"]},
            {"sDirectory":null, "saPlotFiles":["a//b"]},
        ]});
        let jsonVariables = json!({"sRepoRoot":"/repo", "sPlotDirectory":"/repo/Plot", "sFigureType":"pdf"});
        let mut listReads = Vec::new();
        let mut listEvents = Vec::new();
        let iExitCode = fiReportDeclaredOutputs(&fdictReadRequest(&jsonWorkflow.to_string()), &jsonVariables, "work", async |saPaths: &[String]| {
            listReads.push(saPaths.to_vec());
            Ok(saPaths.iter().map(|sPath| sPath != "/kept//raw" && sPath != "/repo/work/y").collect())
        }, async |jsonEvent| { listEvents.push(jsonEvent); Ok(()) }).await.unwrap();
        assert_eq!(iExitCode, 1);
        assert_eq!(listReads, [
            vec!["/repo/Plot/fig.pdf", "/repo/b.pdf", "/repo/one/data.csv"],
            vec!["/repo/work/x", "/kept//raw", "/repo/work/y"],
            vec!["/abs/here.pdf"],
            vec!["a//b"],
        ]);
        assert_eq!(listEvents, [
            json!({"sType":"started", "sCommand":"verify"}),
            json!({"sType":"stepPass", "iStepNumber":1, "iExitCode":0}),
            json!({"sType":"stepPass", "iStepNumber":2, "iExitCode":0}),
            json!({"sType":"output", "sLine":"Missing: /kept//raw"}),
            json!({"sType":"stepFail", "iStepNumber":3, "iExitCode":1}),
            json!({"sType":"stepPass", "iStepNumber":4, "iExitCode":0}),
            json!({"sType":"stepPass", "iStepNumber":5, "iExitCode":0}),
            json!({"sType":"failed", "iExitCode":1}),
        ]);
    }

    #[tokio::test]
    async fn fnNeverPassAStepOnAFailedOrMisalignedRead() {
        let jsonWorkflow = json!({"listSteps":[{"saPlotFiles":["/a", "/b"]}]});
        for optionalbaExists in [None, Some(vec![true]), Some(vec![true; 3]), Some(vec![true; 2])] {
            let bExpected = optionalbaExists.as_ref().is_some_and(|baExists| baExists.len() == 2);
            let mut listEvents = Vec::new();
            let iExitCode = fiReportDeclaredOutputs(&fdictReadRequest(&jsonWorkflow.to_string()), &json!({}), "", async |_: &[String]| {
                optionalbaExists.clone().ok_or_else(|| std::io::Error::other("no container"))
            }, async |jsonEvent| { listEvents.push(jsonEvent); Ok(()) }).await.unwrap();
            assert_eq!(iExitCode, i64::from(!bExpected));
            assert_eq!(listEvents.iter().any(|jsonEvent| jsonEvent["sLine"] == "Missing: /a"), !bExpected);
            assert_eq!(listEvents.last().unwrap()["sType"], if bExpected { "completed" } else { "failed" });
        }
    }

    #[tokio::test]
    async fn fnReportAStalledOutputCheckAsUnverified() {
        for (sStep, sName) in [
            (r#"{"sName":"Bob's α\n", "saPlotFiles":["/a"]}"#, "\"Bob's α\\n\""),
            (r#"{"sName":{"b":100000000000000000000, "a":[1.0, null]}, "saPlotFiles":["/a"]}"#,
                "{'b': 100000000000000000000, 'a': [1.0, None]}"),
            (r#"{"sName":"\ud800", "saPlotFiles":["/a"]}"#, "'\\ud800'"),
            (r#"{"saPlotFiles":["/a"]}"#, "'?'"),
        ] {
            let dictStep = fdictReadRequest(sStep);
            let mut listEvents = Vec::new();
            let bPresent = fbCheckStepOutputs(&dictStep, &json!({}), "", std::time::Duration::ZERO,
                &mut async |_: &[String]| std::future::pending().await,
                &mut async |jsonEvent| { listEvents.push(jsonEvent); Ok(()) }).await.unwrap();
            assert!(!bPresent);
            assert_eq!(listEvents, [json!({"sType":"verifyTimeout", "sLine":format!("Verification timed out checking \
                outputs for step {sName} after 0s — reporting it unverified rather than hanging.")})]);
        }
        let errorDelivery = fbCheckStepOutputs(&fdictReadRequest(r#"{"saPlotFiles":["/a"]}"#), &json!({}), "",
            std::time::Duration::ZERO, &mut async |_: &[String]| std::future::pending().await,
            &mut async |_| Err(std::io::Error::other("closed"))).await.unwrap_err();
        assert_eq!(errorDelivery.to_string(), "closed");
        assert_eq!(RECORD_OUTPUT_CHECK_LIMIT.as_secs(), 30);
    }

    #[tokio::test]
    async fn fnStopTheOutputCheckWhenADeliveryFailsOrTheInputIsMalformed() {
        let jsonWorkflow = json!({"listSteps":[{"saPlotFiles":["/a"]}]});
        for sRefused in ["started", "output", "stepFail", "failed"] {
            let errorDelivery = fiReportDeclaredOutputs(&fdictReadRequest(&jsonWorkflow.to_string()), &json!({}), "", async |_: &[String]| Ok(vec![false]),
                async |jsonEvent: Value| if jsonEvent["sType"] == sRefused { Err(std::io::Error::other(sRefused)) }
                    else { Ok(()) }).await.unwrap_err();
            assert_eq!(errorDelivery.to_string(), sRefused);
        }
        for jsonMalformed in [json!({}), json!({"listSteps":[{"saPlotFiles":"text"}]}),
            json!({"listSteps":[{"sDirectory":3, "saPlotFiles":["a"]}]}), json!({"listSteps":[3]}),
            json!({"listSteps":[null]}), json!({"listSteps":[[]]})] {
            let errorInput = fiReportDeclaredOutputs(&fdictReadRequest(&jsonMalformed.to_string()), &json!({}), "", async |_: &[String]| panic!("unexpected read"),
                async |_| Ok(())).await.unwrap_err();
            assert_eq!(errorInput.kind(), std::io::ErrorKind::InvalidInput);
        }
    }
}
