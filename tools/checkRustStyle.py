#!/usr/bin/env python3
"""Check house-style bindings and explicit Rust types without compiling code.

This bounded lexer inspects source declarations, not inferred expression types.
Unparsed lexical forms and unknown explicit type families fail closed. Foreign
trait method names are exempt only in the corresponding trait implementation.
The independently maintained vocabulary and adversarial examples live in
``tests/testRustStyleInvariants.py``. Third-party vendor/target trees are excluded.
"""

import argparse
import json
import pathlib
import re
import sys

DICT_RUST_TYPE_FAMILIES = {
    "b": {"bool"},
    "i": {"i8", "i16", "i32", "i64", "i128", "isize", "u8", "u16", "u32", "u64", "u128", "usize", "JournalInteger", "TruthInteger", "LeaseGeneration"},
    "f": {"f32"}, "d": {"f64"},
    "s": {"str", "String", "PythonString", "OsStr", "OsString", "CString", "TruthString", "ResourceName",
        "BootstrapLaunchCapability"},
    "json": {"DecodedJournalValue", "Value", "TruthValue"},
    "dict": {"DecodedJournalObject", "HashMap", "BTreeMap", "Map", "TruthObject", "RuntimeOwnershipRegistry",
        "BrowserBootstrapStore"},
    "list": {"Vec", "VecDeque"}, "set": {"HashSet", "BTreeSet"},
    "record": {"RecordState", "JournalCommitIntent", "HolderUpdate", "HolderField", "JournalRecord", "JournalRecordField", "JournalDecision", "DecodedCloneFrame", "WireBudget", "PendingValue", "PureJournalTransition", "PureJournalTransitionResult", "CanonicalFrame", "KnownOperationKind", "TestAxes", "LiteralValue", "QuietViewRequest", "QuietViewReply",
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
        "AutomaticReadCompletion",
        "PreparedJournalSnapshot", "OwnershipRegistryRecord", "OwnershipSnapshot", "JournalSessionVersion", "LoadedSessionJournal", "JournalSession",
        "ReservationDaemonObservation", "FailedStartPhysicalSettlement", "CanonicalFailedStartSettlement",
        "CanonicalStartCancellation",
        "StartedContainerEvidence", "StartedContainerCommit", "AdmittedStartLaunch", "StartPollObservation",
        "DockerRuntime", "StartFailure", "StartRetryObservation", "DockerStartRefusal", "StartDetail",
        "StartResultState", "StartProgress", "StartCancelOutcome", "StartCancelObservation", "StartCancelState", "Waker",
        "BrowserStartCancelWait", "BrowserStartCancelReport", "Condvar",
        "BrowserContainerRead", "DownloadDecision", "HubSlot", "NameLock", "LaunchPosture", "DisposableLimits", "SavedDownload", "RemovalReport", "SupervisionLog", "ProcessRow", "ProcessTable", "SessionKnowledge", "AwakeProcess", "NoticeLevel", "ContainerNotices", "ResearcherNotices", "ContainerSpecification", "DisposableTask", "TemporaryFile", "MountHost", "BindingPlace", "BindingRefusal", "RecordUse", "SetAsideRefusal", "BindingFile", "RecordFolder", "MigrationJournal", "LayoutScope", "LayoutRefusal", "StoredLayout", "LayoutFolder", "ArchiveRecord", "LevelOneFacts", "LevelTwoFacts", "LevelEvidence", "ArchivedDeposit", "DepositAnswer", "HostEvidence", "RerunFacts", "CheckerAnswer", "RecordFacts", "ReportFacts", "LabelEvidence", "RequirementRule", "RerunWatch", "RemoteChecks", "GitDouble", "LockAnswers", "StampFacts", "LayerKind", "LayerEntry", "ImageLayer", "RebuildLock", "LimitChange", "HostConfig",
        "ReadinessReport", "ReadinessProbe", "ReadinessDetails",
        "DesiredContainerLimits", "PipelineRun", "PipelineObservation", "DurableWork",
        "BrowserLane", "BrowserActivity", "BrowserConnection", "BrowserSocketTask", "StartReservation", "LiveStartReservation",
        "AgentActivity", "AdmittedAgentRequest",
        "ReleaseActivity", "BrowserReleaseObservation",
        "ConfinedReadStage", "ConfinedReadCompletion", "ConfinedReadSource", "IntendedReadRoot", "ConfinedReadStream", "ConfinedLeafRead", "IntendedReadFixture",
        "BootstrapCapabilityState", "BootstrapIssuedSession", "BrowserBootstrapCapability", "BrowserBootstrapEngine",
        "Instant", "NativeBrowserSession", "BrowserSessionExpiry", "QuitAdmissionGate", "Receiver", "Response",
        "Router", "Sender", "TcpListener", "TcpStream",
        "NativeBootstrapApplication", "Runtime", "Signal", "SocketAddr",
        "JournalJsonText", "RequestJsonEncoding", "Metadata", "ResourceAcquisitionStage",
        "AcquisitionRootIdentity", "ClaimLifecycleRoot", "AcquiredResourceSnapshot", "OwnedChildIdentityState", "OwnedChildCaptureLimits",
        "HostChildWait", "OwnedChildTiming", "OwnedChildRequest", "OwnedChildCancellation", "OwnedChildCloseState",
        "OwnedChildStopReason", "OwnedChildIoStage", "OwnedChildCapture", "OwnedChildReceipt", "StartLaunchOutcome",
        "OwnedChildLaunch", "OwnedChild", "ReservedStartTask", "OwnedChildPipe", "OwnedChildObservation",
        "ReservedStartControl", "ReservedStartLaunchControl",
        "OwnedChildPoll", "OwnedChildSignal", "OwnedChildTestGuard", "Duration", "SystemTime",
        "Notify", "AtomicBool", "Docker", "DockerDaemonStatus",
        "ContainerInspectResponse", "ContainerState", "DockerContainerSnapshot", "DockerContainerObservation",
        "ContainerMemoryStore", "ContainerMemorySampler", "ExitedMemoryEvidence",
        "CgroupMemorySample",
        "MemoryIncident", "MemoryBaseline", "MemoryMeasurement", "MemoryHistory",
        "MemoryReport", "ReportedMemoryIncident",
        "OutputStream", "OutputLineBuffer", "CommandTiming",
        "FilesystemUsage", "DiskReport",
        "MonitorReport",
        "PendingContainerReads", "PendingContainerRead",
        "ClaimProjectMode", "ClaimContainerResolution", "ClaimTargetObservation",
        "ExecInspectResponse", "DockerExecSnapshot", "DockerExecObservation",
        "CanonicalJournalOwner", "FreshStartupRootCustody", "NativeFreshStartupApplication",
        "NativeFreshHandoff", "JournalResourceExclusion",
        "FreshHostRootSelection", "NativeCandidateService"},
    "identity": {"OperationIdentity", "JournalHolderIdentity", "ResourceId", "LeaseIdentity", "BrowserSessionIdentity", "OwnershipIdentity",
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
        "ClaimCoordinatorRetryError", "ClaimLifecycleLockError", "NameLockError", "ImageTrustError",
        "OwnedChildSpawnFailure", "OwnedChildIoIssue", "DockerDaemonError", "DockerContainerReadError", "DockerContainerReloadError", "DockerExecReadError",
        "CgroupMemoryError",
        "MemoryReadFailure",
        "FilesystemReadError",
        "StatisticsReadError",
        "ReadinessProbeError",
        "ClaimTargetChange",
        "JournalOwnerError", "JournalOwnerFailure", "NativeFreshStartupFailure"},
    "formatter": {"Formatter"}, "serializer": {"Serializer"},
    "deserializer": {"Deserializer"}, "access": {"SeqAccess", "MapAccess"},
    "path": {"Path", "PathBuf"}, "file": {"File", "Stdin", "Stdout", "Stderr",
        "ChildStdout", "ChildStdin", "ChildStderr", "OwnedFd"},
    "iter": {"Iterator", "IntoIter", "Iter", "IterMut"},
    "process": {"Child", "Command", "ExitStatus"},
    "task": {"JoinHandle"}, "lock": {"Mutex", "MutexGuard", "RwLock", "OnceLock"},
}
SET_RUST_VARIABLE_PREFIXES = set(DICT_RUST_TYPE_FAMILIES) | {
    "t", "ba", "ia", "fa", "da", "sa", "ta", "result", "optional", "future", "generic",
}
DICT_FOREIGN_METHODS = {
    "Clone": {"clone", "clone_from"}, "Drop": {"drop"},
    "Debug": {"fmt"}, "Display": {"fmt"}, "Default": {"default"},
    "PartialEq": {"eq", "ne"}, "Eq": set(), "PartialOrd": {"partial_cmp"},
    "Ord": {"cmp"}, "Hash": {"hash"}, "Deref": {"deref"},
    "DerefMut": {"deref_mut"}, "From": {"from"}, "TryFrom": {"try_from"},
    "FromIterator": {"from_iter"}, "Iterator": {"next", "size_hint"},
    "IntoIterator": {"into_iter"}, "Serialize": {"serialize"},
    "Deserialize": {"deserialize"},
    "Write": {"write", "flush", "write_all", "write_fmt", "write_vectored", "is_write_vectored"},
    "Visitor": {"expecting", "visit_seq", "visit_map", "visit_bool", "visit_i64", "visit_u64", "visit_f64", "visit_str", "visit_string", "visit_none", "visit_some", "visit_unit"},
}
SET_PATTERN_WORDS = {"mut", "ref", "self", "Self", "true", "false", "const", "in", "pub", "crate", "super", "box"}
_RE_IDENTIFIER = re.compile(r"[^\W\d]\w*", re.UNICODE)


