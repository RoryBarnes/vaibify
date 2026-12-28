//! What to tell the user when a login or a token does not work, and what can help. The kinds
//! of failure are told apart because the remedies differ: a refused token is replaced, a limit
//! is waited out, and a service that did not answer says nothing about the token at all.
#![forbid(unsafe_code)]

use serde_json::{json, Value};
use vaibify_domain::pythonWhitespace::fbIsPythonWhitespace;
use crate::credentialRedactor::fsRedactCredentials;
use crate::imageDeposit::fsTrim;

const S_GITHUB_REMEDY: &str = "Run 'gh auth login' in a terminal on this computer; vaibify pushes with that login and stores no GitHub token of its own.";

/// List what the page offers for a kind of failure, in the order in which it is shown.
fn flistOfferActions(sKind: &str) -> Result<&'static [&'static str], String> {
    Ok(match sKind {
        "token-missing" => &["store"],
        "token-rejected" => &["replace"],
        "access-denied" | "service-refused" => &["retry", "replace"],
        "keyring-unreadable" | "keyring-unwritable" | "rate-limited" | "no-answer" | "slot-changed" => &["retry"],
        "input-invalid" => &[],
        _ => return Err(format!("'{sKind}' is not a credential failure class")),
    })
}

/// Describe a failure. The sentence is vaibify's own; the detail comes from the service, which
/// can repeat what was sent to it. So `sSecret`, the token that was sent, is removed outright,
/// what looks like another credential is hidden, and only the beginning is shown.
pub(crate) fn fjsonDescribeFailure(sKind: &str, sSentence: &str, sDetail: &str, sSecret: &str) -> Result<Value, String> {
    let listActions = flistOfferActions(sKind)?;
    let sWithoutSecret = if sSecret.is_empty() { sDetail.to_string() } else { sDetail.replace(sSecret, "<redacted>") };
    let sHidden = fsRedactCredentials(&sWithoutSecret);
    let sShown = fsTrim(&sHidden);
    let mut sMessage = sSentence.to_string();
    if sShown.chars().count() > 200 {
        let sStart: String = sShown.chars().take(200).collect();
        sMessage += &format!(" ({}...)", sStart.trim_end_matches(|sCharacter| fbIsPythonWhitespace(u32::from(sCharacter))));
    } else if !sShown.is_empty() { sMessage += &format!(" ({sShown})"); }
    Ok(json!({"sClass": sKind, "sMessage": sMessage, "listActions": listActions}))
}

/// Describe a failure at one of the two sites of Zenodo. A detail is shown only if no usable
/// answer came. It can still hold the text of a server error, hence `sSecret`.
pub(crate) fn fjsonDescribeZenodoFailure(sKind: &str, sSite: &str, sDetail: &str, sSecret: &str) -> Result<Value, String> {
    let (sHost, sOther) = match sSite { "zenodo" => ("zenodo.org", "sandbox.zenodo.org"), "sandbox" => ("sandbox.zenodo.org", "zenodo.org"), _ => return Err(format!("Unknown Zenodo service '{sSite}'. Valid options: ['sandbox', 'zenodo']")) };
    let sSentence = match sKind {
        "token-missing" => format!("No {sHost} token is stored on this computer for this project. Store one. Create one on {sHost} (Account, Applications, Personal access tokens) with the deposit:write and deposit:actions scopes."),
        "keyring-unreadable" => format!("vaibify could not read this computer's keychain, so whether a {sHost} token is stored is unknown. Unlock the keychain, or allow vaibify to use it, and try again."),
        "keyring-unwritable" => format!("This computer's keychain did not confirm storing the {sHost} token, so it is not treated as stored. Unlock the keychain and try again."),
        "token-rejected" => format!("{sHost} rejected the token. Check that the token was created on {sHost} — not {sOther}; the two instances have separate accounts and tokens, and the instance selector above chooses which one is tested — and that it has the deposit:write and deposit:actions scopes. Zenodo answers a token it does not know and one without those scopes the same way, so either may be the cause."),
        "access-denied" => format!("{sHost} accepts the token, but it cannot reach this record. The record may belong to another Zenodo account or no longer exist; if it belongs to another account, store that account's token."),
        "rate-limited" => format!("{sHost} is limiting requests from this computer. Wait a few minutes and try again; this is not a problem with the token."),
        "service-refused" => format!("{sHost} refused the request without rejecting the token. Try again; if it persists, check the record on the site."),
        "no-answer" => format!("This computer could not get an answer from {sHost} — a network or service problem, not a token problem. Nothing about the token was decided; try again."),
        "input-invalid" => "That is not a Zenodo instance vaibify knows; choose sandbox or production.".into(),
        "slot-changed" => format!("This project's {sHost} token was changed by another window or command while this one was being checked, so this one was not stored. Check again to replace the newer one."),
        _ => return Err(format!("'{sKind}' is not a credential failure class")),
    };
    fjsonDescribeFailure(sKind, &sSentence, if sKind == "no-answer" { sDetail } else { "" }, sSecret)
}

