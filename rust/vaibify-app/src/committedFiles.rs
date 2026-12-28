//! Find the published files that differ from the last commit, and put the committed ones
//! back. A reader who rebuilds a project may change files that its manifest names. They are
//! put back only in a container's copy, never in a folder on the reader's own computer.
#![forbid(unsafe_code)]

use std::collections::BTreeSet;
use crate::levelThreeBlockers::fdictParseManifest;
use crate::recordOwner::fbIsCommitted;

const S_MANIFEST: &str = "MANIFEST.sha256";

/// How many bytes of paths go into one command. Linux takes about twice as much.
const I_BYTES_PER_COMMAND: usize = 64 * 1024;

/// Ask git something that must succeed.
fn fsAskOrFail(ftAskGit: &impl Fn(&[&str]) -> Result<(i64, String), String>, saArguments: &[&str], sPurpose: &str) -> Result<String, String> {
    match ftAskGit(saArguments).map_err(|sReason| format!("git could not be asked to {sPurpose}: {sReason}"))? {
        (0, sPrinted) => Ok(sPrinted),
        (iExit, _) => Err(format!("git could not {sPurpose} (exit {iExit})")),
    }
}

/// List the files that the committed manifest names, and the manifest itself, when they
/// differ from the commit. The manifest on disk does not count: the reader may have made it
/// anew from their own files. Without a committed manifest there are none.
pub(crate) fn flistFindChanged(ftAskGit: &impl Fn(&[&str]) -> Result<(i64, String), String>) -> Result<Vec<String>, String> {
    if !fbIsCommitted(ftAskGit, S_MANIFEST)? { return Ok(Vec::new()); }
    let sManifest = fsAskOrFail(ftAskGit, &["show", "HEAD:MANIFEST.sha256"], "read the manifest committed at HEAD")?;
    let dictPinned = fdictParseManifest(&sManifest).map_err(|sReason| format!("the manifest at HEAD could not be parsed: {sReason}"))?;
    if dictPinned.keys().any(|sPath| sPath.is_empty() || sPath.ends_with('\r')) { return Err("the manifest at HEAD could not be parsed: it holds an empty name or Windows line ends".into()); }
    let sChanged = fsAskOrFail(ftAskGit, &["diff", "--no-renames", "--name-only", "-z", "HEAD"], "list the files that differ from HEAD")?;
    Ok(sChanged.split('\0').filter(|sPath| *sPath == S_MANIFEST || dictPinned.contains_key(*sPath)).map(str::to_string).collect())
}

/// Split paths into groups that fit one command each, in order. A path that is too long
/// alone still gets a group: git then fails, which is better than leaving it out.
fn flistSplitPaths(saPaths: &[String], iMostBytes: usize) -> Vec<Vec<&str>> {
    let (mut listGroups, mut iUsed): (Vec<Vec<&str>>, usize) = (Vec::new(), 0);
    for sPath in saPaths {
        let iNeeded = sPath.len() + 4;
        match listGroups.last_mut() {
            Some(saGroup) if iUsed + iNeeded <= iMostBytes => { saGroup.push(sPath); iUsed += iNeeded; }
            _ => { listGroups.push(vec![sPath]); iUsed = iNeeded; }
        }
    }
    listGroups
}

/// Refuse when a folder now stands where a file goes back, or a file where a folder goes
/// back. Git would delete what stands there, and it may be the reader's own.
fn fnRefuseToReplaceAFolder(ftAskGit: &impl Fn(&[&str]) -> Result<(i64, String), String>, saRestoring: &[String]) -> Result<(), String> {
    let setFiles: BTreeSet<&str> = saRestoring.iter().map(String::as_str).collect();
    let setFolders: BTreeSet<&str> = saRestoring.iter().flat_map(|sPath| sPath.match_indices('/').map(|tFound| &sPath[..tFound.0])).collect();
    let saAsked: Vec<String> = saRestoring.iter().cloned().chain(setFolders.iter().map(ToString::to_string)).collect();
    for saGroup in flistSplitPaths(&saAsked, I_BYTES_PER_COMMAND) {
        let saArguments = [vec!["--literal-pathspecs", "ls-files", "-z", "--cached", "--others", "--"], saGroup].concat();
        let sPresent = fsAskOrFail(ftAskGit, &saArguments, "list what stands in the way")?;
        let fbIsInTheWay = |sFound: &&str| setFolders.contains(sFound) || sFound.match_indices('/').any(|tFound| setFiles.contains(&sFound[..tFound.0]));
        if let Some(sFound) = sPresent.split('\0').find(fbIsInTheWay) { return Err(format!("{sFound} stands where a committed file goes back, so nothing was restored; move it away first")); }
    }
    Ok(())
}

