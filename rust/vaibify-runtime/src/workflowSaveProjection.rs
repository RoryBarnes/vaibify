//! Three decoded SAVE values; no saving, admission, clock or serialization authority.
#![forbid(unsafe_code)]

use serde_json::{json, Map, Value};

const SA_TRANSIENT_TOP_FIELDS: [&str; 6] = [
    "dictStateLoadNotice", "_sSourceFingerprint", "_sLoadedFromPath",
    "_dictHostGithubBinding", "listUnresolvedRemoteDataMarkers", "sProjectRepoPath",
];
const SA_TRANSIENT_STEP_FIELDS: [&str; 6] = [
    "saSourceCodeDeps", "saStepScripts", "saTestStandards", "dictDependencyScan",
    "sLabel", "dictStaleResultFields",
];
const SA_STEP_STATE_FIELDS: [&str; 4] = [
    "dictVerification", "dictRunStats", "dictLevelHighWater", "dictDefinitionProducers",
];
const SA_TOP_STATE_FIELDS: [&str; 4] = [
    "bArchiveTrackingMigrated", "iProofLevel", "dictWorkflowLevelHighWater", "bWarnedHundredSteps",
];
/// The top-level workflow fields that a push or a publish writes.
pub const SA_TOP_BOOKKEEPING_FIELDS: [&str; 6] = [
    "dictSyncStatus", "listPendingPromotions", "sZenodoDepositionId",
    "sZenodoLatestDoi", "sZenodoConceptDoi", "sZenodoLatestUrl",
];

fn fdictTakeFields(dictSource: &mut Map<String, Value>, saFields: &[&str]) -> Map<String, Value> {
    let mut dictTaken = Map::new();
    for sField in saFields {
        if let Some(jsonValue) = dictSource.remove(*sField) {
            let _ = dictTaken.insert((*sField).into(), jsonValue);
        }
    }
    dictTaken
}

fn fbIsTruthyStateKey(jsonValue: &Value) -> bool {
    match jsonValue {
        Value::Null => false,
        Value::Bool(bValue) => *bValue,
        Value::Number(_) => jsonValue.as_f64().is_some_and(|dValue| dValue != 0.0),
        Value::String(sValue) => !sValue.is_empty(),
        Value::Array(listValues) => !listValues.is_empty(),
        Value::Object(dictValues) => !dictValues.is_empty(),
    }
}

fn fdictExtractProducedRemoteFields(dictDefinition: &mut Map<String, Value>) -> Map<String, Value> {
    let Some(dictRemotes) = dictDefinition.get_mut("dictRemotes").and_then(Value::as_object_mut) else {
        return Map::new();
    };
    let mut dictProduced = Map::new();
    for (sService, saFields) in [
        ("github", &["sCommittedSha"][..]),
        ("overleaf", &["sLastPushCommit"][..]),
        ("zenodo", &["sRecordId", "sDoi", "sService", "dictSuperseded", "dictReceipt"][..]),
    ] {
        let Some(dictEntry) = dictRemotes.get_mut(sService).and_then(Value::as_object_mut) else {
            continue;
        };
        let dictTaken = fdictTakeFields(dictEntry, saFields);
        let bEmpty = dictEntry.is_empty();
        if !dictTaken.is_empty() {
            let _ = dictProduced.insert(sService.into(), Value::Object(dictTaken));
        }
        if bEmpty { let _ = dictRemotes.remove(sService); }
    }
    if dictRemotes.is_empty() { let _ = dictDefinition.remove("dictRemotes"); }
    dictProduced
}

/// Return definition, state and bookkeeping values for normalized decoded input.
/// A chosen truthy identity is required to be a string only when state consumes it.
/// Duplicate raw keys replace whole extracted records; this grants no admission.
pub fn ftProjectWorkflowSaveValues(jsonWorkflow: &Value, sTimestamp: &str)
    -> Result<(Value, Value, Value), String> {
    let dictWorkflow = jsonWorkflow.as_object().ok_or("workflow must be an object")?;
    let listSteps = match dictWorkflow.get("listSteps") {
        Some(jsonSteps) => jsonSteps.as_array().ok_or("listSteps must be an array")?.as_slice(),
        None => &[],
    };
    if listSteps.iter().any(|jsonStep| !jsonStep.is_object()) {
        return Err("listSteps entries must be objects".into());
    }
    let mut dictDefinition = dictWorkflow.clone();
    let _ = fdictTakeFields(&mut dictDefinition, &SA_TRANSIENT_TOP_FIELDS);
    let mut listDefinitionSteps = Vec::with_capacity(listSteps.len());
    let mut dictStepState = Map::new();
    for jsonStep in listSteps {
        let mut dictStep = jsonStep.as_object().expect("prevalidated step object").clone();
        let _ = fdictTakeFields(&mut dictStep, &SA_TRANSIENT_STEP_FIELDS);
        let dictExtracted = fdictTakeFields(&mut dictStep, &SA_STEP_STATE_FIELDS);
        if !dictExtracted.is_empty() {
            let jsonKey = jsonStep.get("sStepId").filter(|jsonValue| fbIsTruthyStateKey(jsonValue))
                .or_else(|| jsonStep.get("sDirectory"));
            if let Some(jsonKey) = jsonKey.filter(|jsonValue| fbIsTruthyStateKey(jsonValue)) {
                let sKey = jsonKey.as_str().ok_or("selected step state key must be a string")?;
                let _ = dictStepState.insert(sKey.into(), Value::Object(dictExtracted));
            }
        }
        listDefinitionSteps.push(Value::Object(dictStep));
    }
    let _ = dictDefinition.insert("listSteps".into(), Value::Array(listDefinitionSteps));
    let mut dictState = fdictTakeFields(&mut dictDefinition, &SA_TOP_STATE_FIELDS);
    let _ = dictState.insert("iStateSchemaVersion".into(), json!(3));
    let _ = dictState.insert("sLastUpdated".into(), Value::String(sTimestamp.into()));
    let _ = dictState.insert("dictStepState".into(), Value::Object(dictStepState));
    let _ = dictState.entry("bWarnedHundredSteps").or_insert(Value::Bool(false));
    let mut dictBookkeeping = fdictTakeFields(&mut dictDefinition, &SA_TOP_BOOKKEEPING_FIELDS);
    let dictProduced = fdictExtractProducedRemoteFields(&mut dictDefinition);
    if !dictProduced.is_empty() {
        let _ = dictBookkeeping.insert("dictRemoteBookkeeping".into(), Value::Object(dictProduced));
    }
    Ok((Value::Object(dictDefinition), Value::Object(dictState), Value::Object(dictBookkeeping)))
}
