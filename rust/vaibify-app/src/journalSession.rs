//! Read-modify-write under an already admitted canonical resource lease.
#![deny(unsafe_code)]

use std::collections::BTreeSet;
use std::fmt;
use std::sync::Arc;
use vaibify_domain::resourceIdentity::{BrowserSessionIdentity, LeaseIdentity, ResourceId, ResourceName};
use vaibify_domain::operationJournal::{
    fjournalValidateDecodedJournal, frecordDecideJournalMutation,
    DecodedJournalObject, DecodedJournalValue, HolderField, HolderUpdate, JournalDecision,
    JournalDecisionRefusal, JournalInteger, JournalMutationRefusal, JournalReadRefusal, JournalRecord,
    JournalV1, KnownOperationKind, OperationIdentity, PureJournalTransition, PythonString, RecordState,
};
use vaibify_runtime::ownershipRegistry::{OwnershipSnapshot, RuntimeOwnershipRegistry, StartReservation};
use crate::browserBootstrap::FailedStartPhysicalSettlement;
use crate::canonicalJournalOwner::{JournalOwnerError, StartedContainerCommit};
use crate::journalDiskCapture::{JournalDiskCapture, JournalDiskSnapshot};
use crate::journalDiskStore::{frecordStoreJournalSnapshot, JournalStoreError, JournalStoreReceipt};
use crate::journalJsonNumber::JournalIntegerDigitPolicy;
use crate::journalResourceLease::{JournalResourceError, JournalResourceLease};
use crate::journalSnapshotClassification::{JournalCaptureOutcome, JournalJsonDiagnosticProfile};
use crate::ownedChild::{OwnedChildRefusal, ReservedStartTask};
use crate::resourceAcquisition::lifecycleLock::ClaimLifecycleLockError;

/// An observed byte identity, not holder-death evidence or a resource capability.
#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) enum JournalSessionVersion {
    Absent,
    Captured(String),
}

pub(crate) enum JournalSessionError {
    Admission(JournalResourceError),
    SnapshotAuthority { errorResource: JournalResourceError, recordSnapshot: JournalDiskSnapshot },
    CapturedRootChanged {
        tExpected: (u64, u64), tObserved: (u64, u64), recordSnapshot: JournalDiskSnapshot,
    },
    Unwritable(JournalDiskSnapshot),
    Domain(JournalReadRefusal),
    Transition(JournalMutationRefusal),
    Decision(JournalDecisionRefusal),
    Store(JournalStoreError),
    StaleSnapshot,
    DuplicateReconcileId(PythonString),
    MissingReconcileId(PythonString),
    InvalidProjection,
    StartNotPrepared(RecordState),
    WrongStartKind(PythonString),
    WrongStartTarget(PythonString),
    Quarantined(JournalRecord),
    AbsentAtIdentityCheck,
    StartPreparationChanged,
    StartPromotionChanged,
    StartAmendmentChanged,
    StartTask(OwnedChildRefusal),
    StartStoreUnconfirmed(JournalStoreReceipt),
    StartStoreAuthority { errorResource: JournalResourceError, recordReceipt: JournalStoreReceipt },
}

impl fmt::Debug for JournalSessionError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        let sKind = match self {
            Self::Admission(_) => "Admission", Self::SnapshotAuthority { .. } => "SnapshotAuthority",
            Self::CapturedRootChanged { .. } => "CapturedRootChanged", Self::Unwritable(_) => "Unwritable",
            Self::Domain(_) => "Domain", Self::Transition(_) => "Transition", Self::Decision(_) => "Decision",
            Self::Store(_) => "Store", Self::StaleSnapshot => "StaleSnapshot",
            Self::DuplicateReconcileId(_) => "DuplicateReconcileId",
            Self::MissingReconcileId(_) => "MissingReconcileId", Self::InvalidProjection => "InvalidProjection",
            Self::StartNotPrepared(_) => "StartNotPrepared",
            Self::WrongStartKind(_) => "WrongStartKind", Self::WrongStartTarget(_) => "WrongStartTarget",
            Self::Quarantined(_) => "Quarantined", Self::AbsentAtIdentityCheck => "AbsentAtIdentityCheck",
            Self::StartPreparationChanged => "StartPreparationChanged",
            Self::StartPromotionChanged => "StartPromotionChanged",
            Self::StartAmendmentChanged => "StartAmendmentChanged",
            Self::StartTask(_) => "StartTask",
            Self::StartStoreUnconfirmed(_) => "StartStoreUnconfirmed",
            Self::StartStoreAuthority { .. } => "StartStoreAuthority",
        };
        formatter.write_str(sKind)
    }
}

struct LoadedSessionJournal {
    recordVersion: JournalSessionVersion,
    jsonPayload: DecodedJournalValue,
}

/// No issuer, path constructor, release policy, launch or liveness probe lives here.
#[must_use]
pub(crate) struct JournalSession {
    recordLease: JournalResourceLease,
    recordPolicy: JournalIntegerDigitPolicy,
    recordProfile: JournalJsonDiagnosticProfile,
}

impl JournalSession {
    pub(crate) fn frecordCreate(
        recordLease: JournalResourceLease, recordPolicy: JournalIntegerDigitPolicy,
        recordProfile: JournalJsonDiagnosticProfile,
    ) -> Self {
        Self { recordLease, recordPolicy, recordProfile }
    }

    /// Return the same lease; the actual owner retains its cleanup/release duties.
    pub(crate) fn frecordIntoLease(self) -> JournalResourceLease {
        self.recordLease
    }

    pub(crate) fn fnReleaseDrainedOwner(
        &mut self, dictRegistry: &mut RuntimeOwnershipRegistry, recordOwner: &OwnershipSnapshot,
        identityBrowser: &BrowserSessionIdentity, identityLease: &LeaseIdentity,
    ) -> Result<Result<(), JournalResourceError>, JournalOwnerError> {
        self.recordLease.fnReleaseDrainedOwner(dictRegistry, recordOwner, identityBrowser,
            identityLease, self.recordPolicy, self.recordProfile)
    }

    pub(crate) fn ftBorrowResourceIdentity(&self) -> (&ResourceName, &ResourceId) {
        (self.recordLease.fsBorrowResourceName(), self.recordLease.fidentityBorrowResourceId())
    }

    /// Identity only; existing write, descriptor and durability uncertainty stays set.
    pub(crate) fn fnRevalidateCurrentResource(&self) -> Result<(), JournalResourceError> {
        self.recordLease.fnRevalidateForRead()
    }

    pub(crate) fn fnRequireCurrentWritableResource(&self) -> Result<(), JournalResourceError> {
        self.recordLease.fnRevalidate()?;
        self.recordLease.fgenericWithCurrentClaimAdmission(|| ())
    }

    pub(crate) fn fnProbeBoundClaimLifecycle(&self) -> Result<(), ClaimLifecycleLockError> {
        self.recordLease.fnProbeBoundClaimLifecycle()
    }

    pub(crate) fn fgenericWithCurrentClaimAdmission<T, F>(
        &self, genericCommit: F,
    ) -> Result<T, JournalResourceError>
    where F: FnOnce() -> T,
    {
        self.recordLease.fgenericWithCurrentClaimAdmission(genericCommit)
    }

    /// Observation never clears write/descriptor/durability/owned-child uncertainty.
    pub(crate) fn frecordInspect(&self) -> Result<JournalDiskSnapshot, JournalSessionError> {
        let recordSnapshot = self.recordLease.frecordReadBoundSnapshot(self.recordPolicy, self.recordProfile)
            .map_err(JournalSessionError::Admission)?;
        let optionaltObserved = match &recordSnapshot {
            JournalDiskSnapshot::Classified { recordSource, .. }
            | JournalDiskSnapshot::Unclassified(JournalDiskCapture::Captured { recordSource, .. })
            | JournalDiskSnapshot::Unclassified(JournalDiskCapture::Oversized { recordSource, .. })
            | JournalDiskSnapshot::Unclassified(JournalDiskCapture::UnsupportedKind(recordSource)) => {
                Some((recordSource.iRootDevice, recordSource.iRootInode))
            }
            _ => None,
        };
        if let Some(tObserved) = optionaltObserved {
            let tExpected = self.recordLease.ftBorrowRootIdentity();
            if tObserved != tExpected {
                return Err(JournalSessionError::CapturedRootChanged { tExpected, tObserved, recordSnapshot });
            }
        }
        if let Err(errorResource) = self.recordLease.fnRevalidateForRead() {
            return Err(JournalSessionError::SnapshotAuthority { errorResource, recordSnapshot });
        }
        Ok(recordSnapshot)
    }

    fn frecordLoadForWrite(&self) -> Result<LoadedSessionJournal, JournalSessionError> {
        self.recordLease.fnRevalidate().map_err(JournalSessionError::Admission)?;
        let recordSnapshot = self.frecordInspect()?;
        match &recordSnapshot {
            JournalDiskSnapshot::Unclassified(JournalDiskCapture::Absent) => Ok(LoadedSessionJournal {
                recordVersion: JournalSessionVersion::Absent,
                jsonPayload: self.fjsonNormalize(DecodedJournalObject::fdictCreateEmpty()),
            }),
            JournalDiskSnapshot::Classified { recordCapture, .. } => {
                if let JournalCaptureOutcome::Valid(dictOperations) = recordCapture.frecordBorrowOutcome() {
                    return Ok(LoadedSessionJournal {
                        recordVersion: JournalSessionVersion::Captured(recordCapture.fsBorrowRawSha256().into()),
                        jsonPayload: self.fjsonNormalize(dictOperations.clone()),
                    });
                }
                Err(JournalSessionError::Unwritable(recordSnapshot))
            }
            _ => Err(JournalSessionError::Unwritable(recordSnapshot)),
        }
    }

    pub(crate) fn frecordReadPreparedStart(
        &self, identityOperation: &OperationIdentity,
    ) -> Result<JournalRecord, JournalSessionError> {
        let recordLoaded = self.frecordLoadForWrite()?;
        let journalCurrent = fjournalValidateDecodedJournal(&recordLoaded.jsonPayload)
            .map_err(JournalSessionError::Domain)?;
        self.frecordRequireStartPreparation(&journalCurrent, identityOperation, true).cloned()
    }

