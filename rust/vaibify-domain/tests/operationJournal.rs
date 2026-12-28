//! Implementer-authored, unexecuted harness; independent contract/reviewer oracles, not independent review.
#![forbid(unsafe_code)]
#![deny(unused_must_use)]

extern crate vaibify_domain;

use vaibify_domain::operationJournal::{
    fjournalValidateDecodedJournal, DecodedJournalObject, DecodedJournalValue,
    JournalInteger, JournalReadError, JournalReadRefusal, PythonString, RecordState,
};

fn fiBuildInteger(sDecimal: &str) -> Result<JournalInteger, String> {
    JournalInteger::fiCreateFromDecimal(sDecimal)
        .map_err(|errorConstructor| format!("integer fixture construction failed: {errorConstructor:?}"))
}

fn fdictBuildPreparedRecord(sKind: &str, sTarget: PythonString) -> DecodedJournalObject {
    let mut dictRecord = DecodedJournalObject::fdictCreateEmpty();
    dictRecord.fnInsertDecoded(PythonString::fsCreateFromUnicode("sKind"), DecodedJournalValue::String(PythonString::fsCreateFromUnicode(sKind)));
    dictRecord.fnInsertDecoded(PythonString::fsCreateFromUnicode("sState"), DecodedJournalValue::String(PythonString::fsCreateFromUnicode("PREPARED")));
    dictRecord.fnInsertDecoded(PythonString::fsCreateFromUnicode("sTarget"), DecodedJournalValue::String(sTarget));
    dictRecord.fnInsertDecoded(PythonString::fsCreateFromUnicode("sPreparedIso"), DecodedJournalValue::String(PythonString::fsCreateFromUnicode("T")));
    dictRecord
}

fn fjsonBuildJournal(dictOperations: DecodedJournalObject) -> Result<DecodedJournalValue, String> {
    let mut dictPayload = DecodedJournalObject::fdictCreateEmpty();
    dictPayload.fnInsertDecoded(PythonString::fsCreateFromUnicode("iSchemaVersion"), DecodedJournalValue::Integer(fiBuildInteger("1")?));
    dictPayload.fnInsertDecoded(PythonString::fsCreateFromUnicode("dictOperations"), DecodedJournalValue::Object(dictOperations));
    Ok(DecodedJournalValue::Object(dictPayload))
}

fn fjsonBuildRecordJournal(sOperationId: &str, dictRecord: DecodedJournalObject) -> Result<DecodedJournalValue, String> {
    let mut dictOperations = DecodedJournalObject::fdictCreateEmpty();
    dictOperations.fnInsertDecoded(PythonString::fsCreateFromUnicode(sOperationId), DecodedJournalValue::Object(dictRecord));
    fjsonBuildJournal(dictOperations)
}

fn fnAssertUnicodeString(sActual: &PythonString, sExpected: &str) {
    let listExpectedCodepoints: Vec<u32> = sExpected.chars().map(u32::from).collect();
    assert_eq!(sActual.flistBorrowCodepoints(), listExpectedCodepoints.as_slice());
}

#[test]
fn fnR01AcceptIntegerSchemaWithoutContainerField() -> Result<(), String> {
    let jsonPayload = fjsonBuildJournal(DecodedJournalObject::fdictCreateEmpty())?;
    let recordJournal = fjournalValidateDecodedJournal(&jsonPayload)
        .map_err(|errorRefusal| format!("R01 expected valid: {errorRefusal:?}"))?;
    assert!(recordJournal.flistBorrowOperations().is_empty());
    Ok(())
}

#[test]
fn fnR05AndR06RejectBooleanAndFloatSchema() -> Result<(), String> {
    for jsonVersion in [DecodedJournalValue::Boolean(true), DecodedJournalValue::Float(1.0)] {
        let mut dictPayload = DecodedJournalObject::fdictCreateEmpty();
        dictPayload.fnInsertDecoded(PythonString::fsCreateFromUnicode("iSchemaVersion"), jsonVersion);
        dictPayload.fnInsertDecoded(PythonString::fsCreateFromUnicode("dictOperations"), DecodedJournalValue::Object(DecodedJournalObject::fdictCreateEmpty()));
        assert_eq!(fjournalValidateDecodedJournal(&DecodedJournalValue::Object(dictPayload)), Err(JournalReadRefusal::Malformed(JournalReadError::NoIntegerSchemaVersion)));
    }
    Ok(())
}

#[test]
fn fnR07ClassifyNewerBeforeInvalidBody() -> Result<(), String> {
    let mut dictPayload = DecodedJournalObject::fdictCreateEmpty();
    dictPayload.fnInsertDecoded(PythonString::fsCreateFromUnicode("iSchemaVersion"), DecodedJournalValue::Integer(fiBuildInteger("2")?));
    dictPayload.fnInsertDecoded(PythonString::fsCreateFromUnicode("unexpected"), DecodedJournalValue::Null);
    match fjournalValidateDecodedJournal(&DecodedJournalValue::Object(dictPayload)) {
        Err(JournalReadRefusal::RequiresUpgrade { iSchemaVersion }) => {
            assert_eq!(iSchemaVersion.fsBorrowCanonicalDecimal(), "2");
        }
        resultUnexpected => return Err(format!("R07 expected requiresUpgrade: {resultUnexpected:?}")),
    }
    Ok(())
}

#[test]
fn fnR08DerivedRejectNegativeOlderSchema() -> Result<(), String> {
    let mut dictPayload = DecodedJournalObject::fdictCreateEmpty();
    dictPayload.fnInsertDecoded(PythonString::fsCreateFromUnicode("iSchemaVersion"), DecodedJournalValue::Integer(fiBuildInteger("-1")?));
    dictPayload.fnInsertDecoded(PythonString::fsCreateFromUnicode("dictOperations"), DecodedJournalValue::Object(DecodedJournalObject::fdictCreateEmpty()));
    match fjournalValidateDecodedJournal(&DecodedJournalValue::Object(dictPayload)) {
        Err(JournalReadRefusal::Malformed(JournalReadError::UnknownSchemaVersion { iSchemaVersion })) => {
            assert_eq!(iSchemaVersion.fsBorrowCanonicalDecimal(), "-1");
        }
        resultUnexpected => return Err(format!("R08 older-rule extension expected malformed unknown schema: {resultUnexpected:?}")),
    }
    Ok(())
}

#[test]
fn fnR12R13AndR21RejectNonIntegerIdentities() -> Result<(), String> {
    for jsonIdentity in [DecodedJournalValue::Boolean(true), DecodedJournalValue::Float(1.0), DecodedJournalValue::Float(f64::NAN)] {
        let mut dictRecord = fdictBuildPreparedRecord("helper", PythonString::fsCreateFromUnicode("t"));
        dictRecord.fnInsertDecoded(PythonString::fsCreateFromUnicode("iOwnerGeneration"), jsonIdentity);
        let jsonPayload = fjsonBuildRecordJournal("r", dictRecord)?;
        match fjournalValidateDecodedJournal(&jsonPayload) {
            Err(JournalReadRefusal::Malformed(JournalReadError::FieldNotInteger { sOperationId, sField })) => {
                fnAssertUnicodeString(&sOperationId, "r");
                fnAssertUnicodeString(&sField, "iOwnerGeneration");
            }
            resultUnexpected => return Err(format!("R12/R13/R21 expected malformed integer field: {resultUnexpected:?}")),
        }
    }
    Ok(())
}

