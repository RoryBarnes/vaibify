//! The remotes that the user confirmed, and what an action with the user's login may touch.
//!
//! A coding agent can edit `project.json`, so an action that uses a login never takes its target
//! from there. The confirmed targets stand in a record outside the project, one entry for each
//! workflow and place. This file holds the rules for that record; it opens no file. The user
//! reads its sentences, so they are Python's.
#![forbid(unsafe_code)]

use serde_json::{json, Map, Value};

use crate::pythonValues::{fsReadLooseText, fsRepresentPythonNames, fsRepresentPythonText, fsRepresentPythonValue};

const I_SCHEMA_VERSION: i64 = 2;
const LIST_SERVICES: [&str; 2] = ["overleaf", "zenodo"];
const LIST_KINDS: [&str; 2] = ["project", "environment"];
const LIST_INSTANCES: [&str; 2] = ["sandbox", "zenodo"];
const LIST_RECORD_FIELDS: [&str; 2] = ["sConceptDoi", "sDepositionId"];

/// Where a login may be used: an Overleaf project, or one kind of record on one Zenodo service.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum BindingPlace { Overleaf, ProjectRecord(&'static str), EnvironmentArchive(&'static str) }

fn fsRefuseInstance(sInstance: &str) -> String {
    format!("a zenodo binding names the instance (sandbox or zenodo) the token is spent on, not {}", fsRepresentPythonText(sInstance))
}

fn flistNameFields(sKind: &str) -> &'static [&'static str] {
    match sKind { "project" => &["sInstance", "sConceptDoi", "sDepositionId"], "environment" => &["sInstance"], _ => &["sProjectId"] }
}

impl BindingPlace {
    /// Read a place from its three names, and refuse one that vaibify does not know.
    pub(crate) fn frecordRead(sService: &str, sKind: &str, sInstance: &str) -> Result<BindingPlace, String> {
        if sService == "overleaf" { return Ok(BindingPlace::Overleaf); }
        if sService != "zenodo" {
            return Err(format!("{} is not a bindable service; the services are {}", fsRepresentPythonText(sService), fsRepresentPythonNames(&LIST_SERVICES)));
        }
        if !LIST_KINDS.contains(&sKind) {
            return Err(format!("{} is not a Zenodo record kind; the kinds are {}", fsRepresentPythonText(sKind), fsRepresentPythonNames(&LIST_KINDS)));
        }
        let sKnown = LIST_INSTANCES.into_iter().find(|sOne| *sOne == sInstance).ok_or_else(|| fsRefuseInstance(sInstance))?;
        Ok(if sKind == "project" { BindingPlace::ProjectRecord(sKnown) } else { BindingPlace::EnvironmentArchive(sKnown) })
    }

    /// Name the service, the kind of record and the instance, as the record on disk does.
    fn ftName(self) -> (&'static str, &'static str, &'static str) {
        match self {
            BindingPlace::Overleaf => ("overleaf", "", ""),
            BindingPlace::ProjectRecord(sInstance) => ("zenodo", "project", sInstance),
            BindingPlace::EnvironmentArchive(sInstance) => ("zenodo", "environment", sInstance),
        }
    }

    /// The names below which the entry of this place stands in the services of a workflow.
    fn flistNamePath(self) -> Vec<&'static str> {
        let (sService, sKind, sInstance) = self.ftName();
        if sKind.is_empty() { vec![sService] } else { vec![sService, "dictRecordKinds", sKind, "dictInstances", sInstance] }
    }
}

/// Why an action may not use the login: nobody confirmed the place, or the project now names
/// another target than the one that was confirmed.
#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) struct BindingRefusal {
    pub(crate) sMessage: String,
    pub(crate) recordPlace: BindingPlace,
    pub(crate) optionaltValues: Option<(String, String)>,
}

/// Name the record of a project: the way of the workflow's file and its name. A workflow that is
/// moved or renamed has to be confirmed again.
pub(crate) fn fsNameWorkflow(sRelativePath: &str, sName: &str) -> String { format!("{sRelativePath}::{sName}") }

pub(crate) fn fjsonCreateEmptyRecord(sProjectUuid: &str) -> Value {
    json!({"iSchemaVersion": I_SCHEMA_VERSION, "sProjectUuid": sProjectUuid, "dictWorkflows": {}})
}