    fn frecordRequireStartPreparation<'a>(
        &self, journalCurrent: &'a JournalV1, identityOperation: &OperationIdentity,
        bRequirePrepared: bool,
    ) -> Result<&'a JournalRecord, JournalSessionError> {
        let recordOperation = journalCurrent.foptionalrecordFind(identityOperation)
            .ok_or_else(|| JournalSessionError::Decision(JournalDecisionRefusal::OperationMissing {
                sOperationId: identityOperation.fsBorrowOperationId().clone(),
            }))?;
        let recordState = recordOperation.frecordReadState();
        if bRequirePrepared && recordState != RecordState::Prepared {
            return Err(JournalSessionError::StartNotPrepared(recordState));
        }
        let sKind = recordOperation.fsBorrowKind();
        if !sKind.fbEqualsUnicode(KnownOperationKind::Start.fsReadName()) {
            return Err(JournalSessionError::WrongStartKind(sKind.clone()));
        }
        let sTarget = recordOperation.fsBorrowTarget();
        if !sTarget.fbEqualsUnicode(self.recordLease.fsBorrowResourceName().fsBorrowName()) {
            return Err(JournalSessionError::WrongStartTarget(sTarget.clone()));
        }
        Ok(recordOperation)
    }

    pub(crate) fn ftPromoteAdoptedStart(
        &mut self, recordExpected: &JournalRecord, sReservationLabel: &str, sInFlightIso: PythonString,
    ) -> Result<(JournalRecord, JournalStoreReceipt), JournalSessionError> {
        let recordLoaded = self.frecordLoadForWrite()?;
        let journalCurrent = fjournalValidateDecodedJournal(&recordLoaded.jsonPayload)
            .map_err(JournalSessionError::Domain)?;
        let identityOperation = recordExpected.fidentityBorrowOperation();
        let recordCurrent = self.frecordRequireStartPreparation(&journalCurrent, identityOperation, true)?;
        // The operation, state, kind and target were checked above. JSON field order can change.
        if recordCurrent.fsBorrowPreparedIso() != recordExpected.fsBorrowPreparedIso()
            || recordCurrent.fidentityBorrowHolder() != recordExpected.fidentityBorrowHolder()
            || recordCurrent.foptionalsBorrowInFlightIso() != recordExpected.foptionalsBorrowInFlightIso()
            || recordCurrent.foptionalsBorrowNote() != recordExpected.foptionalsBorrowNote()
        {
            return Err(JournalSessionError::StartPreparationChanged);
        }
        let iHolderPid = JournalInteger::fiCreateFromDecimal(&std::process::id().to_string())
            .expect("process ID is an exact positive integer");
        let mut recordHolder = HolderUpdate::frecordCreateEmpty();
        recordHolder.fnInsert(HolderField::HolderPid(iHolderPid)).map_err(JournalSessionError::Transition)?;
        recordHolder.fnInsert(HolderField::ReservationLabel(PythonString::fsCreateFromUnicode(sReservationLabel)))
            .map_err(JournalSessionError::Transition)?;
        let (recordPromoted, recordReceipt) = self.ftPublishPromotion(
            recordLoaded, journalCurrent, identityOperation, &recordHolder, sInFlightIso)?;
        Ok((recordPromoted, self.frecordConfirmStartStore(recordReceipt, false)?))
    }

    pub(crate) fn ftAmendCreatedStartContainer(
        &mut self, recordPromoted: &Arc<JournalRecord>, recordReservation: &Arc<StartReservation>,
        recordTask: &mut ReservedStartTask,
    ) -> Result<(PythonString, JournalStoreReceipt), JournalSessionError> {
        let sContainerId = recordTask.fsRecordObservedCreatedContainerId(recordReservation, recordPromoted)
            .map_err(JournalSessionError::StartTask)?;
        let sContainerId = PythonString::fsCreateFromUnicode(sContainerId);
        let recordLoaded = self.frecordLoadForWrite()?;
        let journalCurrent = fjournalValidateDecodedJournal(&recordLoaded.jsonPayload)
            .map_err(JournalSessionError::Domain)?;
        self.frecordRequirePromotedStart(&journalCurrent, recordPromoted, false)?;
        let mut recordHolder = HolderUpdate::frecordCreateEmpty();
        recordHolder.fnInsert(HolderField::DockerContainerId(sContainerId.clone()))
            .map_err(JournalSessionError::Transition)?;
        let recordReceipt = self.frecordCommitLoadedTransition(
            recordLoaded, recordPromoted.fidentityBorrowOperation().fsBorrowOperationId(),
            PureJournalTransition::AmendHolder(&recordHolder))?;
        Ok((sContainerId, self.frecordConfirmStartStore(recordReceipt, false)?))
    }

    pub(crate) fn fnRequireAmendedStartTarget(
        &self, recordPromoted: &JournalRecord, sAmendedContainerId: &PythonString,
        bAllowCancellation: bool,
    ) -> Result<(), JournalSessionError> {
        let (_, journalCurrent) = self.ftReadVersionedSnapshot()?;
        self.fbRequireAmendedStartInSnapshot(&journalCurrent, recordPromoted, sAmendedContainerId,
            bAllowCancellation).map(|_| ())
    }

    pub(crate) fn ftSettleAmendedStart(
        recordCommit: StartedContainerCommit<'_>,
    ) -> Result<(JournalStoreReceipt, bool), JournalSessionError> {
        let (recordSession, recordPromoted, sAmendedContainerId) = recordCommit.ftTakeSessionAndAmendment();
        let recordLoaded = recordSession.frecordLoadForWrite()?;
        let journalCurrent = fjournalValidateDecodedJournal(&recordLoaded.jsonPayload)
            .map_err(JournalSessionError::Domain)?;
        let bCancellationRequested = recordSession.fbRequireAmendedStartInSnapshot(
            &journalCurrent, recordPromoted, sAmendedContainerId, true)?;
        let recordReceipt = recordSession.frecordCommitLoadedTransition(
            recordLoaded, recordPromoted.fidentityBorrowOperation().fsBorrowOperationId(),
            PureJournalTransition::Settle)?;
        Ok((recordSession.frecordConfirmStartStore(recordReceipt, true)?, bCancellationRequested))
    }

    fn fbRequireAmendedStartInSnapshot(
        &self, journalCurrent: &JournalV1, recordPromoted: &JournalRecord, sAmendedContainerId: &PythonString,
        bAllowCancellation: bool,
    ) -> Result<bool, JournalSessionError> {
        let recordCurrent = self.frecordRequirePromotedStart(journalCurrent, recordPromoted, bAllowCancellation)?;
        if recordCurrent.fidentityBorrowHolder().foptionalsBorrowDockerContainerId() != Some(sAmendedContainerId) {
            return Err(JournalSessionError::StartAmendmentChanged);
        }
        Ok(recordCurrent.frecordReadState() == RecordState::CancelRequested)
    }

    fn frecordRequirePromotedStart<'a>(
        &self, journalCurrent: &'a JournalV1, recordPromoted: &JournalRecord,
        bAllowCancellation: bool,
    ) -> Result<&'a JournalRecord, JournalSessionError> {
        let identityOperation = recordPromoted.fidentityBorrowOperation();
        let recordCurrent = self.frecordRequireStartPreparation(journalCurrent, identityOperation, false)?;
        let recordState = recordCurrent.frecordReadState();
        if recordState != RecordState::InFlight
            && !(bAllowCancellation && recordState == RecordState::CancelRequested)
        {
            return Err(JournalSessionError::Decision(JournalDecisionRefusal::NotInFlight {
                sOperationId: identityOperation.fsBorrowOperationId().clone(), recordState,
            }));
        }
        if !fbMatchesPromotedStart(recordCurrent, recordPromoted) {
            return Err(JournalSessionError::StartPromotionChanged);
        }
        Ok(recordCurrent)
    }

    /// Use the exact promotion and any confirmed create ID on the snapshot we will change.
    pub(crate) fn frecordRequestPromotedStartCancel(
        &mut self, recordPromoted: &JournalRecord, optionalsAmendedContainerId: Option<&PythonString>,
    ) -> Result<JournalStoreReceipt, JournalSessionError> {
        let recordLoaded = self.frecordLoadForWrite()?;
        let journalCurrent = fjournalValidateDecodedJournal(&recordLoaded.jsonPayload)
            .map_err(JournalSessionError::Domain)?;
        let recordCurrent = self.frecordRequirePromotedStart(&journalCurrent, recordPromoted, false)?;
        let optionalsExpected = optionalsAmendedContainerId
            .or_else(|| recordPromoted.fidentityBorrowHolder().foptionalsBorrowDockerContainerId());
        if recordCurrent.fidentityBorrowHolder().foptionalsBorrowDockerContainerId() != optionalsExpected {
            return Err(JournalSessionError::StartAmendmentChanged);
        }
        let sOperationId = recordPromoted.fidentityBorrowOperation().fsBorrowOperationId();
        let recordReceipt = self.frecordCommitLoadedTransition(
            recordLoaded, sOperationId, PureJournalTransition::RequestCancel)?;
        self.frecordConfirmStartStore(recordReceipt, false)
    }

    /// Validate the adopted operation on the same snapshot used for the mutation.
    pub(crate) fn frecordSettleAdoptedStart(
        &mut self, identityOperation: &OperationIdentity, sExpectedPreparedIso: &PythonString,
        recordPhysical: &FailedStartPhysicalSettlement<'_>,
    ) -> Result<JournalStoreReceipt, JournalSessionError> {
        let recordLoaded = self.frecordLoadForWrite()?;
        let journalCurrent = fjournalValidateDecodedJournal(&recordLoaded.jsonPayload)
            .map_err(JournalSessionError::Domain)?;
        let recordStart = self.frecordRequireStartPreparation(&journalCurrent, identityOperation, false)?;
        if recordStart.fsBorrowPreparedIso() != sExpectedPreparedIso {
            return Err(JournalSessionError::StartPreparationChanged);
        }
        let optionalsNote = recordPhysical.foptionalsBorrowUncertainty().map(|sDetail|
            PythonString::fsCreateFromUnicode(&format!("start settlement inconclusive: {sDetail}")));
        let recordTransition = match optionalsNote.as_ref() {
            Some(sNote) => PureJournalTransition::MarkNeedsReconciliation(Some(sNote)),
            None => PureJournalTransition::Settle,
        };
        let recordReceipt = self.frecordCommitLoadedTransition(recordLoaded, identityOperation.fsBorrowOperationId(), recordTransition)?;
        self.frecordConfirmStartStore(recordReceipt, true)
    }

    fn frecordConfirmStartStore(
        &self, recordReceipt: JournalStoreReceipt, bAllowRemoval: bool,
    ) -> Result<JournalStoreReceipt, JournalSessionError> {
        if let Err(errorResource) = self.recordLease.fnRevalidate() {
            return Err(JournalSessionError::StartStoreAuthority { errorResource, recordReceipt });
        }
        if !((bAllowRemoval && recordReceipt.optionalbTargetAbsentAtUnlink == Some(true))
            || (recordReceipt.bPublished && recordReceipt.bDirectorySyncSucceeded))
        {
            return Err(JournalSessionError::StartStoreUnconfirmed(recordReceipt));
        }
        Ok(recordReceipt)
    }

    fn fjsonNormalize(&self, dictOperations: DecodedJournalObject) -> DecodedJournalValue {
        let mut dictPayload = DecodedJournalObject::fdictCreateEmpty();
        dictPayload.fnInsertDecoded(PythonString::fsCreateFromUnicode("iSchemaVersion"),
            DecodedJournalValue::Integer(JournalInteger::fiCreateFromDecimal("1")
                .expect("fixed schema-one integer")));
        dictPayload.fnInsertDecoded(PythonString::fsCreateFromUnicode("sContainerName"),
            DecodedJournalValue::String(PythonString::fsCreateFromUnicode(
                self.recordLease.fsBorrowResourceName().fsBorrowName())));
        dictPayload.fnInsertDecoded(PythonString::fsCreateFromUnicode("dictOperations"),
            DecodedJournalValue::Object(dictOperations));
        DecodedJournalValue::Object(dictPayload)
    }

    /// IDs and timestamps are normalized caller data, never native entropy/clock issuance.
    pub(crate) fn ftPrepareOperation(
        &mut self, sOperationId: PythonString, recordKind: KnownOperationKind,
        sTarget: PythonString, sPreparedIso: PythonString,
    ) -> Result<(OperationIdentity, JournalStoreReceipt), JournalSessionError> {
        if sTarget.fiReadLength() == 0 || sTarget.fiReadLength() > 512 {
            return Err(JournalSessionError::Transition(JournalMutationRefusal::InvalidTarget));
        }
        self.ftPrepareCheckedOperation(sOperationId, recordKind, sTarget, sPreparedIso, false)
    }

    pub(crate) fn ftPrepareTerminalOperation(
        &mut self, sOperationId: PythonString, sTarget: PythonString, sPreparedIso: PythonString,
    ) -> Result<(OperationIdentity, JournalStoreReceipt), JournalSessionError> {
        self.ftPrepareCheckedOperation(sOperationId, KnownOperationKind::Terminal, sTarget, sPreparedIso, true)
    }

    fn ftPrepareCheckedOperation(
        &mut self, sOperationId: PythonString, recordKind: KnownOperationKind,
        sTarget: PythonString, sPreparedIso: PythonString, bRejectQuarantine: bool,
    ) -> Result<(OperationIdentity, JournalStoreReceipt), JournalSessionError> {
        let mut recordLoaded = self.frecordLoadForWrite()?;
        let mut journalNext = fjournalValidateDecodedJournal(&recordLoaded.jsonPayload)
            .map_err(JournalSessionError::Domain)?;
        if bRejectQuarantine {
            fnRequireNoQuarantinedOperation(&journalNext)?;
        }
        let identityOperation = journalNext.fidentityPrepareOperation(
            sOperationId, recordKind, sTarget, sPreparedIso).map_err(JournalSessionError::Transition)?;
        fnInstallOperation(&mut recordLoaded.jsonPayload, &journalNext, &identityOperation)?;
        let recordStored = frecordStoreJournalSnapshot(&mut self.recordLease,
            &recordLoaded.jsonPayload, self.recordPolicy).map_err(JournalSessionError::Store)?;
        Ok((identityOperation, recordStored))
    }

    pub(crate) fn frecordPromoteOperation(
        &mut self, sOperationId: &PythonString, recordUpdate: &HolderUpdate, sInFlightIso: PythonString,
    ) -> Result<JournalStoreReceipt, JournalSessionError> {
        fnRequireHolder(recordUpdate)?;
        let recordLoaded = self.frecordLoadForWrite()?;
        let journalNext = fjournalValidateDecodedJournal(&recordLoaded.jsonPayload)
            .map_err(JournalSessionError::Domain)?;
        let identityOperation = fidentityRequireOperation(&journalNext, sOperationId)?;
        self.ftPublishPromotion(recordLoaded, journalNext, &identityOperation, recordUpdate, sInFlightIso)
            .map(|(_, recordReceipt)| recordReceipt)
    }

    fn ftPublishPromotion(
        &mut self, mut recordLoaded: LoadedSessionJournal, mut journalNext: JournalV1,
        identityOperation: &OperationIdentity, recordUpdate: &HolderUpdate, sInFlightIso: PythonString,
    ) -> Result<(JournalRecord, JournalStoreReceipt), JournalSessionError> {
        journalNext.fnPromoteOperation(identityOperation, recordUpdate, sInFlightIso)
            .map_err(JournalSessionError::Transition)?;
        fnInstallOperation(&mut recordLoaded.jsonPayload, &journalNext, identityOperation)?;
        let recordPromoted = journalNext.foptionalrecordFind(identityOperation)
            .ok_or(JournalSessionError::InvalidProjection)?.clone();
        let recordReceipt = frecordStoreJournalSnapshot(&mut self.recordLease, &recordLoaded.jsonPayload, self.recordPolicy)
            .map_err(JournalSessionError::Store)?;
        Ok((recordPromoted, recordReceipt))
    }

    pub(crate) fn frecordPromoteHostTerminalOperation(
        &mut self, sOperationId: &PythonString, iPid: &JournalInteger,
        iOwnerGeneration: &JournalInteger, sInFlightIso: PythonString,
    ) -> Result<JournalStoreReceipt, JournalSessionError> {
        self.frecordPromoteTerminalOperation(sOperationId,
            [HolderField::HolderPid(iPid.clone()), HolderField::HolderProcessGroup(iPid.clone())],
            iOwnerGeneration, sInFlightIso)
    }

    pub(crate) fn frecordPromoteDockerTerminalOperation(
        &mut self, sOperationId: &PythonString, sDockerExecId: PythonString, sDockerContainerId: PythonString,
        iOwnerGeneration: &JournalInteger, sInFlightIso: PythonString,
    ) -> Result<JournalStoreReceipt, JournalSessionError> {
        self.frecordPromoteTerminalOperation(sOperationId,
            [HolderField::DockerExecId(sDockerExecId), HolderField::DockerContainerId(sDockerContainerId)],
            iOwnerGeneration, sInFlightIso)
    }

    fn frecordPromoteTerminalOperation(
        &mut self, sOperationId: &PythonString, listIdentity: [HolderField; 2],
        iOwnerGeneration: &JournalInteger, sInFlightIso: PythonString,
    ) -> Result<JournalStoreReceipt, JournalSessionError> {
        let mut recordUpdate = HolderUpdate::frecordCreateEmpty();
        for recordField in listIdentity {
            recordUpdate.fnInsert(recordField).map_err(JournalSessionError::Transition)?;
        }
        let sGeneration = iOwnerGeneration.fsBorrowCanonicalDecimal();
        if sGeneration != "0" && !sGeneration.starts_with('-') {
            recordUpdate.fnInsert(HolderField::OwnerGeneration(iOwnerGeneration.clone()))
                .map_err(JournalSessionError::Transition)?;
        }
        let recordStored = self.frecordPromoteOperation(sOperationId, &recordUpdate, sInFlightIso)?;
        self.fnVerifyOperationIdentity(sOperationId, &recordUpdate)?;
        Ok(recordStored)
    }

    pub(crate) fn fnVerifyOperationIdentity(
        &self, sOperationId: &PythonString, recordExpected: &HolderUpdate,
    ) -> Result<(), JournalSessionError> {
        let recordLoaded = self.frecordLoadForWrite()?;
        if recordLoaded.recordVersion == JournalSessionVersion::Absent {
            return Err(JournalSessionError::AbsentAtIdentityCheck);
        }
        let journalCurrent = fjournalValidateDecodedJournal(&recordLoaded.jsonPayload)
            .map_err(JournalSessionError::Domain)?;
        fnRequireNoQuarantinedOperation(&journalCurrent)?;
        let identityOperation = fidentityRequireOperation(&journalCurrent, sOperationId)?;
        let recordOwn = journalCurrent.foptionalrecordFind(&identityOperation)
            .ok_or(JournalSessionError::InvalidProjection)?;
        for recordField in recordExpected.flistBorrowFields() {
            let mut recordSingleField = HolderUpdate::frecordCreateEmpty();
            recordSingleField.fnInsert(recordField.clone()).map_err(JournalSessionError::Transition)?;
            if !recordOwn.fidentityBorrowHolder().fbMatchesUpdate(&recordSingleField) {
                return Err(JournalSessionError::Decision(JournalDecisionRefusal::HolderIdentityChanged {
                    sOperationId: sOperationId.clone(),
                    sIdentityKey: PythonString::fsCreateFromUnicode(recordField.fsReadFieldName()),
                }));
            }
        }
        Ok(())
    }

    pub(crate) fn frecordAmendHolder(
        &mut self, sOperationId: &PythonString, recordUpdate: &HolderUpdate,
    ) -> Result<JournalStoreReceipt, JournalSessionError> {
        fnRequireHolder(recordUpdate)?;
        self.frecordCommitTransition(sOperationId, PureJournalTransition::AmendHolder(recordUpdate))
    }

    pub(crate) fn frecordRequestCancel(
        &mut self, sOperationId: &PythonString,
    ) -> Result<JournalStoreReceipt, JournalSessionError> {
        self.frecordCommitTransition(sOperationId, PureJournalTransition::RequestCancel)
    }

    pub(crate) fn frecordMarkNeedsReconciliation(
        &mut self, sOperationId: &PythonString, optionalsNote: Option<&PythonString>,
    ) -> Result<JournalStoreReceipt, JournalSessionError> {
        self.frecordCommitTransition(sOperationId, PureJournalTransition::MarkNeedsReconciliation(optionalsNote))
    }

    /// A state decision only; the owning engine must first establish effect settlement.
    pub(crate) fn frecordSettleOperation(
        &mut self, sOperationId: &PythonString,
    ) -> Result<JournalStoreReceipt, JournalSessionError> {
        self.frecordCommitTransition(sOperationId, PureJournalTransition::Settle)
    }

    fn frecordCommitTransition(
        &mut self, sOperationId: &PythonString, recordTransition: PureJournalTransition<'_>,
    ) -> Result<JournalStoreReceipt, JournalSessionError> {
        let recordLoaded = self.frecordLoadForWrite()?;
        self.frecordCommitLoadedTransition(recordLoaded, sOperationId, recordTransition)
    }

    fn frecordCommitLoadedTransition(
        &mut self, recordLoaded: LoadedSessionJournal, sOperationId: &PythonString,
        recordTransition: PureJournalTransition<'_>,
    ) -> Result<JournalStoreReceipt, JournalSessionError> {
        let jsonNext = match frecordDecideJournalMutation(&recordLoaded.jsonPayload,
            sOperationId, recordTransition).map_err(JournalSessionError::Decision)?
        {
            JournalDecision::Write(jsonNext) => jsonNext,
            JournalDecision::Remove => self.fjsonNormalize(DecodedJournalObject::fdictCreateEmpty()),
        };
        frecordStoreJournalSnapshot(&mut self.recordLease, &jsonNext, self.recordPolicy)
            .map_err(JournalSessionError::Store)
    }

    pub(crate) fn frecordReadVersion(&self) -> Result<JournalSessionVersion, JournalSessionError> {
        Ok(self.frecordLoadForWrite()?.recordVersion)
    }

    pub(crate) fn fjournalReadTransferSnapshot(&self) -> Result<JournalV1, JournalSessionError> {
        let (_, journalCurrent) = self.ftReadVersionedSnapshot()?;
        Ok(journalCurrent)
    }

    pub(crate) fn ftReadVersionedSnapshot(&self) -> Result<(JournalSessionVersion, JournalV1), JournalSessionError> {
        let recordLoaded = self.frecordLoadForWrite()?;
        let journalCurrent = fjournalValidateDecodedJournal(&recordLoaded.jsonPayload).map_err(JournalSessionError::Domain)?;
        Ok((recordLoaded.recordVersion, journalCurrent))
    }

    /// Identify the first journal record that blocks a transfer, in storage order.
    /// A matching terminal journal ID still requires the separate live-terminal check.
    pub(crate) fn foptionalrecordFindTransferJournalBlocker(
        journalCurrent: &JournalV1,
        setActiveExecIds: &BTreeSet<PythonString>, setTerminalRecordIds: &BTreeSet<PythonString>,
    ) -> Option<JournalRecord> {
        journalCurrent.flistBorrowOperations().iter().find(|recordOperation| {
            let sOperationId = recordOperation.fidentityBorrowOperation().fsBorrowOperationId();
            recordOperation.frecordReadState() == RecordState::NeedsReconciliation
                || (!setActiveExecIds.contains(sOperationId) && !setTerminalRecordIds.contains(sOperationId))
        }).cloned()
    }

    #[cfg(test)]
    fn foptionalrecordReadTransferJournalBlocker(
        &self, setActiveExecIds: &BTreeSet<PythonString>, setTerminalRecordIds: &BTreeSet<PythonString>,
    ) -> Result<Option<JournalRecord>, JournalSessionError> {
        Ok(Self::foptionalrecordFindTransferJournalBlocker(
            &self.fjournalReadTransferSnapshot()?, setActiveExecIds, setTerminalRecordIds))
    }

    /// The caller separately proves every named holder/effect settled under this lease.
    pub(crate) fn frecordClearReconciled(
        &mut self, recordExpected: &JournalSessionVersion, listOperationIds: &[PythonString],
    ) -> Result<JournalStoreReceipt, JournalSessionError> {
        let mut recordLoaded = self.frecordLoadForWrite()?;
        if recordLoaded.recordVersion != *recordExpected {
            return Err(JournalSessionError::StaleSnapshot);
        }
        let DecodedJournalValue::Object(dictPayload) = &mut recordLoaded.jsonPayload else {
            return Err(JournalSessionError::InvalidProjection);
        };
        let Some(DecodedJournalValue::Object(dictOperations)) = dictPayload.foptionaljsonFindMutable(
            &PythonString::fsCreateFromUnicode("dictOperations"))
        else { return Err(JournalSessionError::InvalidProjection); };
        for sOperationId in listOperationIds {
            if dictOperations.foptionaljsonFindPythonString(sOperationId).is_none() {
                return Err(JournalSessionError::MissingReconcileId(sOperationId.clone()));
            }
        }
        for (iIndex, sOperationId) in listOperationIds.iter().enumerate() {
            if listOperationIds[..iIndex].contains(sOperationId) {
                return Err(JournalSessionError::DuplicateReconcileId(sOperationId.clone()));
            }
        }
        for sOperationId in listOperationIds {
            let _ = dictOperations.fbRemoveDecoded(sOperationId);
        }
        frecordStoreJournalSnapshot(&mut self.recordLease, &recordLoaded.jsonPayload, self.recordPolicy)
            .map_err(JournalSessionError::Store)
    }
}

