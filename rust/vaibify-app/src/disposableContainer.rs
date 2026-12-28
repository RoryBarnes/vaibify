//! What Docker is asked for when vaibify makes a container for one job and destroys it afterwards:
//! the rerun of a workflow from its pinned image and the copy of a volume. The council of agents has
//! its own request. What such a container may reach is fixed here and not where it is started, so no
//! new caller can weaken it by leaving something out: no privileges that a program could gain, no
//! capabilities, no folder of this computer, no devices, no network unless one is named, and
//! limits for memory, processors and processes. The volume copier alone runs as root, because
//! only root can recreate the owners of files, with four capabilities and nothing else.
//!
//! What a job writes to the disk is not limited. A limited disk in memory would count as memory,
//! and a job with much output would then seem to run out of memory.
#![forbid(unsafe_code)]

use serde_json::{json, Value};

use crate::daemonCapacity::fjsonResolveCapacity;
use crate::imageDeposit::fbIsContentHash;
use crate::pythonValues::fsRepresentPythonText;

/// The marks on every such container: the reservation it was made for, its task, and the project
/// container it serves, so that another vaibify on the same Docker does not take it for its own.
pub(crate) const S_RESERVATION_LABEL: &str = "vaibify-disposable";
pub(crate) const S_ROLE_LABEL: &str = "vaibify-disposable-role";
pub(crate) const S_PROJECT_LABEL: &str = "vaibify-disposable-resource";
const S_CONTAINER_USER: &str = "1000:1000";
const S_COPIER_USER: &str = "0:0";
const S_COPIER_ROLE: &str = "volumeCopier";

/// The hard limits of one container.
#[derive(Clone, Debug, PartialEq)]
pub(crate) struct DisposableLimits { pub(crate) dProcessors: f64, pub(crate) iMemoryBytes: u64, pub(crate) iProcesses: u64, pub(crate) iScratchBytes: u64 }

