//! Pure decisions over the normalized payload; the adapter owns every file effect.
use super::*;

#[derive(Clone, Debug)]
pub enum JournalDecision {
    Write(DecodedJournalValue),
    Remove,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum JournalDecisionRefusal {
    Unreadable(JournalReadRefusal),
    InvalidTransition(JournalMutationRefusal),
    EmptyHolderIdentity,
    OperationMissing { sOperationId: PythonString },
    NotInFlight { sOperationId: PythonString, recordState: RecordState },
    HolderIdentityChanged { sOperationId: PythonString, sIdentityKey: PythonString },
    NeedsReconciliation { sOperationId: PythonString },
}

impl RecordState {
    pub fn fsReadName(self) -> &'static str {
        match self {
            Self::Prepared => "PREPARED",
            Self::InFlight => "IN_FLIGHT",
            Self::CancelRequested => "CANCEL_REQUESTED",
            Self::NeedsReconciliation => "NEEDS_RECONCILIATION",
        }
    }
}

/// The caller normalizes the header and preserves its original lookup preconditions.
pub fn frecordDecideJournalMutation(
    jsonPayload: &DecodedJournalValue,
    sOperationId: &PythonString,
    recordTransition: PureJournalTransition<'_>,
) -> Result<JournalDecision, JournalDecisionRefusal> {
    if matches!(recordTransition, PureJournalTransition::AmendHolder(recordUpdate)
        if recordUpdate.flistBorrowFields().is_empty())
    {
        return Err(JournalDecisionRefusal::EmptyHolderIdentity);
    }
    let journalOriginal = fjournalValidateDecodedJournal(jsonPayload)
        .map_err(JournalDecisionRefusal::Unreadable)?;
    let recordNext = journalOriginal.frecordApplyPureTransition(
        sOperationId, recordTransition,
    ).map_err(|errorRefusal| {
        ferrorDescribeDecisionRefusal(
            errorRefusal, &journalOriginal, sOperationId, recordTransition,
        )
    })?;
    if recordNext.recordCommitIntent == JournalCommitIntent::Remove {
        return Ok(JournalDecision::Remove);
    }
    let mut jsonNext = jsonPayload.clone();
    fnInstallDecidedRecord(
        &mut jsonNext, sOperationId, &recordNext.journalNext, recordTransition,
    )?;
    Ok(JournalDecision::Write(jsonNext))
}

fn ferrorDescribeDecisionRefusal(
    errorRefusal: JournalMutationRefusal,
    journalOriginal: &JournalV1,
    sOperationId: &PythonString,
    recordTransition: PureJournalTransition<'_>,
) -> JournalDecisionRefusal {
    let identityOperation = OperationIdentity { sOperationId: sOperationId.clone() };
    let optionalrecordTarget = journalOriginal.foptionalrecordFind(&identityOperation);
    match errorRefusal {
        JournalMutationRefusal::EmptyHolderIdentity => JournalDecisionRefusal::EmptyHolderIdentity,
        JournalMutationRefusal::OperationMissing => JournalDecisionRefusal::OperationMissing {
            sOperationId: sOperationId.clone(),
        },
        JournalMutationRefusal::NotInFlight => match optionalrecordTarget {
            Some(recordTarget) => JournalDecisionRefusal::NotInFlight {
                sOperationId: sOperationId.clone(), recordState: recordTarget.frecordReadState(),
            },
            None => JournalDecisionRefusal::OperationMissing { sOperationId: sOperationId.clone() },
        },
        JournalMutationRefusal::HolderIdentityChanged => {
            if let (Some(recordTarget), PureJournalTransition::AmendHolder(recordUpdate)) = (
                optionalrecordTarget, recordTransition,
            ) {
                if let Some(recordField) = recordTarget.foptionalrecordFindHolderConflict(recordUpdate) {
                    return JournalDecisionRefusal::HolderIdentityChanged {
                        sOperationId: sOperationId.clone(),
                        sIdentityKey: PythonString::fsCreateFromUnicode(recordField.fsReadFieldName()),
                    };
                }
            }
            JournalDecisionRefusal::InvalidTransition(JournalMutationRefusal::HolderIdentityChanged)
        }
        JournalMutationRefusal::NeedsReconciliation => JournalDecisionRefusal::NeedsReconciliation {
            sOperationId: sOperationId.clone(),
        },
        errorOther => JournalDecisionRefusal::InvalidTransition(errorOther),
    }
}

