//! Check that the coding agents, which are installed above a project's environment, cannot
//! change what the environment computes. A layer can reach a computation by changing a file
//! that the environment holds, or by adding one where a program searches. Nothing here reads
//! an image: the caller gives the layers.
#![forbid(unsafe_code)]

use std::collections::{BTreeMap, BTreeSet};
use serde_json::Value;
use crate::imageDeposit::fsTrim;

const SA_BOOKKEEPING: [&str; 7] = ["/var/lib/dpkg/", "/var/lib/apt/", "/var/log/", "/var/cache/", "/tmp/", "/var/tmp/", "/run/"];
const SA_STARTUP_NAMES: [&str; 4] = [".bashrc", ".profile", ".bash_profile", ".bash_login"];
const SA_STARTUP_FILES: [&str; 2] = ["/etc/bash.bashrc", "/etc/profile"];
const SA_SEARCHED: [&str; 8] = ["/etc/profile.d", "/etc/ld.so.conf.d", "/etc/fonts", "/usr/share/fonts", "/usr/local/share/fonts", "/usr/lib/R/site-library", "/usr/local/lib/R/site-library", "/usr/lib/R/library"];
const SA_SEARCHED_IN_HOME: [&str; 6] = [".fonts", ".local/share/fonts", ".config/matplotlib", ".julia", ".Rprofile", ".Renviron"];
const SA_SEARCHED_FILES: [&str; 2] = ["/etc/ld.so.preload", "/etc/environment"];
const SA_LIBRARIES: [&str; 5] = ["/lib", "/lib64", "/usr/lib", "/usr/lib64", "/usr/local/lib"];
const SA_SETTINGS: [&str; 4] = ["Entrypoint", "Cmd", "User", "WorkingDir"];

/// The only paths that vaibify's own stage may add or replace. A last `/` covers a folder and
/// all below it; `*` is the name of one folder.
const SA_TOOLS: [&str; 9] = ["/usr/local/bin/entrypoint.sh", "/usr/local/bin/vaibify-do", "/home/*/checkIsolation.sh", "/usr/share/vaibify/skills/", "/usr/share/vaibify/docs/", "/usr/share/vaibify/overleafSync.py", "/usr/share/vaibify/latexConnector.py", "/usr/share/vaibify/zenodoClient.py", "/usr/share/vaibify/credentialRedactor.py"];

#[derive(Clone, Copy, PartialEq, Debug)]
pub(crate) enum LayerKind { File, Folder, Link }

/// One path of a layer. `optionalbaText` holds the bytes of a shell's startup file, which are
/// compared line by line; every other file has none.
#[derive(Clone)]
pub(crate) struct LayerEntry {
    pub(crate) recordKind: LayerKind,
    pub(crate) iMode: u32,
    pub(crate) iUser: u64,
    pub(crate) iGroup: u64,
    pub(crate) optionalbaText: Option<Vec<u8>>,
}

/// One layer. It can remove a path of a lower layer, or all that lower layers hold in a
/// folder, and write the same path again, so what it removes is kept apart.
#[derive(Default)]
pub(crate) struct ImageLayer {
    dictPaths: BTreeMap<String, LayerEntry>,
    setRemoved: BTreeSet<String>,
    setEmptied: BTreeSet<String>,
}

impl ImageLayer {
    /// Add one member of the layer's archive, by the name that the archive gives. A name that
    /// leaves the image is refused.
    pub(crate) fn fnAddMember(&mut self, sName: &str, recordEntry: LayerEntry) -> Result<(), String> {
        let mut saParts: Vec<&str> = sName.split('/').filter(|sPart| !sPart.is_empty() && *sPart != ".").collect();
        if saParts.contains(&"..") { return Err(format!("A layer names a path outside the image: {sName:?}")); }
        let sLast = saParts.pop().unwrap_or("");
        let sFolder = saParts.iter().map(|sPart| format!("/{sPart}")).collect::<String>();
        if sLast == ".wh..wh..opq" { self.setEmptied.insert(if sFolder.is_empty() { "/".into() } else { sFolder }); }
        else if let Some(sTarget) = sLast.strip_prefix(".wh.") { self.setRemoved.insert(format!("{sFolder}/{sTarget}")); }
        else { self.dictPaths.insert(format!("{sFolder}/{sLast}"), recordEntry); }
        Ok(())
    }
}

fn ftSplitPath(sPath: &str) -> (&str, &str) {
    match sPath.rsplit_once('/') { Some(("", sName)) => ("/", sName), Some(tParts) => tParts, None => ("", sPath) }
}

fn fbLiesIn(sPath: &str, sFolder: &str) -> bool { sPath == sFolder || sPath.strip_prefix(sFolder).is_some_and(|sRest| sRest.starts_with('/')) }

