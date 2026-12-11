//! Bounded typed cancel property; decoding and projection have separate witnesses.
use super::*;

fn frecordBuildProofRecord<const B_SIBLING: bool>(recordState: RecordState) -> JournalRecord {
    JournalRecord {
        identityOperation: OperationIdentity {
            sOperationId: if B_SIBLING { PythonString { listCodepoints: alloc::vec![98] } } else { PythonString { listCodepoints: alloc::vec![97] } },
        },
        recordState,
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

fn fjournalBuildProofJournal(
    recordState: RecordState, recordSiblingState: RecordState, bIncludeSibling: bool,
) -> JournalV1 {
    let listOperations = if bIncludeSibling {
        alloc::vec![frecordBuildProofRecord::<false>(recordState), frecordBuildProofRecord::<true>(recordSiblingState)]
    } else {
        alloc::vec![frecordBuildProofRecord::<false>(recordState)]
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
            || match iCodepointIndex {
                0 => listActual[0] == u32::from(baExpected[0]),
                1 => listActual[1] == u32::from(baExpected[1]),
                2 => listActual[2] == u32::from(baExpected[2]),
                3 => listActual[3] == u32::from(baExpected[3]),
                4 => listActual[4] == u32::from(baExpected[4]),
                5 => listActual[5] == u32::from(baExpected[5]),
                6 => listActual[6] == u32::from(baExpected[6]),
                7 => listActual[7] == u32::from(baExpected[7]),
                8 => listActual[8] == u32::from(baExpected[8]),
                9 => listActual[9] == u32::from(baExpected[9]),
                10 => listActual[10] == u32::from(baExpected[10]),
                11 => listActual[11] == u32::from(baExpected[11]),
                12 => listActual[12] == u32::from(baExpected[12]),
                _ => listActual[iCodepointIndex] == u32::from(baExpected[iCodepointIndex]),
            };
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
            || match iCodepointIndex {
                0 => u32::from(baActual[0]) == u32::from(baExpected[0]),
                1 => u32::from(baActual[1]) == u32::from(baExpected[1]),
                2 => u32::from(baActual[2]) == u32::from(baExpected[2]),
                3 => u32::from(baActual[3]) == u32::from(baExpected[3]),
                4 => u32::from(baActual[4]) == u32::from(baExpected[4]),
                5 => u32::from(baActual[5]) == u32::from(baExpected[5]),
                6 => u32::from(baActual[6]) == u32::from(baExpected[6]),
                7 => u32::from(baActual[7]) == u32::from(baExpected[7]),
                8 => u32::from(baActual[8]) == u32::from(baExpected[8]),
                9 => u32::from(baActual[9]) == u32::from(baExpected[9]),
                10 => u32::from(baActual[10]) == u32::from(baExpected[10]),
                11 => u32::from(baActual[11]) == u32::from(baExpected[11]),
                12 => u32::from(baActual[12]) == u32::from(baExpected[12]),
                _ => u32::from(baActual[iCodepointIndex]) == u32::from(baExpected[iCodepointIndex]),
            };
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
        let bFieldMatchesExpected = match iFieldIndex {
            0 => fbProofFieldNameEquals::<B_QUANTIFIED>(
                recordOperation.flistBorrowFieldNames()[0], "sState", iCodepointIndex),
            1 => fbProofFieldNameEquals::<B_QUANTIFIED>(
                recordOperation.flistBorrowFieldNames()[1], "sKind", iCodepointIndex),
            2 => fbProofFieldNameEquals::<B_QUANTIFIED>(
                recordOperation.flistBorrowFieldNames()[2], "sTarget", iCodepointIndex),
            3 => fbProofFieldNameEquals::<B_QUANTIFIED>(
                recordOperation.flistBorrowFieldNames()[3], "sPreparedIso", iCodepointIndex),
            4 => fbProofFieldNameEquals::<B_QUANTIFIED>(
                recordOperation.flistBorrowFieldNames()[4], "sInFlightIso", iCodepointIndex),
            5 => fbProofFieldNameEquals::<B_QUANTIFIED>(
                recordOperation.flistBorrowFieldNames()[5], "sDockerExecId", iCodepointIndex),
            6 => fbProofFieldNameEquals::<B_QUANTIFIED>(
                recordOperation.flistBorrowFieldNames()[6], "iHolderPid", iCodepointIndex),
            _ => true,
        };
        kani::assert(bFieldMatchesExpected, "cancel-preserves-field-order");
    } else {
        for (iIndex, sField) in listExpectedFields.iter().enumerate() {
            kani::assert(fbProofFieldNameEquals::<B_QUANTIFIED>(recordOperation.flistBorrowFieldNames()[iIndex], sField, iCodepointIndex),
                "cancel-preserves-field-order");
        }
    }
}

fn fnRequireWholeProofJournal<const B_QUANTIFIED: bool>(
    journalActual: &JournalV1, recordSelectedState: RecordState, recordSiblingState: RecordState,
    bIncludeSibling: bool, iCodepointIndex: usize, iFieldIndex: usize,
) {
    let listOperations = journalActual.flistBorrowOperations();
    kani::assert(listOperations.len() == if bIncludeSibling { 2 } else { 1 },
        "cancel-preserves-record-count");
    fnRequireWholeProofRecord::<false, B_QUANTIFIED>(&listOperations[0], recordSelectedState, iCodepointIndex, iFieldIndex);
    if bIncludeSibling {
        fnRequireWholeProofRecord::<true, B_QUANTIFIED>(&listOperations[1], recordSiblingState, iCodepointIndex, iFieldIndex);
    }
}

fn fiProveCancelContext<const B_QUANTIFIED: bool, const B_CONTEXT_COVERS: bool>(
    recordState: RecordState, recordSiblingState: RecordState, bIncludeSibling: bool,
    iCodepointIndex: usize, iFieldIndex: usize,
) -> usize {
    fiProveObservedCancelContext::<B_QUANTIFIED, B_CONTEXT_COVERS>(
        recordState, recordSiblingState, bIncludeSibling, iCodepointIndex, iFieldIndex,
        fnRequireUniversalContextCovers,
    )
}

fn fiProveObservedCancelContext<const B_QUANTIFIED: bool, const B_CONTEXT_COVERS: bool>(
    recordState: RecordState, recordSiblingState: RecordState, bIncludeSibling: bool,
    iCodepointIndex: usize, iFieldIndex: usize,
    fnObserveContext: impl Fn(&JournalV1, usize, usize),
) -> usize {
    let journalOriginal = fjournalBuildProofJournal(recordState, recordSiblingState, bIncludeSibling);
    fnRequireWholeProofJournal::<B_QUANTIFIED>(
        &journalOriginal, recordState, recordSiblingState, bIncludeSibling, iCodepointIndex, iFieldIndex,
    );
    if B_CONTEXT_COVERS {
        fnObserveContext(&journalOriginal, iCodepointIndex, iFieldIndex);
    }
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
    if recordState == RecordState::InFlight {
        let Ok(recordNext) = &resultDecision else {
            panic!("cancel-in-flight-produces-write");
        };
        kani::assert(recordNext.recordCommitIntent == JournalCommitIntent::Write, "cancel-preserves-write-intent");
        fnRequireWholeProofJournal::<B_QUANTIFIED>(
            &recordNext.journalNext, RecordState::CancelRequested, recordSiblingState, bIncludeSibling, iCodepointIndex, iFieldIndex,
        );
        iObservedRecords = recordNext.journalNext.flistBorrowOperations().len();
    } else {
        kani::assert(matches!(&resultDecision, Err(JournalMutationRefusal::NotInFlight)),
            "cancel-requires-in-flight");
        iObservedRecords = journalOriginal.flistBorrowOperations().len();
    }
    fnRequireWholeProofJournal::<B_QUANTIFIED>(
        &journalOriginal, recordState, recordSiblingState, bIncludeSibling, iCodepointIndex, iFieldIndex,
    );
    iObservedRecords
}

fn fiProveCancelCase<const I_STATE: u8, const I_SIBLING_STATE: u8, const B_INCLUDE_SIBLING: bool, const B_QUANTIFIED: bool>(
    iCodepointIndex: usize, iFieldIndex: usize,
) -> usize {
    fiProveCancelContext::<B_QUANTIFIED, false>(
        frecordChooseProofState(I_STATE), frecordChooseProofState(I_SIBLING_STATE),
        B_INCLUDE_SIBLING, iCodepointIndex, iFieldIndex,
    )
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

fn ftReadUniversalProofContext(iContext: u8) -> (RecordState, RecordState, bool) {
    match iContext {
        0 => (RecordState::Prepared, RecordState::Prepared, false),
        1 => (RecordState::InFlight, RecordState::Prepared, false),
        2 => (RecordState::CancelRequested, RecordState::Prepared, false),
        3 => (RecordState::NeedsReconciliation, RecordState::Prepared, false),
        4 => (RecordState::Prepared, RecordState::Prepared, true),
        5 => (RecordState::Prepared, RecordState::InFlight, true),
        6 => (RecordState::Prepared, RecordState::CancelRequested, true),
        7 => (RecordState::Prepared, RecordState::NeedsReconciliation, true),
        8 => (RecordState::InFlight, RecordState::Prepared, true),
        9 => (RecordState::InFlight, RecordState::InFlight, true),
        10 => (RecordState::InFlight, RecordState::CancelRequested, true),
        11 => (RecordState::InFlight, RecordState::NeedsReconciliation, true),
        12 => (RecordState::CancelRequested, RecordState::Prepared, true),
        13 => (RecordState::CancelRequested, RecordState::InFlight, true),
        14 => (RecordState::CancelRequested, RecordState::CancelRequested, true),
        15 => (RecordState::CancelRequested, RecordState::NeedsReconciliation, true),
        16 => (RecordState::NeedsReconciliation, RecordState::Prepared, true),
        17 => (RecordState::NeedsReconciliation, RecordState::InFlight, true),
        18 => (RecordState::NeedsReconciliation, RecordState::CancelRequested, true),
        19 => (RecordState::NeedsReconciliation, RecordState::NeedsReconciliation, true),
        _ => panic!("cancel-context-outside-finite-domain"),
    }
}

fn fnRequireUniversalContextCovers(journalOriginal: &JournalV1, iCodepointIndex: usize, iFieldIndex: usize) {
    let listOperations = journalOriginal.flistBorrowOperations();
    let bCase00 = listOperations.len() == 1 && listOperations[0].frecordReadState() == RecordState::Prepared
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97];
    kani::cover!(bCase00, "cancel-case-00-entered:selected=0;sibling=none;records=1");
    kani::cover!(bCase00 && iCodepointIndex == 12, "cancel-case-00-comparison-index-12-entered");
    kani::cover!(bCase00 && iFieldIndex == 0, "cancel-case-00-field-index-0-entered");
    kani::cover!(bCase00 && iFieldIndex == 1, "cancel-case-00-field-index-1-entered");
    kani::cover!(bCase00 && iFieldIndex == 2, "cancel-case-00-field-index-2-entered");
    kani::cover!(bCase00 && iFieldIndex == 3, "cancel-case-00-field-index-3-entered");
    kani::cover!(bCase00 && iFieldIndex == 4, "cancel-case-00-field-index-4-entered");
    kani::cover!(bCase00 && iFieldIndex == 5, "cancel-case-00-field-index-5-entered");
    kani::cover!(bCase00 && iFieldIndex == 6, "cancel-case-00-field-index-6-entered");

    let bCase01 = listOperations.len() == 1 && listOperations[0].frecordReadState() == RecordState::InFlight
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97];
    kani::cover!(bCase01, "cancel-case-01-entered:selected=1;sibling=none;records=1");
    kani::cover!(bCase01 && iCodepointIndex == 12, "cancel-case-01-comparison-index-12-entered");
    kani::cover!(bCase01 && iFieldIndex == 0, "cancel-case-01-field-index-0-entered");
    kani::cover!(bCase01 && iFieldIndex == 1, "cancel-case-01-field-index-1-entered");
    kani::cover!(bCase01 && iFieldIndex == 2, "cancel-case-01-field-index-2-entered");
    kani::cover!(bCase01 && iFieldIndex == 3, "cancel-case-01-field-index-3-entered");
    kani::cover!(bCase01 && iFieldIndex == 4, "cancel-case-01-field-index-4-entered");
    kani::cover!(bCase01 && iFieldIndex == 5, "cancel-case-01-field-index-5-entered");
    kani::cover!(bCase01 && iFieldIndex == 6, "cancel-case-01-field-index-6-entered");

    let bCase02 = listOperations.len() == 1 && listOperations[0].frecordReadState() == RecordState::CancelRequested
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97];
    kani::cover!(bCase02, "cancel-case-02-entered:selected=2;sibling=none;records=1");
    kani::cover!(bCase02 && iCodepointIndex == 12, "cancel-case-02-comparison-index-12-entered");
    kani::cover!(bCase02 && iFieldIndex == 0, "cancel-case-02-field-index-0-entered");
    kani::cover!(bCase02 && iFieldIndex == 1, "cancel-case-02-field-index-1-entered");
    kani::cover!(bCase02 && iFieldIndex == 2, "cancel-case-02-field-index-2-entered");
    kani::cover!(bCase02 && iFieldIndex == 3, "cancel-case-02-field-index-3-entered");
    kani::cover!(bCase02 && iFieldIndex == 4, "cancel-case-02-field-index-4-entered");
    kani::cover!(bCase02 && iFieldIndex == 5, "cancel-case-02-field-index-5-entered");
    kani::cover!(bCase02 && iFieldIndex == 6, "cancel-case-02-field-index-6-entered");

    let bCase03 = listOperations.len() == 1 && listOperations[0].frecordReadState() == RecordState::NeedsReconciliation
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97];
    kani::cover!(bCase03, "cancel-case-03-entered:selected=3;sibling=none;records=1");
    kani::cover!(bCase03 && iCodepointIndex == 12, "cancel-case-03-comparison-index-12-entered");
    kani::cover!(bCase03 && iFieldIndex == 0, "cancel-case-03-field-index-0-entered");
    kani::cover!(bCase03 && iFieldIndex == 1, "cancel-case-03-field-index-1-entered");
    kani::cover!(bCase03 && iFieldIndex == 2, "cancel-case-03-field-index-2-entered");
    kani::cover!(bCase03 && iFieldIndex == 3, "cancel-case-03-field-index-3-entered");
    kani::cover!(bCase03 && iFieldIndex == 4, "cancel-case-03-field-index-4-entered");
    kani::cover!(bCase03 && iFieldIndex == 5, "cancel-case-03-field-index-5-entered");
    kani::cover!(bCase03 && iFieldIndex == 6, "cancel-case-03-field-index-6-entered");

    let bCase04 = listOperations.len() == 2 && listOperations[0].frecordReadState() == RecordState::Prepared
        && listOperations[1].frecordReadState() == RecordState::Prepared
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97]
        && listOperations[1].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [98];
    kani::cover!(bCase04, "cancel-case-04-entered:selected=0;sibling=0;records=2");
    kani::cover!(bCase04 && iCodepointIndex == 12, "cancel-case-04-comparison-index-12-entered");
    kani::cover!(bCase04 && iFieldIndex == 0, "cancel-case-04-field-index-0-entered");
    kani::cover!(bCase04 && iFieldIndex == 1, "cancel-case-04-field-index-1-entered");
    kani::cover!(bCase04 && iFieldIndex == 2, "cancel-case-04-field-index-2-entered");
    kani::cover!(bCase04 && iFieldIndex == 3, "cancel-case-04-field-index-3-entered");
    kani::cover!(bCase04 && iFieldIndex == 4, "cancel-case-04-field-index-4-entered");
    kani::cover!(bCase04 && iFieldIndex == 5, "cancel-case-04-field-index-5-entered");
    kani::cover!(bCase04 && iFieldIndex == 6, "cancel-case-04-field-index-6-entered");

    let bCase05 = listOperations.len() == 2 && listOperations[0].frecordReadState() == RecordState::Prepared
        && listOperations[1].frecordReadState() == RecordState::InFlight
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97]
        && listOperations[1].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [98];
    kani::cover!(bCase05, "cancel-case-05-entered:selected=0;sibling=1;records=2");
    kani::cover!(bCase05 && iCodepointIndex == 12, "cancel-case-05-comparison-index-12-entered");
    kani::cover!(bCase05 && iFieldIndex == 0, "cancel-case-05-field-index-0-entered");
    kani::cover!(bCase05 && iFieldIndex == 1, "cancel-case-05-field-index-1-entered");
    kani::cover!(bCase05 && iFieldIndex == 2, "cancel-case-05-field-index-2-entered");
    kani::cover!(bCase05 && iFieldIndex == 3, "cancel-case-05-field-index-3-entered");
    kani::cover!(bCase05 && iFieldIndex == 4, "cancel-case-05-field-index-4-entered");
    kani::cover!(bCase05 && iFieldIndex == 5, "cancel-case-05-field-index-5-entered");
    kani::cover!(bCase05 && iFieldIndex == 6, "cancel-case-05-field-index-6-entered");

    let bCase06 = listOperations.len() == 2 && listOperations[0].frecordReadState() == RecordState::Prepared
        && listOperations[1].frecordReadState() == RecordState::CancelRequested
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97]
        && listOperations[1].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [98];
    kani::cover!(bCase06, "cancel-case-06-entered:selected=0;sibling=2;records=2");
    kani::cover!(bCase06 && iCodepointIndex == 12, "cancel-case-06-comparison-index-12-entered");
    kani::cover!(bCase06 && iFieldIndex == 0, "cancel-case-06-field-index-0-entered");
    kani::cover!(bCase06 && iFieldIndex == 1, "cancel-case-06-field-index-1-entered");
    kani::cover!(bCase06 && iFieldIndex == 2, "cancel-case-06-field-index-2-entered");
    kani::cover!(bCase06 && iFieldIndex == 3, "cancel-case-06-field-index-3-entered");
    kani::cover!(bCase06 && iFieldIndex == 4, "cancel-case-06-field-index-4-entered");
    kani::cover!(bCase06 && iFieldIndex == 5, "cancel-case-06-field-index-5-entered");
    kani::cover!(bCase06 && iFieldIndex == 6, "cancel-case-06-field-index-6-entered");

    let bCase07 = listOperations.len() == 2 && listOperations[0].frecordReadState() == RecordState::Prepared
        && listOperations[1].frecordReadState() == RecordState::NeedsReconciliation
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97]
        && listOperations[1].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [98];
    kani::cover!(bCase07, "cancel-case-07-entered:selected=0;sibling=3;records=2");
    kani::cover!(bCase07 && iCodepointIndex == 12, "cancel-case-07-comparison-index-12-entered");
    kani::cover!(bCase07 && iFieldIndex == 0, "cancel-case-07-field-index-0-entered");
    kani::cover!(bCase07 && iFieldIndex == 1, "cancel-case-07-field-index-1-entered");
    kani::cover!(bCase07 && iFieldIndex == 2, "cancel-case-07-field-index-2-entered");
    kani::cover!(bCase07 && iFieldIndex == 3, "cancel-case-07-field-index-3-entered");
    kani::cover!(bCase07 && iFieldIndex == 4, "cancel-case-07-field-index-4-entered");
    kani::cover!(bCase07 && iFieldIndex == 5, "cancel-case-07-field-index-5-entered");
    kani::cover!(bCase07 && iFieldIndex == 6, "cancel-case-07-field-index-6-entered");

    let bCase08 = listOperations.len() == 2 && listOperations[0].frecordReadState() == RecordState::InFlight
        && listOperations[1].frecordReadState() == RecordState::Prepared
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97]
        && listOperations[1].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [98];
    kani::cover!(bCase08, "cancel-case-08-entered:selected=1;sibling=0;records=2");
    kani::cover!(bCase08 && iCodepointIndex == 12, "cancel-case-08-comparison-index-12-entered");
    kani::cover!(bCase08 && iFieldIndex == 0, "cancel-case-08-field-index-0-entered");
    kani::cover!(bCase08 && iFieldIndex == 1, "cancel-case-08-field-index-1-entered");
    kani::cover!(bCase08 && iFieldIndex == 2, "cancel-case-08-field-index-2-entered");
    kani::cover!(bCase08 && iFieldIndex == 3, "cancel-case-08-field-index-3-entered");
    kani::cover!(bCase08 && iFieldIndex == 4, "cancel-case-08-field-index-4-entered");
    kani::cover!(bCase08 && iFieldIndex == 5, "cancel-case-08-field-index-5-entered");
    kani::cover!(bCase08 && iFieldIndex == 6, "cancel-case-08-field-index-6-entered");

    let bCase09 = listOperations.len() == 2 && listOperations[0].frecordReadState() == RecordState::InFlight
        && listOperations[1].frecordReadState() == RecordState::InFlight
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97]
        && listOperations[1].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [98];
    kani::cover!(bCase09, "cancel-case-09-entered:selected=1;sibling=1;records=2");
    kani::cover!(bCase09 && iCodepointIndex == 12, "cancel-case-09-comparison-index-12-entered");
    kani::cover!(bCase09 && iFieldIndex == 0, "cancel-case-09-field-index-0-entered");
    kani::cover!(bCase09 && iFieldIndex == 1, "cancel-case-09-field-index-1-entered");
    kani::cover!(bCase09 && iFieldIndex == 2, "cancel-case-09-field-index-2-entered");
    kani::cover!(bCase09 && iFieldIndex == 3, "cancel-case-09-field-index-3-entered");
    kani::cover!(bCase09 && iFieldIndex == 4, "cancel-case-09-field-index-4-entered");
    kani::cover!(bCase09 && iFieldIndex == 5, "cancel-case-09-field-index-5-entered");
    kani::cover!(bCase09 && iFieldIndex == 6, "cancel-case-09-field-index-6-entered");

    let bCase10 = listOperations.len() == 2 && listOperations[0].frecordReadState() == RecordState::InFlight
        && listOperations[1].frecordReadState() == RecordState::CancelRequested
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97]
        && listOperations[1].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [98];
    kani::cover!(bCase10, "cancel-case-10-entered:selected=1;sibling=2;records=2");
    kani::cover!(bCase10 && iCodepointIndex == 12, "cancel-case-10-comparison-index-12-entered");
    kani::cover!(bCase10 && iFieldIndex == 0, "cancel-case-10-field-index-0-entered");
    kani::cover!(bCase10 && iFieldIndex == 1, "cancel-case-10-field-index-1-entered");
    kani::cover!(bCase10 && iFieldIndex == 2, "cancel-case-10-field-index-2-entered");
    kani::cover!(bCase10 && iFieldIndex == 3, "cancel-case-10-field-index-3-entered");
    kani::cover!(bCase10 && iFieldIndex == 4, "cancel-case-10-field-index-4-entered");
    kani::cover!(bCase10 && iFieldIndex == 5, "cancel-case-10-field-index-5-entered");
    kani::cover!(bCase10 && iFieldIndex == 6, "cancel-case-10-field-index-6-entered");

    let bCase11 = listOperations.len() == 2 && listOperations[0].frecordReadState() == RecordState::InFlight
        && listOperations[1].frecordReadState() == RecordState::NeedsReconciliation
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97]
        && listOperations[1].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [98];
    kani::cover!(bCase11, "cancel-case-11-entered:selected=1;sibling=3;records=2");
    kani::cover!(bCase11 && iCodepointIndex == 12, "cancel-case-11-comparison-index-12-entered");
    kani::cover!(bCase11 && iFieldIndex == 0, "cancel-case-11-field-index-0-entered");
    kani::cover!(bCase11 && iFieldIndex == 1, "cancel-case-11-field-index-1-entered");
    kani::cover!(bCase11 && iFieldIndex == 2, "cancel-case-11-field-index-2-entered");
    kani::cover!(bCase11 && iFieldIndex == 3, "cancel-case-11-field-index-3-entered");
    kani::cover!(bCase11 && iFieldIndex == 4, "cancel-case-11-field-index-4-entered");
    kani::cover!(bCase11 && iFieldIndex == 5, "cancel-case-11-field-index-5-entered");
    kani::cover!(bCase11 && iFieldIndex == 6, "cancel-case-11-field-index-6-entered");

    let bCase12 = listOperations.len() == 2 && listOperations[0].frecordReadState() == RecordState::CancelRequested
        && listOperations[1].frecordReadState() == RecordState::Prepared
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97]
        && listOperations[1].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [98];
    kani::cover!(bCase12, "cancel-case-12-entered:selected=2;sibling=0;records=2");
    kani::cover!(bCase12 && iCodepointIndex == 12, "cancel-case-12-comparison-index-12-entered");
    kani::cover!(bCase12 && iFieldIndex == 0, "cancel-case-12-field-index-0-entered");
    kani::cover!(bCase12 && iFieldIndex == 1, "cancel-case-12-field-index-1-entered");
    kani::cover!(bCase12 && iFieldIndex == 2, "cancel-case-12-field-index-2-entered");
    kani::cover!(bCase12 && iFieldIndex == 3, "cancel-case-12-field-index-3-entered");
    kani::cover!(bCase12 && iFieldIndex == 4, "cancel-case-12-field-index-4-entered");
    kani::cover!(bCase12 && iFieldIndex == 5, "cancel-case-12-field-index-5-entered");
    kani::cover!(bCase12 && iFieldIndex == 6, "cancel-case-12-field-index-6-entered");

    let bCase13 = listOperations.len() == 2 && listOperations[0].frecordReadState() == RecordState::CancelRequested
        && listOperations[1].frecordReadState() == RecordState::InFlight
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97]
        && listOperations[1].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [98];
    kani::cover!(bCase13, "cancel-case-13-entered:selected=2;sibling=1;records=2");
    kani::cover!(bCase13 && iCodepointIndex == 12, "cancel-case-13-comparison-index-12-entered");
    kani::cover!(bCase13 && iFieldIndex == 0, "cancel-case-13-field-index-0-entered");
    kani::cover!(bCase13 && iFieldIndex == 1, "cancel-case-13-field-index-1-entered");
    kani::cover!(bCase13 && iFieldIndex == 2, "cancel-case-13-field-index-2-entered");
    kani::cover!(bCase13 && iFieldIndex == 3, "cancel-case-13-field-index-3-entered");
    kani::cover!(bCase13 && iFieldIndex == 4, "cancel-case-13-field-index-4-entered");
    kani::cover!(bCase13 && iFieldIndex == 5, "cancel-case-13-field-index-5-entered");
    kani::cover!(bCase13 && iFieldIndex == 6, "cancel-case-13-field-index-6-entered");

    let bCase14 = listOperations.len() == 2 && listOperations[0].frecordReadState() == RecordState::CancelRequested
        && listOperations[1].frecordReadState() == RecordState::CancelRequested
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97]
        && listOperations[1].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [98];
    kani::cover!(bCase14, "cancel-case-14-entered:selected=2;sibling=2;records=2");
    kani::cover!(bCase14 && iCodepointIndex == 12, "cancel-case-14-comparison-index-12-entered");
    kani::cover!(bCase14 && iFieldIndex == 0, "cancel-case-14-field-index-0-entered");
    kani::cover!(bCase14 && iFieldIndex == 1, "cancel-case-14-field-index-1-entered");
    kani::cover!(bCase14 && iFieldIndex == 2, "cancel-case-14-field-index-2-entered");
    kani::cover!(bCase14 && iFieldIndex == 3, "cancel-case-14-field-index-3-entered");
    kani::cover!(bCase14 && iFieldIndex == 4, "cancel-case-14-field-index-4-entered");
    kani::cover!(bCase14 && iFieldIndex == 5, "cancel-case-14-field-index-5-entered");
    kani::cover!(bCase14 && iFieldIndex == 6, "cancel-case-14-field-index-6-entered");

    let bCase15 = listOperations.len() == 2 && listOperations[0].frecordReadState() == RecordState::CancelRequested
        && listOperations[1].frecordReadState() == RecordState::NeedsReconciliation
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97]
        && listOperations[1].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [98];
    kani::cover!(bCase15, "cancel-case-15-entered:selected=2;sibling=3;records=2");
    kani::cover!(bCase15 && iCodepointIndex == 12, "cancel-case-15-comparison-index-12-entered");
    kani::cover!(bCase15 && iFieldIndex == 0, "cancel-case-15-field-index-0-entered");
    kani::cover!(bCase15 && iFieldIndex == 1, "cancel-case-15-field-index-1-entered");
    kani::cover!(bCase15 && iFieldIndex == 2, "cancel-case-15-field-index-2-entered");
    kani::cover!(bCase15 && iFieldIndex == 3, "cancel-case-15-field-index-3-entered");
    kani::cover!(bCase15 && iFieldIndex == 4, "cancel-case-15-field-index-4-entered");
    kani::cover!(bCase15 && iFieldIndex == 5, "cancel-case-15-field-index-5-entered");
    kani::cover!(bCase15 && iFieldIndex == 6, "cancel-case-15-field-index-6-entered");

    let bCase16 = listOperations.len() == 2 && listOperations[0].frecordReadState() == RecordState::NeedsReconciliation
        && listOperations[1].frecordReadState() == RecordState::Prepared
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97]
        && listOperations[1].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [98];
    kani::cover!(bCase16, "cancel-case-16-entered:selected=3;sibling=0;records=2");
    kani::cover!(bCase16 && iCodepointIndex == 12, "cancel-case-16-comparison-index-12-entered");
    kani::cover!(bCase16 && iFieldIndex == 0, "cancel-case-16-field-index-0-entered");
    kani::cover!(bCase16 && iFieldIndex == 1, "cancel-case-16-field-index-1-entered");
    kani::cover!(bCase16 && iFieldIndex == 2, "cancel-case-16-field-index-2-entered");
    kani::cover!(bCase16 && iFieldIndex == 3, "cancel-case-16-field-index-3-entered");
    kani::cover!(bCase16 && iFieldIndex == 4, "cancel-case-16-field-index-4-entered");
    kani::cover!(bCase16 && iFieldIndex == 5, "cancel-case-16-field-index-5-entered");
    kani::cover!(bCase16 && iFieldIndex == 6, "cancel-case-16-field-index-6-entered");

    let bCase17 = listOperations.len() == 2 && listOperations[0].frecordReadState() == RecordState::NeedsReconciliation
        && listOperations[1].frecordReadState() == RecordState::InFlight
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97]
        && listOperations[1].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [98];
    kani::cover!(bCase17, "cancel-case-17-entered:selected=3;sibling=1;records=2");
    kani::cover!(bCase17 && iCodepointIndex == 12, "cancel-case-17-comparison-index-12-entered");
    kani::cover!(bCase17 && iFieldIndex == 0, "cancel-case-17-field-index-0-entered");
    kani::cover!(bCase17 && iFieldIndex == 1, "cancel-case-17-field-index-1-entered");
    kani::cover!(bCase17 && iFieldIndex == 2, "cancel-case-17-field-index-2-entered");
    kani::cover!(bCase17 && iFieldIndex == 3, "cancel-case-17-field-index-3-entered");
    kani::cover!(bCase17 && iFieldIndex == 4, "cancel-case-17-field-index-4-entered");
    kani::cover!(bCase17 && iFieldIndex == 5, "cancel-case-17-field-index-5-entered");
    kani::cover!(bCase17 && iFieldIndex == 6, "cancel-case-17-field-index-6-entered");

    let bCase18 = listOperations.len() == 2 && listOperations[0].frecordReadState() == RecordState::NeedsReconciliation
        && listOperations[1].frecordReadState() == RecordState::CancelRequested
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97]
        && listOperations[1].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [98];
    kani::cover!(bCase18, "cancel-case-18-entered:selected=3;sibling=2;records=2");
    kani::cover!(bCase18 && iCodepointIndex == 12, "cancel-case-18-comparison-index-12-entered");
    kani::cover!(bCase18 && iFieldIndex == 0, "cancel-case-18-field-index-0-entered");
    kani::cover!(bCase18 && iFieldIndex == 1, "cancel-case-18-field-index-1-entered");
    kani::cover!(bCase18 && iFieldIndex == 2, "cancel-case-18-field-index-2-entered");
    kani::cover!(bCase18 && iFieldIndex == 3, "cancel-case-18-field-index-3-entered");
    kani::cover!(bCase18 && iFieldIndex == 4, "cancel-case-18-field-index-4-entered");
    kani::cover!(bCase18 && iFieldIndex == 5, "cancel-case-18-field-index-5-entered");
    kani::cover!(bCase18 && iFieldIndex == 6, "cancel-case-18-field-index-6-entered");

    let bCase19 = listOperations.len() == 2 && listOperations[0].frecordReadState() == RecordState::NeedsReconciliation
        && listOperations[1].frecordReadState() == RecordState::NeedsReconciliation
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97]
        && listOperations[1].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [98];
    kani::cover!(bCase19, "cancel-case-19-entered:selected=3;sibling=3;records=2");
    kani::cover!(bCase19 && iCodepointIndex == 12, "cancel-case-19-comparison-index-12-entered");
    kani::cover!(bCase19 && iFieldIndex == 0, "cancel-case-19-field-index-0-entered");
    kani::cover!(bCase19 && iFieldIndex == 1, "cancel-case-19-field-index-1-entered");
    kani::cover!(bCase19 && iFieldIndex == 2, "cancel-case-19-field-index-2-entered");
    kani::cover!(bCase19 && iFieldIndex == 3, "cancel-case-19-field-index-3-entered");
    kani::cover!(bCase19 && iFieldIndex == 4, "cancel-case-19-field-index-4-entered");
    kani::cover!(bCase19 && iFieldIndex == 5, "cancel-case-19-field-index-5-entered");
    kani::cover!(bCase19 && iFieldIndex == 6, "cancel-case-19-field-index-6-entered");
}

