//! The reasons a whole project is not at Level 3, each with what to do about it.
//! Other modules answer each check; this one only reports the answers. The caller
//! first settles a host project, which has one reason of its own and needs no
//! container checks, and a project without a repository, which has none.
#![forbid(unsafe_code)]

use std::collections::BTreeMap;
use serde_json::{json, Value};

/// Every check, in the order shown, with what to do when it fails.
const LIST_CHECKS: [(&str, &str); 12] = [
    ("dockerfile-not-pinned", "Pin every FROM line to '@sha256:...' in the Dockerfile."),
    ("dependency-lock-missing", "requirements.lock with hash pins is missing or unhashed. Install uv (https://docs.astral.sh/uv/getting-started/installation/) or pip-tools (python3 -m pip install pip-tools), then regenerate the reproducibility envelope."),
    ("environment-snapshot-missing", "Capture the container image digest into .vaibify/environment.json."),
    ("reproduce-script-missing", "Generate reproduce.sh and pin it, with the rerun assessor written beside it, in MANIFEST.sha256. A script already present fails this too when its commands still carry unresolved {token} references; regenerating it resolves them, and resolve-commands reports any that name no declared output."),
    ("l3-attestation-stale", "Re-run the L3 verification to refresh the attestation."),
    ("binaries-not-declared-or-waived", "Open 'Declare standalone binaries' and either waive or list each binary with sBinaryPath / sPurpose / sExpectedVersion."),
    ("envelope-not-in-github-mirror", "The reproduce script, manifest, dependency lock, environment snapshot or Dockerfile differs from the copy on GitHub, or has not been compared against it. Push the current envelope, then click Verify now on the GitHub mirror row."),
    ("envelope-not-in-zenodo-archive", "The reproduce script, manifest, dependency lock, environment snapshot or Dockerfile is not in the Zenodo archive, differs from the archived copy, or has not been compared against it. Zenodo versions are immutable, so publish a new deposit version containing the envelope (or declare the Zenodo record that already holds it), then click Verify now on the Zenodo row."),
    ("attestation-not-in-zenodo-archive", "The Zenodo archive carries no rebuild attestation covering its own manifest, so a reader cannot see that this project was demonstrated to rebuild. Run the Level 3 verification, commit .vaibify/l3_attestation.json, and publish a Zenodo version containing it; then click Verify now on the Zenodo row."),
    ("image-not-archived", "The container image that produced these results is not in a permanent archive, or the deposit on record covers a different image or platform. A registry digest names bytes somebody else is storing; when the registry forgets them, reproduce.sh fails. Deposit the image from the Artifacts section of the Project block, or point at the deposit that already holds it."),
    ("an-archive-is-a-sandbox-deposit", "An archive backing this project is a Zenodo SANDBOX deposit. The sandbox mints test DOIs, promises no preservation, and may be cleared at any time, so it cannot carry a Level 3 claim. Sandbox and production are separate systems and nothing transfers between them: use Make Permanent on the affected row to deposit again on zenodo.org and record the new DOI."),
    ("reproduce-script-stale", "reproduce.sh, or the rerun assessor beside it (.vaibify/rerunAssessment.py), is not what vaibify would generate for this workflow now, nor what an earlier version vaibify still accepts would generate, so it predates the machinery it needs. A script written before the environment archive existed opens with a bare 'docker pull' and stops -- and for a locally built image no registry serves that digest, so a stranger's reproduction dies on its first line while your own Zenodo deposit holds the image it wanted. A script written before the assessed rerun compares bytes alone, so it does not run the checks the dashboard runs, and an assessor that was edited, or written under an older comparison policy, grades by rules this version of vaibify does not use. Regenerate reproduce.sh, then commit and publish it and its assessor."),
];

/// Build a blocker for each check whose answer is not a pass. An unanswered
/// check or an unknown name is an error, so nothing passes by being left out.
pub(crate) fn flistBuildProjectBlockers(dictPassed: &BTreeMap<&str, bool>) -> Result<Vec<Value>, String> {
    if let Some(sUnknown) = dictPassed.keys().find(|sName| !LIST_CHECKS.iter().any(|(sCheck, _)| sCheck == *sName)) {
        return Err(format!("Unknown project check {sUnknown}"));
    }
    let mut listBlockers = Vec::new();
    for (sCheck, sRemedy) in LIST_CHECKS {
        if *dictPassed.get(sCheck).ok_or_else(|| format!("No answer for project check {sCheck}"))? { continue; }
        listBlockers.push(json!({"iLevel":3, "iStepIndex":-1, "sStepLabel":"(workflow)", "sScope":"workflow", "sCriterion":sCheck,
            "listOffendingFiles":[], "listOffendingUpstreamSteps":[], "sRemediationHint":sRemedy}));
    }
    Ok(listBlockers)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnReportEveryFailedCheckInOrder() {
        let mut dictPassed: BTreeMap<&str, bool> = LIST_CHECKS.iter().map(|(sCheck, _)| (*sCheck, true)).collect();
        assert_eq!(flistBuildProjectBlockers(&dictPassed), Ok(Vec::new()));
        assert_eq!(LIST_CHECKS.map(|(sCheck, _)| sCheck), ["dockerfile-not-pinned", "dependency-lock-missing", "environment-snapshot-missing", "reproduce-script-missing",
            "l3-attestation-stale", "binaries-not-declared-or-waived", "envelope-not-in-github-mirror", "envelope-not-in-zenodo-archive", "attestation-not-in-zenodo-archive",
            "image-not-archived", "an-archive-is-a-sandbox-deposit", "reproduce-script-stale"]);
        for sFailed in ["reproduce-script-stale", "dockerfile-not-pinned"] { let _ = dictPassed.insert(sFailed, false); }
        let listBlockers = flistBuildProjectBlockers(&dictPassed).unwrap();
        assert_eq!(listBlockers.iter().map(|jsonBlocker| jsonBlocker["sCriterion"].as_str().unwrap()).collect::<Vec<_>>(), ["dockerfile-not-pinned", "reproduce-script-stale"]);
        assert_eq!(listBlockers[0], json!({"iLevel":3, "iStepIndex":-1, "sStepLabel":"(workflow)", "sScope":"workflow", "sCriterion":"dockerfile-not-pinned",
            "listOffendingFiles":[], "listOffendingUpstreamSteps":[], "sRemediationHint":"Pin every FROM line to '@sha256:...' in the Dockerfile."}));
    }

    #[test]
    fn fnRefuseAMissingOrUnknownAnswer() {
        let mut dictPassed: BTreeMap<&str, bool> = LIST_CHECKS.iter().skip(1).map(|(sCheck, _)| (*sCheck, true)).collect();
        assert_eq!(flistBuildProjectBlockers(&dictPassed), Err("No answer for project check dockerfile-not-pinned".into()));
        let _ = dictPassed.insert("dockerfile-not-pinned", true);
        let _ = dictPassed.insert("other", true);
        assert_eq!(flistBuildProjectBlockers(&dictPassed), Err("Unknown project check other".into()));
    }
}