/// Report whether vaibify's own stage may add or replace this path.
fn fbIsTool(sPath: &str) -> bool {
    SA_TOOLS.iter().any(|sTool| match sTool.strip_suffix('/') {
        Some(sFolder) => fbLiesIn(sPath, sFolder),
        None => sTool.split('/').count() == sPath.split('/').count() && sTool.split('/').zip(sPath.split('/')).all(|(sWanted, sPart)| sWanted == "*" || sWanted == sPart),
    })
}

/// Report whether a removal touches only what lies in one of these folders. The folder itself
/// may be emptied but not removed.
fn fbRemovesOnlyIn(saFolders: &[&str], sPath: &str, bEmptied: bool) -> bool {
    saFolders.iter().filter(|sFolder| sFolder.ends_with('/')).any(|sFolder| sPath.starts_with(sFolder) || (bEmptied && fbLiesIn(sPath, sFolder.trim_end_matches('/'))))
}

fn fsFindHome(sPath: &str) -> String {
    let saParts: Vec<&str> = sPath.split('/').collect();
    match saParts[..] {
        ["", "root", _, ..] => "/root".into(),
        ["", "home", sUser, _, ..] => format!("/home/{sUser}"),
        _ => String::new(),
    }
}

/// Report whether a shell reads this file when it starts, so that its lines are compared.
pub(crate) fn fbIsStartupFile(sPath: &str) -> bool {
    let (sFolder, sName) = ftSplitPath(sPath);
    SA_STARTUP_FILES.contains(&sPath) || (SA_STARTUP_NAMES.contains(&sName) && !sFolder.is_empty() && fsFindHome(sPath) == sFolder)
}

fn fnRemoveBelow(dictPaths: &mut BTreeMap<String, LayerEntry>, sFolder: &str) {
    let sStart = format!("{}/", sFolder.trim_end_matches('/'));
    dictPaths.retain(|sPath, _| !sPath.starts_with(&sStart));
}

/// Give the files that the environment's layers leave, from the lowest layer up. What a layer
/// removes is only what lower layers held.
fn fdictMergeLayers(listLayers: &[ImageLayer]) -> BTreeMap<String, LayerEntry> {
    let mut dictMerged = BTreeMap::new();
    for recordLayer in listLayers {
        for sPath in &recordLayer.setRemoved { dictMerged.remove(sPath); }
        for sPath in recordLayer.setRemoved.iter().chain(&recordLayer.setEmptied) { fnRemoveBelow(&mut dictMerged, sPath); }
        dictMerged.extend(recordLayer.dictPaths.iter().map(|(sPath, recordEntry)| (sPath.clone(), recordEntry.clone())));
    }
    dictMerged
}

fn fbNamesPython(sPart: &str) -> bool { sPart.strip_prefix("python").is_some_and(|sVersion| sVersion.bytes().all(|iByte| iByte.is_ascii_digit() || iByte == b'.')) }

/// Give the folder of Python packages that holds this path, if Python searches it: one that
/// the environment already has, or a user's or system's own. An agent's private one is not.
fn fsFindPackages(sPath: &str, dictBase: &BTreeMap<String, LayerEntry>) -> String {
    let saParts: Vec<&str> = sPath.split('/').collect();
    for (iPart, sPart) in saParts.iter().enumerate().take(saParts.len() - 1).filter(|(_, sPart)| ["site-packages", "dist-packages"].contains(*sPart)) {
        let sFolder = format!("{}/{sPart}", saParts[..iPart].join("/"));
        let sLibrary = saParts[..iPart.saturating_sub(1)].join("/");
        let bSearched = fbNamesPython(saParts[iPart.saturating_sub(1)]) && (["/usr/lib", "/usr/local/lib"].contains(&sLibrary.as_str()) || (!fsFindHome(sPath).is_empty() && sLibrary == format!("{}/.local/lib", fsFindHome(sPath))));
        if bSearched || dictBase.get(&sFolder).is_some_and(|recordEntry| recordEntry.recordKind == LayerKind::Folder) { return sFolder; }
    }
    String::new()
}

fn fbIsSharedLibrary(sName: &str) -> bool {
    sName.ends_with(".so") || sName.rsplit_once(".so.").is_some_and(|(_, sVersion)| !sVersion.is_empty() && sVersion.bytes().all(|iByte| iByte.is_ascii_digit() || iByte == b'.'))
}

