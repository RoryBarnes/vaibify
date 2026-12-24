//! Membership of already admitted durable work on one ownership row.

use super::{OwnershipRegistryError, OwnershipRegistryRecord, OwnershipSnapshot, RuntimeOwnershipRegistry, StartReservation};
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

    pub(super) fn fbFinishDurableMemberOnRow(&mut self, recordMember: &DurableTaskMember) -> bool {
        if !self.fbMatchesDurableMember(recordMember) { return false; }
        let recordGroup = self.optionalrecordDurableTask.as_mut().expect("matched live durable group");
        let _ = recordGroup.dictMembers.remove(&recordMember.sMemberKey);
        if recordGroup.dictMembers.is_empty() { self.optionalrecordDurableTask = None; }
        true
    }

    pub(super) fn fnFinishUnconfirmedDurableStart(&mut self, recordReservation: &Arc<StartReservation>) {
        if !self.optionalrecordUnconfirmedDurableStart.as_ref().is_some_and(|recordStart|
            Arc::ptr_eq(&recordStart.recordReservation, recordReservation))
        {
            return;
        }
        if let Some(recordMember) = self.optionalrecordUnconfirmedDurableStart.take()
            .and_then(|recordStart| recordStart.optionalrecordDurableMember)
        {
            self.fbFinishDurableMemberOnRow(&recordMember);
        }
    }
}

impl RuntimeOwnershipRegistry {
    /// Once the direct worker has finished, unresolved daemon cleanup belongs
    /// to the poisoned owner and its journal. This cannot release either.
    pub fn fnFinishQuarantinedStartTask(
        &mut self, recordSnapshot: &OwnershipSnapshot, recordReservation: &Arc<StartReservation>,
    ) -> Result<(), OwnershipRegistryError> {
        let recordOwner = self.frecordReadCurrentOwnerMut(recordSnapshot)?;
        recordOwner.fnFinishUnconfirmedDurableStart(recordReservation);
        Ok(())
    }

    /// Record an already authorized start while the caller holds its project gate.
    /// The matching issued label identifies the attempt. The start joins no other work.
    pub fn fnRegisterDurableStart(
        &mut self, recordSnapshot: &OwnershipSnapshot, recordReservation: &Arc<StartReservation>,
        sReservationLabel: &str, sTaskId: String,
    ) -> Result<(), OwnershipRegistryError> {
        let recordOwner = self.frecordReadCurrentOwner(recordSnapshot)?;
        let Some(recordStart) = recordOwner.optionalrecordStartReservation.as_ref()
            .filter(|recordStart| Arc::ptr_eq(&recordStart.recordReservation, recordReservation))
        else { return Err(OwnershipRegistryError::StaleStartReservation); };
        if recordStart.optionalsReservationLabel.as_deref() != Some(sReservationLabel) {
            return Err(OwnershipRegistryError::InvalidStartReservationLabel);
        }
        if recordStart.optionalrecordDurableMember.is_some() {
            return Err(OwnershipRegistryError::StartTaskAlreadyRegistered);
        }
        let recordMember = self.frecordBeginDurableTaskMember(
            recordSnapshot, sTaskId, "the container start".into(), "", "",
        )?;
        let recordStart = self.dictOwners.get_mut(&recordSnapshot.sName)
            .and_then(|recordOwner| recordOwner.optionalrecordStartReservation.as_mut())
            .expect("registering the durable group preserves the matching start");
        recordStart.optionalrecordDurableMember = Some(recordMember);
        Ok(())
    }

    /// Observe exact registered work for the current owner after reacquiring its gate.
    pub fn fbDurableStartIsCurrent(
        &self, recordSnapshot: &OwnershipSnapshot, recordReservation: &Arc<StartReservation>,
    ) -> Result<bool, OwnershipRegistryError> {
        let recordOwner = self.frecordReadCurrentOwner(recordSnapshot)?;
        Ok(recordOwner.optionalsPoison.is_none()
            && recordOwner.optionalrecordStartReservation.as_ref().is_some_and(|recordStart|
                Arc::ptr_eq(&recordStart.recordReservation, recordReservation)
                    && recordStart.optionalrecordDurableMember.as_ref().is_some_and(|recordMember|
                        recordOwner.fbMatchesDurableMember(recordMember))))
    }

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
        self.dictOwners.get_mut(&recordMember.sName).is_some_and(|recordOwner|
            recordOwner.fbFinishDurableMemberOnRow(recordMember))
    }

    pub fn fbHasLiveDurableTask(&self, recordSnapshot: &OwnershipSnapshot) -> Result<bool, OwnershipRegistryError> {
        Ok(self.frecordReadCurrentOwner(recordSnapshot)?.optionalrecordDurableTask.is_some())
    }

    pub fn fsetReadNamesWithLiveDurableTasks(&self) -> BTreeSet<ResourceName> {
        self.dictOwners.iter().filter(|(_, recordOwner)| recordOwner.optionalrecordDurableTask.is_some())
            .map(|(sName, _)| sName.clone()).collect()
    }
}
