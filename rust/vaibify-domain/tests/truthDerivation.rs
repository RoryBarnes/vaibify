//! Independent frozen literal oracle: no implementation-derived expectations.
#![forbid(unsafe_code)]
#![deny(unused_must_use)]

extern crate vaibify_domain;

use vaibify_domain::truthDerivation::{
    fdictComputeTestAxes, fsAggregateUnitTestFromAxes, fsResolveCategoryAxisFromState,
    fsResolveUnitTestFromExitCode, fsRunVerdictFromHashes, TestAxes,
    TruthDerivationError, TruthInteger, TruthObject, TruthString, TruthValue,
    T_TEST_CATEGORY_AXIS_KEYS,
};

enum LiteralValue {
    Null,
    Boolean(bool),
    Integer(&'static str),
    Float(f64),
    String(&'static str),
    List(Vec<LiteralValue>),
    Object(Vec<(&'static str, LiteralValue)>),
}

fn fbMatchesString(sActual: &TruthString, sExpected: &str) -> bool {
    sActual.flistBorrowCodepoints().iter().copied()
        .eq(sExpected.chars().map(u32::from))
}

fn fbMatchesObject(
    dictActual: &TruthObject, listExpected: &[(&str, LiteralValue)], bKeepOrder: bool,
) -> bool {
    let listActual = dictActual.flistBorrowEntries();
    if listActual.len() != listExpected.len() {
        return false;
    }
    if bKeepOrder {
        return listActual.iter().zip(listExpected).all(|((sKey, jsonValue), (sExpectedKey, literalExpected))| {
            fbMatchesString(sKey, sExpectedKey) && fbMatchesLiteral(jsonValue, literalExpected, true)
        });
    }
    listExpected.iter().all(|(sExpectedKey, literalExpected)| {
        listActual.iter().find(|(sKey, _)| fbMatchesString(sKey, sExpectedKey))
            .map(|(_, jsonValue)| fbMatchesLiteral(jsonValue, literalExpected, false))
            .unwrap_or(false)
    })
}

fn fbMatchesLiteral(
    jsonActual: &TruthValue, literalExpected: &LiteralValue, bKeepObjectOrder: bool,
) -> bool {
    match (jsonActual, literalExpected) {
        (TruthValue::Null, LiteralValue::Null) => true,
        (TruthValue::Boolean(bActual), LiteralValue::Boolean(bExpected)) => bActual == bExpected,
        (TruthValue::Integer(iActual), LiteralValue::Integer(sExpected)) =>
            iActual.fsBorrowCanonicalDecimal() == *sExpected,
        (TruthValue::Float(dActual), LiteralValue::Float(dExpected)) =>
            dActual.to_bits() == dExpected.to_bits(),
        (TruthValue::String(sActual), LiteralValue::String(sExpected)) =>
            fbMatchesString(sActual, sExpected),
        (TruthValue::List(listActual), LiteralValue::List(listExpected)) =>
            listActual.len() == listExpected.len()
                && listActual.iter().zip(listExpected).all(|(jsonValue, literalValue)| {
                    fbMatchesLiteral(jsonValue, literalValue, bKeepObjectOrder)
                }),
        (TruthValue::Object(dictActual), LiteralValue::Object(listExpected)) =>
            fbMatchesObject(dictActual, listExpected, bKeepObjectOrder),
        _ => false,
    }
}

fn fjsonBuildInput(literalValue: &LiteralValue) -> Result<TruthValue, String> {
    let jsonValue = match literalValue {
        LiteralValue::Null => TruthValue::Null,
        LiteralValue::Boolean(bValue) => TruthValue::Boolean(*bValue),
        LiteralValue::Integer(sDecimal) => TruthValue::Integer(
            TruthInteger::fiCreateFromDecimal(sDecimal)
                .map_err(|_| "integer literal construction failed".to_string())?
        ),
        LiteralValue::Float(dValue) => TruthValue::Float(*dValue),
        LiteralValue::String(sValue) =>
            TruthValue::String(TruthString::fsCreateFromUnicode(sValue)),
        LiteralValue::List(listValues) => {
            let mut listActual = Vec::new();
            for literalChild in listValues {
                listActual.push(fjsonBuildInput(literalChild)?);
            }
            TruthValue::List(listActual)
        }
        LiteralValue::Object(listEntries) => {
            let mut dictActual = TruthObject::fdictCreateEmpty();
            for (sKey, literalChild) in listEntries {
                dictActual.fnInsert(TruthString::fsCreateFromUnicode(sKey), fjsonBuildInput(literalChild)?);
            }
            TruthValue::Object(dictActual)
        }
    };
    if !fbMatchesLiteral(&jsonValue, literalValue, true) {
        return Err("fixture changed literal type/value/codepoints/map order before target call".into());
    }
    Ok(jsonValue)
}

fn fnAssertAxes(recordActual: &TestAxes, literalExpected: &LiteralValue, sCaseId: &str) {
    if let LiteralValue::Object(listExpected) = literalExpected {
        assert!(
            fbMatchesObject(recordActual.fdictBorrowFields(), listExpected, false),
            "{}: exact fields/values or ordered modified-file list differ", sCaseId,
        );
    } else {
        panic!("{}: frozen axis expectation is not an object", sCaseId);
    }
}

#[test]
fn fnCheckH01NullBaseline() -> Result<(), String> {
    let jsonDictExpected = fjsonBuildInput(&LiteralValue::Null)?;
    let jsonDictOnDisk = fjsonBuildInput(&LiteralValue::Null)?;
    let resultActual = fsRunVerdictFromHashes(&jsonDictExpected, &jsonDictOnDisk);
    let sActual = resultActual.map_err(|_| "H01-null-baseline: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "unrecorded"), "H01-null-baseline: exact status differs");
    Ok(())
}

#[test]
fn fnCheckH02EmptyBaselineExtraObservation() -> Result<(), String> {
    let jsonDictExpected = fjsonBuildInput(&LiteralValue::Object(vec![]))?;
    let jsonDictOnDisk = fjsonBuildInput(&LiteralValue::Object(vec![
        ("segmentExtra/untracked.log", LiteralValue::String("observed-extra")),
    ]))?;
    let resultActual = fsRunVerdictFromHashes(&jsonDictExpected, &jsonDictOnDisk);
    let sActual = resultActual.map_err(|_| "H02-empty-baseline-extra-observation: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "unrecorded"), "H02-empty-baseline-extra-observation: exact status differs");
    Ok(())
}

#[test]
fn fnCheckH03KeyedMatchExtraIgnored() -> Result<(), String> {
    let jsonDictExpected = fjsonBuildInput(&LiteralValue::Object(vec![
        ("segmentAlpha/result.dat", LiteralValue::String("recorded-alpha")),
        ("segmentBeta/summary.log", LiteralValue::String("recorded-beta")),
    ]))?;
    let jsonDictOnDisk = fjsonBuildInput(&LiteralValue::Object(vec![
        ("segmentAlpha/result.dat", LiteralValue::String("recorded-alpha")),
        ("segmentBeta/summary.log", LiteralValue::String("recorded-beta")),
        ("segmentOther/result.dat", LiteralValue::String("unrelated-hash")),
    ]))?;
    let resultActual = fsRunVerdictFromHashes(&jsonDictExpected, &jsonDictOnDisk);
    let sActual = resultActual.map_err(|_| "H03-keyed-match-extra-ignored: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "match"), "H03-keyed-match-extra-ignored: exact status differs");
    Ok(())
}

#[test]
fn fnCheckH04SwappedValuesDistinctSameBasenames() -> Result<(), String> {
    let jsonDictExpected = fjsonBuildInput(&LiteralValue::Object(vec![
        ("segmentAlpha/result.dat", LiteralValue::String("recorded-alpha")),
        ("segmentBeta/result.dat", LiteralValue::String("recorded-beta")),
    ]))?;
    let jsonDictOnDisk = fjsonBuildInput(&LiteralValue::Object(vec![
        ("segmentAlpha/result.dat", LiteralValue::String("recorded-beta")),
        ("segmentBeta/result.dat", LiteralValue::String("recorded-alpha")),
    ]))?;
    let resultActual = fsRunVerdictFromHashes(&jsonDictExpected, &jsonDictOnDisk);
    let sActual = resultActual.map_err(|_| "H04-swapped-values-distinct-same-basenames: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "outputs-changed"), "H04-swapped-values-distinct-same-basenames: exact status differs");
    Ok(())
}

#[test]
fn fnCheckH05MissingOutranksPresentDrift() -> Result<(), String> {
    let jsonDictExpected = fjsonBuildInput(&LiteralValue::Object(vec![
        ("segmentBeta/summary.log", LiteralValue::String("recorded-beta")),
        ("segmentAlpha/result.dat", LiteralValue::String("recorded-alpha")),
    ]))?;
    let jsonDictOnDisk = fjsonBuildInput(&LiteralValue::Object(vec![
        ("segmentBeta/summary.log", LiteralValue::String("observed-beta-changed")),
    ]))?;
    let resultActual = fsRunVerdictFromHashes(&jsonDictExpected, &jsonDictOnDisk);
    let sActual = resultActual.map_err(|_| "H05-missing-outranks-present-drift: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "outputs-missing"), "H05-missing-outranks-present-drift: exact status differs");
    Ok(())
}

#[test]
fn fnCheckH06RightValueAtWrongKey() -> Result<(), String> {
    let jsonDictExpected = fjsonBuildInput(&LiteralValue::Object(vec![
        ("segmentAlpha/result.dat", LiteralValue::String("recorded-alpha")),
    ]))?;
    let jsonDictOnDisk = fjsonBuildInput(&LiteralValue::Object(vec![
        ("segmentOther/result.dat", LiteralValue::String("recorded-alpha")),
    ]))?;
    let resultActual = fsRunVerdictFromHashes(&jsonDictExpected, &jsonDictOnDisk);
    let sActual = resultActual.map_err(|_| "H06-right-value-at-wrong-key: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "outputs-missing"), "H06-right-value-at-wrong-key: exact status differs");
    Ok(())
}

#[test]
fn fnCheckH07NullObservedValue() -> Result<(), String> {
    let jsonDictExpected = fjsonBuildInput(&LiteralValue::Object(vec![
        ("segmentAlpha/result.dat", LiteralValue::String("recorded-alpha")),
    ]))?;
    let jsonDictOnDisk = fjsonBuildInput(&LiteralValue::Object(vec![
        ("segmentAlpha/result.dat", LiteralValue::Null),
    ]))?;
    let resultActual = fsRunVerdictFromHashes(&jsonDictExpected, &jsonDictOnDisk);
    let sActual = resultActual.map_err(|_| "H07-null-observed-value: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "outputs-missing"), "H07-null-observed-value: exact status differs");
    Ok(())
}

#[test]
fn fnCheckH08EmptyObservedValue() -> Result<(), String> {
    let jsonDictExpected = fjsonBuildInput(&LiteralValue::Object(vec![
        ("segmentAlpha/result.dat", LiteralValue::String("recorded-alpha")),
    ]))?;
    let jsonDictOnDisk = fjsonBuildInput(&LiteralValue::Object(vec![
        ("segmentAlpha/result.dat", LiteralValue::String("")),
    ]))?;
    let resultActual = fsRunVerdictFromHashes(&jsonDictExpected, &jsonDictOnDisk);
    let sActual = resultActual.map_err(|_| "H08-empty-observed-value: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "outputs-missing"), "H08-empty-observed-value: exact status differs");
    Ok(())
}

#[test]
fn fnCheckH09NullObservationMap() -> Result<(), String> {
    let jsonDictExpected = fjsonBuildInput(&LiteralValue::Object(vec![
        ("segmentAlpha/result.dat", LiteralValue::String("recorded-alpha")),
    ]))?;
    let jsonDictOnDisk = fjsonBuildInput(&LiteralValue::Null)?;
    let resultActual = fsRunVerdictFromHashes(&jsonDictExpected, &jsonDictOnDisk);
    let sActual = resultActual.map_err(|_| "H09-null-observation-map: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "outputs-missing"), "H09-null-observation-map: exact status differs");
    Ok(())
}

#[test]
fn fnCheckH10NullExpectedTokenPresentActual() -> Result<(), String> {
    let jsonDictExpected = fjsonBuildInput(&LiteralValue::Object(vec![
        ("segmentAlpha/result.dat", LiteralValue::Null),
    ]))?;
    let jsonDictOnDisk = fjsonBuildInput(&LiteralValue::Object(vec![
        ("segmentAlpha/result.dat", LiteralValue::String("observed-alpha")),
    ]))?;
    let resultActual = fsRunVerdictFromHashes(&jsonDictExpected, &jsonDictOnDisk);
    let sActual = resultActual.map_err(|_| "H10-null-expected-token-present-actual: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "outputs-changed"), "H10-null-expected-token-present-actual: exact status differs");
    Ok(())
}

#[test]
fn fnCheckH11EmptyTokensAreStillMissing() -> Result<(), String> {
    let jsonDictExpected = fjsonBuildInput(&LiteralValue::Object(vec![
        ("segmentAlpha/result.dat", LiteralValue::String("")),
    ]))?;
    let jsonDictOnDisk = fjsonBuildInput(&LiteralValue::Object(vec![
        ("segmentAlpha/result.dat", LiteralValue::String("")),
    ]))?;
    let resultActual = fsRunVerdictFromHashes(&jsonDictExpected, &jsonDictOnDisk);
    let sActual = resultActual.map_err(|_| "H11-empty-tokens-are-still-missing: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "outputs-missing"), "H11-empty-tokens-are-still-missing: exact status differs");
    Ok(())
}

#[test]
fn fnCheckH12CaseDistinctPathKeys() -> Result<(), String> {
    let jsonDictExpected = fjsonBuildInput(&LiteralValue::Object(vec![
        ("SegmentAlpha/result.dat", LiteralValue::String("recorded-alpha")),
    ]))?;
    let jsonDictOnDisk = fjsonBuildInput(&LiteralValue::Object(vec![
        ("segmentAlpha/result.dat", LiteralValue::String("recorded-alpha")),
    ]))?;
    let resultActual = fsRunVerdictFromHashes(&jsonDictExpected, &jsonDictOnDisk);
    let sActual = resultActual.map_err(|_| "H12-case-distinct-path-keys: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "outputs-missing"), "H12-case-distinct-path-keys: exact status differs");
    Ok(())
}

#[test]
fn fnCheckH13WhitespaceObservationIsPresent() -> Result<(), String> {
    let jsonDictExpected = fjsonBuildInput(&LiteralValue::Object(vec![
        ("segmentAlpha/result.dat", LiteralValue::String("recorded-alpha")),
    ]))?;
    let jsonDictOnDisk = fjsonBuildInput(&LiteralValue::Object(vec![
        ("segmentAlpha/result.dat", LiteralValue::String(" ")),
    ]))?;
    let resultActual = fsRunVerdictFromHashes(&jsonDictExpected, &jsonDictOnDisk);
    let sActual = resultActual.map_err(|_| "H13-whitespace-observation-is-present: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "outputs-changed"), "H13-whitespace-observation-is-present: exact status differs");
    Ok(())
}

#[test]
fn fnCheckA01NullLatestIgnoresOtherEvidence() -> Result<(), String> {
    let jsonDictLatestRun = fjsonBuildInput(&LiteralValue::Null)?;
    let jsonDictOnDiskHashes = fjsonBuildInput(&LiteralValue::Null)?;
    let jsonListAvailableCategories = fjsonBuildInput(&LiteralValue::List(vec![
        LiteralValue::String("additional"),
    ]))?;
    let jsonDictCategoryStates = fjsonBuildInput(&LiteralValue::Object(vec![
        ("additional", LiteralValue::Object(vec![
            ("bHasMarkerInfo", LiteralValue::Boolean(true)),
            ("sState", LiteralValue::String("passed")),
        ])),
    ]))?;
    let resultActual = fdictComputeTestAxes(&jsonDictLatestRun, &jsonDictOnDiskHashes, &jsonListAvailableCategories, &jsonDictCategoryStates);
    let recordActual = resultActual.map_err(|_| "A01-null-latest-ignores-other-evidence: unexpected error category".to_string())?;
    let literalExpected = LiteralValue::Object(vec![
        ("sUser", LiteralValue::String("")),
        ("sLastTestRun", LiteralValue::String("")),
        ("listModifiedFiles", LiteralValue::List(vec![])),
        ("sUnitTest", LiteralValue::String("untested")),
        ("sIntegrity", LiteralValue::String("untested")),
        ("sQualitative", LiteralValue::String("untested")),
        ("sQuantitative", LiteralValue::String("untested")),
    ]);
    fnAssertAxes(&recordActual, &literalExpected, "A01-null-latest-ignores-other-evidence");
    Ok(())
}

#[test]
fn fnCheckA02EmptyLatestFixedShape() -> Result<(), String> {
    let jsonDictLatestRun = fjsonBuildInput(&LiteralValue::Object(vec![]))?;
    let jsonDictOnDiskHashes = fjsonBuildInput(&LiteralValue::Object(vec![]))?;
    let jsonListAvailableCategories = fjsonBuildInput(&LiteralValue::Null)?;
    let jsonDictCategoryStates = fjsonBuildInput(&LiteralValue::Null)?;
    let resultActual = fdictComputeTestAxes(&jsonDictLatestRun, &jsonDictOnDiskHashes, &jsonListAvailableCategories, &jsonDictCategoryStates);
    let recordActual = resultActual.map_err(|_| "A02-empty-latest-fixed-shape: unexpected error category".to_string())?;
    let literalExpected = LiteralValue::Object(vec![
        ("sUser", LiteralValue::String("")),
        ("sLastTestRun", LiteralValue::String("")),
        ("listModifiedFiles", LiteralValue::List(vec![])),
        ("sUnitTest", LiteralValue::String("untested")),
        ("sIntegrity", LiteralValue::String("untested")),
        ("sQualitative", LiteralValue::String("untested")),
        ("sQuantitative", LiteralValue::String("untested")),
    ]);
    fnAssertAxes(&recordActual, &literalExpected, "A02-empty-latest-fixed-shape");
    Ok(())
}

#[test]
fn fnCheckA03NonemptyLatestNoCategories() -> Result<(), String> {
    let jsonDictLatestRun = fjsonBuildInput(&LiteralValue::Object(vec![
        ("sRunAtUtc", LiteralValue::String("2030-01-02T03:04:05Z")),
    ]))?;
    let jsonDictOnDiskHashes = fjsonBuildInput(&LiteralValue::Object(vec![]))?;
    let jsonListAvailableCategories = fjsonBuildInput(&LiteralValue::Null)?;
    let jsonDictCategoryStates = fjsonBuildInput(&LiteralValue::Null)?;
    let resultActual = fdictComputeTestAxes(&jsonDictLatestRun, &jsonDictOnDiskHashes, &jsonListAvailableCategories, &jsonDictCategoryStates);
    let recordActual = resultActual.map_err(|_| "A03-nonempty-latest-no-categories: unexpected error category".to_string())?;
    let literalExpected = LiteralValue::Object(vec![
        ("sUser", LiteralValue::String("")),
        ("sLastTestRun", LiteralValue::String("2030-01-02T03:04:05Z")),
        ("listModifiedFiles", LiteralValue::List(vec![])),
        ("sUnitTest", LiteralValue::String("untested")),
    ]);
    fnAssertAxes(&recordActual, &literalExpected, "A03-nonempty-latest-no-categories");
    Ok(())
}

#[test]
fn fnCheckA04NullTimestampAndOutputHashes() -> Result<(), String> {
    let jsonDictLatestRun = fjsonBuildInput(&LiteralValue::Object(vec![
        ("sRunAtUtc", LiteralValue::Null),
        ("dictOutputHashes", LiteralValue::Null),
    ]))?;
    let jsonDictOnDiskHashes = fjsonBuildInput(&LiteralValue::Null)?;
    let jsonListAvailableCategories = fjsonBuildInput(&LiteralValue::List(vec![
        LiteralValue::String("integrity"),
        LiteralValue::String("qualitative"),
        LiteralValue::String("quantitative"),
    ]))?;
    let jsonDictCategoryStates = fjsonBuildInput(&LiteralValue::Null)?;
    let resultActual = fdictComputeTestAxes(&jsonDictLatestRun, &jsonDictOnDiskHashes, &jsonListAvailableCategories, &jsonDictCategoryStates);
    let recordActual = resultActual.map_err(|_| "A04-null-timestamp-and-output-hashes: unexpected error category".to_string())?;
    let literalExpected = LiteralValue::Object(vec![
        ("sUser", LiteralValue::String("")),
        ("sLastTestRun", LiteralValue::Null),
        ("listModifiedFiles", LiteralValue::List(vec![])),
        ("sIntegrity", LiteralValue::String("untested")),
        ("sQualitative", LiteralValue::String("untested")),
        ("sQuantitative", LiteralValue::String("untested")),
        ("sUnitTest", LiteralValue::String("untested")),
    ]);
    fnAssertAxes(&recordActual, &literalExpected, "A04-null-timestamp-and-output-hashes");
    Ok(())
}

#[test]
fn fnCheckA05UnmarkedStatesDoNotSpeak() -> Result<(), String> {
    let jsonDictLatestRun = fjsonBuildInput(&LiteralValue::Object(vec![
        ("dictOutputHashes", LiteralValue::Object(vec![])),
    ]))?;
    let jsonDictOnDiskHashes = fjsonBuildInput(&LiteralValue::Object(vec![]))?;
    let jsonListAvailableCategories = fjsonBuildInput(&LiteralValue::List(vec![
        LiteralValue::String("integrity"),
        LiteralValue::String("qualitative"),
    ]))?;
    let jsonDictCategoryStates = fjsonBuildInput(&LiteralValue::Object(vec![
        ("integrity", LiteralValue::Object(vec![
            ("bHasMarkerInfo", LiteralValue::Boolean(false)),
            ("sState", LiteralValue::String("failed")),
        ])),
        ("qualitative", LiteralValue::Object(vec![
            ("sState", LiteralValue::String("passed")),
        ])),
    ]))?;
    let resultActual = fdictComputeTestAxes(&jsonDictLatestRun, &jsonDictOnDiskHashes, &jsonListAvailableCategories, &jsonDictCategoryStates);
    let recordActual = resultActual.map_err(|_| "A05-unmarked-states-do-not-speak: unexpected error category".to_string())?;
    let literalExpected = LiteralValue::Object(vec![
        ("sUser", LiteralValue::String("")),
        ("sLastTestRun", LiteralValue::String("")),
        ("listModifiedFiles", LiteralValue::List(vec![])),
        ("sIntegrity", LiteralValue::String("untested")),
        ("sQualitative", LiteralValue::String("untested")),
        ("sUnitTest", LiteralValue::String("untested")),
    ]);
    fnAssertAxes(&recordActual, &literalExpected, "A05-unmarked-states-do-not-speak");
    Ok(())
}

#[test]
fn fnCheckA06MarkerAggregateExcludesUnmarkedAvailableAxis() -> Result<(), String> {
    let jsonDictLatestRun = fjsonBuildInput(&LiteralValue::Object(vec![
        ("sRunAtUtc", LiteralValue::String("2030-02-03T04:05:06Z")),
    ]))?;
    let jsonDictOnDiskHashes = fjsonBuildInput(&LiteralValue::Object(vec![]))?;
    let jsonListAvailableCategories = fjsonBuildInput(&LiteralValue::List(vec![
        LiteralValue::String("integrity"),
        LiteralValue::String("qualitative"),
        LiteralValue::String("quantitative"),
    ]))?;
    let jsonDictCategoryStates = fjsonBuildInput(&LiteralValue::Object(vec![
        ("integrity", LiteralValue::Object(vec![
            ("bHasMarkerInfo", LiteralValue::Boolean(true)),
            ("sState", LiteralValue::String("passed")),
        ])),
    ]))?;
    let resultActual = fdictComputeTestAxes(&jsonDictLatestRun, &jsonDictOnDiskHashes, &jsonListAvailableCategories, &jsonDictCategoryStates);
    let recordActual = resultActual.map_err(|_| "A06-marker-aggregate-excludes-unmarked-available-axis: unexpected error category".to_string())?;
    let literalExpected = LiteralValue::Object(vec![
        ("sUser", LiteralValue::String("")),
        ("sLastTestRun", LiteralValue::String("2030-02-03T04:05:06Z")),
        ("listModifiedFiles", LiteralValue::List(vec![])),
        ("sIntegrity", LiteralValue::String("passed-from-marker")),
        ("sQualitative", LiteralValue::String("untested")),
        ("sQuantitative", LiteralValue::String("untested")),
        ("sUnitTest", LiteralValue::String("passed-from-marker")),
    ]);
    fnAssertAxes(&recordActual, &literalExpected, "A06-marker-aggregate-excludes-unmarked-available-axis");
    Ok(())
}

#[test]
fn fnCheckA07MarkerFailureOutranksPass() -> Result<(), String> {
    let jsonDictLatestRun = fjsonBuildInput(&LiteralValue::Object(vec![
        ("dictOutputHashes", LiteralValue::Object(vec![])),
    ]))?;
    let jsonDictOnDiskHashes = fjsonBuildInput(&LiteralValue::Object(vec![]))?;
    let jsonListAvailableCategories = fjsonBuildInput(&LiteralValue::List(vec![
        LiteralValue::String("integrity"),
        LiteralValue::String("qualitative"),
    ]))?;
    let jsonDictCategoryStates = fjsonBuildInput(&LiteralValue::Object(vec![
        ("integrity", LiteralValue::Object(vec![
            ("bHasMarkerInfo", LiteralValue::Boolean(true)),
            ("sState", LiteralValue::String("failed")),
        ])),
        ("qualitative", LiteralValue::Object(vec![
            ("bHasMarkerInfo", LiteralValue::Boolean(true)),
            ("sState", LiteralValue::String("passed")),
        ])),
    ]))?;
    let resultActual = fdictComputeTestAxes(&jsonDictLatestRun, &jsonDictOnDiskHashes, &jsonListAvailableCategories, &jsonDictCategoryStates);
    let recordActual = resultActual.map_err(|_| "A07-marker-failure-outranks-pass: unexpected error category".to_string())?;
    let literalExpected = LiteralValue::Object(vec![
        ("sUser", LiteralValue::String("")),
        ("sLastTestRun", LiteralValue::String("")),
        ("listModifiedFiles", LiteralValue::List(vec![])),
        ("sIntegrity", LiteralValue::String("failed")),
        ("sQualitative", LiteralValue::String("passed-from-marker")),
        ("sUnitTest", LiteralValue::String("failed")),
    ]);
    fnAssertAxes(&recordActual, &literalExpected, "A07-marker-failure-outranks-pass");
    Ok(())
}

#[test]
fn fnCheckA08MarkedUnknownWithChangedReason() -> Result<(), String> {
    let jsonDictLatestRun = fjsonBuildInput(&LiteralValue::Object(vec![
        ("sRunAtUtc", LiteralValue::String("2030-03-04T05:06:07Z")),
    ]))?;
    let jsonDictOnDiskHashes = fjsonBuildInput(&LiteralValue::Object(vec![]))?;
    let jsonListAvailableCategories = fjsonBuildInput(&LiteralValue::List(vec![
        LiteralValue::String("integrity"),
    ]))?;
    let jsonDictCategoryStates = fjsonBuildInput(&LiteralValue::Object(vec![
        ("integrity", LiteralValue::Object(vec![
            ("bHasMarkerInfo", LiteralValue::Boolean(true)),
            ("sState", LiteralValue::String("unknown")),
            ("sNotCurrentBecause", LiteralValue::String("outputs-changed")),
        ])),
    ]))?;
    let resultActual = fdictComputeTestAxes(&jsonDictLatestRun, &jsonDictOnDiskHashes, &jsonListAvailableCategories, &jsonDictCategoryStates);
    let recordActual = resultActual.map_err(|_| "A08-marked-unknown-with-changed-reason: unexpected error category".to_string())?;
    let literalExpected = LiteralValue::Object(vec![
        ("sUser", LiteralValue::String("")),
        ("sLastTestRun", LiteralValue::String("2030-03-04T05:06:07Z")),
        ("listModifiedFiles", LiteralValue::List(vec![])),
        ("sIntegrity", LiteralValue::String("outputs-changed")),
        ("sUnitTest", LiteralValue::String("outputs-changed")),
    ]);
    fnAssertAxes(&recordActual, &literalExpected, "A08-marked-unknown-with-changed-reason");
    Ok(())
}

#[test]
fn fnCheckA09UniformMarkedMissingReason() -> Result<(), String> {
    let jsonDictLatestRun = fjsonBuildInput(&LiteralValue::Object(vec![
        ("dictOutputHashes", LiteralValue::Object(vec![
            ("segmentAlpha/result.dat", LiteralValue::String("recorded-alpha")),
        ])),
    ]))?;
    let jsonDictOnDiskHashes = fjsonBuildInput(&LiteralValue::Object(vec![]))?;
    let jsonListAvailableCategories = fjsonBuildInput(&LiteralValue::List(vec![
        LiteralValue::String("integrity"),
        LiteralValue::String("quantitative"),
    ]))?;
    let jsonDictCategoryStates = fjsonBuildInput(&LiteralValue::Object(vec![
        ("integrity", LiteralValue::Object(vec![
            ("bHasMarkerInfo", LiteralValue::Boolean(true)),
            ("sState", LiteralValue::String("untested")),
            ("sNotCurrentBecause", LiteralValue::String("outputs-missing")),
        ])),
        ("quantitative", LiteralValue::Object(vec![
            ("bHasMarkerInfo", LiteralValue::Boolean(true)),
            ("sState", LiteralValue::Null),
            ("sNotCurrentBecause", LiteralValue::String("outputs-missing")),
        ])),
    ]))?;
    let resultActual = fdictComputeTestAxes(&jsonDictLatestRun, &jsonDictOnDiskHashes, &jsonListAvailableCategories, &jsonDictCategoryStates);
    let recordActual = resultActual.map_err(|_| "A09-uniform-marked-missing-reason: unexpected error category".to_string())?;
    let literalExpected = LiteralValue::Object(vec![
        ("sUser", LiteralValue::String("")),
        ("sLastTestRun", LiteralValue::String("")),
        ("listModifiedFiles", LiteralValue::List(vec![])),
        ("sIntegrity", LiteralValue::String("outputs-missing")),
        ("sQuantitative", LiteralValue::String("outputs-missing")),
        ("sUnitTest", LiteralValue::String("outputs-missing")),
    ]);
    fnAssertAxes(&recordActual, &literalExpected, "A09-uniform-marked-missing-reason");
    Ok(())
}

#[test]
fn fnCheckA10MixedMarkerStatesAreUntested() -> Result<(), String> {
    let jsonDictLatestRun = fjsonBuildInput(&LiteralValue::Object(vec![
        ("dictOutputHashes", LiteralValue::Object(vec![])),
    ]))?;
    let jsonDictOnDiskHashes = fjsonBuildInput(&LiteralValue::Object(vec![]))?;
    let jsonListAvailableCategories = fjsonBuildInput(&LiteralValue::List(vec![
        LiteralValue::String("integrity"),
        LiteralValue::String("qualitative"),
    ]))?;
    let jsonDictCategoryStates = fjsonBuildInput(&LiteralValue::Object(vec![
        ("integrity", LiteralValue::Object(vec![
            ("bHasMarkerInfo", LiteralValue::Boolean(true)),
            ("sState", LiteralValue::String("passed")),
        ])),
        ("qualitative", LiteralValue::Object(vec![
            ("bHasMarkerInfo", LiteralValue::Boolean(true)),
            ("sState", LiteralValue::String("untested")),
            ("sNotCurrentBecause", LiteralValue::String("outputs-changed")),
        ])),
    ]))?;
    let resultActual = fdictComputeTestAxes(&jsonDictLatestRun, &jsonDictOnDiskHashes, &jsonListAvailableCategories, &jsonDictCategoryStates);
    let recordActual = resultActual.map_err(|_| "A10-mixed-marker-states-are-untested: unexpected error category".to_string())?;
    let literalExpected = LiteralValue::Object(vec![
        ("sUser", LiteralValue::String("")),
        ("sLastTestRun", LiteralValue::String("")),
        ("listModifiedFiles", LiteralValue::List(vec![])),
        ("sIntegrity", LiteralValue::String("passed-from-marker")),
        ("sQualitative", LiteralValue::String("outputs-changed")),
        ("sUnitTest", LiteralValue::String("untested")),
    ]);
    fnAssertAxes(&recordActual, &literalExpected, "A10-mixed-marker-states-are-untested");
    Ok(())
}

#[test]
fn fnCheckA11StaleUnknownNotGreen() -> Result<(), String> {
    let jsonDictLatestRun = fjsonBuildInput(&LiteralValue::Object(vec![
        ("dictOutputHashes", LiteralValue::Object(vec![])),
    ]))?;
    let jsonDictOnDiskHashes = fjsonBuildInput(&LiteralValue::Object(vec![]))?;
    let jsonListAvailableCategories = fjsonBuildInput(&LiteralValue::List(vec![
        LiteralValue::String("integrity"),
    ]))?;
    let jsonDictCategoryStates = fjsonBuildInput(&LiteralValue::Object(vec![
        ("integrity", LiteralValue::Object(vec![
            ("bHasMarkerInfo", LiteralValue::Boolean(true)),
            ("sState", LiteralValue::String("stale")),
            ("sNotCurrentBecause", LiteralValue::String("unrecognized-reason")),
        ])),
    ]))?;
    let resultActual = fdictComputeTestAxes(&jsonDictLatestRun, &jsonDictOnDiskHashes, &jsonListAvailableCategories, &jsonDictCategoryStates);
    let recordActual = resultActual.map_err(|_| "A11-stale-unknown-not-green: unexpected error category".to_string())?;
    let literalExpected = LiteralValue::Object(vec![
        ("sUser", LiteralValue::String("")),
        ("sLastTestRun", LiteralValue::String("")),
        ("listModifiedFiles", LiteralValue::List(vec![])),
        ("sIntegrity", LiteralValue::String("untested")),
        ("sUnitTest", LiteralValue::String("untested")),
    ]);
    fnAssertAxes(&recordActual, &literalExpected, "A11-stale-unknown-not-green");
    Ok(())
}

#[test]
fn fnCheckA12SuppliedPassIsNotRederivedFromRawRun() -> Result<(), String> {
    let jsonDictLatestRun = fjsonBuildInput(&LiteralValue::Object(vec![
        ("iExitStatus", LiteralValue::Integer("19")),
        ("dictOutputHashes", LiteralValue::Object(vec![
            ("segmentAlpha/result.dat", LiteralValue::String("recorded-alpha")),
        ])),
    ]))?;
    let jsonDictOnDiskHashes = fjsonBuildInput(&LiteralValue::Object(vec![
        ("segmentAlpha/result.dat", LiteralValue::String("observed-alpha-changed")),
    ]))?;
    let jsonListAvailableCategories = fjsonBuildInput(&LiteralValue::List(vec![
        LiteralValue::String("integrity"),
    ]))?;
    let jsonDictCategoryStates = fjsonBuildInput(&LiteralValue::Object(vec![
        ("integrity", LiteralValue::Object(vec![
            ("bHasMarkerInfo", LiteralValue::Boolean(true)),
            ("sState", LiteralValue::String("passed")),
            ("sNotCurrentBecause", LiteralValue::String("outputs-missing")),
        ])),
    ]))?;
    let resultActual = fdictComputeTestAxes(&jsonDictLatestRun, &jsonDictOnDiskHashes, &jsonListAvailableCategories, &jsonDictCategoryStates);
    let recordActual = resultActual.map_err(|_| "A12-supplied-pass-is-not-rederived-from-raw-run: unexpected error category".to_string())?;
    let literalExpected = LiteralValue::Object(vec![
        ("sUser", LiteralValue::String("")),
        ("sLastTestRun", LiteralValue::String("")),
        ("listModifiedFiles", LiteralValue::List(vec![
            LiteralValue::String("segmentAlpha/result.dat"),
        ])),
        ("sIntegrity", LiteralValue::String("passed-from-marker")),
        ("sUnitTest", LiteralValue::String("passed-from-marker")),
    ]);
    fnAssertAxes(&recordActual, &literalExpected, "A12-supplied-pass-is-not-rederived-from-raw-run");
    Ok(())
}

#[test]
fn fnCheckA13SuppliedFailureWinsReason() -> Result<(), String> {
    let jsonDictLatestRun = fjsonBuildInput(&LiteralValue::Object(vec![
        ("dictOutputHashes", LiteralValue::Object(vec![])),
    ]))?;
    let jsonDictOnDiskHashes = fjsonBuildInput(&LiteralValue::Object(vec![]))?;
    let jsonListAvailableCategories = fjsonBuildInput(&LiteralValue::List(vec![
        LiteralValue::String("integrity"),
    ]))?;
    let jsonDictCategoryStates = fjsonBuildInput(&LiteralValue::Object(vec![
        ("integrity", LiteralValue::Object(vec![
            ("bHasMarkerInfo", LiteralValue::Boolean(true)),
            ("sState", LiteralValue::String("failed")),
            ("sNotCurrentBecause", LiteralValue::String("outputs-changed")),
        ])),
    ]))?;
    let resultActual = fdictComputeTestAxes(&jsonDictLatestRun, &jsonDictOnDiskHashes, &jsonListAvailableCategories, &jsonDictCategoryStates);
    let recordActual = resultActual.map_err(|_| "A13-supplied-failure-wins-reason: unexpected error category".to_string())?;
    let literalExpected = LiteralValue::Object(vec![
        ("sUser", LiteralValue::String("")),
        ("sLastTestRun", LiteralValue::String("")),
        ("listModifiedFiles", LiteralValue::List(vec![])),
        ("sIntegrity", LiteralValue::String("failed")),
        ("sUnitTest", LiteralValue::String("failed")),
    ]);
    fnAssertAxes(&recordActual, &literalExpected, "A13-supplied-failure-wins-reason");
    Ok(())
}

#[test]
fn fnCheckA14UnnecessaryMarkerStateIsNotLiveGreen() -> Result<(), String> {
    let jsonDictLatestRun = fjsonBuildInput(&LiteralValue::Object(vec![
        ("dictOutputHashes", LiteralValue::Object(vec![])),
    ]))?;
    let jsonDictOnDiskHashes = fjsonBuildInput(&LiteralValue::Object(vec![]))?;
    let jsonListAvailableCategories = fjsonBuildInput(&LiteralValue::List(vec![
        LiteralValue::String("integrity"),
    ]))?;
    let jsonDictCategoryStates = fjsonBuildInput(&LiteralValue::Object(vec![
        ("integrity", LiteralValue::Object(vec![
            ("bHasMarkerInfo", LiteralValue::Boolean(true)),
            ("sState", LiteralValue::String("unnecessary")),
        ])),
    ]))?;
    let resultActual = fdictComputeTestAxes(&jsonDictLatestRun, &jsonDictOnDiskHashes, &jsonListAvailableCategories, &jsonDictCategoryStates);
    let recordActual = resultActual.map_err(|_| "A14-unnecessary-marker-state-is-not-live-green: unexpected error category".to_string())?;
    let literalExpected = LiteralValue::Object(vec![
        ("sUser", LiteralValue::String("")),
        ("sLastTestRun", LiteralValue::String("")),
        ("listModifiedFiles", LiteralValue::List(vec![])),
        ("sIntegrity", LiteralValue::String("untested")),
        ("sUnitTest", LiteralValue::String("untested")),
    ]);
    fnAssertAxes(&recordActual, &literalExpected, "A14-unnecessary-marker-state-is-not-live-green");
    Ok(())
}

#[test]
fn fnCheckA15ExtraCategoryKeepsDerivedKey() -> Result<(), String> {
    let jsonDictLatestRun = fjsonBuildInput(&LiteralValue::Object(vec![
        ("dictOutputHashes", LiteralValue::Object(vec![])),
    ]))?;
    let jsonDictOnDiskHashes = fjsonBuildInput(&LiteralValue::Object(vec![]))?;
    let jsonListAvailableCategories = fjsonBuildInput(&LiteralValue::List(vec![]))?;
    let jsonDictCategoryStates = fjsonBuildInput(&LiteralValue::Object(vec![
        ("additional", LiteralValue::Object(vec![
            ("bHasMarkerInfo", LiteralValue::Boolean(true)),
            ("sState", LiteralValue::String("passed")),
        ])),
    ]))?;
    let resultActual = fdictComputeTestAxes(&jsonDictLatestRun, &jsonDictOnDiskHashes, &jsonListAvailableCategories, &jsonDictCategoryStates);
    let recordActual = resultActual.map_err(|_| "A15-extra-category-keeps-derived-key: unexpected error category".to_string())?;
    let literalExpected = LiteralValue::Object(vec![
        ("sUser", LiteralValue::String("")),
        ("sLastTestRun", LiteralValue::String("")),
        ("listModifiedFiles", LiteralValue::List(vec![])),
        ("sAdditional", LiteralValue::String("passed-from-marker")),
        ("sUnitTest", LiteralValue::String("passed-from-marker")),
    ]);
    fnAssertAxes(&recordActual, &literalExpected, "A15-extra-category-keeps-derived-key");
    Ok(())
}

#[test]
fn fnCheckA16EmptyCategoryNameProducesSKey() -> Result<(), String> {
    let jsonDictLatestRun = fjsonBuildInput(&LiteralValue::Object(vec![
        ("dictOutputHashes", LiteralValue::Object(vec![])),
    ]))?;
    let jsonDictOnDiskHashes = fjsonBuildInput(&LiteralValue::Object(vec![]))?;
    let jsonListAvailableCategories = fjsonBuildInput(&LiteralValue::List(vec![]))?;
    let jsonDictCategoryStates = fjsonBuildInput(&LiteralValue::Object(vec![
        ("", LiteralValue::Object(vec![
            ("bHasMarkerInfo", LiteralValue::Boolean(true)),
            ("sState", LiteralValue::String("failed")),
        ])),
    ]))?;
    let resultActual = fdictComputeTestAxes(&jsonDictLatestRun, &jsonDictOnDiskHashes, &jsonListAvailableCategories, &jsonDictCategoryStates);
    let recordActual = resultActual.map_err(|_| "A16-empty-category-name-produces-s-key: unexpected error category".to_string())?;
    let literalExpected = LiteralValue::Object(vec![
        ("sUser", LiteralValue::String("")),
        ("sLastTestRun", LiteralValue::String("")),
        ("listModifiedFiles", LiteralValue::List(vec![])),
        ("s", LiteralValue::String("failed")),
        ("sUnitTest", LiteralValue::String("failed")),
    ]);
    fnAssertAxes(&recordActual, &literalExpected, "A16-empty-category-name-produces-s-key");
    Ok(())
}

#[test]
fn fnCheckA17ModifiedListSortedExcludesMissingAndExtra() -> Result<(), String> {
    let jsonDictLatestRun = fjsonBuildInput(&LiteralValue::Object(vec![
        ("dictOutputHashes", LiteralValue::Object(vec![
            ("segmentZulu/z.log", LiteralValue::String("recorded-zulu")),
            ("segmentAlpha/a.dat", LiteralValue::String("recorded-alpha")),
            ("segmentMissing/m.dat", LiteralValue::String("recorded-missing")),
        ])),
    ]))?;
    let jsonDictOnDiskHashes = fjsonBuildInput(&LiteralValue::Object(vec![
        ("segmentZulu/z.log", LiteralValue::String("observed-zulu-changed")),
        ("segmentAlpha/a.dat", LiteralValue::String("observed-alpha-changed")),
        ("segmentExtra/e.dat", LiteralValue::String("observed-extra")),
    ]))?;
    let jsonListAvailableCategories = fjsonBuildInput(&LiteralValue::List(vec![
        LiteralValue::String("integrity"),
    ]))?;
    let jsonDictCategoryStates = fjsonBuildInput(&LiteralValue::Object(vec![]))?;
    let resultActual = fdictComputeTestAxes(&jsonDictLatestRun, &jsonDictOnDiskHashes, &jsonListAvailableCategories, &jsonDictCategoryStates);
    let recordActual = resultActual.map_err(|_| "A17-modified-list-sorted-excludes-missing-and-extra: unexpected error category".to_string())?;
    let literalExpected = LiteralValue::Object(vec![
        ("sUser", LiteralValue::String("")),
        ("sLastTestRun", LiteralValue::String("")),
        ("listModifiedFiles", LiteralValue::List(vec![
            LiteralValue::String("segmentAlpha/a.dat"),
            LiteralValue::String("segmentZulu/z.log"),
        ])),
        ("sIntegrity", LiteralValue::String("untested")),
        ("sUnitTest", LiteralValue::String("untested")),
    ]);
    fnAssertAxes(&recordActual, &literalExpected, "A17-modified-list-sorted-excludes-missing-and-extra");
    Ok(())
}

#[test]
fn fnCheckA18TruthyNonbooleanMarkerFlag() -> Result<(), String> {
    let jsonDictLatestRun = fjsonBuildInput(&LiteralValue::Object(vec![
        ("dictOutputHashes", LiteralValue::Object(vec![])),
    ]))?;
    let jsonDictOnDiskHashes = fjsonBuildInput(&LiteralValue::Object(vec![]))?;
    let jsonListAvailableCategories = fjsonBuildInput(&LiteralValue::List(vec![
        LiteralValue::String("integrity"),
    ]))?;
    let jsonDictCategoryStates = fjsonBuildInput(&LiteralValue::Object(vec![
        ("integrity", LiteralValue::Object(vec![
            ("bHasMarkerInfo", LiteralValue::String("false")),
            ("sState", LiteralValue::String("passed")),
        ])),
    ]))?;
    let resultActual = fdictComputeTestAxes(&jsonDictLatestRun, &jsonDictOnDiskHashes, &jsonListAvailableCategories, &jsonDictCategoryStates);
    let recordActual = resultActual.map_err(|_| "A18-truthy-nonboolean-marker-flag: unexpected error category".to_string())?;
    let literalExpected = LiteralValue::Object(vec![
        ("sUser", LiteralValue::String("")),
        ("sLastTestRun", LiteralValue::String("")),
        ("listModifiedFiles", LiteralValue::List(vec![])),
        ("sIntegrity", LiteralValue::String("passed-from-marker")),
        ("sUnitTest", LiteralValue::String("passed-from-marker")),
    ]);
    fnAssertAxes(&recordActual, &literalExpected, "A18-truthy-nonboolean-marker-flag");
    Ok(())
}

#[test]
fn fnCheckA19CaseCollidingCategoryOrder() -> Result<(), String> {
    let jsonDictLatestRun = fjsonBuildInput(&LiteralValue::Object(vec![
        ("dictOutputHashes", LiteralValue::Object(vec![])),
    ]))?;
    let jsonDictOnDiskHashes = fjsonBuildInput(&LiteralValue::Object(vec![]))?;
    let jsonListAvailableCategories = fjsonBuildInput(&LiteralValue::List(vec![]))?;
    let jsonDictCategoryStates = fjsonBuildInput(&LiteralValue::Object(vec![
        ("integrity", LiteralValue::Object(vec![
            ("bHasMarkerInfo", LiteralValue::Boolean(true)),
            ("sState", LiteralValue::String("failed")),
        ])),
        ("Integrity", LiteralValue::Object(vec![
            ("bHasMarkerInfo", LiteralValue::Boolean(true)),
            ("sState", LiteralValue::String("passed")),
        ])),
    ]))?;
    let resultActual = fdictComputeTestAxes(&jsonDictLatestRun, &jsonDictOnDiskHashes, &jsonListAvailableCategories, &jsonDictCategoryStates);
    let recordActual = resultActual.map_err(|_| "A19-case-colliding-category-order: unexpected error category".to_string())?;
    let literalExpected = LiteralValue::Object(vec![
        ("sUser", LiteralValue::String("")),
        ("sLastTestRun", LiteralValue::String("")),
        ("listModifiedFiles", LiteralValue::List(vec![])),
        ("sIntegrity", LiteralValue::String("passed-from-marker")),
        ("sUnitTest", LiteralValue::String("passed-from-marker")),
    ]);
    fnAssertAxes(&recordActual, &literalExpected, "A19-case-colliding-category-order");
    Ok(())
}

#[test]
fn fnCheckA20ReservedCategoryKeyCollision() -> Result<(), String> {
    let jsonDictLatestRun = fjsonBuildInput(&LiteralValue::Object(vec![
        ("dictOutputHashes", LiteralValue::Object(vec![])),
    ]))?;
    let jsonDictOnDiskHashes = fjsonBuildInput(&LiteralValue::Object(vec![]))?;
    let jsonListAvailableCategories = fjsonBuildInput(&LiteralValue::List(vec![]))?;
    let jsonDictCategoryStates = fjsonBuildInput(&LiteralValue::Object(vec![
        ("user", LiteralValue::Object(vec![
            ("bHasMarkerInfo", LiteralValue::Boolean(true)),
            ("sState", LiteralValue::String("passed")),
        ])),
    ]))?;
    let resultActual = fdictComputeTestAxes(&jsonDictLatestRun, &jsonDictOnDiskHashes, &jsonListAvailableCategories, &jsonDictCategoryStates);
    let recordActual = resultActual.map_err(|_| "A20-reserved-category-key-collision: unexpected error category".to_string())?;
    let literalExpected = LiteralValue::Object(vec![
        ("sUser", LiteralValue::String("passed-from-marker")),
        ("sLastTestRun", LiteralValue::String("")),
        ("listModifiedFiles", LiteralValue::List(vec![])),
        ("sUnitTest", LiteralValue::String("passed-from-marker")),
    ]);
    fnAssertAxes(&recordActual, &literalExpected, "A20-reserved-category-key-collision");
    Ok(())
}

#[test]
fn fnCheckA21QuiescencePersonalLayerIgnored() -> Result<(), String> {
    let jsonDictLatestRun = fjsonBuildInput(&LiteralValue::Object(vec![
        ("sRunAtUtc", LiteralValue::String("2030-04-05T06:07:08Z")),
        ("sUser", LiteralValue::String("passed")),
        ("bQuiescent", LiteralValue::Boolean(false)),
        ("dictPersonalLayer", LiteralValue::Object(vec![
            ("sAnswer", LiteralValue::String("declared-private")),
        ])),
    ]))?;
    let jsonDictOnDiskHashes = fjsonBuildInput(&LiteralValue::Object(vec![]))?;
    let jsonListAvailableCategories = fjsonBuildInput(&LiteralValue::List(vec![
        LiteralValue::String("integrity"),
    ]))?;
    let jsonDictCategoryStates = fjsonBuildInput(&LiteralValue::Object(vec![
        ("integrity", LiteralValue::Object(vec![
            ("bHasMarkerInfo", LiteralValue::Boolean(true)),
            ("sState", LiteralValue::String("passed")),
            ("bQuiescent", LiteralValue::Boolean(false)),
            ("personalLayer", LiteralValue::String("unanswered")),
        ])),
    ]))?;
    let resultActual = fdictComputeTestAxes(&jsonDictLatestRun, &jsonDictOnDiskHashes, &jsonListAvailableCategories, &jsonDictCategoryStates);
    let recordActual = resultActual.map_err(|_| "A21-quiescence-personal-layer-ignored: unexpected error category".to_string())?;
    let literalExpected = LiteralValue::Object(vec![
        ("sUser", LiteralValue::String("")),
        ("sLastTestRun", LiteralValue::String("2030-04-05T06:07:08Z")),
        ("listModifiedFiles", LiteralValue::List(vec![])),
        ("sIntegrity", LiteralValue::String("passed-from-marker")),
        ("sUnitTest", LiteralValue::String("passed-from-marker")),
    ]);
    fnAssertAxes(&recordActual, &literalExpected, "A21-quiescence-personal-layer-ignored");
    Ok(())
}

#[test]
fn fnCheckA22NullObservationsWithRecordedHashesError() -> Result<(), String> {
    let jsonDictLatestRun = fjsonBuildInput(&LiteralValue::Object(vec![
        ("dictOutputHashes", LiteralValue::Object(vec![
            ("segmentAlpha/result.dat", LiteralValue::String("recorded-alpha")),
        ])),
    ]))?;
    let jsonDictOnDiskHashes = fjsonBuildInput(&LiteralValue::Null)?;
    let jsonListAvailableCategories = fjsonBuildInput(&LiteralValue::List(vec![]))?;
    let jsonDictCategoryStates = fjsonBuildInput(&LiteralValue::Object(vec![]))?;
    let resultActual = fdictComputeTestAxes(&jsonDictLatestRun, &jsonDictOnDiskHashes, &jsonListAvailableCategories, &jsonDictCategoryStates);
    assert!(matches!(resultActual, Err(TruthDerivationError::AttributeError)), "A22-null-observations-with-recorded-hashes-error: expected exact AttributeError category");
    Ok(())
}

#[test]
fn fnCheckA23NullCategoryStateError() -> Result<(), String> {
    let jsonDictLatestRun = fjsonBuildInput(&LiteralValue::Object(vec![
        ("dictOutputHashes", LiteralValue::Object(vec![])),
    ]))?;
    let jsonDictOnDiskHashes = fjsonBuildInput(&LiteralValue::Object(vec![]))?;
    let jsonListAvailableCategories = fjsonBuildInput(&LiteralValue::List(vec![]))?;
    let jsonDictCategoryStates = fjsonBuildInput(&LiteralValue::Object(vec![
        ("integrity", LiteralValue::Null),
    ]))?;
    let resultActual = fdictComputeTestAxes(&jsonDictLatestRun, &jsonDictOnDiskHashes, &jsonListAvailableCategories, &jsonDictCategoryStates);
    assert!(matches!(resultActual, Err(TruthDerivationError::AttributeError)), "A23-null-category-state-error: expected exact AttributeError category");
    Ok(())
}

#[test]
fn fnCheckA24UnicodeFirstCharacterExpands() -> Result<(), String> {
    let jsonDictLatestRun = fjsonBuildInput(&LiteralValue::Object(vec![
        ("dictOutputHashes", LiteralValue::Object(vec![])),
    ]))?;
    let jsonDictOnDiskHashes = fjsonBuildInput(&LiteralValue::Object(vec![]))?;
    let jsonListAvailableCategories = fjsonBuildInput(&LiteralValue::List(vec![]))?;
    let jsonDictCategoryStates = fjsonBuildInput(&LiteralValue::Object(vec![
        ("\u{df}ignal", LiteralValue::Object(vec![
            ("bHasMarkerInfo", LiteralValue::Boolean(true)),
            ("sState", LiteralValue::String("passed")),
        ])),
    ]))?;
    let resultActual = fdictComputeTestAxes(&jsonDictLatestRun, &jsonDictOnDiskHashes, &jsonListAvailableCategories, &jsonDictCategoryStates);
    let recordActual = resultActual.map_err(|_| "A24-unicode-first-character-expands: unexpected error category".to_string())?;
    let literalExpected = LiteralValue::Object(vec![
        ("sUser", LiteralValue::String("")),
        ("sLastTestRun", LiteralValue::String("")),
        ("listModifiedFiles", LiteralValue::List(vec![])),
        ("sSSignal", LiteralValue::String("passed-from-marker")),
        ("sUnitTest", LiteralValue::String("passed-from-marker")),
    ]);
    fnAssertAxes(&recordActual, &literalExpected, "A24-unicode-first-character-expands");
    Ok(())
}

#[test]
fn fnCheckG01NullAxisList() -> Result<(), String> {
    let jsonListAxisValues = fjsonBuildInput(&LiteralValue::Null)?;
    let resultActual = fsAggregateUnitTestFromAxes(&jsonListAxisValues);
    let sActual = resultActual.map_err(|_| "G01-null-axis-list: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "unnecessary"), "G01-null-axis-list: exact status differs");
    Ok(())
}

#[test]
fn fnCheckG02EmptyAxisList() -> Result<(), String> {
    let jsonListAxisValues = fjsonBuildInput(&LiteralValue::List(vec![]))?;
    let resultActual = fsAggregateUnitTestFromAxes(&jsonListAxisValues);
    let sActual = resultActual.map_err(|_| "G02-empty-axis-list: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "unnecessary"), "G02-empty-axis-list: exact status differs");
    Ok(())
}

#[test]
fn fnCheckG03FailureOutranksUnknownAndMarker() -> Result<(), String> {
    let jsonListAxisValues = fjsonBuildInput(&LiteralValue::List(vec![
        LiteralValue::String("unknown"),
        LiteralValue::String("failed"),
        LiteralValue::String("passed-from-marker"),
    ]))?;
    let resultActual = fsAggregateUnitTestFromAxes(&jsonListAxisValues);
    let sActual = resultActual.map_err(|_| "G03-failure-outranks-unknown-and-marker: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "failed"), "G03-failure-outranks-unknown-and-marker: exact status differs");
    Ok(())
}

#[test]
fn fnCheckG04UnknownBreaksGreen() -> Result<(), String> {
    let jsonListAxisValues = fjsonBuildInput(&LiteralValue::List(vec![
        LiteralValue::String("passed"),
        LiteralValue::String("unknown"),
    ]))?;
    let resultActual = fsAggregateUnitTestFromAxes(&jsonListAxisValues);
    let sActual = resultActual.map_err(|_| "G04-unknown-breaks-green: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "untested"), "G04-unknown-breaks-green: exact status differs");
    Ok(())
}

#[test]
fn fnCheckG05MarkerProvenanceInMixedGreen() -> Result<(), String> {
    let jsonListAxisValues = fjsonBuildInput(&LiteralValue::List(vec![
        LiteralValue::String("passed"),
        LiteralValue::String("unnecessary"),
        LiteralValue::String("passed-from-marker"),
    ]))?;
    let resultActual = fsAggregateUnitTestFromAxes(&jsonListAxisValues);
    let sActual = resultActual.map_err(|_| "G05-marker-provenance-in-mixed-green: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "passed-from-marker"), "G05-marker-provenance-in-mixed-green: exact status differs");
    Ok(())
}

#[test]
fn fnCheckG06FreshGreenPlusUnnecessary() -> Result<(), String> {
    let jsonListAxisValues = fjsonBuildInput(&LiteralValue::List(vec![
        LiteralValue::String("unnecessary"),
        LiteralValue::String("passed"),
    ]))?;
    let resultActual = fsAggregateUnitTestFromAxes(&jsonListAxisValues);
    let sActual = resultActual.map_err(|_| "G06-fresh-green-plus-unnecessary: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "passed"), "G06-fresh-green-plus-unnecessary: exact status differs");
    Ok(())
}

#[test]
fn fnCheckG07OnlyUnnecessary() -> Result<(), String> {
    let jsonListAxisValues = fjsonBuildInput(&LiteralValue::List(vec![
        LiteralValue::String("unnecessary"),
        LiteralValue::String("unnecessary"),
    ]))?;
    let resultActual = fsAggregateUnitTestFromAxes(&jsonListAxisValues);
    let sActual = resultActual.map_err(|_| "G07-only-unnecessary: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "unnecessary"), "G07-only-unnecessary: exact status differs");
    Ok(())
}

#[test]
fn fnCheckG08MissingAndChangedAreNotGreen() -> Result<(), String> {
    let jsonListAxisValues = fjsonBuildInput(&LiteralValue::List(vec![
        LiteralValue::String("outputs-missing"),
        LiteralValue::String("outputs-changed"),
        LiteralValue::String("passed"),
    ]))?;
    let resultActual = fsAggregateUnitTestFromAxes(&jsonListAxisValues);
    let sActual = resultActual.map_err(|_| "G08-missing-and-changed-are-not-green: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "untested"), "G08-missing-and-changed-are-not-green: exact status differs");
    Ok(())
}

#[test]
fn fnCheckG09NullMemberAndStale() -> Result<(), String> {
    let jsonListAxisValues = fjsonBuildInput(&LiteralValue::List(vec![
        LiteralValue::Null,
        LiteralValue::String("stale"),
    ]))?;
    let resultActual = fsAggregateUnitTestFromAxes(&jsonListAxisValues);
    let sActual = resultActual.map_err(|_| "G09-null-member-and-stale: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "untested"), "G09-null-member-and-stale: exact status differs");
    Ok(())
}

#[test]
fn fnCheckG10MarkerPlusUntested() -> Result<(), String> {
    let jsonListAxisValues = fjsonBuildInput(&LiteralValue::List(vec![
        LiteralValue::String("passed-from-marker"),
        LiteralValue::String("untested"),
    ]))?;
    let resultActual = fsAggregateUnitTestFromAxes(&jsonListAxisValues);
    let sActual = resultActual.map_err(|_| "G10-marker-plus-untested: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "untested"), "G10-marker-plus-untested: exact status differs");
    Ok(())
}

#[test]
fn fnCheckL01NullState() -> Result<(), String> {
    let jsonDictState = fjsonBuildInput(&LiteralValue::Null)?;
    let resultActual = fsResolveCategoryAxisFromState(&jsonDictState);
    let sActual = resultActual.map_err(|_| "L01-null-state: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "untested"), "L01-null-state: exact status differs");
    Ok(())
}

#[test]
fn fnCheckL02EmptyState() -> Result<(), String> {
    let jsonDictState = fjsonBuildInput(&LiteralValue::Object(vec![]))?;
    let resultActual = fsResolveCategoryAxisFromState(&jsonDictState);
    let sActual = resultActual.map_err(|_| "L02-empty-state: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "untested"), "L02-empty-state: exact status differs");
    Ok(())
}

#[test]
fn fnCheckL03LivePassKeepsLiveWord() -> Result<(), String> {
    let jsonDictState = fjsonBuildInput(&LiteralValue::Object(vec![
        ("sState", LiteralValue::String("passed")),
        ("sNotCurrentBecause", LiteralValue::String("outputs-missing")),
    ]))?;
    let resultActual = fsResolveCategoryAxisFromState(&jsonDictState);
    let sActual = resultActual.map_err(|_| "L03-live-pass-keeps-live-word: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "passed"), "L03-live-pass-keeps-live-word: exact status differs");
    Ok(())
}

#[test]
fn fnCheckL04LiveFailureKeepsLiveWord() -> Result<(), String> {
    let jsonDictState = fjsonBuildInput(&LiteralValue::Object(vec![
        ("sState", LiteralValue::String("failed")),
        ("sNotCurrentBecause", LiteralValue::String("outputs-changed")),
    ]))?;
    let resultActual = fsResolveCategoryAxisFromState(&jsonDictState);
    let sActual = resultActual.map_err(|_| "L04-live-failure-keeps-live-word: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "failed"), "L04-live-failure-keeps-live-word: exact status differs");
    Ok(())
}

#[test]
fn fnCheckL05MarkerProvenanceNotAnInputPass() -> Result<(), String> {
    let jsonDictState = fjsonBuildInput(&LiteralValue::Object(vec![
        ("sState", LiteralValue::String("passed-from-marker")),
    ]))?;
    let resultActual = fsResolveCategoryAxisFromState(&jsonDictState);
    let sActual = resultActual.map_err(|_| "L05-marker-provenance-not-an-input-pass: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "untested"), "L05-marker-provenance-not-an-input-pass: exact status differs");
    Ok(())
}

#[test]
fn fnCheckL06UnknownIsUntested() -> Result<(), String> {
    let jsonDictState = fjsonBuildInput(&LiteralValue::Object(vec![
        ("sState", LiteralValue::String("unknown")),
    ]))?;
    let resultActual = fsResolveCategoryAxisFromState(&jsonDictState);
    let sActual = resultActual.map_err(|_| "L06-unknown-is-untested: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "untested"), "L06-unknown-is-untested: exact status differs");
    Ok(())
}

#[test]
fn fnCheckL07StaleIsUntested() -> Result<(), String> {
    let jsonDictState = fjsonBuildInput(&LiteralValue::Object(vec![
        ("sState", LiteralValue::String("stale")),
    ]))?;
    let resultActual = fsResolveCategoryAxisFromState(&jsonDictState);
    let sActual = resultActual.map_err(|_| "L07-stale-is-untested: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "untested"), "L07-stale-is-untested: exact status differs");
    Ok(())
}

#[test]
fn fnCheckL08ReasonWithoutStateIsUntested() -> Result<(), String> {
    let jsonDictState = fjsonBuildInput(&LiteralValue::Object(vec![
        ("sState", LiteralValue::Null),
        ("sNotCurrentBecause", LiteralValue::String("outputs-missing")),
        ("bHasMarkerInfo", LiteralValue::Boolean(true)),
    ]))?;
    let resultActual = fsResolveCategoryAxisFromState(&jsonDictState);
    let sActual = resultActual.map_err(|_| "L08-reason-without-state-is-untested: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "untested"), "L08-reason-without-state-is-untested: exact status differs");
    Ok(())
}

#[test]
fn fnCheckE01Zero() -> Result<(), String> {
    let jsonIExitCode = fjsonBuildInput(&LiteralValue::Integer("0"))?;
    let resultActual = fsResolveUnitTestFromExitCode(&jsonIExitCode);
    let sActual = resultActual.map_err(|_| "E01-zero: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "passed"), "E01-zero: exact status differs");
    Ok(())
}

#[test]
fn fnCheckE02NegativeSignalStyleCode() -> Result<(), String> {
    let jsonIExitCode = fjsonBuildInput(&LiteralValue::Integer("-9"))?;
    let resultActual = fsResolveUnitTestFromExitCode(&jsonIExitCode);
    let sActual = resultActual.map_err(|_| "E02-negative-signal-style-code: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "failed"), "E02-negative-signal-style-code: exact status differs");
    Ok(())
}

#[test]
fn fnCheckE03NullDefaultsClean() -> Result<(), String> {
    let jsonIExitCode = fjsonBuildInput(&LiteralValue::Null)?;
    let resultActual = fsResolveUnitTestFromExitCode(&jsonIExitCode);
    let sActual = resultActual.map_err(|_| "E03-null-defaults-clean: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "passed"), "E03-null-defaults-clean: exact status differs");
    Ok(())
}

#[test]
fn fnCheckE04FalseDefaultsClean() -> Result<(), String> {
    let jsonIExitCode = fjsonBuildInput(&LiteralValue::Boolean(false))?;
    let resultActual = fsResolveUnitTestFromExitCode(&jsonIExitCode);
    let sActual = resultActual.map_err(|_| "E04-false-defaults-clean: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "passed"), "E04-false-defaults-clean: exact status differs");
    Ok(())
}

#[test]
fn fnCheckE05TrueConvertsOne() -> Result<(), String> {
    let jsonIExitCode = fjsonBuildInput(&LiteralValue::Boolean(true))?;
    let resultActual = fsResolveUnitTestFromExitCode(&jsonIExitCode);
    let sActual = resultActual.map_err(|_| "E05-true-converts-one: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "failed"), "E05-true-converts-one: exact status differs");
    Ok(())
}

#[test]
fn fnCheckE06ZeroString() -> Result<(), String> {
    let jsonIExitCode = fjsonBuildInput(&LiteralValue::String("0"))?;
    let resultActual = fsResolveUnitTestFromExitCode(&jsonIExitCode);
    let sActual = resultActual.map_err(|_| "E06-zero-string: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "passed"), "E06-zero-string: exact status differs");
    Ok(())
}

#[test]
fn fnCheckE07SignedWhitespaceZeroString() -> Result<(), String> {
    let jsonIExitCode = fjsonBuildInput(&LiteralValue::String(" -0 "))?;
    let resultActual = fsResolveUnitTestFromExitCode(&jsonIExitCode);
    let sActual = resultActual.map_err(|_| "E07-signed-whitespace-zero-string: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "passed"), "E07-signed-whitespace-zero-string: exact status differs");
    Ok(())
}

#[test]
fn fnCheckE08NonzeroString() -> Result<(), String> {
    let jsonIExitCode = fjsonBuildInput(&LiteralValue::String("137"))?;
    let resultActual = fsResolveUnitTestFromExitCode(&jsonIExitCode);
    let sActual = resultActual.map_err(|_| "E08-nonzero-string: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "failed"), "E08-nonzero-string: exact status differs");
    Ok(())
}

#[test]
fn fnCheckE09PositiveFractionTruncatesToZero() -> Result<(), String> {
    let jsonIExitCode = fjsonBuildInput(&LiteralValue::Float(0.75))?;
    let resultActual = fsResolveUnitTestFromExitCode(&jsonIExitCode);
    let sActual = resultActual.map_err(|_| "E09-positive-fraction-truncates-to-zero: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "passed"), "E09-positive-fraction-truncates-to-zero: exact status differs");
    Ok(())
}

#[test]
fn fnCheckE10NegativeFractionTruncatesToZero() -> Result<(), String> {
    let jsonIExitCode = fjsonBuildInput(&LiteralValue::Float(-0.75))?;
    let resultActual = fsResolveUnitTestFromExitCode(&jsonIExitCode);
    let sActual = resultActual.map_err(|_| "E10-negative-fraction-truncates-to-zero: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "passed"), "E10-negative-fraction-truncates-to-zero: exact status differs");
    Ok(())
}

#[test]
fn fnCheckE11IntegerAboveU64() -> Result<(), String> {
    let jsonIExitCode = fjsonBuildInput(&LiteralValue::Integer("18446744073709551616"))?;
    let resultActual = fsResolveUnitTestFromExitCode(&jsonIExitCode);
    let sActual = resultActual.map_err(|_| "E11-integer-above-u64: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "failed"), "E11-integer-above-u64: exact status differs");
    Ok(())
}

#[test]
fn fnCheckE12EmptyStringFalsy() -> Result<(), String> {
    let jsonIExitCode = fjsonBuildInput(&LiteralValue::String(""))?;
    let resultActual = fsResolveUnitTestFromExitCode(&jsonIExitCode);
    let sActual = resultActual.map_err(|_| "E12-empty-string-falsy: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "passed"), "E12-empty-string-falsy: exact status differs");
    Ok(())
}

#[test]
fn fnCheckE13InvalidStringError() -> Result<(), String> {
    let jsonIExitCode = fjsonBuildInput(&LiteralValue::String("not-a-number"))?;
    let resultActual = fsResolveUnitTestFromExitCode(&jsonIExitCode);
    assert!(matches!(resultActual, Err(TruthDerivationError::ValueError)), "E13-invalid-string-error: expected exact ValueError category");
    Ok(())
}

#[test]
fn fnCheckE14EmptyListFalsy() -> Result<(), String> {
    let jsonIExitCode = fjsonBuildInput(&LiteralValue::List(vec![]))?;
    let resultActual = fsResolveUnitTestFromExitCode(&jsonIExitCode);
    let sActual = resultActual.map_err(|_| "E14-empty-list-falsy: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "passed"), "E14-empty-list-falsy: exact status differs");
    Ok(())
}

#[test]
fn fnCheckE15NonemptyListError() -> Result<(), String> {
    let jsonIExitCode = fjsonBuildInput(&LiteralValue::List(vec![
        LiteralValue::Integer("0"),
    ]))?;
    let resultActual = fsResolveUnitTestFromExitCode(&jsonIExitCode);
    assert!(matches!(resultActual, Err(TruthDerivationError::TypeError)), "E15-nonempty-list-error: expected exact TypeError category");
    Ok(())
}

#[test]
fn fnCheckFrozenCanonicalCategoryAxisConstant() {
    assert_eq!(T_TEST_CATEGORY_AXIS_KEYS, [
        ("integrity", "sIntegrity"),
        ("qualitative", "sQualitative"),
        ("quantitative", "sQuantitative"),
    ]);
}

#[test]
fn fnCheckA25UnicodeFifteenOneCollisionPreservesFailure() -> Result<(), String> {
    let jsonDictLatestRun = fjsonBuildInput(&LiteralValue::Object(vec![
        ("dictOutputHashes", LiteralValue::Object(vec![])),
    ]))?;
    let jsonDictOnDiskHashes = fjsonBuildInput(&LiteralValue::Object(vec![]))?;
    let jsonListAvailableCategories = fjsonBuildInput(&LiteralValue::List(vec![]))?;
    let jsonDictCategoryStates = fjsonBuildInput(&LiteralValue::Object(vec![
        ("\u{10d70}", LiteralValue::Object(vec![
            ("bHasMarkerInfo", LiteralValue::Boolean(true)),
            ("sState", LiteralValue::String("failed")),
        ])),
        ("\u{10d50}", LiteralValue::Object(vec![
            ("bHasMarkerInfo", LiteralValue::Boolean(true)),
            ("sState", LiteralValue::String("passed")),
        ])),
    ]))?;
    let resultActual = fdictComputeTestAxes(
        &jsonDictLatestRun, &jsonDictOnDiskHashes,
        &jsonListAvailableCategories, &jsonDictCategoryStates,
    );
    let recordActual = resultActual.map_err(|_| "A25: unexpected error category".to_string())?;
    let literalExpected = LiteralValue::Object(vec![
        ("sUser", LiteralValue::String("")),
        ("sLastTestRun", LiteralValue::String("")),
        ("listModifiedFiles", LiteralValue::List(vec![])),
        ("s\u{10d70}", LiteralValue::String("failed")),
        ("s\u{10d50}", LiteralValue::String("passed-from-marker")),
        ("sUnitTest", LiteralValue::String("failed")),
    ]);
    fnAssertAxes(&recordActual, &literalExpected, "A25-unicode-fifteen-one-collision-preserves-failure");
    Ok(())
}

#[test]
fn fnCheckE16Default4300ZeroesAccepted() -> Result<(), String> {
    let sInput = "0".repeat(4300);
    let sDecodedInput = TruthString::fsCreateFromUnicode(&sInput);
    assert_eq!(sDecodedInput.flistBorrowCodepoints().len(), 4300);
    assert!(fbMatchesString(&sDecodedInput, &sInput), "E16: fixture codepoints differ");
    let jsonIExitCode = TruthValue::String(sDecodedInput);
    let resultActual = fsResolveUnitTestFromExitCode(&jsonIExitCode);
    let sActual = resultActual.map_err(|_| "E16: unexpected error category".to_string())?;
    assert!(fbMatchesString(&sActual, "passed"), "E16:4300 zero digits must pass");
    Ok(())
}

#[test]
fn fnCheckE17Default4301ZeroesRefused() -> Result<(), String> {
    let sInput = "0".repeat(4301);
    let sDecodedInput = TruthString::fsCreateFromUnicode(&sInput);
    assert_eq!(sDecodedInput.flistBorrowCodepoints().len(), 4301);
    assert!(fbMatchesString(&sDecodedInput, &sInput), "E17: fixture codepoints differ");
    let jsonIExitCode = TruthValue::String(sDecodedInput);
    let resultActual = fsResolveUnitTestFromExitCode(&jsonIExitCode);
    assert!(matches!(resultActual, Err(TruthDerivationError::ValueError)),
        "E17:4301 zero digits must raise ValueError before normalization");
    Ok(())
}

#[test]
fn fnCheckE18Default4300DigitsUnderscoresAccepted() -> Result<(), String> {
    let mut sInput = "0_".repeat(4299);
    sInput.push('0');
    let sDecodedInput = TruthString::fsCreateFromUnicode(&sInput);
    assert_eq!(sDecodedInput.flistBorrowCodepoints().len(), 8599);
    assert!(fbMatchesString(&sDecodedInput, &sInput), "E18: fixture codepoints differ");
    let jsonIExitCode = TruthValue::String(sDecodedInput);
    let resultActual = fsResolveUnitTestFromExitCode(&jsonIExitCode);
    let sActual = resultActual.map_err(|_| "E18: valid underscores counted as digits".to_string())?;
    assert!(fbMatchesString(&sActual, "passed"), "E18:4300 digits with valid underscores must pass");
    Ok(())
}
