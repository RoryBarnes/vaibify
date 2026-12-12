//! Pure validation of decoded operation-journal values.
#![forbid(unsafe_code)]
#![deny(unused_must_use)]

extern crate alloc;

use alloc::collections::{btree_map::Entry, BTreeMap};
use alloc::string::String;
use alloc::vec::Vec;

const I_MAXIMUM_RECORDS: usize = 128;
const I_MAXIMUM_STRING_LENGTH: usize = 512;
const SA_TOP_LEVEL_KEYS: &[&str] = &[
    "iSchemaVersion", "sContainerName", "dictOperations",
];
/// One Python string element per codepoint, including unpaired surrogates.
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct PythonString {
    listCodepoints: Vec<u32>,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct StringInputError {
    pub iCodepointIndex: usize,
    pub iCodepoint: u32,
}

impl PythonString {
    pub fn fsCreateFromCodepoints(listCodepoints: Vec<u32>) -> Result<Self, StringInputError> {
        for (iCodepointIndex, iCodepoint) in listCodepoints.iter().copied().enumerate() {
            if iCodepoint > 0x10ffff {
                return Err(StringInputError { iCodepointIndex, iCodepoint });
            }
        }
        Ok(Self { listCodepoints })
    }

    pub fn fsCreateFromUnicode(sText: &str) -> Self {
        Self { listCodepoints: sText.chars().map(u32::from).collect() }
    }

    pub fn flistBorrowCodepoints(&self) -> &[u32] {
        &self.listCodepoints
    }

    pub fn fiReadLength(&self) -> usize {
        self.listCodepoints.len()
    }

    pub fn fbEqualsUnicode(&self, sText: &str) -> bool {
        self.listCodepoints.iter().copied().eq(sText.chars().map(u32::from))
    }

    fn fnAppendUnicode(&mut self, sText: &str) {
        self.listCodepoints.extend(sText.chars().map(u32::from));
    }

    fn fnAppendPythonString(&mut self, sText: &Self) {
        self.listCodepoints.extend_from_slice(&sText.listCodepoints);
    }
}

/// Exact decoded integer identity; no machine-width or sign restriction.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct JournalInteger {
    sCanonicalDecimal: String,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum IntegerInputError {
    NoDigits,
    NotDecimal,
}

impl JournalInteger {
    /// Receives a decimal description of an already-decoded integer, not JSON text.
    pub fn fiCreateFromDecimal(sDecimal: &str) -> Result<Self, IntegerInputError> {
        let (bNegative, sDigits) = match sDecimal.strip_prefix('-') {
            Some(sRemaining) => (true, sRemaining),
            None => (false, sDecimal),
        };
        if sDigits.is_empty() {
            return Err(IntegerInputError::NoDigits);
        }
        if !sDigits.bytes().all(|iByte| iByte.is_ascii_digit()) {
            return Err(IntegerInputError::NotDecimal);
        }
        let sMagnitude = sDigits.trim_start_matches('0');
        let mut sCanonicalDecimal = String::new();
        if sMagnitude.is_empty() {
            sCanonicalDecimal.push('0');
        } else {
            if bNegative {
                sCanonicalDecimal.push('-');
            }
            sCanonicalDecimal.push_str(sMagnitude);
        }
        Ok(Self { sCanonicalDecimal })
    }

    pub fn fsBorrowCanonicalDecimal(&self) -> &str {
        &self.sCanonicalDecimal
    }

    fn fbExceedsSchemaOne(&self) -> bool {
        !self.sCanonicalDecimal.starts_with('-')
            && (self.sCanonicalDecimal.len() > 1 || self.sCanonicalDecimal.as_str() > "1")
    }
}

/// This sum type exists only at this journal's decoded serialization boundary.
pub enum DecodedJournalValue {
    Null,
    Boolean(bool),
    Integer(JournalInteger),
    Float(f64),
    String(PythonString),
    Array(Vec<DecodedJournalValue>),
    Object(DecodedJournalObject),
}

/// String keys, insertion order, last duplicate value at the first key position.
pub struct DecodedJournalObject {
    listEntries: Vec<(PythonString, DecodedJournalValue)>,
    dictEntryIndices: BTreeMap<PythonString, usize>,
}

impl DecodedJournalObject {
    pub fn fdictCreateEmpty() -> Self {
        Self { listEntries: Vec::new(), dictEntryIndices: BTreeMap::new() }
    }

    pub fn fnInsertDecoded(&mut self, sKey: PythonString, jsonDecoded: DecodedJournalValue) {
        match self.dictEntryIndices.entry(sKey) {
            Entry::Occupied(dictIndexEntry) => {
                // Only the append below creates indices; entries are never removed or reordered.
                let tStoredEntry = self.listEntries.get_mut(*dictIndexEntry.get())
                    .expect("private decoded-object index must reference its ordered entry");
                tStoredEntry.1 = jsonDecoded;
            }
            Entry::Vacant(dictIndexEntry) => {
                let iEntryIndex = self.listEntries.len();
                self.listEntries.push((dictIndexEntry.key().clone(), jsonDecoded));
                let _ = dictIndexEntry.insert(iEntryIndex);
            }
        }
    }

    pub fn foptionaljsonFind(&self, sKey: &str) -> Option<&DecodedJournalValue> {
        self.listEntries.iter().find_map(|(sStoredKey, jsonStored)| {
            if sStoredKey.fbEqualsUnicode(sKey) { Some(jsonStored) } else { None }
        })
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct OperationIdentity {
    sOperationId: PythonString,
}

impl OperationIdentity {
    pub fn fsBorrowOperationId(&self) -> &PythonString {
        &self.sOperationId
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum RecordState {
    Prepared,
    InFlight,
    CancelRequested,
    NeedsReconciliation,
}

/// The closed schema-one record keys; each record retains their decoded order.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum JournalRecordField {
    State, Kind, Target, PreparedIso, InFlightIso,
    DockerExecId, DockerContainerId, ReservationLabel, ExpectedSha256, PriorSha256, Note,
    HolderPid, HolderProcessGroup, OwnerGeneration,
}

impl JournalRecordField {
    pub fn fsReadName(self) -> &'static str {
        match self {
            Self::State => "sState", Self::Kind => "sKind", Self::Target => "sTarget",
            Self::PreparedIso => "sPreparedIso", Self::InFlightIso => "sInFlightIso",
            Self::DockerExecId => "sDockerExecId", Self::DockerContainerId => "sDockerContainerId",
            Self::ReservationLabel => "sReservationLabel", Self::ExpectedSha256 => "sExpectedSha256",
            Self::PriorSha256 => "sPriorSha256", Self::Note => "sNote",
            Self::HolderPid => "iHolderPid", Self::HolderProcessGroup => "iHolderProcessGroup",
            Self::OwnerGeneration => "iOwnerGeneration",
        }
    }

    fn foptionalrecordRecognize(sField: &PythonString) -> Option<Self> {
        [Self::State, Self::Kind, Self::Target, Self::PreparedIso, Self::InFlightIso,
            Self::DockerExecId, Self::DockerContainerId, Self::ReservationLabel,
            Self::ExpectedSha256, Self::PriorSha256, Self::Note,
            Self::HolderPid, Self::HolderProcessGroup, Self::OwnerGeneration]
            .into_iter().find(|recordField| sField.fbEqualsUnicode(recordField.fsReadName()))
    }

    fn fbIsInteger(self) -> bool {
        matches!(self, Self::HolderPid | Self::HolderProcessGroup | Self::OwnerGeneration)
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct JournalHolderIdentity {
    optionaliHolderPid: Option<JournalInteger>,
    optionaliHolderProcessGroup: Option<JournalInteger>,
    optionaliOwnerGeneration: Option<JournalInteger>,
    optionalsDockerExecId: Option<PythonString>,
    optionalsDockerContainerId: Option<PythonString>,
    optionalsReservationLabel: Option<PythonString>,
    optionalsExpectedSha256: Option<PythonString>,
    optionalsPriorSha256: Option<PythonString>,
}

impl JournalHolderIdentity {
    pub fn foptionaliBorrowHolderPid(&self) -> Option<&JournalInteger> {
        self.optionaliHolderPid.as_ref()
    }

    pub fn foptionaliBorrowHolderProcessGroup(&self) -> Option<&JournalInteger> {
        self.optionaliHolderProcessGroup.as_ref()
    }

    pub fn foptionaliBorrowOwnerGeneration(&self) -> Option<&JournalInteger> {
        self.optionaliOwnerGeneration.as_ref()
    }

    pub fn foptionalsBorrowDockerExecId(&self) -> Option<&PythonString> {
        self.optionalsDockerExecId.as_ref()
    }

    pub fn foptionalsBorrowDockerContainerId(&self) -> Option<&PythonString> {
        self.optionalsDockerContainerId.as_ref()
    }

    pub fn foptionalsBorrowReservationLabel(&self) -> Option<&PythonString> {
        self.optionalsReservationLabel.as_ref()
    }

    pub fn foptionalsBorrowExpectedSha256(&self) -> Option<&PythonString> {
        self.optionalsExpectedSha256.as_ref()
    }

    pub fn foptionalsBorrowPriorSha256(&self) -> Option<&PythonString> {
        self.optionalsPriorSha256.as_ref()
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct JournalRecord {
    identityOperation: OperationIdentity,
    recordState: RecordState,
    sKind: PythonString,
    sTarget: PythonString,
    sPreparedIso: PythonString,
    optionalsInFlightIso: Option<PythonString>,
    identityHolder: JournalHolderIdentity,
    optionalsNote: Option<PythonString>,
    listFieldNames: Vec<JournalRecordField>,
}

impl JournalRecord {
    pub fn flistBorrowFieldNames(&self) -> &[JournalRecordField] {
        &self.listFieldNames
    }

    pub fn fidentityBorrowOperation(&self) -> &OperationIdentity {
        &self.identityOperation
    }

    pub fn frecordReadState(&self) -> RecordState {
        self.recordState
    }

    pub fn fsBorrowKind(&self) -> &PythonString {
        &self.sKind
    }

    pub fn fsBorrowTarget(&self) -> &PythonString {
        &self.sTarget
    }

    pub fn fsBorrowPreparedIso(&self) -> &PythonString {
        &self.sPreparedIso
    }

    pub fn foptionalsBorrowInFlightIso(&self) -> Option<&PythonString> {
        self.optionalsInFlightIso.as_ref()
    }

    pub fn fidentityBorrowHolder(&self) -> &JournalHolderIdentity {
        &self.identityHolder
    }

    pub fn foptionalsBorrowNote(&self) -> Option<&PythonString> {
        self.optionalsNote.as_ref()
    }
}

/// Schema-valid records, including unknown kinds and explicit poison states.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct JournalV1 {
    listOperations: Vec<JournalRecord>,
}

impl JournalV1 {
    pub fn flistBorrowOperations(&self) -> &[JournalRecord] {
        &self.listOperations
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum JournalReadError {
    TopLevelNotObject,
    NoIntegerSchemaVersion,
    UnknownSchemaVersion { iSchemaVersion: JournalInteger },
    TopLevelNonAllowlistedKeys,
    NoOperationsObject,
    TooManyOperations,
    InvalidOperationId,
    RecordNotObject { sOperationId: PythonString },
    FieldNotBoundedString { sOperationId: PythonString, sField: PythonString },
    FieldNotInteger { sOperationId: PythonString, sField: PythonString },
    NonAllowlistedField { sOperationId: PythonString, sField: PythonString },
    MissingRequiredField { sOperationId: PythonString, sField: &'static str },
    UnknownState { sOperationId: PythonString },
    MissingInFlightIso { sOperationId: PythonString },
}

/// Both variants quarantine/refuse ordinary writes. Neither authorizes any effect.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum JournalReadRefusal {
    Malformed(JournalReadError),
    RequiresUpgrade { iSchemaVersion: JournalInteger },
}

impl From<JournalReadError> for JournalReadRefusal {
    fn from(errorProblem: JournalReadError) -> Self {
        Self::Malformed(errorProblem)
    }
}

impl JournalReadRefusal {
    pub fn fsReadState(&self) -> &'static str {
        match self {
            Self::Malformed(_) => "malformed",
            Self::RequiresUpgrade { .. } => "requiresUpgrade",
        }
    }

    pub fn fsDescribe(&self) -> PythonString {
        match self {
            Self::Malformed(errorProblem) => errorProblem.fsDescribe(),
            Self::RequiresUpgrade { iSchemaVersion } => {
                let mut sDetail = PythonString::fsCreateFromUnicode("journal schema version ");
                sDetail.fnAppendUnicode(iSchemaVersion.fsBorrowCanonicalDecimal());
                sDetail.fnAppendUnicode(
                    " is newer than this build understands (1); upgrade vaibify before reconciling this container",
                );
                sDetail
            }
        }
    }
}

impl JournalReadError {
    pub fn fsDescribe(&self) -> PythonString {
        match self {
            Self::TopLevelNotObject => PythonString::fsCreateFromUnicode("journal top level is not an object"),
            Self::NoIntegerSchemaVersion => PythonString::fsCreateFromUnicode("journal has no integer iSchemaVersion"),
            Self::UnknownSchemaVersion { iSchemaVersion } => {
                let mut sDetail = PythonString::fsCreateFromUnicode("journal schema version ");
                sDetail.fnAppendUnicode(iSchemaVersion.fsBorrowCanonicalDecimal());
                sDetail.fnAppendUnicode(" is unknown");
                sDetail
            }
            Self::TopLevelNonAllowlistedKeys => PythonString::fsCreateFromUnicode("journal carries non-allowlisted keys"),
            Self::NoOperationsObject => PythonString::fsCreateFromUnicode("journal has no dictOperations object"),
            Self::TooManyOperations => PythonString::fsCreateFromUnicode("journal exceeds the bounded record count"),
            Self::InvalidOperationId => PythonString::fsCreateFromUnicode("journal record has an invalid operation id"),
            Self::RecordNotObject { sOperationId } => fsDescribeRecordProblem(sOperationId, " is not an object"),
            Self::FieldNotBoundedString { sOperationId, sField } => {
                fsDescribeRecordFieldProblem(sOperationId, " field ", sField, " is not a bounded string")
            }
            Self::FieldNotInteger { sOperationId, sField } => {
                fsDescribeRecordFieldProblem(sOperationId, " field ", sField, " is not an integer")
            }
            Self::NonAllowlistedField { sOperationId, sField } => {
                fsDescribeRecordFieldProblem(sOperationId, " carries non-allowlisted key ", sField, "")
            }
            Self::MissingRequiredField { sOperationId, sField } => {
                let mut sDetail = fsDescribeRecordProblem(sOperationId, " is missing ");
                sDetail.fnAppendUnicode(sField);
                sDetail
            }
            Self::UnknownState { sOperationId } => fsDescribeRecordProblem(sOperationId, " has an unknown state"),
            Self::MissingInFlightIso { sOperationId } => {
                fsDescribeRecordProblem(sOperationId, " is in flight without sInFlightIso")
            }
        }
    }
}

fn fsDescribeRecordProblem(sOperationId: &PythonString, sProblem: &str) -> PythonString {
    let mut sDetail = PythonString::fsCreateFromUnicode("record ");
    sDetail.fnAppendPythonString(sOperationId);
    sDetail.fnAppendUnicode(sProblem);
    sDetail
}

fn fsDescribeRecordFieldProblem(
    sOperationId: &PythonString, sProblem: &str, sField: &PythonString, sSuffix: &str,
) -> PythonString {
    let mut sDetail = fsDescribeRecordProblem(sOperationId, sProblem);
    sDetail.fnAppendPythonString(sField);
    sDetail.fnAppendUnicode(sSuffix);
    sDetail
}

/// Counterpart of bytes-validator post-decode checks, then journal shape validation.
pub fn fjournalValidateDecodedJournal(
    jsonPayload: &DecodedJournalValue,
) -> Result<JournalV1, JournalReadRefusal> {
    let dictPayload = match jsonPayload {
        DecodedJournalValue::Object(dictPayload) => dictPayload,
        _ => return Err(JournalReadError::TopLevelNotObject.into()),
    };
    let iSchemaVersion = match dictPayload.foptionaljsonFind("iSchemaVersion") {
        Some(DecodedJournalValue::Integer(iSchemaVersion)) => iSchemaVersion,
        _ => return Err(JournalReadError::NoIntegerSchemaVersion.into()),
    };
    if iSchemaVersion.fbExceedsSchemaOne() {
        return Err(JournalReadRefusal::RequiresUpgrade { iSchemaVersion: iSchemaVersion.clone() });
    }
    if iSchemaVersion.fsBorrowCanonicalDecimal() != "1" {
        return Err(JournalReadError::UnknownSchemaVersion { iSchemaVersion: iSchemaVersion.clone() }.into());
    }
    if dictPayload.listEntries.iter().any(|(sKey, _)| {
        !SA_TOP_LEVEL_KEYS.iter().any(|sAllowed| sKey.fbEqualsUnicode(sAllowed))
    }) {
        return Err(JournalReadError::TopLevelNonAllowlistedKeys.into());
    }
    let dictOperations = match dictPayload.foptionaljsonFind("dictOperations") {
        Some(DecodedJournalValue::Object(dictOperations)) => dictOperations,
        _ => return Err(JournalReadError::NoOperationsObject.into()),
    };
    if dictOperations.listEntries.len() > I_MAXIMUM_RECORDS {
        return Err(JournalReadError::TooManyOperations.into());
    }
    let mut listOperations = Vec::new();
    for (sOperationId, jsonRecord) in &dictOperations.listEntries {
        let recordOperation = frecordValidateOperationRecord(sOperationId, jsonRecord)?;
        listOperations.push(recordOperation);
    }
    Ok(JournalV1 { listOperations })
}

fn frecordValidateOperationRecord(
    sOperationId: &PythonString, jsonRecord: &DecodedJournalValue,
) -> Result<JournalRecord, JournalReadError> {
    if sOperationId.fiReadLength() == 0 || sOperationId.fiReadLength() > I_MAXIMUM_STRING_LENGTH {
        return Err(JournalReadError::InvalidOperationId);
    }
    let dictRecord = match jsonRecord {
        DecodedJournalValue::Object(dictRecord) => dictRecord,
        _ => return Err(JournalReadError::RecordNotObject { sOperationId: sOperationId.clone() }),
    };
    let listFieldNames = flistValidateRecordFieldTypes(sOperationId, dictRecord)?;
    let sState = fsRequireRecordString(sOperationId, dictRecord, "sState")?;
    let sKind = fsRequireRecordString(sOperationId, dictRecord, "sKind")?;
    let sTarget = fsRequireRecordString(sOperationId, dictRecord, "sTarget")?;
    let sPreparedIso = fsRequireRecordString(sOperationId, dictRecord, "sPreparedIso")?;
    let recordState = if sState.fbEqualsUnicode("PREPARED") {
        RecordState::Prepared
    } else if sState.fbEqualsUnicode("IN_FLIGHT") {
        RecordState::InFlight
    } else if sState.fbEqualsUnicode("CANCEL_REQUESTED") {
        RecordState::CancelRequested
    } else if sState.fbEqualsUnicode("NEEDS_RECONCILIATION") {
        RecordState::NeedsReconciliation
    } else {
        return Err(JournalReadError::UnknownState { sOperationId: sOperationId.clone() });
    };
    let optionalsInFlightIso = foptionalsReadRecordString(dictRecord, "sInFlightIso");
    if matches!(recordState, RecordState::InFlight | RecordState::CancelRequested)
        && optionalsInFlightIso.is_none()
    {
        return Err(JournalReadError::MissingInFlightIso { sOperationId: sOperationId.clone() });
    }
    Ok(JournalRecord {
        identityOperation: OperationIdentity { sOperationId: sOperationId.clone() },
        recordState,
        sKind,
        sTarget,
        sPreparedIso,
        optionalsInFlightIso,
        identityHolder: JournalHolderIdentity {
            optionaliHolderPid: foptionaliReadRecordInteger(dictRecord, "iHolderPid"),
            optionaliHolderProcessGroup: foptionaliReadRecordInteger(dictRecord, "iHolderProcessGroup"),
            optionaliOwnerGeneration: foptionaliReadRecordInteger(dictRecord, "iOwnerGeneration"),
            optionalsDockerExecId: foptionalsReadRecordString(dictRecord, "sDockerExecId"),
            optionalsDockerContainerId: foptionalsReadRecordString(dictRecord, "sDockerContainerId"),
            optionalsReservationLabel: foptionalsReadRecordString(dictRecord, "sReservationLabel"),
            optionalsExpectedSha256: foptionalsReadRecordString(dictRecord, "sExpectedSha256"),
            optionalsPriorSha256: foptionalsReadRecordString(dictRecord, "sPriorSha256"),
        },
        optionalsNote: foptionalsReadRecordString(dictRecord, "sNote"),
        listFieldNames,
    })
}

fn flistValidateRecordFieldTypes(
    sOperationId: &PythonString, dictRecord: &DecodedJournalObject,
) -> Result<Vec<JournalRecordField>, JournalReadError> {
    let mut listFieldNames = Vec::new();
    for (sField, jsonField) in &dictRecord.listEntries {
        let recordField = JournalRecordField::foptionalrecordRecognize(sField)
            .ok_or_else(|| JournalReadError::NonAllowlistedField {
                sOperationId: sOperationId.clone(), sField: sField.clone(),
            })?;
        if recordField.fbIsInteger() {
            if !matches!(jsonField, DecodedJournalValue::Integer(_)) {
                return Err(JournalReadError::FieldNotInteger {
                    sOperationId: sOperationId.clone(), sField: sField.clone(),
                });
            }
        } else if !matches!(jsonField, DecodedJournalValue::String(sText) if sText.fiReadLength() <= I_MAXIMUM_STRING_LENGTH) {
            return Err(JournalReadError::FieldNotBoundedString {
                sOperationId: sOperationId.clone(), sField: sField.clone(),
            });
        }
        listFieldNames.push(recordField);
    }
    Ok(listFieldNames)
}

fn fsRequireRecordString(
    sOperationId: &PythonString, dictRecord: &DecodedJournalObject, sField: &'static str,
) -> Result<PythonString, JournalReadError> {
    match dictRecord.foptionaljsonFind(sField) {
        Some(DecodedJournalValue::String(sText)) => Ok(sText.clone()),
        Some(_) => Err(JournalReadError::FieldNotBoundedString {
            sOperationId: sOperationId.clone(), sField: PythonString::fsCreateFromUnicode(sField),
        }),
        None => Err(JournalReadError::MissingRequiredField { sOperationId: sOperationId.clone(), sField }),
    }
}

// These two readers are private and used only after every field passes type validation.
fn foptionalsReadRecordString(
    dictRecord: &DecodedJournalObject, sField: &str,
) -> Option<PythonString> {
    match dictRecord.foptionaljsonFind(sField) {
        Some(DecodedJournalValue::String(sText)) => Some(sText.clone()),
        _ => None,
    }
}

fn foptionaliReadRecordInteger(
    dictRecord: &DecodedJournalObject, sField: &str,
) -> Option<JournalInteger> {
    match dictRecord.foptionaljsonFind(sField) {
        Some(DecodedJournalValue::Integer(iIdentity)) => Some(iIdentity.clone()),
        _ => None,
    }
}

mod decodedValues;
mod journalTransitions;
pub use journalTransitions::{
    HolderField, HolderUpdate, JournalCommitIntent, JournalMutationRefusal,
    KnownOperationKind, PureJournalTransition, PureJournalTransitionResult,
};
mod journalDecisions;
pub use journalDecisions::{
    frecordDecideJournalMutation, JournalDecision, JournalDecisionRefusal,
};

#[cfg(kani)]
mod journalProof;