def _fiSkipQuoted(sSource, iStart, sDelimiter):
    iPosition = iStart + 1
    while iPosition < len(sSource):
        if sSource[iPosition] == "\\":
            iPosition += 2
        elif sSource[iPosition] == sDelimiter:
            return iPosition + 1
        else:
            iPosition += 1
    raise ValueError("unterminated Rust quoted literal")


def flistTokenizeRust(sSource):
    """Return spelling/line pairs, rejecting lexical input we cannot inspect."""
    listTokens = []
    iPosition = 0
    iLine = 1
    while iPosition < len(sSource):
        iStart = iPosition
        if sSource[iPosition].isspace():
            iPosition += 1
        elif sSource.startswith("//", iPosition):
            iPosition = sSource.find("\n", iPosition)
            if iPosition < 0:
                iPosition = len(sSource)
        elif sSource.startswith("/*", iPosition):
            iDepth = 1
            iPosition += 2
            while iPosition < len(sSource) and iDepth:
                if sSource.startswith("/*", iPosition):
                    iDepth += 1
                    iPosition += 2
                elif sSource.startswith("*/", iPosition):
                    iDepth -= 1
                    iPosition += 2
                else:
                    iPosition += 1
            if iDepth:
                raise ValueError("unterminated nested Rust comment")
        else:
            matchRaw = re.match(r'(?:br|r)(#*)"', sSource[iPosition:])
            if matchRaw:
                sEnd = '"' + matchRaw.group(1)
                iEnd = sSource.find(sEnd, iPosition + len(matchRaw.group(0)))
                if iEnd < 0:
                    raise ValueError("unterminated raw Rust string")
                iPosition = iEnd + len(sEnd)
                listTokens.append(("<literal>", iLine))
            elif sSource[iPosition] == '"':
                iPosition = _fiSkipQuoted(sSource, iPosition, '"')
                listTokens.append(("<literal>", iLine))
            elif sSource[iPosition] == "'":
                matchLifetime = re.match(r"'[A-Za-z_]\w*(?!')", sSource[iPosition:])
                if matchLifetime and not sSource.startswith(matchLifetime.group(0) + "'", iPosition):
                    iPosition += len(matchLifetime.group(0))
                    listTokens.append((sSource[iStart:iPosition], iLine))
                else:
                    iPosition = _fiSkipQuoted(sSource, iPosition, "'")
                    listTokens.append(("<literal>", iLine))
            else:
                matchIdentifier = _RE_IDENTIFIER.match(sSource, iPosition)
                matchNumber = re.match(r"\d[\w.]*", sSource[iPosition:])
                if matchIdentifier or matchNumber:
                    sToken = (matchIdentifier or matchNumber).group(0)
                    iPosition += len(sToken)
                elif sSource[iPosition:iPosition + 2] in {"::", "->", "=>", "..", "||", "&&"}:
                    sToken = sSource[iPosition:iPosition + 2]
                    iPosition += 2
                elif sSource[iPosition] in "{}[]()<>,:;=.+-*/%!&|?@#$^~":
                    sToken = sSource[iPosition]
                    iPosition += 1
                else:
                    raise ValueError(f"unrecognized Rust source character at line {iLine}")
                listTokens.append((sToken, iLine))
        iLine += sSource[iStart:iPosition].count("\n")
    return listTokens