#[test]
fn fnContractCheckFieldTypeBeforeMissingRequired() -> Result<(), String> {
    let mut dictRecord = DecodedJournalObject::fdictCreateEmpty();
    dictRecord.fnInsertDecoded(PythonString::fsCreateFromUnicode("sNote"), DecodedJournalValue::Integer(fiBuildInteger("7")?));
    let jsonPayload = fjsonBuildRecordJournal("r", dictRecord)?;
    match fjournalValidateDecodedJournal(&jsonPayload) {
        Err(JournalReadRefusal::Malformed(JournalReadError::FieldNotBoundedString { sOperationId, sField })) => {
            fnAssertUnicodeString(&sOperationId, "r");
            fnAssertUnicodeString(&sField, "sNote");
        }
        resultUnexpected => return Err(format!("contract source-order extension expected sNote type error before missing sState: {resultUnexpected:?}")),
    }
    Ok(())
}

#[test]
fn fnContractRejectWholeJournalForLateMalformedRecord() -> Result<(), String> {
    let mut dictOperations = DecodedJournalObject::fdictCreateEmpty();
    dictOperations.fnInsertDecoded(PythonString::fsCreateFromUnicode("r"), DecodedJournalValue::Object(fdictBuildPreparedRecord("helper", PythonString::fsCreateFromUnicode("t"))));
    let mut dictMalformed = fdictBuildPreparedRecord("file-write", PythonString::fsCreateFromUnicode("t"));
    dictMalformed.fnInsertDecoded(PythonString::fsCreateFromUnicode("sExpectedSha256"), DecodedJournalValue::Null);
    dictOperations.fnInsertDecoded(PythonString::fsCreateFromUnicode("q"), DecodedJournalValue::Object(dictMalformed));
    let jsonPayload = fjsonBuildJournal(dictOperations)?;
    match fjournalValidateDecodedJournal(&jsonPayload) {
        Err(JournalReadRefusal::Malformed(JournalReadError::FieldNotBoundedString { sOperationId, sField })) => {
            fnAssertUnicodeString(&sOperationId, "q");
            fnAssertUnicodeString(&sField, "sExpectedSha256");
        }
        resultUnexpected => return Err(format!("whole-journal R17 extension expected malformed q, no partial success: {resultUnexpected:?}")),
    }
    Ok(())
}

#[test]
fn fnContractRetainDistinctReconciliationRecord() -> Result<(), String> {
    let mut dictOperations = DecodedJournalObject::fdictCreateEmpty();
    dictOperations.fnInsertDecoded(PythonString::fsCreateFromUnicode("r"), DecodedJournalValue::Object(fdictBuildPreparedRecord("helper", PythonString::fsCreateFromUnicode("t"))));
    let mut dictPoisoned = fdictBuildPreparedRecord("helper", PythonString::fsCreateFromUnicode("t"));
    dictPoisoned.fnInsertDecoded(PythonString::fsCreateFromUnicode("sState"), DecodedJournalValue::String(PythonString::fsCreateFromUnicode("NEEDS_RECONCILIATION")));
    dictOperations.fnInsertDecoded(PythonString::fsCreateFromUnicode("q"), DecodedJournalValue::Object(dictPoisoned));
    let jsonPayload = fjsonBuildJournal(dictOperations)?;
    let recordJournal = fjournalValidateDecodedJournal(&jsonPayload)
        .map_err(|errorRefusal| format!("poison-retention extension expected schema-valid: {errorRefusal:?}"))?;
    let listOperations = recordJournal.flistBorrowOperations();
    assert_eq!(listOperations.len(), 2);
    fnAssertUnicodeString(listOperations[0].fidentityBorrowOperation().fsBorrowOperationId(), "r");
    fnAssertUnicodeString(listOperations[1].fidentityBorrowOperation().fsBorrowOperationId(), "q");
    assert_eq!(listOperations[0].frecordReadState(), RecordState::Prepared);
    assert_eq!(listOperations[1].frecordReadState(), RecordState::NeedsReconciliation);
    Ok(())
}

#[test]
fn fnContractPreserveAbsentOptionalHashes() -> Result<(), String> {
    let jsonPayload = fjsonBuildRecordJournal("r", fdictBuildPreparedRecord("file-write", PythonString::fsCreateFromUnicode("t")))?;
    let recordJournal = fjournalValidateDecodedJournal(&jsonPayload)
        .map_err(|errorRefusal| format!("absent-hash rule expected schema-valid: {errorRefusal:?}"))?;
    assert_eq!(recordJournal.flistBorrowOperations().len(), 1);
    let identityHolder = recordJournal.flistBorrowOperations()[0].fidentityBorrowHolder();
    assert!(identityHolder.foptionalsBorrowExpectedSha256().is_none());
    assert!(identityHolder.foptionalsBorrowPriorSha256().is_none());
    Ok(())
}

#[test]
fn fnR17RejectNullOptionalHashes() -> Result<(), String> {
    for sHashField in ["sExpectedSha256", "sPriorSha256"] {
        let mut dictRecord = fdictBuildPreparedRecord("file-write", PythonString::fsCreateFromUnicode("t"));
        dictRecord.fnInsertDecoded(PythonString::fsCreateFromUnicode(sHashField), DecodedJournalValue::Null);
        let jsonPayload = fjsonBuildRecordJournal("r", dictRecord)?;
        match fjournalValidateDecodedJournal(&jsonPayload) {
            Err(JournalReadRefusal::Malformed(JournalReadError::FieldNotBoundedString { sOperationId, sField })) => {
                fnAssertUnicodeString(&sOperationId, "r");
                fnAssertUnicodeString(&sField, sHashField);
            }
            resultUnexpected => return Err(format!("R17 hash-rule expected null refusal: {resultUnexpected:?}")),
        }
    }
    Ok(())
}

#[test]
fn fnR18PreservePresentEmptyOptionalHashes() -> Result<(), String> {
    let mut dictRecord = fdictBuildPreparedRecord("file-write", PythonString::fsCreateFromUnicode("t"));
    for sHashField in ["sExpectedSha256", "sPriorSha256"] {
        dictRecord.fnInsertDecoded(PythonString::fsCreateFromUnicode(sHashField), DecodedJournalValue::String(PythonString::fsCreateFromUnicode("")));
    }
    let jsonPayload = fjsonBuildRecordJournal("r", dictRecord)?;
    let recordJournal = fjournalValidateDecodedJournal(&jsonPayload)
        .map_err(|errorRefusal| format!("R18 expected present empty hashes: {errorRefusal:?}"))?;
    assert_eq!(recordJournal.flistBorrowOperations().len(), 1);
    let identityHolder = recordJournal.flistBorrowOperations()[0].fidentityBorrowHolder();
    for optionalsHash in [identityHolder.foptionalsBorrowExpectedSha256(), identityHolder.foptionalsBorrowPriorSha256()] {
        match optionalsHash {
            Some(sHash) => assert!(sHash.flistBorrowCodepoints().is_empty()),
            None => return Err("R18 expected Some(empty), got absent hash".into()),
        }
    }
    Ok(())
}

