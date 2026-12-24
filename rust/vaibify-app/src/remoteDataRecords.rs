//! Which pulled files were examined, and whether their marker may be cleared.
//! These readings do not show where a file's bytes came from.
#![forbid(unsafe_code)]

use std::collections::BTreeMap;
use serde_json::Value;
use vaibify_domain::pythonWhitespace::fbIsPythonWhitespace;

/// Map repository paths to digests from one `sha256sum` output. A line that
/// does not name a file under the repository leaves that file unexamined.
pub(crate) fn fdictReadRemoteDataHashes(sOutput: &str, sRepoRoot: &str) -> BTreeMap<String, String> {
    let sPrefix = format!("{}/", sRepoRoot.trim_end_matches('/'));
    let mut dictHashes = BTreeMap::new();
    // These are the characters at which Python's splitlines ends a line.
    let iterLines = sOutput.split(|sCharacter| matches!(sCharacter,
        '\n'..='\r' | '\u{1c}'..='\u{1e}' | '\u{85}' | '\u{2028}' | '\u{2029}'));
    for sLine in iterLines {
        let sLine = sLine.trim_matches(|sCharacter| fbIsPythonWhitespace(u32::from(sCharacter)));
        let Some((sDigest, sPath)) = sLine.split_once(|sCharacter| fbIsPythonWhitespace(u32::from(sCharacter))) else { continue; };
        if sDigest.chars().count() != 64 { continue; }
        if let Some(sRelative) = sPath.trim_start_matches(|sCharacter| fbIsPythonWhitespace(u32::from(sCharacter))).strip_prefix(&sPrefix) {
            let _ = dictHashes.insert(sRelative.to_owned(), sDigest.to_owned());
        }
    }
    dictHashes
}

/// Say why a step's pull marker must stay, or None when it may be cleared.
/// A clear claims complete records, so a missing or malformed outcome keeps it.
pub(crate) fn foptionalsDescribeRetainedMarker(
    iExitCode: i64, saUnexamined: &[String], jsonOutcome: &Value,
) -> Option<String> {
    if iExitCode != 0 {
        return Some(format!("the step exited {iExitCode}; its pulled files may not all be the ones examined"));
    }
    if !saUnexamined.is_empty() {
        return Some(format!("declared files were never examined: {}", saUnexamined.join(", ")));
    }
    if jsonOutcome["bCommitted"] != Value::Bool(true) {
        let sDetail = jsonOutcome["sDetail"].as_str().filter(|sDetail| !sDetail.is_empty());
        return Some(sDetail.unwrap_or("the record merge never committed").to_owned());
    }
    match &jsonOutcome["listRefusals"] {
        Value::Null => None,
        Value::Array(listRefusals) if listRefusals.is_empty() => None,
        Value::Array(listRefusals) => {
            let saReasons: Vec<&str> = listRefusals.iter().map(|jsonRefusal| jsonRefusal["sReason"].as_str().unwrap_or("")).collect();
            Some(format!("records were refused: {}", saReasons.join("; ")))
        }
        _ => Some("the record merge returned an unreadable list of refusals".to_owned()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn fnReadOnlyCompleteDigestsOfFilesInsideTheRepository() {
        let (sFirst, sSecond) = ("a".repeat(64), "b".repeat(64));
        let sOutput = format!("{sFirst}  /repo/data/one file.csv\r\n{sSecond} */repo/two\n{sSecond}  /repository/three\n\
            {}  /repo/short\n\\{sFirst}  /repo/escaped\n{sSecond}\n\n {sSecond}\t/repo/four \u{2028}{sFirst}  /repo/data/five\n\
            {sSecond}  /repo/data/five", "a".repeat(63));
        let dictExpected = BTreeMap::from([("data/one file.csv".to_owned(), sFirst.clone()), ("four".to_owned(), sSecond.clone()),
            ("data/five".to_owned(), sSecond.clone())]);
        assert_eq!(fdictReadRemoteDataHashes(&sOutput, "/repo//"), dictExpected);
        assert_eq!(fdictReadRemoteDataHashes(&format!("{sFirst}  /a"), "/"), BTreeMap::from([("a".to_owned(), sFirst)]));
        assert_eq!(fdictReadRemoteDataHashes("", "/repo"), BTreeMap::new());
    }

    #[test]
    fn fnKeepTheMarkerUnlessEveryRecordCommitted() {
        let jsonCommitted = json!({"bCommitted":true, "listRefusals":[], "sDetail":"ignored"});
        assert_eq!(foptionalsDescribeRetainedMarker(0, &[], &jsonCommitted), None);
        assert_eq!(foptionalsDescribeRetainedMarker(0, &[], &json!({"bCommitted":true})), None);
        let saUnexamined = ["a.csv".to_owned(), "b.csv".to_owned()];
        for (iExitCode, saMissing, jsonOutcome, sReason) in [
            (3, &saUnexamined[..], jsonCommitted.clone(), "the step exited 3; its pulled files may not all be the ones examined"),
            (0, &saUnexamined[..], jsonCommitted, "declared files were never examined: a.csv, b.csv"),
            (0, &[][..], Value::Null, "the record merge never committed"),
            (0, &[][..], json!({"bCommitted":false, "sDetail":""}), "the record merge never committed"),
            (0, &[][..], json!({"bCommitted":1, "sDetail":"no session"}), "no session"),
            (0, &[][..], json!({"bCommitted":true, "listRefusals":[{"sReason":"gone"}, {}, {"sReason":"moved"}]}),
                "records were refused: gone; ; moved"),
            (0, &[][..], json!({"bCommitted":true, "listRefusals":"x"}), "the record merge returned an unreadable list of refusals"),
        ] {
            assert_eq!(foptionalsDescribeRetainedMarker(iExitCode, saMissing, &jsonOutcome).as_deref(), Some(sReason));
        }
    }
}