#[kani::proof]
#[kani::unwind(16)]
fn fnCancelBaselineUniversal() {
    let iRawContext: u8 = kani::any();
    let iContext = if iRawContext < 20 { iRawContext } else { 19 };
    kani::assert(iContext < 20, "cancel-context-domain-complete");
    let (recordState, recordSiblingState, bIncludeSibling) = ftReadUniversalProofContext(iContext);
    let iCodepointIndex: u8 = kani::any();
    let iFieldIndex: u8 = kani::any();
    let iObservedRecords = fiProveCancelContext::<true, true>(
        recordState, recordSiblingState, bIncludeSibling,
        usize::from(iCodepointIndex), usize::from(iFieldIndex),
    );
    kani::assert(iContext != 0 || iObservedRecords == 1, "cancel-case-00-preserved");
    kani::assert(iContext != 1 || iObservedRecords == 1, "cancel-case-01-preserved");
    kani::assert(iContext != 2 || iObservedRecords == 1, "cancel-case-02-preserved");
    kani::assert(iContext != 3 || iObservedRecords == 1, "cancel-case-03-preserved");
    kani::assert(iContext != 4 || iObservedRecords == 2, "cancel-case-04-preserved");
    kani::assert(iContext != 5 || iObservedRecords == 2, "cancel-case-05-preserved");
    kani::assert(iContext != 6 || iObservedRecords == 2, "cancel-case-06-preserved");
    kani::assert(iContext != 7 || iObservedRecords == 2, "cancel-case-07-preserved");
    kani::assert(iContext != 8 || iObservedRecords == 2, "cancel-case-08-preserved");
    kani::assert(iContext != 9 || iObservedRecords == 2, "cancel-case-09-preserved");
    kani::assert(iContext != 10 || iObservedRecords == 2, "cancel-case-10-preserved");
    kani::assert(iContext != 11 || iObservedRecords == 2, "cancel-case-11-preserved");
    kani::assert(iContext != 12 || iObservedRecords == 2, "cancel-case-12-preserved");
    kani::assert(iContext != 13 || iObservedRecords == 2, "cancel-case-13-preserved");
    kani::assert(iContext != 14 || iObservedRecords == 2, "cancel-case-14-preserved");
    kani::assert(iContext != 15 || iObservedRecords == 2, "cancel-case-15-preserved");
    kani::assert(iContext != 16 || iObservedRecords == 2, "cancel-case-16-preserved");
    kani::assert(iContext != 17 || iObservedRecords == 2, "cancel-case-17-preserved");
    kani::assert(iContext != 18 || iObservedRecords == 2, "cancel-case-18-preserved");
    kani::assert(iContext != 19 || iObservedRecords == 2, "cancel-case-19-preserved");
}

