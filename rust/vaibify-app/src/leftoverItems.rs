//! What vaibify's cleanup leaves behind, for the user to review: sessions in a container that nobody
//! recorded, programs that keep the computer awake for nothing, stopped containers of the tests,
//! interrupted downloads. The cleanup deletes only what is proven to be garbage. Everything else
//! is listed here with the evidence and one of three grades: "proven" (vaibify made it, or it is a
//! plain fact), "possibly" (it may be the user's own), "unknown" (the question had no answer).
//!
//! Nothing here reads the computer or Docker, and nothing is ended or deleted. The caller reads in
//! this order: the processes of a container, what Docker calls them, and last the records of the
//! sessions; and the processes of this computer before the records of the keep-alives. In another
//! order, something that began in between looks like nobody's. What could not be read is `None`, never
//! an empty list. Where a function has no `None` for it (the projects, the running containers, the
//! downloads and who waits for them), it is not called, and the scan has failed. If the scan fails, the
//! caller keeps the earlier items and gives the reason to
//! `fjsonSummarizeLeftovers`. It asks for keep-alives on macOS only.
//!
//! Before an item is ended or deleted, the caller asks again whether it is still the same and still
//! nobody's:
//! - a session: its first process by number and start, and no record names it now;
//! - a keep-alive: the same, and no record holds it; an idle one: no window holds the container;
//! - a container: by its full id; it does not run, and Docker is not told to use force;
//! - a download: its lock is free (one from an older vaibify gets a lock first), and is held until
//!   all is deleted.
#![forbid(unsafe_code)]

use std::collections::{BTreeMap, BTreeSet};
use serde_json::{json, Value};
use vaibify_runtime::journalBridge::fsComputeJournalBytesSha256;

use crate::calendarClock::{foptionaliReadUtcMicroseconds, foptionaltFormatUtcClock, I_MICROSECONDS_PER_SECOND, I_UNIX_EPOCH_MICROSECONDS};
use crate::pythonValues::fsWritePlainJson;

const S_SESSION: &str = "untrackedSession";
const S_AWAKE: &str = "unregisteredKeepAlive";
const S_IDLE: &str = "unownedSessionLane";
const S_DOWNLOAD: &str = "interruptedDownload";
/// The label that the live tests give to every container they make.
const S_TEST_LABEL: &str = "vaibify-live-test-lane";
/// How the containers of the tests were named before the label existed.
const SA_TEST_NAMES: [&str; 4] = ["vaibifyTermContain", "vaibifyDisposable", "vaibifyNetProbe", "vaibifyCouncilContext"];
/// The programs of the AI agents, as a container lists them.
const SA_AGENT_PROGRAMS: [&str; 8] = ["claude", "codex", "gemini", "agy", "opencode", "cline", "openhands", "pi"];
/// How long ago an idle keep-alive has to have begun, so that a window that is just opening is not in
/// the list. It does not say how long the container was unused.
const I_IDLE_MICROSECONDS: i64 = 600 * I_MICROSECONDS_PER_SECOND;
/// By how much the start of a process, read in whole seconds, may lie after the recorded one.
const I_START_TOLERANCE_MICROSECONDS: i64 = 2 * I_MICROSECONDS_PER_SECOND;

/// Describe one item. Its identity names it from one scan to the next, so a selection on the page
/// survives a new scan, and an outdated one meets nothing.
fn fjsonDescribeItem((sCategory, sGrade, sAction): (&str, &str, &str), jsonIdentity: Value, sEvidence: String, sRemedy: &str, sContainer: &str, bConfirm: bool) -> Value {
    json!({"sItemId": fsNameItem(sCategory, &jsonIdentity), "sCategory": sCategory, "sTier": sGrade, "sContainerName": sContainer, "sEvidence": sEvidence,
        "sRemedy": sRemedy, "sAction": sAction, "bConfirmRequired": bConfirm, "dictIdentity": jsonIdentity})
}

fn fsNameItem(sCategory: &str, jsonIdentity: &Value) -> String {
    let sIdentity = fsWritePlainJson(jsonIdentity).unwrap_or_else(|_| jsonIdentity.to_string());
    fsComputeJournalBytesSha256(format!("{sCategory}\n{sIdentity}").as_bytes())[..16].to_owned()
}

fn foptionalsWriteInstant(iUnixMicroseconds: i64) -> Option<String> { foptionaltFormatUtcClock(i128::from(iUnixMicroseconds) * 1_000).map(|(sClock, _)| sClock + "+00:00") }

/// One line of the list of processes in a container.
#[derive(Clone, Debug, PartialEq)]
pub(crate) struct ProcessRow { iPid: i64, iParent: i64, iSession: i64, iTerminal: i64, bEnded: bool, iStartTicks: i64, iPages: i64, iUser: i64, sProgram: String }

/// The processes of a container, and the clock that their starts are counted in.
#[derive(Clone, Debug, PartialEq)]
pub(crate) struct ProcessTable { iBoot: i64, iTicksPerSecond: i64, iPageBytes: i64, iaOwn: [i64; 2], listRows: Vec<ProcessRow> }

