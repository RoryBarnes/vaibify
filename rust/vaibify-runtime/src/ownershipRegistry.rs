//! Current name-keyed ownership observations; no lease issuance or physical release.
//! The app retains canonical exclusion and serializes adoption, supersession,
//! poison fencing and eventual settlement around this safe runtime state.
#![forbid(unsafe_code)]

use std::collections::BTreeMap;
use std::sync::Arc;
use std::time::Instant;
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
    ForeignLease,
    DuplicatePipeline,
    ConnectionCountOverflow,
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
    recordActivity: BrowserActivity,
    optionalsPoison: Option<PythonString>,
    optionalerrorLastMaintenanceFailure: Option<OwnershipMaintenanceFailure>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum BrowserLane {
    Pipeline,
    Terminal,
}

/// No timestamp means this owner has never had a browser socket.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct BrowserActivity {
    pub iLiveConnectionCount: usize,
    pub bPipelineConnected: bool,
    pub optionalrecordLastChange: Option<Instant>,
    pub optionalrecordOrphanedSince: Option<Instant>,
}

impl BrowserActivity {
    /// Reclaims and starts extend grace only after a socket has existed.
    fn fnRefreshReconnectClock(&mut self) {
        if self.optionalrecordLastChange.is_some() {
            self.optionalrecordLastChange = Some(Instant::now());
        }
    }

    /// Count from the final disconnect or a more recent ownership refresh.
    pub fn fbIsPastReconnectWindow(&self, recordNow: Instant, dWindowSeconds: f64) -> bool {
        self.optionalrecordOrphanedSince.is_none() && self.iLiveConnectionCount == 0
            && self.optionalrecordLastChange.and_then(|recordClosed| recordNow.checked_duration_since(recordClosed))
                .is_some_and(|recordElapsed| recordElapsed.as_secs_f64() >= dWindowSeconds)
    }
}

/// Only an explicit disconnect ends the accounting for this socket.
#[must_use]
pub struct BrowserConnection {
    recordOwnership: OwnershipSnapshot,
    recordLane: BrowserLane,
}

/// An opaque observation, never a lease or proof of physical settlement.
#[derive(Clone)]
pub struct OwnershipSnapshot {
    sName: ResourceName,
    identityResource: ResourceId,
    identityOwnership: Arc<OwnershipIdentity>,
}

impl OwnershipSnapshot {
    pub fn ftBorrowBrowserBinding(&self) -> (&str, &str) {
        (self.sName.fsBorrowName(), self.identityOwnership.fidentityBorrowBrowserSession().fsBorrowSessionId())
    }
}

impl OwnershipRegistryRecord {
    fn frecordCaptureOwnership(&self, sName: &ResourceName) -> OwnershipSnapshot {
        OwnershipSnapshot {
            sName: sName.clone(), identityResource: self.identityResource.clone(),
            identityOwnership: Arc::clone(&self.identityOwnership),
        }
    }
}

pub struct RuntimeOwnershipRegistry {
    dictOwners: BTreeMap<ResourceName, OwnershipRegistryRecord>,
}

impl RuntimeOwnershipRegistry {
    pub fn fdictCreateEmpty() -> Self {
        Self { dictOwners: BTreeMap::new() }
    }

    fn foptionaltFindBrowserOwner(
        &self, identityBrowser: &BrowserSessionIdentity,
    ) -> Option<(&ResourceName, &OwnershipRegistryRecord)> {
        if identityBrowser.fbIsEmpty() {
            return None;
        }
        self.dictOwners.iter().find(|(_, recordOwner)|
            recordOwner.identityOwnership.fidentityBorrowBrowserSession() == identityBrowser)
    }

    /// Capture activity and its exact owner together, including poisoned owners.
    pub fn foptionaltCaptureBrowserOwner(
        &self, identityBrowser: &BrowserSessionIdentity,
    ) -> Option<(OwnershipSnapshot, BrowserActivity)> {
        let (sName, recordOwner) = self.foptionaltFindBrowserOwner(identityBrowser)?;
        Some((recordOwner.frecordCaptureOwnership(sName), recordOwner.recordActivity))
    }

