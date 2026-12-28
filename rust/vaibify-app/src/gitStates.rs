//! What Git says about the files of a project: which are changed, new or in conflict, and which
//! of the project's own files still need a commit. The caller runs `git status` and passes on
//! what it printed.
#![forbid(unsafe_code)]

use serde_json::{json, Value};
use crate::dockerContainerRead::fbIsLowercaseHexIdentifier;
use crate::imageDeposit::fbIsBlank;

const S_NO_REPOSITORY_MARK: &str = "__VAIBIFY_NOT_REPO__";
const S_HEAD_MARK: &str = "__VAIBIFY_HEAD__\n";
const S_STATUS_MARK: &str = "__VAIBIFY_STATUS__\n";
/// Stands after the answer, so that an answer that was cut off is known by its absence.
const S_END_MARK: &str = "__VAIBIFY_END__\n";
const LIST_OVERLEAF_ENDINGS: [&str; 8] = [".tex", ".pdf", ".png", ".jpg", ".jpeg", ".eps", ".svg", ".bib"];

/// Read a file name as Git prints it. Git quotes a name with an accent, a quotation mark, a
/// backslash or a control character, and writes such bytes as codes. A name that is not UTF-8 stays
/// as Git printed it, so that two such names are never taken for one.
fn fsReadGitName(sPrinted: &str) -> Result<String, String> {
    let fsRefuse = || format!("Git printed a file name that cannot be read: {sPrinted}");
    let Some(sQuoted) = sPrinted.strip_prefix('"') else { return if sPrinted.is_empty() { Err(fsRefuse()) } else { Ok(sPrinted.into()) } };
    let mut iterBytes = sQuoted.strip_suffix('"').ok_or_else(fsRefuse)?.bytes();
    let mut baName = Vec::new();
    while let Some(iByte) = iterBytes.next() {
        if iByte != b'\\' { baName.push(iByte); continue; }
        baName.push(match iterBytes.next().ok_or_else(fsRefuse)? {
            b'a' => 7, b'b' => 8, b't' => 9, b'n' => 10, b'v' => 11, b'f' => 12, b'r' => 13,
            iSame @ (b'"' | b'\\') => iSame,
            iFirst @ b'0'..=b'3' => {
                let mut iCode = iFirst - b'0';
                for _ in 0..2 { iCode = iCode * 8 + iterBytes.next().filter(|iDigit| (b'0'..=b'7').contains(iDigit)).ok_or_else(fsRefuse)?.wrapping_sub(b'0'); }
                iCode
            }
            _ => return Err(fsRefuse()),
        });
    }
    Ok(String::from_utf8(baName).unwrap_or_else(|_| sPrinted.into()))
}

/// Name the state behind the two letters that Git prints for a file: the first compares the
/// staged file with the last commit, the second the file on disk with the staged one.
fn foptionalsNameState(sLetters: &str) -> Option<&'static str> {
    match sLetters.as_bytes() {
        b".." => Some("committed"),
        [_, b'.'] => Some("uncommitted"),
        [_, _] => Some("dirty"),
        _ => None,
    }
}

/// Read one line about a file. Any other line is an error, because it could be the rest of a
/// line that was cut.
fn ftReadFile(sLine: &str) -> Result<(String, &'static str), String> {
    let fsRefuse = || format!("Git printed a line that cannot be read: {sLine}");
    let (iFields, bRenamed, optionalsState) = match sLine.get(..2).ok_or_else(fsRefuse)? {
        "? " => (2, false, Some("untracked")),
        "! " => (2, false, Some("ignored")),
        "1 " => (9, false, None),
        "2 " => (10, true, None),
        "u " => (11, false, Some("conflict")),
        _ => return Err(fsRefuse()),
    };
    let saFields: Vec<&str> = sLine.splitn(iFields, ' ').collect();
    if saFields.len() != iFields { return Err(fsRefuse()); }
    let sLast = saFields[iFields - 1];
    let sName = if bRenamed { sLast.split('\t').next().unwrap_or_default() } else { sLast };
    Ok((fsReadGitName(sName)?, optionalsState.or_else(|| foptionalsNameState(saFields[1])).ok_or_else(fsRefuse)?))
}