/// Put back the committed version of these files, in a container's copy only. A file that
/// does not differ any more is left alone, and one that still differs afterwards is an
/// error. The answer lists the files that were put back.
pub(crate) fn flistRestoreChanged(ftAskGit: &impl Fn(&[&str]) -> Result<(i64, String), String>, bOnThisComputer: bool, saWanted: &[String]) -> Result<Vec<String>, String> {
    if bOnThisComputer { return Err("Committed files are restored only inside a container; this repository is a directory on this machine, and restoring there would discard the researcher's own files.".into()); }
    let setChanged: BTreeSet<String> = flistFindChanged(ftAskGit)?.into_iter().collect();
    let saRestoring: Vec<String> = saWanted.iter().filter(|sPath| setChanged.contains(*sPath)).cloned().collect();
    fnRefuseToReplaceAFolder(ftAskGit, &saRestoring)?;
    for saGroup in flistSplitPaths(&saRestoring, I_BYTES_PER_COMMAND) {
        let saArguments = [vec!["--literal-pathspecs", "restore", "--source=HEAD", "--worktree", "--"], saGroup].concat();
        let _ = fsAskOrFail(ftAskGit, &saArguments, "restore the committed files")?;
    }
    let mut saLeft: Vec<String> = flistFindChanged(ftAskGit)?.into_iter().filter(|sPath| saRestoring.contains(sPath)).collect();
    saLeft.sort_unstable();
    if saLeft.is_empty() { Ok(saRestoring) } else { Err(format!("git reported success but these files still differ from the last commit: {}", saLeft.join(", "))) }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::Mutex;

    /// A pretended repository: which files differ, and which question git fails.
    struct GitDouble { sStands: &'static str, lockChanged: Mutex<Vec<String>>, sFails: &'static str, bRestores: bool, lockCommands: Mutex<Vec<String>> }

    fn frecordMakeGit(sFails: &'static str, bRestores: bool) -> GitDouble {
        GitDouble { sStands: "", lockChanged: Mutex::new(["a.csv", "own notes.txt", "é b.png", "MANIFEST.sha256"].map(String::from).to_vec()), sFails, bRestores, lockCommands: Mutex::default() }
    }

    impl GitDouble {
        fn ftAnswer(&self, saArguments: &[&str]) -> Result<(i64, String), String> {
            self.lockCommands.lock().unwrap().push(saArguments.join(" "));
            if !self.sFails.is_empty() && saArguments.contains(&self.sFails) { return Ok((128, String::new())); }
            Ok((0, match saArguments[0] {
                "rev-parse" => "abc\n".into(),
                _ if saArguments[1] == "ls-files" => self.sStands.into(),
                "ls-tree" => "MANIFEST.sha256\n".into(),
                "show" => format!("{0}  a.csv\n{0}  é b.png\n{0}  same.csv\n", "0".repeat(64)),
                "diff" => self.lockChanged.lock().unwrap().iter().map(|sPath| format!("{sPath}\0")).collect(),
                _ => { if self.bRestores { self.lockChanged.lock().unwrap().retain(|sPath| !saArguments[5..].contains(&sPath.as_str())); } String::new() }
            }))
        }
    }

    #[test]
    fn fnFindOnlyPublishedFiles() {
        let recordWorking = frecordMakeGit("", true);
        assert_eq!(flistFindChanged(&|saArguments: &[&str]| recordWorking.ftAnswer(saArguments)).unwrap(), ["a.csv", "é b.png", "MANIFEST.sha256"]);
        for sFails in ["--verify", "ls-tree", "show", "diff"] {
            let recordFailing = frecordMakeGit(sFails, true);
            let resultFound = flistFindChanged(&|saArguments: &[&str]| recordFailing.ftAnswer(saArguments));
            assert!(resultFound.is_err(), "{sFails}");
        }
    }

    #[test]
    fn fnPutBackOnlyWhatStillDiffersInAContainer() {
        let saWanted = ["a.csv", "own notes.txt", "same.csv", "é b.png"].map(String::from);
        let recordWorking = frecordMakeGit("", true);
        let ftAsk = |saArguments: &[&str]| recordWorking.ftAnswer(saArguments);
        assert!(flistRestoreChanged(&ftAsk, true, &saWanted).is_err());
        assert!(recordWorking.lockCommands.lock().unwrap().is_empty());
        assert_eq!(flistRestoreChanged(&ftAsk, false, &saWanted).unwrap(), ["a.csv", "é b.png"]);
        assert_eq!(recordWorking.lockChanged.lock().unwrap().as_slice(), ["own notes.txt", "MANIFEST.sha256"]);
        assert!(recordWorking.lockCommands.lock().unwrap().contains(&"--literal-pathspecs restore --source=HEAD --worktree -- a.csv é b.png".to_string()));
        for recordBroken in [frecordMakeGit("", false), frecordMakeGit("restore", true), frecordMakeGit("ls-files", true)] {
            assert!(flistRestoreChanged(&|saArguments: &[&str]| recordBroken.ftAnswer(saArguments), false, &saWanted).is_err(), "{}", recordBroken.sFails);
        }
    }

    #[test]
    fn fnLeaveNoPathOutOfALongList() {
        let saPaths = ["aaaa", "bb", "é", "cccccccccccccccccccc", "d"].map(String::from);
        assert_eq!(flistSplitPaths(&saPaths, 14), [vec!["aaaa", "bb"], vec!["é"], vec!["cccccccccccccccccccc"], vec!["d"]]);
        assert!(flistSplitPaths(&[], 14).is_empty());
    }

    #[test]
    fn fnDeleteNoFolderThatStandsInTheWay() {
        let saWanted = ["a.csv", "sub/b.csv"].map(String::from);
        for (sStands, bExpected) in [("a.csv/notes.txt\0", false), ("sub\0", false), ("a.csv\0sub/b.csv\0sub/other\0", true), ("a.csv.old/b\0", true)] {
            let recordStands = GitDouble { sStands, ..frecordMakeGit("", true) };
            let ftAsk = |saArguments: &[&str]| recordStands.ftAnswer(saArguments);
            assert_eq!(fnRefuseToReplaceAFolder(&ftAsk, &saWanted).is_ok(), bExpected, "{sStands}");
            assert_eq!(flistRestoreChanged(&ftAsk, false, &saWanted[..1]).is_ok(), sStands != "a.csv/notes.txt\0", "{sStands}");
        }
        for sManifest in [format!("{}  \n", "0".repeat(64)), format!("{}  a.csv\r\n", "0".repeat(64))] {
            let recordWorking = frecordMakeGit("", true);
            assert!(flistFindChanged(&|saArguments: &[&str]| if saArguments[0] == "show" { Ok((0, sManifest.clone())) } else { recordWorking.ftAnswer(saArguments) }).is_err());
        }
    }
}
