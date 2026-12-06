use vaibify_domain::operationJournal::{
    frecordDecideJournalMutation, fjournalValidateDecodedJournal,
    DecodedJournalObject, DecodedJournalValue, JournalDecision,
    JournalDecisionRefusal, JournalInteger, JournalReadError,
    JournalReadRefusal, PureJournalTransition, PythonString, RecordState,
    HolderField, HolderUpdate,
};

fn fjsonBuildDeepArrays(iDepth: usize) -> DecodedJournalValue {
    let mut jsonValue = DecodedJournalValue::Null;
    for _ in 0..iDepth {
        jsonValue = DecodedJournalValue::Array(vec![jsonValue]);
    }
    jsonValue
}

fn fjsonBuildHeaderPayload(jsonHeader: DecodedJournalValue) -> DecodedJournalValue {
    let mut dictPayload = DecodedJournalObject::fdictCreateEmpty();
    dictPayload.fnInsertDecoded(
        PythonString::fsCreateFromUnicode("iSchemaVersion"),
        DecodedJournalValue::Integer(JournalInteger::fiCreateFromDecimal("1").unwrap()),
    );
    dictPayload.fnInsertDecoded(PythonString::fsCreateFromUnicode("sContainerName"), jsonHeader);
    dictPayload.fnInsertDecoded(
        PythonString::fsCreateFromUnicode("dictOperations"),
        DecodedJournalValue::Object(DecodedJournalObject::fdictCreateEmpty()),
    );
    DecodedJournalValue::Object(dictPayload)
}

fn fnRequireDeepArrays(mut jsonValue: &DecodedJournalValue, iDepth: usize) {
    for _ in 0..iDepth {
        let DecodedJournalValue::Array(listValues) = jsonValue else {
            panic!("every declared header level must remain an array");
        };
        assert_eq!(listValues.len(), 1);
        jsonValue = &listValues[0];
    }
    assert!(matches!(jsonValue, DecodedJournalValue::Null));
}

#[test]
fn fnCloneAndDropDeepIgnoredHeaderOnSmallStack() {
    std::thread::Builder::new().stack_size(64 * 1024).spawn(|| {
        let jsonPayload = fjsonBuildHeaderPayload(fjsonBuildDeepArrays(2048));
        assert!(fjournalValidateDecodedJournal(&jsonPayload).is_ok());
        let jsonCloned = jsonPayload.clone();
        let DecodedJournalValue::Object(dictCloned) = &jsonCloned else {
            panic!("cloning an object must preserve its type");
        };
        fnRequireDeepArrays(dictCloned.foptionaljsonFind("sContainerName").unwrap(), 2048);
        assert!(format!("{jsonCloned:?}").len() < 128);
        drop(jsonPayload);
        drop(jsonCloned);
    }).expect("owned small-stack thread must start")
        .join().expect("deep clone, debug and drop must complete");
}

#[test]
fn fnDropDeepHeaderAfterSemanticRefusal() {
    std::thread::Builder::new().stack_size(64 * 1024).spawn(|| {
        let mut jsonPayload = fjsonBuildHeaderPayload(fjsonBuildDeepArrays(2048));
        let DecodedJournalValue::Object(dictPayload) = &mut jsonPayload else {
            panic!("fixture payload must be an object");
        };
        dictPayload.fnInsertDecoded(
            PythonString::fsCreateFromUnicode("dictOperations"), DecodedJournalValue::Null,
        );
        assert_eq!(
            fjournalValidateDecodedJournal(&jsonPayload),
            Err(JournalReadRefusal::Malformed(JournalReadError::NoOperationsObject)),
        );
        drop(jsonPayload);
    }).expect("owned small-stack thread must start")
        .join().expect("refused input must still drop without recursion");
}

#[test]
fn fnReplaceOwnedDeepValueWithoutRecursiveCleanup() {
    std::thread::Builder::new().stack_size(64 * 1024).spawn(|| {
        let mut dictValues = DecodedJournalObject::fdictCreateEmpty();
        dictValues.fnInsertDecoded(
            PythonString::fsCreateFromUnicode("first"), fjsonBuildDeepArrays(2048),
        );
        dictValues.fnInsertDecoded(
            PythonString::fsCreateFromUnicode("second"), DecodedJournalValue::Boolean(true),
        );
        dictValues.fnInsertDecoded(
            PythonString::fsCreateFromUnicode("first"), DecodedJournalValue::Null,
        );
        assert_eq!(dictValues.flistBorrowEntries().len(), 2);
        assert!(dictValues.flistBorrowEntries()[0].0.fbEqualsUnicode("first"));
        assert!(dictValues.flistBorrowEntries()[1].0.fbEqualsUnicode("second"));
        assert!(matches!(dictValues.foptionaljsonFind("first"), Some(DecodedJournalValue::Null)));
        assert!(dictValues.fbRemoveDecoded(&PythonString::fsCreateFromUnicode("first")));
        assert!(matches!(dictValues.foptionaljsonFind("second"), Some(DecodedJournalValue::Boolean(true))));
    }).expect("owned small-stack thread must start")
        .join().expect("replacement must drop the old deep value safely");
}

