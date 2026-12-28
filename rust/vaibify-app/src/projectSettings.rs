//! The settings in `vaibify.yml` after the file was read: fill in what the author left out, and
//! refuse what could not work or could do harm. Reading the file itself is not done here.
#![forbid(unsafe_code)]

use std::net::Ipv4Addr;
use serde_json::{json, Map, Value};
use vaibify_runtime::workflowPlanning::fsNormalizePosixPathText;

use crate::bindMounts::{fnCheckMount, MountHost};

const I_LONGEST_FIELD: usize = 256;
const LIST_AGENTS: [&str; 8] = ["claude", "codex", "gemini", "antigravity", "opencode", "cline", "openhands", "pi"];
const LIST_OTHER_FEATURES: [&str; 8] = ["jupyter", "rLanguage", "julia", "database", "dvc", "nestedSampling", "latex", "gpu"];
const LIST_LIST_FIELDS: [&str; 8] = [
    "repositories", "systemPackages", "pythonPackages", "condaPackages", "binaries", "ports", "bindMounts", "secrets",
];
const LIST_INSTALL_METHODS: [&str; 5] = ["c_and_pip", "pip_no_deps", "pip_editable", "scripts_only", "reference"];

/// Give the settings of a project that sets nothing. No network mode is among them: the user
/// has to choose one before a container can start.
pub(crate) fn fjsonCreateDefaults() -> Value {
    let mut dictFeatures: Map<String, Value> = LIST_OTHER_FEATURES.iter().map(|sName| ((*sName).to_owned(), json!(*sName == "latex"))).collect();
    for sAgent in LIST_AGENTS {
        dictFeatures.insert(sAgent.to_owned(), json!(false));
        dictFeatures.insert(format!("{sAgent}AutoUpdate"), json!(true));
    }
    json!({
        "projectName": "", "containerUser": "researcher", "pythonVersion": "3.12", "baseImage": "ubuntu:24.04", "workspaceRoot": "/workspace",
        "packageManager": "pip", "pipInstallFlags": "--prefer-binary",
        "systemPackages": ["gcc", "make", "git", "curl", "ca-certificates", "gnupg", "gosu", "time"],
        "repositories": [], "pythonPackages": [], "condaPackages": [], "binaries": [], "ports": [], "bindMounts": [], "secrets": [], "allowedHosts": [],
        "networkIsolation": false, "x11Forwarding": false, "neverSleep": false,
        "dashboardPort": 0, "cpuLimit": 0, "memoryLimitGigabytes": 0.0, "pidsLimit": 16384,
        "features": dictFeatures,
        "reproducibility": {"zenodoService": "sandbox", "latexRoot": "src/tex", "figuresRoot": "src/tex/figures",
            "overleaf": {"projectId": "", "figureDirectory": "figures", "pullPaths": []}},
    })
}

/// Put the author's settings over the defaults, and give both names of the network setting the
/// same meaning. `networkIsolation: false` alone says only "not isolated" and chooses no mode.
pub(crate) fn fjsonMergeWithDefaults(dictAuthor: &Map<String, Value>) -> Value {
    let mut jsonMerged = fjsonCreateDefaults();
    for (sField, jsonGiven) in dictAuthor {
        match (sField.as_str(), jsonGiven) {
            ("features", Value::Object(dictGiven)) => fnLayOver(&mut jsonMerged["features"], dictGiven),
            ("reproducibility", Value::Object(dictGiven)) => for (sInner, jsonInner) in dictGiven {
                match (sInner.as_str(), jsonInner) {
                    ("overleaf", Value::Object(dictInner)) => fnLayOver(&mut jsonMerged["reproducibility"]["overleaf"], dictInner),
                    _ => jsonMerged["reproducibility"][sInner] = jsonInner.clone(),
                }
            },
            _ => jsonMerged[sField] = jsonGiven.clone(),
        }
    }
    match (dictAuthor.get("networkMode"), dictAuthor.get("networkIsolation")) {
        (None, Some(Value::Bool(true))) => jsonMerged["networkMode"] = json!("isolated"),
        (Some(jsonMode), None) => jsonMerged["networkIsolation"] = json!(jsonMode == "isolated"),
        _ => {}
    }
    jsonMerged
}