/// Read what `git status --porcelain=v2 --branch` printed.
fn fjsonReadStatus(sOutput: &str) -> Result<Value, String> {
    let mut jsonStatus = json!({"sBranch":"", "iAhead":0, "iBehind":0, "dictFileStates":{}});
    for sLine in sOutput.split('\n').filter(|sLine| !sLine.is_empty()) {
        let saWords: Vec<&str> = sLine.split_whitespace().collect();
        match saWords[..] {
            ["#", "branch.head", sName, ..] => if sName != "(detached)" { jsonStatus["sBranch"] = json!(sName); },
            ["#", "branch.ab", sAhead, sBehind, ..] => for (sField, sCount) in [("iAhead", sAhead), ("iBehind", sBehind)] {
                jsonStatus[sField] = json!(sCount.trim_start_matches(['+', '-']).parse::<u64>().map_err(|_| format!("Git printed a line that cannot be read: {sLine}"))?);
            },
            ["#", ..] => {}
            _ => { let (sName, sState) = ftReadFile(sLine)?; jsonStatus["dictFileStates"][sName] = json!(sState); }
        }
    }
    Ok(jsonStatus)
}

/// Read the answer to the three questions, or say why it cannot be used. Git ends well even when
/// it could not look into a folder; it only warns, and then nobody knows what is new in there.
fn fjsonReadAnswer(iExitCode: i64, sOutput: &str, sWarnings: &str) -> Result<Value, String> {
    if iExitCode != 0 { return Err(format!("git status failed: {}", format!("{sOutput}{sWarnings}").trim())); }
    if sOutput.starts_with(S_NO_REPOSITORY_MARK) { return Err("Not a git repository".into()); }
    let optionaltParts = sOutput.strip_suffix(S_END_MARK).and_then(|sWhole| sWhole.split_once(S_STATUS_MARK));
    let (sBefore, sStatus) = optionaltParts.ok_or("git status failed: its answer is incomplete")?;
    if let Some(sWarning) = sWarnings.lines().find(|sLine| sLine.contains("could not open") || sLine.to_lowercase().contains("permission denied")) {
        return Err(format!("git status is incomplete: {}", sWarning.trim()));
    }
    let mut jsonStatus = fjsonReadStatus(sStatus).map_err(|sError| format!("git status failed: {sError}"))?;
    let sHead = sBefore.split_once(S_HEAD_MARK).map_or("", |(_, sHead)| sHead.trim());
    // Before the first commit Git prints the word HEAD instead of a commit.
    jsonStatus["sHeadSha"] = json!(if [40, 64].iter().any(|iLength| fbIsLowercaseHexIdentifier(sHead, *iLength)) { sHead } else { "" });
    Ok(jsonStatus)
}

/// Describe the repository from what the three questions printed: whether it is one, its last
/// commit and its status. `sReason` says why nothing is known; never take that for "no changes".
pub(crate) fn fjsonDescribeRepository(iExitCode: i64, sOutput: &str, sWarnings: &str, sNow: &str) -> Value {
    let resultStatus = fjsonReadAnswer(iExitCode, sOutput, sWarnings);
    let (bIsRepo, sReason) = (resultStatus.is_ok(), resultStatus.as_ref().err().cloned().unwrap_or_default());
    let mut jsonStatus = resultStatus.unwrap_or_else(|_| json!({"sHeadSha":"", "sBranch":"", "iAhead":0, "iBehind":0, "dictFileStates":{}}));
    jsonStatus["bIsRepo"] = json!(bIsRepo);
    jsonStatus["sReason"] = json!(sReason);
    jsonStatus["sRefreshedAt"] = json!(sNow);
    jsonStatus
}

