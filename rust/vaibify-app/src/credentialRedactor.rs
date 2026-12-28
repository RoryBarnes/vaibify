//! Hide passwords and tokens in text that a person or a log may see. Hiding too much only
//! makes a message less clear, so a doubtful case is hidden.
#![forbid(unsafe_code)]

use vaibify_domain::pythonWhitespace::fbIsPythonWhitespace;
use crate::{levelThreeBlockers::flistSplitLines, pythonCharacters::fbIsPythonWordCharacter};

const S_HIDDEN: &str = "<redacted>";
const SA_LINE_WORDS: [&str; 4] = ["password", "token", "bearer", "authorization"];
const SA_NAMED_SECRETS: [&str; 11] = ["api_key", "api-key", "apikey", "access_key", "access-key", "accesskey", "secret", "secret_key", "secret-key", "secretkey", "passwd"];
const SA_SECRET_PARAMETERS: [&str; 8] = ["key", "apikey", "sig", "signature", "secret", "passwd", "password", "token"];
const SA_GITHUB_MARKS: [&str; 6] = ["ghp_", "gho_", "ghu_", "ghs_", "ghr_", "github_pat_"];
const SA_ANTHROPIC_MARKS: [&str; 1] = ["sk-ant-"];

/// Hide every credential that this text shows. A whole line goes if it talks about one. The
/// whole text goes if it spells such a word with a letter that only looks like a Latin one.
/// Python's rules come first and in its order, because hiding more at an earlier step can
/// remove what a later rule needs. The last two steps hide what those rules leave.
pub(crate) fn fsRedactCredentials(sMessage: &str) -> String {
    let sFolded = sMessage.replace('İ', "i").to_lowercase().replace('ſ', "s").replace('ı', "i");
    let sPlain = sMessage.to_ascii_lowercase();
    if SA_LINE_WORDS.iter().chain(&SA_NAMED_SECRETS).any(|sWord| sFolded.matches(sWord).count() != sPlain.matches(sWord).count()) { return S_HIDDEN.into(); }
    let saLines: Vec<String> = flistSplitLines(&fsHideUserInfo(sMessage, false)).into_iter().map(|sLine| {
        let sLower = sLine.to_ascii_lowercase();
        if SA_LINE_WORDS.iter().any(|sWord| sLower.contains(sWord)) { return S_HIDDEN.to_string(); }
        sLine.trim_end_matches(['\n', '\r', '\u{b}', '\u{c}', '\u{1c}', '\u{1d}', '\u{1e}', '\u{85}', '\u{2028}', '\u{2029}']).to_string()
    }).collect();
    let sNamed = fsHideParameterValues(&fsHideNamedSecrets(&saLines.join("\n")));
    let sKnown = fsHideAnthropicKeys(&fsHideGithubTokens(&sNamed, false));
    fsHideGithubTokens(&fsHideUserInfo(&sKnown, true), true)
}

/// Hide the credentials in one address: its user, and the parameters that carry a secret.
/// Tabs and line breaks do not count in an address, so they go first.
pub(crate) fn fsRedactAddress(sAddress: &str) -> String {
    let sHidden = fsHideUserInfo(&sAddress.replace(['\t', '\n', '\r'], ""), true);
    if !sHidden.contains("://") { return sHidden; }
    let (sFront, sFragment) = sHidden.split_once('#').map_or((sHidden.as_str(), String::new()), |tParts| (tParts.0, format!("#{}", tParts.1)));
    let Some((sPlace, sQuery)) = sFront.split_once('?') else { return sHidden; };
    let saKept: Vec<&str> = sQuery.split('&').filter(|sPair| !fbNamesSecretParameter(sPair.split('=').next().unwrap_or(""))).collect();
    let sMark = if saKept.is_empty() { "" } else { "?" };
    format!("{sPlace}{sMark}{}{sFragment}", saKept.join("&"))
}

