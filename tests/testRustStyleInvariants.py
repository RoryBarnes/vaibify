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
    "s": {"str", "String", "PythonString", "OsStr", "OsString", "CString", "ResourceName", "TruthString",
        "BootstrapLaunchCapability"},
    "json": {"DecodedJournalValue", "Value", "TruthValue"},
    "dict": {"DecodedJournalObject", "HashMap", "BTreeMap", "Map", "TruthObject", "RuntimeOwnershipRegistry",
        "BrowserBootstrapStore"},
    "list": {"Vec", "VecDeque"}, "set": {"HashSet", "BTreeSet"},
    "record": {"RecordState", "JournalCommitIntent", "HolderUpdate", "HolderField", "JournalRecord", "JournalRecordField", "JournalDecision", "DecodedCloneFrame", "WireBudget", "PendingValue", "PureJournalTransition", "PureJournalTransitionResult", "CanonicalFrame", "KnownOperationKind", "LiteralValue", "TestAxes", "QuietViewRequest", "QuietViewReply",
        "CapturedJournalBytes", "JournalReadPhase", "JournalReadObservation",
        "JournalStringProblem", "JournalStringToken", "JournalIntegerDigitPolicy",
        "JournalNumberProblem", "JournalNumberToken", "JournalJsonProblem",
        "JournalJsonFrame", "JournalJsonEncodeFrame",
        "JournalJsonDiagnosticProfile", "JournalCaptureOutcome", "ClassifiedJournalCapture", "Request",
        "ConfiguredJournalRoot", "JournalDiskLeaf", "JournalDiskSourceIdentity",
        "JournalDiskReadStage", "JournalDiskCapture", "JournalDiskSnapshot", "JournalDiskFixture",
        "JournalResourceStage", "JournalFixtureState", "JournalResourceBinding",
        "ParentJournalAdmission", "JournalResourceLease", "JournalPythonControl",
        "JournalMutationFixture", "JournalStoreStage", "JournalStoreReceipt",
        "DurableTaskMember", "DurableTaskGroup", "DurableMemberIdentity", "MutationSupervisor", "AutomaticRead",
        "DurableMemberLaunch", "DurableMemberCompletion", "DurableMemberExecution",
        "PreparedJournalSnapshot", "OwnershipRegistryRecord", "OwnershipSnapshot", "JournalSessionVersion", "LoadedSessionJournal", "JournalSession",
        "ReservationDaemonObservation", "FailedStartPhysicalSettlement", "CanonicalFailedStartSettlement",
        "StartedContainerEvidence", "StartedContainerCommit", "StartPollObservation",
        "BrowserLane", "BrowserActivity", "BrowserConnection", "BrowserSocketTask", "StartReservation", "LiveStartReservation",
        "AgentActivity", "AdmittedAgentRequest",
        "BrowserReleaseObservation", "ReleaseActivity",
        "ConfinedReadStage", "ConfinedReadCompletion", "ConfinedReadSource", "IntendedReadRoot", "ConfinedReadStream", "ConfinedLeafRead", "IntendedReadFixture",
        "BootstrapCapabilityState", "BootstrapIssuedSession", "BrowserBootstrapCapability", "BrowserBootstrapEngine",
        "Instant", "NativeBrowserSession", "BrowserSessionExpiry", "QuitAdmissionGate", "Receiver", "Response",
        "Router", "Sender", "TcpListener", "TcpStream",
        "NativeBootstrapApplication", "Runtime", "Signal", "SocketAddr",
        "JournalJsonText", "RequestJsonEncoding", "Metadata", "ResourceAcquisitionStage",
        "AcquisitionRootIdentity", "ClaimLifecycleRoot", "AcquiredResourceSnapshot", "OwnedChildIdentityState", "OwnedChildCaptureLimits",
        "OwnedChildTiming", "OwnedChildRequest", "OwnedChildCancellation", "OwnedChildCloseState",
        "OwnedChildStopReason", "OwnedChildIoStage", "OwnedChildCapture", "OwnedChildReceipt",
        "OwnedChildLaunch", "OwnedChild", "ReservedStartTask", "OwnedChildPipe", "OwnedChildObservation",
        "OwnedChildPoll", "OwnedChildSignal", "OwnedChildTestGuard", "Duration", "SystemTime",
        "Notify", "AtomicBool", "Docker", "DockerDaemonStatus",
        "ContainerInspectResponse", "ContainerState", "DockerContainerSnapshot", "DockerContainerObservation",
        "ClaimProjectMode", "ClaimContainerResolution", "ClaimTargetObservation",
        "ExecInspectResponse", "DockerExecSnapshot", "DockerExecObservation",
        "CanonicalJournalOwner", "FreshStartupRootCustody", "NativeFreshStartupApplication",
        "NativeFreshHandoff", "JournalResourceExclusion",
        "FreshHostRootSelection", "NativeCandidateService"},
    "identity": {"OperationIdentity", "JournalHolderIdentity", "BrowserSessionIdentity", "LeaseIdentity", "ResourceId", "OwnershipIdentity",
        "OwnedChildIdentity"},
    "journal": {"JournalV1"},
    "error": {"JournalReadError", "JournalReadRefusal", "JournalDecisionRefusal", "JournalMutationRefusal", "JournalBridgeError", "Error",
        "JournalReadLimitError", "JournalReadFailure", "JournalStringDecodeError",
        "JournalIntegerDigitPolicyError", "JournalNumberDecodeError", "JournalJsonDecodeError",
        "JournalJsonEncodeError",
        "JournalSnapshotRuntimeFailure", "Utf8Error",
        "JournalDiskPathInputError", "JournalDiskIoIssue", "JournalDiskReadFailure",
        "JournalResourceRefusal", "JournalResourceIoIssue", "JournalResourceError",
        "JournalStoreIoIssue", "JournalStoreFailure", "JournalStoreError", "OwnershipRegistryError", "OwnershipMaintenanceFailure", "JournalSessionError",
        "IntendedPathRefusal", "ConfinedReadRefusal", "ConfinedReadIssue", "ConfinedReadFailure",
        "BrowserBootstrapError", "BrowserConnectionError", "QuitAdmissionGateError", "NativeBootstrapHttpError", "NativeApplicationError", "RequestJsonDecodeError",
        "ResourceAcquisitionRefusal", "ResourceAcquisitionIssue", "ResourceAcquisitionError", "OwnedChildRefusal",
        "ClaimCoordinatorRetryError", "ClaimLifecycleLockError",
        "OwnedChildSpawnFailure", "OwnedChildIoIssue", "DockerDaemonError", "DockerContainerReadError", "DockerExecReadError",
        "ClaimTargetChange",
        "JournalOwnerError", "JournalOwnerFailure", "NativeFreshStartupFailure"},
    "formatter": {"Formatter"}, "serializer": {"Serializer"},
    "deserializer": {"Deserializer"}, "access": {"SeqAccess", "MapAccess"},
    "path": {"Path", "PathBuf"}, "file": {"File", "Stdin", "Stdout", "Stderr",
        "ChildStdout", "ChildStdin", "ChildStderr", "OwnedFd"},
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
    "fn fnUse() { let iaCodes: [u32; 2] = [9, 10]; }",
    "fn fnUse() { let iaCodes: [u32; 2]; }",
    "fn fnUse() { let listRows: [[u32; 2]; 1] = [[9, 10]]; }",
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
    ("fn fnUse() { let sCodes: [u32; 2] = [9, 10]; }", "sCodes"),
    ("fn fnUse() { let iaCodes: [String; 2] = [String::new(), String::new()]; }", "iaCodes"),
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
    ("fn fjsonReadCanonicalFrame() -> Result<Value, JournalBridgeError> { todo!() }", True),
    ("fn fresultReadCanonicalFrame() -> Result<Value, JournalBridgeError> { todo!() }", False),
    ("fn frecordDecodeQuietViewRequest() -> Result<QuietViewRequest, JournalBridgeError> { todo!() }", True),
    ("fn frecordDecodeQuietViewReply() -> Result<QuietViewReply, JournalBridgeError> { todo!() }", True),
    ("fn fnUse(recordRequest: QuietViewRequest, recordReply: QuietViewReply) {}", True),
    ("fn fresultDecodeQuietViewRequest() -> Result<QuietViewRequest, JournalBridgeError> { todo!() }", False),
    ("fn fresultDecodeQuietViewReply() -> Result<QuietViewReply, JournalBridgeError> { todo!() }", False),
    ("fn fnUse(jsonRequest: QuietViewRequest, jsonReply: QuietViewReply) {}", False),
])
def testConcreteDomainRegistrationsPreserveSpecificTypeAgreement(sSource, bAccepted, moduleChecker):
    assert (moduleChecker.flistCheckRustSource(sSource) == []) is bAccepted


