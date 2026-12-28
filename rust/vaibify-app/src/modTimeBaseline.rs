//! The file times one container's last check measured, and what changed since.
#![forbid(unsafe_code)]

use std::collections::BTreeMap;
use serde_json::Value;

/// One container's baseline. It names the workflow file it was measured for,
/// because a container can host several projects and an absent file reads as
/// changed. Keep the record when the container's caches are evicted, and
/// forget only its measurement.
#[derive(Default)]
pub(crate) struct ModTimeBaseline {
    sOwner: String,
    dictModTimes: BTreeMap<String, String>,
    optionaltAbsorbedRun: Option<(String, String, String)>,
}

fn foptionalsReadText<'a>(jsonState: &'a Value, sField: &str) -> Result<Option<&'a str>, &'static str> {
    match jsonState.get(sField) {
        None | Some(Value::Null) => Ok(None),
        Some(jsonText) => jsonText.as_str().map(Some).ok_or("Expected text in the run state"),
    }
}

impl ModTimeBaseline {
    fn fbMeasuredFor(&self, sOwner: &str) -> bool { self.sOwner == sOwner && !self.dictModTimes.is_empty() }

    /// Forget the measured times but remember the absorbed run. Merging that
    /// run again could report a change that was already reported.
    pub(crate) fn fnForgetMeasurement(&mut self) {
        self.sOwner.clear();
        self.dictModTimes.clear();
    }

    /// Overlay a partial measurement. Another project's baseline stands, and
    /// with none for this project the next check measures everything.
    pub(crate) fn fnMergeMeasurement(&mut self, sOwner: &str, dictMeasured: BTreeMap<String, String>) {
        if self.fbMeasuredFor(sOwner) { self.dictModTimes.extend(dictMeasured); }
    }

