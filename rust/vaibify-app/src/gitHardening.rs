//! What every git command that vaibify runs on the researcher's computer must carry. A
//! repository from somebody else can hold settings that make git run a program. These close
//! the ways listed below, and not every way: `core.fsmonitor`, for one, is not among them.
#![forbid(unsafe_code)]

use std::ffi::OsString;
use std::path::Path;
use std::process::Command;

/// Refuse local and `ext::` addresses, which can run any command, and refuse other addresses
/// that a repository names by itself. Follow no links and no submodules. `ext` is named
/// because `protocol.allow=user` would otherwise allow it.
const SA_HARDENING: [&str; 10] = ["-c", "protocol.file.allow=never", "-c", "protocol.allow=user", "-c", "protocol.ext.allow=never", "-c", "core.symlinks=false", "-c", "submodule.recurse=false"];

/// Forget the programs that store the user's own passwords, so that only the token that
/// vaibify manages can answer. This must stand before a program that vaibify names itself.
const SA_FORGET_PASSWORDS: [&str; 2] = ["-c", "credential.helper="];

/// Variables that choose a repository. A hook or another tool may have set them.
const SA_REPOSITORY_VARIABLES: [&str; 9] = ["GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT"];

/// Give the arguments of a git command in this repository. `bWithToken` is for a command
/// that signs in with the token that vaibify manages.
pub(crate) fn flistBuildArguments(pathRepository: &Path, bWithToken: bool, saQuestion: &[&str]) -> Vec<OsString> {
    let saForget = if bWithToken { &SA_FORGET_PASSWORDS[..] } else { &[] };
    let mut saArguments = vec![OsString::from("-C"), pathRepository.into()];
    saArguments.extend(saForget.iter().chain(&SA_HARDENING).chain(saQuestion).map(OsString::from));
    saArguments
}

/// Report whether a variable chooses a repository or adds a setting to git.
fn fbChoosesRepository(sName: &str) -> bool {
    SA_REPOSITORY_VARIABLES.contains(&sName) || sName.starts_with("GIT_CONFIG_KEY_") || sName.starts_with("GIT_CONFIG_VALUE_")
}

/// Make a git command read no repository at all, for a question that only a remote answers.
/// `pathEmpty` is a new, empty and private folder. Git does not look above it either. The
/// settings files that the user chose stay in force.
pub(crate) fn fnReadNoRepository(processCommand: &mut Command, pathEmpty: &Path) -> std::io::Result<()> {
    let pathReal = pathEmpty.canonicalize()?;
    if std::fs::read_dir(&pathReal)?.next().is_some() { return Err(std::io::Error::other("The folder for a git question without a repository must be empty")); }
    let saNames: Vec<OsString> = std::env::vars_os().map(|tVariable| tVariable.0).chain(processCommand.get_envs().map(|tVariable| tVariable.0.to_os_string())).collect();
    for sName in saNames.iter().filter(|sName| fbChoosesRepository(&sName.to_string_lossy())) { let _ = processCommand.env_remove(sName); }
    let _ = processCommand.current_dir(&pathReal).env("GIT_CEILING_DIRECTORIES", pathReal.parent().unwrap_or(&pathReal));
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::path::PathBuf;

    fn fpathMakeFolder(sName: &str) -> PathBuf {
        let pathFolder = std::env::temp_dir().join(format!("vaibifyHardening{}{sName}", std::process::id()));
        let _ = std::fs::remove_dir_all(&pathFolder);
        std::fs::create_dir_all(&pathFolder).unwrap();
        pathFolder
    }

    #[test]
    fn fnRunNoCommandFromAnAddress() {
        let pathFolder = fpathMakeFolder("ext");
        let pathMark = pathFolder.join("ran");
        let sAddress = format!("ext::sh -c touch% {}", pathMark.display());
        let _ = Command::new("git").args(flistBuildArguments(&pathFolder, false, &["ls-remote", &sAddress])).output().unwrap();
        assert!(!pathMark.exists());
        // The same address does run its command when only that refusal is missing.
        let saOpen: Vec<OsString> = flistBuildArguments(&pathFolder, false, &["ls-remote", &sAddress]).into_iter().map(|sWord| if sWord == "protocol.ext.allow=never" { "protocol.ext.allow=always".into() } else { sWord }).collect();
        let _ = Command::new("git").args(saOpen).output().unwrap();
        assert!(pathMark.exists());
        std::fs::remove_dir_all(pathFolder).unwrap();
    }

    #[test]
    fn fnForgetOtherPasswordsFirst() {
        let fsJoin = |bWithToken| flistBuildArguments(Path::new("/r"), bWithToken, &["-c", "credential.helper=ours", "fetch"]).iter().map(|sWord| sWord.to_string_lossy().into_owned()).collect::<Vec<String>>().join(" ");
        let sHardening = "-c protocol.file.allow=never -c protocol.allow=user -c protocol.ext.allow=never -c core.symlinks=false -c submodule.recurse=false";
        assert_eq!(fsJoin(true), format!("-C /r -c credential.helper= {sHardening} -c credential.helper=ours fetch"));
        assert_eq!(fsJoin(false), format!("-C /r {sHardening} -c credential.helper=ours fetch"));
    }

    #[test]
    fn fnFindNoRepositoryAround() {
        let pathOuter = fpathMakeFolder("outer");
        assert!(Command::new("git").arg("-C").arg(&pathOuter).args(["init", "-q"]).status().unwrap().success());
        let pathEmpty = pathOuter.join("empty");
        std::fs::create_dir(&pathEmpty).unwrap();
        let fbFindsOne = |bGuarded: bool, listVariables: &[(&str, &str)]| {
            let mut processCommand = Command::new("git");
            let _ = processCommand.args(["config", "--get", "core.bare"]).current_dir(&pathEmpty).envs(listVariables.iter().copied());
            if bGuarded { fnReadNoRepository(&mut processCommand, &pathEmpty).unwrap(); }
            processCommand.output().unwrap().status.success()
        };
        let sGitFolder = pathOuter.join(".git").to_string_lossy().into_owned();
        let saInjected = [("GIT_CONFIG_COUNT", "1"), ("GIT_CONFIG_KEY_0", "core.bare"), ("GIT_CONFIG_VALUE_0", "true")];
        for listVariables in [&[][..], &[("GIT_DIR", sGitFolder.as_str())], &saInjected] {
            assert!(fbFindsOne(false, listVariables), "{listVariables:?}");
            assert!(!fbFindsOne(true, listVariables), "{listVariables:?}");
        }
        assert!(fnReadNoRepository(&mut Command::new("git"), &pathOuter).is_err());
        assert_eq!(["GIT_CONFIG_KEY_7", "GIT_CONFIG_VALUE_0", "GIT_CONFIG_GLOBAL", "PATH"].map(fbChoosesRepository), [true, true, false, false]);
        std::fs::remove_dir_all(pathOuter).unwrap();
    }
}
