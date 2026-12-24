//! Text for recorded incidents, with aggregate evidence kept separate from cause.
#![forbid(unsafe_code)]

use super::current::{fsCountProcesses, fsFormatBytes};
use super::{CgroupMemoryError, ExitedMemoryEvidence, MemoryHistory, MemoryIncident, ResourceName, S_RAISE_CONTAINER_LIMIT};
use crate::calendarClock::fsFormatMonitorClock;

const S_ENDING: &str = "Other processes may have depended on the one killed; check that running work is still healthy. \
    If an AI agent was running in the terminal, its conversation can usually be resumed (Claude Code: claude --resume).";
const S_RAISE_DOCKER_LIMIT: &str = "To give it more memory, give Docker more memory in Docker's own settings.";

fn fsDescribeExitedProcess(sContainerId: &str, sFinishedIso: &str, sNow: &str) -> String {
    let sClock = fsFormatMonitorClock(sFinishedIso, sNow);
    let sAt = if sClock.is_empty() { String::new() } else { format!(" at {sClock}") };
    let sShortId: String = sContainerId.chars().take(12).collect();
    format!("Docker reports that the previous container's main process (id {sShortId}) was killed for lack of memory{sAt}.")
}

impl ExitedMemoryEvidence {
    pub(crate) fn foptionalsDescribeExitedOomEvidence(&self, sNow: &str) -> Option<String> {
        if !self.fbConfirmsExitedOomKill() { return None; }
        let sOpening = fsDescribeExitedProcess(&self.sContainerId, &self.sFinishedIso, sNow);
        Some(format!("{sOpening} To give it more memory, raise memoryLimitGigabytes in vaibify.yml."))
    }
}

impl MemoryIncident {
    fn fsDescribeLimit(&self) -> String {
        if self.bLimitEventInWindow {
            let sLimit = self.optionaliLimitBytes.filter(|&iLimit| iLimit != 0)
                .map(|iLimit| format!("{} ", fsFormatBytes(iLimit))).unwrap_or_default();
            return format!("The container also recorded reaching its {sLimit}memory limit during that interval.");
        }
        if self.sLimitKind == "unlimited" {
            return "This container has no memory limit of its own.".into();
        }
        "Whether this container's own limit was involved could not be established.".into()
    }

    fn fsDescribeMemoryIncident(&self, sNow: &str) -> String {
        let sCount = fsCountProcesses(self.iKillCount);
        let sOpening = match self.sKind {
            "exitedOomKilled" => fsDescribeExitedProcess(&self.sContainerId, &self.sWindowEndIso, sNow),
            "beforeObservation" => {
                let sStarted = fsFormatMonitorClock(&self.sWindowStartIso, sNow);
                let sAt = if sStarted.is_empty() { String::new() } else { format!(" at {sStarted}") };
                format!("The kernel's out-of-memory killer has killed {sCount} in this container \
                    since it started{sAt}; vaibify did not observe when.")
            }
            _ => {
                let sStart = fsFormatMonitorClock(&self.sWindowStartIso, sNow);
                let sEnd = fsFormatMonitorClock(&self.sWindowEndIso, sNow);
                let sLimit = self.fsDescribeLimit();
                format!("Between {sStart} and {sEnd} the kernel's out-of-memory killer killed {sCount} \
                    in this container. {sLimit}")
            }
        };
        let sRemedy = if self.sLimitKind == "unlimited" { S_RAISE_DOCKER_LIMIT } else { S_RAISE_CONTAINER_LIMIT };
        format!("{sOpening} {S_ENDING} {sRemedy}")
    }
}


#[derive(serde::Serialize)]
pub(crate) struct MemoryReport<'history> {
    sContainerName: String,
    #[serde(rename = "dictCurrent")]
    jsonCurrent: serde_json::Value,
    listIncidents: Vec<ReportedMemoryIncident<'history>>,
    iKillCount: i128,
}

#[derive(serde::Serialize)]
struct ReportedMemoryIncident<'history> {
    #[serde(flatten)]
    recordIncident: &'history MemoryIncident,
    sSentence: String,
}

impl MemoryHistory {
    pub(crate) fn frecordDescribeMemory(
        &self, sName: &ResourceName, sNow: &str, bHostProject: bool,
    ) -> Result<MemoryReport<'_>, CgroupMemoryError> {
        let (jsonCurrent, iKillCount) = self.ftDescribeCurrentMemory(sNow, bHostProject)?;
        let listIncidents = if bHostProject {
            Vec::new()
        } else {
            self.listIncidents.iter().map(|recordIncident| ReportedMemoryIncident {
                recordIncident, sSentence: recordIncident.fsDescribeMemoryIncident(sNow),
            }).collect()
        };
        Ok(MemoryReport { sContainerName: sName.fsBorrowName().to_owned(), jsonCurrent, listIncidents, iKillCount })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::containerMemory::ContainerMemoryStore;

