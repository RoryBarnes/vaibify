//! What a project remembers about its own publishes: the Zenodo deposit and its DOIs,
//! the receipt that was published, and any publish still in progress. Each change here
//! returns a new value, so an error leaves the old one as it was. The caller reads and
//! writes the file that keeps them, and must not treat a file that it could not read as
//! an empty one.
#![forbid(unsafe_code)]

use serde_json::{json, Map, Value};
use vaibify_runtime::workflowSaveProjection::SA_TOP_BOOKKEEPING_FIELDS;
use crate::imageDeposit::{fbIsBlank, fsTrim};
use crate::publishedCopies::fsNameZenodoSite;
use crate::stepRepoPaths::fsReadText;

const S_IN_PROGRESS: &str = "listPendingPromotions";

fn fdictCopy(jsonValue: &Value) -> Result<Map<String, Value>, String> { jsonValue.as_object().cloned().ok_or_else(|| "Expected an object".into()) }

/// Open the object in one field of `dictParent`, adding an empty one if it is absent.
fn fdictOpenField<'a>(dictParent: &'a mut Map<String, Value>, sField: &str) -> Result<&'a mut Map<String, Value>, String> {
    dictParent.entry(sField).or_insert_with(|| json!({})).as_object_mut().ok_or_else(|| format!("{sField} must be an object"))
}

/// Put a project's stored record back into its workflow, as it is opened and before any
/// older layout is converted. The stored values win: an older workflow file must not undo
/// what was actually published.
pub(crate) fn fjsonRestoreRecord(jsonWorkflow: &Value, jsonStored: &Value) -> Result<Value, String> {
    if fbIsBlank(jsonStored) { return Ok(jsonWorkflow.clone()); }
    let dictStored = jsonStored.as_object().ok_or("The stored record must be an object")?;
    let mut dictWorkflow = fdictCopy(jsonWorkflow)?;
    for sField in SA_TOP_BOOKKEEPING_FIELDS {
        if let Some(jsonValue) = dictStored.get(sField) { let _ = dictWorkflow.insert(sField.into(), jsonValue.clone()); }
    }
    let jsonRemotes = &jsonStored["dictRemoteBookkeeping"];
    if fbIsBlank(jsonRemotes) { return Ok(Value::Object(dictWorkflow)); }
    for (sService, jsonFields) in jsonRemotes.as_object().ok_or("dictRemoteBookkeeping must be an object")? {
        let Some(dictFields) = jsonFields.as_object().filter(|dictFields| !dictFields.is_empty()) else { continue; };
        fdictOpenField(fdictOpenField(&mut dictWorkflow, "dictRemotes")?, sService)?.extend(dictFields.clone());
    }
    Ok(Value::Object(dictWorkflow))
}

/// Read the number of the project's last Zenodo deposit, or 0 if it has none. The next
/// publish makes a new version of that deposit. With 0 it makes a first one, and so does
/// text that is not a number, as in Python.
pub(crate) fn fiReadLastDeposit(jsonWorkflow: &Value) -> Result<i64, String> {
    let jsonDeposit = &jsonWorkflow["sZenodoDepositionId"];
    if fbIsBlank(jsonDeposit) { return Ok(0); }
    let iDeposit = match jsonDeposit.as_str() {
        Some(sDeposit) => fsTrim(sDeposit).parse().unwrap_or(0),
        None => jsonDeposit.as_i64().ok_or("sZenodoDepositionId must be a whole number")?,
    };
    Ok(iDeposit.max(0))
}

/// Name a Zenodo site as the user sees it.
fn fsDescribeSite(sSite: &str) -> &str {
    match sSite { "zenodo" => "zenodo.org (permanent)", "sandbox" => "the Zenodo sandbox (testing only)", _ => sSite }
}