/// Report whether a parameter makes the address of a repository refused. Add no wider name
/// here: a wider one only hides a value, in `fbNamesSecretParameter`.
pub(crate) fn fbNamesCredential(sRawName: &str) -> bool { matches!(fsDecodeName(sRawName).as_str(), "access_token" | "token") }

/// Report whether a parameter of an address has a name that means a secret, such as
/// `sig`, `api-key` or `X-Signature`.
fn fbNamesSecretParameter(sRawName: &str) -> bool {
    let sName = fsDecodeName(sRawName).replace('-', "_");
    SA_SECRET_PARAMETERS.iter().any(|sEnd| sName.strip_suffix(sEnd).is_some_and(|sFront| sFront.is_empty() || sFront.ends_with('_')))
}

/// Read the name of a parameter as a server does, which decodes it first.
fn fsDecodeName(sRawName: &str) -> String {
    let baRaw = sRawName.as_bytes();
    let (mut baName, mut iNext) = (Vec::new(), 0);
    while iNext < baRaw.len() {
        let optionaliCode = if baRaw[iNext] == b'%' { baRaw.get(iNext + 1..iNext + 3).and_then(|baPair| std::str::from_utf8(baPair).ok()).filter(|sPair| !sPair.starts_with('+')).and_then(|sPair| u8::from_str_radix(sPair, 16).ok()) } else { None };
        baName.push(optionaliCode.unwrap_or(if baRaw[iNext] == b'+' { b' ' } else { baRaw[iNext] }));
        iNext += if optionaliCode.is_some() { 3 } else { 1 };
    }
    let sName = String::from_utf8_lossy(&baName).to_lowercase();
    sName.trim_matches(|sCharacter| fbIsPythonWhitespace(u32::from(sCharacter))).to_string()
}

fn fbEndsAuthority(iCodepoint: u32) -> bool { [u32::from('/'), u32::from('?'), u32::from('#')].contains(&iCodepoint) || fbIsPythonWhitespace(iCodepoint) }

/// Hide what stands before the `@` of an address: a user with a password, and over http
/// also a lone name, which is usually a token. With `bEveryUser`, hide up to the last `@`
/// and every user but a lone `git`, which each ssh address of a repository has.
fn fsHideUserInfo(sText: &str, bEveryUser: bool) -> String {
    let (mut sHidden, mut sRest) = (String::new(), sText);
    while let Some((sBefore, sAfter)) = sRest.split_once("://") {
        let bWeb = ["http", "https"].iter().any(|sScheme| sBefore.len().checked_sub(sScheme.len()).and_then(|iStart| sBefore.get(iStart..)).is_some_and(|sEnd| sEnd.eq_ignore_ascii_case(sScheme)));
        sHidden.push_str(sBefore);
        sHidden.push_str("://");
        sRest = sAfter;
        let sAuthority = sAfter.split(|sCharacter| fbEndsAuthority(u32::from(sCharacter))).next().unwrap_or("");
        let iUser = if bEveryUser { sAuthority.rfind('@') } else { sAuthority.find('@') }.unwrap_or(0);
        let sUser = &sAuthority[..iUser];
        if iUser > 0 && (bWeb || sUser.contains(':') || (bEveryUser && sUser != "git")) {
            sHidden.push_str(S_HIDDEN);
            sRest = &sAfter[iUser..];
        }
    }
    sHidden + sRest
}

/// Hide the value in `secret = value` or `"secret": "value"`, for each name that means a
/// secret. A name inside a hidden value does not count: hiding what follows it could take
/// the start of an address away, and with it the sign that a later parameter is a secret.
fn fsHideNamedSecrets(sText: &str) -> String {
    let sLower = sText.to_ascii_lowercase();
    let mut listNames: Vec<(usize, usize)> = SA_NAMED_SECRETS.iter().flat_map(|sName| sLower.match_indices(sName).map(move |tFound| (tFound.0, tFound.0 + sName.len()))).collect();
    listNames.sort_unstable();
    let (mut sHidden, mut iNext) = (String::new(), 0);
    for (iName, iNameEnd) in listNames {
        let Some(iValue) = foptionaliFindValue(sText, iNameEnd).filter(|_| iName >= iNext) else { continue; };
        let iLength = fiMeasureValue(&sText[iValue..]);
        if iLength == 0 { continue; }
        sHidden.push_str(&sText[iNext..iValue]);
        sHidden.push_str(S_HIDDEN);
        iNext = iValue + iLength;
    }
    sHidden + &sText[iNext..]
}