/// Say why a record cannot be used, or nothing. A damaged record is never read as an empty one:
/// the user moves it aside and confirms again.
pub(crate) fn foptionalsFindProblem(jsonRecord: &Value, sProjectUuid: &str) -> Option<String> {
    if !jsonRecord.is_object() { return Some("it is not a JSON object".into()); }
    if jsonRecord["iSchemaVersion"].as_f64() != Some(I_SCHEMA_VERSION as f64) {
        return Some(format!("its iSchemaVersion is {}, not {I_SCHEMA_VERSION}", fsRepresentPythonValue(&jsonRecord["iSchemaVersion"])));
    }
    if jsonRecord["sProjectUuid"] != sProjectUuid { return Some("it names another project".into()); }
    let Some(dictWorkflows) = jsonRecord["dictWorkflows"].as_object() else { return Some("it has no dictWorkflows object".into()) };
    dictWorkflows.iter().find_map(|(sKey, jsonWorkflow)| {
        foptionalsFindWorkflowProblem(jsonWorkflow).map(|sProblem| format!("workflow {} {sProblem}", fsRepresentPythonText(sKey)))
    })
}

fn foptionalsFindWorkflowProblem(jsonWorkflow: &Value) -> Option<String> {
    if !jsonWorkflow["sWorkflowName"].is_string() { return Some("has no sWorkflowName".into()); }
    let Some(dictServices) = jsonWorkflow["dictServices"].as_object() else { return Some("has no dictServices object".into()) };
    let saUnknown: Vec<&str> = dictServices.keys().map(String::as_str).filter(|sName| !LIST_SERVICES.contains(sName)).collect();
    if !saUnknown.is_empty() { return Some(format!("names unknown service(s) {}", fsRepresentPythonNames(&saUnknown))); }
    let optionalsProblem = dictServices.get("overleaf").and_then(|jsonEntry| foptionalsFindEntryProblem(jsonEntry, "", ""));
    if let Some(sProblem) = optionalsProblem { return Some(format!("has an overleaf entry that {sProblem}")); }
    let jsonZenodo = dictServices.get("zenodo")?;
    let Some(dictKinds) = jsonZenodo["dictRecordKinds"].as_object() else { return Some("has a zenodo entry without dictRecordKinds".into()) };
    for (sKind, jsonKind) in dictKinds {
        if !LIST_KINDS.contains(&sKind.as_str()) { return Some(format!("names an unknown zenodo record kind {}", fsRepresentPythonText(sKind))); }
        let Some(dictInstances) = jsonKind["dictInstances"].as_object() else { return Some(format!("has a zenodo {sKind} kind without dictInstances")) };
        for (sInstance, jsonEntry) in dictInstances {
            if let Some(sProblem) = foptionalsFindEntryProblem(jsonEntry, sKind, sInstance) {
                return Some(format!("has a zenodo {sKind} entry {} that {sProblem}", fsRepresentPythonText(sInstance)));
            }
        }
    }
    None
}

fn foptionalsFindEntryProblem(jsonEntry: &Value, sKind: &str, sInstance: &str) -> Option<String> {
    if !jsonEntry.is_object() { return Some("is not an object".into()); }
    let saFields = flistNameFields(sKind);
    let bWhole = jsonEntry["dictTarget"].as_object().is_some_and(|dictTarget| {
        dictTarget.len() == saFields.len() && saFields.iter().all(|sField| dictTarget.get(*sField).is_some_and(Value::is_string))
    });
    if !bWhole { return Some(format!("has a dictTarget other than the text fields {}", fsRepresentPythonNames(saFields))); }
    if !sKind.is_empty() && (!LIST_INSTANCES.contains(&sInstance) || jsonEntry["dictTarget"]["sInstance"] != sInstance) {
        return Some("names an instance other than its own key".into());
    }
    let bSigned = jsonEntry["sConfirmedBy"].is_string() && jsonEntry["sConfirmedAt"].is_string() && jsonEntry["dictEvidence"].is_object();
    if bSigned { None } else { Some("lacks sConfirmedBy, sConfirmedAt or dictEvidence".into()) }
}

/// Find the confirmed entry of a place in a record that `foptionalsFindProblem` found whole.
pub(crate) fn foptionaljsonFindEntry<'a>(jsonRecord: &'a Value, sWorkflowKey: &str, recordPlace: BindingPlace) -> Option<&'a Value> {
    recordPlace.flistNamePath().into_iter()
        .try_fold(jsonRecord["dictWorkflows"].get(sWorkflowKey)?.get("dictServices")?, |jsonInner, sName| jsonInner.get(sName))
}

