//! What a push to Overleaf would change, judged by vaibify's local copy of the project's file
//! list: which files are new, which replace another version, and which a coauthor has edited
//! since the last push. A file that is not recognized here is not protected, so names and
//! folders are compared in the form in which the push writes them.
#![forbid(unsafe_code)]

use serde_json::{json, Value};
use std::collections::BTreeMap;
use crate::dockerContainerRead::fbIsLowercaseHexIdentifier;

/// Say whether a text has the form of an Overleaf project ID.
pub(crate) fn fbIsProjectIdentifier(sText: &str) -> bool { !sText.is_empty() && sText.bytes().all(|iByte| iByte.is_ascii_alphanumeric() || iByte == b'_' || iByte == b'-') }

/// Read the answer of `git ls-tree -r -z HEAD`. With `-z` git writes each name as it is;
/// without it, a name with an accent comes in quotes and fits no file.
/// Never ask for the sizes: the local copy may hold no file contents, and git would then ask
/// Overleaf for them without a login and fail.
pub(crate) fn flistReadTree(baAnswer: &[u8]) -> Result<Vec<Value>, String> {
    let sAnswer = String::from_utf8_lossy(baAnswer);
    if !baAnswer.is_empty() && !baAnswer.ends_with(b"\0") { return Err("The Overleaf file list is cut off".into()); }
    let mut listEntries = Vec::new();
    for sEntry in sAnswer.split_terminator('\0') {
        let (sHead, sPath) = sEntry.split_once('\t').ok_or("A line of the Overleaf file list has no name")?;
        let saFields: Vec<&str> = sHead.split_ascii_whitespace().collect();
        let [_, sKind, sDigest] = saFields[..] else { return Err("A line of the Overleaf file list is damaged".into()) };
        if sPath.is_empty() || !fbIsLowercaseHexIdentifier(sDigest, 40) { return Err("A line of the Overleaf file list is damaged".into()); }
        listEntries.push(json!({"sPath": sPath, "sType": sKind, "sDigest": sDigest}));
    }
    Ok(listEntries)
}

/// Map the path of each file on Overleaf to its hash.
pub(crate) fn fdictIndexFiles(listEntries: &[Value]) -> BTreeMap<String, String> {
    listEntries.iter().filter(|jsonEntry| jsonEntry["sType"] == "blob").filter_map(|jsonEntry| Some((jsonEntry["sPath"].as_str()?.to_string(), jsonEntry["sDigest"].as_str()?.to_string()))).collect()
}

/// Give the place on Overleaf where a push writes a file: its name in the chosen folder.
/// `figures/`, `./figures` and `figures` are the same folder.
pub(crate) fn fsReadRemotePath(sLocalPath: &str, sFolder: &str) -> Result<String, String> {
    if sFolder.starts_with(['/', '\\']) || sFolder.contains('\0') || sFolder.split('/').any(|sPart| sPart == "..") { return Err("The folder on Overleaf must stay inside the project".into()); }
    let sName = sLocalPath.rsplit('/').next().unwrap_or_default();
    if matches!(sName, "" | "." | "..") { return Err(format!("'{sLocalPath}' names no file")); }
    let mut saParts: Vec<&str> = sFolder.split('/').filter(|sPart| !matches!(*sPart, "" | ".")).collect();
    saParts.push(sName);
    Ok(saParts.join("/"))
}

/// Sort the files of a push into new ones, ones that replace another version and unchanged ones.
/// `dictLocal` maps each local path to its git hash.
pub(crate) fn fjsonComparePush(dictRemote: &BTreeMap<String, String>, dictLocal: &BTreeMap<String, String>, sFolder: &str) -> Result<Value, String> {
    let mut jsonResult = json!({"listNew": [], "listOverwrite": [], "listUnchanged": []});
    for (sLocalPath, sLocalDigest) in dictLocal {
        let sRemotePath = fsReadRemotePath(sLocalPath, sFolder)?;
        let mut jsonFile = json!({"sLocalPath": sLocalPath, "sRemotePath": sRemotePath, "sLocalDigest": sLocalDigest});
        let sList = match dictRemote.get(&sRemotePath) {
            None => "listNew",
            Some(sRemoteDigest) => { jsonFile["sRemoteDigest"] = json!(sRemoteDigest); if sRemoteDigest == sLocalDigest { "listUnchanged" } else { "listOverwrite" } }
        };
        if let Some(listFiles) = jsonResult[sList].as_array_mut() { listFiles.push(jsonFile); }
    }
    Ok(jsonResult)
}

