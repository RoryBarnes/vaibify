//! Which layers an exported Dockerfile describes, and whether it may replace the Dockerfile in
//! the project. The image itself says which layers it holds; the project's settings are asked
//! only about an image that is older than that label.
#![forbid(unsafe_code)]

use serde_json::Value;
use crate::dockerfileComposer::{fbIsGenerated, flistReadImageLabel};

/// The layers above the base image in the order of a build, each with its file and with the
/// settings that ask for it.
const LIST_LAYERS: [(&str, &str, &[&str]); 18] = [
    ("gpu", "overlays/gpu.dockerfile", &["bGpu"]),
    ("jupyter", "Dockerfile.jupyter", &["bJupyter"]),
    ("rlang", "Dockerfile.rlang", &["bRLanguage"]),
    ("julia", "Dockerfile.julia", &["bJulia"]),
    ("database", "overlays/database.dockerfile", &["bDatabase"]),
    ("dvc", "overlays/dvc.dockerfile", &["bDvc"]),
    ("nestedSampling", "overlays/nestedSampling.dockerfile", &["bNestedSampling"]),
    ("tools", "Dockerfile.tools", &[]),
    ("node", "Dockerfile.node", &["bGemini", "bCline", "bPi"]),
    ("uv", "Dockerfile.uv", &["bOpenHands"]),
    ("claude", "Dockerfile.claude", &["bClaude"]),
    ("codex", "Dockerfile.codex", &["bCodex"]),
    ("gemini", "Dockerfile.gemini", &["bGemini"]),
    ("antigravity", "Dockerfile.antigravity", &["bAntigravity"]),
    ("opencode", "Dockerfile.opencode", &["bOpenCode"]),
    ("cline", "Dockerfile.cline", &["bCline"]),
    ("openhands", "Dockerfile.openhands", &["bOpenHands"]),
    ("pi", "Dockerfile.pi", &["bPi"]),
];

/// Give the file of a layer among those that vaibify is installed with.
pub(crate) fn foptionalsLocateLayer(sName: &str) -> Option<&'static str> { LIST_LAYERS.iter().find(|tLayer| tLayer.0 == sName).map(|tLayer| tLayer.1) }

/// List the layers that the project's settings ask for. The `tools` layer is never among them.
fn flistReadSettings(jsonFeatures: &Value) -> Result<Vec<String>, String> {
    if !jsonFeatures.is_object() { return Err("The features of a project must be an object".into()); }
    let mut saNames = Vec::new();
    for (sName, _, saFields) in LIST_LAYERS {
        for sField in saFields {
            match &jsonFeatures[*sField] {
                Value::Bool(true) if !saNames.iter().any(|sFound| sFound == sName) => saNames.push(sName.to_string()),
                Value::Bool(_) | Value::Null => {}
                _ => return Err(format!("{sField} must be true or false")),
            }
        }
    }
    Ok(saNames)
}

/// List the layers of an image. `jsonLabels` holds all labels of the image, so that a missing
/// one differs from an empty one: that image says that it has no layers. A damaged label is an
/// error, and the settings do not take its place.
pub(crate) fn flistChooseLayers(jsonLabels: &Value, jsonFeatures: &Value) -> Result<Vec<String>, String> {
    if !jsonLabels.is_object() && !jsonLabels.is_null() { return Err("The labels of an image must be an object".into()); }
    match &jsonLabels["vaibify-overlays"] {
        Value::Null => flistReadSettings(jsonFeatures),
        Value::String(sLabel) => flistReadImageLabel(sLabel, &LIST_LAYERS.map(|tLayer| tLayer.0)),
        _ => Err("The vaibify-overlays label must be text".into()),
    }
}

/// Say why the project's Dockerfile must not be replaced, or nothing if it may be written.
/// `optionalresultText` is nothing if there is no such file, and an error if it cannot be read.
pub(crate) fn foptionalsRefuseReplacement(optionalresultText: Option<Result<&str, String>>) -> Option<&'static str> {
    match optionalresultText {
        None => None,
        Some(Ok(sText)) if fbIsGenerated(sText) => None,
        Some(Ok(_)) => Some("The project repository already has a Dockerfile that vaibify did not generate. Refusing to overwrite it — it may be what builds your image. Move or delete it first if you want vaibify's composed copy in its place."),
        Some(Err(_)) => Some("A Dockerfile already exists in the project repository and could not be read to check whether vaibify generated it. Refusing to overwrite it."),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn fnReadTheLayersFromTheImageFirst() {
        let jsonFeatures = json!({"bGemini":true, "bPi":true, "bGpu":true, "bJulia":false});
        assert_eq!(flistChooseLayers(&json!({"vaibify-overlays":"rlang,tools"}), &jsonFeatures).unwrap(), ["rlang", "tools"]);
        assert!(flistChooseLayers(&json!({"vaibify-overlays":""}), &jsonFeatures).unwrap().is_empty());
        for jsonLabels in [Value::Null, json!({}), json!({"other":"x"})] { assert_eq!(flistChooseLayers(&jsonLabels, &jsonFeatures).unwrap(), ["gpu", "node", "gemini", "pi"]); }
        for jsonLabels in [json!({"vaibify-overlays":"tools,rlang"}), json!({"vaibify-overlays":"other"}), json!({"vaibify-overlays":3}), json!([])] { assert!(flistChooseLayers(&jsonLabels, &jsonFeatures).is_err(), "{jsonLabels}"); }
        assert!(flistChooseLayers(&json!({}), &json!({"bGpu":"no"})).is_err() && flistChooseLayers(&json!({}), &Value::Null).is_err());
        assert_eq!((foptionalsLocateLayer("dvc"), foptionalsLocateLayer("other")), (Some("overlays/dvc.dockerfile"), None));
    }

    #[test]
    fn fnReplaceOnlyADockerfileOfVaibify() {
        let sGenerated = crate::dockerfileComposer::fsComposeDockerfile("FROM a AS b\n", &[], "", "").unwrap();
        assert_eq!((foptionalsRefuseReplacement(None), foptionalsRefuseReplacement(Some(Ok(&sGenerated)))), (None, None));
        for sText in ["", "FROM a\n", &format!("# mine\n{sGenerated}")] { assert!(foptionalsRefuseReplacement(Some(Ok(sText))).unwrap().contains("did not generate"), "{sText}"); }
        assert!(foptionalsRefuseReplacement(Some(Err("x".into()))).unwrap().contains("could not be read"));
    }
}
