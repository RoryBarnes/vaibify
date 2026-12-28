//! Where a published project is copied from, and whether the copy can be used. An address is
//! judged by its form, never by the name of its server. An address that is refused is not
//! repeated when it could hold a password, because messages are logged and pasted.
#![forbid(unsafe_code)]

use serde_json::{json, Value};
use vaibify_domain::operationJournal::PythonString;
use vaibify_domain::pythonWhitespace::fbIsPythonWhitespace;
use crate::dockerfileComposer::SA_LINE_ENDS;
use crate::imageChain::{foptionalsSkipRegistry, frecordRequireArchive, fsNameArchiveSite};
use crate::imageDeposit::{flistDescribeArchiveMismatch, fsTrim};
use crate::levelThreeBlockers::flistSplitLines;
use crate::pythonCharacters::fsQuotePythonString;
use crate::shadowPlan::{fsNamePlatform, fsRequirePinnedImage};

const LIST_OWN_RECORDS: [&str; 5] = [".vaibify/syncStatus.json", ".vaibify/l3_attestations/", ".vaibify/state.json", ".vaibify/container_mtime_cache.json", ".vaibify/manuscript/"];
const LIST_ADDRESS_MARKS: [&str; 6] = ["%40", "@", "%25", "%3f", "%23", "://"];
const S_NOT_SHOWN: &str = "(an address that is not shown, because it could hold a password)";
const S_CHECK_THE_COPY: &str = " If this is a clone of a published project, check that it matches the published version: `git status` says whether it is behind, and `git log origin/main` shows what was published.";

fn fsQuote(sText: &str) -> String { fsQuotePythonString(&PythonString::fsCreateFromUnicode(sText)) }

/// Name the forms of a source that are accepted.
fn fsListAcceptedForms(sInput: &str) -> String {
    let sShown = if sInput.is_empty() { fsQuote("nothing") } else if sInput.contains([':', '@', '?', '#', '%']) { "The given address (not repeated here, because it could hold a password)".into() } else { fsQuote(sInput) };
    format!("{sShown} is not a source vaibify can reproduce from. Accepted: an https:// or ssh:// clone URL without a username or password in it, a user@host:path clone address, or the path of a clean git clone under your home directory. file://, git://, ext:: and plain http:// are refused.")
}

/// Split an address into its scheme, its login (all before the last `@`), its server with the
/// port, and the rest. A text without a scheme or a server has empty parts.
fn ftSplitAddress(sAddress: &str) -> (String, Option<&str>, &str, &str) {
    let Some((sScheme, sRest)) = sAddress.split_once(':') else { return (String::new(), None, "", sAddress) };
    if !sScheme.starts_with(|sCharacter| char::is_ascii_alphabetic(&sCharacter)) || !sScheme.bytes().all(|iByte| iByte.is_ascii_alphanumeric() || b"+-.".contains(&iByte)) { return (String::new(), None, "", sAddress); }
    let Some(sPlace) = sRest.strip_prefix("//") else { return (sScheme.to_lowercase(), None, "", sRest) };
    let (sServer, sPath) = sPlace.split_at(sPlace.find(['/', '?', '#']).unwrap_or(sPlace.len()));
    match sServer.rsplit_once('@') {
        Some((sLogin, sHost)) => (sScheme.to_lowercase(), Some(sLogin), sHost, sPath),
        None => (sScheme.to_lowercase(), None, sServer, sPath),
    }
}

/// Report whether a text is only a server's name and perhaps a port. Anything else could be a
/// login that was written wrongly.
fn fbIsPlainServer(sServer: &str) -> bool {
    let (sHost, sPort) = sServer.split_once(':').unwrap_or((sServer, ""));
    !sHost.is_empty() && sHost.bytes().all(|iByte| iByte.is_ascii_alphanumeric() || b"._-".contains(&iByte))
        && sPort.bytes().all(|iByte| iByte.is_ascii_digit()) && (sPort.is_empty() || sPort.parse::<u16>().is_ok())
}

/// Report whether a path holds a mark of a second address, a login or a query. A login without
/// such a mark cannot be told from a name.
fn fbHoldsAddress(sPath: &str) -> bool { LIST_ADDRESS_MARKS.iter().any(|sMark| sPath.to_ascii_lowercase().contains(sMark)) }

