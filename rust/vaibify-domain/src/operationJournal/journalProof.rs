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
        listFieldNames: [
            "sState", "sKind", "sTarget", "sPreparedIso", "sInFlightIso", "sDockerExecId", "iHolderPid",
        ].iter().map(|sField| PythonString::fsCreateFromUnicode(sField)).collect(),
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
    sActual.flistBorrowCodepoints().iter().copied().eq(sExpected.bytes().map(u32::from))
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

#[kani::proof]
#[kani::unwind(32)]
fn fnCancelPreservesBoundedJournal() {
    let iState: u8 = kani::any();
    kani::assume(iState < 4);
    let iSiblingState: u8 = kani::any();
    kani::assume(iSiblingState < 4);
    let bIncludeSibling: bool = kani::any();
    let recordState = frecordChooseProofState(iState);
    let recordSiblingState = frecordChooseProofState(iSiblingState);
    let journalOriginal = fjournalBuildProofJournal(recordState, recordSiblingState, bIncludeSibling);
    fnRequireWholeProofJournal(&journalOriginal, recordState, recordSiblingState, bIncludeSibling);
    let sOperationId = PythonString::fsCreateFromUnicode("a");
    let resultDecision = journalOriginal.frecordApplyPureTransition(
        &sOperationId, PureJournalTransition::RequestCancel,
    );
    if iState == 1 {
        let Ok(recordNext) = &resultDecision else {
            panic!("cancel-in-flight-produces-write");
        };
        assert!(recordNext.recordCommitIntent == JournalCommitIntent::Write, "cancel-preserves-write-intent");
        fnRequireWholeProofJournal(
            &recordNext.journalNext, RecordState::CancelRequested, recordSiblingState, bIncludeSibling,
        );
    } else {
        assert!(matches!(&resultDecision, Err(JournalMutationRefusal::NotInFlight)),
            "cancel-requires-in-flight");
    }
    fnRequireWholeProofJournal(&journalOriginal, recordState, recordSiblingState, bIncludeSibling);
}