fn fnRequireGroupZeroContextCovers(journalOriginal: &JournalV1, iCodepointIndex: usize, iFieldIndex: usize) {
    let listOperations = journalOriginal.flistBorrowOperations();
    let bCase00 = listOperations.len() == 1 && listOperations[0].frecordReadState() == RecordState::Prepared
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97];
    kani::cover!(bCase00, "cancel-case-00-entered:selected=0;sibling=none;records=1");
    kani::cover!(bCase00 && iCodepointIndex == 12, "cancel-case-00-comparison-index-12-entered");
    kani::cover!(bCase00 && iFieldIndex == 0, "cancel-case-00-field-index-0-entered");
    kani::cover!(bCase00 && iFieldIndex == 1, "cancel-case-00-field-index-1-entered");
    kani::cover!(bCase00 && iFieldIndex == 2, "cancel-case-00-field-index-2-entered");
    kani::cover!(bCase00 && iFieldIndex == 3, "cancel-case-00-field-index-3-entered");
    kani::cover!(bCase00 && iFieldIndex == 4, "cancel-case-00-field-index-4-entered");
    kani::cover!(bCase00 && iFieldIndex == 5, "cancel-case-00-field-index-5-entered");
    kani::cover!(bCase00 && iFieldIndex == 6, "cancel-case-00-field-index-6-entered");

    let bCase04 = listOperations.len() == 2 && listOperations[0].frecordReadState() == RecordState::Prepared
        && listOperations[1].frecordReadState() == RecordState::Prepared
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97]
        && listOperations[1].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [98];
    kani::cover!(bCase04, "cancel-case-04-entered:selected=0;sibling=0;records=2");
    kani::cover!(bCase04 && iCodepointIndex == 12, "cancel-case-04-comparison-index-12-entered");
    kani::cover!(bCase04 && iFieldIndex == 0, "cancel-case-04-field-index-0-entered");
    kani::cover!(bCase04 && iFieldIndex == 1, "cancel-case-04-field-index-1-entered");
    kani::cover!(bCase04 && iFieldIndex == 2, "cancel-case-04-field-index-2-entered");
    kani::cover!(bCase04 && iFieldIndex == 3, "cancel-case-04-field-index-3-entered");
    kani::cover!(bCase04 && iFieldIndex == 4, "cancel-case-04-field-index-4-entered");
    kani::cover!(bCase04 && iFieldIndex == 5, "cancel-case-04-field-index-5-entered");
    kani::cover!(bCase04 && iFieldIndex == 6, "cancel-case-04-field-index-6-entered");

    let bCase08 = listOperations.len() == 2 && listOperations[0].frecordReadState() == RecordState::InFlight
        && listOperations[1].frecordReadState() == RecordState::Prepared
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97]
        && listOperations[1].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [98];
    kani::cover!(bCase08, "cancel-case-08-entered:selected=1;sibling=0;records=2");
    kani::cover!(bCase08 && iCodepointIndex == 12, "cancel-case-08-comparison-index-12-entered");
    kani::cover!(bCase08 && iFieldIndex == 0, "cancel-case-08-field-index-0-entered");
    kani::cover!(bCase08 && iFieldIndex == 1, "cancel-case-08-field-index-1-entered");
    kani::cover!(bCase08 && iFieldIndex == 2, "cancel-case-08-field-index-2-entered");
    kani::cover!(bCase08 && iFieldIndex == 3, "cancel-case-08-field-index-3-entered");
    kani::cover!(bCase08 && iFieldIndex == 4, "cancel-case-08-field-index-4-entered");
    kani::cover!(bCase08 && iFieldIndex == 5, "cancel-case-08-field-index-5-entered");
    kani::cover!(bCase08 && iFieldIndex == 6, "cancel-case-08-field-index-6-entered");

    let bCase12 = listOperations.len() == 2 && listOperations[0].frecordReadState() == RecordState::CancelRequested
        && listOperations[1].frecordReadState() == RecordState::Prepared
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97]
        && listOperations[1].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [98];
    kani::cover!(bCase12, "cancel-case-12-entered:selected=2;sibling=0;records=2");
    kani::cover!(bCase12 && iCodepointIndex == 12, "cancel-case-12-comparison-index-12-entered");
    kani::cover!(bCase12 && iFieldIndex == 0, "cancel-case-12-field-index-0-entered");
    kani::cover!(bCase12 && iFieldIndex == 1, "cancel-case-12-field-index-1-entered");
    kani::cover!(bCase12 && iFieldIndex == 2, "cancel-case-12-field-index-2-entered");
    kani::cover!(bCase12 && iFieldIndex == 3, "cancel-case-12-field-index-3-entered");
    kani::cover!(bCase12 && iFieldIndex == 4, "cancel-case-12-field-index-4-entered");
    kani::cover!(bCase12 && iFieldIndex == 5, "cancel-case-12-field-index-5-entered");
    kani::cover!(bCase12 && iFieldIndex == 6, "cancel-case-12-field-index-6-entered");

    let bCase16 = listOperations.len() == 2 && listOperations[0].frecordReadState() == RecordState::NeedsReconciliation
        && listOperations[1].frecordReadState() == RecordState::Prepared
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97]
        && listOperations[1].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [98];
    kani::cover!(bCase16, "cancel-case-16-entered:selected=3;sibling=0;records=2");
    kani::cover!(bCase16 && iCodepointIndex == 12, "cancel-case-16-comparison-index-12-entered");
    kani::cover!(bCase16 && iFieldIndex == 0, "cancel-case-16-field-index-0-entered");
    kani::cover!(bCase16 && iFieldIndex == 1, "cancel-case-16-field-index-1-entered");
    kani::cover!(bCase16 && iFieldIndex == 2, "cancel-case-16-field-index-2-entered");
    kani::cover!(bCase16 && iFieldIndex == 3, "cancel-case-16-field-index-3-entered");
    kani::cover!(bCase16 && iFieldIndex == 4, "cancel-case-16-field-index-4-entered");
    kani::cover!(bCase16 && iFieldIndex == 5, "cancel-case-16-field-index-5-entered");
    kani::cover!(bCase16 && iFieldIndex == 6, "cancel-case-16-field-index-6-entered");
}

