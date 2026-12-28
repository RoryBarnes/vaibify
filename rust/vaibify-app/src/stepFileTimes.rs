//! The newest file time of each kind for every step, as one check measured them.
#![forbid(unsafe_code)]

use std::collections::BTreeMap;
use serde_json::{Map, Value, json};
use vaibify_runtime::workflowPlanning::{flistResolveTestSourcePaths, ftResolveDeclaredPaths};

/// Group the newest measured time of each step's outputs, data, plots, inputs,
/// tests and test record. Times are whole seconds, written as text, and steps
/// are numbered from zero. A step with no measured file of a kind is left out,
/// so absence never reads as an old time. `dictMarkerPaths` names the file each
/// step's own test record was read from; a step without a record is not in it.
pub(crate) fn fjsonCollectStepTimes(
    jsonWorkflow: &Value, jsonVariables: &Value, dictMarkerPaths: &BTreeMap<usize, String>, dictModTimes: &BTreeMap<String, i64>,
) -> Result<Value, String> {
    let dictWorkflow = jsonWorkflow.as_object().ok_or("Expected a workflow")?;
    let listNone = Vec::new();
    let listSteps = dictWorkflow.get("listSteps").map_or(Some(&listNone), Value::as_array).ok_or("Expected a list of workflow steps")?;
    let (mut dictOutputs, mut dictData, mut dictPlots, mut dictInputs) = (Map::new(), Map::new(), Map::new(), Map::new());
    let (mut dictMarkers, mut dictTests, mut dictCategories) = (Map::new(), Map::new(), Map::new());
    for (iIndex, jsonStep) in listSteps.iter().enumerate() {
        let (saData, saPlots, saInputs) = ftResolveDeclaredPaths(jsonStep, jsonVariables)?;
        let listTests = flistResolveTestSourcePaths(jsonStep, jsonVariables)?;
        let saMarkers: Vec<String> = dictMarkerPaths.get(&iIndex).into_iter().cloned().collect();
        let saTests: Vec<String> = listTests.iter().map(|(_, sPath)| sPath.clone()).collect();
        let saOutputs = [saData.as_slice(), saPlots.as_slice()].concat();
        for (dictTimes, saPaths) in [
            (&mut dictOutputs, &saOutputs), (&mut dictData, &saData), (&mut dictPlots, &saPlots), (&mut dictInputs, &saInputs),
            (&mut dictMarkers, &saMarkers), (&mut dictTests, &saTests),
        ] {
            if let Some(iNewest) = saPaths.iter().filter_map(|sPath| dictModTimes.get(sPath)).max() {
                let _ = dictTimes.insert(iIndex.to_string(), json!(iNewest.to_string()));
            }
        }
        let dictMeasured: Map<String, Value> = listTests.iter().filter(|(sCategory, _)| !sCategory.is_empty())
            .filter_map(|(sCategory, sPath)| dictModTimes.get(sPath).map(|iTime| (sCategory.clone(), json!(iTime.to_string())))).collect();
        if !dictMeasured.is_empty() { let _ = dictCategories.insert(iIndex.to_string(), Value::Object(dictMeasured)); }
    }
    Ok(json!({
        "dictMaxMtimeByStep":dictOutputs, "dictMaxDataMtimeByStep":dictData, "dictMaxPlotMtimeByStep":dictPlots,
        "dictMaxInputMtimeByStep":dictInputs, "dictMarkerMtimeByStep":dictMarkers, "dictTestSourceMtimeByStep":dictTests,
        "dictTestCategoryMtimes":dictCategories,
    }))
}

#[cfg(test)]
mod tests {
    use super::*;
    use vaibify_runtime::workflowPlanning::foptionalsLocateTestMarker;

    fn fdictTimes(jsonTimes: &Value) -> BTreeMap<String, i64> { serde_json::from_value(jsonTimes.clone()).unwrap() }

    #[test]
    fn fnReportTheNewestMeasuredFileOfEachKind() {
        let jsonWorkflow = json!({"listSteps":[
            {"sDirectory":"a/one", "saOutputDataFiles":["x", "y"], "saPlotFiles":["{sPlot}.pdf"], "saInputDataFiles":["raw", "other"],
                "dictTests":{"listUserTests":[{"sFilePath":"mine.py"}]}},
            {"sDirectory":"two", "saOutputDataFiles":["gone"]},
            {"sDirectory":"three", "saPlotFiles":["p"]}]});
        let dictModTimes = fdictTimes(&json!({"/r/a/one/x":9, "/r/a/one/y":10, "/r/a/one/fig.pdf":8, "/r/raw":100, "/r/other":7, "/r/mine.py":6,
            "/r/a/one/tests/test_integrity_one.py":5, "/r/three/p":0, "/r/markers/one.json":4,
            "/r/markers/two.json":2, "/r/markers/three.json":3}));
        let dictMarkerPaths = BTreeMap::from([(0, "/r/markers/one.json".to_owned()), (2, "/r/markers/three.json".to_owned())]);
        assert_eq!(fjsonCollectStepTimes(&jsonWorkflow, &json!({"sRepoRoot":"/r", "sPlot":"fig"}), &dictMarkerPaths, &dictModTimes).unwrap(),
            json!({"dictMaxMtimeByStep":{"0":"10", "2":"0"}, "dictMaxDataMtimeByStep":{"0":"10"}, "dictMaxPlotMtimeByStep":{"0":"8", "2":"0"},
                "dictMaxInputMtimeByStep":{"0":"100"}, "dictMarkerMtimeByStep":{"0":"4", "2":"3"}, "dictTestSourceMtimeByStep":{"0":"6"},
                "dictTestCategoryMtimes":{"0":{"integrity":"5"}}}));
    }

    #[test]
    fn fnLocateAMarkerOnlyForAKnownStepAndWorkflow() {
        for (sRepo, sWorkflow, sDirectory, optionalsExpected) in [
            ("/r", "/r/w/flow.json", "/a/b/", Some("/r/.vaibify/test_markers/flow/a~1b.json")),
            ("/r", "flow.json", "a_b", Some("/r/.vaibify/test_markers/flow/a_b.json")),
            ("/r", "flow.json", "a~1b", Some("/r/.vaibify/test_markers/flow/a~01b.json")),
            ("/r/", "flow.json.json", "s", Some("/r/.vaibify/test_markers/flow.json/s.json")),
            ("/r", "flow", "s", Some("/r/.vaibify/test_markers/flow/s.json")),
            ("", "flow.json", "s", None), ("/r", "", "s", None), ("/r", "w/.json", "s", None), ("/r", "flow.json", "", None),
        ] {
            assert_eq!(foptionalsLocateTestMarker(sRepo, sWorkflow, sDirectory).as_deref(), optionalsExpected);
        }
    }

    #[test]
    fn fnRefuseAWorkflowWhoseTimesCannotBeGrouped() {
        for (jsonWorkflow, sReason) in [
            (json!([]), "Expected a workflow"), (json!({"listSteps":null}), "Expected a list of workflow steps"),
            (json!({"listSteps":[3]}), "UnsupportedStepObject"),
            (json!({"listSteps":[{"sDirectory":"s", "dictTests":[]}]}), "dictTests must be an object"),
        ] {
            assert_eq!(fjsonCollectStepTimes(&jsonWorkflow, &json!({}), &BTreeMap::new(), &BTreeMap::new()).unwrap_err(), sReason);
        }
    }
}