#[test]
fn fnB03CountAstralCodepointsAt512And513() -> Result<(), String> {
    let listExpectedCodepoints = vec![0x1f600; 512];
    let sTarget = PythonString::fsCreateFromCodepoints(listExpectedCodepoints.clone())
        .map_err(|errorConstructor| format!("B03 valid astral fixture refused: {errorConstructor:?}"))?;
    let jsonPayload = fjsonBuildRecordJournal("r", fdictBuildPreparedRecord("helper", sTarget))?;
    let recordJournal = fjournalValidateDecodedJournal(&jsonPayload)
        .map_err(|errorRefusal| format!("B03 512 codepoints expected valid: {errorRefusal:?}"))?;
    assert_eq!(recordJournal.flistBorrowOperations().len(), 1);
    assert_eq!(recordJournal.flistBorrowOperations()[0].fsBorrowTarget().flistBorrowCodepoints(), listExpectedCodepoints.as_slice());
    let sTarget = PythonString::fsCreateFromCodepoints(vec![0x1f600; 513])
        .map_err(|errorConstructor| format!("B03 decoded 513 fixture construction failed: {errorConstructor:?}"))?;
    let jsonPayload = fjsonBuildRecordJournal("r", fdictBuildPreparedRecord("helper", sTarget))?;
    match fjournalValidateDecodedJournal(&jsonPayload) {
        Err(JournalReadRefusal::Malformed(JournalReadError::FieldNotBoundedString { sOperationId, sField })) => {
            fnAssertUnicodeString(&sOperationId, "r");
            fnAssertUnicodeString(&sField, "sTarget");
        }
        resultUnexpected => return Err(format!("B03 513 codepoints expected malformed: {resultUnexpected:?}")),
    }
    Ok(())
}

#[test]
fn fnJ02RetainFullCodepointSequenceIncludingLoneSurrogate() -> Result<(), String> {
    let listExpectedCodepoints = vec![0x00e9, 0x1f600, 0x2f, 0x0a, 0x09, 0x22, 0x5c, 0x08, 0x0c, 0x0d, 0x01, 0x2028, 0xd800];
    let sTarget = PythonString::fsCreateFromCodepoints(listExpectedCodepoints.clone())
        .map_err(|errorConstructor| format!("J02 lossless decoded fixture refused: {errorConstructor:?}"))?;
    let jsonPayload = fjsonBuildRecordJournal("r", fdictBuildPreparedRecord("helper", sTarget))?;
    let recordJournal = fjournalValidateDecodedJournal(&jsonPayload)
        .map_err(|errorRefusal| format!("J02 decoded sequence expected valid: {errorRefusal:?}"))?;
    assert_eq!(recordJournal.flistBorrowOperations().len(), 1);
    assert_eq!(recordJournal.flistBorrowOperations()[0].fsBorrowTarget().flistBorrowCodepoints(), listExpectedCodepoints.as_slice());
    Ok(())
}

#[test]
fn fnJ03RetainIntegerIdentityAboveUnsigned64() -> Result<(), String> {
    let mut dictRecord = fdictBuildPreparedRecord("helper", PythonString::fsCreateFromUnicode("t"));
    dictRecord.fnInsertDecoded(PythonString::fsCreateFromUnicode("iOwnerGeneration"), DecodedJournalValue::Integer(fiBuildInteger("18446744073709551616")?));
    let jsonPayload = fjsonBuildRecordJournal("r", dictRecord)?;
    let recordJournal = fjournalValidateDecodedJournal(&jsonPayload)
        .map_err(|errorRefusal| format!("J03 expected legal integer identity: {errorRefusal:?}"))?;
    assert_eq!(recordJournal.flistBorrowOperations().len(), 1);
    match recordJournal.flistBorrowOperations()[0].fidentityBorrowHolder().foptionaliBorrowOwnerGeneration() {
        Some(iOwnerGeneration) => assert_eq!(iOwnerGeneration.fsBorrowCanonicalDecimal(), "18446744073709551616"),
        None => return Err("J03 lost present integer identity".into()),
    }
    Ok(())
}

#[test]
fn fnR19UseLastDuplicateVersion() -> Result<(), String> {
    let mut dictPayload = DecodedJournalObject::fdictCreateEmpty();
    dictPayload.fnInsertDecoded(PythonString::fsCreateFromUnicode("iSchemaVersion"), DecodedJournalValue::Integer(fiBuildInteger("0")?));
    dictPayload.fnInsertDecoded(PythonString::fsCreateFromUnicode("iSchemaVersion"), DecodedJournalValue::Integer(fiBuildInteger("1")?));
    dictPayload.fnInsertDecoded(PythonString::fsCreateFromUnicode("dictOperations"), DecodedJournalValue::Object(DecodedJournalObject::fdictCreateEmpty()));
    let recordJournal = fjournalValidateDecodedJournal(&DecodedJournalValue::Object(dictPayload))
        .map_err(|errorRefusal| format!("R19 expected last version 1: {errorRefusal:?}"))?;
    assert!(recordJournal.flistBorrowOperations().is_empty());
    Ok(())
}

#[test]
fn fnContractReplaceDuplicateWithoutMovingFirstPosition() -> Result<(), String> {
    let mut dictOperations = DecodedJournalObject::fdictCreateEmpty();
    for (sOperationId, sTarget) in [("r", "first"), ("q", "second"), ("r", "last")] {
        dictOperations.fnInsertDecoded(PythonString::fsCreateFromUnicode(sOperationId), DecodedJournalValue::Object(fdictBuildPreparedRecord("helper", PythonString::fsCreateFromUnicode(sTarget))));
    }
    let jsonPayload = fjsonBuildJournal(dictOperations)?;
    let recordJournal = fjournalValidateDecodedJournal(&jsonPayload)
        .map_err(|errorRefusal| format!("R19 dictionary-rule extension expected valid: {errorRefusal:?}"))?;
    let listOperations = recordJournal.flistBorrowOperations();
    assert_eq!(listOperations.len(), 2);
    fnAssertUnicodeString(listOperations[0].fidentityBorrowOperation().fsBorrowOperationId(), "r");
    fnAssertUnicodeString(listOperations[0].fsBorrowTarget(), "last");
    fnAssertUnicodeString(listOperations[1].fidentityBorrowOperation().fsBorrowOperationId(), "q");
    fnAssertUnicodeString(listOperations[1].fsBorrowTarget(), "second");
    Ok(())
}