#[kani::proof]
#[kani::unwind(16)]
fn fnCancelBaselineGroupZero() {
    let iRawContext: u8 = kani::any();
    let iLocalContext = if iRawContext < 5 { iRawContext } else { 4 };
    let iContext = match iLocalContext {
        0 => 0,
        1 => 4,
        2 => 8,
        3 => 12,
        _ => 16,
    };
    kani::assert(iLocalContext < 5 && iContext < 20, "cancel-context-domain-complete");
    let iCodepointIndex: u8 = kani::any();
    let iFieldIndex: u8 = kani::any();
    let iObservedRecords = match iLocalContext {
        0 => fiProveObservedCancelContext::<true, true>(
            RecordState::Prepared, RecordState::Prepared, false,
            usize::from(iCodepointIndex), usize::from(iFieldIndex),
            fnRequireGroupZeroContextCovers,
        ),
        1 => fiProveObservedCancelContext::<true, true>(
            RecordState::Prepared, RecordState::Prepared, true,
            usize::from(iCodepointIndex), usize::from(iFieldIndex),
            fnRequireGroupZeroContextCovers,
        ),
        2 => fiProveObservedCancelContext::<true, true>(
            RecordState::InFlight, RecordState::Prepared, true,
            usize::from(iCodepointIndex), usize::from(iFieldIndex),
            fnRequireGroupZeroContextCovers,
        ),
        3 => fiProveObservedCancelContext::<true, true>(
            RecordState::CancelRequested, RecordState::Prepared, true,
            usize::from(iCodepointIndex), usize::from(iFieldIndex),
            fnRequireGroupZeroContextCovers,
        ),
        _ => fiProveObservedCancelContext::<true, true>(
            RecordState::NeedsReconciliation, RecordState::Prepared, true,
            usize::from(iCodepointIndex), usize::from(iFieldIndex),
            fnRequireGroupZeroContextCovers,
        ),
    };
    kani::assert(iContext != 0 || iObservedRecords == 1, "cancel-case-00-preserved");
    kani::assert(iContext != 4 || iObservedRecords == 2, "cancel-case-04-preserved");
    kani::assert(iContext != 8 || iObservedRecords == 2, "cancel-case-08-preserved");
    kani::assert(iContext != 12 || iObservedRecords == 2, "cancel-case-12-preserved");
    kani::assert(iContext != 16 || iObservedRecords == 2, "cancel-case-16-preserved");
}

