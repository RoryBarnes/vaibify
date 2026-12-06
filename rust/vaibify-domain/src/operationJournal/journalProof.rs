//! Bounded typed cancel property; decoding and projection have separate witnesses.
use super::*;

fn frecordBuildProofRecord(recordState: RecordState, bSibling: bool) -> JournalRecord {
    JournalRecord {
        identityOperation: OperationIdentity {
            sOperationId: PythonString::fsCreateFromUnicode(if bSibling { "b" } else { "a" }),
        },
        recordState,
        sKind: PythonString::fsCreateFromUnicode("helper"),
        sTarget: PythonString::fsCreateFromUnicode(if bSibling { "tb" } else { "ta" }),
        sPreparedIso: PythonString::fsCreateFromUnicode("p"),
        optionalsInFlightIso: Some(PythonString::fsCreateFromUnicode("f")),
        identityHolder: JournalHolderIdentity {
            optionaliHolderPid: Some(JournalInteger::fiCreateFromDecimal(
                if bSibling { "2" } else { "1" },
            ).unwrap()),
            optionaliHolderProcessGroup: None,
            optionaliOwnerGeneration: None,
            optionalsDockerExecId: Some(PythonString::fsCreateFromUnicode(
                if bSibling { "xb" } else { "xa" },
            )),
            optionalsDockerContainerId: None,
            optionalsReservationLabel: None,
            optionalsExpectedSha256: None,
            optionalsPriorSha256: None,
        },
        optionalsNote: None,
        listFieldNames: alloc::vec![
            PythonString::fsCreateFromUnicode("sState"),
            PythonString::fsCreateFromUnicode("sKind"),
            PythonString::fsCreateFromUnicode("sTarget"),
            PythonString::fsCreateFromUnicode("sPreparedIso"),
            PythonString::fsCreateFromUnicode("sInFlightIso"),
            PythonString::fsCreateFromUnicode("sDockerExecId"),
            PythonString::fsCreateFromUnicode("iHolderPid"),
        ],
    }
}

fn fjournalBuildProofJournal(
    recordState: RecordState, recordSiblingState: RecordState, bIncludeSibling: bool,
) -> JournalV1 {
    let mut listOperations = alloc::vec![frecordBuildProofRecord(recordState, false)];
    if bIncludeSibling {
        listOperations.push(frecordBuildProofRecord(recordSiblingState, true));
    }
    JournalV1 { listOperations }
}

fn fbProofStringEquals(sActual: &PythonString, sExpected: &str) -> bool {
    let listActual = sActual.flistBorrowCodepoints();
    let baExpected = sExpected.as_bytes();
    if listActual.len() != baExpected.len() {
        return false;
    }
    let mut iIndex = 0;
    while iIndex < baExpected.len() {
        if listActual[iIndex] != u32::from(baExpected[iIndex]) {
            return false;
        }
        iIndex += 1;
    }
    true
}

