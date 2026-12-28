//! How a container may run an image that vaibify did not build. Such an image brings a program
//! that starts first, and a user it runs as, which its author chose. Whether that program may be
//! root, and may read the user's stored logins, is for the user to decide. The page and the
//! command line ask with the words that stand here, but the guard is `frecordDecideLaunch`: it
//! refuses an image that no answer covers, so nobody can skip the question by not showing it.
//!
//! An answer holds for one image, by its id. It can also name the image that the author pinned,
//! since what the user trusts is the author's code. It then holds for the image that was obtained
//! for that pin, and for the one vaibify made from it, as the origin record on this computer says.
//! What an image says about itself is no evidence for that. Its label counts only where the project
//! records no other source: vaibify puts it on what it builds, but whoever copies an image copies it too.
#![forbid(unsafe_code)]

use serde_json::{json, Value};

use crate::pythonValues::{fsReadLooseText, fsRepresentPythonText};

pub(crate) const S_RESTRICTED: &str = "restricted";
pub(crate) const S_AS_BUILT: &str = "as-built";
pub(crate) const S_INSPECT: &str = "inspect";
/// The mode of an image that vaibify built itself. It is no answer that a user can give.
const S_BUILT: &str = "built";
const LIST_CHOICES: [&str; 3] = [S_RESTRICTED, S_AS_BUILT, S_INSPECT];
const S_RECIPE_LABEL: &str = "vaibify-recipe-sha256";
/// Tools that vaibify adds to every image. They are not named as an addition.
const S_TOOLS_OVERLAY: &str = "tools";

/// How a container may be started.
#[derive(Debug, PartialEq)]
pub(crate) struct LaunchPosture { pub(crate) sMode: &'static str, pub(crate) bWithCredentials: bool, pub(crate) sImageDigest: String }

/// Why no container is started. Only a missing answer can be mended by asking the user.
#[derive(Debug, PartialEq)]
pub(crate) enum ImageTrustError { UnknownImage(String), AnswerMissing(String), InspectOnly(String), InvalidChoice(String) }

/// Give the words for the three answers and for the box about stored logins.
pub(crate) fn fjsonDescribeChoices() -> Value {
    json!({
        "listOptions": [
            {"sChoice": S_RESTRICTED, "sLabel": "Run it restricted", "sSummary": "Safer. The image's own startup is not run.", "listDetailLines": [
                "The image's own entrypoint is not run. The container starts with the same idle entrypoint the disposable verification lane uses, \
                    as the unprivileged container user, with all capabilities dropped and no-new-privileges set. It never runs as root.",
                "Safer: code in the image cannot act as root inside the container.",
                "Risk: images that expect root or their own entrypoint may fail to start, or behave differently (file ownership, HOME, paths).",
                "Reproducibility: outputs may differ from the author's for reasons unrelated to the science, so a Level 3 comparison can diverge.",
                "If the container fails to start, vaibify says so plainly and lets you choose another option. It never retries silently.",
            ]},
            {"sChoice": S_AS_BUILT, "sLabel": "Run it as its author built it", "sSummary": "Most faithful. The image's own startup runs.", "listDetailLines": [
                "The image's own entrypoint runs as its author wrote it. vaibify starts it the way it starts its own images: as root, with the \
                    capabilities the entrypoint needs, so an entrypoint that drops to its own USER can do so.",
                "Most faithful to the original environment.",
                "Risk: whatever the entrypoint does runs with that authority inside the container. Container isolation still holds: no host mounts \
                    beyond the workspace and the mounts you configured, and the network follows the project's setting.",
            ]},
            {"sChoice": S_INSPECT, "sLabel": "Inspect only", "sSummary": "No persistent project. Nothing is kept.", "listDetailLines": [
                "No persistent project is created. The image runs only in the disposable verification lane: restricted, no credentials, network off.",
                "You can rerun and compare outputs, but you cannot develop in it.",
                "Nothing persists.",
            ]},
        ],
        "dictCredentials": {
            "sLabel": "Make my stored credentials (GitHub, Zenodo, Overleaf, agent logins) available inside this container",
            "sSummary": "Off by default. The image's code can read them.",
            "listDetailLines": [
                "Which credentials: the secrets configured for this project (mounted read-only under /run/secrets), the credentials volume that holds \
                    the container keyring, and the agent bridge that lets an in-container agent call back to vaibify.",
                "How they are delivered: attached when the container is created. Every process in the container can read them, including the image's own code.",
                "Leave this unchecked unless you trust the image's author. Unchecked, none of them are attached.",
                "Disabled under Inspect only, which never has credentials.",
            ],
        },
        "sRestrictedDocumentationUrl": "https://github.com/RoryBarnes/vaibify/blob/main/docs/security.md#restricted-mode-compatibility-contract",
    })
}

fn fsRequireChoice(sChoice: &str) -> Result<&'static str, ImageTrustError> {
    LIST_CHOICES.into_iter().find(|sKnown| *sKnown == sChoice).ok_or_else(|| ImageTrustError::InvalidChoice(
        format!("{} is not an image-trust choice; the choices are {}", fsRepresentPythonText(sChoice), LIST_CHOICES.join(", "))))
}

