//! The contents of `.vaibify/state.json`: what runs and people found out about the projects of one
//! repository on this machine. Every project has its own section, named by its file. Older
//! documents had one state for the whole repository, which belongs to nobody that one can prove
//! once there are several projects; it is set aside and never given to one of them.
//! Nothing here reads or writes a file, and the caller holds the lock of the document.
#![forbid(unsafe_code)]

use std::collections::{BTreeMap, BTreeSet};

use serde_json::{json, Map, Value};

use vaibify_runtime::journalBridge::fsComputeJournalBytesSha256;
use vaibify_runtime::workflowSaveProjection::ftProjectWorkflowSaveValues;

use crate::pythonValues::{fsReadLooseText, fsWriteCanonicalJson};

const I_CURRENT_VERSION: i64 = 3;
const S_SECTIONS: &str = "dictWorkflowState";
const S_SET_ASIDE: &str = "listQuarantinedState";
const S_PULLS: &str = "dictRemoteDataMarkers";
const S_CONSUMED: &str = "dictConsumedUpstreamDigests";
const LIST_STEP_FIELDS: [&str; 4] = ["dictVerification", "dictRunStats", "dictLevelHighWater", "dictDefinitionProducers"];
const LIST_PROJECT_FIELDS: [&str; 4] = ["bArchiveTrackingMigrated", "iProofLevel", "dictWorkflowLevelHighWater", "bWarnedHundredSteps"];

fn fbIsNothing(jsonValue: &Value) -> bool { fsReadLooseText(jsonValue).is_empty() }

/// Name the section of a project: its file relative to the repository. A file elsewhere has none.
pub(crate) fn fsNameSection(sWorkflowPath: &str, sRepository: &str) -> String {
    if sRepository.is_empty() { return String::new(); }
    sWorkflowPath.strip_prefix(&format!("{}/", sRepository.trim_end_matches('/'))).unwrap_or_default().to_owned()
}

pub(crate) fn fjsonMakeEmptySection(sNow: &str) -> Value {
    json!({"iStateSchemaVersion": I_CURRENT_VERSION, "sLastUpdated": sNow, "dictStepState": {}, "bWarnedHundredSteps": false})
}

pub(crate) fn foptionaljsonFindSection<'a>(jsonDocument: &'a Value, sSection: &str) -> Option<&'a Value> {
    if sSection.is_empty() { return None; }
    jsonDocument[S_SECTIONS].get(sSection).filter(|jsonSection| jsonSection.is_object())
}

/// Read a document as an object. A missing one (null) is an empty one; anything else is an error,
/// because writing over it would destroy it.
fn fdictReadDocument(jsonDocument: &Value) -> Result<Map<String, Value>, String> {
    match jsonDocument {
        Value::Null => Ok(Map::new()),
        Value::Object(dictDocument) => Ok(dictDocument.clone()),
        _ => Err("state.json does not hold an object".into()),
    }
}

/// Take the fields that an older document kept for the whole repository.
fn fdictTakeOlderState(dictDocument: &mut Map<String, Value>) -> Map<String, Value> {
    ["dictStepState"].iter().chain(&LIST_PROJECT_FIELDS).filter_map(|sField| dictDocument.remove(*sField).map(|jsonValue| ((*sField).to_owned(), jsonValue))).collect()
}

/// Replace the section of one project and keep those of all others. State that belongs to no
/// project is set aside here too, because the document on disk may be older than the one in memory.
pub(crate) fn fjsonInstallSection(jsonDocument: &Value, sSection: &str, jsonSection: Value, sNow: &str) -> Result<Value, String> {
    let mut dictDocument = fdictReadDocument(jsonDocument)?;
    let dictOlder = fdictTakeOlderState(&mut dictDocument);
    fnStampDocument(&mut dictDocument, sNow);
    if !sSection.is_empty() { dictDocument[S_SECTIONS][sSection] = jsonSection; }
    fnSetAside(&mut dictDocument, dictOlder, sNow);
    Ok(Value::Object(dictDocument))
}

