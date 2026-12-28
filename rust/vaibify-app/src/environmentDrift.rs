//! Say whether a new build of the environment is the one that a project's results came
//! from, and whether vaibify's own recipe can explain the change. What is not known is
//! never shown as a change.
#![forbid(unsafe_code)]

use serde_json::{json, Value};

/// Compare the recorded image with the one just built. `bEnvironmentChanged` is null when
/// either of them is unknown.
pub(crate) fn fjsonCompareEnvironments(sPinnedDigest: &str, sPinnedRecipe: &str, sBuiltDigest: &str, sBuiltRecipe: &str) -> Value {
    let bRecipesKnown = !sPinnedRecipe.is_empty() && !sBuiltRecipe.is_empty();
    let (jsonChanged, sCause) = if sPinnedDigest.is_empty() || sBuiltDigest.is_empty() { (Value::Null, "undetermined") }
        else if sPinnedDigest == sBuiltDigest { (json!(false), "unchanged") }
        else if !bRecipesKnown { (json!(true), "undetermined") }
        else if sPinnedRecipe == sBuiltRecipe { (json!(true), "outside-the-recipe") }
        else { (json!(true), "recipe-changed") };
    json!({"sPinnedDigest":sPinnedDigest, "sBuiltDigest":sBuiltDigest, "sPinnedRecipe":sPinnedRecipe, "sBuiltRecipe":sBuiltRecipe, "bEnvironmentChanged":jsonChanged, "sCause":sCause})
}

/// Explain a changed environment, line by line. There is nothing to say unless it is
/// known to have changed.
pub(crate) fn flistDescribeChange(jsonComparison: &Value) -> Vec<String> {
    if jsonComparison["bEnvironmentChanged"] != true { return Vec::new(); }
    let fsShow = |sField: &str| jsonComparison[sField].as_str().filter(|sDigest| !sDigest.is_empty()).unwrap_or("(none)").to_string();
    let sCause = match jsonComparison["sCause"].as_str() {
        Some("outside-the-recipe") => "The build recipe did NOT change, so this difference came from outside vaibify: the Linux distribution rotated a package out of its archive and the rebuild resolved a different one.",
        Some("recipe-changed") => "The build recipe changed too — a vaibify upgrade or an edit to vaibify.yml. The environment moved because you moved it.",
        _ => "Whether the build recipe also changed could not be determined; one of the images predates recipe fingerprinting.",
    };
    vec!["The environment changed. The image you just built is not the one this project's recorded results were produced in.".into(), String::new(),
        format!("  recorded: {}", fsShow("sPinnedDigest")), format!("  built now: {}", fsShow("sBuiltDigest")), String::new(), sCause.into(), String::new(),
        "Results already committed are unaffected — they are pinned to the recorded image by digest, and reproducing published work pulls that image rather than rebuilding.".into(),
        "New results produced from here on were computed in a different environment than the old ones. Re-run and re-verify before comparing them, or the manifest will report the difference as a divergence.".into()]
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnBlameOnlyWhatIsKnown() {
        for (tInputs, jsonChanged, sCause, iLines) in [
            (("", "r", "b", "r"), Value::Null, "undetermined", 0), (("a", "r", "", "r"), Value::Null, "undetermined", 0), (("a", "r", "a", "s"), json!(false), "unchanged", 0),
            (("a", "r", "b", "r"), json!(true), "outside-the-recipe", 9), (("a", "r", "b", "s"), json!(true), "recipe-changed", 9), (("a", "", "b", ""), json!(true), "undetermined", 9), (("a", "r", "b", ""), json!(true), "undetermined", 9),
        ] {
            let jsonComparison = fjsonCompareEnvironments(tInputs.0, tInputs.1, tInputs.2, tInputs.3);
            assert_eq!((&jsonComparison["bEnvironmentChanged"], jsonComparison["sCause"].as_str()), (&jsonChanged, Some(sCause)), "{tInputs:?}");
            let saLines = flistDescribeChange(&jsonComparison);
            assert_eq!(saLines.len(), iLines, "{tInputs:?}");
            if iLines > 0 { assert_eq!((saLines[2].as_str(), saLines[3].as_str(), saLines[5].contains("NOT")), ("  recorded: a", "  built now: b", sCause == "outside-the-recipe")); }
        }
        assert!(flistDescribeChange(&json!({"bEnvironmentChanged":"yes"})).is_empty());
    }
}
