//! Which published copies a project has, and which GitHub repository may be compared. The
//! project's own files can be changed by programs in its container, and GitHub is asked with
//! the user's own login. So only the repository that a push from here reached is asked.
#![forbid(unsafe_code)]

use serde_json::{json, Value};
use crate::imageDeposit::fsTrim;
use crate::levelThreeBlockers::flistSplitLines;
use crate::publishedCopies::fsNameZenodoSite;
use crate::stepRepoPaths::fsReadText;

const LIST_SERVICES: [&str; 4] = ["github", "overleaf", "zenodo", "arxiv"];

/// Read the address of the project's `origin` from the text of its `.git/config`.
fn fsReadOrigin(sConfig: &str) -> &str {
    let mut bInOrigin = false;
    for sLine in flistSplitLines(sConfig).into_iter().map(fsTrim) {
        if sLine.starts_with('[') { bInOrigin = sLine.replace(' ', "") == "[remote\"origin\"]"; }
        else if bInOrigin && sLine.starts_with("url") { return fsTrim(sLine.split_once('=').map_or("", |(_, sAddress)| sAddress)); }
    }
    ""
}

pub(crate) fn fbIsPlainName(sName: &str) -> bool {
    !["", ".", ".."].contains(&sName) && sName.chars().all(|sCharacter| sCharacter.is_ascii_alphanumeric() || "._-".contains(sCharacter))
}

/// Read the owner and the repository from the address of a git remote, or nothing.
pub(crate) fn foptionaltReadRepository(sAddress: &str) -> Option<(&str, &str)> {
    let sAddress = fsTrim(sAddress);
    let (sHost, sPath) = match sAddress.strip_prefix("https://").or_else(|| sAddress.strip_prefix("http://")) {
        Some(sRest) => sRest.split_once('/').map(|(sHost, sPath)| (sHost, sPath.strip_suffix('/').unwrap_or(sPath)))?,
        None => sAddress.strip_prefix("git@")?.split_once(':')?,
    };
    let (sOwner, sFile) = sPath.split_once('/')?;
    let sRepository = sFile.strip_suffix(".git").filter(|sName| !sName.is_empty()).unwrap_or(sFile);
    (!sHost.is_empty() && fbIsPlainName(sOwner) && fbIsPlainName(sRepository)).then_some((sOwner, sRepository))
}

/// Tell the user how to connect a service that the project does not have.
pub(crate) fn fsExplainMissingRemote(sService: &str) -> String {
    let sPanel = match sService {
        "github" => return "This project has no GitHub remote to verify against. Open the Repos panel, connect the project repository to GitHub, and push once; verification then compares your files to what is published there.".into(),
        "zenodo" => "the Zenodo card in the Sync panel", "overleaf" => "the Overleaf card in the Sync panel", "arxiv" => "the arXiv card in the Sync panel", _ => "the Sync panel",
    };
    format!("This project is not connected to {sService}. Set it up in {sPanel}, then verify again.")
}

/// Read what the project says about its copy at a service, or nothing if it has none there.
/// A GitHub repository that it does not name is taken from the `origin` of its checkout.
pub(crate) fn foptionaljsonReadRemote(jsonWorkflow: &Value, sService: &str, sGitConfig: &str) -> Result<Option<Value>, String> {
    if !LIST_SERVICES.contains(&sService) { return Err(format!("Unsupported service '{sService}'.")); }
    if !jsonWorkflow["dictRemotes"].is_null() && !jsonWorkflow["dictRemotes"].is_object() { return Err("the project's list of remotes must be an object".into()); }
    let mut jsonRemote = match &jsonWorkflow["dictRemotes"][sService] { Value::Null => json!({}), jsonFound if jsonFound.is_object() => jsonFound.clone(), _ => return Err(format!("the project's record of {sService} must be an object")) };
    if sService == "github" && (fsReadText(&jsonRemote, "sOwner")?.is_empty() || fsReadText(&jsonRemote, "sRepo")?.is_empty()) {
        if let Some((sOwner, sRepository)) = foptionaltReadRepository(fsReadOrigin(sGitConfig)) {
            jsonRemote["sOwner"] = json!(sOwner);
            jsonRemote["sRepo"] = json!(sRepository);
        }
    }
    if jsonRemote.as_object().is_none_or(|dictRemote| dictRemote.is_empty()) { return Ok(None); }
    if sService == "github" { fsReadText(&jsonRemote, "sBranch")?; }
    if sService == "zenodo" { jsonRemote["sService"] = json!(fsNameZenodoSite(jsonWorkflow)?); }
    Ok(Some(jsonRemote))
}

