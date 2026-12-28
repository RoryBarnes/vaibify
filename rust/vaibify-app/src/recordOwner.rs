//! Whose claim a repository carries. A clone may hold the manifest and the rebuild record
//! of its author, and vaibify must never write over them as if they were its own.
//! Git answers every question. An answer that is missing or unclear is an error, never
//! "mine". Nothing here runs git.
#![forbid(unsafe_code)]

use std::collections::BTreeSet;
use serde_json::{json, Value};

/// Ask git one question: its exit code and what it printed, or why it could not be asked.
fn ftAskTrimmed(ftAskGit: &impl Fn(&[&str]) -> Result<(i64, String), String>, saArguments: &[&str]) -> Result<(i64, String), String> {
    let (iExit, sPrinted) = ftAskGit(saArguments)?;
    Ok((iExit, sPrinted.trim().to_string()))
}

/// Report whether the repository has a commit. A folder that is no repository is an error.
fn fbHasCommit(ftAskGit: &impl Fn(&[&str]) -> Result<(i64, String), String>) -> Result<bool, String> {
    if ftAskTrimmed(ftAskGit, &["rev-parse", "--verify", "--quiet", "HEAD"])?.0 == 0 { return Ok(true); }
    let (iExit, sInside) = ftAskTrimmed(ftAskGit, &["rev-parse", "--is-inside-work-tree"])?;
    if iExit == 0 && sInside == "true" { return Ok(false); }
    Err(format!("the repository that would receive the record could not be read by git (exit {iExit})"))
}

/// Report whether the last commit holds this file.
pub(crate) fn fbIsCommitted(ftAskGit: &impl Fn(&[&str]) -> Result<(i64, String), String>, sPath: &str) -> Result<bool, String> {
    if !fbHasCommit(ftAskGit)? { return Ok(false); }
    let (iExit, sListed) = ftAskTrimmed(ftAskGit, &["ls-tree", "--name-only", "HEAD", "--", sPath])?;
    if iExit != 0 { return Err(format!("git could not list HEAD to see whether {sPath} is tracked (exit {iExit})")); }
    Ok(!sListed.is_empty())
}

/// Report whether somebody else last committed this file. A file that was never committed
/// is nobody else's. A repository that names no user counts as another person's, because
/// nothing says that the two are the same.
pub(crate) fn fbIsFromAnother(ftAskGit: &impl Fn(&[&str]) -> Result<(i64, String), String>, sPath: &str) -> Result<bool, String> {
    if !fbIsCommitted(ftAskGit, sPath)? { return Ok(false); }
    let (iExit, sCommitter) = ftAskTrimmed(ftAskGit, &["log", "-1", "--format=%ce", "--", sPath])?;
    if iExit != 0 || sCommitter.is_empty() { return Err(format!("{sPath} is tracked at HEAD but git could not say who committed it (exit {iExit})")); }
    let (iExit, sOwn) = ftAskTrimmed(ftAskGit, &["config", "user.email"])?;
    match iExit {
        0 => Ok(sOwn.is_empty() || sCommitter.to_lowercase() != sOwn.to_lowercase()),
        1 => Ok(true),
        _ => Err(format!("git could not read the receiving identity (exit {iExit})")),
    }
}

/// Report whether this file differs from the last commit. A file that was never committed
/// has nothing to differ from.
pub(crate) fn fbDiffersFromCommit(ftAskGit: &impl Fn(&[&str]) -> Result<(i64, String), String>, sPath: &str) -> Result<bool, String> {
    if !fbIsCommitted(ftAskGit, sPath)? { return Ok(false); }
    match ftAskTrimmed(ftAskGit, &["diff", "--quiet", "HEAD", "--", sPath])?.0 {
        0 => Ok(false),
        1 => Ok(true),
        iExit => Err(format!("git could not compare {sPath} with HEAD (exit {iExit})")),
    }
}

/// Say whose file this is, for the dashboard. Only "own" lets vaibify write it unasked.
pub(crate) fn fsDescribeOwner(ftAskGit: &impl Fn(&[&str]) -> Result<(i64, String), String>, sPath: &str) -> &'static str {
    match fbIsFromAnother(ftAskGit, sPath) { Ok(false) => "own", Ok(true) => "foreign", Err(_) => "undetermined" }
}

/// Say which commit the project is at, and which files differ from it or are new to it.
/// Read this before a rebuild copies the project. Unless git answers every question the
/// baseline is unknown, and never reads as a project without changes.
pub(crate) fn fjsonReadBaseline(ftAskGit: &impl Fn(&[&str]) -> Result<(i64, String), String>) -> Value {
    let foptionalsAsk = |saArguments: &[&str]| ftAskGit(saArguments).ok().filter(|tReply| tReply.0 == 0).map(|tReply| tReply.1);
    let optionalsHead = foptionalsAsk(&["rev-parse", "--verify", "--quiet", "HEAD"]).map(|sHead| sHead.trim().to_string()).filter(|sHead| !sHead.is_empty());
    let optionalsChanged = foptionalsAsk(&["-c", "core.quotepath=off", "diff", "--name-only", "HEAD"]);
    let optionalsNew = foptionalsAsk(&["-c", "core.quotepath=off", "ls-files", "--others", "--exclude-standard"]);
    let (Some(sHead), Some(sChanged), Some(sNew)) = (optionalsHead, optionalsChanged, optionalsNew) else {
        return json!({"sResolvedCommit":"", "listPathsDifferingFromBaseline":null, "bBaselineKnown":false});
    };
    let setPaths: BTreeSet<&str> = sChanged.split('\n').chain(sNew.split('\n')).filter(|sPath| !sPath.is_empty()).collect();
    json!({"sResolvedCommit":sHead, "listPathsDifferingFromBaseline":setPaths, "bBaselineKnown":true})
}

