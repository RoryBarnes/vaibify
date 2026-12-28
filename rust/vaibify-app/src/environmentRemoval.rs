//! Deleting an environment for good: its container, its two volumes and all of its images. The
//! user's own folder on this computer is never touched.
//!
//! "It is not there" and "Docker did not say" are different answers. Only the first one counts as
//! deleted. If anything could not be deleted or not be checked, the environment stays in the list,
//! because otherwise nothing would name what is left of it.
#![forbid(unsafe_code)]

use serde_json::{json, Value};

/// What was deleted, and what was not and why.
#[derive(Debug, Default, PartialEq)]
pub(crate) struct RemovalReport { bContainer: bool, saVolumes: Vec<String>, saImages: Vec<String>, pub(crate) saFailures: Vec<String> }

impl RemovalReport {
    /// Whether the environment may leave the list of environments.
    pub(crate) fn fbIsComplete(&self) -> bool { self.bContainer && self.saFailures.is_empty() }

    /// Describe the deletion for the page. `bListed` says whether the environment is still listed.
    pub(crate) fn fjsonDescribe(&self, sName: &str, saLeftovers: &[String], bListed: bool) -> Value {
        json!({"sName": sName, "bContainerRemoved": self.bContainer, "listVolumesRemoved": self.saVolumes, "listImagesRemoved": self.saImages,
            "listResidueRemoved": saLeftovers, "bRegistryEntryRemoved": !bListed, "listFailures": self.saFailures})
    }
}

/// The words that the user has to type. The page shows them, and the hub compares them.
pub(crate) fn fsAskToConfirm(sName: &str) -> String { format!("permanently delete {sName}") }

pub(crate) fn fsaNameVolumes(sName: &str) -> Vec<String> { vec![format!("{sName}-workspace"), format!("{sName}-credentials")] }

/// Find the container with exactly this name: its full id and its state. Docker's own filter takes a pattern, in
/// which a dot stands for any character.
fn foptionaltFindContainer(fsRunDocker: &impl Fn(&[&str]) -> Result<String, String>, sName: &str) -> Result<Option<(String, String)>, String> {
    let sListing = fsRunDocker(&["ps", "-a", "--no-trunc", "--format", "{{.ID}}\t{{.Names}}\t{{.State}}"])?;
    let mut iterLines = sListing.lines().map(|sLine| sLine.split('\t').collect::<Vec<&str>>());
    // A line in another form could be this container, so it is no proof that the container is gone.
    if iterLines.clone().any(|saFields| saFields.len() != 3) { return Err("its list of containers has an unknown form".into()); }
    Ok(iterLines.find(|saFields| saFields[1].split(',').any(|sOne| sOne == sName)).map(|saFields| (saFields[0].to_owned(), saFields[2].trim().to_owned())))
}

fn fsaReadImages(fsRunDocker: &impl Fn(&[&str]) -> Result<String, String>, sName: &str) -> Result<Vec<String>, String> {
    let sListing = fsRunDocker(&["images", "--format", "{{.Repository}}:{{.Tag}}", sName])?;
    let fbIsOwn = |sImage: &&str| sImage.rsplit_once(':').is_some_and(|(sRepository, sTag)| sRepository == sName && sTag != "<none>");
    Ok(sListing.lines().map(str::trim).filter(fbIsOwn).map(str::to_owned).collect())
}

/// Delete the container and ask again whether it is gone. Its volumes are free only then. Docker takes
/// a word that is no name for the beginning of an id, so if the container `cafe` has just gone by
/// itself, `docker rm cafe` can delete another one. Only the full id is safe.
fn fnRemoveContainer(fsRunDocker: &impl Fn(&[&str]) -> Result<String, String>, sName: &str) -> Result<(), String> {
    let fsDescribeSilence = |sError: String| format!("the Docker daemon did not answer, so the container could not be proven removed: {sError}");
    let Some((sContainer, sState)) = foptionaltFindContainer(fsRunDocker, sName).map_err(fsDescribeSilence)? else { return Ok(()) };
    if sState == "running" { fsRunDocker(&["stop", &sContainer]).map_err(|sError| format!("could not remove the container: docker stop failed: {sError}"))?; }
    // A container that deletes itself when it stops is gone here. The question below decides.
    let sReason = fsRunDocker(&["rm", &sContainer]).err().map_or(String::new(), |sError| format!(": {sError}"));
    match foptionaltFindContainer(fsRunDocker, sName).map_err(fsDescribeSilence)? {
        None => Ok(()),
        Some(_) => Err(format!("the container is still present after removal{sReason}")),
    }
}