fn fbMatchesPromotedStart(recordCurrent: &JournalRecord, recordPromoted: &JournalRecord) -> bool {
    let identityCurrent = recordCurrent.fidentityBorrowHolder();
    let identityPromoted = recordPromoted.fidentityBorrowHolder();
    // A container ID already present at promotion must remain intact.
    recordCurrent.fsBorrowPreparedIso() == recordPromoted.fsBorrowPreparedIso()
        && recordCurrent.foptionalsBorrowInFlightIso() == recordPromoted.foptionalsBorrowInFlightIso()
        && recordCurrent.foptionalsBorrowNote() == recordPromoted.foptionalsBorrowNote()
        && identityCurrent.foptionaliBorrowHolderPid() == identityPromoted.foptionaliBorrowHolderPid()
        && identityCurrent.foptionaliBorrowHolderProcessGroup() == identityPromoted.foptionaliBorrowHolderProcessGroup()
        && identityCurrent.foptionaliBorrowOwnerGeneration() == identityPromoted.foptionaliBorrowOwnerGeneration()
        && identityCurrent.foptionalsBorrowDockerExecId() == identityPromoted.foptionalsBorrowDockerExecId()
        && identityCurrent.foptionalsBorrowReservationLabel() == identityPromoted.foptionalsBorrowReservationLabel()
        && identityCurrent.foptionalsBorrowExpectedSha256() == identityPromoted.foptionalsBorrowExpectedSha256()
        && identityCurrent.foptionalsBorrowPriorSha256() == identityPromoted.foptionalsBorrowPriorSha256()
        && identityPromoted.foptionalsBorrowDockerContainerId().is_none_or(|sPromotedId|
            identityCurrent.foptionalsBorrowDockerContainerId() == Some(sPromotedId))
}