fn fnLayOver(jsonBelow: &mut Value, dictAbove: &Map<String, Value>) {
    for (sField, jsonValue) in dictAbove { jsonBelow[sField] = jsonValue.clone(); }
}

/// Check settings that `fjsonMergeWithDefaults` completed. The error names the first setting
/// that is wrong. Shared folders are checked again with the project's own folder, elsewhere.
pub(crate) fn fnCheckSettings(jsonSettings: &Value, recordHost: &MountHost) -> Result<(), String> {
    let fnRequire = |bGood: bool, sReason: &str| if bGood { Ok(()) } else { Err(sReason.to_owned()) };
    fnRequire(fbIsStorageName(&jsonSettings["projectName"]), "projectName must start with a letter or digit, and hold at most 63 letters, digits, spaces, dots, lines and dashes")?;
    fnRequire(["pip", "conda", "mamba"].iter().any(|sManager| jsonSettings["packageManager"] == *sManager), "packageManager must be pip, conda or mamba")?;
    for sField in LIST_LIST_FIELDS {
        fnRequire(jsonSettings[sField].is_null() || jsonSettings[sField].is_array(), &format!("{sField} must be a list"))?;
    }
    fnRequire(flistRead(jsonSettings, "condaPackages").is_empty(), "condaPackages is not supported: nothing would install them")?;
    for jsonMount in flistRead(jsonSettings, "bindMounts") { fnCheckMount(jsonMount, recordHost, None, None)?; }
    fnCheckRepositories(jsonSettings)?;
    for (jsonGroup, sName) in [(&jsonSettings["features"], "features"), (&jsonSettings["reproducibility"], "reproducibility"), (&jsonSettings["reproducibility"]["overleaf"], "reproducibility.overleaf")] {
        fnRequire(jsonGroup.is_object(), &format!("{sName} must hold settings by name"))?;
    }
    fnRequire(jsonSettings["features"].as_object().is_some_and(|dictFeatures| dictFeatures.values().all(Value::is_boolean)),
        "every entry of features must be true or false")?;
    fnRequire(jsonSettings["dashboardPort"].as_u64().is_some_and(|iPort| iPort == 0 || (1024..=65535).contains(&iPort)), "dashboardPort must be 0 or from 1024 to 65535")?;
    fnRequire(jsonSettings["cpuLimit"].is_u64(), "cpuLimit must be a whole number, 0 or more")?;
    fnRequire(jsonSettings["memoryLimitGigabytes"].as_f64().is_some_and(|dMemory| dMemory == 0.0 || dMemory >= 0.25), "memoryLimitGigabytes must be 0 or at least 0.25")?;
    fnRequire(jsonSettings["pidsLimit"].as_u64().is_some_and(|iLimit| iLimit > 0), "pidsLimit must be a whole number above 0")?;
    fnCheckNetwork(jsonSettings)
}

fn flistRead<'a>(jsonSettings: &'a Value, sField: &str) -> &'a [Value] {
    jsonSettings[sField].as_array().map(Vec::as_slice).unwrap_or_default()
}

/// Say whether a name can be stored, name a lock file and stand in a command. Only a container
/// needs the stricter name of `fbIsDockerName`.
pub(crate) fn fbIsStorageName(jsonName: &Value) -> bool {
    jsonName.as_str().is_some_and(|sName| fbIsNameOf(sName, 63, |iOne| iOne.is_ascii_alphanumeric() || b" _.-".contains(&iOne)) && !sName.ends_with(' '))
}

