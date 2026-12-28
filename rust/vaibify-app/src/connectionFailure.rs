//! What to say when Docker does not answer, or when a file cannot be copied out of a container.
#![forbid(unsafe_code)]

use std::collections::BTreeSet;
use vaibify_domain::pythonWhitespace::fbIsPythonWhitespace;
use crate::containerFailure::{fbIsDaemonUnavailable, fbIsDiskFull, fsDescribeColimaCommand, ftDescribeFullDisk, ftDescribePermissionFailure, ftDescribeUnavailableDaemon, ftDescribeUnknownRuntime, DockerRuntime};

const S_HIDDEN_PATH: &str = "<host path>";

fn fbHasAny(sText: &str, saParts: &[&str]) -> bool { saParts.iter().any(|sPart| sText.contains(*sPart)) }

/// Give advice and a command for an error of a connection to Docker.
pub(crate) fn ftDiagnoseConnection(sError: &str, bOnLinux: bool, recordRuntime: DockerRuntime<'_>) -> (String, String) {
    let sLower = sError.to_lowercase();
    if fbIsDiskFull(&sLower) { return ftDescribeFullDisk(recordRuntime, "The Docker daemon's disk is full."); }
    if sLower.contains("in use by instance") {
        let DockerRuntime::Colima { sProfile } = recordRuntime else { return ftDescribeUnknownRuntime(); };
        return ("Colima's VM lock is stale, likely from an unclean shutdown. Force-stop and restart it.".into(),
            format!("{} --force && {}", fsDescribeColimaCommand("stop", sProfile), fsDescribeColimaCommand("start", sProfile)));
    }
    if fbIsDaemonUnavailable(&sLower) { return ftDescribeUnavailableDaemon(recordRuntime); }
    // A connection that finds no socket names neither the socket nor Docker, so it is looked for
    // before a missing program.
    let bNoFile = fbHasAny(&sLower, &["filenotfounderror", "[errno 2]"]);
    if bNoFile && fbHasAny(&sLower, &["error while fetching server api version", "connection aborted"]) {
        return match recordRuntime {
            DockerRuntime::Unknown => (concat!(
                "No Docker socket exists at the endpoint vaibify resolved. Compare the active endpoint the command below prints with the one vaibify used: ",
                "if they match, the daemon is stopped; if they differ, vaibify inherited a different Docker context than your shell.",
            ).into(), "docker context ls".into()),
            _ => ftDescribeUnavailableDaemon(recordRuntime),
        };
    }
    // Something was not found, but only the word "docker" says that it was Docker's own program.
    if sLower.contains("docker") && !sLower.contains(".sock") && (bNoFile || sLower.contains("no such file or directory")) {
        let (sInstall, sCommand) = if bOnLinux { ("Install Docker Engine for your distribution.", "sudo apt-get install -y docker.io") } else { ("Install Docker Desktop or Colima.", "brew install colima docker") };
        return (format!("The 'docker' command was not found on PATH. {sInstall}"), sCommand.into());
    }
    if sLower.contains("permission denied") { return ftDescribePermissionFailure(recordRuntime); }
    ("Docker is not reachable. Verify that your Docker runtime is running and that 'docker info' succeeds.".into(), "docker info".into())
}

