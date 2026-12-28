//! What an answer of GitHub means when published files are compared, and whether a reader
//! without a login can see the repository. Only a clear answer is a verdict; everything else
//! is an error, because "vaibify could not ask" says nothing about the repository.
#![forbid(unsafe_code)]

use serde_json::{json, Value};
use vaibify_domain::operationJournal::PythonString;
use crate::credentialRedactor::fsRedactCredentials;
use crate::dockerContainerRead::fbIsLowercaseHexIdentifier;
use crate::imageDeposit::fsTrim;
use crate::pythonCharacters::fsQuotePythonString;
use crate::remoteSelection::fbIsPlainName;

fn fsQuote(sText: &str) -> String { fsQuotePythonString(&PythonString::fsCreateFromUnicode(sText)) }

/// Read one header. The names in `jsonHeaders` are in lower case.
fn fsReadHeader<'a>(jsonHeaders: &'a Value, sName: &str) -> &'a str { fsTrim(jsonHeaders[sName].as_str().unwrap_or_default()) }

/// Write a text as part of an address. Only a slash in `sKept` stays as it is.
fn fsEncode(sText: &str, sKept: &str) -> String {
    sText.bytes().map(|iByte| if iByte.is_ascii_alphanumeric() || b"_.-~".contains(&iByte) || sKept.as_bytes().contains(&iByte) { char::from(iByte).to_string() } else { format!("%{iByte:02X}") }).collect()
}

fn fnRequireInside(sKind: &str, sText: &str) -> Result<(), String> {
    if sText.contains("..") || sText.to_ascii_lowercase().contains("%2e%2e") { return Err(format!("Invalid {sKind} (path traversal): {}", fsQuote(sText))); }
    Ok(())
}

fn fnRequireRepository(sOwner: &str, sRepository: &str) -> Result<(), String> {
    if !fbIsPlainName(sOwner) { return Err(format!("Invalid GitHub owner: {}", fsQuote(sOwner))); }
    if !fbIsPlainName(sRepository) { return Err(format!("Invalid GitHub repository: {}", fsQuote(sRepository))); }
    Ok(())
}

/// Give the address of one published file at one commit. The name of a branch is refused: for
/// a branch GitHub may serve an older copy, which would then be compared as the newest.
pub(crate) fn fsAddressFile(sOwner: &str, sRepository: &str, sCommit: &str, sPath: &str) -> Result<String, String> {
    fnRequireRepository(sOwner, sRepository)?;
    fnRequireInside("relative path", sPath)?;
    if !fbIsLowercaseHexIdentifier(sCommit, 40) { return Err(format!("a published file is read at a commit, and {} is none", fsQuote(sCommit))); }
    Ok(format!("https://raw.githubusercontent.com/{sOwner}/{sRepository}/{sCommit}/{}", fsEncode(sPath, "/")))
}

/// Give the address that says which commit a branch points at.
pub(crate) fn fsAddressBranch(sOwner: &str, sRepository: &str, sBranch: &str) -> Result<String, String> {
    fnRequireRepository(sOwner, sRepository)?;
    fnRequireInside("GitHub branch", sBranch)?;
    Ok(format!("https://api.github.com/repos/{sOwner}/{sRepository}/commits/{}", fsEncode(fsTrim(sBranch), "")))
}

/// Accept the commit of a branch only if the answer is a whole commit hash and nothing else.
pub(crate) fn fsRequireCommit<'a>(sAnswer: &'a str, sOwner: &str, sRepository: &str, sBranch: &str) -> Result<&'a str, String> {
    let sCommit = fsTrim(sAnswer);
    if fbIsLowercaseHexIdentifier(sCommit, 40) { return Ok(sCommit); }
    Err(format!("GitHub answered no commit sha for branch {} of {sOwner}/{sRepository}; the verify cannot pin its ref.", fsQuote(sBranch)))
}

/// Say why a request was refused. A missing file (404) is an answer of its own: the caller
/// handles it before this when it asks for a file.
pub(crate) fn fsExplainRefusal(iStatus: u16, jsonHeaders: &Value, sBody: &str, sAddress: &str) -> String {
    let sShown = fsRedactCredentials(sAddress);
    let bLimited = iStatus == 429 || iStatus == 403 && (fsReadHeader(jsonHeaders, "x-ratelimit-remaining") == "0" || !fsReadHeader(jsonHeaders, "retry-after").is_empty() || sBody.to_ascii_lowercase().contains("rate limit"));
    if bLimited { return format!("GitHub API rate limit exhausted while fetching {sShown}. Wait until the limit resets or supply a token with higher quota."); }
    if iStatus == 401 { return format!("GitHub authentication failed (HTTP 401) while fetching {sShown}. Verify the stored token is valid."); }
    format!("GitHub fetch failed for {sShown}: HTTP {iStatus}.")
}