/// Whether vaibify's own build of the image is established. A project that records another source has
/// somebody else's image, also when the record is damaged and when the image carries vaibify's label,
/// because the label travels with it. "No project" must not stand for a list that could not be read.
pub(crate) fn fbWasBuiltHere(jsonProject: &Value, jsonImage: &Value) -> bool {
    let bNoOtherSource = match &jsonProject["dictImageSource"] { Value::Null => true, Value::Object(dictSource) => dictSource.is_empty(), _ => false };
    bNoOtherSource && !fsReadLooseText(&jsonImage["dictLabels"][S_RECIPE_LABEL]).is_empty()
}

/// Make the record of an answer. Who only inspects an image never shares logins with it.
pub(crate) fn fjsonCreateAnswer(sImageDigest: &str, sPinnedImage: &str, sChoice: &str, bWithCredentials: bool, sNow: &str) -> Result<Value, ImageTrustError> {
    let sChoice = fsRequireChoice(sChoice)?;
    Ok(json!({"sImageDigest": sImageDigest, "sPinnedImageReference": sPinnedImage, "sChoice": sChoice,
        "bWithCredentials": bWithCredentials && sChoice != S_INSPECT, "sRecordedIso": sNow}))
}

/// Make the record of an answer to a question that was shown. It names the author's pin too, if
/// the image belongs to it, so that other agents on the same image raise no new question.
pub(crate) fn fjsonAnswerQuestion(jsonQuestion: &Value, sChoice: &str, bWithCredentials: bool, sNow: &str) -> Result<Value, ImageTrustError> {
    let sPinnedImage = if jsonQuestion["bDigestMatchesRecordedDeposit"] == true { fsReadLooseText(&jsonQuestion["sPinnedImageReference"]) } else { String::new() };
    fjsonCreateAnswer(&fsReadLooseText(&jsonQuestion["sImageDigest"]), &sPinnedImage, sChoice, bWithCredentials, sNow)
}

/// Whether the origin record names this image, as obtained or as made from the obtained one.
fn fbIsRecorded(jsonOrigin: &Value, sImageDigest: &str) -> bool {
    !sImageDigest.is_empty() && ["sBaseImageId", "sRunningImageId"].iter().any(|sField| jsonOrigin[*sField] == sImageDigest)
}

/// Whether an answer was given for exactly this image.
pub(crate) fn fbCoversImage(jsonAnswer: &Value, jsonImage: &Value, jsonOrigin: &Value) -> bool {
    let sImageDigest = fsReadLooseText(&jsonImage["sId"]);
    if sImageDigest.is_empty() { return false; }
    let sPinnedImage = fsReadLooseText(&jsonAnswer["sPinnedImageReference"]);
    jsonAnswer["sImageDigest"] == sImageDigest.as_str()
        || (!sPinnedImage.is_empty() && jsonOrigin["sPinnedImageReference"] == sPinnedImage.as_str() && fbIsRecorded(jsonOrigin, &sImageDigest))
}

