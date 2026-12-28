//! Which version of a paper arXiv holds, and which file in its source archive belongs to each
//! figure of the project. The archive comes from outside, so its members are checked before
//! any of them is written.
#![forbid(unsafe_code)]

use std::collections::BTreeMap;

/// Say whether a text is `v` and a number.
fn fbIsVersion(sText: &str) -> bool { sText.strip_prefix('v').is_some_and(|sNumber| !sNumber.is_empty() && sNumber.bytes().all(|iByte| iByte.is_ascii_digit())) }

/// Split an identifier such as `2401.12345v2` or `astro-ph/0601001` into the paper and the
/// version, which is empty if the user named none.
pub(crate) fn ftSplitIdentifier(sIdentifier: &str) -> Result<(&str, &str), String> {
    let (sPaper, sVersion) = match sIdentifier.rfind('v') { Some(iVersion) if fbIsVersion(&sIdentifier[iVersion..]) => sIdentifier.split_at(iVersion), _ => (sIdentifier, "") };
    let fbAreDigits = |sText: &str, iFewest: usize, iMost: usize| (iFewest..=iMost).contains(&sText.len()) && sText.bytes().all(|iByte| iByte.is_ascii_digit());
    let bModern = sPaper.split_once('.').is_some_and(|tParts| fbAreDigits(tParts.0, 4, 4) && fbAreDigits(tParts.1, 4, 5));
    let bLegacy = sPaper.split_once('/').is_some_and(|tParts| !tParts.0.is_empty() && tParts.0.bytes().all(|iByte| iByte.is_ascii_lowercase() || iByte == b'-') && fbAreDigits(tParts.1, 7, 7));
    if bModern || bLegacy { Ok((sPaper, sVersion)) } else { Err("sArxivId must look like '2401.12345' (with optional 'v2' suffix) or 'astro-ph/0601001'.".into()) }
}

/// Read the version from the address that arXiv gives for its entry, and refuse the entry of
/// another paper or of another version than the user named.
pub(crate) fn fsReadVersion<'a>(sEntryAddress: &'a str, sIdentifier: &str) -> Result<&'a str, String> {
    let (sPaper, sNamed) = ftSplitIdentifier(sIdentifier)?;
    let sEntry = sEntryAddress.trim_end_matches('/').split_once("/abs/").map_or("", |tParts| tParts.1);
    let sVersion = sEntry.strip_prefix(sPaper).unwrap_or_default();
    if !fbIsVersion(sVersion) { return Err(format!("arXiv entry id for '{sIdentifier}' has no version suffix.")); }
    if !sNamed.is_empty() && sNamed != sVersion { return Err(format!("arXiv answered with {sVersion} of '{sIdentifier}'.")); }
    Ok(sVersion)
}

/// Give the address of the source archive of one version.
pub(crate) fn fsWriteArchiveAddress(sIdentifier: &str, sVersion: &str) -> Result<String, String> {
    if !fbIsVersion(sVersion) { return Err(format!("'{sVersion}' is not a version")); }
    Ok(format!("https://export.arxiv.org/e-print/{}{sVersion}", ftSplitIdentifier(sIdentifier)?.0))
}

/// Say why a member of the archive must not be written, or nothing. Only files and folders
/// that stay below the folder for the archive are accepted. `sKind` is the type of the member.
pub(crate) fn foptionalsRefuseMember(sName: &str, sKind: &str) -> Option<String> {
    let sShown: String = sName.chars().map(|sCharacter| if sCharacter.is_control() { '?' } else { sCharacter }).collect();
    match sKind {
        "file" | "directory" => {}
        "symlink" | "hardlink" => return Some(format!("arXiv tarball contains a symlink or hardlink: '{sShown}'; refusing to extract.")),
        _ => return Some(format!("arXiv tarball contains a special file: '{sShown}'.")),
    }
    if sName.starts_with('/') { return Some(format!("arXiv tarball entry is absolute: '{sShown}'.")); }
    if sName.split('/').any(|sPart| sPart == "..") { return Some(format!("arXiv tarball entry escapes extraction root: '{sShown}'.")); }
    // vaibify writes this file itself when an archive is complete.
    if sName.split('/').any(|sPart| sPart.to_lowercase() == ".extraction-complete") { return Some(format!("arXiv tarball entry has the name of a file of vaibify: '{sShown}'.")); }
    if sName.contains('\0') { return Some(format!("arXiv tarball entry has a name that cannot be written: '{sShown}'.")); }
    None
}

/// Give the last part of a path.
fn fsReadName(sPath: &str) -> &str { sPath.rsplit('/').next().unwrap_or_default() }

