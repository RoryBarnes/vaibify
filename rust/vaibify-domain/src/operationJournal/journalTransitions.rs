//! Pure journal write transitions; persistence and holder proof belong to runtime.
use super::*;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum JournalCommitIntent { Write, Remove }

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum KnownOperationKind { Start, Exec, Terminal, Helper, HostExec, FileWrite }

impl KnownOperationKind {
    pub fn fsReadName(self) -> &'static str {
        match self {
            Self::Start => "start", Self::Exec => "exec", Self::Terminal => "terminal",
            Self::Helper => "helper", Self::HostExec => "host-exec", Self::FileWrite => "file-write",
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum JournalMutationRefusal {
    InvalidOperationId, InvalidTarget, FieldTooLong, JournalFull, OperationAlreadyExists,
    OperationMissing, EmptyHolderIdentity, NotPrepared, NotInFlight, HolderIdentityChanged,
    NeedsReconciliation,
}

impl JournalMutationRefusal {
    pub fn fsDescribe(&self) -> &'static str {
        match self {
            Self::InvalidOperationId => "The operation id must be a nonempty bounded Python string",
            Self::InvalidTarget => "The intended target must be a nonempty bounded string",
            Self::FieldTooLong => "Journal metadata exceeds 512 Python codepoints",
            Self::JournalFull => "The operation journal is full",
            Self::OperationAlreadyExists => "The operation id already exists; never overwrite an existing operation",
            Self::OperationMissing => "No journal record exists for this operation",
            Self::EmptyHolderIdentity => "Promotion requires at least one typed holder identity field",
            Self::NotPrepared => "Only a PREPARED operation can be promoted to IN_FLIGHT",
            Self::NotInFlight => "Only an IN_FLIGHT operation accepts this transition",
            Self::HolderIdentityChanged => "Holder amendment may add identity but never rewrite it",
            Self::NeedsReconciliation => "This record needs reconciliation and refuses ordinary settlement",
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum HolderField {
    HolderPid(JournalInteger), HolderProcessGroup(JournalInteger), OwnerGeneration(JournalInteger),
    DockerExecId(PythonString), DockerContainerId(PythonString), ReservationLabel(PythonString),
    ExpectedSha256(PythonString), PriorSha256(PythonString),
}

impl HolderField {
    pub fn fsReadFieldName(&self) -> &'static str {
        self.frecordReadField().fsReadName()
    }

    fn frecordReadField(&self) -> JournalRecordField {
        match self {
            Self::HolderPid(_) => JournalRecordField::HolderPid,
            Self::HolderProcessGroup(_) => JournalRecordField::HolderProcessGroup,
            Self::OwnerGeneration(_) => JournalRecordField::OwnerGeneration,
            Self::DockerExecId(_) => JournalRecordField::DockerExecId,
            Self::DockerContainerId(_) => JournalRecordField::DockerContainerId,
            Self::ReservationLabel(_) => JournalRecordField::ReservationLabel,
            Self::ExpectedSha256(_) => JournalRecordField::ExpectedSha256,
            Self::PriorSha256(_) => JournalRecordField::PriorSha256,
        }
    }
}

/// At most eight distinct fields. Replacement retains the first field position.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct HolderUpdate { listFields: Vec<HolderField> }

impl HolderUpdate {
    pub fn frecordCreateEmpty() -> Self { Self { listFields: Vec::new() } }

    pub fn fnInsert(&mut self, recordField: HolderField) -> Result<(), JournalMutationRefusal> {
        let optionalsText = match &recordField {
            HolderField::DockerExecId(sText) | HolderField::DockerContainerId(sText)
            | HolderField::ReservationLabel(sText) | HolderField::ExpectedSha256(sText)
            | HolderField::PriorSha256(sText) => Some(sText), _ => None,
        };
        if optionalsText.is_some_and(|sText| sText.fiReadLength() > I_MAXIMUM_STRING_LENGTH) {
            return Err(JournalMutationRefusal::FieldTooLong);
        }
        if let Some(recordExisting) = self.listFields.iter_mut().find(|recordExisting| {
            recordExisting.frecordReadField() == recordField.frecordReadField()
        }) { *recordExisting = recordField; } else { self.listFields.push(recordField); }
        Ok(())
    }

    pub fn flistBorrowFields(&self) -> &[HolderField] { &self.listFields }
}

impl JournalHolderIdentity {
    pub fn fbMatchesUpdate(&self, recordUpdate: &HolderUpdate) -> bool {
        recordUpdate.listFields.iter().all(|recordField| match recordField {
            HolderField::HolderPid(iValue) => self.optionaliHolderPid.as_ref() == Some(iValue),
            HolderField::HolderProcessGroup(iValue) => self.optionaliHolderProcessGroup.as_ref() == Some(iValue),
            HolderField::OwnerGeneration(iValue) => self.optionaliOwnerGeneration.as_ref() == Some(iValue),
            HolderField::DockerExecId(sValue) => self.optionalsDockerExecId.as_ref() == Some(sValue),
            HolderField::DockerContainerId(sValue) => self.optionalsDockerContainerId.as_ref() == Some(sValue),
            HolderField::ReservationLabel(sValue) => self.optionalsReservationLabel.as_ref() == Some(sValue),
            HolderField::ExpectedSha256(sValue) => self.optionalsExpectedSha256.as_ref() == Some(sValue),
            HolderField::PriorSha256(sValue) => self.optionalsPriorSha256.as_ref() == Some(sValue),
        })
    }

    fn fnApplyField(&mut self, recordField: &HolderField) {
        match recordField {
            HolderField::HolderPid(iValue) => self.optionaliHolderPid = Some(iValue.clone()),
            HolderField::HolderProcessGroup(iValue) => self.optionaliHolderProcessGroup = Some(iValue.clone()),
            HolderField::OwnerGeneration(iValue) => self.optionaliOwnerGeneration = Some(iValue.clone()),
            HolderField::DockerExecId(sValue) => self.optionalsDockerExecId = Some(sValue.clone()),
            HolderField::DockerContainerId(sValue) => self.optionalsDockerContainerId = Some(sValue.clone()),
            HolderField::ReservationLabel(sValue) => self.optionalsReservationLabel = Some(sValue.clone()),
            HolderField::ExpectedSha256(sValue) => self.optionalsExpectedSha256 = Some(sValue.clone()),
            HolderField::PriorSha256(sValue) => self.optionalsPriorSha256 = Some(sValue.clone()),
        }
    }
}

impl JournalV1 {
    pub fn fjournalCreateEmpty() -> Self { Self { listOperations: Vec::new() } }

    pub fn foptionalrecordFind(&self, identityOperation: &OperationIdentity) -> Option<&JournalRecord> {
        self.listOperations.iter().find(|recordOperation| recordOperation.identityOperation == *identityOperation)
    }

    pub fn fidentityPrepareOperation(&mut self, sOperationId: PythonString,
        recordOperationKind: KnownOperationKind, sTarget: PythonString, sPreparedIso: PythonString,
    ) -> Result<OperationIdentity, JournalMutationRefusal> {
        if sOperationId.fiReadLength() == 0 || sOperationId.fiReadLength() > I_MAXIMUM_STRING_LENGTH { return Err(JournalMutationRefusal::InvalidOperationId); }
        if sTarget.fiReadLength() == 0 || sTarget.fiReadLength() > I_MAXIMUM_STRING_LENGTH { return Err(JournalMutationRefusal::InvalidTarget); }
        if sPreparedIso.fiReadLength() > I_MAXIMUM_STRING_LENGTH { return Err(JournalMutationRefusal::FieldTooLong); }
        if self.listOperations.len() >= I_MAXIMUM_RECORDS { return Err(JournalMutationRefusal::JournalFull); }
        let identityOperation = OperationIdentity { sOperationId };
        if self.foptionalrecordFind(&identityOperation).is_some() { return Err(JournalMutationRefusal::OperationAlreadyExists); }
        self.listOperations.push(JournalRecord {
            identityOperation: identityOperation.clone(), recordState: RecordState::Prepared,
            sKind: PythonString::fsCreateFromUnicode(recordOperationKind.fsReadName()), sTarget, sPreparedIso,
            optionalsInFlightIso: None, optionalsNote: None,
            identityHolder: JournalHolderIdentity { optionaliHolderPid: None, optionaliHolderProcessGroup: None,
                optionaliOwnerGeneration: None, optionalsDockerExecId: None, optionalsDockerContainerId: None,
                optionalsReservationLabel: None, optionalsExpectedSha256: None, optionalsPriorSha256: None },
            listFieldNames: alloc::vec![JournalRecordField::State, JournalRecordField::Kind,
                JournalRecordField::Target, JournalRecordField::PreparedIso],
        });
        Ok(identityOperation)
    }

    fn frecordRequire(&mut self, identityOperation: &OperationIdentity) -> Result<&mut JournalRecord, JournalMutationRefusal> {
        self.listOperations.iter_mut().find(|recordOperation| recordOperation.identityOperation == *identityOperation)
            .ok_or(JournalMutationRefusal::OperationMissing)
    }

    pub fn fnPromoteOperation(&mut self, identityOperation: &OperationIdentity,
        recordUpdate: &HolderUpdate, sInFlightIso: PythonString,
    ) -> Result<(), JournalMutationRefusal> {
        if recordUpdate.listFields.is_empty() { return Err(JournalMutationRefusal::EmptyHolderIdentity); }
        if sInFlightIso.fiReadLength() > I_MAXIMUM_STRING_LENGTH { return Err(JournalMutationRefusal::FieldTooLong); }
        let recordOperation = self.frecordRequire(identityOperation)?;
        if recordOperation.recordState != RecordState::Prepared { return Err(JournalMutationRefusal::NotPrepared); }
        for recordField in &recordUpdate.listFields { recordOperation.fnApplyHolderField(recordField); }
        recordOperation.recordState = RecordState::InFlight;
        recordOperation.optionalsInFlightIso = Some(sInFlightIso);
        recordOperation.fnRetainFieldName(JournalRecordField::InFlightIso);
        Ok(())
    }

    pub fn fnAmendHolder(&mut self, identityOperation: &OperationIdentity, recordUpdate: &HolderUpdate) -> Result<(), JournalMutationRefusal> {
        if recordUpdate.listFields.is_empty() { return Err(JournalMutationRefusal::EmptyHolderIdentity); }
        let recordOperation = self.frecordRequire(identityOperation)?;
        if recordOperation.recordState != RecordState::InFlight { return Err(JournalMutationRefusal::NotInFlight); }
        if recordOperation.foptionalrecordFindHolderConflict(recordUpdate).is_some() {
            return Err(JournalMutationRefusal::HolderIdentityChanged);
        }
        for recordField in &recordUpdate.listFields { recordOperation.fnApplyHolderField(recordField); }
        Ok(())
    }

    fn fnRequireCancelInFlight(recordOperation: &JournalRecord) -> Result<(), JournalMutationRefusal> {
        if recordOperation.recordState != RecordState::InFlight { return Err(JournalMutationRefusal::NotInFlight); }
        Ok(())
    }

    pub fn fnRequestCancel(&mut self, identityOperation: &OperationIdentity) -> Result<(), JournalMutationRefusal> {
        let recordOperation = self.frecordRequire(identityOperation)?;
        Self::fnRequireCancelInFlight(recordOperation)?;
        recordOperation.recordState = RecordState::CancelRequested;
        Ok(())
    }

    pub fn fnMarkNeedsReconciliation(&mut self, identityOperation: &OperationIdentity, sNote: &PythonString) -> Result<(), JournalMutationRefusal> {
        let recordOperation = self.frecordRequire(identityOperation)?;
        recordOperation.recordState = RecordState::NeedsReconciliation;
        if sNote.fiReadLength() != 0 {
            recordOperation.optionalsNote = Some(PythonString { listCodepoints: sNote.listCodepoints.iter().copied().take(I_MAXIMUM_STRING_LENGTH).collect() });
            recordOperation.fnRetainFieldName(JournalRecordField::Note);
        }
        Ok(())
    }

    /// Pure transition only; runtime must establish holder/effect settlement under its lock.
    pub fn fnSettleOperation(&mut self, identityOperation: &OperationIdentity) -> Result<(), JournalMutationRefusal> {
        if self.frecordRequire(identityOperation)?.recordState == RecordState::NeedsReconciliation { return Err(JournalMutationRefusal::NeedsReconciliation); }
        self.listOperations.retain(|recordOperation| recordOperation.identityOperation != *identityOperation);
        Ok(())
    }
}

impl JournalRecord {
    pub(super) fn foptionalrecordFindHolderConflict<'a>(
        &self, recordUpdate: &'a HolderUpdate,
    ) -> Option<&'a HolderField> {
        for recordField in &recordUpdate.listFields {
            if self.listFieldNames.contains(&recordField.frecordReadField()) {
                let recordOneField = HolderUpdate {
                    listFields: alloc::vec![recordField.clone()],
                };
                if !self.identityHolder.fbMatchesUpdate(&recordOneField) {
                    return Some(recordField);
                }
            }
        }
        None
    }
    fn fnRetainFieldName(&mut self, recordField: JournalRecordField) {
        if !self.listFieldNames.contains(&recordField) {
            self.listFieldNames.push(recordField);
        }
    }
    fn fnApplyHolderField(&mut self, recordField: &HolderField) {
        self.identityHolder.fnApplyField(recordField);
        self.fnRetainFieldName(recordField.frecordReadField());
    }
}

/// Effect-free selection of the supported journal mutation decisions.
#[derive(Clone, Copy)]
pub enum PureJournalTransition<'a> {
    AmendHolder(&'a HolderUpdate),
    RequestCancel,
    MarkNeedsReconciliation(Option<&'a PythonString>),
    Settle,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct PureJournalTransitionResult {
    pub journalNext: JournalV1,
    pub recordCommitIntent: JournalCommitIntent,
}

impl JournalV1 {
    /// Return a candidate next value; this never proves holder death or commits a file.
    pub fn frecordApplyPureTransition(&self, sOperationId: &PythonString,
        recordTransition: PureJournalTransition<'_>,
    ) -> Result<PureJournalTransitionResult, JournalMutationRefusal> {
        if matches!(recordTransition, PureJournalTransition::RequestCancel) {
            let recordOperation = self.listOperations.iter().find(|recordOperation| {
                recordOperation.identityOperation.fsBorrowOperationId() == sOperationId
            }).ok_or(JournalMutationRefusal::OperationMissing)?;
            Self::fnRequireCancelInFlight(recordOperation)?;
        }
        let identityOperation = OperationIdentity { sOperationId: sOperationId.clone() };
        let mut journalNext = self.clone();
        match recordTransition {
            PureJournalTransition::AmendHolder(recordUpdate) => {
                journalNext.fnAmendHolder(&identityOperation, recordUpdate)?;
            }
            PureJournalTransition::RequestCancel => journalNext.fnRequestCancel(&identityOperation)?,
            PureJournalTransition::MarkNeedsReconciliation(optionalsNote) => {
                let sEmptyNote = PythonString::fsCreateFromUnicode("");
                journalNext.fnMarkNeedsReconciliation(
                    &identityOperation, optionalsNote.unwrap_or(&sEmptyNote),
                )?;
            }
            PureJournalTransition::Settle => journalNext.fnSettleOperation(&identityOperation)?,
        }
        let recordCommitIntent = if journalNext.flistBorrowOperations().is_empty() {
            JournalCommitIntent::Remove
        } else {
            JournalCommitIntent::Write
        };
        Ok(PureJournalTransitionResult { journalNext, recordCommitIntent })
    }
}
