//! The hosts and ports that a sealed container may reach, computed from the project's settings,
//! so that every entry has a reason. Zenodo and Overleaf are missing on purpose: vaibify talks to
//! them from the user's computer, because the container holds no key for them.
#![forbid(unsafe_code)]

use std::collections::BTreeSet;
use serde_json::Value;

use crate::projectSettings::fbIsHostEntry;

const I_HTTPS_PORT: u16 = 443;
const LIST_GITHUB_HOSTS: [&str; 5] = ["github.com", "api.github.com", "codeload.github.com", "objects.githubusercontent.com", "raw.githubusercontent.com"];
const LIST_PACKAGE_HOSTS: [&str; 2] = ["pypi.org", "files.pythonhosted.org"];
const LIST_CONDA_HOSTS: [&str; 2] = ["conda.anaconda.org", "repo.anaconda.com"];
/// The agents install and update themselves from here.
const LIST_NPM_HOSTS: [&str; 1] = ["registry.npmjs.org"];
/// An agent reads papers here, which publishes nothing.
const LIST_ARXIV_HOSTS: [&str; 2] = ["arxiv.org", "export.arxiv.org"];

/// The hosts that an agent needs for its login and its work. The last four agents can use many
/// providers; the user allows those one by one.
const LIST_AGENT_HOSTS: [(&str, &[&str]); 8] = [
    ("claude", &["api.anthropic.com", "claude.ai", "platform.claude.com", "console.anthropic.com"]),
    ("codex", &["chatgpt.com", "api.openai.com", "auth.openai.com"]),
    ("gemini", &["generativelanguage.googleapis.com", "oauth2.googleapis.com", "accounts.google.com", "cloudcode-pa.googleapis.com"]),
    ("antigravity", &["antigravity.google", "accounts.google.com", "oauth2.googleapis.com", "cloudcode-pa.googleapis.com", "generativelanguage.googleapis.com",
        "daily-cloudcode-pa.googleapis.com", "www.googleapis.com", "antigravity-cli-auto-updater-974169037036.us-central1.run.app"]),
    ("opencode", &["opencode.ai"]),
    ("cline", &["app.cline.bot", "api.cline.bot"]),
    ("openhands", &["app.all-hands.dev"]),
    ("pi", &[]),
];

/// Read `host` or `host:port`, in small letters. Without a port it is that of https.
pub(crate) fn ftSplitHostEntry(sEntry: &str) -> Result<(String, u16), String> {
    if !fbIsHostEntry(sEntry) { return Err(format!("{sEntry:?} is not a host name, or a host name and a port")); }
    let sEntry = sEntry.trim().to_lowercase();
    let (sHost, sPort) = sEntry.split_once(':').unwrap_or((&sEntry, ""));
    Ok((sHost.to_owned(), sPort.parse().unwrap_or(I_HTTPS_PORT)))
}

/// Give the host of a repository's address, for the addresses that `fnCheckSettings` accepts.
fn fsReadRepositoryHost(sUrl: &str) -> String {
    let sPlace = match ["https://", "http://", "git://", "ssh://"].iter().find_map(|sScheme| sUrl.strip_prefix(sScheme)) {
        Some(sRest) => sRest.split(['/', '?', '#']).next().unwrap_or_default(),
        None if sUrl.contains('@') => sUrl,
        None => "",
    };
    let sHost = if sPlace == sUrl { sPlace.split_once('@').map_or("", |(_, sRest)| sRest) } else { sPlace.rsplit('@').next().unwrap_or_default() };
    sHost.split(':').next().unwrap_or_default().to_lowercase()
}

