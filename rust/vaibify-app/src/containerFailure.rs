//! User-facing launch failures with preclassified runtime and display-safe inputs.
#![forbid(unsafe_code)]

use crate::pythonCharacters::{fbIsPythonWordCharacter, foptionaliReadDecimalDigit};
use vaibify_domain::pythonWhitespace::fbIsPythonWhitespace;

#[derive(Clone, Copy)]
pub(crate) enum DockerRuntime<'a> {
    Unknown,
    Colima { sProfile: &'a str },
    Desktop { bMacOs: bool },
    LinuxRootless,
    LinuxRootful,
}

pub(crate) enum StartFailure<'a> {
    Cancelled,
    Launch { sDisplayMessage: &'a str, sExceptionName: &'a str },
}

pub(crate) fn fbIsDiskFull(sLower: &str) -> bool {
    // Python's case-insensitive search also matches the long s.
    let sFolded = sLower.replace('ſ', "s");
    if sFolded.contains("no space left") { return true; }
    if sFolded.match_indices("enospc").any(|(iStart, sMatch)| {
        !sFolded[..iStart].chars().next_back().map(u32::from).is_some_and(fbIsPythonWordCharacter)
            && !sFolded[iStart + sMatch.len()..].chars().next().map(u32::from).is_some_and(fbIsPythonWordCharacter)
    }) { return true; }
    ["errno", "os error"].iter().any(|sPrefix| sFolded.match_indices(*sPrefix).any(|(iStart, sMatch)| {
        sFolded[iStart + sMatch.len()..].trim_start_matches(' ').strip_prefix("28")
            .is_some_and(|sRest| !sRest.chars().next().map(u32::from).is_some_and(fbIsPythonWordCharacter))
    }))
}

fn foptionalsFindAllocatedPort(sLower: &str) -> Option<&str> {
    for (iStart, _) in sLower.char_indices() {
        let Some(sFollowing) = ["0.0.0.0", "127.0.0.1", "[::]", ":"].iter()
            .find_map(|sPrefix| sLower[iStart..].strip_prefix(*sPrefix)) else { continue; };
        let mut iBytes = 0;
        let mut iDigits = 0;
        for sCharacter in sFollowing.chars().take(5) {
            if foptionaliReadDecimalDigit(sCharacter as u32).is_none() { break; }
            iBytes += sCharacter.len_utf8();
            iDigits += 1;
        }
        if iDigits >= 2 && !sFollowing[iBytes..].chars().next().map(u32::from).is_some_and(fbIsPythonWordCharacter) {
            return Some(&sFollowing[..iBytes]);
        }
    }
    None
}

pub(crate) fn fsDescribeColimaCommand(sVerb: &str, sProfile: &str) -> String {
    match sProfile {
        "" | "default" => format!("colima {sVerb}"),
        _ => format!("colima {sVerb} --profile {sProfile}"),
    }
}

pub(crate) fn ftDescribeUnknownRuntime() -> (String, String) {
    (concat!(
        "vaibify could not identify which Docker runtime this host uses, ",
        "so it will not guess at the command that manages it. Find out ",
        "which one is active first -- the command below lists every ",
        "context and marks the current one.",
    ).into(), "docker context ls".into())
}

pub(crate) fn ftDescribeUnavailableDaemon(recordRuntime: DockerRuntime<'_>) -> (String, String) {
    match recordRuntime {
        DockerRuntime::Colima { sProfile } => ("The Colima virtual machine is not running.".into(),
            fsDescribeColimaCommand("start", sProfile)),
        DockerRuntime::Desktop { bMacOs: true } => (concat!(
            "Docker Desktop is not running. Start it and wait for ",
            "the whale icon to stop animating.",
        ).into(), "open -a Docker".into()),
        DockerRuntime::Desktop { bMacOs: false } => (concat!(
            "Docker Desktop is not running. Start it from your ",
            "application launcher, or through its user service.",
        ).into(), "systemctl --user start docker-desktop".into()),
        DockerRuntime::LinuxRootless => (concat!(
            "The rootless Docker daemon is not running. Start it as ",
            "your own user -- `sudo` would start the rootful daemon, ",
            "which your Docker context does not point at.",
        ).into(), "systemctl --user start docker".into()),
        DockerRuntime::LinuxRootful => ("The system Docker daemon is not running.".into(),
            "sudo systemctl start docker".into()),
        DockerRuntime::Unknown => ftDescribeUnknownRuntime(),
    }
}

