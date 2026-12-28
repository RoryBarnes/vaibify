//! Why the build of an image failed, in words for the user: what happened, whose fault it is, what
//! is still safe, and what to do next. Docker's own words always come along as evidence.
#![forbid(unsafe_code)]

use serde_json::{json, Value};
use vaibify_domain::pythonWhitespace::fbIsPythonWhitespace;
use crate::containerFailure::{fbIsDiskFull, fsDescribeColimaCommand, ftDescribeFullDisk, ftDescribeUnknownRuntime, DockerRuntime};
use crate::imageDeposit::fsTrim;
use crate::levelThreeBlockers::flistSplitLines;
use crate::pythonCharacters::fbIsPythonWordCharacter;

const LIST_FAILURE_WORDS: [&str; 26] = [
    "this build stopped on purpose", "e: ", "error", "could not resolve", "temporary failure resolving", "failed to fetch", "no space left", "enospc", "errno 28",
    "pull access denied", "not found", "unable to locate package", "no matching distribution", "could not find a version", "did not complete successfully",
    "returned a non-zero code", "permission denied", "connection refused", "timed out", "requires buildkit", "failed to parse platform", "toomanyrequests",
    "pull rate limit", "tls handshake", "tls or network failure", "failed building wheel",
];
const LIST_COMPILE_WORDS: [&str; 4] = ["gcc: error:", "error: invalid command 'bdist_wheel'", "failed building wheel for", "error: command '"];
const LIST_NETWORK_WORDS: [&str; 8] = ["could not resolve", "temporary failure resolving", "failed to fetch", "timed out", "tls handshake", "ssleoferror", "error:0a00010b", "tls or network failure"];
const LIST_BASE_IMAGE_WORDS: [&str; 3] = ["pull access denied", "manifest unknown", "not found: manifest"];

fn fsSkipSpaces(sText: &str) -> &str { sText.trim_start_matches(|sOne| fbIsPythonWhitespace(u32::from(sOne))) }

fn fbStartsWithSpace(sText: &str) -> bool { fsSkipSpaces(sText).len() < sText.len() }

fn flistSplitWords(sText: &str) -> Vec<&str> { sText.split(|sOne| fbIsPythonWhitespace(u32::from(sOne))).filter(|sWord| !sWord.is_empty()).collect() }

fn fbHoldsAny(sText: &str, listWords: &[&str]) -> bool { listWords.iter().any(|sWord| sText.contains(sWord)) }

/// Take the digits from the start of a text. Nothing means that it does not start with one.
fn foptionalsSkipDigits(sText: &str) -> Option<&str> {
    let sRest = sText.trim_start_matches(|sOne| matches!(sOne, '0'..='9'));
    (sRest.len() < sText.len()).then_some(sRest)
}

/// Take away the number of the step and the time that Docker writes before a line.
fn fsDropLineNumber(sLine: &str) -> &str {
    let Some(sAfterStep) = sLine.strip_prefix('#').and_then(foptionalsSkipDigits).filter(|sRest| fbStartsWithSpace(sRest)) else { return sLine };
    let sWords = fsSkipSpaces(sAfterStep);
    let optionalsAfterTime = foptionalsSkipDigits(sWords).and_then(|sRest| sRest.strip_prefix('.')).and_then(foptionalsSkipDigits).filter(|sRest| fbStartsWithSpace(sRest));
    optionalsAfterTime.map_or(sWords, fsSkipSpaces)
}