fn fnRequireWholeProofRecord(
    recordOperation: &JournalRecord, recordState: RecordState, bSibling: bool,
) {
    assert!(fbProofStringEquals(recordOperation.fidentityBorrowOperation().fsBorrowOperationId(),
        if bSibling { "b" } else { "a" }), "cancel-preserves-operation-identity");
    assert!(recordOperation.frecordReadState() == recordState, "cancel-preserves-record-state");
    assert!(fbProofStringEquals(recordOperation.fsBorrowKind(), "helper")
        && fbProofStringEquals(recordOperation.fsBorrowTarget(), if bSibling { "tb" } else { "ta" })
        && fbProofStringEquals(recordOperation.fsBorrowPreparedIso(), "p"),
        "cancel-preserves-required-metadata");
    assert!(recordOperation.foptionalsBorrowInFlightIso().is_some_and(|sValue| {
        fbProofStringEquals(sValue, "f")
    }) && recordOperation.foptionalsBorrowNote().is_none(), "cancel-preserves-optional-metadata");
    let identityHolder = recordOperation.fidentityBorrowHolder();
    assert!(identityHolder.foptionaliBorrowHolderPid().is_some_and(|iValue| {
        iValue.fsBorrowCanonicalDecimal() == if bSibling { "2" } else { "1" }
    }) && identityHolder.foptionalsBorrowDockerExecId().is_some_and(|sValue| {
        fbProofStringEquals(sValue, if bSibling { "xb" } else { "xa" })
    }), "cancel-preserves-holder-identity");
    assert!(identityHolder.foptionaliBorrowHolderProcessGroup().is_none()
        && identityHolder.foptionaliBorrowOwnerGeneration().is_none()
        && identityHolder.foptionalsBorrowDockerContainerId().is_none()
        && identityHolder.foptionalsBorrowReservationLabel().is_none()
        && identityHolder.foptionalsBorrowExpectedSha256().is_none()
        && identityHolder.foptionalsBorrowPriorSha256().is_none(),
        "cancel-preserves-absent-holder-fields");
    let listExpectedFields = [
        "sState", "sKind", "sTarget", "sPreparedIso", "sInFlightIso", "sDockerExecId", "iHolderPid",
    ];
    assert!(recordOperation.flistBorrowFieldNames().len() == 7, "cancel-preserves-whole-field-set");
    for (iIndex, sField) in listExpectedFields.iter().enumerate() {
        assert!(fbProofStringEquals(&recordOperation.flistBorrowFieldNames()[iIndex], sField),
            "cancel-preserves-field-order");
    }
}

fn fnRequireWholeProofJournal(
    journalActual: &JournalV1, recordSelectedState: RecordState,
    recordSiblingState: RecordState, bIncludeSibling: bool,
) {
    let listOperations = journalActual.flistBorrowOperations();
    assert!(listOperations.len() == if bIncludeSibling { 2 } else { 1 },
        "cancel-preserves-record-count");
    fnRequireWholeProofRecord(&listOperations[0], recordSelectedState, false);
    if bIncludeSibling {
        fnRequireWholeProofRecord(&listOperations[1], recordSiblingState, true);
    }
}

fn frecordChooseProofState(iState: u8) -> RecordState {
    match iState {
        0 => RecordState::Prepared,
        1 => RecordState::InFlight,
        2 => RecordState::CancelRequested,
        _ => RecordState::NeedsReconciliation,
    }
}

fn fiProveCancelCase<const I_STATE: u8, const I_SIBLING_STATE: u8, const B_INCLUDE_SIBLING: bool>() -> usize {
    let recordState = frecordChooseProofState(I_STATE);
    let recordSiblingState = frecordChooseProofState(I_SIBLING_STATE);
    let journalOriginal = fjournalBuildProofJournal(recordState, recordSiblingState, B_INCLUDE_SIBLING);
    fnRequireWholeProofJournal(&journalOriginal, recordState, recordSiblingState, B_INCLUDE_SIBLING);
    let sOperationId = PythonString::fsCreateFromUnicode("a");
    let resultDecision = journalOriginal.frecordApplyPureTransition(
        &sOperationId, PureJournalTransition::RequestCancel,
    );
    let iObservedRecords;
    if I_STATE == 1 {
        let Ok(recordNext) = &resultDecision else {
            panic!("cancel-in-flight-produces-write");
        };
        assert!(recordNext.recordCommitIntent == JournalCommitIntent::Write, "cancel-preserves-write-intent");
        fnRequireWholeProofJournal(
            &recordNext.journalNext, RecordState::CancelRequested, recordSiblingState, B_INCLUDE_SIBLING,
        );
        iObservedRecords = recordNext.journalNext.flistBorrowOperations().len();
    } else {
        assert!(matches!(&resultDecision, Err(JournalMutationRefusal::NotInFlight)),
            "cancel-requires-in-flight");
        iObservedRecords = journalOriginal.flistBorrowOperations().len();
    }
    fnRequireWholeProofJournal(&journalOriginal, recordState, recordSiblingState, B_INCLUDE_SIBLING);
    iObservedRecords
}

