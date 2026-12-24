//! Per-hub shutdown admission for fresh browser claims and same-lease refresh.
#![forbid(unsafe_code)]

use std::sync::MutexGuard;
use std::time::{Duration, Instant};
use super::{fsMintOpaqueHexIdentifier, BrowserBootstrapEngine, BrowserBootstrapStore, BrowserConnectionError};

pub(super) struct QuitAdmissionGate {
    sGateId: String,
    optionalrecordExpiry: Option<Instant>,
}

impl QuitAdmissionGate {
    fn fbIsClosedAt(&self, recordNow: Instant) -> bool {
        self.optionalrecordExpiry.is_none_or(|recordExpiry| recordNow < recordExpiry)
    }
}

#[derive(Debug, PartialEq, Eq)]
pub(crate) enum QuitAdmissionGateError { StoreUnavailable, AlreadyClosed, ExpiryOverflow, Entropy }

fn foptionalrecordResolveQuitExpiry(
    recordNow: Instant, optionalrecordLease: Option<Duration>,
) -> Result<Option<Instant>, QuitAdmissionGateError> {
    optionalrecordLease.map(|recordLease| recordNow.checked_add(recordLease)
        .ok_or(QuitAdmissionGateError::ExpiryOverflow)).transpose()
}

impl BrowserBootstrapStore {
    fn fbQuitAdmissionGateClosedAt(&self, recordNow: Instant) -> bool {
        self.optionalrecordQuitAdmissionGate.as_ref().is_some_and(|recordGate| recordGate.fbIsClosedAt(recordNow))
    }
}