#[test]
fn fnPreserveFloatBitsAndSurrogatesWhenCloning() {
    let listBits = [0x8000000000000000_u64, 0x7ff80000000000ab_u64];
    for iBits in listBits {
        let jsonOriginal = DecodedJournalValue::Float(f64::from_bits(iBits));
        let jsonCloned = jsonOriginal.clone();
        let DecodedJournalValue::Float(fValue) = &jsonCloned else {
            panic!("float clone must remain a float");
        };
        assert_eq!(fValue.to_bits(), iBits);
    }
    let sOriginal = PythonString::fsCreateFromCodepoints(vec![0xd800, 0x61, 0xdfff]).unwrap();
    let jsonCloned = DecodedJournalValue::String(sOriginal).clone();
    let DecodedJournalValue::String(sCloned) = &jsonCloned else {
        panic!("string clone must remain a string");
    };
    assert_eq!(sCloned.flistBorrowCodepoints(), &[0xd800, 0x61, 0xdfff]);
}

fn fjsonBuildCancelablePayload(sState: &str) -> DecodedJournalValue {
    let mut dictRecord = DecodedJournalObject::fdictCreateEmpty();
    for (sField, sValue) in [
        ("sState", sState), ("sKind", "helper"), ("sTarget", "owned-target"),
        ("sPreparedIso", "2001-02-03T04:05:06+00:00"),
        ("sInFlightIso", "2001-02-03T04:05:07+00:00"),
    ] {
        dictRecord.fnInsertDecoded(
            PythonString::fsCreateFromUnicode(sField),
            DecodedJournalValue::String(PythonString::fsCreateFromUnicode(sValue)),
        );
    }
    let mut dictOperations = DecodedJournalObject::fdictCreateEmpty();
    dictOperations.fnInsertDecoded(
        PythonString::fsCreateFromUnicode("selected"), DecodedJournalValue::Object(dictRecord),
    );
    let mut jsonPayload = fjsonBuildHeaderPayload(DecodedJournalValue::String(
        PythonString::fsCreateFromUnicode("owned-project"),
    ));
    let DecodedJournalValue::Object(dictPayload) = &mut jsonPayload else {
        panic!("fixture payload must be an object");
    };
    dictPayload.fnInsertDecoded(
        PythonString::fsCreateFromUnicode("dictOperations"),
        DecodedJournalValue::Object(dictOperations),
    );
    jsonPayload
}

#[test]
fn fnCancelOnlySelectedInFlightRecordAndPreserveOriginal() {
    let jsonOriginal = fjsonBuildCancelablePayload("IN_FLIGHT");
    let sOperationId = PythonString::fsCreateFromUnicode("selected");
    let recordDecision = frecordDecideJournalMutation(
        &jsonOriginal, &sOperationId, PureJournalTransition::RequestCancel,
    ).unwrap();
    let JournalDecision::Write(jsonNext) = &recordDecision else {
        panic!("cancel must return a complete write candidate");
    };
    let journalNext = fjournalValidateDecodedJournal(jsonNext).unwrap();
    assert_eq!(journalNext.flistBorrowOperations()[0].frecordReadState(), RecordState::CancelRequested);
    let journalOriginal = fjournalValidateDecodedJournal(&jsonOriginal).unwrap();
    assert_eq!(journalOriginal.flistBorrowOperations()[0].frecordReadState(), RecordState::InFlight);
}

#[test]
fn fnRefuseCancelWrongStateWithoutChangingInput() {
    let jsonOriginal = fjsonBuildCancelablePayload("PREPARED");
    let sOperationId = PythonString::fsCreateFromUnicode("selected");
    let recordDecision = frecordDecideJournalMutation(
        &jsonOriginal, &sOperationId, PureJournalTransition::RequestCancel,
    );
    assert!(matches!(recordDecision, Err(JournalDecisionRefusal::NotInFlight {
        recordState: RecordState::Prepared, ..
    })));
    let journalOriginal = fjournalValidateDecodedJournal(&jsonOriginal).unwrap();
    assert_eq!(journalOriginal.flistBorrowOperations()[0].frecordReadState(), RecordState::Prepared);
}

