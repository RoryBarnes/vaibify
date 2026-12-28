//! How the published image of a project is obtained: from the registry, then from its archive
//! on Zenodo, then from a copy that this computer already has. The order is fixed. The hash
//! and the size of the archive come from the project's own record, never from Zenodo's page,
//! and an image for another kind of processor is never run unless the user said so. Nothing
//! here asks a server or Docker.
#![forbid(unsafe_code)]

use serde_json::{json, Value};
use vaibify_domain::operationJournal::PythonString;
use vaibify_domain::pythonWhitespace::fbIsPythonWhitespace;
use crate::imageDeposit::{fbIsContentHash, fbIsZenodoDoi, fsTrim};
use crate::pythonCharacters::{fbIsPythonPrintable, fsQuotePythonString};
use crate::shadowPlan::fsNamePlatform;

/// Zenodo is asked for this long where the archive is, before the user is told.
const D_LOOKUP_SECONDS: f64 = 1800.0;
/// How many of the last tries are described when all of them failed.
const I_TRIES_SHOWN: usize = 5;
const I_TITLE_CHARACTERS: usize = 120;

/// An archived image as the project records it.
#[derive(Debug, PartialEq)]
pub(crate) struct ArchiveRecord<'a> {
    pub(crate) sDoi: &'a str,
    pub(crate) sName: &'a str,
    pub(crate) sHash: &'a str,
    pub(crate) iBytes: u64,
}

fn fsQuote(sText: &str) -> String { fsQuotePythonString(&PythonString::fsCreateFromUnicode(sText)) }

fn fsRead<'a>(jsonParent: &'a Value, sField: &str) -> &'a str { jsonParent[sField].as_str().unwrap_or_default() }

/// Say why the registry is not asked. Nothing means that it is.
pub(crate) fn foptionalsSkipRegistry(sPinned: &str) -> Option<&'static str> {
    (!sPinned.contains("@sha256:")).then_some("the envelope pins a local-only image ID, which no registry serves")
}

/// Read the record of the archive. One without a name, a hash or a size is refused: what
/// comes from Zenodo could not be checked.
pub(crate) fn frecordRequireArchive(jsonDeposit: &Value) -> Result<ArchiveRecord<'_>, String> {
    let (sDoi, sName, sHash) = (fsRead(jsonDeposit, "sVersionDoi"), fsRead(jsonDeposit, "sTarballName"), fsRead(jsonDeposit, "sTarballSha256"));
    if sDoi.is_empty() || sName.is_empty() || !fbIsContentHash(sHash) { return Err("the deposit record names no DOI, tarball or sha256, so nothing could be fetched and checked".into()); }
    if !fbIsZenodoDoi(fsTrim(sDoi)) { return Err(format!("{} is not a Zenodo DOI, so no deposit was fetched", fsQuote(sDoi))); }
    let iBytes = jsonDeposit["iTarballBytes"].as_u64().filter(|&iBytes| iBytes > 0).ok_or("the envelope records no size for the archived image, so the download could not be bounded; nothing was fetched")?;
    Ok(ArchiveRecord { sDoi, sName, sHash, iBytes })
}

/// Name the Zenodo site to ask. An unknown or damaged name is refused; an old record without one is
/// judged by its DOI.
pub(crate) fn fsNameArchiveSite(jsonDeposit: &Value) -> Result<&'static str, String> {
    let jsonService = &jsonDeposit["sZenodoService"];
    if !jsonService.is_null() && !jsonService.is_string() { return Err("the name of the Zenodo service in the deposit record is damaged, so no deposit was fetched".into()); }
    match fsTrim(jsonService.as_str().unwrap_or_default()) {
        "" if fsTrim(fsRead(jsonDeposit, "sVersionDoi")).starts_with("10.5072/") => Ok("sandbox"),
        "" | "zenodo" => Ok("zenodo"),
        "sandbox" => Ok("sandbox"),
        sOther => Err(format!("the deposit record names a Zenodo service this vaibify does not know ({}), so no deposit was fetched", fsQuote(sOther))),
    }
}