#[cfg(test)]
mod tests {
    use super::*;

    const S_FILE: &str = "MANIFEST.sha256";

    /// Every question that may be asked, word for word, after its name in the tests.
    const LIST_QUESTIONS: [(&str, &str); 6] = [
        ("verify", "rev-parse --verify --quiet HEAD"), ("rev-parse", "rev-parse --is-inside-work-tree"), ("ls-tree", "ls-tree --name-only HEAD -- MANIFEST.sha256"),
        ("log", "log -1 --format=%ce -- MANIFEST.sha256"), ("config", "config user.email"), ("diff", "diff --quiet HEAD -- MANIFEST.sha256"),
    ];

    /// Answer git's questions from a table, by name. One that is not listed could not be asked.
    fn ftAnswer(listReplies: &[(&str, i64, &str)], saArguments: &[&str]) -> Result<(i64, String), String> {
        let sAsked = saArguments.join(" ");
        let sQuestion = LIST_QUESTIONS.iter().find(|tKnown| tKnown.1 == sAsked).map_or("", |tKnown| tKnown.0);
        assert_ne!(sQuestion, "", "{sAsked}");
        listReplies.iter().find(|tReply| tReply.0 == sQuestion).map(|tReply| (tReply.1, tReply.2.to_string())).ok_or_else(|| format!("no answer to {sQuestion}"))
    }

    #[test]
    fn fnNameTheOwnerOnlyWhenGitSaysSo() {
        let (tHead, tListed, tCommitter) = (("verify", 0, "abc\n"), ("ls-tree", 0, "MANIFEST.sha256\n"), ("log", 0, "Me@x.org\n"));
        for (listReplies, sExpected) in [
            (vec![tHead, tListed, tCommitter, ("config", 0, "me@X.org\n")], "own"), (vec![tHead, tListed, tCommitter, ("config", 0, "you@x.org\n")], "foreign"), (vec![tHead, tListed, tCommitter, ("config", 1, "")], "foreign"), (vec![tHead, tListed, tCommitter, ("config", 0, " \n")], "foreign"),
            (vec![tHead, tListed, tCommitter, ("config", 128, "")], "undetermined"), (vec![tHead, tListed, tCommitter], "undetermined"), (vec![tHead, tListed, ("log", 0, "\n"), ("config", 0, "me@x.org")], "undetermined"), (vec![tHead, tListed, ("log", 128, "me@x.org"), ("config", 0, "me@x.org")], "undetermined"),
            (vec![tHead, ("ls-tree", 0, "\n")], "own"), (vec![tHead, ("ls-tree", 128, "")], "undetermined"), (vec![("verify", 1, ""), ("rev-parse", 0, "true\n")], "own"), (vec![("verify", 1, ""), ("rev-parse", 0, "false\n")], "undetermined"),
            (vec![("verify", 128, ""), ("rev-parse", 128, "true")], "undetermined"), (vec![("verify", 1, "")], "undetermined"), (vec![], "undetermined"),
        ] { assert_eq!(fsDescribeOwner(&|saArguments: &[&str]| ftAnswer(&listReplies, saArguments), S_FILE), sExpected, "{listReplies:?}"); }
    }

    #[test]
    fn fnReportADifferenceOnlyWhenGitSaysSo() {
        let (tHead, tListed) = (("verify", 0, "abc"), ("ls-tree", 0, S_FILE));
        for (listReplies, optionalbExpected) in [
            (vec![tHead, tListed, ("diff", 0, "")], Some(false)), (vec![tHead, tListed, ("diff", 1, "")], Some(true)), (vec![tHead, tListed, ("diff", 128, "")], None), (vec![tHead, tListed], None), (vec![tHead, ("ls-tree", 0, "")], Some(false)), (vec![tHead, ("ls-tree", 1, "")], None),
        ] { assert_eq!(fbDiffersFromCommit(&|saArguments: &[&str]| ftAnswer(&listReplies, saArguments), S_FILE).ok(), optionalbExpected, "{listReplies:?}"); }
    }

    #[test]
    fn fnNeverCallAnUnknownBaselineClean() {
        let fjsonRead = |listReplies: [(i64, &str); 3]| fjsonReadBaseline(&|saArguments: &[&str]| {
            let iQuestion = ["rev-parse --verify --quiet HEAD", "-c core.quotepath=off diff --name-only HEAD", "-c core.quotepath=off ls-files --others --exclude-standard"].iter().position(|sKnown| *sKnown == saArguments.join(" ")).unwrap();
            if listReplies[iQuestion].0 < 0 { Err("no git".into()) } else { Ok((listReplies[iQuestion].0, listReplies[iQuestion].1.to_string())) }
        });
        assert_eq!(fjsonRead([(0, "abc\n"), (0, "b\na\n"), (0, "c d\na\n")]), json!({"sResolvedCommit":"abc", "listPathsDifferingFromBaseline":["a", "b", "c d"], "bBaselineKnown":true}));
        assert_eq!(fjsonRead([(0, "abc\n"), (0, ""), (0, "")])["listPathsDifferingFromBaseline"], json!([]));
        for iQuestion in 0..3 {
            for tReply in [(-1, ""), (1, "x"), (128, "")] {
                let mut listReplies = [(0, "abc\n"), (0, ""), (0, "")];
                listReplies[iQuestion] = tReply;
                assert_eq!(fjsonRead(listReplies), json!({"sResolvedCommit":"", "listPathsDifferingFromBaseline":null, "bBaselineKnown":false}), "{iQuestion} {tReply:?}");
            }
        }
        assert_eq!(fjsonRead([(0, "\n"), (0, ""), (0, "")])["bBaselineKnown"], false);
    }
}
