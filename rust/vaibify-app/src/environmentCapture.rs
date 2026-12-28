//! Decide what vaibify records about a container's image: which image is the project's
//! environment, by which name it is held, and which earlier deposit still covers it. The
//! caller asks Docker; nothing here does.
#![forbid(unsafe_code)]

use serde_json::{json, Value};
use crate::archiveDepositPlan::foptionaljsonFindPrevious;
use crate::imageDeposit::{fbIsContentHash, fsTrim};
use crate::levelThreeBlockers::flistSplitLines;

/// The coding agents that vaibify can install. What it installs only for their sake, as
/// Node.js, is no agent.
const SA_AGENTS: [&str; 8] = ["claude", "codex", "gemini", "antigravity", "opencode", "cline", "openhands", "pi"];

/// Choose the image that a project's results came from. `sNamed` is the image without agents
/// that the running one says it stands on. Docker must confirm it: `optionalsaNamedLayers` holds
/// its layers, or nothing when Docker no longer has it. An error means that nothing is
/// recorded; to name the running image instead would publish the agents with it.
pub(crate) fn fsChooseEnvironment(sRunning: &str, sNamed: &str, optionalsaNamedLayers: Option<&[&str]>, saRunningLayers: &[&str]) -> Result<String, String> {
    let sNamed = fsTrim(sNamed);
    if sRunning.is_empty() || !fbIsContentHash(sNamed) || sNamed == sRunning { return Ok(sRunning.into()); }
    let Some(saNamedLayers) = optionalsaNamedLayers else {
        return Err(format!("the image this container runs was built on the agent-free environment image {sNamed}, which this Docker no longer holds, so there is no environment to pin. Rebuild the project image and restart the container."));
    };
    if saNamedLayers.is_empty() || !saRunningLayers.starts_with(saNamedLayers) {
        return Err(format!("the image this container runs names {sNamed} as the agent-free environment it was built on, but it is not built on that image. Rebuild the project image and restart the container."));
    }
    Ok(sNamed.into())
}

/// Read the first registry name of an image that holds its content hash, from Docker's list.
fn foptionalsReadRegistryName(sNames: &str) -> Option<&str> {
    let sFirst = fsTrim(fsTrim(sNames).trim_matches(['[', ']'])).split_whitespace().next()?;
    sFirst.contains("@sha256:").then_some(sFirst)
}

/// Name an image by its content: by its registry name if it has one, or by its own hash. An
/// image with neither is recorded as unnamed.
pub(crate) fn fjsonNameImage(sContainer: &str, sImage: &str, sRegistryNames: &str) -> Value {
    if let Some(sName) = foptionalsReadRegistryName(sRegistryNames) { return json!({"sContainerName":sContainer, "sImageDigest":sName, "bLocalImageOnly":false}); }
    let bNamed = fbIsContentHash(sImage);
    json!({"sContainerName":sContainer, "sImageDigest":bNamed.then_some(sImage), "bLocalImageOnly":bNamed})
}

/// List the agents that the running image holds above the environment, from the labels of
/// both. Nothing is recorded unless both labels can be read: an agent inside the environment
/// must not be called one that stands above it.
pub(crate) fn flistNameAgents<'a>(optionalsRunningLabel: Option<&'a str>, optionalsEnvironmentLabel: Option<&str>) -> Vec<&'a str> {
    let (Some(sRunning), Some(sEnvironment)) = (optionalsRunningLabel.map(fsTrim), optionalsEnvironmentLabel.map(fsTrim)) else { return Vec::new(); };
    if [sRunning, sEnvironment].contains(&"<no value>") { return Vec::new(); }
    let saBelow: Vec<&str> = sEnvironment.split(',').collect();
    sRunning.split(',').filter(|sName| SA_AGENTS.contains(sName) && !saBelow.contains(sName)).collect()
}

/// Read the day of the software archive that an image was built from, as eight digits.
/// Empty means that the image does not say.
pub(crate) fn fsReadToolchainDay(sLabel: &str) -> &str {
    Some(fsTrim(sLabel)).filter(|sDay| sDay.len() == 8 && sDay.bytes().all(|iByte| iByte.is_ascii_digit())).unwrap_or("")
}