/// Say why the next publish cannot be a new version of the last one: `sTarget`, where it
/// would go, is not the site that holds the record. Null means that nothing is wrong.
pub(crate) fn fjsonDescribeOtherSite(jsonWorkflow: &Value, sTarget: &str) -> Result<Value, String> {
    let sRecorded = fsNameZenodoSite(jsonWorkflow)?;
    let sTarget = fsTrim(sTarget);
    if fiReadLastDeposit(jsonWorkflow)? == 0 || sTarget.is_empty() || sTarget == sRecorded { return Ok(Value::Null); }
    let sDoi = jsonWorkflow["dictRemotes"]["zenodo"]["sDoi"].as_str().unwrap_or_default();
    let sNamed = if sDoi.is_empty() { String::new() } else { format!(", {sDoi},") };
    let (sHolder, sOther) = (fsDescribeSite(sRecorded), fsDescribeSite(sTarget));
    Ok(json!({"sRecordedService":sRecorded, "sTargetService":sTarget, "sRecordDoi":sDoi, "sMessage":format!("This project's Zenodo record{sNamed} is on {sHolder}, but the project is set to publish to {sOther}. Zenodo can add a new version only on the site that holds the record, so either publish to {sHolder} from now on, which makes your next publish a new version of this record, or start a new, separate record on {sOther}. Neither choice publishes anything, and the existing record is untouched either way.")}))
}

/// Record a finished Zenodo publish. The other deposits that the project declares stay.
/// The DOI already exists, so on an error the caller must keep the publish in progress
/// until it has been recorded.
pub(crate) fn fjsonRecordPublish(jsonWorkflow: &Value, jsonResult: &Value, sSite: &str) -> Result<Value, String> {
    let mut dictWorkflow = fdictCopy(jsonWorkflow)?;
    let sDoi = fsReadText(jsonResult, "sDoi")?;
    if !fbIsBlank(&jsonResult["iDepositId"]) {
        if sSite.is_empty() { return Err("A deposit must name the Zenodo site that holds it".into()); }
        let sDeposit = jsonResult["iDepositId"].as_u64().ok_or("iDepositId must be a whole number")?.to_string();
        let dictZenodo = fdictOpenField(fdictOpenField(&mut dictWorkflow, "dictRemotes")?, "zenodo")?;
        let _ = dictZenodo.insert("sRecordId".into(), json!(sDeposit));
        let _ = dictZenodo.insert("sService".into(), json!(sSite));
        if !sDoi.is_empty() { let _ = dictZenodo.insert("sDoi".into(), json!(sDoi)); }
        let _ = dictWorkflow.insert("sZenodoDepositionId".into(), json!(sDeposit));
    }
    for (sField, sValue) in [("sZenodoLatestDoi", sDoi), ("sZenodoConceptDoi", fsReadText(jsonResult, "sConceptDoi")?), ("sZenodoLatestUrl", fsReadText(jsonResult, "sHtmlUrl")?)] {
        if !sValue.is_empty() { let _ = dictWorkflow.insert(sField.into(), json!(sValue)); }
    }
    Ok(Value::Object(dictWorkflow))
}

/// Record which receipt the latest published version carries.
pub(crate) fn fjsonRecordReceipt(jsonWorkflow: &Value, jsonReceipt: &Value) -> Result<Value, String> {
    if !jsonReceipt.is_object() { return Err("The receipt note must be an object".into()); }
    let mut dictWorkflow = fdictCopy(jsonWorkflow)?;
    let _ = fdictOpenField(fdictOpenField(&mut dictWorkflow, "dictRemotes")?, "zenodo")?.insert("dictReceipt".into(), jsonReceipt.clone());
    Ok(Value::Object(dictWorkflow))
}

/// List the publishes in progress in one project's stored record. An entry that is not
/// an object describes none and is left out.
pub(crate) fn flistReadInProgress(jsonStored: &Value) -> Result<Vec<Value>, String> {
    let jsonPublishes = &jsonStored[S_IN_PROGRESS];
    if fbIsBlank(jsonPublishes) { return Ok(Vec::new()); }
    Ok(jsonPublishes.as_array().ok_or("listPendingPromotions must be a list")?.iter().filter(|jsonPublish| jsonPublish.is_object()).cloned().collect())
}