/// Read the list of processes. A list without its first line cannot be trusted and is an error.
/// Lines that are not complete are left out.
pub(crate) fn frecordReadProcesses(sTable: &str) -> Result<ProcessTable, String> {
    let mut iterLines = sTable.lines();
    let foptionaliRead = |sWord: &str| sWord.parse::<i64>().ok();
    let optionallistClock: Option<Vec<i64>> = iterLines.next().and_then(|sLine| sLine.strip_prefix("@@ clock ")).and_then(|sClock| sClock.split_whitespace().take(5).map(foptionaliRead).collect());
    let Some(&[iBoot, iTicksPerSecond, iPageBytes, iProbe, iProbeParent]) = optionallistClock.as_deref() else { return Err("the process table carries no clock header".into()) };
    let foptionalrecordReadRow = |sLine: &str| {
        let saWords: Vec<&str> = sLine.split_whitespace().collect();
        let foptionaliAt = |iWord: usize| saWords.get(iWord).copied().and_then(foptionaliRead);
        foptionaliAt(2)?;
        Some(ProcessRow { iPid: foptionaliAt(0)?, iParent: foptionaliAt(1)?, iSession: foptionaliAt(3)?, iTerminal: foptionaliAt(4)?, bEnded: *saWords.get(5)? == "Z",
            iStartTicks: foptionaliAt(6)?, iPages: foptionaliAt(7)?, iUser: foptionaliAt(8)?, sProgram: (*saWords.get(9)?).to_owned() })
    };
    Ok(ProcessTable { iBoot, iTicksPerSecond, iPageBytes, iaOwn: [iProbe, iProbeParent], listRows: iterLines.filter_map(foptionalrecordReadRow).collect() })
}

impl ProcessTable {
    /// Whether this process still runs. The number alone could belong to a later process.
    pub(crate) fn fbHolds(&self, iPid: i64, iStartTicks: i64) -> bool { self.listRows.iter().any(|recordRow| recordRow.iPid == iPid && recordRow.iStartTicks == iStartTicks) }

    /// Find the first process of each session that was opened from outside with a terminal.
    fn flistFindSessions(&self) -> Vec<&ProcessRow> {
        self.listRows.iter().filter(|recordRow| recordRow.iParent == 0 && recordRow.iPid != 1 && recordRow.iSession == recordRow.iPid && recordRow.iTerminal != 0 && !self.iaOwn.contains(&recordRow.iPid)).collect()
    }

    fn foptionalsWriteStart(&self, recordRow: &ProcessRow) -> Option<String> {
        if self.iBoot == 0 || self.iTicksPerSecond <= 0 { return None; }
        foptionalsWriteInstant(self.iBoot.checked_add(recordRow.iStartTicks.div_euclid(self.iTicksPerSecond))?.checked_mul(I_MICROSECONDS_PER_SECOND)?)
    }
}

/// What vaibify knows about the sessions of a container. An empty one says that every session is
/// somebody else's, so it is never made up when the records could not be read or are damaged.
#[cfg_attr(test, derive(Default))]
pub(crate) struct SessionKnowledge {
    /// Sessions are being ended just now; one of them can still run without its record.
    pub(crate) bEnding: bool,
    /// Another vaibify window holds the container.
    pub(crate) bOtherWindow: bool,
    /// A session is being opened, and its processes are not known yet.
    pub(crate) bOpening: bool,
    /// The recorded sessions: their first process, and what Docker calls them.
    pub(crate) setSessions: BTreeSet<i64>,
    pub(crate) setExecs: BTreeSet<String>,
    /// Sessions that `vaibify connect` opened in this very container.
    pub(crate) setCommandSessions: BTreeSet<i64>,
    /// The computer is kept awake for work in this container.
    pub(crate) bAwake: bool,
    /// Records that nobody could settle: their id and their kind.
    pub(crate) listUnsettled: Vec<(String, String)>,
}

/// List what is left over in a running container of the list. What could not be read, or not in time, is
/// given as nothing. `optionalbStarter` says whether it has a first process that clears up ended ones.
pub(crate) fn flistDescribeContainer(sName: &str, sContainer: &str, optionalrecordTable: Option<&ProcessTable>, optionalbStarter: Option<bool>, optionalsaTerminals: Option<&[String]>, optionalrecordKnown: Option<&SessionKnowledge>) -> Vec<Value> {
    let mut listUnsettled: Vec<&(String, String)> = optionalrecordKnown.iter().flat_map(|recordKnown| &recordKnown.listUnsettled).collect();
    listUnsettled.sort();
    let mut listItems: Vec<Value> = listUnsettled.into_iter().map(|(sOperation, sKind)| fjsonDescribeItem(("quarantinedRecord", "proven", "none"), json!({"sContainerName": sName, "sOperationId": sOperation}),
        format!("Container '{sName}' holds a quarantined {sKind} record ({sOperation}) that no automatic check could settle."), &format!("Run 'vaibify reconcile {sName}' to settle it."), sName, false)).collect();
    if let (Some(recordTable), Some(false)) = (optionalrecordTable, optionalbStarter) { listItems.push(fjsonDescribeMissingStarter(sName, sContainer, recordTable)); }
    match (optionalrecordTable, optionalsaTerminals, optionalrecordKnown) {
        (_, _, None) => listItems.push(fjsonDescribeUnknown(sName, sContainer, "records", format!("The records of the sessions in container '{sName}' could not be read, so vaibify cannot tell its own sessions from others."), &format!("Run 'vaibify reconcile {sName}', then rescan."))),
        (Some(recordTable), Some(saTerminals), Some(recordKnown)) => listItems.extend(flistDescribeSessions(sName, sContainer, recordTable, saTerminals, recordKnown)),
        _ => listItems.push(fjsonDescribeUnknown(sName, sContainer, "unread", format!("The processes in container '{sName}' could not be read."), "Rescan once the container answers.")),
    }
    listItems
}