/// Give the hash that arXiv holds for each figure, or nothing for one that the archive does not
/// hold. A figure that the user mapped to a file must be there, and one name that fits several
/// files is an error: neither is guessed.
pub(crate) fn fdictMatchFigures(dictArchive: &BTreeMap<String, String>, saFigures: &[String], dictMap: &BTreeMap<String, String>) -> Result<BTreeMap<String, Option<String>>, String> {
    let mut dictFound = BTreeMap::new();
    for sFigure in saFigures {
        let optionalsHash = if let Some(sMapped) = dictMap.get(sFigure) {
            Some(dictArchive.get(sMapped).ok_or_else(|| format!("dictPathMap entry for '{sFigure}' points to '{sMapped}', which does not exist in the arXiv tarball. Update or remove the mapping in vaibify.yml."))?)
        } else {
            let saMatches: Vec<&String> = dictArchive.keys().filter(|sPath| fsReadName(sPath) == fsReadName(sFigure)).collect();
            if saMatches.len() > 1 { return Err(format!("Local figure '{sFigure}' matches multiple files in the arXiv tarball by basename: {saMatches:?}. Add an explicit dictPathMap entry to disambiguate.")); }
            saMatches.first().and_then(|sPath| dictArchive.get(*sPath))
        };
        dictFound.insert(sFigure.clone(), optionalsHash.cloned());
    }
    Ok(dictFound)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnReadTheVersionOfTheRightPaper() {
        assert_eq!((ftSplitIdentifier("2401.12345v2"), ftSplitIdentifier("solv-int/0601001"), ftSplitIdentifier("astro-ph/0601001v10")), (Ok(("2401.12345", "v2")), Ok(("solv-int/0601001", "")), Ok(("astro-ph/0601001", "v10"))));
        for sIdentifier in ["", "v2", "2401.123", "2401.123456", "240.12345", "2401.12345v", "2401.12345v2\n", "2401.12345v2v2", "../0601001", "astro-ph/060100", "A/0601001", "/0601001", "2401.1234\u{661}"] { assert!(ftSplitIdentifier(sIdentifier).is_err(), "{sIdentifier}"); }
        assert_eq!((fsReadVersion("http://arxiv.org/abs/2401.12345v3/", "2401.12345"), fsReadVersion("http://arxiv.org/abs/solv-int/0601001v1", "solv-int/0601001v1")), (Ok("v3"), Ok("v1")));
        for (sAddress, sReason) in [("http://arxiv.org/abs/2401.12345v3", "answered with v3"), ("http://arxiv.org/abs/2401.12345", "no version"), ("http://arxiv.org/abs/2401.99999v2", "no version"), ("http://arxiv.org/api/errors#v2", "no version"), ("2401.12345v2", "no version"), ("", "no version")] { assert!(fsReadVersion(sAddress, "2401.12345v2").unwrap_err().contains(sReason), "{sAddress}"); }
        assert_eq!(fsWriteArchiveAddress("2401.12345v2", "v2").unwrap(), "https://export.arxiv.org/e-print/2401.12345v2");
        assert!(fsWriteArchiveAddress("2401.12345", "").is_err() && fsWriteArchiveAddress("x", "v1").is_err());
    }

    #[test]
    fn fnWriteOnlySafeMembersOfAnArchive() {
        for (sName, sKind) in [("figures/a.pdf", "file"), ("figures", "directory"), ("..a/b..c", "file")] { assert_eq!(foptionalsRefuseMember(sName, sKind), None, "{sName}"); }
        for (sName, sKind, sReason) in [("a", "symlink", "symlink or hardlink"), ("a", "hardlink", "symlink or hardlink"), ("a", "device", "special file"), ("a", "", "special file"), ("/a", "file", "absolute"), ("a/../../b", "file", "escapes"), ("..", "directory", "escapes"), ("a\0b", "file", "cannot be written"), ("./.Extraction-complete", "file", "a file of vaibify")] { assert!(foptionalsRefuseMember(sName, sKind).unwrap().contains(sReason), "{sName}"); }
        assert!(foptionalsRefuseMember("/a\u{1b}[2J", "file").unwrap().contains("/a?[2J"));
    }

    #[test]
    fn fnMatchFiguresWithoutGuessing() {
        let fdictOf = |listPairs: &[(&str, &str)]| listPairs.iter().map(|tPair| (tPair.0.to_string(), tPair.1.to_string())).collect::<BTreeMap<_, _>>();
        let dictArchive = fdictOf(&[("f/a.pdf", "1"), ("f/b.pdf", "2"), ("g/b.pdf", "3")]);
        let flistOf = |saNames: &[&str]| saNames.iter().map(|sName| sName.to_string()).collect::<Vec<_>>();
        let dictFound = fdictMatchFigures(&dictArchive, &flistOf(&["x/a.pdf", "x/b.pdf", "c.pdf"]), &fdictOf(&[("x/b.pdf", "g/b.pdf")])).unwrap();
        assert_eq!(dictFound.into_iter().collect::<Vec<_>>(), [("c.pdf".to_string(), None), ("x/a.pdf".to_string(), Some("1".to_string())), ("x/b.pdf".to_string(), Some("3".to_string()))]);
        assert!(fdictMatchFigures(&dictArchive, &flistOf(&["b.pdf"]), &BTreeMap::new()).unwrap_err().contains(r#"["f/b.pdf", "g/b.pdf"]"#));
        assert!(fdictMatchFigures(&dictArchive, &flistOf(&["a.pdf"]), &fdictOf(&[("a.pdf", "a.pdf")])).unwrap_err().contains("does not exist in the arXiv tarball"));
    }
}
