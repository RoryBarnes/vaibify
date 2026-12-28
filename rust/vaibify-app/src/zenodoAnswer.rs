//! What an answer of Zenodo means: which addresses may be asked, whether a reader without a
//! login is served a record, and whether a deposit holds the files that vaibify sent. Nothing
//! here asks a server. An answer that says nothing is `unchecked`, never a verdict.
#![forbid(unsafe_code)]

use serde_json::{json, Value};
use std::collections::BTreeMap;
use vaibify_domain::pythonWhitespace::fbIsPythonWhitespace;
use crate::credentialRedactor::{fsRedactAddress, fsRedactCredentials};
use crate::dockerContainerRead::fbIsLowercaseHexIdentifier;
use crate::imageDeposit::fsTrim;
use crate::stepRepoPaths::fsReadText;

/// The hosts that a record's files and pages may come from.
pub(crate) const SA_ZENODO_ORIGINS: [&str; 2] = ["https://zenodo.org", "https://sandbox.zenodo.org"];

/// Name the scheme and host of an address in lower case, or give nothing. A port or a login
/// in the address belongs to the host, so that it never equals a known one. So does a
/// backslash: programs disagree about whether it ends the host.
fn fsReadOrigin(sAddress: &str) -> String {
    let Some((sScheme, sRest)) = sAddress.split_once("://") else { return String::new() };
    let sHost = sRest.split(['/', '?', '#']).next().unwrap_or_default();
    if sHost.is_empty() || sScheme.is_empty() || !sScheme.bytes().all(|iByte| iByte.is_ascii_alphanumeric()) { return String::new(); }
    format!("{sScheme}://{sHost}").to_lowercase()
}

/// Refuse an address outside the known hosts. This comes before every request, also before
/// each one that follows a redirect. An address with an `@` may hold a login, so that nothing
/// of it is shown.
pub(crate) fn fsRequireKnownHost(sAddress: &str, saOrigins: &[&str]) -> Result<String, String> {
    let sOrigin = fsReadOrigin(sAddress);
    if !sAddress.contains(char::is_control) && saOrigins.contains(&sOrigin.as_str()) { return Ok(sOrigin); }
    let sShown = if sAddress.contains('@') { "an address with an @ sign".to_string() } else if sOrigin.is_empty() { "a URL with no host".to_string() } else { sOrigin.replace(char::is_control, "?") };
    Err(format!("refusing to fetch from {sShown}: it is not a Zenodo host this vaibify knows ({})", saOrigins.join(", ")))
}

/// Follow a redirect by one step. `bLogin` says whether the login was sent to `sAddress`, and
/// the answer whether it may go along. Once another host was asked, it never comes back. An
/// address relative to the page is refused.
pub(crate) fn ftFollowRedirect(sAddress: &str, sLocation: &str, bLogin: bool, saOrigins: &[&str]) -> Result<(String, bool), String> {
    let sOrigin = fsRequireKnownHost(sAddress, saOrigins)?;
    let sNext = match sLocation {
        sPlace if sPlace.starts_with("//") => format!("https:{sPlace}"),
        sPlace if sPlace.starts_with('/') => format!("{sOrigin}{sPlace}"),
        sPlace => sPlace.to_string(),
    };
    let sNextOrigin = fsRequireKnownHost(&sNext, saOrigins)?;
    Ok((sNext, bLogin && sNextOrigin == sOrigin))
}

/// Hide the credentials in an answer before it is shown. Every run of blanks becomes one.
fn fsHideCredentials(sMessage: &str) -> String {
    let saWords: Vec<String> = sMessage.split(|sCharacter| fbIsPythonWhitespace(u32::from(sCharacter))).filter(|sWord| !sWord.is_empty()).map(fsRedactAddress).collect();
    fsRedactCredentials(&saWords.join(" "))
}

/// Say what kind of refusal a status is, and describe it. Nothing means that it is none.
pub(crate) fn foptionaltExplainRefusal(iStatus: u16, sBody: &str) -> Option<(&'static str, String)> {
    let (sKind, sText) = match iStatus {
        200..=299 => return None,
        401 | 403 => ("token-rejected", "Zenodo authentication failed"),
        404 => ("access-denied", "Zenodo resource not found"),
        429 => ("rate-limited", "Zenodo rate limit exceeded"),
        500.. => ("no-answer", "Zenodo server error"),
        _ => ("no-answer", "Zenodo API error"),
    };
    let sStart: String = sBody.chars().take(500).collect();
    Some((sKind, format!("{sText} ({iStatus}): {}", fsHideCredentials(&sStart))))
}

