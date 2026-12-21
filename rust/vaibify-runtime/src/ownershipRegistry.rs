//! Current name-keyed ownership observations; no lease issuance or physical release.
//! The app retains canonical exclusion and serializes adoption, supersession,
//! poison fencing and eventual settlement around this safe runtime state.
#![forbid(unsafe_code)]

use std::collections::BTreeMap;
use std::sync::Arc;
use vaibify_domain::operationJournal::PythonString;
use vaibify_domain::ownershipIdentity::OwnershipIdentity;
use vaibify_domain::resourceIdentity::{BrowserSessionIdentity, LeaseIdentity, ResourceId, ResourceName};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum OwnershipRegistryError {
    MissingOwner,
    WrongResource,
    StaleOwnership,
    AlreadyOwned,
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

    /// Records facts only after the app has adopted the canonical resource lease.
    /// This method acquires no resource, issues no admission and mints no identity.
    pub fn fnRecordAdoptedOwner(
        &mut self, sName: ResourceName, identityResource: ResourceId,
        identityOwnership: OwnershipIdentity, optionalsPoison: Option<PythonString>,
    ) -> Result<(), OwnershipRegistryError> {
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
        let recordOwner = self.frecordReadCurrentOwnerMut(recordSnapshot)?;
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
