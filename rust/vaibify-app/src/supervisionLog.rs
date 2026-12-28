//! The two logs of a supervised project: what vaibify did (events), and the findings (flags).
//!
//! Each record names the hash of the one before it, so a changed or deleted record breaks the
//! chain. A shortened log is still a whole chain. That is why the number of findings and the hash
//! of the last one are also kept on the host, where nobody in the container can change them. Nothing
//! notices a shortened log of events.
//!
//! An event explains a change by its time only, not by its file. So a change can pass as explained
//! because vaibify did something else at that moment. A terminal whose closing was never recorded
//! explains every later change; the caller has to record the closing when the hub starts again.
//!
//! The caller has to see to it that no finding gets lost:
//! - A finding stays pending until it is saved. Only then may the caller move on what it compares
//!   with (the time of the last judged change, the digest of the manifest). Otherwise a log that
//!   cannot be read for a while makes the project look clean for good.
//! - An event that could not be recorded is tried again, or the change it explains becomes a finding.
//! - One lock is held from reading a log, or the note of the host, until the new one is saved.
#![forbid(unsafe_code)]

use crate::calendarClock::{foptionaliReadUtcMicroseconds, I_UNIX_EPOCH_MICROSECONDS};
use crate::pythonValues::fsWritePlainJson;
use serde_json::{json, Value};
use vaibify_runtime::journalBridge::fsComputeJournalBytesSha256;

pub(crate) const S_EVENTS_PATH: &str = ".vaibify/promptRecord/attribution/events.jsonl";
pub(crate) const S_FLAGS_PATH: &str = ".vaibify/promptRecord/attribution/flags.jsonl";
pub(crate) const D_WINDOW_SECONDS: f64 = 60.0;
const S_PREVIOUS_EVENT: &str = "sPreviousEventSha256";
const S_PREVIOUS_FLAG: &str = "sPreviousFlagSha256";

/// One log as it was read. `sPrevious` is the field that holds the hash of the record before.
#[derive(Debug)]
pub(crate) struct SupervisionLog { pub(crate) listRecords: Vec<Value>, sText: String, bDamaged: bool, sPrevious: &'static str }

impl SupervisionLog {
    /// Read a log. `None` means that there is no such file yet. If the file could not be read, the
    /// caller must stop: an empty log in its place would delete all earlier records.
    fn frecordRead(optionalbaContent: Option<&[u8]>, sPrevious: &'static str) -> Result<SupervisionLog, String> {
        let sText = std::str::from_utf8(optionalbaContent.unwrap_or_default()).map_err(|_| "a log of the supervision is damaged".to_owned())?.to_owned();
        let mut recordLog = Self { listRecords: vec![], sText: String::new(), bDamaged: false, sPrevious };
        for sLine in crate::levelThreeBlockers::flistSplitLines(&sText).into_iter().filter(|sLine| !sLine.trim().is_empty()) {
            match serde_json::from_str::<Value>(sLine.trim()) {
                Ok(jsonRecord) if jsonRecord.is_object() => recordLog.listRecords.push(jsonRecord),
                _ => recordLog.bDamaged = true,
            }
        }
        recordLog.sText = sText;
        Ok(recordLog)
    }

    pub(crate) fn frecordReadEvents(optionalbaContent: Option<&[u8]>) -> Result<SupervisionLog, String> { Self::frecordRead(optionalbaContent, S_PREVIOUS_EVENT) }

    pub(crate) fn frecordReadFlags(optionalbaContent: Option<&[u8]>) -> Result<SupervisionLog, String> { Self::frecordRead(optionalbaContent, S_PREVIOUS_FLAG) }

    /// Whether every line can be read and each record names the hash of the one before it.
    pub(crate) fn fbIsIntact(&self) -> bool {
        let mut sExpected = String::new();
        for jsonRecord in &self.listRecords {
            if jsonRecord.get(self.sPrevious).map_or("", |jsonHash| jsonHash.as_str().unwrap_or("?")) != sExpected { return false; }
            let Ok(sHash) = fsHashRecord(jsonRecord) else { return false };
            sExpected = sHash;
        }
        !self.bDamaged
    }

    /// The hash of the last record, or nothing for an empty log.
    fn fsHashLast(&self) -> Result<String, String> { self.listRecords.last().map_or(Ok(String::new()), fsHashRecord) }