/// Judge whether Zenodo serves a record's files to a reader. The request carried no login.
pub(crate) fn fjsonJudgeRecord(sRecord: &str, iStatus: u16, baBody: &[u8]) -> Value {
    let fjsonDescribe = |sState: &str, sReason: String, jsonRecord: Value| json!({"sRecordId": sRecord, "sState": sState, "sReason": sReason, "dictRecord": jsonRecord});
    if [401, 403, 404, 410].contains(&iStatus) {
        return fjsonDescribe("not-public", format!("Zenodo does not serve record {sRecord} to a reader: it is unpublished, deleted, or the id is wrong."), Value::Null);
    }
    if iStatus != 200 { return fjsonDescribe("unchecked", format!("Zenodo answered record {sRecord} with HTTP {iStatus}, which says neither; verify again later."), Value::Null); }
    let jsonRecord = serde_json::from_slice::<Value>(baBody).unwrap_or(Value::Null);
    if !jsonRecord.is_object() { return fjsonDescribe("unchecked", format!("Zenodo's answer for record {sRecord} was not a record; verify again later."), Value::Null); }
    match jsonRecord["metadata"]["access_right"].as_str().unwrap_or_default() {
        "open" => fjsonDescribe("public", format!("Zenodo serves record {sRecord}'s files to readers."), jsonRecord),
        "embargoed" => {
            let sDate = jsonRecord["metadata"]["embargo_date"].as_str().filter(|sDate| !sDate.is_empty()).unwrap_or("an unstated date");
            fjsonDescribe("not-public", format!("Zenodo record {sRecord} is embargoed until {}. Its files become public then; verify again after that date.", sDate.chars().take(40).collect::<String>()), Value::Null)
        }
        "restricted" | "closed" => fjsonDescribe("not-public", format!("Zenodo record {sRecord} restricts its files. Edit the record on Zenodo, set its files to public, and publish the edit; its DOI does not change."), Value::Null),
        _ => fjsonDescribe("unchecked", format!("Zenodo's answer for record {sRecord} names no access level vaibify knows; verify again later."), Value::Null),
    }
}

/// Read the list of files in an answer. A damaged list, or an answer that is no record, is an
/// error, never an empty list.
fn flistReadFiles(jsonRecord: &Value) -> Result<Vec<&Value>, String> {
    if !jsonRecord.is_object() { return Err("Zenodo's answer is not a record".into()); }
    match &jsonRecord["files"] {
        Value::Null => Ok(Vec::new()),
        Value::Array(listFiles) if listFiles.iter().all(Value::is_object) => Ok(listFiles.iter().collect()),
        _ => Err("Zenodo's list of files is damaged".into()),
    }
}

/// Find the address of one file, or nothing if the record lists no file of that name.
pub(crate) fn foptionalsFindFile<'a>(jsonRecord: &'a Value, sName: &str) -> Result<Option<&'a str>, String> {
    let Some(jsonFile) = flistReadFiles(jsonRecord)?.into_iter().find(|jsonFile| jsonFile["key"] == sName) else { return Ok(None) };
    let sFound = ["self", "download"].iter().filter_map(|sLink| jsonFile["links"][*sLink].as_str()).find(|sAddress| !sAddress.is_empty());
    sFound.map(Some).ok_or_else(|| format!("Zenodo lists the file '{sName}' without an address"))
}

/// Read a checksum as MD5, or give nothing if it is of another kind: that is not a mismatch.
fn fsReadMd5(jsonChecksum: &Value) -> String {
    let sChecksum = fsTrim(jsonChecksum.as_str().unwrap_or_default()).to_lowercase();
    sChecksum.strip_prefix("md5:").and_then(|sRest| sRest.rsplit(':').next()).filter(|sDigest| fbIsLowercaseHexIdentifier(sDigest, 32)).unwrap_or_default().to_string()
}