fn fnRequireGroupOneContextCovers(journalOriginal: &JournalV1, iCodepointIndex: usize, iFieldIndex: usize) {
    let listOperations = journalOriginal.flistBorrowOperations();
    let bCase01 = listOperations.len() == 1 && listOperations[0].frecordReadState() == RecordState::InFlight
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97];
    kani::cover!(bCase01, "cancel-case-01-entered:selected=1;sibling=none;records=1");
    kani::cover!(bCase01 && iCodepointIndex == 12, "cancel-case-01-comparison-index-12-entered");
    kani::cover!(bCase01 && iFieldIndex == 0, "cancel-case-01-field-index-0-entered");
    kani::cover!(bCase01 && iFieldIndex == 1, "cancel-case-01-field-index-1-entered");
    kani::cover!(bCase01 && iFieldIndex == 2, "cancel-case-01-field-index-2-entered");
    kani::cover!(bCase01 && iFieldIndex == 3, "cancel-case-01-field-index-3-entered");
    kani::cover!(bCase01 && iFieldIndex == 4, "cancel-case-01-field-index-4-entered");
    kani::cover!(bCase01 && iFieldIndex == 5, "cancel-case-01-field-index-5-entered");
    kani::cover!(bCase01 && iFieldIndex == 6, "cancel-case-01-field-index-6-entered");

    let bCase05 = listOperations.len() == 2 && listOperations[0].frecordReadState() == RecordState::Prepared
        && listOperations[1].frecordReadState() == RecordState::InFlight
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97]
        && listOperations[1].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [98];
    kani::cover!(bCase05, "cancel-case-05-entered:selected=0;sibling=1;records=2");
    kani::cover!(bCase05 && iCodepointIndex == 12, "cancel-case-05-comparison-index-12-entered");
    kani::cover!(bCase05 && iFieldIndex == 0, "cancel-case-05-field-index-0-entered");
    kani::cover!(bCase05 && iFieldIndex == 1, "cancel-case-05-field-index-1-entered");
    kani::cover!(bCase05 && iFieldIndex == 2, "cancel-case-05-field-index-2-entered");
    kani::cover!(bCase05 && iFieldIndex == 3, "cancel-case-05-field-index-3-entered");
    kani::cover!(bCase05 && iFieldIndex == 4, "cancel-case-05-field-index-4-entered");
    kani::cover!(bCase05 && iFieldIndex == 5, "cancel-case-05-field-index-5-entered");
    kani::cover!(bCase05 && iFieldIndex == 6, "cancel-case-05-field-index-6-entered");

    let bCase09 = listOperations.len() == 2 && listOperations[0].frecordReadState() == RecordState::InFlight
        && listOperations[1].frecordReadState() == RecordState::InFlight
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97]
        && listOperations[1].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [98];
    kani::cover!(bCase09, "cancel-case-09-entered:selected=1;sibling=1;records=2");
    kani::cover!(bCase09 && iCodepointIndex == 12, "cancel-case-09-comparison-index-12-entered");
    kani::cover!(bCase09 && iFieldIndex == 0, "cancel-case-09-field-index-0-entered");
    kani::cover!(bCase09 && iFieldIndex == 1, "cancel-case-09-field-index-1-entered");
    kani::cover!(bCase09 && iFieldIndex == 2, "cancel-case-09-field-index-2-entered");
    kani::cover!(bCase09 && iFieldIndex == 3, "cancel-case-09-field-index-3-entered");
    kani::cover!(bCase09 && iFieldIndex == 4, "cancel-case-09-field-index-4-entered");
    kani::cover!(bCase09 && iFieldIndex == 5, "cancel-case-09-field-index-5-entered");
    kani::cover!(bCase09 && iFieldIndex == 6, "cancel-case-09-field-index-6-entered");

    let bCase13 = listOperations.len() == 2 && listOperations[0].frecordReadState() == RecordState::CancelRequested
        && listOperations[1].frecordReadState() == RecordState::InFlight
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97]
        && listOperations[1].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [98];
    kani::cover!(bCase13, "cancel-case-13-entered:selected=2;sibling=1;records=2");
    kani::cover!(bCase13 && iCodepointIndex == 12, "cancel-case-13-comparison-index-12-entered");
    kani::cover!(bCase13 && iFieldIndex == 0, "cancel-case-13-field-index-0-entered");
    kani::cover!(bCase13 && iFieldIndex == 1, "cancel-case-13-field-index-1-entered");
    kani::cover!(bCase13 && iFieldIndex == 2, "cancel-case-13-field-index-2-entered");
    kani::cover!(bCase13 && iFieldIndex == 3, "cancel-case-13-field-index-3-entered");
    kani::cover!(bCase13 && iFieldIndex == 4, "cancel-case-13-field-index-4-entered");
    kani::cover!(bCase13 && iFieldIndex == 5, "cancel-case-13-field-index-5-entered");
    kani::cover!(bCase13 && iFieldIndex == 6, "cancel-case-13-field-index-6-entered");

    let bCase17 = listOperations.len() == 2 && listOperations[0].frecordReadState() == RecordState::NeedsReconciliation
        && listOperations[1].frecordReadState() == RecordState::InFlight
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97]
        && listOperations[1].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [98];
    kani::cover!(bCase17, "cancel-case-17-entered:selected=3;sibling=1;records=2");
    kani::cover!(bCase17 && iCodepointIndex == 12, "cancel-case-17-comparison-index-12-entered");
    kani::cover!(bCase17 && iFieldIndex == 0, "cancel-case-17-field-index-0-entered");
    kani::cover!(bCase17 && iFieldIndex == 1, "cancel-case-17-field-index-1-entered");
    kani::cover!(bCase17 && iFieldIndex == 2, "cancel-case-17-field-index-2-entered");
    kani::cover!(bCase17 && iFieldIndex == 3, "cancel-case-17-field-index-3-entered");
    kani::cover!(bCase17 && iFieldIndex == 4, "cancel-case-17-field-index-4-entered");
    kani::cover!(bCase17 && iFieldIndex == 5, "cancel-case-17-field-index-5-entered");
    kani::cover!(bCase17 && iFieldIndex == 6, "cancel-case-17-field-index-6-entered");
}

