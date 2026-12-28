//! Which lines of a Dockerfile need Docker's newer builder. The older one refuses some of them
//! and silently builds something else from the others, so such a build must not start without it.
#![forbid(unsafe_code)]

use vaibify_domain::pythonWhitespace::fbIsPythonWhitespace;
use crate::dockerfileComposer::SA_LINE_ENDS;
use crate::imageDeposit::fsTrim;
use crate::levelThreeBlockers::flistSplitLines;
use crate::pythonCharacters::fbIsPythonWordCharacter;

const LIST_FLAGS: [&str; 8] = ["mount", "network", "security", "chmod", "parents", "exclude", "checksum", "keep-git-dir"];

fn fbStartsWithWord(sText: &str) -> bool { sText.starts_with(|sOne| fbIsPythonWordCharacter(u32::from(sOne))) }

fn fsSkipSpaces(sText: &str) -> &str { sText.trim_start_matches(|sOne| fbIsPythonWhitespace(u32::from(sOne))) }

/// Join the lines of each instruction, and leave out the comments. Each item has the number of
/// the first line, that line and the whole text.
fn flistReadInstructions(sDockerfile: &str) -> Vec<(usize, &str, String)> {
    let mut listFound = Vec::new();
    let mut listPending: Vec<(usize, &str)> = Vec::new();
    let saLines = flistSplitLines(sDockerfile);
    let iLast = saLines.len();
    for (iLine, sRaw) in saLines.into_iter().map(|sLine| fsTrim(sLine.trim_end_matches(SA_LINE_ENDS))).chain(["#"]).enumerate() {
        let bContinues = sRaw.starts_with('#') || (sRaw.is_empty() && listPending.is_empty()) || { listPending.push((iLine + 1, sRaw)); sRaw.ends_with('\\') };
        if (bContinues && iLine < iLast) || listPending.is_empty() { continue; }
        let sWhole = listPending.iter().map(|(_, sLine)| sLine.trim_end_matches('\\')).collect::<Vec<&str>>().join(" ");
        listFound.push((listPending[0].0, listPending[0].1, sWhole));
        listPending.clear();
    }
    listFound
}

fn foptionalsFindPlatformArgument(sText: &str) -> Option<&'static str> {
    const LIST_ARGUMENTS: [&str; 8] = ["BUILDPLATFORM", "BUILDOS", "BUILDARCH", "BUILDVARIANT", "TARGETPLATFORM", "TARGETOS", "TARGETARCH", "TARGETVARIANT"];
    sText.match_indices('$').find_map(|(iStart, _)| {
        let sName = sText[iStart + 1..].strip_prefix('{').unwrap_or(&sText[iStart + 1..]);
        LIST_ARGUMENTS.into_iter().find(|sOne| sName.strip_prefix(sOne).is_some_and(|sRest| !fbStartsWithWord(sRest)))
    })
}

/// Split off the instruction if it is one that can need the newer builder.
fn foptionaltReadInstruction(sText: &str) -> Option<(&'static str, &str)> {
    ["RUN", "COPY", "ADD"].into_iter().find_map(|sName| sText.get(..sName.len()).filter(|sStart| sStart.eq_ignore_ascii_case(sName)).map(|_| (sName, &sText[sName.len()..])))
}

fn foptionalsFindFlag(sText: &str) -> Option<String> {
    let (sName, sAfter) = foptionaltReadInstruction(sText)?;
    let mut sRest = fsSkipSpaces(sAfter);
    if sRest.len() == sAfter.len() { return None; }
    while let Some(sOption) = sRest.strip_prefix("--") {
        if sOption.is_empty() || fsSkipSpaces(sOption).len() < sOption.len() { return None; }
        let sLower = sOption.to_ascii_lowercase();
        if let Some(sFlag) = LIST_FLAGS.iter().find(|sFlag| sLower.strip_prefix(**sFlag).is_some_and(|sLeft| !fbStartsWithWord(sLeft))) { return Some(format!("{sName} --{sFlag}")); }
        sRest = fsSkipSpaces(&sOption[sOption.find(|sOne| fbIsPythonWhitespace(u32::from(sOne)))?..]);
    }
    None
}