/// Say whether Docker takes a name for a container and also for an image, which allows no
/// capital letters.
pub(crate) fn fbIsDockerName(sName: &str) -> bool {
    fbIsNameOf(sName, 63, |iOne| iOne.is_ascii_lowercase() || iOne.is_ascii_digit() || b"_.-".contains(&iOne))
}

fn fbIsNameOf(sName: &str, iLongest: usize, fbAllows: impl Fn(u8) -> bool) -> bool {
    sName.len() <= iLongest && sName.as_bytes().first().is_some_and(u8::is_ascii_alphanumeric) && sName.bytes().all(fbAllows)
}

/// Check the network mode, and that the old setting `networkIsolation` agrees with it. A project
/// without a mode passes, so that it stays visible; its container cannot start.
fn fnCheckNetwork(jsonSettings: &Value) -> Result<(), String> {
    let jsonMode = &jsonSettings["networkMode"];
    if !jsonMode.is_null() && !["open", "allowlist", "isolated", "web"].iter().any(|sMode| jsonMode == *sMode) {
        return Err("networkMode must be web, allowlist, isolated or open".into());
    }
    let bIsolated = jsonSettings["networkIsolation"].as_bool().ok_or("networkIsolation must be true or false")?;
    if !jsonSettings["allowedHosts"].as_array().is_some_and(|listHosts| listHosts.iter().all(|jsonHost| jsonHost.as_str().is_some_and(fbIsHostEntry))) {
        return Err("allowedHosts must be a list of host names, each with a port if it is not 443".into());
    }
    if jsonSettings.get("networkMode").is_some() && bIsolated != (jsonMode == "isolated") { return Err("networkMode and networkIsolation disagree; keep one".into()); }
    Ok(())
}

/// Say whether a text is `host` or `host:port`. An ordinary address such as `10.0.0.1` is refused, as the
/// proxy judges names; other spellings of one pass here, and the proxy has to refuse them.
pub(crate) fn fbIsHostEntry(sEntry: &str) -> bool {
    let sEntry = sEntry.trim();
    let (sHost, sPort) = sEntry.split_once(':').unwrap_or((sEntry, "443"));
    let bPort = (1..=5).contains(&sPort.len()) && sPort.bytes().all(|iOne| iOne.is_ascii_digit()) && sPort.parse::<u16>().is_ok_and(|iPort| iPort > 0);
    bPort && fbIsNameOf(sHost, 253, |iOne| iOne.is_ascii_alphanumeric() || b".-".contains(&iOne))
        && sHost.as_bytes().last().is_some_and(u8::is_ascii_alphanumeric) && sHost.parse::<Ipv4Addr>().is_err()
}

/// Read a text of a repository. Python takes null, false, zero and empty values for no text.
fn foptionalsReadField<'a>(jsonRepository: &'a Value, sField: &str) -> Option<&'a str> {
    match &jsonRepository[sField] {
        Value::String(sText) => Some(sText),
        Value::Null | Value::Bool(false) => Some(""),
        Value::Number(recordNumber) if recordNumber.as_f64() == Some(0.0) => Some(""),
        Value::Array(listItems) if listItems.is_empty() => Some(""),
        Value::Object(dictItems) if dictItems.is_empty() => Some(""),
        _ => None,
    }
}

/// Say whether a field of a repository is a text of a bearable length that passes one more check.
fn fbFits(jsonRepository: &Value, sField: &str, fbAllows: impl Fn(&str) -> bool) -> bool {
    foptionalsReadField(jsonRepository, sField).is_some_and(|sText| sText.chars().count() <= I_LONGEST_FIELD && fbAllows(sText))
}

