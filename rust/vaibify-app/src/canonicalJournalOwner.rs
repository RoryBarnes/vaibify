//! App-owned canonical journal custody paired with the current runtime record.
//! No legacy acknowledgement or observation can construct this receipt.
#![forbid(unsafe_code)]

use std::fmt;
use vaibify_domain::operationJournal::PythonString;
use vaibify_domain::ownershipIdentity::OwnershipIdentity;
use vaibify_runtime::ownershipRegistry::{
    OwnershipRegistryError, OwnershipSnapshot, RuntimeOwnershipRegistry,
};
use crate::journalResourceLease::JournalResourceError;
use crate::journalSession::JournalSession;

pub(crate) enum JournalOwnerError {
    Resource(JournalResourceError),
    Registry(OwnershipRegistryError),
}

impl fmt::Debug for JournalOwnerError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str(match self {
            Self::Resource(_) => "Resource", Self::Registry(_) => "Registry",
        })
    }
}

/// A failed transfer retains the same canonical session and any recorded owner.
#[must_use]
pub(crate) struct JournalOwnerFailure {
    optionalrecordSession: Option<JournalSession>,
    errorCause: JournalOwnerError,
    bRegistryRecordWasInserted: bool,
}

impl fmt::Debug for JournalOwnerFailure {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.debug_struct("JournalOwnerFailure")
            .field("cause", &self.errorCause)
            .field("registryRecordWasInserted", &self.bRegistryRecordWasInserted).finish()
    }
}

impl JournalOwnerFailure {
    fn ferrorRetain(
        recordSession: JournalSession, errorCause: JournalOwnerError,
        bRegistryRecordWasInserted: bool,
    ) -> Self {
        Self { optionalrecordSession: Some(recordSession), errorCause, bRegistryRecordWasInserted }
    }

    pub(crate) fn ferrorBorrowCause(&self) -> &JournalOwnerError { &self.errorCause }

    /// Reports an earlier insertion, never whether that owner is still current.
    pub(crate) fn fbDidInsertRegistryRecord(&self) -> bool { self.bRegistryRecordWasInserted }

    pub(crate) fn frecordRecoverSession(mut self) -> JournalSession {
        self.optionalrecordSession.take().expect("failed transfer retains its owned session")
    }
}

impl Drop for JournalOwnerFailure {
    fn drop(&mut self) {
        if let Some(recordSession) = self.optionalrecordSession.take() {
            std::mem::forget(recordSession);
        }
    }
}

/// A non-cloneable, non-serializable receipt owning an already admitted session.
#[must_use]
pub(crate) struct CanonicalJournalOwner {
    optionalrecordSession: Option<JournalSession>,
    recordOwnership: OwnershipSnapshot,
}

impl fmt::Debug for CanonicalJournalOwner {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str("CanonicalJournalOwner")
    }
}

impl CanonicalJournalOwner {
    /// The lease supplies the name/id. Caller identities remain normalized data.
    pub(crate) fn frecordAdoptCurrentSession(
        recordSession: JournalSession, dictRegistry: &mut RuntimeOwnershipRegistry,
        identityOwnership: OwnershipIdentity, optionalsPoison: Option<PythonString>,
    ) -> Result<Self, JournalOwnerFailure> {
        if let Err(errorResource) = recordSession.fnRevalidateCurrentResource() {
            return Err(JournalOwnerFailure::ferrorRetain(recordSession,
                JournalOwnerError::Resource(errorResource), false));
        }
        let (sName, identityResource) = recordSession.ftBorrowResourceIdentity();
        let (sName, identityResource) = (sName.clone(), identityResource.clone());
        if let Err(errorRegistry) = dictRegistry.fnRecordAdoptedOwner(
            sName.clone(), identityResource.clone(), identityOwnership, optionalsPoison,
        ) {
            return Err(JournalOwnerFailure::ferrorRetain(recordSession,
                JournalOwnerError::Registry(errorRegistry), false));
        }
        let recordOwnership = match dictRegistry.frecordCaptureOwnership(&sName, &identityResource) {
            Ok(recordOwnership) => recordOwnership,
            Err(errorRegistry) => return Err(JournalOwnerFailure::ferrorRetain(recordSession,
                JournalOwnerError::Registry(errorRegistry), true)),
        };
        Ok(Self { optionalrecordSession: Some(recordSession), recordOwnership })
    }