/// Explain why a file could not be copied out of a container. Every folder of this computer that
/// the container mounts is hidden before the text is cut, since a cut path would not be found.
pub(crate) fn fsExplainArchiveFailure(sWhat: &str, sPath: &str, sError: &str, saMissingSecrets: &[&str], saHostSources: &[&str]) -> String {
    let mut saSources: Vec<&str> = saHostSources.iter().copied().filter(|sSource| !sSource.is_empty()).collect::<BTreeSet<&str>>().into_iter().collect();
    saSources.sort_by_key(|sSource| std::cmp::Reverse(sSource.chars().count()));
    let sHidden = saSources.into_iter().fold(sError.to_string(), |sText, sSource| sText.replace(sSource, S_HIDDEN_PATH));
    if saMissingSecrets.is_empty() { return format!("Cannot read {sWhat} from container: {sPath}: {sHidden}"); }
    let sQuoted: String = sHidden.split(|sOne| fbIsPythonWhitespace(u32::from(sOne))).filter(|sWord| !sWord.is_empty()).collect::<Vec<&str>>().join(" ").chars().take(240).collect();
    format!(concat!(
        "Cannot read {sPath} from the container. A file it mounts from this computer is missing ({sMissing}), which is the likely cause: ",
        "on some Docker runtimes a missing mount source stops every copy out of a container. Use Restart Container in vaibify ",
        "(or `vaibify stop && vaibify start`), which starts a new container with a fresh copy; `docker restart` reuses the missing file. (Docker said: {sQuoted})",
    ), sPath = sPath, sMissing = saMissingSecrets.join(", "), sQuoted = sQuoted)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnNameTheRightTrouble() {
        const RECORD_COLIMA: DockerRuntime<'static> = DockerRuntime::Colima { sProfile: "gpu" };
        for (sError, recordRuntime, sHint, sCommand) in [
            ("no space left; permission denied", DockerRuntime::Unknown, "The Docker daemon's disk is full.", "docker builder prune"),
            ("disk In Use By instance x", RECORD_COLIMA, "Colima's VM lock is stale", "colima stop --profile gpu --force && colima start --profile gpu"),
            ("disk in use by instance x", DockerRuntime::LinuxRootful, "vaibify could not identify", "docker context ls"),
            ("Cannot connect to the Docker daemon", RECORD_COLIMA, "The Colima virtual machine is not running.", "colima start --profile gpu"),
            ("Connection aborted: FileNotFoundError(2) docker", DockerRuntime::Unknown, "No Docker socket exists", "docker context ls"),
            ("Connection aborted: [Errno 2]", DockerRuntime::LinuxRootless, "The rootless Docker daemon is not running.", "systemctl --user start docker"),
            ("[Errno 2] No such file or directory: 'docker'", DockerRuntime::Unknown, "The 'docker' command was not found on PATH. Install Docker Engine", "sudo apt-get install -y docker.io"),
            ("no such file or directory: /var/run/docker.sock", DockerRuntime::Unknown, "Docker is not reachable.", "docker info"),
            ("FileNotFoundError: x", DockerRuntime::Unknown, "Docker is not reachable.", "docker info"),
            ("Permission denied", DockerRuntime::LinuxRootful, "Docker socket permission was denied. Add your user", "sudo usermod -aG docker $USER"),
        ] {
            let (sFound, sFoundCommand) = ftDiagnoseConnection(sError, true, recordRuntime);
            assert!(sFound.starts_with(sHint), "{sError}: {sFound}");
            assert_eq!(sFoundCommand, sCommand, "{sError}");
        }
        assert_eq!(ftDiagnoseConnection("docker: no such file or directory", false, DockerRuntime::Unknown).1, "brew install colima docker");
    }

    #[test]
    fn fnHideTheFoldersOfThisComputer() {
        assert_eq!(fsExplainArchiveFailure("file", "/w/a", "no /h/me/x and /h/me", &[], &["", "/h/me", "/h/me/x"]), format!("Cannot read file from container: /w/a: no {S_HIDDEN_PATH} and {S_HIDDEN_PATH}"));
        let sError = format!("{}  /h/me/secret", "a".repeat(230));
        let sFound = fsExplainArchiveFailure("file", "/w/a", &sError, &["/run/one", "/run/two"], &["/h/me/secret"]);
        assert!(sFound.contains("is missing (/run/one, /run/two), which") && !sFound.contains("/h"), "{sFound}");
        assert!(sFound.ends_with(&format!("(Docker said: {} {})", "a".repeat(230), &S_HIDDEN_PATH[..9])));
    }
}