/// Split the address of ssh's short form, `user@host:path`, into the server and the path. A
/// path that could hold a password makes it no such address.
fn foptionaltSplitShortForm(sAddress: &str) -> Option<(&str, &str)> {
    let (sFront, sPath) = sAddress.split_once(':')?;
    let (sUser, sHost) = sFront.split_once('@').unwrap_or(("git", sFront));
    let bNamesUser = !sUser.is_empty() && sUser.bytes().all(|iByte| iByte.is_ascii_alphanumeric() || b"._-".contains(&iByte));
    let bNamesHost = sHost.starts_with(|sCharacter| char::is_ascii_alphanumeric(&sCharacter)) && sHost.bytes().all(|iByte| iByte.is_ascii_alphanumeric() || b".-".contains(&iByte));
    let bNamesPath = !sPath.is_empty() && !sPath.contains(['?', '#']) && !fbHoldsAddress(sPath) && !sPath.starts_with(':') && !sPath.chars().any(|sCharacter| fbIsPythonWhitespace(u32::from(sCharacter)));
    (bNamesUser && bNamesHost && bNamesPath).then_some((sHost, sPath))
}

/// Accept an address over https or ssh that holds no password. Stricter than Python, which
/// accepts a second address in the path, anything after `?` or `#`, where a password can have
/// any name, and a server or port with unusual characters.
fn fnRequirePlainAddress(sAddress: &str) -> Result<(), String> {
    let (sScheme, optionalsLogin, sHost, sPath) = ftSplitAddress(sAddress);
    let fsRefuse = |sReason: String| format!("{sReason}{}", fsListAcceptedForms(sAddress));
    if !["https", "ssh"].contains(&sScheme.as_str()) {
        // A scheme that is not a known one could be a token, so it is not repeated.
        let sNamed = if ["http", "file", "git", "ftp", "ftps"].contains(&sScheme.as_str()) { format!("the {sScheme}://") } else { "this".into() };
        return Err(fsRefuse(format!("{sNamed} transport is refused; ")));
    }
    if sHost.is_empty() || sHost.starts_with(':') { return Err(fsRefuse("the address names no host; ".into())); }
    if optionalsLogin.is_some_and(|sLogin| sScheme == "https" || sLogin.contains(':')) {
        return Err(fsRefuse("the clone URL carries a username or password. Credentials in a URL end up in shell history and in reports; use an ssh address, or clone the project yourself and name its folder. ".into()));
    }
    if sPath.contains(['?', '#']) || fbHoldsAddress(sPath) {
        return Err(fsRefuse("the clone URL has a part after `?` or `#`, or a second address or an `@` in its path, or an encoded form of these, which can hold a password. It would be recorded in the reproduction report and copied into the container; leave that part out. ".into()));
    }
    if !fbIsPlainServer(sHost) || sAddress.chars().any(|sCharacter| sCharacter.is_control() || fbIsPythonWhitespace(u32::from(sCharacter))) {
        return Err(fsRefuse("the address has a port, a space or a character that is not accepted; ".into()));
    }
    Ok(())
}

/// Decide what kind of source the user named: `local-clone` or `git-url`. The caller resolves a
/// folder and checks that it lies in the user's home directory.
pub(crate) fn ftClassifySource(sInput: &str, bIsFolder: bool) -> Result<(&'static str, &str), String> {
    let sSource = fsTrim(sInput);
    if sSource.is_empty() { return Err(fsListAcceptedForms("")); }
    if sSource.contains("::") { return Err(format!("a remote helper address (ext::, fd::) is refused; {}", fsListAcceptedForms(sSource))); }
    if bIsFolder { return Ok(("local-clone", sSource)); }
    if sSource.contains("://") { return fnRequirePlainAddress(sSource).map(|()| ("git-url", sSource)); }
    match foptionaltSplitShortForm(sSource) {
        Some((_, sPath)) if sPath.starts_with('/') => Err(format!("the path after the server begins with `/`, which is not accepted; {}", fsListAcceptedForms(sSource))),
        Some(_) => Ok(("git-url", sSource)),
        None => Err(fsListAcceptedForms(sSource)),
    }
}