fn fjsonDescribeUnknown(sName: &str, sContainer: &str, sScope: &str, sEvidence: String, sRemedy: &str) -> Value {
    fjsonDescribeItem((S_SESSION, "unknown", "none"), json!({"sContainerId": sContainer, "sScope": sScope}), sEvidence, sRemedy, sName, false)
}

fn fjsonDescribeMissingStarter(sName: &str, sContainer: &str, recordTable: &ProcessTable) -> Value {
    let iEnded = recordTable.listRows.iter().filter(|recordRow| recordRow.bEnded).count();
    let sEnded = if iEnded == 0 { "no zombie is present now".to_owned() } else { format!("it holds {iEnded} zombie process(es) nothing will reap") };
    fjsonDescribeItem(("containerWithoutInit", "proven", "none"), json!({"sContainerId": sContainer}), format!("Container '{sName}' was created without an init process; {sEnded}."),
        "Use Restart Container from the environment's menu: it recreates the container with an init process after previewing what it discards.", sName, false)
}

/// List the sessions that vaibify did not open. Docker counts them too, and if the two counts
/// differ, no single session can be named without the risk of naming a wrong one.
fn flistDescribeSessions(sName: &str, sContainer: &str, recordTable: &ProcessTable, saTerminals: &[String], recordKnown: &SessionKnowledge) -> Vec<Value> {
    if recordKnown.bEnding { return vec![]; }
    if recordKnown.bOtherWindow {
        return vec![fjsonDescribeUnknown(sName, sContainer, "peerHub", format!("Container '{sName}' is held by another vaibify window, which owns whatever runs in it."), "Review it from that window.")];
    }
    if recordKnown.bOpening { return vec![]; }
    let mut listSessions = recordTable.flistFindSessions();
    listSessions.retain(|recordRow| !recordKnown.setSessions.contains(&recordRow.iPid));
    let iTerminals = saTerminals.iter().collect::<BTreeSet<_>>().into_iter().filter(|sTerminal| !recordKnown.setExecs.contains(*sTerminal)).count();
    if iTerminals != listSessions.len() {
        return vec![fjsonDescribeUnknown(sName, sContainer, "attribution", format!("Sessions in container '{sName}' could not be attributed: the daemon reports {iTerminals} interactive exec(s) vaibify did not open, but {} session leader(s) were found.", listSessions.len()),
            &format!("Rescan; if it persists, run 'vaibify reconcile {sName}'."))];
    }
    listSessions.retain(|recordRow| !recordKnown.setCommandSessions.contains(&recordRow.iPid));
    listSessions.into_iter().map(|recordFirst| fjsonDescribeSession(sName, sContainer, recordTable, recordFirst, recordKnown.bAwake)).collect()
}

fn fjsonDescribeSession(sName: &str, sContainer: &str, recordTable: &ProcessTable, recordFirst: &ProcessRow, bAwake: bool) -> Value {
    let listMembers: Vec<&ProcessRow> = recordTable.listRows.iter().filter(|recordRow| recordRow.iSession == recordFirst.iPid && !recordRow.bEnded).collect();
    let setAgents: BTreeSet<&str> = listMembers.iter().map(|recordRow| recordRow.sProgram.as_str()).filter(|sProgram| SA_AGENT_PROGRAMS.contains(sProgram)).collect();
    let sAgents = if setAgents.is_empty() { String::new() } else { format!(" It is running an AI agent ({}); ending it ends that agent's work.", setAgents.iter().copied().collect::<Vec<_>>().join(", ")) };
    let sAwake = if bAwake { " While it runs, vaibify keeps this machine awake for it (the work-lane keep-alive)." } else { "" };
    let dMegabytes = listMembers.iter().map(|recordRow| recordRow.iPages).sum::<i64>() as f64 * recordTable.iPageBytes as f64 / (1024.0 * 1024.0);
    let sStart = recordTable.foptionalsWriteStart(recordFirst).unwrap_or_else(|| "at an unknown time".into());
    fjsonDescribeItem((S_SESSION, "possibly", "terminate"), json!({"sContainerId": sContainer, "iLeaderPid": recordFirst.iPid, "iStartTicks": recordFirst.iStartTicks}),
        format!("Interactive session {} ({}) in container '{sName}', started {sStart}, {} process(es), {dMegabytes:.0} MB, user {}. vaibify did not open it: it may be your own docker exec, or an editor's.{sAgents}{sAwake}", recordFirst.iPid, recordFirst.sProgram, listMembers.len(), recordFirst.iUser),
        "Select it and choose Remove selected to end every process in the session, with proof.", sName, !setAgents.is_empty())
}

