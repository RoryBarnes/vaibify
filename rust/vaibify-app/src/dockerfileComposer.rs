//! Write how an image was built as one Dockerfile. The image comes from a base and a chain of
//! additions, each built on the one before. Here each becomes a stage of one file. The file
//! is a record and no recipe: `reproduce.sh` fetches the image itself.
#![forbid(unsafe_code)]

use crate::dockerContainerRead::fbIsLowercaseHexIdentifier;
use crate::imageDeposit::{fbIsContentHash, fsTrim};
use crate::levelThreeBlockers::flistSplitLines;

const S_MARKER: &str = "# vaibify:generated-image-dockerfile";
const S_ADDITIONS_PREFIX: &str = "#   base + overlays in order: ";
const S_RECIPE_PREFIX: &str = "# vaibify:recipe-sha256=";
const S_BASE_STAGE: &str = "vaibifybase";
pub(crate) const SA_LINE_ENDS: [char; 10] = ['\n', '\r', '\u{b}', '\u{c}', '\u{1c}', '\u{1d}', '\u{1e}', '\u{85}', '\u{2028}', '\u{2029}'];

const S_EXPLANATION: &str = "#
# WHAT THIS FILE IS: a record of how the image was built. Each
# stage below is one step of that chain, in the order it ran.
#
# WHAT IT IS NOT: the reproduction recipe. reproduce.sh runs
# 'docker pull' against the image DIGEST recorded in
# .vaibify/environment.json and never builds from this file.
# Rebuilding from it will NOT reproduce the image byte-for-
# byte -- the apt installs resolve against live archives, which
# the 'allow-unpinned' markers declare rather than hide.
#
# Regenerate it after a rebuild rather than editing it; vaibify
# refuses to overwrite a Dockerfile that lacks the marker on
# the first line, so removing that line makes this file yours.
";

fn flistReadLines(sText: &str) -> Vec<String> { flistSplitLines(sText).into_iter().map(|sLine| sLine.trim_end_matches(SA_LINE_ENDS).to_string()).collect() }

/// Report whether vaibify wrote this Dockerfile, so that it may replace it. Only the first
/// line counts: the user's own file may quote the marker further down. This answers no other
/// question: a check of what a file describes must look for the marker anywhere.
pub(crate) fn fbIsGenerated(sText: &str) -> bool { flistSplitLines(sText).first().is_some_and(|sLine| sLine.trim_end() == S_MARKER) }

/// Give the bytes whose SHA-256 names a recipe. The empty bytes between the parts keep two
/// different chains from giving the same bytes.
pub(crate) fn flistJoinRecipe(sBase: &str, listAdditions: &[(&str, &str)]) -> Vec<u8> {
    let mut baRecipe = sBase.as_bytes().to_vec();
    for sPart in listAdditions.iter().flat_map(|tAddition| [tAddition.0, tAddition.1]) {
        baRecipe.push(0);
        baRecipe.extend(sPart.as_bytes());
    }
    baRecipe
}

/// Read the names of the additions that the header of a generated file gives. This is what
/// the file claims, not a proof. Nothing means that the file does not say.
pub(crate) fn foptionallistReadAdditions(sText: &str) -> Option<Vec<String>> {
    let saLines = flistReadLines(sText);
    let sNames = saLines.iter().find_map(|sLine| sLine.strip_prefix(S_ADDITIONS_PREFIX))?;
    Some(if fsTrim(sNames) == "(none)" { Vec::new() } else { flistSplitNames(sNames) })
}

/// Read the recipe's SHA-256 from a generated file. Empty means that the file does not say.
pub(crate) fn fsReadRecipeHash(sText: &str) -> String {
    flistReadLines(sText).iter().find_map(|sLine| sLine.strip_prefix(S_RECIPE_PREFIX)).map(|sHash| fsTrim(sHash).to_string()).unwrap_or_default()
}

fn flistSplitNames(sNames: &str) -> Vec<String> { sNames.split(',').map(fsTrim).filter(|sName| !sName.is_empty()).map(str::to_string).collect() }

/// Read which additions an image says it holds. vaibify wrote that label in a fixed order, so
/// an unknown name, a repeated one or another order is refused.
pub(crate) fn flistReadImageLabel(sLabel: &str, saKnownOrder: &[&str]) -> Result<Vec<String>, String> {
    let saNames = flistSplitNames(sLabel);
    let saUnknown: Vec<&str> = saNames.iter().map(String::as_str).filter(|sName| !saKnownOrder.contains(sName)).collect();
    if !saUnknown.is_empty() { return Err(format!("the vaibify-overlays label names overlays this vaibify does not know: {}", saUnknown.join(", "))); }
    if saNames.iter().enumerate().any(|(iName, sName)| saNames[..iName].contains(sName)) { return Err("the vaibify-overlays label repeats an overlay name".into()); }
    if !saKnownOrder.iter().filter(|sName| saNames.iter().any(|sFound| sFound == *sName)).eq(saNames.iter()) { return Err("the vaibify-overlays label lists overlays out of the canonical order".into()); }
    Ok(saNames)
}