/// Choose the last lines that say why the build failed. Docker ends by repeating the step that
/// failed, and those lines say nothing.
fn flistChooseDecisiveLines(sOutput: &str, iLimit: usize) -> Vec<&str> {
    let mut saChosen: Vec<&str> = Vec::new();
    for sRawLine in flistSplitLines(sOutput) {
        let sLine = fsTrim(fsDropLineNumber(sRawLine));
        let bRepeatsStep = sLine.contains(">>>") || foptionalsSkipDigits(fsSkipSpaces(sRawLine)).is_some_and(|sRest| fsSkipSpaces(sRest).starts_with('|'));
        if bRepeatsStep || sLine.chars().all(|sOne| matches!(sOne, '-' | '=')) || saChosen.contains(&sLine) { continue; }
        let sLower = sLine.to_lowercase();
        if fbHoldsAny(&sLower, &LIST_FAILURE_WORDS) || sLower.contains("killed") { saChosen.push(sLine); }
    }
    saChosen.split_off(saChosen.len().saturating_sub(iLimit))
}

/// Report whether a step was killed, which is what happens when Docker has no memory left.
fn fbWasKilled(sText: &str) -> bool {
    let sLower = sText.to_lowercase();
    let fbHoldsStatus = |sStatus: &str| sLower.match_indices(sStatus).any(|(iStart, _)| !sLower[iStart + sStatus.len()..].chars().next().is_some_and(|sOne| fbIsPythonWordCharacter(u32::from(sOne))));
    fbHoldsStatus("exit 137") || fbHoldsStatus("exit code: 137") || fbHoldsAny(&sLower, &["killed signal 9", "signal: killed"])
}

fn fjsonDiagnoseKilled(recordRuntime: DockerRuntime<'_>) -> Value {
    let (sRemedy, sCommand) = match recordRuntime {
        DockerRuntime::Colima { sProfile } => ("Give the Colima virtual machine more memory. It must be stopped first, and every container it hosts stops with it.".to_string(), format!("{} && {} --memory 8", fsDescribeColimaCommand("stop", sProfile), fsDescribeColimaCommand("start", sProfile))),
        DockerRuntime::Desktop { .. } => ("Raise the memory limit in Docker Desktop: Settings -> Resources -> Memory. There is no command-line equivalent.".into(), String::new()),
        DockerRuntime::LinuxRootful | DockerRuntime::LinuxRootless => ("This daemon runs directly on the host, so it has as much memory as the host does. Lower the project's memory cap in vaibify.yml instead, or add host RAM.".into(), String::new()),
        DockerRuntime::Unknown => ftDescribeUnknownRuntime(),
    };
    json!({"sHint":format!("A build step was killed (exit 137), which is what the kernel does to a process when the Docker daemon runs out of memory. {sRemedy}"), "sCommand":sCommand, "sBranch":"out-of-memory"})
}

/// Name the server in an address. One that cannot be read is not repeated, because it may hold
/// a password.
fn fsNameServer(sAddress: &str) -> String {
    let sServer = sAddress.split_once("//").map_or("", |(_, sRest)| sRest.split(['/', '?', '#']).next().unwrap_or_default());
    let sHost = sServer.rsplit('@').next().unwrap_or_default().split(':').next().unwrap_or_default().to_lowercase();
    if sHost.is_empty() || sHost.contains(['[', ']']) { "an address that cannot be read".into() } else { sHost }
}

/// Read a line in which apt says that a server answered with an error: the server, the status and
/// its reason.
fn foptionaltReadArchiveAnswer(sLine: &str) -> Option<(String, &str, String)> {
    let sLower = sLine.to_ascii_lowercase();
    sLower.match_indices("failed to fetch").find_map(|(iStart, sFound)| {
        let sRest = &sLine[iStart + sFound.len()..];
        let sAddress = Some(sRest).filter(|sText| fbStartsWithSpace(sText)).and_then(|sText| flistSplitWords(sText).first().copied())?;
        let sAfter = &fsSkipSpaces(sRest)[sAddress.len()..];
        let sAfter = fsSkipSpaces(sAfter);
        let sStatus = sAfter.get(..3).filter(|sStatus| sStatus.bytes().all(|iByte| iByte.is_ascii_digit()))?;
        let sReason = Some(&sAfter[3..]).filter(|sText| fbStartsWithSpace(sText))?.split('[').next().unwrap_or_default();
        let saWords: Vec<&str> = std::iter::once(sStatus).chain(flistSplitWords(sReason)).collect();
        Some((fsNameServer(sAddress), sStatus, saWords.join(" ")))
    })
}

