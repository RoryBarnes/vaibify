//! Which image a Level 3 rebuild runs, where the copy of the project lands in its temporary
//! container, and what the result says about both. The rebuild must use the published image,
//! never the container that the user has open: only then does it show what a reader will get.
#![forbid(unsafe_code)]

use serde_json::{json, Value};
use vaibify_domain::operationJournal::PythonString;
use vaibify_runtime::workflowPlanning::fsNormalizePosixPathText;
use crate::imageDeposit::{fbIsBlank, fbIsContentHash, fsTrim};
use crate::pythonCharacters::fsQuotePythonString;
use crate::rerunOutcome::fjsonDescribeUnrun;
use crate::rerunStart::foptionalsLocateWorkflow;

fn fsQuote(sText: &str) -> String { fsQuotePythonString(&PythonString::fsCreateFromUnicode(sText)) }

/// Read the image that the environment names by its content. A name that can be moved to
/// another image, such as `latest`, is refused.
pub(crate) fn fsRequirePinnedImage(jsonEnvironment: &Value) -> Result<&str, String> {
    let sImage = [&jsonEnvironment["dictContainer"]["sImageDigest"], &jsonEnvironment["sImageDigest"]].into_iter().find(|jsonImage| !fbIsBlank(jsonImage)).and_then(|jsonImage| jsonImage.as_str())
        .ok_or("environment.json pins no container image digest, so no shadow container can be built from it. Regenerate the environment snapshot before attesting at tier 5.")?;
    let bNamesContent = fbIsContentHash(sImage) || sImage.rsplit_once('@').is_some_and(|(sName, sHash)| {
        fbIsContentHash(sHash) && sName.starts_with(|sCharacter| char::is_ascii_alphanumeric(&sCharacter)) && sName.bytes().all(|iByte| iByte.is_ascii_alphanumeric() || b"._-/:".contains(&iByte))
    });
    if !bNamesContent {
        return Err(format!("environment.json records {} as the container image, which is a tag, not a content digest. A tag can be repointed without anything changing, so a shadow built from it would attest an environment nobody pinned. Regenerate the environment snapshot before attesting at tier 5.", fsQuote(sImage)));
    }
    Ok(sImage)
}

/// Place the copy of the project, and its workflow file, in the temporary container.
pub(crate) fn ftPlaceCopy(sProject: &str, sWorkflowPath: &str) -> Result<(String, String), String> {
    let sRoot = fsNormalizePosixPathText(sProject);
    let sName = sRoot.rsplit('/').next().unwrap_or_default();
    if !sRoot.starts_with('/') || sName.is_empty() { return Err(format!("The project repository path {} is not an absolute container directory, so its shadow copy cannot be placed.", fsQuote(sProject))); }
    let sInside = foptionalsLocateWorkflow(sWorkflowPath, &sRoot)
        .ok_or_else(|| format!("The workflow file {} lies outside its project repository {}, so the shadow copy would not contain it.", fsQuote(sWorkflowPath), fsQuote(sProject)))?;
    Ok((format!("/shadow/{sName}"), format!("/shadow/{sName}/{sInside}")))
}

/// Give the record of how an image was obtained, but only if it is about the published one.
pub(crate) fn foptionaljsonFindOrigin<'a>(jsonOrigin: &'a Value, sPinned: &str) -> Option<&'a Value> {
    (!sPinned.is_empty() && jsonOrigin["sPinnedImageReference"] == sPinned && !fbIsBlank(&jsonOrigin["sBaseImageId"])).then_some(jsonOrigin)
}

/// Name the platform for a processor as Docker does. Nothing stays nothing: it is never the
/// processor of this computer.
pub(crate) fn fsNamePlatform(sProcessor: &str) -> String {
    let sBare = fsTrim(sProcessor).to_lowercase();
    if sBare.is_empty() || sBare.starts_with("linux/") { sBare } else { format!("linux/{sBare}") }
}

