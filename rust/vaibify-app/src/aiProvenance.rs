//! What a project says and records about the AI agents that worked on it: how complete that
//! record is, and the stamp of facts that vaibify itself writes beside the declaration.
#![forbid(unsafe_code)]

use serde_json::{json, Value};
use crate::imageDeposit::fbIsBlank;
use crate::levelTwoBlockers::{fbAnswersPersonalSetup, fbDeclaresModels};
use crate::publishedEnvelope::foptionaliReadMoment;

/// What the stamp takes for granted instead of recording it.
const S_TRUST_BASE: &str = "This record is complete assuming the host kernel, the Docker daemon, and the vaibify hub were unmodified, and no host-root actor bypassed them.";

/// The agents that vaibify can install in an image.
const SA_AGENTS: [&str; 8] = ["claude", "codex", "gemini", "antigravity", "opencode", "cline", "openhands", "pi"];

/// Say how complete the record is: `untracked`, `declared`, `recorded` or `supervised`. Each
/// needs the ones before it, because a record of an agent that nobody declared proves little.
pub(crate) fn fsNameRecordState(jsonWorkflow: &Value) -> &'static str {
    let jsonProvenance = &jsonWorkflow["dictAiProvenance"];
    let jsonPrompts = &jsonProvenance["dictPromptRecord"];
    if !fbDeclaresModels(jsonProvenance) || !fbAnswersPersonalSetup(jsonProvenance) { return "untracked"; }
    if jsonPrompts["bEnabled"] != true || jsonPrompts["bFirstCaptureReviewed"] != true { return "declared"; }
    if jsonProvenance["dictSupervision"]["bEnabled"] == true { "supervised" } else { "recorded" }
}

/// Report whether supervision found nothing, or is not in use. The evidence is computed from
/// the files that only grow, and never from the count in the project file, which the agent can
/// edit. Missing evidence is no clean result.
pub(crate) fn fbIsSupervisionClean(jsonWorkflow: &Value, jsonEvidence: &Value) -> bool {
    if jsonWorkflow["dictAiProvenance"]["dictSupervision"]["bEnabled"] != true { return true; }
    jsonEvidence["iFlagCount"] == 0 && ["bFlagChainIntact", "bEventChainIntact", "bPersistedFlagCountMatches", "bHostAnchorConsistent"].iter().all(|sField| jsonEvidence[*sField] == true)
}

/// What vaibify saw when it made the stamp. A hash is empty for a file that is not there, and
/// `jsonNetworkIsolated` is null when nobody could look.
pub(crate) struct StampFacts<'a> {
    pub(crate) sHubModel: &'a str,
    pub(crate) jsonAgentVersions: Value,
    pub(crate) sWorkspacePromptHash: &'a str,
    pub(crate) sProjectContextHash: &'a str,
    pub(crate) jsonNetworkIsolated: Value,
    pub(crate) sNow: &'a str,
}

/// Read the index of recorded prompts and the list of findings about unnamed changes. Text
/// is nothing for a file that is not there. A damaged file is refused: without that, the
/// stamp would say that nothing was found.
fn ftReadSupervision(optionalsIndex: Option<&str>, optionalsFlags: Option<&str>) -> Result<(Value, Vec<Value>), String> {
    let jsonIndex: Value = serde_json::from_str(optionalsIndex.unwrap_or("{}")).map_err(|errorRead| format!("The index of the prompt record is damaged: {errorRead}"))?;
    let jsonIntervals = match &jsonIndex["listCoverageIntervals"] { Value::Array(_) => jsonIndex["listCoverageIntervals"].clone(), Value::Null if jsonIndex.is_object() => json!([]), _ => return Err("The index of the prompt record is damaged".into()) };
    let listFlags = optionalsFlags.unwrap_or("").split('\n').filter(|sLine| !sLine.trim().is_empty()).map(|sLine| {
        serde_json::from_str(sLine).ok().filter(Value::is_object).ok_or_else(|| "The list of supervision findings is damaged".to_string())
    }).collect::<Result<Vec<Value>, String>>()?;
    Ok((jsonIntervals, listFlags))
}

