//! Bounded typed cancel property; decoding and projection have separate witnesses.
use super::*;

fn frecordBuildProofRecord(recordState: RecordState, bSibling: bool) -> JournalRecord {
    JournalRecord {
        identityOperation: OperationIdentity {
            sOperationId: if bSibling { PythonString { listCodepoints: alloc::vec![98] } } else { PythonString { listCodepoints: alloc::vec![97] } },
        },
        recordState,
        sKind: PythonString { listCodepoints: alloc::vec![104, 101, 108, 112, 101, 114] },
        sTarget: if bSibling { PythonString { listCodepoints: alloc::vec![116, 98] } } else { PythonString { listCodepoints: alloc::vec![116, 97] } },
        sPreparedIso: PythonString { listCodepoints: alloc::vec![112] },
        optionalsInFlightIso: Some(PythonString { listCodepoints: alloc::vec![102] }),
        identityHolder: JournalHolderIdentity {
            optionaliHolderPid: Some(JournalInteger {
                sCanonicalDecimal: String::from(if bSibling { "2" } else { "1" }),
            }),
            optionaliHolderProcessGroup: None,
            optionaliOwnerGeneration: None,
            optionalsDockerExecId: Some(if bSibling { PythonString { listCodepoints: alloc::vec![120, 98] } } else { PythonString { listCodepoints: alloc::vec![120, 97] } }),
            optionalsDockerContainerId: None,
            optionalsReservationLabel: None,
            optionalsExpectedSha256: None,
            optionalsPriorSha256: None,
        },
        optionalsNote: None,
        listFieldNames: alloc::vec![
            PythonString { listCodepoints: alloc::vec![115, 83, 116, 97, 116, 101] },
            PythonString { listCodepoints: alloc::vec![115, 75, 105, 110, 100] },
            PythonString { listCodepoints: alloc::vec![115, 84, 97, 114, 103, 101, 116] },
            PythonString { listCodepoints: alloc::vec![115, 80, 114, 101, 112, 97, 114, 101, 100, 73, 115, 111] },
            PythonString { listCodepoints: alloc::vec![115, 73, 110, 70, 108, 105, 103, 104, 116, 73, 115, 111] },
            PythonString { listCodepoints: alloc::vec![115, 68, 111, 99, 107, 101, 114, 69, 120, 101, 99, 73, 100] },
            PythonString { listCodepoints: alloc::vec![105, 72, 111, 108, 100, 101, 114, 80, 105, 100] },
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

fn fbProofStringEquals(
    sActual: &PythonString, sExpected: &str, optionaliCodepointIndex: Option<usize>,
) -> bool {
    let listActual = sActual.flistBorrowCodepoints();
    let baExpected = sExpected.as_bytes();
    if listActual.len() != baExpected.len() {
        return false;
    }
    if let Some(iCodepointIndex) = optionaliCodepointIndex {
        assert!(baExpected.len() <= 256, "cancel-comparison-domain-complete");
        return iCodepointIndex >= listActual.len()
            || listActual[iCodepointIndex] == u32::from(baExpected[iCodepointIndex]);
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
    optionaliCodepointIndex: Option<usize>,
) {
    assert!(fbProofStringEquals(recordOperation.fidentityBorrowOperation().fsBorrowOperationId(),
        if bSibling { "b" } else { "a" }, optionaliCodepointIndex), "cancel-preserves-operation-identity");
    assert!(recordOperation.frecordReadState() == recordState, "cancel-preserves-record-state");
    assert!(fbProofStringEquals(recordOperation.fsBorrowKind(), "helper", optionaliCodepointIndex)
        && fbProofStringEquals(recordOperation.fsBorrowTarget(), if bSibling { "tb" } else { "ta" }, optionaliCodepointIndex)
        && fbProofStringEquals(recordOperation.fsBorrowPreparedIso(), "p", optionaliCodepointIndex),
        "cancel-preserves-required-metadata");
    assert!(recordOperation.foptionalsBorrowInFlightIso().is_some_and(|sValue| {
        fbProofStringEquals(sValue, "f", optionaliCodepointIndex)
    }) && recordOperation.foptionalsBorrowNote().is_none(), "cancel-preserves-optional-metadata");
    let identityHolder = recordOperation.fidentityBorrowHolder();
    assert!(identityHolder.foptionaliBorrowHolderPid().is_some_and(|iValue| {
        iValue.fsBorrowCanonicalDecimal() == if bSibling { "2" } else { "1" }
    }) && identityHolder.foptionalsBorrowDockerExecId().is_some_and(|sValue| {
        fbProofStringEquals(sValue, if bSibling { "xb" } else { "xa" }, optionaliCodepointIndex)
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
        assert!(fbProofStringEquals(&recordOperation.flistBorrowFieldNames()[iIndex], sField, optionaliCodepointIndex),
            "cancel-preserves-field-order");
    }
}

fn fnRequireWholeProofJournal(
    journalActual: &JournalV1, recordSelectedState: RecordState,
    recordSiblingState: RecordState, bIncludeSibling: bool,
    optionaliCodepointIndex: Option<usize>,
) {
    let listOperations = journalActual.flistBorrowOperations();
    assert!(listOperations.len() == if bIncludeSibling { 2 } else { 1 },
        "cancel-preserves-record-count");
    fnRequireWholeProofRecord(&listOperations[0], recordSelectedState, false, optionaliCodepointIndex);
    if bIncludeSibling {
        fnRequireWholeProofRecord(&listOperations[1], recordSiblingState, true, optionaliCodepointIndex);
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

fn fiProveCancelCase(
    recordState: RecordState, recordSiblingState: RecordState, bIncludeSibling: bool,
    optionaliCodepointIndex: Option<usize>,
) -> usize {
    let journalOriginal = fjournalBuildProofJournal(recordState, recordSiblingState, bIncludeSibling);
    fnRequireWholeProofJournal(&journalOriginal, recordState, recordSiblingState, bIncludeSibling, optionaliCodepointIndex);
    if optionaliCodepointIndex == Some(12) {
        assert!(!fbProofStringEquals(
            &journalOriginal.flistBorrowOperations()[0].flistBorrowFieldNames()[5],
            "sDockerExecIX", optionaliCodepointIndex,
        ), "cancel-comparison-rejects-wrong-final-codepoint");
    }
    let sOperationId = PythonString { listCodepoints: alloc::vec![97] };
    let resultDecision = journalOriginal.frecordApplyPureTransition(
        &sOperationId, PureJournalTransition::RequestCancel,
    );
    let iObservedRecords;
    if recordState == RecordState::InFlight {
        let Ok(recordNext) = &resultDecision else {
            panic!("cancel-in-flight-produces-write");
        };
        assert!(recordNext.recordCommitIntent == JournalCommitIntent::Write, "cancel-preserves-write-intent");
        fnRequireWholeProofJournal(
            &recordNext.journalNext, RecordState::CancelRequested, recordSiblingState, bIncludeSibling, optionaliCodepointIndex,
        );
        iObservedRecords = recordNext.journalNext.flistBorrowOperations().len();
    } else {
        assert!(matches!(&resultDecision, Err(JournalMutationRefusal::NotInFlight)),
            "cancel-requires-in-flight");
        iObservedRecords = journalOriginal.flistBorrowOperations().len();
    }
    fnRequireWholeProofJournal(&journalOriginal, recordState, recordSiblingState, bIncludeSibling, optionaliCodepointIndex);
    iObservedRecords
}

#[kani::proof]
#[kani::unwind(16)]
fn fnCancelAllFiniteCases() {
    let iCase: u8 = kani::any();
    let iCodepointIndex: u8 = kani::any();
    kani::assume(iCase < 20);
    kani::cover!(iCodepointIndex == 12, "cancel-comparison-index-12-entered");
    let bIncludeSibling = iCase >= 4;
    let iSelectedState = if bIncludeSibling { (iCase - 4) / 4 } else { iCase };
    let iSiblingState = if bIncludeSibling { (iCase - 4) % 4 } else { 0 };
    let recordState = frecordChooseProofState(iSelectedState);
    let recordSiblingState = frecordChooseProofState(iSiblingState);
    kani::cover!(iCase == 0 && recordState == RecordState::Prepared
        && recordSiblingState == RecordState::Prepared && !bIncludeSibling,
        "cancel-case-00-entered:selected=0;sibling=none;records=1");
    kani::cover!(iCase == 1 && recordState == RecordState::InFlight
        && recordSiblingState == RecordState::Prepared && !bIncludeSibling,
        "cancel-case-01-entered:selected=1;sibling=none;records=1");
    kani::cover!(iCase == 2 && recordState == RecordState::CancelRequested
        && recordSiblingState == RecordState::Prepared && !bIncludeSibling,
        "cancel-case-02-entered:selected=2;sibling=none;records=1");
    kani::cover!(iCase == 3 && recordState == RecordState::NeedsReconciliation
        && recordSiblingState == RecordState::Prepared && !bIncludeSibling,
        "cancel-case-03-entered:selected=3;sibling=none;records=1");
    kani::cover!(iCase == 4 && recordState == RecordState::Prepared
        && recordSiblingState == RecordState::Prepared && bIncludeSibling,
        "cancel-case-04-entered:selected=0;sibling=0;records=2");
    kani::cover!(iCase == 5 && recordState == RecordState::Prepared
        && recordSiblingState == RecordState::InFlight && bIncludeSibling,
        "cancel-case-05-entered:selected=0;sibling=1;records=2");
    kani::cover!(iCase == 6 && recordState == RecordState::Prepared
        && recordSiblingState == RecordState::CancelRequested && bIncludeSibling,
        "cancel-case-06-entered:selected=0;sibling=2;records=2");
    kani::cover!(iCase == 7 && recordState == RecordState::Prepared
        && recordSiblingState == RecordState::NeedsReconciliation && bIncludeSibling,
        "cancel-case-07-entered:selected=0;sibling=3;records=2");
    kani::cover!(iCase == 8 && recordState == RecordState::InFlight
        && recordSiblingState == RecordState::Prepared && bIncludeSibling,
        "cancel-case-08-entered:selected=1;sibling=0;records=2");
    kani::cover!(iCase == 9 && recordState == RecordState::InFlight
        && recordSiblingState == RecordState::InFlight && bIncludeSibling,
        "cancel-case-09-entered:selected=1;sibling=1;records=2");
    kani::cover!(iCase == 10 && recordState == RecordState::InFlight
        && recordSiblingState == RecordState::CancelRequested && bIncludeSibling,
        "cancel-case-10-entered:selected=1;sibling=2;records=2");
    kani::cover!(iCase == 11 && recordState == RecordState::InFlight
        && recordSiblingState == RecordState::NeedsReconciliation && bIncludeSibling,
        "cancel-case-11-entered:selected=1;sibling=3;records=2");
    kani::cover!(iCase == 12 && recordState == RecordState::CancelRequested
        && recordSiblingState == RecordState::Prepared && bIncludeSibling,
        "cancel-case-12-entered:selected=2;sibling=0;records=2");
    kani::cover!(iCase == 13 && recordState == RecordState::CancelRequested
        && recordSiblingState == RecordState::InFlight && bIncludeSibling,
        "cancel-case-13-entered:selected=2;sibling=1;records=2");
    kani::cover!(iCase == 14 && recordState == RecordState::CancelRequested
        && recordSiblingState == RecordState::CancelRequested && bIncludeSibling,
        "cancel-case-14-entered:selected=2;sibling=2;records=2");
    kani::cover!(iCase == 15 && recordState == RecordState::CancelRequested
        && recordSiblingState == RecordState::NeedsReconciliation && bIncludeSibling,
        "cancel-case-15-entered:selected=2;sibling=3;records=2");
    kani::cover!(iCase == 16 && recordState == RecordState::NeedsReconciliation
        && recordSiblingState == RecordState::Prepared && bIncludeSibling,
        "cancel-case-16-entered:selected=3;sibling=0;records=2");
    kani::cover!(iCase == 17 && recordState == RecordState::NeedsReconciliation
        && recordSiblingState == RecordState::InFlight && bIncludeSibling,
        "cancel-case-17-entered:selected=3;sibling=1;records=2");
    kani::cover!(iCase == 18 && recordState == RecordState::NeedsReconciliation
        && recordSiblingState == RecordState::CancelRequested && bIncludeSibling,
        "cancel-case-18-entered:selected=3;sibling=2;records=2");
    kani::cover!(iCase == 19 && recordState == RecordState::NeedsReconciliation
        && recordSiblingState == RecordState::NeedsReconciliation && bIncludeSibling,
        "cancel-case-19-entered:selected=3;sibling=3;records=2");
    let iObservedRecords = fiProveCancelCase(recordState, recordSiblingState, bIncludeSibling, Some(usize::from(iCodepointIndex)));
    if iCase == 0 {
        assert!(iObservedRecords == 1, "cancel-case-00-preserved");
    }
    if iCase == 1 {
        assert!(iObservedRecords == 1, "cancel-case-01-preserved");
    }
    if iCase == 2 {
        assert!(iObservedRecords == 1, "cancel-case-02-preserved");
    }
    if iCase == 3 {
        assert!(iObservedRecords == 1, "cancel-case-03-preserved");
    }
    if iCase == 4 {
        assert!(iObservedRecords == 2, "cancel-case-04-preserved");
    }
    if iCase == 5 {
        assert!(iObservedRecords == 2, "cancel-case-05-preserved");
    }
    if iCase == 6 {
        assert!(iObservedRecords == 2, "cancel-case-06-preserved");
    }
    if iCase == 7 {
        assert!(iObservedRecords == 2, "cancel-case-07-preserved");
    }
    if iCase == 8 {
        assert!(iObservedRecords == 2, "cancel-case-08-preserved");
    }
    if iCase == 9 {
        assert!(iObservedRecords == 2, "cancel-case-09-preserved");
    }
    if iCase == 10 {
        assert!(iObservedRecords == 2, "cancel-case-10-preserved");
    }
    if iCase == 11 {
        assert!(iObservedRecords == 2, "cancel-case-11-preserved");
    }
    if iCase == 12 {
        assert!(iObservedRecords == 2, "cancel-case-12-preserved");
    }
    if iCase == 13 {
        assert!(iObservedRecords == 2, "cancel-case-13-preserved");
    }
    if iCase == 14 {
        assert!(iObservedRecords == 2, "cancel-case-14-preserved");
    }
    if iCase == 15 {
        assert!(iObservedRecords == 2, "cancel-case-15-preserved");
    }
    if iCase == 16 {
        assert!(iObservedRecords == 2, "cancel-case-16-preserved");
    }
    if iCase == 17 {
        assert!(iObservedRecords == 2, "cancel-case-17-preserved");
    }
    if iCase == 18 {
        assert!(iObservedRecords == 2, "cancel-case-18-preserved");
    }
    if iCase == 19 {
        assert!(iObservedRecords == 2, "cancel-case-19-preserved");
    }
}

#[kani::proof]
#[kani::unwind(16)]
fn fnCancelCase00() {
    kani::cover!(true, "cancel-case-00-entered:selected=0;sibling=none;records=1");
    let iCase: u8 = kani::any();
    kani::assume(iCase == 0);
    let iObservedRecords = fiProveCancelCase(RecordState::Prepared, RecordState::Prepared, false, None);
    assert!(iObservedRecords == 1, "cancel-case-00-preserved");
}
