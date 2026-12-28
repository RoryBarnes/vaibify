//! What Level 2 requires, and what it does not, as data. The receipt that is archived with
//! a project lists every entry. Its state comes from the answers that the Level 2 check
//! already gave; nothing is judged here.
#![forbid(unsafe_code)]

use serde_json::{json, Value};
use crate::rerunGrading::flistRequire;
use crate::stepRepoPaths::fsReadText;

/// Raise this when an entry's name, status, condition or reasons change.
pub(crate) const I_CATALOG_VERSION: i64 = 1;

/// One entry. `listReasons` holds the reasons that count against it, each with its scope.
/// `saUnknown` holds those that mean "could not tell". `sAnswers` and `sService` name the
/// place of the answer, for an entry that another check answers.
struct RequirementRule {
    sName: &'static str,
    sStatus: &'static str,
    sCondition: &'static str,
    sWhy: &'static str,
    sGap: &'static str,
    sAnswers: &'static str,
    sService: &'static str,
    listReasons: &'static [(&'static str, &'static str)],
    saUnknown: &'static [&'static str],
}

const RULE_ALWAYS: RequirementRule = RequirementRule { sName: "", sStatus: "required", sCondition: "always", sWhy: "", sGap: "", sAnswers: "", sService: "", listReasons: &[], saUnknown: &[] };
const RULE_OPTIONAL: RequirementRule = RequirementRule { sStatus: "not-required", ..RULE_ALWAYS };
const RULE_SOMETIMES: RequirementRule = RequirementRule { sStatus: "required-when", ..RULE_ALWAYS };

const LIST_RULES: [RequirementRule; 18] = [
    RequirementRule { sName: "level-one", sWhy: "Level 2 builds on Level 1: published work must first agree with itself.", sGap: "bAtLeastLevel1", ..RULE_ALWAYS },
    RequirementRule { sName: "github-copy-matches", sWhy: "A reader of the repository must be served the files the results came from, at a recently verified commit.", sAnswers: "dictPublishedCopyStates", sService: "github", ..RULE_ALWAYS },
    RequirementRule { sName: "github-repository-public", sWhy: "Level 2 asks what a reader can retrieve; a private repository serves no reader.", sAnswers: "dictPublicAccessStates", sService: "github", ..RULE_ALWAYS },
    RequirementRule { sName: "zenodo-copy-matches", sWhy: "The permanent archive must hold the files the results came from, under a DOI.", sAnswers: "dictPublishedCopyStates", sService: "zenodo", ..RULE_ALWAYS },
    RequirementRule { sName: "zenodo-archive-public", sWhy: "Every declared Zenodo record must serve its files to a reader with no login; a restricted record publishes nothing.", sAnswers: "dictPublicAccessStates", sService: "zenodo", ..RULE_ALWAYS },
    RequirementRule { sName: "unique-basenames", sWhy: "A Zenodo deposit is flat, so two published files sharing a name would overwrite each other.", sGap: "bNoBasenameCollisions",
        listReasons: &[("basename-collision", "step"), ("basename-collision", "workflow")], ..RULE_ALWAYS },
    RequirementRule { sName: "ai-declaration-attested", sWhy: "Publication includes a signed declaration of how AI was used, current with every file it covers.", sGap: "bAiDeclarationAttested",
        listReasons: &[("missing-ai-declaration-step", "workflow"), ("ai-declaration-unattested", "step"), ("ai-declaration-stale", "step"), ("ai-declaration-uncheckable", "step")], saUnknown: &["ai-declaration-uncheckable"], ..RULE_ALWAYS },
    RequirementRule { sName: "ai-models-declared", sWhy: "Every AI model used on the project is declared with its vendor, model ID and dates of use.", sGap: "bAiModelsDeclared", listReasons: &[("ai-models-undeclared", "workflow")], ..RULE_ALWAYS },
    RequirementRule { sName: "personal-layer-answered", sWhy: "The researcher has answered whether a private agent configuration governed the work; disclosure is never required.", sGap: "bPersonalLayerDeclared",
        listReasons: &[("personal-layer-unanswered", "workflow")], ..RULE_ALWAYS },
    RequirementRule { sName: "image-archive-answered", sCondition: "image-pinned", sWhy: "Once the environment pins a container image, the researcher decides whether to archive it; any answer meets this.", sGap: "bImageArchiveAnswered",
        listReasons: &[("image-archive-unanswered", "workflow")], ..RULE_SOMETIMES },
    RequirementRule { sName: "overleaf-figures-match", sCondition: "overleaf-bound", sWhy: "Binding an Overleaf project claims its figures are the project's; unbound, there is no claim to check.", sGap: "bOverleafFullySynced",
        listReasons: &[("overleaf-verify-stale", "workflow"), ("not-in-overleaf", "workflow"), ("figure-not-frozen", "step")], saUnknown: &["overleaf-verify-stale"], ..RULE_SOMETIMES },
    RequirementRule { sName: "arxiv-matches", sCondition: "arxiv-recorded", sWhy: "Recording an arXiv submission claims the e-print matches; without one there is no claim to check.", sGap: "bArxivFullySynced",
        listReasons: &[("arxiv-mismatch", "workflow"), ("arxiv-version-stale", "workflow")], saUnknown: &["arxiv-version-stale"], ..RULE_SOMETIMES },
    RequirementRule { sName: "project-context-file", sWhy: "A project context file helps agents and readers, and never blocks a level.", ..RULE_OPTIONAL },
    RequirementRule { sName: "prompt-record", sWhy: "The Prompt Record is the researcher's choice and never blocks a level.", ..RULE_OPTIONAL },
    RequirementRule { sName: "supervised-mode", sWhy: "Supervised mode is the researcher's choice and never blocks a level.", ..RULE_OPTIONAL },
    RequirementRule { sName: "compared-not-gating-files", sWhy: "l3_attestation.json and ai_provenance.json are compared with every published copy so their badges are truthful, and gate nothing at Level 2.", ..RULE_OPTIONAL },
    RequirementRule { sName: "committed-uncompared-files", sWhy: "Test markers, .gitignore, outputProvenance.json and this receipt are committed and published but never compared.", ..RULE_OPTIONAL },
    RequirementRule { sName: "reproducibility-envelope", sWhy: "The reproducibility envelope gates Level 3 only; Level 2 asks what was published, not how to rerun it.", ..RULE_OPTIONAL },
];