/// Give the target exactly its fields, as texts, and check that it names something.
fn fjsonNormalizeTarget(recordPlace: BindingPlace, jsonTarget: &Value) -> Result<Value, String> {
    let (sService, sKind, sInstance) = recordPlace.ftName();
    let saFields = flistNameFields(sKind);
    let dictNothing = Map::new();
    let dictGiven = if jsonTarget.is_null() { &dictNothing } else { jsonTarget.as_object().ok_or("the target to confirm is not an object")? };
    let saUnknown: Vec<&str> = dictGiven.keys().map(String::as_str).filter(|sName| !saFields.contains(sName)).collect();
    if !saUnknown.is_empty() {
        return Err(format!("a {sService} {sKind} target has no field(s) {}; the fields are {}", fsRepresentPythonNames(&saUnknown), fsRepresentPythonNames(saFields)));
    }
    let dictTarget: Map<String, Value> = saFields.iter()
        .map(|sField| ((*sField).to_owned(), json!(dictGiven.get(*sField).map(fsReadLooseText).unwrap_or_default()))).collect();
    if sKind.is_empty() && dictTarget["sProjectId"] == "" { return Err(format!("a {sService} binding needs a target to confirm")); }
    if !sKind.is_empty() && dictTarget["sInstance"] != sInstance { return Err(fsRefuseInstance(dictTarget["sInstance"].as_str().unwrap_or_default())); }
    Ok(Value::Object(dictTarget))
}

/// Record that the user confirmed one place. `sMovedFrom` names the workflow before it was
/// moved: its entry for the same place goes away, so that one answer never covers two workflows.
pub(crate) fn fnConfirm(
    jsonRecord: &mut Value, (sWorkflowKey, sWorkflowName, sMovedFrom): (&str, &str, &str), recordPlace: BindingPlace,
    jsonTarget: &Value, (sConfirmedBy, sConfirmedAt, jsonEvidence): (&str, &str, &Value),
) -> Result<(), String> {
    let jsonEntry = json!({
        "dictTarget": fjsonNormalizeTarget(recordPlace, jsonTarget)?, "sConfirmedBy": sConfirmedBy, "sConfirmedAt": sConfirmedAt,
        "dictEvidence": if jsonEvidence.is_object() { jsonEvidence.clone() } else { json!({}) },
    });
    let jsonWorkflow = &mut jsonRecord["dictWorkflows"][sWorkflowKey];
    jsonWorkflow["sWorkflowName"] = json!(sWorkflowName);
    let mut jsonInner = &mut jsonWorkflow["dictServices"];
    for sName in recordPlace.flistNamePath() { jsonInner = &mut jsonInner[sName]; }
    *jsonInner = jsonEntry;
    if !sMovedFrom.is_empty() && sMovedFrom != sWorkflowKey { fnDropEntry(jsonRecord, sMovedFrom, recordPlace); }
    Ok(())
}

/// Remove one entry. A kind of record without an instance goes too, then a service without a
/// kind, and then a workflow without a service, whatever else stands beside them: a part that is
/// left over would make the whole record unreadable.
fn fnDropEntry(jsonRecord: &mut Value, sWorkflowKey: &str, recordPlace: BindingPlace) {
    let Some(dictWorkflows) = jsonRecord["dictWorkflows"].as_object_mut() else { return };
    let optionaldictServices = dictWorkflows.get_mut(sWorkflowKey).and_then(|jsonOne| jsonOne.get_mut("dictServices")).and_then(Value::as_object_mut);
    let Some(dictServices) = optionaldictServices else { return };
    let (sService, sKind, sInstance) = recordPlace.ftName();
    let optionaldictKinds = dictServices.get_mut(sService).and_then(|jsonOne| jsonOne.get_mut("dictRecordKinds")).and_then(Value::as_object_mut);
    let bKindLeft = !sKind.is_empty() && optionaldictKinds.is_some_and(|dictKinds| {
        let optionaldictInstances = dictKinds.get_mut(sKind).and_then(|jsonOne| jsonOne.get_mut("dictInstances")).and_then(Value::as_object_mut);
        if let Some(dictInstances) = optionaldictInstances { dictInstances.remove(sInstance); }
        dictKinds.retain(|_, jsonKind| jsonKind.get("dictInstances").and_then(Value::as_object).is_some_and(|dictInstances| !dictInstances.is_empty()));
        !dictKinds.is_empty()
    });
    if !bKindLeft { dictServices.remove(sService); }
    if dictServices.is_empty() { dictWorkflows.remove(sWorkflowKey); }
}

