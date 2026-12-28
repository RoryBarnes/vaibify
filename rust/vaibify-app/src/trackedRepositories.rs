//! Which repositories of a workspace the page shows, and what it says about them. The researcher
//! tracks or ignores a repository; the choice is kept in a small record in the workspace. Whatever
//! the project itself was set up with counts as tracked until it is ignored. A repository counts as
//! changed only when something else than the remains of a build or an installation differs.
#![forbid(unsafe_code)]

use std::collections::{BTreeMap, BTreeSet};
use serde_json::{json, Value};

/// Where the record lies below the folder of the repositories.
pub(crate) const S_RECORD_PATH: &str = ".vaibify/tracked_repos.json";
const S_DAMAGED: &str = "The record of tracked repositories, .vaibify/tracked_repos.json in the workspace, is damaged. Rename or delete it, and choose again which repositories to track or ignore.";
const S_TRACKED: &str = "listTracked";
const S_IGNORED: &str = "listIgnored";
const LIST_BUILD_ENDINGS: [&str; 14] = [".egg-info", ".pyc", ".o", ".so", ".dylib", ".a", ".aux", ".log", ".bbl", ".blg", ".synctex.gz", ".fls", ".fdb_latexmk", ".Rcheck"];
const LIST_BUILD_FOLDERS: [&str; 5] = ["__pycache__", "build", "dist", ".pytest_cache", ".Rproj.user"];

/// Say whether a path is what a build, an installation or a tool leaves behind.
fn fbIsBuildProduct(sPath: &str) -> bool {
    let sPath = sPath.trim_end_matches('/').replace('\\', "/");
    [".Rhistory", ".RData"].contains(&sPath.as_str()) || sPath.starts_with(".dvc/tmp")
        || LIST_BUILD_ENDINGS.iter().any(|sEnding| sPath.ends_with(sEnding))
        || sPath.split('/').any(|sPart| LIST_BUILD_FOLDERS.contains(&sPart) || sPart.ends_with(".egg-info"))
}

/// Say whether `git status --porcelain` names a change that the researcher made.
fn fbHasSourceChanges(sStatus: &str) -> bool {
    sStatus.lines().any(|sLine| {
        // Two letters and a space stand before the path. A renamed file has its new path last.
        let sPaths = sLine.char_indices().nth(3).map_or("", |(iStart, _)| &sLine[iStart..]);
        let sPath = sPaths.rsplit_once(" -> ").map_or(sPaths, |(_, sNew)| sNew);
        !sPath.is_empty() && !fbIsBuildProduct(sPath)
    })
}

/// The container writes the record, so a name in it could lead anywhere.
fn fbIsFolderName(sName: &str) -> bool { !["", ".", ".."].contains(&sName) && !sName.contains(['/', '\0']) }

fn fsReadName(jsonEntry: &Value) -> &str { jsonEntry["sName"].as_str().unwrap_or("") }

/// Read the record without the entries that name no folder. Nothing means that there is none yet. A
/// damaged record, or a file that the caller could not read at all, must not be taken for a missing
/// one: ignored repositories would count as tracked and could be pushed, and the next choice would be
/// written over all earlier ones. The caller shows the reason and refuses pushes, choices, adoptions
/// and councils.
pub(crate) fn foptionaljsonReadRecord(baContent: &[u8]) -> Result<Option<Value>, String> {
    if baContent.trim_ascii().is_empty() { return Ok(None); }
    let mut jsonRecord: Value = serde_json::from_slice(baContent).unwrap_or(Value::Null);
    let Some(dictRecord) = jsonRecord.as_object_mut() else { return Err(S_DAMAGED.into()) };
    for sList in [S_TRACKED, S_IGNORED] {
        let mut listEntries = match dictRecord.get(sList) {
            None => vec![],
            Some(Value::Array(listAll)) => listAll.clone(),
            Some(_) => return Err(S_DAMAGED.into()),
        };
        listEntries.retain(|jsonEntry| fbIsFolderName(fsReadName(jsonEntry)));
        dictRecord.insert(sList.into(), Value::Array(listEntries));
    }
    dictRecord.entry("iSchemaVersion").or_insert(json!(1));
    Ok(Some(jsonRecord))
}

