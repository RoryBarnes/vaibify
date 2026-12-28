//! Advice and a command for each trouble with Docker's runtime. The right command depends on the
//! runtime, and a wrong one is worse than none: it can start a second daemon, or look for a
//! service that this computer does not have. A runtime that was not identified is never guessed.
//! Nothing here suggests `docker system prune -a`, which removes the images of stopped projects.
#![forbid(unsafe_code)]

use crate::containerFailure::DockerRuntime;

/// Name a command for the profile that is in use. Without it, the command would act on another
/// virtual machine.
fn fsDescribeColimaCommand(sVerb: &str, sProfile: &str) -> String {
    match sProfile {
        "" | "default" => format!("colima {sVerb}"),
        _ => format!("colima {sVerb} --profile {sProfile}"),
    }
}

/// Stop Colima's machine and start it again with another setting.
fn fsDescribeColimaRestart(sProfile: &str, sStopOption: &str, sStartOption: &str) -> String {
    format!("{}{sStopOption} && {}{sStartOption}", fsDescribeColimaCommand("stop", sProfile), fsDescribeColimaCommand("start", sProfile))
}

pub(crate) fn ftDescribeUnknownRuntime() -> (String, String) {
    (concat!(
        "vaibify could not identify which Docker runtime this host uses, so it will not guess at the command that manages it. ",
        "Find out which one is active first -- the command below lists every context and marks the current one.",
    ).into(), "docker context ls".into())
}

pub(crate) fn ftDescribeUnavailableDaemon(recordRuntime: DockerRuntime<'_>) -> (String, String) {
    match recordRuntime {
        DockerRuntime::Colima { sProfile } => ("The Colima virtual machine is not running.".into(), fsDescribeColimaCommand("start", sProfile)),
        DockerRuntime::Desktop { bMacOs: true } => ("Docker Desktop is not running. Start it and wait for the whale icon to stop animating.".into(), "open -a Docker".into()),
        DockerRuntime::Desktop { bMacOs: false } => ("Docker Desktop is not running. Start it from your application launcher, or through its user service.".into(),
            "systemctl --user start docker-desktop".into()),
        DockerRuntime::LinuxRootless => (concat!(
            "The rootless Docker daemon is not running. Start it as your own user -- `sudo` would start the rootful daemon, ",
            "which your Docker context does not point at.",
        ).into(), "systemctl --user start docker".into()),
        DockerRuntime::LinuxRootful => ("The system Docker daemon is not running.".into(), "sudo systemctl start docker".into()),
        DockerRuntime::Unknown => ftDescribeUnknownRuntime(),
    }
}

pub(crate) fn ftDescribeRestart(recordRuntime: DockerRuntime<'_>) -> (String, String) {
    match recordRuntime {
        DockerRuntime::Colima { sProfile } => ("Restart the Colima virtual machine. Every container it hosts stops with it.".into(), fsDescribeColimaCommand("restart", sProfile)),
        DockerRuntime::Desktop { .. } => ("Restart Docker Desktop from its menu (Troubleshoot -> Restart). Every container it hosts stops with it.".into(), String::new()),
        DockerRuntime::LinuxRootless => ("Restart the rootless daemon. Every container it hosts stops with it.".into(), "systemctl --user restart docker".into()),
        DockerRuntime::LinuxRootful => ("Restart the system daemon. Every container it hosts stops with it.".into(), "sudo systemctl restart docker".into()),
        DockerRuntime::Unknown => ftDescribeUnknownRuntime(),
    }
}

/// Say how to free Docker's disk. The same words hold for every runtime.
pub(crate) fn ftDescribeReclaimedDisk() -> (String, String) {
    (concat!(
        "Reclaim the build cache first -- it is usually the largest reclaimable thing and no envelope pins it. ",
        "Then `docker image prune` for dangling layers. Do NOT run `docker system prune -a`: it removes every image without a running ",
        "container, which on this machine includes the image your project's environment snapshot pins by digest.",
    ).into(), "docker builder prune".into())
}

pub(crate) fn ftDescribeMoreMemory(recordRuntime: DockerRuntime<'_>) -> (String, String) {
    match recordRuntime {
        DockerRuntime::Colima { sProfile } => ("Give the Colima virtual machine more memory. It must be stopped first, and every container it hosts stops with it.".into(),
            fsDescribeColimaRestart(sProfile, "", " --memory 8")),
        DockerRuntime::Desktop { .. } => ("Raise the memory limit in Docker Desktop: Settings -> Resources -> Memory. There is no command-line equivalent.".into(), String::new()),
        DockerRuntime::LinuxRootful | DockerRuntime::LinuxRootless => (concat!(
            "This daemon runs directly on the host, so it has as much memory as the host does. ",
            "Lower the project's memory cap in vaibify.yml instead, or add host RAM.",
        ).into(), String::new()),
        DockerRuntime::Unknown => ftDescribeUnknownRuntime(),
    }
}