@pytest.mark.parametrize("sSource,bAccepted", [
    ('fn fnUse(fnCallback: impl Fn(&JournalV1, usize, usize)) {}', True),
    ('fn fnUse(fnCallback: impl Fn()) {}', True),
    ('fn fnUse(fnCallback: impl Fn() -> ()) {}', True),
    ('fn fnUse(fbCallback: impl Fn(usize) -> bool) {}', True),
    ('fn fnUse(fiCallback: impl Fn(&str) -> usize) {}', True),
    ('fn fnUse(fsCallback: impl Fn() -> String) {}', True),
    ('fn fnUse(foptionaliCallback: impl Fn() -> Option<usize>) {}', True),
    ('fn fnUse(fiCallback: impl Fn() -> Result<usize, JournalBridgeError>) {}', True),
    ('fn fnUse(foptionalbCallback: impl Fn() -> Option<Result<bool, JournalBridgeError>>) {}', True),
    ('fn fnUse<T: TruthInteger>(fiCallback: impl Fn() -> T) {}', True),
    ('fn fnUse<T>(fgenericCallback: impl Fn() -> T) {}', True),
    ('fn fnUse<F, T>(genericRead: F) where F: FnOnce(Vec<ResourceName>) -> T {}', True),
    ('fn fnUse<F, T>(listRead: F) where F: FnOnce(Vec<ResourceName>) -> T {}', False),
    ('fn fnUse<G>(genericRead: G) where G: FnOnce() -> BTreeSet<ResourceName> {}', True),
    ('fn fnUse<G>(setRead: G) where G: FnOnce() -> BTreeSet<ResourceName> {}', False),
    ('fn fnUse<F: Fn(&str) -> bool>(genericCheck: F) {}', True),
    ('fn fnUse<F: Fn(&str) -> bool>(bCheck: F) {}', False),
    ('fn fnUse<T>(iValue: T) where T: crate::TruthInteger {}', True),
    ('fn fnUse<T>(genericValue: T) where T: crate::TruthInteger {}', False),
    ('fn fnUse(fnCallback: impl Fn(fn() -> bool)) {}', True),
    ('fn fnUse(fbCallback: impl Fn(fn() -> usize) -> bool) {}', True),
    ('fn fnUse(fnCallback: impl Fn(&[u8], (usize, bool), Option<String>)) {}', True),
    ('fn fnUse(fnCallback: impl Fn([u8; 32])) {}', True),
    ("fn fnUse(fnCallback: impl Fn(&'static JournalV1)) {}", True),
    ('fn fnUse(fnCallback: impl Fn(std::vec::Vec<u8>)) {}', True),
    ('fn fnUse(fnCallback: impl Fn(&JournalV1, usize, usize,)) {}', True),
    ('impl JournalV1 { fn fnUse(fjournalCallback: impl Fn() -> Self) {} }', True),
    ('fn fnUse(fnCallback: fn()) {}', True),
    ('fn fnUse(fbCallback: fn() -> bool) {}', True),
    ('fn fnUse(fiCallback: impl Fn(&JournalV1, usize, usize)) {}', False),
    ('fn fnUse(fnCallback: impl Fn() -> bool) {}', False),
    ('fn fnUse(fbCallback: impl Fn() -> usize) {}', False),
    ('fn fnUse(fnCallback: impl Fn(UnknownHeap)) {}', False),
    ('fn fnUse(fnCallback: impl Fn(Vec<UnknownHeap>)) {}', False),
    ('fn fnUse(fnCallback: impl Fn(Result<usize, UnknownHeap>)) {}', False),
    ('fn fnUse(fnCallback: impl Fn((usize, UnknownHeap))) {}', False),
    ('fn fnUse(fiCallback: impl Fn() -> UnknownHeap) {}', False),
    ('fn fnUse(fiCallback: impl Fn() -> Option<UnknownHeap>) {}', False),
    ('fn fnUse(fnCallback: impl FnMut()) {}', False),
    ('fn fnUse(fnCallback: impl FnOnce()) {}', False),
    ('fn fnUse(fnCallback: impl UnknownTrait()) {}', False),
    ('fn fnUse(iterCallback: impl Fn()) {}', False),
    ('fn fnUse(fnCallback: impl Fn) {}', False),
    ('fn fnUse(fnCallback: impl Fn(usize) ->) {}', False),
    ('fn fnUse(fnCallback: impl Fn(usize) extra) {}', False),
    ('fn fnUse(fiCallback: impl Fn(usize) -> bool usize) {}', False),
    ('fn fnUse(fiCallback: impl Fn(usize) -> bool -> usize) {}', False),
    ('fn fnUse(fnCallback: impl Fn(usize,,bool)) {}', False),
    ('fn fnUse(fnCallback: impl Fn(,usize)) {}', False),
    ('fn fnUse(fnCallback: impl Fn(usize, ,)) {}', False),
    ('fn fnUse(fnCallback: impl Fn(usize bool)) {}', False),
    ('fn fnUse(fnCallback: impl Fn(sValue: String)) {}', False),
    ('fn fnUse(fnCallback: impl Fn(usize) + Send) {}', False),
    ('fn fnUse(fnCallback: impl Fn() + UnknownTrait) {}', False),
    ('fn fnUse(fnCallback: impl Fn() -> usize + UnknownTrait) {}', False),
    ('fn fnUse(fnCallback: impl Fn(Vec<>)) {}', False),
    ('fn fnUse(fnCallback: impl Fn(Vec<usize,,bool>)) {}', False),
    ('fn fnUse(fnCallback: impl Fn(Option<bool, usize>)) {}', False),
    ('fn fnUse(fnCallback: impl Fn(UnknownHeap<usize>)) {}', False),
    ('fn fnUse(fnCallback: impl Fn(&)) {}', False),
    ("fn fnUse(fnCallback: impl Fn(&'a)) {}", False),
    ('fn fnUse(fnCallback: impl Fn([u8;])) {}', False),
    ('fn fnUse(fnCallback: impl Fn([u8; 2; 3])) {}', False),
    ('fn fnUse(fbCallback: impl Fn(fn() -> bool)) {}', False),
    ('fn fnUse(fiCallback: impl Fn(fn() -> usize) -> bool) {}', False),
    ('fn fnUse(fnCallback: impl Fn(fn(UnknownHeap))) {}', False),
    ('fn fnUse(fnCallback: impl Fn((])) {}', False),
    ('fn fnUse<T: TruthInteger>(fiCallback: impl Fn() -> Result<T, JournalBridgeError>) {}', True),
    ('fn fnUse<T: TruthInteger>(foptionaliCallback: impl Fn() -> Option<T>) {}', True),
    ('fn fnUse<T: TruthInteger>(fiaCallback: impl Fn() -> Vec<T>) {}', True),
    ('fn fnUse<T: TruthInteger>(fgenericCallback: impl Fn() -> Result<T, JournalBridgeError>) {}', False),
    ('fn fnUse<T: TruthInteger>(foptionalgenericCallback: impl Fn() -> Option<T>) {}', False),
    ('fn fnUse<T>(fiCallback: impl Fn() -> T) {}', False),
    ('fn ffnBuild() -> impl Fn() { todo!() }', True),
    ('fn ffnBuild() -> impl Fn() -> bool { todo!() }', True),
    ('fn fbBuild() -> impl Fn() -> bool { todo!() }', False),
    ('fn fnBuild() -> impl Fn() { todo!() }', False),
    ('fn ffnBuild() -> impl Fn(UnknownHeap) -> bool { todo!() }', False),
    ('fn fnUse(bCallback: impl FnMut() -> bool) {}', False),
    ('fn fnUse(bCallback: impl FnOnce() -> bool) {}', False),
    ('fn fnUse(bCallback: impl UnknownTrait() -> bool) {}', False),
    ('fn fnUse(bCallback: impl arbitrary::Callable() -> bool) {}', False),
    ('fn fnUse(bCallback: impl arbitrary::FnMut() -> bool) {}', False),
    ('fn fnUse(bCallback: impl UnknownTrait -> bool) {}', False),
    ('fn fnUse(bCallback: impl arbitrary::Callable -> bool) {}', False),
    ('fn fnUse(iterRead: impl Fn() + Iterator<Item=bool>) {}', False),
    ('fn fnUse(futureRead: impl Fn + Future<Output=bool>) {}', False),
    ('fn fnUse(fnBorrowed: &impl Fn()) {}', True),
    ('fn fnUse(fnBorrowed: &mut impl Fn()) {}', True),
    ("fn fnUse(fnBorrowed: &'static impl Fn()) {}", True),
    ('fn fnUse(fbBorrowed: &impl Fn() -> bool) {}', True),
    ("fn ffnBuild() -> &'static impl Fn() -> bool { todo!() }", True),
    ('fn fnUse(fnBorrowed: &impl Fn() -> bool) {}', False),
    ('fn fnUse(fbBorrowed: &impl Fn()) {}', False),
    ('fn fnUse(fnBorrowed: &impl Fn(UnknownHeap)) {}', False),
    ('fn fnUse(fnBorrowed: &impl Fn(&mut)) {}', False),
    ('fn fnUse(fnBorrowed: &impl Fn(usize) ->) {}', False),
    ('fn fnUse(bBorrowed: &impl UnknownTrait() -> bool) {}', False),
    ('fn fnUse(futureBorrowed: &mut impl Fn + Future<Output=bool>) {}', False),
])
def testCallableTraitPrefixesFollowExistingFunctionFamilies(sSource, bAccepted, moduleChecker):
    """Literal syntax/type expectations; no compiler or behavioral proof claim."""
    assert (moduleChecker.flistCheckRustSource(sSource) == []) is bAccepted


LIST_JOURNAL_NOMINAL_EXAMPLES = [
    ('fn frecordRead() -> CapturedJournalBytes { todo!() }', True),
    ('fn ferrorRead() -> CapturedJournalBytes { todo!() }', False),
    ('fn fnUse(recordValue: CapturedJournalBytes) {}', True),
    ('fn fnUse(errorValue: CapturedJournalBytes) {}', False),
    ('fn frecordRead() -> JournalReadPhase { todo!() }', True),
    ('fn ferrorRead() -> JournalReadPhase { todo!() }', False),
    ('fn fnUse(recordValue: JournalReadPhase) {}', True),
    ('fn fnUse(errorValue: JournalReadPhase) {}', False),
    ('fn frecordRead() -> JournalReadObservation { todo!() }', True),
    ('fn ferrorRead() -> JournalReadObservation { todo!() }', False),
    ('fn fnUse(recordValue: JournalReadObservation) {}', True),
    ('fn fnUse(errorValue: JournalReadObservation) {}', False),
    ('fn frecordRead() -> JournalStringProblem { todo!() }', True),
    ('fn ferrorRead() -> JournalStringProblem { todo!() }', False),
    ('fn fnUse(recordValue: JournalStringProblem) {}', True),
    ('fn fnUse(errorValue: JournalStringProblem) {}', False),
    ('fn frecordRead() -> JournalStringToken { todo!() }', True),
    ('fn ferrorRead() -> JournalStringToken { todo!() }', False),
    ('fn fnUse(recordValue: JournalStringToken) {}', True),
    ('fn fnUse(errorValue: JournalStringToken) {}', False),
    ('fn frecordRead() -> JournalIntegerDigitPolicy { todo!() }', True),
    ('fn ferrorRead() -> JournalIntegerDigitPolicy { todo!() }', False),
    ('fn fnUse(recordValue: JournalIntegerDigitPolicy) {}', True),
    ('fn fnUse(errorValue: JournalIntegerDigitPolicy) {}', False),
    ('fn frecordRead() -> JournalNumberProblem { todo!() }', True),
    ('fn ferrorRead() -> JournalNumberProblem { todo!() }', False),
    ('fn fnUse(recordValue: JournalNumberProblem) {}', True),
    ('fn fnUse(errorValue: JournalNumberProblem) {}', False),
    ('fn frecordRead() -> JournalNumberToken { todo!() }', True),
    ('fn ferrorRead() -> JournalNumberToken { todo!() }', False),
    ('fn fnUse(recordValue: JournalNumberToken) {}', True),
    ('fn fnUse(errorValue: JournalNumberToken) {}', False),
    ('fn frecordRead() -> JournalJsonProblem { todo!() }', True),
    ('fn ferrorRead() -> JournalJsonProblem { todo!() }', False),
    ('fn fnUse(recordValue: JournalJsonProblem) {}', True),
    ('fn fnUse(errorValue: JournalJsonProblem) {}', False),
    ('fn frecordRead() -> JournalJsonFrame { todo!() }', True),
    ('fn ferrorRead() -> JournalJsonFrame { todo!() }', False),
    ('fn fnUse(recordValue: JournalJsonFrame) {}', True),
    ('fn fnUse(errorValue: JournalJsonFrame) {}', False),
    ('fn ferrorRead() -> JournalReadLimitError { todo!() }', True),
    ('fn frecordRead() -> JournalReadLimitError { todo!() }', False),
    ('fn fnUse(errorValue: JournalReadLimitError) {}', True),
    ('fn fnUse(recordValue: JournalReadLimitError) {}', False),
    ('fn ferrorRead() -> JournalReadFailure { todo!() }', True),
    ('fn frecordRead() -> JournalReadFailure { todo!() }', False),
    ('fn fnUse(errorValue: JournalReadFailure) {}', True),
    ('fn fnUse(recordValue: JournalReadFailure) {}', False),
    ('fn ferrorRead() -> JournalStringDecodeError { todo!() }', True),
    ('fn frecordRead() -> JournalStringDecodeError { todo!() }', False),
    ('fn fnUse(errorValue: JournalStringDecodeError) {}', True),
    ('fn fnUse(recordValue: JournalStringDecodeError) {}', False),
    ('fn ferrorRead() -> JournalIntegerDigitPolicyError { todo!() }', True),
    ('fn frecordRead() -> JournalIntegerDigitPolicyError { todo!() }', False),
    ('fn fnUse(errorValue: JournalIntegerDigitPolicyError) {}', True),
    ('fn fnUse(recordValue: JournalIntegerDigitPolicyError) {}', False),
    ('fn ferrorRead() -> JournalNumberDecodeError { todo!() }', True),
    ('fn frecordRead() -> JournalNumberDecodeError { todo!() }', False),
    ('fn fnUse(errorValue: JournalNumberDecodeError) {}', True),
    ('fn fnUse(recordValue: JournalNumberDecodeError) {}', False),
    ('fn ferrorRead() -> JournalJsonDecodeError { todo!() }', True),
    ('fn frecordRead() -> JournalJsonDecodeError { todo!() }', False),
    ('fn fnUse(errorValue: JournalJsonDecodeError) {}', True),
    ('fn fnUse(recordValue: JournalJsonDecodeError) {}', False),
    ('fn frecordRead() -> JournalJsonEncodeFrame { todo!() }', True),
    ('fn ferrorRead() -> JournalJsonEncodeFrame { todo!() }', False),
    ('fn fnUse(recordValue: JournalJsonEncodeFrame) {}', True),
    ('fn fnUse(errorValue: JournalJsonEncodeFrame) {}', False),
    ('fn ferrorRead() -> JournalJsonEncodeError { todo!() }', True),
    ('fn frecordRead() -> JournalJsonEncodeError { todo!() }', False),
    ('fn fnUse(errorValue: JournalJsonEncodeError) {}', True),
    ('fn fnUse(recordValue: JournalJsonEncodeError) {}', False),
]
LIST_STANDARD_ERROR_SOURCE_EXAMPLES = [
    ("impl ::std::error::Error for JournalReadFailure { fn source(&self) -> Option<&(dyn ::std::error::Error + 'static)> { None } }", True),
    ("use std::error::Error; impl ::std::error::Error for JournalReadFailure { fn source(&self) -> Option<&(dyn Error + 'static)> { None } }", True),
    ("trait Error {} impl ::std::error::Error for JournalReadFailure { fn source(&self) -> Option<&(dyn ::std::error::Error + 'static)> { None } }", True),
    ("mod std { pub mod error { pub trait Error {} } } impl ::std::error::Error for JournalReadFailure { fn source(&self) -> Option<&(dyn ::std::error::Error + 'static)> { None } }", True),
    ('impl JournalReadFailure { fn source(&self) -> Option<&Error> { None } }', False),
    ('trait Error {} impl Error for JournalReadFailure { fn source(&self) -> Option<&Error> { None } }', False),
    ('use crate::owned::Error; impl Error for JournalReadFailure { fn source(&self) -> Option<&Error> { None } }', False),
    ('use std::error::Error; impl Error for JournalReadFailure { fn source(&self) -> Option<&Error> { None } }', False),
    ('mod std { pub mod error { pub trait Error {} } } impl std::error::Error for JournalReadFailure { fn source(&self) -> Option<&Error> { None } }', False),
    ('impl crate::owned::Error for JournalReadFailure { fn source(&self) -> Option<&Error> { None } }', False),
    ('extern crate owned as std; impl ::std::error::Error for JournalReadFailure { fn source(&self) -> Option<&Error> { None } }', False),
    ('impl ::std::error::Error for JournalReadFailure { fn source(&self, recordWrong: bool) -> Option<&Error> { None } }', False),
    ('impl ::std::error::Error for JournalReadFailure { fn other(&self) -> Option<&Error> { None } }', False),
    ('fn fnUse() { let sText = "impl ::std::error::Error { fn source() {} }"; } fn source() {}', False),
    ('extern crate owned as r#std; impl ::std::error::Error for JournalReadFailure { fn source(&self) -> Option<&Error> { None } }', False),
]
LIST_JOURNAL_STYLE_COUNTEREXAMPLES = [
    ("fn fnUse(formatter: &mut std::fmt::Formatter<'_>) {}", True),
    ("fn fnUse(recordFormatter: &mut std::fmt::Formatter<'_>) {}", False),
    ('fn fnUse(errorValue: UnknownJournalError) {}', False),
    ('fn fnUse(recordValue: UnknownJournalRecord) {}', False),
]


