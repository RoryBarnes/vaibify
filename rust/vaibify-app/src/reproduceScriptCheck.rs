//! Whether a stranger could run the project's `reproduce.sh`, and whether the
//! archived rebuild record covers the archived files. Nothing here opens a file.
#![forbid(unsafe_code)]

use std::collections::BTreeMap;
use serde_json::Value;
use crate::pythonCharacters::foptionaliReadDecimalDigit;

const S_SCRIPT_PATH: &str = "reproduce.sh";
const S_ASSESSOR_PATH: &str = ".vaibify/rerunAssessment.py";

/// Find each `{<opening><name>.<rest>}`, reading left to right without overlap.
fn flistFindReferences(sText: &str, sOpening: &str, fbMayName: fn(char) -> bool) -> Vec<String> {
    let mut saFound = Vec::new();
    let mut sLeft = sText;
    while let Some(iStart) = sLeft.find(sOpening) {
        let sToken = &sLeft[iStart..];
        let sNamed = &sToken[sOpening.len()..];
        let sRest = sNamed.trim_start_matches(fbMayName);
        let bNamed = sRest.len() < sNamed.len() && !sNamed.starts_with('-');
        let optionaliEnd = sRest.strip_prefix('.').and_then(|sStem| sStem.find('}')).filter(|iLength| bNamed && *iLength > 0);
        let iTaken = optionaliEnd.map_or(sOpening.len(), |iLength| sToken.len() - sRest.len() + iLength + 2);
        if optionaliEnd.is_some() { saFound.push(sToken[..iTaken].to_string()); }
        sLeft = &sToken[iTaken..];
    }
    saFound
}

/// List the names in a script that vaibify should have replaced with a path or
/// a number. Other braces are ordinary shell and are left alone.
pub(crate) fn flistFindUnresolvedNames(sScript: &str) -> Vec<String> {
    let mut saFound = flistFindReferences(sScript, "{Step", |sCharacter| foptionaliReadDecimalDigit(u32::from(sCharacter)).is_some());
    saFound.extend(flistFindReferences(sScript, "{step:", |sCharacter| matches!(sCharacter, 'a'..='z' | '0'..='9' | '-')));
    saFound.extend(["{sPlotDirectory}", "{sRepoRoot}", "{iNumberOfCores}", "{sFigureType}"].into_iter().filter(|sName| sScript.contains(sName)).map(String::from));
    saFound
}

/// Report whether `reproduce.sh` exists, can run, and is listed in the manifest
/// with the program that grades its results. Pass no manifest if it is missing
/// or malformed. This does not say that the script is up to date.
pub(crate) fn fbCanRunReproduceScript(optionalsScript: Option<&str>, bHasAssessor: bool, optionaldictManifest: Option<&BTreeMap<String, String>>) -> bool {
    bHasAssessor && optionalsScript.is_some_and(|sScript| flistFindUnresolvedNames(sScript).is_empty())
        && optionaldictManifest.is_some_and(|dictManifest| dictManifest.contains_key(S_SCRIPT_PATH) && dictManifest.contains_key(S_ASSESSOR_PATH))
}

/// Read whether the rebuild record in the Zenodo archive covers the archived
/// manifest. `None` means that nobody has looked, which never counts as covered.
pub(crate) fn foptionalbReadArchivedCoverage(jsonZenodoStatus: &Value) -> Option<bool> {
    jsonZenodoStatus["dictArchivedAttestation"].as_object().map(|dictArchived| dictArchived.get("bCoversArchivedManifest") == Some(&Value::Bool(true)))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn fnFindOnlyVaibifysOwnNames() {
        for (sScript, saExpected) in [
            ("awk '{print $1}' {} {other} {Step} {step:.a} {step:-a.b} {Step1.} {stepx:a.b}", &[][..]), ("cat {Step2.out} {step:a-1.b.c}", &["{Step2.out}", "{step:a-1.b.c}"]),
            ("{step:a.b} {Step\u{663}.x}", &["{Step\u{663}.x}", "{step:a.b}"]), ("{Step1.{step:a.b}", &["{Step1.{step:a.b}", "{step:a.b}"]), ("{Step1{Step2.a\nb}", &["{Step2.a\nb}"]),
            ("{step:A.b} {Step1.x", &[]), ("{sFigureType}{sRepoRoot}{sRepoRoot}", &["{sRepoRoot}", "{sFigureType}"]), ("{sPlotDirectory }{iNumberOfCores}", &["{iNumberOfCores}"]), ("{sPlotDirectory}", &["{sPlotDirectory}"]),
        ] {
            assert_eq!(flistFindUnresolvedNames(sScript), saExpected, "{sScript}");
        }
    }

    #[test]
    fn fnRequireAScriptThatIsListedAndCanRun() {
        let fdictList = |saPaths: &[&str]| -> BTreeMap<String, String> { saPaths.iter().map(|sPath| (sPath.to_string(), "0".to_string())).collect() };
        let dictBoth = fdictList(&["reproduce.sh", ".vaibify/rerunAssessment.py"]);
        assert!(fbCanRunReproduceScript(Some("ls"), true, Some(&dictBoth)));
        assert!(!fbCanRunReproduceScript(None, true, Some(&dictBoth)));
        assert!(!fbCanRunReproduceScript(Some("ls"), false, Some(&dictBoth)));
        assert!(!fbCanRunReproduceScript(Some("ls"), true, None));
        assert!(!fbCanRunReproduceScript(Some("ls {sRepoRoot}"), true, Some(&dictBoth)));
        for sOnly in ["reproduce.sh", ".vaibify/rerunAssessment.py"] {
            assert!(!fbCanRunReproduceScript(Some("ls"), true, Some(&fdictList(&[sOnly]))), "{sOnly}");
        }
    }

    #[test]
    fn fnKeepNobodyLookedApartFromNotCovered() {
        for (jsonStatus, optionalbExpected) in [
            (json!({"dictArchivedAttestation":{"bCoversArchivedManifest":true}}), Some(true)), (json!({"dictArchivedAttestation":{"bCoversArchivedManifest":1}}), Some(false)), (json!({"dictArchivedAttestation":{}}), Some(false)),
            (json!({"dictArchivedAttestation":null}), None), (json!({"dictArchivedAttestation":true}), None), (json!({}), None), (Value::Null, None),
        ] {
            assert_eq!(foptionalbReadArchivedCoverage(&jsonStatus), optionalbExpected, "{jsonStatus}");
        }
    }
}
