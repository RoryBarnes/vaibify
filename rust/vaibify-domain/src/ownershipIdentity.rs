//! Ownership identity capture and pure lease arbitration for native callers.
//! Callers bind resource names to current records and retain physical lifetime
//! exclusion, terminal settlement and authoritative poison checks around use.
#![forbid(unsafe_code)]

use alloc::string::String;
use crate::resourceIdentity::{BrowserSessionIdentity, LeaseGeneration, LeaseIdentity};

pub const S_NO_PRIOR_OWNER: &str = "<no prior owner>";

#[derive(Clone)]
pub struct OwnershipIdentity {
    identityPriorOwnerLease: LeaseIdentity,
    identityLease: LeaseIdentity,
    iOwnerGeneration: LeaseGeneration,
    identityBrowserSession: BrowserSessionIdentity,
}

impl OwnershipIdentity {
    pub fn fidentityRecordOwnership(
        identityPriorOwnerLease: LeaseIdentity,
        identityLease: LeaseIdentity,
        iOwnerGeneration: LeaseGeneration,
        identityBrowserSession: BrowserSessionIdentity,
    ) -> Self {
        Self { identityPriorOwnerLease, identityLease, iOwnerGeneration, identityBrowserSession }
    }

    pub fn fbDidEstablishOwnership(&self) -> bool {
        self.identityPriorOwnerLease == LeaseIdentity::fidentityCreateLease(
            String::from(S_NO_PRIOR_OWNER),
        )
    }

    pub fn fidentityBorrowBrowserSession(&self) -> &BrowserSessionIdentity {
        &self.identityBrowserSession
    }

    pub fn fiBorrowOwnerGeneration(&self) -> &LeaseGeneration { &self.iOwnerGeneration }

    pub fn fbOwnershipIdentityStillHolds(&self, optionalidentityCurrent: Option<&Self>) -> bool {
        match optionalidentityCurrent {
            Some(identityCurrent) => self.identityLease == identityCurrent.identityLease
                && self.iOwnerGeneration == identityCurrent.iOwnerGeneration
                && self.identityBrowserSession == identityCurrent.identityBrowserSession,
            None => false,
        }
    }

    pub fn fbBrowserSessionOwnsLease(
        &self, identityBrowserSession: &BrowserSessionIdentity, identityLease: &LeaseIdentity,
    ) -> bool {
        !identityBrowserSession.fbIsEmpty() && !identityLease.fbIsEmpty()
            && self.identityBrowserSession == *identityBrowserSession
            && self.identityLease == *identityLease
    }

    /// Reclaim and release also accept the lease of an unbound owner.
    /// Socket admission always requires a bound session.
    pub fn fbMatchesPresentedLease(
        &self, identityBrowserSession: &BrowserSessionIdentity, identityLease: &LeaseIdentity,
    ) -> bool {
        self.fbBrowserSessionOwnsLease(identityBrowserSession, identityLease)
            || (self.identityBrowserSession.fbIsEmpty() && !identityLease.fbIsEmpty()
                && self.identityLease == *identityLease)
    }

    pub fn fbReleaseWouldBePermitted(
        &self, bPoisoned: bool, identityBrowserSession: &BrowserSessionIdentity,
        identityLease: &LeaseIdentity,
    ) -> bool {
        !bPoisoned && self.fbMatchesPresentedLease(identityBrowserSession, identityLease)
    }
}

#[cfg(test)]
mod tests {
    use super::{OwnershipIdentity, S_NO_PRIOR_OWNER};
    use alloc::string::String;
    use crate::operationJournal::JournalInteger;
    use crate::resourceIdentity::{BrowserSessionIdentity, LeaseGeneration, LeaseIdentity};

    fn fidentityCreateFixture(
        sPrior: &str, sLease: &str, sGeneration: &str, sBrowserSession: &str,
    ) -> OwnershipIdentity {
        OwnershipIdentity::fidentityRecordOwnership(
            LeaseIdentity::fidentityCreateLease(String::from(sPrior)),
            LeaseIdentity::fidentityCreateLease(String::from(sLease)),
            LeaseGeneration::fiCreateGeneration(JournalInteger::fiCreateFromDecimal(sGeneration)
                .expect("fixture generation has decimal digits")),
            BrowserSessionIdentity::fidentityCreateSession(String::from(sBrowserSession)),
        )
    }