fn fnStampDocument(dictDocument: &mut Map<String, Value>, sNow: &str) {
    let _ = dictDocument.insert("iStateSchemaVersion".into(), json!(I_CURRENT_VERSION));
    let _ = dictDocument.insert("sLastUpdated".into(), json!(sNow));
    if !dictDocument.get(S_SECTIONS).is_some_and(Value::is_object) { let _ = dictDocument.insert(S_SECTIONS.into(), json!({})); }
}

/// Keep state that belongs to nobody, beside whatever was set aside before.
fn fnSetAside(dictDocument: &mut Map<String, Value>, mut dictOlder: Map<String, Value>, sNow: &str) {
    if dictOlder.values().all(fbIsNothing) { return; }
    let _ = dictOlder.insert("sQuarantinedUtc".into(), json!(sNow));
    let mut listRecords = match dictDocument.remove(S_SET_ASIDE) {
        Some(Value::Array(listRecords)) => listRecords,
        Some(jsonRecord) if jsonRecord.is_object() => vec![jsonRecord],
        _ => Vec::new(),
    };
    listRecords.push(Value::Object(dictOlder));
    let _ = dictDocument.insert(S_SET_ASIDE.into(), Value::Array(listRecords));
}

pub(crate) fn fbIsOlderDocument(jsonDocument: &Value) -> bool { jsonDocument.is_object() && jsonDocument.get(S_SECTIONS).is_none() }

/// Bring an older document to the current form. `optionallistSections` names every project of the
/// repository, or nothing when that could not be found out. Only a single project gets the state.
pub(crate) fn fjsonMigrateDocument(jsonDocument: &Value, optionallistSections: Option<&[String]>, sNow: &str) -> Result<Value, String> {
    if !fbIsOlderDocument(jsonDocument) { return Ok(jsonDocument.clone()); }
    let mut dictDocument = fdictReadDocument(jsonDocument)?;
    let dictOlder = fdictTakeOlderState(&mut dictDocument);
    fnStampDocument(&mut dictDocument, sNow);
    match optionallistSections {
        Some([sSection]) if !dictOlder.is_empty() && !sSection.is_empty() => dictDocument[S_SECTIONS][sSection] = Value::Object(dictOlder),
        _ => fnSetAside(&mut dictDocument, dictOlder, sNow),
    }
    Ok(Value::Object(dictDocument))
}

/// Write what a run found out about the steps it ran into the document as it is now. Nothing else
/// of the run is written, because its picture of the project dates from its start: what a person
/// confirmed meanwhile stays. `dictDirectories` finds an entry that an older vaibify named by the
/// folder of its step; a folder that is the identity of any step in the project does not count, so
/// `setStepIds` must name all steps, not only those that ran. `sDefinition` says under which
/// definition the results were made.
pub(crate) fn fjsonMergeRun(jsonDocument: &Value, sSection: &str, dictResults: &Map<String, Value>, dictDirectories: &BTreeMap<String, String>, setStepIds: &BTreeSet<String>, sDefinition: &str, sNow: &str) -> Result<Value, String> {
    if sSection.is_empty() { return Err("cannot attribute run results: the project file is not under its project repo".into()); }
    if sDefinition.is_empty() { return Err("cannot attribute run results: their definition is not known".into()); }
    let _ = fdictReadDocument(jsonDocument)?;
    let mut jsonSection = foptionaljsonFindSection(jsonDocument, sSection).cloned().unwrap_or_else(|| fjsonMakeEmptySection(sNow));
    if jsonSection.get("dictStepState").is_none() { jsonSection["dictStepState"] = json!({}); }
    let dictSteps = jsonSection["dictStepState"].as_object_mut().ok_or("state.json: 'dictStepState' is not an object")?;
    for (sStepId, jsonStats) in dictResults {
        let jsonFound = dictSteps.remove(sStepId).filter(|jsonEntry| !jsonEntry.is_null())
            .or_else(|| dictDirectories.get(sStepId).filter(|sDirectory| !sDirectory.is_empty() && !setStepIds.contains(*sDirectory)).and_then(|sDirectory| dictSteps.remove(sDirectory))).unwrap_or_else(|| json!({}));
        let Value::Object(mut dictEntry) = jsonFound else { return Err(format!("state.json: the entry of step {sStepId:?} is not an object")); };
        fnUpdateEntry(&mut dictEntry, jsonStats, sDefinition)?;
        let _ = dictSteps.insert(sStepId.clone(), Value::Object(dictEntry));
    }
    fjsonInstallSection(jsonDocument, sSection, jsonSection, sNow)
}