/// List every entry with its state, taken from one look at the project. `jsonGaps` says
/// which requirements are met, `listBlockers` why others are not, and `jsonConditions`
/// which conditions hold. A missing or unknown answer is an error.
pub(crate) fn flistDeriveRequirements(jsonGaps: &Value, listBlockers: &[Value], jsonConditions: &Value) -> Result<Vec<Value>, String> {
    LIST_RULES.iter().map(|recordRule| {
        let bApplies = jsonConditions[recordRule.sCondition].as_bool().ok_or_else(|| format!("nobody said whether {} holds", recordRule.sCondition))?;
        let (sState, sEvidence) = match (recordRule.sStatus, bApplies) {
            ("not-required", _) => ("not-evaluated", String::new()),
            (_, false) => ("not-applicable", String::new()),
            _ => ftJudgeEntry(recordRule, jsonGaps, listBlockers)?,
        };
        Ok(json!({"iLevel":2, "sId":recordRule.sName, "sStatus":recordRule.sStatus, "sApplicability":recordRule.sCondition, "bApplies":bApplies, "sState":sState, "sEvidence":sEvidence, "sWhy":recordRule.sWhy}))
    }).collect()
}

fn ftJudgeEntry(recordRule: &RequirementRule, jsonGaps: &Value, listBlockers: &[Value]) -> Result<(&'static str, String), String> {
    if !recordRule.sAnswers.is_empty() {
        let jsonAnswer = &jsonGaps[recordRule.sAnswers][recordRule.sService];
        let sState = match fsReadText(jsonAnswer, "sState")? { "public" | "matched" => "met", "not-public" | "differs" => "not-met", "unknown" => "unknown", sOther => return Err(format!("unknown answer about {}: {sOther}", recordRule.sName)) };
        return Ok((sState, fsReadText(jsonAnswer, "sReason")?.into()));
    }
    if jsonGaps[recordRule.sGap].as_bool().ok_or_else(|| format!("{} must be true or false", recordRule.sGap))? { return Ok(("met", String::new())); }
    let (mut saHints, mut bUnknown) = (Vec::new(), false);
    for jsonBlocker in listBlockers {
        let (sReason, sScope) = (fsReadText(jsonBlocker, "sCriterion")?, fsReadText(jsonBlocker, "sScope")?);
        if !recordRule.listReasons.contains(&(sReason, sScope)) { continue; }
        bUnknown |= recordRule.saUnknown.contains(&sReason);
        let sHint = fsReadText(jsonBlocker, "sRemediationHint")?;
        if !sHint.is_empty() && !saHints.contains(&sHint) { saHints.push(sHint); }
    }
    Ok((if bUnknown { "unknown" } else { "not-met" }, saHints.join(" ")))
}