/// Let a confirmed project record follow a deposit that vaibify made. This never creates an
/// entry and never changes its service: only the user does that.
pub(crate) fn fnFollowDeposit(
    jsonRecord: &mut Value, sWorkflowKey: &str, recordPlace: BindingPlace, dictUpdate: &Map<String, Value>, sUpdatedAt: &str,
) -> Result<(), String> {
    let BindingPlace::ProjectRecord(sInstance) = recordPlace else { return Err("only a project record follows a deposit".into()) };
    let saUnknown: Vec<&str> = dictUpdate.keys().map(String::as_str).filter(|sName| !LIST_RECORD_FIELDS.contains(sName)).collect();
    if !saUnknown.is_empty() {
        return Err(format!("a deposit moves only {}, not {}", fsRepresentPythonNames(&LIST_RECORD_FIELDS), fsRepresentPythonNames(&saUnknown)));
    }
    if foptionaljsonFindEntry(jsonRecord, sWorkflowKey, recordPlace).is_none() {
        return Err(format!("no confirmed zenodo project-record entry for {} to update for this workflow", fsRepresentPythonText(sInstance)));
    }
    let mut jsonEntry = &mut jsonRecord["dictWorkflows"][sWorkflowKey]["dictServices"];
    for sName in recordPlace.flistNamePath() { jsonEntry = &mut jsonEntry[sName]; }
    for (sField, jsonValue) in dictUpdate {
        let sValue = fsReadLooseText(jsonValue);
        if !sValue.is_empty() { jsonEntry["dictTarget"][sField.as_str()] = json!(sValue); }
    }
    jsonEntry["sUpdatedAt"] = json!(sUpdatedAt);
    Ok(())
}

/// What an action wants to do with a project record.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum RecordUse { ExistingRecord, NewRecord, ServiceOnly }

/// Give the confirmed target of an action, or say why the login may not be used. `jsonProject`
/// is the target that `project.json` names now; it is only compared, never used.
pub(crate) fn fjsonRequireTarget(
    jsonRecord: &Value, sWorkflowKey: &str, recordPlace: BindingPlace, jsonProject: &Value, recordUse: RecordUse,
) -> Result<Value, BindingRefusal> {
    let recordRefuse = |sMessage: String, optionaltValues: Option<(String, String)>| BindingRefusal { sMessage, recordPlace, optionaltValues };
    let (sService, _, sInstance) = recordPlace.ftName();
    let sShownInstance = fsRepresentPythonText(sInstance);
    let Some(jsonEntry) = foptionaljsonFindEntry(jsonRecord, sWorkflowKey, recordPlace) else {
        return Err(recordRefuse(match recordPlace {
            BindingPlace::Overleaf => "this workflow has no confirmed overleaf binding".into(),
            BindingPlace::ProjectRecord(_) => format!("this workflow has no confirmed zenodo project-record entry for {sShownInstance}"),
            BindingPlace::EnvironmentArchive(_) => format!("this workflow has no confirmed zenodo environment-archive authorization for {sShownInstance}"),
        }, None));
    };
    let jsonTarget = &jsonEntry["dictTarget"];
    let sConcept = jsonTarget["sConceptDoi"].as_str().unwrap_or_default();
    if recordUse == RecordUse::NewRecord && !sConcept.is_empty() {
        return Err(recordRefuse(format!("a promotion mints a new record on {sShownInstance}, but the researcher confirmed this workflow's project \
            deposits there use the record {}", fsRepresentPythonText(sConcept)), Some((String::new(), sConcept.to_owned()))));
    }
    let saCompared: &[&str] = match recordPlace {
        BindingPlace::Overleaf => &["sProjectId"],
        BindingPlace::ProjectRecord(_) if recordUse != RecordUse::ServiceOnly && jsonProject["sInstance"] == sInstance => &LIST_RECORD_FIELDS,
        _ => &[],
    };
    for sField in saCompared {
        let sConfirmed = jsonTarget[*sField].as_str().unwrap_or_default();
        let sNamed = fsReadLooseText(&jsonProject[*sField]);
        if !sNamed.is_empty() && sNamed != sConfirmed {
            return Err(recordRefuse(format!("project.json names {sService} {sField} {}, but the researcher confirmed {}",
                fsRepresentPythonText(&sNamed), fsRepresentPythonText(sConfirmed)), Some((sNamed, sConfirmed.to_owned()))));
        }
    }
    Ok(jsonTarget.clone())
}