/// Report whether the loader searches this folder, also one named for a kind of processor.
fn fbIsLibraryFolder(sFolder: &str) -> bool {
    let (sParent, sName) = ftSplitPath(sFolder);
    let bNamesProcessor = sName.split_once("-linux-").is_some_and(|(sMachine, sKind)| !sMachine.is_empty() && !sKind.is_empty() && sKind.bytes().all(|iByte| iByte.is_ascii_lowercase()) && sMachine.bytes().all(|iByte| iByte.is_ascii_lowercase() || iByte.is_ascii_digit() || iByte == b'_'));
    SA_LIBRARIES.contains(&sFolder) || (["/lib", "/usr/lib"].contains(&sParent) && bNamesProcessor)
}

/// Report whether a program that searches a folder would come through this path, so that a
/// link here would send it somewhere else.
fn fbLeadsToSearch(sPath: &str) -> bool {
    let sHome = fsFindHome(&format!("{sPath}/x"));
    let sLibrary = format!("{sHome}/.local/lib");
    let saParts: Vec<&str> = sPath.split('/').collect();
    let bLeadsToPackages = ["/usr/lib", "/usr/local/lib", sLibrary.as_str()].iter().any(|sFolder| sPath.strip_prefix(*sFolder).and_then(|sRest| sRest.strip_prefix('/')).is_some_and(|sRest| fbNamesPython(sRest.split('/').next().unwrap_or("")) && sRest.split('/').count() <= 2));
    let listHome = SA_SEARCHED_IN_HOME.iter().chain(&[".local/lib"]).map(|sName| format!("{sHome}/{sName}"));
    bLeadsToPackages || fbIsLibraryFolder(sPath) || (saParts.len() <= 3 && ["root", "home"].contains(&saParts[1]) && (saParts.len() == 2 || saParts[1] == "home"))
        || SA_SEARCHED.iter().chain(&SA_LIBRARIES).any(|sFolder| fbLiesIn(sFolder, sPath)) || (!sHome.is_empty() && listHome.into_iter().any(|sFolder| fbLiesIn(&sFolder, sPath)))
}

/// Say where a program would find an added path without being told, or give nothing.
fn fsDescribeSearch(sPath: &str, dictBase: &BTreeMap<String, LayerEntry>) -> String {
    if SA_SEARCHED_FILES.contains(&sPath) { return "is read by the loader or every login shell".into(); }
    let sHome = fsFindHome(sPath);
    let listHome = SA_SEARCHED_IN_HOME.iter().filter(|_| !sHome.is_empty()).map(|sName| format!("{sHome}/{sName}"));
    if let Some(sFolder) = SA_SEARCHED.iter().map(|sFolder| sFolder.to_string()).chain(listHome).find(|sFolder| fbLiesIn(sPath, sFolder)) { return format!("adds to {sFolder}, which programs search"); }
    let sPackages = fsFindPackages(sPath, dictBase);
    if !sPackages.is_empty() { return format!("adds to the Python package directory {sPackages}"); }
    let (sFolder, sName) = ftSplitPath(sPath);
    if fbIsSharedLibrary(sName) && fbIsLibraryFolder(sFolder) { return format!("adds a shared library to {sFolder}, which the loader searches"); }
    String::new()
}

/// Judge one path that an agent's layer writes against the environment. A startup file is
/// judged by its lines, elsewhere.
fn foptionaltJudgePath(sPath: &str, recordEntry: &LayerEntry, dictBase: &BTreeMap<String, LayerEntry>) -> Option<(&'static str, String, String)> {
    if SA_BOOKKEEPING.iter().any(|sFolder| fbLiesIn(sPath, sFolder.trim_end_matches('/'))) || fbIsStartupFile(sPath) { return None; }
    if let Some(recordOld) = dictBase.get(sPath) {
        if recordEntry.recordKind != LayerKind::Folder || recordOld.recordKind != LayerKind::Folder { return Some(("overwrites", sPath.into(), "replaces a file the environment holds".into())); }
        if (recordEntry.iMode, recordEntry.iUser, recordEntry.iGroup) == (recordOld.iMode, recordOld.iUser, recordOld.iGroup) { return None; }
        return Some(("overwrites", sPath.into(), "changes a directory's permissions or owner".into()));
    }
    if recordEntry.recordKind == LayerKind::Link && fbLeadsToSearch(sPath) { return Some(("searched", sPath.into(), "is a link where programs search".into())); }
    Some(fsDescribeSearch(sPath, dictBase)).filter(|sSearch| !sSearch.is_empty()).map(|sSearch| ("searched", sPath.into(), sSearch))
}

/// Report whether this names a folder from the top, without a part that leads elsewhere.
fn fbNamesFolder(sFolder: &str) -> bool { sFolder.strip_prefix('/').is_some_and(|sRest| sRest.trim_end_matches('/').split('/').all(|sPart| !["", ".", ".."].contains(&sPart))) }