/// Make the stamp for the present declaration.
pub(crate) fn fjsonBuildStamp(jsonWorkflow: &Value, recordFacts: &StampFacts, optionalsIndex: Option<&str>, optionalsFlags: Option<&str>) -> Result<Value, String> {
    let (jsonIntervals, listFlags) = ftReadSupervision(optionalsIndex, optionalsFlags)?;
    Ok(json!({
        "listDeclaredModels":fjsonReadModels(jsonWorkflow), "sHubInvokerModelId":recordFacts.sHubModel, "dictAgentCliVersions":recordFacts.jsonAgentVersions,
        "sWorkspacePromptSha256":recordFacts.sWorkspacePromptHash, "sProjectContextSha256":recordFacts.sProjectContextHash, "bNetworkIsolatedAtCapture":recordFacts.jsonNetworkIsolated,
        "sTrustBaseStatement":S_TRUST_BASE, "sCapturedAtUtc":recordFacts.sNow, "listSupervisionIntervals":jsonIntervals, "listUnattributedFlags":listFlags,
    }))
}

fn fjsonReadModels(jsonWorkflow: &Value) -> Value {
    let jsonModels = &jsonWorkflow["dictAiProvenance"]["listDeclaredModels"];
    if fbIsBlank(jsonModels) { json!([]) } else { jsonModels.clone() }
}

/// Report whether the stamp still says what vaibify would write, as Python judges it. The
/// models, the statement and a given context hash must be equal. Versions, hashes, the
/// network answer and the time must have their proper form. The model of the hub, the
/// periods of supervision, its findings and unknown fields are not checked.
pub(crate) fn fbIsStampCurrent(jsonStamp: &Value, jsonWorkflow: &Value, optionalsProjectContextHash: Option<&str>, sNow: &str) -> bool {
    let fbIsHash = |sField: &str| jsonStamp[sField].as_str().is_some_and(|sHash| sHash.is_empty() || (sHash.len() == 64 && sHash.bytes().all(|iByte| matches!(iByte, b'0'..=b'9' | b'a'..=b'f'))));
    let bVersions = jsonStamp["dictAgentCliVersions"].as_object().is_some_and(|dictVersions| dictVersions.iter().all(|(sAgent, jsonVersion)| SA_AGENTS.contains(&sAgent.as_str()) && jsonVersion.as_str().is_some_and(|sVersion| sVersion.chars().count() <= 200)));
    let bPast = jsonStamp["sCapturedAtUtc"].as_str().and_then(foptionaliReadMoment).zip(foptionaliReadMoment(sNow)).is_some_and(|(iMade, iPresent)| iMade <= iPresent);
    jsonStamp["listDeclaredModels"] == fjsonReadModels(jsonWorkflow)
        && jsonStamp["sTrustBaseStatement"] == S_TRUST_BASE
        && bVersions && bPast
        && matches!(jsonStamp.get("bNetworkIsolatedAtCapture"), None | Some(Value::Null | Value::Bool(_)))
        && fbIsHash("sWorkspacePromptSha256") && fbIsHash("sProjectContextSha256")
        && optionalsProjectContextHash.is_none_or(|sHash| jsonStamp["sProjectContextSha256"] == sHash)
}

#[cfg(test)]
mod tests {
    use super::*;

    const S_NOW: &str = "2026-12-28T00:00:00.5+00:00";

    fn fjsonMakeWorkflow() -> Value {
        json!({"dictAiProvenance":{"listDeclaredModels":[{"sVendor":"V", "sModelId":"M", "sUseStartDate":"2026", "sUseEndDate":"2026"}], "dictPersonalLayer":{"sStatus":"none"},
            "dictPromptRecord":{"bEnabled":true, "bFirstCaptureReviewed":true}, "dictSupervision":{"bEnabled":true}}})
    }