/// Tell a server that is broken from an address that does not exist. Neither is a fault of the
/// network here.
fn foptionaljsonDiagnoseArchive(saLines: &[&str]) -> Option<Value> {
    let listAnswers: Vec<(String, &str, String)> = saLines.iter().filter_map(|sLine| foptionaltReadArchiveAnswer(sLine)).collect();
    if let Some((sHost, _, sStatusText)) = listAnswers.iter().find(|tAnswer| tAnswer.1.starts_with('5')) {
        return Some(json!({"sHint":format!("The package archive at {sHost} was reached and refused part of what the build asked for (HTTP {sStatusText}), so the fault is that service's: nothing on this computer, its network or this project will fix it. Rebuild later, when {sHost} serves it again; an image this project already has is untouched and still starts."), "sCommand":"", "bOfferDiagnosis":false, "sBranch":"archive-unavailable", "sHost":sHost}));
    }
    let (sHost, _, sStatusText) = listAnswers.iter().find(|tAnswer| matches!(tAnswer.1, "404" | "410"))?;
    Some(json!({"sHint":format!("The package archive at {sHost} was reached and answered that it has no such file (HTTP {sStatusText}), so this is not a network failure: the address in Docker's words below does not exist on that server. The address comes from vaibify's own Dockerfile, so update vaibify, then rebuild; if it still fails, report it with this output."), "sCommand":"", "sBranch":"archive-file-missing", "sHost":sHost}))
}

/// Find the Python package that pip did not find, or give an empty name.
fn fsFindMissingPackage(sOutput: &str) -> &str {
    let iterStarts = ["No matching distribution found for ", "Could not find a version that satisfies the requirement "].into_iter()
        .flat_map(|sWords| sOutput.match_indices(sWords).map(|(iStart, sFound)| iStart + sFound.len()));
    let optionalsRest = iterStarts.filter(|iStart| !sOutput[*iStart..].is_empty() && !fbStartsWithSpace(&sOutput[*iStart..])).min().map(|iStart| &sOutput[iStart..]);
    optionalsRest.and_then(|sRest| flistSplitWords(sRest).first().copied()).unwrap_or_default().trim_matches(['\'', '"'])
}