/// Name the stage of an addition. Docker ignores case there and allows few other signs.
fn fsNameStage(sAddition: &str) -> String {
    let sClean: String = fsTrim(sAddition).to_lowercase().chars().map(|sCharacter| if sCharacter.is_ascii_lowercase() || sCharacter.is_ascii_digit() || "_.-".contains(sCharacter) { sCharacter } else { '-' }).collect();
    format!("stage-{}", if sClean.is_empty() { "overlay" } else { &sClean })
}

/// Split a line into its words, without what follows a `#`.
fn flistReadWords(sLine: &str) -> Vec<String> { sLine.split('#').next().unwrap_or("").split_whitespace().map(str::to_ascii_lowercase).collect() }

/// Give the first `FROM` of the base a stage name. Its other stages keep theirs.
fn fsNameBaseStage(sBase: &str) -> String {
    let mut saLines = flistReadLines(sBase);
    if let Some(sLine) = saLines.iter_mut().find(|sLine| { let saWords = flistReadWords(sLine); saWords.len() == 2 && saWords[0] == "from" }) {
        *sLine = format!("{} AS {S_BASE_STAGE}", sLine.trim_end());
    }
    saLines.join("\n")
}

/// Report whether a line gives the image that an addition starts from its default value.
fn fbSetsStart(sLine: &str) -> bool {
    let saWords = flistReadWords(sLine);
    let saRest: Vec<&str> = saWords.iter().skip(1).map(String::as_str).collect();
    saWords.first().is_some_and(|sWord| sWord == "arg") && match saRest[..] {
        ["base_image", sNext, ..] => sNext.starts_with('='),
        [sSetting, ..] => sSetting.starts_with("base_image="),
        [] => false,
    }
}

/// Let an addition start from the stage before it, and not from an image that is passed in.
fn fsContinueStage(sAddition: &str, sText: &str, sBefore: &str) -> String {
    let mut saLines: Vec<String> = flistReadLines(sText).into_iter().filter(|sLine| !fbSetsStart(sLine)).collect();
    let fbStarts = |sLine: &&mut String| { let saWords = flistReadWords(sLine); saWords.len() == 2 && saWords[0] == "from" && ["$base_image", "${base_image}", "${base_image", "$base_image}"].contains(&saWords[1].as_str()) };
    if let Some(sLine) = saLines.iter_mut().find(fbStarts) { *sLine = format!("FROM {sBefore} AS {}", fsNameStage(sAddition)); }
    let sTitle = format!("\n# ---- overlay: {sAddition} {}\n", "-".repeat(40));
    std::iter::once(sTitle).chain(saLines).collect::<Vec<String>>().join("\n")
}

/// Report whether this names an image by its own hash, alone or in a repository.
fn fbNamesImage(sDigest: &str) -> bool {
    let (sRepository, sHash) = sDigest.rsplit_once('@').unwrap_or(("image", sDigest));
    let fbIsPlain = |iByte: u8| iByte.is_ascii_lowercase() || iByte.is_ascii_digit();
    fbIsContentHash(sHash) && sRepository.bytes().next().is_some_and(fbIsPlain) && sRepository.bytes().all(|iByte| fbIsPlain(iByte) || b"._/:-".contains(&iByte))
}

/// Write the whole chain as one file: a header, the base and each addition in order. An empty
/// digest or recipe hash is left out. The digest comes from a file in the project, so any
/// other text is refused: a line break in it would add an instruction.
pub(crate) fn fsComposeDockerfile(sBase: &str, listAdditions: &[(&str, &str)], sImageDigest: &str, sRecipeHash: &str) -> Result<String, String> {
    if !sImageDigest.is_empty() && !fbNamesImage(sImageDigest) { return Err(format!("The recorded image is not named by its hash: {sImageDigest:?}")); }
    if !sRecipeHash.is_empty() && !fbIsLowercaseHexIdentifier(sRecipeHash, 64) { return Err("The recipe's hash is not a SHA-256".into()); }
    if listAdditions.iter().any(|tAddition| tAddition.0.contains(SA_LINE_ENDS)) { return Err("The name of an addition holds a line break".into()); }
    let sJoined = listAdditions.iter().map(|tAddition| tAddition.0).collect::<Vec<_>>().join(", ");
    let sNames = if sJoined.is_empty() { "(none)" } else { &sJoined };
    let mut sFile = format!("{S_MARKER}\n#\n# Dockerfile for this project's container image,\n# composed by vaibify from the image's own build chain:\n{S_ADDITIONS_PREFIX}{sNames}\n{S_EXPLANATION}");
    if !sImageDigest.is_empty() { sFile.push_str(&format!("#\n# image digest: {sImageDigest}\n")); }
    if !sRecipeHash.is_empty() { sFile.push_str(&format!("{S_RECIPE_PREFIX}{sRecipeHash}\n")); }
    sFile.push('\n');
    sFile.push_str(&fsNameBaseStage(sBase));
    let mut sBefore = S_BASE_STAGE.to_string();
    for (sAddition, sText) in listAdditions {
        sFile.push('\n');
        sFile.push_str(&fsContinueStage(sAddition, sText, &sBefore));
        sBefore = fsNameStage(sAddition);
    }
    Ok(sFile)
}

