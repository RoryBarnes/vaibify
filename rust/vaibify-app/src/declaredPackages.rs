//! Compare the Python packages that a project declares with the ones its image was built
//! from. Only names count: a looser version bound does not make an image out of date.
#![forbid(unsafe_code)]

use std::collections::BTreeMap;
use serde_json::{json, Value};
use vaibify_domain::pythonWhitespace::fbIsPythonWhitespace;
use crate::levelThreeBlockers::flistSplitLines;

/// List the requirement lines that name a package. An address or an option of pip has no
/// name to compare, so it is passed over.
fn flistReadRequirements(sText: &str) -> Vec<(String, &str)> {
    flistSplitLines(sText).into_iter().filter_map(|sLine| {
        let sPlain = sLine.split('#').next().unwrap_or("").trim_matches(|sCharacter| fbIsPythonWhitespace(u32::from(sCharacter)));
        if ["://", "@ ", "-e ", "--"].iter().any(|sMark| sPlain.contains(sMark)) || !sPlain.bytes().next().is_some_and(|iByte| iByte.is_ascii_alphanumeric()) { return None; }
        let iEnd = sPlain.bytes().position(|iByte| !iByte.is_ascii_alphanumeric() && !b"._-".contains(&iByte)).unwrap_or(sPlain.len());
        Some((sPlain[..iEnd].to_ascii_lowercase().replace('_', "-"), &sPlain[iEnd..]))
    }).collect()
}

/// List the packages that a requirements text names, each once, in order.
pub(crate) fn flistParseNames(sText: &str) -> Vec<String> {
    let mut saNames: Vec<String> = Vec::new();
    for (sName, _) in flistReadRequirements(sText) { if !saNames.contains(&sName) { saNames.push(sName); } }
    saNames
}

fn fbEndsVersion(iCodepoint: u32) -> bool { iCodepoint == u32::from(';') || iCodepoint == u32::from('\\') || fbIsPythonWhitespace(iCodepoint) }

/// Map each package that is held at one exact version to that version. The first line about
/// a package counts.
pub(crate) fn fdictParseVersions(sText: &str) -> BTreeMap<String, String> {
    let mut dictVersions = BTreeMap::new();
    for (sName, sRest) in flistReadRequirements(sText) {
        let sBound = sRest.strip_prefix('[').and_then(|sExtras| sExtras.split_once(']')).map_or(sRest, |tParts| tParts.1);
        let Some(sPinned) = sBound.strip_prefix("==") else { continue; };
        let sVersion = sPinned.split(|sCharacter| fbEndsVersion(u32::from(sCharacter))).next().unwrap_or("");
        if !sVersion.is_empty() { let _ = dictVersions.entry(sName).or_insert_with(|| sVersion.to_string()); }
    }
    dictVersions
}

/// Say which declared packages the image lacks, and which it has beyond them. When either
/// list is unavailable nothing was checked, and `bChecked` says so.
pub(crate) fn fjsonComparePackages(saDeclared: &[String], optionalsImage: Option<&str>) -> Value {
    let Some(sImage) = optionalsImage.filter(|_| !saDeclared.is_empty()) else {
        return json!({"bChecked":false, "bMatches":true, "listMissingFromImage":[], "listExtraInImage":[]});
    };
    let (saWanted, saBuilt) = (flistParseNames(&saDeclared.join("\n")), flistParseNames(sImage));
    let saMissing: Vec<&String> = saWanted.iter().filter(|sName| !saBuilt.contains(sName)).collect();
    let saExtra: Vec<&String> = saBuilt.iter().filter(|sName| !saWanted.contains(sName)).collect();
    json!({"bChecked":true, "bMatches":saMissing.is_empty() && saExtra.is_empty(), "listMissingFromImage":saMissing, "listExtraInImage":saExtra})
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnReadOnlyLinesThatNameAPackage() {
        let sText = "scipy # see https://x.org\nFoo_Bar>=1 # why\n\n# no\nfoo-bar\n-e ./x\n--hash=1\ngit+https://x.org/a\na @ file\nnumpy[all]==1.2;python_version>'3'\r\nb==2 \\\nc== 3\nd===4\nb==9\n";
        assert_eq!(flistParseNames(sText), ["scipy", "foo-bar", "numpy", "b", "c", "d"]);
        let dictVersions = fdictParseVersions(sText);
        assert_eq!(dictVersions.iter().map(|(sName, sVersion)| format!("{sName} {sVersion}")).collect::<Vec<String>>(), ["b 2", "d =4", "numpy 1.2"]);
    }

    #[test]
    fn fnNeverCallAnUnreadListAMatch() {
        let saDeclared = ["numpy>=1.24".to_string(), "pytest".to_string()];
        assert_eq!(fjsonComparePackages(&saDeclared, Some("numpy>=1.26\nscipy\n")), json!({"bChecked":true, "bMatches":false, "listMissingFromImage":["pytest"], "listExtraInImage":["scipy"]}));
        assert_eq!(fjsonComparePackages(&saDeclared, Some("PyTest\nnumpy"))["bMatches"], true);
        assert_eq!((&fjsonComparePackages(&saDeclared, None)["bChecked"], &fjsonComparePackages(&[], Some("a"))["bChecked"], &fjsonComparePackages(&saDeclared, Some(""))["bChecked"]), (&json!(false), &json!(false), &json!(true)));
    }
}
