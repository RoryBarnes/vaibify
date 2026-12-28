//! What a finished run measured, and whether those results were saved.
#![forbid(unsafe_code)]

use std::io;
use serde_json::{Map, Value, json};

fn ferrorRefuse(sReason: &str) -> io::Error { io::Error::new(io::ErrorKind::InvalidInput, sReason) }

/// Attribute recorded statistics to step ids through the run's own snapshot.
/// Numbers are one-based positions in that snapshot. Check the ids first,
/// because a repeated id would hand one step's results to another.
/// The second object holds each step's directory, for records saved before ids.
pub(crate) fn ftAttributeRunResults(jsonStepStats: &Value, jsonWorkflow: &Value) -> io::Result<(Value, Value)> {
    let dictEmpty = Map::new();
    let dictStats = match jsonStepStats {
        Value::Null => &dictEmpty,
        Value::Object(dictStats) => dictStats,
        _ => return Err(ferrorRefuse("Expected step statistics by step number")),
    };
    let dictWorkflow = jsonWorkflow.as_object().ok_or_else(|| ferrorRefuse("Expected a workflow"))?;
    let listSteps = match dictWorkflow.get("listSteps") {
        None | Some(Value::Null) => &[][..],
        Some(Value::Array(listSteps)) => listSteps,
        Some(_) => return Err(ferrorRefuse("Expected a list of workflow steps")),
    };
    let (mut dictResults, mut dictDirectories) = (Map::new(), Map::new());
    for (sNumber, jsonStats) in dictStats {
        let iNumber: usize = sNumber.parse().map_err(|_| ferrorRefuse("Expected a step number"))?;
        let Some(jsonStep) = iNumber.checked_sub(1).and_then(|iIndex| listSteps.get(iIndex)) else { continue; };
        let sStepId = match jsonStep.as_object().ok_or_else(|| ferrorRefuse("Expected a workflow step"))?.get("sStepId") {
            None | Some(Value::Null) => continue,
            Some(Value::String(sStepId)) if sStepId.is_empty() => continue,
            Some(Value::String(sStepId)) => sStepId,
            Some(_) => return Err(ferrorRefuse("Expected a text step id")),
        };
        if dictResults.insert(sStepId.clone(), jsonStats.clone()).is_some() {
            return Err(ferrorRefuse("Two steps share an id"));
        }
        let _ = dictDirectories.insert(sStepId.clone(), jsonStep.get("sDirectory").cloned().unwrap_or_else(|| json!("")));
    }
    Ok((Value::Object(dictResults), Value::Object(dictDirectories)))
}

/// Build a run's last event. The results count as saved only when both the
/// merge and the acknowledged write of the final state succeeded.
pub(crate) fn fjsonBuildFinalEvent(
    iExitCode: i64, sLogPath: &str, bResultsMerged: bool, sMergeDetail: &str, bFinalStateWritten: bool, bProvenanceDegraded: bool,
) -> Value {
    let bPersisted = bResultsMerged && bFinalStateWritten;
    let mut jsonEvent = json!({
        "sType":if iExitCode == 0 { "completed" } else { "failed" }, "iExitCode":iExitCode, "sLogPath":sLogPath,
        "bRunMetadataPersisted":bPersisted, "bProvenanceDegraded":bProvenanceDegraded,
    });
    if !bPersisted {
        let sDetail = if sMergeDetail.is_empty() { "the run's final state could not be written" } else { sMergeDetail };
        jsonEvent["sRunMetadataDetail"] = json!(sDetail);
    }
    jsonEvent
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnAttributeResultsToTheStepThatProducedThem() {
        let jsonWorkflow = json!({"listSteps":[{"sStepId":"first", "sDirectory":"one"}, {"sStepId":"", "sDirectory":"two"},
            {"sStepId":"third"}, {"sDirectory":"four"}]});
        let jsonStats = json!({"0":{"d":0}, "1":{"d":1.5}, "2":{"d":2}, "3":null, "4":{"d":4}, "5":{"d":5}, "10":{"d":10}});
        assert_eq!(ftAttributeRunResults(&jsonStats, &jsonWorkflow).unwrap(),
            (json!({"first":{"d":1.5}, "third":null}), json!({"first":"one", "third":""})));
        assert_eq!(ftAttributeRunResults(&Value::Null, &json!({})).unwrap(), (json!({}), json!({})));
    }

    #[test]
    fn fnRefuseResultsThatCannotBeAttributed() {
        for (jsonStats, jsonWorkflow, sReason) in [
            (json!([]), json!({}), "Expected step statistics by step number"),
            (json!({"1":{}}), json!([]), "Expected a workflow"), (json!({"1":{}}), Value::Null, "Expected a workflow"),
            (json!({"1":{}}), json!({"listSteps":{}}), "Expected a list of workflow steps"),
            (json!({"x":{}}), json!({"listSteps":[]}), "Expected a step number"),
            (json!({"1":{}}), json!({"listSteps":[3]}), "Expected a workflow step"),
            (json!({"1":{}}), json!({"listSteps":[{"sStepId":7}]}), "Expected a text step id"),
            (json!({"1":{}, "2":{}}), json!({"listSteps":[{"sStepId":"a"}, {"sStepId":"a"}]}), "Two steps share an id"),
        ] {
            assert_eq!(ftAttributeRunResults(&jsonStats, &jsonWorkflow).unwrap_err().to_string(), sReason);
        }
    }

    #[test]
    fn fnClaimSavedResultsOnlyWhenBothWritesSucceeded() {
        assert_eq!(fjsonBuildFinalEvent(0, "/log", true, "", true, true), json!({"sType":"completed", "iExitCode":0, "sLogPath":"/log",
            "bRunMetadataPersisted":true, "bProvenanceDegraded":true}));
        for (bMerged, sDetail, bWritten, sExpected) in [(true, "", false, "the run's final state could not be written"),
            (false, "refused", true, "refused"), (false, "refused", false, "refused")] {
            assert_eq!(fjsonBuildFinalEvent(3, "/log", bMerged, sDetail, bWritten, false), json!({"sType":"failed", "iExitCode":3,
                "sLogPath":"/log", "bRunMetadataPersisted":false, "bProvenanceDegraded":false, "sRunMetadataDetail":sExpected}));
        }
    }
}
