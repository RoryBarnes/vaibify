//! Which open Level 3 requirement comes first. Most can be met in any order. A few cannot:
//! doing the later one first is work that must be done again.
#![forbid(unsafe_code)]

use std::collections::{BTreeMap, BTreeSet};
use serde_json::{json, Value};

/// The dashboard's rows whose order can matter.
pub(crate) const SA_ORDERED_ROWS: [&str; 8] = ["determinism-repeatability", "reproduceScript", "dependencyLock", "environmentArchive", "manifest", "rebuildAttestation", "envelopeMirror", "envelopeArchive"];

/// The row to settle first, the row that would have to be done again, and why, as the
/// researcher reads it.
const LIST_ORDER: [(&str, &str, &str); 16] = [
    ("reproduceScript", "manifest", "Generating reproduce.sh re-pins MANIFEST.sha256 in the same action, so doing the script first settles both. Regenerating the manifest now only means doing it twice."),
    ("dependencyLock", "rebuildAttestation", "The container you are working in does not satisfy requirements.lock, and it is the image your envelope pins, so the rerun will refuse before it starts. Regenerate the envelope first — it rewrites the lock from what the image actually has. Rebuilding the image instead also settles it, at the cost of downgrading the image to match the older lock."),
    ("dependencyLock", "envelopeMirror", "Regenerating the envelope rewrites requirements.lock and the manifest, so a push now publishes files you are about to change."),
    ("dependencyLock", "envelopeArchive", "Regenerating the envelope rewrites requirements.lock and the manifest, and Zenodo versions are immutable — publishing now would cost a second version to correct."),
    ("environmentArchive", "rebuildAttestation", "Depositing the environment image re-pins MANIFEST.sha256 in the same action, so an attestation made first is stale before you read it."),
    ("environmentArchive", "envelopeMirror", "Depositing the environment image rewrites environment.json and re-pins the manifest, so a push now publishes files you are about to change."),
    ("environmentArchive", "envelopeArchive", "Depositing the environment image rewrites environment.json and re-pins the manifest, and Zenodo versions are immutable — publishing now would cost a second version to correct."),
    ("manifest", "rebuildAttestation", "The attestation records the manifest digest it was made against, so regenerating the manifest stales it."),
    ("manifest", "envelopeMirror", "The mirror is compared against the envelope on disk, so a push now publishes files you are about to regenerate."),
    ("manifest", "envelopeArchive", "The archive is compared against the envelope on disk, and Zenodo versions are immutable -- publishing now would cost a second version to correct."),
    ("rebuildAttestation", "envelopeArchive", "Level 3 asks whether the attestation IN the archive covers the manifest in the archive, and Zenodo versions are immutable -- publishing before you attest costs a whole new version."),
    ("determinism-repeatability", "dependencyLock", "The lock's remedy is regenerating the envelope, which also records the settings your determinism answer chooses. Answer first: choosing “Repeatable across computers” afterwards means regenerating it again."),
    ("determinism-repeatability", "manifest", "The envelope records the settings your determinism answer chooses. Answer first: choosing “Repeatable across computers” afterwards means regenerating the envelope and settling the manifest again."),
    ("determinism-repeatability", "rebuildAttestation", "A verification runs under the settings your determinism answer chooses. Answer first: choosing “Repeatable across computers” afterwards retires the verification, and the steps should be run again under it."),
    ("determinism-repeatability", "envelopeMirror", "The envelope records the settings your determinism answer chooses, so choosing “Repeatable across computers” after a push means pushing a regenerated envelope again."),
    ("determinism-repeatability", "envelopeArchive", "The envelope records the settings your determinism answer chooses, and Zenodo versions are immutable -- choosing “Repeatable across computers” after publishing costs a second version."),
];

/// Name the one requirement to settle first, and every row that should wait, with the
/// reason. `dictMet` says for each ordered row whether it is met, as the dashboard shows it.
/// While Level 2 has open work nothing is named, because that work comes first. Without a
/// single first row the order does not matter, and naming one would say that it does.
pub(crate) fn fjsonDescribeOrder(bLevelTwoIsOpen: bool, dictMet: &BTreeMap<&str, bool>) -> Result<Value, String> {
    if bLevelTwoIsOpen { return Ok(json!({"dictNextStep":null, "dictBlockedRows":{}})); }
    if let Some(sRow) = SA_ORDERED_ROWS.iter().find(|sRow| !dictMet.contains_key(*sRow)) { return Err(format!("Whether '{sRow}' is met was not determined")); }
    let listOpen: Vec<&(&str, &str, &str)> = LIST_ORDER.iter().filter(|tOrder| !dictMet[tOrder.0] && !dictMet[tOrder.1]).collect();
    let mut jsonWaiting = json!({});
    for tOrder in listOpen.iter().rev() { jsonWaiting[tOrder.1] = json!(tOrder.2); }
    let setFirst: BTreeSet<&str> = listOpen.iter().map(|tOrder| tOrder.0).filter(|sRow| jsonWaiting[*sRow].is_null()).collect();
    let mut jsonNext = Value::Null;
    if let (1, Some(sFirst)) = (setFirst.len(), setFirst.first()) {
        let listAfter: Vec<_> = listOpen.iter().filter(|tOrder| tOrder.0 == *sFirst).collect();
        let setWaiting: BTreeSet<&str> = listAfter.iter().map(|tOrder| tOrder.1).collect();
        jsonNext = json!({"sRowKey":sFirst, "sReason":listAfter[0].2, "listBlockedRowKeys":setWaiting});
    }
    Ok(json!({"dictNextStep":jsonNext, "dictBlockedRows":jsonWaiting}))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fjsonDescribe(bLevelTwoIsOpen: bool, saOpen: &[&str]) -> Value {
        fjsonDescribeOrder(bLevelTwoIsOpen, &SA_ORDERED_ROWS.iter().map(|sRow| (*sRow, !saOpen.contains(sRow))).collect()).unwrap()
    }

    #[test]
    fn fnNameOneFirstRowOrNone() {
        let jsonOrder = fjsonDescribe(false, &["manifest", "rebuildAttestation", "envelopeArchive"]);
        assert_eq!((&jsonOrder["dictNextStep"]["sRowKey"], &jsonOrder["dictNextStep"]["listBlockedRowKeys"]), (&json!("manifest"), &json!(["envelopeArchive", "rebuildAttestation"])));
        assert!(jsonOrder["dictNextStep"]["sReason"].as_str().unwrap().starts_with("The attestation records"));
        for saOpen in [&["manifest"][..], &["envelopeMirror", "envelopeArchive"], &[]] { assert_eq!(fjsonDescribe(false, saOpen), json!({"dictNextStep":null, "dictBlockedRows":{}}), "{saOpen:?}"); }
        let jsonTwoFirst = fjsonDescribe(false, &["dependencyLock", "manifest", "envelopeMirror"]);
        assert!(jsonTwoFirst["dictNextStep"].is_null());
        assert_eq!(jsonTwoFirst["dictBlockedRows"], json!({"envelopeMirror":LIST_ORDER[2].2}));
    }

    #[test]
    fn fnFinishLevelTwoFirst() {
        assert_eq!(fjsonDescribe(true, &SA_ORDERED_ROWS), json!({"dictNextStep":null, "dictBlockedRows":{}}));
        assert!(fjsonDescribeOrder(false, &BTreeMap::from([("manifest", false)])).is_err());
    }
}
