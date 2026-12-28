//! Say where the project's image can be archived on Zenodo, and which choice vaibify
//! recommends. The sandbox and the permanent service cannot continue each other's records.
#![forbid(unsafe_code)]

use serde_json::{json, Value};
use vaibify_domain::operationJournal::PythonString;
use crate::imageDeposit::{fbIsBlank, fbIsZenodoDoi, fsClassifyDeposit, fsTrim};
use crate::pythonCharacters::fsQuotePythonString;

/// The deposit that holds the current image or, failing that, an earlier image of this
/// project. There is none without a version DOI. A field that is not text keeps its JSON
/// form, which names no service and no record, so such a deposit is never continued.
pub(crate) fn foptionaljsonFindPrevious(jsonContainer: &Value) -> Option<Value> {
    let jsonFound = ["dictImageArchive", "dictImageArchiveLineage"].into_iter().map(|sField| &jsonContainer[sField]).find(|jsonRecord| !fbIsBlank(&jsonRecord["sVersionDoi"]))?;
    let fsTake = |sField: &str| match &jsonFound[sField] { Value::String(sText) => sText.clone(), jsonOther if fbIsBlank(jsonOther) => String::new(), jsonOther => jsonOther.to_string() };
    Some(json!({"sVersionDoi":fsTake("sVersionDoi"), "sConceptDoi":fsTake("sConceptDoi"), "sZenodoService":fsTake("sZenodoService")}))
}

/// The number of the Zenodo record that a new version would continue on this service.
fn foptionaliFindParent(jsonPrevious: &Value, sService: &str) -> Option<u64> {
    let (sDoi, sRecorded) = (fsTrim(jsonPrevious["sVersionDoi"].as_str()?), jsonPrevious["sZenodoService"].as_str()?);
    let sHolder = if !sRecorded.is_empty() { sRecorded } else if sDoi.starts_with("10.5072/") { "sandbox" } else { "zenodo" };
    if sHolder != sService || !fbIsZenodoDoi(sDoi) { return None; }
    sDoi.rsplit_once("/zenodo.")?.1.parse().ok().filter(|iRecord| *iRecord > 0)
}

/// Describe the earlier deposit. Its service is empty when vaibify cannot tell which one
/// holds it, and then it cannot be continued.
pub(crate) fn fjsonDescribePrevious(jsonContainer: &Value) -> Value {
    let Some(mut jsonPrevious) = foptionaljsonFindPrevious(jsonContainer) else { return Value::Null; };
    let sPermanence = fsClassifyDeposit(&jsonPrevious);
    let sService = match sPermanence { "permanent" => "zenodo", "sandbox" => "sandbox", _ => "" };
    let bCanContinue = foptionaliFindParent(&jsonPrevious, sService).is_some();
    jsonPrevious["sZenodoService"] = json!(sService);
    jsonPrevious["sPermanence"] = json!(sPermanence);
    jsonPrevious["bCanContinue"] = json!(bCanContinue);
    jsonPrevious
}

fn flistOfferChoices(jsonPrevious: &Value) -> Vec<(&'static str, &str)> {
    let mut listOffered = vec![("new-record-permanent", "zenodo"), ("new-record-sandbox", "sandbox")];
    if jsonPrevious["bCanContinue"] == true { listOffered.insert(0, ("new-version", jsonPrevious["sZenodoService"].as_str().unwrap_or(""))); }
    listOffered
}

/// Plan the deposit. A permanent record is continued, so that a project keeps one record;
/// anything else should begin a permanent one. A covered image needs no other deposit.
pub(crate) fn fjsonPlanDeposit(jsonContainer: &Value, bCovered: bool) -> Value {
    let jsonPrevious = fjsonDescribePrevious(jsonContainer);
    let listChoices: Vec<Value> = flistOfferChoices(&jsonPrevious).into_iter().map(|(sChoice, sService)| json!({"sChoice":sChoice, "sZenodoService":sService})).collect();
    let sAdvice = if bCovered { "" } else if jsonPrevious["bCanContinue"] == true && jsonPrevious["sPermanence"] == "permanent" { "new-version" } else { "new-record-permanent" };
    json!({"listChoices":listChoices, "sRecommendedChoice":sAdvice, "dictPreviousDeposit":jsonPrevious})
}

