//! What a whole project must state before Level 3: its Python packages, the
//! programs it runs, and archives that will last. Nothing here opens a file.
//! A value of the wrong type never counts as an answer.
#![forbid(unsafe_code)]

use serde_json::Value;
use vaibify_domain::pythonWhitespace::fbIsPythonWhitespace;
use crate::imageDeposit::{fsClassifyDeposit, fsTrim};
use crate::levelThreeBlockers::flistSplitLines;

pub(crate) const S_NO_PACKAGES: &str = "# vaibify: this project declares no third-party Python dependencies";

/// List what is wrong with the text of the package lock at `sPath`; none means
/// that the file is missing. Only its form is judged: every package needs a
/// recorded hash. A lock that names no package must say that none is needed.
pub(crate) fn flistCheckPackageLock(optionalsLock: Option<&str>, sPath: &str) -> Vec<String> {
    let Some(sLock) = optionalsLock else { return vec![format!("requirements.lock not found at '{sPath}'")] };
    let mut listPackages: Vec<(&str, bool)> = Vec::new();
    let mut bNeedsNone = false;
    for sWithEnd in flistSplitLines(sLock) {
        let sLine = sWithEnd.trim_end_matches(['\n', '\r', '\u{b}', '\u{c}', '\u{1c}', '\u{1d}', '\u{1e}', '\u{85}', '\u{2028}', '\u{2029}']);
        bNeedsNone |= sLine == S_NO_PACKAGES;
        let sTrimmed = fsTrim(sLine);
        if sTrimmed.is_empty() || sTrimmed.starts_with('#') { continue; }
        let bHasHash = sLine.contains("--hash=sha256:");
        match listPackages.last_mut() {
            Some((_, bHashed)) if !sLine.starts_with(sTrimmed.chars().next().unwrap_or_default()) || sTrimmed.starts_with("--hash") => *bHashed |= bHasHash,
            _ => listPackages.push((sTrimmed.split(|sCharacter| fbIsPythonWhitespace(u32::from(sCharacter))).next().unwrap_or_default(), bHasHash)),
        }
    }
    if listPackages.is_empty() && !bNeedsNone {
        return vec![format!("requirements.lock at '{sPath}' contains no dependency entries. If the project needs none, regenerate the reproducibility envelope: vaibify then records that it declares none")];
    }
    listPackages.into_iter().filter(|(_, bHashed)| !bHashed).map(|(sName, _)| format!("Entry '{sName}' has no --hash=sha256: line")).collect()
}

/// Report whether the project says which programs it runs: either that it runs
/// none and lists none, or a list in which each has a path, purpose and version.
pub(crate) fn fbDeclaresPrograms(jsonWorkflow: &Value) -> bool {
    let listPrograms = match &jsonWorkflow["listDeclaredBinaries"] {
        Value::Null => &[][..],
        Value::Array(listPrograms) => listPrograms,
        _ => return false,
    };
    match &jsonWorkflow["bNoStandaloneBinaries"] {
        Value::Bool(true) => listPrograms.is_empty(),
        Value::Bool(false) | Value::Null => !listPrograms.is_empty() && listPrograms.iter().all(|jsonProgram| {
            ["sBinaryPath", "sPurpose", "sExpectedVersion"].iter().all(|sField| jsonProgram[*sField].as_str().is_some_and(|sText| !fsTrim(sText).is_empty()))
        }),
        _ => false,
    }
}