pub(crate) fn ftDescribePermissionFailure(recordRuntime: DockerRuntime<'_>) -> (String, String) {
    let (sHint, sCommand) = match recordRuntime {
        DockerRuntime::LinuxRootful => return (concat!(
            "Docker socket permission was denied. Add your ",
            "user to the 'docker' group and re-login.",
        ).into(), "sudo usermod -aG docker $USER".into()),
        DockerRuntime::Colima { sProfile } => (concat!(
            "Restart the Colima virtual machine. Every container it ",
            "hosts stops with it.",
        ).into(), fsDescribeColimaCommand("restart", sProfile)),
        DockerRuntime::Desktop { .. } => (concat!(
            "Restart Docker Desktop from its menu (Troubleshoot -> ",
            "Restart). Every container it hosts stops with it.",
        ).into(), String::new()),
        DockerRuntime::LinuxRootless => ("Restart the rootless daemon. Every container it hosts stops with it.".into(),
            "systemctl --user restart docker".into()),
        DockerRuntime::Unknown => ftDescribeUnknownRuntime(),
    };
    (format!("Docker socket permission was denied, so the socket is not owned the way this host expects. {sHint}"), sCommand)
}

pub(crate) fn ftDescribeFullDisk(recordRuntime: DockerRuntime<'_>, sCause: &str) -> (String, String) {
    let mut sHint = String::from(sCause);
    sHint.push_str(concat!(
        " `docker system df` shows what holds it. ",
        "Reclaim the build cache first -- it is usually the largest ",
        "reclaimable thing and no envelope pins it. Then `docker ",
        "image prune` for dangling layers. Do NOT run `docker system ",
        "prune -a`: it removes every image without a running ",
        "container, which on this machine includes the image your ",
        "project's environment snapshot pins by digest. If that is not enough",
    ));
    match recordRuntime {
        DockerRuntime::Unknown => sHint.push_str(", enlarge the daemon's disk."),
        DockerRuntime::Desktop { .. } => sHint.push_str(concat!(
            ": Raise the disk image size in Docker Desktop: Settings -> ",
            "Resources -> Virtual disk limit.",
        )),
        DockerRuntime::LinuxRootful | DockerRuntime::LinuxRootless => sHint.push_str(concat!(
            ": This daemon stores images on the host filesystem, so its ",
            "headroom is the host's. Free space on the filesystem ",
            "holding Docker's data root. (docker info --format '{{.DockerRootDir}}')",
        )),
        DockerRuntime::Colima { sProfile } => {
            sHint.push_str(concat!(
                ": Restart Colima asking for a larger disk. Current Colima ",
                "versions grow the virtual machine's disk in place when ",
                "the configured size increases; if yours does not, the ",
                "size will simply be unchanged and nothing is lost. Only ",
                "then consider recreating the VM -- which DESTROYS every ",
                "image and volume in it, so deposit or push anything you need first.",
            ));
            sHint.push_str(&format!(" ({} && {} --disk 100)",
                fsDescribeColimaCommand("stop", sProfile), fsDescribeColimaCommand("start", sProfile)));
        }
    }
    (sHint, "docker builder prune".into())
}

fn ftDescribeBusyPort(sLower: &str) -> (String, String) {
    let (sWhich, sCommand) = match foptionalsFindAllocatedPort(sLower) {
        Some(sPort) => (format!("port {sPort}"), format!("lsof -nP -iTCP:{sPort} -sTCP:LISTEN")),
        None => (String::from("a port this container publishes"), String::new()),
    };
    (format!(concat!(
        "Another program on this machine is already listening on ",
        "{sWhich}. Stop that program, or change the port in the ",
        "project's settings (⚙ on its tile), then start again.",
    ), sWhich = sWhich), sCommand)
}

pub(crate) fn fbIsDaemonUnavailable(sLower: &str) -> bool {
    (sLower.contains("cannot connect") && (sLower.contains("daemon") || sLower.contains("docker.sock")))
        || (sLower.contains("connection refused") && sLower.contains("docker"))
        || sLower.contains("is the docker daemon running")
}

