//! Current name-keyed ownership observations; no lease issuance or physical release.
//! The app retains canonical exclusion and serializes adoption, supersession,
//! poison fencing and eventual settlement around this safe runtime state.
#![forbid(unsafe_code)]

use std::collections::BTreeMap;
use std::sync::Arc;
use vaibify_domain::operationJournal::PythonString;
use vaibify_domain::ownershipIdentity::OwnershipIdentity;
use vaibify_domain::resourceIdentity::{BrowserSessionIdentity, LeaseIdentity, ResourceId, ResourceName};

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum OwnershipRegistryError {
    MissingOwner,
    WrongResource,
    StaleOwnership,
    AlreadyOwned,
    SessionAlreadyBound { sHeldName: ResourceName },
    Poisoned,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum OwnershipMaintenanceFailure {
    JournalBackend,
    TerminalDrain,
}

struct OwnershipRegistryRecord {
    identityResource: ResourceId,
    identityOwnership: Arc<OwnershipIdentity>,
    optionalsPoison: Option<PythonString>,
    optionalerrorLastMaintenanceFailure: Option<OwnershipMaintenanceFailure>,
}

/// An opaque observation, never a lease or proof of physical settlement.
#[derive(Clone)]
pub struct OwnershipSnapshot {
    sName: ResourceName,
    identityResource: ResourceId,
    identityOwnership: Arc<OwnershipIdentity>,
}

pub struct RuntimeOwnershipRegistry {
    dictOwners: BTreeMap<ResourceName, OwnershipRegistryRecord>,
}

impl RuntimeOwnershipRegistry {
    pub fn fdictCreateEmpty() -> Self {
        Self { dictOwners: BTreeMap::new() }
    }

    /// Check the current owners before a claim. A later adoption repeats the
    /// check under exclusive access, including when a poisoned owner remains.
    pub fn fnRequireSessionAvailable(
        &self, identityBrowser: &BrowserSessionIdentity, sName: &ResourceName,
    ) -> Result<(), OwnershipRegistryError> {
        if identityBrowser.fbIsEmpty() {
            return Ok(());
        }
        for (sHeldName, recordOwner) in &self.dictOwners {
            if sHeldName != sName && recordOwner.identityOwnership.fidentityBorrowBrowserSession() == identityBrowser {
                return Err(OwnershipRegistryError::SessionAlreadyBound { sHeldName: sHeldName.clone() });
            }
        }
        Ok(())
    }

    /// Records facts only after the app has adopted the canonical resource lease.
    /// This method acquires no resource, issues no admission and mints no identity.
    pub fn fnRecordAdoptedOwner(
        &mut self, sName: ResourceName, identityResource: ResourceId,
        identityOwnership: OwnershipIdentity, optionalsPoison: Option<PythonString>,
    ) -> Result<(), OwnershipRegistryError> {
        self.fnRequireSessionAvailable(identityOwnership.fidentityBorrowBrowserSession(), &sName)?;
        if self.dictOwners.contains_key(&sName) {
            return Err(OwnershipRegistryError::AlreadyOwned);
        }
        self.dictOwners.insert(sName, OwnershipRegistryRecord {
            identityResource, identityOwnership: Arc::new(identityOwnership),
            optionalsPoison, optionalerrorLastMaintenanceFailure: None,
        });
        Ok(())
    }

    fn frecordReadOwnerForResource(
        &self, sName: &ResourceName, identityResource: &ResourceId,
    ) -> Result<&OwnershipRegistryRecord, OwnershipRegistryError> {
        let recordOwner = self.dictOwners.get(sName).ok_or(OwnershipRegistryError::MissingOwner)?;
        if recordOwner.identityResource != *identityResource {
            return Err(OwnershipRegistryError::WrongResource);
        }
        Ok(recordOwner)
    }

    pub fn frecordCaptureOwnership(
        &self, sName: &ResourceName, identityResource: &ResourceId,
    ) -> Result<OwnershipSnapshot, OwnershipRegistryError> {
        let recordOwner = self.frecordReadOwnerForResource(sName, identityResource)?;
        Ok(OwnershipSnapshot {
            sName: sName.clone(), identityResource: recordOwner.identityResource.clone(),
            identityOwnership: Arc::clone(&recordOwner.identityOwnership),
        })
    }

    fn frecordReadCurrentOwner(
        &self, recordSnapshot: &OwnershipSnapshot,
    ) -> Result<&OwnershipRegistryRecord, OwnershipRegistryError> {
        let recordOwner = self.frecordReadOwnerForResource(
            &recordSnapshot.sName, &recordSnapshot.identityResource,
        )?;
        if !Arc::ptr_eq(&recordSnapshot.identityOwnership, &recordOwner.identityOwnership)
            || !recordSnapshot.identityOwnership.fbOwnershipIdentityStillHolds(
                Some(recordOwner.identityOwnership.as_ref()),
            )
        {
            return Err(OwnershipRegistryError::StaleOwnership);
        }
        Ok(recordOwner)
    }

    fn frecordReadCurrentOwnerMut(
        &mut self, recordSnapshot: &OwnershipSnapshot,
    ) -> Result<&mut OwnershipRegistryRecord, OwnershipRegistryError> {
        self.frecordReadCurrentOwner(recordSnapshot)?;
        self.dictOwners.get_mut(&recordSnapshot.sName).ok_or(OwnershipRegistryError::MissingOwner)
    }

    /// Records an already-arbitrated app supersession; it does not arbitrate
    /// admission, transfer credentials, update sockets or release exclusion.
    pub fn frecordReplaceAdoptedOwnership(
        &mut self, recordSnapshot: &OwnershipSnapshot, identitySuccessor: OwnershipIdentity,
    ) -> Result<OwnershipSnapshot, OwnershipRegistryError> {
        let resultSession = self.fnRequireSessionAvailable(
            identitySuccessor.fidentityBorrowBrowserSession(), &recordSnapshot.sName);
        let recordOwner = self.frecordReadCurrentOwnerMut(recordSnapshot)?;
        resultSession?;
        if recordOwner.optionalsPoison.is_some() {
            return Err(OwnershipRegistryError::Poisoned);
        }
        recordOwner.identityOwnership = Arc::new(identitySuccessor);
        recordOwner.optionalerrorLastMaintenanceFailure = None;
        Ok(OwnershipSnapshot {
            sName: recordSnapshot.sName.clone(), identityResource: recordOwner.identityResource.clone(),
            identityOwnership: Arc::clone(&recordOwner.identityOwnership),
        })
    }

    /// Identity binding only; mutation admission must also inspect current poison.
    pub fn fbBrowserSessionOwnsLease(
        &self, recordSnapshot: &OwnershipSnapshot,
        identityBrowser: &BrowserSessionIdentity, identityLease: &LeaseIdentity,
    ) -> Result<bool, OwnershipRegistryError> {
        let recordOwner = self.frecordReadCurrentOwner(recordSnapshot)?;
        Ok(recordOwner.identityOwnership.fbBrowserSessionOwnsLease(identityBrowser, identityLease))
    }

    /// This is arbitration only: true never removes an owner or frees a lock.
    pub fn fbReleaseWouldBePermitted(
        &self, recordSnapshot: &OwnershipSnapshot,
        identityBrowser: &BrowserSessionIdentity, identityLease: &LeaseIdentity,
    ) -> Result<bool, OwnershipRegistryError> {
        let recordOwner = self.frecordReadCurrentOwner(recordSnapshot)?;
        Ok(recordOwner.identityOwnership.fbReleaseWouldBePermitted(
            recordOwner.optionalsPoison.is_some(), identityBrowser, identityLease,
        ))
    }

    pub fn fbReadPoisonPresence(
        &self, recordSnapshot: &OwnershipSnapshot,
    ) -> Result<bool, OwnershipRegistryError> {
        Ok(self.frecordReadCurrentOwner(recordSnapshot)?.optionalsPoison.is_some())
    }

    /// The app must fence channels with this transition under its existing lock.
    /// There is no clear-poison operation before reconciliation is implemented.
    pub fn fnRecordPoison(
        &mut self, recordSnapshot: &OwnershipSnapshot, sPoison: PythonString,
    ) -> Result<(), OwnershipRegistryError> {
        self.frecordReadCurrentOwnerMut(recordSnapshot)?.optionalsPoison = Some(sPoison);
        Ok(())
    }

    /// A failed observation retains this owner and touches no other resource.
    pub fn fnRetainAfterMaintenanceFailure(
        &mut self, recordSnapshot: &OwnershipSnapshot, errorFailure: OwnershipMaintenanceFailure,
    ) -> Result<(), OwnershipRegistryError> {
        self.frecordReadCurrentOwnerMut(recordSnapshot)?.optionalerrorLastMaintenanceFailure = Some(errorFailure);
        Ok(())
    }

    /// The last observed failure is a report, not a new release/admission rule.
    pub fn foptionalerrorReadLastMaintenanceFailure(
        &self, recordSnapshot: &OwnershipSnapshot,
    ) -> Result<Option<OwnershipMaintenanceFailure>, OwnershipRegistryError> {
        Ok(self.frecordReadCurrentOwner(recordSnapshot)?.optionalerrorLastMaintenanceFailure)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use vaibify_domain::operationJournal::JournalInteger;
    use vaibify_domain::resourceIdentity::LeaseGeneration;

    fn fidentityCreateFixture(sLease: &str, sGeneration: &str, sBrowser: &str) -> OwnershipIdentity {
        OwnershipIdentity::fidentityRecordOwnership(
            LeaseIdentity::fidentityCreateLease(String::from("<no prior owner>")),
            LeaseIdentity::fidentityCreateLease(String::from(sLease)),
            LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal(sGeneration).unwrap()),
            BrowserSessionIdentity::fidentityCreateSession(String::from(sBrowser)),
        )
    }

    fn frecordAdoptFixture(
        dictRegistry: &mut RuntimeOwnershipRegistry, sName: &str, sId: &str,
        sLease: &str, sGeneration: &str, sBrowser: &str,
    ) -> OwnershipSnapshot {
        let sResourceName = ResourceName::fsCreate(String::from(sName));
        let identityResource = ResourceId::fidentityCreateId(String::from(sId));
        dictRegistry.fnRecordAdoptedOwner(
            sResourceName.clone(), identityResource.clone(),
            fidentityCreateFixture(sLease, sGeneration, sBrowser), None,
        ).unwrap();
        dictRegistry.frecordCaptureOwnership(&sResourceName, &identityResource).unwrap()
    }

    #[test]
    fn fnKeepResourceNamesAndIdsDistinct() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "opaque-alpha-id", "lease-A", "7", "browser-A");
        assert!(matches!(dictRegistry.frecordCaptureOwnership(
            &ResourceName::fsCreate(String::from("opaque-alpha-id")),
            &ResourceId::fidentityCreateId(String::from("opaque-alpha-id")),
        ), Err(OwnershipRegistryError::MissingOwner)));
        assert!(matches!(dictRegistry.frecordCaptureOwnership(
            &ResourceName::fsCreate(String::from("alpha-name")),
            &ResourceId::fidentityCreateId(String::from("opaque-beta-id")),
        ), Err(OwnershipRegistryError::WrongResource)));
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordOwner), Ok(false));
        assert_eq!(dictRegistry.fnRecordAdoptedOwner(
            ResourceName::fsCreate(String::from("alpha-name")),
            ResourceId::fidentityCreateId(String::from("opaque-other-id")),
            fidentityCreateFixture("foreign", "9", "other"), None,
        ), Err(OwnershipRegistryError::AlreadyOwned));
    }

    #[test]
    fn fnRefuseASecondResourceForTheSameBoundBrowserBeforeChangingOwners() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordFirst = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "opaque-id", "lease-A", "7", "browser-A");
        let sSecond = ResourceName::fsCreate("opaque-id".into());
        let identitySecond = ResourceId::fidentityCreateId("alpha-name".into());
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession("browser-A".into());
        let errorExpected = OwnershipRegistryError::SessionAlreadyBound {
            sHeldName: ResourceName::fsCreate("alpha-name".into()),
        };
        assert_eq!(dictRegistry.fnRequireSessionAvailable(&identityBrowser, &recordFirst.sName), Ok(()));
        assert_eq!(dictRegistry.fnRequireSessionAvailable(&identityBrowser, &sSecond), Err(errorExpected.clone()));
        assert_eq!(dictRegistry.fnRecordAdoptedOwner(sSecond.clone(), identitySecond.clone(),
            fidentityCreateFixture("lease-B", "19", "browser-A"), None), Err(errorExpected.clone()));
        assert!(matches!(dictRegistry.frecordCaptureOwnership(&sSecond, &identitySecond),
            Err(OwnershipRegistryError::MissingOwner)));
        let recordSecond = frecordAdoptFixture(&mut dictRegistry, "opaque-id", "alpha-name", "lease-B", "19", "browser-B");
        assert_eq!(dictRegistry.fnRecordAdoptedOwner(sSecond, identitySecond,
            fidentityCreateFixture("lease-C", "21", "browser-A"), None), Err(errorExpected));
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordFirst), Ok(false));
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordSecond), Ok(false));
    }

    #[test]
    fn fnKeepBrowserBindingsCurrentAcrossFailedAndSuccessfulSupersession() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordFirst = frecordAdoptFixture(&mut dictRegistry, "alpha", "id-A", "lease-A", "7", "browser-A");
        let recordOther = frecordAdoptFixture(&mut dictRegistry, "beta", "id-B", "lease-B", "19", "browser-B");
        dictRegistry.fnRecordPoison(&recordOther, PythonString::fsCreateFromUnicode("")).unwrap();
        assert!(matches!(dictRegistry.frecordReplaceAdoptedOwnership(
            &recordOther, fidentityCreateFixture("lease-C", "20", "browser-A")),
            Err(OwnershipRegistryError::SessionAlreadyBound { sHeldName }) if sHeldName.fsBorrowName() == "alpha"));
        let resultConflict = dictRegistry.frecordReplaceAdoptedOwnership(
            &recordFirst, fidentityCreateFixture("lease-C", "8", "browser-B"));
        assert!(matches!(resultConflict, Err(OwnershipRegistryError::SessionAlreadyBound { sHeldName })
            if sHeldName.fsBorrowName() == "beta"));
        let recordNext = dictRegistry.frecordReplaceAdoptedOwnership(
            &recordFirst, fidentityCreateFixture("lease-D", "8", "browser-D")).unwrap();
        let identityNew = BrowserSessionIdentity::fidentityCreateSession("browser-D".into());
        assert!(matches!(dictRegistry.fnRequireSessionAvailable(&identityNew, &recordOther.sName),
            Err(OwnershipRegistryError::SessionAlreadyBound { sHeldName }) if sHeldName.fsBorrowName() == "alpha"));
        let recordThird = frecordAdoptFixture(&mut dictRegistry, "gamma", "id-C", "lease-E", "1", "browser-A");
        assert!(matches!(dictRegistry.frecordReplaceAdoptedOwnership(
            &recordFirst, fidentityCreateFixture("lease-F", "9", "browser-B")),
            Err(OwnershipRegistryError::StaleOwnership)));
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordNext), Ok(false));
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordThird), Ok(false));
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordOther), Ok(true));
    }

    #[test]
    fn fnAllowMultipleUnboundResourcesWithoutGrantingBrowserAuthority() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordFirst = frecordAdoptFixture(&mut dictRegistry, "alpha", "id-A", "lease-A", "7", "");
        let recordOther = frecordAdoptFixture(&mut dictRegistry, "beta", "id-B", "lease-B", "19", "");
        let identityEmpty = BrowserSessionIdentity::fidentityCreateSession(String::new());
        for (recordOwner, sLease) in [(recordFirst, "lease-A"), (recordOther, "lease-B")] {
            assert_eq!(dictRegistry.fbBrowserSessionOwnsLease(&recordOwner, &identityEmpty,
                &LeaseIdentity::fidentityCreateLease(sLease.into())), Ok(false));
        }
    }

    #[test]
    fn fnRejectEverySupersededIdentityAndRepeatedValueRecord() {
        for (sLease, sGeneration, sBrowser) in [
            ("lease-B", "7", "browser-A"), ("lease-A", "8", "browser-A"),
            ("lease-A", "7", "browser-B"), ("lease-A", "7", "browser-A"),
        ] {
            let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
            let recordOld = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "opaque-alpha-id", "lease-A", "7", "browser-A");
            let recordNew = dictRegistry.frecordReplaceAdoptedOwnership(
                &recordOld, fidentityCreateFixture(sLease, sGeneration, sBrowser),
            ).unwrap();
            assert_eq!(dictRegistry.fbReadPoisonPresence(&recordOld), Err(OwnershipRegistryError::StaleOwnership));
            assert_eq!(dictRegistry.fbReadPoisonPresence(&recordNew), Ok(false));
            assert_eq!(dictRegistry.fnRecordPoison(
                &recordOld, PythonString::fsCreateFromUnicode("old-failure"),
            ), Err(OwnershipRegistryError::StaleOwnership));
            assert_eq!(dictRegistry.fnRetainAfterMaintenanceFailure(
                &recordOld, OwnershipMaintenanceFailure::JournalBackend,
            ), Err(OwnershipRegistryError::StaleOwnership));
            assert_eq!(dictRegistry.foptionalerrorReadLastMaintenanceFailure(&recordNew), Ok(None));
        }
    }

    #[test]
    fn fnRetainTheFaultedOwnerWhileTheOtherOwnerProgresses() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordFaulted = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "opaque-alpha-id", "lease-A", "7", "browser-A");
        let recordReady = frecordAdoptFixture(&mut dictRegistry, "beta-name", "opaque-beta-id", "lease-B", "19", "browser-B");
        dictRegistry.fnRetainAfterMaintenanceFailure(&recordFaulted, OwnershipMaintenanceFailure::JournalBackend).unwrap();
        let recordSuccessor = dictRegistry.frecordReplaceAdoptedOwnership(
            &recordReady, fidentityCreateFixture("lease-C", "20", "browser-C"),
        ).unwrap();
        assert_eq!(dictRegistry.foptionalerrorReadLastMaintenanceFailure(&recordFaulted), Ok(Some(OwnershipMaintenanceFailure::JournalBackend)));
        assert_eq!(dictRegistry.foptionalerrorReadLastMaintenanceFailure(&recordSuccessor), Ok(None));
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordFaulted), Ok(false));
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordReady), Err(OwnershipRegistryError::StaleOwnership));
    }

    #[test]
    fn fnTreatEmptyPoisonAsPresentAndKeepTheOtherOwnerIndependent() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordPoisoned = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "opaque-alpha-id", "lease-A", "7", "browser-A");
        let recordOther = frecordAdoptFixture(&mut dictRegistry, "beta-name", "opaque-beta-id", "lease-B", "19", "browser-B");
        dictRegistry.fnRecordPoison(&recordPoisoned, PythonString::fsCreateFromUnicode("")).unwrap();
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordPoisoned), Ok(true));
        assert_eq!(dictRegistry.fbReleaseWouldBePermitted(
            &recordPoisoned, &BrowserSessionIdentity::fidentityCreateSession(String::from("browser-A")),
            &LeaseIdentity::fidentityCreateLease(String::from("lease-A")),
        ), Ok(false));
        assert!(matches!(dictRegistry.frecordReplaceAdoptedOwnership(
            &recordPoisoned, fidentityCreateFixture("replacement", "8", "new-browser"),
        ), Err(OwnershipRegistryError::Poisoned)));
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordOther), Ok(false));
    }

    #[test]
    fn fnKeepBrowserPairArbitrationSeparateFromPhysicalRelease() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordBound = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "opaque-alpha-id", "lease-A", "7", "browser-A");
        let recordUnbound = frecordAdoptFixture(&mut dictRegistry, "beta-name", "opaque-beta-id", "lease-B", "19", "");
        let identityForeignBrowser = BrowserSessionIdentity::fidentityCreateSession(String::from("browser-other"));
        assert_eq!(dictRegistry.fbBrowserSessionOwnsLease(
            &recordBound, &identityForeignBrowser, &LeaseIdentity::fidentityCreateLease(String::from("lease-A")),
        ), Ok(false));
        assert_eq!(dictRegistry.fbReleaseWouldBePermitted(
            &recordBound, &identityForeignBrowser, &LeaseIdentity::fidentityCreateLease(String::from("lease-A")),
        ), Ok(false));
        assert_eq!(dictRegistry.fbBrowserSessionOwnsLease(
            &recordUnbound, &identityForeignBrowser, &LeaseIdentity::fidentityCreateLease(String::from("lease-B")),
        ), Ok(false));
        assert_eq!(dictRegistry.fbReleaseWouldBePermitted(
            &recordUnbound, &identityForeignBrowser, &LeaseIdentity::fidentityCreateLease(String::from("lease-B")),
        ), Ok(true));
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordUnbound), Ok(false));
    }
}