fn fnRemoveVolumes(fsRunDocker: &impl Fn(&[&str]) -> Result<String, String>, sName: &str, recordReport: &mut RemovalReport) {
    let sListing = match fsRunDocker(&["volume", "ls", "--format", "{{.Name}}"]) {
        Ok(sListing) => sListing,
        Err(sError) => return recordReport.saFailures.push(format!("could not check the volumes: {sError}")),
    };
    for sVolume in fsaNameVolumes(sName).into_iter().filter(|sVolume| sListing.lines().any(|sLine| sLine.trim() == sVolume)) {
        match fsRunDocker(&["volume", "rm", &sVolume]) {
            Ok(_) => recordReport.saVolumes.push(sVolume),
            Err(sError) => recordReport.saFailures.push(format!("could not remove the volume {sVolume}: {sError}")),
        }
    }
}

fn fnRemoveImages(fsRunDocker: &impl Fn(&[&str]) -> Result<String, String>, sName: &str, recordReport: &mut RemovalReport) {
    let saImages = match fsaReadImages(fsRunDocker, sName) {
        Ok(saImages) => saImages,
        Err(sError) => return recordReport.saFailures.push(format!("could not list the project's images: {sError}")),
    };
    for sImage in saImages {
        // The images build on each other, and Docker refuses to delete a lower one without force.
        // Deleting one can take another along, so after a refusal the list decides.
        match fsRunDocker(&["rmi", "-f", &sImage]) {
            Err(sError) if !fsaReadImages(fsRunDocker, sName).is_ok_and(|saLeft| !saLeft.contains(&sImage)) => recordReport.saFailures.push(format!("could not remove the image {sImage}: {sError}")),
            _ => recordReport.saImages.push(sImage),
        }
    }
}