/// Say that Docker gave no list of containers: because it does not run, or because it was too slow.
pub(crate) fn fjsonDescribeSilentDocker(bRuns: bool) -> Value {
    let (sScope, sEvidence, sRemedy) = if bRuns { ("listing", "The Docker daemon did not list its containers within the deadline.", "Rescan once the daemon answers.") }
        else { ("daemon", "Docker is unreachable, so nothing inside containers could be checked.", "Start Docker, then rescan.") };
    fjsonDescribeItem((S_SESSION, "unknown", "none"), json!({"sScope": sScope}), sEvidence.into(), sRemedy, "", false)
}

/// A program on this computer that keeps it awake. Its start is in microseconds since 1970.
pub(crate) struct AwakeProcess { pub(crate) iPid: i64, pub(crate) iParent: i64, pub(crate) sCommand: String, pub(crate) optionaliStart: Option<i64> }

/// List the keep-alives that no record holds. `dictStarted` names for each one that vaibify ever
/// started the project and the time. A number that vaibify once started can belong to another
/// process now: only a readable start that is not later than the recorded one proves it.
pub(crate) fn flistDescribeKeepAlives(optionallistFound: Option<&[AwakeProcess]>, optionalsetHeld: Option<&BTreeSet<i64>>, optionaldictStarted: Option<&BTreeMap<i64, (String, String)>>) -> Vec<Value> {
    let Some(listFound) = optionallistFound else {
        return vec![fjsonDescribeItem((S_AWAKE, "unknown", "none"), json!({"sScope": "ps"}), "The host's processes could not be listed, so keep-alives were not checked.".into(), "Rescan.", "", false)];
    };
    let (Some(setHeld), Some(dictStarted)) = (optionalsetHeld, optionaldictStarted) else {
        return vec![fjsonDescribeItem((S_AWAKE, "unknown", "none"), json!({"sScope": "records"}), "The records of the keep-alives could not be read, so none was judged.".into(), "Rescan.", "", false)];
    };
    listFound.iter().filter(|recordProcess| !setHeld.contains(&recordProcess.iPid)).filter_map(|recordProcess| foptionaljsonDescribeKeepAlive(recordProcess, dictStarted.get(&recordProcess.iPid))).collect()
}

fn foptionaljsonDescribeKeepAlive(recordProcess: &AwakeProcess, optionaltStarted: Option<&(String, String)>) -> Option<Value> {
    let iPid = recordProcess.iPid;
    if let (Some((sName, sStarted)), Some(iStart)) = (optionaltStarted, recordProcess.optionaliStart) {
        let bProven = foptionaliReadUtcMicroseconds(sStarted).is_some_and(|iRecorded| iStart + I_UNIX_EPOCH_MICROSECONDS - iRecorded <= I_START_TOLERANCE_MICROSECONDS);
        if bProven {
            return Some(fjsonDescribeItem((S_AWAKE, "proven", "kill"), json!({"iPid": iPid, "sStartedIso": sStarted}),
                format!("caffeinate {iPid} was launched by vaibify for '{sName}' at {sStarted} and no registry holds it any more; it keeps this machine awake for nothing."), "Remove it to let the machine sleep.", "", false));
        }
    }
    if recordProcess.sCommand != "caffeinate -s" || recordProcess.iParent != 1 { return None; }
    let sStart = recordProcess.optionaliStart.and_then(foptionalsWriteInstant).unwrap_or_default();
    let mut jsonItem = fjsonDescribeItem((S_AWAKE, "possibly", "kill"), json!({"iPid": iPid, "sStartedIso": sStart}),
        format!("caffeinate {iPid} (caffeinate -s, started {}) is not in vaibify's spawn ledger: it may be one an earlier vaibify launched, or one you started yourself, as the Docker status hint suggests.", if sStart.is_empty() { "at an unknown time" } else { &sStart }),
        "Remove it only if you did not start it yourself.", "", true);
    // The start is known to a second only, and would give the item another name in the next scan.
    jsonItem["sItemId"] = json!(fsNameItem(S_AWAKE, &json!({"iPid": iPid})));
    Some(jsonItem)
}

/// List the keep-alives that began at least ten minutes ago, for running containers that no vaibify
/// window holds now. `optionalsetOwned` are the containers that any window holds, not only this one; a
/// container of which that could not be told counts as held.
/// `dictHeld` names for each recorded keep-alive what it is for and when it began.
pub(crate) fn flistDescribeIdleKeepAlives(dictHeld: &BTreeMap<i64, (String, String)>, optionalsetOwned: Option<&BTreeSet<String>>, setRunning: &BTreeSet<String>, iUnixNow: i64) -> Vec<Value> {
    if dictHeld.is_empty() { return vec![]; }
    let Some(setOwned) = optionalsetOwned else {
        return vec![fjsonDescribeItem((S_IDLE, "unknown", "none"), json!({"sScope": "windows"}), "vaibify could not tell which windows hold a container, so idle keep-alives were not judged.".into(), "Rescan.", "", false)];
    };
    let fbIsIdle = |sName: &str, sStarted: &str| !sName.contains('@') && !setOwned.contains(sName) && setRunning.contains(sName) && foptionaliReadUtcMicroseconds(sStarted).is_some_and(|iStarted| iStarted - I_UNIX_EPOCH_MICROSECONDS <= iUnixNow - I_IDLE_MICROSECONDS);
    dictHeld.iter().filter(|(_, (sName, sStarted))| fbIsIdle(sName, sStarted)).map(|(iPid, (sName, _))| fjsonDescribeItem((S_IDLE, "possibly", "stop"), json!({"sRegistryName": sName, "iPid": iPid}),
        format!("The keep-alive for '{sName}' (caffeinate {iPid}) is held although no vaibify window holds that container; the container is running, so the next claim of it adopts the keep-alive."), "Remove it if nobody is going to claim the container.", sName, false)).collect()
}