#[test]
fn fnR14AndR15PreserveUnknownKindAndEmptyStrings() -> Result<(), String> {
    let mut dictRecord = fdictBuildPreparedRecord("unknown", PythonString::fsCreateFromUnicode(""));
    dictRecord.fnInsertDecoded(PythonString::fsCreateFromUnicode("sPreparedIso"), DecodedJournalValue::String(PythonString::fsCreateFromUnicode("")));
    let jsonPayload = fjsonBuildRecordJournal("r", dictRecord)?;
    let recordJournal = fjournalValidateDecodedJournal(&jsonPayload)
        .map_err(|errorRefusal| format!("R14/R15 rule composition expected valid: {errorRefusal:?}"))?;
    assert_eq!(recordJournal.flistBorrowOperations().len(), 1);
    fnAssertUnicodeString(recordJournal.flistBorrowOperations()[0].fsBorrowKind(), "unknown");
    assert!(recordJournal.flistBorrowOperations()[0].fsBorrowTarget().flistBorrowCodepoints().is_empty());
    assert!(recordJournal.flistBorrowOperations()[0].fsBorrowPreparedIso().flistBorrowCodepoints().is_empty());
    Ok(())
}

#[test]
fn fnReviewerOneI03PreserveWideAndOlderVersionDetails() -> Result<(), String> {
    for (sVersion, bNewer, sExpectedDetail) in [
        ("1000000000000000000000000000000", true, "journal schema version 1000000000000000000000000000000 is newer than this build understands (1); upgrade vaibify before reconciling this container"),
        ("0", false, "journal schema version 0 is unknown"),
        ("-5", false, "journal schema version -5 is unknown"),
    ] {
        let mut dictPayload = DecodedJournalObject::fdictCreateEmpty();
        dictPayload.fnInsertDecoded(PythonString::fsCreateFromUnicode("iSchemaVersion"), DecodedJournalValue::Integer(fiBuildInteger(sVersion)?));
        dictPayload.fnInsertDecoded(PythonString::fsCreateFromUnicode("dictOperations"), DecodedJournalValue::Object(DecodedJournalObject::fdictCreateEmpty()));
        match fjournalValidateDecodedJournal(&DecodedJournalValue::Object(dictPayload)) {
            Err(errorRefusal) => {
                assert_eq!(matches!(&errorRefusal, JournalReadRefusal::RequiresUpgrade { .. }), bNewer);
                if !bNewer {
                    assert!(matches!(&errorRefusal, JournalReadRefusal::Malformed(JournalReadError::UnknownSchemaVersion { .. })));
                }
                fnAssertUnicodeString(&errorRefusal.fsDescribe(), sExpectedDetail);
            }
            resultUnexpected => return Err(format!("reviewer1 I03 expected version refusal: {resultUnexpected:?}")),
        }
    }
    Ok(())
}

#[test]
fn fnReviewerOneI10PreserveFieldOrderBeforeMissingRequired() -> Result<(), String> {
    for bBogusFirst in [true, false] {
        let mut dictRecord = DecodedJournalObject::fdictCreateEmpty();
        let listFields = if bBogusFirst { vec![("sBogus", "1"), ("sState", "5")] } else { vec![("sState", "5"), ("sBogus", "1")] };
        for (sField, sNumber) in listFields {
            dictRecord.fnInsertDecoded(PythonString::fsCreateFromUnicode(sField), DecodedJournalValue::Integer(fiBuildInteger(sNumber)?));
        }
        let jsonPayload = fjsonBuildRecordJournal("r", dictRecord)?;
        let sExpectedDetail = if bBogusFirst { "record r carries non-allowlisted key sBogus" } else { "record r field sState is not a bounded string" };
        match fjournalValidateDecodedJournal(&jsonPayload) {
            Err(errorRefusal @ JournalReadRefusal::Malformed(_)) => fnAssertUnicodeString(&errorRefusal.fsDescribe(), sExpectedDetail),
            resultUnexpected => return Err(format!("reviewer1 I10 expected ordered field refusal: {resultUnexpected:?}")),
        }
    }
    let mut dictRecord = DecodedJournalObject::fdictCreateEmpty();
    dictRecord.fnInsertDecoded(PythonString::fsCreateFromUnicode("iHolderPid"), DecodedJournalValue::Boolean(true));
    let jsonPayload = fjsonBuildRecordJournal("r", dictRecord)?;
    match fjournalValidateDecodedJournal(&jsonPayload) {
        Err(errorRefusal @ JournalReadRefusal::Malformed(JournalReadError::FieldNotInteger { .. })) => fnAssertUnicodeString(&errorRefusal.fsDescribe(), "record r field iHolderPid is not an integer"),
        resultUnexpected => return Err(format!("reviewer1 I10 expected type before missing-required: {resultUnexpected:?}")),
    }
    Ok(())
}

#[test]
fn fnReviewerTwoC04KeepDuplicateAtFirstErrorPosition() -> Result<(), String> {
    let mut dictOperations = DecodedJournalObject::fdictCreateEmpty();
    for (sOperationId, sTargetInteger) in [("opA", "1"), ("opB", "2"), ("opA", "3")] {
        let mut dictRecord = fdictBuildPreparedRecord("helper", PythonString::fsCreateFromUnicode("t"));
        dictRecord.fnInsertDecoded(PythonString::fsCreateFromUnicode("sTarget"), DecodedJournalValue::Integer(fiBuildInteger(sTargetInteger)?));
        dictOperations.fnInsertDecoded(PythonString::fsCreateFromUnicode(sOperationId), DecodedJournalValue::Object(dictRecord));
    }
    let jsonPayload = fjsonBuildJournal(dictOperations)?;
    match fjournalValidateDecodedJournal(&jsonPayload) {
        Err(errorRefusal @ JournalReadRefusal::Malformed(JournalReadError::FieldNotBoundedString { .. })) => fnAssertUnicodeString(&errorRefusal.fsDescribe(), "record opA field sTarget is not a bounded string"),
        resultUnexpected => return Err(format!("reviewer2 C04 expected opA before opB: {resultUnexpected:?}")),
    }
    Ok(())
}