/// Compute the hosts and ports, both sorted, for settings that `fnCheckSettings` accepted.
pub(crate) fn ftComputeAllowlist(jsonSettings: &Value) -> Result<(Vec<String>, Vec<u16>), String> {
    let mut setHosts: BTreeSet<String> = [LIST_GITHUB_HOSTS.as_slice(), &LIST_PACKAGE_HOSTS, &LIST_ARXIV_HOSTS].concat().into_iter().map(str::to_owned).collect();
    let mut setPorts = BTreeSet::from([I_HTTPS_PORT]);
    let mut fnAllow = |saHosts: &[&str]| setHosts.extend(saHosts.iter().map(|sHost| (*sHost).to_owned()));
    let jsonFeatures = &jsonSettings["features"];
    for (sAgent, saHosts) in LIST_AGENT_HOSTS.iter().filter(|(sAgent, _)| jsonFeatures[*sAgent] == true) {
        fnAllow(saHosts);
        if jsonFeatures[format!("{sAgent}AutoUpdate")] != false { fnAllow(&LIST_NPM_HOSTS); }
    }
    if ["conda", "mamba"].iter().any(|sManager| jsonSettings["packageManager"] == *sManager) { fnAllow(&LIST_CONDA_HOSTS); }
    for jsonRepository in jsonSettings["repositories"].as_array().into_iter().flatten() {
        let sHost = fsReadRepositoryHost(jsonRepository["url"].as_str().unwrap_or_default());
        if sHost.is_empty() { continue; }
        if sHost.trim() != sHost || !fbIsHostEntry(&sHost) { return Err(format!("the repository {} is not at a host name that a sealed container can be allowed to reach: {sHost:?}", jsonRepository["name"])); }
        setHosts.insert(sHost);
    }
    for jsonEntry in jsonSettings["allowedHosts"].as_array().into_iter().flatten() {
        let (sHost, iPort) = ftSplitHostEntry(jsonEntry.as_str().unwrap_or_default())?;
        setHosts.insert(sHost);
        setPorts.insert(iPort);
    }
    Ok((setHosts.into_iter().collect(), setPorts.into_iter().collect()))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn fsList(jsonSettings: Value) -> String {
        ftComputeAllowlist(&jsonSettings).map_or_else(|sReason| sReason, |(saHosts, iaPorts)| format!("{} {iaPorts:?}", saHosts.join(" ")))
    }

    #[test]
    fn fnReachOnlyWhatTheProjectNeeds() {
        assert_eq!(fsList(json!({})), "api.github.com arxiv.org codeload.github.com export.arxiv.org files.pythonhosted.org github.com objects.githubusercontent.com pypi.org raw.githubusercontent.com [443]");
        let fbReaches = |jsonSettings: Value, sHost: &str| ftComputeAllowlist(&jsonSettings).unwrap().0.iter().any(|sOne| sOne == sHost);
        assert!(fbReaches(json!({"features": {"codex": true}}), "chatgpt.com") && fbReaches(json!({"features": {"codex": true}}), "registry.npmjs.org"));
        assert!(!fbReaches(json!({"features": {"codex": true, "codexAutoUpdate": false}}), "registry.npmjs.org"));
        assert!(!fbReaches(json!({"features": {"codex": true, "claude": false}}), "claude.ai"));
        assert!(fbReaches(json!({"packageManager": "mamba"}), "conda.anaconda.org") && !fbReaches(json!({"packageManager": "pip"}), "conda.anaconda.org"));
    }

    #[test]
    fn fnReachTheHostsOfTheRepositories() {
        for (sUrl, sHost) in [
            ("https://Example.org/a", "example.org"), ("https://ada:key@example.org:8443/a", "example.org"), ("ssh://git@h/x@y", "h"), ("git@forge.org:a/b", "forge.org"), ("a~b@forge.org:x", "forge.org"),
            ("git@h:a://b", "h"), ("https://h#x", "h"), ("https://", ""), ("nothing", ""),
        ] {
            assert_eq!(fsReadRepositoryHost(sUrl), sHost, "{sUrl}");
        }
        assert!(fsList(json!({"repositories": [{"name": "a", "url": "https://zenith.org/a"}]})).ends_with(" zenith.org [443]"));
        assert!(fsList(json!({"repositories": [{"name": "a", "url": "https://10.0.0.1/a"}]})).starts_with("the repository \"a\" is not at a host name"));
        assert!(!fsList(json!({"repositories": [{"name": "a", "url": "https://"}]})).contains("not at"));
        for sSpace in ["\u{a0}", "\u{b}", "\u{85}"] { assert!(fsList(json!({"repositories": [{"name": "a", "url": format!("https://a.org{sSpace}/x")}]})).contains("not at a host name"), "{sSpace:?}"); }
    }

    #[test]
    fn fnReachTheHostsThatTheUserAllowed() {
        assert!(fsList(json!({"allowedHosts": [" Zoo.org:8443 ", "zoo.org"]})).ends_with(" zoo.org [443, 8443]"));
        assert_eq!(ftSplitHostEntry("A.org:0080"), Ok(("a.org".into(), 80)));
        for sBad in ["", "10.0.0.1", "a:0", "a:b", "a b"] { assert!(ftSplitHostEntry(sBad).is_err(), "{sBad}"); }
        assert!(fsList(json!({"allowedHosts": [7]})).contains("is not a host name"));
    }
}