def testJournalNominalTypesUseTheExactExistingConcreteFamilies(moduleChecker):
    for sSource, bAccepted in LIST_JOURNAL_NOMINAL_EXAMPLES:
        assert (moduleChecker.flistCheckRustSource(sSource) == []) is bAccepted, sSource


def testOnlyAbsoluteStandardErrorSourceIsAnEstablishedForeignOverride(moduleChecker):
    for sSource, bAccepted in LIST_STANDARD_ERROR_SOURCE_EXAMPLES:
        assert (moduleChecker.flistCheckRustSource(sSource) == []) is bAccepted, sSource


def testFormatterAndUnknownNominalTypesKeepTheirExistingBoundaries(moduleChecker):
    for sSource, bAccepted in LIST_JOURNAL_STYLE_COUNTEREXAMPLES:
        assert (moduleChecker.flistCheckRustSource(sSource) == []) is bAccepted, sSource


def testJournalSnapshotNominalsUseOnlyTheExistingConcreteFamilies(moduleChecker):
    listExamples = [
        ('fn frecordRead() -> JournalJsonDiagnosticProfile { todo!() }', True),
        ('fn ferrorRead() -> JournalJsonDiagnosticProfile { todo!() }', False),
        ('fn fnRead(recordValue: JournalJsonDiagnosticProfile) {}', True),
        ('fn fnRead(errorValue: JournalJsonDiagnosticProfile) {}', False),
        ('fn frecordRead() -> JournalCaptureOutcome { todo!() }', True),
        ('fn ferrorRead() -> JournalCaptureOutcome { todo!() }', False),
        ('fn fnRead(recordValue: JournalCaptureOutcome) {}', True),
        ('fn fnRead(errorValue: JournalCaptureOutcome) {}', False),
        ('fn frecordRead() -> ClassifiedJournalCapture { todo!() }', True),
        ('fn ferrorRead() -> ClassifiedJournalCapture { todo!() }', False),
        ('fn fnRead(recordValue: ClassifiedJournalCapture) {}', True),
        ('fn fnRead(errorValue: ClassifiedJournalCapture) {}', False),
        ('fn ferrorRead() -> JournalSnapshotRuntimeFailure { todo!() }', True),
        ('fn frecordRead() -> JournalSnapshotRuntimeFailure { todo!() }', False),
        ('fn fnRead(errorValue: JournalSnapshotRuntimeFailure) {}', True),
        ('fn fnRead(recordValue: JournalSnapshotRuntimeFailure) {}', False),
        ('fn ferrorRead() -> Utf8Error { todo!() }', True),
        ('fn frecordRead() -> Utf8Error { todo!() }', False),
        ('fn fnRead(errorValue: Utf8Error) {}', True),
        ('fn fnRead(recordValue: Utf8Error) {}', False),
    ]
    for sSource, bAccepted in listExamples:
        assert (moduleChecker.flistCheckRustSource(sSource) == []) is bAccepted, sSource


def testJournalDiskCaptureNominalsRetainExactTypeAgreement(moduleChecker):
    listExamples = [
        ('fn frecordRead() -> ConfiguredJournalRoot { todo!() }', True),
        ('fn ferrorRead() -> ConfiguredJournalRoot { todo!() }', False),
        ('fn fnUse(recordValue: ConfiguredJournalRoot) {}', True),
        ('fn fnUse(errorValue: ConfiguredJournalRoot) {}', False),
        ('fn frecordRead() -> JournalDiskLeaf { todo!() }', True),
        ('fn ferrorRead() -> JournalDiskLeaf { todo!() }', False),
        ('fn fnUse(recordValue: JournalDiskLeaf) {}', True),
        ('fn fnUse(errorValue: JournalDiskLeaf) {}', False),
        ('fn frecordRead() -> JournalDiskSourceIdentity { todo!() }', True),
        ('fn ferrorRead() -> JournalDiskSourceIdentity { todo!() }', False),
        ('fn fnUse(recordValue: JournalDiskSourceIdentity) {}', True),
        ('fn fnUse(errorValue: JournalDiskSourceIdentity) {}', False),
        ('fn frecordRead() -> JournalDiskReadStage { todo!() }', True),
        ('fn ferrorRead() -> JournalDiskReadStage { todo!() }', False),
        ('fn fnUse(recordValue: JournalDiskReadStage) {}', True),
        ('fn fnUse(errorValue: JournalDiskReadStage) {}', False),
        ('fn frecordRead() -> JournalDiskCapture { todo!() }', True),
        ('fn ferrorRead() -> JournalDiskCapture { todo!() }', False),
        ('fn fnUse(recordValue: JournalDiskCapture) {}', True),
        ('fn fnUse(errorValue: JournalDiskCapture) {}', False),
        ('fn frecordRead() -> JournalDiskSnapshot { todo!() }', True),
        ('fn ferrorRead() -> JournalDiskSnapshot { todo!() }', False),
        ('fn fnUse(recordValue: JournalDiskSnapshot) {}', True),
        ('fn fnUse(errorValue: JournalDiskSnapshot) {}', False),
        ('fn frecordRead() -> JournalDiskFixture { todo!() }', True),
        ('fn ferrorRead() -> JournalDiskFixture { todo!() }', False),
        ('fn fnUse(recordValue: JournalDiskFixture) {}', True),
        ('fn fnUse(errorValue: JournalDiskFixture) {}', False),
        ('fn ferrorRead() -> JournalDiskPathInputError { todo!() }', True),
        ('fn frecordRead() -> JournalDiskPathInputError { todo!() }', False),
        ('fn fnUse(errorValue: JournalDiskPathInputError) {}', True),
        ('fn fnUse(recordValue: JournalDiskPathInputError) {}', False),
        ('fn ferrorRead() -> JournalDiskIoIssue { todo!() }', True),
        ('fn frecordRead() -> JournalDiskIoIssue { todo!() }', False),
        ('fn fnUse(errorValue: JournalDiskIoIssue) {}', True),
        ('fn fnUse(recordValue: JournalDiskIoIssue) {}', False),
        ('fn ferrorRead() -> JournalDiskReadFailure { todo!() }', True),
        ('fn frecordRead() -> JournalDiskReadFailure { todo!() }', False),
        ('fn fnUse(errorValue: JournalDiskReadFailure) {}', True),
        ('fn fnUse(recordValue: JournalDiskReadFailure) {}', False),
        ('fn fsCreate() -> CString { todo!() }', True),
        ('fn frecordCreate() -> CString { todo!() }', False),
        ('fn fnUse(sName: &CString) {}', True),
        ('fn fnUse(recordName: &CString) {}', False),
    ]
    for sSource, bAccepted in listExamples:
        assert (moduleChecker.flistCheckRustSource(sSource) == []) is bAccepted, sSource


LIST_JOURNAL_STORE_NOMINAL_EXAMPLES = [
    ('fn frecordRead() -> JournalResourceStage { todo!() }', True),
    ('fn ferrorRead() -> JournalResourceStage { todo!() }', False),
    ('fn fnUse(recordValue: JournalResourceStage) {}', True),
    ('fn fnUse(errorValue: JournalResourceStage) {}', False),
    ('fn frecordRead() -> JournalFixtureState { todo!() }', True),
    ('fn ferrorRead() -> JournalFixtureState { todo!() }', False),
    ('fn fnUse(recordValue: JournalFixtureState) {}', True),
    ('fn fnUse(errorValue: JournalFixtureState) {}', False),
    ('fn frecordRead() -> JournalResourceBinding { todo!() }', True),
    ('fn ferrorRead() -> JournalResourceBinding { todo!() }', False),
    ('fn fnUse(recordValue: JournalResourceBinding) {}', True),
    ('fn fnUse(errorValue: JournalResourceBinding) {}', False),
    ('fn frecordRead() -> ParentJournalAdmission { todo!() }', True),
    ('fn ferrorRead() -> ParentJournalAdmission { todo!() }', False),
    ('fn fnUse(recordValue: ParentJournalAdmission) {}', True),
    ('fn fnUse(errorValue: ParentJournalAdmission) {}', False),
    ('fn frecordRead() -> JournalResourceLease { todo!() }', True),
    ('fn ferrorRead() -> JournalResourceLease { todo!() }', False),
    ('fn fnUse(recordValue: JournalResourceLease) {}', True),
    ('fn fnUse(errorValue: JournalResourceLease) {}', False),
    ('fn frecordRead() -> JournalPythonControl { todo!() }', True),
    ('fn ferrorRead() -> JournalPythonControl { todo!() }', False),
    ('fn fnUse(recordValue: JournalPythonControl) {}', True),
    ('fn fnUse(errorValue: JournalPythonControl) {}', False),
    ('fn frecordRead() -> JournalMutationFixture { todo!() }', True),
    ('fn ferrorRead() -> JournalMutationFixture { todo!() }', False),
    ('fn fnUse(recordValue: JournalMutationFixture) {}', True),
    ('fn fnUse(errorValue: JournalMutationFixture) {}', False),
    ('fn frecordRead() -> JournalStoreStage { todo!() }', True),
    ('fn ferrorRead() -> JournalStoreStage { todo!() }', False),
    ('fn fnUse(recordValue: JournalStoreStage) {}', True),
    ('fn fnUse(errorValue: JournalStoreStage) {}', False),
    ('fn frecordRead() -> JournalStoreReceipt { todo!() }', True),
    ('fn ferrorRead() -> JournalStoreReceipt { todo!() }', False),
    ('fn fnUse(recordValue: JournalStoreReceipt) {}', True),
    ('fn fnUse(errorValue: JournalStoreReceipt) {}', False),
    ('fn frecordRead() -> PreparedJournalSnapshot { todo!() }', True),
    ('fn ferrorRead() -> PreparedJournalSnapshot { todo!() }', False),
    ('fn fnUse(recordValue: PreparedJournalSnapshot) {}', True),
    ('fn fnUse(errorValue: PreparedJournalSnapshot) {}', False),
    ('fn ferrorRead() -> JournalResourceRefusal { todo!() }', True),
    ('fn frecordRead() -> JournalResourceRefusal { todo!() }', False),
    ('fn fnUse(errorValue: JournalResourceRefusal) {}', True),
    ('fn fnUse(recordValue: JournalResourceRefusal) {}', False),
    ('fn ferrorRead() -> JournalResourceIoIssue { todo!() }', True),
    ('fn frecordRead() -> JournalResourceIoIssue { todo!() }', False),
    ('fn fnUse(errorValue: JournalResourceIoIssue) {}', True),
    ('fn fnUse(recordValue: JournalResourceIoIssue) {}', False),
    ('fn ferrorRead() -> JournalResourceError { todo!() }', True),
    ('fn frecordRead() -> JournalResourceError { todo!() }', False),
    ('fn fnUse(errorValue: JournalResourceError) {}', True),
    ('fn fnUse(recordValue: JournalResourceError) {}', False),
    ('fn ferrorRead() -> JournalStoreIoIssue { todo!() }', True),
    ('fn frecordRead() -> JournalStoreIoIssue { todo!() }', False),
    ('fn fnUse(errorValue: JournalStoreIoIssue) {}', True),
    ('fn fnUse(recordValue: JournalStoreIoIssue) {}', False),
    ('fn ferrorRead() -> JournalStoreFailure { todo!() }', True),
    ('fn frecordRead() -> JournalStoreFailure { todo!() }', False),
    ('fn fnUse(errorValue: JournalStoreFailure) {}', True),
    ('fn fnUse(recordValue: JournalStoreFailure) {}', False),
    ('fn ferrorRead() -> JournalStoreError { todo!() }', True),
    ('fn frecordRead() -> JournalStoreError { todo!() }', False),
    ('fn fnUse(errorValue: JournalStoreError) {}', True),
    ('fn fnUse(recordValue: JournalStoreError) {}', False),
    ('fn frecordRead() -> JournalSessionVersion { todo!() }', True),
    ('fn ferrorRead() -> JournalSessionVersion { todo!() }', False),
    ('fn fnUse(recordValue: JournalSessionVersion) {}', True),
    ('fn fnUse(errorValue: JournalSessionVersion) {}', False),
    ('fn frecordRead() -> LoadedSessionJournal { todo!() }', True),
    ('fn ferrorRead() -> LoadedSessionJournal { todo!() }', False),
    ('fn fnUse(recordValue: LoadedSessionJournal) {}', True),
    ('fn fnUse(errorValue: LoadedSessionJournal) {}', False),
    ('fn frecordRead() -> JournalSession { todo!() }', True),
    ('fn ferrorRead() -> JournalSession { todo!() }', False),
    ('fn fnUse(recordValue: JournalSession) {}', True),
    ('fn fnUse(errorValue: JournalSession) {}', False),
    ('fn ferrorRead() -> JournalSessionError { todo!() }', True),
    ('fn frecordRead() -> JournalSessionError { todo!() }', False),
    ('fn fnUse(errorValue: JournalSessionError) {}', True),
    ('fn fnUse(recordValue: JournalSessionError) {}', False),
]