/// List the containers of vaibify's own tests that do not run. Others are not vaibify's business.
pub(crate) fn flistDescribeStoppedContainers(listContainers: &[Value], setListed: &BTreeSet<String>) -> Vec<Value> {
    listContainers.iter().filter_map(|jsonContainer| {
        let sName = jsonContainer["sName"].as_str()?;
        if jsonContainer["sStatus"].as_str()? == "running" || setListed.contains(sName) { return None; }
        let (sGrade, sReason) = if jsonContainer["dictLabels"].get(S_TEST_LABEL).is_some() { ("proven", "it carries vaibify's test-lane label") }
            else if SA_TEST_NAMES.iter().any(|sStart| sName.starts_with(sStart)) { ("possibly", "its name is one vaibify's test lanes use") }
            else { return None };
        Some(fjsonDescribeItem(("untrackedStoppedContainer", sGrade, "remove"), json!({"sContainerId": jsonContainer["sContainerId"]}),
            format!("Stopped container '{sName}' is not in the registry, and {sReason}."), "Remove it; its volumes are kept.", sName, false))
    }).collect()
}

/// List the saved downloads, as `savedDownloads` describes them. An interrupted one can be resumed,
/// so it is never garbage: only the user deletes it. `listOwners` are the projects that wait for a
/// download, and `setActive` those that are being converted in this window; theirs are not left over.
pub(crate) fn flistDescribeInterrupted(listDownloads: &[Value], listOwners: &[Value], setActive: &BTreeSet<String>) -> Vec<Value> {
    let dictOwners: BTreeMap<&str, &str> = listOwners.iter().filter_map(|jsonOwner| Some((jsonOwner["sAcquisitionId"].as_str()?, jsonOwner["sHostName"].as_str()?))).collect();
    listDownloads.iter().filter_map(|jsonDownload| {
        let optionalsOwner = dictOwners.get(jsonDownload["sAcquisitionId"].as_str()?).copied();
        if jsonDownload["sState"] == "live" && optionalsOwner.is_some_and(|sOwner| setActive.contains(sOwner)) { return None; }
        Some(fjsonDescribeDownload(jsonDownload, optionalsOwner))
    }).collect()
}

fn fjsonDescribeDownload(jsonDownload: &Value, optionalsOwner: Option<&str>) -> Value {
    let (jsonIdentity, jsonState) = (json!({"sAcquisitionId": jsonDownload["sAcquisitionId"]}), &jsonDownload["dictSidecar"]);
    let fsMegabytes = |jsonBytes: &Value| format!("{:.0} MB", jsonBytes.as_f64().unwrap_or(0.0) / 1e6);
    let mut sBytes = fsMegabytes(&jsonDownload["iBytesOnDisk"]);
    if jsonState["iExpectedBytes"].as_i64().is_some_and(|iBytes| iBytes != 0) { sBytes += &format!(" of {}", fsMegabytes(&jsonState["iExpectedBytes"])); }
    match jsonDownload["sState"].as_str().unwrap_or("") {
        "live" => fjsonDescribeItem((S_DOWNLOAD, "unknown", "none"), jsonIdentity, format!("A download of an author's environment ({sBytes}) is held by a live download in another vaibify window or terminal."), "Nothing to do: it is still downloading, or being loaded.", "", false),
        "legacy" => fjsonDescribeItem((S_DOWNLOAD, "possibly", "deletePartial"), jsonIdentity, format!("Scratch directory '{}' ({sBytes}) was left by an older vaibify; it cannot be resumed and may still be in use by an older vaibify.", jsonDownload["sAcquisitionId"].as_str().unwrap_or("")), "Delete only if no vaibify is running.", "", true),
        "unusable" => fjsonDescribeItem((S_DOWNLOAD, "proven", "deletePartial"), jsonIdentity, format!("A download of an author's environment ({sBytes}) could not be resumed: its record is missing or unreadable."), "Delete it; the next download starts from zero.", "", false),
        "interrupted" => fjsonDescribeResumable(jsonIdentity, jsonState, optionalsOwner, &sBytes),
        _ => fjsonDescribeItem((S_DOWNLOAD, "unknown", "none"), jsonIdentity, format!("vaibify could not tell the state of a download of an author's environment ({sBytes})."), "Rescan.", "", false),
    }
}

