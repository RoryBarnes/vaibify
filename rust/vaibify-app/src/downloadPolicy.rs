//! What to do with each answer while an archived image is downloaded, and which partly
//! downloaded files can be continued. Nothing here asks a server or changes a file. The hash
//! of the finished file is still checked against the project's own record: continuing a
//! download can cost time, but it never makes wrong bytes acceptable.
#![forbid(unsafe_code)]

use serde_json::{json, Value};
use crate::calendarClock::{foptionaliReadUtcMicroseconds, I_UNIX_EPOCH_MICROSECONDS};
use crate::imageDeposit::fsTrim;
use crate::stepRepoPaths::fsReadText;

const I_ATTEMPTS: u32 = 6;
const SA_MONTHS: [&str; 12] = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/// What one answer of the server means for the download.
#[derive(Debug, PartialEq)]
pub(crate) enum DownloadDecision {
    /// Read this many bytes and add them to the file. Zero means that it is complete.
    Read(u64),
    /// Try again later. The server may have said after how many seconds.
    Retry { sReason: String, dSeconds: f64 },
    /// Discard the saved bytes and begin again.
    Restart(String),
    /// Stop, and say whether the saved bytes are kept.
    Stop { sSentence: String, sKind: &'static str, bKeep: bool, sDetail: String },
}

pub(crate) fn fsDescribeSize(iBytes: u64) -> String { format!("{:.0} MB", iBytes as f64 / 1e6) }

/// Read how many seconds the server asks to wait, at most ten minutes. It gives a number or a
/// date. Anything else asks for nothing. `iNowMicroseconds` counts from 1970 in UTC.
fn fdReadWait(sHeader: &str, iNowMicroseconds: i64) -> f64 {
    let sText = fsTrim(sHeader);
    if !sText.is_empty() && sText.bytes().all(|iByte| iByte.is_ascii_digit()) { return sText.parse::<f64>().unwrap_or(600.0).min(600.0); }
    let saParts: Vec<&str> = sText.split(' ').collect();
    let [_, sDay, sMonth, sYear, sTime, "GMT"] = saParts[..] else { return 0.0 };
    let Some(iMonth) = SA_MONTHS.iter().position(|sName| *sName == sMonth) else { return 0.0 };
    foptionaliReadUtcMicroseconds(&format!("{sYear}-{:02}-{sDay}T{sTime}+00:00", iMonth + 1)).map_or(0.0, |iThen| ((iThen - I_UNIX_EPOCH_MICROSECONDS - iNowMicroseconds) as f64 / 1e6).clamp(0.0, 600.0))
}

/// Read `bytes first-last/total` from the header that names the part being sent.
fn foptionaltReadRange(sHeader: &str) -> Option<(u64, u64, u64)> {
    let fiRead = |sDigits: &str| if sDigits.bytes().all(|iByte| iByte.is_ascii_digit()) { sDigits.parse::<u64>().ok() } else { None };
    let sRange = fsTrim(sHeader).strip_prefix("bytes")?;
    let (sPart, sTotal) = sRange.strip_prefix(|sCharacter| char::is_whitespace(sCharacter)).map(fsTrim)?.split_once('/')?;
    let (sFirst, sLast) = sPart.split_once('-')?;
    Some((fiRead(sFirst)?, fiRead(sLast)?, fiRead(sTotal)?))
}

fn frecordStopForChange(iServed: i64, iExpected: u64, sHeader: &str) -> DownloadDecision {
    DownloadDecision::Stop { sSentence: format!("The archived file is not the one this project recorded: Zenodo reports {iServed} bytes and the project's envelope records {iExpected}. The download was stopped and the partial file deleted; the deposit may have been replaced."), sKind: "deposit-changed", bKeep: false, sDetail: format!("{sHeader} {iServed}") }
}

/// Decide what the server's answer means. `jsonHeaders` has lowercase names. `iSaved` bytes are
/// on disk, of `iExpected`. `bRestarted` says that a refused range already made it begin again.
pub(crate) fn frecordJudgeAnswer(iStatus: u16, sStatusText: &str, jsonHeaders: &Value, iSaved: u64, iExpected: u64, bRestarted: bool, iNowMicroseconds: i64) -> DownloadDecision {
    let fsHeader = |sName: &str| jsonHeaders[sName].as_str().unwrap_or_default();
    let frecordRetry = |sReason: String| DownloadDecision::Retry { sReason, dSeconds: 0.0 };
    let sLength = fsTrim(fsHeader("content-length"));
    let bNumber = sLength.strip_prefix('-').unwrap_or(sLength).bytes().all(|iByte| iByte.is_ascii_digit()) && sLength.len() > 1;
    let optionaliLength = sLength.parse::<i64>().ok().or(bNumber.then_some(i64::MAX)); // A length too large for a number is no length of this file.
    let sEncoding = fsTrim(fsHeader("content-encoding")).to_lowercase();
    if !["", "identity"].contains(&sEncoding.as_str()) {
        return DownloadDecision::Stop { sSentence: "The server compressed the transfer, so the bytes received would not be the archived file's own and the download could not be resumed. The download was stopped.".into(), sKind: "compressed-transfer", bKeep: true, sDetail: format!("Content-Encoding: {sEncoding}") };
    }
    let sType = fsHeader("content-type").to_lowercase();
    if [200, 206, 403].contains(&iStatus) && sType.contains("text/html") {
        return DownloadDecision::Stop { sSentence: "Zenodo returned a web page instead of the file. This usually means a network login page (hotel or campus Wi-Fi) or an automated-traffic check is in the way. Open a browser, log in to the network if it asks, then try again.".into(), sKind: "challenge-page", bKeep: true, sDetail: format!("HTTP {iStatus}, {sType}") };
    }
    match iStatus {
        429 | 500 | 502 | 503 | 504 => DownloadDecision::Retry { sReason: format!("Zenodo answered {iStatus} {sStatusText}"), dSeconds: fdReadWait(fsHeader("retry-after"), iNowMicroseconds) },
        400 | 401 | 403 | 404 | 410 => DownloadDecision::Stop { sSentence: format!("The author's archived environment is no longer available from Zenodo (it answered {iStatus}). Nothing can be downloaded; contact the author, or build from the Dockerfile, which cannot reproduce the archived bytes."), sKind: "not-available", bKeep: false, sDetail: format!("HTTP {iStatus}") },
        416 if iSaved == iExpected => DownloadDecision::Read(0),
        416 if bRestarted => frecordRetry("the server would not serve the remaining bytes (416)".into()),
        416 => DownloadDecision::Restart("the server said the saved bytes do not match the file (416)".into()),
        200 if iSaved > 0 => DownloadDecision::Restart("the server would not resume".into()),
        200 => match optionaliLength {
            Some(iLength) if u64::try_from(iLength) != Ok(iExpected) => frecordStopForChange(iLength, iExpected, "Content-Length"),
            _ => DownloadDecision::Read(iExpected),
        },
        206 => {
            let Some((iFirst, iLast, iTotal)) = foptionaltReadRange(fsHeader("content-range")) else { return frecordRetry("the server's 206 answer named no byte range".into()) };
            if iTotal != iExpected { return frecordStopForChange(i64::try_from(iTotal).unwrap_or(i64::MAX), iExpected, "Content-Range total"); }
            if iFirst != iSaved || iLast < iFirst || iLast >= iTotal { return frecordRetry(format!("the server answered bytes {iFirst}-{iLast} where {iSaved}- was asked for")); }
            let iPart = iLast - iFirst + 1;
            if optionaliLength.is_some_and(|iLength| u64::try_from(iLength) != Ok(iPart)) { return frecordRetry("the server's part length disagrees with its range".into()); }
            DownloadDecision::Read(iPart)
        }
        _ => frecordRetry(format!("Zenodo gave an unexpected answer ({iStatus})")),
    }
}

/// Count an attempt that failed. Only bytes beyond the furthest point so far are progress, so
/// a server that always stops at the same place uses up the attempts.
pub(crate) fn ftCountFailure(iSaved: u64, iFurthest: u64, iWithoutProgress: u32) -> (u64, u32) {
    if iSaved > iFurthest { (iSaved, 0) } else { (iFurthest, iWithoutProgress + 1) }
}

/// Give the longest wait before the next attempt, or stop after six without progress. The
/// caller picks a random time up to it, unless the server named one.
pub(crate) fn fdPlanWait(iWithoutProgress: u32, iSaved: u64, iExpected: u64, sFailure: &str) -> Result<f64, String> {
    if iWithoutProgress < I_ATTEMPTS { return Ok((2.5 * f64::from(1_u32 << iWithoutProgress)).min(120.0)); }
    Err(format!("The download stopped after {I_ATTEMPTS} attempts in a row that got no further than {} of {} (last: {sFailure}). The bytes downloaded so far are kept; Try again continues from there.", fsDescribeSize(iSaved), fsDescribeSize(iExpected)))
}

/// Say that the disk is too full for the rest of the file and a quarter more, or nothing.
pub(crate) fn foptionalsRefuseFullDisk(iSaved: u64, iExpected: u64, iFree: u64) -> Option<String> {
    let dNeeded = (iExpected.saturating_sub(iSaved) as f64 * 1.25).floor();
    (dNeeded > iFree as f64).then(|| format!("There is not enough free space on this disk to finish the download: about {:.1} GB is needed and {:.1} GB is free. Free some space, then try again; the {} already downloaded are kept.", dNeeded / 1e9, iFree as f64 / 1e9, fsDescribeSize(iSaved)))
}

/// Give the name under which an archive is stored. The record of a deposit chooses it, so it
/// must not be a path or the name of one of the download's own files.
pub(crate) fn fsRequireArchiveName(sName: &str) -> Result<&str, String> {
    if sName.is_empty() { return Ok("image.tar"); }
    let bPlain = sName.len() <= 255 && sName.starts_with(|sCharacter| char::is_ascii_alphanumeric(&sCharacter)) && sName.bytes().all(|iByte| iByte.is_ascii_alphanumeric() || b"._-".contains(&iByte));
    let sPlain = sName.to_ascii_lowercase(); // On a Mac, `Lock` and `lock` are one file.
    if bPlain && !["lock", "download.json"].contains(&sPlain.as_str()) && !sPlain.ends_with(".part") { return Ok(sName); }
    Err("the deposit names its archive in a way that a download cannot be stored under; the record must be corrected".into())
}

/// Report whether a folder's name is one that a download gives. Only such a folder may be
/// deleted by name: `..` would be the folder above.
pub(crate) fn fbIsDownloadFolder(sName: &str) -> bool {
    sName.strip_prefix("acquisition-").or_else(|| sName.strip_prefix("tmp")).is_some_and(|sRest| !sRest.is_empty() && sRest.bytes().all(|iByte| iByte.is_ascii_alphanumeric() || iByte == b'_'))
}

/// Describe a download before its first byte. `jsonDeposit` is the project's record of the archive.
pub(crate) fn fjsonDescribeDownload(sFolder: &str, jsonDeposit: &Value, jsonPurpose: &Value, sNow: &str) -> Result<Value, String> {
    let _ = fsRequireArchiveName(fsReadText(jsonDeposit, "sTarballName")?)?;
    let iExpected = jsonDeposit["iTarballBytes"].as_u64().filter(|iBytes| *iBytes > 0).ok_or("the project's record of its archive must give the size in bytes")?;
    Ok(json!({"sSchemaVersion":"1", "sAcquisitionId":sFolder, "sTarballName":fsReadText(jsonDeposit, "sTarballName")?, "sTarballSha256":fsReadText(jsonDeposit, "sTarballSha256")?,
        "iExpectedBytes":iExpected, "sVersionDoi":fsReadText(jsonDeposit, "sVersionDoi")?, "sZenodoService":fsReadText(jsonDeposit, "sZenodoService")?,
        "sFileUrl":"", "iDurableBytes":0, "iHighWaterBytes":0, "sStartedIso":sNow, "sLastByteIso":"", "sLastFailure":"", "dictPurpose":jsonPurpose}))
}

/// Read the description that a download keeps beside its bytes, or nothing if it cannot be used.
pub(crate) fn foptionaljsonReadDownload(sText: &str) -> Option<Value> {
    serde_json::from_str::<Value>(sText).ok().filter(|jsonDownload| jsonDownload["sSchemaVersion"] == "1")
}

/// Find how many saved bytes a new download of the same archive can keep, or nothing if this
/// one cannot be continued. Bytes after that count may be damaged and must be cut off.
pub(crate) fn foptionaliFindUsableBytes(jsonDownload: &Value, sArchiveHash: &str) -> Option<u64> {
    let bSame = !sArchiveHash.is_empty() && jsonDownload["sTarballSha256"] == sArchiveHash && fsReadText(jsonDownload, "sTarballName").is_ok_and(|sName| fsRequireArchiveName(sName).is_ok());
    bSame.then(|| jsonDownload["iDurableBytes"].as_u64().unwrap_or(0))
}

/// Say what a download folder holds. A lock that is held means that somebody is downloading;
/// `optionalbLockFree` is nothing if there is no lock.
pub(crate) fn fsClassifyDownload(sFolder: &str, optionalbLockFree: Option<bool>, bReadable: bool) -> &'static str {
    match optionalbLockFree {
        _ if sFolder.starts_with("tmp") => "legacy",
        None => "legacy",
        Some(false) => "live",
        Some(true) => if bReadable { "interrupted" } else { "unusable" },
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn frecordJudge(iStatus: u16, jsonHeaders: Value, iSaved: u64) -> DownloadDecision { frecordJudgeAnswer(iStatus, "R", &jsonHeaders, iSaved, 10, false, 0) }

    fn fsNameStop(recordFound: DownloadDecision) -> String {
        match recordFound { DownloadDecision::Stop { sKind, bKeep, .. } => format!("{sKind} {bKeep}"), recordOther => format!("{recordOther:?}") }
    }

    #[test]
    fn fnReadOnlyTheBytesAskedFor() {
        for (sRange, sLength, iSaved, iExpected) in [("bytes 4-9/10", "6", 4, 6), (" bytes  4-6/10 ", "", 4, 3), ("bytes 0-9/10", "10", 0, 10)] { assert_eq!(frecordJudge(206, json!({"content-range":sRange, "content-length":sLength}), iSaved), DownloadDecision::Read(iExpected), "{sRange}"); }
        for (sRange, sLength, sReason) in [("bytes 3-9/10", "", "4- was asked for"), ("bytes 4-3/10", "", "was asked for"), ("bytes 4-10/10", "", "was asked for"), ("bytes 4-9/10", "5", "disagrees"), ("bytes 4-9/10", "-6", "disagrees"), ("", "", "no byte range"), ("bytes 4-9/*", "", "no byte range"), ("bytes4-9/10", "", "no byte range"), ("bytes +4-9/10", "", "no byte range")] {
            assert!(matches!(frecordJudge(206, json!({"content-range":sRange, "content-length":sLength}), 4), DownloadDecision::Retry { sReason: sFound, .. } if sFound.contains(sReason)), "{sRange}");
        }
        assert_eq!(fsNameStop(frecordJudge(206, json!({"content-range":"bytes 4-9/11"}), 4)), "deposit-changed false");
        assert_eq!(frecordJudge(200, json!({"content-length":"10"}), 0), DownloadDecision::Read(10));
        assert_eq!(frecordJudge(200, json!({}), 0), DownloadDecision::Read(10));
        assert_eq!(fsNameStop(frecordJudge(200, json!({"content-length":"9"}), 0)), "deposit-changed false");
        for sLength in ["99999999999999999999", "-99999999999999999999"] {
            assert_eq!(fsNameStop(frecordJudge(200, json!({"content-length":sLength}), 0)), "deposit-changed false");
            assert!(matches!(frecordJudge(206, json!({"content-range":"bytes 4-9/10", "content-length":sLength}), 4), DownloadDecision::Retry { .. }));
        }
        assert!(matches!(frecordJudge(200, json!({}), 1), DownloadDecision::Restart(_)));
    }

    #[test]
    fn fnStopOrTryAgain() {
        assert_eq!(frecordJudge(416, json!({}), 10), DownloadDecision::Read(0));
        assert!(matches!(frecordJudge(416, json!({}), 4), DownloadDecision::Restart(_)));
        assert!(matches!(frecordJudgeAnswer(416, "", &json!({}), 4, 10, true, 0), DownloadDecision::Retry { .. }));
        for iStatus in [400, 401, 403, 404, 410] { assert_eq!(fsNameStop(frecordJudge(iStatus, json!({}), 4)), "not-available false"); }
        for iStatus in [200, 206, 403] { assert_eq!(fsNameStop(frecordJudge(iStatus, json!({"content-type":"Text/HTML; charset=x"}), 4)), "challenge-page true"); }
        assert_eq!(fsNameStop(frecordJudge(206, json!({"content-encoding":" GZIP"}), 4)), "compressed-transfer true");
        assert_eq!(frecordJudge(503, json!({"retry-after":"7", "content-encoding":"identity"}), 4), DownloadDecision::Retry { sReason: "Zenodo answered 503 R".into(), dSeconds: 7.0 });
        assert!(matches!(frecordJudge(302, json!({}), 4), DownloadDecision::Retry { sReason, .. } if sReason.contains("unexpected")));
        for (sHeader, dExpected) in [("9999", 600.0), ("Thu, 01 Jan 1970 00:00:30 GMT", 30.0), ("Fri, 02 Jan 1970 00:00:30 GMT", 600.0), ("Wed, 31 Dec 1969 23:59:30 GMT", 0.0), ("soon", 0.0), ("-3", 0.0), ("", 0.0)] { assert_eq!(fdReadWait(sHeader, 0), dExpected, "{sHeader}"); }
    }

    #[test]
    fn fnGiveUpWithoutProgress() {
        assert_eq!((ftCountFailure(5, 4, 3), ftCountFailure(4, 4, 3), ftCountFailure(0, 4, 0)), ((5, 0), (4, 4), (4, 1)));
        assert_eq!([0, 1, 2, 5].map(|iCount| fdPlanWait(iCount, 0, 1, "x").unwrap()), [2.5, 5.0, 10.0, 80.0]);
        assert!(fdPlanWait(6, 2_000_000, 9_000_000, "x").unwrap_err().contains("than 2 MB of 9 MB (last: x)"));
        assert_eq!((foptionalsRefuseFullDisk(6, 10, 5), foptionalsRefuseFullDisk(20, 10, 0)), (None, None));
        assert!(foptionalsRefuseFullDisk(6, 10, 4).unwrap().contains("not enough free space"));
    }

    #[test]
    fn fnContinueOnlyTheSameArchive() {
        for sName in ["lock", "Lock", "download.json", "Download.JSON", "a.part", "a.Part", "../a", "a/b", ".a", "a b", "a\n", "é"] { assert!(fsRequireArchiveName(sName).is_err(), "{sName}"); }
        assert_eq!((fsRequireArchiveName(""), fsRequireArchiveName("a.tar.gz")), (Ok("image.tar"), Ok("a.tar.gz")));
        for sName in ["", ".", "..", "acquisition-", "acquisition-/..", "tmp", "other", "acquisition-a.b"] { assert!(!fbIsDownloadFolder(sName), "{sName}"); }
        assert!(fbIsDownloadFolder("acquisition-a_9") && fbIsDownloadFolder("tmpx1"));
        let mut jsonDownload = fjsonDescribeDownload("acquisition-a", &json!({"sTarballName":"a.tar", "sTarballSha256":"h", "iTarballBytes":9}), &json!({}), "t").unwrap();
        jsonDownload["iDurableBytes"] = json!(5);
        assert_eq!((foptionaljsonReadDownload(&jsonDownload.to_string()), foptionaliFindUsableBytes(&jsonDownload, "h")), (Some(jsonDownload.clone()), Some(5)));
        assert_eq!((foptionaliFindUsableBytes(&jsonDownload, "i"), foptionaliFindUsableBytes(&json!({"sTarballSha256":""}), "")), (None, None));
        for jsonSize in [json!(null), json!(0), json!(-1), json!("9"), json!(9.0)] { assert!(fjsonDescribeDownload("a", &json!({"iTarballBytes":jsonSize}), &json!({}), "t").unwrap_err().contains("size in bytes")); }
        jsonDownload["sTarballName"] = json!("lock");
        assert_eq!(foptionaliFindUsableBytes(&jsonDownload, "h"), None);
        assert!(fjsonDescribeDownload("a", &jsonDownload, &json!({}), "t").is_err());
        for sText in ["", "{", "[]", "{}", "{\"sSchemaVersion\":\"2\"}"] { assert_eq!(foptionaljsonReadDownload(sText), None, "{sText}"); }
        assert_eq!([("tmpa", None, true), ("tmpa", Some(false), true), ("acquisition-a", None, true), ("acquisition-a", Some(false), true), ("acquisition-a", Some(true), true), ("acquisition-a", Some(true), false)].map(|(sFolder, optionalbFree, bReadable)| fsClassifyDownload(sFolder, optionalbFree, bReadable)), ["legacy", "legacy", "legacy", "live", "interrupted", "unusable"]);
    }
}