def _fiFindMatching(listTokens, iStart):
    dictEnds = {"(": ")", "[": "]", "{": "}", "<": ">"}
    sOpening = listTokens[iStart][0]
    sEnd = dictEnds[sOpening]
    iDepth = 1
    iPosition = iStart + 1
    while iPosition < len(listTokens):
        sToken = listTokens[iPosition][0]
        if sOpening == "<" and sToken in {"(", "[", "{"}:
            iPosition = _fiFindMatching(listTokens, iPosition) + 1
            continue
        if sToken == sOpening:
            iDepth += 1
        elif sToken == sEnd:
            iDepth -= 1
            if not iDepth:
                return iPosition
        iPosition += 1
    raise ValueError(f"unclosed Rust delimiter at line {listTokens[iStart][1]}")


def _fnRequireBalancedDelimiters(listTokens):
    listPending = []
    dictEnds = {"(": ")", "[": "]", "{": "}"}
    for sToken, iLine in listTokens:
        if sToken in dictEnds:
            listPending.append((dictEnds[sToken], iLine))
        elif sToken in {")", "]", "}"}:
            if not listPending or listPending.pop()[0] != sToken:
                raise ValueError(f"unmatched Rust delimiter at line {iLine}")
    if listPending:
        raise ValueError(f"unclosed Rust delimiter at line {listPending[-1][1]}")


def _flistSplitTop(listTokens, sSeparator):
    listParts = []
    iStart = 0
    iDepth = 0
    for iPosition, (sToken, _) in enumerate(listTokens):
        if sToken in {"(", "[", "{", "<"}:
            iDepth += 1
        elif sToken in {")", "]", "}", ">"}:
            iDepth -= 1
        elif sToken == sSeparator and iDepth == 0:
            listParts.append(listTokens[iStart:iPosition])
            iStart = iPosition + 1
    return listParts + [listTokens[iStart:]]


def _fsReadPrefix(sName, bFunction=False):
    sName = sName.lstrip("_")
    if bFunction:
        if not sName.startswith("f"):
            return ""
        sName = sName[1:]
    if sName.startswith("optional"):
        sInner = _fsReadPrefix(sName[len("optional"):])
        return "optional" + sInner if sInner else ""
    if not bFunction and sName.startswith("f"):
        sInner = _fsReadPrefix(sName, True)
        if sInner:
            return "f" + sInner
    setPrefixes = SET_RUST_VARIABLE_PREFIXES | ({"n", "fn"} if bFunction else set())
    for sPrefix in sorted(setPrefixes, key=len, reverse=True):
        if not bFunction and sName == sPrefix:
            return sPrefix
        if sName.startswith(sPrefix) and len(sName) > len(sPrefix):
            sNext = sName[len(sPrefix)]
            if sNext.isupper() or sNext == "_":
                return sPrefix
    return ""