fn fjsonDescribeResumable(jsonIdentity: Value, jsonState: &Value, optionalsOwner: Option<&str>, sBytes: &str) -> Value {
    let fsRead = |jsonSource: &Value, sField: &str| jsonSource[sField].as_str().unwrap_or("").to_owned();
    let jsonPurpose = &jsonState["dictPurpose"];
    let sHost = optionalsOwner.filter(|sOwner| !sOwner.is_empty()).map_or_else(|| fsRead(jsonPurpose, "sHostName"), str::to_owned);
    let sPurpose = match jsonPurpose["sKind"].as_str() {
        Some("containerize") if !sHost.is_empty() => format!("containerizing '{sHost}'"),
        Some("reproduction") => "reproducing a published project".into(),
        _ => "an earlier download".into(),
    };
    let sStopped = Some(fsRead(jsonState, "sLastByteIso")).filter(|sTime| !sTime.is_empty()).unwrap_or_else(|| fsRead(jsonState, "sStartedIso"));
    let sStopped = if sStopped.is_empty() { sStopped } else { format!("; the last byte arrived {sStopped}") };
    let sResume = if optionalsOwner.is_some() { "Resume it from the project's tile, or " } else { "Reproducing the same project again resumes it, or " };
    let mut jsonItem = fjsonDescribeItem((S_DOWNLOAD, "proven", "deletePartial"), jsonIdentity, format!("A download of the author's environment for {sPurpose} was interrupted at {sBytes}{sStopped}."), &format!("{sResume}Delete to throw the bytes away."), "", true);
    if optionalsOwner.is_some() { jsonItem["dictResume"] = json!({"sHostName": sHost}); }
    jsonItem
}

/// Sum up the last scan for the sign on the page. `sFailure` is why the scan failed, if it did.
pub(crate) fn fjsonSummarizeLeftovers(listItems: &[Value], sScanned: &str, bScanning: bool, sFailure: &str, bCleanupFailed: bool) -> Value {
    let sTitle = if bCleanupFailed { "A cleanup could not run; click to review.".to_owned() }
        else if !sFailure.is_empty() { "The scan for leftover processes and files failed; click to review.".to_owned() }
        else { format!("{} leftover processes or files; click to review.", listItems.len()) };
    json!({"iCount": listItems.len(), "iProvenCount": listItems.iter().filter(|jsonItem| jsonItem["sTier"] == "proven").count(), "sScannedIso": sScanned, "sGlyphTitle": sTitle,
        "bReaperFailed": bCleanupFailed, "bScanError": !sFailure.is_empty(), "bScanning": bScanning})
}

#[cfg(test)]
mod tests {
    use super::*;

    const S_TABLE: &str = "@@ clock 1700000000 100 4096 90 91\n1 0 1 1 0 S 5 10 0 init\n50 0 50 50 34816 S 1000 256 1000 bash\n51 50 50 50 34816 R 1100 256 1000 claude\n52 50 50 50 34816 Z 1100 999 1000 codex\n60 0 60 60 34817 S 2000 256 1000 sh\n70 0 70 70 0 S 1 1 0 cron\n90 0 90 90 34818 S 1 1 0 python3\nshort line\n7 0 7 7 7\n61 0 x 61 34817 S 1 1 0 bad\n";

    fn fsaOf(saWords: &[&str]) -> Vec<String> { saWords.iter().map(|sWord| (*sWord).to_owned()).collect() }

    #[test]
    fn fnReadTheProcessesOfAContainer() {
        let recordTable = frecordReadProcesses(S_TABLE).unwrap();
        assert_eq!(recordTable.listRows.len(), 7);
        assert_eq!(recordTable.flistFindSessions().iter().map(|recordRow| recordRow.iPid).collect::<Vec<_>>(), [50, 60]);
        assert!(recordTable.fbHolds(50, 1000) && !recordTable.fbHolds(50, 1001) && !recordTable.fbHolds(5, 1000));
        for sBad in ["", "50 0 50 50 1 S 1 1 0 bash", "@@ clock 1 2 3 4", "@@ clock 1 x 3 4 5"] { assert!(frecordReadProcesses(sBad).is_err(), "{sBad}"); }
    }

    #[test]
    fn fnNameOnlySessionsThatVaibifyDidNotOpen() {
        let recordTable = frecordReadProcesses(S_TABLE).unwrap();
        let flistOf = |recordKnown: &SessionKnowledge, saTerminals: &[&str]| flistDescribeContainer("web", "id", Some(&recordTable), Some(true), Some(&fsaOf(saTerminals)), Some(recordKnown));
        let mut recordKnown = SessionKnowledge::default();
        let listItems = flistOf(&recordKnown, &["a", "b"]);
        assert_eq!(listItems.iter().map(|jsonItem| (jsonItem["dictIdentity"]["iLeaderPid"].as_i64().unwrap(), jsonItem["bConfirmRequired"] == true, jsonItem["sAction"].as_str().unwrap())).collect::<Vec<_>>(), [(50, true, "terminate"), (60, false, "terminate")]);
        // The agent that has ended is not named, and its memory does not count.
        assert!(listItems[0]["sEvidence"].as_str().unwrap().starts_with("Interactive session 50 (bash) in container 'web', started 2023-11-14T22:13:30+00:00, 2 process(es), 2 MB, user 1000.") && listItems[0]["sEvidence"].as_str().unwrap().contains("AI agent (claude)"), "{listItems:?}");
        recordKnown.setSessions.insert(50);
        recordKnown.setExecs.insert("a".into());
        assert_eq!(flistOf(&recordKnown, &["a", "b"]).len(), 1);
        // Docker knows of another session: nobody can say which one is meant.
        let listUnsure = flistOf(&recordKnown, &["a", "b", "c"]);
        assert_eq!((listUnsure.len(), listUnsure[0]["sAction"].as_str(), listUnsure[0]["dictIdentity"]["sScope"].as_str()), (1, Some("none"), Some("attribution")));
        recordKnown.setCommandSessions.insert(60);
        assert!(flistOf(&recordKnown, &["a", "b"]).is_empty());
        for (recordState, iItems) in [(SessionKnowledge { bEnding: true, ..Default::default() }, 0), (SessionKnowledge { bOpening: true, ..Default::default() }, 0), (SessionKnowledge { bOtherWindow: true, ..Default::default() }, 1)] {
            let listItems = flistOf(&recordState, &["a", "b"]);
            assert!(listItems.len() == iItems && listItems.iter().all(|jsonItem| jsonItem["sAction"] == "none"), "{listItems:?}");
        }
    }

