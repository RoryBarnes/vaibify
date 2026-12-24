//! Membership of already admitted durable work on one ownership row.

use super::{OwnershipRegistryError, OwnershipRegistryRecord, OwnershipSnapshot, RuntimeOwnershipRegistry};
use std::collections::{BTreeMap, BTreeSet};
use std::sync::Arc;
use vaibify_domain::resourceIdentity::{LeaseGeneration, ResourceId, ResourceName};

struct DurableMemberIdentity;

/// Keep this receipt until the caller has observed physical completion.
#[must_use]
pub struct DurableTaskMember {
    sName: ResourceName,
    identityResource: Arc<ResourceId>,
    sTaskId: String,
    sMemberKey: String,
    recordMemberIdentity: Arc<DurableMemberIdentity>,
}

impl DurableTaskMember {
    pub fn fsBorrowTaskId(&self) -> &str { &self.sTaskId }
}

pub(super) struct DurableTaskGroup {
    sTaskId: String,
    sOperation: String,
    sJoinableKind: String,
    dictMembers: BTreeMap<String, Arc<DurableMemberIdentity>>,
}

impl DurableTaskGroup {
    fn fbCanJoin(&self, sJoinableKind: &str, sMemberKey: &str) -> bool {
        !sJoinableKind.is_empty() && self.sJoinableKind == sJoinableKind && !self.dictMembers.contains_key(sMemberKey)
    }
}

impl OwnershipRegistryRecord {
    fn fbMatchesDurableMember(&self, recordMember: &DurableTaskMember) -> bool {
        Arc::ptr_eq(&self.identityResource, &recordMember.identityResource)
            && self.optionalrecordDurableTask.as_ref().is_some_and(|recordGroup|
                recordGroup.sTaskId == recordMember.sTaskId
                    && recordGroup.dictMembers.get(&recordMember.sMemberKey).is_some_and(|recordMemberIdentity|
                        Arc::ptr_eq(recordMemberIdentity, &recordMember.recordMemberIdentity)))
    }
}

impl RuntimeOwnershipRegistry {
    /// Record a member of caller-admitted work while the caller holds its project gate.
    /// Only a new group takes the proposed task id and operation.
    pub fn frecordBeginDurableTaskMember(
        &mut self, recordSnapshot: &OwnershipSnapshot, sTaskId: String, sOperation: String,
        sJoinableKind: &str, sMemberKey: &str,
    ) -> Result<DurableTaskMember, OwnershipRegistryError> {
        let recordOwner = self.frecordReadOwnerForResource(&recordSnapshot.sName, &recordSnapshot.identityResource)?;
        // Report a conflicting live task before deciding whether the caller can join.
        if let Some(recordGroup) = &recordOwner.optionalrecordDurableTask {
            if !recordGroup.fbCanJoin(sJoinableKind, sMemberKey) {
                return Err(OwnershipRegistryError::DurableTaskBusy {
                    sTaskId: recordGroup.sTaskId.clone(), sOperation: recordGroup.sOperation.clone(),
                });
            }
        }
        let recordOwner = self.frecordReadCurrentOwnerMut(recordSnapshot)?;
        if recordOwner.optionalsPoison.is_some() { return Err(OwnershipRegistryError::Poisoned); }
        if recordOwner.optionalrecordDurableTask.is_none() && sTaskId.is_empty() {
            return Err(OwnershipRegistryError::InvalidDurableTaskId);
        }
        let recordGroup = recordOwner.optionalrecordDurableTask.get_or_insert_with(|| DurableTaskGroup {
            sTaskId, sOperation, sJoinableKind: sJoinableKind.into(), dictMembers: BTreeMap::new(),
        });
        let recordMemberIdentity = Arc::new(DurableMemberIdentity);
        let _ = recordGroup.dictMembers.insert(sMemberKey.into(), Arc::clone(&recordMemberIdentity));
        Ok(DurableTaskMember { sName: recordSnapshot.sName.clone(),
            identityResource: Arc::clone(&recordOwner.identityResource), sTaskId: recordGroup.sTaskId.clone(),
            sMemberKey: sMemberKey.into(), recordMemberIdentity })
    }

    /// Observe the current generation of the exact ongoing member.
    pub fn foptionaliReadDurableMemberGeneration(&self, recordMember: &DurableTaskMember) -> Option<&LeaseGeneration> {
        let recordOwner = self.dictOwners.get(&recordMember.sName)?;
        (recordOwner.optionalsPoison.is_none() && recordOwner.fbMatchesDurableMember(recordMember))
            .then(|| recordOwner.identityOwnership.fiBorrowOwnerGeneration())
    }

    /// Record the caller's physical completion observation under its project gate.
    pub fn fbFinishDurableTaskMember(&mut self, recordMember: &DurableTaskMember) -> bool {
        let Some(recordOwner) = self.dictOwners.get_mut(&recordMember.sName) else { return false; };
        if !recordOwner.fbMatchesDurableMember(recordMember) { return false; }
        let recordGroup = recordOwner.optionalrecordDurableTask.as_mut().expect("matched live durable group");
        let _ = recordGroup.dictMembers.remove(&recordMember.sMemberKey);
        if recordGroup.dictMembers.is_empty() { recordOwner.optionalrecordDurableTask = None; }
        true
    }

    pub fn fbHasLiveDurableTask(&self, recordSnapshot: &OwnershipSnapshot) -> Result<bool, OwnershipRegistryError> {
        Ok(self.frecordReadCurrentOwner(recordSnapshot)?.optionalrecordDurableTask.is_some())
    }

    pub fn fsetReadNamesWithLiveDurableTasks(&self) -> BTreeSet<ResourceName> {
        self.dictOwners.iter().filter(|(_, recordOwner)| recordOwner.optionalrecordDurableTask.is_some())
            .map(|(sName, _)| sName.clone()).collect()
    }
}