def testJournalStoreAndLeaseNominalFamiliesKeepTheirExactTypeAgreement(moduleChecker):
    for sSource, bAccepted in LIST_JOURNAL_STORE_NOMINAL_EXAMPLES:
        assert (moduleChecker.flistCheckRustSource(sSource) == []) is bAccepted, sSource


def testOwnershipIdentityNominalPreservesItsExistingPrefixFamily(moduleChecker):
    for sSource, bExpected in [
        ('fn fidentityRecord() -> OwnershipIdentity { todo!() }', True),
        ('fn frecordRecord() -> OwnershipIdentity { todo!() }', False),
        ('fn fnUse(identityOwner: OwnershipIdentity) {}', True),
        ('fn fnUse(recordOwner: OwnershipIdentity) {}', False),
    ]:
        assert (moduleChecker.flistCheckRustSource(sSource) == []) is bExpected


LIST_RUNTIME_OWNERSHIP_NOMINAL_EXAMPLES = [
    ('fn fdictRead() -> RuntimeOwnershipRegistry { todo!() }', True),
    ('fn frecordRead() -> RuntimeOwnershipRegistry { todo!() }', False),
    ('fn fnUse(dictValue: RuntimeOwnershipRegistry) {}', True),
    ('fn fnUse(recordValue: RuntimeOwnershipRegistry) {}', False),
    ('fn frecordRead() -> OwnershipRegistryRecord { todo!() }', True),
    ('fn fidentityRead() -> OwnershipRegistryRecord { todo!() }', False),
    ('fn fnUse(recordValue: OwnershipRegistryRecord) {}', True),
    ('fn fnUse(identityValue: OwnershipRegistryRecord) {}', False),
    ('fn frecordRead() -> DurableTaskMember { todo!() }', True),
    ('fn fidentityRead() -> DurableTaskMember { todo!() }', False),
    ('fn fnUse(recordValue: DurableTaskMember) {}', True),
    ('fn fnUse(identityValue: DurableTaskMember) {}', False),
    ('fn frecordRead() -> DurableTaskGroup { todo!() }', True),
    ('fn fidentityRead() -> DurableTaskGroup { todo!() }', False),
    ('fn fnUse(recordValue: DurableTaskGroup) {}', True),
    ('fn fnUse(identityValue: DurableTaskGroup) {}', False),
    ('fn frecordRead() -> MutationSupervisor { todo!() }', True),
    ('fn fidentityRead() -> MutationSupervisor { todo!() }', False),
    ('fn fnUse(recordValue: MutationSupervisor) {}', True),
    ('fn fnUse(identityValue: MutationSupervisor) {}', False),
    ('fn frecordRead() -> AutomaticRead<()> { todo!() }', True),
    ('fn fidentityRead() -> AutomaticRead<()> { todo!() }', False),
    ('fn fnUse(recordValue: AutomaticRead<()>) {}', True),
    ('fn fnUse(identityValue: AutomaticRead<()>) {}', False),
    ('fn frecordLaunch() -> DurableMemberLaunch<()> { todo!() }', True),
    ('fn fiLaunch() -> DurableMemberLaunch<()> { todo!() }', False),
    ('fn fnUse(recordLaunch: DurableMemberLaunch<()>) {}', True),
    ('fn fnUse(identityLaunch: DurableMemberLaunch<()>) {}', False),
    ('fn frecordFinish() -> DurableMemberCompletion<()> { todo!() }', True),
    ('fn fiFinish() -> DurableMemberCompletion<()> { todo!() }', False),
    ('fn fnUse(recordCompletion: DurableMemberCompletion<()>) {}', True),
    ('fn fnUse(identityCompletion: DurableMemberCompletion<()>) {}', False),
    ('fn frecordRead() -> DurableMemberExecution { todo!() }', True),
    ('fn fiRead() -> DurableMemberExecution { todo!() }', False),
    ('fn fnUse(recordExecution: DurableMemberExecution) {}', True),
    ('fn fnUse(identityExecution: DurableMemberExecution) {}', False),
    ('fn frecordRead() -> DurableMemberIdentity { todo!() }', True),
    ('fn fidentityRead() -> DurableMemberIdentity { todo!() }', False),
    ('fn fnUse(recordValue: DurableMemberIdentity) {}', True),
    ('fn fnUse(identityValue: DurableMemberIdentity) {}', False),
    ('fn frecordRead() -> OwnershipSnapshot { todo!() }', True),
    ('fn fidentityRead() -> OwnershipSnapshot { todo!() }', False),
    ('fn fnUse(recordValue: OwnershipSnapshot) {}', True),
    ('fn fnUse(identityValue: OwnershipSnapshot) {}', False),
    ('fn frecordRead() -> BrowserActivity { todo!() }', True),
    ('fn fdictRead() -> BrowserActivity { todo!() }', False),
    ('fn fnUse(recordValue: BrowserActivity) {}', True),
    ('fn fnUse(dictValue: BrowserActivity) {}', False),
    ('fn frecordRead() -> Result<BrowserConnection, OwnershipRegistryError> { todo!() }', True),
    ('fn fidentityRead() -> Result<BrowserConnection, OwnershipRegistryError> { todo!() }', False),
    ('fn fnUse(recordValue: BrowserConnection) {}', True),
    ('fn fnUse(identityValue: BrowserConnection) {}', False),
    ('fn frecordRead() -> AgentActivity { todo!() }', True),
    ('fn fiRead() -> AgentActivity { todo!() }', False),
    ('fn fnUse(recordValue: AgentActivity) {}', True),
    ('fn fnUse(iValue: AgentActivity) {}', False),
    ('fn frecordRead() -> Result<AdmittedAgentRequest, OwnershipRegistryError> { todo!() }', True),
    ('fn fbRead() -> Result<AdmittedAgentRequest, OwnershipRegistryError> { todo!() }', False),
    ('fn fnUse(recordValue: AdmittedAgentRequest) {}', True),
    ('fn fnUse(bValue: AdmittedAgentRequest) {}', False),
    ('fn frecordRead() -> ReleaseActivity { todo!() }', True),
    ('fn fbRead() -> ReleaseActivity { todo!() }', False),
    ('fn fnUse(recordValue: ReleaseActivity) {}', True),
    ('fn fnUse(listValue: ReleaseActivity) {}', False),
    ('fn frecordRead() -> Result<BrowserReleaseObservation, BrowserConnectionError> { todo!() }', True),
    ('fn ferrorRead() -> Result<BrowserReleaseObservation, BrowserConnectionError> { todo!() }', False),
    ('fn fnUse(recordValue: BrowserReleaseObservation) {}', True),
    ('fn fnUse(errorValue: BrowserReleaseObservation) {}', False),
    ('fn frecordStart() -> BrowserSocketTask<u16> { todo!() }', True),
    ('fn ftaskStart() -> BrowserSocketTask<u16> { todo!() }', False),
    ('fn fnUse(recordValue: &BrowserSocketTask<u16>) {}', True),
    ('fn fnUse(taskValue: &BrowserSocketTask<u16>) {}', False),
    ('fn foptionalrecordReserve() -> Result<Option<StartReservation>, OwnershipRegistryError> { todo!() }', True),
    ('fn foptionalidentityReserve() -> Result<Option<StartReservation>, OwnershipRegistryError> { todo!() }', False),
    ('fn fnUse(recordValue: &StartReservation) {}', True),
    ('fn fnUse(identityValue: &StartReservation) {}', False),
    ('fn frecordObserve() -> StartPollObservation { todo!() }', True),
    ('fn fidentityObserve() -> StartPollObservation { todo!() }', False),
    ('fn fnUse(recordValue: StartPollObservation) {}', True),
    ('fn fnUse(identityValue: StartPollObservation) {}', False),
    ('fn frecordRead() -> BrowserLane { todo!() }', True),
    ('fn fsRead() -> BrowserLane { todo!() }', False),
    ('fn fnUse(recordValue: BrowserLane) {}', True),
    ('fn fnUse(sValue: BrowserLane) {}', False),
    ('fn ferrorRead() -> OwnershipRegistryError { todo!() }', True),
    ('fn frecordRead() -> OwnershipRegistryError { todo!() }', False),
    ('fn fnUse(errorValue: OwnershipRegistryError) {}', True),
    ('fn fnUse(recordValue: OwnershipRegistryError) {}', False),
    ('fn ferrorRead() -> OwnershipMaintenanceFailure { todo!() }', True),
    ('fn frecordRead() -> OwnershipMaintenanceFailure { todo!() }', False),
    ('fn fnUse(errorValue: OwnershipMaintenanceFailure) {}', True),
    ('fn fnUse(recordValue: OwnershipMaintenanceFailure) {}', False),
]


def testRuntimeOwnershipNominalTypesKeepTheirExistingPrefixFamilies(moduleChecker):
    for sSource, bAccepted in LIST_RUNTIME_OWNERSHIP_NOMINAL_EXAMPLES:
        assert (moduleChecker.flistCheckRustSource(sSource) == []) is bAccepted, sSource


LIST_CONFINED_READ_NOMINAL_EXAMPLES = [
    ('fn frecordRead() -> ConfinedReadStage { todo!() }', True),
    ('fn ferrorRead() -> ConfinedReadStage { todo!() }', False),
    ('fn fnUse(recordValue: ConfinedReadStage) {}', True),
    ('fn fnUse(errorValue: ConfinedReadStage) {}', False),
    ('fn frecordRead() -> ConfinedReadCompletion { todo!() }', True),
    ('fn ferrorRead() -> ConfinedReadCompletion { todo!() }', False),
    ('fn fnUse(recordValue: ConfinedReadCompletion) {}', True),
    ('fn fnUse(errorValue: ConfinedReadCompletion) {}', False),
    ('fn frecordRead() -> ConfinedReadSource { todo!() }', True),
    ('fn ferrorRead() -> ConfinedReadSource { todo!() }', False),
    ('fn fnUse(recordValue: ConfinedReadSource) {}', True),
    ('fn fnUse(errorValue: ConfinedReadSource) {}', False),
    ('fn frecordRead() -> IntendedReadRoot { todo!() }', True),
    ('fn ferrorRead() -> IntendedReadRoot { todo!() }', False),
    ('fn fnUse(recordValue: IntendedReadRoot) {}', True),
    ('fn fnUse(errorValue: IntendedReadRoot) {}', False),
    ('fn frecordRead() -> ConfinedReadStream { todo!() }', True),
    ('fn ferrorRead() -> ConfinedReadStream { todo!() }', False),
    ('fn fnUse(recordValue: ConfinedReadStream) {}', True),
    ('fn fnUse(errorValue: ConfinedReadStream) {}', False),
    ('fn frecordRead() -> ConfinedLeafRead { todo!() }', True),
    ('fn ferrorRead() -> ConfinedLeafRead { todo!() }', False),
    ('fn fnUse(recordValue: ConfinedLeafRead) {}', True),
    ('fn fnUse(errorValue: ConfinedLeafRead) {}', False),
    ('fn frecordRead() -> IntendedReadFixture { todo!() }', True),
    ('fn ferrorRead() -> IntendedReadFixture { todo!() }', False),
    ('fn fnUse(recordValue: IntendedReadFixture) {}', True),
    ('fn fnUse(errorValue: IntendedReadFixture) {}', False),
    ('fn ferrorRead() -> IntendedPathRefusal { todo!() }', True),
    ('fn frecordRead() -> IntendedPathRefusal { todo!() }', False),
    ('fn fnUse(errorValue: IntendedPathRefusal) {}', True),
    ('fn fnUse(recordValue: IntendedPathRefusal) {}', False),
    ('fn ferrorRead() -> ConfinedReadRefusal { todo!() }', True),
    ('fn frecordRead() -> ConfinedReadRefusal { todo!() }', False),
    ('fn fnUse(errorValue: ConfinedReadRefusal) {}', True),
    ('fn fnUse(recordValue: ConfinedReadRefusal) {}', False),
    ('fn ferrorRead() -> ConfinedReadIssue { todo!() }', True),
    ('fn frecordRead() -> ConfinedReadIssue { todo!() }', False),
    ('fn fnUse(errorValue: ConfinedReadIssue) {}', True),
    ('fn fnUse(recordValue: ConfinedReadIssue) {}', False),
    ('fn ferrorRead() -> ConfinedReadFailure { todo!() }', True),
    ('fn frecordRead() -> ConfinedReadFailure { todo!() }', False),
    ('fn fnUse(errorValue: ConfinedReadFailure) {}', True),
    ('fn fnUse(recordValue: ConfinedReadFailure) {}', False),
]