/// Accept a GitHub repository only if the last push from here reached it, and take the branch
/// from that push if it recorded one. `jsonPushed` is kept outside the project, where its container cannot write.
pub(crate) fn fjsonRequirePushedRemote(jsonRemote: &Value, jsonPushed: &Value) -> Result<Value, String> {
    let jsonNever = json!({});
    let jsonPushed = if jsonPushed.is_null() { &jsonNever } else { jsonPushed };
    let (sOwner, sRepository, sBranch) = (fsReadText(jsonPushed, "sOwner")?, fsReadText(jsonPushed, "sRepo")?, fsReadText(jsonPushed, "sBranch")?);
    if sOwner.is_empty() || sRepository.is_empty() {
        return Err("This project has not pushed to GitHub from this hub, so there is no recorded remote to verify against. Push once with Sync → Push to GitHub; verification then compares your files to that remote.".into());
    }
    let sWanted = fsReadText(jsonRemote, "sBranch")?;
    let bSame = fsReadText(jsonRemote, "sOwner")?.eq_ignore_ascii_case(sOwner) && fsReadText(jsonRemote, "sRepo")?.eq_ignore_ascii_case(sRepository)
        && (sWanted.is_empty() || sBranch.is_empty() || sWanted == sBranch);
    if !bSame {
        let sNamedBranch = if sBranch.is_empty() { String::new() } else { format!(", branch {sBranch}") };
        return Err(format!("The GitHub remote this project would verify against is not the one it last pushed to ({sOwner}/{sRepository}{sNamedBranch}). Push to the remote you intend; verification then follows that push."));
    }
    let mut jsonAccepted = jsonRemote.clone();
    if !sBranch.is_empty() { jsonAccepted["sBranch"] = json!(sBranch); }
    Ok(jsonAccepted)
}

fn fbIsDamagedPush(jsonPushed: &Value) -> bool {
    !jsonPushed.is_null() && (!jsonPushed.is_object() || ["sOwner", "sRepo", "sBranch"].iter().any(|sField| fsReadText(jsonPushed, sField).is_err()))
}