/// A request to create a container: its name, the platform that is asked for, the user that every
/// later command in it runs as, and the body for Docker.
#[derive(Debug, PartialEq)]
pub(crate) struct ContainerSpecification { pub(crate) sName: String, pub(crate) optionalsPlatform: Option<String>, pub(crate) sExecUser: &'static str, pub(crate) jsonBody: Value }

/// Whom a container is made for. The token makes its name unique, so it must be new and random each time.
#[derive(Clone, Copy)]
pub(crate) struct DisposableTask<'a> { pub(crate) sRole: &'a str, pub(crate) sReservation: &'a str, pub(crate) sProject: &'a str, pub(crate) sNameToken: &'a str }

/// Give the usual limits. The capacity is what `daemonCapacity` found out; without it the smallest
/// amounts stand.
pub(crate) fn frecordFindLimits(jsonCapacity: &Value) -> DisposableLimits {
    let jsonFloor = fjsonResolveCapacity(0, 0);
    let fiRead = |sField: &str| jsonCapacity[sField].as_u64().or(jsonFloor[sField].as_u64()).unwrap_or(0);
    DisposableLimits { dProcessors: 2.0, iMemoryBytes: fiRead("iContainerMemoryBytes"), iProcesses: 512, iScratchBytes: fiRead("iContainerScratchBytes") }
}

fn fnCheckLimits(recordLimits: &DisposableLimits) -> Result<(), String> {
    let DisposableLimits { dProcessors, iMemoryBytes, iProcesses, iScratchBytes } = recordLimits;
    if iScratchBytes >= iMemoryBytes {
        return Err(format!("Disposable container limits refused: the scratch tmpfs ({iScratchBytes} bytes) must stay below the memory limit ({iMemoryBytes} bytes). \
            tmpfs pages are charged to the memory cgroup, so a larger scratch mount would replace the disk bound with an out-of-memory kill."));
    }
    // Docker and the system take 0 for "no limit", and a share of processors below a hundredth could be rounded to it.
    if *iScratchBytes == 0 { return Err("Disposable container limits refused: the scratch tmpfs must have a size, because 0 means no limit.".into()); }
    if *dProcessors > 0.0 && *dProcessors < 0.01 { return Err(format!("Disposable container limits refused: {dProcessors:?} is less than the smallest share of processors, 0.01.")); }
    if !dProcessors.is_finite() || *dProcessors <= 0.0 || *iProcesses == 0 {
        return Err(format!("Disposable container limits refused: the CPU and PID bounds must both be positive, got {dProcessors:?} and {iProcesses}."));
    }
    Ok(())
}

fn fiCountNanoProcessors(dProcessors: f64) -> i64 { (dProcessors * 1e9) as i64 }

/// Describe a container for one job. A platform is asked for when the image has several builds:
/// Docker would otherwise take the one it likes, and a rerun of another build proves nothing.
pub(crate) fn frecordDescribeDisposable(
    sImage: &str, recordTask: DisposableTask, recordLimits: &DisposableLimits, optionalsNetwork: Option<&str>, bReadOnlyRoot: bool, optionalsPlatform: Option<&str>,
) -> Result<ContainerSpecification, String> {
    fnCheckLimits(recordLimits)?;
    let DisposableTask { sRole, sReservation, sProject, sNameToken } = recordTask;
    // Without a name Docker would use its own network, which leads outside. Whoever names a network must
    // have made it as an internal one: neither its name nor its id shows where it leads.
    let sNetwork = optionalsNetwork.filter(|sNetwork| !sNetwork.is_empty()).unwrap_or("none");
    if ["host", "bridge", "default"].contains(&sNetwork) || sNetwork.contains(':') {
        return Err(format!("Disposable container refused: the network {} would lead outside or into another container.", fsRepresentPythonText(sNetwork)));
    }
    let sTitle: String = sRole.chars().enumerate().map(|(iPlace, sOne)| if iPlace == 0 { sOne.to_ascii_uppercase() } else { sOne.to_ascii_lowercase() }).collect();
    Ok(ContainerSpecification {
        sName: format!("vaibifyDisposable{sTitle}{sNameToken}"), optionalsPlatform: optionalsPlatform.filter(|sPlatform| !sPlatform.is_empty()).map(str::to_owned), sExecUser: S_CONTAINER_USER,
        jsonBody: json!({
            // The image's own start is not run. This only keeps the container alive for its job.
            "Image": sImage, "Entrypoint": ["/bin/sh"], "Cmd": ["-c", "sleep 2147483647"], "User": S_CONTAINER_USER,
            "Labels": {S_RESERVATION_LABEL: sReservation, S_ROLE_LABEL: sRole, S_PROJECT_LABEL: sProject},
            "HostConfig": {
                "CapDrop": ["ALL"], "SecurityOpt": ["no-new-privileges:true"], "NetworkMode": sNetwork, "IpcMode": "private", "ReadonlyRootfs": bReadOnlyRoot,
                "Tmpfs": {"/tmp": format!("size={},mode=1777", recordLimits.iScratchBytes)}, "Memory": recordLimits.iMemoryBytes, "MemorySwap": recordLimits.iMemoryBytes,
                "NanoCpus": fiCountNanoProcessors(recordLimits.dProcessors), "PidsLimit": recordLimits.iProcesses,
            },
        }),
    })
}

fn fbIsVolumeName(sName: &str) -> bool {
    sName.len() <= 255 && sName.as_bytes().first().is_some_and(u8::is_ascii_alphanumeric) && sName.bytes().all(|iByte| iByte.is_ascii_alphanumeric() || b"_.-".contains(&iByte))
}

/// Describe the container that copies one volume into another. The caller names the two volumes and
/// the image and can change nothing else. The role in the task is ignored.
pub(crate) fn frecordDescribeCopier(sImageId: &str, recordTask: DisposableTask, sSource: &str, sTarget: &str) -> Result<ContainerSpecification, String> {
    // The name goes into "name:folder:mode", so a colon in it could mount something else.
    for sVolume in [sSource, sTarget] {
        if !fbIsVolumeName(sVolume) { return Err(format!("not a Docker volume name: {}", fsRepresentPythonText(sVolume))); }
    }
    if sSource == sTarget { return Err("a volume cannot be copied onto itself".into()); }
    if !fbIsContentHash(sImageId) { return Err(format!("the volume copier runs an image by its ID, not {}", fsRepresentPythonText(sImageId))); }
    let recordCopier = DisposableTask { sRole: S_COPIER_ROLE, ..recordTask };
    let mut recordSpecification = frecordDescribeDisposable(sImageId, recordCopier, &frecordFindLimits(&Value::Null), None, true, None)?;
    recordSpecification.sExecUser = S_COPIER_USER;
    recordSpecification.jsonBody["User"] = json!(S_COPIER_USER);
    recordSpecification.jsonBody["HostConfig"]["CapAdd"] = json!(["CHOWN", "FOWNER", "DAC_OVERRIDE", "DAC_READ_SEARCH"]);
    recordSpecification.jsonBody["HostConfig"]["Binds"] = json!([format!("{sSource}:/source:ro"), format!("{sTarget}:/destination:rw")]);
    Ok(recordSpecification)
}

/// Whether the system killed something for lack of memory while one command ran. The count of the
/// system must have been read before and after, since a container runs many commands. Docker's own
/// mark covers the case that the whole container ended, when nothing can be read any more.
pub(crate) fn fbRanOutOfMemory(optionaliBefore: Option<i128>, optionaliAfter: Option<i128>, bMarkedByDocker: bool) -> bool {
    bMarkedByDocker || matches!((optionaliBefore, optionaliAfter), (Some(iBefore), Some(iAfter)) if iAfter > iBefore)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn frecordMakeTask(sRole: &str) -> DisposableTask<'_> { DisposableTask { sRole, sReservation: "reservation", sProject: "project", sNameToken: "0a1b" } }

    #[test]
    fn fnGiveADisposableContainerNothingToReach() {
        let recordLimits = frecordFindLimits(&Value::Null);
        let recordPlain = frecordDescribeDisposable("image", frecordMakeTask("shadow"), &recordLimits, None, false, None).unwrap();
        assert_eq!((recordPlain.sName.as_str(), recordPlain.sExecUser, &recordPlain.optionalsPlatform), ("vaibifyDisposableShadow0a1b", "1000:1000", &None));
        assert_eq!(recordPlain.jsonBody, json!({
            "Image": "image", "Entrypoint": ["/bin/sh"], "Cmd": ["-c", "sleep 2147483647"], "User": "1000:1000",
            "Labels": {"vaibify-disposable": "reservation", "vaibify-disposable-role": "shadow", "vaibify-disposable-resource": "project"},
            "HostConfig": {"CapDrop": ["ALL"], "SecurityOpt": ["no-new-privileges:true"], "NetworkMode": "none", "IpcMode": "private", "ReadonlyRootfs": false,
                "Tmpfs": {"/tmp": "size=67108864,mode=1777"}, "Memory": 1073741824, "MemorySwap": 1073741824, "NanoCpus": 2000000000, "PidsLimit": 512},
        }));
        let recordOther = frecordDescribeDisposable("image", frecordMakeTask("runner"), &recordLimits, Some("inner"), true, Some("linux/arm64")).unwrap();
        assert_eq!((&recordOther.jsonBody["HostConfig"]["NetworkMode"], &recordOther.jsonBody["HostConfig"]["ReadonlyRootfs"], recordOther.optionalsPlatform.as_deref()), (&json!("inner"), &json!(true), Some("linux/arm64")));
        for sNetwork in ["host", "bridge", "default", "container:other"] {
            assert!(frecordDescribeDisposable("image", frecordMakeTask("runner"), &recordLimits, Some(sNetwork), true, None).is_err(), "{sNetwork}");
        }
        let recordEmpty = frecordDescribeDisposable("image", frecordMakeTask("runner"), &recordLimits, Some(""), true, Some("")).unwrap();
        assert_eq!((&recordEmpty.jsonBody["HostConfig"]["NetworkMode"], recordEmpty.optionalsPlatform), (&json!("none"), None));
    }

    #[test]
    fn fnRefuseLimitsThatLimitNothing() {
        let recordGood = frecordFindLimits(&json!({"iContainerMemoryBytes": 4096, "iContainerScratchBytes": 1024}));
        assert_eq!(recordGood, DisposableLimits { dProcessors: 2.0, iMemoryBytes: 4096, iProcesses: 512, iScratchBytes: 1024 });
        for recordBad in [
            DisposableLimits { iScratchBytes: 0, ..recordGood }, DisposableLimits { dProcessors: 0.009, ..recordGood },
            DisposableLimits { iScratchBytes: 4096, ..recordGood }, DisposableLimits { iMemoryBytes: 0, ..recordGood }, DisposableLimits { iProcesses: 0, ..recordGood },
            DisposableLimits { dProcessors: 0.0, ..recordGood }, DisposableLimits { dProcessors: -1.0, ..recordGood }, DisposableLimits { dProcessors: 1e-10, ..recordGood },
            DisposableLimits { dProcessors: f64::NAN, ..recordGood }, DisposableLimits { dProcessors: f64::INFINITY, ..recordGood },
        ] {
            assert!(frecordDescribeDisposable("image", frecordMakeTask("shadow"), &recordBad, None, false, None).is_err(), "{recordBad:?}");
        }
    }

    #[test]
    fn fnLetTheCopierTouchOnlyTheTwoVolumes() {
        let sImage = format!("sha256:{}", "a1".repeat(32));
        let recordCopier = frecordDescribeCopier(&sImage, frecordMakeTask("anything"), "old", "new").unwrap();
        let jsonHost = &recordCopier.jsonBody["HostConfig"];
        assert_eq!((recordCopier.sName.as_str(), recordCopier.sExecUser, &recordCopier.jsonBody["User"]), ("vaibifyDisposableVolumecopier0a1b", "0:0", &json!("0:0")));
        assert_eq!((&jsonHost["Binds"], &jsonHost["CapAdd"]), (&json!(["old:/source:ro", "new:/destination:rw"]), &json!(["CHOWN", "FOWNER", "DAC_OVERRIDE", "DAC_READ_SEARCH"])));
        assert_eq!((&jsonHost["CapDrop"], &jsonHost["NetworkMode"], &jsonHost["ReadonlyRootfs"], &jsonHost["SecurityOpt"]), (&json!(["ALL"]), &json!("none"), &json!(true), &json!(["no-new-privileges:true"])));
        for sBad in ["", "/etc", "a:b", "a/b", ".a", "a\n", "a b", "../a", &"a".repeat(256)] {
            assert!(frecordDescribeCopier(&sImage, frecordMakeTask(""), sBad, "new").is_err() && frecordDescribeCopier(&sImage, frecordMakeTask(""), "old", sBad).is_err(), "{sBad:?}");
        }
        assert!(frecordDescribeCopier(&sImage, frecordMakeTask(""), "old", "old").is_err());
        for sBad in ["image:latest", "sha256:", &sImage[..70], &sImage.to_uppercase(), &format!("{sImage}\n"), &sImage[7..], &sImage.replace('a', "g")] {
            assert!(frecordDescribeCopier(sBad, frecordMakeTask(""), "old", "new").is_err(), "{sBad:?}");
        }
    }

    #[test]
    fn fnBlameMemoryOnlyForThisCommand() {
        for (optionaliBefore, optionaliAfter, bMarked, bExpected) in [
            (Some(1), Some(2), false, true), (Some(2), Some(2), false, false), (Some(3), Some(2), false, false), (None, Some(2), false, false), (Some(1), None, false, false), (None, None, true, true), (Some(2), Some(2), true, true),
        ] {
            assert_eq!(fbRanOutOfMemory(optionaliBefore, optionaliAfter, bMarked), bExpected, "{optionaliBefore:?} {optionaliAfter:?} {bMarked}");
        }
    }
}
