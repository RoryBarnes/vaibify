//! Name what a project leaves open about repeatable results, and the lines of its scripts
//! that a machine can see will differ from run to run. No finding is no proof: seeds, the order
//! of a set and parallel sums are not judged here.
#![forbid(unsafe_code)]

use serde_json::Value;
use crate::executionProfile::fbIsQuestionAnswered;
use crate::levelThreeBlockers::flistSplitLines;
use vaibify_domain::pythonWhitespace::fbIsPythonWhitespace;

/// Describe the open question and each step whose random numbers are known to have no seed.
pub(crate) fn flistDescribeOpenPoints(jsonWorkflow: &Value) -> Vec<String> {
    let mut saPoints = Vec::new();
    if !fbIsQuestionAnswered(&jsonWorkflow["dictDeterminism"]) { saPoints.push("Speed or repeatable files — not answered yet. How much speed should vaibify trade for repeatable files?".to_string()); }
    for jsonStep in jsonWorkflow["listSteps"].as_array().into_iter().flatten().filter(|jsonStep| jsonStep["dictVerification"]["bUnseededRandomnessWarning"] == true) {
        let sName = ["sName", "sLabel"].iter().filter_map(|sField| jsonStep[*sField].as_str()).find(|sName| !sName.is_empty()).unwrap_or("?");
        saPoints.push(format!("Step '{sName}' has bUnseededRandomnessWarning=True"));
    }
    saPoints
}

fn fbContinuesWord(iCodepoint: u32) -> bool { char::from_u32(iCodepoint).is_some_and(|sCharacter| sCharacter.is_alphanumeric() || sCharacter == '_') }

fn fsTrimStart(sText: &str) -> &str { sText.trim_start_matches(|sCharacter| fbIsPythonWhitespace(u32::from(sCharacter))) }

/// Give the text after each place where a line holds these words, unless they stand at the
/// end of a longer word.
fn flistReadAfter<'a>(sLine: &'a str, sWords: &str) -> Vec<&'a str> {
    sLine.match_indices(sWords).filter(|(iStart, _)| !sLine[..*iStart].chars().next_back().is_some_and(|sCharacter| fbContinuesWord(u32::from(sCharacter)))).map(|(iStart, _)| &sLine[iStart + sWords.len()..]).collect()
}

/// Give what follows a word that stands after a space, or nothing.
fn foptionalsSkipWord<'a>(sText: &'a str, sWord: &str) -> Option<&'a str> {
    let sRest = fsTrimStart(sText);
    (sRest.len() < sText.len()).then_some(sRest)?.strip_prefix(sWord).filter(|sAfter| !sAfter.starts_with(|sCharacter| fbContinuesWord(u32::from(sCharacter))))
}

fn fbUsesSecrets(sLine: &str) -> bool {
    let bImports = flistReadAfter(sLine, "import").into_iter().any(|sAfter| foptionalsSkipWord(sAfter, "secrets").is_some());
    let bTakes = flistReadAfter(sLine, "from").into_iter().any(|sAfter| foptionalsSkipWord(sAfter, "secrets").and_then(|sRest| foptionalsSkipWord(sRest, "import")).is_some());
    bImports || bTakes || flistReadAfter(sLine, "secrets.").into_iter().any(|sAfter| sAfter.starts_with(|sCharacter| char::is_ascii_alphabetic(&sCharacter) || sCharacter == '_'))
}

fn fbTurnsOffRepeatableTorch(sLine: &str) -> bool {
    sLine.split("torch.use_deterministic_algorithms").skip(1).any(|sAfter| fsTrimStart(sAfter).strip_prefix('(').is_some_and(|sFirst| fsTrimStart(sFirst).strip_prefix("False").is_some_and(|sRest| !sRest.starts_with(|sCharacter| fbContinuesWord(u32::from(sCharacter))))))
}

/// Give the number of each line that `fbFinds` accepts, with the reason to show.
fn flistNameLines(saLines: &[&str], sPath: &str, fbFinds: impl Fn(&str) -> bool, sReason: &str) -> Vec<(usize, String)> {
    saLines.iter().enumerate().filter(|(_, sLine)| fbFinds(sLine)).map(|(iLine, _)| (iLine + 1, format!("{sPath}:{}: {sReason}", iLine + 1))).collect()
}