/// Find where the value starts after a name: past its closing quotation mark, spaces, and
/// an equals sign or a colon.
fn foptionaliFindValue(sText: &str, iNameEnd: usize) -> Option<usize> {
    let sAfter = &sText[iNameEnd..];
    let sAfter = sAfter.strip_prefix('\\').unwrap_or(sAfter);
    let sAfter = sAfter.strip_prefix(['"', '\'']).unwrap_or(sAfter).trim_start_matches([' ', '\t']);
    let sValue = sAfter.strip_prefix(['=', ':'])?.trim_start_matches([' ', '\t']);
    Some(sText.len() - sValue.len())
}

/// Measure a value: in quotation marks up to the closing one or the end of the line,
/// otherwise up to a space, a quotation mark or an `&`.
fn fiMeasureValue(sValue: &str) -> usize {
    let sOpened = sValue.strip_prefix('\\').unwrap_or(sValue);
    for sQuote in ['"', '\''] {
        let Some(sInner) = sOpened.strip_prefix(sQuote) else { continue; };
        let iInner = sInner.find([sQuote, '\n']).map_or(sInner.len(), |iEnd| iEnd + usize::from(sInner[iEnd..].starts_with(sQuote)));
        return sValue.len() - sInner.len() + iInner;
    }
    sValue.find(|sCharacter| ['"', '\'', '&'].contains(&sCharacter) || fbIsPythonWhitespace(u32::from(sCharacter))).unwrap_or(sValue.len())
}

/// Hide the values of the parameters in every address that have a name that means a secret.
fn fsHideParameterValues(sText: &str) -> String {
    sText.split_inclusive(|sCharacter| fbIsPythonWhitespace(u32::from(sCharacter))).map(|sWord| {
        let iPlace = sWord.find("://").unwrap_or(sWord.len());
        let (mut sHidden, mut iNext) = (String::new(), 0);
        for (iMark, _) in sWord.match_indices(['?', '&']).filter(|tFound| tFound.0 > iPlace) {
            let sName = sWord[iMark + 1..].split(['=', '&', '?', '#']).next().unwrap_or("");
            let iValue = iMark + 2 + sName.len();
            if iMark < iNext || !sWord[iValue - 1..].starts_with('=') || !fbNamesSecretParameter(sName) { continue; }
            let iLength = sWord[iValue..].find(|sCharacter| ['&', '#', '"', '\'', '<', '>'].contains(&sCharacter) || fbIsPythonWhitespace(u32::from(sCharacter))).unwrap_or(sWord.len() - iValue);
            if iLength == 0 { continue; }
            sHidden.push_str(&sWord[iNext..iValue]);
            sHidden.push_str(S_HIDDEN);
            iNext = iValue + iLength;
        }
        sHidden + &sWord[iNext..]
    }).collect()
}

/// Hide the tokens of GitHub, which stand as a word of their own. With `bInsideAWord`, hide
/// those that touch other letters as well.
fn fsHideGithubTokens(sText: &str, bInsideAWord: bool) -> String {
    let fbTouches = |optionaliNear: Option<u32>| !bInsideAWord && optionaliNear.is_some_and(fbIsPythonWordCharacter);
    fsHideMarked(sText, &SA_GITHUB_MARKS, &|sBefore: &str, sBody: &str| {
        if fbTouches(sBefore.chars().next_back().map(u32::from)) { return 0; }
        let iLength = sBody.find(|sCharacter| !char::is_ascii_alphanumeric(&sCharacter) && sCharacter != '_').unwrap_or(sBody.len());
        if iLength < 20 || fbTouches(sBody[iLength..].chars().next().map(u32::from)) { 0 } else { iLength }
    })
}