pub(crate) fn ftDescribeLargerDisk(recordRuntime: DockerRuntime<'_>) -> (String, String) {
    match recordRuntime {
        DockerRuntime::Colima { sProfile } => (concat!(
            "Restart Colima asking for a larger disk. Current Colima versions grow the virtual machine's disk in place when the configured size increases; ",
            "if yours does not, the size will simply be unchanged and nothing is lost. Only then consider recreating the VM -- which DESTROYS every ",
            "image and volume in it, so deposit or push anything you need first.",
        ).into(), fsDescribeColimaRestart(sProfile, "", " --disk 100")),
        DockerRuntime::Desktop { .. } => ("Raise the disk image size in Docker Desktop: Settings -> Resources -> Virtual disk limit.".into(), String::new()),
        DockerRuntime::LinuxRootful | DockerRuntime::LinuxRootless => (concat!(
            "This daemon stores images on the host filesystem, so its headroom is the host's. Free space on the filesystem holding Docker's data root.",
        ).into(), "docker info --format '{{.DockerRootDir}}'".into()),
        DockerRuntime::Unknown => ftDescribeUnknownRuntime(),
    }
}

/// Say what to do when the user's own disk is full. No Docker command frees it, and one that
/// deletes Docker's machine would destroy every image without helping.
pub(crate) fn fsDescribeFullHostDisk() -> &'static str {
    concat!(
        "This is space on your own machine's filesystem, not inside the Docker virtual machine, so no Docker command frees it. ",
        "Remove files you no longer need, or free space on the volume holding your home directory.",
    )
}

pub(crate) fn ftDescribeStaleLock(recordRuntime: DockerRuntime<'_>) -> (String, String) {
    let DockerRuntime::Colima { sProfile } = recordRuntime else { return ftDescribeUnknownRuntime(); };
    ("Colima's VM lock is stale, likely from an unclean shutdown. Force-stop and restart it.".into(), fsDescribeColimaRestart(sProfile, " --force", ""))
}

#[cfg(test)]
mod tests {
    use super::*;

    const LIST_RUNTIMES: [DockerRuntime<'static>; 7] = [
        DockerRuntime::Unknown, DockerRuntime::Colima { sProfile: "default" }, DockerRuntime::Colima { sProfile: "gpu" }, DockerRuntime::Desktop { bMacOs: true },
        DockerRuntime::Desktop { bMacOs: false }, DockerRuntime::LinuxRootless, DockerRuntime::LinuxRootful,
    ];

    #[test]
    fn fnGiveEachRuntimeItsOwnCommand() {
        let sAsk = "docker context ls";
        let listUnavailable = LIST_RUNTIMES.map(|recordRuntime| ftDescribeUnavailableDaemon(recordRuntime).1);
        assert_eq!(listUnavailable, [sAsk, "colima start", "colima start --profile gpu", "open -a Docker", "systemctl --user start docker-desktop", "systemctl --user start docker", "sudo systemctl start docker"]);
        let listRestart = LIST_RUNTIMES.map(|recordRuntime| ftDescribeRestart(recordRuntime).1);
        assert_eq!(listRestart, [sAsk, "colima restart", "colima restart --profile gpu", "", "", "systemctl --user restart docker", "sudo systemctl restart docker"]);
        let listMemory = LIST_RUNTIMES.map(|recordRuntime| ftDescribeMoreMemory(recordRuntime).1);
        assert_eq!(listMemory, [sAsk, "colima stop && colima start --memory 8", "colima stop --profile gpu && colima start --profile gpu --memory 8", "", "", "", ""]);
        let sFolder = "docker info --format '{{.DockerRootDir}}'";
        let listDisk = LIST_RUNTIMES.map(|recordRuntime| ftDescribeLargerDisk(recordRuntime).1);
        assert_eq!(listDisk, [sAsk, "colima stop && colima start --disk 100", "colima stop --profile gpu && colima start --profile gpu --disk 100", "", "", sFolder, sFolder]);
        let listLock = LIST_RUNTIMES.map(|recordRuntime| ftDescribeStaleLock(recordRuntime).1);
        assert_eq!(listLock, [sAsk, "colima stop --force && colima start", "colima stop --profile gpu --force && colima start --profile gpu", sAsk, sAsk, sAsk, sAsk]);
    }

    #[test]
    fn fnNeverSuggestDeletingImages() {
        assert_eq!(ftDescribeReclaimedDisk().1, "docker builder prune");
        assert!(fsDescribeFullHostDisk().contains("no Docker command frees it"));
        for recordRuntime in LIST_RUNTIMES {
            for tRemedy in [ftDescribeUnavailableDaemon(recordRuntime), ftDescribeRestart(recordRuntime), ftDescribeMoreMemory(recordRuntime), ftDescribeLargerDisk(recordRuntime), ftDescribeStaleLock(recordRuntime)] {
                assert!(!tRemedy.0.is_empty() && !tRemedy.1.contains("prune") && !tRemedy.1.contains("delete"), "{}", tRemedy.1);
            }
        }
    }
}