fn fnRequireNoQuarantinedOperation(journalCurrent: &JournalV1) -> Result<(), JournalSessionError> {
    if let Some(recordQuarantined) = journalCurrent.flistBorrowOperations().iter()
        .find(|recordOperation| recordOperation.frecordReadState() == RecordState::NeedsReconciliation)
    {
        return Err(JournalSessionError::Quarantined(recordQuarantined.clone()));
    }
    Ok(())
}

fn fnRequireHolder(recordUpdate: &HolderUpdate) -> Result<(), JournalSessionError> {
    if recordUpdate.flistBorrowFields().is_empty() {
        Err(JournalSessionError::Decision(JournalDecisionRefusal::EmptyHolderIdentity))
    } else { Ok(()) }
}

fn fidentityRequireOperation(
    journalNext: &JournalV1, sOperationId: &PythonString,
) -> Result<OperationIdentity, JournalSessionError> {
    journalNext.flistBorrowOperations().iter().find(|recordOperation|
        recordOperation.fidentityBorrowOperation().fsBorrowOperationId() == sOperationId)
        .map(|recordOperation| recordOperation.fidentityBorrowOperation().clone())
        .ok_or_else(|| JournalSessionError::Decision(JournalDecisionRefusal::OperationMissing {
            sOperationId: sOperationId.clone(),
        }))
}