    fn fjsonMakeStamp(optionalsFlags: Option<&str>) -> Result<Value, String> {
        let sHash = "a".repeat(64);
        let recordFacts = StampFacts { sHubModel: "", jsonAgentVersions: json!({"claude":"1"}), sWorkspacePromptHash: "", sProjectContextHash: &sHash, jsonNetworkIsolated: Value::Null, sNow: S_NOW };
        fjsonBuildStamp(&fjsonMakeWorkflow(), &recordFacts, Some(r#"{"listCoverageIntervals":[1]}"#), optionalsFlags)
    }

    #[test]
    fn fnNameEachStateOnlyWithTheOnesBeforeIt() {
        let jsonFull = fjsonMakeWorkflow();
        assert_eq!(fsNameRecordState(&jsonFull), "supervised");
        for (sPlace, sExpected) in [("dictSupervision", "recorded"), ("dictPromptRecord", "declared"), ("dictPersonalLayer", "untracked"), ("listDeclaredModels", "untracked")] {
            let mut jsonLess = jsonFull.clone();
            jsonLess["dictAiProvenance"][sPlace] = Value::Null;
            assert_eq!(fsNameRecordState(&jsonLess), sExpected, "{sPlace}");
        }
        let mut jsonUnread = jsonFull;
        jsonUnread["dictAiProvenance"]["dictPromptRecord"]["bFirstCaptureReviewed"] = json!(false);
        assert_eq!(fsNameRecordState(&jsonUnread), "declared");
    }

    #[test]
    fn fnTakeMissingEvidenceForNoCleanResult() {
        let jsonClean = json!({"iFlagCount":0, "bFlagChainIntact":true, "bEventChainIntact":true, "bPersistedFlagCountMatches":true, "bHostAnchorConsistent":true});
        assert!(fbIsSupervisionClean(&fjsonMakeWorkflow(), &jsonClean));
        assert!(!fbIsSupervisionClean(&fjsonMakeWorkflow(), &Value::Null));
        assert!(fbIsSupervisionClean(&json!({}), &Value::Null));
        for sField in ["iFlagCount", "bFlagChainIntact", "bEventChainIntact", "bPersistedFlagCountMatches", "bHostAnchorConsistent"] {
            let mut jsonWorse = jsonClean.clone();
            jsonWorse[sField] = Value::Null;
            assert!(!fbIsSupervisionClean(&fjsonMakeWorkflow(), &jsonWorse), "{sField}");
        }
    }

    #[test]
    fn fnRefuseAStampWithoutTheFindings() {
        let jsonStamp = fjsonMakeStamp(Some("{\"sPath\":\"a\"}\n\n{\"sPath\":\"b\"}\n")).unwrap();
        assert_eq!((&jsonStamp["listUnattributedFlags"], &jsonStamp["listSupervisionIntervals"]), (&json!([{"sPath":"a"}, {"sPath":"b"}]), &json!([1])));
        assert_eq!(fjsonMakeStamp(None).unwrap()["listUnattributedFlags"], json!([]));
        for sDamaged in ["{\"sPath\":\"a\"}\n{\"sPa", "[]"] { assert!(fjsonMakeStamp(Some(sDamaged)).is_err(), "{sDamaged}"); }
        for sDamaged in ["{", "[]", r#"{"listCoverageIntervals":5}"#] { assert!(ftReadSupervision(Some(sDamaged), None).is_err(), "{sDamaged}"); }
    }

    #[test]
    fn fnNoticeAnEditedStamp() {
        let (jsonWorkflow, jsonStamp, sHash) = (fjsonMakeWorkflow(), fjsonMakeStamp(None).unwrap(), "a".repeat(64));
        assert!(fbIsStampCurrent(&jsonStamp, &jsonWorkflow, Some(&sHash), S_NOW));
        assert!(!fbIsStampCurrent(&jsonStamp, &jsonWorkflow, Some(""), S_NOW));
        assert!(!fbIsStampCurrent(&jsonStamp, &jsonWorkflow, None, "2026-12-27T23:59:59+00:00"));
        for (sField, jsonEdited) in [("listDeclaredModels", json!([])), ("sTrustBaseStatement", json!("trust me")), ("dictAgentCliVersions", json!({"other":"1"})), ("dictAgentCliVersions", json!({"pi":"x".repeat(201)})), ("dictAgentCliVersions", Value::Null),
            ("bNetworkIsolatedAtCapture", json!("yes")), ("sWorkspacePromptSha256", json!("free text")), ("sWorkspacePromptSha256", Value::Null), ("sProjectContextSha256", json!("A".repeat(64))), ("sCapturedAtUtc", json!("soon")), ("sCapturedAtUtc", json!("-------------------Z")), ("sCapturedAtUtc", json!("2026-02-31T00:00:00+00:00"))] {
            let mut jsonOther = jsonStamp.clone();
            jsonOther[sField] = jsonEdited;
            assert!(!fbIsStampCurrent(&jsonOther, &jsonWorkflow, None, S_NOW), "{sField}");
        }
    }
}