fn fbLists(jsonRecord: &Value, sList: &str, sName: &str) -> bool { jsonRecord[sList].as_array().into_iter().flatten().any(|jsonEntry| fsReadName(jsonEntry) == sName) }

fn fnAdd(jsonRecord: &mut Value, sList: &str, sName: &str, jsonEntry: Value) {
    if fbLists(jsonRecord, sList, sName) { return; }
    if let Some(listEntries) = jsonRecord.get_mut(sList).and_then(Value::as_array_mut) { listEntries.push(jsonEntry); }
}

fn fnRemove(jsonRecord: &mut Value, sList: &str, sName: &str) {
    if let Some(listEntries) = jsonRecord.get_mut(sList).and_then(Value::as_array_mut) { listEntries.retain(|jsonEntry| fsReadName(jsonEntry) != sName); }
}

/// Complete the record: without one, every repository that was found is tracked, so the caller must not
/// take a failed search for an empty workspace. What the project was set up with is tracked too unless
/// it is ignored. For showing the page and for asking whether a repository is tracked, the folder of
/// the open project is expected as well; before a choice is saved it is not. Adopting a project asks the
/// record as it is stored. One lock covers reading, choosing and saving.
pub(crate) fn fjsonCompleteRecord(optionaljsonRecord: Option<Value>, saFound: &[String], saExpected: &[String]) -> Value {
    let mut saMissing = saExpected.to_vec();
    let mut jsonRecord = optionaljsonRecord.unwrap_or_else(|| {
        saMissing.splice(0..0, saFound.iter().cloned());
        json!({"iSchemaVersion": 1, S_TRACKED: [], S_IGNORED: []})
    });
    for sName in &saMissing {
        if !fbLists(&jsonRecord, S_IGNORED, sName) { fnAdd(&mut jsonRecord, S_TRACKED, sName, json!({"sName": sName, "sUrl": null})); }
    }
    jsonRecord
}

/// Name the folders of the repositories that a container clones at its start. One that lies deeper
/// or is hidden is never found in the workspace, and would look as if it were missing.
pub(crate) fn flistNameClonedFolders(listRepositories: &[Value]) -> Vec<String> {
    let fsName = |jsonRepository: &Value| ["sDestination", "sName"].iter().find_map(|sField| jsonRepository[*sField].as_str().filter(|sName| !sName.is_empty())).unwrap_or("").to_owned();
    listRepositories.iter().map(fsName).filter(|sName| !sName.is_empty() && !sName.starts_with('.') && !sName.contains('/')).collect()
}

/// Name the repository of the open project if it lies directly in the folder of the repositories.
pub(crate) fn foptionalsNameOwnFolder<'a>(sProjectPath: &'a str, sRoot: &str) -> Option<&'a str> {
    let sRoot = sRoot.trim_end_matches('/');
    let (sParent, sName) = sProjectPath.trim_end_matches('/').rsplit_once('/')?;
    (!sRoot.is_empty() && sParent.trim_end_matches('/') == sRoot && !sName.starts_with('.')).then_some(sName)
}

pub(crate) fn fbIsTracked(jsonRecord: &Value, sName: &str) -> bool { fbLists(jsonRecord, S_TRACKED, sName) }

/// Track a repository. The caller checks its name first, also before ignoring it, and that it exists.
pub(crate) fn fnTrack(jsonRecord: &mut Value, sName: &str, optionalsUrl: Option<&str>) {
    fnRemove(jsonRecord, S_IGNORED, sName);
    fnAdd(jsonRecord, S_TRACKED, sName, json!({"sName": sName, "sUrl": optionalsUrl}));
}

pub(crate) fn fnIgnore(jsonRecord: &mut Value, sName: &str) {
    fnRemove(jsonRecord, S_TRACKED, sName);
    fnAdd(jsonRecord, S_IGNORED, sName, json!({"sName": sName}));
}

/// Leave a repository undecided again. One that the project was set up with is tracked again at once.
pub(crate) fn fnUntrack(jsonRecord: &mut Value, sName: &str) { fnRemove(jsonRecord, S_TRACKED, sName); }