    /// Add a record and return the new content of the file. The old lines stay as they are.
    fn fsAppend(&self, mut jsonRecord: Value) -> Result<String, String> {
        jsonRecord[self.sPrevious] = json!(self.fsHashLast()?);
        let sBreak = if self.sText.is_empty() || self.sText.ends_with('\n') { "" } else { "\n" };
        Ok(format!("{}{sBreak}{}\n", self.sText, fsWritePlainJson(&jsonRecord)?))
    }

    /// Record that vaibify did something in a supervised project. The caller asks whether it is
    /// supervised, and holds one lock from reading the log until the new one is saved. Otherwise
    /// two records name the same one before them, and one is lost.
    pub(crate) fn fsAppendEvent(&self, sChannel: &str, sActor: &str, sDetail: &str, sNow: &str) -> Result<String, String> {
        self.fsAppend(json!({"sChannel": sChannel, "sActor": sActor, "sDetail": sDetail, "sTimestampUtc": sNow}))
    }

    /// Record a finding. Nothing ever removes one.
    pub(crate) fn fsAppendFlag(&self, sKind: &str, sDetail: &str, sNow: &str) -> Result<String, String> {
        self.fsAppend(json!({"sFlagKind": sKind, "sDetail": sDetail, "sTimestampUtc": sNow}))
    }
}

fn fsHashRecord(jsonRecord: &Value) -> Result<String, String> { Ok(fsComputeJournalBytesSha256(fsWritePlainJson(jsonRecord)?.as_bytes())) }

pub(crate) fn fbIsSupervised(jsonWorkflow: &Value) -> bool { jsonWorkflow["dictAiProvenance"]["dictSupervision"]["bEnabled"] == true }

/// Read a time as seconds since 1970. A time without a zone is in UTC, as everything here writes it.
fn foptionaldReadTime(jsonTime: &Value) -> Option<f64> {
    let sTime = jsonTime.as_str()?;
    let optionaliTime = match sTime.strip_suffix('Z') {
        Some(sLocal) => foptionaliReadUtcMicroseconds(&format!("{sLocal}+00:00")),
        None => foptionaliReadUtcMicroseconds(sTime).or_else(|| foptionaliReadUtcMicroseconds(&format!("{sTime}+00:00"))),
    };
    optionaliTime.map(|iTime| (iTime - I_UNIX_EPOCH_MICROSECONDS) as f64 / 1e6)
}

/// Whether a terminal was open at this time. A terminal records its opening and its closing, and
/// everything between them belongs to it. Several can be open at once.
fn fbHadOpenTerminal(listTimed: &[(f64, &Value)], dTime: f64, dNow: f64) -> bool {
    let (mut iOpen, mut dOpened) = (0, 0.0);
    for (dEvent, jsonEvent) in listTimed.iter().filter(|(_, jsonEvent)| jsonEvent["sChannel"] == "terminal") {
        if jsonEvent["sDetail"] == "session-opened" {
            if iOpen == 0 { dOpened = *dEvent; }
            iOpen += 1;
        } else if jsonEvent["sDetail"] == "session-closed" && iOpen > 0 {
            iOpen -= 1;
            if iOpen == 0 && (dOpened..=*dEvent).contains(&dTime) { return true; }
        }
    }
    iOpen > 0 && (dOpened..=dNow).contains(&dTime)
}

/// Whether a recorded event explains a change: one within a minute of the change or of now, or a
/// terminal that was open at one of the two. So an open terminal explains every change now. Both
/// times count, because the clocks of the container and of the host
/// can differ and because the look at the files can come late.
///
/// An event from the future explains nothing. The log can be written in the container, and one such
/// line would explain every later change.
pub(crate) fn fbExplainsChange(listEvents: &[Value], optionaldChanged: Option<f64>, dNow: f64) -> bool {
    let mut listTimed: Vec<(f64, &Value)> = listEvents.iter().filter_map(|jsonEvent| foptionaldReadTime(&jsonEvent["sTimestampUtc"]).map(|dTime| (dTime, jsonEvent))).filter(|(dTime, _)| *dTime <= dNow).collect();
    listTimed.sort_by(|tOne, tOther| tOne.0.total_cmp(&tOther.0));
    let fbIsExplained = |dTime: f64| listTimed.iter().any(|(dEvent, _)| (dTime - dEvent).abs() <= D_WINDOW_SECONDS) || fbHadOpenTerminal(&listTimed, dTime, dNow);
    fbIsExplained(dNow) || optionaldChanged.is_some_and(fbIsExplained)
}

/// The name of the host's note on a project, or nothing if it has none: it is not supervised, or
/// its folder is unknown. Two containers with the same folder share a note. That can raise a false
/// alarm but never hide a true one.
pub(crate) fn foptionalsNameHostNote(jsonWorkflow: &Value) -> Option<String> {
    let sFolder = jsonWorkflow["sProjectRepoPath"].as_str().filter(|sFolder| !sFolder.is_empty() && fbIsSupervised(jsonWorkflow))?;
    Some(fsComputeJournalBytesSha256(sFolder.as_bytes())[..32].to_owned() + ".json")
}

/// Compare the findings with the host's note, and return the new note. `None` means that findings
/// were deleted or changed; the caller then leaves the note as it is, or the next look would find
/// nothing. A project without a note, or with a damaged one, has nothing to compare with.
///
/// The caller holds one lock from reading the note, then the findings, until the new note is saved. It
/// has to hold between programs too, because another hub can watch a project with the same folder.
/// Otherwise a slower look can save a smaller number over a greater one, and findings deleted after
/// that go unnoticed. It writes the note under another name and renames it, in a folder that only the
/// user can open. If there is a note but it could not be read, the caller does not call this and
/// saves nothing. In that case, after an error, and if the note could not be saved, the host does not
/// agree (`bHostAgrees` is false).
///
/// If all findings are replaced and one more is added, this does not notice it, and the note is
/// renewed. Such a project still counts as one with findings.
pub(crate) fn foptionalsRenewHostNote(optionalbaNote: Option<&[u8]>, recordFlags: &SupervisionLog) -> Result<Option<String>, String> {
    let jsonNote: Value = optionalbaNote.and_then(|baNote| serde_json::from_slice(baNote).ok()).unwrap_or(Value::Null);
    let (iFound, sLast) = (recordFlags.listRecords.len() as u64, recordFlags.fsHashLast()?);
    if jsonNote.as_object().is_some_and(|dictNote| !dictNote.is_empty()) {
        let iNoted = if jsonNote["iFlagCount"].is_null() { 0 } else { jsonNote["iFlagCount"].as_u64().ok_or("the note on the supervision is damaged")? };
        let bOtherLast = match &jsonNote["sHeadSha256"] { Value::Null => false, Value::String(sNoted) => !sNoted.is_empty() && *sNoted != sLast, _ => true };
        if iFound < iNoted || (iFound == iNoted && bOtherLast) { return Ok(None); }
    }
    fsWritePlainJson(&json!({"iFlagCount": iFound, "sHeadSha256": sLast})).map(Some)
}

/// Read the number of findings that the project's own file names. Something else than a number
/// agrees with no log.
fn fiReadNotedCount(jsonCount: &Value) -> i64 {
    match jsonCount {
        Value::Null => 0,
        Value::Bool(bCount) => i64::from(*bCount),
        Value::Number(recordCount) => recordCount.as_i64().or_else(|| recordCount.as_f64().map(|dCount| dCount as i64)).unwrap_or(-1),
        Value::String(sCount) if sCount.is_empty() => 0,
        Value::String(sCount) => sCount.trim().parse().unwrap_or(-1),
        Value::Array(listCount) if listCount.is_empty() => 0,
        Value::Object(dictCount) if dictCount.is_empty() => 0,
        _ => -1,
    }
}

/// Say what the logs show. The number of findings in the project's own file is only compared, never
/// believed, because an agent in the container can change that file. `bHostAgrees` is true only if
/// `foptionalsRenewHostNote` gave a new note and it was saved, or if the project has no name for one.
pub(crate) fn fjsonSummarizeEvidence(recordEvents: &SupervisionLog, recordFlags: &SupervisionLog, optionaljsonWorkflow: Option<&Value>, bHostAgrees: bool) -> Value {
    let iFlags = recordFlags.listRecords.len();
    let fbAgrees = |jsonWorkflow: &Value| fiReadNotedCount(&jsonWorkflow["dictAiProvenance"]["dictSupervision"]["iUnattributedFlagCount"]) == iFlags as i64;
    json!({"iFlagCount": iFlags, "bFlagChainIntact": recordFlags.fbIsIntact(), "bEventChainIntact": recordEvents.fbIsIntact(),
        "bPersistedFlagCountMatches": optionaljsonWorkflow.is_none_or(fbAgrees), "bHostAnchorConsistent": bHostAgrees, "listFlags": recordFlags.listRecords})
}

#[cfg(test)]
mod tests {
    use super::*;