/// Read the folder that a new line of a startup file puts first on `PATH`. A blank line or a
/// comment gives an empty name. Nothing means that the line does something else, or that a
/// shell might read it in another way than vaibify does. A shell knows only the space and the tab
/// as blanks: after another one, what looks like a comment can be a command.
fn foptionalsReadPathLine(sLine: &str, sHome: &str) -> Option<String> {
    if sLine.contains(|sCharacter| sCharacter != ' ' && sCharacter != '\t' && (char::is_whitespace(sCharacter) || char::is_control(sCharacter))) { return None; }
    let sBare = sLine.trim_matches([' ', '\t']);
    if sBare.is_empty() || sBare.starts_with('#') { return Some(String::new()); }
    let sSetting = sBare.strip_prefix("export")?.strip_prefix([' ', '\t'])?.trim_start_matches([' ', '\t']).strip_prefix("PATH=")?;
    let sValue = sSetting.strip_prefix('"').map_or(Some(sSetting), |sRest| sRest.strip_suffix('"'))?;
    let sNamed = sValue.strip_suffix(":$PATH").or_else(|| sValue.strip_suffix(":${PATH}"))?;
    let optionalsInHome = ["$HOME", "${HOME}", "~"].iter().find_map(|sWord| sNamed.strip_prefix(sWord)).filter(|sRest| !sHome.is_empty() && sRest.starts_with('/') && !sSetting.starts_with("\"~"));
    let sFolder = optionalsInHome.map_or(sNamed.to_string(), |sRest| format!("{sHome}{sRest}"));
    let bPlain = sFolder.chars().all(|sCharacter| !sCharacter.is_ascii() || sCharacter.is_ascii_alphanumeric() || "_./+@%,-".contains(sCharacter));
    (bPlain && fbNamesFolder(&sFolder)).then(|| sFolder.trim_end_matches('/').to_string())
}

/// Judge the startup files that the agents leave: they may only gain lines that put a folder
/// first on `PATH`. The second value names those folders.
fn ftJudgeStartup(dictBase: &BTreeMap<String, LayerEntry>, dictAgents: &BTreeMap<String, LayerEntry>) -> (Vec<(&'static str, String, String)>, Vec<String>) {
    let (mut listFaults, mut saFolders) = (Vec::new(), Vec::new());
    for (sPath, recordEntry) in dictAgents.iter().filter(|(sPath, _)| fbIsStartupFile(sPath)) {
        let optionalbaOld = dictBase.get(sPath).map_or(Some(&[][..]), |recordOld| recordOld.optionalbaText.as_deref());
        let optionalbaNew = recordEntry.optionalbaText.as_deref().filter(|_| recordEntry.recordKind == LayerKind::File);
        let optionalbaAdded = optionalbaNew.zip(optionalbaOld).and_then(|(baNew, baOld)| baNew.strip_prefix(baOld).filter(|baAdded| baAdded.is_empty() || baOld.is_empty() || baOld.ends_with(b"\n") || baAdded.starts_with(b"\n")));
        let Some(baAdded) = optionalbaAdded else {
            listFaults.push(("startup", sPath.clone(), "rewrites a shell startup file".into()));
            continue;
        };
        for sLine in String::from_utf8_lossy(baAdded).split('\n') {
            match foptionalsReadPathLine(sLine, &fsFindHome(sPath)) {
                None => listFaults.push(("startup", sPath.clone(), format!("adds the line {:?}", sLine.trim_matches([' ', '\t'])))),
                Some(sFolder) if !sFolder.is_empty() => saFolders.push(sFolder),
                Some(_) => {}
            }
        }
    }
    (listFaults, saFolders)
}

fn fdictReadVariables(jsonConfig: &Value) -> Result<BTreeMap<&str, &str>, String> {
    let listSettings = match &jsonConfig["Env"] { Value::Null => return Ok(BTreeMap::new()), jsonList => jsonList.as_array().ok_or("The image's variables are damaged")? };
    listSettings.iter().map(|jsonSetting| jsonSetting.as_str().map(|sSetting| sSetting.split_once('=').unwrap_or((sSetting, ""))).ok_or("The image's variables are damaged".to_string())).collect()
}

fn flistReadPath<'a>(dictVariables: &BTreeMap<&str, &'a str>) -> Vec<&'a str> {
    let mut saFolders: Vec<&str> = Vec::new();
    for sFolder in dictVariables.get("PATH").copied().unwrap_or("").split(':').filter(|sFolder| !sFolder.is_empty()) {
        if !saFolders.contains(&sFolder) { saFolders.push(sFolder); }
    }
    saFolders
}