/// Decide whether an archive that was loaded here before must not be downloaded again. The
/// note must be about this archive, and Docker must still hold exactly the image that the
/// checked file gave.
pub(crate) fn fbHoldsLoadedArchive(jsonNote: &Value, jsonDeposit: &Value, sHeldImage: &str) -> bool {
    fbIsContentHash(fsRead(jsonDeposit, "sTarballSha256")) && jsonNote["sTarballSha256"] == jsonDeposit["sTarballSha256"]
        && jsonNote["sVersionDoi"].as_str() == Some(fsRead(jsonDeposit, "sVersionDoi"))
        && !sHeldImage.is_empty() && jsonNote["sLoadedImageId"] == sHeldImage
}

/// Describe every way that was tried, in order.
pub(crate) fn fsDescribeAttempts(listAttempts: &[Value]) -> String {
    let saAttempts: Vec<String> = listAttempts.iter().map(|jsonAttempt| {
        let sDetail = fsRead(jsonAttempt, "sDetail");
        format!("{}: {}{}", fsRead(jsonAttempt, "sLink"), if jsonAttempt["bSucceeded"] == true { "served" } else { "failed" }, if sDetail.is_empty() { String::new() } else { format!(" ({sDetail})") })
    }).collect();
    format!("Links tried: {}.", saAttempts.join("; "))
}

/// Say that no way gave the image, with the failure of the download if there was one.
pub(crate) fn fjsonDescribeNoImage(sPinned: &str, listAttempts: &[Value]) -> Value {
    let jsonFailure = listAttempts.iter().find(|jsonAttempt| jsonAttempt["sLink"] == "archived deposit" && jsonAttempt["dictFailure"].as_object().is_some_and(|dictFailure| !dictFailure.is_empty())).map_or(json!({}), |jsonAttempt| jsonAttempt["dictFailure"].clone());
    json!({"sMessage":format!("no link of the chain yielded {sPinned}. {}", fsDescribeAttempts(listAttempts)), "dictFailure":jsonFailure, "listAttempts":listAttempts})
}

/// Decide whether an image runs only by imitating another processor. That needs the consent
/// of the user, and without the name of Docker's own processor nothing runs.
fn fbJudgeEmulation(sRequired: &str, sProcessor: &str, bAllowEmulation: bool) -> Result<bool, String> {
    if sProcessor.is_empty() { return Err("the daemon did not report its architecture, so whether the pinned build would run natively or under emulation cannot be known; nothing was run".into()); }
    let bEmulated = sRequired.split_once('/').map_or(sRequired, |(_, sName)| sName) != fsTrim(sProcessor).to_lowercase();
    if bEmulated && !bAllowEmulation { return Err(format!("the envelope pins {sRequired} and this daemon is {sProcessor}, so the run would be emulated. Pass --allow-emulation to accept that; the report will say the result was reproduced under emulation.")); }
    Ok(bEmulated)
}