/// Find when GitHub may be asked again without a login, in seconds since 1970: never earlier
/// than now, and never more than an hour ahead, whatever a header says.
pub(crate) fn fdPlanNextRequest(jsonHeaders: &Value, dNow: f64) -> f64 {
    let foptionaldRead = |sName: &str| fsReadHeader(jsonHeaders, sName).parse::<f64>().ok().filter(|dValue| *dValue >= 0.0);
    let dNext = match (foptionaldRead("retry-after"), foptionaldRead("x-ratelimit-reset")) {
        (Some(dWait), _) => dNow + dWait,
        (None, Some(dReset)) if fsReadHeader(jsonHeaders, "x-ratelimit-remaining") == "0" => dReset,
        _ => dNow + 60.0,
    };
    dNext.max(dNow).min(dNow + 3600.0)
}

/// Say that the check whether a repository is public has to wait, and until when.
pub(crate) fn fsExplainWait(sOwner: &str, sRepository: &str, dNext: f64) -> String {
    let iSecond = (dNext.floor() as i64).rem_euclid(86_400);
    format!("GitHub asked vaibify to wait before checking whether {sOwner}/{sRepository} is public: its limit for requests without a login is shared by everything on this network address. vaibify asks again after {:02}:{:02}:{:02} UTC; until then this check cannot be completed.", iSecond / 3600, iSecond / 60 % 60, iSecond % 60)
}

/// Judge a refusal of the question whether a reader can see the repository. After a 403 or 429
/// the caller must also keep the time from `fdPlanNextRequest` and ask nobody before it.
pub(crate) fn fjsonJudgeHiddenRepository(iStatus: u16, jsonHeaders: &Value, sOwner: &str, sRepository: &str, dNow: f64) -> Result<Value, String> {
    let sReason = match iStatus {
        404 => format!("GitHub serves {sOwner}/{sRepository} to your login but not to a reader: it is private, or internal to an organization. Make it public under Settings → General → Danger Zone → Change visibility, then verify again."),
        451 => format!("GitHub withholds {sOwner}/{sRepository} from readers for legal reasons (HTTP 451). Changing its visibility will not restore access; the notice on the repository's page gives the reason."),
        403 | 429 => return Err(fsExplainWait(sOwner, sRepository, fdPlanNextRequest(jsonHeaders, dNow))),
        _ => return Err(format!("GitHub answered the check of whether {sOwner}/{sRepository} is public with HTTP {iStatus}, which says neither; verify again later.")),
    };
    Ok(json!({"sState": "not-public", "sReason": sReason}))
}

/// Call a repository public only if the answer says so and is about this repository.
pub(crate) fn fjsonJudgeShownRepository(baBody: &[u8], sOwner: &str, sRepository: &str) -> Result<Value, String> {
    let jsonBody = serde_json::from_slice::<Value>(baBody).unwrap_or(Value::Null);
    if jsonBody["private"] != false { return Err(format!("GitHub's answer for {sOwner}/{sRepository} did not say whether it is public; verify again later.")); }
    let sServed: String = fsRedactCredentials(jsonBody["full_name"].as_str().unwrap_or_default()).chars().take(200).collect();
    if !sServed.eq_ignore_ascii_case(&format!("{sOwner}/{sRepository}")) {
        return Err(format!("GitHub now serves {sOwner}/{sRepository} as {sServed}. Push to the repository under its current name, then verify again; the check follows the push."));
    }
    Ok(json!({"sState": "public", "sReason": format!("GitHub serves {sOwner}/{sRepository} to readers without a login.")}))
}

#[cfg(test)]
mod tests {
    use super::*;

    const S_COMMIT: &str = "0123456789abcdef0123456789abcdef01234567";

    #[test]
    fn fnBuildOnlyAddressesInsideTheRepository() {
        assert_eq!(fsAddressFile("a", "b", S_COMMIT, "x y/é#?%.py").unwrap(), format!("https://raw.githubusercontent.com/a/b/{S_COMMIT}/x%20y/%C3%A9%23%3F%25.py"));
        assert_eq!(fsAddressBranch("a", "b", " f/x ").unwrap(), "https://api.github.com/repos/a/b/commits/f%2Fx");
        for sPath in ["../x", "a/..", "%2E%2e/x"] { assert!(fsAddressFile("a", "b", S_COMMIT, sPath).unwrap_err().contains("path traversal"), "{sPath}"); }
        assert!(fsAddressBranch("a", "b", "f/../x").unwrap_err().contains("path traversal"));
        for (sOwner, sRepository) in [("a/c", "b"), ("..", "b"), ("", "b"), ("a", "b/c"), ("a", "b?x"), ("a", "")] {
            assert!(fsAddressFile(sOwner, sRepository, S_COMMIT, "x").unwrap_err().starts_with("Invalid GitHub"));
            assert!(fsAddressBranch(sOwner, sRepository, "x").unwrap_err().starts_with("Invalid GitHub"));
        }
        assert!(fsAddressFile("a", "b", "main", "x").unwrap_err().contains("is none"));
    }