def _flistStripCallableBorrows(listType):
    while listType and listType[0][0] == "&":
        listType = listType[1:]
        if listType and listType[0][0].startswith("'"):
            listType = listType[1:]
        if listType and listType[0][0] == "mut":
            listType = listType[1:]
    return listType


def _fbIsWholeCallableType(listType, sSelfType="", dictGenericTypes=None):
    listType = _flistStripCallableBorrows(listType)
    if not listType:
        return False
    if listType[0][0] in {"impl", "fn"}:
        return bool(_fsetReadCallablePrefixes(listType, sSelfType, dictGenericTypes))
    if listType[0][0] in {"(", "["}:
        if _fiFindMatching(listType, 0) != len(listType) - 1:
            return False
        bTuple = listType[0][0] == "("
        listParts = _flistSplitTop(listType[1:-1], "," if bTuple else ";")
        if bTuple:
            if listParts == [[]]:
                return True
            bTrailingComma = not listParts[-1]
            if bTrailingComma:
                listParts.pop()
            return (bTrailingComma or len(listParts) > 1) and all(
                listPart and _fbIsWholeCallableType(listPart, sSelfType, dictGenericTypes) for listPart in listParts)
        return (1 <= len(listParts) <= 2
                and _fbIsWholeCallableType(listParts[0], sSelfType, dictGenericTypes)
                and (len(listParts) == 1 or len(listParts[1]) == 1
                     and re.fullmatch(r"[0-9]+", listParts[1][0][0]) is not None))
    if not _RE_IDENTIFIER.fullmatch(listType[0][0]):
        return False
    iPosition = 1
    while iPosition + 1 < len(listType) and listType[iPosition][0] == "::" and _RE_IDENTIFIER.fullmatch(listType[iPosition + 1][0]):
        iPosition += 2
    sBase = listType[iPosition - 1][0]
    dictArgumentCounts = {"Option": 1, "Result": 2, "Arc": 1, "Box": 1, "Vec": 1,
        "VecDeque": 1, "HashMap": 2, "BTreeMap": 2, "Map": 2, "HashSet": 1,
        "BTreeSet": 1, "Mutex": 1, "RwLock": 1, "JoinHandle": 1, "Iter": 1,
        "IterMut": 1, "IntoIter": 1}
    if iPosition == len(listType):
        return sBase not in dictArgumentCounts and bool(_fsetTypePrefixes(listType, sSelfType, False, dictGenericTypes))
    if sBase not in dictArgumentCounts or listType[iPosition][0] != "<" or _fiFindMatching(listType, iPosition) != len(listType) - 1:
        return False
    listArguments = _flistSplitTop(listType[iPosition + 1:-1], ",")
    if not listArguments[-1]:
        listArguments.pop()
    return (len(listArguments) == dictArgumentCounts[sBase]
            and all(listArgument and _fbIsWholeCallableType(listArgument, sSelfType, dictGenericTypes) for listArgument in listArguments)
            and bool(_fsetTypePrefixes(listType, sSelfType, False, dictGenericTypes)))


def _fsetReadCallablePrefixes(listType, sSelfType="", dictGenericTypes=None):
    listType = _flistStripCallableBorrows(listType)
    if [sToken for sToken, _ in listType[:2]] == ["impl", "Fn"]:
        iOpening = 2
    elif listType and listType[0][0] == "fn":
        iOpening = 1
    else:
        return set()
    if iOpening >= len(listType) or listType[iOpening][0] != "(":
        return set()
    iClosing = _fiFindMatching(listType, iOpening)
    listArguments = _flistSplitTop(listType[iOpening + 1:iClosing], ",")
    if listArguments == [[]]:
        listArguments = []
    elif not listArguments[-1]:
        listArguments.pop()
    if any(not listArgument or not _fbIsWholeCallableType(listArgument, sSelfType, dictGenericTypes) for listArgument in listArguments):
        return set()
    listTail = listType[iClosing + 1:]
    if not listTail:
        listReturn = []
    elif listTail[0][0] == "->" and _fbIsWholeCallableType(listTail[1:], sSelfType, dictGenericTypes):
        listReturn = listTail[1:]
    else:
        return set()
    listReturn = [(dictGenericTypes.get(sToken, sToken) if dictGenericTypes else sToken, iLine)
                  for sToken, iLine in listReturn]
    return {"f" + sPrefix for sPrefix in _fsetTypePrefixes(listReturn, sSelfType, True, dictGenericTypes)}