#[kani::proof]
#[kani::unwind(16)]
fn fnCancelBaselineGroupOne() {
    let iRawContext: u8 = kani::any();
    let iLocalContext = if iRawContext < 5 { iRawContext } else { 4 };
    let iContext = match iLocalContext {
        0 => 1,
        1 => 5,
        2 => 9,
        3 => 13,
        _ => 17,
    };
    kani::assert(iLocalContext < 5 && iContext < 20, "cancel-context-domain-complete");
    let iCodepointIndex: u8 = kani::any();
    let iFieldIndex: u8 = kani::any();
    let iObservedRecords = match iLocalContext {
        0 => fiProveObservedCancelContext::<true, true>(
            RecordState::InFlight, RecordState::Prepared, false,
            usize::from(iCodepointIndex), usize::from(iFieldIndex),
            fnRequireGroupOneContextCovers,
        ),
        1 => fiProveObservedCancelContext::<true, true>(
            RecordState::Prepared, RecordState::InFlight, true,
            usize::from(iCodepointIndex), usize::from(iFieldIndex),
            fnRequireGroupOneContextCovers,
        ),
        2 => fiProveObservedCancelContext::<true, true>(
            RecordState::InFlight, RecordState::InFlight, true,
            usize::from(iCodepointIndex), usize::from(iFieldIndex),
            fnRequireGroupOneContextCovers,
        ),
        3 => fiProveObservedCancelContext::<true, true>(
            RecordState::CancelRequested, RecordState::InFlight, true,
            usize::from(iCodepointIndex), usize::from(iFieldIndex),
            fnRequireGroupOneContextCovers,
        ),
        _ => fiProveObservedCancelContext::<true, true>(
            RecordState::NeedsReconciliation, RecordState::InFlight, true,
            usize::from(iCodepointIndex), usize::from(iFieldIndex),
            fnRequireGroupOneContextCovers,
        ),
    };
    kani::assert(iContext != 1 || iObservedRecords == 1, "cancel-case-01-preserved");
    kani::assert(iContext != 5 || iObservedRecords == 2, "cancel-case-05-preserved");
    kani::assert(iContext != 9 || iObservedRecords == 2, "cancel-case-09-preserved");
    kani::assert(iContext != 13 || iObservedRecords == 2, "cancel-case-13-preserved");
    kani::assert(iContext != 17 || iObservedRecords == 2, "cancel-case-17-preserved");
}