    #[test]
    fn fnDistinguishAnEstablishedOwnershipFromAnEmptyPriorLease() {
        let identityEstablished = fidentityCreateFixture(S_NO_PRIOR_OWNER, "lease-one", "1", "session-one");
        let identityRecorded = fidentityCreateFixture("", "lease-one", "1", "session-one");
        assert!(identityEstablished.fbDidEstablishOwnership());
        assert!(!identityRecorded.fbDidEstablishOwnership());
        assert!(identityEstablished.fbOwnershipIdentityStillHolds(Some(&identityRecorded)));
        assert!(identityRecorded.fbOwnershipIdentityStillHolds(Some(&identityEstablished)));
    }

    #[test]
    fn fnRejectAnAbsentOrIndividuallyReplacedOwnershipIdentity() {
        let identityRecorded = fidentityCreateFixture(S_NO_PRIOR_OWNER, "lease-one", "1", "session-one");
        assert!(identityRecorded.fbOwnershipIdentityStillHolds(Some(&identityRecorded)));
        assert!(!identityRecorded.fbOwnershipIdentityStillHolds(None));
        for (sLease, sGeneration, sBrowserSession) in [
            ("lease-two", "1", "session-one"), ("lease-one", "2", "session-one"),
            ("lease-one", "1", "session-two"),
        ] {
            let identityReplacement = fidentityCreateFixture("old-lease", sLease, sGeneration, sBrowserSession);
            assert!(!identityRecorded.fbOwnershipIdentityStillHolds(Some(&identityReplacement)));
        }
    }

    #[test]
    fn fnRetainEveryDigitOfTheRecordedGeneration() {
        let identityRecorded = fidentityCreateFixture("prior", "lease", "1208925819614629174706176", "session");
        let identitySame = fidentityCreateFixture("other-prior", "lease", "01208925819614629174706176", "session");
        let identitySuccessor = fidentityCreateFixture("prior", "lease", "1208925819614629174706177", "session");
        assert!(identityRecorded.fbOwnershipIdentityStillHolds(Some(&identitySame)));
        assert!(!identityRecorded.fbOwnershipIdentityStillHolds(Some(&identitySuccessor)));
    }

    #[test]
    fn fnRequireTheNonemptySessionBoundLeaseForBrowserAccess() {
        let identityOwner = fidentityCreateFixture("prior", "lease-one", "1", "session-one");
        for (sSession, sLease, bExpected) in [
            ("session-one", "lease-one", true), ("", "lease-one", false),
            ("session-one", "", false), ("session-two", "lease-one", false),
            ("session-one", "lease-two", false),
        ] {
            assert!(identityOwner.fbBrowserSessionOwnsLease(
                &BrowserSessionIdentity::fidentityCreateSession(String::from(sSession)),
                &LeaseIdentity::fidentityCreateLease(String::from(sLease)),
            ) == bExpected);
        }
    }

    #[test]
    fn fnRetainTheUnboundReleaseAllowanceAndThePoisonRefusal() {
        let identityUnbound = fidentityCreateFixture("prior", "lease-one", "1", "");
        let identityBound = fidentityCreateFixture("prior", "lease-one", "1", "session-one");
        let identitySession = BrowserSessionIdentity::fidentityCreateSession(String::from("session-two"));
        let identityLease = LeaseIdentity::fidentityCreateLease(String::from("lease-one"));
        assert!(identityUnbound.fbReleaseWouldBePermitted(false, &identitySession, &identityLease));
        assert!(!identityUnbound.fbBrowserSessionOwnsLease(&identitySession, &identityLease));
        assert!(!identityBound.fbReleaseWouldBePermitted(false, &identitySession, &identityLease));
        assert!(!identityUnbound.fbReleaseWouldBePermitted(true, &identitySession, &identityLease));
        assert!(!identityUnbound.fbReleaseWouldBePermitted(false, &identitySession,
            &LeaseIdentity::fidentityCreateLease(String::new())));
    }
}