def _fsetTypePrefixes(listType, sSelfType="", bFunctionReturn=False, dictGenericTypes=None):
    listNames = [sToken for sToken, _ in listType if sToken not in {"&", "mut", "const"} and not sToken.startswith("'")]
    if not listNames or listNames == ["(", ")"]:
        return {"n"}
    if listNames[0] == "impl" and (listNames[1:2] == ["Fn"] or next(
            (sToken for sToken in listNames[1:] if sToken in {"(", "<", "->"}), "") in {"(", "->"}):
        setCallablePrefixes = _fsetReadCallablePrefixes(listType, sSelfType, dictGenericTypes)
        return {"fn"} if bFunctionReturn and setCallablePrefixes else setCallablePrefixes
    if listNames[0] == "(":
        return {"t"}
    if listNames[0] == "[":
        listInner = listNames[1:]
        listElement = _flistSplitTop([(sValue, 0) for sValue in listInner[:-1]], ";")[0]
        return _fsetArrayPrefixes(listElement, sSelfType)
    if listNames[0] == "fn":
        iArrow = next((iIndex for iIndex, sValue in enumerate(listNames) if sValue == "->"), len(listNames))
        listReturn = [(sValue, 0) for sValue in listNames[iArrow + 1:]]
        return {"f" + sValue for sValue in _fsetTypePrefixes(listReturn, sSelfType, True)}
    iAngle = next((iIndex for iIndex, sValue in enumerate(listNames) if sValue == "<"), len(listNames))
    sBase = listNames[iAngle - 1]
    if dictGenericTypes and sBase in dictGenericTypes:
        sBase = dictGenericTypes[sBase]
    if sBase == "Self":
        sBase = sSelfType
    if sBase in {"Result", "Option", "Arc", "Box"} and iAngle < len(listNames):
        if sBase == "Result" and not bFunctionReturn:
            return {"result"}
        listInner = [(sValue, 0) for sValue in listNames[iAngle + 1:-1]]
        setInner = _fsetTypePrefixes(
            _flistSplitTop(listInner, ",")[0], sSelfType, bFunctionReturn)
        if sBase == "Result":
            return setInner
        if sBase == "Option":
            return {"optional" + sValue for sValue in setInner}
        return setInner
    if sBase == "Vec":
        return _fsetArrayPrefixes(
            [(sValue, 0) for sValue in listNames[iAngle + 1:-1]], sSelfType)
    if sBase == "Future" or "Future" in listNames:
        return {"future"}
    if sBase == "impl" or "Iterator" in listNames:
        return {"iter"} if "Iterator" in listNames else set()
    if len(sBase) == 1 and sBase.isupper():
        return {"generic"}
    return {sPrefix for sPrefix, setTypes in DICT_RUST_TYPE_FAMILIES.items() if sBase in setTypes}


def _fsetArrayPrefixes(listElement, sSelfType):
    setPrefixes = {"list"}
    dictArrayPrefixes = {"i": "ia", "f": "fa", "d": "da", "s": "sa", "t": "ta"}
    for sPrefix in _fsetTypePrefixes(listElement, sSelfType):
        if sPrefix in dictArrayPrefixes:
            setPrefixes.add(dictArrayPrefixes[sPrefix])
    if [sValue for sValue, _ in listElement] == ["u8"]:
        setPrefixes.add("ba")
    return setPrefixes


def _flistPatternNames(listPattern):
    listBindings = []
    for iPosition, (sToken, iLine) in enumerate(listPattern):
        if sToken == "if":
            break
        if not _RE_IDENTIFIER.fullmatch(sToken) or sToken in SET_PATTERN_WORDS or sToken.isupper():
            continue
        sPrior = listPattern[iPosition - 1][0] if iPosition else ""
        sNext = listPattern[iPosition + 1][0] if iPosition + 1 < len(listPattern) else ""
        if sToken[0].isupper() or sPrior == "::" or sNext in {"::", ":"}:
            continue
        listBindings.append((sToken, iLine))
    return listBindings


def _fnCheckBinding(listProblems, sName, iLine, listType=(), sSelfType="", dictGenericTypes=None):
    if sName in {"_", "self"} or sName.isupper():
        return
    sPrefix = _fsReadPrefix(sName)
    if not sPrefix:
        listProblems.append({"iLine": iLine, "sName": sName, "sProblem": "unregistered binding prefix"})
    if listType:
        setExpected = _fsetTypePrefixes(listType, sSelfType, False, dictGenericTypes)
        if not setExpected:
            listProblems.append({"iLine": iLine, "sName": sName, "sProblem": "unclassified explicit Rust type"})
        elif sPrefix not in setExpected:
            listProblems.append({"iLine": iLine, "sName": sName, "sProblem": "binding prefix disagrees with explicit type"})


def _flistImplementationScopes(listTokens):
    listScopes = []
    for iPosition, (sToken, _) in enumerate(listTokens):
        if sToken != "impl":
            continue
        iStart = iPosition + 1
        if listTokens[iStart][0] == "<":
            iStart = _fiFindMatching(listTokens, iStart) + 1
        iBrace = next((iIndex for iIndex in range(iStart, len(listTokens)) if listTokens[iIndex][0] in {"{", ";"}), None)
        if iBrace is None or listTokens[iBrace][0] != "{":
            continue
        listHeader = [sValue for sValue, _ in listTokens[iStart:iBrace]]
        if "for" in listHeader:
            iFor = listHeader.index("for")
            listTrait = listHeader[:iFor]
            iGeneric = listTrait.index("<") if "<" in listTrait else len(listTrait)
            sTrait = next((sValue for sValue in reversed(listTrait[:iGeneric]) if _RE_IDENTIFIER.fullmatch(sValue)), "")
            sType = next((sValue for sValue in listHeader[iFor + 1:] if _RE_IDENTIFIER.fullmatch(sValue)), "")
        else:
            sTrait = ""
            sType = next((sValue for sValue in listHeader if _RE_IDENTIFIER.fullmatch(sValue)), "")
        listScopes.append((iBrace, _fiFindMatching(listTokens, iBrace), sTrait, sType,
                           tuple(listTrait[:iGeneric]) if "for" in listHeader else ()))
    return listScopes