/// Give the address as a report may show it: without a login, and without what follows `?` or
/// `#`. An address with one of the marks of `fbHoldsAddress` is not shown at all.
pub(crate) fn fsStripLogin(sAddress: &str) -> String {
    if !sAddress.contains("://") { return foptionaltSplitShortForm(sAddress).map_or_else(|| S_NOT_SHOWN.to_string(), |(sHost, sPath)| format!("{sHost}:{sPath}")); }
    let (sScheme, _, sServer, sRest) = ftSplitAddress(sAddress);
    let sPath = sRest.split(['?', '#']).next().unwrap_or_default();
    if !fbIsPlainServer(sServer) || fbHoldsAddress(sRest) { return S_NOT_SHOWN.into(); }
    let (sHost, sPort) = sServer.split_once(':').unwrap_or((sServer, ""));
    let sPlace = if sPort.trim_start_matches('0').is_empty() { sHost.to_lowercase() } else { format!("{}:{}", sHost.to_lowercase(), sPort.trim_start_matches('0')) };
    format!("{sScheme}://{sPlace}{sPath}")
}

/// Give the address of the `origin` of a local clone for the report. Nothing means that it is a
/// folder, a path from the root of a server, or no address. The caller checks a folder, and must
/// not repeat an origin that is not reported.
pub(crate) fn foptionalsDescribeOrigin(sOrigin: &str, bIsFolder: bool) -> Option<String> {
    let bIsAddress = sOrigin.contains("://") && !sOrigin.to_lowercase().starts_with("file://");
    let bIsShortForm = !bIsFolder && foptionaltSplitShortForm(sOrigin).is_some_and(|(sHost, sPath)| !sPath.starts_with('/') && !sHost.eq_ignore_ascii_case("localhost"));
    (bIsAddress || bIsShortForm).then(|| fsStripLogin(sOrigin))
}

/// Name the folder of the copy after the last part of its source.
pub(crate) fn fsNameRepository(sSource: &str) -> String {
    let sLast = sSource.trim_end_matches('/').rsplit(['/', ':']).next().unwrap_or_default();
    let sName: String = sLast.strip_suffix(".git").unwrap_or(sLast).chars().map(|sCharacter| if sCharacter.is_ascii_alphanumeric() || "._-".contains(sCharacter) { sCharacter } else { '-' }).collect();
    let sBare = sName.trim_matches(['-', '.']);
    if sBare.is_empty() { "project".into() } else { sBare.into() }
}

fn fsNameSome(saLines: &[&str]) -> String {
    let sMore = if saLines.len() > 10 { format!("\n  ...and {} more", saLines.len() - 10) } else { String::new() };
    format!("{}{sMore}", saLines[..saLines.len().min(10)].join("\n  "))
}

/// Say which files of a local clone are not published yet. Nothing means that it is clean.
/// `sStatus` is what `git status --porcelain` printed, with its first space.
pub(crate) fn foptionalsDescribeUnpublished(sStatus: &str) -> Option<String> {
    let (saOwn, saTheirs): (Vec<&str>, Vec<&str>) = flistSplitLines(sStatus).into_iter().map(|sLine| sLine.trim_end_matches(SA_LINE_ENDS)).filter(|sLine| !fsTrim(sLine).is_empty())
        .partition(|sLine| sLine.char_indices().nth(3).is_some_and(|(iStart, _)| LIST_OWN_RECORDS.iter().any(|sRecord| fsTrim(&sLine[iStart..]).starts_with(sRecord))));
    let mut saParts = Vec::new();
    if !saTheirs.is_empty() { saParts.push(format!("Your unpublished work:\n  {}\n  Commit it, or stash it (git stash --include-untracked), or give the published URL instead.", fsNameSome(&saTheirs))); }
    if !saOwn.is_empty() { saParts.push(format!("Files vaibify itself wrote, which should not be blocking you:\n  {}\n  Newer vaibify ignores these; an older project may need them added to .vaibify/.gitignore or committed once.", fsNameSome(&saOwn))); }
    (!saParts.is_empty()).then(|| saParts.join("\n\n"))
}

/// Name a workflow as it calls itself, or after its file.
pub(crate) fn fsNameWorkflow(jsonWorkflow: &Value, sFileName: &str) -> String {
    jsonWorkflow["sWorkflowName"].as_str().filter(|sName| !sName.is_empty()).unwrap_or_else(|| sFileName.strip_suffix(".json").unwrap_or(sFileName)).to_string()
}

