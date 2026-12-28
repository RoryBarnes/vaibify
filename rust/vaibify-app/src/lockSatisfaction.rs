//! Does `requirements.lock` describe the packages of the image that will run it? The answer
//! needs a command in the container. Where none can run, the answer is unknown, which is
//! neither a match nor a difference.
#![forbid(unsafe_code)]

use std::collections::BTreeMap;
use std::sync::{Mutex, PoisonError};
use serde_json::{json, Value};

/// List each locked package that the image does not hold at the locked version. Packages
/// that only the image holds do not count, because the lock is a minimum.
fn flistFindMismatches(dictLocked: &BTreeMap<String, String>, dictInstalled: &BTreeMap<String, String>) -> Vec<String> {
    dictLocked.iter().filter(|(sPackage, sVersion)| dictInstalled.get(*sPackage) != Some(*sVersion)).map(|(sPackage, sVersion)| {
        let sFound = dictInstalled.get(sPackage).filter(|sFound| !sFound.is_empty()).map_or("nothing", String::as_str);
        format!("{sPackage}=={sVersion} (image has {sFound})")
    }).collect()
}

/// Name what an answer was measured against: the hash of the very bytes of the lock that
/// were read, and the running image. Either can change alone.
pub(crate) fn fsNameMeasuredState(sLockHash: &str, sRunningImage: &str) -> String { format!("{sLockHash}|{sRunningImage}") }

/// Describe the answer. `resultInstalled` holds the reason when the packages could not be
/// read; that is unknown, while an image without packages differs from every lock.
pub(crate) fn fjsonDescribe(dictLocked: &BTreeMap<String, String>, resultInstalled: &Result<BTreeMap<String, String>, String>, sMeasuredState: &str) -> Value {
    let (sState, saMismatches, sReason) = match resultInstalled {
        Err(sReason) => ("unknown", Vec::new(), if sReason.is_empty() { "the installed packages could not be read" } else { sReason }),
        Ok(dictInstalled) => {
            let saMismatches = flistFindMismatches(dictLocked, dictInstalled);
            (if saMismatches.is_empty() { "clean" } else { "mismatch" }, saMismatches, "")
        }
    };
    json!({"sState":sState, "listMismatches":saMismatches, "sReason":sReason, "sFingerprint":sMeasuredState})
}

/// Report whether this answer stops a rebuild. The answer is about the running container and
/// a rebuild runs the pinned image, so it counts only when the two are known to be the same.
pub(crate) fn fbBlocksRebuild(jsonAnswer: &Value, jsonImageCurrency: &Value) -> bool {
    jsonAnswer["sState"] == "mismatch" && jsonImageCurrency["bPinnedImageIsLive"] == true
}

/// The last answer for each container and project, for the dashboard, which may not ask again
/// by itself.
#[derive(Default)]
pub(crate) struct LockAnswers { lockAnswers: Mutex<BTreeMap<(String, String), Value>> }

impl LockAnswers {
    pub(crate) fn fnRemember(&self, sContainer: &str, sProject: &str, jsonAnswer: Value) {
        if sContainer.is_empty() { return; }
        let _ = self.lockAnswers.lock().unwrap_or_else(PoisonError::into_inner).insert((sContainer.into(), sProject.into()), jsonAnswer);
    }

    pub(crate) fn fnForget(&self, sContainer: &str, sProject: &str) {
        let _ = self.lockAnswers.lock().unwrap_or_else(PoisonError::into_inner).remove(&(sContainer.into(), sProject.into()));
    }