/// Describe what ran the project's own rebuild: which image, obtained how, for which
/// processor, with which date, starting when.
pub(crate) fn fjsonDescribeMaking(jsonResult: &Value, sPinned: &str, optionaljsonOrigin: Option<&Value>, sProcessor: &str) -> Value {
    let fsRead = |sField: &str| optionaljsonOrigin.and_then(|jsonOrigin| jsonOrigin[sField].as_str()).unwrap_or_default();
    let (sObtained, sPlatform) = if optionaljsonOrigin.is_some() { (fsRead("sObtainedFrom"), fsRead("sObtainedPlatform").to_string()) } else { ("local", fsNamePlatform(sProcessor)) };
    json!({"sImageReference":sPinned, "sImageDigestPinned":sPinned, "sObtainedFrom":sObtained, "sPlatform":sPlatform, "bEmulated":optionaljsonOrigin.is_some_and(|jsonOrigin| !fbIsBlank(&jsonOrigin["bEmulated"])),
        "iSourceDateEpoch":jsonResult["iSourceDateEpoch"].as_i64().unwrap_or(0), "sRerunStartedIso":jsonResult["sRerunStartedIso"].as_str().unwrap_or_default()})
}

/// Tell the user what to do when this computer does not hold the published image.
pub(crate) fn fsExplainMissingImage(sImage: &str) -> String {
    if fbIsContentHash(sImage) {
        return format!("the image this envelope pins ({sImage}) is a local-only image ID and is no longer on this machine, so no shadow container can be built from it. Rebuild the image, or load it from the archived deposit if this project made one, then re-capture the environment snapshot.");
    }
    format!("the image this envelope pins ({sImage}) is not on this machine and could not be resolved. Pull it ('docker pull {sImage}') and try again; if the pull fails, the registry no longer holds the bytes this project was pinned to.")
}

/// Keep the published commit that was read before the copy, unless the project moved to
/// another commit while it was copied. Then neither commit describes the copy.
pub(crate) fn fjsonKeepBaseline(jsonBefore: &Value, jsonAfter: &Value) -> Value {
    if jsonBefore["sResolvedCommit"] == jsonAfter["sResolvedCommit"] { return jsonBefore.clone(); }
    json!({"sResolvedCommit":"", "listPathsDifferingFromBaseline":null, "bBaselineKnown":false})
}

/// Refuse a rerun in an image that does not hold the locked packages, or whose packages are
/// not known. `jsonAnswer` comes from `lockSatisfaction::fjsonDescribe`.
pub(crate) fn foptionaljsonRefuseUnlockedImage(jsonAnswer: &Value) -> Option<Value> {
    if jsonAnswer["sState"] == "clean" { return None; }
    if jsonAnswer["sState"] != "mismatch" {
        return Some(fjsonDescribeUnrun(&format!("the pinned image's installed packages could not be enumerated ({}), so lock satisfaction cannot be checked — and unverifiable is not satisfied", jsonAnswer["sReason"].as_str().unwrap_or_default())));
    }
    let mut jsonResult = fjsonDescribeUnrun("the pinned image does not satisfy requirements.lock — reproduce.sh would install these before running, so a hermetic rerun of this image would test an environment neither procedure describes. Usually the lock is simply older than the image: regenerate the envelope to rewrite requirements.lock from what the image actually has. Rebuild the image instead only if the LOCK is the version you mean to keep — that downgrades the image to match it.");
    let listMismatches = jsonAnswer["listMismatches"].as_array().cloned().unwrap_or_default();
    if let Some(listReasons) = jsonResult["listDivergedHashes"].as_array_mut() {
        listReasons.extend(listMismatches.iter().take(15).cloned());
        if listMismatches.len() > 15 { listReasons.push(json!(format!("... and {} more", listMismatches.len() - 15))); }
    }
    Some(jsonResult)
}

