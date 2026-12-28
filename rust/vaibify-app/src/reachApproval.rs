//! The user's approval of what a container may reach.
//!
//! `vaibify.yml` can change by a hand that is not the user's, for example in a commit that a
//! coding agent made. So settings that let a container reach more (the open network, the
//! display, a folder of the host, a further host) are used only when the approval stored on
//! this computer covers exactly their present values.

use serde_json::{json, Value};
use vaibify_runtime::journalBridge::fsComputeJournalBytesSha256;

use crate::pythonValues::fsWriteCanonicalJson;

/// Give the four settings that let a container reach more, with their defaults.
pub(crate) fn fjsonReadReach(jsonConfiguration: &Value) -> Value {
    let fjsonRead = |sField: &str, jsonDefault: Value| jsonConfiguration.get(sField).cloned().unwrap_or(jsonDefault);
    json!({
        "sNetworkMode": fjsonRead("sNetworkMode", json!("")), "bX11Forwarding": fjsonRead("bX11Forwarding", json!(false)),
        "listBindMounts": fjsonRead("listBindMounts", json!([])), "listAllowedHosts": fjsonRead("listAllowedHosts", json!([])),
    })
}

/// Whether a value says something. A value of a form that vaibify does not know counts as one.
fn fbIsSet(jsonValue: &Value) -> bool {
    !(jsonValue.is_null() || jsonValue == &json!(false) || jsonValue == &json!([]) || jsonValue == &json!("") || jsonValue == &json!({})
        || jsonValue.as_f64() == Some(0.0))
}

fn fbIsOpen(jsonReach: &Value) -> bool { jsonReach["sNetworkMode"] == "open" }

pub(crate) fn fbWidensReach(jsonConfiguration: &Value) -> bool {
    let jsonReach = fjsonReadReach(jsonConfiguration);
    fbIsOpen(&jsonReach) || ["bX11Forwarding", "listBindMounts", "listAllowedHosts"].iter().any(|sField| fbIsSet(&jsonReach[*sField]))
}

pub(crate) fn fsHashReach(jsonConfiguration: &Value) -> Result<String, String> {
    Ok(fsComputeJournalBytesSha256(fsWriteCanonicalJson(&fjsonReadReach(jsonConfiguration))?.as_bytes()))
}

/// Make the record of an approval, or nothing when the settings reach no further.
pub(crate) fn foptionaljsonCreateApproval(jsonConfiguration: &Value, sNow: &str) -> Result<Option<Value>, String> {
    if !fbWidensReach(jsonConfiguration) { return Ok(None); }
    Ok(Some(json!({
        "sReachFingerprint": fsHashReach(jsonConfiguration)?, "sRecordedIso": sNow, "dictReachSettings": fjsonReadReach(jsonConfiguration),
    })))
}

/// Whether the stored approval covers exactly these settings.
pub(crate) fn fbCovers(jsonApproval: &Value, jsonConfiguration: &Value) -> Result<bool, String> {
    Ok(jsonApproval["sReachFingerprint"] == fsHashReach(jsonConfiguration)?.as_str())
}

/// Say whether a container may start with these settings.
pub(crate) fn fbMayStart(jsonApproval: &Value, jsonConfiguration: &Value) -> Result<bool, String> {
    Ok(!fbWidensReach(jsonConfiguration) || fbCovers(jsonApproval, jsonConfiguration)?)
}

fn fsReadDay(jsonApproval: &Value) -> String {
    match jsonApproval["sRecordedIso"].as_str() {
        Some(sTime) if !sTime.is_empty() => sTime.chars().take(10).collect(),
        _ => "an unknown date".into(),
    }
}

fn fsDescribeState(sField: &str, jsonReach: &Value, jsonApproval: &Value) -> String {
    if !fbIsSet(jsonApproval) { return "not yet approved".into(); }
    let bSame = jsonApproval["dictReachSettings"].get(sField) == Some(&jsonReach[sField]);
    format!("{} on {}", if bSame { "approved" } else { "changed since you approved it" }, fsReadDay(jsonApproval))
}

fn fsDescribeFolder(jsonMount: &Value) -> String {
    let sHost = ["host", "source"].iter().filter_map(|sName| jsonMount[*sName].as_str()).find(|sHost| !sHost.is_empty()).unwrap_or("?");
    format!("{sHost} ({})", if jsonMount["readWrite"] == true { "read-write" } else { "read-only" })
}

/// Join the parts of a list setting. A setting that is not a list is shown as it stands.
fn fsJoinParts(jsonParts: &Value, fsDescribe: impl Fn(&Value) -> String) -> String {
    jsonParts.as_array().map_or_else(|| jsonParts.to_string(), |listParts| listParts.iter().map(fsDescribe).collect::<Vec<String>>().join(", "))
}

fn flistDescribeReach(jsonReach: &Value, jsonApproval: &Value) -> Vec<String> {
    let fsDescribe = |sField: &str| fsDescribeState(sField, jsonReach, jsonApproval);
    let mut saBullets = Vec::new();
    if fbIsOpen(jsonReach) {
        saBullets.push(format!("Network mode open: anything running in the container, including an AI agent, may be able to reach services on \
            this computer (loopback-only ones included on macOS under Colima) and on your network. Web mode reaches the public internet \
            without exposing this computer ({}).", fsDescribe("sNetworkMode")));
    }
    if fbIsSet(&jsonReach["bX11Forwarding"]) {
        saBullets.push(format!("X11 forwarding: programs in the container may open windows on your display ({}).", fsDescribe("bX11Forwarding")));
    }
    if fbIsSet(&jsonReach["listBindMounts"]) {
        saBullets.push(format!("Bind mounts: {} ({}).", fsJoinParts(&jsonReach["listBindMounts"], fsDescribeFolder), fsDescribe("listBindMounts")));
    }
    if fbIsSet(&jsonReach["listAllowedHosts"]) {
        let sHosts = fsJoinParts(&jsonReach["listAllowedHosts"], |jsonHost| jsonHost.as_str().map_or_else(|| jsonHost.to_string(), str::to_owned));
        saBullets.push(format!("Allowed hosts: {sHosts} ({}).", fsDescribe("listAllowedHosts")));
    }
    saBullets
}

