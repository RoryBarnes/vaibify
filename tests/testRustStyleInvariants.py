"""Independent house-style definitions and adversarial Rust source examples.

The expected concrete families below are authored from the approved Rust
supplement and actual named domain types, never generated from the checker.
Lexical checking does not claim to infer arbitrary Rust expression types;
the ordinary pinned compiler still owns validity and inferred typing.
"""

import importlib.util
import pathlib

import pytest

PATH_TOOL = pathlib.Path(__file__).resolve().parent.parent / "tools" / "checkRustStyle.py"
DICT_EXPECTED_TYPE_FAMILIES = {
    "b": {"bool"},
    "i": {"i8", "i16", "i32", "i64", "i128", "isize", "u8", "u16", "u32", "u64", "u128", "usize", "JournalInteger", "LeaseGeneration", "TruthInteger"},
    "f": {"f32"}, "d": {"f64"},
    "s": {"str", "String", "PythonString", "OsStr", "OsString", "ResourceName", "TruthString"},
    "json": {"DecodedJournalValue", "Value", "TruthValue"},
    "dict": {"DecodedJournalObject", "HashMap", "BTreeMap", "Map", "TruthObject"},
    "list": {"Vec", "VecDeque"}, "set": {"HashSet", "BTreeSet"},
    "record": {"RecordState", "JournalCommitIntent", "HolderUpdate", "HolderField", "JournalRecord", "JournalRecordField", "JournalDecision", "DecodedCloneFrame", "WireBudget", "PendingValue", "PureJournalTransition", "PureJournalTransitionResult", "CanonicalFrame", "KnownOperationKind", "LiteralValue", "TestAxes"},
    "identity": {"OperationIdentity", "JournalHolderIdentity", "BrowserSessionIdentity", "LeaseIdentity", "ResourceId"},
    "journal": {"JournalV1"},
    "error": {"JournalReadError", "JournalReadRefusal", "JournalDecisionRefusal", "JournalMutationRefusal", "JournalBridgeError", "Error"},
    "formatter": {"Formatter"}, "serializer": {"Serializer"},
    "deserializer": {"Deserializer"}, "access": {"SeqAccess", "MapAccess"},
    "path": {"Path", "PathBuf"}, "file": {"File", "Stdin", "Stdout", "Stderr"},
    "iter": {"Iterator", "IntoIter", "Iter", "IterMut"},
    "process": {"Child", "Command", "ExitStatus"},
    "task": {"JoinHandle"}, "lock": {"Mutex", "MutexGuard", "RwLock"},
}


def _fmoduleLoadChecker():
    moduleChecker = importlib.util.module_from_spec(
        importlib.util.spec_from_file_location("checkRustStyle", PATH_TOOL))
    moduleChecker.__spec__.loader.exec_module(moduleChecker)
    return moduleChecker


@pytest.fixture
def moduleChecker():
    return _fmoduleLoadChecker()


def testRustTypeDefinitionsHaveIndependentExactAgreement(moduleChecker):
    assert moduleChecker.DICT_RUST_TYPE_FAMILIES == DICT_EXPECTED_TYPE_FAMILIES
    assert "value" not in moduleChecker.SET_RUST_VARIABLE_PREFIXES
    assert "object" not in moduleChecker.SET_RUST_VARIABLE_PREFIXES