def _fbShadowsStandardErrorCrate(listTokens):
    for iIndex, (sToken, _) in enumerate(listTokens[:-1]):
        if sToken != "extern" or listTokens[iIndex + 1][0] != "crate":
            continue
        iEnd = next((iCursor for iCursor in range(iIndex + 2, len(listTokens))
                     if listTokens[iCursor][0] == ";"), len(listTokens))
        if iEnd == len(listTokens):
            return True
        saDeclaration = [sValue for sValue, _ in listTokens[iIndex + 2:iEnd]]
        if (saDeclaration[-2:] == ["as", "std"]
                or saDeclaration[-4:] == ["as", "r", "#", "std"]):
            return True
    return False


def _fnCheckFunction(listProblems, listTokens, iPosition, listScopes, setLocalTraits):
    sName, iLine = listTokens[iPosition + 1]
    iOpen = iPosition + 2
    if listTokens[iOpen][0] == "<":
        iOpen = _fiFindMatching(listTokens, iOpen) + 1
    if listTokens[iOpen][0] != "(":
        raise ValueError(f"unparsed Rust function signature at line {iLine}")
    iClose = _fiFindMatching(listTokens, iOpen)
    tScope = next((tScopeFound for tScopeFound in reversed(listScopes) if tScopeFound[0] < iPosition < tScopeFound[1]), (0, 0, "", "", ()))
    sTrait, sSelfType = tScope[2:4]
    bForeign = sTrait not in setLocalTraits and sName in DICT_FOREIGN_METHODS.get(sTrait, set())
    if sName == "source" and tScope[4] == ("::", "std", "::", "error", "::", "Error"):
        bForeign = not _fbShadowsStandardErrorCrate(listTokens)
    sPrefix = _fsReadPrefix(sName, True)
    iBody = next((iIndex for iIndex in range(iClose + 1, len(listTokens)) if listTokens[iIndex][0] in {"{", ";"}), iClose + 1)
    dictGenericTypes = _fdictReadGenericBounds(listTokens[iPosition:iBody])
    if sName != "main" and not bForeign and not sPrefix:
        listProblems.append({"iLine": iLine, "sName": sName, "sProblem": "unregistered function prefix"})
    for listParameter in _flistSplitTop(listTokens[iOpen + 1:iClose], ","):
        _fnCheckPattern(listProblems, listParameter, sSelfType, dictGenericTypes)
    iEnd = next((iIndex for iIndex in range(iClose + 1, len(listTokens)) if listTokens[iIndex][0] in {"{", ";", "where"}), iClose + 1)
    listReturn = listTokens[iClose + 2:iEnd] if iClose + 1 < len(listTokens) and listTokens[iClose + 1][0] == "->" else []
    if not bForeign and sName != "main":
        setExpected = _fsetTypePrefixes(listReturn, sSelfType, True, dictGenericTypes)
        if not setExpected or sPrefix not in setExpected:
            listProblems.append({"iLine": iLine, "sName": sName, "sProblem": "function prefix disagrees with explicit return type"})


def _fdictReadGenericBounds(listHeader):
    dictTypes = {}
    for iPosition, (sName, _) in enumerate(listHeader[:-2]):
        if not (len(sName) == 1 and sName.isupper() and listHeader[iPosition + 1][0] == ":"):
            continue
        listBound = []
        for sToken, _ in listHeader[iPosition + 2:]:
            if sToken in {"(", "<", ">", ",", "+", "where", "{"}:
                break
            if _RE_IDENTIFIER.fullmatch(sToken):
                listBound.append(sToken)
        if listBound and any(listBound[-1] in setTypes for setTypes in DICT_RUST_TYPE_FAMILIES.values()):
            dictTypes[sName] = listBound[-1]
    return dictTypes


def _fnCheckPattern(listProblems, listPattern, sSelfType="", dictGenericTypes=None):
    listParts = _flistSplitTop(listPattern, ":")
    listType = listParts[1] if len(listParts) == 2 else []
    listPattern = listParts[0]
    if listType and listPattern and listPattern[0][0] == "(" and listType[0][0] == "(":
        listPatterns = _flistSplitTop(listPattern[1:-1], ",")
        listTypes = _flistSplitTop(listType[1:-1], ",")
        if len(listPatterns) != len(listTypes):
            raise ValueError("typed tuple pattern arity cannot be classified")
        for listChild, listChildType in zip(listPatterns, listTypes):
            _fnCheckPattern(listProblems, listChild + [(":", 0)] + listChildType,
                            sSelfType, dictGenericTypes)
        return
    listNames = _flistPatternNames(listPattern)
    if listType and len(listNames) > 1:
        raise ValueError("unsupported typed destructuring pattern")
    for sName, iLine in listNames:
        _fnCheckBinding(listProblems, sName, iLine, listType, sSelfType, dictGenericTypes)


def _fnCheckNamedFields(listProblems, listTokens, iStart):
    iEnd = _fiFindMatching(listTokens, iStart)
    for listField in _flistSplitTop(listTokens[iStart + 1:iEnd], ","):
        while len(listField) > 1 and listField[0][0] == "#" and listField[1][0] == "[":
            listField = listField[_fiFindMatching(listField, 1) + 1:]
        if listField and listField[0][0] == "pub":
            listField = listField[1:]
            if listField and listField[0][0] == "(":
                listField = listField[_fiFindMatching(listField, 0) + 1:]
        listParts = _flistSplitTop(listField, ":")
        if len(listParts) == 2 and len(listParts[0]) == 1:
            sName, iLine = listParts[0][0]
            _fnCheckBinding(listProblems, sName, iLine, listParts[1])