    /// A disconnected owner can outlive the credential that opened its socket.
    pub fn flistCaptureReconnectTimeouts(&self, dWindowSeconds: f64) -> Vec<OwnershipSnapshot> {
        let recordNow = Instant::now();
        self.dictOwners.iter()
            .filter(|(_, recordOwner)| recordOwner.recordActivity.fbIsPastReconnectWindow(recordNow, dWindowSeconds))
            .map(|(sName, recordOwner)| recordOwner.frecordCaptureOwnership(sName))
            .collect()
    }

    /// Check the current owners before a claim. A later adoption repeats the
    /// check under exclusive access, including when a poisoned owner remains.
    pub fn fnRequireSessionAvailable(
        &self, identityBrowser: &BrowserSessionIdentity, sName: &ResourceName,
    ) -> Result<(), OwnershipRegistryError> {
        if let Some((sHeldName, _)) = self.foptionaltFindBrowserOwner(identityBrowser) {
            if sHeldName != sName {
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
            recordActivity: BrowserActivity::default(),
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
        Ok(recordOwner.frecordCaptureOwnership(sName))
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

    /// Detach the old counts on a committed supersession. The app still
    /// owns credential transfer and physical closure of detached sockets.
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
        recordOwner.recordActivity = BrowserActivity::default();
        recordOwner.optionalerrorLastMaintenanceFailure = None;
        Ok(recordOwner.frecordCaptureOwnership(&recordSnapshot.sName))
    }

    pub fn frecordReadBrowserActivity(
        &self, recordSnapshot: &OwnershipSnapshot,
    ) -> Result<BrowserActivity, OwnershipRegistryError> {
        Ok(self.frecordReadCurrentOwner(recordSnapshot)?.recordActivity)
    }

    /// Only the idempotent reclaim branch. Never grant a new lease or
    /// change the session binding on a mismatched or transitional claim.
    pub fn fbRefreshSameLeaseClaim(
        &mut self, recordSnapshot: &OwnershipSnapshot,
        identityBrowser: &BrowserSessionIdentity, identityLease: &LeaseIdentity,
    ) -> Result<bool, OwnershipRegistryError> {
        self.fnRequireSessionAvailable(identityBrowser, &recordSnapshot.sName)?;
        let recordOwner = self.frecordReadCurrentOwnerMut(recordSnapshot)?;
        if recordOwner.optionalsPoison.is_some() {
            return Err(OwnershipRegistryError::Poisoned);
        }
        if !recordOwner.identityOwnership.fbMatchesPresentedLease(identityBrowser, identityLease) {
            return Ok(false);
        }
        recordOwner.recordActivity.fnRefreshReconnectClock();
        Ok(true)
    }

    /// The caller has matched the exact start reservation under the mutation
    /// lock. This updates only reconnect grace on that same owner.
    pub fn fnRefreshAfterSuccessfulStart(
        &mut self, recordSnapshot: &OwnershipSnapshot,
    ) -> Result<(), OwnershipRegistryError> {
        self.frecordReadCurrentOwnerMut(recordSnapshot)?.recordActivity.fnRefreshReconnectClock();
        Ok(())
    }

    /// Retain the current lease, poison and live counts until their own settlement.
    pub fn fbMarkBrowserOrphaned(
        &mut self, recordSnapshot: &OwnershipSnapshot, identityBrowser: &BrowserSessionIdentity,
    ) -> bool {
        let Ok(recordOwner) = self.frecordReadCurrentOwnerMut(recordSnapshot) else { return false; };
        if identityBrowser.fbIsEmpty() || recordOwner.identityOwnership.fidentityBorrowBrowserSession() != identityBrowser
            || recordOwner.recordActivity.optionalrecordOrphanedSince.is_some()
        {
            return false;
        }
        recordOwner.recordActivity.optionalrecordOrphanedSince = Some(Instant::now());
        true
    }

    /// The app checks origin, browser credential and bound lease before shutdown
    /// admission. Recheck the pair here when counting the browser socket.
    pub fn frecordOpenBrowserConnection(
        &mut self, recordSnapshot: &OwnershipSnapshot, identityBrowser: &BrowserSessionIdentity,
        identityLease: &LeaseIdentity, recordLane: BrowserLane,
    ) -> Result<BrowserConnection, OwnershipRegistryError> {
        let recordOwner = self.frecordReadCurrentOwnerMut(recordSnapshot)?;
        if recordOwner.recordActivity.optionalrecordOrphanedSince.is_some()
            || !recordOwner.identityOwnership.fbBrowserSessionOwnsLease(identityBrowser, identityLease)
        {
            return Err(OwnershipRegistryError::ForeignLease);
        }
        let recordActivity = &mut recordOwner.recordActivity;
        if recordLane == BrowserLane::Pipeline {
            if recordOwner.optionalsPoison.is_some() {
                return Err(OwnershipRegistryError::Poisoned);
            }
            if recordActivity.bPipelineConnected {
                return Err(OwnershipRegistryError::DuplicatePipeline);
            }
        }
        recordActivity.iLiveConnectionCount = recordActivity.iLiveConnectionCount.checked_add(1)
            .ok_or(OwnershipRegistryError::ConnectionCountOverflow)?;
        recordActivity.bPipelineConnected |= recordLane == BrowserLane::Pipeline;
        recordActivity.optionalrecordLastChange = Some(Instant::now());
        Ok(BrowserConnection { recordOwnership: recordSnapshot.clone(), recordLane })
    }

    /// The terminal input loop checks only its original session. Pipeline
    /// frames also need the current, unpoisoned owner on every dispatch.
    pub fn fbAllowBrowserFrame(
        &self, recordConnection: &BrowserConnection, identityBrowser: &BrowserSessionIdentity,
    ) -> bool {
        let recordAccepted = &recordConnection.recordOwnership;
        if recordAccepted.identityOwnership.fidentityBorrowBrowserSession() != identityBrowser {
            return false;
        }
        recordConnection.recordLane == BrowserLane::Terminal
            || self.frecordReadCurrentOwner(recordAccepted)
                .is_ok_and(|recordOwner| recordOwner.optionalsPoison.is_none()
                    && recordOwner.recordActivity.optionalrecordOrphanedSince.is_none())
    }

    /// Consume one unique record. A detached socket cannot change its successor's clock.
    pub fn fnRecordBrowserDisconnect(
        &mut self, recordConnection: BrowserConnection,
    ) -> Result<(), (OwnershipRegistryError, BrowserConnection)> {
        let recordOwner = match self.frecordReadCurrentOwnerMut(&recordConnection.recordOwnership) {
            Ok(recordOwner) => recordOwner,
            Err(errorOwner) => return Err((errorOwner, recordConnection)),
        };
        let recordActivity = &mut recordOwner.recordActivity;
        recordActivity.iLiveConnectionCount -= 1;
        if recordConnection.recordLane == BrowserLane::Pipeline {
            recordActivity.bPipelineConnected = false;
        }
        recordActivity.optionalrecordLastChange = Some(Instant::now());
        Ok(())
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
    fn fnMeasureReconnectGraceFromTheFinalDisconnect() {
        use std::time::Duration;
        let recordClosed = Instant::now();
        let mut recordActivity = BrowserActivity::default();
        assert!(!recordActivity.fbIsPastReconnectWindow(recordClosed, 0.0));
        recordActivity.optionalrecordLastChange = Some(recordClosed);
        let recordDeadline = recordClosed + Duration::from_millis(15250);
        assert!(!recordActivity.fbIsPastReconnectWindow(recordDeadline - Duration::from_nanos(1), 15.25));
        assert!(recordActivity.fbIsPastReconnectWindow(recordDeadline, 15.25));
        assert!(!recordActivity.fbIsPastReconnectWindow(recordDeadline, f64::INFINITY));
        recordActivity.optionalrecordLastChange = Some(recordDeadline);
        assert!(!recordActivity.fbIsPastReconnectWindow(recordClosed, 0.0));
        assert!(!recordActivity.fbIsPastReconnectWindow(recordDeadline, 15.25));
        assert!(recordActivity.fbIsPastReconnectWindow(recordDeadline, 0.0));
        recordActivity.optionalrecordOrphanedSince = Some(recordDeadline);
        assert!(!recordActivity.fbIsPastReconnectWindow(recordDeadline, 0.0));
    }

    #[test]
    fn fnKeepAnExpiryObservationBoundToTheExactBrowserOwner() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordFirst = frecordAdoptFixture(&mut dictRegistry, "alpha", "opaque", "lease", "7", "session");
        let recordOther = frecordAdoptFixture(&mut dictRegistry, "opaque", "alpha", "other", "8", "");
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession("session".into());
        let identityEmpty = BrowserSessionIdentity::fidentityCreateSession(String::new());
        assert!(dictRegistry.foptionaltCaptureBrowserOwner(&identityEmpty).is_none());
        let (recordObserved, recordActivity) = dictRegistry.foptionaltCaptureBrowserOwner(&identityBrowser).unwrap();
        assert_eq!(recordObserved.sName, recordFirst.sName);
        assert_eq!(recordObserved.identityResource, recordFirst.identityResource);
        assert_eq!(recordActivity, BrowserActivity::default());
        let recordReplaced = dictRegistry.frecordReplaceAdoptedOwnership(
            &recordFirst, fidentityCreateFixture("lease", "7", "session")).unwrap();
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordObserved), Err(OwnershipRegistryError::StaleOwnership));
        dictRegistry.frecordReplaceAdoptedOwnership(
            &recordReplaced, fidentityCreateFixture("new", "8", "successor")).unwrap();
        assert!(dictRegistry.foptionaltCaptureBrowserOwner(&identityBrowser).is_none());
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordOther), Ok(false));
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

    fn frecordOpenFixture(
        dictRegistry: &mut RuntimeOwnershipRegistry, recordOwner: &OwnershipSnapshot, recordLane: BrowserLane,
    ) -> Result<BrowserConnection, OwnershipRegistryError> {
        dictRegistry.frecordOpenBrowserConnection(recordOwner,
            &BrowserSessionIdentity::fidentityCreateSession("browser-A".into()),
            &LeaseIdentity::fidentityCreateLease("lease-A".into()), recordLane)
    }

    #[test]
    fn fnRefreshGraceOnlyForTheOwningClaimOrASuccessfulStart() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "opaque-id", "lease-A", "7", "browser-A");
        let identityLease = LeaseIdentity::fidentityCreateLease("lease-A".into());
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession("browser-A".into());
        let identityPeer = BrowserSessionIdentity::fidentityCreateSession("browser-B".into());
        assert_eq!(dictRegistry.fbRefreshSameLeaseClaim(&recordOwner, &identityBrowser, &identityLease), Ok(true));
        dictRegistry.fnRefreshAfterSuccessfulStart(&recordOwner).unwrap();
        assert!(dictRegistry.flistCaptureReconnectTimeouts(0.0).is_empty());
        let recordSocket = frecordOpenFixture(&mut dictRegistry, &recordOwner, BrowserLane::Pipeline).unwrap();
        assert!(dictRegistry.fnRecordBrowserDisconnect(recordSocket).is_ok());
        for bStart in [false, true] {
            let recordOld = Instant::now() - std::time::Duration::from_secs(60);
            dictRegistry.frecordReadCurrentOwnerMut(&recordOwner).unwrap().recordActivity.optionalrecordLastChange = Some(recordOld);
            assert_eq!(dictRegistry.fbRefreshSameLeaseClaim(&recordOwner, &identityPeer, &identityLease), Ok(false));
            assert_eq!(dictRegistry.fbRefreshSameLeaseClaim(&recordOwner, &identityBrowser,
                &LeaseIdentity::fidentityCreateLease("wrong".into())), Ok(false));
            assert_eq!(dictRegistry.flistCaptureReconnectTimeouts(15.0).len(), 1);
            let recordBefore = Instant::now();
            if bStart {
                dictRegistry.fnRefreshAfterSuccessfulStart(&recordOwner).unwrap();
            } else {
                assert_eq!(dictRegistry.fbRefreshSameLeaseClaim(&recordOwner, &identityBrowser, &identityLease), Ok(true));
            }
            let recordCurrent = dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap();
            assert!((recordBefore..=Instant::now()).contains(&recordCurrent.optionalrecordLastChange.unwrap()));
            assert!(dictRegistry.flistCaptureReconnectTimeouts(15.0).is_empty());
        }
        dictRegistry.fnRecordPoison(&recordOwner, PythonString::fsCreateFromUnicode("held")).unwrap();
        let recordBefore = dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap();
        assert_eq!(dictRegistry.fbRefreshSameLeaseClaim(&recordOwner, &identityBrowser, &identityLease),
            Err(OwnershipRegistryError::Poisoned));
        assert_eq!(dictRegistry.frecordReadBrowserActivity(&recordOwner), Ok(recordBefore));
    }

    #[test]
    fn fnProtectUnboundAndReplacedOwnersDuringClockRefresh() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOld = frecordAdoptFixture(&mut dictRegistry, "first", "opaque-a", "lease-A", "7", "");
        let identityLease = LeaseIdentity::fidentityCreateLease("lease-A".into());
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession("browser-B".into());
        assert_eq!(dictRegistry.fbRefreshSameLeaseClaim(&recordOld, &identityBrowser, &identityLease), Ok(true));
        assert!(dictRegistry.foptionaltCaptureBrowserOwner(&identityBrowser).is_none());
        let recordCurrent = dictRegistry.frecordReplaceAdoptedOwnership(
            &recordOld, fidentityCreateFixture("lease-A", "7", "")).unwrap();
        assert_eq!(dictRegistry.fnRefreshAfterSuccessfulStart(&recordOld), Err(OwnershipRegistryError::StaleOwnership));
        assert_eq!(dictRegistry.fbRefreshSameLeaseClaim(&recordOld, &identityBrowser, &identityLease),
            Err(OwnershipRegistryError::StaleOwnership));
        let recordOther = frecordAdoptFixture(&mut dictRegistry, "second", "opaque-b", "lease-B", "8", "browser-B");
        assert_eq!(dictRegistry.fbRefreshSameLeaseClaim(&recordCurrent, &identityBrowser, &identityLease),
            Err(OwnershipRegistryError::SessionAlreadyBound { sHeldName: recordOther.sName }));
        assert_eq!(dictRegistry.frecordReadBrowserActivity(&recordCurrent), Ok(BrowserActivity::default()));
    }

    #[test]
    fn fnKeepOnePipelineAndMultipleTerminalsForTheCurrentOwner() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "opaque-id", "lease-A", "7", "browser-A");
        let recordFirst = frecordOpenFixture(&mut dictRegistry, &recordOwner, BrowserLane::Terminal).unwrap();
        let recordPipeline = frecordOpenFixture(&mut dictRegistry, &recordOwner, BrowserLane::Pipeline).unwrap();
        let recordSecond = frecordOpenFixture(&mut dictRegistry, &recordOwner, BrowserLane::Terminal).unwrap();
        let recordBefore = dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap();
        assert_eq!(recordBefore.iLiveConnectionCount, 3);
        assert!(recordBefore.bPipelineConnected);
        assert!(matches!(frecordOpenFixture(&mut dictRegistry, &recordOwner, BrowserLane::Pipeline),
            Err(OwnershipRegistryError::DuplicatePipeline)));
        assert_eq!(dictRegistry.frecordReadBrowserActivity(&recordOwner), Ok(recordBefore));
        assert!(dictRegistry.fnRecordBrowserDisconnect(recordSecond).is_ok());
        assert!(dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap().bPipelineConnected);
        assert!(dictRegistry.fnRecordBrowserDisconnect(recordPipeline).is_ok());
        let recordRemaining = dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap();
        assert!(!recordRemaining.bPipelineConnected);
        assert_eq!(recordRemaining.iLiveConnectionCount, 1);
        let recordClosing = Instant::now();
        dictRegistry.frecordReadCurrentOwnerMut(&recordOwner).unwrap().recordActivity.optionalrecordLastChange =
            Some(recordClosing - std::time::Duration::from_millis(1));
        assert!(dictRegistry.fnRecordBrowserDisconnect(recordFirst).is_ok());
        let recordIdle = dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap();
        assert_eq!(recordIdle.iLiveConnectionCount, 0);
        assert!((recordClosing..=Instant::now()).contains(&recordIdle.optionalrecordLastChange.unwrap()));
    }

    #[test]
    fn fnKeepTerminalFrameChecksBoundToTheOriginalSessionAcrossRotation() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOld = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "opaque-id", "lease-A", "7", "browser-A");
        let recordTerminal = frecordOpenFixture(&mut dictRegistry, &recordOld, BrowserLane::Terminal).unwrap();
        let recordPipeline = frecordOpenFixture(&mut dictRegistry, &recordOld, BrowserLane::Pipeline).unwrap();
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession("browser-A".into());
        let recordNew = dictRegistry.frecordReplaceAdoptedOwnership(
            &recordOld, fidentityCreateFixture("lease-B", "8", "browser-B")).unwrap();
        assert!(dictRegistry.fbAllowBrowserFrame(&recordTerminal, &identityBrowser));
        assert!(!dictRegistry.fbAllowBrowserFrame(&recordTerminal,
            &BrowserSessionIdentity::fidentityCreateSession("browser-B".into())));
        assert!(!dictRegistry.fbAllowBrowserFrame(&recordPipeline, &identityBrowser));
        for recordDetached in [recordPipeline, recordTerminal] {
            assert!(matches!(dictRegistry.fnRecordBrowserDisconnect(recordDetached),
                Err((OwnershipRegistryError::StaleOwnership, _))));
        }
        assert_eq!(dictRegistry.frecordReadBrowserActivity(&recordNew), Ok(BrowserActivity::default()));
    }

    #[test]
    fn fnIgnoreLateDisconnectEvenWhenTheSuccessorReusesEveryIdentityValue() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOld = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "opaque-id", "lease-A", "7", "browser-A");
        let recordDetached = frecordOpenFixture(&mut dictRegistry, &recordOld, BrowserLane::Pipeline).unwrap();
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession("browser-A".into());
        assert!(dictRegistry.fbAllowBrowserFrame(&recordDetached, &identityBrowser));
        let recordNew = dictRegistry.frecordReplaceAdoptedOwnership(
            &recordOld, fidentityCreateFixture("lease-A", "7", "browser-A")).unwrap();
        assert!(!dictRegistry.fbAllowBrowserFrame(&recordDetached, &identityBrowser));
        assert_eq!(dictRegistry.frecordReadBrowserActivity(&recordNew), Ok(BrowserActivity::default()));
        let recordCurrent = frecordOpenFixture(&mut dictRegistry, &recordNew, BrowserLane::Pipeline).unwrap();
        let recordBefore = dictRegistry.frecordReadBrowserActivity(&recordNew).unwrap();
        assert!(matches!(dictRegistry.fnRecordBrowserDisconnect(recordDetached),
            Err((OwnershipRegistryError::StaleOwnership, _))));
        assert_eq!(dictRegistry.frecordReadBrowserActivity(&recordNew), Ok(recordBefore));
        assert!(dictRegistry.fnRecordBrowserDisconnect(recordCurrent).is_ok());
    }

    #[test]
    fn fnRefuseForeignPairsBeforePoisonAndKeepTerminalAccountingIndependent() {
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        let recordOwner = frecordAdoptFixture(&mut dictRegistry, "alpha-name", "opaque-id", "lease-A", "7", "browser-A");
        let recordPipeline = frecordOpenFixture(&mut dictRegistry, &recordOwner, BrowserLane::Pipeline).unwrap();
        let recordBefore = dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap();
        dictRegistry.fnRecordPoison(&recordOwner, PythonString::fsCreateFromUnicode("")).unwrap();
        for (sBrowser, sLease) in [("browser-B", "lease-A"), ("browser-A", "lease-B"), ("", "lease-A")] {
            for recordLane in [BrowserLane::Pipeline, BrowserLane::Terminal] {
                assert!(matches!(dictRegistry.frecordOpenBrowserConnection(
                    &recordOwner, &BrowserSessionIdentity::fidentityCreateSession(sBrowser.into()),
                    &LeaseIdentity::fidentityCreateLease(sLease.into()), recordLane),
                    Err(OwnershipRegistryError::ForeignLease)));
            }
        }
        assert!(matches!(frecordOpenFixture(&mut dictRegistry, &recordOwner, BrowserLane::Pipeline),
            Err(OwnershipRegistryError::Poisoned)));
        assert_eq!(dictRegistry.frecordReadBrowserActivity(&recordOwner), Ok(recordBefore));
        assert!(dictRegistry.fnRecordBrowserDisconnect(recordPipeline).is_ok());
        assert!(matches!(frecordOpenFixture(&mut dictRegistry, &recordOwner, BrowserLane::Pipeline),
            Err(OwnershipRegistryError::Poisoned)));
        let recordTerminal = frecordOpenFixture(&mut dictRegistry, &recordOwner, BrowserLane::Terminal).unwrap();
        assert!(dictRegistry.fnRecordBrowserDisconnect(recordTerminal).is_ok());
        assert_eq!(dictRegistry.fbReadPoisonPresence(&recordOwner), Ok(true));
    }
}