/// Say whether the container can clone a repository. Its fields become one line of a file, with
/// `|` between them, and arguments of git. An address such as `ext::…` would run a command.
fn fbIsRepository(jsonRepository: &Value) -> bool {
    let fbHolds = |sText: &str, sForbidden: &str| sText.chars().any(|sOne| "|\n\r\0".contains(sOne) || sForbidden.contains(sOne));
    let fbIsPlain = |sText: &str, sMore: &str| sText.chars().all(|sOne| sOne.is_ascii_alphanumeric() || sMore.contains(sOne));
    jsonRepository.is_object()
        && fbFits(jsonRepository, "name", |sName| !["", ".", "..", ".git", ".vaibify"].contains(&sName) && fbIsPlain(sName, "._-"))
        && fbFits(jsonRepository, "url", |sUrl| !sUrl.starts_with('-') && !fbHolds(sUrl, " \t;&$()<>`\"'\\*?{}[]")
            && (["https://", "http://", "git://", "ssh://"].iter().any(|sScheme| sUrl.starts_with(sScheme))
                || sUrl.split_once('@').and_then(|(sUser, sRest)| Some((sUser, sRest.split_once(':')?)))
                    .is_some_and(|(sUser, (sHost, sPath))| [sUser, sHost].iter().all(|sPart| !sPart.is_empty() && fbIsPlain(sPart, "._~-")) && !sPath.is_empty())))
        && fbFits(jsonRepository, "branch", |sBranch| !sBranch.contains("..") && fbIsPlain(sBranch, "._/-"))
        && fbFits(jsonRepository, "installMethod", |sMethod| sMethod.is_empty() || LIST_INSTALL_METHODS.contains(&sMethod))
        && fbFits(jsonRepository, "destination", |sPlace| sPlace.is_empty() || (!fbHolds(sPlace, "") && sPlace.split('/').all(fbIsPlainPart)))
}

/// Say whether a part of a destination is a plain name. The start script compares destinations as
/// texts and deletes what is in the way, so `./tool`, `tool/`, `.git` and `.vaibify` are refused.
fn fbIsPlainPart(sPart: &str) -> bool {
    !["", ".", "..", ".git", ".vaibify"].contains(&sPart.to_lowercase().as_str())
}

/// Give a path in the container as the system reads it. Docker takes `//data` for `/data`.
fn fsNormalizeContainerPath(sPath: &str) -> String {
    let sNormal = fsNormalizePosixPathText(sPath);
    if sNormal.starts_with("//") { sNormal[1..].to_owned() } else { sNormal }
}

/// Refuse repositories that would be cloned or moved over a shared folder, over each other or
/// into themselves: the container deletes what stands at the place to which it moves one.
fn fnCheckRepositories(jsonSettings: &Value) -> Result<(), String> {
    let listRepositories = flistRead(jsonSettings, "repositories");
    if let Some(jsonBad) = listRepositories.iter().find(|jsonRepository| !fbIsRepository(jsonRepository)) {
        return Err(format!("the entry {} of repositories cannot be used", jsonBad["name"]));
    }
    let sWorkspace = match foptionalsReadField(jsonSettings, "workspaceRoot").ok_or("workspaceRoot must be a path")? { "" => "/workspace", sRoot => sRoot };
    if !sWorkspace.starts_with('/') { return Err("workspaceRoot must begin with /".into()); }
    let fsPlace = |sName: &str| fsNormalizeContainerPath(&format!("{sWorkspace}/{sName}")).to_lowercase();
    let saShared: Vec<String> = flistRead(jsonSettings, "bindMounts").iter().filter_map(|jsonMount| jsonMount["container"].as_str())
        .map(|sPath| fsNormalizeContainerPath(sPath).to_lowercase()).collect();
    let mut saTaken: Vec<String> = Vec::new();
    for jsonRepository in listRepositories {
        let fsRead = |sField: &str| foptionalsReadField(jsonRepository, sField).unwrap_or_default();
        let mut saPlaces = vec![fsPlace(fsRead("name"))];
        if !fsRead("destination").is_empty() {
            let sMoved = fsPlace(fsRead("destination"));
            if sMoved != saPlaces[0] {
                if fbNest(&sMoved, &saPlaces[0]) { return Err(format!("the repository {} would be moved into itself", jsonRepository["name"])); }
                saPlaces.push(sMoved);
            }
        }
        for sPlace in &saPlaces {
            if saShared.iter().any(|sOther| fbNest(sPlace, sOther)) { return Err(format!("the repository {} would overwrite a shared folder", jsonRepository["name"])); }
            if saTaken.iter().any(|sOther| fbNest(sPlace, sOther)) { return Err(format!("the repository {} and another one use the same place", jsonRepository["name"])); }
        }
        saTaken.extend(saPlaces);
    }
    Ok(())
}