/// Recognize the cause in the output of the build. A full disk and a killed step come first,
/// because a step then fails in any way and blames something else.
fn foptionaljsonDiagnose(sOutput: &str, sError: &str, recordRuntime: DockerRuntime<'_>) -> Option<Value> {
    let saLines = flistChooseDecisiveLines(sOutput, 200);
    let sLower = saLines.join("\n").to_lowercase();
    if fbIsDiskFull(&sLower) {
        let (sHint, sCommand) = ftDescribeFullDisk(recordRuntime, "The Docker daemon's disk is full, so the failing step could not write; whatever else that step printed follows from that.");
        return Some(json!({"sHint":sHint, "sCommand":sCommand, "sBranch":"disk-full"}));
    }
    if fbWasKilled(sError) || fbWasKilled(&sLower) { return Some(fjsonDiagnoseKilled(recordRuntime)); }
    if sLower.contains("requires buildkit") || sLower.contains("failed to parse platform : \"\"") {
        return Some(json!({"sHint":"This Dockerfile needs docker buildx (BuildKit), and the build ran on Docker's legacy builder, which cannot build it. Install buildx, then build again.", "sCommand":"vaibify setup-docker", "sBranch":"buildx-missing"}));
    }
    if let Some(jsonFound) = foptionaljsonDiagnoseArchive(&saLines) { return Some(jsonFound); }
    if fbHoldsAny(&sLower, &["toomanyrequests", "pull rate limit"]) {
        return Some(json!({"sHint":"Docker Hub refused to send the base image because this address has used up its pull allowance for now. Wait a few hours, run `docker login` (a free account has a higher allowance), or set baseImage in vaibify.yml to a mirror.", "sCommand":"docker login", "bOfferDiagnosis":false, "sBranch":"registry-rate-limit", "sHost":"registry-1.docker.io"}));
    }
    if fbHoldsAny(&sLower, &["this build stopped on purpose", "toolchain"]) {
        return Some(json!({"sHint":"vaibify's pinned compiler toolchain could not be installed from Ubuntu's archive snapshot. This is vaibify's own pin, not your project's packages: either the pin list and the snapshot date in vaibify's Dockerfile disagree, snapshot.ubuntu.com could not be reached, or the daemon's architecture has no pin list (amd64 and arm64 do). Update vaibify, or report the build output, which lists what the archive offers. In a vaibify checkout: python tools/checkToolchainEpoch.py --verify", "sCommand":"", "sBranch":"toolchain"}));
    }
    if sLower.contains("unable to locate package") {
        return Some(json!({"sHint":"A name under systemPackages in vaibify.yml is not a package Ubuntu's archive knows. Fix the name, then rebuild.", "sCommand":"", "sBranch":"system-package-unknown"}));
    }
    if fbHoldsAny(&sLower, &["no matching distribution", "could not find a version"]) {
        let sPackage = fsFindMissingPackage(sOutput);
        let sHint = if sPackage.is_empty() { "A name or version under pythonPackages in vaibify.yml does not exist on the package index. Fix it, then rebuild.".to_string() }
            else { format!("'{sPackage}' under pythonPackages in vaibify.yml does not exist on the package index, or no release of it matches. Fix the name or version in vaibify.yml, then rebuild.") };
        return Some(json!({"sHint":sHint, "sCommand":"", "sBranch":"python-package-unknown", "sRequirement":sPackage}));
    }
    if fbHoldsAny(&sLower, &LIST_COMPILE_WORDS) {
        return Some(json!({"sHint":"A package under pythonPackages in vaibify.yml had no prebuilt wheel for this platform, and compiling it from source failed (--prefer-binary is already applied). Pin a version that ships a wheel, or add the system library it needs to systemPackages, then rebuild.", "sCommand":"", "sBranch":"python-package-build"}));
    }
    if fbHoldsAny(&sLower, &LIST_NETWORK_WORDS) {
        return Some(json!({"sHint":"The build could not reach the package archives from inside Docker: name resolution or the network failed in the daemon, not on this machine. Check the daemon's network with a diagnosis; on Colima a restart usually clears a stale resolver.", "sCommand":"vaibify doctor", "sBranch":"network"}));
    }
    fbHoldsAny(&sLower, &LIST_BASE_IMAGE_WORDS).then(|| json!({"sHint":"The base image the build starts from could not be pulled. Check the baseImage in vaibify.yml and that this machine can reach the registry.", "sCommand":"", "sBranch":"base-image-unavailable"}))
}

/// Explain the failure in full, with Docker's own words. Without a recognized cause they are the
/// whole explanation.
fn fsExplainFailure(sProject: &str, sOutput: &str, sError: &str, jsonDiagnosis: &Value) -> String {
    let saDecisive = flistChooseDecisiveLines(sOutput, 3);
    let sEvidence: String = if saDecisive.is_empty() { flistSplitWords(sError).join(" ").chars().take(240).collect() } else { saDecisive.join(" | ") };
    let Some(sHint) = jsonDiagnosis["sHint"].as_str() else { return format!("Build of '{sProject}' failed: {sEvidence}") };
    let sCommand = jsonDiagnosis["sCommand"].as_str().filter(|sCommand| !sCommand.is_empty()).map_or(String::new(), |sCommand| format!(" Command: {sCommand}"));
    format!("Build of '{sProject}' failed. {sHint}{sCommand} (Docker said: {sEvidence})")
}