/// Read the blockers of an observation and list every entry.
pub(crate) fn flistDeriveFromObservation(jsonObservation: &Value) -> Result<Vec<Value>, String> {
    let mut jsonGaps = jsonObservation["dictGaps"].clone();
    if !jsonGaps.is_object() { return Err("dictGaps must be an object".into()); }
    jsonGaps["bAtLeastLevel1"] = jsonObservation["dictVerdict"]["bAtLeastLevel1"].clone();
    flistDeriveRequirements(&jsonGaps, flistRequire(jsonObservation, "listLevel2Blockers")?, &jsonObservation["dictApplicability"])
}

#[cfg(test)]
mod tests {
    use super::*;

    fn ftFindState(jsonGaps: &Value, listBlockers: &[Value], jsonConditions: &Value, sName: &str) -> (String, String) {
        let listEntries = flistDeriveRequirements(jsonGaps, listBlockers, jsonConditions).unwrap();
        let jsonEntry = listEntries.iter().find(|jsonEntry| jsonEntry["sId"] == sName).unwrap();
        (jsonEntry["sState"].as_str().unwrap().into(), jsonEntry["sEvidence"].as_str().unwrap().into())
    }

    #[test]
    fn fnTakeEveryStateFromAnAnswer() {
        let jsonAnswers = json!({"github":{"sState":"matched", "sReason":""}, "zenodo":{"sState":"differs", "sReason":"two files"}});
        let mut jsonGaps = json!({"dictPublishedCopyStates":jsonAnswers, "dictPublicAccessStates":{"github":{"sState":"public"}, "zenodo":{"sState":"unknown", "sReason":"no answer"}}});
        for recordRule in LIST_RULES.iter().filter(|recordRule| !recordRule.sGap.is_empty()) { jsonGaps[recordRule.sGap] = json!(false); }
        let jsonConditions = json!({"always":true, "overleaf-bound":true, "arxiv-recorded":true, "image-pinned":false});
        let fjsonBlock = |sReason: &str, sScope: &str, sHint: &str| json!({"sCriterion":sReason, "sScope":sScope, "sRemediationHint":sHint});
        let listBlockers = [fjsonBlock("basename-collision", "step", "rename"), fjsonBlock("basename-collision", "workflow", "rename"), fjsonBlock("overleaf-verify-stale", "workflow", "ask again"), fjsonBlock("not-in-overleaf", "workflow", "push"), fjsonBlock("ai-models-undeclared", "step", "never")];
        for (sName, sState, sEvidence) in [("github-copy-matches", "met", ""), ("zenodo-copy-matches", "not-met", "two files"), ("github-repository-public", "met", ""), ("zenodo-archive-public", "unknown", "no answer"), ("unique-basenames", "not-met", "rename"),
            ("overleaf-figures-match", "unknown", "ask again push"), ("ai-models-declared", "not-met", ""), ("image-archive-answered", "not-applicable", ""), ("prompt-record", "not-evaluated", "")] {
            assert_eq!(ftFindState(&jsonGaps, &listBlockers, &jsonConditions, sName), (sState.into(), sEvidence.into()), "{sName}");
        }
        jsonGaps["bNoBasenameCollisions"] = json!(true);
        assert_eq!(ftFindState(&jsonGaps, &listBlockers, &jsonConditions, "unique-basenames").0, "met");
        for (sPointer, jsonValue) in [("/dictPublishedCopyStates/github/sState", json!("fine")), ("/bAiModelsDeclared", Value::Null), ("/dictPublicAccessStates/zenodo", Value::Null)] {
            let mut jsonDamaged = jsonGaps.clone();
            *jsonDamaged.pointer_mut(sPointer).unwrap() = jsonValue;
            assert!(flistDeriveRequirements(&jsonDamaged, &listBlockers, &jsonConditions).is_err(), "{sPointer}");
        }
        assert!(flistDeriveRequirements(&jsonGaps, &listBlockers, &json!({"always":true})).is_err());
    }
}