/// Find the state of a file. Git names a new or ignored folder instead of the files in it, and a
/// changed submodule without its files, so any file in one counts as changed. A file that Git
/// does not mention is committed and unchanged, or does not exist.
pub(crate) fn foptionalsFindState<'a>(jsonRepository: &'a Value, sPath: &str) -> Option<&'a str> {
    let dictStates = jsonRepository["dictFileStates"].as_object()?;
    if let Some(jsonState) = dictStates.get(sPath) { return jsonState.as_str(); }
    sPath.match_indices('/').find_map(|(iSlash, _)| dictStates.get(&sPath[..=iSlash]).or_else(|| dictStates.get(&sPath[..iSlash]))?.as_str())
}

/// Find what is recorded about the publishing of a file. Older projects name a file by its
/// place in the container.
pub(crate) fn fjsonFindPublishing<'a>(jsonRecords: &'a Value, sPath: &str, sProjectFolder: &str) -> &'a Value {
    let sInProject = format!("{}/{sPath}", sProjectFolder.trim_end_matches('/'));
    let saNames = [sPath.to_string(), format!("/workspace/{sPath}"), format!("/{sPath}"), if sProjectFolder.is_empty() { String::new() } else { sInProject }];
    saNames.iter().filter(|sName| !sName.is_empty()).find_map(|sName| jsonRecords.get(sName)).unwrap_or(&Value::Null)
}

/// Choose the project's own files that a push to a service concerns: all of them for GitHub,
/// and for the other two the ones that the reader chose.
pub(crate) fn flistChooseForService<'a>(saPaths: &[&'a str], jsonWorkflow: &Value, sService: &str) -> Vec<&'a str> {
    let fbIsChosen = |sPath: &str, sField: &str| !fbIsBlank(&fjsonFindPublishing(&jsonWorkflow["dictSyncStatus"], sPath, jsonWorkflow["sProjectRepoPath"].as_str().unwrap_or_default())[sField]);
    saPaths.iter().copied().filter(|sPath| match sService.to_lowercase().as_str() {
        "overleaf" => sPath.rfind('.').is_some_and(|iDot| LIST_OVERLEAF_ENDINGS.contains(&sPath[iDot..].to_ascii_lowercase().as_str())) && fbIsChosen(sPath, "bOverleaf"),
        "zenodo" => fbIsChosen(sPath, "bZenodo"),
        _ => true,
    }).collect()
}

/// Report which of the project's own files need a commit. A file in conflict is not among them:
/// committing it as it is would publish both versions with the marks between them.
pub(crate) fn fjsonReportUncommitted(jsonRepository: &Value, saPaths: &[&str]) -> Value {
    if jsonRepository["bIsRepo"] != true { return json!({"bIsRepo":false, "listNeedsCommit":[], "iCanonicalCount":0, "sBranch":"", "iAhead":0, "iBehind":0, "sHeadSha":"", "sReason":jsonRepository["sReason"]}); }
    let listNeeds: Vec<Value> = saPaths.iter().filter_map(|sPath| {
        let sState = match foptionalsFindState(jsonRepository, sPath)? { "uncommitted" => "staged-only", "dirty" => "dirty", "untracked" => "untracked", _ => return None };
        Some(json!({"sPath":sPath, "sState":sState}))
    }).collect();
    json!({"bIsRepo":true, "listNeedsCommit":listNeeds, "iCanonicalCount":saPaths.len(), "sBranch":jsonRepository["sBranch"], "iAhead":jsonRepository["iAhead"], "iBehind":jsonRepository["iBehind"], "sHeadSha":jsonRepository["sHeadSha"], "sReason":""})
}

/// List the changed files that stand in the way of a pull or a merge.
pub(crate) fn flistFindObstacles(jsonRepository: &Value) -> Vec<&str> {
    let mut saFound: Vec<&str> = jsonRepository["dictFileStates"].as_object().into_iter().flatten().filter(|(_, jsonState)| matches!(jsonState.as_str(), Some("dirty" | "uncommitted" | "conflict"))).map(|(sPath, _)| sPath.as_str()).collect();
    saFound.sort_unstable();
    saFound
}

