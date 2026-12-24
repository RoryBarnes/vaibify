//! Step selection and dependency lookup for an already validated pipeline run.
#![forbid(unsafe_code)]

use std::collections::BTreeSet;
use crate::pythonCharacters::{fbIsPythonWordCharacter, foptionaliReadDecimalDigit};
use vaibify_domain::operationJournal::{DecodedJournalObject, DecodedJournalValue, PythonString};
use vaibify_domain::pythonWhitespace::fbIsPythonWhitespace;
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

// Each fragment ends at a closing brace. A symbolic id can contain
// opening braces, so keep the leftmost eligible symbolic match.
fn foptionaliaReadDependencyKey(iaFragment: &[u32]) -> Option<&[u32]> {
    let iDot = iaFragment.iter().rposition(|&iPoint| iPoint == u32::from(b'.'))?;
    let iaStem = &iaFragment[iDot + 1..];
    if iaStem.is_empty() || !iaStem.iter().copied().all(fbIsPythonWordCharacter) { return None; }
    let iaHead = &iaFragment[..iDot];
    let iaTail = iaHead.rsplit(|&iPoint| iPoint == u32::from(b'.') || fbIsPythonWhitespace(iPoint)).next()?;
    let iaSymbolic = (*b"{step:").map(u32::from);
    let iaPositional = (*b"{Step").map(u32::from);
    let iOpening = if let Some(iStart) = iaTail.windows(iaSymbolic.len()).position(|iaPart| iaPart == iaSymbolic) {
        if iStart + iaSymbolic.len() == iaTail.len() { return None; }
        iStart
    } else {
        let iStart = iaTail.windows(iaPositional.len()).rposition(|iaPart| iaPart == iaPositional)?;
        let iaNumber = &iaTail[iStart + iaPositional.len()..];
        if iaNumber.is_empty() || !iaNumber.iter().all(|&iDigit| foptionaliReadDecimalDigit(iDigit).is_some()) {
            return None;
        }
        iStart
    };
    Some(&iaFragment[iaHead.len() - iaTail.len() + iOpening + 1..])
}

