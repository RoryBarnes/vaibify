//! Where the image of a project came from, when vaibify did not build it. The record names the
//! image that was obtained and the one that runs, which is the same unless vaibify put agents on
//! top. Nothing else on this computer says so: any tag can be moved, and what an image says about
//! itself is only a claim. Whoever starts a container must refuse an obtained image that no record fits,
//! so whatever cannot be read counts as missing, and so does a record in a folder that cannot be closed to others.
#![forbid(unsafe_code)]

use std::io;
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use serde_json::{json, Value};

use crate::durableFile::{fnMakePrivateFolder, foptionalsSyncFolder, foptionalsWriteFileDurably, fsReadOrdinaryFile};
use crate::pythonValues::{fsReadLooseText, fsRepresentPythonText, fsWriteIndentedJson};
use crate::resourceAcquisition::fbIsValidResourceName;

/// The mark on an image that vaibify made from an obtained one. It holds the id of that one.
pub(crate) const S_PINNED_BASE_LABEL: &str = "vaibify.pinnedBaseImageId";
const LIST_TEXTS: [&str; 8] = [
    "sPinnedImageReference", "sBaseImageId", "sRunningImageId", "sObtainedFrom", "sZenodoService", "sVersionDoi", "sRequiredPlatform", "sObtainedPlatform",
];

fn fpathOrigin(pathVaibify: &Path, sName: &str) -> Result<PathBuf, String> {
    if !fbIsValidResourceName(sName) { return Err(format!("{} is not a registry-safe project name", fsRepresentPythonText(sName))); }
    Ok(pathVaibify.join("imageOrigins").join(format!("{sName}.json")))
}

fn fsDescribe(pathOrigin: &Path, errorIo: &io::Error) -> String { format!("{}: {errorIo}", pathOrigin.display()) }

/// Make a record of what is known about an image that was obtained.
pub(crate) fn fjsonCreateOrigin(jsonFacts: &Value, sNow: &str) -> Value {
    let mut jsonOrigin = json!({"bEmulated": jsonFacts["bEmulated"] == true, "sAcquiredIso": sNow});
    jsonOrigin["listResolvedOverlays"] = if jsonFacts["listResolvedOverlays"].is_array() { jsonFacts["listResolvedOverlays"].clone() } else { json!([]) };
    for sField in LIST_TEXTS { jsonOrigin[sField] = json!(fsReadLooseText(&jsonFacts[sField])); }
    jsonOrigin
}

/// Write a record so that it survives a power loss. As in the next function, a sentence for the
/// log comes back when only the folder could not be synced.
pub(crate) fn foptionalsWriteOrigin(pathVaibify: &Path, sName: &str, jsonOrigin: &Value) -> Result<Option<String>, String> {
    let pathOrigin = fpathOrigin(pathVaibify, sName)?;
    let sContent = fsWriteIndentedJson(jsonOrigin)? + "\n";
    let pathFolder = pathVaibify.join("imageOrigins");
    fnMakePrivateFolder(&pathFolder).and_then(|()| fnCloseFolder(&pathFolder)).and_then(|()| foptionalsWriteFileDurably(&pathOrigin, sContent.as_bytes(), 0o600))
        .map_err(|errorIo| fsDescribe(&pathOrigin, &errorIo))
}

/// Delete the record. One that is gone is fine.
pub(crate) fn foptionalsRemoveOrigin(pathVaibify: &Path, sName: &str) -> Result<Option<String>, String> {
    let pathOrigin = fpathOrigin(pathVaibify, sName)?;
    match std::fs::remove_file(&pathOrigin) {
        Err(errorIo) if errorIo.kind() == io::ErrorKind::NotFound => Ok(None),
        Err(errorIo) => Err(fsDescribe(&pathOrigin, &errorIo)),
        Ok(()) => Ok(pathOrigin.parent().and_then(foptionalsSyncFolder)),
    }
}

/// Close the folder to other users, or fail. This is done before each reading and writing.
fn fnCloseFolder(pathFolder: &Path) -> io::Result<()> { std::fs::set_permissions(pathFolder, std::fs::Permissions::from_mode(0o700)) }

/// Read a record as it was written. Whether it still fits the image is another question.
pub(crate) fn foptionaljsonReadOrigin(pathVaibify: &Path, sName: &str) -> Option<Value> {
    let pathOrigin = fpathOrigin(pathVaibify, sName).ok()?;
    fnCloseFolder(&pathVaibify.join("imageOrigins")).ok()?;
    let sContent = fsReadOrdinaryFile(&pathOrigin).ok()?;
    serde_json::from_str(&sContent).ok().filter(Value::is_object)
}

/// Compare a record with the image that the project's tag now leads to, and say what does not
/// fit. A build outside vaibify could otherwise pass for the image that was obtained.
pub(crate) fn fnJudgeOrigin(jsonOrigin: &Value, jsonImage: &Value) -> Result<(), &'static str> {
    if !jsonOrigin.is_object() { return Err("no origin record exists"); }
    if jsonImage.as_object().is_none_or(serde_json::Map::is_empty) { return Err("the project's image tag resolves to no image"); }
    let (sBase, sRunning) = (fsReadLooseText(&jsonOrigin["sBaseImageId"]), fsReadLooseText(&jsonOrigin["sRunningImageId"]));
    if fsReadLooseText(&jsonImage["sId"]) != sRunning { return Err("the project's image tag no longer resolves to the image the acquisition recorded"); }
    // Two missing values are equal, and so would otherwise count as the same image.
    if sBase.is_empty() || sRunning.is_empty() { return Err("the origin record does not name the image that was obtained and the one that runs"); }
    if sRunning == sBase || fsReadLooseText(&jsonImage["dictLabels"][S_PINNED_BASE_LABEL]) == sBase { return Ok(()); }
    Err("the running image is neither the obtained base nor labelled as derived from it")
}