/// Describe one tracked repository. What git said belongs to it by its path and never by its place
/// in the answer, which can be short.
fn fjsonDescribeTracked(jsonEntry: &Value, optionaljsonStatus: Option<&Value>, bFound: bool) -> Value {
    let jsonStatus = optionaljsonStatus.filter(|jsonStatus| jsonStatus["bMissing"] == false).unwrap_or(&Value::Null);
    let foptionalsRead = |jsonSource: &Value, sField: &str| jsonSource[sField].as_str().map(|sText| sText.trim().to_owned());
    let optionalsUrl = jsonEntry["sUrl"].as_str().filter(|sUrl| !sUrl.is_empty()).map(str::to_owned).or_else(|| foptionalsRead(jsonStatus, "sUrl").filter(|sUrl| !sUrl.is_empty()));
    let optionalsBranch = foptionalsRead(jsonStatus, "sBranch").or_else(|| jsonStatus.is_object().then(String::new));
    json!({"sName": jsonEntry["sName"], "sUrl": optionalsUrl, "sBranch": optionalsBranch, "bDirty": fbHasSourceChanges(jsonStatus["sPorcelain"].as_str().unwrap_or("")), "bMissing": !bFound})
}

/// Describe all folders of the workspace for the page: tracked, ignored, not decided yet, and
/// folders without a repository.
pub(crate) fn fjsonDescribeWorkspace(jsonRecord: &Value, sRoot: &str, setFound: &BTreeSet<String>, saOtherFolders: &[String], listStatuses: &[Value]) -> Value {
    let dictStatuses: BTreeMap<&str, &Value> = listStatuses.iter().filter_map(|jsonStatus| Some((jsonStatus["sPath"].as_str()?, jsonStatus))).collect();
    let listTracked: Vec<Value> = jsonRecord[S_TRACKED].as_array().into_iter().flatten().map(|jsonEntry| {
        let sName = fsReadName(jsonEntry);
        fjsonDescribeTracked(jsonEntry, dictStatuses.get(format!("{}/{sName}", sRoot.trim_end_matches('/')).as_str()).copied(), setFound.contains(sName))
    }).collect();
    let listIgnored: Vec<&Value> = jsonRecord[S_IGNORED].as_array().into_iter().flatten().map(|jsonEntry| &jsonEntry["sName"]).collect();
    let fbIsUndecided = |sName: &String| !fbLists(jsonRecord, S_TRACKED, sName) && !fbLists(jsonRecord, S_IGNORED, sName);
    let listUndecided: Vec<Value> = setFound.iter().filter(|sName| fbIsUndecided(sName)).map(|sName| json!({"sName": sName})).collect();
    let listOthers: Vec<Value> = saOtherFolders.iter().filter(|sName| !setFound.contains(*sName) && fbIsUndecided(sName)).map(|sName| json!({"sName": sName})).collect();
    json!({"listTracked": listTracked, "listIgnored": listIgnored, "listUndecided": listUndecided, "listNonRepoDirs": listOthers})
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fsaOwn(saNames: &[&str]) -> Vec<String> { saNames.iter().map(|sName| (*sName).to_owned()).collect() }

    #[test]
    fn fnTellSourceChangesFromTheRemainsOfABuild() {
        for sStatus in ["", "?? build/\n M a/dist/b.js\n", " M paper.aux\n?? x.egg-info/PKG", "R  a.py -> b.pyc", "?? .dvc/tmp/lock\n?? deps/build.log\n?? .RData", " M"] { assert!(!fbHasSourceChanges(sStatus), "{sStatus}"); }
        for sStatus in [" M builder/a.py", "?? build/\n M model.py", "R  b.pyc -> a.py", "?? sub/.RData", " M paper.pdf", " M \u{e9}"] { assert!(fbHasSourceChanges(sStatus), "{sStatus}"); }
    }

    #[test]
    fn fnKeepTheChoicesOfTheResearcher() {
        let mut jsonRecord = fjsonCompleteRecord(None, &fsaOwn(&["one", "two"]), &fsaOwn(&["two", "setUp"]));
        assert!(["one", "two", "setUp"].iter().all(|sName| fbIsTracked(&jsonRecord, sName)) && jsonRecord["listTracked"].as_array().unwrap().len() == 3);
        fnIgnore(&mut jsonRecord, "setUp");
        fnUntrack(&mut jsonRecord, "one");
        // The researcher's choice stays when the record is read and completed again.
        let optionaljsonAgain = foptionaljsonReadRecord(jsonRecord.to_string().as_bytes()).unwrap();
        let mut jsonAgain = fjsonCompleteRecord(optionaljsonAgain, &fsaOwn(&["one", "two"]), &fsaOwn(&["setUp"]));
        assert_eq!(jsonAgain, jsonRecord);
        fnTrack(&mut jsonAgain, "setUp", Some("address"));
        assert_eq!(jsonAgain, json!({"iSchemaVersion": 1, "listIgnored": [], "listTracked": [{"sName": "two", "sUrl": null}, {"sName": "setUp", "sUrl": "address"}]}));
    }

    #[test]
    fn fnRefuseNamesThatLeadElsewhere() {
        let jsonRecord = foptionaljsonReadRecord(br#"{"listTracked": [{"sName": "../x"}, {"sName": "/etc"}, {"sName": ".."}, {}, 5, {"sName": "good", "sNote": "kept"}]}"#).unwrap().unwrap();
        assert_eq!(jsonRecord, json!({"iSchemaVersion": 1, "listIgnored": [], "listTracked": [{"sName": "good", "sNote": "kept"}]}));
        assert!(["", " \n"].iter().all(|sBlank| foptionaljsonReadRecord(sBlank.as_bytes()) == Ok(None)));
        for sContent in ["[]", "{", "{\"listIgnored\": 7}", "{\"listTracked\": null}", "{\"listIgnored\": NaN}"] { assert!(foptionaljsonReadRecord(sContent.as_bytes()).unwrap_err().contains("is damaged"), "{sContent}"); }
        let listCloned = [json!({"sName": "a", "sDestination": ".claude"}), json!({"sName": "b", "sDestination": "deep/b"}), json!({"sName": "c", "sDestination": "moved"}), json!({"sName": "d", "sDestination": ""})];
        assert_eq!(flistNameClonedFolders(&listCloned), ["moved", "d"]);
        assert_eq!((foptionalsNameOwnFolder("/workspace/one/", "/workspace"), foptionalsNameOwnFolder("/workspace/one/two", "/workspace"), foptionalsNameOwnFolder("/workspace", "/workspace")), (Some("one"), None, None));
    }

    #[test]
    fn fnGiveEachRepositoryItsOwnStatus() {
        let jsonRecord = json!({"listTracked": [{"sName": "gone", "sUrl": "kept"}, {"sName": "one", "sUrl": null}, {"sName": "two", "sUrl": "own"}], "listIgnored": [{"sName": "quiet"}]});
        let listStatuses = [json!({"sPath": "/w/two", "bMissing": false, "sBranch": "main\n", "sPorcelain": " M a.py", "sUrl": "live"}), json!({"sPath": "/w/one", "bMissing": false, "sBranch": "dev", "sPorcelain": "", "sUrl": "live\n"})];
        let setFound = BTreeSet::from(["one", "two", "quiet", "new"].map(str::to_owned));
        assert_eq!(fjsonDescribeWorkspace(&jsonRecord, "/w", &setFound, &fsaOwn(&["plain", "quiet", "gone"]), &listStatuses), json!({
            "listTracked": [{"sName": "gone", "sUrl": "kept", "sBranch": null, "bDirty": false, "bMissing": true}, {"sName": "one", "sUrl": "live", "sBranch": "dev", "bDirty": false, "bMissing": false}, {"sName": "two", "sUrl": "own", "sBranch": "main", "bDirty": true, "bMissing": false}],
            "listIgnored": ["quiet"], "listUndecided": [{"sName": "new"}], "listNonRepoDirs": [{"sName": "plain"}]}));
    }
}