    #[test]
    fn fnSayWhatCouldNotBeRead() {
        let recordTable = frecordReadProcesses(S_TABLE).unwrap();
        let recordKnown = SessionKnowledge { listUnsettled: vec![("op2".into(), "terminal".into()), ("op1".into(), "helper".into())], ..Default::default() };
        let listItems = flistDescribeContainer("web", "id", Some(&recordTable), Some(false), None, Some(&recordKnown));
        assert_eq!(listItems.iter().map(|jsonItem| (jsonItem["sCategory"].as_str().unwrap(), jsonItem["sTier"].as_str().unwrap())).collect::<Vec<_>>(), [("quarantinedRecord", "proven"), ("quarantinedRecord", "proven"), ("containerWithoutInit", "proven"), ("untrackedSession", "unknown")]);
        assert!(listItems[0]["sEvidence"].as_str().unwrap().contains("helper record (op1)") && listItems[2]["sEvidence"].as_str().unwrap().contains("1 zombie"));
        assert_eq!(flistDescribeContainer("web", "id", None, None, Some(&[]), Some(&SessionKnowledge::default()))[0]["sTier"], "unknown");
        assert_eq!((fjsonDescribeSilentDocker(true)["dictIdentity"]["sScope"].as_str(), fjsonDescribeSilentDocker(false)["dictIdentity"]["sScope"].as_str()), (Some("listing"), Some("daemon")));
        assert_eq!(flistDescribeKeepAlives(None, Some(&BTreeSet::new()), Some(&BTreeMap::new()))[0]["sTier"], "unknown");
    }

    #[test]
    fn fnOfferNothingWithoutTheRecords() {
        // Everything here is in use. Only the records say so, and they could not be read.
        let recordTable = frecordReadProcesses(S_TABLE).unwrap();
        let recordAwake = AwakeProcess { iPid: 5, iParent: 1, sCommand: "caffeinate -s".into(), optionaliStart: Some(1_700_000_000_000_000) };
        let dictStarted = BTreeMap::from([(5, ("web".to_owned(), "2023-11-14T22:13:20+00:00".to_owned()))]);
        let (listFound, setRunning) = ([recordAwake], BTreeSet::from(["web".to_owned()]));
        for listItems in [flistDescribeContainer("web", "id", Some(&recordTable), Some(true), Some(&fsaOf(&["a", "b"])), None), flistDescribeKeepAlives(Some(&listFound), None, Some(&dictStarted)),
            flistDescribeKeepAlives(Some(&listFound), Some(&BTreeSet::new()), None), flistDescribeIdleKeepAlives(&dictStarted, None, &setRunning, 1_800_000_000_000_000)] {
            assert!(listItems.len() == 1 && listItems[0]["sTier"] == "unknown" && listItems[0]["sAction"] == "none", "{listItems:?}");
        }
        assert!(flistDescribeStoppedContainers(&[json!({"sName": "a", "dictLabels": {S_TEST_LABEL: ""}})], &BTreeSet::new()).is_empty());
        assert_eq!(flistDescribeInterrupted(&[json!({"sAcquisitionId": "a", "sState": "new"})], &[], &BTreeSet::new())[0]["sAction"], "none");
    }

    #[test]
    fn fnProveAKeepAliveByItsStart() {
        let frecordProcess = |iPid: i64, sCommand: &str, iParent: i64, optionaliStart: Option<i64>| AwakeProcess { iPid, iParent, sCommand: sCommand.into(), optionaliStart };
        let iStart = 1_700_000_000_000_000;
        let dictStarted = BTreeMap::from([(5, ("web".to_owned(), "2023-11-14T22:13:20+00:00".to_owned())), (6, ("web".to_owned(), "damaged".to_owned()))]);
        let fsGrade = |recordProcess: AwakeProcess| flistDescribeKeepAlives(Some(&[recordProcess]), Some(&BTreeSet::from([9])), Some(&dictStarted)).first().map_or("not listed".to_owned(), |jsonItem| jsonItem["sTier"].as_str().unwrap().to_owned());
        for (recordProcess, sGrade) in [(frecordProcess(5, "caffeinate -i", 7, Some(iStart + 2_000_000)), "proven"), (frecordProcess(5, "caffeinate -i", 7, Some(iStart + 2_000_001)), "not listed"), (frecordProcess(5, "caffeinate -s", 1, None), "possibly"),
            (frecordProcess(6, "caffeinate -i", 7, Some(iStart)), "not listed"), (frecordProcess(8, "caffeinate -s", 1, Some(iStart)), "possibly"), (frecordProcess(8, "caffeinate -s", 7, Some(iStart)), "not listed"), (frecordProcess(9, "caffeinate -s", 1, Some(iStart)), "not listed")] {
            let sCase = format!("{} {:?}", recordProcess.iPid, recordProcess.optionaliStart);
            assert_eq!(fsGrade(recordProcess), sGrade, "{sCase}");
        }
        let fsNamed = |iStart: i64| flistDescribeKeepAlives(Some(&[frecordProcess(8, "caffeinate -s", 1, Some(iStart))]), Some(&BTreeSet::new()), Some(&dictStarted))[0]["sItemId"].clone();
        assert_eq!(fsNamed(iStart), fsNamed(iStart + 1_000_000));
    }