/// Hide the keys of Anthropic. The same letters at the end of a word, as in `task-ant-`,
/// are no key.
fn fsHideAnthropicKeys(sText: &str) -> String {
    fsHideMarked(sText, &SA_ANTHROPIC_MARKS, &|sBefore: &str, sBody: &str| {
        if sBefore.ends_with(|sCharacter| char::is_ascii_alphanumeric(&sCharacter)) { return 0; }
        sBody.find(|sCharacter| !char::is_ascii_alphanumeric(&sCharacter) && !['_', '-'].contains(&sCharacter)).unwrap_or(sBody.len())
    })
}

/// Hide every token that begins with one of these marks. `fiMeasure` reads the text before
/// the mark and the text after it, and answers how long the token goes on, or zero for none.
fn fsHideMarked(sText: &str, saMarks: &[&str], fiMeasure: &impl Fn(&str, &str) -> usize) -> String {
    let (mut sHidden, mut iNext) = (String::new(), 0);
    for (iStart, _) in sText.match_indices(['g', 's']) {
        let Some(sMark) = saMarks.iter().find(|sMark| iStart >= iNext && sText[iStart..].starts_with(**sMark)) else { continue; };
        let iBody = iStart + sMark.len();
        let iLength = fiMeasure(&sText[..iStart], &sText[iBody..]);
        if iLength == 0 { continue; }
        sHidden.push_str(&sText[iNext..iStart]);
        sHidden.push_str(S_HIDDEN);
        iNext = iBody + iLength;
    }
    sHidden + &sText[iNext..]
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnHideEveryKnownShape() {
        let (sGithub, sAnthropic) = (format!("ghp_{}", "a1".repeat(12)), format!("sk-{}", "ant-a_b-c"));
        for (sMessage, sExpected) in [
            ("cloning https://me:pass@example.org/a failed", "cloning https://<redacted>@example.org/a failed"), ("ssh://me:pa@ss@example.org/a", "ssh://<redacted>@example.org/a"), ("https://abc123@example.org/a", "https://<redacted>@example.org/a"),
            ("ssh://git@example.org/a", "ssh://git@example.org/a"), ("HTTPS://git@example.org/a", "HTTPS://<redacted>@example.org/a"), ("http://git@example.org/a", "http://<redacted>@example.org/a"), ("ssh://me:my-token@example.org/a failed", "ssh://<redacted>@example.org/a failed"), ("jdbc:sqlserver://db;user=x;passwd=p@ss", "jdbc:sqlserver://db;user=x;passwd=<redacted>"), ("ssh://git@host:22,passwd=p@ss", "ssh://git@host:22,passwd=<redacted>"), ("https://u:p@host,secret=p@ss", "https://<redacted>@host,secret=<redacted>"), ("ssh://git:@example.org/a", "ssh://<redacted>@example.org/a"), ("é://git@example.org", "é://git@example.org"),
            ("https://example.org/a?path=user:thing@x", "https://example.org/a?path=user:thing@x"), ("ok\nthe Password is x\nend", "ok\n<redacted>\nend"), ("Authorization: Basic abc", "<redacted>"), ("use my_TOKEN now", "<redacted>"), ("bearer abc", "<redacted>"),
            ("api_key = abc/d+e= next", "api_key = <redacted> next"), ("client_secret=abc&b=1", "client_secret=<redacted>&b=1"), ("a secret place", "a secret place"), ("secret=", "secret="), ("secret=a,api_key = abc", "secret=<redacted> = abc"), ("secret=a:api_key= https://example.org/?b=1&sig=c", "secret=<redacted> https://example.org/?b=1&sig=<redacted>"), ("secret=a secret=b", "secret=<redacted> secret=<redacted>"),
            ("the secret:\nnext", "the secret:\nnext"), ("X-API-Key:\tab", "X-API-Key:\t<redacted>"), ("aws_secret_access_key=ab", "aws_secret_access_key=<redacted>"), ("secret-key=a\"b", "secret-key=<redacted>\"b"), ("secret=a'b", "secret=<redacted>'b"), ("passwd='a b\nc'", "passwd=<redacted>\nc'"), ("passwd='a \"b' c", "passwd=<redacted> c"),
            (r#"{"accesskey" : "a b", "c": 1}"#, r#"{"accesskey" : <redacted>, "c": 1}"#), (r#"\"secret\": \"a b\" c"#, r#"\"secret\": <redacted> c"#), (r#"secret="a secret=b" c"#, "secret=<redacted> c"),
            ("apı_key=abc", "<redacted>"), ("my ſecret=abc", "<redacted>"), ("paſſword=\nabc", "<redacted>"), ("paſſwd=abc", "<redacted>"), ("api_\u{212a}ey=abc", "<redacted>"), ("AUTHORİZATION: abc", "<redacted>"), ("ışık", "ışık"),
            ("see https://example.org/a?b=1&X-Sig=ab#c now", "see https://example.org/a?b=1&X-Sig=<redacted>#c now"), ("https://example.org/?a=b?key=c", "https://example.org/?a=b?key=<redacted>"), ("https://example.org/?key=a?key=b\nc", "https://example.org/?key=<redacted>\nc"), ("https://example.org/?sig=&monkey=1&key#a=2", "https://example.org/?sig=&monkey=1&key#a=2"), ("a?key=b", "a?key=b"), ("a?key=b://c", "a?key=b://c"),
            (&format!("sent {sGithub}, {sGithub} and {sGithub}"), "sent <redacted>, <redacted> and <redacted>"), (&format!("x{sGithub}_{sAnthropic}, {sGithub}é"), "x<redacted><redacted>, <redacted>é"), ("ghp_short", "ghp_short"), (&format!("ghp_{sAnthropic}, not ta{sAnthropic}"), &format!("ghp_<redacted>, not ta{sAnthropic}")), (&sAnthropic[..7], &sAnthropic[..7]), ("", ""), ("é plain\r\ntext\n", "é plain\ntext"),
        ] { assert_eq!(fsRedactCredentials(sMessage), sExpected, "{sMessage}"); }
    }

    #[test]
    fn fnHideOnlyTheCredentialsOfAnAddress() {
        for (sAddress, sExpected) in [("https://me:x@example.org/a?b=1#c", "https://<redacted>@example.org/a?b=1#c"), ("https://example.org/a?token=x", "https://example.org/a"), ("https://example.org/a?b=1&access%5Ftoken=x&c=%20#d", "https://example.org/a?b=1&c=%20#d"),
            ("https://example.org/a?+ToKeN+=x&b", "https://example.org/a?b"), ("https://example.org/a?to\tken=x", "https://example.org/a"), ("https://me:x\n@example.org/a", "https://<redacted>@example.org/a"), ("https://example.org/a?tokens=x", "https://example.org/a?tokens=x"), ("https://example.org/a?X-Signature=x&api%2Dkey=y&monkey=z", "https://example.org/a?monkey=z"), ("no address?token=x", "no address?token=x"), ("", "")] { assert_eq!(fsRedactAddress(sAddress), sExpected, "{sAddress}"); }
        for (sName, bExpected) in [("%74oken", true), ("%7", false), ("%zztoken", false), ("%+74oken", false), ("access_token", true), ("%C3token", false), ("", false)] { assert_eq!(fbNamesCredential(sName), bExpected, "{sName}"); }
    }

    #[test]
    fn fnReadALongHostileTextInTime() {
        for (sPart, iTimes) in [("secret=\"\";", 300_000), ("ask-ant-", 20_000), ("ghp_", 200_000), ("https://a@", 100_000), ("https://a?sig=", 100_000), ("secret=", 100_000)] {
            let recordStart = std::time::Instant::now();
            fsRedactCredentials(&sPart.repeat(iTimes));
            assert!(recordStart.elapsed().as_secs() < 5, "{sPart} took {:?}", recordStart.elapsed());
        }
    }
}
