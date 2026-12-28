//! Remember which checks of a project's remotes are running now, so that a badge can show
//! that vaibify is asking. The result of a check is never here: a check that failed says
//! nothing about whether the published files match.
#![forbid(unsafe_code)]

use std::collections::HashMap;
use std::sync::{Mutex, PoisonError};
use std::time::{Duration, Instant};
use serde_json::{json, Value};

/// Long enough for a slow remote with many files, short enough that no badge pulses all day.
pub(crate) const I_CHECK_LIMIT_SECONDS: u64 = 180;

/// The newest state of each check: container, project folder and service, then the state,
/// its reason and the time it was noted.
#[derive(Default)]
pub(crate) struct RemoteChecks { lockChecks: Mutex<HashMap<(String, String, String), (&'static str, String, Instant)>> }

impl RemoteChecks {
    fn fnNote(&self, tCheck: (&str, &str, &str), sState: &'static str, sReason: &str, recordNow: Instant) {
        let mut dictChecks = self.lockChecks.lock().unwrap_or_else(PoisonError::into_inner);
        let _ = dictChecks.insert((tCheck.0.into(), tCheck.1.into(), tCheck.2.into()), (sState, sReason.into(), recordNow));
    }

    pub(crate) fn fnMarkChecking(&self, tCheck: (&str, &str, &str), recordNow: Instant) { self.fnNote(tCheck, "checking", "", recordNow); }

    /// Note that the remote answered, whatever it said.
    pub(crate) fn fnMarkSettled(&self, tCheck: (&str, &str, &str), recordNow: Instant) { self.fnNote(tCheck, "settled", "", recordNow); }

    /// Note that the check could not be completed. This is no difference: nothing was compared.
    pub(crate) fn fnMarkUncheckable(&self, tCheck: (&str, &str, &str), sReason: &str, recordNow: Instant) {
        self.fnNote(tCheck, "uncheckable", if sReason.is_empty() { "the reason was not reported" } else { sReason }, recordNow);
    }

    /// Describe the checks of one project, by service. A check that never came back is
    /// uncheckable once its time is up. A service that nobody asked is not listed.
    pub(crate) fn fjsonDescribe(&self, sContainer: &str, sProject: &str, recordNow: Instant) -> Value {
        let dictChecks = self.lockChecks.lock().unwrap_or_else(PoisonError::into_inner);
        let mut jsonChecks = json!({});
        for (tCheck, (sState, sReason, recordNoted)) in dictChecks.iter().filter(|tEntry| tEntry.0.0 == sContainer && tEntry.0.1 == sProject) {
            let bExpired = *sState == "checking" && recordNow.saturating_duration_since(*recordNoted) > Duration::from_secs(I_CHECK_LIMIT_SECONDS);
            jsonChecks[&tCheck.2] = if bExpired { json!({"sState":"uncheckable", "sReason":format!("the remote did not answer within {I_CHECK_LIMIT_SECONDS} seconds")}) } else { json!({"sState":sState, "sReason":sReason}) };
        }
        jsonChecks
    }

    /// Forget every project of a container.
    pub(crate) fn fnForget(&self, sContainer: &str) {
        self.lockChecks.lock().unwrap_or_else(PoisonError::into_inner).retain(|tCheck, _| tCheck.0 != sContainer);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnStopWaitingWithoutClaimingADifference() {
        let (recordChecks, recordStart) = (RemoteChecks::default(), Instant::now());
        let (tGithub, tZenodo) = (("c", "/p", "github"), ("c", "/p", "zenodo"));
        recordChecks.fnMarkChecking(tGithub, recordStart);
        recordChecks.fnMarkUncheckable(tZenodo, "", recordStart);
        let fsRead = |iSeconds: u64, sService: &str| recordChecks.fjsonDescribe("c", "/p", recordStart + Duration::from_secs(iSeconds))[sService]["sState"].as_str().unwrap_or("absent").to_string();
        assert_eq!((fsRead(180, "github"), fsRead(181, "github"), fsRead(0, "zenodo"), fsRead(0, "arxiv")), ("checking".into(), "uncheckable".into(), "uncheckable".into(), "absent".into()));
        assert_eq!(recordChecks.fjsonDescribe("c", "/p", recordStart)["zenodo"]["sReason"], "the reason was not reported");
        recordChecks.fnMarkSettled(tGithub, recordStart + Duration::from_secs(200));
        assert_eq!(fsRead(900, "github"), "settled");
    }

    #[test]
    fn fnKeepProjectsApart() {
        let (recordChecks, recordStart) = (RemoteChecks::default(), Instant::now());
        for tCheck in [("c", "/p", "github"), ("c", "/q", "github"), ("d", "/p", "github")] { recordChecks.fnMarkChecking(tCheck, recordStart); }
        recordChecks.fnMarkSettled(("c", "/p", "github"), recordStart);
        let fsRead = |sContainer: &str, sProject: &str| recordChecks.fjsonDescribe(sContainer, sProject, recordStart)["github"]["sState"].as_str().unwrap_or("absent").to_string();
        assert_eq!((fsRead("c", "/p"), fsRead("c", "/q")), ("settled".into(), "checking".into()));
        recordChecks.fnForget("c");
        assert_eq!((fsRead("c", "/p"), fsRead("c", "/q"), fsRead("d", "/p")), ("absent".into(), "absent".into(), "checking".into()));
    }
}
