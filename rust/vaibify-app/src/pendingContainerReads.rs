//! A timeout ends the caller's wait only. Memory sampling also limits reads per key.
#![forbid(unsafe_code)]

use std::collections::BTreeSet;
use std::future::Future;
use std::sync::{Arc, Mutex, PoisonError};
use std::time::Duration;

pub(crate) const I_MEMORY_READ_TIMEOUT_SECONDS: u64 = 5;

pub(crate) async fn foptionalgenericAwaitRead<T: Send + 'static>(
    recordTimeout: Duration, futureRead: impl Future<Output = T> + Send + 'static,
) -> Result<Option<T>, tokio::task::JoinError> {
    match tokio::time::timeout(recordTimeout, tokio::spawn(futureRead)).await {
        Ok(resultRead) => resultRead.map(Some),
        Err(_) => Ok(None),
    }
}

pub(crate) struct PendingContainerReads {
    lockKeys: Arc<Mutex<BTreeSet<String>>>,
    recordTimeout: Duration,
}

impl Default for PendingContainerReads {
    fn default() -> Self {
        Self { lockKeys: Arc::default(), recordTimeout: Duration::from_secs(I_MEMORY_READ_TIMEOUT_SECONDS) }
    }
}

struct PendingContainerRead {
    lockKeys: Arc<Mutex<BTreeSet<String>>>,
    sKey: String,
}

impl Drop for PendingContainerRead {
    fn drop(&mut self) {
        self.lockKeys.lock().unwrap_or_else(PoisonError::into_inner).remove(&self.sKey);
    }
}

impl PendingContainerReads {
    /// Only for read-only work. The worker owns its slot through completion,
    /// including when the requester disappears or another caller times out.
    pub(crate) async fn foptionalgenericReadWithDeadline<T, F, R>(
        &self, sKey: &str, genericRead: F,
    ) -> Result<Option<T>, tokio::task::JoinError>
    where
        T: Send + 'static,
        F: FnOnce() -> R + Send + 'static,
        R: Future<Output = T> + Send + 'static,
    {
        if !self.lockKeys.lock().unwrap_or_else(PoisonError::into_inner).insert(sKey.to_owned()) {
            return Ok(None);
        }
        let recordRead = PendingContainerRead { lockKeys: Arc::clone(&self.lockKeys), sKey: sKey.to_owned() };
        foptionalgenericAwaitRead(self.recordTimeout, async move {
            let _recordRetained = recordRead;
            genericRead().await
        }).await
    }

    #[cfg(test)]
    pub(crate) fn frecordCreateFixture(recordTimeout: Duration) -> Self {
        Self { recordTimeout, ..Self::default() }
    }

    #[cfg(test)]
    pub(crate) fn fbHasPendingRead(&self, sKey: &str) -> bool {
        self.lockKeys.lock().unwrap().contains(sKey)
    }
}