fn fnInstallOperation(
    jsonPayload: &mut DecodedJournalValue, journalNext: &JournalV1, identityOperation: &OperationIdentity,
) -> Result<(), JournalSessionError> {
    let recordNext = journalNext.foptionalrecordFind(identityOperation)
        .ok_or(JournalSessionError::InvalidProjection)?;
    let DecodedJournalValue::Object(dictPayload) = jsonPayload else {
        return Err(JournalSessionError::InvalidProjection);
    };
    let Some(DecodedJournalValue::Object(dictOperations)) = dictPayload.foptionaljsonFindMutable(
        &PythonString::fsCreateFromUnicode("dictOperations"))
    else { return Err(JournalSessionError::InvalidProjection); };
    dictOperations.fnInsertDecoded(identityOperation.fsBorrowOperationId().clone(),
        DecodedJournalValue::Object(recordNext.fdictProjectDecoded()));
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use std::os::unix::fs::{symlink, PermissionsExt};
    use std::path::PathBuf;
    use vaibify_domain::operationJournal::{HolderField, JournalReadError};
    use crate::journalResourceLease::{fixtures::JournalMutationFixture, JournalResourceRefusal};
    use crate::journalSnapshotClassification::JournalJsonDiagnosticProfile;

    const S_OPERATION: &str = "caller-operation-a";
    const S_PREPARED: &str = "2001-02-03T04:05:06+00:00";
    const S_IN_FLIGHT: &str = "2001-02-03T04:05:07+00:00";
    const BA_PREPARED: &[u8] = br#"{
  "dictOperations": {
    "caller-operation-a": {
      "sKind": "exec",
      "sPreparedIso": "2001-02-03T04:05:06+00:00",
      "sState": "PREPARED",
      "sTarget": "artifact-\u03bb"
    }
  },
  "iSchemaVersion": 1,
  "sContainerName": "fixture-owner"
}"#;
    const BA_PROMOTED: &[u8] = br#"{
  "dictOperations": {
    "caller-operation-a": {
      "iHolderPid": 101,
      "sDockerContainerId": "container-id-distinct",
      "sInFlightIso": "2001-02-03T04:05:07+00:00",
      "sKind": "exec",
      "sPreparedIso": "2001-02-03T04:05:06+00:00",
      "sState": "IN_FLIGHT",
      "sTarget": "artifact-\u03bb"
    }
  },
  "iSchemaVersion": 1,
  "sContainerName": "fixture-owner"
}"#;

    fn frecordCreatePolicy() -> JournalIntegerDigitPolicy {
        JournalIntegerDigitPolicy::frecordCreate(4300).unwrap()
    }

    fn fpathResolveJournal(recordFixture: &JournalMutationFixture) -> PathBuf {
        recordFixture.pathControl.join("journal/fixture-owner.operationJournal")
    }

    fn frecordCreateSession(recordFixture: &JournalMutationFixture) -> JournalSession {
        JournalSession::frecordCreate(recordFixture.frecordAcquire().unwrap(), frecordCreatePolicy(),
            JournalJsonDiagnosticProfile::Cpython313Plus)
    }

    fn fnPrepare(recordSession: &mut JournalSession, sOperationId: &str) {
        let (_, recordStored) = recordSession.ftPrepareOperation(PythonString::fsCreateFromUnicode(sOperationId),
            KnownOperationKind::Exec, PythonString::fsCreateFromUnicode("artifact-λ"),
            PythonString::fsCreateFromUnicode(S_PREPARED)).unwrap();
        assert!(recordStored.bPublished);
    }

    fn fnAssertState(recordSession: &JournalSession, sOperationId: &str, sExpected: &str) {
        let recordSnapshot = recordSession.frecordInspect().unwrap();
        let JournalDiskSnapshot::Classified { recordCapture, .. } = recordSnapshot else {
            panic!("expected a captured real journal");
        };
        let JournalCaptureOutcome::Valid(dictOperations) = recordCapture.frecordBorrowOutcome() else {
            panic!("expected a domain-valid real journal");
        };
        let Some(DecodedJournalValue::Object(dictOperation)) = dictOperations.foptionaljsonFind(sOperationId) else {
            panic!("expected the distinct named operation");
        };
        let Some(DecodedJournalValue::String(sState)) = dictOperation.foptionaljsonFind("sState") else {
            panic!("expected a typed state");
        };
        assert!(sState.fbEqualsUnicode(sExpected));
    }

    #[test]
    fn fnPersistDistinctTerminalHolderShapesWithOnlyPositiveGenerations() {
        for (bHost, sGeneration, bRecordGeneration) in [
            (true, "4294967297", true), (true, "0", false), (false, "7", true), (false, "-8", false),
        ] {
            let recordFixture = JournalMutationFixture::frecordCreate();
            let mut recordSession = frecordCreateSession(&recordFixture);
            fnPrepare(&mut recordSession, S_OPERATION);
            let sOperationId = PythonString::fsCreateFromUnicode("fixture-terminal-operation");
            let sTarget = if bHost { "fixture-owner" } else { "fixture-resource-id" };
            let (identityOperation, _) = recordSession.ftPrepareTerminalOperation(sOperationId.clone(),
                PythonString::fsCreateFromUnicode(sTarget), PythonString::fsCreateFromUnicode(S_PREPARED)).unwrap();
            fnAssertState(&recordSession, "fixture-terminal-operation", "PREPARED");

            let iGeneration = JournalInteger::fiCreateFromDecimal(sGeneration).unwrap();
            let iPid = JournalInteger::fiCreateFromDecimal("101").unwrap();
            let sDockerExecId = PythonString::fsCreateFromUnicode("fixture-exec-id");
            let sDockerContainerId = PythonString::fsCreateFromUnicode("fixture-resource-id");
            let sInFlightIso = PythonString::fsCreateFromUnicode(S_IN_FLIGHT);
            if bHost {
                recordSession.frecordPromoteHostTerminalOperation(&sOperationId, &iPid, &iGeneration, sInFlightIso).unwrap();
            } else {
                recordSession.frecordPromoteDockerTerminalOperation(&sOperationId, sDockerExecId.clone(),
                    sDockerContainerId.clone(), &iGeneration, sInFlightIso).unwrap();
            }
            let journalRead = recordSession.fjournalReadTransferSnapshot().unwrap();
            let recordTerminal = journalRead.foptionalrecordFind(&identityOperation).unwrap();
            assert_eq!(recordTerminal.frecordReadState(), RecordState::InFlight);
            assert!(recordTerminal.fsBorrowKind().fbEqualsUnicode("terminal"));
            assert!(recordTerminal.fsBorrowTarget().fbEqualsUnicode(sTarget));
            assert!(recordTerminal.foptionalsBorrowInFlightIso().unwrap().fbEqualsUnicode(S_IN_FLIGHT));
            let identityHolder = recordTerminal.fidentityBorrowHolder();
            assert_eq!(identityHolder.foptionaliBorrowHolderPid(), bHost.then_some(&iPid));
            assert_eq!(identityHolder.foptionaliBorrowHolderProcessGroup(), bHost.then_some(&iPid));
            assert_eq!(identityHolder.foptionalsBorrowDockerExecId(), (!bHost).then_some(&sDockerExecId));
            assert_eq!(identityHolder.foptionalsBorrowDockerContainerId(), (!bHost).then_some(&sDockerContainerId));
            assert_eq!(identityHolder.foptionaliBorrowOwnerGeneration(), bRecordGeneration.then_some(&iGeneration));
            fnAssertState(&recordSession, S_OPERATION, "PREPARED");
            recordSession.frecordIntoLease().fnRelease().unwrap();
            recordFixture.fnRemove();
        }
    }

    #[test]
    fn fnRereadAfterPromotionAndRefuseTheFirstQuarantineBeforeOtherChecks() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut recordSession = frecordCreateSession(&recordFixture);
        let pathJournal = fpathResolveJournal(&recordFixture);
        let sOperationId = PythonString::fsCreateFromUnicode("fixture-terminal-operation");
        recordSession.ftPrepareTerminalOperation(sOperationId.clone(),
            PythonString::fsCreateFromUnicode("fixture-owner"), PythonString::fsCreateFromUnicode(S_PREPARED)).unwrap();
        let sFirst = PythonString::fsCreateFromUnicode("first-poison");
        for sPoison in ["first-poison", "second-poison"] {
            fnPrepare(&mut recordSession, sPoison);
            recordSession.frecordMarkNeedsReconciliation(&PythonString::fsCreateFromUnicode(sPoison), None).unwrap();
        }
        let baBefore = fs::read(&pathJournal).unwrap();
        assert!(matches!(recordSession.ftPrepareTerminalOperation(
            PythonString::fsCreateFromUnicode("never-prepared"), PythonString::fsCreateFromUnicode(""),
            PythonString::fsCreateFromUnicode(S_PREPARED)), Err(JournalSessionError::Quarantined(recordQuarantined))
            if recordQuarantined.fidentityBorrowOperation().fsBorrowOperationId() == &sFirst));
        assert_eq!(fs::read(&pathJournal).unwrap(), baBefore);
        let iPid = JournalInteger::fiCreateFromDecimal("101").unwrap();
        let iGeneration = JournalInteger::fiCreateFromDecimal("7").unwrap();
        assert!(matches!(recordSession.frecordPromoteHostTerminalOperation(&sOperationId, &iPid,
            &iGeneration, PythonString::fsCreateFromUnicode(S_IN_FLIGHT)), Err(JournalSessionError::Quarantined(recordQuarantined))
            if recordQuarantined.fidentityBorrowOperation().fsBorrowOperationId() == &sFirst));
        fnAssertState(&recordSession, "fixture-terminal-operation", "IN_FLIGHT");
        const BA_QUARANTINED: &[u8] = br#"{"iSchemaVersion":1,"dictOperations":{
            "z-first":{"sState":"NEEDS_RECONCILIATION","sKind":"exec","sTarget":"first","sPreparedIso":"then"},
            "a-second":{"sState":"NEEDS_RECONCILIATION","sKind":"exec","sTarget":"second","sPreparedIso":"then"}
        }}"#;
        fs::write(&pathJournal, BA_QUARANTINED).unwrap();
        let recordExpected = HolderUpdate::frecordCreateEmpty();
        assert!(matches!(recordSession.fnVerifyOperationIdentity(
            &PythonString::fsCreateFromUnicode("missing-operation"), &recordExpected), Err(JournalSessionError::Quarantined(recordQuarantined))
            if recordQuarantined.fidentityBorrowOperation().fsBorrowOperationId().fbEqualsUnicode("z-first")));
        assert_eq!(fs::read(&pathJournal).unwrap(), BA_QUARANTINED);
        recordSession.frecordIntoLease().fnRelease().unwrap();
        recordFixture.fnRemove();
    }

    #[test]
    fn fnVerifyFreshTerminalFieldsInSuppliedOrderAndDetectMissingRecords() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut recordSession = frecordCreateSession(&recordFixture);
        let pathJournal = fpathResolveJournal(&recordFixture);
        fnPrepare(&mut recordSession, S_OPERATION);
        let sOperationId = PythonString::fsCreateFromUnicode("fixture-terminal-operation");
        let sDockerExecId = PythonString::fsCreateFromUnicode("fixture-exec-id");
        let sDockerContainerId = PythonString::fsCreateFromUnicode("fixture-resource-id");
        let iGeneration = JournalInteger::fiCreateFromDecimal("7").unwrap();
        recordSession.ftPrepareTerminalOperation(sOperationId.clone(),
            sDockerContainerId.clone(), PythonString::fsCreateFromUnicode(S_PREPARED)).unwrap();
        let baPrepared = fs::read(&pathJournal).unwrap();
        assert!(matches!(recordSession.frecordPromoteDockerTerminalOperation(&sOperationId,
            PythonString::fsCreateFromUnicode(&"x".repeat(513)), sDockerContainerId.clone(),
            &iGeneration, PythonString::fsCreateFromUnicode(S_IN_FLIGHT)),
            Err(JournalSessionError::Transition(JournalMutationRefusal::FieldTooLong))));
        assert_eq!(fs::read(&pathJournal).unwrap(), baPrepared);
        recordSession.frecordPromoteDockerTerminalOperation(&sOperationId, sDockerExecId.clone(),
            sDockerContainerId.clone(), &iGeneration, PythonString::fsCreateFromUnicode(S_IN_FLIGHT)).unwrap();
        let mut recordExpected = HolderUpdate::frecordCreateEmpty();
        recordExpected.fnInsert(HolderField::DockerExecId(sDockerExecId)).unwrap();
        recordExpected.fnInsert(HolderField::DockerContainerId(sDockerContainerId)).unwrap();
        recordExpected.fnInsert(HolderField::OwnerGeneration(iGeneration)).unwrap();

        let mut jsonJournal: serde_json::Value = serde_json::from_slice(&fs::read(&pathJournal).unwrap()).unwrap();
        let jsonTerminal = &mut jsonJournal["dictOperations"]["fixture-terminal-operation"];
        jsonTerminal.as_object_mut().unwrap().remove("sDockerExecId").unwrap();
        jsonTerminal["sDockerContainerId"] = serde_json::json!("replacement-resource-id");
        jsonTerminal["iOwnerGeneration"] = serde_json::json!(8);
        for (sExpectedKey, jsonOriginal) in [
            ("sDockerExecId", serde_json::json!("fixture-exec-id")),
            ("sDockerContainerId", serde_json::json!("fixture-resource-id")),
            ("iOwnerGeneration", serde_json::json!(7)),
        ] {
            let baChanged = serde_json::to_vec(&jsonJournal).unwrap();
            fs::write(&pathJournal, &baChanged).unwrap();
            let resultCheck = recordSession.fnVerifyOperationIdentity(&sOperationId, &recordExpected);
            assert!(matches!(resultCheck, Err(JournalSessionError::Decision(JournalDecisionRefusal::HolderIdentityChanged {
                sOperationId: sObservedId, sIdentityKey,
            })) if sObservedId == sOperationId && sIdentityKey.fbEqualsUnicode(sExpectedKey)));
            assert_eq!(fs::read(&pathJournal).unwrap(), baChanged);
            jsonJournal["dictOperations"]["fixture-terminal-operation"][sExpectedKey] = jsonOriginal;
        }
        jsonJournal["dictOperations"].as_object_mut().unwrap().remove("fixture-terminal-operation").unwrap();
        let baSibling = serde_json::to_vec(&jsonJournal).unwrap();
        fs::write(&pathJournal, &baSibling).unwrap();
        assert!(matches!(recordSession.fnVerifyOperationIdentity(&sOperationId, &recordExpected),
            Err(JournalSessionError::Decision(JournalDecisionRefusal::OperationMissing { sOperationId: sMissing }))
            if sMissing == sOperationId));
        assert_eq!(fs::read(&pathJournal).unwrap(), baSibling);
        fs::write(&pathJournal, b"{").unwrap();
        assert!(matches!(recordSession.ftPrepareTerminalOperation(
            sOperationId.clone(), PythonString::fsCreateFromUnicode("fixture-resource-id"),
            PythonString::fsCreateFromUnicode(S_PREPARED)), Err(JournalSessionError::Unwritable(_))));
        assert!(matches!(recordSession.fnVerifyOperationIdentity(&sOperationId, &recordExpected),
            Err(JournalSessionError::Unwritable(_))));
        assert_eq!(fs::read(&pathJournal).unwrap(), b"{");
        fs::remove_file(&pathJournal).unwrap();
        assert!(matches!(recordSession.fnVerifyOperationIdentity(&sOperationId, &recordExpected),
            Err(JournalSessionError::AbsentAtIdentityCheck)));
        assert!(!pathJournal.exists());
        recordSession.frecordIntoLease().fnRelease().unwrap();
        recordFixture.fnRemove();
    }

    #[test]
    fn fnReadTransferJournalBlockersInStorageOrderWithExactOperationIds() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let recordSession = frecordCreateSession(&recordFixture);
        let pathJournal = fpathResolveJournal(&recordFixture);
        const BA_JOURNAL: &[u8] = br#"{
  "iSchemaVersion": 1,
  "sContainerName": "fixture-owner",
  "dictOperations": {
    "\ud800": {"sState":"IN_FLIGHT","sKind":"exec","sTarget":"input",
      "sPreparedIso":"2001-02-03T04:05:06+00:00","sInFlightIso":"2001-02-03T04:05:07+00:00"},
    "terminal-registered": {"sState":"PREPARED","sKind":"terminal","sTarget":"shell",
      "sPreparedIso":"2001-02-03T04:05:06+00:00"},
    "z-orphan": {"sState":"CANCEL_REQUESTED","sKind":"exec","sTarget":"artifact",
      "sPreparedIso":"2001-02-03T04:05:06+00:00","sInFlightIso":"2001-02-03T04:05:07+00:00",
      "iHolderPid":101,"sDockerExecId":"daemon-exec-id"},
    "a-quarantined": {"sState":"NEEDS_RECONCILIATION","sKind":"terminal","sTarget":"shell",
      "sPreparedIso":"2001-02-03T04:05:06+00:00","sNote":"unresolved holder"}
  }
}"#;
        fs::write(&pathJournal, BA_JOURNAL).unwrap();
        let mut setActiveExecIds = BTreeSet::from([
            PythonString::fsCreateFromCodepoints(vec![0xd800]).unwrap(),
            PythonString::fsCreateFromUnicode("daemon-exec-id"),
            PythonString::fsCreateFromUnicode("a-quarantined"),
        ]);
        let mut setTerminalRecordIds = BTreeSet::from([
            PythonString::fsCreateFromUnicode("terminal-REGISTERED"),
            PythonString::fsCreateFromUnicode("a-quarantined"),
        ]);
        let recordTerminal = recordSession.foptionalrecordReadTransferJournalBlocker(
            &setActiveExecIds, &setTerminalRecordIds).unwrap().unwrap();
        assert!(recordTerminal.fidentityBorrowOperation().fsBorrowOperationId().fbEqualsUnicode("terminal-registered"));

        setTerminalRecordIds.insert(PythonString::fsCreateFromUnicode("terminal-registered"));
        let recordOrphan = recordSession.foptionalrecordReadTransferJournalBlocker(
            &setActiveExecIds, &setTerminalRecordIds).unwrap().unwrap();
        assert!(recordOrphan.fidentityBorrowOperation().fsBorrowOperationId().fbEqualsUnicode("z-orphan"));
        assert_eq!(recordOrphan.frecordReadState(), RecordState::CancelRequested);
        assert!(recordOrphan.fsBorrowKind().fbEqualsUnicode("exec"));
        assert!(recordOrphan.fsBorrowTarget().fbEqualsUnicode("artifact"));
        assert_eq!(recordOrphan.fidentityBorrowHolder().foptionaliBorrowHolderPid().unwrap().fsBorrowCanonicalDecimal(), "101");
        assert!(recordOrphan.fidentityBorrowHolder().foptionalsBorrowDockerExecId().unwrap().fbEqualsUnicode("daemon-exec-id"));

        setActiveExecIds.insert(PythonString::fsCreateFromUnicode("z-orphan"));
        let recordQuarantined = recordSession.foptionalrecordReadTransferJournalBlocker(
            &setActiveExecIds, &setTerminalRecordIds).unwrap().unwrap();
        assert!(recordQuarantined.fidentityBorrowOperation().fsBorrowOperationId().fbEqualsUnicode("a-quarantined"));
        assert_eq!(recordQuarantined.frecordReadState(), RecordState::NeedsReconciliation);
        assert!(recordQuarantined.foptionalsBorrowNote().unwrap().fbEqualsUnicode("unresolved holder"));
        assert_eq!(fs::read(&pathJournal).unwrap(), BA_JOURNAL);
        recordSession.frecordIntoLease().fnRelease().unwrap();
        recordFixture.fnRemove();
    }

    #[test]
    fn fnReadAbsentAndFullyAccountedJournalAndRefuseInvalidDiskBytes() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let recordSession = frecordCreateSession(&recordFixture);
        let pathJournal = fpathResolveJournal(&recordFixture);
        let setEmpty = BTreeSet::new();
        assert!(recordSession.foptionalrecordReadTransferJournalBlocker(&setEmpty, &setEmpty).unwrap().is_none());
        assert!(!pathJournal.exists());

        fs::write(&pathJournal, BA_PROMOTED).unwrap();
        let setActiveExecIds = BTreeSet::from([PythonString::fsCreateFromUnicode(S_OPERATION)]);
        assert!(recordSession.foptionalrecordReadTransferJournalBlocker(&setActiveExecIds, &setEmpty).unwrap().is_none());
        assert_eq!(fs::read(&pathJournal).unwrap(), BA_PROMOTED);

        for baInvalid in [b"not-json".as_slice(), br#"{"iSchemaVersion":2,"dictOperations":{}}"#,
            br#"{"iSchemaVersion":1,"dictOperations":{"caller-operation-a":{"sState":"PREPARED"}}}"#]
        {
            fs::write(&pathJournal, baInvalid).unwrap();
            assert!(matches!(recordSession.foptionalrecordReadTransferJournalBlocker(&setActiveExecIds, &setEmpty),
                Err(JournalSessionError::Unwritable(_))));
            assert_eq!(fs::read(&pathJournal).unwrap(), baInvalid);
        }
        recordSession.frecordIntoLease().fnRelease().unwrap();
        recordFixture.fnRemove();
    }

    #[test]
    fn fnPersistIndependentLiteralPrepareAndPromoteBytesUnderOneLease() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut recordSession = frecordCreateSession(&recordFixture);
        fnPrepare(&mut recordSession, S_OPERATION);
        assert_eq!(fs::read(fpathResolveJournal(&recordFixture)).unwrap(), BA_PREPARED);
        assert_eq!(fs::metadata(fpathResolveJournal(&recordFixture)).unwrap().permissions().mode() & 0o777, 0o600);
        let mut recordHolder = HolderUpdate::frecordCreateEmpty();
        recordHolder.fnInsert(HolderField::HolderPid(JournalInteger::fiCreateFromDecimal("101").unwrap())).unwrap();
        recordHolder.fnInsert(HolderField::DockerContainerId(
            PythonString::fsCreateFromUnicode("container-id-distinct"))).unwrap();
        let recordStored = recordSession.frecordPromoteOperation(&PythonString::fsCreateFromUnicode(S_OPERATION),
            &recordHolder, PythonString::fsCreateFromUnicode(S_IN_FLIGHT)).unwrap();
        assert!(recordStored.bPublished);
        assert_eq!(fs::read(fpathResolveJournal(&recordFixture)).unwrap(), BA_PROMOTED);
        assert_ne!(BA_PROMOTED.last(), Some(&b'\n'));
        recordSession.frecordIntoLease().fnRelease().unwrap();
        recordFixture.fnRemove();
    }

    #[test]
    fn fnComposeAmendCancelPoisonAndReconcileWithoutPretendingToLaunchAnEffect() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut recordSession = frecordCreateSession(&recordFixture);
        fnPrepare(&mut recordSession, S_OPERATION);
        let sOperationId = PythonString::fsCreateFromUnicode(S_OPERATION);
        let mut recordHolder = HolderUpdate::frecordCreateEmpty();
        recordHolder.fnInsert(HolderField::HolderPid(JournalInteger::fiCreateFromDecimal("101").unwrap())).unwrap();
        recordSession.frecordPromoteOperation(&sOperationId, &recordHolder,
            PythonString::fsCreateFromUnicode(S_IN_FLIGHT)).unwrap();
        recordHolder.fnInsert(HolderField::DockerExecId(PythonString::fsCreateFromUnicode("exec-id-distinct"))).unwrap();
        recordSession.frecordAmendHolder(&sOperationId, &recordHolder).unwrap();
        let baBeforeConflict = fs::read(fpathResolveJournal(&recordFixture)).unwrap();
        recordHolder.fnInsert(HolderField::HolderPid(JournalInteger::fiCreateFromDecimal("202").unwrap())).unwrap();
        assert!(matches!(recordSession.frecordAmendHolder(&sOperationId, &recordHolder),
            Err(JournalSessionError::Decision(JournalDecisionRefusal::HolderIdentityChanged { .. }))));
        assert_eq!(fs::read(fpathResolveJournal(&recordFixture)).unwrap(), baBeforeConflict);
        recordSession.frecordRequestCancel(&sOperationId).unwrap();
        fnAssertState(&recordSession, S_OPERATION, "CANCEL_REQUESTED");
        let baCancelled = fs::read(fpathResolveJournal(&recordFixture)).unwrap();
        assert!(matches!(recordSession.frecordRequestCancel(&sOperationId),
            Err(JournalSessionError::Decision(JournalDecisionRefusal::NotInFlight { .. }))));
        assert_eq!(fs::read(fpathResolveJournal(&recordFixture)).unwrap(), baCancelled);
        recordSession.frecordMarkNeedsReconciliation(&sOperationId,
            Some(&PythonString::fsCreateFromUnicode(&"n".repeat(513)))).unwrap();
        fnAssertState(&recordSession, S_OPERATION, "NEEDS_RECONCILIATION");
        let baPoisoned = fs::read(fpathResolveJournal(&recordFixture)).unwrap();
        let jsonPoisoned: serde_json::Value = serde_json::from_slice(&baPoisoned).unwrap();
        assert_eq!(jsonPoisoned["dictOperations"][S_OPERATION]["sNote"].as_str().unwrap().chars().count(), 512);
        recordSession.frecordMarkNeedsReconciliation(&sOperationId, None).unwrap();
        assert_eq!(fs::read(fpathResolveJournal(&recordFixture)).unwrap(), baPoisoned);
        assert!(matches!(recordSession.frecordSettleOperation(&sOperationId),
            Err(JournalSessionError::Decision(JournalDecisionRefusal::NeedsReconciliation { .. }))));
        assert_eq!(fs::read(fpathResolveJournal(&recordFixture)).unwrap(), baPoisoned);
        let recordVersion = recordSession.frecordReadVersion().unwrap();
        let recordDeleted = recordSession.frecordClearReconciled(&recordVersion, &[sOperationId]).unwrap();
        assert!(recordDeleted.bDeletionAttempted);
        assert_eq!(recordDeleted.optionalbTargetAbsentAtUnlink, Some(true));
        assert!(!fpathResolveJournal(&recordFixture).exists());
        recordSession.frecordIntoLease().fnRelease().unwrap();
        recordFixture.fnRemove();
    }

    #[test]
    fn fnRefuseStaleMissingAndDuplicateReconcileBeforeAnyPartialWrite() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut recordSession = frecordCreateSession(&recordFixture);
        fnPrepare(&mut recordSession, "operation-a");
        let recordStale = recordSession.frecordReadVersion().unwrap();
        fnPrepare(&mut recordSession, "operation-b");
        let baBefore = fs::read(fpathResolveJournal(&recordFixture)).unwrap();
        let sFirst = PythonString::fsCreateFromUnicode("operation-a");
        assert!(matches!(recordSession.frecordClearReconciled(&recordStale, &[sFirst.clone()]),
            Err(JournalSessionError::StaleSnapshot)));
        let recordVersion = recordSession.frecordReadVersion().unwrap();
        assert!(matches!(recordSession.frecordClearReconciled(&recordVersion,
            &[sFirst.clone(), PythonString::fsCreateFromUnicode("missing-id")]),
            Err(JournalSessionError::MissingReconcileId(_))));
        assert!(matches!(recordSession.frecordClearReconciled(&recordVersion, &[sFirst.clone(), sFirst.clone()]),
            Err(JournalSessionError::DuplicateReconcileId(_))));
        assert_eq!(fs::read(fpathResolveJournal(&recordFixture)).unwrap(), baBefore);
        recordSession.frecordClearReconciled(&recordVersion, &[sFirst]).unwrap();
        fnAssertState(&recordSession, "operation-b", "PREPARED");
        recordSession.frecordSettleOperation(&PythonString::fsCreateFromUnicode("operation-b")).unwrap();
        assert!(!fpathResolveJournal(&recordFixture).exists());
        recordSession.frecordIntoLease().fnRelease().unwrap();
        recordFixture.fnRemove();
    }

    #[test]
    fn fnPreserveEmptyHolderAndInvalidTargetPriorityOverMalformedDiskBytes() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut recordSession = frecordCreateSession(&recordFixture);
        fs::write(fpathResolveJournal(&recordFixture), b"not-json").unwrap();
        let recordEmpty = HolderUpdate::frecordCreateEmpty();
        let sMissing = PythonString::fsCreateFromUnicode("missing-id");
        for errorObserved in [recordSession.frecordAmendHolder(&sMissing, &recordEmpty).unwrap_err(),
            recordSession.frecordPromoteOperation(&sMissing, &recordEmpty,
                PythonString::fsCreateFromUnicode(S_IN_FLIGHT)).unwrap_err()]
        {
            assert!(matches!(errorObserved, JournalSessionError::Decision(JournalDecisionRefusal::EmptyHolderIdentity)));
        }
        assert!(matches!(recordSession.ftPrepareOperation(sMissing.clone(), KnownOperationKind::Exec,
            PythonString::fsCreateFromUnicode(""), PythonString::fsCreateFromUnicode(S_PREPARED)),
            Err(JournalSessionError::Transition(JournalMutationRefusal::InvalidTarget))));
        assert!(matches!(recordSession.frecordSettleOperation(&sMissing), Err(JournalSessionError::Unwritable(_))));
        assert_eq!(fs::read(fpathResolveJournal(&recordFixture)).unwrap(), b"not-json");
        recordSession.frecordIntoLease().fnRelease().unwrap();
        recordFixture.fnRemove();
    }

    #[test]
    fn fnPrepareFromNestedJournalsThroughTheInclusiveReadLimit() {
        let listCases = [
            (fsCreateNestedJournal(995), 2_049,
                "f329f31574f8808aef799c478083ff8af6b6f4bf7d79f6df4edcda000e4e6551"),
            (fsCreateNestedJournal(131_042) + " ", 262_144,
                "804ede9c45a003bbfebb54370a5f756afb2f982ca311375b86a142965629ddb1"),
        ];
        for (sInput, iExpectedBytes, sExpectedDigest) in listCases {
            assert_eq!(sInput.len(), iExpectedBytes);
            let recordFixture = JournalMutationFixture::frecordCreate();
            let pathJournal = fpathResolveJournal(&recordFixture);
            fs::write(&pathJournal, &sInput).unwrap();
            let mut recordSession = JournalSession::frecordCreate(recordFixture.frecordAcquire().unwrap(),
                frecordCreatePolicy(), JournalJsonDiagnosticProfile::Cpython311To312);
            let JournalDiskSnapshot::Classified { recordCapture, .. } = recordSession.frecordInspect().unwrap() else {
                panic!("expected a bounded journal capture");
            };
            assert_eq!(recordCapture.foptionalsReadState(), Some("valid"));
            assert_eq!(recordCapture.foptionalsReadSnapshotSha256(), Some(sExpectedDigest));
            assert_eq!(fs::read(&pathJournal).unwrap(), sInput.as_bytes());
            fnPrepare(&mut recordSession, S_OPERATION);
            assert_eq!(fs::read(&pathJournal).unwrap(), BA_PREPARED);
            recordSession.frecordIntoLease().fnRelease().unwrap();
            recordFixture.fnRemove();
        }
    }

    fn fsCreateNestedJournal(iDepth: usize) -> String {
        format!(r#"{{"iSchemaVersion":1,"dictOperations":{{}},"sContainerName":{}0{}}}"#,
            "[".repeat(iDepth), "]".repeat(iDepth))
    }

    #[test]
    fn fnRefuseNestedJournalsWithInvalidOperationsOrExcessBytes() {
        let sInvalid = fsCreateNestedJournal(995).replace("{}", "[]");
        let sOversized = fsCreateNestedJournal(131_042) + "  ";
        assert_eq!(sOversized.len(), 262_145);
        for (sInput, bOversized) in [(sInvalid, false), (sOversized, true)] {
            let recordFixture = JournalMutationFixture::frecordCreate();
            let pathJournal = fpathResolveJournal(&recordFixture);
            let mut recordSession = frecordCreateSession(&recordFixture);
            fs::write(&pathJournal, &sInput).unwrap();
            let resultPrepare = recordSession.ftPrepareOperation(PythonString::fsCreateFromUnicode(S_OPERATION),
                KnownOperationKind::Exec, PythonString::fsCreateFromUnicode("target"),
                PythonString::fsCreateFromUnicode(S_PREPARED));
            let Err(JournalSessionError::Unwritable(recordSnapshot)) = resultPrepare else {
                panic!("expected preparation to refuse the journal");
            };
            match recordSnapshot {
                JournalDiskSnapshot::Unclassified(JournalDiskCapture::Oversized { .. }) => assert!(bOversized),
                JournalDiskSnapshot::Classified { recordCapture, .. } if !bOversized => {
                    assert!(matches!(recordCapture.frecordBorrowOutcome(), JournalCaptureOutcome::DomainRefusal(
                        JournalReadRefusal::Malformed(JournalReadError::NoOperationsObject))));
                }
                _ => panic!("unexpected journal refusal"),
            }
            assert_eq!(fs::read(&pathJournal).unwrap(), sInput.as_bytes());
            recordSession.frecordIntoLease().fnRelease().unwrap();
            let errorRead = recordFixture.frecordAcquire().err().expect("initial admission must refuse");
            assert_eq!(errorRead.optionalerrorRefusal, Some(JournalResourceRefusal::PriorJournalUnsettled));
            assert_eq!(fs::read(&pathJournal).unwrap(), sInput.as_bytes());
            recordFixture.fnRemove();
        }
    }

    #[test]
    fn fnRetainQuarantinedNewerOversizedAndLexicallyInvalidCapturesWithoutRewriting() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut recordSession = frecordCreateSession(&recordFixture);
        let listInputs = vec![b"{\"iSchemaVersion\":2,\"dictOperations\":{}}".to_vec(),
            b"{\"iSchemaVersion\":1,\"dictOperations\":false}".to_vec(),
            vec![b' '; 262145], vec![0xff], b"{".to_vec()];
        for baInput in listInputs {
            fs::write(fpathResolveJournal(&recordFixture), &baInput).unwrap();
            assert!(matches!(recordSession.ftPrepareOperation(PythonString::fsCreateFromUnicode(S_OPERATION),
                KnownOperationKind::Exec, PythonString::fsCreateFromUnicode("target"),
                PythonString::fsCreateFromUnicode(S_PREPARED)), Err(JournalSessionError::Unwritable(_))));
            assert_eq!(fs::read(fpathResolveJournal(&recordFixture)).unwrap(), baInput);
        }
        recordSession.frecordIntoLease().fnRelease().unwrap();
        recordFixture.fnRemove();
    }

    #[test]
    fn fnObserveButNeverReadHealARealFailedTemporaryCreation() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut recordSession = frecordCreateSession(&recordFixture);
        let pathTemporary = recordFixture.pathControl.join(format!(
            "journal/fixture-owner.operationJournal.partialWrite.{}", std::process::id()));
        fs::create_dir(&pathTemporary).unwrap();
        let errorObserved = recordSession.ftPrepareOperation(PythonString::fsCreateFromUnicode(S_OPERATION),
            KnownOperationKind::Exec, PythonString::fsCreateFromUnicode("target"),
            PythonString::fsCreateFromUnicode(S_PREPARED)).unwrap_err();
        match errorObserved {
            JournalSessionError::Store(JournalStoreError::Io(errorFailure)) => {
                assert!(!errorFailure.recordObserved.bPublished);
                assert!(errorFailure.listIoIssues.iter().any(|errorIssue| errorIssue.errorIo.raw_os_error().is_some()));
            }
            _ => panic!("expected real temporary creation errno"),
        }
        fs::remove_dir(&pathTemporary).unwrap();
        assert!(matches!(recordSession.frecordInspect().unwrap(),
            JournalDiskSnapshot::Unclassified(JournalDiskCapture::Absent)));
        recordSession.fnRevalidateCurrentResource().unwrap();
        assert_eq!(recordSession.fnRequireCurrentWritableResource().unwrap_err().optionalerrorRefusal,
            Some(JournalResourceRefusal::WriteUncertain));
        assert!(matches!(recordSession.ftPrepareOperation(PythonString::fsCreateFromUnicode(S_OPERATION),
            KnownOperationKind::Exec, PythonString::fsCreateFromUnicode("target"),
            PythonString::fsCreateFromUnicode(S_PREPARED)),
            Err(JournalSessionError::Admission(JournalResourceError {
                optionalerrorRefusal: Some(JournalResourceRefusal::WriteUncertain), .. }))));
        let mut recordLease = recordSession.frecordIntoLease();
        assert_eq!(recordLease.fnRelease().unwrap_err().optionalerrorRefusal,
            Some(JournalResourceRefusal::WriteUncertain));
        recordFixture.fnDisposeUncertainLease(recordLease);
        recordFixture.fnRemove();
    }

    #[test]
    fn fnReturnTheSameLeaseWithoutInventingAnEmptyJournalReleasePrerequisite() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut recordSession = frecordCreateSession(&recordFixture);
        fnPrepare(&mut recordSession, S_OPERATION);
        assert!(recordFixture.frecordAcquire().is_err());
        recordSession.frecordIntoLease().fnRelease().unwrap();
        let errorAcquire = match recordFixture.frecordAcquire() {
            Ok(recordLease) => {
                recordFixture.fnDisposeUncertainLease(recordLease);
                panic!("reacquisition must refuse a prior unsettled journal");
            }
            Err(errorAcquire) => errorAcquire,
        };
        assert_eq!(errorAcquire.optionalerrorRefusal, Some(JournalResourceRefusal::PriorJournalUnsettled));
        assert_eq!(fs::read(fpathResolveJournal(&recordFixture)).unwrap(), BA_PREPARED);
        recordFixture.fnRemove();
    }

    #[test]
    fn fnRefuseByteIdenticalRegistryReplacementBeforePreparingAnOperation() {
        use std::os::unix::fs::MetadataExt;

        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut recordSession = frecordCreateSession(&recordFixture);
        let pathRegistry = recordFixture.pathControl.join("registry.json");
        let pathSaved = recordFixture.pathControl.join("registry.saved");
        fs::rename(&pathRegistry, &pathSaved).unwrap();
        fs::copy(&pathSaved, &pathRegistry).unwrap();
        let recordPrior = fs::metadata(&pathSaved).unwrap();
        let recordReplacement = fs::metadata(&pathRegistry).unwrap();
        let tExpected = (recordPrior.dev(), recordPrior.ino());
        let tObserved = (recordReplacement.dev(), recordReplacement.ino());
        assert_ne!(tExpected, tObserved);
        assert_eq!(fs::read(&pathSaved).unwrap(), fs::read(&pathRegistry).unwrap());
        let resultPrepare = recordSession.ftPrepareOperation(PythonString::fsCreateFromUnicode(S_OPERATION),
            KnownOperationKind::Exec, PythonString::fsCreateFromUnicode("target"),
            PythonString::fsCreateFromUnicode(S_PREPARED));
        let resultMetadata = fs::symlink_metadata(fpathResolveJournal(&recordFixture));
        fs::rename(&pathSaved, &pathRegistry).unwrap();
        recordSession.frecordIntoLease().fnRelease().unwrap();
        recordFixture.fnRemove();
        assert_eq!(resultMetadata.unwrap_err().kind(), std::io::ErrorKind::NotFound);
        let Err(JournalSessionError::Admission(errorChanged)) = resultPrepare else {
            panic!("registry replacement must refuse journal preparation");
        };
        assert_eq!(errorChanged.optionalerrorRefusal, Some(JournalResourceRefusal::StaleAdmission));
        assert_eq!(errorChanged.optionaltIdentityMismatch, Some((tExpected, tObserved)));
    }

    #[test]
    fn fnRefuseRevokedAndPythonRegisteredOwnersBeforeNativeJournalEffects() {
        for bRegisterPython in [false, true] {
            let mut recordFixture = JournalMutationFixture::frecordCreate();
            let mut recordSession = frecordCreateSession(&recordFixture);
            if bRegisterPython { recordFixture.fnRegisterPython(); } else { recordFixture.fnRevoke(); }
            assert!(matches!(recordSession.ftPrepareOperation(PythonString::fsCreateFromUnicode(S_OPERATION),
                KnownOperationKind::Exec, PythonString::fsCreateFromUnicode("target"),
                PythonString::fsCreateFromUnicode(S_PREPARED)), Err(JournalSessionError::Admission(_))));
            assert!(!fpathResolveJournal(&recordFixture).exists());
            recordFixture.fnDisposeUncertainLease(recordSession.frecordIntoLease());
            recordFixture.fnRemove();
        }
    }

    #[test]
    fn fnKeepSymlinkOutsideBytesAndFreshRootRebindingRefusalsReal() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut recordSession = frecordCreateSession(&recordFixture);
        let pathOutside = recordFixture.pathControl.join("outside");
        fs::write(&pathOutside, b"outside exact bytes").unwrap();
        symlink(&pathOutside, fpathResolveJournal(&recordFixture)).unwrap();
        assert!(matches!(recordSession.frecordRequestCancel(&PythonString::fsCreateFromUnicode(S_OPERATION)),
            Err(JournalSessionError::Unwritable(_))));
        assert_eq!(fs::read(&pathOutside).unwrap(), b"outside exact bytes");
        fs::remove_file(fpathResolveJournal(&recordFixture)).unwrap();
        let pathJournalRoot = recordFixture.pathControl.join("journal");
        fs::rename(&pathJournalRoot, recordFixture.pathControl.join("journal-original")).unwrap();
        fs::create_dir(&pathJournalRoot).unwrap();
        assert!(matches!(recordSession.frecordInspect(), Err(JournalSessionError::Admission(_))));
        assert!(!fpathResolveJournal(&recordFixture).exists());
        recordFixture.fnDisposeUncertainLease(recordSession.frecordIntoLease());
        recordFixture.fnRemove();
    }

    #[test]
    fn fnNormalizeTheBoundNameAndKeepLegacyRecordValuesRatherThanForeignHeaderAuthority() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut recordSession = frecordCreateSession(&recordFixture);
        fs::write(fpathResolveJournal(&recordFixture), br#"{"iSchemaVersion":1,"sContainerName":"foreign-name","dictOperations":{"legacy-id":{"sState":"PREPARED","sKind":"exec","sTarget":"legacy-target","sPreparedIso":"legacy-clock"}}}"#).unwrap();
        fnPrepare(&mut recordSession, S_OPERATION);
        fnAssertState(&recordSession, "legacy-id", "PREPARED");
        let baObserved = fs::read(fpathResolveJournal(&recordFixture)).unwrap();
        let jsonObserved: serde_json::Value = serde_json::from_slice(&baObserved).unwrap();
        assert_eq!(jsonObserved["sContainerName"], "fixture-owner");
        assert_eq!(jsonObserved["dictOperations"]["legacy-id"]["sTarget"], "legacy-target");
        assert_eq!(jsonObserved["dictOperations"]["legacy-id"]["sPreparedIso"], "legacy-clock");
        assert_eq!(jsonObserved["dictOperations"].as_object().unwrap().len(), 2);
        recordSession.frecordIntoLease().fnRelease().unwrap();
        recordFixture.fnRemove();
    }

    #[test]
    fn fnRefuseFullAndDuplicateExplicitIdsAndRespectCodepointTargetBounds() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut recordSession = frecordCreateSession(&recordFixture);
        let (_, recordStored) = recordSession.ftPrepareOperation(PythonString::fsCreateFromUnicode(S_OPERATION),
            KnownOperationKind::Exec, PythonString::fsCreateFromUnicode(&"λ".repeat(512)),
            PythonString::fsCreateFromUnicode(S_PREPARED)).unwrap();
        assert!(recordStored.bPublished);
        let baBefore = fs::read(fpathResolveJournal(&recordFixture)).unwrap();
        assert!(matches!(recordSession.ftPrepareOperation(PythonString::fsCreateFromUnicode(S_OPERATION),
            KnownOperationKind::Exec, PythonString::fsCreateFromUnicode("another-target"),
            PythonString::fsCreateFromUnicode(S_PREPARED)),
            Err(JournalSessionError::Transition(JournalMutationRefusal::OperationAlreadyExists))));
        assert!(matches!(recordSession.ftPrepareOperation(PythonString::fsCreateFromUnicode("new-id"),
            KnownOperationKind::Exec, PythonString::fsCreateFromUnicode(&"λ".repeat(513)),
            PythonString::fsCreateFromUnicode(S_PREPARED)),
            Err(JournalSessionError::Transition(JournalMutationRefusal::InvalidTarget))));
        assert_eq!(fs::read(fpathResolveJournal(&recordFixture)).unwrap(), baBefore);
        let mut dictOperations = serde_json::Map::new();
        for iIndex in 0..128 {
            dictOperations.insert(format!("id-{iIndex}"), serde_json::json!({
                "sState":"PREPARED","sKind":"exec","sTarget":"target","sPreparedIso":"clock"}));
        }
        let baFull = serde_json::to_vec(&serde_json::json!({"iSchemaVersion":1,"dictOperations":dictOperations})).unwrap();
        fs::write(fpathResolveJournal(&recordFixture), &baFull).unwrap();
        assert!(matches!(recordSession.ftPrepareOperation(PythonString::fsCreateFromUnicode("id-0"),
            KnownOperationKind::Exec, PythonString::fsCreateFromUnicode("target"),
            PythonString::fsCreateFromUnicode(S_PREPARED)),
            Err(JournalSessionError::Transition(JournalMutationRefusal::JournalFull))));
        assert_eq!(fs::read(fpathResolveJournal(&recordFixture)).unwrap(), baFull);
        recordSession.frecordIntoLease().fnRelease().unwrap();
        recordFixture.fnRemove();
    }

    #[test]
    fn fnKeepDiagnosticDebugFromPrintingJournalPayloadsOrOperationIdentities() {
        let errorObserved = JournalSessionError::DuplicateReconcileId(
            PythonString::fsCreateFromUnicode("private-operation-identity"));
        assert_eq!(format!("{errorObserved:?}"), "DuplicateReconcileId");
    }
}
