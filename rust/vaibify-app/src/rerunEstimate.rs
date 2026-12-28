//! Say how long the steps of a rebuild took the last time. It is not a prediction: steps
//! that vaibify never timed are counted apart, and fetching the image is not included.
#![forbid(unsafe_code)]

use serde_json::{json, Value};

/// Add the last recorded times of the steps that will run.
pub(crate) fn fjsonEstimateRerun(jsonWorkflow: &Value) -> Value {
    let listSteps: Vec<&Value> = jsonWorkflow["listSteps"].as_array().into_iter().flatten().filter(|jsonStep| jsonStep.is_object() && jsonStep["bRunEnabled"] != false).collect();
    let daSeconds: Vec<f64> = listSteps.iter().filter_map(|jsonStep| jsonStep["dictRunStats"]["fWallClock"].as_f64()).filter(|dSeconds| *dSeconds >= 0.0).collect();
    let dTotal: f64 = daSeconds.iter().fold(0.0, |dSum, dSeconds| dSum + dSeconds);
    json!({"fRecordedSeconds":format!("{dTotal:.1}").parse::<f64>().unwrap_or(dTotal), "iStepsTimed":daSeconds.len(), "iStepsUntimed":listSteps.len() - daSeconds.len(), "bAnyStepTimed":!daSeconds.is_empty()})
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fnCountStepsWithoutATimeApart() {
        let fjsonStep = |jsonSeconds: Value| json!({"dictRunStats":{"fWallClock":jsonSeconds}});
        let jsonWorkflow = json!({"listSteps":[fjsonStep(json!(1.26)), fjsonStep(json!(0)), fjsonStep(json!(-1)), fjsonStep(json!("5")), {}, "odd", {"bRunEnabled":false, "dictRunStats":{"fWallClock":100}}, {"bRunEnabled":null, "dictRunStats":{"fWallClock":2}}]});
        assert_eq!(fjsonEstimateRerun(&jsonWorkflow), json!({"fRecordedSeconds":3.3, "iStepsTimed":3, "iStepsUntimed":3, "bAnyStepTimed":true}));
        assert_eq!(fjsonEstimateRerun(&json!({})), json!({"fRecordedSeconds":0.0, "iStepsTimed":0, "iStepsUntimed":0, "bAnyStepTimed":false}));
    }
}