#[cfg(test)]
mod tests {
    use super::*;

    const S_COMMIT: &str = "0123456789abcdef0123456789abcdef01234567";

    fn fjsonDescribe(sStatus: &str) -> Value { fjsonDescribeRepository(0, &format!("__VAIBIFY_HEAD__\n{S_COMMIT}\n__VAIBIFY_STATUS__\n{sStatus}__VAIBIFY_END__\n"), "warning: x\n", "now") }

    #[test]
    fn fnReadEveryKindOfLine() {
        let jsonFound = fjsonDescribe("# branch.oid abc\n# branch.head main\n# branch.ab +2 -1\n1 .M N... 1 1 1 a a a b c.txt\n1 A. N... 1 1 1 a a s.txt\n1 AM N... 1 1 1 a a both.txt\n2 R. N... 1 1 1 a a R100 new.txt\told.txt\nu UU N... 1 1 1 1 a a a fight.txt\n? new folder/\n! out/\n");
        assert_eq!(jsonFound["dictFileStates"], json!({"a b c.txt":"dirty", "s.txt":"uncommitted", "both.txt":"dirty", "new.txt":"uncommitted", "fight.txt":"conflict", "new folder/":"untracked", "out/":"ignored"}));
        assert_eq!((&jsonFound["sBranch"], &jsonFound["iAhead"], &jsonFound["iBehind"], &jsonFound["sHeadSha"], &jsonFound["bIsRepo"]), (&json!("main"), &json!(2), &json!(1), &json!(S_COMMIT), &json!(true)));
        assert_eq!(flistFindObstacles(&jsonFound), ["a b c.txt", "both.txt", "fight.txt", "new.txt", "s.txt"]);
        assert_eq!(fjsonDescribe("# branch.head (detached)\n")["sBranch"], "");
    }

    #[test]
    fn fnReadTheNamesThatGitQuotes() {
        let jsonFound = fjsonDescribe("? \"caf\\303\\251.txt\"\n1 .M N... 1 1 1 a a \"q\\\"b\\\\t\\t.txt\"\n2 R. N... 1 1 1 a a R100 \"\\344\\270\\255\"\t\"a\\tb\"\n");
        assert_eq!(jsonFound["dictFileStates"], json!({"caf\u{e9}.txt":"untracked", "q\"b\\t\t.txt":"dirty", "\u{4e2d}":"uncommitted"}));
        for sBad in ["\"open", "\"\\q\"", "\"\\30\"", "\"\\", ""] { assert!(fsReadGitName(sBad).is_err(), "{sBad}"); }
    }

    #[test]
    fn fnSayWhenGitGaveNoAnswer() {
        for (iExitCode, sOutput, sReason) in [(128, "fatal: x\n", "git status failed: fatal: x\nwarning: x"), (0, "__VAIBIFY_NOT_REPO__\n", "Not a git repository"), (0, "__VAIBIFY_HEAD__\nabc\n", "git status failed: its answer is incomplete"), (0, "__VAIBIFY_HEAD__\nabc\n__VAIBIFY_STATUS__\n", "git status failed: its answer is incomplete"), (0, "__VAIBIFY_HEAD__\nabc\n__VAIBIFY_STATUS__\n1 .M N... 1 1 1 a a ca", "git status failed: its answer is incomplete")] {
            let jsonFound = fjsonDescribeRepository(iExitCode, sOutput, "warning: x\n", "now");
            assert_eq!((&jsonFound["bIsRepo"], &jsonFound["sReason"]), (&json!(false), &json!(sReason)));
            assert_eq!(fjsonReportUncommitted(&jsonFound, &["a"])["sReason"], sReason);
        }
        for sBad in ["1 .M N... a\n", "? \"open\n", "# branch.ab +x -1\n", "1\n", "?\n", "warning: x\n", "1 M N... 1 1 1 a a f\n"] { assert_eq!(fjsonDescribe(sBad)["bIsRepo"], false, "{sBad}"); }
    }

