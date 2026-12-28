//! Whether an image still matches the settings in `vaibify.yml` that it was built from.
//!
//! Only the settings that the build uses are hashed. Ports, shared folders, passwords and limits
//! take effect at the next start, so a change of them never asks for a rebuild. An image without
//! a stored hash is older than this check: nothing is known about it, and nothing is reported.

use serde_json::{json, Map, Value};
use vaibify_runtime::journalBridge::fsComputeJournalBytesSha256;

use crate::pythonValues::fsWriteCanonicalJson;

pub(crate) const S_CONFIGURATION_IMAGE_LABEL: &str = "vaibify-configuration-sha256";

const LIST_BAKED_FIELDS: [&str; 12] = [
    "sContainerUser", "sPythonVersion", "sBaseImage", "sWorkspaceRoot", "sPackageManager", "sPipInstallFlags",
    "listRepositories", "listSystemPackages", "listPythonPackages", "listCondaPackages", "listBinaries", "features",
];

const LIST_AGENT_FEATURES: [&str; 8] = [
    "bClaude", "bCodex", "bGemini", "bAntigravity", "bOpenCode", "bCline", "bOpenHands", "bPi",
];

/// Hash the settings that the build uses. A setting that is absent is left out, so that an image
/// made before a new setting existed does not look changed.
pub(crate) fn fsHashConfiguration(jsonConfiguration: &Value) -> Result<String, String> {
    let dictBaked: Map<String, Value> = LIST_BAKED_FIELDS.iter()
        .filter_map(|sField| Some(((*sField).to_owned(), jsonConfiguration.get(*sField)?.clone())))
        .collect();
    Ok(fsComputeJournalBytesSha256(fsWriteCanonicalJson(&Value::Object(dictBaked))?.as_bytes()))
}

/// Compare the settings with the hash stored on an image. `bConfigurationChanged` is null when
/// the image has no hash or there are no settings: that is no difference, only no knowledge.
pub(crate) fn fjsonCompareWithImage(sStamped: &str, optionaljsonConfiguration: Option<&Value>) -> Result<Value, String> {
    let sCurrent = match optionaljsonConfiguration {
        Some(jsonConfiguration) if !sStamped.is_empty() => fsHashConfiguration(jsonConfiguration)?,
        _ => return Ok(json!({"bConfigurationChanged": null, "sStampedFingerprint": sStamped, "sCurrentFingerprint": ""})),
    };
    Ok(json!({"bConfigurationChanged": sStamped != sCurrent, "sStampedFingerprint": sStamped, "sCurrentFingerprint": sCurrent}))
}

/// Compare the settings with the image of an author, whose hash covers the author's settings.
/// The coding agents are left out: vaibify adds them on top of that image by itself.
pub(crate) fn fjsonCompareWithObtainedImage(
    sStamped: &str, optionaljsonConfiguration: Option<&Value>, optionaljsonAuthor: Option<&Value>,
) -> Result<Value, String> {
    let (Some(jsonConfiguration), Some(jsonAuthor)) = (optionaljsonConfiguration, optionaljsonAuthor)
        else { return fjsonCompareWithImage(sStamped, None) };
    let mut jsonAdjusted = jsonConfiguration.clone();
    let dictFeatures = jsonAdjusted.get_mut("features").and_then(Value::as_object_mut).ok_or("the settings hold no features")?;
    for sAgent in LIST_AGENT_FEATURES {
        for sField in [sAgent.to_owned(), format!("{sAgent}AutoUpdate")] {
            let jsonValue = jsonAuthor["features"].get(&sField)
                .ok_or_else(|| format!("the author's settings do not say whether {sField} is on"))?;
            dictFeatures.insert(sField, jsonValue.clone());
        }
    }
    fjsonCompareWithImage(sStamped, Some(&jsonAdjusted))
}

/// Tell the user that settings are not in effect yet, and what to do.
pub(crate) fn flistDescribeDrift(jsonComparison: &Value) -> Vec<&'static str> {
    if jsonComparison["bConfigurationChanged"] != true { return Vec::new(); }
    vec![
        "The environment's settings (its packages, repositories, Python version or features) changed after this \
         container was built, so those changes are not in effect yet.",
        "To apply them, open Admin \u{2192} Environments and choose Rebuild from the \u{22ee} menu on this \
         environment's tile; the container restarts on the new build when it finishes.",
        "If this project is already verified, the rebuild changes its environment: afterwards open Project \u{2192} \
         Artifacts \u{2192} Environment snapshot, click Regenerate now, and verify again.",
        "Ports, shared folders, passwords and memory limits never need a rebuild: they take effect the next time \
         the container starts.",
    ]
}