/// Report whether a line opens a text for its instruction, as in `RUN <<END`. Three signs pass
/// one line to a program and are something else.
fn fbOpensText(sLine: &str) -> bool {
    let Some((_, sRest)) = foptionaltReadInstruction(sLine).filter(|(_, sRest)| !fbStartsWithWord(sRest)) else { return false; };
    sRest.match_indices("<<").any(|(iStart, _)| {
        let sAfter = &sRest[iStart + 2..];
        let sWord = fsSkipSpaces(sAfter.strip_prefix('-').unwrap_or(sAfter));
        !sRest[..iStart].ends_with('<') && sWord.strip_prefix(['"', '\'']).unwrap_or(sWord).starts_with(|sOne| matches!(sOne, 'a'..='z' | 'A'..='Z' | '_'))
    })
}

/// List what needs the newer builder, one phrase for each instruction.
pub(crate) fn flistFindNewSyntax(sDockerfile: &str) -> Vec<String> {
    flistReadInstructions(sDockerfile).into_iter().filter_map(|(iLine, sFirst, sWhole)| {
        let sWhat = foptionalsFindPlatformArgument(&sWhole).map(|sName| format!("${sName}")).or_else(|| foptionalsFindFlag(&sWhole)).or_else(|| fbOpensText(sFirst).then(|| "a heredoc".into()))?;
        Some(format!("line {iLine} uses {sWhat}"))
    }).collect()
}

/// Say why the build does not start. `sFound` is the first phrase and `sInstall` the command that
/// installs the newer builder.
pub(crate) fn fsRefuseOldBuilder(sFile: &str, sFound: &str, sInstall: &str) -> String {
    format!("{} needs docker buildx, which is not installed on this machine: Docker's legacy builder cannot build it as written ({sFound}). Install buildx ({sInstall}, or run `vaibify setup-docker`), then try again.",
        sFile.rsplit('/').next().unwrap_or_default())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnFindTheLinesThatNeedTheNewBuilder() {
        for (sDockerfile, sExpected) in [
            ("# $BUILDPLATFORM\nFROM --platform=$BUILDPLATFORM x", "line 2 uses $BUILDPLATFORM"), ("RUN echo ${TARGETARCH}y", "line 1 uses $TARGETARCH"), ("RUN echo $TARGETARCHS $BUILD", ""),
            ("run --Mount=type=cache x", "line 1 uses RUN --mount"), ("COPY --from=a --chmod=1 b c", "line 1 uses COPY --chmod"), ("COPY --link a b\nRUN x --mount", ""), ("RUN --mounts x\nRUNS --mount x", ""),
            ("RUN a \\\n# note\n\n--mount\nADD \\\n  --checksum=1 a b", "line 5 uses ADD --checksum"), ("RUN <<END\nRUN cat <<- 'x'\nRUN cat <<<END\nRUN cat <<<<END\nRUN a <<1\nRUNX <<END", "line 1 uses a heredoc; line 2 uses a heredoc"), ("RUN --mount \\", "line 1 uses RUN --mount"), ("RUN -- --mount=x a", ""),
        ] { assert_eq!(flistFindNewSyntax(sDockerfile).join("; "), sExpected, "{sDockerfile}"); }
    }

    #[test]
    fn fnNameTheFileAndTheRemedy() {
        assert_eq!(fsRefuseOldBuilder("/a/Dockerfile", "line 1 uses a heredoc", "brew x"), "Dockerfile needs docker buildx, which is not installed on this machine: Docker's legacy builder cannot build it as written (line 1 uses a heredoc). Install buildx (brew x, or run `vaibify setup-docker`), then try again.");
    }
}