/// Read the record only if it fits the present image.
pub(crate) fn foptionaljsonReadLiveOrigin(pathVaibify: &Path, sName: &str, jsonImage: &Value) -> Option<Value> {
    foptionaljsonReadOrigin(pathVaibify, sName).filter(|jsonOrigin| fnJudgeOrigin(jsonOrigin, jsonImage).is_ok())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fpathMakeVaibify(sName: &str) -> PathBuf {
        let pathVaibify = std::env::temp_dir().join(format!("imageOrigins-{}-{sName}", std::process::id()));
        let _ = std::fs::remove_dir_all(&pathVaibify);
        pathVaibify
    }

    #[test]
    fn fnTrustOnlyARecordThatFitsTheImage() {
        let fnJudge = |sBase: &str, sRunning: &str, jsonImage: Value| fnJudgeOrigin(&json!({"sBaseImageId": sBase, "sRunningImageId": sRunning}), &jsonImage);
        assert_eq!(fnJudge("one", "one", json!({"sId": "one"})), Ok(()));
        assert_eq!(fnJudge("one", "two", json!({"sId": "two", "dictLabels": {S_PINNED_BASE_LABEL: "one"}})), Ok(()));
        for (sBase, sRunning, jsonImage, sExpected) in [
            ("one", "one", Value::Null, "no image"), ("one", "one", json!({}), "no image"), ("one", "one", json!({"sId": "two"}), "no longer"),
            ("one", "two", json!({"sId": "two"}), "neither"), ("one", "two", json!({"sId": "two", "dictLabels": {S_PINNED_BASE_LABEL: "three"}}), "neither"),
            ("", "two", json!({"sId": "two"}), "does not name"), ("", "", json!({"sId": ""}), "does not name"), ("one", "", json!({"dictLabels": {S_PINNED_BASE_LABEL: "one"}}), "does not name"),
        ] {
            assert!(fnJudge(sBase, sRunning, jsonImage).unwrap_err().contains(sExpected), "{sBase} {sRunning} {sExpected}");
        }
        assert!(fnJudgeOrigin(&Value::Null, &json!({"sId": "one"})).is_err());
    }

    #[test]
    fn fnKeepRecordsPrivateUntilTheyAreRemoved() {
        let pathVaibify = fpathMakeVaibify("kept");
        let pathFolder = pathVaibify.join("imageOrigins");
        std::fs::create_dir_all(&pathFolder).unwrap();
        std::fs::set_permissions(&pathFolder, std::fs::Permissions::from_mode(0o777)).unwrap();
        let jsonOrigin = fjsonCreateOrigin(&json!({"sBaseImageId": "one", "sRunningImageId": "one", "bEmulated": true, "listResolvedOverlays": ["claude"], "sVersionDoi": null}), "now");
        assert_eq!((&jsonOrigin["sVersionDoi"], &jsonOrigin["bEmulated"], &jsonOrigin["listResolvedOverlays"]), (&json!(""), &json!(true), &json!(["claude"])));
        assert_eq!(foptionalsWriteOrigin(&pathVaibify, "a", &jsonOrigin), Ok(None));
        let fiReadMode = |pathOne: &Path| std::fs::metadata(pathOne).unwrap().permissions().mode() & 0o777;
        assert_eq!((fiReadMode(&pathFolder), fiReadMode(&pathFolder.join("a.json"))), (0o700, 0o600));
        let jsonImage = json!({"sId": "one"});
        assert_eq!((foptionaljsonReadLiveOrigin(&pathVaibify, "b", &jsonImage), foptionaljsonReadLiveOrigin(&pathVaibify, "a", &jsonImage)), (None, Some(jsonOrigin.clone())));
        std::fs::set_permissions(&pathFolder, std::fs::Permissions::from_mode(0o777)).unwrap();
        assert_eq!((foptionaljsonReadLiveOrigin(&pathVaibify, "a", &json!({"sId": "two"})), foptionaljsonReadOrigin(&pathVaibify, "a")), (None, Some(jsonOrigin)));
        assert_eq!(fiReadMode(&pathFolder), 0o700);
        for _ in 0..2 { assert_eq!(foptionalsRemoveOrigin(&pathVaibify, "a"), Ok(None)); }
        assert_eq!(std::fs::read_dir(&pathFolder).unwrap().count(), 0);
        std::fs::remove_dir_all(&pathVaibify).unwrap();
    }

    #[test]
    fn fnRefuseNamesAndFilesThatCannotBeTrusted() {
        let pathVaibify = fpathMakeVaibify("refused");
        for sName in ["", "../a", "a/b", ".a", "a\n"] {
            assert!(foptionalsWriteOrigin(&pathVaibify, sName, &json!({})).is_err() && foptionalsRemoveOrigin(&pathVaibify, sName).is_err(), "{sName:?}");
        }
        assert!(!pathVaibify.exists());
        let _ = foptionalsWriteOrigin(&pathVaibify, "a", &json!({})).unwrap();
        for sContent in ["", "[1]", "{\"sBaseImageId\":", "null"] {
            std::fs::write(pathVaibify.join("imageOrigins/a.json"), sContent).unwrap();
            assert_eq!(foptionaljsonReadOrigin(&pathVaibify, "a"), None, "{sContent}");
        }
        std::fs::remove_file(pathVaibify.join("imageOrigins/a.json")).unwrap();
        std::fs::create_dir(pathVaibify.join("imageOrigins/a.json")).unwrap();
        assert!(foptionalsRemoveOrigin(&pathVaibify, "a").is_err());
        std::fs::remove_dir_all(&pathVaibify).unwrap();
    }
}