def testConfinedReadNominalTypesKeepTheirExistingPrefixFamilies(moduleChecker):
    for sSource, bAccepted in LIST_CONFINED_READ_NOMINAL_EXAMPLES:
        assert (moduleChecker.flistCheckRustSource(sSource) == []) is bAccepted, sSource


LIST_NATIVE_BOOTSTRAP_NOMINAL_EXAMPLES = [
    ('fn fsRead() -> BootstrapLaunchCapability { todo!() }', True),
    ('fn frecordRead() -> BootstrapLaunchCapability { todo!() }', False),
    ('fn fnUse(sValue: BootstrapLaunchCapability) {}', True),
    ('fn fnUse(recordValue: BootstrapLaunchCapability) {}', False),
    ('fn fdictRead() -> BrowserBootstrapStore { todo!() }', True),
    ('fn frecordRead() -> BrowserBootstrapStore { todo!() }', False),
    ('fn fnUse(dictValue: BrowserBootstrapStore) {}', True),
    ('fn fnUse(recordValue: BrowserBootstrapStore) {}', False),
    ('fn frecordRead() -> BootstrapIssuedSession { todo!() }', True),
    ('fn ferrorRead() -> BootstrapIssuedSession { todo!() }', False),
    ('fn fnUse(recordValue: BootstrapIssuedSession) {}', True),
    ('fn fnUse(errorValue: BootstrapIssuedSession) {}', False),
    ('fn frecordRead() -> BootstrapCapabilityState { todo!() }', True),
    ('fn ferrorRead() -> BootstrapCapabilityState { todo!() }', False),
    ('fn fnUse(recordValue: BootstrapCapabilityState) {}', True),
    ('fn fnUse(errorValue: BootstrapCapabilityState) {}', False),
    ('fn frecordRead() -> BrowserBootstrapCapability { todo!() }', True),
    ('fn ferrorRead() -> BrowserBootstrapCapability { todo!() }', False),
    ('fn fnUse(recordValue: BrowserBootstrapCapability) {}', True),
    ('fn fnUse(errorValue: BrowserBootstrapCapability) {}', False),
    ('fn frecordRead() -> NativeBrowserSession { todo!() }', True),
    ('fn ferrorRead() -> NativeBrowserSession { todo!() }', False),
    ('fn fnUse(recordValue: NativeBrowserSession) {}', True),
    ('fn fnUse(errorValue: NativeBrowserSession) {}', False),
    ('fn frecordRead() -> QuitAdmissionGate { todo!() }', True),
    ('fn ferrorRead() -> QuitAdmissionGate { todo!() }', False),
    ('fn fnUse(recordValue: QuitAdmissionGate) {}', True),
    ('fn fnUse(errorValue: QuitAdmissionGate) {}', False),
    ('fn ferrorRead() -> QuitAdmissionGateError { todo!() }', True),
    ('fn frecordRead() -> QuitAdmissionGateError { todo!() }', False),
    ('fn fnUse(errorValue: QuitAdmissionGateError) {}', True),
    ('fn fnUse(recordValue: QuitAdmissionGateError) {}', False),
    ('fn frecordRead() -> BrowserSessionExpiry { todo!() }', True),
    ('fn ferrorRead() -> BrowserSessionExpiry { todo!() }', False),
    ('fn fnUse(recordValue: BrowserSessionExpiry) {}', True),
    ('fn fnUse(errorValue: BrowserSessionExpiry) {}', False),
    ('fn frecordRead() -> BrowserBootstrapEngine { todo!() }', True),
    ('fn ferrorRead() -> BrowserBootstrapEngine { todo!() }', False),
    ('fn fnUse(recordValue: BrowserBootstrapEngine) {}', True),
    ('fn fnUse(errorValue: BrowserBootstrapEngine) {}', False),
    ('fn frecordRead() -> Instant { todo!() }', True),
    ('fn ferrorRead() -> Instant { todo!() }', False),
    ('fn fnUse(recordValue: Instant) {}', True),
    ('fn fnUse(errorValue: Instant) {}', False),
    ('fn frecordRead() -> Response { todo!() }', True),
    ('fn ferrorRead() -> Response { todo!() }', False),
    ('fn fnUse(recordValue: Response) {}', True),
    ('fn fnUse(errorValue: Response) {}', False),
    ('fn frecordRead() -> Router { todo!() }', True),
    ('fn ferrorRead() -> Router { todo!() }', False),
    ('fn fnUse(recordValue: Router) {}', True),
    ('fn fnUse(errorValue: Router) {}', False),
    ('fn frecordRead() -> TcpListener { todo!() }', True),
    ('fn ferrorRead() -> TcpListener { todo!() }', False),
    ('fn fnUse(recordValue: TcpListener) {}', True),
    ('fn fnUse(errorValue: TcpListener) {}', False),
    ('fn frecordRead() -> TcpStream { todo!() }', True),
    ('fn ferrorRead() -> TcpStream { todo!() }', False),
    ('fn fnUse(recordValue: TcpStream) {}', True),
    ('fn fnUse(errorValue: TcpStream) {}', False),
    ('fn frecordRead() -> Receiver { todo!() }', True),
    ('fn ferrorRead() -> Receiver { todo!() }', False),
    ('fn fnUse(recordValue: Receiver) {}', True),
    ('fn fnUse(errorValue: Receiver) {}', False),
    ('fn frecordRead() -> Sender { todo!() }', True),
    ('fn ferrorRead() -> Sender { todo!() }', False),
    ('fn fnUse(recordValue: Sender) {}', True),
    ('fn fnUse(errorValue: Sender) {}', False),
    ('fn ferrorRead() -> BrowserBootstrapError { todo!() }', True),
    ('fn frecordRead() -> BrowserBootstrapError { todo!() }', False),
    ('fn fnUse(errorValue: BrowserBootstrapError) {}', True),
    ('fn fnUse(recordValue: BrowserBootstrapError) {}', False),
    ('fn ferrorRead() -> BrowserConnectionError { todo!() }', True),
    ('fn frecordRead() -> BrowserConnectionError { todo!() }', False),
    ('fn fnUse(errorValue: BrowserConnectionError) {}', True),
    ('fn fnUse(recordValue: BrowserConnectionError) {}', False),
    ('fn ferrorRead() -> NativeBootstrapHttpError { todo!() }', True),
    ('fn frecordRead() -> NativeBootstrapHttpError { todo!() }', False),
    ('fn fnUse(errorValue: NativeBootstrapHttpError) {}', True),
    ('fn fnUse(recordValue: NativeBootstrapHttpError) {}', False),
]


def testNativeBootstrapNominalTypesKeepTheirExistingPrefixFamilies(moduleChecker):
    for sSource, bAccepted in LIST_NATIVE_BOOTSTRAP_NOMINAL_EXAMPLES:
        assert (moduleChecker.flistCheckRustSource(sSource) == []) is bAccepted, sSource


LIST_NATIVE_APPLICATION_NOMINAL_EXAMPLES = [
    ('fn frecordRead() -> NativeBootstrapApplication { todo!() }', True),
    ('fn ferrorRead() -> NativeBootstrapApplication { todo!() }', False),
    ('fn fnUse(recordValue: NativeBootstrapApplication) {}', True),
    ('fn fnUse(errorValue: NativeBootstrapApplication) {}', False),
    ('fn frecordRead() -> Runtime { todo!() }', True),
    ('fn ferrorRead() -> Runtime { todo!() }', False),
    ('fn fnUse(recordValue: Runtime) {}', True),
    ('fn fnUse(errorValue: Runtime) {}', False),
    ('fn frecordRead() -> Signal { todo!() }', True),
    ('fn ferrorRead() -> Signal { todo!() }', False),
    ('fn fnUse(recordValue: Signal) {}', True),
    ('fn fnUse(errorValue: Signal) {}', False),
    ('fn frecordRead() -> SocketAddr { todo!() }', True),
    ('fn ferrorRead() -> SocketAddr { todo!() }', False),
    ('fn fnUse(recordValue: SocketAddr) {}', True),
    ('fn fnUse(errorValue: SocketAddr) {}', False),
    ('fn ferrorRead() -> NativeApplicationError { todo!() }', True),
    ('fn frecordRead() -> NativeApplicationError { todo!() }', False),
    ('fn fnUse(errorValue: NativeApplicationError) {}', True),
    ('fn fnUse(recordValue: NativeApplicationError) {}', False),
    ('fn ffileRead() -> ChildStdout { todo!() }', True),
    ('fn ferrorRead() -> ChildStdout { todo!() }', False),
    ('fn fnUse(fileValue: ChildStdout) {}', True),
    ('fn fnUse(errorValue: ChildStdout) {}', False),
]


def testNativeApplicationTypesKeepTheirExistingConcreteFamilies(moduleChecker):
    for sSource, bAccepted in LIST_NATIVE_APPLICATION_NOMINAL_EXAMPLES:
        assert (moduleChecker.flistCheckRustSource(sSource) == []) is bAccepted, sSource


LIST_REQUEST_JSON_ENCODING_NOMINAL_EXAMPLES = [
    ('fn frecordRead() -> JournalJsonText { todo!() }', True),
    ('fn ferrorRead() -> JournalJsonText { todo!() }', False),
    ('fn fnUse(recordValue: JournalJsonText) {}', True),
    ('fn fnUse(errorValue: JournalJsonText) {}', False),
    ('fn frecordRead() -> RequestJsonEncoding { todo!() }', True),
    ('fn ferrorRead() -> RequestJsonEncoding { todo!() }', False),
    ('fn fnUse(recordValue: RequestJsonEncoding) {}', True),
    ('fn fnUse(errorValue: RequestJsonEncoding) {}', False),
    ('fn ferrorRead() -> RequestJsonDecodeError { todo!() }', True),
    ('fn frecordRead() -> RequestJsonDecodeError { todo!() }', False),
    ('fn fnUse(errorValue: RequestJsonDecodeError) {}', True),
    ('fn fnUse(recordValue: RequestJsonDecodeError) {}', False),
]


def testRequestJsonEncodingNominalTypesKeepTheirExistingPrefixFamilies(moduleChecker):
    for sSource, bAccepted in LIST_REQUEST_JSON_ENCODING_NOMINAL_EXAMPLES:
        assert (moduleChecker.flistCheckRustSource(sSource) == []) is bAccepted, sSource


LIST_RESOURCE_ACQUISITION_NOMINAL_EXAMPLES = [
    ('fn frecordRead() -> Metadata { todo!() }', True),
    ('fn ferrorRead() -> Metadata { todo!() }', False),
    ('fn fnUse(recordValue: Metadata) {}', True),
    ('fn fnUse(errorValue: Metadata) {}', False),
    ('fn frecordRead() -> ResourceAcquisitionStage { todo!() }', True),
    ('fn ferrorRead() -> ResourceAcquisitionStage { todo!() }', False),
    ('fn fnUse(recordValue: ResourceAcquisitionStage) {}', True),
    ('fn fnUse(errorValue: ResourceAcquisitionStage) {}', False),
    ('fn frecordRead() -> AcquisitionRootIdentity { todo!() }', True),
    ('fn ferrorRead() -> AcquisitionRootIdentity { todo!() }', False),
    ('fn fnUse(recordValue: AcquisitionRootIdentity) {}', True),
    ('fn fnUse(errorValue: AcquisitionRootIdentity) {}', False),
    ('fn frecordRead() -> ClaimLifecycleRoot { todo!() }', True),
    ('fn ferrorRead() -> ClaimLifecycleRoot { todo!() }', False),
    ('fn fnUse(recordValue: ClaimLifecycleRoot) {}', True),
    ('fn fnUse(errorValue: ClaimLifecycleRoot) {}', False),
    ('fn frecordRead() -> AcquiredResourceSnapshot { todo!() }', True),
    ('fn ferrorRead() -> AcquiredResourceSnapshot { todo!() }', False),
    ('fn fnUse(recordValue: AcquiredResourceSnapshot) {}', True),
    ('fn fnUse(errorValue: AcquiredResourceSnapshot) {}', False),
    ('fn ferrorRead() -> ResourceAcquisitionRefusal { todo!() }', True),
    ('fn frecordRead() -> ResourceAcquisitionRefusal { todo!() }', False),
    ('fn fnUse(errorValue: ResourceAcquisitionRefusal) {}', True),
    ('fn fnUse(recordValue: ResourceAcquisitionRefusal) {}', False),
    ('fn ferrorRead() -> ResourceAcquisitionIssue { todo!() }', True),
    ('fn frecordRead() -> ResourceAcquisitionIssue { todo!() }', False),
    ('fn fnUse(errorValue: ResourceAcquisitionIssue) {}', True),
    ('fn fnUse(recordValue: ResourceAcquisitionIssue) {}', False),
    ('fn ferrorRead() -> ResourceAcquisitionError { todo!() }', True),
    ('fn frecordRead() -> ResourceAcquisitionError { todo!() }', False),
    ('fn fnUse(errorValue: ResourceAcquisitionError) {}', True),
    ('fn fnUse(recordValue: ResourceAcquisitionError) {}', False),
    ('fn ferrorRead() -> ClaimCoordinatorRetryError { todo!() }', True),
    ('fn frecordRead() -> ClaimCoordinatorRetryError { todo!() }', False),
    ('fn fnUse(errorValue: ClaimCoordinatorRetryError) {}', True),
    ('fn fnUse(recordValue: ClaimCoordinatorRetryError) {}', False),
    ('fn ferrorRead() -> ClaimLifecycleLockError { todo!() }', True),
    ('fn frecordRead() -> ClaimLifecycleLockError { todo!() }', False),
    ('fn fnUse(errorValue: ClaimLifecycleLockError) {}', True),
    ('fn fnUse(recordValue: ClaimLifecycleLockError) {}', False),
]


