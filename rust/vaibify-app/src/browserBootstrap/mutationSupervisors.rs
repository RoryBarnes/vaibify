//! Keep an admitted mutation visible while its supervisor waits, runs and settles.
//! Registration does not authorize a worker or replace the project's mutation lock.
#![forbid(unsafe_code)]

use std::collections::BTreeSet;
use std::future::Future;
use std::sync::Arc;
use std::time::Duration;
use tokio::sync::{oneshot, watch};
use super::{BrowserBootstrapEngine, BrowserBootstrapStore, BrowserConnectionError, ResourceName};

impl BrowserBootstrapStore {
    pub(super) fn fbHasLiveMutationSupervisor(&self, sName: &ResourceName) -> bool {
        self.listMutationSupervisors.iter().any(|(sProject, _)| sProject == sName)
    }
}

impl BrowserBootstrapEngine {
    /// The supervisor owns all physical work and settlement. Only its reply belongs
    /// to the requester. A lost supervisor leaves its name held for recovery.
    pub(crate) fn frecordSuperviseAdmittedMutation<T: Send + 'static>(
        self: &Arc<Self>, sName: ResourceName, futureSupervisor: impl Future<Output = T> + Send + 'static,
    ) -> Result<oneshot::Receiver<T>, BrowserConnectionError> {
        let (recordDone, recordTicket) = watch::channel(false);
        {
            let mut lockStore = self.flockRequireOpenClaimStore()?;
            if lockStore.bClosed { return Err(BrowserConnectionError::ShuttingDown); }
            lockStore.listMutationSupervisors.push((sName, recordTicket.clone()));
        }
        let recordEngine = Arc::clone(self);
        let (recordReply, recordOutcome) = oneshot::channel();
        tokio::spawn(async move {
            let genericOutcome = futureSupervisor.await;
            if let Ok(mut lockStore) = recordEngine.lockStore.lock() {
                lockStore.listMutationSupervisors.retain(|(_, recordLive)| !recordLive.same_channel(&recordTicket));
                recordDone.send_replace(true);
            }
            let _ = recordReply.send(genericOutcome);
        });
        Ok(recordOutcome)
    }

    pub(crate) fn fsetReadLiveMutationSupervisors(&self) -> Result<BTreeSet<ResourceName>, BrowserConnectionError> {
        let lockStore = self.lockStore.lock().map_err(|_| BrowserConnectionError::CredentialStoreUnavailable)?;
        Ok(lockStore.listMutationSupervisors.iter().map(|(sName, _)| sName.clone()).collect())
    }

    /// Close new work before taking the snapshot. One deadline covers every supervisor.
    /// A timeout or a closed channel never evicts a supervisor.
    pub(crate) async fn fsetDrainMutationSupervisors(
        &self, recordTimeout: Duration,
    ) -> Result<BTreeSet<ResourceName>, BrowserConnectionError> {
        let listLive = {
            let mut lockStore = self.lockStore.lock().map_err(|_| BrowserConnectionError::CredentialStoreUnavailable)?;
            lockStore.bMutationAdmissionsClosed = true;
            lockStore.listMutationSupervisors.clone()
        };
        let _ = tokio::time::timeout(recordTimeout, async move {
            for (_, mut recordTicket) in listLive {
                let _ = recordTicket.wait_for(|bDone| *bDone).await;
            }
        }).await;
        self.fsetReadLiveMutationSupervisors()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn fnRetireOnlyTheFinishedSupervisorAndWaitForItsPeer() {
        let recordEngine = Arc::new(BrowserBootstrapEngine::frecordCreate());
        let sName = ResourceName::fsCreate("owner-a".into());
        let sPeer = ResourceName::fsCreate("owner-b".into());
        let (recordRelease, recordWait) = oneshot::channel();
        let recordFirst = recordEngine.frecordSuperviseAdmittedMutation(sName.clone(), async move {
            recordWait.await.unwrap()
        }).unwrap();
        let recordSecond = recordEngine.frecordSuperviseAdmittedMutation(sName.clone(), async { 9 }).unwrap();
        let (recordOther, recordBlock) = oneshot::channel();
        let recordThird = recordEngine.frecordSuperviseAdmittedMutation(sPeer.clone(), async move {
            recordBlock.await.unwrap()
        }).unwrap();
        let setBoth = BTreeSet::from([sName.clone(), sPeer.clone()]);
        assert_eq!(recordEngine.fsetReadLiveMutationSupervisors().unwrap(), setBoth);
        assert_eq!(recordSecond.await.unwrap(), 9);
        assert_eq!(recordEngine.fsetReadLiveMutationSupervisors().unwrap(), setBoth);

        let mut futureDrain = Box::pin(recordEngine.fsetDrainMutationSupervisors(Duration::from_secs(5)));
        assert!(futures_util::poll!(&mut futureDrain).is_pending());
        assert!(matches!(recordEngine.frecordSuperviseAdmittedMutation(sName.clone(), async {}),
            Err(BrowserConnectionError::ShuttingDown)));
        recordOther.send(17).unwrap();
        assert_eq!(recordThird.await.unwrap(), 17);
        assert_eq!(recordEngine.fsetReadLiveMutationSupervisors().unwrap(), BTreeSet::from([sName.clone()]));
        assert!(futures_util::poll!(&mut futureDrain).is_pending());
        drop(recordFirst);
        recordRelease.send(()).unwrap();
        assert!(futureDrain.await.unwrap().is_empty());
        assert!(matches!(recordEngine.frecordSuperviseAdmittedMutation(sName, async {}),
            Err(BrowserConnectionError::ShuttingDown)));
    }

    #[tokio::test]
    async fn fnKeepSupervisorAccountingThroughLostObserversAndCancelledDrains() {
        let recordEngine = Arc::new(BrowserBootstrapEngine::frecordCreate());
        let sName = ResourceName::fsCreate("stable-owner".into());
        let sGate = recordEngine.fsCloseAdmissions(None).unwrap();
        assert!(matches!(recordEngine.frecordSuperviseAdmittedMutation(sName.clone(), async {}),
            Err(BrowserConnectionError::QuitAdmissionsClosed)));
        assert!(recordEngine.fsetReadLiveMutationSupervisors().unwrap().is_empty());
        recordEngine.fnReopenAdmissions(&sGate).unwrap();
        let (recordRelease, recordWait) = oneshot::channel();
        let recordOutcome = recordEngine.frecordSuperviseAdmittedMutation(sName.clone(), async move {
            recordWait.await.unwrap()
        }).unwrap();
        drop(recordOutcome);
        let mut futureDrain = Box::pin(recordEngine.fsetDrainMutationSupervisors(Duration::from_secs(5)));
        assert!(futures_util::poll!(&mut futureDrain).is_pending());
        drop(futureDrain);
        assert!(matches!(recordEngine.frecordSuperviseAdmittedMutation(sName.clone(), async {}),
            Err(BrowserConnectionError::ShuttingDown)));
        let setRemaining = recordEngine.fsetDrainMutationSupervisors(Duration::ZERO).await.unwrap();
        assert_eq!(setRemaining, BTreeSet::from([sName]));
        recordRelease.send(()).unwrap();
        assert!(recordEngine.fsetDrainMutationSupervisors(Duration::from_secs(5)).await.unwrap().is_empty());
    }

    #[tokio::test]
    async fn fnKeepExistingWorkVisibleButRefuseNewSupervisorsWhenTheEngineCloses() {
        let recordEngine = Arc::new(BrowserBootstrapEngine::frecordCreate());
        let sName = ResourceName::fsCreate("closing-owner".into());
        let (recordRelease, recordWait) = oneshot::channel();
        let recordOutcome = recordEngine.frecordSuperviseAdmittedMutation(sName.clone(), async move {
            recordWait.await.unwrap()
        }).unwrap();
        recordEngine.fnClose().unwrap();
        assert!(matches!(recordEngine.frecordSuperviseAdmittedMutation(sName.clone(), async {}),
            Err(BrowserConnectionError::ShuttingDown)));
        assert_eq!(recordEngine.fsetReadLiveMutationSupervisors().unwrap(), BTreeSet::from([sName]));
        recordRelease.send(23).unwrap();
        assert_eq!(recordOutcome.await.unwrap(), 23);
        assert!(recordEngine.fsetReadLiveMutationSupervisors().unwrap().is_empty());
    }

    #[tokio::test]
    async fn fnRetainUncertainWorkWhenTheSupervisorPanics() {
        let recordEngine = Arc::new(BrowserBootstrapEngine::frecordCreate());
        let sName = ResourceName::fsCreate("uncertain-owner".into());
        let recordOutcome = recordEngine.frecordSuperviseAdmittedMutation::<()>(sName.clone(), async {
            panic!("fixture supervisor lost during settlement")
        }).unwrap();
        assert!(recordOutcome.await.is_err());
        assert_eq!(recordEngine.fsetReadLiveMutationSupervisors().unwrap(), BTreeSet::from([sName.clone()]));
        assert_eq!(recordEngine.fsetDrainMutationSupervisors(Duration::ZERO).await.unwrap(), BTreeSet::from([sName]));
    }
}