/// Decide how a container may be started from an image, or refuse. Every start asks here.
pub(crate) fn frecordDecideLaunch(jsonProject: &Value, jsonImage: &Value, sName: &str, jsonOrigin: &Value) -> Result<LaunchPosture, ImageTrustError> {
    let sImageDigest = fsReadLooseText(&jsonImage["sId"]);
    if sImageDigest.is_empty() {
        return Err(ImageTrustError::UnknownImage(format!("vaibify could not inspect the image for '{sName}', so it cannot establish who built it and will not \
            start a container from it. Check that Docker is running and that the image exists locally; build or obtain it first.")));
    }
    if fbWasBuiltHere(jsonProject, jsonImage) { return Ok(LaunchPosture { sMode: S_BUILT, bWithCredentials: true, sImageDigest }); }
    let jsonAnswer = &jsonProject["dictImageTrust"];
    if !fbCoversImage(jsonAnswer, jsonImage, jsonOrigin) {
        return Err(ImageTrustError::AnswerMissing(format!("'{sName}' would run an image vaibify did not build ({sImageDigest}), and you have not yet chosen how it \
            may run. Choose in the dashboard, or pass --image-trust {{restricted,as-built,inspect}} (and --with-credentials if its code may read \
            your stored credentials) to vaibify start.")));
    }
    let sMode = fsRequireChoice(&fsReadLooseText(&jsonAnswer["sChoice"]))?;
    if sMode == S_INSPECT {
        return Err(ImageTrustError::InspectOnly(format!("'{sName}' is set to Inspect only, so no persistent container is created from its image. Rerun it in the \
            verification lane, or change the choice to run it restricted or as its author built it.")));
    }
    Ok(LaunchPosture { sMode, bWithCredentials: jsonAnswer["bWithCredentials"] == true, sImageDigest })
}

/// Name what vaibify put on top of the obtained image. Without a list of what the author's image
/// already held, that is not known, and the words say so.
fn fsDescribeAdditions(jsonProject: &Value, jsonOrigin: &Value) -> String {
    let Some(listAuthor) = jsonProject["dictImageSource"]["listAuthorOverlays"].as_array() else { return "agent overlays (which ones is not recorded)".into() };
    let listAdded: Vec<&str> = jsonOrigin["listResolvedOverlays"].as_array().into_iter().flatten()
        .filter(|jsonOverlay| !listAuthor.contains(jsonOverlay) && **jsonOverlay != S_TOOLS_OVERLAY).filter_map(Value::as_str).collect();
    if listAdded.is_empty() { "none recorded".into() } else { listAdded.join(", ") }
}

/// Say where an image came from. What is known of the obtained image is never said of the one
/// that vaibify made from it, and an image that the record does not name has no known origin.
fn fjsonDescribeProvenance(jsonProject: &Value, sImageDigest: &str, jsonOrigin: &Value) -> Value {
    let sBase = fsReadLooseText(&jsonOrigin["sBaseImageId"]);
    let sObtainedFrom = ["sObtainedFrom", "sVersionDoi", "sPinnedImageReference"].iter().map(|sField| fsReadLooseText(&jsonOrigin[*sField]))
        .find(|sText| !sText.is_empty()).unwrap_or_else(|| "unknown".into());
    let listRows = if sBase.is_empty() || !fbIsRecorded(jsonOrigin, sImageDigest) {
        vec![("Obtained from", "unknown".into()), ("Matches the deposit's recorded digest", "no record to compare against".into())]
    } else if sImageDigest == sBase {
        vec![("Obtained from", sObtainedFrom), ("Matches the deposit's recorded digest", "yes".into())]
    } else {
        vec![("Built by", "vaibify, on the base image below".into()), ("Added by vaibify", fsDescribeAdditions(jsonProject, jsonOrigin)), ("Base image", sBase),
            ("Base obtained from", sObtainedFrom), ("Base matches the deposit's recorded digest", "yes".into())]
    };
    listRows.into_iter().map(|(sLabel, sValue): (&str, String)| json!({"sLabel": sLabel, "sValue": sValue})).collect()
}

