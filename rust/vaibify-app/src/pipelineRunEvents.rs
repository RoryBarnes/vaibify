//! Messages for the authorized pipeline caller. These observations do not grant admission.
#![forbid(unsafe_code)]

use crate::browserBootstrap::{BrowserBootstrapEngine, BrowserConnectionError, QuitAdmissionGateError};
use vaibify_domain::operationJournal::{DecodedJournalObject, DecodedJournalValue, PythonString};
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
        let recordPolicy = JournalIntegerDigitPolicy::frecordCreate(0).unwrap();
        let baEvent = fbaEncodeJournalJsonValue(&DecodedJournalValue::Object(dictEvent), recordPolicy).unwrap();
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
}