impl BrowserBootstrapEngine {
    fn flockBorrowQuitAdmissionStore(&self) -> Result<MutexGuard<'_, BrowserBootstrapStore>, QuitAdmissionGateError> {
        self.lockStore.lock().map_err(|_| QuitAdmissionGateError::StoreUnavailable)
    }

    /// A local Quit is nonexpiring. A parent may close its child's admissions with a lease.
    pub(crate) fn fsCloseAdmissions(&self, optionalrecordLease: Option<Duration>) -> Result<String, QuitAdmissionGateError> {
        let mut lockStore = self.flockBorrowQuitAdmissionStore()?;
        if lockStore.fbQuitAdmissionGateClosedAt(Instant::now()) {
            return Err(QuitAdmissionGateError::AlreadyClosed);
        }
        let sGateId = fsMintOpaqueHexIdentifier().map_err(|_| QuitAdmissionGateError::Entropy)?;
        let optionalrecordExpiry = foptionalrecordResolveQuitExpiry(Instant::now(), optionalrecordLease)?;
        lockStore.optionalrecordQuitAdmissionGate = Some(QuitAdmissionGate { sGateId: sGateId.clone(), optionalrecordExpiry });
        Ok(sGateId)
    }

    pub(crate) fn fbRenewAdmissions(
        &self, sGateId: &str, optionalrecordLease: Option<Duration>,
    ) -> Result<bool, QuitAdmissionGateError> {
        let mut lockStore = self.flockBorrowQuitAdmissionStore()?;
        let recordNow = Instant::now();
        let Some(recordGate) = lockStore.optionalrecordQuitAdmissionGate.as_mut() else { return Ok(false); };
        if recordGate.sGateId != sGateId || !recordGate.fbIsClosedAt(recordNow) { return Ok(false); }
        recordGate.optionalrecordExpiry = foptionalrecordResolveQuitExpiry(recordNow, optionalrecordLease)?;
        Ok(true)
    }

    pub(crate) fn fnReopenAdmissions(&self, sGateId: &str) -> Result<(), QuitAdmissionGateError> {
        let mut lockStore = self.flockBorrowQuitAdmissionStore()?;
        if lockStore.optionalrecordQuitAdmissionGate.as_ref().is_some_and(|recordGate| recordGate.sGateId == sGateId) {
            lockStore.optionalrecordQuitAdmissionGate = None;
        }
        Ok(())
    }

    pub(crate) fn fbQuitAdmissionGateClosed(&self) -> Result<bool, QuitAdmissionGateError> {
        Ok(self.flockBorrowQuitAdmissionStore()?.fbQuitAdmissionGateClosedAt(Instant::now()))
    }

    pub(crate) fn fbOwnsClosedAdmissions(&self, sGateId: &str) -> Result<bool, QuitAdmissionGateError> {
        Ok(self.flockBorrowQuitAdmissionStore()?.optionalrecordQuitAdmissionGate.as_ref().is_some_and(|recordGate|
            recordGate.sGateId == sGateId && recordGate.optionalrecordExpiry.is_none()))
    }

    /// App teardown is sticky and independent of the temporary Quit gate and the credential store.
    pub(crate) fn fnCloseAppMutationAdmissions(&self) -> Result<(), QuitAdmissionGateError> {
        self.flockBorrowQuitAdmissionStore()?.bMutationAdmissionsClosed = true;
        Ok(())
    }

    /// Hold this guard through the registry commit, with no disk work or await under it.
    pub(super) fn flockRequireOpenClaimStore(&self) -> Result<MutexGuard<'_, BrowserBootstrapStore>, BrowserConnectionError> {
        let lockStore = self.lockStore.lock().map_err(|_| BrowserConnectionError::CredentialStoreUnavailable)?;
        if lockStore.bMutationAdmissionsClosed { return Err(BrowserConnectionError::ShuttingDown); }
        if lockStore.fbQuitAdmissionGateClosedAt(Instant::now()) { return Err(BrowserConnectionError::QuitAdmissionsClosed); }
        Ok(lockStore)
    }

    pub(crate) fn fnRequireOpenBrowserClaimAdmissions(&self) -> Result<(), BrowserConnectionError> {
        self.flockRequireOpenClaimStore().map(|_| ())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use super::super::BootstrapIssuedSession;
    use crate::canonicalJournalOwner::{CanonicalJournalOwner, JournalOwnerError};
    use crate::dockerContainerRead::{fbIsLowercaseHexIdentifier, ClaimProjectMode, ClaimTargetObservation};
    use crate::journalJsonNumber::JournalIntegerDigitPolicy;
    use crate::journalResourceLease::{fixtures::JournalMutationFixture, JournalResourceStage};
    use crate::journalSession::JournalSession;
    use crate::journalSnapshotClassification::JournalJsonDiagnosticProfile;
    use std::sync::{mpsc, Barrier, TryLockError};
    use vaibify_domain::operationJournal::JournalInteger;
    use vaibify_domain::ownershipIdentity::{OwnershipIdentity, S_NO_PRIOR_OWNER};
    use vaibify_domain::resourceIdentity::{BrowserSessionIdentity, LeaseGeneration, LeaseIdentity, ResourceId, ResourceName};
    use vaibify_runtime::ownershipRegistry::{BrowserLane, OwnershipRegistryError, RuntimeOwnershipRegistry};

    fn frecordRedeemQuitClaimFixture(recordEngine: &BrowserBootstrapEngine) -> BootstrapIssuedSession {
        let recordCapability = recordEngine.foptionalsMintBootstrapCapability(false).unwrap().unwrap();
        recordEngine.foptionalrecordRedeemCapability(recordCapability.fsBorrowCapability()).unwrap().unwrap()
    }

    fn fidentityCreateQuitClaimFixture(recordIssued: &BootstrapIssuedSession, identityLease: &LeaseIdentity) -> OwnershipIdentity {
        OwnershipIdentity::fidentityRecordOwnership(
            LeaseIdentity::fidentityCreateLease(S_NO_PRIOR_OWNER.into()), identityLease.clone(),
            LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal("7").unwrap()),
            BrowserSessionIdentity::fidentityCreateSession(recordIssued.fsBorrowSessionId().into()),
        )
    }

    #[test]
    fn fnKeepNewQuitGatesClosedAgainstStaleRenewalAndReopen() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let sExpiredGate = recordEngine.fsCloseAdmissions(Some(Duration::ZERO)).unwrap();
        assert!(!recordEngine.fbQuitAdmissionGateClosed().unwrap());
        assert!(!recordEngine.fbRenewAdmissions(&sExpiredGate, None).unwrap());
        assert!(!recordEngine.fbOwnsClosedAdmissions(&sExpiredGate).unwrap());

        let sOwnGate = recordEngine.fsCloseAdmissions(None).unwrap();
        assert!(fbIsLowercaseHexIdentifier(&sOwnGate, 32) && sOwnGate != sExpiredGate);
        assert!(matches!(recordEngine.fsCloseAdmissions(Some(Duration::ZERO)), Err(QuitAdmissionGateError::AlreadyClosed)));
        for sWrongGate in ["", sExpiredGate.as_str()] {
            assert!(!recordEngine.fbRenewAdmissions(sWrongGate, Some(Duration::ZERO)).unwrap());
            recordEngine.fnReopenAdmissions(sWrongGate).unwrap();
            assert!(!recordEngine.fbOwnsClosedAdmissions(sWrongGate).unwrap());
            assert!(recordEngine.fbOwnsClosedAdmissions(&sOwnGate).unwrap());
        }
        recordEngine.fnReopenAdmissions(&sOwnGate).unwrap();
        assert!(!recordEngine.fbOwnsClosedAdmissions(&sOwnGate).unwrap());
        assert!(!recordEngine.fbQuitAdmissionGateClosed().unwrap());
    }

    #[test]
    fn fnRenewOnlyLiveQuitLeasesWithMonotonicExpiry() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let recordShort = Duration::from_secs(120);
        let recordLong = Duration::from_secs(240);
        let recordBeforeClose = Instant::now();
        let sGateId = recordEngine.fsCloseAdmissions(Some(recordShort)).unwrap();
        let recordAfterClose = Instant::now();
        let recordExpiry = recordEngine.lockStore.lock().unwrap().optionalrecordQuitAdmissionGate.as_ref()
            .unwrap().optionalrecordExpiry.unwrap();
        assert!(recordExpiry >= recordBeforeClose + recordShort && recordExpiry <= recordAfterClose + recordShort);
        assert!(recordEngine.fbQuitAdmissionGateClosed().unwrap());
        assert!(!recordEngine.fbOwnsClosedAdmissions(&sGateId).unwrap());
        assert!(matches!(recordEngine.fbRenewAdmissions(&sGateId, Some(Duration::MAX)), Err(QuitAdmissionGateError::ExpiryOverflow)));
        assert_eq!(recordEngine.lockStore.lock().unwrap().optionalrecordQuitAdmissionGate.as_ref()
            .unwrap().optionalrecordExpiry, Some(recordExpiry));

        let recordBeforeRenew = Instant::now();
        assert!(recordEngine.fbRenewAdmissions(&sGateId, Some(recordLong)).unwrap());
        let recordAfterRenew = Instant::now();
        let lockStore = recordEngine.lockStore.lock().unwrap();
        let recordGate = lockStore.optionalrecordQuitAdmissionGate.as_ref().unwrap();
        let recordExpiry = recordGate.optionalrecordExpiry.unwrap();
        assert!(recordExpiry >= recordBeforeRenew + recordLong && recordExpiry <= recordAfterRenew + recordLong);
        assert!(recordGate.fbIsClosedAt(recordExpiry - Duration::from_nanos(1)));
        assert!(!recordGate.fbIsClosedAt(recordExpiry));
        drop(lockStore);
        assert!(recordEngine.fbRenewAdmissions(&sGateId, None).unwrap());
        assert!(recordEngine.fbOwnsClosedAdmissions(&sGateId).unwrap());
        recordEngine.fnReopenAdmissions(&sGateId).unwrap();
        assert!(matches!(recordEngine.fsCloseAdmissions(Some(Duration::MAX)), Err(QuitAdmissionGateError::ExpiryOverflow)));
        assert!(!recordEngine.fbQuitAdmissionGateClosed().unwrap());
    }

    #[test]
    fn fnKeepQuitClosureExcludedUntilTheClaimGuardIsReleased() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let lockClaim = recordEngine.flockRequireOpenClaimStore().ok().unwrap();
        let (recordStarted, recordWaitStarted) = mpsc::channel();
        let (recordFinished, recordWaitFinished) = mpsc::channel();
        std::thread::scope(|recordScope| {
            let taskClose = recordScope.spawn(|| {
                recordStarted.send(()).unwrap();
                let resultClose = recordEngine.fsCloseAdmissions(None);
                recordFinished.send(()).unwrap();
                resultClose
            });
            recordWaitStarted.recv_timeout(Duration::from_secs(3)).unwrap();
            assert!(matches!(recordEngine.lockStore.try_lock(), Err(TryLockError::WouldBlock)));
            assert!(matches!(recordWaitFinished.try_recv(), Err(mpsc::TryRecvError::Empty)));
            drop(lockClaim);
            let sGateId = taskClose.join().unwrap().unwrap();
            assert!(recordEngine.fbOwnsClosedAdmissions(&sGateId).unwrap());
        });
    }

    #[test]
    fn fnAllowOnlyOneOfTwoConcurrentQuitsToCloseAdmissions() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let recordBarrier = Barrier::new(2);
        std::thread::scope(|recordScope| {
            let taskFirst = recordScope.spawn(|| {
                recordBarrier.wait();
                recordEngine.fsCloseAdmissions(None)
            });
            recordBarrier.wait();
            let resultSecond = recordEngine.fsCloseAdmissions(None);
            let resultFirst = taskFirst.join().unwrap();
            let sGateId = match (resultFirst, resultSecond) {
                (Ok(sGateId), Err(QuitAdmissionGateError::AlreadyClosed))
                | (Err(QuitAdmissionGateError::AlreadyClosed), Ok(sGateId)) => sGateId,
                _ => panic!("exactly one competing Quit must close admissions"),
            };
            assert!(recordEngine.fbOwnsClosedAdmissions(&sGateId).unwrap());
        });
    }

    #[tokio::test]
    async fn fnRefuseFreshBrowserAdoptionAfterClosureAndKeepCanonicalCustody() {
        for bSticky in [false, true] {
            let recordEngine = BrowserBootstrapEngine::frecordCreate();
            let recordIssued = frecordRedeemQuitClaimFixture(&recordEngine);
            let recordFixture = JournalMutationFixture::frecordCreate();
            let recordSession = JournalSession::frecordCreate(recordFixture.frecordAcquire().unwrap(),
                JournalIntegerDigitPolicy::frecordCreate(4300).unwrap(), JournalJsonDiagnosticProfile::Cpython313Plus);
            let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
            let (sName, identityResource) = recordSession.ftBorrowResourceIdentity();
            let (sName, identityResource) = (sName.clone(), identityResource.clone());
            let recordTarget = ClaimTargetObservation::frecordObserve(sName.clone(), ClaimProjectMode::Host).await.unwrap();
            let identityLease = LeaseIdentity::fidentityCreateLease("fixture-claim-lease".into());
            let identityOwnership = fidentityCreateQuitClaimFixture(&recordIssued, &identityLease);
            let sGateId = recordEngine.fsCloseAdmissions(None).unwrap();
            let errorExpected = if bSticky {
                recordEngine.fnCloseAppMutationAdmissions().unwrap();
                recordEngine.fnReopenAdmissions(&sGateId).unwrap();
                BrowserConnectionError::ShuttingDown
            } else { BrowserConnectionError::QuitAdmissionsClosed };

            let errorClaim = CanonicalJournalOwner::frecordAdoptAuthenticatedBrowserClaim(
                recordSession, &mut dictRegistry, identityOwnership, &recordTarget, &recordEngine, recordIssued.fsBorrowCredential(),
            ).unwrap_err();
            assert!(matches!(errorClaim.ferrorBorrowCause(), JournalOwnerError::BrowserClaim(errorBrowser) if *errorBrowser == errorExpected));
            assert!(!errorClaim.fbDidInsertRegistryRecord());
            assert!(matches!(dictRegistry.frecordCaptureOwnership(&sName, &identityResource), Err(OwnershipRegistryError::MissingOwner)));
            let errorLock = recordFixture.frecordAcquire().err().unwrap();
            assert!(errorLock.listIoIssues.iter().any(|errorIssue| errorIssue.recordStage == JournalResourceStage::AcquireLock));
            assert!(recordEngine.fbValidateCredential(recordIssued.fsBorrowCredential()).unwrap());
            recordFixture.fnDisposeUncertainLease(errorClaim.frecordRecoverSession().frecordIntoLease());
            recordFixture.fnRemove();
        }
    }

    #[test]
    fn fnRefuseOwnerRefreshDuringQuitButAllowItAfterTheGateExpires() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let recordIssued = frecordRedeemQuitClaimFixture(&recordEngine);
        let sCredential = recordIssued.fsBorrowCredential();
        let sName = ResourceName::fsCreate("fixture-claim".into());
        let identityResource = ResourceId::fidentityCreateId("fixture-resource".into());
        let identityBrowser = BrowserSessionIdentity::fidentityCreateSession(recordIssued.fsBorrowSessionId().into());
        let identityLease = LeaseIdentity::fidentityCreateLease("fixture-claim-lease".into());
        let mut dictRegistry = RuntimeOwnershipRegistry::fdictCreateEmpty();
        dictRegistry.fnRecordAdoptedOwner(sName.clone(), identityResource.clone(),
            fidentityCreateQuitClaimFixture(&recordIssued, &identityLease), None).unwrap();
        let recordOwner = dictRegistry.frecordCaptureOwnership(&sName, &identityResource).unwrap();
        let recordSocket = dictRegistry.frecordOpenBrowserConnection(&recordOwner, &identityBrowser, &identityLease, BrowserLane::Pipeline).unwrap();
        assert!(dictRegistry.fnRecordBrowserDisconnect(recordSocket).is_ok());
        let recordBefore = dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap();

        let sGateId = recordEngine.fsCloseAdmissions(Some(Duration::from_secs(60))).unwrap();
        assert_eq!(recordEngine.fbRefreshBrowserSameLeaseClaim(&mut dictRegistry, &recordOwner, sCredential, &identityLease),
            Err(BrowserConnectionError::QuitAdmissionsClosed));
        assert_eq!(dictRegistry.frecordReadBrowserActivity(&recordOwner), Ok(recordBefore));
        assert!(recordEngine.fbRenewAdmissions(&sGateId, Some(Duration::ZERO)).unwrap());
        assert_eq!(recordEngine.fbRefreshBrowserSameLeaseClaim(&mut dictRegistry, &recordOwner, sCredential, &identityLease), Ok(true));
        let recordRefreshed = dictRegistry.frecordReadBrowserActivity(&recordOwner).unwrap();

        let sOwnGate = recordEngine.fsCloseAdmissions(None).unwrap();
        recordEngine.fnCloseAppMutationAdmissions().unwrap();
        assert_eq!(recordEngine.fbRefreshBrowserSameLeaseClaim(&mut dictRegistry, &recordOwner, sCredential, &identityLease),
            Err(BrowserConnectionError::ShuttingDown));
        recordEngine.fnReopenAdmissions(&sOwnGate).unwrap();
        assert!(!recordEngine.fbQuitAdmissionGateClosed().unwrap());
        assert_eq!(recordEngine.fbRefreshBrowserSameLeaseClaim(&mut dictRegistry, &recordOwner, sCredential, &identityLease),
            Err(BrowserConnectionError::ShuttingDown));
        assert_eq!(dictRegistry.frecordReadBrowserActivity(&recordOwner), Ok(recordRefreshed));
        assert_eq!(dictRegistry.fbBrowserSessionOwnsLease(&recordOwner, &identityBrowser, &identityLease), Ok(true));
        assert!(recordEngine.fbValidateCredential(sCredential).unwrap());
        assert!(BrowserBootstrapEngine::frecordCreate().flockRequireOpenClaimStore().is_ok());
    }
}