fn flistNameMissingCommands(jsonErrors: &Value) -> Vec<String> {
    let mut saCommands = Vec::new();
    for sError in jsonErrors.as_array().into_iter().flatten().filter_map(Value::as_str) {
        let Some((_, sRest)) = sError.split_once("command not found: ") else { continue };
        let sCommand = fsTrim(sRest.split(" (in ").next().unwrap_or_default()).to_string();
        if !sCommand.is_empty() && !saCommands.contains(&sCommand) { saCommands.push(sCommand); }
    }
    saCommands
}

/// Say what it means when a command is missing in the published image, beside the original
/// errors: the user's own container may well have it.
pub(crate) fn fnExplainMissingCommands(jsonResult: &mut Value) {
    let saCommands = flistNameMissingCommands(&jsonResult["dictRerunFailure"]["listErrors"]);
    if saCommands.is_empty() { return; }
    jsonResult["dictRerunFailure"]["listCommandsMissingFromImage"] = json!(saCommands);
    jsonResult["dictRerunFailure"]["sImageGapNote"] = json!("These were looked for in the container image your envelope pins, not in the project container you have open. A tool installed into a running container is not part of its image, so nobody reproducing your work would have it. Two things cause this and they need different fixes: the tool is not declared as a dependency, or it IS declared and the pinned image predates the declaration. Check the project's requirements against the image, then rebuild.");
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnStartOnlyAnImageNamedByContent() {
        let sHash = format!("sha256:{}", "a1".repeat(32));
        for sImage in [sHash.clone(), format!("ghcr.io:443/a/b@{sHash}"), format!("b:tag@{sHash}")] {
            assert_eq!(fsRequirePinnedImage(&json!({"dictContainer":{"sImageDigest":sImage}})), Ok(sImage.as_str()));
            assert_eq!(fsRequirePinnedImage(&json!({"dictContainer":{"sImageDigest":""}, "sImageDigest":sImage})), Ok(sImage.as_str()));
        }
        for jsonNone in [json!({}), json!({"dictContainer":{"sImageDigest":3}, "sImageDigest":"a"}), json!({"sImageDigest":3}), Value::Null] { assert!(fsRequirePinnedImage(&jsonNone).unwrap_err().contains("pins no container image digest")); }
        for sImage in ["b:latest".into(), format!("@{sHash}"), format!("-v@{sHash}"), format!("x;id@{sHash}"), format!("é@{sHash}"), format!("a b@{sHash}"), format!("a\n@{sHash}"), format!("b@{sHash}\n"), format!("b@{}", sHash.to_uppercase()), "b@sha256:a1".into()] {
            assert!(fsRequirePinnedImage(&json!({"sImageDigest":sImage})).unwrap_err().contains("which is a tag"), "{sImage}");
        }
    }

    #[test]
    fn fnPlaceTheCopyBesideItsName() {
        assert_eq!(ftPlaceCopy("/workspace/r/", "/workspace/r/.vaibify/w.json"), Ok(("/shadow/r".into(), "/shadow/r/.vaibify/w.json".into())));
        for sProject in ["", "/", "//", "r", "/a/.."] { assert!(ftPlaceCopy(sProject, "/r/w.json").unwrap_err().contains("is not an absolute container directory"), "{sProject}"); }
        for sFile in ["/workspace/rest/w.json", "/workspace/r/../w.json", "/workspace/r", "w.json"] { assert!(ftPlaceCopy("/workspace/r", sFile).unwrap_err().contains("lies outside"), "{sFile}"); }
    }

    #[test]
    fn fnDescribeOnlyThePublishedImage() {
        let jsonOrigin = json!({"sPinnedImageReference":"p", "sBaseImageId":"b", "sObtainedFrom":"archive", "sObtainedPlatform":"linux/arm64", "bEmulated":true});
        assert_eq!(foptionaljsonFindOrigin(&jsonOrigin, "p"), Some(&jsonOrigin));
        for (jsonOther, sPinned) in [(jsonOrigin.clone(), "q"), (json!({"sPinnedImageReference":"p"}), "p"), (json!({"sPinnedImageReference":"", "sBaseImageId":"b"}), ""), (Value::Null, "p")] { assert_eq!(foptionaljsonFindOrigin(&jsonOther, sPinned), None); }
        let jsonResult = json!({"iSourceDateEpoch":7, "sRerunStartedIso":"t"});
        assert_eq!(fjsonDescribeMaking(&jsonResult, "p", Some(&jsonOrigin), "amd64"), json!({"sImageReference":"p", "sImageDigestPinned":"p", "sObtainedFrom":"archive", "sPlatform":"linux/arm64", "bEmulated":true, "iSourceDateEpoch":7, "sRerunStartedIso":"t"}));
        assert_eq!(fjsonDescribeMaking(&json!({}), "p", None, " AMD64"), json!({"sImageReference":"p", "sImageDigestPinned":"p", "sObtainedFrom":"local", "sPlatform":"linux/amd64", "bEmulated":false, "iSourceDateEpoch":0, "sRerunStartedIso":""}));
        assert_eq!((fsNamePlatform(""), fsNamePlatform("linux/arm64")), (String::new(), "linux/arm64".into()));
        assert!(fsExplainMissingImage(&format!("sha256:{}", "a".repeat(64))).contains("local-only") && fsExplainMissingImage("r@sha256:1").contains("docker pull r@sha256:1"));
    }

    #[test]
    fn fnForgetABaselineThatMoved() {
        let jsonBefore = json!({"sResolvedCommit":"a", "bBaselineKnown":true, "listPathsDifferingFromBaseline":["x"]});
        assert_eq!(fjsonKeepBaseline(&jsonBefore, &json!({"sResolvedCommit":"a"})), jsonBefore);
        assert_eq!(fjsonKeepBaseline(&jsonBefore, &json!({"sResolvedCommit":"b"})), json!({"sResolvedCommit":"", "bBaselineKnown":false, "listPathsDifferingFromBaseline":null}));
    }

    #[test]
    fn fnRefuseAnImageThatDiffersFromTheLock() {
        assert_eq!(foptionaljsonRefuseUnlockedImage(&json!({"sState":"clean"})), None);
        for iPackages in [1, 15, 17] {
            let jsonRefused = foptionaljsonRefuseUnlockedImage(&json!({"sState":"mismatch", "listMismatches":vec!["a"; iPackages]})).unwrap();
            let listReasons = jsonRefused["listDivergedHashes"].as_array().unwrap();
            assert_eq!((listReasons.len(), jsonRefused["bRerunAttempted"] == false), (iPackages.min(16) + 1, true));
            assert_eq!(listReasons.last().unwrap() == "... and 2 more", iPackages == 17);
        }
        for jsonUnknown in [json!({"sState":"unknown", "sReason":"the inventory exited 3"}), json!({})] { assert!(foptionaljsonRefuseUnlockedImage(&jsonUnknown).unwrap()["listDivergedHashes"][0].as_str().unwrap().contains("could not be enumerated")); }
    }

    #[test]
    fn fnNameTheMissingCommands() {
        let mut jsonResult = json!({"dictRerunFailure":{"listErrors":["Step 1 (a): command not found: tool (in /r)", "x command not found: tool (in /q)", "other", "command not found: b", "command not found:  (in /r)"]}});
        fnExplainMissingCommands(&mut jsonResult);
        assert_eq!(jsonResult["dictRerunFailure"]["listCommandsMissingFromImage"], json!(["tool", "b"]));
        assert!(jsonResult["dictRerunFailure"]["sImageGapNote"].as_str().unwrap().contains("not in the project container"));
        let mut jsonOther = json!({"dictRerunFailure":{"listErrors":["other"]}});
        fnExplainMissingCommands(&mut jsonOther);
        assert_eq!(jsonOther, json!({"dictRerunFailure":{"listErrors":["other"]}}));
    }
}