/// Check the image that was obtained and record where it came from. `tServed` is the name to
/// run it by and the way that gave it. The image must be for the published platform.
pub(crate) fn fjsonDescribeObtained(sPinned: &str, tServed: (&str, &str), sPlatform: &str, jsonImage: &Value, sProcessor: &str, bAllowEmulation: bool, listAttempts: &[Value]) -> Result<Value, String> {
    let (sReference, sSource) = tServed;
    let sRequired = fsNamePlatform(sPlatform);
    if sRequired.is_empty() { return Err("no required platform was given, so the pinned build cannot be requested. The staged snapshot records it from the envelope's architecture; a snapshot without one is refused at staging.".into()); }
    let sBuilt = fsRead(jsonImage, "sArchitecture");
    if sBuilt.is_empty() { return Err(format!("the image {sReference} could not be inspected after it was obtained, so its platform is unknown; nothing was run")); }
    let sSystem = fsRead(jsonImage, "sOs");
    let sObtained = format!("{}/{sBuilt}", if sSystem.is_empty() { "linux" } else { sSystem }).to_lowercase();
    if sObtained != sRequired { return Err(format!("the image obtained from the {sSource} is built for {sObtained}, and the envelope pins {sRequired}. The chain produced the wrong bytes; nothing was run. {}", fsDescribeAttempts(listAttempts))); }
    let bEmulated = fbJudgeEmulation(&sRequired, sProcessor, bAllowEmulation)?;
    Ok(json!({"sImageReference":sReference, "sImageId":fsRead(jsonImage, "sId"), "sPinnedImageReference":sPinned, "sObtainedFrom":sSource, "sRequiredPlatform":sRequired, "sObtainedPlatform":sObtained, "sDaemonArchitecture":sProcessor, "bEmulated":bEmulated, "listAttempts":listAttempts}))
}

/// Plan the wait before Zenodo is asked again: longer after each try, at most two minutes, of
/// which `dShare` is a random part between 0 and 1. Nothing means that the time is used up.
pub(crate) fn foptionaldPlanLookupWait(iTries: i32, dShare: f64, dElapsed: f64) -> Option<f64> {
    let dWait = dShare * (5.0 * 2.0_f64.powi(iTries - 1)).min(120.0);
    (dElapsed + dWait < D_LOOKUP_SECONDS).then_some(dWait)
}

/// Say why the server that a DOI led to did not help. Nothing means that it answered neither 429
/// nor a failure of its own; the answer can still be a 404. Without a server it was Zenodo.
pub(crate) fn foptionalsExplainFollowedDoi(sHost: &str, iStatus: u16) -> Option<String> {
    let sAsked = if sHost.is_empty() { "Zenodo" } else { sHost };
    (iStatus == 429 || iStatus >= 500).then(|| format!("{sAsked} answered {iStatus} while the DOI was being followed"))
}

/// Say why one request got no answer. The kinds `rate-limited` and `server-error` are only for
/// Zenodo itself; `foptionalsExplainFollowedDoi` is for the server that a DOI leads to.
pub(crate) fn fsExplainSilence(sKind: &str, sHost: &str) -> String {
    match sKind {
        "connect-timeout" => format!("{sHost} did not accept a connection within 120 s"),
        "read-timeout" => format!("{sHost} did not answer within 120 s"),
        "rate-limited" => "Zenodo asked vaibify to slow down (it answered 429)".into(),
        "server-error" => "Zenodo reported a failure on its own side (a 5xx answer)".into(),
        _ => format!("the connection to {sHost} failed or dropped"),
    }
}

fn fsDescribeDuration(dSeconds: f64) -> String {
    if dSeconds < 90.0 { format!("{:.0} s", dSeconds.round_ties_even().max(1.0)) } else { format!("{:.0} minutes", (dSeconds / 60.0).round_ties_even()) }
}

/// Say that Zenodo never answered. Each try has a sentence for the user and a technical one.
/// What was downloaded before is kept, so that the next attempt goes on from there.
pub(crate) fn fjsonDescribeSilentZenodo(listTries: &[(String, String)], dSeconds: f64, sDoi: &str, sDownload: &str, iSaved: u64, iExpected: u64) -> Value {
    let (iTries, sDuration) = (listTries.len(), fsDescribeDuration(dSeconds));
    let saTechnical: Vec<String> = listTries.iter().enumerate().skip(iTries.saturating_sub(I_TRIES_SHOWN)).map(|(iTry, tTry)| format!("try {}: {}", iTry + 1, tTry.1)).collect();
    let sTechnical = saTechnical.join("; ");
    let sLast = listTries.last().map_or("", |tTry| tTry.0.as_str());
    let sSentence = format!("vaibify could not reach Zenodo to find the archived image. It tried {iTries} time{} over {sDuration}; the last try failed because {sLast}. Zenodo is often slow or briefly unavailable. Try again starts a new round of tries; Check connection shows whether this network or Zenodo is the slow side.", if iTries == 1 { "" } else { "s" });
    json!({"sMessage":format!("Zenodo did not answer {iTries} tries to locate the deposit {sDoi} over {sDuration} ({sTechnical})"),
        "dictFailure":{"sFailureClass":"zenodo-unreachable", "bPartialKept":true, "sSentence":sSentence, "sAcquisitionId":sDownload, "iBytesOnDisk":iSaved, "iExpectedBytes":iExpected, "sTechnicalDetail":sTechnical}})
}