    const S_NOW: &str = "2024-02-01T09:40:00+00:00";

    #[test]
    fn fnKeepEachExitedIncidentInOrderAndExcludeAllOfThemOnTheHost() {
        let sName = ResourceName::fsCreate("sample.owner".into());
        let recordStore = ContainerMemoryStore::default();
        let sFirst = "da58".repeat(16);
        let sNext = "bafa".repeat(16);
        recordStore.fnRecordExitedOomKill(&sName, &sFirst, "");
        recordStore.fnRecordExitedOomKill(&sName, &sNext, S_NOW);
        let recordHistory = recordStore.foptionalrecordReadHistory(&sName).unwrap();
        let recordReport = recordHistory.frecordDescribeMemory(&sName, S_NOW, false).unwrap();
        let jsonReport = serde_json::to_value(&recordReport).unwrap();
        assert_eq!(jsonReport["sContainerName"], "sample.owner");
        assert_eq!(jsonReport["iKillCount"], 2);
        assert_eq!(jsonReport["dictCurrent"]["sLevel"], "unknown");
        let listEvents = jsonReport["listIncidents"].as_array().unwrap();
        assert_eq!(listEvents.len(), 2);
        assert_eq!(listEvents[0]["sIncidentId"], format!("exitedOomKilled:{sFirst}"));
        assert_eq!(listEvents[1]["sContainerId"], sNext);
        assert!(listEvents[0]["sSentence"].as_str().unwrap().contains("(id da58da58da58) was killed for lack of memory."));
        assert!(listEvents[1]["sSentence"].as_str().unwrap().contains("(id bafabafabafa) was killed for lack of memory at "));
        let recordHost = recordHistory.frecordDescribeMemory(&sName, S_NOW, true).unwrap();
        let jsonHost = serde_json::to_value(recordHost).unwrap();
        assert_eq!(jsonHost["iKillCount"], 0);
        assert_eq!(jsonHost["listIncidents"], serde_json::json!([]));
        assert_eq!(jsonHost["dictCurrent"]["sLevel"], "notApplicable");
    }

    #[test]
    fn fnKeepTheCommandLineRemedySpecificToConfirmedExitedEvidence() {
        let mut recordEvidence = ExitedMemoryEvidence {
            sContainerId: "da58".repeat(16), bAnswered: true, bOomKilled: true, ..Default::default()
        };
        assert_eq!(recordEvidence.foptionalsDescribeExitedOomEvidence(S_NOW), None);
        recordEvidence.bSameStoppedContainer = true;
        let sMessage = recordEvidence.foptionalsDescribeExitedOomEvidence(S_NOW).unwrap();
        assert_eq!(sMessage, "Docker reports that the previous container's main process (id da58da58da58) \
            was killed for lack of memory. To give it more memory, raise memoryLimitGigabytes in vaibify.yml.");
        recordEvidence.bOomKilled = false;
        assert_eq!(recordEvidence.foptionalsDescribeExitedOomEvidence(S_NOW), None);
    }

    #[test]
    fn fnDistinguishAggregateEvidenceFromAConfirmedLimitEvent() {
        let mut recordIncident = MemoryIncident {
            sIncidentId: "window:1".into(), sContainerId: "da58".repeat(16), sKind: "oomKill",
            iKillCount: 2, sWindowStartIso: S_NOW.into(), sWindowEndIso: S_NOW.into(),
            bLimitEventInWindow: false, sLimitKind: "finite", optionaliLimitBytes: Some(3 << 30),
        };
        let sUnknown = recordIncident.fsDescribeMemoryIncident(S_NOW);
        assert!(sUnknown.contains("killed 2 processes in this container. Whether this container's own limit"));
        assert!(sUnknown.ends_with("To raise the limit, open Settings."));
        assert!(!sUnknown.contains("3 GB"));
        recordIncident.bLimitEventInWindow = true;
        let sReached = recordIncident.fsDescribeMemoryIncident(S_NOW);
        assert!(sReached.contains("also recorded reaching its 3 GB memory limit during that interval."));
        recordIncident.optionaliLimitBytes = None;
        recordIncident.sLimitKind = "unlimited";
        assert_eq!(recordIncident.fsDescribeLimit(), "The container also recorded reaching its memory limit during that interval.");
        recordIncident.bLimitEventInWindow = false;
        assert_eq!(recordIncident.fsDescribeLimit(), "This container has no memory limit of its own.");
        recordIncident.sKind = "beforeObservation";
        recordIncident.sWindowStartIso.clear();
        let sBefore = recordIncident.fsDescribeMemoryIncident(S_NOW);
        assert!(sBefore.contains("since it started; vaibify did not observe when."));
        assert!(sBefore.ends_with("give Docker more memory in Docker's own settings."));
    }
}
