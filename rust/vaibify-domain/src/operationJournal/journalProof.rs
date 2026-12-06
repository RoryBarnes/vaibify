//! Bounded cancel property over fixed identities and independently checked records.
use super::*;

fn fjsonBuildProofRecord(sState: &str, bSibling: bool) -> DecodedJournalValue {
    let mut dictRecord = DecodedJournalObject::fdictCreateEmpty();
    for (sField, sValue) in [
        ("sState", sState),
        ("sKind", "helper"),
        ("sTarget", if bSibling { "tb" } else { "ta" }),
        ("sPreparedIso", "p"),
        ("sInFlightIso", "f"),
        ("sDockerExecId", if bSibling { "xb" } else { "xa" }),
    ] {
        dictRecord.fnInsertDecoded(
            PythonString::fsCreateFromUnicode(sField),
            DecodedJournalValue::String(PythonString::fsCreateFromUnicode(sValue)),
        );
    }
    dictRecord.fnInsertDecoded(
        PythonString::fsCreateFromUnicode("iHolderPid"),
        DecodedJournalValue::Integer(JournalInteger::fiCreateFromDecimal(
            if bSibling { "2" } else { "1" },
        ).unwrap()),
    );
    DecodedJournalValue::Object(dictRecord)
}

fn fjsonBuildProofPayload(
    sState: &str, sSiblingState: &str, bIncludeSibling: bool,
) -> DecodedJournalValue {
    let mut dictOperations = DecodedJournalObject::fdictCreateEmpty();
    dictOperations.fnInsertDecoded(
        PythonString::fsCreateFromUnicode("a"), fjsonBuildProofRecord(sState, false),
    );
    if bIncludeSibling {
        dictOperations.fnInsertDecoded(
            PythonString::fsCreateFromUnicode("b"), fjsonBuildProofRecord(sSiblingState, true),
        );
    }
    let mut dictPayload = DecodedJournalObject::fdictCreateEmpty();
    dictPayload.fnInsertDecoded(
        PythonString::fsCreateFromUnicode("iSchemaVersion"),
        DecodedJournalValue::Integer(JournalInteger::fiCreateFromDecimal("1").unwrap()),
    );
    dictPayload.fnInsertDecoded(
        PythonString::fsCreateFromUnicode("sContainerName"),
        DecodedJournalValue::String(PythonString::fsCreateFromUnicode("j")),
    );
    dictPayload.fnInsertDecoded(
        PythonString::fsCreateFromUnicode("dictOperations"),
        DecodedJournalValue::Object(dictOperations),
    );
    DecodedJournalValue::Object(dictPayload)
}

fn fbProofStringEquals(sActual: &PythonString, sExpected: &str) -> bool {
    sActual.flistBorrowCodepoints().iter().copied().eq(sExpected.bytes().map(u32::from))
}

fn fnRequireProofString(jsonField: &DecodedJournalValue, sExpected: &str) {
    let DecodedJournalValue::String(sActual) = jsonField else {
        panic!("cancel-preserves-field-type");
    };
    assert!(fbProofStringEquals(sActual, sExpected), "cancel-preserves-field-value");
}

fn fnRequireWholeProofRecord(jsonRecord: &DecodedJournalValue, sState: &str, bSibling: bool) {
    let DecodedJournalValue::Object(dictRecord) = jsonRecord else {
        panic!("cancel-preserves-record-type");
    };
    let listFields = [
        "sState", "sKind", "sTarget", "sPreparedIso", "sInFlightIso", "sDockerExecId", "iHolderPid",
    ];
    assert!(dictRecord.flistBorrowEntries().len() == 7, "cancel-preserves-whole-field-set");
    let listEntries = dictRecord.flistBorrowEntries();
    for (iIndex, sField) in listFields.iter().enumerate() {
        assert!(fbProofStringEquals(&listEntries[iIndex].0, sField),
            "cancel-preserves-field-order");
    }
    fnRequireProofString(&listEntries[0].1, sState);
    fnRequireProofString(&listEntries[1].1, "helper");
    fnRequireProofString(&listEntries[2].1, if bSibling { "tb" } else { "ta" });
    fnRequireProofString(&listEntries[3].1, "p");
    fnRequireProofString(&listEntries[4].1, "f");
    fnRequireProofString(&listEntries[5].1, if bSibling { "xb" } else { "xa" });
    let DecodedJournalValue::Integer(iHolder) = &listEntries[6].1 else {
        panic!("cancel-preserves-holder-integer-type");
    };
    assert!(iHolder.fsBorrowCanonicalDecimal() == if bSibling { "2" } else { "1" },
        "cancel-preserves-holder-identity");
}

