//! Evidence retained before the stopped incarnation disappears during Start.
//! It reports history only and cannot establish that removal is safe.
#![forbid(unsafe_code)]

use std::collections::BTreeMap;
use std::sync::{Mutex, PoisonError};
use std::time::Duration;
use vaibify_domain::resourceIdentity::ResourceName;
use crate::calendarClock::foptionalsNormalizeDockerTime;
use crate::dockerContainerRead::{
    DockerContainerObservation, DockerContainerSnapshot, fbIsLowercaseHexIdentifier, frecordInspectSelectedDockerContainer,
};

fn foptionalsBorrowExitedId<'a>(recordSnapshot: &'a DockerContainerSnapshot, sTarget: &str) -> Option<&'a str> {
    let sId = recordSnapshot.optionalsContainerId.as_deref()?;
    let sName = recordSnapshot.optionalsDaemonName.as_deref()?;
    (recordSnapshot.sRequestedContainer == sTarget && sName.strip_prefix('/').unwrap_or(sName) == sTarget
        && recordSnapshot.optionalbRunning == Some(false) && recordSnapshot.bReportedExited
        && fbIsLowercaseHexIdentifier(sId, 64)).then_some(sId)
}

#[derive(Clone, Debug, Default, Eq, PartialEq, serde::Serialize)]
pub(crate) struct ExitedMemoryEvidence {
    bAnswered: bool,
    sContainerId: String,
    bOomKilled: bool,
    #[serde(rename = "iExitCode")]
    optionaliExitCode: Option<i64>,
    sFinishedIso: String,
    #[serde(skip)]
    bSameStoppedContainer: bool,
}

impl ExitedMemoryEvidence {
    pub(crate) async fn frecordRead(
        recordDocker: bollard::Docker, sName: &ResourceName, recordPrior: &DockerContainerSnapshot,
    ) -> Self {
        let sTarget = sName.fsBorrowName();
        if !crate::resourceAcquisition::fbIsValidResourceName(sTarget) { return Self::default(); }
        let Some(sPriorId) = foptionalsBorrowExitedId(recordPrior, sTarget) else { return Self::default(); };
        let futureRead = frecordInspectSelectedDockerContainer(recordDocker, sTarget);
        let Ok(Ok(DockerContainerObservation::Present(recordSnapshot))) =
            tokio::time::timeout(Duration::from_secs(10), futureRead).await else { return Self::default(); };
        Self {
            bAnswered: true,
            bSameStoppedContainer: foptionalsBorrowExitedId(&recordSnapshot, sTarget) == Some(sPriorId),
            sContainerId: recordSnapshot.optionalsContainerId.unwrap_or_default(),
            bOomKilled: recordSnapshot.optionalbOomKilled.unwrap_or(false),
            optionaliExitCode: recordSnapshot.optionaliExitCode,
            sFinishedIso: recordSnapshot.optionalsFinishedAt.as_deref()
                .and_then(foptionalsNormalizeDockerTime).unwrap_or_default(),
        }
    }

    fn fjsonDescribeIncident(&self) -> serde_json::Value {
        serde_json::json!({
            "sIncidentId": format!("exitedOomKilled:{}", self.sContainerId),
            "sContainerId": self.sContainerId, "sKind": "exitedOomKilled", "iKillCount": 1,
            "sWindowStartIso": self.sFinishedIso, "sWindowEndIso": self.sFinishedIso,
            "bLimitEventInWindow": false, "sLimitKind": "unknown", "iLimitBytes": null,
        })
    }
}

#[derive(Default)]
pub(crate) struct ContainerMemoryStore {
    lockHistory: Mutex<BTreeMap<ResourceName, Vec<ExitedMemoryEvidence>>>,
}

impl ContainerMemoryStore {
    pub(crate) fn fnRecordExitedEvidence(&self, sName: &ResourceName, recordEvidence: &ExitedMemoryEvidence) {
        if !recordEvidence.bSameStoppedContainer || !recordEvidence.bOomKilled { return; }
        let mut dictHistory = self.lockHistory.lock().unwrap_or_else(PoisonError::into_inner);
        let listIncidents = dictHistory.entry(sName.clone()).or_default();
        if !listIncidents.iter().any(|recordKnown| recordKnown.sContainerId == recordEvidence.sContainerId) {
            listIncidents.push(recordEvidence.clone());
        }
    }