/// Give the hash of a file as it was last pushed, or nothing if none is recorded. The key is
/// the path in the project; older projects may have three other forms of it, beside a newer
/// entry without a hash. So the first form that has a hash counts. A record, an entry or a hash
/// of the wrong kind is an error. When the project folder is known, so is a path outside it or not in plain form, such
/// as `/w//a.pdf`: taken for a file without a record, it would hide a conflict.
fn fsFindPushedDigest<'a>(jsonStatus: &'a Value, sLocalPath: &str, sProjectFolder: &str) -> Result<&'a str, String> {
    let dictStatus = jsonStatus.as_object().ok_or("The project's record of pushes is damaged")?;
    let sFolder = sProjectFolder.trim_end_matches('/');
    let sKey = if sProjectFolder.is_empty() { sLocalPath } else { sLocalPath.strip_prefix(sFolder).and_then(|sRest| sRest.strip_prefix('/')).unwrap_or(sLocalPath) };
    if !sProjectFolder.is_empty() && sKey.split('/').any(|sPart| ["", ".", ".."].contains(&sPart)) { return Err(format!("The path '{sLocalPath}' is not a plain path in the project")); }
    let mut sPushed = "";
    for sForm in [sKey.to_string(), format!("/workspace/{sKey}"), format!("/{sKey}"), format!("{sFolder}/{sKey}")] {
        let sFound = match dictStatus.get(&sForm) {
            None | Some(Value::Null) => "",
            Some(Value::Object(dictEntry)) => match dictEntry.get("sOverleafLastPushedDigest") {
                None | Some(Value::Null) => "",
                Some(Value::String(sDigest)) => sDigest,
                Some(_) => return Err(format!("The record of the last push of '{sLocalPath}' is damaged")),
            },
            Some(_) => return Err(format!("The entry of '{sLocalPath}' in the record of pushes is damaged")),
        };
        if sPushed.is_empty() { sPushed = sFound; }
    }
    Ok(sPushed)
}

/// List the files that changed on Overleaf since vaibify last pushed them. `jsonStatus` is the
/// project's record. A file without a recorded push is no conflict: nothing is known of it.
/// Names are equal only letter by letter here. On a disk that takes `é` and `e` with an accent,
/// or `A` and `a`, for one name, the push can still replace a file that was not found, so it
/// must itself stop at a change that the user did not confirm.
pub(crate) fn flistFindConflicts(dictRemote: &BTreeMap<String, String>, saLocalPaths: &[String], tFolders: (&str, &str), jsonStatus: &Value) -> Result<Vec<Value>, String> {
    let (sProjectFolder, sFolder) = tFolders;
    let mut listConflicts = Vec::new();
    for sLocalPath in saLocalPaths {
        let sRemotePath = fsReadRemotePath(sLocalPath, sFolder)?;
        let sPushed = fsFindPushedDigest(jsonStatus, sLocalPath, sProjectFolder)?;
        if let Some(sCurrent) = dictRemote.get(&sRemotePath).filter(|sCurrent| !sPushed.is_empty() && *sCurrent != sPushed) {
            listConflicts.push(json!({"sLocalPath": sLocalPath, "sRemotePath": sRemotePath, "sBaselineDigest": sPushed, "sCurrentDigest": sCurrent}));
        }
    }
    Ok(listConflicts)
}