/// Build the question that the page and the command line both show.
pub(crate) fn fjsonCreateQuestion(jsonProject: &Value, jsonImage: &Value, jsonOrigin: &Value) -> Value {
    let sImageDigest = fsReadLooseText(&jsonImage["sId"]);
    let jsonAnswer = &jsonProject["dictImageTrust"];
    let mut jsonQuestion = fjsonDescribeChoices();
    jsonQuestion["bBuiltByVaibify"] = json!(fbWasBuiltHere(jsonProject, jsonImage));
    jsonQuestion["iSizeBytes"] = json!(jsonImage["iSizeBytes"].as_u64().unwrap_or(0));
    jsonQuestion["sDeclaredUser"] = json!(fsReadLooseText(&jsonImage["sUser"]));
    jsonQuestion["listDeclaredEntrypoint"] = if jsonImage["listEntrypoint"].is_array() { jsonImage["listEntrypoint"].clone() } else { json!([]) };
    jsonQuestion["listProvenanceRows"] = fjsonDescribeProvenance(jsonProject, &sImageDigest, jsonOrigin);
    jsonQuestion["sPinnedImageReference"] = json!(fsReadLooseText(&jsonOrigin["sPinnedImageReference"]));
    jsonQuestion["bDigestMatchesRecordedDeposit"] = json!(fbIsRecorded(jsonOrigin, &sImageDigest));
    jsonQuestion["dictCurrentAnswer"] = if jsonAnswer.is_object() { jsonAnswer.clone() } else { json!({}) };
    jsonQuestion["bAnswerCoversImage"] = json!(fbCoversImage(jsonAnswer, jsonImage, jsonOrigin));
    jsonQuestion["sImageDigest"] = json!(sImageDigest);
    jsonQuestion
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fjsonMakeImage(sId: &str) -> Value { json!({"sId": sId, "dictLabels": {}}) }

    fn fjsonMakeAnswer(sDigest: &str, sPinned: &str, sChoice: &str) -> Value {
        json!({"dictImageSource": {"sSource": "archive"}, "dictImageTrust": fjsonCreateAnswer(sDigest, sPinned, sChoice, true, "now").unwrap()})
    }

    #[test]
    fn fnStartNoForeignImageWithoutAnAnswer() {
        let jsonLabelled = json!({"sId": "one", "dictLabels": {"vaibify-recipe-sha256": "x"}});
        let frecordDecide = |jsonProject: &Value, jsonImage: &Value| frecordDecideLaunch(jsonProject, jsonImage, "p", &Value::Null);
        assert_eq!(frecordDecide(&json!({}), &jsonLabelled), Ok(LaunchPosture { sMode: "built", bWithCredentials: true, sImageDigest: "one".into() }));
        for (jsonProject, jsonImage) in [(json!({}), fjsonMakeImage("one")), (json!({"dictImageSource": {"sSource": "archive"}}), jsonLabelled.clone()), (json!({"dictImageSource": "archive"}), jsonLabelled.clone()),
            (json!({"dictImageSource": {"listAuthorOverlays": []}}), jsonLabelled.clone()), (fjsonMakeAnswer("two", "", "as-built"), fjsonMakeImage("one"))] {
            assert!(matches!(frecordDecide(&jsonProject, &jsonImage), Err(ImageTrustError::AnswerMissing(_))), "{jsonProject}");
        }
        for jsonImage in [Value::Null, json!({}), json!({"sId": "", "dictLabels": {"vaibify-recipe-sha256": "x"}})] {
            assert!(matches!(frecordDecide(&json!({}), &jsonImage), Err(ImageTrustError::UnknownImage(_))), "{jsonImage}");
        }
        assert_eq!(frecordDecide(&fjsonMakeAnswer("one", "", "restricted"), &jsonLabelled), Ok(LaunchPosture { sMode: "restricted", bWithCredentials: true, sImageDigest: "one".into() }));
        assert!(matches!(frecordDecide(&fjsonMakeAnswer("one", "", "inspect"), &jsonLabelled), Err(ImageTrustError::InspectOnly(_))));
    }

    #[test]
    fn fnShareLoginsOnlyOnAPlainYes() {
        for (jsonStored, bExpected) in [(json!(true), true), (json!(false), false), (json!("no"), false), (json!(1), false), (Value::Null, false)] {
            let mut jsonProject = fjsonMakeAnswer("one", "", "as-built");
            jsonProject["dictImageTrust"]["bWithCredentials"] = jsonStored;
            assert_eq!(frecordDecideLaunch(&jsonProject, &fjsonMakeImage("one"), "p", &Value::Null).unwrap().bWithCredentials, bExpected, "{jsonProject}");
        }
        assert_eq!(fjsonCreateAnswer("one", "", "inspect", true, "now").unwrap()["bWithCredentials"], false);
        let mut jsonProject = fjsonMakeAnswer("one", "", "as-built");
        jsonProject["dictImageTrust"]["sChoice"] = json!("built");
        assert!(matches!(frecordDecideLaunch(&jsonProject, &fjsonMakeImage("one"), "p", &Value::Null), Err(ImageTrustError::InvalidChoice(_))));
        assert!(fjsonCreateAnswer("one", "", "built", false, "now").is_err());
    }

    #[test]
    fn fnLetAPinCoverOnlyTheImagesThatWereRecordedForIt() {
        let jsonOrigin = json!({"sPinnedImageReference": "pin", "sBaseImageId": "one", "sRunningImageId": "two"});
        let jsonAnswer = fjsonMakeAnswer("", "pin", "as-built")["dictImageTrust"].clone();
        for (sId, bExpected) in [("one", true), ("two", true), ("three", false), ("", false)] { assert_eq!(fbCoversImage(&jsonAnswer, &fjsonMakeImage(sId), &jsonOrigin), bExpected, "{sId}"); }
        assert!(!fbCoversImage(&jsonAnswer, &fjsonMakeImage("one"), &Value::Null));
        assert!(!fbCoversImage(&fjsonMakeAnswer("", "", "as-built")["dictImageTrust"], &fjsonMakeImage("one"), &json!({"sPinnedImageReference": "", "sBaseImageId": "one"})));
        assert!(!fbCoversImage(&fjsonMakeAnswer("", "other", "as-built")["dictImageTrust"], &fjsonMakeImage("one"), &jsonOrigin));
        for (sId, sPinned) in [("one", "pin"), ("three", "")] {
            let jsonQuestion = fjsonCreateQuestion(&json!({}), &fjsonMakeImage(sId), &jsonOrigin);
            assert_eq!(fjsonAnswerQuestion(&jsonQuestion, "restricted", false, "now").unwrap()["sPinnedImageReference"], sPinned);
        }
    }

    #[test]
    fn fnNeverSayOfAMadeImageWhatHoldsForItsBase() {
        let jsonOrigin = json!({"sPinnedImageReference": "pin", "sBaseImageId": "one", "sRunningImageId": "two", "sVersionDoi": "doi", "listResolvedOverlays": ["claude", "codex", "tools"]});
        let jsonProject = json!({"dictImageSource": {"listAuthorOverlays": ["codex"]}});
        let fsDescribe = |jsonOwner: &Value, sId: &str| fjsonCreateQuestion(jsonOwner, &fjsonMakeImage(sId), &jsonOrigin)["listProvenanceRows"].as_array().unwrap().iter()
            .map(|jsonRow| format!("{}: {}", jsonRow["sLabel"].as_str().unwrap(), jsonRow["sValue"].as_str().unwrap())).collect::<Vec<String>>().join("; ");
        assert_eq!(fsDescribe(&jsonProject, "one"), "Obtained from: doi; Matches the deposit's recorded digest: yes");
        assert_eq!(fsDescribe(&jsonProject, "two"), "Built by: vaibify, on the base image below; Added by vaibify: claude; Base image: one; Base obtained from: doi; Base matches the deposit's recorded digest: yes");
        assert!(fsDescribe(&json!({}), "two").contains("which ones is not recorded"));
        assert_eq!(fsDescribe(&jsonProject, "three"), "Obtained from: unknown; Matches the deposit's recorded digest: no record to compare against");
    }
}
