//! The settings a project asks its steps to run under: fast on one computer, or
//! the same across processors. Published profiles never change; new ones are added.
#![forbid(unsafe_code)]

use serde_json::{json, Value};
use vaibify_domain::operationJournal::PythonString;
use crate::imageDeposit::{fbIsBlank, fsTrim};
use crate::pythonCharacters::fsQuotePythonString;

/// Build the profile that the project's answer names, or `speed-v1` when it
/// gives none. An unknown profile is an error, never replaced by the default.
pub(crate) fn fjsonBuildWantedProfile(jsonWorkflow: &Value) -> Result<Value, String> {
    let jsonAnswer = &jsonWorkflow["dictDeterminism"]["sExecutionProfile"];
    if fbIsBlank(jsonAnswer) || jsonAnswer == "speed-v1" {
        return Ok(json!({"sProfileId":"speed-v1", "dictRequested":{}, "sRequiredLevel":"", "listFloorKeys":[]}));
    }
    if jsonAnswer == "across-v1" {
        return Ok(json!({"sProfileId":"across-v1", "sRequiredLevel":"x86-64-v3", "listFloorKeys":["OPENBLAS_CORETYPE", "NPY_DISABLE_CPU_FEATURES"],
            "dictRequested":{"OPENBLAS_CORETYPE":"Haswell", "NPY_DISABLE_CPU_FEATURES":"AVX512_ICL,X86_V4", "OPENBLAS_NUM_THREADS":"1", "OMP_NUM_THREADS":"1"}}));
    }
    let sNamed = jsonAnswer.as_str().map_or_else(|| jsonAnswer.to_string(), |sAnswer| fsQuotePythonString(&PythonString::fsCreateFromUnicode(sAnswer)));
    Err(format!("this project asks for the execution profile {sNamed}, which this version of vaibify does not include; upgrade vaibify."))
}

/// Report whether the researcher chose between speed and repeatable files, and no
/// step is known to draw unseeded random numbers. Either choice passes, but it must
/// name a profile. Whether that profile exists is judged when it is built.
pub(crate) fn fbIsDeterminismDeclared(jsonWorkflow: &Value) -> bool {
    let bUnseeded = jsonWorkflow["listSteps"].as_array().is_some_and(|listSteps| listSteps.iter().any(|jsonStep| jsonStep["dictVerification"]["bUnseededRandomnessWarning"] == true));
    fbIsQuestionAnswered(&jsonWorkflow["dictDeterminism"]) && !bUnseeded
}

/// Report whether the project's answers choose between speed and repeatable files, and name a
/// profile.
pub(crate) fn fbIsQuestionAnswered(jsonAnswers: &Value) -> bool {
    let bChosen = jsonAnswers["sRepeatabilityAnswer"] == "speed" || jsonAnswers["sRepeatabilityAnswer"] == "across";
    let jsonProfile = &jsonAnswers["sExecutionProfile"];
    let bNamed = jsonProfile.as_str().map_or(!jsonProfile.is_null(), |sProfile| !fsTrim(sProfile).is_empty());
    bChosen && bNamed
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::rebuildRecord::fbIsRebuildRecordCurrent;

    #[test]
    fn fnUseTheProfileThatTheProjectNames() {
        for (jsonAnswer, sExpected) in [
            (Value::Null, "speed-v1"), (json!(""), "speed-v1"), (json!(false), "speed-v1"), (json!("speed-v1"), "speed-v1"), (json!("across-v1"), "across-v1"),
        ] {
            assert_eq!(fjsonBuildWantedProfile(&json!({"dictDeterminism":{"sExecutionProfile":jsonAnswer}})).unwrap()["sProfileId"], sExpected);
        }
        assert_eq!(fjsonBuildWantedProfile(&json!({"dictDeterminism":{"sExecutionProfile":"across-v1"}})), Ok(json!({"sProfileId":"across-v1", "sRequiredLevel":"x86-64-v3",
            "listFloorKeys":["OPENBLAS_CORETYPE", "NPY_DISABLE_CPU_FEATURES"],
            "dictRequested":{"NPY_DISABLE_CPU_FEATURES":"AVX512_ICL,X86_V4", "OMP_NUM_THREADS":"1", "OPENBLAS_CORETYPE":"Haswell", "OPENBLAS_NUM_THREADS":"1"}})));
        for jsonWorkflow in [json!({}), Value::Null, json!({"dictDeterminism":3})] { assert_eq!(fjsonBuildWantedProfile(&jsonWorkflow).unwrap()["sProfileId"], "speed-v1"); }
        assert_eq!(fjsonBuildWantedProfile(&json!({"dictDeterminism":{"sExecutionProfile":"across-v2"}})).unwrap_err(),
            "this project asks for the execution profile 'across-v2', which this version of vaibify does not include; upgrade vaibify.");
        assert!(fjsonBuildWantedProfile(&json!({"dictDeterminism":{"sExecutionProfile":["speed-v1"]}})).is_err());
    }

    #[test]
    fn fnNeedAnAnswerAndNoUnseededStep() {
        for (jsonAnswers, jsonWarning, bExpected) in [
            (json!({"sRepeatabilityAnswer":"speed", "sExecutionProfile":"speed-v1"}), json!(false), true), (json!({"sRepeatabilityAnswer":"across", "sExecutionProfile":"across-v1"}), Value::Null, true),
            (json!({"sRepeatabilityAnswer":"speed", "sExecutionProfile":"speed-v1"}), json!(true), false), (json!({"sRepeatabilityAnswer":"speed", "sExecutionProfile":"speed-v1"}), json!(1), true),
            (json!({"sRepeatabilityAnswer":"speed"}), Value::Null, false), (json!({"sRepeatabilityAnswer":"speed", "sExecutionProfile":" \u{1c}"}), Value::Null, false),
            (json!({"sRepeatabilityAnswer":"maybe", "sExecutionProfile":"speed-v1"}), Value::Null, false), (json!({"sExecutionProfile":"speed-v1"}), Value::Null, false),
            (json!({"bAcceptBlasVariance":true}), Value::Null, false), (Value::Null, Value::Null, false), (json!([]), Value::Null, false),
        ] {
            let jsonWorkflow = json!({"dictDeterminism":jsonAnswers, "listSteps":[{}, 3, {"dictVerification":{"bUnseededRandomnessWarning":jsonWarning}}]});
            assert_eq!(fbIsDeterminismDeclared(&jsonWorkflow), bExpected, "{jsonWorkflow}");
        }
    }

    #[test]
    fn fnRetireARebuildWhenTheAnswerChanges() {
        let fjsonAsk = |sAnswer: &str| fjsonBuildWantedProfile(&json!({"dictDeterminism":{"sExecutionProfile":sAnswer}})).unwrap_or_default();
        let mut jsonRecord = fjsonAsk("across-v1");
        for (sField, jsonValue) in [("iSchemaVersion", json!(8)), ("sStatus", json!("passed")), ("sComparisonPolicy", json!("comparison-v1")), ("sManifestDigestAtAttestation", json!("sha256:ab"))] {
            jsonRecord[sField] = jsonValue;
        }
        assert!(fbIsRebuildRecordCurrent(&jsonRecord, &fjsonAsk("across-v1"), "ab"));
        for sAnswer in ["speed-v1", "across-v2", ""] { assert!(!fbIsRebuildRecordCurrent(&jsonRecord, &fjsonAsk(sAnswer), "ab"), "{sAnswer}"); }
    }
}