/// Choose the workflow to run from pairs of path and name. When several fit, none is chosen:
/// the result would be about a workflow that the user did not name.
pub(crate) fn ftSelectWorkflow<'a>(listWorkflows: &'a [(String, String)], sWanted: &str, sWhere: &str) -> Result<&'a (String, String), String> {
    let mut saNames: Vec<&str> = listWorkflows.iter().map(|tWorkflow| tWorkflow.1.as_str()).collect();
    saNames.sort_unstable();
    let sNames = saNames.join(", ");
    let listFitting: Vec<&(String, String)> = listWorkflows.iter().filter(|tWorkflow| sWanted.is_empty() || tWorkflow.0 == sWanted || tWorkflow.1 == sWanted).collect();
    match (listFitting.as_slice(), sWanted) {
        ([tWorkflow], _) => Ok(*tWorkflow),
        _ if listWorkflows.is_empty() => Err(format!("no vaibify workflow found in {sWhere}")),
        ([], _) => Err(format!("no workflow named '{sWanted}' in {sWhere}; --workflow accepts {sNames}")),
        (_, "") => Err(format!("{sWhere} hosts {} workflows ({sNames}); name the one to re-run with --workflow, because attesting a workflow other than the one that ran would certify a run that never happened", listWorkflows.len())),
        _ => Err(format!("'{sWanted}' matches more than one workflow in {sWhere}; pass the full path to --workflow instead")),
    }
}

/// Read the published image and its processor. An error has a technical and a plain sentence.
fn ftRequireEnvironment(jsonEnvironment: &Value) -> Result<(&str, &str), (String, &'static str)> {
    if !jsonEnvironment.is_object() { return Err(("rule 2 (environment envelope): .vaibify/environment.json is missing or is not a JSON object".into(), "This folder has no record of the environment its results were made in, so there is no author's image to obtain.")); }
    let sPinned = fsRequirePinnedImage(jsonEnvironment).map_err(|sError| (format!("rule 2 (environment envelope): {sError}"), "This copy of the project does not name the author's image exactly, so vaibify cannot obtain it."))?;
    let sProcessor = fsTrim(jsonEnvironment["dictContainer"]["sArchitecture"].as_str().unwrap_or_default());
    let (sFamily, sVersion) = sProcessor.split_once("/v").unwrap_or((sProcessor, "0"));
    if sFamily.is_empty() || !sFamily.bytes().all(|iByte| iByte.is_ascii_lowercase() || iByte.is_ascii_digit()) || sVersion.is_empty() || !sVersion.bytes().all(|iByte| iByte.is_ascii_digit()) {
        let sProblem = if sProcessor.is_empty() { "records no image architecture".into() } else { format!("records {} as the image architecture, which is not one Docker names", fsQuote(sProcessor)) };
        return Err((format!("rule 2 (environment envelope): .vaibify/environment.json {sProblem}, so the pinned platform cannot be requested. The source names its environment: there is no architecture picker and no host-derived default. Regenerate the envelope while the container is running."), "This copy of the project does not record which kind of processor the author's image was built for, so vaibify cannot fetch it."));
    }
    Ok((sPinned, sProcessor))
}

/// Refuse a recorded archive that is damaged, holds another image or could never be fetched.
/// An archive that is not recorded is no obstacle.
fn fnRequireUsableArchive(jsonEnvironment: &Value, jsonArchive: &Value) -> Result<(), String> {
    if jsonArchive.is_null() { return Ok(()); }
    if !jsonArchive.is_object() { return Err("The record of the archived image is damaged.".into()); }
    let listReasons = flistDescribeArchiveMismatch(jsonEnvironment)?;
    if !listReasons.is_empty() { return Err(listReasons.join(" ")); }
    frecordRequireArchive(jsonArchive).and_then(|_| fsNameArchiveSite(jsonArchive)).map(|_| ())
}