/// Tell the user that the author's image differs from the settings. Never advise a rebuild here:
/// it would replace the environment that the published results were made in.
pub(crate) fn flistDescribeObtainedDrift(jsonComparison: &Value) -> Vec<&'static str> {
    if jsonComparison["bConfigurationChanged"] != true { return Vec::new(); }
    vec![
        "This container runs the author's pinned environment image. The environment's settings (its packages, \
         repositories, Python version or features) differ from the ones that image was built from; the coding \
         agents vaibify added on top of it are left out of this comparison.",
        "The pinned image, not those settings, defines this environment: the differences are not in effect here, \
         and the image is the environment the published results are pinned to.",
        "Do not rebuild to apply them. A rebuild replaces the author's environment with a new one, and results \
         from it would no longer be a reproduction in the environment that produced the published ones.",
    ]
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fjsonCreateSettings() -> Value {
        let mut dictFeatures = Map::new();
        for sAgent in LIST_AGENT_FEATURES {
            dictFeatures.insert(sAgent.to_owned(), json!(false));
            dictFeatures.insert(format!("{sAgent}AutoUpdate"), json!(true));
        }
        dictFeatures.insert("bLatex".to_owned(), json!(true));
        json!({"sPythonVersion": "3.12", "listSystemPackages": ["gcc", "make"], "features": dictFeatures, "listPorts": []})
    }

    #[test]
    fn fnAskForARebuildOnlyWhenTheBuildWouldDiffer() {
        let jsonBefore = fjsonCreateSettings();
        let sBefore = fsHashConfiguration(&jsonBefore).unwrap();
        let mut jsonAfter = jsonBefore.clone();
        jsonAfter["listPorts"] = json!([{"iHostPort": 8888}]);
        let jsonSame = fjsonCompareWithImage(&sBefore, Some(&jsonAfter)).unwrap();
        assert_eq!(jsonSame["bConfigurationChanged"], false);
        assert!(flistDescribeDrift(&jsonSame).is_empty());
        jsonAfter["listSystemPackages"] = json!(["make", "gcc"]);
        let jsonChanged = fjsonCompareWithImage(&sBefore, Some(&jsonAfter)).unwrap();
        assert_eq!(jsonChanged["bConfigurationChanged"], true);
        assert!(flistDescribeDrift(&jsonChanged)[1].contains("choose Rebuild"));
    }

    #[test]
    fn fnReportNothingAboutAnImageWithoutAHash() {
        let jsonUnknown = fjsonCompareWithImage("", Some(&fjsonCreateSettings())).unwrap();
        assert!(jsonUnknown["bConfigurationChanged"].is_null());
        assert!(flistDescribeDrift(&jsonUnknown).is_empty() && flistDescribeObtainedDrift(&jsonUnknown).is_empty());
    }

    #[test]
    fn fnLeaveTheAgentsOutForTheImageOfAnAuthor() {
        let jsonAuthor = fjsonCreateSettings();
        let sStamped = fsHashConfiguration(&jsonAuthor).unwrap();
        let mut jsonReader = jsonAuthor.clone();
        jsonReader["features"]["bClaude"] = json!(true);
        jsonReader["features"]["bPiAutoUpdate"] = json!(false);
        let fjsonCompare = |jsonOne: &Value, optionaljsonOther: Option<&Value>| fjsonCompareWithObtainedImage(&sStamped, Some(jsonOne), optionaljsonOther).unwrap();
        assert_eq!(fjsonCompare(&jsonReader, Some(&jsonAuthor))["bConfigurationChanged"], false);
        assert!(fjsonCompare(&jsonReader, None)["bConfigurationChanged"].is_null());
        jsonReader["features"]["bLatex"] = json!(false);
        let jsonChanged = fjsonCompare(&jsonReader, Some(&jsonAuthor));
        assert!(flistDescribeObtainedDrift(&jsonChanged)[2].starts_with("Do not rebuild"));
    }
}