#[test]
fn fnReviewerOneI07AndI08CountUniqueKeysBeforeRecords() -> Result<(), String> {
    let mut dictOversized = DecodedJournalObject::fdictCreateEmpty();
    dictOversized.fnInsertDecoded(PythonString::fsCreateFromUnicode("invalidFirst"), DecodedJournalValue::Null);
    for iIndex in 0..128 {
        dictOversized.fnInsertDecoded(PythonString::fsCreateFromUnicode(&format!("op{iIndex}")), DecodedJournalValue::Object(fdictBuildPreparedRecord("helper", PythonString::fsCreateFromUnicode("t"))));
    }
    let jsonPayload = fjsonBuildJournal(dictOversized)?;
    match fjournalValidateDecodedJournal(&jsonPayload) {
        Err(errorRefusal @ JournalReadRefusal::Malformed(JournalReadError::TooManyOperations)) => fnAssertUnicodeString(&errorRefusal.fsDescribe(), "journal exceeds the bounded record count"),
        resultUnexpected => return Err(format!("reviewer1 I07 expected count before null record: {resultUnexpected:?}")),
    }
    let mut dictOperations = DecodedJournalObject::fdictCreateEmpty();
    for iIndex in 0..128 {
        dictOperations.fnInsertDecoded(PythonString::fsCreateFromUnicode(&format!("op{iIndex}")), DecodedJournalValue::Object(fdictBuildPreparedRecord("helper", PythonString::fsCreateFromUnicode("t"))));
    }
    dictOperations.fnInsertDecoded(PythonString::fsCreateFromUnicode("op0"), DecodedJournalValue::Object(fdictBuildPreparedRecord("helper", PythonString::fsCreateFromUnicode("t"))));
    let jsonPayload = fjsonBuildJournal(dictOperations)?;
    let recordJournal = fjournalValidateDecodedJournal(&jsonPayload)
        .map_err(|errorRefusal| format!("reviewer1 I08 expected 128 unique records after129 insertions: {errorRefusal:?}"))?;
    assert_eq!(recordJournal.flistBorrowOperations().len(), 128);
    for (iIndex, recordOperation) in recordJournal.flistBorrowOperations().iter().enumerate() {
        fnAssertUnicodeString(recordOperation.fidentityBorrowOperation().fsBorrowOperationId(), &format!("op{iIndex}"));
    }
    Ok(())
}

#[test]
fn fnReviewerTwoC05CountAstralIdsAndSurrogateAtLimit() -> Result<(), String> {
    let mut dictOperations = DecodedJournalObject::fdictCreateEmpty();
    let sOperationId = PythonString::fsCreateFromCodepoints(vec![0x1f600; 512])
        .map_err(|errorConstructor| format!("reviewer2 C05 legal512 astral id rejected: {errorConstructor:?}"))?;
    let sTarget = PythonString::fsCreateFromCodepoints(vec![0x1f600; 512])
        .map_err(|errorConstructor| format!("reviewer2 C05 legal512 astral target rejected: {errorConstructor:?}"))?;
    dictOperations.fnInsertDecoded(sOperationId, DecodedJournalValue::Object(fdictBuildPreparedRecord("helper", sTarget)));
    let jsonPayload = fjsonBuildJournal(dictOperations)?;
    let recordJournal = fjournalValidateDecodedJournal(&jsonPayload)
        .map_err(|errorRefusal| format!("reviewer2 C05 expected valid astral id/target: {errorRefusal:?}"))?;
    assert_eq!(recordJournal.flistBorrowOperations().len(), 1);
    assert_eq!(recordJournal.flistBorrowOperations()[0].fidentityBorrowOperation().fsBorrowOperationId().flistBorrowCodepoints(), vec![0x1f600; 512].as_slice());
    let mut dictOperations = DecodedJournalObject::fdictCreateEmpty();
    let sOperationId = PythonString::fsCreateFromCodepoints(vec![0x1f600; 513])
        .map_err(|errorConstructor| format!("reviewer2 C05 decoded513 id fixture failed: {errorConstructor:?}"))?;
    dictOperations.fnInsertDecoded(sOperationId, DecodedJournalValue::Object(fdictBuildPreparedRecord("helper", PythonString::fsCreateFromUnicode("t"))));
    let jsonPayload = fjsonBuildJournal(dictOperations)?;
    match fjournalValidateDecodedJournal(&jsonPayload) {
        Err(errorRefusal @ JournalReadRefusal::Malformed(JournalReadError::InvalidOperationId)) => fnAssertUnicodeString(&errorRefusal.fsDescribe(), "journal record has an invalid operation id"),
        resultUnexpected => return Err(format!("reviewer2 C05 expected invalid513 id: {resultUnexpected:?}")),
    }
    let mut listExpectedCodepoints = vec![0x61; 511];
    listExpectedCodepoints.push(0xd800);
    let sTarget = PythonString::fsCreateFromCodepoints(listExpectedCodepoints.clone())
        .map_err(|errorConstructor| format!("reviewer2 C05 legal surrogate fixture rejected: {errorConstructor:?}"))?;
    let jsonPayload = fjsonBuildRecordJournal("r", fdictBuildPreparedRecord("helper", sTarget))?;
    let recordJournal = fjournalValidateDecodedJournal(&jsonPayload)
        .map_err(|errorRefusal| format!("reviewer2 C05 expected512 with lone surrogate valid: {errorRefusal:?}"))?;
    assert_eq!(recordJournal.flistBorrowOperations().len(), 1);
    assert_eq!(recordJournal.flistBorrowOperations()[0].fsBorrowTarget().flistBorrowCodepoints(), listExpectedCodepoints.as_slice());
    Ok(())
}

#[test]
fn fnReviewerTwoC06RetainEmptyInFlightMetadataAndWideIdentity() -> Result<(), String> {
    let mut dictRecord = fdictBuildPreparedRecord("unknown-future-kind", PythonString::fsCreateFromUnicode(""));
    for (sField, sText) in [("sState", "IN_FLIGHT"), ("sPreparedIso", ""), ("sInFlightIso", ""), ("sExpectedSha256", ""), ("sPriorSha256", ""), ("sNote", "")] {
        dictRecord.fnInsertDecoded(PythonString::fsCreateFromUnicode(sField), DecodedJournalValue::String(PythonString::fsCreateFromUnicode(sText)));
    }
    dictRecord.fnInsertDecoded(PythonString::fsCreateFromUnicode("iHolderPid"), DecodedJournalValue::Integer(fiBuildInteger("-1")?));
    dictRecord.fnInsertDecoded(PythonString::fsCreateFromUnicode("iOwnerGeneration"), DecodedJournalValue::Integer(fiBuildInteger("18446744073709551616")?));
    let mut dictOperations = DecodedJournalObject::fdictCreateEmpty();
    dictOperations.fnInsertDecoded(PythonString::fsCreateFromUnicode("op1"), DecodedJournalValue::Object(dictRecord));
    let mut dictPayload = DecodedJournalObject::fdictCreateEmpty();
    dictPayload.fnInsertDecoded(PythonString::fsCreateFromUnicode("iSchemaVersion"), DecodedJournalValue::Integer(fiBuildInteger("1")?));
    dictPayload.fnInsertDecoded(PythonString::fsCreateFromUnicode("sContainerName"), DecodedJournalValue::Null);
    dictPayload.fnInsertDecoded(PythonString::fsCreateFromUnicode("dictOperations"), DecodedJournalValue::Object(dictOperations));
    let recordJournal = fjournalValidateDecodedJournal(&DecodedJournalValue::Object(dictPayload))
        .map_err(|errorRefusal| format!("reviewer2 C06 expected empty in-flight values retained: {errorRefusal:?}"))?;
    assert_eq!(recordJournal.flistBorrowOperations().len(), 1);
    let recordOperation = &recordJournal.flistBorrowOperations()[0];
    assert_eq!(recordOperation.frecordReadState(), RecordState::InFlight);
    fnAssertUnicodeString(recordOperation.fsBorrowKind(), "unknown-future-kind");
    assert!(recordOperation.fsBorrowTarget().flistBorrowCodepoints().is_empty());
    assert!(recordOperation.fsBorrowPreparedIso().flistBorrowCodepoints().is_empty());
    for optionalsMetadata in [recordOperation.foptionalsBorrowInFlightIso(), recordOperation.foptionalsBorrowNote(), recordOperation.fidentityBorrowHolder().foptionalsBorrowExpectedSha256(), recordOperation.fidentityBorrowHolder().foptionalsBorrowPriorSha256()] {
        match optionalsMetadata {
            Some(sMetadata) => assert!(sMetadata.flistBorrowCodepoints().is_empty()),
            None => return Err("reviewer2 C06 lost present-but-empty metadata".into()),
        }
    }
    match recordOperation.fidentityBorrowHolder().foptionaliBorrowHolderPid() {
        Some(iHolderPid) => assert_eq!(iHolderPid.fsBorrowCanonicalDecimal(), "-1"),
        None => return Err("reviewer2 C06 lost negative holder pid".into()),
    }
    match recordOperation.fidentityBorrowHolder().foptionaliBorrowOwnerGeneration() {
        Some(iOwnerGeneration) => assert_eq!(iOwnerGeneration.fsBorrowCanonicalDecimal(), "18446744073709551616"),
        None => return Err("reviewer2 C06 lost wide generation".into()),
    }
    Ok(())
}

