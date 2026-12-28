//! Independent edge literals exercise the decoded workflow boundary.
#![forbid(unsafe_code)]

use serde_json::{json, Value};
use vaibify_runtime::workflowPlanning::{fjsonPlanWorkflow, fsPlanWorkflowText};

#[test]
fn fnPlanTheIndependentWorkflowLiterals() {
    let jsonFixture: Value = serde_json::from_str(include_str!(
        "../../../tests/fixtures/workflowDependencies/planningCases.json",
    )).expect("literal workflow cases");
    assert_eq!(jsonFixture["iSchemaVersion"], 1);
    for jsonCase in jsonFixture["listCases"].as_array().expect("literal cases") {
        let resultPlan = fjsonPlanWorkflow(&jsonCase["jsonWorkflow"]);
        if jsonCase["bAccepted"].as_bool().expect("case disposition") {
            assert_eq!(resultPlan.expect("accepted workflow"), jsonCase["jsonExpected"],
                "{}", jsonCase["sCase"]);
        } else {
            assert_eq!(resultPlan, Err(jsonCase["sExpectedError"].as_str()
                .expect("literal refusal").to_string()), "{}", jsonCase["sCase"]);
        }
    }
}

#[test]
fn fnRefuseMalformedTextAndExcessiveCandidateWork() {
    assert!(fsPlanWorkflowText("not JSON").is_err());
    assert!(fsPlanWorkflowText("{} {}").is_err());
    assert!(fsPlanWorkflowText(&" ".repeat(65537)).is_err());
    let listSteps = vec![json!({}); 257];
    assert_eq!(fjsonPlanWorkflow(&json!({"listSteps": listSteps})),
        Err(String::from("workflow exceeds the candidate 256-step limit")));
    let sReferences = (0..65).map(|iIndex| format!("{{step:id{iIndex}.out}}"))
        .collect::<Vec<_>>().join(" ");
    let listSteps: Vec<Value> = (0..65).map(|iIndex| json!({
        "sStepId": format!("id{iIndex}"), "saCommands": [sReferences.clone()],
    })).collect();
    assert_eq!(fjsonPlanWorkflow(&json!({"listSteps": listSteps})),
        Err(String::from("dependency relation exceeds the candidate 4096-edge limit")));
}

#[test]
fn fnKeepThePathAndInputLimitEdgesExplicit() {
    let sDirectory = "a".repeat(4096);
    assert!(fjsonPlanWorkflow(&json!({"listSteps": [{"sDirectory": sDirectory}]})).is_ok());
    assert!(fjsonPlanWorkflow(&json!({"listSteps": [{"sDirectory": "a".repeat(4097)}]})).is_err());
    let mut sInput = String::from("{\"listSteps\":[]}");
    sInput.extend(std::iter::repeat_n(' ', 65536 - sInput.len()));
    assert!(fsPlanWorkflowText(&sInput).is_ok());
    sInput.push(' ');
    assert!(fsPlanWorkflowText(&sInput).is_err());
}