/// List the files whose place on Overleaf differs from an existing one only in capital letters.
/// Overleaf keeps such a pair as one file. A push makes a second name for it, or on a disk that
/// takes both names for one, replaces it.
pub(crate) fn flistFindCaseCollisions(dictRemote: &BTreeMap<String, String>, saLocalPaths: &[String], sFolder: &str) -> Result<Vec<Value>, String> {
    let mut dictSpelled = BTreeMap::new();
    for sPath in dictRemote.keys() { dictSpelled.entry(sPath.to_lowercase()).or_insert(sPath); }
    let mut listCollisions = Vec::new();
    for sLocalPath in saLocalPaths {
        let sRemotePath = fsReadRemotePath(sLocalPath, sFolder)?;
        if let Some(sExisting) = dictSpelled.get(&sRemotePath.to_lowercase()).filter(|sExisting| **sExisting != &sRemotePath) {
            listCollisions.push(json!({"sLocalPath": sLocalPath, "sTypedRemotePath": sRemotePath, "sCanonicalRemotePath": sExisting}));
        }
    }
    Ok(listCollisions)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fdictExample() -> BTreeMap<String, String> { [("figures/caf\u{e9}.pdf", "1"), ("figures/a.pdf", "2"), ("Top.pdf", "3")].map(|tFile| (tFile.0.to_string(), tFile.1.to_string())).into() }
    fn flistOf(saNames: &[&str]) -> Vec<String> { saNames.iter().map(|sName| sName.to_string()).collect() }

    #[test]
    fn fnReadTheFilesOfAnOverleafProject() {
        let sDigest = "a".repeat(40);
        let listEntries = flistReadTree(format!("100644 blob {sDigest}\tfigures/caf\u{e9} \"x\"\ty.pdf\0160000 commit {sDigest}\tsub\0").as_bytes()).unwrap();
        assert_eq!(listEntries, [json!({"sPath":"figures/caf\u{e9} \"x\"\ty.pdf", "sType":"blob", "sDigest":sDigest}), json!({"sPath":"sub", "sType":"commit", "sDigest":sDigest})]);
        assert_eq!(fdictIndexFiles(&listEntries).into_keys().collect::<Vec<_>>(), ["figures/caf\u{e9} \"x\"\ty.pdf"]);
        assert!(flistReadTree(b"").unwrap().is_empty());
        assert!(flistReadTree(format!("100644 blob {sDigest}\ta.p").as_bytes()).unwrap_err().contains("cut off"));
        for sLine in ["x".to_string(), format!("100644 blob {sDigest}\t"), format!("100644 blob\t{sDigest}"), format!("100644 blob {sDigest} 12\ta"), "100644 blob a\ta".to_string()] { assert!(!flistReadTree(format!("{sLine}\0").as_bytes()).unwrap_err().contains("cut off"), "{sLine}"); }
        for (sText, bGood) in [("aZ_9-", true), ("", false), ("a/b", false), ("a\n", false), ("\u{e9}", false)] { assert_eq!(fbIsProjectIdentifier(sText), bGood, "{sText}"); }
    }

    #[test]
    fn fnFindThePlaceWhereAPushWrites() {
        for sFolder in ["figures", "figures/", "./figures", "figures//", "figures/."] { assert_eq!(fsReadRemotePath("/w/a.pdf", sFolder).unwrap(), "figures/a.pdf", "{sFolder}"); }
        assert_eq!((fsReadRemotePath("a.pdf", "").unwrap(), fsReadRemotePath("/w/a.pdf", "x/y").unwrap()), ("a.pdf".into(), "x/y/a.pdf".into()));
        for (sPath, sFolder) in [("a", "/x"), ("a", "\\x"), ("a", "x/../y"), ("a", "x\0"), ("a/", "x"), ("", "x"), ("a/..", "x")] { assert!(fsReadRemotePath(sPath, sFolder).is_err(), "{sPath} {sFolder}"); }
    }

    #[test]
    fn fnSayWhatAPushWouldChange() {
        let dictLocal: BTreeMap<String, String> = [("/w/caf\u{e9}.pdf", "9"), ("/w/a.pdf", "2"), ("/w/n.pdf", "5")].map(|tFile| (tFile.0.to_string(), tFile.1.to_string())).into();
        let jsonFound = fjsonComparePush(&fdictExample(), &dictLocal, "figures/").unwrap();
        assert_eq!(jsonFound, json!({"listNew":[{"sLocalPath":"/w/n.pdf", "sRemotePath":"figures/n.pdf", "sLocalDigest":"5"}], "listOverwrite":[{"sLocalPath":"/w/caf\u{e9}.pdf", "sRemotePath":"figures/caf\u{e9}.pdf", "sLocalDigest":"9", "sRemoteDigest":"1"}], "listUnchanged":[{"sLocalPath":"/w/a.pdf", "sRemotePath":"figures/a.pdf", "sLocalDigest":"2", "sRemoteDigest":"2"}]}));
    }

    #[test]
    fn fnWarnWhenACoauthorEditedAFile() {
        let saPaths = flistOf(&["/w/caf\u{e9}.pdf", "/w/a.pdf", "/w/n.pdf"]);
        let fiFind = |jsonStatus: Value| flistFindConflicts(&fdictExample(), &saPaths, ("/w", "./figures"), &jsonStatus).map(|listFound| listFound.len());
        assert_eq!(flistFindConflicts(&fdictExample(), &saPaths, ("/w/", "figures/"), &json!({"caf\u{e9}.pdf":{"sOverleafLastPushedDigest":"0"}})).unwrap(), [json!({"sLocalPath":"/w/caf\u{e9}.pdf", "sRemotePath":"figures/caf\u{e9}.pdf", "sBaselineDigest":"0", "sCurrentDigest":"1"})]);
        assert_eq!((fiFind(json!({"/w/a.pdf":{"sOverleafLastPushedDigest":"2"}})), fiFind(json!({"/w/a.pdf":{"sOverleafLastPushedDigest":""}, "/w/n.pdf":{"sOverleafLastPushedDigest":"7"}})), fiFind(json!({}))), (Ok(0), Ok(0), Ok(0)));
        for sKey in ["a.pdf", "/workspace/a.pdf", "/a.pdf", "/w/a.pdf"] { assert_eq!(fiFind(json!({sKey:{"sOverleafLastPushedDigest":"0"}})), Ok(1), "{sKey}"); }
        assert_eq!((fiFind(json!({"a.pdf":null})), fiFind(json!({"w/a.pdf":{"sOverleafLastPushedDigest":"0"}}))), (Ok(0), Ok(0)));
        assert_eq!(flistFindConflicts(&fdictExample(), &saPaths, ("", "figures"), &json!({"/w/a.pdf":{"sOverleafLastPushedDigest":"0"}})).unwrap().len(), 1);
        for sPath in ["/w//a.pdf", "/w/./a.pdf", "/w/x/../a.pdf", "/other/a.pdf", "/w/"] { assert!(flistFindConflicts(&fdictExample(), &flistOf(&[sPath]), ("/w", "figures"), &json!({"a.pdf":{"sOverleafLastPushedDigest":"0"}})).is_err(), "{sPath}"); }
        for jsonNewer in [json!({"sOverleafLastPushedDigest":""}), json!({}), Value::Null] { assert_eq!(fiFind(json!({"a.pdf":jsonNewer, "/w/a.pdf":{"sOverleafLastPushedDigest":"0"}})), Ok(1)); }
        assert_eq!(fiFind(json!({"a.pdf":{"sOverleafLastPushedDigest":"2"}, "/w/a.pdf":{"sOverleafLastPushedDigest":"0"}})), Ok(0));
        for jsonDamaged in [json!({"a.pdf":{"sOverleafLastPushedDigest":"2"}, "/w/a.pdf":7}), json!({"a.pdf":{"sOverleafLastPushedDigest":7}}), json!({"a.pdf":"x"}), json!({"a.pdf":[]}), json!([]), json!("x"), Value::Null] { assert!(fiFind(jsonDamaged.clone()).is_err(), "{jsonDamaged}"); }
    }

    #[test]
    fn fnWarnAboutAnotherSpellingOfAFile() {
        assert_eq!(flistFindCaseCollisions(&fdictExample(), &flistOf(&["/w/A.pdf", "/w/a.pdf", "/w/n.pdf"]), "Figures").unwrap(), [json!({"sLocalPath":"/w/A.pdf", "sTypedRemotePath":"Figures/A.pdf", "sCanonicalRemotePath":"figures/a.pdf"}), json!({"sLocalPath":"/w/a.pdf", "sTypedRemotePath":"Figures/a.pdf", "sCanonicalRemotePath":"figures/a.pdf"})]);
        assert!(flistFindCaseCollisions(&fdictExample(), &flistOf(&["/w/a.pdf"]), "figures/").unwrap().is_empty());
    }
}