/// Say in one sentence what stopped the build.
fn fsWriteHeadline(jsonDiagnosis: &Value, sNoun: &str) -> String {
    let sReason = match jsonDiagnosis["sBranch"].as_str().unwrap_or_default() {
        "buildx-missing" => return format!("This {sNoun} needs Docker's buildx plugin, which this computer doesn't have."),
        "toolchain" => return format!("The {sNoun} stopped while installing vaibify's own pinned compilers. This is vaibify's problem, not your project's."),
        "archive-unavailable" => {
            let sHost = jsonDiagnosis["sHost"].as_str().unwrap_or_default();
            if sHost == "ubuntu.com" || sHost.ends_with(".ubuntu.com") { "because Ubuntu's package server was temporarily unavailable.".into() } else { format!("because the package server at {sHost} was temporarily unavailable.") }
        }
        "python-package-unknown" => {
            let sPackage = jsonDiagnosis["sRequirement"].as_str().unwrap_or_default();
            format!("because PyPI has no {} matching vaibify.yml.", if sPackage.is_empty() { "a package".into() } else { format!("'{sPackage}'") })
        }
        "system-package-unknown" => "because vaibify.yml names a system package Ubuntu doesn't have.".into(),
        "python-package-build" => "because a Python package in vaibify.yml could not be compiled on this platform.".into(),
        "disk-full" => "because Docker ran out of disk space.".into(),
        "out-of-memory" => "because Docker ran out of memory.".into(),
        "archive-file-missing" => "because Ubuntu's package archive no longer has a file the build asked for.".into(),
        "registry-rate-limit" => "because Docker Hub has limited how many images this computer may download for now.".into(),
        "network" => "because Docker couldn't download what it needed.".into(),
        "base-image-unavailable" => "because the base image in vaibify.yml couldn't be downloaded.".into(),
        _ => "for a reason vaibify doesn't recognize.".to_string(),
    };
    format!("The {sNoun} stopped {sReason}")
}

/// Choose what the user can do: the kind of step, its words and its command.
fn ftChooseNextStep(jsonDiagnosis: &Value, sProject: &str) -> (&'static str, &'static str, String) {
    let sOwnCommand = jsonDiagnosis["sCommand"].as_str().unwrap_or_default().to_string();
    match jsonDiagnosis["sBranch"].as_str().unwrap_or_default() {
        "archive-unavailable" | "registry-rate-limit" => ("try-again-later", "Try again", format!("vaibify build --project {sProject}")),
        "system-package-unknown" | "python-package-unknown" | "python-package-build" => ("fix-the-file", "Fix vaibify.yml, then try again.", String::new()),
        "disk-full" => ("fix-this-computer", "Free space for Docker, then try again.", sOwnCommand),
        "out-of-memory" => ("fix-this-computer", "Give Docker more memory, then try again.", sOwnCommand),
        "buildx-missing" => ("fix-this-computer", "Install Docker's buildx plugin, then try again.", sOwnCommand),
        "toolchain" | "archive-file-missing" => ("update-vaibify", "Update vaibify, then try again. If it still fails, report it with the details below.", "pip install --upgrade vaibify".into()),
        _ => ("diagnose", "Run a diagnosis", "vaibify doctor".into()),
    }
}

/// Say what the failed build left as it was. A fact that nobody could measure is null, and then
/// nothing is claimed.
fn fsDescribeSafety(jsonFacts: &Value) -> &'static str {
    let tFacts = (jsonFacts["bContainerRunning"].as_bool(), jsonFacts["bPreviousImagePresent"].as_bool(), jsonFacts["bWorkspaceVolumePresent"].as_bool());
    let (Some(bRunning), Some(bImage), Some(bVolume)) = tFacts else { return "vaibify could not check the container after the failure." };
    match (bImage, bRunning, bVolume) {
        (false, _, true) => "Your files are untouched. There is no earlier image to fall back on yet.",
        (false, _, false) => "There is no earlier image to fall back on yet.",
        (true, true, true) => "Nothing changed: your container is still running on its previous image, and your files are untouched.",
        (true, true, false) => "Nothing changed: your container is still running on its previous image.",
        (true, false, true) => "Your files are untouched and your previous image is unchanged. Start the container to keep working on it.",
        (true, false, false) => "Your previous image is unchanged. Start the container to keep working on it.",
    }
}

