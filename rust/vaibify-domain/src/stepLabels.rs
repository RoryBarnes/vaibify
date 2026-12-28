//! Pure per-kind step numbering over an explicitly classified sequence.
#![forbid(unsafe_code)]

use alloc::{format, string::String, vec::Vec};
use crate::pythonWhitespace::fbIsPythonWhitespace;

pub fn flistCreateStepLabels(listInteractive: &[bool]) -> Vec<String> {
    let mut saLabels: Vec<String> = Vec::with_capacity(listInteractive.len());
    let mut iAutomated: usize = 0;
    let mut iInteractive: usize = 0;
    for &bInteractive in listInteractive {
        let sPrefix = if bInteractive { "I" } else { "A" };
        let iOrdinal = if bInteractive {
            iInteractive += 1;
            iInteractive
        } else {
            iAutomated += 1;
            iAutomated
        };
        saLabels.push(format!("{sPrefix}{iOrdinal:02}"));
    }
    saLabels
}

pub fn foptionaliFindStepIndex(
    listInteractive: &[bool], bWantInteractive: bool, iOrdinal: usize,
) -> Option<usize> {
    let mut iCount: usize = 0;
    for (iIndex, &bInteractive) in listInteractive.iter().enumerate() {
        if bInteractive == bWantInteractive {
            iCount += 1;
            if iCount == iOrdinal { return Some(iIndex); }
        }
    }
    None
}

#[cfg(test)]
mod tests {
    use super::{flistCreateStepLabels, foptionaliFindStepIndex};
    use alloc::{string::String, vec};

    #[test]
    fn fnCountEachKindIndependently() {
        let listInteractive = [false, true, false, true, false];
        assert_eq!(flistCreateStepLabels(&listInteractive), vec![
            String::from("A01"), String::from("I01"), String::from("A02"),
            String::from("I02"), String::from("A03"),
        ]);
    }

    #[test]
    fn fnResolveAnOrdinalAfterTwoInteractiveSteps() {
        let mut listInteractive = vec![true, true];
        listInteractive.extend([false; 10]);
        assert_eq!(foptionaliFindStepIndex(&listInteractive, false, 9), Some(10));
        assert_eq!(foptionaliFindStepIndex(&listInteractive, true, 2), Some(1));
        assert_eq!(foptionaliFindStepIndex(&listInteractive, true, 3), None);
        assert_eq!(foptionaliFindStepIndex(&listInteractive, false, 0), None);
    }

    #[test]
    fn fnKeepMoreThanTwoOrdinalDigits() {
        let saLabels = flistCreateStepLabels(&[false; 101]);
        assert_eq!(&saLabels[98..], &[String::from("A99"),
            String::from("A100"), String::from("A101")]);
    }

    #[test]
    fn fnHandleAnEmptyOrMissingKind() {
        assert!(flistCreateStepLabels(&[]).is_empty());
        assert_eq!(foptionaliFindStepIndex(&[], false, 1), None);
        assert_eq!(foptionaliFindStepIndex(&[true, true], false, 1), None);
    }
}


fn fbClassifyInteractiveString(sFlag: &crate::operationJournal::PythonString) -> bool {
    let listCodepoints = sFlag.flistBorrowCodepoints();
    let mut iStart = 0;
    let mut iEnd = listCodepoints.len();
    while iStart < iEnd && fbIsPythonWhitespace(listCodepoints[iStart]) {
        iStart += 1;
    }
    while iEnd > iStart && fbIsPythonWhitespace(listCodepoints[iEnd - 1]) {
        iEnd -= 1;
    }
    !["", "false", "0", "no", "off", "none", "null"].into_iter().any(|sToken| {
        listCodepoints[iStart..iEnd].iter().copied().map(|iCodepoint| {
            if (0x41..=0x5a).contains(&iCodepoint) { iCodepoint + 0x20 } else { iCodepoint }
        }).eq(sToken.bytes().map(u32::from))
    })
}

pub fn fbClassifyDecodedStep(jsonStep: &crate::operationJournal::DecodedJournalValue) -> bool {
    use crate::operationJournal::DecodedJournalValue;
    let DecodedJournalValue::Object(dictStep) = jsonStep else { return false; };
    match dictStep.foptionaljsonFind("bInteractive") {
        None | Some(DecodedJournalValue::Null) => false,
        Some(DecodedJournalValue::Boolean(bFlag)) => *bFlag,
        Some(DecodedJournalValue::Integer(iFlag)) => iFlag.fsBorrowCanonicalDecimal() != "0",
        Some(DecodedJournalValue::Float(dFlag)) => *dFlag != 0.0,
        Some(DecodedJournalValue::String(sFlag)) => fbClassifyInteractiveString(sFlag),
        Some(DecodedJournalValue::Array(listFlag)) => !listFlag.is_empty(),
        Some(DecodedJournalValue::Object(dictFlag)) => !dictFlag.flistBorrowEntries().is_empty(),
    }
}
