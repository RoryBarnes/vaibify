//! Why Git could not reach a project on Overleaf, read from what Git printed, and what the
//! user can do about it. The caller runs Git in English (`LC_ALL=C`): the words are matched.
#![forbid(unsafe_code)]

use serde_json::Value;
use crate::credentialFailure::fjsonDescribeFailure;
use crate::credentialRedactor::fsRedactCredentials;

const S_TOKEN_HELP: &str = "Overleaf's Git authentication token comes from overleaf.com: Account Settings, Git integration. It is not your login password, and one token serves every project on this computer.";

/// List the three characters after each `returned error: `, where they are not followed by
/// another letter or digit.
fn flistReadErrorNumbers(sOutput: &str) -> Vec<&str> {
    sOutput.match_indices("returned error: ").map(|tFound| &sOutput[tFound.0 + tFound.1.len()..]).filter(|sRest| !sRest.chars().nth(3).is_some_and(|sNext| sNext.is_alphanumeric() || sNext == '_')).filter_map(|sRest| sRest.get(..3)).collect()
}

/// Say whether Git named a repository in quotes that is not there.
fn fbNamesNoRepository(sOutput: &str) -> bool {
    sOutput.match_indices("repository '").any(|tFound| sOutput[tFound.0 + tFound.1.len()..].split_once('\'').is_some_and(|tParts| tParts.1.starts_with(" not found")))
}

/// Give the kind of failure. Text that settles nothing is a refusal without a known cause.
pub(crate) fn fsClassifyGitFailure(sOutput: &str) -> &'static str {
    let sLower = sOutput.to_lowercase();
    let saNumbers = flistReadErrorNumbers(&sLower);
    if sLower.contains("authentication failed") { "token-rejected" }
    else if sLower.contains("project does not exist") || fbNamesNoRepository(&sLower) { "access-denied" }
    else if saNumbers.contains(&"429") { "rate-limited" }
    else if ["could not resolve host", "failed to connect", "timed out", "connection refused", "connection reset", "network is unreachable", "ssl", "tls"].iter().any(|sWords| sLower.contains(sWords)) || saNumbers.iter().any(|sNumber| sNumber.starts_with('5') && sNumber.bytes().all(|iByte| iByte.is_ascii_digit())) { "no-answer" }
    else { "service-refused" }
}

/// Describe a failure at Overleaf in vaibify's own words. `sSecret` is the token that was sent.
pub(crate) fn fjsonDescribeOverleafFailure(sKind: &str, sDetail: &str, sSecret: &str) -> Result<Value, String> {
    let sSentence = match sKind {
        "token-missing" => format!("No Overleaf token is stored on this computer. Store one. {S_TOKEN_HELP}"),
        "keyring-unreadable" => "vaibify could not read this computer's keychain, so whether an Overleaf token is stored is unknown. Unlock the keychain, or allow vaibify to use it, and try again.".into(),
        "keyring-unwritable" => "This computer's keychain did not confirm storing the Overleaf token, so it is not treated as stored. Unlock the keychain and try again.".into(),
        "token-rejected" => format!("Overleaf rejected the token. Replace it with a new one. {S_TOKEN_HELP}"),
        "access-denied" => "Overleaf says no project with this ID exists. Check the project ID: the letters and digits after /project/ in the project's address on overleaf.com. If the ID is right, the token's account may not have access to the project; store the token of an account that does.".into(),
        "service-refused" => "Overleaf refused the request without rejecting the token itself. The account may not have access to this project, or its plan may not include Git integration; check the project's sharing on overleaf.com. If the project belongs to another account, store that account's token.".into(),
        "rate-limited" => "Overleaf is limiting requests from this computer. Wait a few minutes and try again; this is not a problem with the token.".into(),
        "no-answer" => "This computer could not get an answer from Overleaf: a network or service problem, not a problem with the token. Nothing about the token was decided; try again.".into(),
        "input-invalid" => "That is not an Overleaf project ID. The ID is the letters and digits after /project/ in the project's address on overleaf.com.".into(),
        "slot-changed" => "The Overleaf token was changed by another project or window while this one was being checked, so this one was not stored. One token serves every project on this computer; check again to replace the newer one.".into(),
        _ => return Err(format!("'{sKind}' is not a credential failure class")),
    };
    fjsonDescribeFailure(sKind, &sSentence, sDetail, sSecret)
}

/// Say why a call of Git failed. As in Python, 200 characters of its last 400 are shown, so a
/// reason at the very end can be missing after a long line. Credentials are hidden
/// before it is cut, because half of one is not recognized.
pub(crate) fn fsExplainGitFailure(sOutput: &str, sSecret: &str) -> Result<String, String> {
    let sKind = fsClassifyGitFailure(sOutput);
    let sWithoutSecret = if sSecret.is_empty() { sOutput.to_string() } else { sOutput.replace(sSecret, "<redacted>") };
    let sHidden = fsRedactCredentials(&sWithoutSecret);
    let sEnd: String = sHidden.chars().skip(sHidden.chars().count().saturating_sub(400)).collect();
    let jsonFailure = fjsonDescribeOverleafFailure(sKind, &sEnd, "")?;
    let sPlace = if sKind == "token-rejected" { " To replace the stored token, choose \u{201c}Edit Overleaf settings\u{2026}\u{201d} from an Overleaf badge's menu." } else { "" };
    Ok(format!("{}{sPlace}", jsonFailure["sMessage"].as_str().unwrap_or_default()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnReadWhyGitFailed() {
        for (sOutput, sKind) in [("fatal: Authentication failed for 'https://git.overleaf.com/x/'", "token-rejected"), ("remote: This Overleaf project does not exist.", "access-denied"), ("fatal: repository 'https://git.overleaf.com/x/' not found", "access-denied"), ("repository 'x' was not found", "service-refused"), ("The requested URL returned error: 429", "rate-limited"), ("returned error: 4290", "service-refused"), ("returned error: 429returned error: 403", "service-refused"), ("returned error: 503\n", "no-answer"), ("returned error: 5x3", "service-refused"), ("returned error: 403", "service-refused"), ("Could not resolve host: git.overleaf.com", "no-answer"), ("TLS connect error", "no-answer"), ("", "service-refused"), ("returned error: 429; Authentication failed", "token-rejected")] {
            assert_eq!(fsClassifyGitFailure(sOutput), sKind, "{sOutput}");
        }
    }

    #[test]
    fn fnExplainAFailureWithoutACredential() {
        assert!(fsExplainGitFailure("Authentication failed", "").unwrap().ends_with("(Authentication failed) To replace the stored token, choose \u{201c}Edit Overleaf settings\u{2026}\u{201d} from an Overleaf badge's menu."));
        let sLong = format!("https://git:{}@git.overleaf.com/x said no{}", "k".repeat(50), ".".repeat(360));
        let sShown = fsExplainGitFailure(&sLong, "").unwrap();
        assert!(!sShown.contains("kkk") && sShown.contains("git.overleaf.com/x said no") && !sShown.contains("To replace"), "{sShown}");
        assert!(fsExplainGitFailure("sent zq9 there", "zq9").unwrap().ends_with("(sent <redacted> there)"));
        assert!(fjsonDescribeOverleafFailure("input-invalid", "", "").unwrap()["sMessage"].as_str().unwrap().starts_with("That is not an Overleaf project ID"));
        assert!(fjsonDescribeOverleafFailure("other", "", "").is_err());
    }
}