/// Compare the settings of the two images. They must be the same, but the agents may put
/// folders first on `PATH`; the second value names those.
fn ftCompareSettings(jsonBase: &Value, jsonAgents: &Value) -> Result<(Vec<(&'static str, String, String)>, Vec<String>), String> {
    let mut listFaults: Vec<(&'static str, String, String)> = SA_SETTINGS.iter().filter(|sSetting| jsonBase[**sSetting] != jsonAgents[**sSetting]).map(|sSetting| ("settings", sSetting.to_string(), format!("changes the image's {sSetting}"))).collect();
    let (dictBase, dictAgents) = (fdictReadVariables(jsonBase)?, fdictReadVariables(jsonAgents)?);
    let setNames: BTreeSet<&str> = dictBase.keys().chain(dictAgents.keys()).copied().filter(|sName| *sName != "PATH").collect();
    let fbMayAdd = |sName: &str| sName == "NPM_CONFIG_PREFIX" && !dictBase.contains_key(sName);
    listFaults.extend(setNames.into_iter().filter(|sName| dictBase.get(sName) != dictAgents.get(sName) && !fbMayAdd(sName)).map(|sName| ("settings", sName.to_string(), format!("changes the environment variable {sName}"))));
    let (saBase, saAgents) = (flistReadPath(&dictBase), flistReadPath(&dictAgents));
    let saAdded = saAgents.strip_suffix(saBase.as_slice());
    if saAdded.is_none() { listFaults.push(("settings", "PATH".into(), "reorders or drops the environment's PATH".into())); }
    Ok((listFaults, saAdded.unwrap_or(&saAgents).iter().map(|sFolder| sFolder.to_string()).collect()))
}

/// Find the commands that the agents would make the environment run instead of its own: one
/// that they add under the same name, or another of the environment's own, in a folder that
/// they put first on `PATH`. Behind a link nobody can tell, so a link there is a fault too.
fn flistFindShadows(dictBase: &BTreeMap<String, LayerEntry>, dictAgents: &BTreeMap<String, LayerEntry>, saBasePath: &[&str], saFirst: &[String]) -> Vec<(&'static str, String, String)> {
    let fbRuns = |recordEntry: &LayerEntry| recordEntry.recordKind != LayerKind::Folder;
    let foptionalsFindHome = |sName: &str| saBasePath.iter().copied().find(|sFolder| dictBase.get(&format!("{}/{sName}", sFolder.trim_end_matches('/'))).is_some_and(fbRuns));
    let fbComesFirst = |sFolder: &str| saFirst.iter().any(|sFirst| sFirst.trim_end_matches('/') == sFolder);
    let fbHidesFolder = |sFolder: &str| !fbNamesFolder(sFolder) || dictBase.iter().chain(dictAgents).any(|(sPath, recordEntry)| recordEntry.recordKind == LayerKind::Link && fbLiesIn(sFolder, sPath));
    let listHidden = saFirst.iter().filter(|sFirst| fbHidesFolder(sFirst.trim_end_matches('/'))).map(|sFirst| ("shadows", sFirst.clone(), "comes first on PATH, but it is a link or not a plain folder name".to_string()));
    let listLinked = dictAgents.iter().filter(|(sPath, recordEntry)| recordEntry.recordKind == LayerKind::Link && !dictBase.contains_key(*sPath) && saBasePath.iter().any(|sFolder| fbLiesIn(sFolder, sPath)))
        .map(|(sPath, _)| ("shadows", sPath.clone(), "is a link in place of a folder on PATH".to_string()));
    let listAdded = dictAgents.iter().filter(|(sPath, recordEntry)| {
        let (sFolder, sName) = ftSplitPath(sPath);
        !dictBase.contains_key(*sPath) && fbRuns(recordEntry) && (saBasePath.contains(&sFolder) || fbComesFirst(sFolder)) && foptionalsFindHome(sName).is_some()
    }).map(|(sPath, _)| ("shadows", sPath.clone(), format!("adds a {} command the environment already has", ftSplitPath(sPath).1)));
    let listMoved = dictBase.iter().filter(|(sPath, recordEntry)| {
        let (sFolder, sName) = ftSplitPath(sPath);
        fbRuns(recordEntry) && fbComesFirst(sFolder) && foptionalsFindHome(sName).is_some_and(|sHome| sHome != sFolder)
    }).map(|(sPath, _)| ("shadows", sPath.clone(), format!("becomes the {} command that the environment runs", ftSplitPath(sPath).1)));
    listHidden.chain(listLinked).chain(listAdded).chain(listMoved).collect()
}

/// List every way in which the agents could reach the environment: the rule, the path or
/// setting, and what is wrong with it. The first `iToolsLayers` of the agents' layers are
/// vaibify's own, which may touch vaibify's files and nothing else.
pub(crate) fn flistFindFaults(listBase: &[ImageLayer], listAgents: &[ImageLayer], jsonBase: &Value, jsonAgents: &Value, iToolsLayers: usize) -> Result<Vec<(&'static str, String, String)>, String> {
    let dictBase = fdictMergeLayers(listBase);
    let (mut listFaults, mut saFirst) = ftCompareSettings(jsonBase, jsonAgents)?;
    let mut dictAgents = BTreeMap::new();
    for (iLayer, recordLayer) in listAgents.iter().enumerate() {
        let bIsTools = iLayer < iToolsLayers;
        for (sPath, bEmptied) in recordLayer.setRemoved.iter().map(|sPath| (sPath, false)).chain(recordLayer.setEmptied.iter().map(|sPath| (sPath, true))) {
            if fbRemovesOnlyIn(&SA_BOOKKEEPING, sPath, bEmptied) || (bIsTools && fbRemovesOnlyIn(&SA_TOOLS, sPath, bEmptied)) { continue; }
            listFaults.push(("removes", sPath.clone(), "removes a file or directory the environment holds".into()));
        }
        for (sPath, recordEntry) in recordLayer.dictPaths.iter().filter(|(sPath, _)| !bIsTools || !fbIsTool(sPath)) {
            listFaults.extend(foptionaltJudgePath(sPath, recordEntry, &dictBase));
            dictAgents.insert(sPath.clone(), recordEntry.clone());
        }
    }
    let (listStartup, saStartup) = ftJudgeStartup(&dictBase, &dictAgents);
    saFirst.extend(saStartup);
    listFaults.extend(listStartup);
    let dictVariables = fdictReadVariables(jsonBase)?;
    listFaults.extend(flistFindShadows(&dictBase, &dictAgents, &flistReadPath(&dictVariables), &saFirst));
    Ok(listFaults)
}

/// Name the first eight faults and say how many more there are.
pub(crate) fn fsDescribeFaults(listFaults: &[(&'static str, String, String)]) -> String {
    let saShown: Vec<String> = listFaults.iter().take(8).map(|tFault| format!("{} ({})", tFault.1, tFault.2)).collect();
    let sMore = if listFaults.len() > 8 { format!("; and {} more", listFaults.len() - 8) } else { String::new() };
    saShown.join("; ") + &sMore
}

/// Count the layers above the environment that are vaibify's own. `optionalsaTools` holds the
/// layers of the image that the agents' label names, and is nothing when it could not be read.
/// The label alone is not believed: that image must stand between the two.
pub(crate) fn fiCountToolsLayers(saBase: &[&str], saAgents: &[&str], jsonLabels: &Value, optionalsaTools: Option<&[&str]>) -> usize {
    if fsTrim(jsonLabels["vaibify-tools-image-id"].as_str().unwrap_or("")).is_empty() {
        let bIsTools = jsonLabels["vaibify-overlays"].as_str().unwrap_or("").rsplit(',').next() == Some("tools");
        return if bIsTools { saAgents.len().saturating_sub(saBase.len()) } else { 0 };
    }
    optionalsaTools.filter(|saTools| saTools.starts_with(saBase) && saAgents.starts_with(saTools)).map_or(0, |saTools| saTools.len() - saBase.len())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn flistBuildLayer(listPaths: &[(&str, LayerKind, Option<&str>)]) -> Vec<ImageLayer> {
        let mut recordLayer = ImageLayer::default();
        for (sName, recordKind, optionalsText) in listPaths {
            recordLayer.fnAddMember(sName, LayerEntry { recordKind: *recordKind, iMode: 0o755, iUser: 0, iGroup: 0, optionalbaText: optionalsText.map(|sText| sText.as_bytes().to_vec()) }).unwrap();
        }
        vec![recordLayer]
    }

    fn flistJudge(listPaths: &[(&str, LayerKind, Option<&str>)], iToolsLayers: usize) -> Vec<String> {
        let mut listBase = flistBuildLayer(&[("opt", LayerKind::Folder, None), ("opt/tool", LayerKind::File, None), ("opt/lib/python3.11/site-packages", LayerKind::Folder, None), ("root/.bashrc", LayerKind::File, Some("# old\n")), ("root/.profile", LayerKind::Link, None), ("bin", LayerKind::Link, None)]);
        listBase.extend(flistBuildLayer(&[("usr/local/bin/vaibify-do", LayerKind::File, None), ("usr/local/bin/python3", LayerKind::File, None), ("usr/bin/python3", LayerKind::File, None), ("opt/conda/bin/python3", LayerKind::File, None)]));
        let jsonConfig = json!({"Env":["PATH=/usr/local/bin:/usr/bin"]});
        flistFindFaults(&listBase, &flistBuildLayer(listPaths), &jsonConfig, &jsonConfig, iToolsLayers).unwrap().into_iter().map(|tFault| format!("{} {}", tFault.0, tFault.1)).collect()
    }

    fn flistJudgeLine(sLine: &str) -> Vec<String> { flistJudge(&[("root/.bashrc", LayerKind::File, Some(&format!("# old\n{sLine}\n")))], 0) }

    #[test]
    fn fnReadTheNamesOfALayer() {
        let listNames = ["./etc/a", ".wh.opt", "root/.wh..bashrc", "opt/.wh..wh..opq", ".wh..wh..opq", ".dockerenv", "opt/"].map(|sName| (sName, LayerKind::File, None));
        let recordLayer = &flistBuildLayer(&listNames)[0];
        assert_eq!(recordLayer.dictPaths.keys().collect::<Vec<_>>(), ["/.dockerenv", "/etc/a", "/opt"]);
        assert_eq!((json!(recordLayer.setRemoved), json!(recordLayer.setEmptied)), (json!(["/opt", "/root/.bashrc"]), json!(["/", "/opt"])));
        let recordEntry = LayerEntry { recordKind: LayerKind::File, iMode: 0, iUser: 0, iGroup: 0, optionalbaText: None };
        assert!(ImageLayer::default().fnAddMember("a/../../b", recordEntry).is_err());
    }

    #[test]
    fn fnFindWhatChangesTheEnvironment() {
        assert_eq!(flistJudge(&[("opt/tool", LayerKind::File, None)], 0), ["overwrites /opt/tool"]);
        for sName in [".wh.opt", ".wh.tmp", "var/.wh.cache"] { assert_eq!(flistJudge(&[(sName, LayerKind::File, None)], 0), [format!("removes /{}", sName.replace(".wh.", ""))]); }
        assert_eq!(flistJudge(&[(".wh.opt", LayerKind::File, None), ("opt", LayerKind::Folder, None)], 0), ["removes /opt"]);
        assert_eq!(flistJudge(&[("opt", LayerKind::Folder, None), ("opt/new", LayerKind::File, None), ("var/log/a", LayerKind::File, None), ("tmp/.wh.a", LayerKind::File, None), ("tmp/.wh..wh..opq", LayerKind::File, None)], 0), Vec::<String>::new());
    }

    #[test]
    fn fnForgetWhatALaterLayerRemoves() {
        let listLayers: Vec<ImageLayer> = [&[("a/old", LayerKind::File, None), ("b", LayerKind::File, None), ("c/old", LayerKind::File, None)][..], &[("a/new", LayerKind::File, None), ("a/.wh..wh..opq", LayerKind::File, None), (".wh.b", LayerKind::File, None), (".wh.c", LayerKind::File, None), ("c", LayerKind::Folder, None)]].into_iter().flat_map(flistBuildLayer).collect();
        assert_eq!(fdictMergeLayers(&listLayers).into_keys().collect::<Vec<_>>(), ["/a/new", "/c"]);
    }

    #[test]
    fn fnFindWhatAProgramWouldLoad() {
        for sName in ["etc/ld.so.preload", "etc/fonts/a", "home/u/.julia/x", "root/.Rprofile", "opt/lib/python3.11/site-packages/a.py", "root/.local/lib/python3.11/site-packages/a.py", "usr/lib/x86_64-linux-gnu/liba.so.1"] {
            assert_eq!(flistJudge(&[(sName, LayerKind::File, None)], 0), [format!("searched /{sName}")]);
        }
        for sName in ["root/agent/lib/python3.11/site-packages/a.py", "opt/liba.so", "usr/lib/note.so.txt", "usr/lib/other/liba.so"] { assert!(flistJudge(&[(sName, LayerKind::File, None)], 0).is_empty(), "{sName}"); }
    }

    #[test]
    fn fnFindALinkWhereAProgramSearches() {
        for sName in ["home/u", "root/.config", "root/.local/lib", "home/u/.local/lib/python3.12/site-packages", "usr/local/lib/python3.9", "usr/lib/x86_64-linux-gnu", "etc"] { assert_eq!(flistJudge(&[(sName, LayerKind::Link, None)], 0), [format!("searched /{sName}")]); }
        for sName in ["root/.agent", "usr/local/lib/node_modules", "root/.local/bin/agent"] { assert!(flistJudge(&[(sName, LayerKind::Link, None)], 0).is_empty(), "{sName}"); }
    }

    #[test]
    fn fnReadTheLinesOfAStartupFile() {
        for sLine in ["", "# note", "export PATH=~/bin:$PATH", "export PATH=\"$HOME/.local/bin:$PATH\"", "export PATH=/opt/new/bin/:${PATH}"] { assert!(flistJudgeLine(sLine).is_empty(), "{sLine}"); }
        for sLine in ["\u{a0}# ; touch /b", "\r# ; touch /b", "export PATH=/a:$PATH\r", "# a\u{b}", "\u{a0}export PATH=/a:$PATH", "alias a=b", "export PATH=/a;touch /b;C=d:$PATH", "export PATH=`a`:$PATH", "export PATH=$PATH:/a", "export PATH=\"/a:$PATH", "export PATH='/a:$PATH'", "export PATH=.:$PATH", "export PATH=/opt/x/../conda/bin:$PATH", "export PATH=/opt//conda/bin:$PATH", "export PATH=$HOMEX/bin:$PATH", "export PATH=~other/bin:$PATH", "export PATH=\"~/bin:$PATH\""] { assert_eq!(flistJudgeLine(sLine), ["startup /root/.bashrc"], "{sLine}"); }
        assert_eq!(flistJudge(&[("root/.bashrc", LayerKind::File, Some("# new\n"))], 0), ["startup /root/.bashrc"]);
        assert_eq!(flistJudge(&[("root/.bashrc", LayerKind::Link, None)], 0), ["startup /root/.bashrc"]);
        assert_eq!(flistJudge(&[("root/.profile", LayerKind::File, Some("# new\n"))], 0), ["startup /root/.profile"]);
        assert!(flistJudge(&[("root/.bash_login", LayerKind::File, Some("# new\n"))], 0).is_empty());
    }

    #[test]
    fn fnFindACommandThatTakesAnothersPlace() {
        assert_eq!(flistJudge(&[("root/.bashrc", LayerKind::File, Some("# old\nexport PATH=/root/bin:$PATH\n")), ("root/bin/python3", LayerKind::Link, None), ("root/bin/agent", LayerKind::File, None)], 0), ["shadows /root/bin/python3"]);
        assert_eq!(flistJudgeLine("export PATH=/opt/conda/bin:$PATH"), ["shadows /opt/conda/bin/python3"]);
        assert_eq!(flistJudgeLine("export PATH=/usr/bin:$PATH"), ["shadows /usr/bin/python3"]);
        assert_eq!(flistJudgeLine("export PATH=/bin:$PATH"), ["shadows /bin"]);
        let jsonConfig = json!({"Env":[format!("PATH=/home/{}/.local/bin:/usr/bin", "u")]});
        for sName in ["home/u/.local/bin", "home/u/.local"] { assert!(flistFindFaults(&[], &flistBuildLayer(&[(sName, LayerKind::Link, None)]), &jsonConfig, &jsonConfig, 0).unwrap().iter().any(|tFault| tFault.0 == "shadows"), "{sName}"); }
    }

    #[test]
    fn fnCompareTheSettingsOfBothImages() {
        let fsJudge = |jsonAgents: Value| fsDescribeFaults(&flistFindFaults(&[], &[], &json!({"User":"a", "Env":["PATH=/a:/b", "X=1"]}), &jsonAgents, 0).unwrap());
        assert_eq!(fsJudge(json!({"User":"a", "Env":["PATH=/new:/a:/b:/a", "X=1", "NPM_CONFIG_PREFIX=/n"]})), "");
        assert_eq!(fsJudge(json!({"User":"b", "Env":["PATH=/b:/a", "X=2"]})), "User (changes the image's User); X (changes the environment variable X); PATH (reorders or drops the environment's PATH)");
        assert!(flistFindFaults(&[], &[], &json!({"Env":"damaged"}), &json!({}), 0).is_err());
    }

    #[test]
    fn fnLetOnlyVaibifysStageTouchItsFiles() {
        let listPaths = [("usr/local/bin/vaibify-do", LayerKind::File, None), ("home/u/checkIsolation.sh", LayerKind::File, None), ("usr/share/vaibify/docs/a", LayerKind::File, None), ("opt/tool", LayerKind::File, None)];
        assert_eq!(flistJudge(&listPaths, 1), ["overwrites /opt/tool"]);
        assert_eq!(flistJudge(&listPaths, 0), ["overwrites /opt/tool", "overwrites /usr/local/bin/vaibify-do"]);
        assert!(!fbIsTool("/home/{a}/b/checkIsolation.sh") && !fbIsTool("/usr/share/vaibify/docsOther"));
        let (jsonNamed, jsonLast) = (json!({"vaibify-tools-image-id":"sha256:a"}), json!({"vaibify-overlays":"r,tools"}));
        assert_eq!(fiCountToolsLayers(&["1"], &["1", "2", "3"], &jsonNamed, Some(&["1", "2"])), 1);
        for optionalsaTools in [None, Some(&["1", "9"][..]), Some(&["2"][..])] { assert_eq!(fiCountToolsLayers(&["1"], &["1", "2", "3"], &jsonNamed, optionalsaTools), 0); }
        assert_eq!((fiCountToolsLayers(&["1"], &["1", "2", "3"], &jsonLast, None), fiCountToolsLayers(&["1"], &["1", "2"], &json!({}), None)), (2, 0));
    }
}