#[cfg(test)]
mod tests {
    use super::*;

    const S_WORKFLOW: &str = "project.json::main";
    const SANDBOX: BindingPlace = BindingPlace::ProjectRecord("sandbox");
    const PUBLIC: BindingPlace = BindingPlace::ProjectRecord("zenodo");

    fn fnConfirmForTest(jsonRecord: &mut Value, sWorkflow: &str, sMovedFrom: &str, recordPlace: BindingPlace, jsonTarget: Value) {
        fnConfirm(jsonRecord, (sWorkflow, "main", sMovedFrom), recordPlace, &jsonTarget, ("user", "2026-01-01T00:00:00+00:00", &json!({}))).unwrap();
        assert_eq!(foptionalsFindProblem(jsonRecord, "u1"), None);
    }

    fn fjsonCreateConfirmed() -> Value {
        let mut jsonRecord = fjsonCreateEmptyRecord("u1");
        fnConfirmForTest(&mut jsonRecord, S_WORKFLOW, "", BindingPlace::Overleaf, json!({"sProjectId": "mine"}));
        fnConfirmForTest(&mut jsonRecord, S_WORKFLOW, "", SANDBOX, json!({"sInstance": "sandbox", "sConceptDoi": "10.5072/zenodo.1"}));
        jsonRecord
    }

    #[test]
    fn fnUseALoginOnlyWhereTheUserConfirmedIt() {
        let jsonRecord = fjsonCreateConfirmed();
        let fbAllows = |sWorkflow: &str, recordPlace: BindingPlace| fjsonRequireTarget(&jsonRecord, sWorkflow, recordPlace, &json!({}), RecordUse::ExistingRecord).is_ok();
        assert!(fbAllows(S_WORKFLOW, BindingPlace::Overleaf) && fbAllows(S_WORKFLOW, SANDBOX));
        assert!(!fbAllows(S_WORKFLOW, PUBLIC));
        assert!(!fbAllows(S_WORKFLOW, BindingPlace::EnvironmentArchive("sandbox")));
        assert!(!fbAllows("moved.json::main", BindingPlace::Overleaf));
    }

    #[test]
    fn fnRefuseATargetThatTheProjectChanged() {
        let jsonRecord = fjsonCreateConfirmed();
        let fRequire = |recordPlace: BindingPlace, jsonProject: Value, recordUse: RecordUse| fjsonRequireTarget(&jsonRecord, S_WORKFLOW, recordPlace, &jsonProject, recordUse);
        let recordRefusal = fRequire(BindingPlace::Overleaf, json!({"sProjectId": "other"}), RecordUse::ExistingRecord).unwrap_err();
        assert_eq!(recordRefusal.optionaltValues, Some(("other".into(), "mine".into())));
        assert_eq!(fRequire(BindingPlace::Overleaf, json!({}), RecordUse::ExistingRecord).unwrap()["sProjectId"], "mine");
        let jsonOther = json!({"sInstance": "sandbox", "sConceptDoi": "10.5072/zenodo.2"});
        assert!(fRequire(SANDBOX, jsonOther.clone(), RecordUse::ExistingRecord).is_err());
        assert!(fRequire(SANDBOX, jsonOther, RecordUse::ServiceOnly).is_ok());
        assert!(fRequire(SANDBOX, json!({"sInstance": "zenodo", "sConceptDoi": "10.5281/zenodo.2"}), RecordUse::ExistingRecord).is_ok());
        assert!(fRequire(SANDBOX, json!({}), RecordUse::NewRecord).unwrap_err().sMessage.contains("mints a new record"));
    }

    #[test]
    fn fnLeaveNoHalfRecordAfterAMove() {
        let mut jsonRecord = fjsonCreateConfirmed();
        let jsonKinds = &mut jsonRecord["dictWorkflows"][S_WORKFLOW]["dictServices"]["zenodo"]["dictRecordKinds"];
        jsonKinds["environment"] = json!({"dictInstances": {}});
        jsonKinds["project"]["sNote"] = json!("left by another version");
        fnConfirmForTest(&mut jsonRecord, S_WORKFLOW, S_WORKFLOW, BindingPlace::Overleaf, json!({"sProjectId": "mine"}));
        assert!(foptionaljsonFindEntry(&jsonRecord, S_WORKFLOW, BindingPlace::Overleaf).is_some());
        jsonRecord["dictWorkflows"][S_WORKFLOW]["dictServices"]["overleaf"]["dictRecordKinds"] = json!({"project": {"dictInstances": {"sandbox": {}}}});
        fnConfirmForTest(&mut jsonRecord, "other.json::main", S_WORKFLOW, BindingPlace::Overleaf, json!({"sProjectId": "mine"}));
        assert!(foptionaljsonFindEntry(&jsonRecord, S_WORKFLOW, BindingPlace::Overleaf).is_none());
        fnConfirmForTest(&mut jsonRecord, "new.json::main", S_WORKFLOW, SANDBOX, json!({"sInstance": "sandbox"}));
        assert!(jsonRecord["dictWorkflows"][S_WORKFLOW]["dictServices"].get("zenodo").is_none());
    }