/// List the services that the project has a copy at. With `optionaljsonPushed`, GitHub is left
/// out until a push from here reached it. A service whose record is damaged stays in the list,
/// so that its check says what is wrong.
pub(crate) fn flistSelectServices(jsonWorkflow: &Value, sGitConfig: &str, optionaljsonPushed: Option<&Value>) -> Vec<&'static str> {
    LIST_SERVICES.into_iter().filter(|sService| match foptionaljsonReadRemote(jsonWorkflow, sService, sGitConfig) {
        Err(_) => true,
        Ok(None) => false,
        Ok(Some(jsonRemote)) => *sService != "github" || optionaljsonPushed.is_none_or(|jsonPushed| fbIsDamagedPush(jsonPushed) || fjsonRequirePushedRemote(&jsonRemote, jsonPushed).is_ok()),
    }).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    const S_CONFIG: &str = "[core]\n\turl = no\n[remote \"origin\"]\n\tfetch = x\n\turl = git@github.com:o/r.git\n[remote \"other\"]\n\turl = z\n";

    #[test]
    fn fnReadARepositoryFromItsAddress() {
        assert_eq!(fsReadOrigin(S_CONFIG), "git@github.com:o/r.git");
        assert_eq!(fsReadOrigin("[remote \"other\"]\nurl = z\n"), "");
        for sAddress in ["https://github.com/o/r", "https://a:b@github.com/o/r.git/", " http://h/o/r/ ", "git@github.com:o/r.git"] { assert_eq!(foptionaltReadRepository(sAddress), Some(("o", "r")), "{sAddress}"); }
        assert_eq!(foptionaltReadRepository("https://h/o/.git"), Some(("o", ".git")));
        for sAddress in ["", "https://h/o", "https://h/o/r/x", "https:///o/r", "git@h/o/r", "git@h:o/r/", "https://h/../r", "https://h/o/..", "https://h/o/a b", "ssh://git@h/o/r", "/o/r"] { assert_eq!(foptionaltReadRepository(sAddress), None, "{sAddress}"); }
    }

    #[test]
    fn fnReadTheRemoteOfEachService() {
        let fjsonRead = |jsonRemotes: Value, sService: &str| foptionaljsonReadRemote(&json!({"dictRemotes":jsonRemotes, "sZenodoService":"zenodo"}), sService, S_CONFIG).unwrap();
        assert_eq!(fjsonRead(Value::Null, "github"), Some(json!({"sOwner":"o", "sRepo":"r"})));
        assert_eq!(fjsonRead(json!({"github":{"sOwner":"a", "sBranch":"b"}}), "github"), Some(json!({"sOwner":"o", "sRepo":"r", "sBranch":"b"})));
        assert_eq!(fjsonRead(json!({"github":{"sOwner":"a", "sRepo":"b"}}), "github"), Some(json!({"sOwner":"a", "sRepo":"b"})));
        assert_eq!(fjsonRead(json!({"zenodo":{"sRecordId":"1"}}), "zenodo"), Some(json!({"sRecordId":"1", "sService":"zenodo"})));
        for sService in ["zenodo", "overleaf", "arxiv"] { assert_eq!(fjsonRead(json!({sService:{}}), sService), None); }
        assert!(foptionaljsonReadRemote(&json!({}), "other", "").unwrap_err().contains("Unsupported"));
        assert!(foptionaljsonReadRemote(&json!({"dictRemotes":{"arxiv":"x"}}), "arxiv", "").is_err());
        assert!(fsExplainMissingRemote("github").contains("Repos panel") && fsExplainMissingRemote("arxiv").contains("the arXiv card"));
    }

    #[test]
    fn fnAskOnlyThePushedRepository() {
        let jsonPushed = json!({"sOwner":"O", "sRepo":"r", "sBranch":"main"});
        assert_eq!(fjsonRequirePushedRemote(&json!({"sOwner":"o", "sRepo":"R", "x":1}), &jsonPushed), Ok(json!({"sOwner":"o", "sRepo":"R", "x":1, "sBranch":"main"})));
        for jsonOther in [json!({"sOwner":"p", "sRepo":"r"}), json!({"sOwner":"o", "sRepo":"q"}), json!({"sOwner":"\u{d6}", "sRepo":"r"}), json!({"sOwner":"o", "sRepo":"r", "sBranch":"dev"})] {
            assert!(fjsonRequirePushedRemote(&jsonOther, &jsonPushed).unwrap_err().contains("(O/r, branch main)"), "{jsonOther}");
        }
        assert_eq!(fjsonRequirePushedRemote(&json!({"sOwner":"o", "sRepo":"r", "sBranch":"dev"}), &json!({"sOwner":"o", "sRepo":"r"})).unwrap()["sBranch"], "dev");
        for jsonNone in [json!({}), Value::Null, json!({"sRepo":"r"}), json!({"sOwner":"o"})] { assert!(fjsonRequirePushedRemote(&json!({"sOwner":"o", "sRepo":"r"}), &jsonNone).unwrap_err().contains("has not pushed"), "{jsonNone}"); }
    }

    #[test]
    fn fnListTheServicesOfAProject() {
        let jsonWorkflow = json!({"dictRemotes":{"zenodo":{"sRecordId":"1"}, "arxiv":"damaged", "overleaf":{}}});
        assert_eq!(flistSelectServices(&jsonWorkflow, S_CONFIG, None), ["github", "zenodo", "arxiv"]);
        assert_eq!(flistSelectServices(&jsonWorkflow, S_CONFIG, Some(&json!({}))), ["zenodo", "arxiv"]);
        assert_eq!(flistSelectServices(&jsonWorkflow, S_CONFIG, Some(&json!({"sOwner":"o", "sRepo":"r"}))), ["github", "zenodo", "arxiv"]);
        assert_eq!(flistSelectServices(&jsonWorkflow, "", None), ["zenodo", "arxiv"]);
        for jsonPushed in [json!("x"), json!({"sOwner":3})] { assert_eq!(flistSelectServices(&jsonWorkflow, S_CONFIG, Some(&jsonPushed)), ["github", "zenodo", "arxiv"]); }
        assert_eq!(flistSelectServices(&json!({"dictRemotes":"damaged"}), "", None), LIST_SERVICES);
        let jsonBranch = json!({"dictRemotes":{"github":{"sOwner":"o", "sRepo":"r", "sBranch":3}}});
        assert_eq!(flistSelectServices(&jsonBranch, "", Some(&json!({"sOwner":"o", "sRepo":"r", "sBranch":"main"}))), ["github"]);
    }
}