/// Name each archive known to be a Zenodo sandbox deposit, which may be deleted
/// at any time. An empty list does not mean that the archives are permanent.
pub(crate) fn flistFindSandboxArchives(jsonWorkflow: &Value, jsonEnvironment: &Value) -> Vec<&'static str> {
    [(&jsonEnvironment["dictContainer"]["dictImageArchive"], "The environment archive is a Zenodo SANDBOX deposit."),
     (&jsonWorkflow["dictRemotes"]["zenodo"], "This project's Zenodo deposit is a SANDBOX deposit.")]
        .into_iter().filter(|(jsonRecord, _)| fsClassifyDeposit(jsonRecord) == "sandbox").map(|(_, sSentence)| sSentence).collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn fnRequireAHashForEveryPackage() {
        for (sLock, sExpected) in [
            ("a==1 \\\n    --hash=sha256:0\nb==2 --hash=sha256:1\n", ""), ("a==1\n--hash=sha256:0", ""), ("a==1 \\\n    --hash=sha256:0\nb==2\n", "b==2"),
            ("a==1\n# --hash=sha256:0\n", "a==1"), ("a==1\n  # --hash=sha256:0\n", "a==1"), ("a==1 \\\n  --hash=md5:0\nb==2\u{2028}--hash=sha256:1", "a==1"), ("  a==1 ; x\n b", "a==1"), ("# note\n\n--hash=sha256:0", ""),
        ] {
            let saExpected: Vec<String> = sExpected.split_terminator(' ').map(|sName| format!("Entry '{sName}' has no --hash=sha256: line")).collect();
            assert_eq!(flistCheckPackageLock(Some(sLock), "p"), saExpected, "{sLock:?}");
        }
    }

    #[test]
    fn fnTellAnEmptyLockFromOneThatNeedsNothing() {
        assert_eq!(flistCheckPackageLock(None, "/p/requirements.lock"), ["requirements.lock not found at '/p/requirements.lock'"]);
        assert!(flistCheckPackageLock(Some(&format!("# made\r\n{S_NO_PACKAGES}\r\n")), "p").is_empty());
        for sLock in ["", "# made\n", &format!("{S_NO_PACKAGES} \n"), &format!(" {S_NO_PACKAGES}")] {
            assert!(flistCheckPackageLock(Some(sLock), "p")[0].contains("contains no dependency entries"), "{sLock:?}");
        }
        assert_eq!(flistCheckPackageLock(Some(&format!("{S_NO_PACKAGES}\na")), "p"), ["Entry 'a' has no --hash=sha256: line"]);
    }

    #[test]
    fn fnAcceptOnlyAWholeAnswerAboutPrograms() {
        let jsonGood = json!({"sBinaryPath":"/b", "sPurpose":"p", "sExpectedVersion":"1"});
        for (jsonFlag, jsonPrograms, bExpected) in [
            (json!(true), json!([]), true), (json!(true), Value::Null, true), (json!(true), json!([jsonGood]), false), (json!(false), json!([jsonGood]), true), (Value::Null, json!([jsonGood]), true),
            (json!(false), json!([]), false), (Value::Null, Value::Null, false), (json!(1), json!([jsonGood]), false), (json!("no"), json!([]), false), (json!(false), json!({"a":jsonGood}), false),
            (json!(false), json!([jsonGood, {"sBinaryPath":"/b", "sPurpose":" ", "sExpectedVersion":"1"}]), false), (json!(false), json!([{"sBinaryPath":"/b", "sPurpose":"p", "sExpectedVersion":1}]), false),
        ] {
            assert_eq!(fbDeclaresPrograms(&json!({"bNoStandaloneBinaries":jsonFlag, "listDeclaredBinaries":jsonPrograms})), bExpected, "{jsonFlag} {jsonPrograms}");
        }
        assert!(!fbDeclaresPrograms(&Value::Null));
    }

    #[test]
    fn fnNameEachArchiveThatMayBeDeleted() {
        let (jsonTest, jsonReal) = (json!({"sDoi":"10.5072/zenodo.1"}), json!({"sDoi":"10.5281/zenodo.1"}));
        let flistName = |jsonImage: &Value, jsonProject: &Value| flistFindSandboxArchives(&json!({"dictRemotes":{"zenodo":jsonProject}}), &json!({"dictContainer":{"dictImageArchive":jsonImage}}));
        assert_eq!(flistName(&jsonTest, &jsonReal), ["The environment archive is a Zenodo SANDBOX deposit."]);
        assert_eq!(flistName(&jsonReal, &jsonTest), ["This project's Zenodo deposit is a SANDBOX deposit."]);
        assert_eq!(flistName(&jsonTest, &jsonTest).len(), 2);
        assert!(flistName(&jsonReal, &Value::Null).is_empty());
    }
}