#[kani::proof]
#[kani::unwind(16)]
fn fnCancelPreservesBoundedJournal() {
    let iCase: u8 = kani::any();
    kani::assume(iCase < 20);
    match iCase {
        0 => {
            kani::cover!(true, "cancel-case-00-entered");
            assert!(fiProveCancelCase::<0, 0, false>() == 1, "cancel-case-00-preserved");
        },
        1 => {
            kani::cover!(true, "cancel-case-01-entered");
            assert!(fiProveCancelCase::<1, 0, false>() == 1, "cancel-case-01-preserved");
        },
        2 => {
            kani::cover!(true, "cancel-case-02-entered");
            assert!(fiProveCancelCase::<2, 0, false>() == 1, "cancel-case-02-preserved");
        },
        3 => {
            kani::cover!(true, "cancel-case-03-entered");
            assert!(fiProveCancelCase::<3, 0, false>() == 1, "cancel-case-03-preserved");
        },
        4 => {
            kani::cover!(true, "cancel-case-04-entered");
            assert!(fiProveCancelCase::<0, 0, true>() == 2, "cancel-case-04-preserved");
        },
        5 => {
            kani::cover!(true, "cancel-case-05-entered");
            assert!(fiProveCancelCase::<0, 1, true>() == 2, "cancel-case-05-preserved");
        },
        6 => {
            kani::cover!(true, "cancel-case-06-entered");
            assert!(fiProveCancelCase::<0, 2, true>() == 2, "cancel-case-06-preserved");
        },
        7 => {
            kani::cover!(true, "cancel-case-07-entered");
            assert!(fiProveCancelCase::<0, 3, true>() == 2, "cancel-case-07-preserved");
        },
        8 => {
            kani::cover!(true, "cancel-case-08-entered");
            assert!(fiProveCancelCase::<1, 0, true>() == 2, "cancel-case-08-preserved");
        },
        9 => {
            kani::cover!(true, "cancel-case-09-entered");
            assert!(fiProveCancelCase::<1, 1, true>() == 2, "cancel-case-09-preserved");
        },
        10 => {
            kani::cover!(true, "cancel-case-10-entered");
            assert!(fiProveCancelCase::<1, 2, true>() == 2, "cancel-case-10-preserved");
        },
        11 => {
            kani::cover!(true, "cancel-case-11-entered");
            assert!(fiProveCancelCase::<1, 3, true>() == 2, "cancel-case-11-preserved");
        },
        12 => {
            kani::cover!(true, "cancel-case-12-entered");
            assert!(fiProveCancelCase::<2, 0, true>() == 2, "cancel-case-12-preserved");
        },
        13 => {
            kani::cover!(true, "cancel-case-13-entered");
            assert!(fiProveCancelCase::<2, 1, true>() == 2, "cancel-case-13-preserved");
        },
        14 => {
            kani::cover!(true, "cancel-case-14-entered");
            assert!(fiProveCancelCase::<2, 2, true>() == 2, "cancel-case-14-preserved");
        },
        15 => {
            kani::cover!(true, "cancel-case-15-entered");
            assert!(fiProveCancelCase::<2, 3, true>() == 2, "cancel-case-15-preserved");
        },
        16 => {
            kani::cover!(true, "cancel-case-16-entered");
            assert!(fiProveCancelCase::<3, 0, true>() == 2, "cancel-case-16-preserved");
        },
        17 => {
            kani::cover!(true, "cancel-case-17-entered");
            assert!(fiProveCancelCase::<3, 1, true>() == 2, "cancel-case-17-preserved");
        },
        18 => {
            kani::cover!(true, "cancel-case-18-entered");
            assert!(fiProveCancelCase::<3, 2, true>() == 2, "cancel-case-18-preserved");
        },
        19 => {
            kani::cover!(true, "cancel-case-19-entered");
            assert!(fiProveCancelCase::<3, 3, true>() == 2, "cancel-case-19-preserved");
        },
        _ => unreachable!(),
    }
}
