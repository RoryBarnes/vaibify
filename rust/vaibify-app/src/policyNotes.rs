//! vaibify's own notes beside the reasons of a comparison policy. A policy is frozen, so a
//! reason that promises too much is not edited. What vaibify knows now stands beside it.
#![forbid(unsafe_code)]

use serde_json::{json, Value};
use crate::rerunGrading::S_VECTOR_REMEDY;

const S_VECTOR_NOTE: &str = "Under comparison policy v1 a changed vector figure cannot pass, whatever comparisons exist: it reaches Level 3 only if its bytes match. Answering \"Repeatable across computers\" makes matching bytes more likely, not certain. A raster companion or a quantitative standard does not change the verdict on this file; publishing the figure as a raster puts it under vaibify's image check.";

/// Add a note to each outcome in the record whose reason has one.
pub(crate) fn fnAttachPolicyNotes(jsonRecord: &mut Value) {
    if jsonRecord.get("sComparisonPolicy").and_then(Value::as_str) != Some("comparison-v1") { return; }
    let Some(listOutcomes) = jsonRecord.get_mut("listFileOutcomes").and_then(Value::as_array_mut) else { return };
    for jsonOutcome in listOutcomes.iter_mut().filter(|jsonOutcome| jsonOutcome.get("sOutcomeReason").and_then(Value::as_str) == Some(S_VECTOR_REMEDY)) {
        jsonOutcome["sVaibifyNote"] = json!(S_VECTOR_NOTE);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnNoteOnlyTheReasonThatPromisesTooMuch() {
        let mut jsonRecord = json!({"sComparisonPolicy":"comparison-v1", "listFileOutcomes":[{"sOutcomeReason":S_VECTOR_REMEDY}, {"sOutcomeReason":"other"}, 3]});
        fnAttachPolicyNotes(&mut jsonRecord);
        assert_eq!(jsonRecord["listFileOutcomes"], json!([{"sOutcomeReason":S_VECTOR_REMEDY, "sVaibifyNote":S_VECTOR_NOTE}, {"sOutcomeReason":"other"}, 3]));
        for jsonOther in [json!({"sComparisonPolicy":"comparison-v2", "listFileOutcomes":[{"sOutcomeReason":S_VECTOR_REMEDY}]}), json!({"listFileOutcomes":[{"sOutcomeReason":S_VECTOR_REMEDY}]}), json!({"sComparisonPolicy":"comparison-v1", "listFileOutcomes":"x"}), json!([]), Value::Null] {
            let mut jsonSame = jsonOther.clone();
            fnAttachPolicyNotes(&mut jsonSame);
            assert_eq!(jsonSame, jsonOther);
        }
    }
}