    #[test]
    fn fnMoveAConfirmationWithoutLeavingASecondOne() {
        let mut jsonRecord = fjsonCreateConfirmed();
        fnConfirmForTest(&mut jsonRecord, "new.json::main", S_WORKFLOW, SANDBOX, json!({"sInstance": "sandbox"}));
        assert!(foptionaljsonFindEntry(&jsonRecord, S_WORKFLOW, SANDBOX).is_none());
        assert_eq!(jsonRecord["dictWorkflows"][S_WORKFLOW]["dictServices"].as_object().unwrap().len(), 1);
        fnConfirmForTest(&mut jsonRecord, "new.json::main", S_WORKFLOW, BindingPlace::Overleaf, json!({"sProjectId": "mine"}));
        assert!(jsonRecord["dictWorkflows"].get(S_WORKFLOW).is_none());
    }

    #[test]
    fn fnFollowOnlyTheDepositOfAConfirmedRecord() {
        let mut jsonRecord = fjsonCreateConfirmed();
        let dictUpdate = json!({"sDepositionId": "7", "sConceptDoi": ""}).as_object().unwrap().clone();
        fnFollowDeposit(&mut jsonRecord, S_WORKFLOW, SANDBOX, &dictUpdate, "later").unwrap();
        let jsonEntry = foptionaljsonFindEntry(&jsonRecord, S_WORKFLOW, SANDBOX).unwrap();
        assert_eq!((&jsonEntry["dictTarget"]["sDepositionId"], &jsonEntry["dictTarget"]["sConceptDoi"]), (&json!("7"), &json!("10.5072/zenodo.1")));
        let jsonBefore = jsonRecord.clone();
        assert!(fnFollowDeposit(&mut jsonRecord, S_WORKFLOW, PUBLIC, &dictUpdate, "later").is_err());
        let dictWrong = json!({"sInstance": "zenodo"}).as_object().unwrap().clone();
        assert!(fnFollowDeposit(&mut jsonRecord, S_WORKFLOW, SANDBOX, &dictWrong, "later").is_err());
        assert_eq!(jsonRecord, jsonBefore);
    }

    #[test]
    fn fnNeverReadADamagedRecordAsAnEmptyOne() {
        let jsonWhole = fjsonCreateConfirmed();
        assert_eq!(foptionalsFindProblem(&jsonWhole, "u1"), None);
        assert!(foptionalsFindProblem(&jsonWhole, "u2").unwrap().contains("another project"));
        let sServices = format!("/dictWorkflows/{}/dictServices", S_WORKFLOW.replace('/', "~1"));
        let fsDamage = |sPointer: &str, jsonValue: Value| {
            let mut jsonDamaged = jsonWhole.clone();
            *jsonDamaged.pointer_mut(sPointer).unwrap() = jsonValue;
            foptionalsFindProblem(&jsonDamaged, "u1").unwrap()
        };
        assert!(fsDamage("/iSchemaVersion", json!(1)).contains("its iSchemaVersion is 1, not 2"));
        assert!(fsDamage(&format!("{sServices}/overleaf/dictTarget"), json!({"sProjectId": 5})).contains("dictTarget other than the text fields"));
        assert!(fsDamage(&format!("{sServices}/overleaf/sConfirmedBy"), json!(null)).contains("lacks sConfirmedBy"));
        assert!(fsDamage(&format!("{sServices}/zenodo/dictRecordKinds"), json!({"other": {}})).contains("unknown zenodo record kind"));
        assert!(fsDamage(&format!("{sServices}/zenodo/dictRecordKinds/project/dictInstances/sandbox/dictTarget/sInstance"), json!("zenodo")).contains("an instance other than"));
    }
}