    const D_NOW: f64 = 1_772_600_767.5;

    fn fsMakeTime(dBefore: f64) -> String {
        let (sClock, _) = crate::calendarClock::foptionaltFormatUtcClock(((D_NOW - dBefore) * 1e9) as i128).unwrap();
        format!("{sClock}.500000+00:00")
    }

    fn fjsonMakeEvent(sChannel: &str, sDetail: &str, dBefore: f64) -> Value { json!({"sChannel": sChannel, "sDetail": sDetail, "sTimestampUtc": fsMakeTime(dBefore)}) }

    fn fsMakeFlags(iCount: usize) -> String {
        (0..iCount).fold(String::new(), |sText, iOne| SupervisionLog::frecordReadFlags(Some(sText.as_bytes())).unwrap().fsAppendFlag("unattributed-modification", &format!("file{iOne}"), "then").unwrap())
    }

    #[test]
    fn fnNoticeAChangedOrDeletedRecord() {
        let sText = fsMakeFlags(3);
        let fbIsIntact = |sText: &str| SupervisionLog::frecordReadFlags(Some(sText.as_bytes())).unwrap().fbIsIntact();
        assert!(fbIsIntact(&sText) && fbIsIntact("") && SupervisionLog::frecordReadFlags(None).unwrap().fbIsIntact());
        let saLines: Vec<&str> = sText.lines().collect();
        for sOther in [sText.replace("file1", "fileX"), saLines[1..].join("\n"), [saLines[0], saLines[2]].join("\n"), format!("{sText}{{half"), format!("{sText}7\n")] { assert!(!fbIsIntact(&sOther), "{sOther}"); }
        // The chain alone cannot notice this. The host's note does.
        assert!(fbIsIntact(saLines[0]));
    }