/// Describe the image that a copy of a project names, and whether it can be obtained.
/// `bNeedsLocalCopy` means that no registry and no archive has the image, and nobody has looked for it
/// on this computer. The caller asks Docker for it, says so if it is missing,
/// and must not offer to fetch it.
pub(crate) fn fjsonDescribePinnedEnvironment(jsonEnvironment: &Value) -> Value {
    let jsonArchive = &jsonEnvironment["dictContainer"]["dictImageArchive"];
    let tJudged = ftRequireEnvironment(jsonEnvironment).and_then(|tImage| {
        fnRequireUsableArchive(jsonEnvironment, jsonArchive).map(|()| tImage).map_err(|sError| (format!("rule 6 (deposit covers the envelope): {sError}"), "The archived copy of the author's image that this project records is damaged, does not match the image it pins, or cannot be fetched, so vaibify will not use it."))
    });
    let fsReadArchive = |sField: &str| jsonArchive[sField].as_str().unwrap_or_default().to_string();
    match tJudged {
        Ok((sPinned, sProcessor)) => json!({"bObtainable":true, "sRefusal":"", "sPlainRefusal":"", "sPinnedImageReference":sPinned, "sRequiredPlatform":fsNamePlatform(sProcessor), "bDepositOnRecord":jsonArchive.is_object(), "bNeedsLocalCopy":jsonArchive.is_null() && foptionalsSkipRegistry(sPinned).is_some(), "sDepositVersionDoi":fsReadArchive("sVersionDoi"), "sZenodoService":fsReadArchive("sZenodoService")}),
        Err((sRefusal, sPlain)) => json!({"bObtainable":false, "sRefusal":sRefusal, "sPlainRefusal":format!("{sPlain}{S_CHECK_THE_COPY}"), "sPinnedImageReference":"", "sRequiredPlatform":"", "bDepositOnRecord":false, "bNeedsLocalCopy":false, "sDepositVersionDoi":"", "sZenodoService":""}),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnAcceptOnlyASourceWithoutAPassword() {
        for sSource in ["https://h.org/a/b.git", "HTTPS://h.org:8443/a", "ssh://git@h.org/a", "git@h.org:a/b.git", "h.org:a", " https://h.org/a\n"] { assert_eq!(ftClassifySource(sSource, false).unwrap(), ("git-url", sSource.trim()), "{sSource}"); }
        assert_eq!(ftClassifySource("clone", true).unwrap(), ("local-clone", "clone"));
        for (sSource, sReason) in [("", "'nothing' is not a source"), ("clone", "'clone' is not a source"), ("http://h.org/a", "the http:// transport"), ("file:///a", "the file:// transport"), ("1x://h/a", "this transport"), ("ext::sh", "a remote helper address"), ("https:///a", "names no host"), ("https://:80/a", "names no host"), ("https://h.org:x/a", "a port, a space"), ("https://h.org:99999/a", "a port, a space"), ("https://h.org/a b", "a port, a space"), ("https://h.org/\u{1}", "a port, a space"), ("https://[1:2]/a", "a port, a space"), ("https://h!/a", "a port, a space"), ("https://h.org/https://x/a", "a second address"), ("h.org:/a", "begins with `/`"), ("-h:a", "The given address")] {
            let sRefusal = ftClassifySource(sSource, false).unwrap_err();
            assert!(sRefusal.contains(sReason), "{sSource}: {sRefusal}");
        }
        assert!(ftClassifySource("ext::sh", true).is_err());
    }

    #[test]
    fn fnNeverRepeatAnAddressWithAPassword() {
        for sSource in ["https://zq9@h.org/a", "https://u:zq9@h.org/a", "https://@h.org/zq9", "ssh://u:zq9@h.org/a", "http://u:zq9@h.org/a", "ext::x zq9@h", "https://h.org/a?access%5Ftoken=zq9", "https://h.org/a?private_token=zq9", "https://h.org/a#zq9", "https://u:zq9@h.org/a::b", "https://u:zq9@/a", "zq9@h.org:/a", "https://p.org/https://u:zq9@h.org/a", "https://p.org/zq9@h.org", "https://u:zq9%40h.org/a", "zq9%40h.org", "u:zq9@h.org/a.git", "git@h.org:a?private_token=zq9", "git@h.org:a#zq9", "u:zq9%40h.org/a.git", "https://p.org/https%3A%2F%2Fu%3Azq9%40h.org%2Fa", "zq9:x-oauth-basic@https://h.org/a", "https://h.org/a%3Fprivate_token=zq9", "https://h.org/a%23zq9", "https://p.org/u%253Azq9%2540h.org", "https://p.org/x://zq9", "https://me:2468#zq9@h.org/a"] {
            let sRefusal = ftClassifySource(sSource, false).unwrap_err();
            assert!(!sRefusal.contains("zq9") && sRefusal.contains("The given address"), "{sSource}: {sRefusal}");
        }
        for (sAddress, sShown) in [("https://u:p@H.org:0443/a?x=1&y=2#f", "https://h.org:443/a"), ("https://h.org/a#f", "https://h.org/a"), ("ssh://git@h.org:0/a?", "ssh://h.org/a"), ("git@h.org:/srv/r.git", "h.org:/srv/r.git"), ("git@H.org:a/b", "H.org:a/b")] { assert_eq!(fsStripLogin(sAddress), sShown); }
        for sAddress in ["folder", "https::https://u:zq9@h.org/a", "https://p.org/https://u:zq9@h.org/a", "https://p.org/https://zq9%40h.org/a", "my_x://u:zq9@h.org/a", "https://u:zq9%40h.org/a", "https://zq9%40h.org/a", "https://u:123456/a", "https://h.org/a%3Fprivate_token=zq9", "https://h.org/a%23zq9", "https://p.org/u%253Azq9%2540h.org", "https://p.org/x://zq9", "https://me:2468#zq9@h.org/a", "https://zq9?x@h.org/a", "u:zq9%40h.org/a.git"] { assert_eq!(fsStripLogin(sAddress), S_NOT_SHOWN, "{sAddress}"); }
        assert_eq!((foptionalsDescribeOrigin("https://t@h.org/a", false).as_deref(), foptionalsDescribeOrigin("git@h.org:a", false).as_deref()), (Some("https://h.org/a"), Some("h.org:a")));
        for sOrigin in ["FILE:///a", "/a", "u:zq9@h.org/a.git", "git@h.org:a?private_token=zq9", "ext::Users/me/bin/helper", "LocalHost:r.git", "127.0.0.1:/srv/me/r.git"] { assert_eq!(foptionalsDescribeOrigin(sOrigin, false), None, "{sOrigin}"); }
        assert_eq!(foptionalsDescribeOrigin("h.org:a", true), None);
    }

    #[test]
    fn fnNameTheFolderOfTheCopy() {
        for (sSource, sName) in [("https://h.org/a/b.git", "b"), ("git@h.org:b.c", "b.c"), ("/x/my project//", "my-project"), ("https://h.org/..", "project"), ("h:.git", "project"), ("", "project"), ("/x/-\u{e9}-", "project")] { assert_eq!(fsNameRepository(sSource), sName, "{sSource}"); }
    }

    #[test]
    fn fnTellOwnFilesFromTheUsers() {
        assert_eq!(foptionalsDescribeUnpublished(" \n\n"), None);
        let sOwn = foptionalsDescribeUnpublished(" M .vaibify/state.json\n").unwrap();
        assert!(sOwn.starts_with("Files vaibify itself wrote") && !sOwn.contains("Your unpublished"), "{sOwn}");
        let sBoth = foptionalsDescribeUnpublished(&format!("?? .vaibify/manuscript/a.tex\n M .vaibify/project.json\n{}", "?? n\n".repeat(10))).unwrap();
        assert!(sBoth.starts_with("Your unpublished work:\n   M .vaibify/project.json\n  ?? n\n") && sBoth.contains("...and 1 more\n") && sBoth.contains("\n\nFiles vaibify itself wrote"), "{sBoth}");
        assert!(!foptionalsDescribeUnpublished(&"?? n\n".repeat(10)).unwrap().contains("more"));
    }

    #[test]
    fn fnChooseNoWorkflowWhenSeveralFit() {
        let flistOf = |listPairs: &[(&str, &str)]| -> Vec<(String, String)> { listPairs.iter().map(|tPair| (tPair.0.to_string(), tPair.1.to_string())).collect() };
        let fsChoose = |listPairs: &[(&str, &str)], sWanted: &str| ftSelectWorkflow(&flistOf(listPairs), sWanted, "the copy").map_or_else(|sError| sError, |tFound| tFound.0.clone());
        let listTwo = [("p/b.json", "B"), ("p/a.json", "A")];
        assert_eq!((fsChoose(&listTwo, "A"), fsChoose(&listTwo, "p/b.json"), fsChoose(&listTwo[..1], "")), ("p/a.json".into(), "p/b.json".into(), "p/b.json".into()));
        for (sError, sReason) in [(fsChoose(&[], "A"), "no vaibify workflow found"), (fsChoose(&listTwo, ""), "hosts 2 workflows (A, B); name the one"), (fsChoose(&listTwo[..1], "A"), "no workflow named 'A' in the copy; --workflow accepts B"), (fsChoose(&[("x", "A"), ("y", "A")], "A"), "matches more than one")] { assert!(sError.contains(sReason), "{sError}"); }
        assert_eq!((fsNameWorkflow(&json!({"sWorkflowName":"W"}), "a.json"), fsNameWorkflow(&json!({"sWorkflowName":""}), "a.json"), fsNameWorkflow(&json!([]), "a.json")), ("W".into(), "a".into(), "a".into()));
    }

    #[test]
    fn fnObtainOnlyAnImageNamedByItsContent() {
        let sPinned = format!("x@sha256:{}", "a".repeat(64));
        let jsonGood = json!({"dictContainer":{"sImageDigest":sPinned, "sArchitecture":"arm/v7"}});
        let jsonFound = fjsonDescribePinnedEnvironment(&jsonGood);
        assert_eq!((&jsonFound["bObtainable"], &jsonFound["sRequiredPlatform"], &jsonFound["bDepositOnRecord"]), (&json!(true), &json!("linux/arm/v7"), &json!(false)));
        let mut jsonOther = jsonGood.clone();
        jsonOther["dictContainer"]["dictImageArchive"] = json!({});
        for (jsonBad, sReason) in [(Value::Null, "is missing"), (json!({"dictContainer":{"sImageDigest":"x:latest", "sArchitecture":"amd64"}}), "is a tag"), (jsonOther, "rule 6 (deposit covers the envelope): The deposit records no version DOI.")] {
            let jsonFound = fjsonDescribePinnedEnvironment(&jsonBad);
            assert!(jsonFound["bObtainable"] == false && jsonFound["sRefusal"].as_str().unwrap().contains(sReason) && jsonFound["sPlainRefusal"].as_str().unwrap().ends_with("what was published."), "{jsonFound}");
        }
        for sProcessor in ["", "AMD64", "arm/v", "arm/vx", "arm/7", "/v7"] {
            let mut jsonBad = jsonGood.clone();
            jsonBad["dictContainer"]["sArchitecture"] = json!(sProcessor);
            assert!(fjsonDescribePinnedEnvironment(&jsonBad)["sRefusal"].as_str().unwrap().contains("image architecture"), "{sProcessor}");
        }
    }

    #[test]
    fn fnRefuseAnArchiveThatCouldNeverBeFetched() {
        let (sHash, sDoi) = (format!("sha256:{}", "a".repeat(64)), "10.5281/zenodo.7");
        let fjsonJudge = |sDigest: &str, jsonArchive: Value| fjsonDescribePinnedEnvironment(&json!({"dictContainer":{"sImageDigest":sDigest, "sArchitecture":"amd64", "dictImageArchive":jsonArchive}}));
        let jsonArchive = json!({"sImageDigest":sHash, "sArchitecture":"amd64", "sVersionDoi":sDoi, "sTarballSha256":sHash, "iTarballBytes":5, "sProvenance":"original", "sTarballName":"e.tar", "sZenodoService":"zenodo"});
        let jsonFound = fjsonJudge(&sHash, jsonArchive.clone());
        assert_eq!((&jsonFound["bObtainable"], &jsonFound["bDepositOnRecord"], &jsonFound["bNeedsLocalCopy"]), (&json!(true), &json!(true), &json!(false)));
        for (sField, jsonValue, sReason) in [("sTarballName", json!(""), "names no DOI, tarball"), ("sVersionDoi", json!("10.1234/x"), "is not a Zenodo DOI"), ("sZenodoService", json!("elsewhere"), "does not know"), ("sImageDigest", json!("other"), "a different image")] {
            let mut jsonBad = jsonArchive.clone();
            jsonBad[sField] = jsonValue;
            let sRefusal = fjsonJudge(&sHash, jsonBad)["sRefusal"].to_string();
            assert!(sRefusal.contains("rule 6") && sRefusal.contains(sReason), "{sRefusal}");
        }
        for jsonDamaged in [json!("x"), json!([]), json!(false), json!("")] { assert!(fjsonJudge(&sHash, jsonDamaged)["sRefusal"].as_str().unwrap().contains("archived image is damaged")); }
        for (sDigest, bOnlyHere) in [(sHash.clone(), true), (format!("x@{sHash}"), false)] {
            let jsonFound = fjsonJudge(&sDigest, Value::Null);
            assert_eq!((&jsonFound["bObtainable"], &jsonFound["bNeedsLocalCopy"]), (&json!(true), &json!(bOnlyHere)));
        }
    }
}