/// Name every way in which a deposit differs from the files that were sent: a missing file,
/// other bytes, another size, a name that is served twice, and a file that was not sent. If
/// Zenodo gives no MD5 of a file, only its size is compared.
pub(crate) fn flistDescribeDepositDifferences(jsonDeposit: &Value, listSent: &[Value]) -> Result<Vec<String>, String> {
    let (mut dictServed, mut saFound) = (BTreeMap::new(), Vec::new());
    for jsonFile in flistReadFiles(jsonDeposit)? {
        let sKey = fsReadText(jsonFile, "key")?;
        let sName = if sKey.is_empty() { fsReadText(jsonFile, "filename")? } else { sKey };
        if dictServed.insert(sName, jsonFile).is_some() { saFound.push(format!("it serves more than one file named {sName}.")); }
    }
    for jsonSent in listSent {
        let (sName, sSent) = (fsReadText(jsonSent, "sKey")?, fsReadText(jsonSent, "sMd5")?);
        let iSent = jsonSent["iBytes"].as_i64().filter(|iBytes| *iBytes >= 0).ok_or("a file that was sent must give its size")?;
        let Some(jsonFile) = dictServed.get(sName) else {
            saFound.push(format!("it serves no file named {}.", if sName.is_empty() { "(unnamed)" } else { sName }));
            continue;
        };
        let sServed = fsReadMd5(&jsonFile["checksum"]);
        if !sServed.is_empty() && sServed != sSent { saFound.push(format!("{sName}: the archive reports md5 {sServed} and vaibify uploaded {sSent}.")); }
        let jsonSize = if jsonFile["filesize"].is_null() { &jsonFile["size"] } else { &jsonFile["filesize"] };
        let iServed = jsonSize.as_i64().unwrap_or(-1);
        if iServed != iSent { saFound.push(format!("{sName}: the archive reports {iServed} bytes and vaibify uploaded {iSent}.")); }
    }
    dictServed.retain(|sName, _| !listSent.iter().any(|jsonSent| fsReadText(jsonSent, "sKey") == Ok(*sName)));
    if !dictServed.is_empty() { saFound.push(format!("it also serves {}, which vaibify did not upload.", dictServed.into_keys().collect::<Vec<_>>().join(", "))); }
    Ok(saFound)
}

#[cfg(test)]
mod tests {
    use super::*;

    const S_MD5: &str = "0123456789abcdef0123456789abcdef";

    #[test]
    fn fnAskOnlyTheKnownHosts() {
        assert_eq!(fsRequireKnownHost("HTTPS://Zenodo.org/a b?c", &SA_ZENODO_ORIGINS).unwrap(), "https://zenodo.org");
        for sAddress in ["", "/x", "http://zenodo.org/x", "https://zenodo.org:8443/", "https://u:p@zenodo.org/", "https://zenodo.org@evil.example/", "https://zenodo.org.evil.example/", "https://evil.example\\@zenodo.org/", "https://zenodo.org\\@evil.example/", "https://zenodo.org\\.evil.example/","https://zenodo.org/\n", "https:///zenodo.org", "://zenodo.org"] {
            let sReason = fsRequireKnownHost(sAddress, &SA_ZENODO_ORIGINS).unwrap_err();
            assert!(sReason.starts_with("refusing to fetch from") && !sReason.contains("u:p"), "{sReason}");
        }
        for sAddress in ["https://me:pa ss@evil.example/x", "https://me:pa/ss@evil.example/x", "https://me:pa\u{a0}ss@evil.example"] { assert!(!fsRequireKnownHost(sAddress, &SA_ZENODO_ORIGINS).unwrap_err().contains("pa"), "{sAddress}"); }
        assert!(fsRequireKnownHost("https://evil\u{1b}.example/", &SA_ZENODO_ORIGINS).unwrap_err().contains("from https://evil?.example:"));
    }

    #[test]
    fn fnSendTheLoginOnlyToTheFirstHost() {
        let foptionaltFollow = |sLocation: &str| ftFollowRedirect("https://zenodo.org/a", sLocation, true, &SA_ZENODO_ORIGINS).ok();
        assert_eq!(foptionaltFollow("/b?c"), Some(("https://zenodo.org/b?c".into(), true)));
        assert_eq!(foptionaltFollow("//zenodo.org/b"), Some(("https://zenodo.org/b".into(), true)));
        assert_eq!(foptionaltFollow("https://sandbox.zenodo.org/b"), Some(("https://sandbox.zenodo.org/b".into(), false)));
        for sLocation in ["https://evil.example/", "//evil.example/", "http://zenodo.org/b", "b", "../b", ""] { assert_eq!(foptionaltFollow(sLocation), None, "{sLocation}"); }
        assert!(ftFollowRedirect("https://evil.example/", "https://zenodo.org/", true, &SA_ZENODO_ORIGINS).is_err());
        for sLocation in ["/c", "https://zenodo.org/c"] { assert!(!ftFollowRedirect("https://sandbox.zenodo.org/b", sLocation, false, &SA_ZENODO_ORIGINS).unwrap().1, "{sLocation}"); }
    }

    #[test]
    fn fnNameTheKindOfRefusal() {
        assert_eq!((foptionaltExplainRefusal(200, "x"), foptionaltExplainRefusal(299, "x")), (None, None));
        for (iStatus, sKind) in [(302, "no-answer"), (400, "no-answer"), (401, "token-rejected"), (403, "token-rejected"), (404, "access-denied"), (429, "rate-limited"), (500, "no-answer"), (503, "no-answer")] { assert_eq!(foptionaltExplainRefusal(iStatus, "").unwrap().0, sKind, "{iStatus}"); }
        let sShown = foptionaltExplainRefusal(400, "see  https://h/x?access_token=abc&a=1\nnow").unwrap().1;
        assert_eq!(sShown, "Zenodo API error (400): see https://h/x?a=1 now");
        assert_eq!(foptionaltExplainRefusal(400, &"é".repeat(900)).unwrap().1.matches('é').count(), 500);
    }