/// List the lines of a script that cannot give the same result twice. `iaClockLines` holds the
/// lines that seed random numbers from a clock. Python's own parser has to find those, so the
/// caller gives them; nothing means that the script could not be parsed.
pub(crate) fn flistAuditScript(sSource: &str, sPath: &str, iaClockLines: &[u64]) -> Vec<String> {
    let saLines = flistSplitLines(sSource);
    let saEntropyFiles = ["'", "\""].iter().flat_map(|sOpen| ["'", "\""].map(|sClose| ["/dev/random", "/dev/urandom"].map(|sFile| format!("{sOpen}{sFile}{sClose}")))).flatten().collect::<Vec<String>>();
    let mut listEntropy = flistNameLines(&saLines, sPath, |sLine| saEntropyFiles.iter().any(|sQuoted| sLine.contains(sQuoted)), "reads /dev/urandom which is process-local entropy and cannot be reproduced");
    listEntropy.extend(flistNameLines(&saLines, sPath, |sLine| flistReadAfter(sLine, "os.urandom").into_iter().any(|sAfter| fsTrimStart(sAfter).starts_with('(')), "os.urandom(...) returns non-reproducible OS entropy"));
    listEntropy.sort_by_key(|tFound| tFound.0);
    let saClock = iaClockLines.iter().map(|iLine| format!("{sPath}:{iLine}: seed(...) argument is derived from a clock; outputs will vary across runs"));
    let listTorch = flistNameLines(&saLines, sPath, fbTurnsOffRepeatableTorch, "torch.use_deterministic_algorithms(False) opts out of deterministic CUDA kernels");
    let listSecrets = flistNameLines(&saLines, sPath, fbUsesSecrets, "secrets module is a non-reproducible OS-entropy source");
    saClock.chain(listTorch.into_iter().chain(listEntropy).chain(listSecrets).map(|tFound| tFound.1)).collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn fnNameEachOpenPoint() {
        let jsonWorkflow = json!({"listSteps":[{"sName":"fit", "dictVerification":{"bUnseededRandomnessWarning":true}}, {"sLabel":"A02", "dictVerification":{"bUnseededRandomnessWarning":true}}, {"dictVerification":{"bUnseededRandomnessWarning":"yes"}}, 3]});
        let saPoints = flistDescribeOpenPoints(&jsonWorkflow);
        assert_eq!(saPoints[1..], ["Step 'fit' has bUnseededRandomnessWarning=True", "Step 'A02' has bUnseededRandomnessWarning=True"]);
        assert!(saPoints[0].contains("not answered yet"));
        assert!(flistDescribeOpenPoints(&json!({"dictDeterminism":{"sRepeatabilityAnswer":"speed", "sExecutionProfile":"speed-v1"}})).is_empty());
    }

    #[test]
    fn fnFindTheLinesThatDiffer() {
        for (sLine, sReason) in [("torch.use_deterministic_algorithms ( False)", "opts out"), ("open('/dev/urandom')", "process-local"), ("x = os.urandom (4)", "OS entropy"), ("import  secrets", "secrets module"), ("from secrets import token", "secrets module"), ("a = secrets.token_hex()", "secrets module")] {
            let saFound = flistAuditScript(&format!("a = 1\r\n{sLine}\n"), "a.py", &[]);
            assert_eq!(saFound.len(), 1, "{sLine}: {saFound:?}");
            assert!(saFound[0].starts_with("a.py:2: ") && saFound[0].contains(sReason), "{saFound:?}");
        }
        for sLine in ["torch.use_deterministic_algorithms(True)", "torch.use_deterministic_algorithms(Falsely)", "/dev/urandom", "pos.urandom(4)", "os.urandom", "import secretsafe", "importsecrets", "mysecrets.a", "secrets.1"] { assert!(flistAuditScript(sLine, "a.py", &[]).is_empty(), "{sLine}"); }
        assert_eq!(flistAuditScript("os.urandom(1)", "a.py", &[7]), ["a.py:7: seed(...) argument is derived from a clock; outputs will vary across runs", "a.py:1: os.urandom(...) returns non-reproducible OS entropy"]);
    }
}
