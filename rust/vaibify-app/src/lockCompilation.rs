//! Decide how `requirements.lock` is made: from which file, for which computer, and held to
//! which installed versions. The lock tool runs on the user's computer, so it must be told
//! what the container runs. Nothing here runs it.
#![forbid(unsafe_code)]

use crate::dockerfileComposer::SA_LINE_ENDS;
use crate::imageDeposit::fsTrim;
use crate::levelThreeBlockers::flistSplitLines;
use crate::projectDeclarations::S_NO_PACKAGES;

/// The files that may say what a project needs, the first one first. The last is the copy
/// that vaibify writes from `vaibify.yml`.
pub(crate) const SA_INPUTS: [&str; 4] = ["pyproject.toml", "requirements.in", "requirements.txt", ".vaibify/requirements.txt"];

/// Read what the container says about its Python: the version, as in `3.12`, and the
/// processor. Any other answer is refused, so that no lock is made for a guess.
pub(crate) fn ftReadInterpreter(sAnswer: &str) -> Result<(String, String), String> {
    let saFields: Vec<&str> = sAnswer.split_whitespace().collect();
    match saFields[..] {
        [sMajor, sMinor, sMachine] if [sMajor, sMinor].iter().all(|sPart| sPart.bytes().all(|iByte| iByte.is_ascii_digit())) => Ok((format!("{sMajor}.{sMinor}"), sMachine.to_string())),
        _ => Err("the container's interpreter could not be asked its version and architecture".into()),
    }
}

/// Take the packages held at one version from `pip freeze`. A package that came from a
/// folder or an address has no version that the lock tool could keep.
pub(crate) fn flistReadInstalledVersions(sFreeze: &str) -> Vec<&str> {
    flistSplitLines(sFreeze).into_iter().map(fsTrim).filter(|sLine| !sLine.starts_with(['#', '-']) && !sLine.contains(" @ ") && sLine.contains("==")).collect()
}

/// Build the command that makes the lock. `optionaltInterpreter` is the container's Python
/// and processor. Only `uv` can make a lock for another computer. In every other case the lock
/// is for the computer that runs the tool, also when `uv` has no name for the processor. The
/// caller must tell the user so.
pub(crate) fn flistBuildCommand(saTool: &[&str], sInput: &str, optionaltInterpreter: Option<(&str, &str)>) -> Vec<String> {
    let mut saCommand = saTool.to_vec();
    saCommand.extend(["--generate-hashes", sInput]);
    if let Some((sVersion, sMachine)) = optionaltInterpreter {
        saCommand.extend(["-c", "constraints.txt"]);
        if saTool.iter().any(|sWord| sWord.rsplit('/').next() == Some("uv")) {
            saCommand.extend(["--python-version", sVersion]);
            match sMachine.to_lowercase().as_str() {
                "x86_64" | "amd64" => saCommand.extend(["--python-platform", "x86_64-unknown-linux-gnu"]),
                "aarch64" | "arm64" => saCommand.extend(["--python-platform", "aarch64-unknown-linux-gnu"]),
                _ => {}
            }
        }
    }
    saCommand.extend(["-o", "requirements.lock"]);
    saCommand.into_iter().map(str::to_string).collect()
}

/// Say in a new lock that names no package that none is needed. An empty file could also
/// mean that nobody made a lock.
pub(crate) fn fsMarkEmptyLock(sLock: &str) -> String {
    let bSettled = flistSplitLines(sLock).into_iter().any(|sLine| {
        let sBare = fsTrim(sLine);
        !sBare.is_empty() && (!sBare.starts_with('#') || sLine.trim_end_matches(SA_LINE_ENDS) == S_NO_PACKAGES)
    });
    if bSettled { return sLock.to_string(); }
    let sBreak = if sLock.is_empty() || sLock.ends_with('\n') { "" } else { "\n" };
    format!("{sLock}{sBreak}{S_NO_PACKAGES}\n")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnMakeTheLockForTheContainer() {
        let sCommand = flistBuildCommand(&["uv", "pip", "compile"], "a.in", Some(("3.12", "ARM64"))).join(" ");
        assert_eq!(sCommand, "uv pip compile --generate-hashes a.in -c constraints.txt --python-version 3.12 --python-platform aarch64-unknown-linux-gnu -o requirements.lock");
        let sUnnamed = flistBuildCommand(&["uv"], "a.in", Some(("3.12", "riscv64"))).join(" ");
        assert_eq!(sUnnamed, "uv --generate-hashes a.in -c constraints.txt --python-version 3.12 -o requirements.lock");
        assert_eq!(flistBuildCommand(&["python", "-m", "piptools"], "a.in", Some(("3.12", "amd64"))).join(" "), "python -m piptools --generate-hashes a.in -c constraints.txt -o requirements.lock");
        assert!(flistBuildCommand(&["/opt/uv"], "a.in", Some(("3.12", "amd64"))).join(" ").contains("--python-version 3.12 --python-platform x86_64-"));
        assert_eq!(flistBuildCommand(&["uv"], "a.in", None).join(" "), "uv --generate-hashes a.in -o requirements.lock");
        assert_eq!(ftReadInterpreter("3 12 x86_64\n").unwrap(), ("3.12".into(), "x86_64".into()));
        for sAnswer in ["", "3 12", "Python 3 12 x86_64", "Python 3.12 x86_64", "command not found"] { assert!(ftReadInterpreter(sAnswer).is_err(), "{sAnswer}"); }
    }

    #[test]
    fn fnKeepOnlyVersionsThatCanBeHeld() {
        assert_eq!(flistReadInstalledVersions("# x==1\n-e git==1\n numpy==2.0 \nb @ file:///b==1\nplain\n\nc==3"), ["numpy==2.0", "c==3"]);
    }

    #[test]
    fn fnMarkOnlyALockWithoutPackages() {
        assert_eq!(fsMarkEmptyLock(""), format!("{S_NO_PACKAGES}\n"));
        assert_eq!(fsMarkEmptyLock("# made by uv"), format!("# made by uv\n{S_NO_PACKAGES}\n"));
        for sLock in ["a==1 --hash=sha256:x\n".to_string(), format!("{S_NO_PACKAGES}\n")] { assert_eq!(fsMarkEmptyLock(&sLock), sLock); }
    }
}
