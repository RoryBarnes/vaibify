//! Membership of already admitted durable work on one ownership row.

use super::{OwnershipRegistryError, OwnershipRegistryRecord, OwnershipSnapshot, RuntimeOwnershipRegistry, StartReservation};
use std::collections::{BTreeMap, BTreeSet};
use std::sync::Arc;
use vaibify_domain::resourceIdentity::{LeaseGeneration, ResourceId, ResourceName};

pub const S_JOINABLE_PIPELINE_WORK: &str = "pipeline-runs";

/// Captured when the project joins the container's durable work. Its owner
/// generation always comes from the current ownership row.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct PipelineRun {
    pub sProjectRepoPath: String,
    pub sWorkflowName: String,
    pub sWorkflowPath: String,
    pub sRunId: String,
}

struct DurableMemberIdentity {
    iRegistrationOrder: u128,
    optionalrecordRun: Option<PipelineRun>,
}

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

    pub fn fbBelongsToOwnershipRow(&self, recordCanonical: &OwnershipSnapshot) -> bool {
        self.sName == recordCanonical.sName && Arc::ptr_eq(&self.identityResource, &recordCanonical.identityResource)
    }
}

pub(super) struct DurableTaskGroup {
    iRegistrationOrder: u128,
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
        if Arc::ptr_eq(&recordOwner.identityResource, &recordReservation.identityResource) {
            if let Some(recordObservation) = recordReservation.lockCancelObservation.get() {
                recordObservation.fnFinishQuarantinedOutcome();
            }
        }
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
        // A generic pipeline member still identifies its repository. Keep the
        // same empty defaults as a Python task registered without a workflow.
        let optionalrecordRun = (sJoinableKind == S_JOINABLE_PIPELINE_WORK).then(|| PipelineRun {
            sProjectRepoPath: sMemberKey.into(), sWorkflowName: String::new(),
            sWorkflowPath: String::new(), sRunId: String::new(),
        });
        self.frecordRegisterMember(recordSnapshot, sTaskId, sOperation, sJoinableKind, sMemberKey, optionalrecordRun)
    }

    /// Repository paths identify pipeline members even when two workflows have the same name.
    pub fn frecordBeginPipelineRun(
        &mut self, recordSnapshot: &OwnershipSnapshot, sTaskId: String, recordRun: &PipelineRun,
    ) -> Result<DurableTaskMember, OwnershipRegistryError> {
        self.frecordRegisterMember(recordSnapshot, sTaskId, "a pipeline run".into(),
            S_JOINABLE_PIPELINE_WORK, &recordRun.sProjectRepoPath, Some(recordRun.clone()))
    }

    fn frecordRegisterMember(
        &mut self, recordSnapshot: &OwnershipSnapshot, sTaskId: String, sOperation: String,
        sJoinableKind: &str, sMemberKey: &str, optionalrecordRun: Option<PipelineRun>,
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
        let iRegistrationOrder = self.iNextDurableTaskRegistrationOrder;
        let recordOwner = self.frecordReadCurrentOwnerMut(recordSnapshot)?;
        if recordOwner.optionalsPoison.is_some() { return Err(OwnershipRegistryError::Poisoned); }
        let bNewGroup = recordOwner.optionalrecordDurableTask.is_none();
        if bNewGroup && sTaskId.is_empty() {
            return Err(OwnershipRegistryError::InvalidDurableTaskId);
        }
        let recordGroup = recordOwner.optionalrecordDurableTask.get_or_insert_with(|| DurableTaskGroup {
            iRegistrationOrder, sTaskId, sOperation, sJoinableKind: sJoinableKind.into(), dictMembers: BTreeMap::new(),
        });
        let recordMemberIdentity = Arc::new(DurableMemberIdentity {
            iRegistrationOrder, optionalrecordRun,
        });
        let _ = recordGroup.dictMembers.insert(sMemberKey.into(), Arc::clone(&recordMemberIdentity));
        let recordMember = DurableTaskMember { sName: recordSnapshot.sName.clone(),
            identityResource: Arc::clone(&recordOwner.identityResource), sTaskId: recordGroup.sTaskId.clone(),
            sMemberKey: sMemberKey.into(), recordMemberIdentity };
        self.iNextDurableTaskRegistrationOrder = iRegistrationOrder.checked_add(1)
            .expect("durable task registration order overflow");
        Ok(recordMember)
    }

    /// Read the live slots in dispatch order. A replaced owner's view is stale.
    pub fn flistBorrowPipelineRuns(
        &self, recordSnapshot: &OwnershipSnapshot,
    ) -> Result<Vec<&PipelineRun>, OwnershipRegistryError> {
        let recordOwner = self.frecordReadCurrentOwner(recordSnapshot)?;
        let Some(recordGroup) = &recordOwner.optionalrecordDurableTask else { return Ok(Vec::new()); };
        let mut listRuns: Vec<_> = recordGroup.dictMembers.values().filter_map(|recordMember|
            recordMember.optionalrecordRun.as_ref().map(|recordRun| (recordMember.iRegistrationOrder, recordRun))
        ).collect();
        listRuns.sort_unstable_by_key(|&(iOrder, _)| iOrder);
        Ok(listRuns.into_iter().map(|(_, recordRun)| recordRun).collect())
    }

    /// Observe the current generation of the exact ongoing member.
    pub fn foptionaliReadDurableMemberGeneration(&self, recordMember: &DurableTaskMember) -> Option<&LeaseGeneration> {
        self.fiRequireDurableMemberGeneration(recordMember).ok()
    }

    /// A member inherits only the live generation of its exact registered row.
    pub fn fiRequireDurableMemberGeneration(
        &self, recordMember: &DurableTaskMember,
    ) -> Result<&LeaseGeneration, OwnershipRegistryError> {
        let recordOwner = self.dictOwners.get(&recordMember.sName)
            .filter(|recordOwner| recordOwner.fbMatchesDurableMember(recordMember))
            .ok_or(OwnershipRegistryError::StaleDurableTaskMember)?;
        if recordOwner.optionalsPoison.is_some() { return Err(OwnershipRegistryError::Poisoned); }
        Ok(recordOwner.identityOwnership.fiBorrowOwnerGeneration())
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

    /// One description per group, in the order the groups registered.
    pub fn flistDescribeLiveDurableTasks(&self) -> Vec<(&ResourceName, &str)> {
        let mut listOrdered: Vec<_> = self.dictOwners.iter().filter_map(|(sName, recordOwner)| {
            let recordGroup = recordOwner.optionalrecordDurableTask.as_ref()?;
            Some((recordGroup.iRegistrationOrder, sName, recordGroup.sOperation.as_str()))
        }).collect();
        listOrdered.sort_unstable_by_key(|(iRegistrationOrder, _, _)| *iRegistrationOrder);
        listOrdered.into_iter().map(|(_, sName, sOperation)| (sName, sOperation)).collect()
    }

    /// Observe kind compatibility. Member-key admission still belongs to registration.
    pub fn fbHasLiveDurableTaskBlockingJoin(&self, sName: &ResourceName, sJoinableKind: &str) -> bool {
        self.dictOwners.get(sName).and_then(|recordOwner| recordOwner.optionalrecordDurableTask.as_ref())
            .is_some_and(|recordGroup| sJoinableKind.is_empty() || recordGroup.sJoinableKind != sJoinableKind)
    }
}