/// Say that the file had the wrong hash twice. Nothing of it is kept.
pub(crate) fn fjsonDescribeWrongHash(recordArchive: &ArchiveRecord, sActual: &str, sDownload: &str) -> Value {
    let fsShorten = |sHash: &str| sHash.chars().take(19).collect::<String>();
    json!({"sMessage":format!("the deposit did not match its hash: the envelope records {}... and the download hashed to {}... twice; nothing was loaded", fsShorten(recordArchive.sHash), fsShorten(sActual)),
        "dictFailure":{"sFailureClass":"hash-mismatch", "bPartialKept":false, "sAcquisitionId":sDownload, "iBytesOnDisk":0, "iExpectedBytes":recordArchive.iBytes}})
}

/// Read the title of a deposit as one short line. It only names the deposit to the user;
/// which one is fetched never depends on it.
pub(crate) fn fsReadDepositTitle(jsonPublished: &Value) -> String {
    let saWords: Vec<&str> = fsRead(&jsonPublished["metadata"], "title").split(|sCharacter| fbIsPythonWhitespace(u32::from(sCharacter))).filter(|sWord| !sWord.is_empty()).collect();
    let sTitle: String = saWords.join(" ").chars().filter(|&sCharacter| fbIsPythonPrintable(u32::from(sCharacter))).collect();
    if sTitle.chars().count() <= I_TITLE_CHARACTERS { return sTitle; }
    let sStart: String = sTitle.chars().take(I_TITLE_CHARACTERS - 1).collect();
    format!("{}…", sStart.trim_end_matches(' '))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fjsonMakeDeposit() -> Value { json!({"sVersionDoi":"10.5281/zenodo.7", "sTarballName":"image.tar.gz", "sTarballSha256":format!("sha256:{}", "a".repeat(64)), "iTarballBytes":10, "sZenodoService":"zenodo"}) }

    #[test]
    fn fnRequireACheckableArchive() {
        let jsonWhole = fjsonMakeDeposit();
        assert_eq!(frecordRequireArchive(&jsonWhole).unwrap().iBytes, 10);
        for (sField, jsonBad, sReason) in [("sVersionDoi", json!(""), "names no DOI"), ("sTarballName", json!(null), "names no DOI"), ("sTarballSha256", json!("sha256:abc"), "names no DOI"), ("sVersionDoi", json!("10.9999/other.7"), "'10.9999/other.7' is not a Zenodo DOI"), ("iTarballBytes", json!(0), "records no size"), ("iTarballBytes", json!(-4), "records no size")] {
            let mut jsonDeposit = jsonWhole.clone();
            jsonDeposit[sField] = jsonBad;
            assert!(frecordRequireArchive(&jsonDeposit).unwrap_err().contains(sReason), "{jsonDeposit}");
        }
        for (sService, sDoi, sSite) in [("zenodo", "10.5072/zenodo.1", "zenodo"), (" sandbox ", "10.5281/zenodo.1", "sandbox"), ("", " 10.5072/zenodo.1", "sandbox"), ("", "10.5281/zenodo.1", "zenodo")] {
            assert_eq!(fsNameArchiveSite(&json!({"sZenodoService":sService, "sVersionDoi":sDoi})).unwrap(), sSite);
        }
        assert!(fsNameArchiveSite(&json!({"sZenodoService":7, "sVersionDoi":"10.5281/zenodo.7"})).unwrap_err().contains("is damaged"));
        assert!(fsNameArchiveSite(&json!({"sZenodoService":"elsewhere"})).unwrap_err().contains("('elsewhere')"));
    }

    #[test]
    fn fnReuseOnlyTheSameLoadedArchive() {
        let jsonDeposit = fjsonMakeDeposit();
        let jsonNote = json!({"sTarballSha256":jsonDeposit["sTarballSha256"], "sVersionDoi":"10.5281/zenodo.7", "sLoadedImageId":"sha256:i"});
        assert!(fbHoldsLoadedArchive(&jsonNote, &jsonDeposit, "sha256:i"));
        assert!(!fbHoldsLoadedArchive(&jsonNote, &jsonDeposit, "sha256:j"));
        assert!(!fbHoldsLoadedArchive(&json!({"sTarballSha256":jsonDeposit["sTarballSha256"], "sVersionDoi":"10.5281/zenodo.7", "sLoadedImageId":""}), &jsonDeposit, ""));
        for (sField, sOther) in [("sTarballSha256", format!("sha256:{}", "b".repeat(64))), ("sVersionDoi", "10.5281/zenodo.8".into())] {
            let mut jsonChanged = jsonNote.clone();
            jsonChanged[sField] = json!(sOther);
            assert!(!fbHoldsLoadedArchive(&jsonChanged, &jsonDeposit, "sha256:i"), "{sField}");
        }
        assert!(!fbHoldsLoadedArchive(&json!({"sVersionDoi":"", "sLoadedImageId":"sha256:i"}), &json!({}), "sha256:i"));
    }

    #[test]
    fn fnRefuseAnImageForAnotherPlatform() {
        let listAttempts = [json!({"sLink":"registry pull", "bSucceeded":false, "sDetail":"no route", "dictFailure":{}}), json!({"sLink":"archived deposit", "bSucceeded":true, "sDetail":""})];
        let fjsonDescribe = |sPlatform: &str, jsonImage: Value, sProcessor: &str, bAllow: bool| fjsonDescribeObtained("x@sha256:p", ("sha256:i", "archive"), sPlatform, &jsonImage, sProcessor, bAllow, &listAttempts);
        let jsonArm = json!({"sId":"sha256:i", "sOs":"", "sArchitecture":"ARM64"});
        let jsonNative = fjsonDescribe("arm64", jsonArm.clone(), " ARM64", false).unwrap();
        assert_eq!((jsonNative["bEmulated"].as_bool(), jsonNative["sObtainedPlatform"].as_str()), (Some(false), Some("linux/arm64")));
        assert_eq!(fjsonDescribe("linux/arm64", jsonArm.clone(), "amd64", true).unwrap()["bEmulated"], true);
        assert!(fjsonDescribe("linux/arm64", jsonArm.clone(), "amd64", false).unwrap_err().contains("--allow-emulation"));
        assert!(fjsonDescribe("linux/arm64", jsonArm.clone(), "", true).unwrap_err().contains("did not report its architecture"));
        assert!(fjsonDescribe("amd64", jsonArm.clone(), "amd64", true).unwrap_err().ends_with("Links tried: registry pull: failed (no route); archived deposit: served."));
        assert!(fjsonDescribe(" ", jsonArm, "arm64", true).unwrap_err().contains("no required platform"));
        assert!(fjsonDescribe("arm64", Value::Null, "arm64", true).unwrap_err().contains("could not be inspected"));
        assert!(foptionalsSkipRegistry("sha256:i").is_some() && foptionalsSkipRegistry("x@sha256:p").is_none());
    }

    #[test]
    fn fnExplainAnImageThatNoWayGave() {
        let listAttempts = [json!({"sLink":"registry pull", "bSucceeded":false, "sDetail":"no", "dictFailure":{"a":1}}), json!({"sLink":"archived deposit", "bSucceeded":false, "sDetail":"", "dictFailure":{"b":2}})];
        let jsonNone = fjsonDescribeNoImage("x@sha256:p", &listAttempts);
        assert_eq!(jsonNone["dictFailure"], json!({"b":2}));
        assert_eq!(jsonNone["sMessage"], "no link of the chain yielded x@sha256:p. Links tried: registry pull: failed (no); archived deposit: failed.");
        let jsonDeposit = fjsonMakeDeposit();
        let jsonWrong = fjsonDescribeWrongHash(&frecordRequireArchive(&jsonDeposit).unwrap(), "sha256:bbbbbbbbbbbbbbbbbbbbbb", "d");
        assert!(jsonWrong["sMessage"].as_str().unwrap().contains("sha256:bbbbbbbbbbbb... twice") && jsonWrong["dictFailure"]["bPartialKept"] == false);
    }

    #[test]
    fn fnWaitForZenodoWithinTheTimeAllowed() {
        assert_eq!(foptionaldPlanLookupWait(1, 1.0, 0.0), Some(5.0));
        assert_eq!(foptionaldPlanLookupWait(3, 0.5, 0.0), Some(10.0));
        assert_eq!(foptionaldPlanLookupWait(40, 1.0, 0.0), Some(120.0));
        assert_eq!(foptionaldPlanLookupWait(40, 1.0, 1680.0), None);
        let listTries: Vec<(String, String)> = (1..=7).map(|iTry| (format!("reason {iTry}"), format!("detail {iTry}"))).collect();
        let jsonSilent = fjsonDescribeSilentZenodo(&listTries, 150.0, "10.5281/zenodo.7", "d", 3, 9);
        let sMessage = jsonSilent["sMessage"].as_str().unwrap();
        assert!(sMessage.contains("(try 3: detail 3;") && sMessage.contains("over 2 minutes") && jsonSilent["dictFailure"]["bPartialKept"] == true, "{sMessage}");
        assert!(jsonSilent["dictFailure"]["sSentence"].as_str().unwrap().contains("because reason 7."));
        assert!(fjsonDescribeSilentZenodo(&listTries[..1], 0.2, "d", "d", 0, 9)["dictFailure"]["sSentence"].as_str().unwrap().contains("tried 1 time over 1 s;"));
        assert_eq!((foptionalsExplainFollowedDoi("doi.org", 503).as_deref(), foptionalsExplainFollowedDoi("doi.org", 429).is_some(), foptionalsExplainFollowedDoi("doi.org", 500).is_some(), foptionalsExplainFollowedDoi("doi.org", 499)), (Some("doi.org answered 503 while the DOI was being followed"), true, true, None));
        assert!(foptionalsExplainFollowedDoi("", 502).unwrap().starts_with("Zenodo answered 502"));
        assert!(fsExplainSilence("read-timeout", "zenodo.org").contains("zenodo.org did not answer") && fsExplainSilence("", "doi.org").contains("doi.org failed"));
    }

    #[test]
    fn fnShowATitleAsOneShortLine() {
        assert_eq!(fsReadDepositTitle(&json!({"metadata":{"title":" a\n\u{200b}b  c "}})), "a b c");
        assert_eq!(fsReadDepositTitle(&json!({"metadata":{"title":"é".repeat(120)}})), "é".repeat(120));
        let sLong = fsReadDepositTitle(&json!({"metadata":{"title":format!("{} {}", "x".repeat(118), "y".repeat(9))}}));
        assert_eq!(sLong, format!("{}…", "x".repeat(118)));
        assert_eq!(fsReadDepositTitle(&Value::Null), "");
    }
}