@pytest.mark.parametrize("sSource", [
    "fn fiRead(iCount: usize) -> usize { iCount }",
    "fn fnRun() -> Result<(), JournalBridgeError> { Ok(()) }",
    "fn foptionalbRead() -> Option<bool> { None }",
    "fn fnUse(optionalbReady: Option<bool>) {}",
    "fn fnUse(resultReady: Result<bool, JournalBridgeError>) {}",
    "fn fnUse(listValues: Vec<u32>, iaValues: Vec<u32>) {}",
    "fn fnUse(baBytes: Vec<u8>) {}",
    "fn fnUse((iLeft, sRight): (usize, String)) {}",
    "fn fnUse() { let (iCount, sName) = (1, String::new()); }",
    "fn fnUse() { for (iIndex, jsonValue) in listValues {} }",
    "fn fnUse() { listValues.map(|(sKey, jsonValue)| jsonValue); }",
    "fn fnUse() { match jsonValue { Some(jsonChild) => {}, None => {} } }",
    "fn fnUse() { let bMatch = matches!(jsonValue, Some(jsonChild) if jsonChild); }",
    "struct Holder { pub iCount: usize, #[serde(rename=\"field\")] sName: String }",
    "enum Data { Value { iCount: usize }, Empty }",
    "impl Clone for DecodedJournalValue { fn clone(&self) -> Self { todo!() } }",
    "impl std::io::Write for CanonicalFrame { fn write(&mut self, baBytes: &[u8]) -> std::io::Result<usize> { todo!() } fn flush(&mut self) -> std::io::Result<()> { todo!() } }",
    "fn fnUse() { match errorRefusal { OperationMissing { sOperationId: sIdentity } => {}, _ => {} } }",
    "impl fmt::Debug for DecodedJournalValue { fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result { todo!() } }",
    "fn fnUse() { let sText = r###\"fn wrong(flag: bool) {}\"###; }",
    "/* outer /* fn wrong(flag:bool) {} */ end */ fn fnUse() {}",
    "fn fnUse() { let sCharacter = '\\''; let iCount = 1; }",
    "fn fnUse(fnCallback: fn()) {}",
    "fn fnUse() { match jsonValue { Some(jsonChild) => { listValues.push(jsonChild); for iIndex in 0..1 { listOther.push(iIndex); } } None => { let iCount = 0; } } }",
    "fn fnUse() { match jsonValue { Some(jsonChild) => match jsonChild { None => {} Some(jsonValue) => { listValues.push(jsonValue); } } None => {} } }",
    "fn fnUse() { match jsonValue { First { sName: sLeft } | Second { sName: sRight } => {} _ => {} } }",
])
def testRustScannerAcceptsIndependentConformingExamples(sSource, moduleChecker):
    assert moduleChecker.flistCheckRustSource(sSource) == []


@pytest.mark.parametrize("sSource,sExpectedName", [
    ("fn read(bReady: bool) -> bool { bReady }", "read"),
    ("fn fiRead() -> bool { true }", "fiRead"),
    ("fn fnRead() -> bool { true }", "fnRead"),
    ("fn fnUse(ready: bool) {}", "ready"),
    ("fn fnUse(iReady: bool) {}", "iReady"),
    ("fn fnUse(iReady: UnknownHeap) {}", "iReady"),
    ("fn fnUse() { let ready = true; }", "ready"),
    ("fn fnUse() { match jsonValue { None => { listValues.push(jsonValue); } Some(value) => {} } }", "value"),
    ("fn fnUse() { match jsonValue { None => { listValues.push(jsonValue); } Other { sName: value } => {} } }", "value"),
    ("fn fnUse() { match jsonValue { First { sName: value } | Second { sName: sRight } => {} } }", "value"),
    ("fn fnUse() { match jsonValue { Other { sName: value } if bReady => {} } }", "value"),
    ("fn fnUse() { match jsonValue { None => { let value = 0; } Some(jsonChild) => {} } }", "value"),
    ("fn fnUse() { if let Some(value) = optionalValue {} }", "value"),
    ("fn fnUse() { for (iIndex, value) in listValues {} }", "value"),
    ("fn fnUse() { listValues.map(|value| value); }", "value"),
    ("fn fnUse() { match jsonValue { Some(value) => {}, None => {} } }", "value"),
    ("fn fnUse() { match errorRefusal { OperationMissing { sOperationId: value } => {}, _ => {} } }", "value"),
    ("impl CanonicalFrame { fn write(&mut self, baBytes: &[u8]) -> usize { 0 } }", "write"),
    ("trait Write {} impl Write for CanonicalFrame { fn flush(&mut self) {} }", "flush"),
    ("fn fnUse() { let bMatch = matches!(jsonValue, Some(value) if value); }", "value"),
    ("fn fnUse(bReady: Result<bool, JournalBridgeError>) {}", "bReady"),
    ("fn fnUse(bReady: Option<bool>) {}", "bReady"),
    ("fn fnUse(saValues: Vec<u32>) {}", "saValues"),
    ("fn fnUse(baValues: Vec<bool>) {}", "baValues"),
    ("struct Data { ready: bool }", "ready"),
    ("enum Data { Value { iReady: bool } }", "iReady"),
    ("impl DecodedJournalValue { fn clone(&self) -> Self { todo!() } }", "clone"),
    ("trait Clone {} impl Clone for DecodedJournalValue { fn clone(&self) -> Self { todo!() } }", "clone"),
    ("fn fnUse((bLeft, sRight): (usize, String)) {}", "bLeft"),
])
def testRustScannerRefusesIndependentPrefixAndTypeCounterexamples(
    sSource, sExpectedName, moduleChecker,
):
    assert any(dictProblem["sName"] == sExpectedName
               for dictProblem in moduleChecker.flistCheckRustSource(sSource))