/// Change some fields of one publish in progress, or add it if it is new. The others
/// stay as they are.
pub(crate) fn fjsonUpdateInProgress(jsonStored: &Value, sPublish: &str, dictFields: &Map<String, Value>) -> Result<Value, String> {
    let mut listInProgress = flistReadInProgress(jsonStored)?;
    let iPublish = listInProgress.iter().position(|jsonPublish| jsonPublish["sPromotionId"] == sPublish).unwrap_or(listInProgress.len());
    if iPublish == listInProgress.len() { listInProgress.push(json!({"sPromotionId":sPublish})); }
    for (sField, jsonValue) in dictFields { listInProgress[iPublish][sField] = jsonValue.clone(); }
    let mut dictStored = fdictCopy(jsonStored)?;
    let _ = dictStored.insert(S_IN_PROGRESS.into(), Value::Array(listInProgress));
    Ok(Value::Object(dictStored))
}

/// Forget one publish that is settled.
pub(crate) fn fjsonForgetInProgress(jsonStored: &Value, sPublish: &str) -> Result<Value, String> {
    let listLeft: Vec<Value> = flistReadInProgress(jsonStored)?.into_iter().filter(|jsonPublish| jsonPublish["sPromotionId"] != sPublish).collect();
    let mut dictStored = fdictCopy(jsonStored)?;
    if listLeft.is_empty() { let _ = dictStored.remove(S_IN_PROGRESS); } else { let _ = dictStored.insert(S_IN_PROGRESS.into(), Value::Array(listLeft)); }
    Ok(Value::Object(dictStored))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnLetTheStoredRecordWin() {
        let jsonWorkflow = json!({"sName":"p", "sZenodoLatestDoi":"old", "sZenodoConceptDoi":"kept", "dictRemotes":{"zenodo":{"sRecordId":"1", "listRecords":[{"sRecordId":"9"}]}}});
        let jsonStored = json!({"sZenodoLatestDoi":"new", "sOther":"ignored", "listPendingPromotions":[], "dictRemoteBookkeeping":{"zenodo":{"sRecordId":"2"}, "github":{"sCommittedSha":"c"}, "overleaf":{}, "odd":3}});
        assert_eq!(fjsonRestoreRecord(&jsonWorkflow, &jsonStored).unwrap(), json!({"sName":"p", "sZenodoLatestDoi":"new", "sZenodoConceptDoi":"kept", "listPendingPromotions":[], "dictRemotes":{"zenodo":{"sRecordId":"2", "listRecords":[{"sRecordId":"9"}]}, "github":{"sCommittedSha":"c"}}}));
        for jsonEmpty in [Value::Null, json!({})] { assert_eq!(fjsonRestoreRecord(&jsonWorkflow, &jsonEmpty).unwrap(), jsonWorkflow); }
        assert!(fjsonRestoreRecord(&json!({"dictRemotes":null}), &jsonStored).is_err());
    }

    #[test]
    fn fnReadTheLastDeposit() {
        for (jsonDeposit, iExpected) in [(json!("71"), 71), (json!(" 71 "), 71), (json!(71), 71), (json!("-3"), 0), (json!("x"), 0), (json!(""), 0), (Value::Null, 0)] {
            assert_eq!(fiReadLastDeposit(&json!({"sZenodoDepositionId":jsonDeposit})).unwrap(), iExpected, "{jsonDeposit}");
        }
        for jsonDeposit in [json!(true), json!(2.5), json!(["7"])] { assert!(fiReadLastDeposit(&json!({"sZenodoDepositionId":jsonDeposit})).is_err()); }
    }

    #[test]
    fn fnExplainAPublishToTheOtherSite() {
        let jsonWorkflow = json!({"sZenodoDepositionId":"7", "sZenodoService":"zenodo", "dictRemotes":{"zenodo":{"sService":"sandbox", "sDoi":"10.5072/z.7"}}});
        let jsonFacts = fjsonDescribeOtherSite(&jsonWorkflow, " zenodo ").unwrap();
        assert_eq!((&jsonFacts["sRecordedService"], &jsonFacts["sTargetService"], &jsonFacts["sRecordDoi"]), (&json!("sandbox"), &json!("zenodo"), &json!("10.5072/z.7")));
        assert!(jsonFacts["sMessage"].as_str().unwrap().starts_with("This project's Zenodo record, 10.5072/z.7, is on the Zenodo sandbox (testing only), but the project is set to publish to zenodo.org (permanent). "));
        for sTarget in ["sandbox", ""] { assert_eq!(fjsonDescribeOtherSite(&jsonWorkflow, sTarget).unwrap(), Value::Null); }
        assert_eq!(fjsonDescribeOtherSite(&json!({"dictRemotes":{"zenodo":{"sService":"sandbox"}}}), "zenodo").unwrap(), Value::Null);
    }

    #[test]
    fn fnRecordAFinishedPublish() {
        let jsonWorkflow = json!({"dictRemotes":{"zenodo":{"sRecordId":"1", "sDoi":"a", "listRecords":[1]}}, "sZenodoConceptDoi":"c"});
        let jsonPublished = fjsonRecordPublish(&jsonWorkflow, &json!({"iDepositId":2, "sDoi":"b", "sConceptDoi":null, "sHtmlUrl":"u"}), "zenodo").unwrap();
        let jsonPublished = fjsonRecordReceipt(&jsonPublished, &json!({"sKind":"k"})).unwrap();
        assert_eq!(jsonPublished, json!({"sZenodoDepositionId":"2", "sZenodoLatestDoi":"b", "sZenodoConceptDoi":"c", "sZenodoLatestUrl":"u",
            "dictRemotes":{"zenodo":{"sRecordId":"2", "sDoi":"b", "sService":"zenodo", "listRecords":[1], "dictReceipt":{"sKind":"k"}}}}));
        assert_eq!(fjsonRecordPublish(&jsonPublished, &json!({"iDepositId":0}), "sandbox").unwrap(), jsonPublished);
        assert!(fjsonRecordReceipt(&jsonWorkflow, &Value::Null).is_err());
        for (jsonResult, sSite) in [(json!({"iDepositId":2}), ""), (json!({"iDepositId":2, "sHtmlUrl":3}), "zenodo"), (json!({"iDepositId":"2"}), "zenodo")] {
            assert!(fjsonRecordPublish(&jsonWorkflow, &jsonResult, sSite).is_err(), "{jsonResult} {sSite}");
        }
    }

    #[test]
    fn fnKeepTheOtherPublishesInProgress() {
        let jsonStored = json!({"sZenodoLatestDoi":"d", "listPendingPromotions":[{"sPromotionId":"a", "sPhase":"1", "iDepositId":4}, 3, {"sPromotionId":"b"}]});
        let dictFields = Map::from_iter([("sPhase".to_string(), json!("2"))]);
        let mut jsonNow = fjsonUpdateInProgress(&fjsonUpdateInProgress(&jsonStored, "a", &dictFields).unwrap(), "c", &dictFields).unwrap();
        assert_eq!(jsonNow["listPendingPromotions"], json!([{"sPromotionId":"a", "sPhase":"2", "iDepositId":4}, {"sPromotionId":"b"}, {"sPromotionId":"c", "sPhase":"2"}]));
        for sPublish in ["a", "missing", "c"] { jsonNow = fjsonForgetInProgress(&jsonNow, sPublish).unwrap(); }
        assert_eq!(flistReadInProgress(&jsonNow).unwrap(), [json!({"sPromotionId":"b"})]);
        assert_eq!(fjsonForgetInProgress(&jsonNow, "b").unwrap(), json!({"sZenodoLatestDoi":"d"}));
        let jsonDamaged = json!({"listPendingPromotions":{"sPromotionId":"a"}});
        assert!(fjsonForgetInProgress(&jsonDamaged, "a").is_err() && fjsonUpdateInProgress(&jsonDamaged, "a", &dictFields).is_err());
    }
}
