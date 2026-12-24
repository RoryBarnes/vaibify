//! Membership of already admitted durable work on one ownership row.

use super::{OwnershipRegistryError, OwnershipRegistryRecord, OwnershipSnapshot, RuntimeOwnershipRegistry, StartReservation};
use std::collections::{BTreeMap, BTreeSet};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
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

impl PipelineRun {
    /// Match the loaded workflow's POSIX directory without consulting the filesystem.
    pub fn fsDeriveProjectDirectory(&self) -> &str {
        Self::fsDeriveDirectoryFromWorkflow(&self.sWorkflowPath)
    }

    fn fsDeriveDirectoryFromWorkflow(sWorkflowPath: &str) -> &str {
        let mut bInProjectLayout = false;
        for sSuffix in ["/.vaibify/projects/", "/.vaibify/workflows/"] {
            if let Some(iSplit) = sWorkflowPath.rfind(sSuffix) {
                if iSplit > 0 { return &sWorkflowPath[..iSplit]; }
                bInProjectLayout = true;
            }
        }
        if bInProjectLayout { return ""; }
        // POSIX dirname preserves an all-slash parent, including a double root.
        let Some(sParent) = sWorkflowPath.strip_suffix("project.json") else { return ""; };
        if !sParent.ends_with('/') { return ""; }
        let sDirectory = sParent.trim_end_matches('/');
        if sDirectory.is_empty() { sParent } else { sDirectory }
    }
}

struct DurableMemberIdentity {
    iRegistrationOrder: u128,
    optionalsContainerId: Option<String>,
    optionalrecordRun: Option<PipelineRun>,
    recordWorkerFinished: AtomicBool,
}

impl DurableMemberIdentity {
    fn foptionalrecordBorrowLiveRun(&self) -> Option<&PipelineRun> {
        if self.recordWorkerFinished.load(Ordering::Acquire) { return None; }
        self.optionalrecordRun.as_ref()
    }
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