fn foptionaltDiagnoseFailure(sName: &str, sLower: &str, recordRuntime: DockerRuntime<'_>) -> Option<(String, String)> {
    if fbIsDiskFull(sLower) { return Some(ftDescribeFullDisk(recordRuntime, "The Docker daemon's disk is full.")); }
    if ["unable to find image", "pull access denied", "repository does not exist", "no such image"]
        .iter().any(|sPhrase| sLower.contains(*sPhrase)) {
        return Some((format!(concat!(
            "The image for '{sName}' has not been built yet, so ",
            "there is nothing to start. Click its tile to build it, or ",
            "choose Rebuild from its ⋮ menu.",
        ), sName = sName), format!("vaibify build -p {sName}")));
    }
    if sLower.contains("port is already allocated") || sLower.contains("address already in use") {
        return Some(ftDescribeBusyPort(sLower));
    }
    if sLower.contains("is already in use by container") {
        return Some((format!(concat!(
            "A container named '{sName}' already exists from an ",
            "earlier start, so a new one cannot be created under that ",
            "name. Remove the old one, then start again.",
        ), sName = sName), format!("docker rm -f {sName}")));
    }
    if sLower.contains("bind source path does not exist") || sLower.contains("invalid mount config") {
        return Some((concat!(
            "A directory this container mounts from this machine no ",
            "longer exists. Restore it, or remove that entry from the ",
            "project's bind mounts, then start again.",
        ).into(), String::new()));
    }
    if fbIsDaemonUnavailable(sLower) {
        return Some(ftDescribeUnavailableDaemon(recordRuntime));
    }
    sLower.contains("permission denied").then(|| ftDescribePermissionFailure(recordRuntime))
}

pub(crate) fn fsExplainContainerOperationFailure(
    sOperation: &str, sName: &str, sDisplayMessage: &str, recordRuntime: DockerRuntime<'_>,
) -> String {
    let sRaw: String = sDisplayMessage.split(|sCharacter| fbIsPythonWhitespace(sCharacter as u32))
        .filter(|sWord| !sWord.is_empty()).collect::<Vec<_>>().join(" ").chars().take(240).collect();
    let Some((sHint, sCommand)) = foptionaltDiagnoseFailure(sName, &sRaw.to_lowercase(), recordRuntime)
    else { return format!("{sOperation} of '{sName}' failed: {sRaw}"); };
    let sAction = if sCommand.is_empty() { String::new() } else { format!(" Command: {sCommand}") };
    format!("{sOperation} of '{sName}' failed. {sHint}{sAction} (Docker said: {sRaw})")
}

