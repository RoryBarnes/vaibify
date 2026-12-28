//! Which of the secrets that a project names this computer cannot provide. The names come with
//! the project, but the secrets do not, so a project that starts on one computer may miss some on
//! the next. The container starts without them, and the user must hear which are missing, what that
//! costs and what helps. No secret itself ever gets here: these words go to logs and to the page.
#![forbid(unsafe_code)]

use serde_json::{json, Value};

use crate::pythonValues::fsReadLooseText;

/// For each way to provide a secret: why it is missing, and what helps.
const LIST_WAYS: [(&str, &str, &str); 3] = [
    ("docker_secret", "no file exists at /run/secrets/<name> on this host", "Provide that file, or change the project's secret method."),
    ("gh_auth", "the GitHub CLI is not installed on this host, or it is not logged in", "Install the GitHub CLI and run `gh auth login` on this machine (not inside the container)."),
    ("keyring", "the OS keyring holds no entry for it, or the 'keyring' package is not installed", "Store the value in this host's keyring under the service 'vaibify', or install the 'keyring' package."),
];

fn fsDescribeCost(sName: &str) -> String {
    // The start of the container reads the GitHub token from this name.
    if sName == "gh_token" { return "the container starts, but git operations against GitHub run unauthenticated: pushes are rejected and private repositories cannot be cloned".into(); }
    format!("the container starts, but nothing will be mounted at /run/secrets/{sName}, so any step that reads it fails")
}

/// Describe each secret that cannot be provided. Whoever asks says whether one can be, and must
/// find that out without reading the secret, and must check the name first. A damaged entry is reported too.
pub(crate) fn flistDescribeMissing(jsonSecrets: &Value, fbCanProvide: impl Fn(&str, &str) -> bool) -> Vec<Value> {
    jsonSecrets.as_array().into_iter().flatten().filter_map(|jsonSecret| {
        let (sName, sMethod) = (fsReadLooseText(&jsonSecret["name"]), fsReadLooseText(&jsonSecret["method"]));
        let optionaltWay = LIST_WAYS.iter().find(|(sWay, _, _)| *sWay == sMethod);
        if optionaltWay.is_some() && fbCanProvide(&sName, &sMethod) { return None; }
        let (sReason, sRemedy) = match optionaltWay {
            Some((_, sReason, sRemedy)) => (sReason.replace("<name>", if sName.is_empty() { "<name>" } else { &sName }), (*sRemedy).to_owned()),
            None => (format!("'{sMethod}' is not a secret method vaibify supports"),
                format!("Set the secret's method to one of {} in the project configuration.", LIST_WAYS.map(|(sWay, _, _)| sWay).join(", "))),
        };
        Some(json!({"sReason": sReason, "sRemedy": sRemedy, "sCost": fsDescribeCost(&sName), "sName": sName, "sMethod": sMethod}))
    }).collect()
}

/// Say it in one line, so that whoever tells it uses the same words.
pub(crate) fn fsDescribeMissingSecret(jsonMissing: &Value) -> String {
    let fsRead = |sField: &str| fsReadLooseText(&jsonMissing[sField]);
    format!("secret '{}' ({}) cannot be resolved on this host: {} \u{2014} {}. {}", fsRead("sName"), fsRead("sMethod"), fsRead("sReason"), fsRead("sCost"), fsRead("sRemedy"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnTellEverySecretThatIsMissing() {
        let jsonSecrets = json!([{"name": "here", "method": "keyring"}, {"name": "gh_token", "method": "gh_auth"}, {"name": "data", "method": "docker_secret"}, {"name": "here", "method": "typo"}, "damaged"]);
        let listMissing = flistDescribeMissing(&jsonSecrets, |sName, _| sName == "here");
        let saLines: Vec<String> = listMissing.iter().map(fsDescribeMissingSecret).collect();
        assert_eq!(saLines.len(), 4);
        assert_eq!(saLines[0], "secret 'gh_token' (gh_auth) cannot be resolved on this host: the GitHub CLI is not installed on this host, or it is not logged in \u{2014} the container starts, but \
            git operations against GitHub run unauthenticated: pushes are rejected and private repositories cannot be cloned. Install the GitHub CLI and run `gh auth login` on this machine (not inside the container).");
        assert!(saLines[1].contains("no file exists at /run/secrets/data on this host") && saLines[1].contains("nothing will be mounted at /run/secrets/data,"));
        assert!(saLines[2].contains("'typo' is not a secret method") && saLines[2].contains("docker_secret, gh_auth, keyring"));
        assert!(saLines[3].contains("'' is not a secret method"));
        assert!(flistDescribeMissing(&Value::Null, |_, _| false).is_empty());
    }
}