    #[test]
    fn fnCallARecordPublicOnlyOnEvidence() {
        let fsJudge = |iStatus: u16, sBody: &str| fjsonJudgeRecord("7", iStatus, sBody.as_bytes())["sState"].as_str().unwrap().to_string();
        assert_eq!(fsJudge(200, r#"{"metadata":{"access_right":"open"}}"#), "public");
        for sLevel in ["embargoed", "restricted", "closed"] { assert_eq!(fsJudge(200, &json!({"metadata":{"access_right":sLevel}}).to_string()), "not-public"); }
        for sBody in ["", "[]", "{}", r#"{"metadata":[]}"#, r#"{"metadata":{"access_right":"Open"}}"#, r#"{"metadata":{"access_right":true}}"#] { assert_eq!(fsJudge(200, sBody), "unchecked", "{sBody}"); }
        for iStatus in [401, 403, 404, 410] { assert_eq!(fsJudge(iStatus, ""), "not-public"); }
        for iStatus in [201, 206, 302, 429, 500] { assert_eq!(fsJudge(iStatus, r#"{"metadata":{"access_right":"open"}}"#), "unchecked"); }
        assert_eq!(fjsonJudgeRecord("7", 200, br#"{"metadata":{"access_right":"closed"}}"#)["dictRecord"], Value::Null);
    }

    #[test]
    fn fnFindAFileOrSayThatThereIsNone() {
        let jsonRecord = json!({"files":[{"key":"a", "links":{"self":"", "download":"d"}}, {"key":"b", "links":{"self":"s", "download":"d"}}, {"key":"c"}]});
        assert_eq!((foptionalsFindFile(&jsonRecord, "a"), foptionalsFindFile(&jsonRecord, "b"), foptionalsFindFile(&jsonRecord, "x")), (Ok(Some("d")), Ok(Some("s")), Ok(None)));
        assert!(foptionalsFindFile(&jsonRecord, "c").unwrap_err().contains("without an address"));
        for jsonFiles in [json!("a"), json!({}), json!(["a"])] { assert!(foptionalsFindFile(&json!({"files":jsonFiles}), "a").unwrap_err().contains("damaged")); }
        for jsonAnswer in [json!([]), json!("x"), json!(3), Value::Null] { assert!(foptionalsFindFile(&jsonAnswer, "a").unwrap_err().contains("not a record")); }
    }

    #[test]
    fn fnFindEveryDifferenceOfADeposit() {
        let flistFind = |jsonFiles: Value| flistDescribeDepositDifferences(&json!({"files":jsonFiles}), &[json!({"sKey":"a", "sMd5":S_MD5, "iBytes":5})]).unwrap();
        let sOther = S_MD5.replace('0', "1");
        for jsonFiles in [json!([{"key":"a", "checksum":format!("md5:{S_MD5}"), "size":5}]), json!([{"filename":"a", "checksum":"sha1:x", "filesize":5, "size":6}]), json!([{"key":"a", "checksum":format!("md5:{sOther}-2"), "size":5}])] { assert!(flistFind(jsonFiles).is_empty()); }
        for (jsonFiles, sReason) in [(json!([]), "no file named a"), (json!([{"key":"a", "checksum":format!("MD5:{sOther}"), "size":5}]), "reports md5"), (json!([{"key":"a", "size":4}]), "reports 4 bytes"), (json!([{"key":"a"}]), "reports -1 bytes"), (json!([{"key":"a", "size":5}, {"key":"b"}]), "also serves b, which"), (json!([{"key":"a", "size":9}, {"filename":"a", "size":5}]), "more than one file named a")] {
            let saFound = flistFind(jsonFiles);
            assert!(saFound.len() == 1 && saFound[0].contains(sReason), "{saFound:?}");
        }
        assert!(flistDescribeDepositDifferences(&json!({"files":"x"}), &[]).is_err() && flistDescribeDepositDifferences(&json!({}), &[json!({"sKey":"a"})]).is_err());
        assert!(flistDescribeDepositDifferences(&json!([]), &[]).is_err() && flistDescribeDepositDifferences(&json!({"files":[{"key":"a"}]}), &[json!({"sKey":"a", "iBytes":-1})]).is_err());
    }
}