/// The quarantine instruction is appended after the Start explanation's 600-character limit.
pub(crate) fn fsExplainStartFailure(
    sName: &str, recordFailure: StartFailure<'_>, recordRuntime: DockerRuntime<'_>, optionalsUncertainty: Option<&str>,
) -> String {
    let sMessage = match recordFailure {
        StartFailure::Cancelled => String::from("The start was cancelled."),
        StartFailure::Launch { sDisplayMessage, sExceptionName } => {
            let sTrimmed = sDisplayMessage.trim_matches(|sCharacter| fbIsPythonWhitespace(sCharacter as u32));
            let sReason = if sTrimmed.is_empty() { sExceptionName } else { sTrimmed };
            let sBounded: String = sReason.chars().take(400).collect();
            fsExplainContainerOperationFailure("Start", sName, &sBounded, recordRuntime).chars().take(600).collect()
        }
    };
    match optionalsUncertainty {
        Some(sDetail) => format!("{sMessage} The container could not be proven clean ({sDetail}), so it is quarantined; run 'vaibify reconcile' before starting it again."),
        None => sMessage,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn frecordLaunchFailure(sDisplayMessage: &str) -> StartFailure<'_> {
        StartFailure::Launch { sDisplayMessage, sExceptionName: "RuntimeError" }
    }

    #[test]
    fn fnPreserveUnknownStartTextAndCancellation() {
        assert_eq!(fsExplainStartFailure("fixture", frecordLaunchFailure("\u{1c}a\u{a0} \tb\r\n"), DockerRuntime::Unknown, None),
            "Start of 'fixture' failed: a b");
        assert_eq!(fsExplainStartFailure("fixture", frecordLaunchFailure("  \u{1f}"), DockerRuntime::Unknown, None),
            "Start of 'fixture' failed: RuntimeError");
        assert_eq!(fsExplainStartFailure("fixture", StartFailure::Cancelled, DockerRuntime::Unknown, None),
            "The start was cancelled.");
        assert_eq!(fsExplainStartFailure("fixture", StartFailure::Cancelled, DockerRuntime::Unknown, Some("exit unknown")),
            "The start was cancelled. The container could not be proven clean (exit unknown), so it is quarantined; run 'vaibify reconcile' before starting it again.");
    }

    #[test]
    fn fnBoundStartEvidenceInCharactersBeforeDiagnosisAndAfterTranslation() {
        let sLong = format!(" a{}no such image", " ".repeat(399));
        assert_eq!(fsExplainStartFailure("fixture", frecordLaunchFailure(&sLong), DockerRuntime::Unknown, None),
            "Start of 'fixture' failed: a");
        let sPrefix = "α".repeat(240);
        let sLong = format!("{sPrefix}no such image");
        assert_eq!(fsExplainStartFailure("fixture", frecordLaunchFailure(&sLong), DockerRuntime::Unknown, None),
            format!("Start of 'fixture' failed: {sPrefix}"));
        let recordRuntime = DockerRuntime::Colima { sProfile: "fixture" };
        let sLong = fsExplainStartFailure("fixture", frecordLaunchFailure("ENOSPC"), recordRuntime, Some("unresolved"));
        let (sExplanation, sInstruction) = sLong.split_once(" The container could not be proven clean ").unwrap();
        assert_eq!(sExplanation.chars().count(), 600);
        assert_eq!(sInstruction, "(unresolved), so it is quarantined; run 'vaibify reconcile' before starting it again.");
    }

    #[test]
    fn fnPreferDiskEvidenceToAnImageOrPermissionError() {
        for sDisk in ["ENOSPC", "[Errno 28]", "(os error 28)", "errno28!", "No Space Left", "ENOſPC",
            "ENOSPC\u{345}", "errno28\u{345}", "\u{345}ENOSPC"] {
            let sError = format!("unable to find image: Permission denied: {sDisk}");
            let sReply = fsExplainContainerOperationFailure("Start", "fixture", &sError, DockerRuntime::Unknown);
            assert!(sReply.starts_with("Start of 'fixture' failed. The Docker daemon's disk is full."));
            assert!(sReply.ends_with(&format!("Command: docker builder prune (Docker said: {sError})")));
        }
        for sNear in ["_enospc", "enospc1", "enospcé", "errno 280", "errno28errno", "os error 28_"] {
            assert!(!fbIsDiskFull(sNear));
        }
    }

    #[test]
    fn fnKeepTheFirstCompleteAllocatedPortAndOriginalDigits() {
        for (sError, optionalsPort) in [
            ("127.0.0.1:00080", Some("00080")), ("[::]443", Some("443")), ("0.0.0.012", Some("12")),
            (":9 :123456 :22a :٣４ :8080", Some("٣４")), (":33é :44² :55_", None),
            (":80\u{345}", Some("80")), (":\u{10D41}2", Some("\u{10D41}2")),
        ] {
            assert_eq!(foptionalsFindAllocatedPort(sError), optionalsPort);
        }
        let sRaw = "address already in use :80; invalid mount config";
        let sResult = fsExplainContainerOperationFailure("Start", "fixture", sRaw, DockerRuntime::Unknown);
        assert_eq!(sResult, format!(concat!(
            "Start of 'fixture' failed. Another program on this machine is already listening on port 80. ",
            "Stop that program, or change the port in the project's settings (⚙ on its tile), then start again. ",
            "Command: lsof -nP -iTCP:80 -sTCP:LISTEN (Docker said: {})",
        ), sRaw));
    }

    #[test]
    fn fnRetainOperationDiagnosisPrecedence() {
        for (sRaw, sExpected) in [
            ("Pull access denied; port is already allocated", "The image for 'fixture' has not been built yet"),
            ("is already in use by container; invalid mount config", "A container named 'fixture' already exists"),
            ("Bind source path does not exist; permission denied", "A directory this container mounts"),
            ("cannot connect to daemon; permission denied", "The system Docker daemon is not running."),
        ] {
            let sResult = fsExplainContainerOperationFailure("Start", "fixture", sRaw, DockerRuntime::LinuxRootful);
            assert!(sResult.starts_with(&format!("Start of 'fixture' failed. {sExpected}")));
            assert!(sResult.ends_with(&format!("(Docker said: {sRaw})")));
        }
    }

    #[test]
    fn fnSelectRuntimeSpecificAdviceWithoutGuessingTheDaemon() {
        for (recordRuntime, sExpected) in [
            (DockerRuntime::Unknown, "docker context ls"),
            (DockerRuntime::Desktop { bMacOs: true }, "open -a Docker"),
            (DockerRuntime::Desktop { bMacOs: false }, "systemctl --user start docker-desktop"),
            (DockerRuntime::Colima { sProfile: "default" }, "colima start"),
            (DockerRuntime::Colima { sProfile: "alternate" }, "colima start --profile alternate"),
            (DockerRuntime::LinuxRootful, "sudo systemctl start docker"),
            (DockerRuntime::LinuxRootless, "systemctl --user start docker"),
        ] {
            let sMessage = fsExplainContainerOperationFailure("Start", "fixture", "Docker connection refused", recordRuntime);
            assert!(sMessage.ends_with(&format!("Command: {sExpected} (Docker said: Docker connection refused)")));
        }
        let sMessage = fsExplainContainerOperationFailure("Start", "fixture", "Permission denied", DockerRuntime::LinuxRootless);
        assert!(sMessage.ends_with("Command: systemctl --user restart docker (Docker said: Permission denied)"));
        assert!(!sMessage.contains("group"));
    }
}
