//! Step selection for an already validated pipeline run.
#![forbid(unsafe_code)]

use std::collections::BTreeSet;
use vaibify_domain::operationJournal::DecodedJournalValue;
use vaibify_domain::stepLabels::{fbClassifyDecodedStep, flistCreateStepLabels};

/// Return zero-based indices, original labels and interactive flags in workflow order.
/// The start step is one-based. An explicit selection overrides only the enabled flag.
pub(crate) fn flistSelectRunSteps(
    listSteps: &[DecodedJournalValue], iStartStep: usize, optionalsetRunStepIndices: Option<&BTreeSet<usize>>,
) -> Result<Vec<(usize, String, bool)>, &'static str> {
    let listInteractive: Vec<_> = listSteps.iter().map(fbClassifyDecodedStep).collect();
    let saLabels = flistCreateStepLabels(&listInteractive);
    let mut listSelected = Vec::new();
    for (iIndex, sLabel) in saLabels.into_iter().enumerate() {
        let DecodedJournalValue::Object(dictStep) = &listSteps[iIndex] else { return Err("Expected a workflow step"); };
        if iIndex + 1 < iStartStep { continue; }
        let bIncluded = match optionalsetRunStepIndices {
            Some(setIndices) => setIndices.contains(&iIndex),
            None => dictStep.foptionaljsonFind("bRunEnabled").is_none_or(crate::journalJsonValue::fbHasPythonJsonTruth),
        };
        if bIncluded { listSelected.push((iIndex, sLabel, listInteractive[iIndex])); }
    }
    Ok(listSelected)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::journalJsonNumber::JournalIntegerDigitPolicy;
    use crate::journalJsonValue::fjsonDecodeJournalJsonValue;

    fn flistReadSteps(sText: &str) -> Vec<DecodedJournalValue> {
        let recordPolicy = JournalIntegerDigitPolicy::frecordCreate(0).unwrap();
        let mut jsonSteps = fjsonDecodeJournalJsonValue(sText.as_bytes(), recordPolicy).unwrap();
        let DecodedJournalValue::Array(listSteps) = &mut jsonSteps else { panic!("expected steps"); };
        std::mem::take(listSteps)
    }

    #[test]
    fn fnApplyAStartFloorAndAnExplicitSelectionWithoutRenumbering() {
        let listSteps = flistReadSteps(r#"[
            {"bInteractive": true}, {"bRunEnabled": false}, {"bInteractive": "YES", "bRunEnabled": false},
            {"bInteractive": " off "}, {"bInteractive": true}, {}
        ]"#);
        let setSelected = BTreeSet::from([0, 1, 2, 5, 99]);
        let listPlan = flistSelectRunSteps(&listSteps, 2, Some(&setSelected)).unwrap();
        assert_eq!(listPlan, vec![(1, "A01".into(), false), (2, "I02".into(), true), (5, "A03".into(), false)]);
        assert!(flistSelectRunSteps(&listSteps, 1, Some(&BTreeSet::new())).unwrap().is_empty());
        assert!(flistSelectRunSteps(&listSteps, 7, None).unwrap().is_empty());
        assert_eq!(flistSelectRunSteps(&listSteps, 1, None).unwrap(), vec![
            (0, "I01".into(), true), (3, "A02".into(), false), (4, "I03".into(), true), (5, "A03".into(), false),
        ]);
    }

    #[test]
    fn fnKeepEnabledTruthSeparateFromInteractiveStringClassification() {
        let listSteps = flistReadSteps(r#"[
            {"bRunEnabled": null}, {"bRunEnabled": []}, {"bRunEnabled": 0}, {"bRunEnabled": ""},
            {"bRunEnabled": "false", "bInteractive": "false"}, {"bRunEnabled": [0], "bInteractive": "yes"}
        ]"#);
        assert_eq!(flistSelectRunSteps(&listSteps, 1, None).unwrap(),
            vec![(4, "A05".into(), false), (5, "I01".into(), true)]);
        assert!(flistSelectRunSteps(&[], 1, None).unwrap().is_empty());
        assert!(flistSelectRunSteps(&flistReadSteps("[null]"), 1, None).is_err());
    }
}