/// Update the entry of one step. Only a successful run says which bytes of earlier steps it read.
/// Without that, the last known answer stays, and so does the note that an earlier step changed.
fn fnUpdateEntry(dictEntry: &mut Map<String, Value>, jsonStats: &Value, sDefinition: &str) -> Result<(), String> {
    let mut dictStats = jsonStats.as_object().cloned().ok_or("the results of a step are not an object")?;
    let bConfirmed = dictStats.get(S_CONSUMED).and_then(Value::as_object).is_some_and(|dictFresh| !dictFresh.is_empty() && !dictFresh.values().any(Value::is_null));
    if !dictStats.contains_key(S_CONSUMED) {
        if let Some(jsonEarlier) = dictEntry.get("dictRunStats").and_then(|jsonEarlier| jsonEarlier.get(S_CONSUMED)) { let _ = dictStats.insert(S_CONSUMED.into(), jsonEarlier.clone()); }
    }
    let _ = dictEntry.insert("dictRunStats".into(), Value::Object(dictStats));
    let jsonProducers = dictEntry.entry("dictDefinitionProducers").or_insert_with(|| json!({}));
    let _ = jsonProducers.as_object_mut().ok_or("state.json: 'dictDefinitionProducers' is not an object")?.insert("dictRunStats".into(), json!(sDefinition));
    if let Some(dictVerification) = dictEntry.get_mut("dictVerification").and_then(Value::as_object_mut) {
        for sField in ["bOutputModified", "listModifiedFiles"] { let _ = dictVerification.remove(sField); }
        if bConfirmed { let _ = dictVerification.remove("bUpstreamModified"); }
    }
    Ok(())
}

/// Note that a step is about to fetch data, so that a crash cannot leave fetched files without a
/// trace. The note stands outside the sections, because a save rebuilds the section of its project.
pub(crate) fn fjsonNotePull(jsonDocument: &Value, sSection: &str, sStepId: &str, saPaths: &[String], sNow: &str) -> Result<Value, String> {
    if sSection.is_empty() || sStepId.is_empty() { return Err("the pull marker has no durable home (project repo, workflow key and step id are all required); the step is refused rather than pulling undocumented data".into()); }
    let mut dictDocument = fdictReadDocument(jsonDocument)?;
    let _ = dictDocument.entry("iStateSchemaVersion").or_insert_with(|| json!(I_CURRENT_VERSION));
    let mut saSorted = saPaths.to_vec();
    saSorted.sort();
    let dictProjects = dictDocument.entry(S_PULLS).or_insert_with(|| json!({})).as_object_mut().ok_or("state.json: 'dictRemoteDataMarkers' is not an object")?;
    let dictSteps = dictProjects.entry(sSection).or_insert_with(|| json!({})).as_object_mut().ok_or("state.json: the pull markers of the project are not an object")?;
    let _ = dictSteps.insert(sStepId.into(), json!({"sStepId": sStepId, "listExpectedPaths": saSorted, "sPublishedUtc": sNow}));
    Ok(Value::Object(dictDocument))
}

/// Find the notes of a project about fetches. Notes that cannot be read are an error and never
/// "none", because fetched data without a record would then count as in order.
fn foptionaldictReadPulls<'a>(jsonDocument: &'a Value, sSection: &str) -> Result<Option<&'a Map<String, Value>>, String> {
    let jsonProjects = &jsonDocument[S_PULLS];
    if [jsonDocument, jsonProjects].iter().any(|jsonPart| !jsonPart.is_object() && !jsonPart.is_null()) { return Err("state.json: 'dictRemoteDataMarkers' cannot be read".into()); }
    match &jsonProjects[sSection] {
        Value::Null => Ok(None),
        Value::Object(dictSteps) => Ok(Some(dictSteps)),
        _ => Err("state.json: the pull markers of the project are not an object".into()),
    }
}