def _fnCheckTypeFields(listProblems, listTokens, iPosition):
    sKind = listTokens[iPosition][0]
    iBrace = next((iIndex for iIndex in range(iPosition + 1, len(listTokens)) if listTokens[iIndex][0] in {"{", ";", "("}), None)
    if iBrace is None or listTokens[iBrace][0] != "{":
        return
    if sKind == "struct":
        _fnCheckNamedFields(listProblems, listTokens, iBrace)
    else:
        iEnd = _fiFindMatching(listTokens, iBrace)
        for listVariant in _flistSplitTop(listTokens[iBrace + 1:iEnd], ","):
            iFields = next((iIndex for iIndex, (sValue, _) in enumerate(listVariant) if sValue == "{"), None)
            if iFields is not None:
                _fnCheckNamedFields(listProblems, listVariant, iFields)


def _fiFindSelectGenericEnd(listTokens, iStart, iLimit):
    """Skip type arguments only after a known generic or return-type opener."""
    iDepth = 1
    iPosition = iStart + 1
    while iPosition < iLimit:
        sToken = listTokens[iPosition][0]
        if sToken in {"(", "[", "{"}:
            iPosition = _fiFindMatching(listTokens, iPosition) + 1
            continue
        if sToken == "<":
            iDepth += 1
        elif sToken == ">":
            iDepth -= 1
            if not iDepth:
                return iPosition + 1
        iPosition += 1
    raise ValueError("unclosed select-handler generic arguments")


def _fiFindSelectHandlerEnd(listTokens, iStart, iLimit):
    """Find an arm comma outside groups, closure parameters and known types."""
    iPosition = iStart
    bReturnType = False
    while iPosition < iLimit:
        sToken = listTokens[iPosition][0]
        sPrior = listTokens[iPosition - 1][0] if iPosition else ""
        bClosure = iPosition == iStart or sPrior in {"move", "async", "return", "=", "|", "||"}
        if sToken in {"|", "||"} and bClosure:
            if sToken == "|":
                iPosition += 1
                while iPosition < iLimit and listTokens[iPosition][0] != "|":
                    if listTokens[iPosition][0] in {"(", "[", "{"}:
                        iPosition = _fiFindMatching(listTokens, iPosition) + 1
                    else:
                        iPosition += 1
                if iPosition == iLimit:
                    raise ValueError("unclosed select-handler closure parameters")
            iPosition += 1
            if iPosition < iLimit and listTokens[iPosition][0] == "->":
                bReturnType = True
                iPosition += 1
            continue
        if sToken == "<" and (bReturnType or sPrior == "::"):
            iPosition = _fiFindSelectGenericEnd(listTokens, iPosition, iLimit)
        elif sToken in {"(", "[", "{"}:
            iEnd = _fiFindMatching(listTokens, iPosition) + 1
            if sToken == "{":
                bReturnType = False
                if iPosition == iStart and iEnd < iLimit and listTokens[iEnd][0] not in {
                        ".", "?", "(", "[", "as", "+", "-", "*", "/", "%", "&", "|", "^", "&&", "||", "<", ">", "=", "!"}:
                    return iEnd
            iPosition = iEnd
        elif sToken == ",":
            if bReturnType:
                raise ValueError("unparsed select-handler closure return type")
            return iPosition
        else:
            iPosition += 1
    if bReturnType:
        raise ValueError("select-handler closure return type has no body")
    return iPosition


def _fdictReadSelectPatterns(listTokens):
    """Index select-arm targets while the ordinary token walk checks their bodies."""
    dictPatterns = {}
    for iMacro, (sToken, _) in enumerate(listTokens[:-2]):
        if sToken != "select" or [sPart for sPart, _ in listTokens[iMacro + 1:iMacro + 3]] != ["!", "{"]:
            continue
        if iMacro and listTokens[iMacro - 1][0] == "::" and listTokens[iMacro - 2][0] != "tokio":
            continue
        iEnd = _fiFindMatching(listTokens, iMacro + 2)
        iBranch = iMacro + 3
        if [sPart for sPart, _ in listTokens[iBranch:iBranch + 2]] == ["biased", ";"]:
            iBranch += 2
        while iBranch < iEnd:
            if listTokens[iBranch][0] == ",":
                iBranch += 1
                continue
            iEquals = None
            iArrow = iBranch
            while iArrow < iEnd and listTokens[iArrow][0] != "=>":
                sPart = listTokens[iArrow][0]
                if sPart in {"(", "[", "{"}:
                    iArrow = _fiFindMatching(listTokens, iArrow) + 1
                    continue
                if sPart == "=" and iEquals is None:
                    iEquals = iArrow
                iArrow += 1
            if iArrow == iEnd:
                raise ValueError("unparsed select branch")
            if listTokens[iBranch][0] == "else" and iArrow == iBranch + 1:
                dictPatterns[iArrow] = []
            elif iEquals is not None and iEquals > iBranch:
                listPattern = listTokens[iBranch:iEquals]
                if any(sPart in {"if", ";", "=>"} for sPart, _ in listPattern) or len(_flistSplitTop(listPattern, ",")) != 1:
                    raise ValueError("unparsed select binding pattern")
                dictPatterns[iArrow] = listPattern
            else:
                raise ValueError("select branch has no binding pattern")
            iBranch = _fiFindSelectHandlerEnd(listTokens, iArrow + 1, iEnd)
    return dictPatterns