    #[test]
    fn fnKeepEveryOldLineWhenARecordIsAdded() {
        for sOld in ["", "{\"sFlagKind\":\"x\"}\n\n{half\n", "{\"b\": 1, \"a\": 2}"] {
            let sNew = SupervisionLog::frecordReadFlags(Some(sOld.as_bytes())).unwrap().fsAppendFlag("kind", "é", "then").unwrap();
            assert!(sNew.starts_with(sOld) && sNew.ends_with("\"}\n") && sNew.contains("\"sDetail\": \"\\u00e9\""), "{sNew}");
            assert_eq!(sNew.lines().count(), sOld.lines().count() + 1);
        }
        assert!(SupervisionLog::frecordReadEvents(Some(b"\xff")).is_err());
        let sEvent = SupervisionLog::frecordReadEvents(None).unwrap().fsAppendEvent("save", "user", "a.py", "then").unwrap();
        assert_eq!(sEvent, "{\"sActor\": \"user\", \"sChannel\": \"save\", \"sDetail\": \"a.py\", \"sPreviousEventSha256\": \"\", \"sTimestampUtc\": \"then\"}\n");
    }

    #[test]
    fn fnExplainAChangeOnlyByAnEventNearIt() {
        for (dEvent, dChanged, bExplained) in [(0.0, 5000.0, true), (60.0, 5000.0, true), (61.0, 5000.0, false), (5060.0, 5000.0, true), (4940.0, 5000.0, true), (5061.0, 5000.0, false), (-1.0, 0.0, false)] {
            assert_eq!(fbExplainsChange(&[fjsonMakeEvent("save", "", dEvent)], Some(D_NOW - dChanged), D_NOW), bExplained, "{dEvent}");
        }
        let jsonUnzoned = json!({"sTimestampUtc": fsMakeTime(0.0).replace("+00:00", "")});
        assert!(fbExplainsChange(&[jsonUnzoned], None, D_NOW) && !fbExplainsChange(&[json!({"sTimestampUtc": "?"}), json!({})], None, D_NOW));
    }