    #[test]
    fn fnSayWhenGitCouldNotLook() {
        let sWhole = format!("__VAIBIFY_HEAD__\nHEAD\n__VAIBIFY_STATUS__\n# branch.head main\n{S_END_MARK}");
        for sWarning in ["warning: x\nwarning: could not open directory 'private/': Permission denied\n", "error: open(\"a\"): Permission denied"] { assert!(fjsonDescribeRepository(0, &sWhole, sWarning, "now")["sReason"].as_str().unwrap().starts_with("git status is incomplete: "), "{sWarning}"); }
        let jsonFound = fjsonDescribeRepository(0, &sWhole, "warning: harmless\n", "now");
        assert_eq!((&jsonFound["bIsRepo"], &jsonFound["sHeadSha"], &jsonFound["sBranch"]), (&json!(true), &json!(""), &json!("main")));
    }

    #[test]
    fn fnFindFilesThatGitDoesNotNameItself() {
        let jsonFound = fjsonDescribe("1 .M S.M. 160000 160000 160000 a a sub\n1 .D N... 1 1 1 a a was\n? was/\n1 .M N... 1 1 1 a a \"a\\351\"\n? \"a\\352\"\n");
        for (sPath, sExpected) in [("sub/x.csv", "dirty"), ("sub/a/b", "dirty"), ("was/x", "untracked"), ("\"a\\351\"", "dirty"), ("\"a\\352\"", "untracked")] { assert_eq!(foptionalsFindState(&jsonFound, sPath), Some(sExpected), "{sPath}"); }
        assert_eq!(foptionalsFindState(&jsonFound, "subway/x"), None);
    }

    #[test]
    fn fnListWhatNeedsACommit() {
        let jsonFound = fjsonDescribe("1 .M N... 1 1 1 a a m\n1 A. N... 1 1 1 a a s\nu UU N... 1 1 1 1 a a a f\n? new/\n? d/deep/\n! out/\n");
        let jsonReport = fjsonReportUncommitted(&jsonFound, &["m", "s", "f", "new/a/b", "d/deep/x", "d/other", "out/x", "newer/a", "clean"]);
        assert_eq!(jsonReport["listNeedsCommit"], json!([{"sPath":"m", "sState":"dirty"}, {"sPath":"s", "sState":"staged-only"}, {"sPath":"new/a/b", "sState":"untracked"}, {"sPath":"d/deep/x", "sState":"untracked"}]));
        assert_eq!((&jsonReport["iCanonicalCount"], foptionalsFindState(&jsonFound, "out/x"), foptionalsFindState(&jsonFound, "clean")), (&json!(9), Some("ignored"), None));
    }

    #[test]
    fn fnChooseWhatAServiceGets() {
        let jsonWorkflow = json!({"sProjectRepoPath":"/workspace/P/", "dictSyncStatus":{"a.PDF":{"bOverleaf":true}, "/workspace/b.csv":{"bZenodo":true, "bOverleaf":true}, "/c.tex":{"bOverleaf":1}, "/workspace/P/d.png":{"bZenodo":true}}});
        let saPaths = ["a.PDF", "b.csv", "c.tex", "d.png", "e.pdf"];
        for (sService, saExpected) in [("GitHub", &saPaths[..]), ("", &saPaths[..]), ("Overleaf", &["a.PDF", "c.tex"][..]), ("zenodo", &["b.csv", "d.png"][..])] { assert_eq!(flistChooseForService(&saPaths, &jsonWorkflow, sService), saExpected, "{sService}"); }
        assert!(fjsonFindPublishing(&jsonWorkflow["dictSyncStatus"], "d.png", "").is_null());
    }
}