    /// Give the last answer, or nothing when nobody has asked. Once the lock or the image has
    /// changed, or its present state is not known, the answer is unknown.
    pub(crate) fn fjsonRecall(&self, sContainer: &str, sProject: &str, sPresentState: &str) -> Value {
        let dictAnswers = self.lockAnswers.lock().unwrap_or_else(PoisonError::into_inner);
        let Some(jsonAnswer) = dictAnswers.get(&(sContainer.into(), sProject.into())) else { return Value::Null; };
        let bKnown = !sPresentState.is_empty() && !sPresentState.starts_with('|') && !sPresentState.ends_with('|');
        if bKnown && jsonAnswer["sFingerprint"] == sPresentState { return jsonAnswer.clone(); }
        fjsonDescribe(&BTreeMap::new(), &Err("the lock or the running image changed since this was last asked".into()), "")
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fdictMake(listPairs: &[(&str, &str)]) -> BTreeMap<String, String> { listPairs.iter().map(|(sPackage, sVersion)| (sPackage.to_string(), sVersion.to_string())).collect() }

    #[test]
    fn fnTellADifferenceFromAnUnknown() {
        let dictLocked = fdictMake(&[("a", "1"), ("b", "2"), ("c", "3")]);
        let jsonDiffers = fjsonDescribe(&dictLocked, &Ok(fdictMake(&[("a", "1"), ("b", "9"), ("extra", "5")])), "h|i");
        assert_eq!(jsonDiffers, json!({"sState":"mismatch", "listMismatches":["b==2 (image has 9)", "c==3 (image has nothing)"], "sReason":"", "sFingerprint":"h|i"}));
        assert_eq!(fjsonDescribe(&dictLocked, &Ok(dictLocked.clone()), "")["sState"], "clean");
        assert_eq!(fjsonDescribe(&dictLocked, &Ok(BTreeMap::new()), "")["listMismatches"].as_array().unwrap().len(), 3);
        assert_eq!(fjsonDescribe(&dictLocked, &Err(String::new()), ""), json!({"sState":"unknown", "listMismatches":[], "sReason":"the installed packages could not be read", "sFingerprint":""}));
    }

    #[test]
    fn fnStopARebuildOnlyForTheSameImage() {
        for (sState, jsonLive, bExpected) in [("mismatch", json!(true), true), ("mismatch", json!(false), false), ("mismatch", Value::Null, false), ("unknown", json!(true), false), ("clean", json!(true), false)] {
            assert_eq!(fbBlocksRebuild(&json!({"sState":sState}), &json!({"bPinnedImageIsLive":jsonLive})), bExpected, "{sState} {jsonLive}");
        }
    }

    #[test]
    fn fnForgetAnAnswerAboutAnotherState() {
        let recordAnswers = LockAnswers::default();
        let sState = fsNameMeasuredState("hash", "image");
        let jsonAnswer = fjsonDescribe(&BTreeMap::new(), &Ok(BTreeMap::new()), &sState);
        recordAnswers.fnRemember("box", "one", jsonAnswer.clone());
        assert_eq!(recordAnswers.fjsonRecall("box", "one", &sState), jsonAnswer);
        assert_eq!((recordAnswers.fjsonRecall("box", "two", &sState), recordAnswers.fjsonRecall("other", "one", &sState)), (Value::Null, Value::Null));
        for (sHash, sImage) in [("other", "image"), ("hash", "other")] { assert_eq!(recordAnswers.fjsonRecall("box", "one", &fsNameMeasuredState(sHash, sImage))["sState"], "unknown"); }
        for (sHash, sImage) in [("", "image"), ("hash", ""), ("", "")] {
            let sUnmeasured = fsNameMeasuredState(sHash, sImage);
            recordAnswers.fnRemember("box", "one", fjsonDescribe(&BTreeMap::new(), &Ok(BTreeMap::new()), &sUnmeasured));
            assert_eq!(recordAnswers.fjsonRecall("box", "one", &sUnmeasured)["sState"], "unknown", "{sUnmeasured}");
        }
        recordAnswers.fnForget("box", "one");
        assert_eq!(recordAnswers.fjsonRecall("box", "one", &sState), Value::Null);
        recordAnswers.fnRemember("", "one", jsonAnswer);
        assert_eq!(recordAnswers.fjsonRecall("", "one", &sState), Value::Null);
    }
}