/// Say whether two paths are the same or one lies in the other. Everything lies in `/`.
fn fbNest(sFirst: &str, sSecond: &str) -> bool {
    let fbLiesIn = |sInner: &str, sOuter: &str| sOuter == "/" || sInner.strip_prefix(sOuter).is_some_and(|sRest| sRest.starts_with('/'));
    sFirst == sSecond || fbLiesIn(sFirst, sSecond) || fbLiesIn(sSecond, sFirst)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fsCheck(jsonChange: Value) -> String {
        let recordHost = MountHost { pathHome: "/people/ada".into(), pathWorking: "/".into(), sDockerHost: String::new(), pathDockerConfiguration: "/people/ada/.docker".into() };
        let mut dictAuthor = json!({"projectName": "My Planet", "networkMode": "web"}).as_object().unwrap().clone();
        dictAuthor.extend(jsonChange.as_object().unwrap().clone());
        fnCheckSettings(&fjsonMergeWithDefaults(&dictAuthor), &recordHost).err().unwrap_or_default()
    }

    fn fsCheckRepository(jsonChange: Value, sShared: &str) -> String {
        let mut jsonRepository = json!({"name": "tool", "url": "https://example.org/tool.git"});
        for (sField, jsonValue) in jsonChange.as_object().unwrap() { jsonRepository[sField] = jsonValue.clone(); }
        fsCheck(json!({"repositories": [jsonRepository], "bindMounts": [{"host": "/people/ada/data", "container": sShared}]}))
    }

    #[test]
    fn fnFillInWhatTheAuthorLeftOut() {
        let jsonAuthor = json!({"features": {"julia": true}, "reproducibility": {"overleaf": {"projectId": "p"}, "latexRoot": "tex"}, "networkIsolation": true});
        let jsonMerged = fjsonMergeWithDefaults(jsonAuthor.as_object().unwrap());
        assert_eq!((&jsonMerged["features"]["julia"], &jsonMerged["features"]["latex"]), (&json!(true), &json!(true)));
        assert_eq!(jsonMerged["reproducibility"]["overleaf"], json!({"projectId": "p", "figureDirectory": "figures", "pullPaths": []}));
        assert_eq!((&jsonMerged["reproducibility"]["latexRoot"], &jsonMerged["networkMode"]), (&json!("tex"), &json!("isolated")));
        let fjsonMode = |jsonAuthor: Value| fjsonMergeWithDefaults(jsonAuthor.as_object().unwrap()).get("networkMode").cloned();
        assert_eq!((fjsonMode(json!({})), fjsonMode(json!({"networkIsolation": false}))), (None, None));
        assert_eq!(fjsonMergeWithDefaults(json!({"networkMode": "isolated"}).as_object().unwrap())["networkIsolation"], true);
    }

    #[test]
    fn fnRefuseSettingsThatCannotWork() {
        for jsonGood in [json!({}), json!({"dashboardPort": 1024}), json!({"memoryLimitGigabytes": 0.25, "cpuLimit": 3}), json!({"allowedHosts": [" Example.org ", "a:8443"]}), json!({"bindMounts": null})] {
            assert_eq!(fsCheck(jsonGood.clone()), "", "{jsonGood}");
        }
        for (jsonBad, sWord) in [
            (json!({"projectName": "a "}), "projectName"), (json!({"projectName": "a\n"}), "projectName"), (json!({"packageManager": null}), "packageManager"),
            (json!({"condaPackages": ["numpy"]}), "condaPackages"), (json!({"ports": {}}), "ports"), (json!({"features": {"gpu": 1}}), "features"),
            (json!({"features": null}), "features must hold"), (json!({"reproducibility": null}), "reproducibility must"), (json!({"reproducibility": {"overleaf": 7}}), "overleaf"), (json!({"repositories": [], "workspaceRoot": "work"}), "workspaceRoot"),
            (json!({"dashboardPort": 80}), "dashboardPort"), (json!({"cpuLimit": -1}), "cpuLimit"), (json!({"cpuLimit": 1.0}), "cpuLimit"), (json!({"memoryLimitGigabytes": 0.1}), "memoryLimit"),
            (json!({"pidsLimit": 0}), "pidsLimit"), (json!({"networkMode": "bridge"}), "networkMode"), (json!({"networkIsolation": true}), "disagree"),
            (json!({"allowedHosts": ["10.0.0.1"]}), "allowedHosts"), (json!({"allowedHosts": ["a:0"]}), "allowedHosts"), (json!({"allowedHosts": ["-a"]}), "allowedHosts"),
            (json!({"bindMounts": [{"host": "/people/ada/.ssh", "container": "/x"}]}), "denied location"),
        ] {
            assert!(fsCheck(jsonBad.clone()).contains(sWord), "{jsonBad}: {}", fsCheck(jsonBad.clone()));
        }
    }

    #[test]
    fn fnRefuseARepositoryThatCouldRunOrDeleteSomething() {
        for jsonGood in [json!({}), json!({"url": "git@example.org:a/b.git", "branch": "v1.2/x", "destination": "sub/tool"}), json!({"destination": "tool", "installMethod": null})] {
            assert_eq!(fsCheckRepository(jsonGood.clone(), "/mnt"), "", "{jsonGood}");
        }
        for jsonBad in [
            json!({"name": ".git"}), json!({"name": "a/b"}), json!({"name": "tool\n"}), json!({"branch": "main\n"}), json!({"branch": "a..b"}), json!({"url": "ext::sh"}), json!({"url": "file:///etc"}),
            json!({"url": "-ox@h:p"}), json!({"url": "https://a/$(id)"}), json!({"url": format!("https://a/{}", "a".repeat(247))}), json!({"url": 7}), json!({"installMethod": "make"}),
            json!({"destination": "/etc"}), json!({"destination": "../x"}), json!({"destination": "a|b"}), json!({"destination": "./tool"}), json!({"destination": "tool/"}), json!({"destination": "."}),
            json!({"destination": ".Vaibify/logs"}), json!({"destination": "a/.git"}),
        ] {
            assert!(fsCheckRepository(jsonBad.clone(), "/mnt").contains("cannot be used"), "{jsonBad}");
        }
        for sShared in ["/workspace/Data", "//workspace/data", "/workspace/data/deeper", "/workspace", "/"] {
            assert!(fsCheckRepository(json!({"destination": "data"}), sShared).contains("shared folder"), "{sShared}");
        }
        assert!(fsCheckRepository(json!({"destination": "tool/inner"}), "/mnt").contains("into itself"));
        let fsBoth = |sDestination: &str| fsCheck(json!({"repositories": [{"name": "a", "url": "https://x/a"}, {"name": "b", "url": "https://x/b", "destination": sDestination}]}));
        assert_eq!((fsBoth("c"), fsBoth("A")), (String::new(), "the repository \"b\" and another one use the same place".into()));
    }

    #[test]
    fn fnGiveAContainerANameThatDockerTakes() {
        for sName in ["a", "9-b_c.d"] { assert!(fbIsDockerName(sName), "{sName}"); }
        for sName in ["", "A", "a b", "-a", "a\n", &"a".repeat(64)] { assert!(!fbIsDockerName(sName), "{sName:?}"); }
        assert!(fbIsStorageName(&json!("A b")) && !fbIsStorageName(&json!(7)));
    }
}