/// Build the question that the page and the command line both show. The answer must name the
/// hash in it, so that a file that changed after the question is refused.
pub(crate) fn fjsonCreateQuestion(jsonConfiguration: &Value, jsonApproval: &Value, bRegistered: bool) -> Result<Value, String> {
    let jsonReach = fjsonReadReach(jsonConfiguration);
    let bAnswered = fbIsSet(jsonApproval);
    let saBullets = flistDescribeReach(&jsonReach, jsonApproval);
    let sIntroduction = if bAnswered { format!("they changed since you approved them on {}:", fsReadDay(jsonApproval)) }
        else { "this computer has no record that you approved them:".into() };
    let sOrigin = match (bRegistered, bAnswered) {
        (false, _) => "This project is not registered on this computer, so there is nowhere to record your approval; register it first.",
        (true, true) => "These were written to vaibify.yml by something other than this dashboard: a text editor, or a commit pulled into the \
            project. Approve them only if you made or expected these changes. You will be asked again only when they change.",
        (true, false) => "This project has not yet been approved on this computer. You will be asked again only when these settings change.",
    };
    let sBullets: String = saBullets.iter().map(|sBullet| format!("\u{2022} {sBullet}\n")).collect();
    Ok(json!({
        "sTitle": "Approve what this container may reach?",
        "sText": format!("vaibify.yml asks for settings that widen what the container reaches, and {sIntroduction}\n{sBullets}{sOrigin}"),
        "listBullets": saBullets, "sReachFingerprint": fsHashReach(jsonConfiguration)?, "dictReachSettings": jsonReach,
        "bRegistered": bRegistered, "bAnswerCoversConfiguration": bAnswered && fbCovers(jsonApproval, jsonConfiguration)?,
        "dictCurrentAnswer": if bAnswered { jsonApproval.clone() } else { json!({}) },
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fjsonApprove(jsonConfiguration: &Value) -> Value { foptionaljsonCreateApproval(jsonConfiguration, "2026-01-02T03:04:05+00:00").unwrap().unwrap() }

    #[test]
    fn fnAskOnlyWhenAContainerReachesFurther() {
        for jsonNarrow in [json!({}), json!({"sNetworkMode": "web", "bX11Forwarding": false, "listBindMounts": [], "listAllowedHosts": []})] {
            assert!(fbMayStart(&Value::Null, &jsonNarrow).unwrap());
            assert_eq!(foptionaljsonCreateApproval(&jsonNarrow, "now").unwrap(), None);
        }
        for jsonWide in [json!({"sNetworkMode": "open"}), json!({"bX11Forwarding": true}), json!({"listBindMounts": [{"host": "/a"}]}),
            json!({"listAllowedHosts": ["example.org"]})] {
            assert!(!fbMayStart(&Value::Null, &jsonWide).unwrap(), "{jsonWide}");
            assert!(fbMayStart(&fjsonApprove(&jsonWide), &jsonWide).unwrap(), "{jsonWide}");
        }
    }

    #[test]
    fn fnRefuseAnApprovalOfOtherSettings() {
        let jsonBefore = json!({"listBindMounts": [{"host": "/a", "container": "/b"}], "sPythonVersion": "3.12"});
        let jsonApproval = fjsonApprove(&jsonBefore);
        let mut jsonAfter = jsonBefore.clone();
        jsonAfter["sPythonVersion"] = json!("3.13");
        assert!(fbMayStart(&jsonApproval, &jsonAfter).unwrap());
        jsonAfter["listBindMounts"][0]["readWrite"] = json!(true);
        assert!(!fbMayStart(&jsonApproval, &jsonAfter).unwrap());
        let jsonQuestion = fjsonCreateQuestion(&jsonAfter, &jsonApproval, true).unwrap();
        assert_eq!(jsonQuestion["bAnswerCoversConfiguration"], false);
        assert_eq!(jsonQuestion["listBullets"], json!(["Bind mounts: /a (read-write) (changed since you approved it on 2026-01-02)."]));
    }

    #[test]
    fn fnNameWhatIsNewInAQuestion() {
        let jsonApproval = fjsonApprove(&json!({"bX11Forwarding": true}));
        let jsonQuestion = fjsonCreateQuestion(&json!({"bX11Forwarding": true, "listAllowedHosts": ["example.org"]}), &jsonApproval, true).unwrap();
        assert!(jsonQuestion["listBullets"][0].as_str().unwrap().ends_with("(approved on 2026-01-02)."));
        assert!(jsonQuestion["listBullets"][1].as_str().unwrap().contains("example.org (changed since"));
        let jsonFirst = fjsonCreateQuestion(&json!({"sNetworkMode": "open"}), &Value::Null, false).unwrap();
        assert!(jsonFirst["listBullets"][0].as_str().unwrap().contains("(not yet approved)"));
        assert!(jsonFirst["sText"].as_str().unwrap().contains("register it first"));
    }
}