    pub(crate) fn flistReadExitedIncidents(&self, sName: &ResourceName) -> Vec<serde_json::Value> {
        let dictHistory = self.lockHistory.lock().unwrap_or_else(PoisonError::into_inner);
        dictHistory.get(sName).into_iter().flatten().map(ExitedMemoryEvidence::fjsonDescribeIncident).collect()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::dockerContainerRead::tests::{ftStartContainerProtocolFixture, flistFinishContainerProtocolFixture};

    #[test]
    fn fnNormalizeOnlyRepresentableDockerExitTimesWithoutChangingOffsets() {
        for (sInput, sExpected) in [
            (" 2024-02-29T09:08:07.123456999Z ", "2024-02-29T09:08:07.123456+00:00"),
            ("2000-02-29T09:08:07.1-05:30", "2000-02-29T09:08:07.100000-05:30"),
            ("1900-02-28T09:08:07.000000999+05:45", "1900-02-28T09:08:07+05:45"),
            ("2026-01-02T00:00:00-00:00", "2026-01-02T00:00:00+00:00"),
            ("2026-01-02T00:00:00", "2026-01-02T00:00:00+00:00"),
        ] {
            assert_eq!(foptionalsNormalizeDockerTime(sInput).as_deref(), Some(sExpected));
        }
        for sInvalid in ["", "0001-01-01T00:00:00Z", "1900-02-29T12:34:56Z", "2026-12-31T24:00:00Z",
            "2026-01-02T00:00:00+24:00", "2026-01-02T00:00:00.1xZ", "2026-01-02T00:00:0éZ"] {
            assert_eq!(foptionalsNormalizeDockerTime(sInvalid), None, "{sInvalid}");
        }
    }

    async fn frecordInspectPriorFixture(sName: &ResourceName, sId: &str) -> DockerContainerSnapshot {
        let sTarget = sName.fsBorrowName();
        let jsonPrior = serde_json::json!({"Id":sId,"Name":format!("/{sTarget}"),
            "State":{"Running":false,"Status":"exited"}});
        let (recordDocker, taskProtocol) = ftStartContainerProtocolFixture(vec![
            Some((200, r#"{"ApiVersion":"1.24"}"#.into())), Some((200, jsonPrior.to_string()))]).await;
        let DockerContainerObservation::Present(recordPrior) =
            frecordInspectSelectedDockerContainer(recordDocker, sTarget).await.unwrap() else { panic!("missing prior") };
        assert_eq!(flistFinishContainerProtocolFixture(taskProtocol).await,
            ["GET /version HTTP/1.1".to_string(), format!("GET /v1.24/containers/{sTarget}/json HTTP/1.1")]);
        recordPrior
    }

    #[tokio::test]
    async fn fnSkipMemoryInspectionWhenTheFirstReplyCannotIdentifyAnExitedContainer() {
        let sName = ResourceName::fsCreate("project.one".into());
        let recordPrior = frecordInspectPriorFixture(&sName, &"ab".repeat(32)).await;
        let (recordDocker, recordListener) = crate::dockerContainerRead::tests::ftBindContainerProtocolFixture().await;
        for sCase in ["running", "status", "missing", "short", "uppercase", "name", "request"] {
            let mut recordChanged = recordPrior.clone();
            match sCase {
                "running" => recordChanged.optionalbRunning = Some(true),
                "status" => recordChanged.bReportedExited = false,
                "missing" => recordChanged.optionalsContainerId = None,
                "short" => recordChanged.optionalsContainerId = Some("ab".repeat(6)),
                "uppercase" => recordChanged.optionalsContainerId = Some("AB".repeat(32)),
                "name" => recordChanged.optionalsDaemonName = Some("/project.two".into()),
                "request" => recordChanged.sRequestedContainer = "project.two".into(),
                _ => unreachable!(),
            }
            let futureRead = ExitedMemoryEvidence::frecordRead(recordDocker.clone(), &sName, &recordChanged);
            tokio::select! {
                biased;
                _ = recordListener.accept() => panic!("unexpected second lookup for {sCase}"),
                recordReply = futureRead => assert_eq!(recordReply, ExitedMemoryEvidence::default(), "{sCase}"),
            }
        }
    }

    #[tokio::test]
    async fn fnKeepInconsistentMemoryObservationsOutOfExitedIncidents() {
        let sName = ResourceName::fsCreate("project.one".into());
        let sOld = "ab".repeat(32);
        let recordPrior = frecordInspectPriorFixture(&sName, &sOld).await;
        let recordStore = ContainerMemoryStore::default();
        for sCase in ["running", "status", "unspecified", "missing", "empty", "short", "changed", "other-name"] {
            let mut jsonBody = serde_json::json!({"Id":sOld,"Name":"/project.one",
                "State":{"Status":"exited","Running":false,"OOMKilled":true}});
            match sCase {
                "running" => jsonBody["State"]["Running"] = true.into(),
                "status" => jsonBody["State"]["Status"] = "running".into(),
                "unspecified" => { jsonBody["State"].as_object_mut().unwrap().remove("Running"); }
                "missing" => { jsonBody.as_object_mut().unwrap().remove("Id"); }
                "empty" => jsonBody["Id"] = "".into(),
                "short" => jsonBody["Id"] = sOld[..12].into(),
                "changed" => jsonBody["Id"] = "cd".repeat(32).into(),
                "other-name" => jsonBody["Name"] = "/project.two".into(),
                _ => unreachable!(),
            }
            let (recordDocker, taskProtocol) = ftStartContainerProtocolFixture(vec![
                Some((200, r#"{"ApiVersion":"1.24"}"#.into())), Some((200, jsonBody.to_string()))]).await;
            let recordReply = ExitedMemoryEvidence::frecordRead(recordDocker, &sName, &recordPrior).await;
            assert_eq!(flistFinishContainerProtocolFixture(taskProtocol).await.len(), 2);
            assert!(recordReply.bAnswered && recordReply.bOomKilled, "{sCase}");
            assert!(!recordReply.bSameStoppedContainer, "{sCase}");
            recordStore.fnRecordExitedEvidence(&sName, &recordReply);
            assert!(recordStore.flistReadExitedIncidents(&sName).is_empty(), "{sCase}");
        }
    }

    #[tokio::test]
    async fn fnKeepExitedMemoryEvidenceByNameAndExactIdAcrossReplacements() {
        let recordStore = ContainerMemoryStore::default();
        let sName = ResourceName::fsCreate("project.one".into());
        let sOther = ResourceName::fsCreate("project.two".into());
        let sOld = "ab".repeat(32);
        let sNew = "ac".repeat(32);
        let sFinished = "2026-01-02T00:00:00.123456789Z";
        let sZero = "0001-01-01T00:00:00Z";
        for (iStatus, sId, bKilled, iCode, sTime, iExpected) in [
            (503, &sOld, true, 9, sFinished, 0),
            (404, &sOld, true, 9, sFinished, 0),
            (200, &sOld, false, 137, sFinished, 0),
            (200, &sOld, true, 9, sFinished, 1),
            (200, &sOld, true, 137, sZero, 1),
            (200, &sNew, true, 137, sZero, 2),
        ] {
            let recordPrior = frecordInspectPriorFixture(&sName, sId).await;
            let jsonBody = serde_json::json!({"message":"fixture", "Id":sId, "Name":"/project.one",
                "State":{"Status":"exited","Running":false,"OOMKilled":bKilled,"ExitCode":iCode,"FinishedAt":sTime}});
            let (recordDocker, taskProtocol) = ftStartContainerProtocolFixture(vec![
                Some((200, r#"{"ApiVersion":"1.24"}"#.into())), Some((iStatus, jsonBody.to_string()))]).await;
            let recordReply = ExitedMemoryEvidence::frecordRead(recordDocker, &sName, &recordPrior).await;
            assert_eq!(flistFinishContainerProtocolFixture(taskProtocol).await,
                ["GET /version HTTP/1.1", "GET /v1.24/containers/project.one/json HTTP/1.1"]);
            if iStatus == 200 {
                assert!(recordReply.bAnswered);
                assert_eq!(recordReply.sContainerId, *sId);
                assert_eq!(recordReply.optionaliExitCode, Some(iCode));
            } else { assert_eq!(recordReply, ExitedMemoryEvidence::default()); }
            recordStore.fnRecordExitedEvidence(&sName, &recordReply);
            assert_eq!(recordStore.flistReadExitedIncidents(&sName).len(), iExpected);
            assert!(recordStore.flistReadExitedIncidents(&sOther).is_empty());
        }
        let listIncidents = recordStore.flistReadExitedIncidents(&sName);
        assert_eq!(listIncidents[0], serde_json::json!({
            "sIncidentId":format!("exitedOomKilled:{sOld}"), "sContainerId":sOld,
            "sKind":"exitedOomKilled", "iKillCount":1, "bLimitEventInWindow":false,
            "sWindowStartIso":"2026-01-02T00:00:00.123456+00:00", "sWindowEndIso":"2026-01-02T00:00:00.123456+00:00",
            "sLimitKind":"unknown", "iLimitBytes":null,
        }));
        assert_eq!(listIncidents[1]["sContainerId"], sNew);
        assert_eq!(listIncidents[1]["sWindowStartIso"], "");
    }
}