#[test]
fn fnReviewerTwoC08RequireTimestampForCancelButNotReconciliation() -> Result<(), String> {
    for (sState, bNeedsTimestamp) in [("CANCEL_REQUESTED", true), ("NEEDS_RECONCILIATION", false)] {
        let mut dictRecord = fdictBuildPreparedRecord("helper", PythonString::fsCreateFromUnicode("t"));
        dictRecord.fnInsertDecoded(PythonString::fsCreateFromUnicode("sState"), DecodedJournalValue::String(PythonString::fsCreateFromUnicode(sState)));
        let jsonPayload = fjsonBuildRecordJournal("op1", dictRecord)?;
        match fjournalValidateDecodedJournal(&jsonPayload) {
            Err(errorRefusal @ JournalReadRefusal::Malformed(JournalReadError::MissingInFlightIso { .. })) if bNeedsTimestamp => fnAssertUnicodeString(&errorRefusal.fsDescribe(), "record op1 is in flight without sInFlightIso"),
            Ok(recordJournal) if !bNeedsTimestamp => {
                assert_eq!(recordJournal.flistBorrowOperations().len(), 1);
                assert_eq!(recordJournal.flistBorrowOperations()[0].frecordReadState(), RecordState::NeedsReconciliation);
                assert!(recordJournal.flistBorrowOperations()[0].foptionalsBorrowInFlightIso().is_none());
                assert!(recordJournal.flistBorrowOperations()[0].foptionalsBorrowNote().is_none());
            }
            resultUnexpected => return Err(format!("reviewer2 C08 wrong state/timestamp classification: {resultUnexpected:?}")),
        }
    }
    Ok(())
}

#[test]
fn fnReviewerTwoC07RefuseMalformedSiblingAfterPoison() -> Result<(), String> {
    let mut dictOperations = DecodedJournalObject::fdictCreateEmpty();
    let mut dictPoisoned = fdictBuildPreparedRecord("unknown", PythonString::fsCreateFromUnicode("t"));
    dictPoisoned.fnInsertDecoded(PythonString::fsCreateFromUnicode("sState"), DecodedJournalValue::String(PythonString::fsCreateFromUnicode("NEEDS_RECONCILIATION")));
    dictOperations.fnInsertDecoded(PythonString::fsCreateFromUnicode("opPoison"), DecodedJournalValue::Object(dictPoisoned));
    let mut dictMalformed = fdictBuildPreparedRecord("file-write", PythonString::fsCreateFromUnicode("t"));
    dictMalformed.fnInsertDecoded(PythonString::fsCreateFromUnicode("sExpectedSha256"), DecodedJournalValue::Null);
    dictOperations.fnInsertDecoded(PythonString::fsCreateFromUnicode("opBad"), DecodedJournalValue::Object(dictMalformed));
    let jsonPayload = fjsonBuildJournal(dictOperations)?;
    match fjournalValidateDecodedJournal(&jsonPayload) {
        Err(errorRefusal @ JournalReadRefusal::Malformed(JournalReadError::FieldNotBoundedString { .. })) => fnAssertUnicodeString(&errorRefusal.fsDescribe(), "record opBad field sExpectedSha256 is not a bounded string"),
        resultUnexpected => return Err(format!("reviewer2 C07 expected whole refusal after poisoned sibling: {resultUnexpected:?}")),
    }
    Ok(())
}

#[test]
fn fnOracleARejectArrayAndNullTopLevelWithExactDetail() -> Result<(), String> {
    for jsonPayload in [DecodedJournalValue::Array(Vec::new()), DecodedJournalValue::Null] {
        match fjournalValidateDecodedJournal(&jsonPayload) {
            Err(errorRefusal @ JournalReadRefusal::Malformed(JournalReadError::TopLevelNotObject)) => {
                fnAssertUnicodeString(&errorRefusal.fsDescribe(), "journal top level is not an object");
            }
            resultUnexpected => return Err(format!("oracle blocking(a) expected malformed top-level object refusal: {resultUnexpected:?}")),
        }
    }
    Ok(())
}

#[test]
fn fnOracleBRejectMissingNullBooleanFloatSchemaWithExactDetail() -> Result<(), String> {
    let mut listPayloads = vec![DecodedJournalValue::Object(DecodedJournalObject::fdictCreateEmpty())];
    for jsonVersion in [DecodedJournalValue::Null, DecodedJournalValue::Boolean(true), DecodedJournalValue::Float(1.0)] {
        let mut dictPayload = DecodedJournalObject::fdictCreateEmpty();
        dictPayload.fnInsertDecoded(PythonString::fsCreateFromUnicode("iSchemaVersion"), jsonVersion);
        dictPayload.fnInsertDecoded(PythonString::fsCreateFromUnicode("dictOperations"), DecodedJournalValue::Object(DecodedJournalObject::fdictCreateEmpty()));
        listPayloads.push(DecodedJournalValue::Object(dictPayload));
    }
    for jsonPayload in listPayloads {
        match fjournalValidateDecodedJournal(&jsonPayload) {
            Err(errorRefusal @ JournalReadRefusal::Malformed(JournalReadError::NoIntegerSchemaVersion)) => {
                fnAssertUnicodeString(&errorRefusal.fsDescribe(), "journal has no integer iSchemaVersion");
            }
            resultUnexpected => return Err(format!("oracle blocking(b) expected missing/null/bool/float schema refusal: {resultUnexpected:?}")),
        }
    }
    Ok(())
}