    pub(crate) fn frecordBorrowOwnership(&self) -> &OwnershipSnapshot { &self.recordOwnership }

    /// Currency is separate from mutation admission, poison policy and release.
    pub(crate) fn frecordTakeCurrentSession(
        mut self, dictRegistry: &RuntimeOwnershipRegistry,
    ) -> Result<JournalSession, JournalOwnerFailure> {
        let recordSession = self.optionalrecordSession.take()
            .expect("owned receipt retains its session until this consuming transfer");
        if let Err(errorResource) = recordSession.fnRevalidateCurrentResource() {
            return Err(JournalOwnerFailure::ferrorRetain(recordSession,
                JournalOwnerError::Resource(errorResource), true));
        }
        if let Err(errorRegistry) = dictRegistry.fbReadPoisonPresence(&self.recordOwnership) {
            return Err(JournalOwnerFailure::ferrorRetain(recordSession,
                JournalOwnerError::Registry(errorRegistry), true));
        }
        Ok(recordSession)
    }
}

impl Drop for CanonicalJournalOwner {
    fn drop(&mut self) {
        // The app must explicitly recover/transfer custody, never infer release from Drop.
        if let Some(recordSession) = self.optionalrecordSession.take() {
            std::mem::forget(recordSession);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;
    use vaibify_domain::operationJournal::{JournalInteger, KnownOperationKind};
    use vaibify_domain::ownershipIdentity::S_NO_PRIOR_OWNER;
    use vaibify_domain::resourceIdentity::{
        BrowserSessionIdentity, LeaseGeneration, LeaseIdentity, ResourceId, ResourceName,
    };
    use crate::journalJsonNumber::JournalIntegerDigitPolicy;
    use crate::journalResourceLease::{fixtures::JournalMutationFixture, JournalResourceStage};
    use crate::journalSnapshotClassification::JournalJsonDiagnosticProfile;

    fn fidentityCreateOwner() -> OwnershipIdentity {
        OwnershipIdentity::fidentityRecordOwnership(
            LeaseIdentity::fidentityCreateLease(S_NO_PRIOR_OWNER.into()),
            LeaseIdentity::fidentityCreateLease("literal-lease-distinct".into()),
            LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal("7").unwrap()),
            BrowserSessionIdentity::fidentityCreateSession("literal-browser-distinct".into()),
        )
    }

    fn frecordCreateSession(recordFixture: &JournalMutationFixture) -> JournalSession {
        JournalSession::frecordCreate(recordFixture.frecordAcquire().unwrap(),
            JournalIntegerDigitPolicy::frecordCreate(4300).unwrap(),
            JournalJsonDiagnosticProfile::Cpython313Plus)
    }

    fn fnRequireCanonicalBusy(recordFixture: &JournalMutationFixture) {
        let resultLease = recordFixture.frecordAcquire();
        assert!(resultLease.is_err());
        let errorResource = resultLease.err().unwrap();
        assert!(errorResource.listIoIssues.iter()
            .any(|errorIssue| errorIssue.recordStage == JournalResourceStage::AcquireLock));
    }

    #[test]
    fn fnBindActualDistinctNameAndIdAndTransferTheSameRealJournalSession() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let recordSession = frecordCreateSession(&recordFixture);
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = CanonicalJournalOwner::frecordAdoptCurrentSession(recordSession,
            &mut dictRegistry, fidentityCreateOwner(), None).unwrap();
        assert!(matches!(dictRegistry.frecordCaptureOwnership(
            &ResourceName::fsCreate("fixture-owner".into()),
            &ResourceId::fidentityCreateId("fixture-owner".into())),
            Err(OwnershipRegistryError::WrongResource)));
        fnRequireCanonicalBusy(&recordFixture);
        let mut recordSession = recordOwner.frecordTakeCurrentSession(&dictRegistry).unwrap_or_else(|_| {
            panic!("actual current owner must transfer its same session")
        });
        let sOperationId = PythonString::fsCreateFromUnicode("owned-operation");
        recordSession.ftPrepareOperation(sOperationId.clone(), KnownOperationKind::Exec,
            PythonString::fsCreateFromUnicode("artifact-distinct"),
            PythonString::fsCreateFromUnicode("2001-02-03T04:05:06+00:00")).unwrap();
        let baActual = fs::read(recordFixture.pathControl.join("journal/fixture-owner.operationJournal")).unwrap();
        const BA_EXPECTED: &[u8] = br#"{
  "dictOperations": {
    "owned-operation": {
      "sKind": "exec",
      "sPreparedIso": "2001-02-03T04:05:06+00:00",
      "sState": "PREPARED",
      "sTarget": "artifact-distinct"
    }
  },
  "iSchemaVersion": 1,
  "sContainerName": "fixture-owner"
}"#;
        assert_eq!(baActual, BA_EXPECTED);
        recordSession.frecordSettleOperation(&sOperationId).unwrap();
        recordSession.frecordIntoLease().fnRelease().unwrap();
        assert!(dictRegistry.frecordCaptureOwnership(&ResourceName::fsCreate("fixture-owner".into()),
            &ResourceId::fidentityCreateId("fixture-resource-id".into())).is_ok());
        recordFixture.fnRemove();
    }

    #[test]
    fn fnRetainTheIncomingCanonicalSessionWhenAnOwnerIsAlreadyRecorded() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let recordSession = frecordCreateSession(&recordFixture);
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        dictRegistry.fnRecordAdoptedOwner(ResourceName::fsCreate("fixture-owner".into()),
            ResourceId::fidentityCreateId("fixture-resource-id".into()), fidentityCreateOwner(), None).unwrap();
        let errorFailure = CanonicalJournalOwner::frecordAdoptCurrentSession(recordSession,
            &mut dictRegistry, fidentityCreateOwner(), None).unwrap_err();
        assert!(matches!(errorFailure.ferrorBorrowCause(),
            JournalOwnerError::Registry(OwnershipRegistryError::AlreadyOwned)));
        assert!(!errorFailure.fbDidInsertRegistryRecord());
        fnRequireCanonicalBusy(&recordFixture);
        // Recovery returns custody; only this cfg-test parent disposes it here.
        recordFixture.fnDisposeUncertainLease(errorFailure.frecordRecoverSession().frecordIntoLease());
        recordFixture.fnRemove();
    }

    #[test]
    fn fnKeepTheCanonicalLeaseOnAConflictingBrowserSession() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let sOther = ResourceName::fsCreate("other-name".into());
        let identityOther = ResourceId::fidentityCreateId("other-id".into());
        let identityHeld = OwnershipIdentity::fidentityRecordOwnership(
            LeaseIdentity::fidentityCreateLease(S_NO_PRIOR_OWNER.into()),
            LeaseIdentity::fidentityCreateLease("other-lease".into()),
            LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal("19").unwrap()),
            BrowserSessionIdentity::fidentityCreateSession("literal-browser-distinct".into()),
        );
        dictRegistry.fnRecordAdoptedOwner(sOther.clone(), identityOther.clone(), identityHeld, None).unwrap();
        let errorFailure = CanonicalJournalOwner::frecordAdoptCurrentSession(
            frecordCreateSession(&recordFixture), &mut dictRegistry, fidentityCreateOwner(), None).unwrap_err();
        assert!(matches!(errorFailure.ferrorBorrowCause(),
            JournalOwnerError::Registry(OwnershipRegistryError::SessionAlreadyBound { sHeldName })
            if *sHeldName == sOther));
        assert!(!errorFailure.fbDidInsertRegistryRecord());
        assert!(dictRegistry.frecordCaptureOwnership(&sOther, &identityOther).is_ok());
        assert!(matches!(dictRegistry.frecordCaptureOwnership(&ResourceName::fsCreate("fixture-owner".into()),
            &ResourceId::fidentityCreateId("fixture-resource-id".into())), Err(OwnershipRegistryError::MissingOwner)));
        fnRequireCanonicalBusy(&recordFixture);
        errorFailure.frecordRecoverSession().frecordIntoLease().fnRelease().unwrap();
        recordFixture.frecordAcquire().unwrap().fnRelease().unwrap();
        recordFixture.fnRemove();
    }

    #[test]
    fn fnRejectAnEqualValueReplacementWithoutDroppingTheRealSession() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = CanonicalJournalOwner::frecordAdoptCurrentSession(
            frecordCreateSession(&recordFixture), &mut dictRegistry, fidentityCreateOwner(), None).unwrap();
        dictRegistry.frecordReplaceAdoptedOwnership(recordOwner.frecordBorrowOwnership(),
            fidentityCreateOwner()).unwrap();
        let resultSession = recordOwner.frecordTakeCurrentSession(&dictRegistry);
        assert!(resultSession.is_err());
        let errorFailure = resultSession.err().unwrap();
        assert!(matches!(errorFailure.ferrorBorrowCause(),
            JournalOwnerError::Registry(OwnershipRegistryError::StaleOwnership)));
        assert!(errorFailure.fbDidInsertRegistryRecord());
        fnRequireCanonicalBusy(&recordFixture);
        // Recovery returns custody; only this cfg-test parent disposes it here.
        recordFixture.fnDisposeUncertainLease(errorFailure.frecordRecoverSession().frecordIntoLease());
        recordFixture.fnRemove();
    }

    #[test]
    fn fnKeepAnEmptyPoisonPresentWithoutInventingANewTakeOrReleasePolicy() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = CanonicalJournalOwner::frecordAdoptCurrentSession(
            frecordCreateSession(&recordFixture), &mut dictRegistry, fidentityCreateOwner(),
            Some(PythonString::fsCreateFromUnicode(""))).unwrap();
        let recordSnapshot = recordOwner.frecordBorrowOwnership().clone();
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordSnapshot), Ok(true));
        let recordSession = recordOwner.frecordTakeCurrentSession(&dictRegistry)
            .unwrap_or_else(|_| panic!("currency must not invent a poison release policy"));
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordSnapshot), Ok(true));
        // Fixture disposal is not permission to release a poisoned production owner.
        recordFixture.fnDisposeUncertainLease(recordSession.frecordIntoLease());
        recordFixture.fnRemove();
    }

    #[test]
    fn fnRejectRevokedAdmissionBeforeInsertingAnOwnerAndRetainItsLease() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let recordSession = frecordCreateSession(&recordFixture);
        recordFixture.fnRevoke();
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let errorFailure = CanonicalJournalOwner::frecordAdoptCurrentSession(recordSession,
            &mut dictRegistry, fidentityCreateOwner(), None).unwrap_err();
        assert!(matches!(errorFailure.ferrorBorrowCause(), JournalOwnerError::Resource(_)));
        assert!(!errorFailure.fbDidInsertRegistryRecord());
        assert!(matches!(dictRegistry.frecordCaptureOwnership(&ResourceName::fsCreate("fixture-owner".into()),
            &ResourceId::fidentityCreateId("fixture-resource-id".into())),
            Err(OwnershipRegistryError::MissingOwner)));
        recordFixture.fnDisposeUncertainLease(errorFailure.frecordRecoverSession().frecordIntoLease());
        recordFixture.fnRemove();
    }

    #[test]
    fn fnKeepTheOwnerAndSessionWhenTheNamedCanonicalHolderIsReplaced() {
        let recordFixture = JournalMutationFixture::frecordCreate();
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = CanonicalJournalOwner::frecordAdoptCurrentSession(
            frecordCreateSession(&recordFixture), &mut dictRegistry, fidentityCreateOwner(), None).unwrap();
        let recordSnapshot = recordOwner.frecordBorrowOwnership().clone();
        let pathLock = recordFixture.pathControl.join("locks/fixture-owner.lock");
        let baHolder = fs::read(&pathLock).unwrap();
        fs::rename(&pathLock, pathLock.with_extension("old")).unwrap();
        fs::write(&pathLock, baHolder).unwrap();
        let resultSession = recordOwner.frecordTakeCurrentSession(&dictRegistry);
        assert!(resultSession.is_err());
        let errorFailure = resultSession.err().unwrap();
        assert!(matches!(errorFailure.ferrorBorrowCause(), JournalOwnerError::Resource(_)));
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordSnapshot), Ok(false));
        recordFixture.fnDisposeUncertainLease(errorFailure.frecordRecoverSession().frecordIntoLease());
        recordFixture.fnRemove();
    }
}