    #[test]
    fn fnExplainAChangeByAnOpenTerminal() {
        let (sOpened, sClosed) = ("session-opened", "session-closed");
        for (listSessions, bExplained) in [(vec![(sOpened, 9000.0)], true), (vec![(sOpened, 9000.0), (sClosed, 4000.0)], true), (vec![(sOpened, 9000.0), (sClosed, 7000.0)], false),
            (vec![(sOpened, 9000.0), (sOpened, 8000.0), (sClosed, 7000.0)], true), (vec![(sOpened, 3000.0)], true), (vec![(sClosed, 9000.0), (sOpened, 8000.0), (sClosed, 7000.0)], false)] {
            let listEvents: Vec<Value> = listSessions.iter().map(|(sDetail, dBefore)| fjsonMakeEvent("terminal", sDetail, *dBefore)).collect();
            assert_eq!(fbExplainsChange(&listEvents, Some(D_NOW - 5000.0), D_NOW), bExplained, "{listSessions:?}");
        }
    }

    #[test]
    fn fnNoticeDeletedFindingsByTheHostsNote() {
        let foptionalsRenew = |optionalsNote: Option<&str>, sFlags: &str| foptionalsRenewHostNote(optionalsNote.map(str::as_bytes), &SupervisionLog::frecordReadFlags(Some(sFlags.as_bytes())).unwrap()).unwrap();
        let sNote = foptionalsRenew(None, &fsMakeFlags(2)).unwrap();
        assert!(sNote.starts_with("{\"iFlagCount\": 2, \"sHeadSha256\": \"") && foptionalsRenew(Some(&sNote), &fsMakeFlags(2)).as_ref() == Some(&sNote));
        assert!(foptionalsRenew(Some(&sNote), &fsMakeFlags(3)).is_some() && foptionalsRenew(Some("damaged"), "").is_some());
        for (sHash, bAgrees) in [("null", true), ("\"\"", true), ("7", false), ("[]", false)] { assert_eq!(foptionalsRenew(Some(&format!("{{\"iFlagCount\": 2, \"sHeadSha256\": {sHash}}}")), &fsMakeFlags(2)).is_some(), bAgrees, "{sHash}"); }
        for sFlags in [fsMakeFlags(1), String::new(), fsMakeFlags(2).replace("file1", "fileX")] { assert_eq!(foptionalsRenew(Some(&sNote), &sFlags), None); }
        let fjsonMakeProject = |bOn: bool, sFolder: &str| json!({"sProjectRepoPath": sFolder, "dictAiProvenance": {"dictSupervision": {"bEnabled": bOn}}});
        assert_eq!(foptionalsNameHostNote(&fjsonMakeProject(true, "/workspace/web")).unwrap().len(), 37);
        for jsonOther in [fjsonMakeProject(false, "/workspace/web"), fjsonMakeProject(true, ""), json!({})] { assert_eq!(foptionalsNameHostNote(&jsonOther), None); }
    }

    #[test]
    fn fnCompareTheNumberOfFindings() {
        let (recordEvents, recordFlags) = (SupervisionLog::frecordReadEvents(Some(b"{half")).unwrap(), SupervisionLog::frecordReadFlags(Some(fsMakeFlags(2).as_bytes())).unwrap());
        for (jsonCount, bMatches) in [(json!(2), true), (json!(0), false), (json!(null), false), (json!("2"), true), (json!([1, 2]), false)] {
            let jsonEvidence = fjsonSummarizeEvidence(&recordEvents, &recordFlags, Some(&json!({"dictAiProvenance": {"dictSupervision": {"iUnattributedFlagCount": jsonCount}}})), true);
            assert_eq!((&jsonEvidence["bPersistedFlagCountMatches"], &jsonEvidence["iFlagCount"], &jsonEvidence["bFlagChainIntact"], &jsonEvidence["bEventChainIntact"]), (&json!(bMatches), &json!(2), &json!(true), &json!(false)));
        }
        assert_eq!(fjsonSummarizeEvidence(&recordEvents, &recordFlags, None, false)["bPersistedFlagCountMatches"], true);
    }
}