def testResourceAcquisitionTypesRetainTheirExistingPrefixFamilies(moduleChecker):
    for sSource, bAccepted in LIST_RESOURCE_ACQUISITION_NOMINAL_EXAMPLES:
        assert (moduleChecker.flistCheckRustSource(sSource) == []) is bAccepted, sSource


LIST_OWNED_CHILD_NOMINAL_EXAMPLES = [
    ('fn frecordObserve() -> OwnedChildIdentityState { todo!() }', True),
    ('fn ferrorObserve() -> OwnedChildIdentityState { todo!() }', False),
    ('fn fnUse(recordValue: OwnedChildIdentityState) {}', True),
    ('fn fnUse(errorValue: OwnedChildIdentityState) {}', False),
    ('fn frecordObserve() -> OwnedChildCaptureLimits { todo!() }', True),
    ('fn ferrorObserve() -> OwnedChildCaptureLimits { todo!() }', False),
    ('fn fnUse(recordValue: OwnedChildCaptureLimits) {}', True),
    ('fn fnUse(errorValue: OwnedChildCaptureLimits) {}', False),
    ('fn frecordObserve() -> OwnedChildTiming { todo!() }', True),
    ('fn ferrorObserve() -> OwnedChildTiming { todo!() }', False),
    ('fn fnUse(recordValue: OwnedChildTiming) {}', True),
    ('fn fnUse(errorValue: OwnedChildTiming) {}', False),
    ('fn frecordObserve() -> OwnedChildRequest { todo!() }', True),
    ('fn ferrorObserve() -> OwnedChildRequest { todo!() }', False),
    ('fn fnUse(recordValue: OwnedChildRequest) {}', True),
    ('fn fnUse(errorValue: OwnedChildRequest) {}', False),
    ('fn frecordObserve() -> OwnedChildCancellation { todo!() }', True),
    ('fn ferrorObserve() -> OwnedChildCancellation { todo!() }', False),
    ('fn fnUse(recordValue: OwnedChildCancellation) {}', True),
    ('fn fnUse(errorValue: OwnedChildCancellation) {}', False),
    ('fn frecordObserve() -> OwnedChildCloseState { todo!() }', True),
    ('fn ferrorObserve() -> OwnedChildCloseState { todo!() }', False),
    ('fn fnUse(recordValue: OwnedChildCloseState) {}', True),
    ('fn fnUse(errorValue: OwnedChildCloseState) {}', False),
    ('fn frecordObserve() -> OwnedChildStopReason { todo!() }', True),
    ('fn ferrorObserve() -> OwnedChildStopReason { todo!() }', False),
    ('fn fnUse(recordValue: OwnedChildStopReason) {}', True),
    ('fn fnUse(errorValue: OwnedChildStopReason) {}', False),
    ('fn frecordObserve() -> OwnedChildIoStage { todo!() }', True),
    ('fn ferrorObserve() -> OwnedChildIoStage { todo!() }', False),
    ('fn fnUse(recordValue: OwnedChildIoStage) {}', True),
    ('fn fnUse(errorValue: OwnedChildIoStage) {}', False),
    ('fn frecordObserve() -> OwnedChildCapture { todo!() }', True),
    ('fn ferrorObserve() -> OwnedChildCapture { todo!() }', False),
    ('fn fnUse(recordValue: OwnedChildCapture) {}', True),
    ('fn fnUse(errorValue: OwnedChildCapture) {}', False),
    ('fn frecordObserve() -> OwnedChildReceipt { todo!() }', True),
    ('fn ferrorObserve() -> OwnedChildReceipt { todo!() }', False),
    ('fn fnUse(recordValue: OwnedChildReceipt) {}', True),
    ('fn fnUse(errorValue: OwnedChildReceipt) {}', False),
    ('fn frecordObserve() -> OwnedChildLaunch { todo!() }', True),
    ('fn ferrorObserve() -> OwnedChildLaunch { todo!() }', False),
    ('fn fnUse(recordValue: OwnedChildLaunch) {}', True),
    ('fn fnUse(errorValue: OwnedChildLaunch) {}', False),
    ('fn frecordObserve() -> OwnedChild { todo!() }', True),
    ('fn ferrorObserve() -> OwnedChild { todo!() }', False),
    ('fn fnUse(recordValue: OwnedChild) {}', True),
    ('fn fnUse(errorValue: OwnedChild) {}', False),
    ('fn frecordCreate() -> ReservedStartTask { todo!() }', True),
    ('fn ferrorCreate() -> ReservedStartTask { todo!() }', False),
    ('fn fnUse(recordValue: ReservedStartTask) {}', True),
    ('fn fnUse(errorValue: ReservedStartTask) {}', False),
    ('fn frecordObserve() -> OwnedChildPipe { todo!() }', True),
    ('fn ferrorObserve() -> OwnedChildPipe { todo!() }', False),
    ('fn fnUse(recordValue: OwnedChildPipe) {}', True),
    ('fn fnUse(errorValue: OwnedChildPipe) {}', False),
    ('fn frecordObserve() -> OwnedChildObservation { todo!() }', True),
    ('fn ferrorObserve() -> OwnedChildObservation { todo!() }', False),
    ('fn fnUse(recordValue: OwnedChildObservation) {}', True),
    ('fn fnUse(errorValue: OwnedChildObservation) {}', False),
    ('fn frecordObserve() -> OwnedChildPoll { todo!() }', True),
    ('fn ferrorObserve() -> OwnedChildPoll { todo!() }', False),
    ('fn fnUse(recordValue: OwnedChildPoll) {}', True),
    ('fn fnUse(errorValue: OwnedChildPoll) {}', False),
    ('fn frecordObserve() -> OwnedChildSignal { todo!() }', True),
    ('fn ferrorObserve() -> OwnedChildSignal { todo!() }', False),
    ('fn fnUse(recordValue: OwnedChildSignal) {}', True),
    ('fn fnUse(errorValue: OwnedChildSignal) {}', False),
    ('fn frecordObserve() -> OwnedChildTestGuard { todo!() }', True),
    ('fn ferrorObserve() -> OwnedChildTestGuard { todo!() }', False),
    ('fn fnUse(recordValue: OwnedChildTestGuard) {}', True),
    ('fn fnUse(errorValue: OwnedChildTestGuard) {}', False),
    ('fn frecordObserve() -> Duration { todo!() }', True),
    ('fn ferrorObserve() -> Duration { todo!() }', False),
    ('fn fnUse(recordValue: Duration) {}', True),
    ('fn fnUse(errorValue: Duration) {}', False),
    ('fn frecordEstimate() -> SystemTime { todo!() }', True),
    ('fn ferrorEstimate() -> SystemTime { todo!() }', False),
    ('fn fnUse(recordValue: SystemTime) {}', True),
    ('fn fnUse(errorValue: SystemTime) {}', False),
    ('fn frecordObserve() -> Instant { todo!() }', True),
    ('fn ferrorObserve() -> Instant { todo!() }', False),
    ('fn fnUse(recordValue: Instant) {}', True),
    ('fn fnUse(errorValue: Instant) {}', False),
    ('fn frecordObserve() -> Notify { todo!() }', True),
    ('fn ferrorObserve() -> Notify { todo!() }', False),
    ('fn fnUse(recordValue: Notify) {}', True),
    ('fn fnUse(errorValue: Notify) {}', False),
    ('fn frecordObserve() -> AtomicBool { todo!() }', True),
    ('fn ferrorObserve() -> AtomicBool { todo!() }', False),
    ('fn fnUse(recordValue: AtomicBool) {}', True),
    ('fn fnUse(errorValue: AtomicBool) {}', False),
    ('fn ferrorObserve() -> OwnedChildRefusal { todo!() }', True),
    ('fn frecordObserve() -> OwnedChildRefusal { todo!() }', False),
    ('fn fnUse(errorValue: OwnedChildRefusal) {}', True),
    ('fn fnUse(recordValue: OwnedChildRefusal) {}', False),
    ('fn ferrorObserve() -> OwnedChildSpawnFailure { todo!() }', True),
    ('fn frecordObserve() -> OwnedChildSpawnFailure { todo!() }', False),
    ('fn fnUse(errorValue: OwnedChildSpawnFailure) {}', True),
    ('fn fnUse(recordValue: OwnedChildSpawnFailure) {}', False),
    ('fn ferrorObserve() -> OwnedChildIoIssue { todo!() }', True),
    ('fn frecordObserve() -> OwnedChildIoIssue { todo!() }', False),
    ('fn fnUse(errorValue: OwnedChildIoIssue) {}', True),
    ('fn fnUse(recordValue: OwnedChildIoIssue) {}', False),
    ('fn fidentityObserve() -> OwnedChildIdentity { todo!() }', True),
    ('fn ferrorObserve() -> OwnedChildIdentity { todo!() }', False),
    ('fn fnUse(identityValue: OwnedChildIdentity) {}', True),
    ('fn fnUse(errorValue: OwnedChildIdentity) {}', False),
    ('fn ffileObserve() -> ChildStdin { todo!() }', True),
    ('fn ferrorObserve() -> ChildStdin { todo!() }', False),
    ('fn fnUse(fileValue: ChildStdin) {}', True),
    ('fn fnUse(errorValue: ChildStdin) {}', False),
    ('fn ffileObserve() -> ChildStdout { todo!() }', True),
    ('fn ferrorObserve() -> ChildStdout { todo!() }', False),
    ('fn fnUse(fileValue: ChildStdout) {}', True),
    ('fn fnUse(errorValue: ChildStdout) {}', False),
    ('fn ffileObserve() -> ChildStderr { todo!() }', True),
    ('fn ferrorObserve() -> ChildStderr { todo!() }', False),
    ('fn fnUse(fileValue: ChildStderr) {}', True),
    ('fn fnUse(errorValue: ChildStderr) {}', False),
    ('fn ffileObserve() -> OwnedFd { todo!() }', True),
    ('fn ferrorObserve() -> OwnedFd { todo!() }', False),
    ('fn fnUse(fileValue: OwnedFd) {}', True),
    ('fn fnUse(errorValue: OwnedFd) {}', False),
]


def testOwnedChildNominalTypesKeepTheirExistingPrefixFamilies(moduleChecker):
    for sSource, bAccepted in LIST_OWNED_CHILD_NOMINAL_EXAMPLES:
        assert (moduleChecker.flistCheckRustSource(sSource) == []) is bAccepted, sSource


LIST_DOCKER_DAEMON_NOMINAL_EXAMPLES = [
    ('fn frecordObserve() -> Docker { todo!() }', True),
    ('fn ferrorObserve() -> Docker { todo!() }', False),
    ('fn fnUse(recordValue: Docker) {}', True),
    ('fn fnUse(errorValue: Docker) {}', False),
    ('fn frecordObserve() -> DockerDaemonStatus { todo!() }', True),
    ('fn ferrorObserve() -> DockerDaemonStatus { todo!() }', False),
    ('fn fnUse(recordValue: DockerDaemonStatus) {}', True),
    ('fn fnUse(errorValue: DockerDaemonStatus) {}', False),
    ('fn ferrorObserve() -> DockerDaemonError { todo!() }', True),
    ('fn frecordObserve() -> DockerDaemonError { todo!() }', False),
    ('fn fnUse(errorValue: DockerDaemonError) {}', True),
    ('fn fnUse(recordValue: DockerDaemonError) {}', False),
]


def testDockerDaemonNominalTypesKeepTheirExistingPrefixFamilies(moduleChecker):
    for sSource, bAccepted in LIST_DOCKER_DAEMON_NOMINAL_EXAMPLES:
        assert (moduleChecker.flistCheckRustSource(sSource) == []) is bAccepted, sSource