pub(crate) fn foptionaljsonFindPull<'a>(jsonDocument: &'a Value, sSection: &str, sStepId: &str) -> Result<Option<&'a Value>, String> {
    Ok(foptionaldictReadPulls(jsonDocument, sSection)?.and_then(|dictSteps| dictSteps.get(sStepId)).filter(|jsonPull| jsonPull.is_object()))
}

/// Remove the note of a finished fetch. Nothing is returned when there is none, and then nothing
/// has to be written. Only a caller that examined every declared file may do this.
pub(crate) fn foptionaljsonClearPull(jsonDocument: &Value, sSection: &str, sStepId: &str) -> Result<Option<Value>, String> {
    if foptionaljsonFindPull(jsonDocument, sSection, sStepId)?.is_none() { return Ok(None); }
    let mut jsonAfter = jsonDocument.clone();
    let dictProjects = jsonAfter[S_PULLS].as_object_mut().expect("the notes were just read");
    let dictSteps = dictProjects[sSection].as_object_mut().expect("the notes were just read");
    let _ = dictSteps.remove(sStepId);
    if dictSteps.is_empty() { let _ = dictProjects.remove(sSection); }
    Ok(Some(jsonAfter))
}

/// List the steps whose fetched data may lie on the disk without a record.
pub(crate) fn flistOpenPulls(jsonDocument: &Value, sSection: &str) -> Result<Vec<String>, String> {
    let mut saSteps: Vec<String> = foptionaldictReadPulls(jsonDocument, sSection)?.into_iter().flat_map(Map::keys).cloned().collect();
    saSteps.sort();
    Ok(saSteps)
}

/// Compute the fingerprint of a project's definition. It changes with everything that a result
/// depends on, and not with what a run or a publication writes down about itself.
pub(crate) fn fsFingerprintDefinition(jsonWorkflow: &Value) -> Result<String, String> {
    let (mut jsonDefinition, _, _) = ftProjectWorkflowSaveValues(jsonWorkflow, "")?;
    let iterSteps = jsonDefinition.get_mut("listSteps").and_then(Value::as_array_mut).into_iter().flatten();
    for dictRemote in iterSteps.filter_map(|jsonStep| jsonStep.get_mut("listRemoteData")).filter_map(Value::as_array_mut).flatten().filter_map(Value::as_object_mut) {
        for sField in ["sSha256", "sDigestBecameCurrentUtc"] { let _ = dictRemote.remove(sField); }
    }
    Ok(fsComputeJournalBytesSha256(fsWriteCanonicalJson(&jsonDefinition)?.as_bytes()))
}

/// Copy the state of a project into the project as loaded. A result that was made under another
/// definition is marked `superseded`, and one that does not say under which, `unattested`.
/// `sDefinition` is empty where no such judgment is wanted. Damaged state is refused before
/// anything is copied, because the next save would erase what was not read.
pub(crate) fn fnMergeSection(jsonWorkflow: &mut Value, jsonSection: &Value, sDefinition: &str) -> Result<(), String> {
    let jsonStates = &jsonSection["dictStepState"];
    if [jsonSection, jsonStates].iter().any(|jsonPart| !jsonPart.is_object() && !jsonPart.is_null()) { return Err("state.json: the state of the project is not an object".into()); }
    if let Some((sKey, _)) = jsonStates.as_object().into_iter().flatten().find(|(_, jsonState)| !jsonState.is_object() && !jsonState.is_null()) { return Err(format!("state.json: the entry of step {sKey:?} is not an object")); }
    let setIds: BTreeSet<String> = jsonWorkflow["listSteps"].as_array().into_iter().flatten().filter_map(|jsonStep| jsonStep["sStepId"].as_str()).map(str::to_owned).collect();
    for jsonStep in jsonWorkflow.get_mut("listSteps").and_then(Value::as_array_mut).into_iter().flatten().filter(|jsonStep| jsonStep.is_object()) {
        let foptionaljsonFind = |sName: &str| jsonStates.get(sName).filter(|jsonState| !jsonState.is_null());
        let jsonState = foptionaljsonFind(jsonStep["sStepId"].as_str().unwrap_or_default())
            .or_else(|| jsonStep["sDirectory"].as_str().filter(|sFolder| !setIds.contains(*sFolder)).and_then(foptionaljsonFind)).unwrap_or(&Value::Null);
        for sField in LIST_STEP_FIELDS { if let Some(jsonValue) = jsonState.get(sField) { jsonStep[sField] = jsonValue.clone(); } }
        if !sDefinition.is_empty() { fnMarkOldResults(jsonStep, jsonState, sDefinition); }
    }
    for sField in LIST_PROJECT_FIELDS { if let Some(jsonValue) = jsonSection.get(sField) { jsonWorkflow[sField] = jsonValue.clone(); } }
    Ok(())
}