fn fnRequireGroupTwoContextCovers(journalOriginal: &JournalV1, iCodepointIndex: usize, iFieldIndex: usize) {
    let listOperations = journalOriginal.flistBorrowOperations();
    let bCase02 = listOperations.len() == 1 && listOperations[0].frecordReadState() == RecordState::CancelRequested
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97];
    kani::cover!(bCase02, "cancel-case-02-entered:selected=2;sibling=none;records=1");
    kani::cover!(bCase02 && iCodepointIndex == 12, "cancel-case-02-comparison-index-12-entered");
    kani::cover!(bCase02 && iFieldIndex == 0, "cancel-case-02-field-index-0-entered");
    kani::cover!(bCase02 && iFieldIndex == 1, "cancel-case-02-field-index-1-entered");
    kani::cover!(bCase02 && iFieldIndex == 2, "cancel-case-02-field-index-2-entered");
    kani::cover!(bCase02 && iFieldIndex == 3, "cancel-case-02-field-index-3-entered");
    kani::cover!(bCase02 && iFieldIndex == 4, "cancel-case-02-field-index-4-entered");
    kani::cover!(bCase02 && iFieldIndex == 5, "cancel-case-02-field-index-5-entered");
    kani::cover!(bCase02 && iFieldIndex == 6, "cancel-case-02-field-index-6-entered");

    let bCase06 = listOperations.len() == 2 && listOperations[0].frecordReadState() == RecordState::Prepared
        && listOperations[1].frecordReadState() == RecordState::CancelRequested
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97]
        && listOperations[1].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [98];
    kani::cover!(bCase06, "cancel-case-06-entered:selected=0;sibling=2;records=2");
    kani::cover!(bCase06 && iCodepointIndex == 12, "cancel-case-06-comparison-index-12-entered");
    kani::cover!(bCase06 && iFieldIndex == 0, "cancel-case-06-field-index-0-entered");
    kani::cover!(bCase06 && iFieldIndex == 1, "cancel-case-06-field-index-1-entered");
    kani::cover!(bCase06 && iFieldIndex == 2, "cancel-case-06-field-index-2-entered");
    kani::cover!(bCase06 && iFieldIndex == 3, "cancel-case-06-field-index-3-entered");
    kani::cover!(bCase06 && iFieldIndex == 4, "cancel-case-06-field-index-4-entered");
    kani::cover!(bCase06 && iFieldIndex == 5, "cancel-case-06-field-index-5-entered");
    kani::cover!(bCase06 && iFieldIndex == 6, "cancel-case-06-field-index-6-entered");

    let bCase10 = listOperations.len() == 2 && listOperations[0].frecordReadState() == RecordState::InFlight
        && listOperations[1].frecordReadState() == RecordState::CancelRequested
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97]
        && listOperations[1].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [98];
    kani::cover!(bCase10, "cancel-case-10-entered:selected=1;sibling=2;records=2");
    kani::cover!(bCase10 && iCodepointIndex == 12, "cancel-case-10-comparison-index-12-entered");
    kani::cover!(bCase10 && iFieldIndex == 0, "cancel-case-10-field-index-0-entered");
    kani::cover!(bCase10 && iFieldIndex == 1, "cancel-case-10-field-index-1-entered");
    kani::cover!(bCase10 && iFieldIndex == 2, "cancel-case-10-field-index-2-entered");
    kani::cover!(bCase10 && iFieldIndex == 3, "cancel-case-10-field-index-3-entered");
    kani::cover!(bCase10 && iFieldIndex == 4, "cancel-case-10-field-index-4-entered");
    kani::cover!(bCase10 && iFieldIndex == 5, "cancel-case-10-field-index-5-entered");
    kani::cover!(bCase10 && iFieldIndex == 6, "cancel-case-10-field-index-6-entered");

    let bCase14 = listOperations.len() == 2 && listOperations[0].frecordReadState() == RecordState::CancelRequested
        && listOperations[1].frecordReadState() == RecordState::CancelRequested
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97]
        && listOperations[1].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [98];
    kani::cover!(bCase14, "cancel-case-14-entered:selected=2;sibling=2;records=2");
    kani::cover!(bCase14 && iCodepointIndex == 12, "cancel-case-14-comparison-index-12-entered");
    kani::cover!(bCase14 && iFieldIndex == 0, "cancel-case-14-field-index-0-entered");
    kani::cover!(bCase14 && iFieldIndex == 1, "cancel-case-14-field-index-1-entered");
    kani::cover!(bCase14 && iFieldIndex == 2, "cancel-case-14-field-index-2-entered");
    kani::cover!(bCase14 && iFieldIndex == 3, "cancel-case-14-field-index-3-entered");
    kani::cover!(bCase14 && iFieldIndex == 4, "cancel-case-14-field-index-4-entered");
    kani::cover!(bCase14 && iFieldIndex == 5, "cancel-case-14-field-index-5-entered");
    kani::cover!(bCase14 && iFieldIndex == 6, "cancel-case-14-field-index-6-entered");

    let bCase18 = listOperations.len() == 2 && listOperations[0].frecordReadState() == RecordState::NeedsReconciliation
        && listOperations[1].frecordReadState() == RecordState::CancelRequested
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97]
        && listOperations[1].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [98];
    kani::cover!(bCase18, "cancel-case-18-entered:selected=3;sibling=2;records=2");
    kani::cover!(bCase18 && iCodepointIndex == 12, "cancel-case-18-comparison-index-12-entered");
    kani::cover!(bCase18 && iFieldIndex == 0, "cancel-case-18-field-index-0-entered");
    kani::cover!(bCase18 && iFieldIndex == 1, "cancel-case-18-field-index-1-entered");
    kani::cover!(bCase18 && iFieldIndex == 2, "cancel-case-18-field-index-2-entered");
    kani::cover!(bCase18 && iFieldIndex == 3, "cancel-case-18-field-index-3-entered");
    kani::cover!(bCase18 && iFieldIndex == 4, "cancel-case-18-field-index-4-entered");
    kani::cover!(bCase18 && iFieldIndex == 5, "cancel-case-18-field-index-5-entered");
    kani::cover!(bCase18 && iFieldIndex == 6, "cancel-case-18-field-index-6-entered");
}

#[kani::proof]
#[kani::unwind(16)]
fn fnCancelBaselineGroupTwo() {
    let iRawContext: u8 = kani::any();
    let iLocalContext = if iRawContext < 5 { iRawContext } else { 4 };
    let iContext = match iLocalContext {
        0 => 2,
        1 => 6,
        2 => 10,
        3 => 14,
        _ => 18,
    };
    kani::assert(iLocalContext < 5 && iContext < 20, "cancel-context-domain-complete");
    let iCodepointIndex: u8 = kani::any();
    let iFieldIndex: u8 = kani::any();
    let iObservedRecords = match iLocalContext {
        0 => fiProveObservedCancelContext::<true, true>(
            RecordState::CancelRequested, RecordState::Prepared, false,
            usize::from(iCodepointIndex), usize::from(iFieldIndex),
            fnRequireGroupTwoContextCovers,
        ),
        1 => fiProveObservedCancelContext::<true, true>(
            RecordState::Prepared, RecordState::CancelRequested, true,
            usize::from(iCodepointIndex), usize::from(iFieldIndex),
            fnRequireGroupTwoContextCovers,
        ),
        2 => fiProveObservedCancelContext::<true, true>(
            RecordState::InFlight, RecordState::CancelRequested, true,
            usize::from(iCodepointIndex), usize::from(iFieldIndex),
            fnRequireGroupTwoContextCovers,
        ),
        3 => fiProveObservedCancelContext::<true, true>(
            RecordState::CancelRequested, RecordState::CancelRequested, true,
            usize::from(iCodepointIndex), usize::from(iFieldIndex),
            fnRequireGroupTwoContextCovers,
        ),
        _ => fiProveObservedCancelContext::<true, true>(
            RecordState::NeedsReconciliation, RecordState::CancelRequested, true,
            usize::from(iCodepointIndex), usize::from(iFieldIndex),
            fnRequireGroupTwoContextCovers,
        ),
    };
    kani::assert(iContext != 2 || iObservedRecords == 1, "cancel-case-02-preserved");
    kani::assert(iContext != 6 || iObservedRecords == 2, "cancel-case-06-preserved");
    kani::assert(iContext != 10 || iObservedRecords == 2, "cancel-case-10-preserved");
    kani::assert(iContext != 14 || iObservedRecords == 2, "cancel-case-14-preserved");
    kani::assert(iContext != 18 || iObservedRecords == 2, "cancel-case-18-preserved");
}