/// Keep the record of the last deposit when the environment is captured again. It still
/// covers the image only if both the hash and the processor agree. Otherwise only a note of
/// where the earlier image is stays, so that the next deposit can continue that record.
pub(crate) fn fjsonCarryDeposit(jsonPrevious: &Value, jsonFresh: &Value) -> Value {
    let mut jsonCarried = jsonFresh.clone();
    let bSameImage = ["sImageDigest", "sArchitecture"].iter().all(|sField| jsonPrevious[*sField].as_str().is_some_and(|sValue| !sValue.is_empty()) && jsonPrevious[*sField] == jsonFresh[*sField]);
    if bSameImage {
        for sField in ["dictImageArchive", "dictSupersededImageArchive", "dictImageArchiveLineage"].iter().filter(|sField| jsonPrevious[**sField].is_object()) { jsonCarried[*sField] = jsonPrevious[*sField].clone(); }
    } else if let Some(jsonLineage) = foptionaljsonFindPrevious(jsonPrevious) { jsonCarried["dictImageArchiveLineage"] = jsonLineage; }
    jsonCarried
}

/// Report whether two captures describe one environment, so that an unchanged file is not
/// written again. Only the time of writing may differ.
pub(crate) fn fbDescribesSame(jsonExisting: &Value, jsonFresh: &Value) -> bool {
    let foptionaljsonDropTime = |jsonCapture: &Value| { let mut dictFields = jsonCapture.as_object()?.clone(); dictFields.remove("sTimestamp"); Some(dictFields) };
    foptionaljsonDropTime(jsonExisting).is_some_and(|dictExisting| Some(dictExisting) == foptionaljsonDropTime(jsonFresh))
}

/// Compare the recorded image with the one that a container runs. `bPinnedImageIsLive` is null
/// when nobody knows, and when the recorded one is the environment below the agents.
pub(crate) fn fjsonComparePin(sPinned: &str, tLive: (&str, &str), tEnvironment: (&str, &str)) -> Value {
    let sShown = if tLive.0.is_empty() { tLive.1 } else { tLive.0 };
    let mut jsonAnswer = json!({"sPinnedImageDigest":sPinned, "sLiveImageDigest":sShown, "bPinnedImageIsLive":null});
    if sPinned.is_empty() || sShown.is_empty() { return jsonAnswer; }
    if sPinned == tEnvironment.0 || sPinned == tEnvironment.1 {
        if sPinned != tLive.0 && sPinned != tLive.1 {
            jsonAnswer["sRelation"] = json!("derived");
            jsonAnswer["sPinnedBaseImageId"] = json!(tEnvironment.1);
            jsonAnswer["sRunningImageId"] = json!(tLive.1);
            return jsonAnswer;
        }
    }
    jsonAnswer["bPinnedImageIsLive"] = json!(sPinned == tLive.0 || sPinned == tLive.1);
    jsonAnswer
}

/// Read the time of the last commit, which goes into the files that a run writes. Zero means
/// that there is none.
pub(crate) fn fiReadCommitTime(sAnswer: &str) -> i64 { fsTrim(sAnswer).parse().unwrap_or(0) }

/// Give the first line that is not blank from what a program says about its version.
pub(crate) fn foptionalsReadVersion(sText: &str) -> Option<&str> { flistSplitLines(sText).into_iter().map(fsTrim).find(|sLine| !sLine.is_empty()) }

#[cfg(test)]
mod tests {
    use super::*;

    fn fsHash(sDigit: &str) -> String { format!("sha256:{}", sDigit.repeat(64)) }

    #[test]
    fn fnNameNoImageThatDockerCannotConfirm() {
        let (sRunning, sNamed) = (fsHash("a"), fsHash("b"));
        assert_eq!(fsChooseEnvironment(&sRunning, &sNamed, Some(&["1"]), &["1", "2"]).unwrap(), sNamed);
        for sClaim in ["", "<no value>", "vaibify:latest", sRunning.as_str()] { assert_eq!(fsChooseEnvironment(&sRunning, sClaim, None, &[]).unwrap(), sRunning, "{sClaim}"); }
        assert!(fsChooseEnvironment(&sRunning, &sNamed, None, &["1"]).unwrap_err().contains("no longer holds"));
        for saNamed in [&["2"][..], &["1", "2", "3"], &[]] { assert!(fsChooseEnvironment(&sRunning, &sNamed, Some(saNamed), &["1", "2"]).unwrap_err().contains("not built on")); }
    }