    /// End the task observation only. The durable slot remains held until
    /// the separate physical completion check authorizes retirement.
    pub fn fnRecordWorkerFinished(&self) {
        self.recordMemberIdentity.recordWorkerFinished.store(true, Ordering::Release);
    }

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
        let recordMember = self.frecordRegisterMember(recordSnapshot, sTaskId, "a pipeline run".into(),
            S_JOINABLE_PIPELINE_WORK, &recordRun.sProjectRepoPath, Some(recordRun.clone()))?;
        if let Some(sContainerId) = &recordMember.recordMemberIdentity.optionalsContainerId {
            let sDirectory = recordRun.fsDeriveProjectDirectory();
            if !sDirectory.is_empty() {
                let dictProjects = self.dictLastRunByProject.entry(sContainerId.clone()).or_default();
                let _ = dictProjects.insert(sDirectory.into(),
                    (recordRun.sProjectRepoPath.clone(), recordRun.sWorkflowPath.clone()));
            }
        }
        Ok(recordMember)
    }

    /// Repository and loaded workflow of the last registered run in this hub.
    /// This records provenance only. The caller authorizes access separately.
    pub fn foptionaltBorrowLastPipelineRun(
        &self, sContainerId: &str, sProjectDirectory: &str,
    ) -> Option<(&str, &str)> {
        let (sRepo, sWorkflow) = self.dictLastRunByProject.get(sContainerId)?.get(sProjectDirectory)?;
        Some((sRepo, sWorkflow))
    }

    /// Select a run-state repository for an authorized caller. A declaration
    /// is only a key into the hub's history. Never use the key as a path.
    /// None means no open workflow. Some("") keeps an open unnamed project.
    pub fn foptionalsSelectRunStateProject(
        &self, recordOwner: &OwnershipSnapshot, sContainerId: &str, optionalsOpenRepo: Option<&str>,
        sOpenWorkflowPath: &str, sDeclaredProject: &str,
    ) -> Result<Option<String>, OwnershipRegistryError> {
        use crate::workflowPlanning::fsNormalizePosixPathText;
        let listRuns = self.flistBorrowContainerPipelineRuns(recordOwner, sContainerId)?;
        if !sDeclaredProject.is_empty() {
            let sKey = fsNormalizePosixPathText(sDeclaredProject);
            let sDirectory = PipelineRun::fsDeriveDirectoryFromWorkflow(sOpenWorkflowPath);
            if sOpenWorkflowPath.is_empty() || (!sDirectory.is_empty() && sKey != fsNormalizePosixPathText(sDirectory)) {
                return Ok(self.foptionaltBorrowLastPipelineRun(sContainerId, &sKey).map(|(sRepo, _)| sRepo.to_owned()));
            }
        }
        if let Some(sRepo) = optionalsOpenRepo { return Ok(Some(sRepo.to_owned())); }
        Ok(match listRuns.as_slice() {
            [recordOnly] => Some(recordOnly.sProjectRepoPath.clone()),
            _ => None,
        })
    }

    /// Use one complete running list and the host registrations for this sweep.
    /// An unavailable list leaves history untouched. Live work retires separately.
    pub fn fsetSweepPipelineHistory(
        &mut self, optionalsetRunning: Option<&BTreeSet<String>>, setRegisteredHosts: &BTreeSet<String>,
    ) -> BTreeSet<String> {
        let mut setEvicted = BTreeSet::new();
        if let Some(setRunning) = optionalsetRunning {
            self.dictLastRunByProject.retain(|sId, _| {
                if setRunning.contains(sId) || setRegisteredHosts.contains(sId) { return true; }
                let _ = setEvicted.insert(sId.clone());
                false
            });
        }
        setEvicted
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
        let recordOwner = self.frecordReadCurrentOwner(recordSnapshot)?;
        if recordOwner.optionalsPoison.is_some() { return Err(OwnershipRegistryError::Poisoned); }
        if recordOwner.optionalrecordDurableTask.is_none() && sTaskId.is_empty() {
            return Err(OwnershipRegistryError::InvalidDurableTaskId);
        }
        let optionalsContainerId = optionalrecordRun.as_ref().and(recordOwner.optionalsContainerId.as_ref()).cloned();
        if let Some(sContainerId) = &optionalsContainerId {
            self.fnRequireFreePipelineSlot(sContainerId, sMemberKey)?;
        }
        let iRegistrationOrder = self.iNextDurableTaskRegistrationOrder;
        let recordOwner = self.frecordReadCurrentOwnerMut(recordSnapshot)?;
        let recordGroup = recordOwner.optionalrecordDurableTask.get_or_insert_with(|| DurableTaskGroup {
            iRegistrationOrder, sTaskId, sOperation, sJoinableKind: sJoinableKind.into(), dictMembers: BTreeMap::new(),
        });
        let recordMemberIdentity = Arc::new(DurableMemberIdentity {
            iRegistrationOrder, optionalsContainerId, optionalrecordRun,
            recordWorkerFinished: AtomicBool::new(false),
        });
        let _ = recordGroup.dictMembers.insert(sMemberKey.into(), Arc::clone(&recordMemberIdentity));
        let recordMember = DurableTaskMember { sName: recordSnapshot.sName.clone(),
            identityResource: Arc::clone(&recordOwner.identityResource), sTaskId: recordGroup.sTaskId.clone(),
            sMemberKey: sMemberKey.into(), recordMemberIdentity };
        self.iNextDurableTaskRegistrationOrder = iRegistrationOrder.checked_add(1)
            .expect("durable task registration order overflow");
        Ok(recordMember)
    }

    /// The per-owner task group alone cannot exclude a second run of the
    /// same repository through another owner of the same container.
    fn fnRequireFreePipelineSlot(&self, sContainerId: &str, sRepo: &str) -> Result<(), OwnershipRegistryError> {
        for recordGroup in self.dictOwners.values().filter_map(|recordRow| recordRow.optionalrecordDurableTask.as_ref()) {
            if recordGroup.dictMembers.get(sRepo).is_some_and(|recordMember|
                recordMember.optionalsContainerId.as_deref() == Some(sContainerId))
            {
                return Err(OwnershipRegistryError::DurableTaskBusy {
                    sTaskId: recordGroup.sTaskId.clone(), sOperation: recordGroup.sOperation.clone(),
                });
            }
        }
        Ok(())
    }

    /// Read the live slots in dispatch order. A replaced owner's view is stale.
    pub fn flistBorrowPipelineRuns(
        &self, recordSnapshot: &OwnershipSnapshot,
    ) -> Result<Vec<&PipelineRun>, OwnershipRegistryError> {
        let recordOwner = self.frecordReadCurrentOwner(recordSnapshot)?;
        let Some(recordGroup) = &recordOwner.optionalrecordDurableTask else { return Ok(Vec::new()); };
        let mut listRuns: Vec<_> = recordGroup.dictMembers.values().filter_map(|recordMember|
            recordMember.foptionalrecordBorrowLiveRun().map(|recordRun| (recordMember.iRegistrationOrder, recordRun))
        ).collect();
        listRuns.sort_unstable_by_key(|&(iOrder, _)| iOrder);
        Ok(listRuns.into_iter().map(|(_, recordRun)| recordRun).collect())
    }

    /// Borrow live runs across every owner row for the selected container
    /// in registration order. Reject a replaced owner before reading its peers.
    pub fn flistBorrowContainerPipelineRuns(
        &self, recordSnapshot: &OwnershipSnapshot, sContainerId: &str,
    ) -> Result<Vec<&PipelineRun>, OwnershipRegistryError> {
        let recordOwner = self.frecordReadCurrentOwner(recordSnapshot)?;
        if sContainerId.is_empty() || recordOwner.optionalsContainerId.as_deref() != Some(sContainerId) {
            return Err(OwnershipRegistryError::WrongResource);
        }
        let mut listProjects = Vec::new();
        for recordGroup in self.dictOwners.values().filter_map(|recordRow| recordRow.optionalrecordDurableTask.as_ref()) {
            for recordMember in recordGroup.dictMembers.values() {
                if recordMember.optionalsContainerId.as_deref() != Some(sContainerId) { continue; }
                if let Some(recordRun) = recordMember.foptionalrecordBorrowLiveRun() {
                    listProjects.push((recordMember.iRegistrationOrder, recordRun));
                }
            }
        }
        listProjects.sort_unstable_by_key(|&(iOrder, _)| iOrder);
        Ok(listProjects.into_iter().map(|(_, recordRun)| recordRun).collect())
    }

    /// Copy only the project labels needed for a sharing notice.
    pub fn flistCaptureContainerProjects(
        &self, recordSnapshot: &OwnershipSnapshot, sContainerId: &str,
    ) -> Result<Vec<(String, String)>, OwnershipRegistryError> {
        let listRuns = self.flistBorrowContainerPipelineRuns(recordSnapshot, sContainerId)?;
        Ok(listRuns.into_iter().map(|recordRun|
            (recordRun.sWorkflowName.clone(), recordRun.sProjectRepoPath.clone())
        ).collect())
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