#[test]
fn fnOracleCRejectTopAllowlistBeforeOperationsWithExactDetail() -> Result<(), String> {
    for bIncludeOperations in [true, false] {
        let mut dictPayload = DecodedJournalObject::fdictCreateEmpty();
        dictPayload.fnInsertDecoded(PythonString::fsCreateFromUnicode("iSchemaVersion"), DecodedJournalValue::Integer(fiBuildInteger("1")?));
        if bIncludeOperations {
            dictPayload.fnInsertDecoded(PythonString::fsCreateFromUnicode("dictOperations"), DecodedJournalValue::Object(DecodedJournalObject::fdictCreateEmpty()));
            dictPayload.fnInsertDecoded(PythonString::fsCreateFromUnicode("unexpected"), DecodedJournalValue::Null);
        } else {
            dictPayload.fnInsertDecoded(PythonString::fsCreateFromUnicode("extra"), DecodedJournalValue::Integer(fiBuildInteger("0")?));
        }
        match fjournalValidateDecodedJournal(&DecodedJournalValue::Object(dictPayload)) {
            Err(errorRefusal @ JournalReadRefusal::Malformed(JournalReadError::TopLevelNonAllowlistedKeys)) => {
                fnAssertUnicodeString(&errorRefusal.fsDescribe(), "journal carries non-allowlisted keys");
            }
            resultUnexpected => return Err(format!("oracle blocking(c) expected allowlist refusal before operations: {resultUnexpected:?}")),
        }
    }
    Ok(())
}

#[test]
fn fnOracleDRejectMissingNullArrayOperationsWithExactDetail() -> Result<(), String> {
    for optionaljsonOperations in [Some(DecodedJournalValue::Null), Some(DecodedJournalValue::Array(Vec::new())), None] {
        let mut dictPayload = DecodedJournalObject::fdictCreateEmpty();
        dictPayload.fnInsertDecoded(PythonString::fsCreateFromUnicode("iSchemaVersion"), DecodedJournalValue::Integer(fiBuildInteger("1")?));
        if let Some(jsonOperations) = optionaljsonOperations {
            dictPayload.fnInsertDecoded(PythonString::fsCreateFromUnicode("dictOperations"), jsonOperations);
        }
        match fjournalValidateDecodedJournal(&DecodedJournalValue::Object(dictPayload)) {
            Err(errorRefusal @ JournalReadRefusal::Malformed(JournalReadError::NoOperationsObject)) => {
                fnAssertUnicodeString(&errorRefusal.fsDescribe(), "journal has no dictOperations object");
            }
            resultUnexpected => return Err(format!("oracle blocking(d) expected operations-object refusal: {resultUnexpected:?}")),
        }
    }
    Ok(())
}

#[test]
fn fnOracleERejectEmptyIdBeforeNonObjectRecordWithExactDetail() -> Result<(), String> {
    for sOperationId in ["", "op"] {
        let mut dictOperations = DecodedJournalObject::fdictCreateEmpty();
        dictOperations.fnInsertDecoded(PythonString::fsCreateFromUnicode(sOperationId), DecodedJournalValue::Null);
        let jsonPayload = fjsonBuildJournal(dictOperations)?;
        match fjournalValidateDecodedJournal(&jsonPayload) {
            Err(errorRefusal) => {
                if sOperationId.is_empty() {
                    assert!(matches!(&errorRefusal, JournalReadRefusal::Malformed(JournalReadError::InvalidOperationId)));
                    fnAssertUnicodeString(&errorRefusal.fsDescribe(), "journal record has an invalid operation id");
                } else {
                    assert!(matches!(&errorRefusal, JournalReadRefusal::Malformed(JournalReadError::RecordNotObject { .. })));
                    fnAssertUnicodeString(&errorRefusal.fsDescribe(), "record op is not an object");
                }
            }
            resultUnexpected => return Err(format!("oracle blocking(e) expected id/object refusal: {resultUnexpected:?}")),
        }
    }
    Ok(())
}

#[test]
fn fnOracleFCheckRequiredBeforeUnknownLowercaseEmptyStateWithExactDetail() -> Result<(), String> {
    let mut dictPartial = DecodedJournalObject::fdictCreateEmpty();
    dictPartial.fnInsertDecoded(PythonString::fsCreateFromUnicode("sState"), DecodedJournalValue::String(PythonString::fsCreateFromUnicode("DONE")));
    dictPartial.fnInsertDecoded(PythonString::fsCreateFromUnicode("sKind"), DecodedJournalValue::String(PythonString::fsCreateFromUnicode("helper")));
    let jsonPayload = fjsonBuildRecordJournal("r", dictPartial)?;
    match fjournalValidateDecodedJournal(&jsonPayload) {
        Err(errorRefusal @ JournalReadRefusal::Malformed(JournalReadError::MissingRequiredField { .. })) => {
            fnAssertUnicodeString(&errorRefusal.fsDescribe(), "record r is missing sTarget");
        }
        resultUnexpected => return Err(format!("oracle blocking(f) expected required sTarget before unknown state: {resultUnexpected:?}")),
    }
    for sState in ["prepared", ""] {
        let mut dictRecord = fdictBuildPreparedRecord("helper", PythonString::fsCreateFromUnicode("t"));
        dictRecord.fnInsertDecoded(PythonString::fsCreateFromUnicode("sState"), DecodedJournalValue::String(PythonString::fsCreateFromUnicode(sState)));
        let jsonPayload = fjsonBuildRecordJournal("r", dictRecord)?;
        match fjournalValidateDecodedJournal(&jsonPayload) {
            Err(errorRefusal @ JournalReadRefusal::Malformed(JournalReadError::UnknownState { .. })) => {
                fnAssertUnicodeString(&errorRefusal.fsDescribe(), "record r has an unknown state");
            }
            resultUnexpected => return Err(format!("oracle blocking(f) expected unknown lowercase/empty state refusal: {resultUnexpected:?}")),
        }
    }
    Ok(())
}

#[test]
fn fnOracleGRejectInFlightWithoutTimestampWithExactDetail() -> Result<(), String> {
    let mut dictRecord = fdictBuildPreparedRecord("helper", PythonString::fsCreateFromUnicode("t"));
    dictRecord.fnInsertDecoded(PythonString::fsCreateFromUnicode("sState"), DecodedJournalValue::String(PythonString::fsCreateFromUnicode("IN_FLIGHT")));
    let jsonPayload = fjsonBuildRecordJournal("r", dictRecord)?;
    match fjournalValidateDecodedJournal(&jsonPayload) {
        Err(errorRefusal @ JournalReadRefusal::Malformed(JournalReadError::MissingInFlightIso { .. })) => {
            fnAssertUnicodeString(&errorRefusal.fsDescribe(), "record r is in flight without sInFlightIso");
        }
        resultUnexpected => return Err(format!("oracle blocking(g)/R16 expected missing in-flight timestamp refusal: {resultUnexpected:?}")),
    }
    Ok(())
}