fn fnRequireWholeProofPayload(
    jsonPayload: &DecodedJournalValue, sSelectedState: &str,
    sSiblingState: &str, bIncludeSibling: bool,
) {
    let DecodedJournalValue::Object(dictPayload) = jsonPayload else {
        panic!("cancel-preserves-payload-type");
    };
    assert!(dictPayload.flistBorrowEntries().len() == 3, "cancel-preserves-header-field-set");
    let listHeaderEntries = dictPayload.flistBorrowEntries();
    for (iIndex, sKey) in ["iSchemaVersion", "sContainerName", "dictOperations"].iter().enumerate() {
        assert!(fbProofStringEquals(&listHeaderEntries[iIndex].0, sKey),
            "cancel-preserves-header-order");
    }
    let DecodedJournalValue::Integer(iSchema) = &listHeaderEntries[0].1 else {
        panic!("cancel-preserves-schema-type");
    };
    assert!(iSchema.fsBorrowCanonicalDecimal() == "1", "cancel-preserves-schema-value");
    fnRequireProofString(&listHeaderEntries[1].1, "j");
    let DecodedJournalValue::Object(dictOperations) = &listHeaderEntries[2].1 else {
        panic!("cancel-preserves-operations-type");
    };
    assert!(dictOperations.flistBorrowEntries().len() == if bIncludeSibling { 2 } else { 1 },
        "cancel-preserves-record-count");
    assert!(fbProofStringEquals(&dictOperations.flistBorrowEntries()[0].0, "a"),
        "cancel-preserves-selected-identity");
    fnRequireWholeProofRecord(&dictOperations.flistBorrowEntries()[0].1, sSelectedState, false);
    if bIncludeSibling {
        assert!(fbProofStringEquals(&dictOperations.flistBorrowEntries()[1].0, "b"),
            "cancel-preserves-sibling-identity");
        fnRequireWholeProofRecord(&dictOperations.flistBorrowEntries()[1].1, sSiblingState, true);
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
    let listExpectedStates = ["PREPARED", "IN_FLIGHT", "CANCEL_REQUESTED", "NEEDS_RECONCILIATION"];
    let sState = listExpectedStates[iState as usize];
    let sSiblingState = listExpectedStates[iSiblingState as usize];
    let jsonOriginal = fjsonBuildProofPayload(sState, sSiblingState, bIncludeSibling);
    fnRequireWholeProofPayload(&jsonOriginal, sState, sSiblingState, bIncludeSibling);
    let sOperationId = PythonString::fsCreateFromUnicode("a");
    let recordDecision = frecordDecideJournalMutation(
        &jsonOriginal, &sOperationId, PureJournalTransition::RequestCancel,
    );
    if iState == 1 {
        let Ok(JournalDecision::Write(jsonNext)) = &recordDecision else {
            panic!("cancel-in-flight-produces-write");
        };
        fnRequireWholeProofPayload(
            jsonNext, "CANCEL_REQUESTED", sSiblingState, bIncludeSibling,
        );
    } else {
        assert!(matches!(&recordDecision, Err(JournalDecisionRefusal::NotInFlight { .. })),
            "cancel-requires-in-flight");
        let Err(JournalDecisionRefusal::NotInFlight { sOperationId, recordState: recordRefusedState }) =
            &recordDecision
        else {
            panic!("cancel-refusal-retains-typed-context");
        };
        assert!(fbProofStringEquals(sOperationId, "a") && *recordRefusedState == recordState,
            "cancel-refusal-context-matches-input");
    }
    fnRequireWholeProofPayload(
        &jsonOriginal, sState, sSiblingState, bIncludeSibling,
    );
}