/// Describe a failed build once for every place that shows it. `bRefused` means that vaibify
/// itself refused to build without buildx, and `sError` is then its own explanation.
pub(crate) fn fjsonDescribeFailedBuild(sProject: &str, sError: &str, bRefused: bool, sOutput: &str, jsonFacts: &Value, tTimes: (&str, &str), recordRuntime: DockerRuntime<'_>) -> Value {
    let jsonFound = foptionaljsonDiagnose(sOutput, sError, recordRuntime).unwrap_or(Value::Null);
    let sDetails = if bRefused { sError.to_string() } else { fsExplainFailure(sProject, sOutput, sError, &jsonFound) };
    let bOfferDiagnosis = jsonFound["bOfferDiagnosis"] != false;
    let jsonDiagnosis = if bRefused { json!({"sCommand":"vaibify setup-docker", "sBranch":"buildx-missing"}) } else { jsonFound };
    let (sKind, sNextAction, sCommand) = ftChooseNextStep(&jsonDiagnosis, sProject);
    json!({
        "sKind":sKind, "sNextAction":sNextAction, "sCommand":sCommand, "sDetails":sDetails, "bOfferDiagnosis":bOfferDiagnosis,
        "sHeadline":fsWriteHeadline(&jsonDiagnosis, if jsonFacts["bPreviousImagePresent"] == true { "rebuild" } else { "build" }),
        "sSafety":fsDescribeSafety(jsonFacts), "sAttemptedIso":tTimes.0, "sFinishedIso":tTimes.1,
        "sHost":jsonDiagnosis["sHost"].as_str().unwrap_or_default(), "sProjectName":sProject,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fjsonDescribe(sOutput: &str, sError: &str) -> Value { fjsonDescribeFailedBuild("P", sError, false, sOutput, &json!({}), ("a", "b"), DockerRuntime::Colima { sProfile: "gpu" }) }

    #[test]
    fn fnChooseTheLinesThatSayWhy() {
        let sOutput = "#12 3.45 E: broken\n#12 3.45 E: broken\n#7 ERROR: x\n#8 12 error y\nall is well\n----\n  12 | >>> RUN error\n 13 |  RUN error\n>>> error\n#x error z\nKilled\r\n";
        assert_eq!(flistChooseDecisiveLines(sOutput, 9), ["E: broken", "ERROR: x", "12 error y", "#x error z", "Killed"]);
        assert_eq!(flistChooseDecisiveLines(sOutput, 2), ["#x error z", "Killed"]);
    }

    #[test]
    fn fnBlameTheRightCause() {
        for (sOutput, sError, sKind, sCommand) in [
            ("E: Unable to locate package x\nwrite: no space left on device", "", "fix-this-computer", "docker builder prune"),
            ("error: exit code: 137", "", "fix-this-computer", "colima stop --profile gpu && colima start --profile gpu --memory 8"),
            ("", "exit 137", "fix-this-computer", "colima stop --profile gpu && colima start --profile gpu --memory 8"),
            ("error: exit code: 1371", "", "diagnose", "vaibify doctor"),
            ("the --mount option requires BuildKit", "", "fix-this-computer", "vaibify setup-docker"),
            ("E: Failed to fetch https://a.b/c  404  Not Found [IP: 1]\nE: Failed to fetch http://u:p@S.ubuntu.com:80/x  503  Service Unavailable [IP: 1]", "", "try-again-later", "vaibify build --project P"),
            ("E: Failed to fetch https://a.b/c  404  Not Found [IP: 1]\nE: Unable to locate package x", "", "update-vaibify", "pip install --upgrade vaibify"),
            ("E: Failed to fetch https://a.b/c  Could not resolve", "", "diagnose", "vaibify doctor"),
            ("error: toomanyrequests: slow down", "", "try-again-later", "vaibify build --project P"),
            ("error: the toolchain\nE: Unable to locate package x", "", "update-vaibify", "pip install --upgrade vaibify"),
            ("E: Unable to locate package x", "", "fix-the-file", ""),
            ("ERROR: Failed building wheel for x", "", "fix-the-file", ""),
            ("nothing known", "", "diagnose", "vaibify doctor"),
        ] {
            let jsonFound = fjsonDescribe(sOutput, sError);
            assert_eq!((&jsonFound["sKind"], &jsonFound["sCommand"]), (&json!(sKind), &json!(sCommand)), "{sOutput}");
        }
    }

    #[test]
    fn fnNameTheServerWithoutItsPassword() {
        let jsonFound = fjsonDescribe("E: Failed to fetch http://u:secret@S.ubuntu.com:80/x  503  Service   Unavailable [IP: 1]", "");
        assert_eq!((&jsonFound["sHost"], &jsonFound["bOfferDiagnosis"], &jsonFound["sHeadline"]), (&json!("s.ubuntu.com"), &json!(false), &json!("The build stopped because Ubuntu's package server was temporarily unavailable.")));
        assert!(jsonFound["sDetails"].as_str().unwrap().contains("(HTTP 503 Service Unavailable)"));
        for sAddress in ["no-address:secret", "http://u:secret@[x", "http:///secret"] { assert_eq!(fsNameServer(sAddress), "an address that cannot be read", "{sAddress}"); }
    }

    #[test]
    fn fnNameTheMissingPackage() {
        for (sOutput, sExpected) in [("ERROR: Could not find a version that satisfies the requirement matplolib (from versions: none)\nERROR: No matching distribution found for other", "matplolib"), ("No matching distribution found for 'a==1'\n", "a==1"), ("No matching distribution found for \nNo matching distribution found for b", "b"), ("No matching distribution found for", "")] { assert_eq!(fsFindMissingPackage(sOutput), sExpected, "{sOutput}"); }
        assert_eq!(fjsonDescribe("ERROR: No matching distribution found for x\n", "")["sHeadline"], "The build stopped because PyPI has no 'x' matching vaibify.yml.");
    }

    #[test]
    fn fnClaimSafetyOnlyFromFacts() {
        assert_eq!(fsDescribeSafety(&json!({"bContainerRunning":true, "bPreviousImagePresent":true})), "vaibify could not check the container after the failure.");
        for (bRunning, bImage, bVolume, sWords) in [(true, true, true, "still running on its previous image, and your files are untouched"), (true, true, false, "still running on its previous image."), (false, true, true, "Your files are untouched and"), (false, true, false, "Your previous image is unchanged"), (false, false, true, "Your files are untouched. There"), (true, false, false, "There is no earlier image")] {
            assert!(fsDescribeSafety(&json!({"bContainerRunning":bRunning, "bPreviousImagePresent":bImage, "bWorkspaceVolumePresent":bVolume})).contains(sWords), "{sWords}");
        }
    }

    #[test]
    fn fnKeepDockersOwnWords() {
        assert_eq!(fjsonDescribe("strange error\n", "x")["sDetails"], "Build of 'P' failed: strange error");
        assert_eq!(fjsonDescribe("", " a \n b ")["sDetails"], "Build of 'P' failed: a b");
        let jsonFound = fjsonDescribeFailedBuild("P", "Install buildx.", true, "", &json!({"bPreviousImagePresent":true}), ("a", "b"), DockerRuntime::Unknown);
        assert_eq!((&jsonFound["sDetails"], &jsonFound["sCommand"], &jsonFound["sHeadline"]), (&json!("Install buildx."), &json!("vaibify setup-docker"), &json!("This rebuild needs Docker's buildx plugin, which this computer doesn't have.")));
    }
}
