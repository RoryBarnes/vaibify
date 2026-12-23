//! Private browser lifetime payloads and their per-credential warning state.

use super::{BrowserBootstrapEngine, BrowserBootstrapError, BrowserBootstrapStore, NativeBrowserSession};
use serde_json::{json, Value};
use std::time::Instant;

const DA_WARNING_BANDS: [f64; 3] = [0.75, 0.90, 0.95];

impl BrowserBootstrapStore {
    fn foptionalrecordBorrowActiveCredential(&mut self, sCredential: &str) -> Option<&mut NativeBrowserSession> {
        if self.bClosed || sCredential.is_empty() { return None; }
        self.dictSessionsByCredential.get_mut(sCredential).filter(|recordSession| recordSession.bActive)
    }
}

/// The optional eight-character session id prefix is for logging a newly reported band.
fn ftDescribeSessionExpiry(
    optionalrecordSession: Option<&mut NativeBrowserSession>, recordNow: Instant, dCapSeconds: f64,
) -> (Value, Option<String>) {
    let bSessionKnown = optionalrecordSession.is_some();
    let bNeverExpires = bSessionKnown && dCapSeconds.is_infinite();
    let optionaldCap = (bSessionKnown && !bNeverExpires).then_some(dCapSeconds);
    let optionaldAge = optionalrecordSession.as_ref().map(|recordSession|
        recordNow.saturating_duration_since(recordSession.recordCreated).as_secs_f64());
    let optionaltFiniteClock = optionaldAge.zip(optionaldCap);
    let optionaldRemaining = if bSessionKnown {
        optionaltFiniteClock.map(|(dAge, dCap)| (dCap - dAge).max(0.0))
    } else { Some(0.0) };
    let optionaldElapsed = optionaltFiniteClock.map(|(dAge, dCap)|
        if dCap <= 0.0 { 1.0 } else { (dAge / dCap).clamp(0.0, 1.0) });
    let optionaldBand = optionaldElapsed.and_then(|dElapsed|
        DA_WARNING_BANDS.iter().rev().copied().find(|&dBand| dElapsed >= dBand));
    let optionalsNewBandSessionPrefix = optionalrecordSession.and_then(|recordSession| {
        let dBand = optionaldBand.unwrap_or(0.0);
        let bNewBand = dBand > recordSession.dReportedWarningFraction;
        recordSession.dReportedWarningFraction = dBand;
        bNewBand.then(|| recordSession.sSessionId.chars().take(8).collect())
    });
    (json!({
        "bSessionKnown": bSessionKnown,
        "bNeverExpires": bNeverExpires,
        "fSecondsUntilSessionCap": optionaldRemaining,
        "fCapSeconds": optionaldCap,
        "fElapsedFraction": optionaldElapsed,
        "fWarningFraction": optionaldBand,
        "bExpiringSoon": optionaldBand.is_some(),
        "bFinalWarning": optionaldBand == DA_WARNING_BANDS.last().copied(),
    }), optionalsNewBandSessionPrefix)
}

impl BrowserBootstrapEngine {
    /// The caller passes the effective cap in seconds, with infinity for Never.
    pub(crate) fn ftReadSessionExpiryView(&self, sCredential: &str, dCapSeconds: f64)
        -> Result<(Value, Option<String>), BrowserBootstrapError>
    {
        let mut dictStore = self.lockStore.lock().map_err(|_| BrowserBootstrapError::PoisonedStore)?;
        let optionalrecordSession = dictStore.foptionalrecordBorrowActiveCredential(sCredential);
        Ok(ftDescribeSessionExpiry(optionalrecordSession, Instant::now(), dCapSeconds))
    }