fn fnInstallDecidedRecord(
    jsonPayload: &mut DecodedJournalValue,
    sOperationId: &PythonString,
    journalNext: &JournalV1,
    recordTransition: PureJournalTransition<'_>,
) -> Result<(), JournalDecisionRefusal> {
    let DecodedJournalValue::Object(dictPayload) = jsonPayload else {
        return Err(JournalDecisionRefusal::Unreadable(JournalReadError::TopLevelNotObject.into()));
    };
    let sOperationsKey = PythonString::fsCreateFromUnicode("dictOperations");
    let Some(DecodedJournalValue::Object(dictOperations)) =
        dictPayload.foptionaljsonFindMutable(&sOperationsKey)
    else {
        return Err(JournalDecisionRefusal::Unreadable(JournalReadError::NoOperationsObject.into()));
    };
    if matches!(recordTransition, PureJournalTransition::Settle) {
        let _ = dictOperations.fbRemoveDecoded(sOperationId);
    } else {
        let identityOperation = OperationIdentity { sOperationId: sOperationId.clone() };
        let recordNext = journalNext.foptionalrecordFind(&identityOperation)
            .ok_or_else(|| JournalDecisionRefusal::OperationMissing {
                sOperationId: sOperationId.clone(),
            })?;
        dictOperations.fnInsertDecoded(
            sOperationId.clone(), DecodedJournalValue::Object(recordNext.fdictProjectDecoded()),
        );
    }
    Ok(())
}

impl JournalRecord {
    pub fn fdictProjectDecoded(&self) -> DecodedJournalObject {
        let mut dictRecord = DecodedJournalObject::fdictCreateEmpty();
        for sField in &self.listFieldNames {
            if let Some(jsonField) = self.foptionaljsonProjectField(sField) {
                dictRecord.fnInsertDecoded(sField.clone(), jsonField);
            }
        }
        dictRecord
    }

    fn foptionaljsonProjectField(&self, sField: &PythonString) -> Option<DecodedJournalValue> {
        if sField.fbEqualsUnicode("sState") {
            return Some(DecodedJournalValue::String(
                PythonString::fsCreateFromUnicode(self.recordState.fsReadName()),
            ));
        }
        if sField.fbEqualsUnicode("sKind") {
            return Some(DecodedJournalValue::String(self.sKind.clone()));
        }
        if sField.fbEqualsUnicode("sTarget") {
            return Some(DecodedJournalValue::String(self.sTarget.clone()));
        }
        if sField.fbEqualsUnicode("sPreparedIso") {
            return Some(DecodedJournalValue::String(self.sPreparedIso.clone()));
        }
        if sField.fbEqualsUnicode("sInFlightIso") {
            return self.optionalsInFlightIso.clone().map(DecodedJournalValue::String);
        }
        if sField.fbEqualsUnicode("sNote") {
            return self.optionalsNote.clone().map(DecodedJournalValue::String);
        }
        let identityHolder = &self.identityHolder;
        if sField.fbEqualsUnicode("iHolderPid") {
            return identityHolder.optionaliHolderPid.clone().map(DecodedJournalValue::Integer);
        }
        if sField.fbEqualsUnicode("iHolderProcessGroup") {
            return identityHolder.optionaliHolderProcessGroup.clone().map(DecodedJournalValue::Integer);
        }
        if sField.fbEqualsUnicode("iOwnerGeneration") {
            return identityHolder.optionaliOwnerGeneration.clone().map(DecodedJournalValue::Integer);
        }
        if sField.fbEqualsUnicode("sDockerExecId") {
            return identityHolder.optionalsDockerExecId.clone().map(DecodedJournalValue::String);
        }
        if sField.fbEqualsUnicode("sDockerContainerId") {
            return identityHolder.optionalsDockerContainerId.clone().map(DecodedJournalValue::String);
        }
        if sField.fbEqualsUnicode("sReservationLabel") {
            return identityHolder.optionalsReservationLabel.clone().map(DecodedJournalValue::String);
        }
        if sField.fbEqualsUnicode("sExpectedSha256") {
            return identityHolder.optionalsExpectedSha256.clone().map(DecodedJournalValue::String);
        }
        if sField.fbEqualsUnicode("sPriorSha256") {
            return identityHolder.optionalsPriorSha256.clone().map(DecodedJournalValue::String);
        }
        None
    }
}