#[cfg(test)]
mod tests {
    use super::*;

    const LIST_ADDITIONS: [(&str, &str); 2] = [("rLanguage", "ARG BASE_IMAGE=vaibify:latest\nFROM ${BASE_IMAGE}\nRUN one"), ("claude", "arg base_image = x\nFROM $BASE_IMAGE # start\nRUN two\n")];

    #[test]
    fn fnBuildEachStageOnTheOneBefore() {
        let (sDigest, sHash) = (format!("sha256:{}", "a".repeat(64)), "b".repeat(64));
        let sFile = fsComposeDockerfile("# base\nFROM ubuntu@sha256:1\nRUN zero\nFROM scratch\n", &LIST_ADDITIONS, &sDigest, &sHash).unwrap();
        assert!(sFile.ends_with(&format!("\n#\n# image digest: {sDigest}\n# vaibify:recipe-sha256={sHash}\n\n# base\nFROM ubuntu@sha256:1 AS vaibifybase\nRUN zero\nFROM scratch\n\n# ---- overlay: rLanguage {0}\n\nFROM vaibifybase AS stage-rlanguage\nRUN one\n\n# ---- overlay: claude {0}\n\nFROM stage-rlanguage AS stage-claude\nRUN two", "-".repeat(40))), "{sFile}");
        assert!(fbIsGenerated(&sFile) && !fbIsGenerated("FROM ubuntu") && !fbIsGenerated(&format!("FROM ubuntu\n{sFile}")));
        assert_eq!((foptionallistReadAdditions(&sFile), fsReadRecipeHash(&sFile)), (Some(vec!["rLanguage".into(), "claude".into()]), sHash));
        let sBare = fsComposeDockerfile("FROM a", &[], "", "").unwrap();
        assert_eq!((foptionallistReadAdditions(&sBare), fsReadRecipeHash(&sBare), foptionallistReadAdditions("FROM a")), (Some(Vec::new()), String::new(), None));
        assert!(!sBare.contains("image digest"));
    }

    #[test]
    fn fnRefuseTextThatWouldAddAnInstruction() {
        let sHash = "a".repeat(64);
        let fbComposes = |sName: &str, sDigest: &str, sRecipe: &str| fsComposeDockerfile("FROM a", &[(sName, "")], sDigest, sRecipe).is_ok();
        assert!(fbComposes("r", &format!("ghcr.io/a/b@sha256:{sHash}"), &sHash));
        assert!(!fbComposes("r\nRUN x", "", ""));
        assert!(!fbComposes("r", "", &format!("{sHash}\nRUN x")));
        for sDigest in [format!("sha256:{sHash}\nFROM other"), format!("a\nRUN x@sha256:{sHash}"), format!("@sha256:{sHash}"), sHash.clone(), "sha256:abc".into(), format!("sha256:{}", "A".repeat(64))] { assert!(!fbComposes("r", &sDigest, ""), "{sDigest}"); }
    }

    #[test]
    fn fnReplaceOnlyTheSettingOfTheStartImage() {
        for sLine in ["ARG BASE_IMAGE=a", " arg base_image = a", "ARG BASE_IMAGE =a"] { assert!(fbSetsStart(sLine), "{sLine}"); }
        for sLine in ["ARG BASE_ IMAGE=a", "ARG BASE_IMAGE", "ARG BASE_IMAGE_TWO=1", "ARG OTHER BASE_IMAGE=a", "ARG", "RUN BASE_IMAGE=a"] { assert!(!fbSetsStart(sLine), "{sLine}"); }
    }

    #[test]
    fn fnTellTwoChainsApart() {
        assert_eq!(flistJoinRecipe("a", &[("b", "c")]), b"a\0b\0c");
        assert_ne!(flistJoinRecipe("a", &[("b", "c")]), flistJoinRecipe("a", &[("bc", "")]));
    }

    #[test]
    fn fnRefuseALabelThatVaibifyDidNotWrite() {
        let saKnown = ["r", "julia", "claude"];
        assert_eq!(flistReadImageLabel("r, claude", &saKnown).unwrap(), ["r", "claude"]);
        assert!(flistReadImageLabel("", &saKnown).unwrap().is_empty());
        for (sLabel, sReason) in [("r,other", "does not know: other"), ("r,r", "repeats"), ("claude,r", "canonical order")] { assert!(flistReadImageLabel(sLabel, &saKnown).unwrap_err().contains(sReason), "{sLabel}"); }
    }
}
