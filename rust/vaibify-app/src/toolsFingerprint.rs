//! The fingerprint of the files that vaibify itself puts into an image. A container's tools are
//! out of date exactly when its image carries another fingerprint than the installed vaibify.
#![forbid(unsafe_code)]

use std::path::PathBuf;
use vaibify_runtime::journalBridge::fsComputeJournalBytesSha256;

/// Compute the fingerprint over the name and the bytes of each file, in the order of the names.
/// A file that cannot be read counts as absent, by name, so that a missing one changes the answer.
pub(crate) fn fsComputeToolsFingerprint(listFiles: &[(String, PathBuf)]) -> String {
    let mut listSorted: Vec<&(String, PathBuf)> = listFiles.iter().collect();
    listSorted.sort_by(|tLeft, tRight| tLeft.0.cmp(&tRight.0));
    let mut baAll = Vec::new();
    for (sName, pathFile) in listSorted {
        baAll.extend_from_slice(sName.as_bytes());
        baAll.push(0);
        match std::fs::read(pathFile) {
            Ok(baFile) => baAll.extend(fbaReadHash(&fsComputeJournalBytesSha256(&baFile))),
            Err(_) => baAll.extend_from_slice(b"absent"),
        }
        baAll.push(0);
    }
    fsComputeJournalBytesSha256(&baAll)
}

/// Read the bytes that a hash written in hexadecimal digits stands for.
fn fbaReadHash(sHash: &str) -> Vec<u8> {
    (0..sHash.len()).step_by(2).filter_map(|iStart| u8::from_str_radix(&sHash[iStart..iStart + 2], 16).ok()).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnNoticeEveryChangeOfATool() {
        let pathFolder = std::env::temp_dir().join(format!("vaibifyTools{}", std::process::id()));
        std::fs::create_dir_all(&pathFolder).unwrap();
        let (pathOne, pathTwo) = (pathFolder.join("one"), pathFolder.join("two"));
        std::fs::write(&pathOne, "1").unwrap();
        std::fs::write(&pathTwo, "2").unwrap();
        let listFiles = vec![("b".to_string(), pathTwo.clone()), ("a".to_string(), pathOne.clone())];
        let sFirst = fsComputeToolsFingerprint(&listFiles);
        assert_eq!(sFirst, fsComputeToolsFingerprint(&[listFiles[1].clone(), listFiles[0].clone()]));
        assert_ne!(sFirst, fsComputeToolsFingerprint(&[("a".into(), pathTwo.clone()), ("b".into(), pathOne)]));
        std::fs::write(&pathTwo, "3").unwrap();
        let sEdited = fsComputeToolsFingerprint(&listFiles);
        std::fs::remove_file(&pathTwo).unwrap();
        let sMissing = fsComputeToolsFingerprint(&listFiles);
        assert!(sFirst != sEdited && sEdited != sMissing && sMissing != fsComputeToolsFingerprint(&listFiles[1..]));
        std::fs::remove_dir_all(&pathFolder).unwrap();
    }
}