fn fdictBorrowSelectedRecord(jsonPayload: &mut DecodedJournalValue) -> &mut DecodedJournalObject {
    let DecodedJournalValue::Object(dictPayload) = jsonPayload else {
        panic!("fixture payload must be an object");
    };
    let Some(DecodedJournalValue::Object(dictOperations)) = dictPayload.foptionaljsonFindMutable(
        &PythonString::fsCreateFromUnicode("dictOperations"),
    ) else {
        panic!("fixture operations must be an object");
    };
    let Some(DecodedJournalValue::Object(dictRecord)) = dictOperations.foptionaljsonFindMutable(
        &PythonString::fsCreateFromUnicode("selected"),
    ) else {
        panic!("fixture selected record must be an object");
    };
    dictRecord
}

#[test]
fn fnReportFirstHolderConflictInUpdateOrder() {
    let mut jsonOriginal = fjsonBuildCancelablePayload("IN_FLIGHT");
    let dictRecord = fdictBorrowSelectedRecord(&mut jsonOriginal);
    for (sField, sValue) in [("iHolderPid", "23"), ("iOwnerGeneration", "9")] {
        dictRecord.fnInsertDecoded(
            PythonString::fsCreateFromUnicode(sField),
            DecodedJournalValue::Integer(JournalInteger::fiCreateFromDecimal(sValue).unwrap()),
        );
    }
    let mut recordUpdate = HolderUpdate::frecordCreateEmpty();
    recordUpdate.fnInsert(HolderField::OwnerGeneration(
        JournalInteger::fiCreateFromDecimal("10").unwrap(),
    )).unwrap();
    recordUpdate.fnInsert(HolderField::HolderPid(
        JournalInteger::fiCreateFromDecimal("24").unwrap(),
    )).unwrap();
    let recordDecision = frecordDecideJournalMutation(
        &jsonOriginal, &PythonString::fsCreateFromUnicode("selected"),
        PureJournalTransition::AmendHolder(&recordUpdate),
    );
    let Err(JournalDecisionRefusal::HolderIdentityChanged { sIdentityKey, .. }) = recordDecision else {
        panic!("a conflicting holder field must refuse amendment");
    };
    assert!(sIdentityKey.fbEqualsUnicode("iOwnerGeneration"));
    let journalOriginal = fjournalValidateDecodedJournal(&jsonOriginal).unwrap();
    assert_eq!(journalOriginal.flistBorrowOperations()[0].fidentityBorrowHolder()
        .foptionaliBorrowHolderPid().unwrap().fsBorrowCanonicalDecimal(), "23");
}

#[test]
fn fnPoisonWithNoNotePreservesExistingNote() {
    let mut jsonOriginal = fjsonBuildCancelablePayload("IN_FLIGHT");
    fdictBorrowSelectedRecord(&mut jsonOriginal).fnInsertDecoded(
        PythonString::fsCreateFromUnicode("sNote"),
        DecodedJournalValue::String(PythonString::fsCreateFromUnicode("preserve this note")),
    );
    let recordDecision = frecordDecideJournalMutation(
        &jsonOriginal, &PythonString::fsCreateFromUnicode("selected"),
        PureJournalTransition::MarkNeedsReconciliation(None),
    ).unwrap();
    let JournalDecision::Write(jsonNext) = &recordDecision else {
        panic!("poison returns a complete write candidate");
    };
    let journalNext = fjournalValidateDecodedJournal(jsonNext).unwrap();
    let recordNext = &journalNext.flistBorrowOperations()[0];
    assert_eq!(recordNext.frecordReadState(), RecordState::NeedsReconciliation);
    assert!(recordNext.foptionalsBorrowNote().unwrap().fbEqualsUnicode("preserve this note"));
}

#[test]
fn fnRemoveOnlyTheLastAdmissibleSettledRecord() {
    let sOperationId = PythonString::fsCreateFromUnicode("selected");
    let jsonOriginal = fjsonBuildCancelablePayload("IN_FLIGHT");
    assert!(matches!(frecordDecideJournalMutation(
        &jsonOriginal, &sOperationId, PureJournalTransition::Settle,
    ), Ok(JournalDecision::Remove)));
    assert_eq!(fjournalValidateDecodedJournal(&jsonOriginal).unwrap()
        .flistBorrowOperations().len(), 1);
    let jsonPoisoned = fjsonBuildCancelablePayload("NEEDS_RECONCILIATION");
    assert!(matches!(frecordDecideJournalMutation(
        &jsonPoisoned, &sOperationId, PureJournalTransition::Settle,
    ), Err(JournalDecisionRefusal::NeedsReconciliation { .. })));
}