LIST_DOCKER_CONTAINER_READ_NOMINAL_EXAMPLES = [
    ('fn frecordObserve() -> ContainerInspectResponse { todo!() }', True),
    ('fn ferrorObserve() -> ContainerInspectResponse { todo!() }', False),
    ('fn fnUse(recordValue: ContainerInspectResponse) {}', True),
    ('fn fnUse(errorValue: ContainerInspectResponse) {}', False),
    ('fn frecordObserve() -> ContainerState { todo!() }', True),
    ('fn ferrorObserve() -> ContainerState { todo!() }', False),
    ('fn fnUse(recordValue: ContainerState) {}', True),
    ('fn fnUse(errorValue: ContainerState) {}', False),
    ('fn frecordObserve() -> DockerContainerSnapshot { todo!() }', True),
    ('fn ferrorObserve() -> DockerContainerSnapshot { todo!() }', False),
    ('fn fnUse(recordValue: DockerContainerSnapshot) {}', True),
    ('fn fnUse(errorValue: DockerContainerSnapshot) {}', False),
    ('fn frecordObserve() -> DockerContainerObservation { todo!() }', True),
    ('fn ferrorObserve() -> DockerContainerObservation { todo!() }', False),
    ('fn fnUse(recordValue: DockerContainerObservation) {}', True),
    ('fn fnUse(errorValue: DockerContainerObservation) {}', False),
    ('fn frecordRead() -> ClaimProjectMode { todo!() }', True),
    ('fn ferrorRead() -> ClaimProjectMode { todo!() }', False),
    ('fn fnUse(recordValue: ClaimProjectMode) {}', True),
    ('fn fnUse(errorValue: ClaimProjectMode) {}', False),
    ('fn frecordResolve() -> ClaimContainerResolution { todo!() }', True),
    ('fn ferrorResolve() -> ClaimContainerResolution { todo!() }', False),
    ('fn fnUse(recordValue: &ClaimContainerResolution) {}', True),
    ('fn fnUse(errorValue: &ClaimContainerResolution) {}', False),
    ('fn frecordObserve() -> Result<ClaimTargetObservation, ClaimTargetChange> { todo!() }', True),
    ('fn ferrorObserve() -> Result<ClaimTargetObservation, ClaimTargetChange> { todo!() }', False),
    ('fn fnUse(recordValue: &ClaimTargetObservation) {}', True),
    ('fn fnUse(errorValue: &ClaimTargetObservation) {}', False),
    ('fn ferrorReport() -> ClaimTargetChange { todo!() }', True),
    ('fn frecordReport() -> ClaimTargetChange { todo!() }', False),
    ('fn fnUse(errorValue: ClaimTargetChange) {}', True),
    ('fn fnUse(recordValue: ClaimTargetChange) {}', False),
    ('fn ferrorObserve() -> DockerContainerReadError { todo!() }', True),
    ('fn frecordObserve() -> DockerContainerReadError { todo!() }', False),
    ('fn fnUse(errorValue: DockerContainerReadError) {}', True),
    ('fn fnUse(recordValue: DockerContainerReadError) {}', False),
]


def testDockerContainerReadTypesKeepTheirExistingPrefixFamilies(moduleChecker):
    for sSource, bAccepted in LIST_DOCKER_CONTAINER_READ_NOMINAL_EXAMPLES:
        assert (moduleChecker.flistCheckRustSource(sSource) == []) is bAccepted, sSource


@pytest.mark.parametrize("sSource,bAccepted", [
    ('async fn fnObserve() { let optionaltSignal = tokio::select! { optionaltSignal = recordInterrupt.recv() => optionaltSignal, _ = sleep_until(recordWake) => None, }; }', True),
    ('async fn fnObserve() { tokio::select! { resultRead = async { recordStream.recv().await }, if bReady => {}, _ = sleep_until(recordWake) => {}, } }', True),
    ('async fn fnObserve() { tokio::select! { Some((iCount, sName)) = recordStream.recv(), if bReady => {}, else => {} } }', True),
    ('async fn fnObserve() { tokio::select! { Event { count: iCount, name: sName } = recordStream.recv() => {} } }', True),
    ('async fn fnObserve() { tokio::select! { Some(iCount) | Other(iCount) = recordStream.recv() => {} } }', True),
    ('async fn fnObserve() { tokio::select! { biased; _ = sleep_until(recordWake) => {}, else => {} } }', True),
    ('async fn fnObserve() { select! { (iCount, bReady) = async { let iNested = 1; recordStream.recv().await } => {}, } }', True),
    ('async fn fnObserve() { tokio::select! { iCount = recordStream.recv() => { tokio::select! { bReady = recordOther.recv() => {} } } } }', True),
    ('async fn fnObserve() { tokio::select! { iCount = recordStream.recv().map(|iValue| iValue) => {} } }', True),
    ('async fn fnObserve() { tokio::select! { iCount = recordStream.recv() => (|iOne, iTwo| iOne + iTwo), _ = sleep_until(recordWake) => {}, } }', True),
    ('fn fnObserve() { match recordValue { Some((iCount, sName)) if bReady => {}, _ => {} } }', True),
    ('fn fnObserve() { let optionaltSignal = Some(()); }', True),
    ('async fn fnObserve() { tokio::select! { value = recordStream.recv() => {} } }', False),
    ('async fn fnObserve() { tokio::select! { Some((iCount, value)) = recordStream.recv(), if false => {} } }', False),
    ('async fn fnObserve() { tokio::select! { Event { count: value } = async { recordStream.recv().await }, if bReady => {} } }', False),
    ('async fn fnObserve() { tokio::select! { Some(value) | Other(value) = recordStream.recv() => {} } }', False),
    ('async fn fnObserve() { tokio::select! { iCount = async { let value = 1; recordStream.recv().await } => {} } }', False),
    ('async fn fnObserve() { tokio::select! { iCount = recordStream.recv().map(|value| value) => {} } }', False),
    ('async fn fnObserve() { tokio::select! { iCount = recordStream.recv() => { let value = iCount; } } }', False),
    ('async fn fnObserve() { tokio::select! { iCount = recordStream.recv() => { tokio::select! { value = recordOther.recv() => {} } } } }', False),
    ('fn fnObserve() { match recordValue { Some((iCount, value)) => {}, _ => {} } }', False),
    ('fn fnObserve() { let optionalSignal = Some(()); }', False),
    ('async fn fnObserve() { tokio::select! { biased; value = recordStream.recv() => {}, else => {} } }', False),
    ('async fn fnObserve() { tokio::select! { Some(iCount) recordStream.recv() => {} } }', False),
])
def testSelectArmsSeparatePatternsFromFuturesWithoutHidingBindings(sSource, bAccepted, moduleChecker):
    assert (moduleChecker.flistCheckRustSource(sSource) == []) is bAccepted


@pytest.mark.parametrize("sSource,saExpectedBindings", [
    ('async fn fnObserve() { let _: fn(i32, i32) -> i32 = tokio::select! { _ = std::future::pending::<()>() => |iOne, iTwo| if true { iOne } else { iTwo }, iValue = std::future::pending::<()>() => |iOne, iTwo| iOne, }; }', []),
    ('async fn fnObserve() { let _: fn(i32, i32) -> i32 = tokio::select! { _ = std::future::pending::<()>() => |iOne, iTwo| if true { iOne } else { iTwo }, value = std::future::pending::<()>() => |iOne, iTwo| iOne, }; }', ['value']),
    ('async fn fnObserve() { let _: fn(i32, i32) -> i32 = tokio::select! { _ = std::future::pending::<()>() => move |iOne, iTwo| if true { iOne } else { iTwo }, iValue = std::future::pending::<()>() => |iOne, iTwo| iOne, }; }', []),
    ('async fn fnObserve() { let _: fn(i32, i32) -> i32 = tokio::select! { _ = std::future::pending::<()>() => move |iOne, iTwo| if true { iOne } else { iTwo }, value = std::future::pending::<()>() => |iOne, iTwo| iOne, }; }', ['value']),
    ('async fn fnObserve() { let _: fn(i32, i32) -> i32 = tokio::select! { _ = std::future::pending::<()>() => |value, iTwo| if true { value } else { iTwo }, iValue = std::future::pending::<()>() => |iOne, iTwo| iOne, }; }', ['value']),
    ('async fn fnObserve() { let _: fn((i32, i32), i32) -> i32 = tokio::select! { _ = std::future::pending::<()>() => |(iOne, iTwo), iThree| if true { iOne + iThree } else { iTwo }, iValue = std::future::pending::<()>() => |tPair, iThree| tPair.0 + iThree, }; }', []),
    ('async fn fnObserve() { let _: fn((i32, i32), i32) -> i32 = tokio::select! { _ = std::future::pending::<()>() => |(iOne, iTwo), iThree| if true { iOne + iThree } else { iTwo }, value = std::future::pending::<()>() => |tPair, iThree| tPair.0 + iThree, }; }', ['value']),
    ('async fn fnObserve() { let _: fn((i32, i32), i32) -> i32 = tokio::select! { _ = std::future::pending::<()>() => |(iOne, value), iThree| if true { iOne + iThree } else { value }, iValue = std::future::pending::<()>() => |tPair, iThree| tPair.0 + iThree, }; }', ['value']),
])
def testSelectHandlerClosureCommasPreserveTheNextActualPattern(sSource, saExpectedBindings, moduleChecker):
    listProblems = moduleChecker.flistCheckRustSource(sSource)
    assert sorted(dictProblem["sName"] for dictProblem in listProblems) == saExpectedBindings
    assert all(dictProblem["sProblem"] == "unregistered binding prefix" for dictProblem in listProblems)


@pytest.mark.parametrize("sSource,saExpectedBindings", [
    ('async fn fnObserve() { let _: fn() -> Result<(), ()> = tokio::select! { _ = std::future::pending::<()>() => || -> Result<(), ()> { if true { Ok(()) } else { Err(()) } }, iValue = std::future::pending::<()>() => || -> Result<(), ()> { Ok(()) }, }; }', []),
    ('async fn fnObserve() { let _: fn() -> Result<(), ()> = tokio::select! { _ = std::future::pending::<()>() => || -> Result<(), ()> { if true { Ok(()) } else { Err(()) } }, value = std::future::pending::<()>() => || -> Result<(), ()> { Ok(()) }, }; }', ['value']),
    ('async fn fnObserve() { let _: fn(i32) -> Result<(), ()> = tokio::select! { _ = std::future::pending::<()>() => |iCount| -> Result<(), ()> { if iCount > 0 { Ok(()) } else { Err(()) } }, iValue = std::future::pending::<()>() => |iCount| -> Result<(), ()> { Ok(()) }, }; }', []),
    ('async fn fnObserve() { let _: fn(i32) -> Result<(), ()> = tokio::select! { _ = std::future::pending::<()>() => |iCount| -> Result<(), ()> { if iCount > 0 { Ok(()) } else { Err(()) } }, value = std::future::pending::<()>() => |iCount| -> Result<(), ()> { Ok(()) }, }; }', ['value']),
    ('async fn fnObserve() { let _: fn() -> Result<Option<(i32, i32)>, ()> = tokio::select! { _ = std::future::pending::<()>() => || -> Result<Option<(i32, i32)>, ()> { if true { Ok(Some((1, 2))) } else { Err(()) } }, iValue = std::future::pending::<()>() => || -> Result<Option<(i32, i32)>, ()> { Ok(None) }, }; }', []),
    ('async fn fnObserve() { let _: fn() -> Result<Option<(i32, i32)>, ()> = tokio::select! { _ = std::future::pending::<()>() => || -> Result<Option<(i32, i32)>, ()> { if true { Ok(Some((1, 2))) } else { Err(()) } }, value = std::future::pending::<()>() => || -> Result<Option<(i32, i32)>, ()> { Ok(None) }, }; }', ['value']),
    ('async fn fnObserve() { let _: Result<(), ()> = tokio::select! { _ = std::future::pending::<()>() => std::result::Result::<(), ()>::Ok(()), iValue = std::future::pending::<()>() => Ok(()), }; }', []),
    ('async fn fnObserve() { let _: Result<(), ()> = tokio::select! { _ = std::future::pending::<()>() => std::result::Result::<(), ()>::Ok(()), value = std::future::pending::<()>() => Ok(()), }; }', ['value']),
    ('async fn fnObserve() { let _: Result<(), ()> = tokio::select! { _ = std::future::pending::<()>() => std::convert::identity::<Result<(), ()>>(if true { Ok(()) } else { Err(()) }), iValue = std::future::pending::<()>() => Ok(()), }; }', []),
    ('async fn fnObserve() { let _: Result<(), ()> = tokio::select! { _ = std::future::pending::<()>() => std::convert::identity::<Result<(), ()>>(if true { Ok(()) } else { Err(()) }), value = std::future::pending::<()>() => Ok(()), }; }', ['value']),
    ('async fn fnObserve() { let _: i32 = tokio::select! { _ = std::future::pending::<()>() => if 1 < 2 && 3 > 2 { 1 } else { 2 }, iValue = std::future::pending::<()>() => 3, }; }', []),
    ('async fn fnObserve() { let _: i32 = tokio::select! { _ = std::future::pending::<()>() => if 1 < 2 && 3 > 2 { 1 } else { 2 }, value = std::future::pending::<()>() => 3, }; }', ['value']),
    ('async fn fnObserve() { let _: fn() -> Result<[u8; { if 1 < 2 { 1 } else { 2 } }], ()> = tokio::select! { _ = std::future::pending::<()>() => || -> Result<[u8; { if 1 < 2 { 1 } else { 2 } }], ()> { Ok([0u8; 1]) }, iValue = std::future::pending::<()>() => || -> Result<[u8; { if 1 < 2 { 1 } else { 2 } }], ()> { Ok([0u8; 1]) }, }; }', []),
    ('async fn fnObserve() { let _: fn() -> Result<[u8; { if 1 < 2 { 1 } else { 2 } }], ()> = tokio::select! { _ = std::future::pending::<()>() => || -> Result<[u8; { if 1 < 2 { 1 } else { 2 } }], ()> { Ok([0u8; 1]) }, value = std::future::pending::<()>() => || -> Result<[u8; { if 1 < 2 { 1 } else { 2 } }], ()> { Ok([0u8; 1]) }, }; }', ['value']),
    ('async fn fnObserve() { let _: Result<(), ()> = tokio::select! { _ = std::future::pending::<()>() => { Ok::<(), ()>(()) }.map_err(std::convert::identity::<()>), iValue = std::future::pending::<()>() => Ok(()), }; }', []),
    ('async fn fnObserve() { let _: Result<(), ()> = tokio::select! { _ = std::future::pending::<()>() => { Ok::<(), ()>(()) }.map_err(std::convert::identity::<()>), value = std::future::pending::<()>() => Ok(()), }; }', ['value']),
])
def testSelectHandlerTypeArgumentsKeepRealArmBoundaries(sSource, saExpectedBindings, moduleChecker):
    listProblems = moduleChecker.flistCheckRustSource(sSource)
    assert sorted(dictProblem["sName"] for dictProblem in listProblems) == saExpectedBindings
    assert all(dictProblem["sProblem"] == "unregistered binding prefix" for dictProblem in listProblems)


