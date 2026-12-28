//! What a deposit on Zenodo says about itself: its title, authors, licence and keywords, in
//! the form that Zenodo asks for. Zenodo refuses a draft without a title or an author, so that
//! both have a default. A field of the wrong type is an error.
#![forbid(unsafe_code)]

use serde_json::{json, Value};
use crate::imageDeposit::fsTrim;
use crate::stepRepoPaths::fsReadText;

/// Read a list, taking a missing or null one as empty.
fn flistReadValues<'a>(jsonMetadata: &'a Value, sField: &str) -> Result<&'a [Value], String> {
    match &jsonMetadata[sField] {
        Value::Null => Ok(&[]),
        Value::Array(listValues) => Ok(listValues),
        _ => Err(format!("{sField} must be a list")),
    }
}

/// Name the authors. An empty entry is left out. One with an ORCID or an affiliation but no name
/// is an error, because a published record is permanent.
fn flistDescribeAuthors(jsonMetadata: &Value) -> Result<Vec<Value>, String> {
    let mut listAuthors = Vec::new();
    for jsonCreator in flistReadValues(jsonMetadata, "listCreators")? {
        let sName = fsTrim(fsReadText(jsonCreator, "sName")?);
        let mut jsonAuthor = json!({"name": sName});
        for (sField, sTarget) in [("sAffiliation", "affiliation"), ("sOrcid", "orcid")] {
            let sValue = fsTrim(fsReadText(jsonCreator, sField)?);
            if sValue.is_empty() { continue; }
            if sName.is_empty() { return Err(format!("An author has {sField} but no name")); }
            jsonAuthor[sTarget] = json!(sValue);
        }
        if !sName.is_empty() { listAuthors.push(jsonAuthor); }
    }
    if listAuthors.is_empty() { listAuthors.push(json!({"name": "Vaibify User"})); }
    Ok(listAuthors)
}

/// Read the keywords. An empty one is left out.
fn flistReadKeywords(jsonMetadata: &Value) -> Result<Vec<&str>, String> {
    let mut saKeywords = Vec::new();
    for jsonKeyword in flistReadValues(jsonMetadata, "listKeywords")? {
        let sKeyword = fsTrim(jsonKeyword.as_str().ok_or("Each keyword must be text")?);
        if !sKeyword.is_empty() { saKeywords.push(sKeyword); }
    }
    Ok(saKeywords)
}

/// Describe a deposit to Zenodo. `sKind` is `dataset` or another of its upload types.
pub(crate) fn fjsonDescribeDeposit(jsonMetadata: &Value, sKind: &str) -> Result<Value, String> {
    let fsReadOr = |sField: &str, sDefault: &str| Ok::<String, String>(Some(fsTrim(fsReadText(jsonMetadata, sField)?)).filter(|sValue| !sValue.is_empty()).unwrap_or(sDefault).to_string());
    let sTitle = fsReadOr("sTitle", "Vaibify archive")?;
    let sDescription = fsReadOr("sDescription", &format!("Archived by Vaibify ({sTitle})"))?;
    let sLicense = fsReadText(jsonMetadata, "sLicense")?;
    let mut jsonDeposit = json!({"title": sTitle, "upload_type": sKind, "description": sDescription, "creators": flistDescribeAuthors(jsonMetadata)?, "license": if sLicense.is_empty() { "CC-BY-4.0" } else { fsTrim(sLicense) }});
    let saKeywords = flistReadKeywords(jsonMetadata)?;
    if !saKeywords.is_empty() { jsonDeposit["keywords"] = json!(saKeywords); }
    let sRepository = fsTrim(fsReadText(jsonMetadata, "sRelatedGithubUrl")?);
    if !sRepository.is_empty() { jsonDeposit["related_identifiers"] = json!([{"identifier": sRepository, "relation": "isSupplementTo", "resource_type": "software"}]); }
    Ok(jsonDeposit)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnGiveADepositItsDefaults() {
        for jsonMetadata in [json!({}), json!({"sTitle":" ", "sDescription":null, "sLicense":"", "listCreators":[{"sName":" "}], "listKeywords":[" "], "sRelatedGithubUrl":" "})] {
            assert_eq!(fjsonDescribeDeposit(&jsonMetadata, "dataset").unwrap(), json!({"title":"Vaibify archive", "upload_type":"dataset", "description":"Archived by Vaibify (Vaibify archive)", "creators":[{"name":"Vaibify User"}], "license":"CC-BY-4.0"}));
        }
    }

    #[test]
    fn fnKeepWhatTheUserWroteInADeposit() {
        let jsonMetadata = json!({"sTitle":" T ", "sDescription":" D ", "sLicense":" MIT ", "listCreators":[{"sName":" A ", "sAffiliation":" U ", "sOrcid":" 0 "}, {"sName":"B"}], "listKeywords":[" k "], "sRelatedGithubUrl":" u "});
        assert_eq!(fjsonDescribeDeposit(&jsonMetadata, "software").unwrap(), json!({"title":"T", "upload_type":"software", "description":"D", "license":"MIT", "creators":[{"name":"A", "affiliation":"U", "orcid":"0"}, {"name":"B"}], "keywords":["k"], "related_identifiers":[{"identifier":"u", "relation":"isSupplementTo", "resource_type":"software"}]}));
    }

    #[test]
    fn fnRefuseDamagedDepositMetadata() {
        for jsonMetadata in [json!([]), json!({"sTitle":3}), json!({"sDescription":[]}), json!({"sLicense":1}), json!({"listCreators":"A"}), json!({"listCreators":["A"]}), json!({"listCreators":[{"sName":"A", "sOrcid":7}]}), json!({"listKeywords":"ab"}), json!({"listKeywords":["climate", 7]}), json!({"listCreators":[{"sName":"A"}, {"sOrcid":"0"}]}), json!({"sRelatedGithubUrl":{}})] { assert!(fjsonDescribeDeposit(&jsonMetadata, "dataset").is_err(), "{jsonMetadata}"); }
    }
}