/// Read whose login GitHub says a token is, or the kind of failure. `jsonHeaders` has
/// lowercase names. An answer without a name decides nothing.
pub(crate) fn fsReadGithubLogin(iStatus: u16, jsonHeaders: &Value, baBody: &[u8]) -> Result<String, &'static str> {
    match iStatus {
        200..=299 => {}
        401 => return Err("token-rejected"),
        429 => return Err("rate-limited"),
        403 if jsonHeaders["x-ratelimit-remaining"] == "0" => return Err("rate-limited"),
        403 => return Err("access-denied"),
        _ => return Err("no-answer"),
    }
    let jsonUser = serde_json::from_slice::<Value>(baBody).unwrap_or(Value::Null);
    jsonUser["login"].as_str().filter(|sLogin| !sLogin.is_empty()).map(str::to_string).ok_or("no-answer")
}

/// Say why a push must not use this login, or nothing if the login owns the repository.
/// `optionalresultLogin` is nothing if this computer has no login. `sSlot` names the token
/// that is stored for this repository and used before the login of `gh`, if there is one.
pub(crate) fn foptionalsRefuseLogin(optionalresultLogin: Option<Result<&str, &str>>, sOwner: &str, sSlot: &str) -> Option<String> {
    let Some(resultLogin) = optionalresultLogin else { return Some(format!("No GitHub login is available to vaibify on this computer. {S_GITHUB_REMEDY}")) };
    if sOwner.is_empty() { return Some("Cannot bind token: remote owner is empty.".into()); }
    let sInUse = if sSlot.is_empty() { format!("your gh login. {S_GITHUB_REMEDY}") } else { format!("the token stored for this repository in this computer's keyring (slot {sSlot}), which vaibify uses instead of your gh login. Remove it with: vaibify credential delete github --keyring-slot {sSlot}") };
    Some(match resultLogin {
        Ok(sLogin) if sLogin.eq_ignore_ascii_case(sOwner) => return None,
        Ok(sLogin) if !sLogin.is_empty() => format!("The GitHub token belongs to {sLogin}, but the remote repository is owned by {sOwner}. vaibify pushes only to repositories owned by the token's own account, so pushing here needs a token for {sOwner}. A repository owned by an organization cannot be pushed from vaibify; push it from a terminal with your own git credentials."),
        Err("token-rejected") => format!("GitHub rejected the credential vaibify would push with: {sInUse}"),
        Err("rate-limited") => "GitHub is limiting requests from this computer, so the credential's owner could not be checked. Try again after the limit resets (GitHub resets it within the hour); this is not a problem with the credential.".into(),
        Err("access-denied") => format!("GitHub refused to say who the credential belongs to; it may lack access or need single sign-on authorized for an organization. It is {sInUse}"),
        _ => "vaibify could not get an answer from GitHub to check who the credential belongs to: a network or service problem, not a problem with the credential. Try again.".into(),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnShowOnlyASafeAndShortDetail() {
        let fsShow = |sDetail: &str| fjsonDescribeFailure("no-answer", "S.", sDetail, "zq9 A").unwrap()["sMessage"].as_str().unwrap().to_string();
        assert_eq!((fsShow(""), fsShow(" x "), fsShow("https://u:p@h/x").contains("u:p")), ("S.".into(), "S. (x)".into(), false));
        assert_eq!(fsShow(&format!("{} {}", "é".repeat(199), "z".repeat(9))), format!("S. ({}...)", "é".repeat(199)));
        assert_eq!(fsShow(&"é".repeat(200)), format!("S. ({})", "é".repeat(200)));
        assert_eq!((fsShow("bad zq9 A, zq9 A"), fsShow("zq9")), ("S. (bad <redacted>, <redacted>)".into(), "S. (zq9)".into()));
        assert!(fjsonDescribeFailure("other", "S.", "", "").is_err());
    }

    #[test]
    fn fnOfferTheRemedyOfEachFailure() {
        for (sKind, listActions) in [("token-missing", json!(["store"])), ("token-rejected", json!(["replace"])), ("access-denied", json!(["retry", "replace"])), ("rate-limited", json!(["retry"])), ("input-invalid", json!([]))] {
            assert_eq!(fjsonDescribeZenodoFailure(sKind, "sandbox", "", "").unwrap()["listActions"], listActions, "{sKind}");
        }
        let fsShow = |sKind: &str, sSite: &str| fjsonDescribeZenodoFailure(sKind, sSite, "DETAIL zq9", "zq9").unwrap()["sMessage"].as_str().unwrap().to_string();
        assert!(fsShow("no-answer", "zenodo").contains("answer from zenodo.org") && fsShow("no-answer", "zenodo").ends_with("(DETAIL <redacted>)"));
        assert!(!fsShow("token-rejected", "zenodo").contains("DETAIL") && fsShow("token-rejected", "sandbox").contains("not zenodo.org;"));
        assert!(fjsonDescribeZenodoFailure("no-answer", "zenodo", "ab", "").unwrap()["sMessage"].as_str().unwrap().ends_with(" (ab)"));
        assert!(fjsonDescribeZenodoFailure("no-answer", "other", "", "").is_err() && fjsonDescribeZenodoFailure("other", "zenodo", "", "").is_err());
    }

    #[test]
    fn fnReadALoginOnlyFromAGoodAnswer() {
        let fsRead = |iStatus: u16, sLeft: &str, sBody: &str| fsReadGithubLogin(iStatus, &json!({"x-ratelimit-remaining": sLeft}), sBody.as_bytes());
        assert_eq!(fsRead(200, "0", r#"{"login":"me"}"#), Ok("me".into()));
        for sBody in ["", "[]", "{}", r#"{"login":""}"#, r#"{"login":7}"#] { assert_eq!(fsRead(200, "9", sBody), Err("no-answer"), "{sBody}"); }
        for (iStatus, sLeft, sKind) in [(401, "0", "token-rejected"), (403, "0", "rate-limited"), (403, "1", "access-denied"), (429, "1", "rate-limited"), (500, "0", "no-answer"), (302, "1", "no-answer")] { assert_eq!(fsRead(iStatus, sLeft, r#"{"login":"me"}"#), Err(sKind), "{iStatus}"); }
    }

    #[test]
    fn fnPushOnlyWithTheLoginOfTheOwner() {
        assert_eq!(foptionalsRefuseLogin(Some(Ok("Me")), "mE", ""), None);
        for (optionalresultLogin, sOwner, sReason) in [(None, "me", "No GitHub login"), (Some(Ok("me")), "", "owner is empty"), (Some(Ok("me")), "you", "belongs to me, but"), (Some(Ok("")), "you", "could not get an answer"), (Some(Err("no-answer")), "me", "could not get an answer"), (Some(Err("token-rejected")), "me", "your gh login"), (Some(Err("access-denied")), "me", "single sign-on"), (Some(Err("rate-limited")), "me", "limit resets")] {
            assert!(foptionalsRefuseLogin(optionalresultLogin, sOwner, "").unwrap().contains(sReason), "{sReason}");
        }
        assert!(foptionalsRefuseLogin(Some(Err("token-rejected")), "me", "github_token:a/b").unwrap().ends_with("--keyring-slot github_token:a/b"));
    }
}
