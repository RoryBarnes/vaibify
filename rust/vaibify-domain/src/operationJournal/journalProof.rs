//! Bounded typed cancel property; decoding and projection have separate witnesses.
use super::*;

fn frecordBuildProofRecord<const I_STATE: u8, const B_SIBLING: bool>() -> JournalRecord {
    JournalRecord {
        identityOperation: OperationIdentity {
            sOperationId: if B_SIBLING { PythonString { listCodepoints: alloc::vec![98] } } else { PythonString { listCodepoints: alloc::vec![97] } },
        },
        recordState: frecordChooseProofState(I_STATE),
        sKind: PythonString { listCodepoints: alloc::vec![104, 101, 108, 112, 101, 114] },
        sTarget: if B_SIBLING { PythonString { listCodepoints: alloc::vec![116, 98] } } else { PythonString { listCodepoints: alloc::vec![116, 97] } },
        sPreparedIso: PythonString { listCodepoints: alloc::vec![112] },
        optionalsInFlightIso: Some(PythonString { listCodepoints: alloc::vec![102] }),
        identityHolder: JournalHolderIdentity {
            optionaliHolderPid: Some(JournalInteger {
                sCanonicalDecimal: String::from(if B_SIBLING { "2" } else { "1" }),
            }),
            optionaliHolderProcessGroup: None,
            optionaliOwnerGeneration: None,
            optionalsDockerExecId: Some(if B_SIBLING { PythonString { listCodepoints: alloc::vec![120, 98] } } else { PythonString { listCodepoints: alloc::vec![120, 97] } }),
            optionalsDockerContainerId: None,
            optionalsReservationLabel: None,
            optionalsExpectedSha256: None,
            optionalsPriorSha256: None,
        },
        optionalsNote: None,
        listFieldNames: alloc::vec![
            JournalRecordField::State, JournalRecordField::Kind, JournalRecordField::Target,
            JournalRecordField::PreparedIso, JournalRecordField::InFlightIso,
            JournalRecordField::DockerExecId, JournalRecordField::HolderPid,
        ],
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

fn fjournalBuildProofJournal<const I_STATE: u8, const I_SIBLING_STATE: u8, const B_INCLUDE_SIBLING: bool>() -> JournalV1 {
    let listOperations = if B_INCLUDE_SIBLING {
        alloc::vec![frecordBuildProofRecord::<I_STATE, false>(), frecordBuildProofRecord::<I_SIBLING_STATE, true>()]
    } else {
        alloc::vec![frecordBuildProofRecord::<I_STATE, false>()]
    };
    JournalV1 { listOperations }
}

fn fbProofStringEquals<const B_QUANTIFIED: bool>(
    sActual: &PythonString, sExpected: &str, iCodepointIndex: usize,
) -> bool {
    let listActual = sActual.flistBorrowCodepoints();
    let baExpected = sExpected.as_bytes();
    if listActual.len() != baExpected.len() {
        return false;
    }
    if B_QUANTIFIED {
        kani::assert(baExpected.len() <= 256, "cancel-comparison-domain-complete");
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

fn fbProofFieldNameEquals<const B_QUANTIFIED: bool>(
    recordField: JournalRecordField, sExpected: &str, iCodepointIndex: usize,
) -> bool {
    let baActual = recordField.fsReadName().as_bytes();
    let baExpected = sExpected.as_bytes();
    if baActual.len() != baExpected.len() {
        return false;
    }
    if B_QUANTIFIED {
        kani::assert(baExpected.len() <= 256, "cancel-comparison-domain-complete");
        return iCodepointIndex >= baActual.len()
            || u32::from(baActual[iCodepointIndex]) == u32::from(baExpected[iCodepointIndex]);
    }
    let mut iIndex = 0;
    while iIndex < baExpected.len() {
        if u32::from(baActual[iIndex]) != u32::from(baExpected[iIndex]) {
            return false;
        }
        iIndex += 1;
    }
    true
}

fn fnRequireWholeProofRecord<const B_SIBLING: bool, const B_QUANTIFIED: bool>(
    recordOperation: &JournalRecord, recordState: RecordState,
    iCodepointIndex: usize, iFieldIndex: usize,
) {
    kani::assert(fbProofStringEquals::<B_QUANTIFIED>(recordOperation.fidentityBorrowOperation().fsBorrowOperationId(),
        if B_SIBLING { "b" } else { "a" }, iCodepointIndex), "cancel-preserves-operation-identity");
    kani::assert(recordOperation.frecordReadState() == recordState, "cancel-preserves-record-state");
    kani::assert(fbProofStringEquals::<B_QUANTIFIED>(recordOperation.fsBorrowKind(), "helper", iCodepointIndex)
        && fbProofStringEquals::<B_QUANTIFIED>(recordOperation.fsBorrowTarget(), if B_SIBLING { "tb" } else { "ta" }, iCodepointIndex)
        && fbProofStringEquals::<B_QUANTIFIED>(recordOperation.fsBorrowPreparedIso(), "p", iCodepointIndex),
        "cancel-preserves-required-metadata");
    kani::assert(recordOperation.foptionalsBorrowInFlightIso().is_some_and(|sValue| {
        fbProofStringEquals::<B_QUANTIFIED>(sValue, "f", iCodepointIndex)
    }) && recordOperation.foptionalsBorrowNote().is_none(), "cancel-preserves-optional-metadata");
    let identityHolder = recordOperation.fidentityBorrowHolder();
    kani::assert(identityHolder.foptionaliBorrowHolderPid().is_some_and(|iValue| {
        iValue.fsBorrowCanonicalDecimal() == if B_SIBLING { "2" } else { "1" }
    }) && identityHolder.foptionalsBorrowDockerExecId().is_some_and(|sValue| {
        fbProofStringEquals::<B_QUANTIFIED>(sValue, if B_SIBLING { "xb" } else { "xa" }, iCodepointIndex)
    }), "cancel-preserves-holder-identity");
    kani::assert(identityHolder.foptionaliBorrowHolderProcessGroup().is_none()
        && identityHolder.foptionaliBorrowOwnerGeneration().is_none()
        && identityHolder.foptionalsBorrowDockerContainerId().is_none()
        && identityHolder.foptionalsBorrowReservationLabel().is_none()
        && identityHolder.foptionalsBorrowExpectedSha256().is_none()
        && identityHolder.foptionalsBorrowPriorSha256().is_none(),
        "cancel-preserves-absent-holder-fields");
    let listExpectedFields = [
        "sState", "sKind", "sTarget", "sPreparedIso", "sInFlightIso", "sDockerExecId", "iHolderPid",
    ];
    kani::assert(recordOperation.flistBorrowFieldNames().len() == 7, "cancel-preserves-whole-field-set");
    if B_QUANTIFIED {
        kani::assert(listExpectedFields.len() <= 256, "cancel-field-domain-complete");
        kani::assert(iFieldIndex >= listExpectedFields.len() || fbProofFieldNameEquals::<B_QUANTIFIED>(
            recordOperation.flistBorrowFieldNames()[iFieldIndex], listExpectedFields[iFieldIndex], iCodepointIndex),
            "cancel-preserves-field-order");
    } else {
        for (iIndex, sField) in listExpectedFields.iter().enumerate() {
            kani::assert(fbProofFieldNameEquals::<B_QUANTIFIED>(recordOperation.flistBorrowFieldNames()[iIndex], sField, iCodepointIndex),
                "cancel-preserves-field-order");
        }
    }
}

fn fnRequireWholeProofJournal<const B_INCLUDE_SIBLING: bool, const B_QUANTIFIED: bool>(
    journalActual: &JournalV1, recordSelectedState: RecordState, recordSiblingState: RecordState,
    iCodepointIndex: usize, iFieldIndex: usize,
) {
    let listOperations = journalActual.flistBorrowOperations();
    kani::assert(listOperations.len() == if B_INCLUDE_SIBLING { 2 } else { 1 },
        "cancel-preserves-record-count");
    fnRequireWholeProofRecord::<false, B_QUANTIFIED>(&listOperations[0], recordSelectedState, iCodepointIndex, iFieldIndex);
    if B_INCLUDE_SIBLING {
        fnRequireWholeProofRecord::<true, B_QUANTIFIED>(&listOperations[1], recordSiblingState, iCodepointIndex, iFieldIndex);
    }
}

fn fiProveCancelCase<const I_STATE: u8, const I_SIBLING_STATE: u8, const B_INCLUDE_SIBLING: bool, const B_QUANTIFIED: bool>(
    iCodepointIndex: usize, iFieldIndex: usize,
) -> usize {
    let recordState = frecordChooseProofState(I_STATE);
    let recordSiblingState = frecordChooseProofState(I_SIBLING_STATE);
    let journalOriginal = fjournalBuildProofJournal::<I_STATE, I_SIBLING_STATE, B_INCLUDE_SIBLING>();
    fnRequireWholeProofJournal::<B_INCLUDE_SIBLING, B_QUANTIFIED>(
        &journalOriginal, recordState, recordSiblingState, iCodepointIndex, iFieldIndex,
    );
    if B_QUANTIFIED && iCodepointIndex == 12 {
        kani::assert(!fbProofFieldNameEquals::<B_QUANTIFIED>(
            journalOriginal.flistBorrowOperations()[0].flistBorrowFieldNames()[5],
            "sDockerExecIX", iCodepointIndex,
        ), "cancel-comparison-rejects-wrong-final-codepoint");
    }
    let sOperationId = PythonString { listCodepoints: alloc::vec![97] };
    let resultDecision = journalOriginal.frecordApplyPureTransition(
        &sOperationId, PureJournalTransition::RequestCancel,
    );
    let iObservedRecords;
    if I_STATE == 1 {
        let Ok(recordNext) = &resultDecision else {
            panic!("cancel-in-flight-produces-write");
        };
        kani::assert(recordNext.recordCommitIntent == JournalCommitIntent::Write, "cancel-preserves-write-intent");
        fnRequireWholeProofJournal::<B_INCLUDE_SIBLING, B_QUANTIFIED>(
            &recordNext.journalNext, RecordState::CancelRequested, recordSiblingState, iCodepointIndex, iFieldIndex,
        );
        iObservedRecords = recordNext.journalNext.flistBorrowOperations().len();
    } else {
        kani::assert(matches!(&resultDecision, Err(JournalMutationRefusal::NotInFlight)),
            "cancel-requires-in-flight");
        iObservedRecords = journalOriginal.flistBorrowOperations().len();
    }
    fnRequireWholeProofJournal::<B_INCLUDE_SIBLING, B_QUANTIFIED>(
        &journalOriginal, recordState, recordSiblingState, iCodepointIndex, iFieldIndex,
    );
    iObservedRecords
}

#[kani::proof]
#[kani::unwind(16)]
fn fnCancelBaselineCase00() {
    let recordState = RecordState::Prepared;
    let recordSiblingState = RecordState::Prepared;
    let bIncludeSibling = false;
    let iCodepointIndex: u8 = kani::any();
    let iFieldIndex: u8 = kani::any();
    kani::cover!(recordState == RecordState::Prepared
        && recordSiblingState == RecordState::Prepared && !bIncludeSibling,
        "cancel-case-00-entered:selected=0;sibling=none;records=1");
    kani::cover!(iCodepointIndex == 12, "cancel-comparison-index-12-entered");
    kani::cover!(iFieldIndex == 0, "cancel-field-index-0-entered");
    kani::cover!(iFieldIndex == 1, "cancel-field-index-1-entered");
    kani::cover!(iFieldIndex == 2, "cancel-field-index-2-entered");
    kani::cover!(iFieldIndex == 3, "cancel-field-index-3-entered");
    kani::cover!(iFieldIndex == 4, "cancel-field-index-4-entered");
    kani::cover!(iFieldIndex == 5, "cancel-field-index-5-entered");
    kani::cover!(iFieldIndex == 6, "cancel-field-index-6-entered");
    let iObservedRecords = fiProveCancelCase::<0, 0, false, true>(usize::from(iCodepointIndex), usize::from(iFieldIndex));
    kani::assert(iObservedRecords == 1, "cancel-case-00-preserved");
}

#[kani::proof]
#[kani::unwind(16)]
fn fnCancelBaselineCase01() {
    let recordState = RecordState::InFlight;
    let recordSiblingState = RecordState::Prepared;
    let bIncludeSibling = false;
    let iCodepointIndex: u8 = kani::any();
    let iFieldIndex: u8 = kani::any();
    kani::cover!(recordState == RecordState::InFlight
        && recordSiblingState == RecordState::Prepared && !bIncludeSibling,
        "cancel-case-01-entered:selected=1;sibling=none;records=1");
    kani::cover!(iCodepointIndex == 12, "cancel-comparison-index-12-entered");
    kani::cover!(iFieldIndex == 0, "cancel-field-index-0-entered");
    kani::cover!(iFieldIndex == 1, "cancel-field-index-1-entered");
    kani::cover!(iFieldIndex == 2, "cancel-field-index-2-entered");
    kani::cover!(iFieldIndex == 3, "cancel-field-index-3-entered");
    kani::cover!(iFieldIndex == 4, "cancel-field-index-4-entered");
    kani::cover!(iFieldIndex == 5, "cancel-field-index-5-entered");
    kani::cover!(iFieldIndex == 6, "cancel-field-index-6-entered");
    let iObservedRecords = fiProveCancelCase::<1, 0, false, true>(usize::from(iCodepointIndex), usize::from(iFieldIndex));
    kani::assert(iObservedRecords == 1, "cancel-case-01-preserved");
}

#[kani::proof]
#[kani::unwind(16)]
fn fnCancelBaselineCase02() {
    let recordState = RecordState::CancelRequested;
    let recordSiblingState = RecordState::Prepared;
    let bIncludeSibling = false;
    let iCodepointIndex: u8 = kani::any();
    let iFieldIndex: u8 = kani::any();
    kani::cover!(recordState == RecordState::CancelRequested
        && recordSiblingState == RecordState::Prepared && !bIncludeSibling,
        "cancel-case-02-entered:selected=2;sibling=none;records=1");
    kani::cover!(iCodepointIndex == 12, "cancel-comparison-index-12-entered");
    kani::cover!(iFieldIndex == 0, "cancel-field-index-0-entered");
    kani::cover!(iFieldIndex == 1, "cancel-field-index-1-entered");
    kani::cover!(iFieldIndex == 2, "cancel-field-index-2-entered");
    kani::cover!(iFieldIndex == 3, "cancel-field-index-3-entered");
    kani::cover!(iFieldIndex == 4, "cancel-field-index-4-entered");
    kani::cover!(iFieldIndex == 5, "cancel-field-index-5-entered");
    kani::cover!(iFieldIndex == 6, "cancel-field-index-6-entered");
    let iObservedRecords = fiProveCancelCase::<2, 0, false, true>(usize::from(iCodepointIndex), usize::from(iFieldIndex));
    kani::assert(iObservedRecords == 1, "cancel-case-02-preserved");
}

#[kani::proof]
#[kani::unwind(16)]
fn fnCancelBaselineCase03() {
    let recordState = RecordState::NeedsReconciliation;
    let recordSiblingState = RecordState::Prepared;
    let bIncludeSibling = false;
    let iCodepointIndex: u8 = kani::any();
    let iFieldIndex: u8 = kani::any();
    kani::cover!(recordState == RecordState::NeedsReconciliation
        && recordSiblingState == RecordState::Prepared && !bIncludeSibling,
        "cancel-case-03-entered:selected=3;sibling=none;records=1");
    kani::cover!(iCodepointIndex == 12, "cancel-comparison-index-12-entered");
    kani::cover!(iFieldIndex == 0, "cancel-field-index-0-entered");
    kani::cover!(iFieldIndex == 1, "cancel-field-index-1-entered");
    kani::cover!(iFieldIndex == 2, "cancel-field-index-2-entered");
    kani::cover!(iFieldIndex == 3, "cancel-field-index-3-entered");
    kani::cover!(iFieldIndex == 4, "cancel-field-index-4-entered");
    kani::cover!(iFieldIndex == 5, "cancel-field-index-5-entered");
    kani::cover!(iFieldIndex == 6, "cancel-field-index-6-entered");
    let iObservedRecords = fiProveCancelCase::<3, 0, false, true>(usize::from(iCodepointIndex), usize::from(iFieldIndex));
    kani::assert(iObservedRecords == 1, "cancel-case-03-preserved");
}

#[kani::proof]
#[kani::unwind(16)]
fn fnCancelBaselineCase04() {
    let recordState = RecordState::Prepared;
    let recordSiblingState = RecordState::Prepared;
    let bIncludeSibling = true;
    let iCodepointIndex: u8 = kani::any();
    let iFieldIndex: u8 = kani::any();
    kani::cover!(recordState == RecordState::Prepared
        && recordSiblingState == RecordState::Prepared && bIncludeSibling,
        "cancel-case-04-entered:selected=0;sibling=0;records=2");
    kani::cover!(iCodepointIndex == 12, "cancel-comparison-index-12-entered");
    kani::cover!(iFieldIndex == 0, "cancel-field-index-0-entered");
    kani::cover!(iFieldIndex == 1, "cancel-field-index-1-entered");
    kani::cover!(iFieldIndex == 2, "cancel-field-index-2-entered");
    kani::cover!(iFieldIndex == 3, "cancel-field-index-3-entered");
    kani::cover!(iFieldIndex == 4, "cancel-field-index-4-entered");
    kani::cover!(iFieldIndex == 5, "cancel-field-index-5-entered");
    kani::cover!(iFieldIndex == 6, "cancel-field-index-6-entered");
    let iObservedRecords = fiProveCancelCase::<0, 0, true, true>(usize::from(iCodepointIndex), usize::from(iFieldIndex));
    kani::assert(iObservedRecords == 2, "cancel-case-04-preserved");
}

#[kani::proof]
#[kani::unwind(16)]
fn fnCancelBaselineCase05() {
    let recordState = RecordState::Prepared;
    let recordSiblingState = RecordState::InFlight;
    let bIncludeSibling = true;
    let iCodepointIndex: u8 = kani::any();
    let iFieldIndex: u8 = kani::any();
    kani::cover!(recordState == RecordState::Prepared
        && recordSiblingState == RecordState::InFlight && bIncludeSibling,
        "cancel-case-05-entered:selected=0;sibling=1;records=2");
    kani::cover!(iCodepointIndex == 12, "cancel-comparison-index-12-entered");
    kani::cover!(iFieldIndex == 0, "cancel-field-index-0-entered");
    kani::cover!(iFieldIndex == 1, "cancel-field-index-1-entered");
    kani::cover!(iFieldIndex == 2, "cancel-field-index-2-entered");
    kani::cover!(iFieldIndex == 3, "cancel-field-index-3-entered");
    kani::cover!(iFieldIndex == 4, "cancel-field-index-4-entered");
    kani::cover!(iFieldIndex == 5, "cancel-field-index-5-entered");
    kani::cover!(iFieldIndex == 6, "cancel-field-index-6-entered");
    let iObservedRecords = fiProveCancelCase::<0, 1, true, true>(usize::from(iCodepointIndex), usize::from(iFieldIndex));
    kani::assert(iObservedRecords == 2, "cancel-case-05-preserved");
}

#[kani::proof]
#[kani::unwind(16)]
fn fnCancelBaselineCase06() {
    let recordState = RecordState::Prepared;
    let recordSiblingState = RecordState::CancelRequested;
    let bIncludeSibling = true;
    let iCodepointIndex: u8 = kani::any();
    let iFieldIndex: u8 = kani::any();
    kani::cover!(recordState == RecordState::Prepared
        && recordSiblingState == RecordState::CancelRequested && bIncludeSibling,
        "cancel-case-06-entered:selected=0;sibling=2;records=2");
    kani::cover!(iCodepointIndex == 12, "cancel-comparison-index-12-entered");
    kani::cover!(iFieldIndex == 0, "cancel-field-index-0-entered");
    kani::cover!(iFieldIndex == 1, "cancel-field-index-1-entered");
    kani::cover!(iFieldIndex == 2, "cancel-field-index-2-entered");
    kani::cover!(iFieldIndex == 3, "cancel-field-index-3-entered");
    kani::cover!(iFieldIndex == 4, "cancel-field-index-4-entered");
    kani::cover!(iFieldIndex == 5, "cancel-field-index-5-entered");
    kani::cover!(iFieldIndex == 6, "cancel-field-index-6-entered");
    let iObservedRecords = fiProveCancelCase::<0, 2, true, true>(usize::from(iCodepointIndex), usize::from(iFieldIndex));
    kani::assert(iObservedRecords == 2, "cancel-case-06-preserved");
}

#[kani::proof]
#[kani::unwind(16)]
fn fnCancelBaselineCase07() {
    let recordState = RecordState::Prepared;
    let recordSiblingState = RecordState::NeedsReconciliation;
    let bIncludeSibling = true;
    let iCodepointIndex: u8 = kani::any();
    let iFieldIndex: u8 = kani::any();
    kani::cover!(recordState == RecordState::Prepared
        && recordSiblingState == RecordState::NeedsReconciliation && bIncludeSibling,
        "cancel-case-07-entered:selected=0;sibling=3;records=2");
    kani::cover!(iCodepointIndex == 12, "cancel-comparison-index-12-entered");
    kani::cover!(iFieldIndex == 0, "cancel-field-index-0-entered");
    kani::cover!(iFieldIndex == 1, "cancel-field-index-1-entered");
    kani::cover!(iFieldIndex == 2, "cancel-field-index-2-entered");
    kani::cover!(iFieldIndex == 3, "cancel-field-index-3-entered");
    kani::cover!(iFieldIndex == 4, "cancel-field-index-4-entered");
    kani::cover!(iFieldIndex == 5, "cancel-field-index-5-entered");
    kani::cover!(iFieldIndex == 6, "cancel-field-index-6-entered");
    let iObservedRecords = fiProveCancelCase::<0, 3, true, true>(usize::from(iCodepointIndex), usize::from(iFieldIndex));
    kani::assert(iObservedRecords == 2, "cancel-case-07-preserved");
}

#[kani::proof]
#[kani::unwind(16)]
fn fnCancelBaselineCase08() {
    let recordState = RecordState::InFlight;
    let recordSiblingState = RecordState::Prepared;
    let bIncludeSibling = true;
    let iCodepointIndex: u8 = kani::any();
    let iFieldIndex: u8 = kani::any();
    kani::cover!(recordState == RecordState::InFlight
        && recordSiblingState == RecordState::Prepared && bIncludeSibling,
        "cancel-case-08-entered:selected=1;sibling=0;records=2");
    kani::cover!(iCodepointIndex == 12, "cancel-comparison-index-12-entered");
    kani::cover!(iFieldIndex == 0, "cancel-field-index-0-entered");
    kani::cover!(iFieldIndex == 1, "cancel-field-index-1-entered");
    kani::cover!(iFieldIndex == 2, "cancel-field-index-2-entered");
    kani::cover!(iFieldIndex == 3, "cancel-field-index-3-entered");
    kani::cover!(iFieldIndex == 4, "cancel-field-index-4-entered");
    kani::cover!(iFieldIndex == 5, "cancel-field-index-5-entered");
    kani::cover!(iFieldIndex == 6, "cancel-field-index-6-entered");
    let iObservedRecords = fiProveCancelCase::<1, 0, true, true>(usize::from(iCodepointIndex), usize::from(iFieldIndex));
    kani::assert(iObservedRecords == 2, "cancel-case-08-preserved");
}

#[kani::proof]
#[kani::unwind(16)]
fn fnCancelBaselineCase09() {
    let recordState = RecordState::InFlight;
    let recordSiblingState = RecordState::InFlight;
    let bIncludeSibling = true;
    let iCodepointIndex: u8 = kani::any();
    let iFieldIndex: u8 = kani::any();
    kani::cover!(recordState == RecordState::InFlight
        && recordSiblingState == RecordState::InFlight && bIncludeSibling,
        "cancel-case-09-entered:selected=1;sibling=1;records=2");
    kani::cover!(iCodepointIndex == 12, "cancel-comparison-index-12-entered");
    kani::cover!(iFieldIndex == 0, "cancel-field-index-0-entered");
    kani::cover!(iFieldIndex == 1, "cancel-field-index-1-entered");
    kani::cover!(iFieldIndex == 2, "cancel-field-index-2-entered");
    kani::cover!(iFieldIndex == 3, "cancel-field-index-3-entered");
    kani::cover!(iFieldIndex == 4, "cancel-field-index-4-entered");
    kani::cover!(iFieldIndex == 5, "cancel-field-index-5-entered");
    kani::cover!(iFieldIndex == 6, "cancel-field-index-6-entered");
    let iObservedRecords = fiProveCancelCase::<1, 1, true, true>(usize::from(iCodepointIndex), usize::from(iFieldIndex));
    kani::assert(iObservedRecords == 2, "cancel-case-09-preserved");
}

#[kani::proof]
#[kani::unwind(16)]
fn fnCancelBaselineCase10() {
    let recordState = RecordState::InFlight;
    let recordSiblingState = RecordState::CancelRequested;
    let bIncludeSibling = true;
    let iCodepointIndex: u8 = kani::any();
    let iFieldIndex: u8 = kani::any();
    kani::cover!(recordState == RecordState::InFlight
        && recordSiblingState == RecordState::CancelRequested && bIncludeSibling,
        "cancel-case-10-entered:selected=1;sibling=2;records=2");
    kani::cover!(iCodepointIndex == 12, "cancel-comparison-index-12-entered");
    kani::cover!(iFieldIndex == 0, "cancel-field-index-0-entered");
    kani::cover!(iFieldIndex == 1, "cancel-field-index-1-entered");
    kani::cover!(iFieldIndex == 2, "cancel-field-index-2-entered");
    kani::cover!(iFieldIndex == 3, "cancel-field-index-3-entered");
    kani::cover!(iFieldIndex == 4, "cancel-field-index-4-entered");
    kani::cover!(iFieldIndex == 5, "cancel-field-index-5-entered");
    kani::cover!(iFieldIndex == 6, "cancel-field-index-6-entered");
    let iObservedRecords = fiProveCancelCase::<1, 2, true, true>(usize::from(iCodepointIndex), usize::from(iFieldIndex));
    kani::assert(iObservedRecords == 2, "cancel-case-10-preserved");
}

#[kani::proof]
#[kani::unwind(16)]
fn fnCancelBaselineCase11() {
    let recordState = RecordState::InFlight;
    let recordSiblingState = RecordState::NeedsReconciliation;
    let bIncludeSibling = true;
    let iCodepointIndex: u8 = kani::any();
    let iFieldIndex: u8 = kani::any();
    kani::cover!(recordState == RecordState::InFlight
        && recordSiblingState == RecordState::NeedsReconciliation && bIncludeSibling,
        "cancel-case-11-entered:selected=1;sibling=3;records=2");
    kani::cover!(iCodepointIndex == 12, "cancel-comparison-index-12-entered");
    kani::cover!(iFieldIndex == 0, "cancel-field-index-0-entered");
    kani::cover!(iFieldIndex == 1, "cancel-field-index-1-entered");
    kani::cover!(iFieldIndex == 2, "cancel-field-index-2-entered");
    kani::cover!(iFieldIndex == 3, "cancel-field-index-3-entered");
    kani::cover!(iFieldIndex == 4, "cancel-field-index-4-entered");
    kani::cover!(iFieldIndex == 5, "cancel-field-index-5-entered");
    kani::cover!(iFieldIndex == 6, "cancel-field-index-6-entered");
    let iObservedRecords = fiProveCancelCase::<1, 3, true, true>(usize::from(iCodepointIndex), usize::from(iFieldIndex));
    kani::assert(iObservedRecords == 2, "cancel-case-11-preserved");
}

#[kani::proof]
#[kani::unwind(16)]
fn fnCancelBaselineCase12() {
    let recordState = RecordState::CancelRequested;
    let recordSiblingState = RecordState::Prepared;
    let bIncludeSibling = true;
    let iCodepointIndex: u8 = kani::any();
    let iFieldIndex: u8 = kani::any();
    kani::cover!(recordState == RecordState::CancelRequested
        && recordSiblingState == RecordState::Prepared && bIncludeSibling,
        "cancel-case-12-entered:selected=2;sibling=0;records=2");
    kani::cover!(iCodepointIndex == 12, "cancel-comparison-index-12-entered");
    kani::cover!(iFieldIndex == 0, "cancel-field-index-0-entered");
    kani::cover!(iFieldIndex == 1, "cancel-field-index-1-entered");
    kani::cover!(iFieldIndex == 2, "cancel-field-index-2-entered");
    kani::cover!(iFieldIndex == 3, "cancel-field-index-3-entered");
    kani::cover!(iFieldIndex == 4, "cancel-field-index-4-entered");
    kani::cover!(iFieldIndex == 5, "cancel-field-index-5-entered");
    kani::cover!(iFieldIndex == 6, "cancel-field-index-6-entered");
    let iObservedRecords = fiProveCancelCase::<2, 0, true, true>(usize::from(iCodepointIndex), usize::from(iFieldIndex));
    kani::assert(iObservedRecords == 2, "cancel-case-12-preserved");
}

#[kani::proof]
#[kani::unwind(16)]
fn fnCancelBaselineCase13() {
    let recordState = RecordState::CancelRequested;
    let recordSiblingState = RecordState::InFlight;
    let bIncludeSibling = true;
    let iCodepointIndex: u8 = kani::any();
    let iFieldIndex: u8 = kani::any();
    kani::cover!(recordState == RecordState::CancelRequested
        && recordSiblingState == RecordState::InFlight && bIncludeSibling,
        "cancel-case-13-entered:selected=2;sibling=1;records=2");
    kani::cover!(iCodepointIndex == 12, "cancel-comparison-index-12-entered");
    kani::cover!(iFieldIndex == 0, "cancel-field-index-0-entered");
    kani::cover!(iFieldIndex == 1, "cancel-field-index-1-entered");
    kani::cover!(iFieldIndex == 2, "cancel-field-index-2-entered");
    kani::cover!(iFieldIndex == 3, "cancel-field-index-3-entered");
    kani::cover!(iFieldIndex == 4, "cancel-field-index-4-entered");
    kani::cover!(iFieldIndex == 5, "cancel-field-index-5-entered");
    kani::cover!(iFieldIndex == 6, "cancel-field-index-6-entered");
    let iObservedRecords = fiProveCancelCase::<2, 1, true, true>(usize::from(iCodepointIndex), usize::from(iFieldIndex));
    kani::assert(iObservedRecords == 2, "cancel-case-13-preserved");
}

#[kani::proof]
#[kani::unwind(16)]
fn fnCancelBaselineCase14() {
    let recordState = RecordState::CancelRequested;
    let recordSiblingState = RecordState::CancelRequested;
    let bIncludeSibling = true;
    let iCodepointIndex: u8 = kani::any();
    let iFieldIndex: u8 = kani::any();
    kani::cover!(recordState == RecordState::CancelRequested
        && recordSiblingState == RecordState::CancelRequested && bIncludeSibling,
        "cancel-case-14-entered:selected=2;sibling=2;records=2");
    kani::cover!(iCodepointIndex == 12, "cancel-comparison-index-12-entered");
    kani::cover!(iFieldIndex == 0, "cancel-field-index-0-entered");
    kani::cover!(iFieldIndex == 1, "cancel-field-index-1-entered");
    kani::cover!(iFieldIndex == 2, "cancel-field-index-2-entered");
    kani::cover!(iFieldIndex == 3, "cancel-field-index-3-entered");
    kani::cover!(iFieldIndex == 4, "cancel-field-index-4-entered");
    kani::cover!(iFieldIndex == 5, "cancel-field-index-5-entered");
    kani::cover!(iFieldIndex == 6, "cancel-field-index-6-entered");
    let iObservedRecords = fiProveCancelCase::<2, 2, true, true>(usize::from(iCodepointIndex), usize::from(iFieldIndex));
    kani::assert(iObservedRecords == 2, "cancel-case-14-preserved");
}

#[kani::proof]
#[kani::unwind(16)]
fn fnCancelBaselineCase15() {
    let recordState = RecordState::CancelRequested;
    let recordSiblingState = RecordState::NeedsReconciliation;
    let bIncludeSibling = true;
    let iCodepointIndex: u8 = kani::any();
    let iFieldIndex: u8 = kani::any();
    kani::cover!(recordState == RecordState::CancelRequested
        && recordSiblingState == RecordState::NeedsReconciliation && bIncludeSibling,
        "cancel-case-15-entered:selected=2;sibling=3;records=2");
    kani::cover!(iCodepointIndex == 12, "cancel-comparison-index-12-entered");
    kani::cover!(iFieldIndex == 0, "cancel-field-index-0-entered");
    kani::cover!(iFieldIndex == 1, "cancel-field-index-1-entered");
    kani::cover!(iFieldIndex == 2, "cancel-field-index-2-entered");
    kani::cover!(iFieldIndex == 3, "cancel-field-index-3-entered");
    kani::cover!(iFieldIndex == 4, "cancel-field-index-4-entered");
    kani::cover!(iFieldIndex == 5, "cancel-field-index-5-entered");
    kani::cover!(iFieldIndex == 6, "cancel-field-index-6-entered");
    let iObservedRecords = fiProveCancelCase::<2, 3, true, true>(usize::from(iCodepointIndex), usize::from(iFieldIndex));
    kani::assert(iObservedRecords == 2, "cancel-case-15-preserved");
}

#[kani::proof]
#[kani::unwind(16)]
fn fnCancelBaselineCase16() {
    let recordState = RecordState::NeedsReconciliation;
    let recordSiblingState = RecordState::Prepared;
    let bIncludeSibling = true;
    let iCodepointIndex: u8 = kani::any();
    let iFieldIndex: u8 = kani::any();
    kani::cover!(recordState == RecordState::NeedsReconciliation
        && recordSiblingState == RecordState::Prepared && bIncludeSibling,
        "cancel-case-16-entered:selected=3;sibling=0;records=2");
    kani::cover!(iCodepointIndex == 12, "cancel-comparison-index-12-entered");
    kani::cover!(iFieldIndex == 0, "cancel-field-index-0-entered");
    kani::cover!(iFieldIndex == 1, "cancel-field-index-1-entered");
    kani::cover!(iFieldIndex == 2, "cancel-field-index-2-entered");
    kani::cover!(iFieldIndex == 3, "cancel-field-index-3-entered");
    kani::cover!(iFieldIndex == 4, "cancel-field-index-4-entered");
    kani::cover!(iFieldIndex == 5, "cancel-field-index-5-entered");
    kani::cover!(iFieldIndex == 6, "cancel-field-index-6-entered");
    let iObservedRecords = fiProveCancelCase::<3, 0, true, true>(usize::from(iCodepointIndex), usize::from(iFieldIndex));
    kani::assert(iObservedRecords == 2, "cancel-case-16-preserved");
}

#[kani::proof]
#[kani::unwind(16)]
fn fnCancelBaselineCase17() {
    let recordState = RecordState::NeedsReconciliation;
    let recordSiblingState = RecordState::InFlight;
    let bIncludeSibling = true;
    let iCodepointIndex: u8 = kani::any();
    let iFieldIndex: u8 = kani::any();
    kani::cover!(recordState == RecordState::NeedsReconciliation
        && recordSiblingState == RecordState::InFlight && bIncludeSibling,
        "cancel-case-17-entered:selected=3;sibling=1;records=2");
    kani::cover!(iCodepointIndex == 12, "cancel-comparison-index-12-entered");
    kani::cover!(iFieldIndex == 0, "cancel-field-index-0-entered");
    kani::cover!(iFieldIndex == 1, "cancel-field-index-1-entered");
    kani::cover!(iFieldIndex == 2, "cancel-field-index-2-entered");
    kani::cover!(iFieldIndex == 3, "cancel-field-index-3-entered");
    kani::cover!(iFieldIndex == 4, "cancel-field-index-4-entered");
    kani::cover!(iFieldIndex == 5, "cancel-field-index-5-entered");
    kani::cover!(iFieldIndex == 6, "cancel-field-index-6-entered");
    let iObservedRecords = fiProveCancelCase::<3, 1, true, true>(usize::from(iCodepointIndex), usize::from(iFieldIndex));
    kani::assert(iObservedRecords == 2, "cancel-case-17-preserved");
}

#[kani::proof]
#[kani::unwind(16)]
fn fnCancelBaselineCase18() {
    let recordState = RecordState::NeedsReconciliation;
    let recordSiblingState = RecordState::CancelRequested;
    let bIncludeSibling = true;
    let iCodepointIndex: u8 = kani::any();
    let iFieldIndex: u8 = kani::any();
    kani::cover!(recordState == RecordState::NeedsReconciliation
        && recordSiblingState == RecordState::CancelRequested && bIncludeSibling,
        "cancel-case-18-entered:selected=3;sibling=2;records=2");
    kani::cover!(iCodepointIndex == 12, "cancel-comparison-index-12-entered");
    kani::cover!(iFieldIndex == 0, "cancel-field-index-0-entered");
    kani::cover!(iFieldIndex == 1, "cancel-field-index-1-entered");
    kani::cover!(iFieldIndex == 2, "cancel-field-index-2-entered");
    kani::cover!(iFieldIndex == 3, "cancel-field-index-3-entered");
    kani::cover!(iFieldIndex == 4, "cancel-field-index-4-entered");
    kani::cover!(iFieldIndex == 5, "cancel-field-index-5-entered");
    kani::cover!(iFieldIndex == 6, "cancel-field-index-6-entered");
    let iObservedRecords = fiProveCancelCase::<3, 2, true, true>(usize::from(iCodepointIndex), usize::from(iFieldIndex));
    kani::assert(iObservedRecords == 2, "cancel-case-18-preserved");
}

#[kani::proof]
#[kani::unwind(16)]
fn fnCancelBaselineCase19() {
    let recordState = RecordState::NeedsReconciliation;
    let recordSiblingState = RecordState::NeedsReconciliation;
    let bIncludeSibling = true;
    let iCodepointIndex: u8 = kani::any();
    let iFieldIndex: u8 = kani::any();
    kani::cover!(recordState == RecordState::NeedsReconciliation
        && recordSiblingState == RecordState::NeedsReconciliation && bIncludeSibling,
        "cancel-case-19-entered:selected=3;sibling=3;records=2");
    kani::cover!(iCodepointIndex == 12, "cancel-comparison-index-12-entered");
    kani::cover!(iFieldIndex == 0, "cancel-field-index-0-entered");
    kani::cover!(iFieldIndex == 1, "cancel-field-index-1-entered");
    kani::cover!(iFieldIndex == 2, "cancel-field-index-2-entered");
    kani::cover!(iFieldIndex == 3, "cancel-field-index-3-entered");
    kani::cover!(iFieldIndex == 4, "cancel-field-index-4-entered");
    kani::cover!(iFieldIndex == 5, "cancel-field-index-5-entered");
    kani::cover!(iFieldIndex == 6, "cancel-field-index-6-entered");
    let iObservedRecords = fiProveCancelCase::<3, 3, true, true>(usize::from(iCodepointIndex), usize::from(iFieldIndex));
    kani::assert(iObservedRecords == 2, "cancel-case-19-preserved");
}

#[kani::proof]
#[kani::unwind(16)]
fn fnCancelCase00() {
    kani::cover!(true, "cancel-case-00-entered:selected=0;sibling=none;records=1");
    let iCase: u8 = kani::any();
    kani::assume(iCase == 0);
    let iObservedRecords = fiProveCancelCase::<0, 0, false, false>(0, 0);
    kani::assert(iObservedRecords == 1, "cancel-case-00-preserved");
}
