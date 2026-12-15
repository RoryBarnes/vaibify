//! Literal ordered-graph cases call the real domain dependency kernel.
#![forbid(unsafe_code)]

use serde_json::Value;
use vaibify_domain::workflowDependencies::{
    flistCreateDownstreamIndices, flistCreateReverseTopologicalOrder,
};
use vaibify_runtime::workflowPlanning::fjsonPlanWorkflow;

#[test]
fn fnMatchTheLiteralDependencyOrders() {
    let jsonFixture: Value = serde_json::from_str(include_str!(
        "../../../tests/fixtures/workflowDependencies/cases.json",
    )).expect("literal dependency cases");
    assert_eq!(jsonFixture["iSchemaVersion"].as_u64(), Some(1));
    let listCases = jsonFixture["listCases"].as_array().expect("literal cases");
    assert_eq!(listCases.len(), 29);
    for jsonCase in listCases {
        let listChildren: Vec<Vec<usize>> = jsonCase["listChildren"].as_array()
            .expect("adjacency rows").iter().map(|jsonRow| {
                jsonRow.as_array().expect("child row").iter().map(|jsonChild| {
                    usize::try_from(jsonChild.as_u64().expect("nonnegative index"))
                        .expect("index fits usize")
                }).collect()
            }).collect();
        let listExpected: Vec<usize> = jsonCase["listExpectedReverseOrder"].as_array()
            .expect("literal expected order").iter().map(|jsonIndex| {
                usize::try_from(jsonIndex.as_u64().expect("nonnegative expected index"))
                    .expect("expected index fits usize")
            }).collect();
        let listActual = flistCreateReverseTopologicalOrder(&listChildren);
        assert_eq!(listActual, listExpected, "{}", jsonCase["sCase"]);
        let mut listSorted = listActual;
        listSorted.sort_unstable();
        assert_eq!(listSorted, (0..listChildren.len()).collect::<Vec<usize>>());
    }
}

fn flistReadMembershipRows(jsonRows: &Value) -> Vec<Vec<usize>> {
    jsonRows.as_array().expect("literal adjacency rows").iter().map(|jsonRow| {
        jsonRow.as_array().expect("literal child row").iter().map(|jsonIndex| {
            usize::try_from(jsonIndex.as_u64().expect("nonnegative literal index"))
                .expect("literal index fits usize")
        }).collect()
    }).collect()
}

#[test]
fn fnMatchLiteralDownstreamMembershipAndTheRealWorkflowPlannerRelation() {
    let jsonCorpus: Value = serde_json::from_str(include_str!(
        "../../../tests/fixtures/workflowDependencies/downstreamMembershipCases.json"))
        .expect("fixed downstream literals");
    assert_eq!(jsonCorpus["iSchemaVersion"], 1);
    for jsonCase in jsonCorpus["listCases"].as_array().expect("literal cases") {
        let listChildren = flistReadMembershipRows(&jsonCase["listChildren"]);
        let listExpected = flistReadMembershipRows(&jsonCase["listExpectedDownstream"]);
        assert_eq!(flistCreateDownstreamIndices(&listChildren).expect("valid materialized graph"),
            listExpected, "{}", jsonCase["sCase"]);
        let jsonPlan = fjsonPlanWorkflow(&jsonCase["dictWorkflow"]).expect("normalized workflow");
        assert_eq!(jsonPlan["listEdges"], jsonCase["listExpectedEdges"], "{}", jsonCase["sCase"]);
        let mut listPlannedChildren = vec![Vec::new(); listChildren.len()];
        for jsonEdge in jsonPlan["listEdges"].as_array().expect("real planner relation") {
            let iUpstream = usize::try_from(jsonEdge[0].as_u64().expect("upstream index"))
                .expect("upstream fits usize");
            let iChild = usize::try_from(jsonEdge[1].as_u64().expect("child index"))
                .expect("child fits usize");
            listPlannedChildren[iUpstream].push(iChild);
        }
        assert_eq!(flistCreateDownstreamIndices(&listPlannedChildren).expect("planner graph"),
            listExpected, "{}", jsonCase["sCase"]);
    }
}

#[test]
fn fnRefuseOutOfRangeChildrenBeforeMembershipIndexing() {
    let jsonCorpus: Value = serde_json::from_str(include_str!(
        "../../../tests/fixtures/workflowDependencies/downstreamMembershipCases.json"))
        .expect("fixed downstream literals");
    for jsonCase in jsonCorpus["listRefusals"].as_array().expect("typed refusals") {
        assert_eq!(flistCreateDownstreamIndices(&flistReadMembershipRows(&jsonCase["listChildren"]))
            .expect_err("out-of-range index must refuse"),
            jsonCase["sExpectedError"].as_str().expect("literal refusal"), "{}", jsonCase["sCase"]);
    }
}