    #[test]
    fn fnNameAnImageByItsContent() {
        let sHash = fsHash("a");
        assert_eq!(fjsonNameImage("c", &sHash, "[r/a@sha256:1 r/b@sha256:1]\n"), json!({"sContainerName":"c", "sImageDigest":"r/a@sha256:1", "bLocalImageOnly":false}));
        assert_eq!(fjsonNameImage("c", &sHash, "[]"), json!({"sContainerName":"c", "sImageDigest":sHash, "bLocalImageOnly":true}));
        assert_eq!(fjsonNameImage("c", "vaibify:latest", "[a:latest]"), json!({"sContainerName":"c", "sImageDigest":null, "bLocalImageOnly":false}));
    }

    #[test]
    fn fnNameOnlyTheAgentsAboveTheEnvironment() {
        assert_eq!(flistNameAgents(Some("r,node,claude,pi\n"), Some("r,pi")), ["claude"]);
        for tLabels in [(Some("<no value>"), Some("r")), (Some("claude"), Some("<no value>")), (None, Some("r")), (Some("claude"), None)] { assert!(flistNameAgents(tLabels.0, tLabels.1).is_empty(), "{tLabels:?}"); }
        for (sLabel, sDay) in [(" 20261201\n", "20261201"), ("<no value>", ""), ("2026120x", "")] { assert_eq!(fsReadToolchainDay(sLabel), sDay); }
    }

    #[test]
    fn fnKeepADepositOnlyForTheSameImage() {
        let jsonPrevious = json!({"sImageDigest":"a", "sArchitecture":"arm64", "dictImageArchive":{"sVersionDoi":"d", "sTarballSha256":"t"}, "dictSupersededImageArchive":{"sVersionDoi":"s"}});
        let jsonSame = fjsonCarryDeposit(&jsonPrevious, &json!({"sImageDigest":"a", "sArchitecture":"arm64", "sContainerName":"new"}));
        assert_eq!((&jsonSame["dictImageArchive"]["sTarballSha256"], &jsonSame["dictSupersededImageArchive"]["sVersionDoi"], &jsonSame["sContainerName"]), (&json!("t"), &json!("s"), &json!("new")));
        for jsonFresh in [json!({"sImageDigest":"a", "sArchitecture":"amd64"}), json!({"sImageDigest":"b", "sArchitecture":"arm64"}), json!({"sImageDigest":"a"})] {
            let jsonOther = fjsonCarryDeposit(&jsonPrevious, &jsonFresh);
            assert!(jsonOther["dictImageArchive"].is_null() && jsonOther["dictSupersededImageArchive"].is_null(), "{jsonFresh}");
            assert_eq!(jsonOther["dictImageArchiveLineage"], json!({"sVersionDoi":"d", "sConceptDoi":"", "sZenodoService":""}));
        }
        assert!(fjsonCarryDeposit(&json!({"sImageDigest":"", "sArchitecture":"", "dictImageArchive":{"sVersionDoi":"d"}}), &json!({"sImageDigest":"", "sArchitecture":""}))["dictImageArchive"].is_null());
    }

    #[test]
    fn fnIgnoreOnlyTheTimeOfWriting() {
        assert!(fbDescribesSame(&json!({"a":1, "sTimestamp":"x"}), &json!({"a":1, "sTimestamp":"y"})));
        assert!(!fbDescribesSame(&json!({"a":1}), &json!({"a":1, "b":null})) && !fbDescribesSame(&Value::Null, &Value::Null));
        assert_eq!((fiReadCommitTime("17\n"), fiReadCommitTime("fatal"), foptionalsReadVersion("\n \n v 1 \nx"), foptionalsReadVersion(" ")), (17, 0, Some("v 1"), None));
    }

    #[test]
    fn fnWarnOnlyAboutAnotherImage() {
        for (sPinned, tLive, tEnvironment, jsonLive, bDerived) in [("a", ("r", "a"), ("", ""), json!(true), false), ("e", ("a", "a"), ("r", "e"), json!(null), true), ("b", ("a", "a"), ("r", "e"), json!(false), false), ("", ("a", "a"), ("", ""), json!(null), false), ("b", ("", ""), ("", ""), json!(null), false)] {
            let jsonAnswer = fjsonComparePin(sPinned, tLive, tEnvironment);
            assert_eq!((&jsonAnswer["bPinnedImageIsLive"], jsonAnswer["sRelation"] == "derived"), (&jsonLive, bDerived), "{sPinned}");
        }
    }
}