    /// Restart only the presenting credential's cap clock and report it atomically.
    pub(crate) fn ftRenewSessionExpiry(&self, sCredential: &str, dCapSeconds: f64)
        -> Result<(Value, Option<String>), BrowserBootstrapError>
    {
        let mut dictStore = self.lockStore.lock().map_err(|_| BrowserBootstrapError::PoisonedStore)?;
        let mut optionalrecordSession = dictStore.foptionalrecordBorrowActiveCredential(sCredential);
        let recordNow = Instant::now();
        let bRenewed = optionalrecordSession.is_some();
        if let Some(recordSession) = optionalrecordSession.as_deref_mut() {
            recordSession.recordCreated = recordNow;
        }
        let (mut jsonView, optionalsNewBandSessionPrefix) = ftDescribeSessionExpiry(optionalrecordSession, recordNow, dCapSeconds);
        jsonView["bRenewed"] = json!(bRenewed);
        Ok((jsonView, optionalsNewBandSessionPrefix))
    }

    pub(crate) fn foptionaljsonReadEndingNotice(&self, sCredential: &str)
        -> Result<Option<Value>, BrowserBootstrapError>
    {
        let dictStore = self.lockStore.lock().map_err(|_| BrowserBootstrapError::PoisonedStore)?;
        if dictStore.bClosed || sCredential.is_empty() { return Ok(None); }
        Ok(dictStore.dictSessionsByCredential.get(sCredential)
            .filter(|recordSession| !recordSession.bActive && !recordSession.sEndedMessage.is_empty())
            .map(|recordSession| json!({
                "sEndedMessage": recordSession.sEndedMessage,
                "sEndedWallClockIso": recordSession.sEndedWallClockIso,
            })))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::browserBootstrap::{fnSweepDeadBootstrapRecords, BootstrapIssuedSession, I_REVOKED_RETENTION_SECONDS};
    use std::time::Duration;

    fn frecordIssueSession(recordEngine: &BrowserBootstrapEngine) -> BootstrapIssuedSession {
        let recordCapability = recordEngine.foptionalsMintBootstrapCapability(false).unwrap().unwrap();
        recordEngine.foptionalrecordRedeemCapability(recordCapability.fsBorrowCapability()).unwrap().unwrap()
    }

    #[test]
    fn fnReportHighestInclusiveBandAndRearmWhenCapGrowsOrBecomesNever() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let recordIssued = frecordIssueSession(&recordEngine);
        let mut dictStore = recordEngine.lockStore.lock().unwrap();
        let recordSession = dictStore.dictSessionsByCredential.get_mut(recordIssued.fsBorrowCredential()).unwrap();
        let sSessionPrefix = &recordIssued.fsBorrowSessionId()[..8];
        let recordStart = recordSession.recordCreated;
        let recordSeen = recordSession.recordLastSeen;
        for (iThreshold, optionaldPreviousBand) in [(75, None), (90, Some(0.75)), (95, Some(0.90))] {
            let recordBefore = recordStart + Duration::from_secs(iThreshold) - Duration::from_nanos(1);
            let (jsonView, _) = ftDescribeSessionExpiry(Some(&mut *recordSession), recordBefore, 100.0);
            assert_eq!(jsonView["fWarningFraction"], json!(optionaldPreviousBand));
        }
        for (iAge, optionaldBand, bNewBand, bFinal) in [
            (74, None, false, false), (75, Some(0.75), true, false), (89, Some(0.75), false, false),
            (90, Some(0.90), true, false), (94, Some(0.90), false, false), (95, Some(0.95), true, true),
            (101, Some(0.95), false, true),
        ] {
            let recordNow = recordStart + Duration::from_secs(iAge);
            let (jsonView, optionalsNewBandSessionPrefix) = ftDescribeSessionExpiry(Some(&mut *recordSession), recordNow, 100.0);
            assert_eq!(jsonView["fWarningFraction"], json!(optionaldBand));
            assert_eq!(jsonView["bExpiringSoon"], json!(optionaldBand.is_some()));
            assert_eq!(jsonView["bFinalWarning"], json!(bFinal));
            assert_eq!(jsonView["fElapsedFraction"], json!((iAge.min(100) as f64) / 100.0));
            assert_eq!(jsonView["fSecondsUntilSessionCap"], json!(100u64.saturating_sub(iAge) as f64));
            assert!(optionalsNewBandSessionPrefix.as_deref() == bNewBand.then_some(sSessionPrefix));
        }
        let recordNow = recordStart + Duration::from_secs(95);
        assert!(ftDescribeSessionExpiry(Some(&mut *recordSession), recordNow, 100.0).1.is_none());
        let (jsonLower, optionalsNewBandSessionPrefix) = ftDescribeSessionExpiry(Some(&mut *recordSession), recordNow, 125.0);
        assert_eq!(jsonLower["fWarningFraction"], json!(0.75));
        assert!(optionalsNewBandSessionPrefix.is_none());
        assert_eq!(recordSession.dReportedWarningFraction, 0.75);
        assert!(ftDescribeSessionExpiry(Some(&mut *recordSession), recordNow, 100.0).1.is_some());
        let (jsonNever, optionalsNewBandSessionPrefix) = ftDescribeSessionExpiry(Some(&mut *recordSession), recordNow, f64::INFINITY);
        assert_eq!(jsonNever, json!({
            "bSessionKnown": true, "bNeverExpires": true, "fSecondsUntilSessionCap": null,
            "fCapSeconds": null, "fElapsedFraction": null, "fWarningFraction": null,
            "bExpiringSoon": false, "bFinalWarning": false,
        }));
        assert!(optionalsNewBandSessionPrefix.is_none());
        assert!(ftDescribeSessionExpiry(Some(&mut *recordSession), recordNow, 100.0).1.is_some());
        assert_eq!(recordSession.recordLastSeen, recordSeen);
    }