/// Turn a choice into the service to use and the deposit to continue, which is empty for a
/// new record. A choice that was not offered is an error.
pub(crate) fn ftResolveChoice(jsonContainer: &Value, sChoice: &str) -> Result<(String, Value), String> {
    let jsonPrevious = fjsonDescribePrevious(jsonContainer);
    let listOffered = flistOfferChoices(&jsonPrevious);
    let Some(tChosen) = listOffered.iter().find(|tOffered| tOffered.0 == sChoice) else {
        let saNames: Vec<&str> = listOffered.iter().map(|tOffered| tOffered.0).collect();
        return Err(format!("{} is not a deposit this project can make. Choose one of: {}.", fsQuotePythonString(&PythonString::fsCreateFromUnicode(sChoice)), saNames.join(", ")));
    };
    let jsonParent = if sChoice == "new-version" { foptionaljsonFindPrevious(jsonContainer) } else { None };
    Ok((tChosen.1.to_string(), jsonParent.unwrap_or_else(|| json!({}))))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnContinueOnlyARecordOnItsOwnService() {
        for (sDoi, sService, sHolder, bContinues, sAdvice) in [
            ("10.5281/zenodo.7", "zenodo", "zenodo", true, "new-version"), ("10.5281/zenodo.7", "", "zenodo", true, "new-version"), ("10.5072/zenodo.7", "", "sandbox", true, "new-record-permanent"), ("10.5281/zenodo.7", "sandbox", "sandbox", true, "new-record-permanent"),
            ("10.5281/zenodo.7", "other", "", false, "new-record-permanent"), ("10.1000/abc", "zenodo", "zenodo", false, "new-record-permanent"), ("10.5281/zenodo.0", "zenodo", "zenodo", false, "new-record-permanent"),
        ] {
            let jsonContainer = json!({"dictImageArchiveLineage":{"sVersionDoi":sDoi, "sZenodoService":sService, "sConceptDoi":"c"}});
            let jsonPlan = fjsonPlanDeposit(&jsonContainer, false);
            let jsonPrevious = &jsonPlan["dictPreviousDeposit"];
            assert_eq!((jsonPrevious["sZenodoService"].as_str(), jsonPrevious["bCanContinue"] == true, jsonPlan["sRecommendedChoice"].as_str()), (Some(sHolder), bContinues, Some(sAdvice)), "{sDoi} {sService}");
            assert_eq!(jsonPlan["listChoices"].as_array().unwrap().len(), if bContinues { 3 } else { 2 });
            assert_eq!(ftResolveChoice(&jsonContainer, "new-version").ok(), bContinues.then(|| (sHolder.to_string(), jsonContainer["dictImageArchiveLineage"].clone())), "{sDoi} {sService}");
            assert_eq!(fjsonPlanDeposit(&jsonContainer, true)["sRecommendedChoice"], "");
        }
    }

    #[test]
    fn fnBeginANewRecordWithoutAParent() {
        let jsonContainer = json!({"dictImageArchive":{"sVersionDoi":"10.5281/zenodo.7", "sZenodoService":"zenodo"}, "dictImageArchiveLineage":{"sVersionDoi":"10.5281/zenodo.6"}});
        assert_eq!(fjsonDescribePrevious(&jsonContainer)["sVersionDoi"], "10.5281/zenodo.7");
        assert_eq!(ftResolveChoice(&jsonContainer, "new-record-sandbox").unwrap(), ("sandbox".to_string(), json!({})));
        assert_eq!(ftResolveChoice(&jsonContainer, "new-record-permanent").unwrap(), ("zenodo".to_string(), json!({})));
        assert_eq!(ftResolveChoice(&json!({}), "new-version").unwrap_err(), "'new-version' is not a deposit this project can make. Choose one of: new-record-permanent, new-record-sandbox.");
        assert!(fjsonDescribePrevious(&json!({"dictImageArchive":{"sVersionDoi":""}})).is_null());
    }

    #[test]
    fn fnNeverContinueADamagedRecord() {
        for jsonRecord in [json!({"sVersionDoi":"10.5281/zenodo.7", "sZenodoService":5}), json!({"sVersionDoi":5, "sZenodoService":"zenodo"}), json!({"sVersionDoi":["10.5281/zenodo.7"]})] {
            let jsonPlan = fjsonPlanDeposit(&json!({"dictImageArchive":jsonRecord, "dictImageArchiveLineage":{"sVersionDoi":"10.5281/zenodo.6"}}), false);
            assert_eq!((&jsonPlan["dictPreviousDeposit"]["bCanContinue"], &jsonPlan["sRecommendedChoice"]), (&json!(false), &json!("new-record-permanent")), "{jsonRecord}");
        }
    }
}