#[test]
fn fnOracleHExposeMalformedAndRequiresUpgradeReadStates() -> Result<(), String> {
    let jsonPayload = DecodedJournalValue::Object(DecodedJournalObject::fdictCreateEmpty());
    match fjournalValidateDecodedJournal(&jsonPayload) {
        Err(errorRefusal @ JournalReadRefusal::Malformed(JournalReadError::NoIntegerSchemaVersion)) => {
            assert_eq!(errorRefusal.fsReadState(), "malformed");
            fnAssertUnicodeString(&errorRefusal.fsDescribe(), "journal has no integer iSchemaVersion");
        }
        resultUnexpected => return Err(format!("oracle blocking(h) expected malformed read-state mapping: {resultUnexpected:?}")),
    }
    let mut dictPayload = DecodedJournalObject::fdictCreateEmpty();
    dictPayload.fnInsertDecoded(PythonString::fsCreateFromUnicode("iSchemaVersion"), DecodedJournalValue::Integer(fiBuildInteger("2")?));
    match fjournalValidateDecodedJournal(&DecodedJournalValue::Object(dictPayload)) {
        Err(errorRefusal @ JournalReadRefusal::RequiresUpgrade { .. }) => {
            assert_eq!(errorRefusal.fsReadState(), "requiresUpgrade");
            fnAssertUnicodeString(&errorRefusal.fsDescribe(), "journal schema version 2 is newer than this build understands (1); upgrade vaibify before reconciling this container");
        }
        resultUnexpected => return Err(format!("oracle blocking(h) expected requiresUpgrade read-state mapping: {resultUnexpected:?}")),
    }
    Ok(())
}


#[test]
fn fnContractRetainAllClosedFieldNamesAndProjectedValues() -> Result<(), String> {
    let listExpected = [
        ("sNote", "note", false), ("iOwnerGeneration", "18446744073709551616", true),
        ("sDockerContainerId", "container", false), ("sState", "IN_FLIGHT", false),
        ("iHolderProcessGroup", "-20", true), ("sPriorSha256", "prior", false),
        ("sTarget", "target", false), ("sInFlightIso", "flight", false),
        ("sKind", "custom-kind", false), ("sReservationLabel", "reservation", false),
        ("sExpectedSha256", "expected", false), ("iHolderPid", "0", true),
        ("sPreparedIso", "prepared", false), ("sDockerExecId", "exec", false),
    ];
    let mut dictRecord = DecodedJournalObject::fdictCreateEmpty();
    for (sField, sValue, bInteger) in listExpected {
        let jsonValue = if bInteger { DecodedJournalValue::Integer(fiBuildInteger(sValue)?) }
            else { DecodedJournalValue::String(PythonString::fsCreateFromUnicode(sValue)) };
        dictRecord.fnInsertDecoded(PythonString::fsCreateFromUnicode(sField), jsonValue);
    }
    let jsonPayload = fjsonBuildRecordJournal("distinct-operation", dictRecord)?;
    let journalOriginal = fjournalValidateDecodedJournal(&jsonPayload)
        .map_err(|errorRefusal| format!("closed field fixture refused: {errorRefusal:?}"))?;
    let recordOperation = &journalOriginal.flistBorrowOperations()[0];
    assert_eq!(recordOperation.flistBorrowFieldNames().iter().map(|recordField| recordField.fsReadName()).collect::<Vec<_>>(),
        listExpected.iter().map(|(sField, _, _)| *sField).collect::<Vec<_>>());
    let dictProjected = recordOperation.fdictProjectDecoded();
    assert_eq!(dictProjected.flistBorrowEntries().len(), 14);
    for ((sActualKey, jsonActual), (sField, sValue, bInteger)) in dictProjected.flistBorrowEntries().iter().zip(listExpected) {
        fnAssertUnicodeString(sActualKey, sField);
        match (jsonActual, bInteger) {
            (DecodedJournalValue::Integer(iActual), true) => assert_eq!(iActual.fsBorrowCanonicalDecimal(), sValue),
            (DecodedJournalValue::String(sActual), false) => fnAssertUnicodeString(sActual, sValue),
            _ => return Err(format!("projection changed the type of {sField}")),
        }
    }
    Ok(())
}

#[test]
fn fnContractAppendTypedFieldNamesOnceAndKeepCloneIndependent() -> Result<(), String> {
    use vaibify_domain::operationJournal::{HolderField, HolderUpdate, JournalV1, KnownOperationKind};
    let mut journalOriginal = JournalV1::fjournalCreateEmpty();
    let identityOperation = journalOriginal.fidentityPrepareOperation(
        PythonString::fsCreateFromUnicode("a"), KnownOperationKind::Helper,
        PythonString::fsCreateFromUnicode("target"), PythonString::fsCreateFromUnicode("prepared"),
    ).map_err(|errorRefusal| format!("prepare failed: {errorRefusal:?}"))?;
    let mut recordUpdate = HolderUpdate::frecordCreateEmpty();
    recordUpdate.fnInsert(HolderField::DockerExecId(PythonString::fsCreateFromUnicode("exec")))
        .map_err(|errorRefusal| format!("exec update failed: {errorRefusal:?}"))?;
    recordUpdate.fnInsert(HolderField::HolderPid(fiBuildInteger("-1")?))
        .map_err(|errorRefusal| format!("pid update failed: {errorRefusal:?}"))?;
    journalOriginal.fnPromoteOperation(&identityOperation, &recordUpdate, PythonString::fsCreateFromUnicode("flight"))
        .map_err(|errorRefusal| format!("promote failed: {errorRefusal:?}"))?;
    journalOriginal.fnAmendHolder(&identityOperation, &recordUpdate)
        .map_err(|errorRefusal| format!("same holder amendment failed: {errorRefusal:?}"))?;
    let journalClone = journalOriginal.clone();
    for sNote in ["first", "second"] {
        journalOriginal.fnMarkNeedsReconciliation(&identityOperation, &PythonString::fsCreateFromUnicode(sNote))
            .map_err(|errorRefusal| format!("mark failed: {errorRefusal:?}"))?;
    }
    let recordOriginal = &journalOriginal.flistBorrowOperations()[0];
    let recordClone = &journalClone.flistBorrowOperations()[0];
    assert_eq!(recordOriginal.flistBorrowFieldNames().iter().map(|recordField| recordField.fsReadName()).collect::<Vec<_>>(),
        ["sState", "sKind", "sTarget", "sPreparedIso", "sDockerExecId", "iHolderPid", "sInFlightIso", "sNote"]);
    assert_eq!(recordClone.flistBorrowFieldNames().iter().map(|recordField| recordField.fsReadName()).collect::<Vec<_>>(),
        ["sState", "sKind", "sTarget", "sPreparedIso", "sDockerExecId", "iHolderPid", "sInFlightIso"]);
    assert_eq!(recordClone.frecordReadState(), RecordState::InFlight);
    assert!(recordClone.foptionalsBorrowNote().is_none());
    let sNote = recordOriginal.foptionalsBorrowNote().ok_or("updated note missing")?;
    fnAssertUnicodeString(sNote, "second");
    Ok(())
}