LIST_DOCKER_EXEC_READ_NOMINAL_EXAMPLES = [
    ('fn frecordObserve() -> ExecInspectResponse { todo!() }', True),
    ('fn ferrorObserve() -> ExecInspectResponse { todo!() }', False),
    ('fn fnUse(recordValue: ExecInspectResponse) {}', True),
    ('fn fnUse(errorValue: ExecInspectResponse) {}', False),
    ('fn frecordObserve() -> DockerExecSnapshot { todo!() }', True),
    ('fn ferrorObserve() -> DockerExecSnapshot { todo!() }', False),
    ('fn fnUse(recordValue: DockerExecSnapshot) {}', True),
    ('fn fnUse(errorValue: DockerExecSnapshot) {}', False),
    ('fn frecordObserve() -> DockerExecObservation { todo!() }', True),
    ('fn ferrorObserve() -> DockerExecObservation { todo!() }', False),
    ('fn fnUse(recordValue: DockerExecObservation) {}', True),
    ('fn fnUse(errorValue: DockerExecObservation) {}', False),
    ('fn ferrorObserve() -> DockerExecReadError { todo!() }', True),
    ('fn frecordObserve() -> DockerExecReadError { todo!() }', False),
    ('fn fnUse(errorValue: DockerExecReadError) {}', True),
    ('fn fnUse(recordValue: DockerExecReadError) {}', False),
]


def testDockerExecReadTypesKeepTheirExistingPrefixFamilies(moduleChecker):
    for sSource, bAccepted in LIST_DOCKER_EXEC_READ_NOMINAL_EXAMPLES:
        assert (moduleChecker.flistCheckRustSource(sSource) == []) is bAccepted, sSource


@pytest.mark.parametrize("saTokens,iExpectedClosingIndex", [(['<',
   '[',
   'u8',
   ';',
   '{',
   'if',
   '1',
   '<',
   '2',
   '{',
   '1',
   '}',
   'else',
   '{',
   '2',
   '}',
   '}',
   ']',
   ',',
   '(',
   ')',
   '>',
   ','],
  21),
 (['<',
   '[',
   'u8',
   ';',
   '{',
   'if',
   '3',
   '>',
   '2',
   '{',
   '1',
   '}',
   'else',
   '{',
   '2',
   '}',
   '}',
   ']',
   ',',
   '(',
   ')',
   '>',
   ','],
  21),
 (['<',
   'Option',
   '<',
   '(',
   'i32',
   ',',
   '[',
   'u8',
   ';',
   '{',
   'if',
   '1',
   '<',
   '2',
   '{',
   '1',
   '}',
   'else',
   '{',
   '2',
   '}',
   '}',
   ']',
   ')',
   '>',
   ',',
   '(',
   ')',
   '>',
   ','],
  28),
 (['<', '{', 'if', '1', '<', '2', '{', '1', '}', 'else', '{', '2', '}', '}', ',', 'i32', '>', ','],
  16)])
def testAngleMatchingKeepsConstGroupComparisonsOutOfGenericDepth(saTokens, iExpectedClosingIndex, moduleChecker):
    listTokens = [(sToken, 1) for sToken in saTokens]
    assert moduleChecker._fiFindMatching(listTokens, 0) == iExpectedClosingIndex


@pytest.mark.parametrize("saTokens", [['<',
  '[',
  'u8',
  ';',
  '{',
  'if',
  '1',
  '<',
  '2',
  '{',
  '1',
  '}',
  'else',
  '{',
  '2',
  '}',
  '}',
  ']',
  ',',
  '(',
  ')'],
 ['<',
  '[',
  'u8',
  ';',
  '{',
  'if',
  '3',
  '>',
  '2',
  '{',
  '1',
  '}',
  'else',
  '{',
  '2',
  '}',
  '}',
  ']',
  ',',
  '(',
  ')']])
def testUnclosedOuterGenericRefusesAfterABalancedConstGroup(saTokens, moduleChecker):
    listTokens = [(sToken, 1) for sToken in saTokens]
    with pytest.raises(ValueError, match="unclosed Rust delimiter"):
        moduleChecker._fiFindMatching(listTokens, 0)


@pytest.mark.parametrize("sSource,saExpectedBindings", [('async fn fnObserve() { let _: fn() -> Result<[u8; 1], ()> = tokio::select! { _ = '
  'std::future::pending::<()>() => || -> Result<[u8; { let iCount = 1; if iCount < 2 { 1 } else { '
  '2 } }], ()> { Ok([0u8; 1]) }, iValue = std::future::pending::<()>() => || -> Result<[u8; 1], '
  '()> { Ok([0u8; 1]) }, }; }',
  []),
 ('async fn fnObserve() { let _: fn() -> Result<[u8; 1], ()> = tokio::select! { _ = '
  'std::future::pending::<()>() => || -> Result<[u8; { let value = 1; if value < 2 { 1 } else { 2 '
  '} }], ()> { Ok([0u8; 1]) }, iValue = std::future::pending::<()>() => || -> Result<[u8; 1], ()> '
  '{ Ok([0u8; 1]) }, }; }',
  ['value']),
 ('async fn fnObserve() { let _: fn() -> Result<[u8; 1], ()> = tokio::select! { _ = '
  'std::future::pending::<()>() => || -> Result<[u8; { let iCount = 1; if iCount < 2 { 1 } else { '
  '2 } }], ()> { Ok([0u8; 1]) }, other = std::future::pending::<()>() => || -> Result<[u8; 1], ()> '
  '{ Ok([0u8; 1]) }, }; }',
  ['other']),
 ('async fn fnObserve() { let _: fn() -> Result<[u8; 1], ()> = tokio::select! { _ = '
  'std::future::pending::<()>() => || -> Result<[u8; { let value = 1; if value < 2 { 1 } else { 2 '
  '} }], ()> { Ok([0u8; 1]) }, other = std::future::pending::<()>() => || -> Result<[u8; 1], ()> { '
  'Ok([0u8; 1]) }, }; }',
  ['other', 'value'])])
def testConstGenericBodiesKeepTheirInnerAndFollowingBindingsVisible(sSource, saExpectedBindings, moduleChecker):
    listProblems = moduleChecker.flistCheckRustSource(sSource)
    assert sorted(dictProblem["sName"] for dictProblem in listProblems) == saExpectedBindings
    assert all(dictProblem["sProblem"] == "unregistered binding prefix" for dictProblem in listProblems)

LIST_CANONICAL_JOURNAL_OWNER_NOMINAL_EXAMPLES = [('fn frecordCreate() -> CanonicalJournalOwner { todo!() }', True),
 ('fn ferrorCreate() -> CanonicalJournalOwner { todo!() }', False),
 ('fn fnUse(recordValue: CanonicalJournalOwner) {}', True),
 ('fn fnUse(errorValue: CanonicalJournalOwner) {}', False),
 ('fn frecordObserve() -> StartedContainerEvidence { todo!() }', True),
 ('fn ferrorObserve() -> StartedContainerEvidence { todo!() }', False),
 ('fn fnUse(recordValue: StartedContainerEvidence) {}', True),
 ('fn fnUse(errorValue: StartedContainerEvidence) {}', False),
 ('fn frecordCreate() -> StartedContainerCommit { todo!() }', True),
 ('fn ferrorCreate() -> StartedContainerCommit { todo!() }', False),
 ('fn fnUse(recordValue: StartedContainerCommit) {}', True),
 ('fn fnUse(errorValue: StartedContainerCommit) {}', False),
 ('fn ferrorCreate() -> JournalOwnerError { todo!() }', True),
 ('fn frecordCreate() -> JournalOwnerError { todo!() }', False),
 ('fn fnUse(errorValue: JournalOwnerError) {}', True),
 ('fn fnUse(recordValue: JournalOwnerError) {}', False),
 ('fn ferrorCreate() -> JournalOwnerFailure { todo!() }', True),
 ('fn frecordCreate() -> JournalOwnerFailure { todo!() }', False),
 ('fn fnUse(errorValue: JournalOwnerFailure) {}', True),
 ('fn fnUse(recordValue: JournalOwnerFailure) {}', False)]


def testCanonicalJournalOwnerTypesKeepExistingNominalPrefixes(moduleChecker):
    for sSource, bAccepted in LIST_CANONICAL_JOURNAL_OWNER_NOMINAL_EXAMPLES:
        assert (moduleChecker.flistCheckRustSource(sSource) == []) is bAccepted, sSource

@pytest.mark.parametrize("sSource,bExpected", [
    ('fn frecordRead() -> FreshStartupRootCustody { todo!() }', True),
    ('fn ferrorRead() -> FreshStartupRootCustody { todo!() }', False),
    ('fn fnUse(recordValue: FreshStartupRootCustody) {}', True),
    ('fn fnUse(errorValue: FreshStartupRootCustody) {}', False),
    ('fn frecordRead() -> NativeFreshStartupApplication { todo!() }', True),
    ('fn ferrorRead() -> NativeFreshStartupApplication { todo!() }', False),
    ('fn fnUse(recordValue: NativeFreshStartupApplication) {}', True),
    ('fn fnUse(errorValue: NativeFreshStartupApplication) {}', False),
    ('fn frecordRead() -> NativeFreshHandoff { todo!() }', True),
    ('fn ferrorRead() -> NativeFreshHandoff { todo!() }', False),
    ('fn fnUse(recordValue: NativeFreshHandoff) {}', True),
    ('fn fnUse(errorValue: NativeFreshHandoff) {}', False),
    ('fn frecordRead() -> JournalResourceExclusion { todo!() }', True),
    ('fn ffileRead() -> JournalResourceExclusion { todo!() }', False),
    ('fn fnUse(optionalrecordValue: Option<JournalResourceExclusion>) {}', True),
    ('fn fnUse(optionalfileValue: Option<JournalResourceExclusion>) {}', False),
    ('fn ferrorRead() -> NativeFreshStartupFailure { todo!() }', True),
    ('fn frecordRead() -> NativeFreshStartupFailure { todo!() }', False),
    ('fn fnUse(errorValue: NativeFreshStartupFailure) {}', True),
    ('fn fnUse(recordValue: NativeFreshStartupFailure) {}', False),
])
def testFreshStartupPhysicalCustodyTypesKeepTheirExistingPrefixFamilies(moduleChecker, sSource, bExpected):
    assert (moduleChecker.flistCheckRustSource(sSource) == []) is bExpected, sSource


@pytest.mark.parametrize("sSource,bExpected", [
    ("fn frecordRead() -> FreshHostRootSelection { todo!() }", True),
    ("fn ferrorRead() -> FreshHostRootSelection { todo!() }", False),
    ("fn fnUse(recordValue: FreshHostRootSelection) {}", True),
    ("fn fnUse(errorValue: FreshHostRootSelection) {}", False),
    ("fn frecordRead() -> NativeCandidateService { todo!() }", True),
    ("fn ferrorRead() -> NativeCandidateService { todo!() }", False),
    ("fn fnUse(recordValue: NativeCandidateService) {}", True),
    ("fn fnUse(errorValue: NativeCandidateService) {}", False),
])
def testExplicitFreshHostTypesUseExistingRecordFamily(moduleChecker, sSource, bExpected):
    assert (moduleChecker.flistCheckRustSource(sSource) == []) is bExpected, sSource