    #[test]
    fn fnAcceptOnlyAWholeCommit() {
        assert_eq!(fsRequireCommit(&format!("{S_COMMIT}\n"), "a", "b", "main"), Ok(S_COMMIT));
        for sAnswer in ["", "main", &S_COMMIT[1..], &S_COMMIT.to_uppercase(), &format!("{S_COMMIT}0"), &format!("{S_COMMIT} x")] {
            assert!(fsRequireCommit(sAnswer, "a", "b", "main").unwrap_err().contains("cannot pin"), "{sAnswer}");
        }
    }

    #[test]
    fn fnTellALimitFromARefusal() {
        let fsExplain = |iStatus: u16, jsonHeaders: Value, sBody: &str| fsExplainRefusal(iStatus, &jsonHeaders, sBody, "https://u:p@h/x");
        for sFound in [fsExplain(429, json!({}), ""), fsExplain(403, json!({"x-ratelimit-remaining": " 0 "}), ""), fsExplain(403, json!({"retry-after": "5"}), ""), fsExplain(403, json!({}), "a Rate Limit")] { assert!(sFound.contains("limit exhausted"), "{sFound}"); }
        for sFound in [fsExplain(403, json!({"x-ratelimit-remaining": "1"}), "no"), fsExplain(500, json!({"retry-after": "5"}), "rate limit")] { assert!(sFound.starts_with("GitHub fetch failed"), "{sFound}"); }
        assert!(fsExplain(401, json!({}), "").contains("stored token"));
        assert!(!fsExplain(500, json!({}), "").contains("u:p"));
    }

    #[test]
    fn fnWaitAsLongAsGithubAsks() {
        let fdPlan = |jsonHeaders: Value| fdPlanNextRequest(&jsonHeaders, 1000.0);
        assert_eq!(fdPlan(json!({"retry-after": "30", "x-ratelimit-remaining": "0", "x-ratelimit-reset": "2000"})), 1030.0);
        assert_eq!(fdPlan(json!({"x-ratelimit-remaining": "0", "x-ratelimit-reset": "2000"})), 2000.0);
        assert_eq!(fdPlan(json!({"x-ratelimit-remaining": "1", "x-ratelimit-reset": "2000"})), 1060.0);
        assert_eq!(fdPlan(json!({"retry-after": "-1"})), 1060.0);
        assert_eq!(fdPlan(json!({"retry-after": "nan"})), 1060.0);
        assert_eq!(fdPlan(json!({"retry-after": "inf"})), 4600.0);
        assert_eq!(fdPlan(json!({"x-ratelimit-remaining": "0", "x-ratelimit-reset": "9"})), 1000.0);
        assert!(fsExplainWait("a", "b", 90_061.9).contains("after 01:01:01 UTC"));
    }

    #[test]
    fn fnCallARepositoryPublicOnlyOnEvidence() {
        let fjsonShown = |sBody: &str| fjsonJudgeShownRepository(sBody.as_bytes(), "a", "b");
        assert_eq!(fjsonShown(r#"{"private": false, "full_name": "A/b"}"#).unwrap()["sState"], "public");
        for sBody in ["", "[]", "{}", r#"{"private": null, "full_name": "a/b"}"#, r#"{"private": 0, "full_name": "a/b"}"#, r#"{"private": true, "full_name": "a/b"}"#] { assert!(fjsonShown(sBody).unwrap_err().contains("did not say"), "{sBody}"); }
        for sBody in [r#"{"private": false}"#, r#"{"private": false, "full_name": "a/c"}"#] { assert!(fjsonShown(sBody).unwrap_err().contains("now serves"), "{sBody}"); }
        for iStatus in [404, 451] { assert_eq!(fjsonJudgeHiddenRepository(iStatus, &json!({}), "a", "b", 0.0).unwrap()["sState"], "not-public"); }
        for iStatus in [403, 429] { assert!(fjsonJudgeHiddenRepository(iStatus, &json!({}), "a", "b", 0.0).unwrap_err().contains("after 00:01:00 UTC")); }
        assert!(fjsonJudgeHiddenRepository(500, &json!({}), "a", "b", 0.0).unwrap_err().contains("says neither"));
    }
}