/// Delete what Docker keeps for an environment. The caller runs a Docker command with the given
/// words and returns its output, or its reason for failing; no answer in time is a failure too.
///
/// Before this the caller refuses an agent, a project on the host (it can have the same name as an
/// environment), an entry whose container has another name, a project that is busy, and one that
/// another session has open. It compares the confirmation, holds the lock of the name so that
/// nothing starts or builds it, ends its keep-alive, and notes the identity of the project and the
/// secret files that the container mounts (asked for by its full id).
///
/// Once the container is gone, the caller deletes those secret files that no other container mounts
/// (none, if Docker does not say), withdraws the right to draw on the screen, releases the proxy and
/// the network of the project if nothing uses them, and deletes the leftovers of builds (none, if the
/// list of projects cannot be read) and the layout of the dashboard. Only if all went well it takes the
/// environment off the list, together with the origin of its image and its bindings to remotes.
pub(crate) fn frecordRemoveEnvironment(fsRunDocker: &impl Fn(&[&str]) -> Result<String, String>, sName: &str) -> RemovalReport {
    let mut recordReport = RemovalReport::default();
    // No environment has such a name. It could be read as an option, or as something else than a name.
    if !sName.as_bytes().first().is_some_and(u8::is_ascii_alphanumeric) || !crate::remoteSelection::fbIsPlainName(sName) {
        recordReport.saFailures.push("this is not the name of an environment".into());
        return recordReport;
    }
    match fnRemoveContainer(fsRunDocker, sName) {
        Err(sFailure) => recordReport.saFailures.push(sFailure),
        Ok(()) => {
            recordReport.bContainer = true;
            fnRemoveVolumes(fsRunDocker, sName, &mut recordReport);
            fnRemoveImages(fsRunDocker, sName, &mut recordReport);
        }
    }
    recordReport
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::BTreeSet;
    use std::sync::Mutex;

    fn fsaList(lockThings: &Mutex<BTreeSet<String>>, sKind: &str) -> Vec<String> { lockThings.lock().unwrap().iter().filter_map(|sThing| sThing.strip_prefix(sKind)).map(str::to_owned).collect() }

    /// Answer like Docker for a set of things such as `volume web-workspace`. `saBroken` names the
    /// commands that fail; `gone:` before one means only once the container is gone, `tried:` only
    /// once an image was to be deleted. `vanishes` is a container that deletes itself when it stops.
    fn fsAnswerLikeDocker(lockThings: &Mutex<BTreeSet<String>>, saBroken: &[&str], sName: &str, saWords: &[&str]) -> Result<String, String> {
        let sCommand = saWords.join(" ");
        let bGone = !fsaList(lockThings, "container ").iter().any(|sLine| sLine.split('\t').nth(1) == Some(sName));
        let bTried = lockThings.lock().unwrap().contains("tried");
        if saWords[0] == "rmi" { lockThings.lock().unwrap().insert("tried".into()); }
        let fbBreaks = |sBroken: &&str| match sBroken.split_once(':') {
            Some(("gone", sRest)) => bGone && sCommand.starts_with(sRest),
            Some(("tried", sRest)) => bTried && sCommand.starts_with(sRest),
            _ => sCommand.starts_with(*sBroken),
        };
        if saBroken.iter().any(fbBreaks) { return Err("refused".into()); }
        // Docker looks for a full id, then for a name, then for the beginning of an id.
        let fsaSplit = |sLine: &String| sLine.split('\t').map(str::to_owned).collect::<Vec<String>>();
        let foptionalsFind = |sWord: &str| { let listAll: Vec<Vec<String>> = fsaList(lockThings, "container ").iter().map(fsaSplit).collect();
            listAll.iter().find(|saFields| saFields[0] == sWord).or_else(|| listAll.iter().find(|saFields| saFields[1] == sWord)).or_else(|| listAll.iter().find(|saFields| saFields[0].starts_with(sWord))).map(|saFields| saFields.join("\t")) };
        let fsTake = |sThing: String| if lockThings.lock().unwrap().remove(&sThing) { Ok(String::new()) } else { Err("no such thing".into()) };
        match (saWords[0], saWords[1]) {
            ("ps", _) => Ok(fsaList(lockThings, "container ").join("\n")),
            ("stop", sOne) => { let sFound = foptionalsFind(sOne).ok_or("no such thing")?; let sNothing = fsTake(format!("container {sFound}"))?;
                if !saBroken.contains(&"vanishes") { lockThings.lock().unwrap().insert(format!("container {}", sFound.replace("running", "exited"))); } Ok(sNothing) }
            ("rm", sOne) => match foptionalsFind(sOne) { Some(sFound) if sFound.ends_with("exited") => fsTake(format!("container {sFound}")), _ => Err("refused".into()) },
            ("volume", "ls") => Ok(fsaList(lockThings, "volume ").join("\n")),
            ("volume", _) => fsTake(format!("volume {}", saWords[2])),
            ("images", _) => Ok(fsaList(lockThings, "image ").join("\n")),
            _ => fsTake(format!("image {}", saWords[2])),
        }
    }

    fn ftDelete(saBroken: &[&str]) -> (RemovalReport, Vec<String>) {
        let lockThings = Mutex::new(["container 1111\tweb\trunning", "container 2222\tweb-2\trunning", "volume web-workspace", "volume web-credentials", "volume web-2-workspace", "image web:base", "image web:latest", "image web:<none>", "image web-2:latest"].map(str::to_owned).into());
        let recordReport = frecordRemoveEnvironment(&|saWords: &[&str]| fsAnswerLikeDocker(&lockThings, saBroken, "web", saWords), "web");
        let saLeft = lockThings.lock().unwrap().iter().filter(|sThing| !sThing.contains("web-2") && !sThing.contains("<none>") && *sThing != "tried").cloned().collect();
        assert_eq!(lockThings.lock().unwrap().iter().filter(|sThing| sThing.contains("web-2")).count(), 3);
        (recordReport, saLeft)
    }

    #[test]
    fn fnDeleteAllThatAnEnvironmentOwns() {
        let (recordReport, saLeft) = ftDelete(&[]);
        assert!(recordReport.fbIsComplete() && saLeft.is_empty(), "{recordReport:?} {saLeft:?}");
        assert_eq!(recordReport.fjsonDescribe("web", &["cache".into()], false), json!({"sName": "web", "bContainerRemoved": true, "listVolumesRemoved": ["web-workspace", "web-credentials"],
            "listImagesRemoved": ["web:base", "web:latest"], "listResidueRemoved": ["cache"], "bRegistryEntryRemoved": true, "listFailures": []}));
        assert_eq!(fsAskToConfirm("web"), "permanently delete web");
    }

    #[test]
    fn fnKeepAllWhileTheContainerMayBeThere() {
        for (sBroken, sReason) in [("ps", "did not answer"), ("stop", "docker stop failed: refused"), ("rm 1111", "still present after removal: refused"), ("gone:ps", "did not answer")] {
            let (recordReport, saLeft) = ftDelete(&[sBroken]);
            assert!(!recordReport.bContainer && recordReport.saFailures.len() == 1 && recordReport.saFailures[0].contains(sReason), "{recordReport:?}");
            assert_eq!(saLeft.iter().filter(|sThing| !sThing.starts_with("container")).count(), 4, "{sBroken}");
        }
    }

    #[test]
    fn fnNeverCallAThingDeletedWithoutAnAnswer() {
        for (saBroken, sReason, iLeft) in [(vec!["volume ls"], "could not check the volumes: refused", 2), (vec!["volume rm web-workspace"], "could not remove the volume web-workspace: refused", 1),
            (vec!["images"], "could not list the project's images: refused", 2), (vec!["rmi -f web:base"], "could not remove the image web:base: refused", 1), (vec!["rmi -f web:base", "tried:images"], "could not remove the image web:base: refused", 1)] {
            let (recordReport, saLeft) = ftDelete(&saBroken);
            assert!(recordReport.bContainer && !recordReport.fbIsComplete(), "{recordReport:?}");
            assert_eq!((recordReport.saFailures, saLeft.len()), (vec![sReason.to_owned()], iLeft));
        }
    }

    #[test]
    fn fnNeverTakeANameForTheBeginningOfAnId() {
        for saBroken in [vec!["vanishes"], vec![]] {
            let lockThings = Mutex::new(["container 1111\tcafe\trunning", "container cafe99\tother\texited"].map(str::to_owned).into());
            assert!(frecordRemoveEnvironment(&|saWords: &[&str]| fsAnswerLikeDocker(&lockThings, &saBroken, "cafe", saWords), "cafe").fbIsComplete());
            assert_eq!(fsaList(&lockThings, "container "), ["cafe99\tother\texited"]);
        }
        // Here the container disappears between the list and the stop.
        let lockThings = Mutex::new(["container 1111\tcafe\trunning", "container cafe99\tother\trunning"].map(str::to_owned).into());
        let fsAnswer = |saWords: &[&str]| {
            let resultAnswer = fsAnswerLikeDocker(&lockThings, &["vanishes"], "cafe", saWords);
            lockThings.lock().unwrap().remove("container 1111\tcafe\trunning");
            resultAnswer
        };
        assert!(!frecordRemoveEnvironment(&fsAnswer, "cafe").fbIsComplete() && frecordRemoveEnvironment(&fsAnswer, "cafe").fbIsComplete());
        assert_eq!(fsaList(&lockThings, "container "), ["cafe99\tother\trunning"]);
    }

    #[test]
    fn fnTakeAnUnknownAnswerForNoProof() {
        let recordReport = frecordRemoveEnvironment(&|saWords: &[&str]| if saWords[0] == "ps" { Ok("1111 web running".into()) } else { panic!("{saWords:?}") }, "web");
        assert!(!recordReport.bContainer && recordReport.saFailures[0].contains("unknown form"), "{recordReport:?}");
    }

    #[test]
    fn fnRefuseWhatIsNoEnvironment() {
        for sName in ["", "-f", "my project", "../x", ".web"] {
            let recordReport = frecordRemoveEnvironment(&|_: &[&str]| panic!("Docker was asked"), sName);
            assert!(!recordReport.fbIsComplete() && !recordReport.bContainer, "{sName}");
        }
    }
}