    /// Overlay the times a finished run measured for its own outputs, once per
    /// run. A second merge would hide a later change and report it again.
    /// A malformed state is an error and leaves the baseline as it was.
    pub(crate) fn fnAbsorbFinishedRun(&mut self, sOwner: &str, jsonState: &Value) -> Result<(), &'static str> {
        if jsonState.is_null() { return Ok(()); }
        if !jsonState.is_object() { return Err("Expected a run state"); }
        let dictMeasured = match jsonState.get("dictRunOutputModTimes") {
            None | Some(Value::Null) => return Ok(()),
            Some(Value::Object(dictTimes)) => dictTimes.iter()
                .map(|(sPath, jsonTime)| jsonTime.as_str().map(|sTime| (sPath.clone(), sTime.to_owned())))
                .collect::<Option<BTreeMap<_, _>>>().ok_or("Expected text output times")?,
            Some(_) => return Err("Expected output times by path"),
        };
        let bRunning = match jsonState.get("bRunning") {
            None | Some(Value::Null) => false,
            Some(jsonRunning) => jsonRunning.as_bool().ok_or("Expected a true or false running flag")?,
        };
        if dictMeasured.is_empty() || bRunning || foptionalsReadText(jsonState, "sWorkflowPath")? != Some(sOwner) { return Ok(()); }
        let sStart = foptionalsReadText(jsonState, "sStartTime")?.unwrap_or_default();
        let sEnd = foptionalsReadText(jsonState, "sEndTime")?.unwrap_or_default();
        let optionaltRun = Some((sOwner.to_owned(), sStart.to_owned(), sEnd.to_owned()));
        if self.optionaltAbsorbedRun == optionaltRun { return Ok(()); }
        self.optionaltAbsorbedRun = optionaltRun;
        self.fnMergeMeasurement(sOwner, dictMeasured);
        Ok(())
    }

    /// Replace the baseline with a complete measurement and return the changed
    /// files of each step. A live run moves the baseline without reporting.
    /// A file that is absent now is not reported here.
    pub(crate) fn flistDetectChangedFiles(
        &mut self, sOwner: &str, dictMeasured: BTreeMap<String, String>, listPathsByStep: &[(usize, Vec<String>)], bRunning: bool,
    ) -> Vec<(usize, Vec<String>)> {
        let bComparable = self.fbMeasuredFor(sOwner) && !bRunning;
        let dictPrevious = std::mem::replace(&mut self.dictModTimes, dictMeasured);
        sOwner.clone_into(&mut self.sOwner);
        if !bComparable { return Vec::new(); }
        listPathsByStep.iter().filter_map(|(iIndex, saPaths)| {
            let saChanged: Vec<String> = saPaths.iter().filter(|sPath| {
                let optionalsNew = self.dictModTimes.get(*sPath);
                optionalsNew.is_some_and(|sTime| !sTime.is_empty()) && optionalsNew != dictPrevious.get(*sPath)
            }).cloned().collect();
            (!saChanged.is_empty()).then_some((*iIndex, saChanged))
        }).collect()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use vaibify_runtime::workflowPlanning::flistResolveCheckedPaths;

    fn fdictTimes(jsonTimes: &Value) -> BTreeMap<String, String> { serde_json::from_value(jsonTimes.clone()).unwrap() }

    fn flistPaths() -> Vec<(usize, Vec<String>)> { vec![(0, vec!["a".into(), "b".into()]), (2, vec!["c".into(), "a".into()])] }

    fn fjsonRun(sEnd: &str) -> Value {
        json!({"bRunning":false, "sWorkflowPath":"one", "sStartTime":"s", "sEndTime":sEnd, "dictRunOutputModTimes":{"a":"2"}})
    }

    #[test]
    fn fnCheckOutputsInTheStepAndInputsInTheRepository() {
        let jsonWorkflow = json!({"listSteps":[
            {"sDirectory":"one", "saPlotFiles":["{sPlot}/a.{sType}"], "saOutputDataFiles":["b/../c", "/abs/{sType}", ""],
                "saInputDataFiles":["in/x", "/abs/y", "{unknown}/z", "{sType}"]},
            {"sDirectory":null, "saOutputDataFiles":["{unknown}"]}, {"sDirectory":"/else/", "saPlotFiles":["p"]}]});
        let jsonVariables = json!({"sRepoRoot":"/repo", "sPlot":"Plot", "sType":"pdf"});
        assert_eq!(json!(flistResolveCheckedPaths(&jsonWorkflow, &jsonVariables).unwrap()), json!([
            [0, ["/repo/one/b/../c", "/abs/pdf", "/repo/one/", "/repo/one/Plot/a.pdf", "/repo/in/x", "/abs/y", "/repo/pdf"]],
            [1, ["/repo/{unknown}"]], [2, ["/else/p"]]]));
        assert_eq!(flistResolveCheckedPaths(&jsonWorkflow, &json!({})).unwrap()[0].1,
            ["one/b/../c", "/abs/{sType}", "one/", "one/{sPlot}/a.{sType}", "/abs/y"]);
        assert!(flistResolveCheckedPaths(&json!({}), &json!({})).unwrap().is_empty());
        for (jsonBad, jsonValues, sReason) in [
            (json!([]), json!({}), "UnsupportedWorkflowObject"), (json!({"listSteps":null}), json!({}), "UnsupportedStepsArray"),
            (json!({"listSteps":[null]}), json!({}), "UnsupportedStepObject"),
            (json!({"listSteps":[{"sDirectory":3}]}), json!({}), "sDirectory must be a string"),
            (json!({"listSteps":[{"saInputDataFiles":"x"}]}), json!({}), "saInputDataFiles must be an array of strings"),
            (json!({}), json!([]), "workflow variables must be an object of strings"),
        ] {
            assert_eq!(flistResolveCheckedPaths(&jsonBad, &jsonValues).unwrap_err(), sReason);
        }
    }

    #[test]
    fn fnReportNewAndRewrittenFilesOncePerCheck() {
        let mut recordFirst = ModTimeBaseline::default();
        assert!(recordFirst.flistDetectChangedFiles("one", fdictTimes(&json!({"a":"1"})), &flistPaths(), false).is_empty());
        assert_eq!(recordFirst.flistDetectChangedFiles("one", fdictTimes(&json!({"a":"2"})), &flistPaths(), false).len(), 2);
        let mut recordBaseline = ModTimeBaseline { sOwner: "one".into(), dictModTimes: fdictTimes(&json!({"a":"1", "b":"1"})), ..ModTimeBaseline::default() };
        let jsonNew = json!({"a":"2", "b":"1", "c":"1"});
        assert_eq!(recordBaseline.flistDetectChangedFiles("one", fdictTimes(&jsonNew), &flistPaths(), false),
            [(0, vec!["a".to_owned()]), (2, vec!["c".to_owned(), "a".to_owned()])]);
        assert!(recordBaseline.flistDetectChangedFiles("one", fdictTimes(&jsonNew), &flistPaths(), false).is_empty());
        assert!(recordBaseline.flistDetectChangedFiles("one", fdictTimes(&json!({"a":"", "b":"1"})), &flistPaths(), false).is_empty());
    }

    #[test]
    fn fnMoveTheBaselineQuietlyDuringARunOrForAnotherProject() {
        for (sOwner, bRunning) in [("one", true), ("two", false)] {
            let mut recordBaseline = ModTimeBaseline { sOwner: "one".into(), dictModTimes: fdictTimes(&json!({"a":"1"})), ..ModTimeBaseline::default() };
            assert!(recordBaseline.flistDetectChangedFiles(sOwner, fdictTimes(&json!({"a":"2"})), &flistPaths(), bRunning).is_empty());
            assert!(recordBaseline.flistDetectChangedFiles(sOwner, fdictTimes(&json!({"a":"2"})), &flistPaths(), false).is_empty());
            assert_eq!(recordBaseline.flistDetectChangedFiles(sOwner, fdictTimes(&json!({"a":"3"})), &flistPaths(), false).len(), 2);
        }
    }

    #[test]
    fn fnAbsorbARunsOwnOutputsOnceAndStillReportALaterChange() {
        let mut recordBaseline = ModTimeBaseline { sOwner: "one".into(), dictModTimes: fdictTimes(&json!({"a":"1", "b":"1"})), ..ModTimeBaseline::default() };
        recordBaseline.fnAbsorbFinishedRun("one", &fjsonRun("e")).unwrap();
        assert!(recordBaseline.flistDetectChangedFiles("one", fdictTimes(&json!({"a":"2", "b":"1"})), &flistPaths(), false).is_empty());
        assert_eq!(recordBaseline.flistDetectChangedFiles("one", fdictTimes(&json!({"a":"3", "b":"1"})), &flistPaths(), false).len(), 2);
        recordBaseline.fnAbsorbFinishedRun("one", &fjsonRun("e")).unwrap();
        assert!(recordBaseline.flistDetectChangedFiles("one", fdictTimes(&json!({"a":"3", "b":"1"})), &flistPaths(), false).is_empty());
        recordBaseline.fnAbsorbFinishedRun("one", &fjsonRun("later")).unwrap();
        assert_eq!(recordBaseline.dictModTimes, fdictTimes(&json!({"a":"2", "b":"1"})));
    }

    #[test]
    fn fnRememberAnAbsorbedRunAfterTheTimesAreForgotten() {
        let mut recordBaseline = ModTimeBaseline { sOwner: "one".into(), dictModTimes: fdictTimes(&json!({"a":"1"})), ..ModTimeBaseline::default() };
        recordBaseline.fnAbsorbFinishedRun("one", &fjsonRun("e")).unwrap();
        assert_eq!(recordBaseline.flistDetectChangedFiles("one", fdictTimes(&json!({"a":"3"})), &flistPaths(), false).len(), 2);
        recordBaseline.fnForgetMeasurement();
        assert!(recordBaseline.dictModTimes.is_empty());
        // The run state could not be read at the first check after eviction.
        assert!(recordBaseline.flistDetectChangedFiles("one", fdictTimes(&json!({"a":"3"})), &flistPaths(), false).is_empty());
        recordBaseline.fnAbsorbFinishedRun("one", &fjsonRun("e")).unwrap();
        assert!(recordBaseline.flistDetectChangedFiles("one", fdictTimes(&json!({"a":"3"})), &flistPaths(), false).is_empty());
    }

    #[test]
    fn fnLeaveTheBaselineAloneWhenTheRunIsNotItsOwn() {
        let mut jsonLive = fjsonRun("e");
        jsonLive["bRunning"] = json!(true);
        let mut jsonOther = fjsonRun("e");
        jsonOther["sWorkflowPath"] = json!("two");
        let mut recordBaseline = ModTimeBaseline { sOwner: "one".into(), dictModTimes: fdictTimes(&json!({"a":"1"})), ..ModTimeBaseline::default() };
        for jsonState in [Value::Null, json!({}), jsonLive, jsonOther] {
            assert_eq!(recordBaseline.fnAbsorbFinishedRun("one", &jsonState), Ok(()));
        }
        recordBaseline.fnMergeMeasurement("two", fdictTimes(&json!({"a":"9"})));
        for (sField, jsonBad, sReason) in [
            ("dictRunOutputModTimes", json!([]), "Expected output times by path"), ("dictRunOutputModTimes", json!({"a":2}), "Expected text output times"),
            ("bRunning", json!("no"), "Expected a true or false running flag"), ("sWorkflowPath", json!(3), "Expected text in the run state"),
            ("sStartTime", json!(3), "Expected text in the run state"), ("sEndTime", json!([]), "Expected text in the run state"),
        ] {
            let mut jsonState = fjsonRun("e");
            jsonState[sField] = jsonBad;
            assert_eq!(recordBaseline.fnAbsorbFinishedRun("one", &jsonState), Err(sReason));
        }
        assert_eq!(recordBaseline.fnAbsorbFinishedRun("one", &json!([])), Err("Expected a run state"));
        assert_eq!(recordBaseline.dictModTimes, fdictTimes(&json!({"a":"1"})));
        let mut recordEmpty = ModTimeBaseline::default();
        recordEmpty.fnMergeMeasurement("", fdictTimes(&json!({"a":"9"})));
        assert!(recordEmpty.dictModTimes.is_empty());
    }
}