fn fnMarkOldResults(jsonStep: &mut Value, jsonState: &Value, sDefinition: &str) {
    let mut dictMarks = Map::new();
    for sField in ["dictVerification", "dictRunStats"] {
        if fbIsNothing(&jsonState[sField]) { continue; }
        let jsonProducer = &jsonState["dictDefinitionProducers"][sField];
        if fbIsNothing(jsonProducer) { let _ = dictMarks.insert(sField.into(), json!("unattested")); }
        else if jsonProducer != sDefinition { let _ = dictMarks.insert(sField.into(), json!("superseded")); }
    }
    if !dictMarks.is_empty() { jsonStep["dictStaleResultFields"] = Value::Object(dictMarks); }
    else if let Some(dictStep) = jsonStep.as_object_mut() { let _ = dictStep.remove("dictStaleResultFields"); }
}

/// Note when a step or the project (`jsonHolder`) first reached a level, and say whether anything
/// was added. A time once written stays, also when the level is lost again.
pub(crate) fn fbNoteReachedLevels(jsonHolder: &mut Value, sField: &str, jsonLevels: &Value, sNow: &str) -> bool {
    let mut bAdded = false;
    for sLevel in ["1", "2", "3"] {
        let jsonLevel = &jsonLevels[format!("s{sLevel}")];
        if jsonLevel != "attained" && jsonLevel["sState"] != "attained" { continue; }
        if jsonHolder.get(sField).is_none() { jsonHolder[sField] = json!({}); }
        if let Some(dictTimes) = jsonHolder[sField].as_object_mut().filter(|dictTimes| !dictTimes.contains_key(sLevel)) {
            let _ = dictTimes.insert(sLevel.into(), json!(sNow));
            bAdded = true;
        }
    }
    bAdded
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnNameASectionByItsFile() {
        for (sPath, sRepository, sName) in [("/w/p/.vaibify/projects/a.json", "/w/p/", ".vaibify/projects/a.json"), ("/w/pq/a.json", "/w/p", ""), ("/w/p/a", "", ""), ("", "/w", "")] { assert_eq!(fsNameSection(sPath, sRepository), sName); }
    }

    #[test]
    fn fnKeepTheStateOfTheOtherProjects() {
        let jsonBefore = json!({"dictWorkflowState": {"a": {"x": 1}, "b": {"y": 2}}, "dictRemoteDataMarkers": {"b": {}}});
        let jsonAfter = fjsonInstallSection(&jsonBefore, "a", json!({"x": 3}), "T").unwrap();
        assert_eq!(jsonAfter, json!({"iStateSchemaVersion": 3, "sLastUpdated": "T", "dictWorkflowState": {"a": {"x": 3}, "b": {"y": 2}}, "dictRemoteDataMarkers": {"b": {}}}));
        assert!(fjsonInstallSection(&json!([]), "a", json!({}), "T").is_err());
        assert_eq!((foptionaljsonFindSection(&jsonAfter, "b"), foptionaljsonFindSection(&jsonAfter, ""), foptionaljsonFindSection(&jsonAfter, "c")), (Some(&json!({"y": 2})), None, None));
    }

    #[test]
    fn fnGiveOldStateOnlyToASingleProject() {
        let jsonOlder = json!({"iStateSchemaVersion": 2, "dictStepState": {"fit": {"dictVerification": {"sUser": "passed"}}}, "iProofLevel": 1, "listQuarantinedState": {"old": 1}});
        assert!(fbIsOlderDocument(&jsonOlder) && !fbIsOlderDocument(&json!({"dictWorkflowState": {}})) && !fbIsOlderDocument(&Value::Null));
        let jsonSingle = fjsonMigrateDocument(&jsonOlder, Some(&["a".into()]), "T").unwrap();
        assert_eq!((&jsonSingle["dictWorkflowState"]["a"]["iProofLevel"], &jsonSingle["listQuarantinedState"], jsonSingle.get("dictStepState")), (&json!(1), &json!({"old": 1}), None));
        for optionallistSections in [None, Some(&["a".to_owned(), "b".to_owned()][..]), Some(&[][..])] {
            let jsonAside = fjsonMigrateDocument(&jsonOlder, optionallistSections, "T").unwrap();
            assert_eq!((&jsonAside["dictWorkflowState"], &jsonAside["listQuarantinedState"][0], &jsonAside["listQuarantinedState"][1]["iProofLevel"]), (&json!({}), &json!({"old": 1}), &json!(1)));
            assert_eq!(jsonAside["listQuarantinedState"][1]["sQuarantinedUtc"], "T");
        }
        let jsonWritten = fjsonInstallSection(&jsonOlder, "a", json!({}), "T").unwrap();
        assert_eq!(jsonWritten["listQuarantinedState"][1]["dictStepState"], jsonOlder["dictStepState"]);
        assert_eq!(fjsonInstallSection(&json!({"dictStepState": {}, "iProofLevel": 0}), "a", json!({}), "T").unwrap().get("listQuarantinedState"), None);
    }

    #[test]
    fn fnWriteOnlyWhatARunFoundOut() {
        let jsonBefore = json!({"dictWorkflowState": {"a": {"dictStepState": {"fit": {"dictVerification": {"sUser": "passed", "bOutputModified": true, "listModifiedFiles": ["x"], "bUpstreamModified": true}, "dictRunStats": {"dictConsumedUpstreamDigests": {"u": "1"}, "iOld": 1}},
            "other": {"dictRunStats": {"iKeep": 1}}}}}});
        let fjsonRun = |jsonStats: Value| fjsonMergeRun(&jsonBefore, "a", json!({"one": jsonStats}).as_object().unwrap(), &[("one".to_owned(), "fit".to_owned())].into(), &["one".to_owned()].into(), "D", "T").unwrap()["dictWorkflowState"]["a"]["dictStepState"].take();
        let jsonFailed = fjsonRun(json!({"iExit": 1}));
        assert_eq!(jsonFailed, json!({"one": {"dictVerification": {"sUser": "passed", "bUpstreamModified": true}, "dictRunStats": {"dictConsumedUpstreamDigests": {"u": "1"}, "iExit": 1}, "dictDefinitionProducers": {"dictRunStats": "D"}}, "other": {"dictRunStats": {"iKeep": 1}}}));
        assert_eq!(fjsonRun(json!({"dictConsumedUpstreamDigests": {"u": null}}))["one"]["dictVerification"]["bUpstreamModified"], true);
        let jsonGood = fjsonRun(json!({"dictConsumedUpstreamDigests": {"u": "2"}}));
        assert_eq!((&jsonGood["one"]["dictVerification"], &jsonGood["one"]["dictRunStats"]), (&json!({"sUser": "passed"}), &json!({"dictConsumedUpstreamDigests": {"u": "2"}})));
        assert!(fjsonMergeRun(&jsonBefore, "", &Map::new(), &BTreeMap::new(), &BTreeSet::new(), "D", "T").unwrap_err().starts_with("cannot attribute run results"));
        assert!(fjsonMergeRun(&jsonBefore, "a", &Map::new(), &BTreeMap::new(), &BTreeSet::new(), "", "T").unwrap_err().ends_with("their definition is not known"));
        for jsonBroken in [json!([]), json!({"dictWorkflowState": {"a": {"dictStepState": []}}}), json!({"dictWorkflowState": {"a": {"dictStepState": {"one": 7}}}})] {
            assert!(fjsonMergeRun(&jsonBroken, "a", json!({"one": {}}).as_object().unwrap(), &BTreeMap::new(), &BTreeSet::new(), "D", "T").is_err(), "{jsonBroken}");
        }
    }

    #[test]
    fn fnKeepTheNoteOfAPullUntilItIsCleared() {
        let jsonNoted = fjsonNotePull(&json!({"dictWorkflowState": {"b": {}}}), "a", "one", &["z".into(), "b".into()], "T").unwrap();
        let jsonBoth = fjsonNotePull(&jsonNoted, "a", "two", &[], "T").unwrap();
        assert_eq!(flistOpenPulls(&foptionaljsonClearPull(&jsonBoth, "a", "one").unwrap().unwrap(), "a").unwrap(), ["two"]);
        assert_eq!(foptionaljsonFindPull(&jsonNoted, "a", "one").unwrap(), Some(&json!({"sStepId": "one", "listExpectedPaths": ["b", "z"], "sPublishedUtc": "T"})));
        assert_eq!((flistOpenPulls(&jsonNoted, "a").unwrap(), flistOpenPulls(&jsonNoted, "b").unwrap(), flistOpenPulls(&jsonNoted, "").unwrap()), (vec!["one".to_owned()], vec![], vec![]));
        let jsonSaved = fjsonInstallSection(&jsonNoted, "a", json!({}), "U").unwrap();
        assert_eq!(flistOpenPulls(&jsonSaved, "a").unwrap(), ["one"]);
        assert_eq!(foptionaljsonClearPull(&jsonNoted, "a", "two").unwrap(), None);
        assert_eq!(foptionaljsonClearPull(&jsonNoted, "a", "one").unwrap().unwrap(), json!({"iStateSchemaVersion": 3, "dictWorkflowState": {"b": {}}, "dictRemoteDataMarkers": {}}));
        assert!(fjsonNotePull(&json!({}), "a", "", &[], "T").is_err() && fjsonNotePull(&json!([]), "a", "b", &[], "T").is_err());
    }

    #[test]
    fn fnMarkResultsOfAnotherDefinition() {
        let mut jsonWorkflow = json!({"listSteps": [{"sStepId": "one", "sDirectory": "fit", "dictStaleResultFields": {"x": 1}}, {"sStepId": "two", "sDirectory": "plot", "dictRunStats": {"iOwn": 1}, "dictStaleResultFields": {"x": 1}}]});
        let jsonSection = json!({"iProofLevel": 2, "dictStepState": {"one": {"dictVerification": {"sUser": "passed"}, "dictRunStats": {"a": 1}, "dictDefinitionProducers": {"dictRunStats": "old"}}, "fit": {"dictRunStats": {"b": 1}}, "plot": {"dictVerification": {"sUser": "passed"}, "dictDefinitionProducers": {"dictVerification": "new"}}}});
        fnMergeSection(&mut jsonWorkflow, &jsonSection, "new").unwrap();
        assert_eq!((&jsonWorkflow["iProofLevel"], &jsonWorkflow["listSteps"][0]["dictRunStats"]), (&json!(2), &json!({"a": 1})));
        assert_eq!(jsonWorkflow["listSteps"][0]["dictStaleResultFields"], json!({"dictVerification": "unattested", "dictRunStats": "superseded"}));
        assert_eq!((&jsonWorkflow["listSteps"][1]["dictVerification"]["sUser"], jsonWorkflow["listSteps"][1].get("dictStaleResultFields"), &jsonWorkflow["listSteps"][1]["dictRunStats"]), (&json!("passed"), None, &json!({"iOwn": 1})));
    }

    #[test]
    fn fnNeverForgetAReachedLevel() {
        let mut jsonStep = json!({"dictLevelHighWater": {"1": "A"}});
        assert!(fbNoteReachedLevels(&mut jsonStep, "dictLevelHighWater", &json!({"s1": {"sState": "attained"}, "s2": "attained", "s3": {"sState": "partial"}}), "B"));
        assert_eq!(jsonStep, json!({"dictLevelHighWater": {"1": "A", "2": "B"}}));
        assert!(!fbNoteReachedLevels(&mut jsonStep, "dictLevelHighWater", &json!({"s1": "none"}), "C"));
        let mut jsonFresh = json!({});
        assert!(!fbNoteReachedLevels(&mut jsonFresh, "dictLevelHighWater", &json!({"s1": "unknown"}), "C") && jsonFresh == json!({}));
    }

    #[test]
    fn fnFingerprintOnlyTheDefinition() {
        let fsPrint = |jsonStep: Value, jsonTolerance: Value| fsFingerprintDefinition(&json!({"fTolerance": jsonTolerance, "listSteps": [jsonStep]})).unwrap();
        let sPlain = fsPrint(json!({"sName": "a", "listRemoteData": [{"sPath": "x"}]}), json!(0.5));
        assert_eq!(fsPrint(json!({"sName": "a", "dictRunStats": {"i": 1}, "listRemoteData": [{"sPath": "x", "sSha256": "1", "sDigestBecameCurrentUtc": "T"}]}), json!(0.5)), sPlain);
        for sOther in [fsPrint(json!({"sName": "b", "listRemoteData": [{"sPath": "x"}]}), json!(0.5)), fsPrint(json!({"sName": "a", "listRemoteData": [{"sPath": "y"}]}), json!(0.5)), fsPrint(json!({"sName": "a", "listRemoteData": [{"sPath": "x"}]}), json!(0.25))] { assert_ne!(sOther, sPlain); }

        assert_eq!(fsFingerprintDefinition(&json!({"iProofLevel": 3})).unwrap(), fsComputeJournalBytesSha256(b"{\"listSteps\":[]}"));
    }

    #[test]
    fn fnRefuseDamagedState() {
        for jsonBroken in [json!([]), json!({"dictRemoteDataMarkers": ["one"]}), json!({"dictRemoteDataMarkers": {"a": ["one"]}})] {
            assert!(flistOpenPulls(&jsonBroken, "a").is_err() && foptionaljsonClearPull(&jsonBroken, "a", "one").is_err(), "{jsonBroken}");
        }
        for jsonBroken in [json!([]), json!({"dictStepState": [7]}), json!({"iProofLevel": 2, "dictStepState": {"one": 7}})] {
            let mut jsonWorkflow = json!({"listSteps": [{"sStepId": "one"}]});
            assert!(fnMergeSection(&mut jsonWorkflow, &jsonBroken, "").is_err() && jsonWorkflow == json!({"listSteps": [{"sStepId": "one"}]}), "{jsonBroken}");
        }
    }

    #[test]
    fn fnNeverGiveAwayTheStateOfAnotherStep() {
        let jsonSection = json!({"dictStepState": {"fit": {"dictVerification": {"sUser": "passed"}}, "gone": null, "plot": {"iUnknown": 1, "dictRunStats": {"a": 1}}}});
        let mut jsonWorkflow = json!({"listSteps": [{"sStepId": "fit", "sDirectory": "old"}, {"sStepId": "fit-2", "sDirectory": "fit"}, {"sStepId": "gone", "sDirectory": "plot"}]});
        fnMergeSection(&mut jsonWorkflow, &jsonSection, "").unwrap();
        assert_eq!((&jsonWorkflow["listSteps"][0]["dictVerification"]["sUser"], jsonWorkflow["listSteps"][1].get("dictVerification"), &jsonWorkflow["listSteps"][2]["dictRunStats"]), (&json!("passed"), None, &json!({"a": 1})));
        let setStepIds = ["fit".to_owned(), "fit-2".to_owned(), "gone".to_owned()].into();
        let jsonAfter = fjsonMergeRun(&json!({"dictWorkflowState": {"a": jsonSection}}), "a", json!({"fit-2": {}}).as_object().unwrap(), &[("fit-2".to_owned(), "fit".to_owned())].into(), &setStepIds, "D", "T").unwrap();
        let jsonSteps = &jsonAfter["dictWorkflowState"]["a"]["dictStepState"];
        assert_eq!((&jsonSteps["fit"], jsonSteps["fit-2"].get("dictVerification")), (&jsonSection["dictStepState"]["fit"], None));
    }
}