def flistCheckRustSource(sSource):
    """Report declarations we can inspect and refuse unsupported lexical forms."""
    try:
        listTokens = flistTokenizeRust(sSource)
        _fnRequireBalancedDelimiters(listTokens)
        listScopes = _flistImplementationScopes(listTokens)
        dictSelectPatterns = _fdictReadSelectPatterns(listTokens)
        setLocalTraits = {listTokens[iIndex + 1][0] for iIndex, (sValue, _) in enumerate(listTokens[:-1]) if sValue == "trait"}
        listProblems = []
        for iPosition, (sToken, iLine) in enumerate(listTokens):
            if sToken == "macro_rules":
                listProblems.append({"iLine": iLine, "sName": "macro_rules", "sProblem": "macro-generated binding extraction requires an explicit reviewed rule"})
            elif sToken == "fn" and iPosition + 1 < len(listTokens) and _RE_IDENTIFIER.fullmatch(listTokens[iPosition + 1][0]):
                _fnCheckFunction(listProblems, listTokens, iPosition, listScopes, setLocalTraits)
            elif sToken in {"struct", "enum"}:
                _fnCheckTypeFields(listProblems, listTokens, iPosition)
            elif sToken == "matches" and listTokens[iPosition + 1][0] == "!" and listTokens[iPosition + 2][0] == "(":
                iEnd = _fiFindMatching(listTokens, iPosition + 2)
                listArguments = _flistSplitTop(listTokens[iPosition + 3:iEnd], ",")
                if len(listArguments) < 2:
                    raise ValueError("unparsed matches! pattern")
                _fnCheckPattern(listProblems, listArguments[1])
            elif sToken == "let":
                iEnd = iPosition + 1
                while iEnd < len(listTokens):
                    sEnd = listTokens[iEnd][0]
                    if sEnd in {"=", ";"}:
                        break
                    if sEnd in {"(", "[", "{", "<"}:
                        iEnd = _fiFindMatching(listTokens, iEnd) + 1
                    else:
                        iEnd += 1
                _fnCheckPattern(listProblems, listTokens[iPosition + 1:iEnd])
            elif sToken == "for":
                iEnd = next((iIndex for iIndex in range(iPosition + 1, len(listTokens)) if listTokens[iIndex][0] in {"in", "{", ";"}), len(listTokens))
                if iEnd < len(listTokens) and listTokens[iEnd][0] == "in":
                    _fnCheckPattern(listProblems, listTokens[iPosition + 1:iEnd])
            elif sToken == "|" and iPosition and listTokens[iPosition - 1][0] in {"(", "=", ",", "move", "return", "=>"}:
                iEnd = next((iIndex for iIndex in range(iPosition + 1, len(listTokens)) if listTokens[iIndex][0] == "|"), None)
                if iEnd is None:
                    raise ValueError(f"unparsed Rust closure at line {iLine}")
                for listParameter in _flistSplitTop(listTokens[iPosition + 1:iEnd], ","):
                    _fnCheckPattern(listProblems, listParameter)
            elif sToken == "=>":
                if iPosition in dictSelectPatterns:
                    _fnCheckPattern(listProblems, dictSelectPatterns[iPosition])
                    continue
                iStart = iPosition - 1
                iDepth = 0
                while iStart >= 0:
                    sPrior = listTokens[iStart][0]
                    if (sPrior == "}" and not iDepth and iStart < iPosition - 1
                            and listTokens[iStart + 1][0] not in {"|", "@", "if"}):
                        break
                    if sPrior in {")", "]", "}"}:
                        iDepth += 1
                    elif sPrior in {"(", "[", "{"}:
                        if not iDepth:
                            break
                        iDepth -= 1
                    elif not iDepth and sPrior in {",", "{", "}", ";"}:
                        break
                    iStart -= 1
                _fnCheckPattern(listProblems, listTokens[iStart + 1:iPosition])
        return listProblems
    except (ValueError, IndexError) as errorCaught:
        return [{"iLine": 0, "sName": "", "sProblem": str(errorCaught)}]


def fiMain():
    parserArguments = argparse.ArgumentParser(description=__doc__)
    parserArguments.add_argument("--check", action="store_true", required=True)
    parserArguments.add_argument("pathRoot", nargs="?", default="rust", type=pathlib.Path)
    namespaceArguments = parserArguments.parse_args()
    listPaths = sorted(pathSource for pathSource in namespaceArguments.pathRoot.rglob("*.rs") if not {"target", "vendor"}.intersection(pathSource.parts))
    if not listPaths:
        print(json.dumps({"sError": "no owned Rust source files found"}))
        return 1
    listProblems = []
    for pathSource in listPaths:
        for dictProblem in flistCheckRustSource(pathSource.read_text(encoding="utf-8")):
            listProblems.append({"sPath": str(pathSource), **dictProblem})
    print(json.dumps({"iFiles": len(listPaths), "listProblems": listProblems}, sort_keys=True))
    return int(bool(listProblems))


if __name__ == "__main__":
    sys.exit(fiMain())