fn fnRequireGroupThreeContextCovers(journalOriginal: &JournalV1, iCodepointIndex: usize, iFieldIndex: usize) {
    let listOperations = journalOriginal.flistBorrowOperations();
    let bCase03 = listOperations.len() == 1 && listOperations[0].frecordReadState() == RecordState::NeedsReconciliation
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97];
    kani::cover!(bCase03, "cancel-case-03-entered:selected=3;sibling=none;records=1");
    kani::cover!(bCase03 && iCodepointIndex == 12, "cancel-case-03-comparison-index-12-entered");
    kani::cover!(bCase03 && iFieldIndex == 0, "cancel-case-03-field-index-0-entered");
    kani::cover!(bCase03 && iFieldIndex == 1, "cancel-case-03-field-index-1-entered");
    kani::cover!(bCase03 && iFieldIndex == 2, "cancel-case-03-field-index-2-entered");
    kani::cover!(bCase03 && iFieldIndex == 3, "cancel-case-03-field-index-3-entered");
    kani::cover!(bCase03 && iFieldIndex == 4, "cancel-case-03-field-index-4-entered");
    kani::cover!(bCase03 && iFieldIndex == 5, "cancel-case-03-field-index-5-entered");
    kani::cover!(bCase03 && iFieldIndex == 6, "cancel-case-03-field-index-6-entered");

    let bCase07 = listOperations.len() == 2 && listOperations[0].frecordReadState() == RecordState::Prepared
        && listOperations[1].frecordReadState() == RecordState::NeedsReconciliation
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97]
        && listOperations[1].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [98];
    kani::cover!(bCase07, "cancel-case-07-entered:selected=0;sibling=3;records=2");
    kani::cover!(bCase07 && iCodepointIndex == 12, "cancel-case-07-comparison-index-12-entered");
    kani::cover!(bCase07 && iFieldIndex == 0, "cancel-case-07-field-index-0-entered");
    kani::cover!(bCase07 && iFieldIndex == 1, "cancel-case-07-field-index-1-entered");
    kani::cover!(bCase07 && iFieldIndex == 2, "cancel-case-07-field-index-2-entered");
    kani::cover!(bCase07 && iFieldIndex == 3, "cancel-case-07-field-index-3-entered");
    kani::cover!(bCase07 && iFieldIndex == 4, "cancel-case-07-field-index-4-entered");
    kani::cover!(bCase07 && iFieldIndex == 5, "cancel-case-07-field-index-5-entered");
    kani::cover!(bCase07 && iFieldIndex == 6, "cancel-case-07-field-index-6-entered");

    let bCase11 = listOperations.len() == 2 && listOperations[0].frecordReadState() == RecordState::InFlight
        && listOperations[1].frecordReadState() == RecordState::NeedsReconciliation
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97]
        && listOperations[1].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [98];
    kani::cover!(bCase11, "cancel-case-11-entered:selected=1;sibling=3;records=2");
    kani::cover!(bCase11 && iCodepointIndex == 12, "cancel-case-11-comparison-index-12-entered");
    kani::cover!(bCase11 && iFieldIndex == 0, "cancel-case-11-field-index-0-entered");
    kani::cover!(bCase11 && iFieldIndex == 1, "cancel-case-11-field-index-1-entered");
    kani::cover!(bCase11 && iFieldIndex == 2, "cancel-case-11-field-index-2-entered");
    kani::cover!(bCase11 && iFieldIndex == 3, "cancel-case-11-field-index-3-entered");
    kani::cover!(bCase11 && iFieldIndex == 4, "cancel-case-11-field-index-4-entered");
    kani::cover!(bCase11 && iFieldIndex == 5, "cancel-case-11-field-index-5-entered");
    kani::cover!(bCase11 && iFieldIndex == 6, "cancel-case-11-field-index-6-entered");

    let bCase15 = listOperations.len() == 2 && listOperations[0].frecordReadState() == RecordState::CancelRequested
        && listOperations[1].frecordReadState() == RecordState::NeedsReconciliation
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97]
        && listOperations[1].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [98];
    kani::cover!(bCase15, "cancel-case-15-entered:selected=2;sibling=3;records=2");
    kani::cover!(bCase15 && iCodepointIndex == 12, "cancel-case-15-comparison-index-12-entered");
    kani::cover!(bCase15 && iFieldIndex == 0, "cancel-case-15-field-index-0-entered");
    kani::cover!(bCase15 && iFieldIndex == 1, "cancel-case-15-field-index-1-entered");
    kani::cover!(bCase15 && iFieldIndex == 2, "cancel-case-15-field-index-2-entered");
    kani::cover!(bCase15 && iFieldIndex == 3, "cancel-case-15-field-index-3-entered");
    kani::cover!(bCase15 && iFieldIndex == 4, "cancel-case-15-field-index-4-entered");
    kani::cover!(bCase15 && iFieldIndex == 5, "cancel-case-15-field-index-5-entered");
    kani::cover!(bCase15 && iFieldIndex == 6, "cancel-case-15-field-index-6-entered");

    let bCase19 = listOperations.len() == 2 && listOperations[0].frecordReadState() == RecordState::NeedsReconciliation
        && listOperations[1].frecordReadState() == RecordState::NeedsReconciliation
        && listOperations[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [97]
        && listOperations[1].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints() == [98];
    kani::cover!(bCase19, "cancel-case-19-entered:selected=3;sibling=3;records=2");
    kani::cover!(bCase19 && iCodepointIndex == 12, "cancel-case-19-comparison-index-12-entered");
    kani::cover!(bCase19 && iFieldIndex == 0, "cancel-case-19-field-index-0-entered");
    kani::cover!(bCase19 && iFieldIndex == 1, "cancel-case-19-field-index-1-entered");
    kani::cover!(bCase19 && iFieldIndex == 2, "cancel-case-19-field-index-2-entered");
    kani::cover!(bCase19 && iFieldIndex == 3, "cancel-case-19-field-index-3-entered");
    kani::cover!(bCase19 && iFieldIndex == 4, "cancel-case-19-field-index-4-entered");
    kani::cover!(bCase19 && iFieldIndex == 5, "cancel-case-19-field-index-5-entered");
    kani::cover!(bCase19 && iFieldIndex == 6, "cancel-case-19-field-index-6-entered");
}

#[kani::proof]
#[kani::unwind(16)]
fn fnCancelBaselineGroupThree() {
    let iRawContext: u8 = kani::any();
    let iLocalContext = if iRawContext < 5 { iRawContext } else { 4 };
    let iContext = match iLocalContext {
        0 => 3,
        1 => 7,
        2 => 11,
        3 => 15,
        _ => 19,
    };
    kani::assert(iLocalContext < 5 && iContext < 20, "cancel-context-domain-complete");
    let iCodepointIndex: u8 = kani::any();
    let iFieldIndex: u8 = kani::any();
    let iObservedRecords = match iLocalContext {
        0 => fiProveObservedCancelContext::<true, true>(
            RecordState::NeedsReconciliation, RecordState::Prepared, false,
            usize::from(iCodepointIndex), usize::from(iFieldIndex),
            fnRequireGroupThreeContextCovers,
        ),
        1 => fiProveObservedCancelContext::<true, true>(
            RecordState::Prepared, RecordState::NeedsReconciliation, true,
            usize::from(iCodepointIndex), usize::from(iFieldIndex),
            fnRequireGroupThreeContextCovers,
        ),
        2 => fiProveObservedCancelContext::<true, true>(
            RecordState::InFlight, RecordState::NeedsReconciliation, true,
            usize::from(iCodepointIndex), usize::from(iFieldIndex),
            fnRequireGroupThreeContextCovers,
        ),
        3 => fiProveObservedCancelContext::<true, true>(
            RecordState::CancelRequested, RecordState::NeedsReconciliation, true,
            usize::from(iCodepointIndex), usize::from(iFieldIndex),
            fnRequireGroupThreeContextCovers,
        ),
        _ => fiProveObservedCancelContext::<true, true>(
            RecordState::NeedsReconciliation, RecordState::NeedsReconciliation, true,
            usize::from(iCodepointIndex), usize::from(iFieldIndex),
            fnRequireGroupThreeContextCovers,
        ),
    };
    kani::assert(iContext != 3 || iObservedRecords == 1, "cancel-case-03-preserved");
    kani::assert(iContext != 7 || iObservedRecords == 2, "cancel-case-07-preserved");
    kani::assert(iContext != 11 || iObservedRecords == 2, "cancel-case-11-preserved");
    kani::assert(iContext != 15 || iObservedRecords == 2, "cancel-case-15-preserved");
    kani::assert(iContext != 19 || iObservedRecords == 2, "cancel-case-19-preserved");
}