@pytest.mark.parametrize("sSource", [
    'fn fnUse() { let sValue = "unterminated; }',
    'fn fnUse() { let sValue = r##"unterminated"#; }',
    "/* unterminated /* nested */",
    "fn fnUse() { let iCount = 1;",
    "fn fnUse() ]",
    "macro_rules! define { () => { fn wrong() {} } }",
])
def testRustScannerDoesNotSilentlyPassUninspectedLexicalForms(sSource, moduleChecker):
    assert moduleChecker.flistCheckRustSource(sSource)


def testRustStyleCheckHasActualOwnedSourcesAfterAssembly(moduleChecker):
    pathRust = PATH_TOOL.parent.parent / "rust"
    listSources = sorted(pathSource for pathSource in pathRust.rglob("*.rs")
                         if not {"target", "vendor"}.intersection(pathSource.parts))
    assert listSources, "the Rust check cannot pass an empty tree"
    listProblems = []
    for pathSource in listSources:
        for dictProblem in moduleChecker.flistCheckRustSource(pathSource.read_text()):
            listProblems.append({"sPath": str(pathSource.relative_to(pathRust)), **dictProblem})
    assert listProblems == []



@pytest.mark.falsification
def testRustHouseStyleDoesNotIgnoreRenamedStructArmBinding(moduleChecker):
    """Kills: ignoring Rust pattern bindings during house-style checking.

    The literal forbidden binding has no registered cast prefix.
    """
    sSource = "fn fnUse() { match errorRefusal { OperationMissing { sOperationId: value } => {}, _ => {} } }"
    assert any(dictProblem["sName"] == "value"
        for dictProblem in moduleChecker.flistCheckRustSource(sSource))


@pytest.mark.parametrize("sSource,bAccepted", [
    ("fn fnUse(iValue: TruthInteger, sValue: TruthString, jsonValue: TruthValue, dictValue: TruthObject) {}", True),
    ("fn fnUse(recordKind: KnownOperationKind, recordAxes: TestAxes, recordExpected: LiteralValue) {}", True),
    ("fn fnUse(recordField: JournalRecordField) {}", True),
    ("fn frecordReadField() -> JournalRecordField { todo!() }", True),
    ("impl JournalRecordField { fn foptionalrecordRecognize() -> Option<Self> { None } }", True),
    ("fn fnUse(identityResource: ResourceId, identityLease: LeaseIdentity, identitySession: BrowserSessionIdentity, iGeneration: LeaseGeneration) {}", True),
    ("impl ResourceName { fn fsCreate(sName: String) -> Self { Self(sName) } }", True),
    ("impl ResourceId { fn fidentityCreate(sId: String) -> Self { Self(sId) } }", True),
    ("fn fjsonEncode() -> Result<Value, JournalBridgeError> { todo!() }", True),
    ("fn fnUse(iValue: TruthString) {}", False),
    ("fn fnUse(jsonValue: TruthObject) {}", False),
    ("fn fnUse(recordLease: LeaseIdentity) {}", False),
    ("fn fnUse(recordUnknown: UnregisteredConcreteType) {}", False),
    ("fn fnUse(sField: JournalRecordField) {}", False),
    ("fn fsReadField() -> JournalRecordField { todo!() }", False),
    ("impl JournalRecordField { fn foptionalsRecognize() -> Option<Self> { None } }", False),
    ("impl ResourceId { fn fsCreate(sId: String) -> Self { Self(sId) } }", False),
    ("fn flistEncode() -> Result<Value, JournalBridgeError> { todo!() }", False),
])
def testConcreteDomainRegistrationsPreserveSpecificTypeAgreement(sSource, bAccepted, moduleChecker):
    assert (moduleChecker.flistCheckRustSource(sSource) == []) is bAccepted