/// Look up existing string variables in the runner's check order.
/// Two different keys can refer to the same path. No file is opened here.
pub(crate) fn fsaCollectStepDependencies(
    dictStep: &DecodedJournalObject, dictVariables: &DecodedJournalObject,
) -> Result<Vec<PythonString>, &'static str> {
    let mut setChecked = BTreeSet::new();
    let mut saDependencies = Vec::new();
    for sField in ["saDataCommands", "saPlotCommands", "saSetupCommands", "saCommands"] {
        let Some(jsonCommands) = dictStep.foptionaljsonFind(sField) else { continue; };
        let DecodedJournalValue::Array(listCommands) = jsonCommands else { return Err("Expected a command list"); };
        for jsonCommand in listCommands {
            let DecodedJournalValue::String(sText) = jsonCommand else { return Err("Expected a command string"); };
            let mut iterFragments = sText.flistBorrowCodepoints().split(|&iPoint| iPoint == u32::from(b'}'));
            let _ = iterFragments.next_back(); // The final fragment has no closing brace.
            for iaKey in iterFragments.filter_map(foptionaliaReadDependencyKey) {
                if !setChecked.insert(iaKey) { continue; }
                let sKey = PythonString::fsCreateFromCodepoints(iaKey.to_vec()).expect("decoded key");
                let Some(jsonPath) = dictVariables.foptionaljsonFindPythonString(&sKey) else { continue; };
                let DecodedJournalValue::String(sPath) = jsonPath else { return Err("Expected a dependency string"); };
                if sPath.fiReadLength() > 0 { saDependencies.push(sPath.clone()); }
            }
        }
    }
    Ok(saDependencies)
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

    fn fnCheckStepDependencies(sFixture: &str) {
        let listInputs = flistReadSteps(sFixture);
        let [DecodedJournalValue::Object(dictStep), DecodedJournalValue::Object(dictVariables),
            DecodedJournalValue::Array(listExpected)] = listInputs.as_slice() else { panic!("expected step, variables and values") };
        let saDependencies = fsaCollectStepDependencies(dictStep, dictVariables).unwrap();
        assert_eq!(saDependencies.len(), listExpected.len());
        for (sActual, jsonExpected) in saDependencies.iter().zip(listExpected) {
            let DecodedJournalValue::String(sExpected) = jsonExpected else { panic!("expected string") };
            assert_eq!(sActual, sExpected);
        }
    }

    #[test]
    fn fnKeepTheFirstUseOfEachDependencyKeyInRunnerOrder() {
        fnCheckStepDependencies(r#"[{
            "saCommands":["{Step3.last} {step:a.x}"],
            "saSetupCommands":["{Step1.setup}"],
            "saTestCommands":["{Step4.omit}"],
            "saDependencies":["{Step4.omit}"],
            "saPlotCommands":["{step:a.x} {Step9.noValue} {Step01.x} {Step2.y}"],
            "saDataCommands":["{step:z.first}{step:a.x} {Step0.blank}", "{Step5.more} {step:z.first}"]
        }, {
            "Step3.last":"last", "Step1.setup":"setup", "step:z.first":"first", "step:a.x":"one path",
            "Step01.x":"one path", "Step0.blank":"", "Step5.more":"more", "Step2.y":"plot", "Step4.omit":"omit"
        }, ["first", "one path", "more", "one path", "plot", "setup", "last"]]"#);
        fnCheckStepDependencies("[{}, {}, []]");
    }

    #[test]
    fn fnMatchOnlyCompleteDependencyTokensWithPythonCharacterClasses() {
        fnCheckStepDependencies(r#"[{
            "saCommands":["{Step０٢.β_²} {step:α-b.数} {step:x{Step2.w} {Step3.{Step2.w}",
                "{Step4.part.aux} {step:a b.c} {step:a\u001cb.c} {step:.x} {Step.x} {Step².y} {Step1.a-b}",
                "{step:z.} {Step9.z", "{Step9.z} {step:α-b.数} {Step8.end", "{Step7.open"]
        }, {
            "Step０٢.β_²":"decimal", "step:α-b.数":"symbolic", "step:x{Step2.w":"outer", "Step2.w":"inner",
            "Step4.part.aux":"dot", "step:a b.c":"space", "step:a\u001cb.c":"control", "step:.x":"empty id",
            "Step.x":"empty number", "Step².y":"superscript", "Step1.a-b":"hyphen", "step:z.":"empty stem",
            "Step9.z":"closed", "Step8.end":"trailing", "Step7.open":"unclosed"
        }, ["decimal", "symbolic", "outer", "inner", "closed"]]"#);
    }

    #[test]
    fn fnPreservePythonCodepointsAcrossDependencyLookup() {
        fnCheckStepDependencies(r#"[{
            "saCommands":["\ud800 {Step1.out} {step:\udcff.x} {step:\ufffd.x} {Step3.\ud800}"]
        }, {
            "Step1.out":"one", "step:\udcff.x":"\udc80", "step:\ufffd.x":"other", "Step3.\ud800":"invalid stem"
        }, ["one", "\udc80", "other"]]"#);
    }

    #[test]
    fn fnRejectMalformedDependencyInputsInsteadOfReportingNoDependencies() {
        let listSteps = flistReadSteps(r#"[
            {"Step1.w":42}, {"saPlotCommands":"text"}, {"saDataCommands":[1]}, {"saSetupCommands":["{Step1.w}"]}
        ]"#);
        let DecodedJournalValue::Object(dictVariables) = &listSteps[0] else { panic!() };
        for jsonStep in &listSteps[1..] {
            let DecodedJournalValue::Object(dictStep) = jsonStep else { panic!() };
            assert!(fsaCollectStepDependencies(dictStep, dictVariables).is_err());
        }
    }
}
