//! Distinct resource names, opaque resource ids, leases and owner generations.
use alloc::string::String;
use crate::operationJournal::JournalInteger;

#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct ResourceName(String);
impl ResourceName {
    pub fn fsCreate(sName: String) -> Self { Self(sName) }
    pub fn fsBorrowName(&self) -> &str { &self.0 }
}

#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct ResourceId(String);
impl ResourceId {
    pub fn fidentityCreateId(sId: String) -> Self { Self(sId) }
    pub fn fsBorrowId(&self) -> &str { &self.0 }
}

// Lease contents are neither Debug nor journal metadata.
#[derive(Clone, PartialEq, Eq)]
pub struct LeaseIdentity(String);
impl LeaseIdentity {
    pub fn fidentityCreateLease(sLease: String) -> Self { Self(sLease) }
    pub fn fbIsEmpty(&self) -> bool { self.0.is_empty() }
}

#[derive(Clone, PartialEq, Eq)]
pub struct BrowserSessionIdentity(String);
impl BrowserSessionIdentity {
    pub fn fidentityCreateSession(sSession: String) -> Self { Self(sSession) }
    pub fn fsBorrowSessionId(&self) -> &str { &self.0 }
    pub fn fbIsEmpty(&self) -> bool { self.0.is_empty() }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct LeaseGeneration(JournalInteger);
impl LeaseGeneration {
    pub fn fiCreateGeneration(iGeneration: JournalInteger) -> Self { Self(iGeneration) }
    pub fn fiBorrowGeneration(&self) -> &JournalInteger { &self.0 }
}