    #[test]
    fn fnRenewAndDescribeOneCredentialOnTheSameClockWithoutTouchingItsPeerOrIdle() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let recordIssued = frecordIssueSession(&recordEngine);
        let recordPeerIssued = frecordIssueSession(&recordEngine);
        let sCredential = recordIssued.fsBorrowCredential();
        let sPeerCredential = recordPeerIssued.fsBorrowCredential();
        let recordOld = Instant::now() - Duration::from_secs(1);
        {
            let mut dictStore = recordEngine.lockStore.lock().unwrap();
            for recordSession in dictStore.dictSessionsByCredential.values_mut() {
                recordSession.sSessionId = recordIssued.fsBorrowSessionId().into();
                recordSession.recordCreated = recordOld;
                recordSession.recordLastSeen = recordOld;
            }
        }
        let (jsonZero, optionalsNewBandSessionPrefix) = recordEngine.ftReadSessionExpiryView(sCredential, 0.0).unwrap();
        assert_eq!(jsonZero, json!({
            "bSessionKnown": true, "bNeverExpires": false, "fSecondsUntilSessionCap": 0.0,
            "fCapSeconds": 0.0, "fElapsedFraction": 1.0, "fWarningFraction": 0.95,
            "bExpiringSoon": true, "bFinalWarning": true,
        }));
        assert!(optionalsNewBandSessionPrefix.as_deref() == Some(&recordIssued.fsBorrowSessionId()[..8]));
        assert!(recordEngine.ftReadSessionExpiryView(sCredential, 0.0).unwrap().1.is_none());
        let (jsonRenewed, optionalsNewBandSessionPrefix) = recordEngine.ftRenewSessionExpiry(sCredential, 100.0).unwrap();
        assert_eq!(jsonRenewed, json!({
            "bSessionKnown": true, "bNeverExpires": false, "fSecondsUntilSessionCap": 100.0,
            "fCapSeconds": 100.0, "fElapsedFraction": 0.0, "fWarningFraction": null,
            "bExpiringSoon": false, "bFinalWarning": false, "bRenewed": true,
        }));
        assert!(optionalsNewBandSessionPrefix.is_none());
        {
            let dictStore = recordEngine.lockStore.lock().unwrap();
            let recordSession = &dictStore.dictSessionsByCredential[sCredential];
            let recordPeer = &dictStore.dictSessionsByCredential[sPeerCredential];
            assert!(recordSession.recordCreated > recordOld);
            assert_eq!(recordSession.recordLastSeen, recordOld);
            assert_eq!(recordSession.dReportedWarningFraction, 0.0);
            assert_eq!((recordPeer.recordCreated, recordPeer.recordLastSeen), (recordOld, recordOld));
            assert_eq!(recordPeer.dReportedWarningFraction, 0.0);
        }
        assert!(recordEngine.ftReadSessionExpiryView(sCredential, 0.0).unwrap().1.is_some());
        assert!(recordEngine.ftReadSessionExpiryView(sPeerCredential, 0.0).unwrap().1.is_some());
    }

    #[test]
    fn fnDiscloseAnEndingNoticeOnlyToTheRevokedUnsweptCredential() {
        let recordEngine = BrowserBootstrapEngine::frecordCreate();
        let recordIssued = frecordIssueSession(&recordEngine);
        let recordPeer = frecordIssueSession(&recordEngine);
        let sCredential = recordIssued.fsBorrowCredential();
        let sSessionId = recordIssued.fsBorrowSessionId();
        let sOtherCredential = recordPeer.fsBorrowCredential();
        assert!(sCredential != sSessionId && sOtherCredential != sCredential);
        assert_eq!(recordEngine.foptionaljsonReadEndingNotice(sCredential).unwrap(), None);
        assert!(recordEngine.fbRevokeSessionWithNotice(sSessionId, "closed by the host", "2026-01-01T01:00:00+00:00").unwrap());
        assert_eq!(recordEngine.foptionaljsonReadEndingNotice(sCredential).unwrap(), Some(json!({
            "sEndedMessage": "closed by the host", "sEndedWallClockIso": "2026-01-01T01:00:00+00:00",
        })));
        for sUnknown in [sSessionId, "", sOtherCredential] {
            assert_eq!(recordEngine.foptionaljsonReadEndingNotice(sUnknown).unwrap(), None);
        }
        let jsonUnknown = json!({
            "bSessionKnown": false, "bNeverExpires": false, "fSecondsUntilSessionCap": 0.0,
            "fCapSeconds": null, "fElapsedFraction": null, "fWarningFraction": null,
            "bExpiringSoon": false, "bFinalWarning": false,
        });
        for sUnknown in [sSessionId, "", sCredential] {
            let (jsonView, optionalsReadPrefix) = recordEngine.ftReadSessionExpiryView(sUnknown, f64::INFINITY).unwrap();
            assert_eq!(jsonView, jsonUnknown);
            assert!(optionalsReadPrefix.is_none());
            let mut jsonRefused = jsonUnknown.clone();
            jsonRefused["bRenewed"] = json!(false);
            let (jsonRenewal, optionalsRenewalPrefix) = recordEngine.ftRenewSessionExpiry(sUnknown, 0.0).unwrap();
            assert_eq!(jsonRenewal, jsonRefused);
            assert!(optionalsRenewalPrefix.is_none());
        }
        {
            let mut dictStore = recordEngine.lockStore.lock().unwrap();
            let recordNow = Instant::now() + Duration::from_secs(I_REVOKED_RETENTION_SECONDS + 1);
            fnSweepDeadBootstrapRecords(&mut dictStore, recordNow);
        }
        assert_eq!(recordEngine.foptionaljsonReadEndingNotice(sCredential).unwrap(), None);
        let (jsonSwept, optionalsSweptPrefix) = recordEngine.ftReadSessionExpiryView(sCredential, 100.0).unwrap();
        assert_eq!(jsonSwept, jsonUnknown);
        assert!(optionalsSweptPrefix.is_none());
        assert!(recordEngine.fbRevokeSessionWithNotice(recordPeer.fsBorrowSessionId(), "", "recorded clock").unwrap());
        assert_eq!(recordEngine.foptionaljsonReadEndingNotice(sOtherCredential).unwrap(), None);
    }
}