    #[test]
    fn fnListWhatNobodyHoldsNow() {
        let fsAt = |iMinute: i64| format!("2026-01-01T00:{iMinute:02}:00+00:00");
        let dictHeld = BTreeMap::from([(1, ("idle", 10)), (2, ("fresh", 11)), (3, ("owned", 0)), (4, ("stopped", 0)), (5, ("idle@work", 0))]).into_iter().map(|(iPid, (sName, iMinute))| (iPid, (sName.to_owned(), fsAt(iMinute)))).collect();
        let setRunning = BTreeSet::from(["idle", "fresh", "owned", "idle@work"].map(str::to_owned));
        let iUnixNow = foptionaliReadUtcMicroseconds(&fsAt(20)).unwrap() - I_UNIX_EPOCH_MICROSECONDS;
        let listItems = flistDescribeIdleKeepAlives(&dictHeld, Some(&BTreeSet::from(["owned".to_owned()])), &setRunning, iUnixNow);
        assert_eq!(listItems.iter().map(|jsonItem| jsonItem["dictIdentity"]["iPid"].as_i64().unwrap()).collect::<Vec<_>>(), [1]);
        let fjsonContainer = |sName: &str, sStatus: &str, sLabel: &str| json!({"sName": sName, "sStatus": sStatus, "sContainerId": sName, "dictLabels": {sLabel: ""}});
        let listContainers = [fjsonContainer("a", "exited", S_TEST_LABEL), fjsonContainer("b", "running", S_TEST_LABEL), fjsonContainer("listed", "exited", S_TEST_LABEL), fjsonContainer("vaibifyNetProbe1", "exited", "x"), fjsonContainer("mine", "exited", "x")];
        let listStopped = flistDescribeStoppedContainers(&listContainers, &BTreeSet::from(["listed".to_owned()]));
        assert_eq!(listStopped.iter().map(|jsonItem| (jsonItem["sContainerName"].as_str().unwrap(), jsonItem["sTier"].as_str().unwrap())).collect::<Vec<_>>(), [("a", "proven"), ("vaibifyNetProbe1", "possibly")]);
    }

    #[test]
    fn fnOfferNoRunningDownloadForDeletion() {
        let fjsonDownload = |sName: &str, sState: &str| json!({"sAcquisitionId": sName, "sState": sState, "iBytesOnDisk": 2_500_000, "dictSidecar": {"iExpectedBytes": 9_000_000, "sStartedIso": "then", "dictPurpose": {"sKind": "containerize", "sHostName": "old"}}});
        let listDownloads = [fjsonDownload("a", "live"), fjsonDownload("b", "live"), fjsonDownload("c", "interrupted"), fjsonDownload("d", "interrupted"), fjsonDownload("tmp1", "legacy"), fjsonDownload("e", "unusable")];
        let listOwners = [json!({"sAcquisitionId": "a", "sHostName": "one"}), json!({"sAcquisitionId": "b", "sHostName": "two"}), json!({"sAcquisitionId": "c", "sHostName": "three"})];
        let listItems = flistDescribeInterrupted(&listDownloads, &listOwners, &BTreeSet::from(["one".to_owned()]));
        assert_eq!(listItems.iter().map(|jsonItem| (jsonItem["dictIdentity"]["sAcquisitionId"].as_str().unwrap(), jsonItem["sAction"].as_str().unwrap(), jsonItem["bConfirmRequired"] == true)).collect::<Vec<_>>(),
            [("b", "none", false), ("c", "deletePartial", true), ("d", "deletePartial", true), ("tmp1", "deletePartial", true), ("e", "deletePartial", false)]);
        assert_eq!((&listItems[1]["dictResume"], listItems[2].get("dictResume")), (&json!({"sHostName": "three"}), None));
        assert!(listItems[2]["sEvidence"].as_str().unwrap().contains("containerizing 'old' was interrupted at 2 MB of 9 MB; the last byte arrived then."), "{}", listItems[2]);
        let jsonSummary = fjsonSummarizeLeftovers(&listItems, "now", false, "", false);
        assert_eq!((jsonSummary["iCount"].as_i64(), jsonSummary["iProvenCount"].as_i64(), jsonSummary["sGlyphTitle"].as_str()), (Some(5), Some(3), Some("5 leftover processes or files; click to review.")));
        assert_eq!((fjsonSummarizeLeftovers(&[], "", false, "why", true)["sGlyphTitle"].as_str(), fjsonSummarizeLeftovers(&[], "", false, "why", false)["bScanError"].as_bool()), (Some("A cleanup could not run; click to review."), Some(true)));
    }
}
