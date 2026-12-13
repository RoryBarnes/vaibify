//! Literal ordered-graph cases call the real domain dependency kernel.
#![forbid(unsafe_code)]

use serde_json::Value;
use vaibify_domain::workflowDependencies::flistCreateReverseTopologicalOrder;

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
