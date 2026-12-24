"""Compare finite backend observations with independent, supplied oracles.

This development tool imports a Python reference only from an explicit source
root. The caller establishes an isolated HOME and admits execution; this module
does not grant either permission. Source pins attest bytes, not Git provenance
or process confinement. A known reference exception remains a failed comparison.
"""

__all__ = [
    "AcceptanceRefused", "fdictDecodeAuthority", "fdictCompareObservation",
    "fdictVerifySourceIdentity", "fdictRunAcceptance",
]

import base64
import hashlib
import importlib
import importlib.machinery
import importlib.util
from contextlib import contextmanager
import datetime
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys


T_DISPOSITIONS = (
    "DEFENDED_CORRECTION", "SUPPORTED_SEMANTICS", "REFERENCE_EXCEPTION_PENDING",
)
T_OPERATIONS = (
    "authority-decode", "journal-decode", "journal-file", "journal-persist",
    "sanitize", "source-identity", "host-identity", "journal-atomic-refusal",
)
S_REDACTION_MARKER = "[REDACTED: vaibify-session-secret]"
I_MAXIMUM_FIXTURE_BYTES = 8 * 1024 * 1024


class AcceptanceRefused(ValueError):
    """A case or source identity does not meet the closed input contract."""


def _fnRequire(bCondition, sReason):
    if not bCondition:
        raise AcceptanceRefused(sReason)


def _fdictRejectDuplicateKeys(listPairs):
    dictDecoded = {}
    for sKey, jsonValue in listPairs:
        if sKey in dictDecoded:
            raise ValueError("authority JSON contains a duplicate key")
        dictDecoded[sKey] = jsonValue
    return dictDecoded


def _fnRejectNonfiniteNumber(sValue):
    raise ValueError("authority JSON contains a nonfinite number")


def fdictDecodeAuthority(baContent):
    """Decode authority JSON strictly, independently of the journal dialect."""
    try:
        jsonValue = json.loads(
            baContent.decode("utf-8"), object_pairs_hook=_fdictRejectDuplicateKeys,
            parse_constant=_fnRejectNonfiniteNumber,
        )
    except (ValueError, UnicodeDecodeError) as error:
        return {"sReadState": "malformed", "sDetail": str(error)}
    return {"sReadState": "valid", "jsonValue": jsonValue}


def _fbValuesAgree(jsonExpected, jsonActual):
    if type(jsonExpected) is not type(jsonActual):
        return False
    if isinstance(jsonExpected, dict):
        return jsonExpected.keys() == jsonActual.keys() and all(
            _fbValuesAgree(jsonValue, jsonActual[sKey])
            for sKey, jsonValue in jsonExpected.items()
        )
    if isinstance(jsonExpected, list):
        return len(jsonExpected) == len(jsonActual) and all(
            _fbValuesAgree(jsonLeft, jsonRight)
            for jsonLeft, jsonRight in zip(jsonExpected, jsonActual)
        )
    return jsonExpected == jsonActual


def _fsComputeDataSha256(jsonValue):
    """Identify control DATA without re-encoding application file bytes."""
    return hashlib.sha256(json.dumps(
        jsonValue, sort_keys=True, ensure_ascii=True,
        separators=(",", ":"), allow_nan=False,
    ).encode("ascii")).hexdigest()


def fdictCompareObservation(dictCase, dictOracle, dictActual):
    """Compare explicit oracle projections without equating bools and ints.

    Projection keys are literal top-level observation keys. Each has a phase;
    their declared order defines the first divergence. No actual value becomes
    an oracle, including when the reference is known to be defective.
    """
    listDifferences = []
    for dictCheck in dictOracle["listChecks"]:
        sKey = dictCheck["sKey"]
        if sKey not in dictActual or not _fbValuesAgree(
            dictCheck["jsonExpected"], dictActual.get(sKey),
        ):
            listDifferences.append({
                "sKey": sKey, "sPhase": dictCheck["sPhase"],
                "jsonExpected": dictCheck["jsonExpected"],
                "bActualPresent": sKey in dictActual,
                "jsonActual": dictActual.get(sKey),
            })
    sStatus = "FAIL" if listDifferences else "PASS"
    if "sFacilityStatus" in dictActual:
        sStatus = dictActual["sFacilityStatus"] if dictActual["sFacilityStatus"] in ("REFUSED", "UNAVAILABLE", "INDETERMINATE") else "FAIL"
    return {
        "sCaseId": dictCase["sCaseId"], "sStatus": sStatus,
        "sDisposition": dictCase["sDisposition"],
        "sCaseSha256": _fsComputeDataSha256(dictCase),
        "sOracleSha256": _fsComputeDataSha256(dictOracle),
        "dictExpectedCorrect": dictOracle, "dictActualReference": dictActual,
        "bMatchesExpectedCorrect": not listDifferences,
        "sFirstDivergencePhase": listDifferences[0]["sPhase"] if listDifferences else "",
        "listDifferences": listDifferences,
    }


def _fbaReadFile(pathFile, iMaximumBytes=I_MAXIMUM_FIXTURE_BYTES):
    iDescriptor = os.open(str(pathFile), os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(iDescriptor, "rb") as fileSource:
        _fnRequire(stat.S_ISREG(os.fstat(fileSource.fileno()).st_mode), "not-regular-file")
        baContent = fileSource.read(iMaximumBytes + 1)
    _fnRequire(len(baContent) <= iMaximumBytes, "input-byte-limit")
    return baContent


def _fdictDescribeBytes(baContent):
    dictDescription = {
        "iBytes": len(baContent), "sSha256": hashlib.sha256(baContent).hexdigest(),
    }
    if len(baContent) <= 4096:
        dictDescription["sHex"] = baContent.hex()
    return dictDescription


def fdictVerifySourceIdentity(sReferenceRoot, dictSourcePins):
    """Verify supplied source bytes; make no inference about Git identity."""
    pathRoot = Path(sReferenceRoot)
    _fnRequire(pathRoot.is_absolute(), "reference-root-not-absolute")
    _fnRequire(pathRoot.resolve(strict=True) == pathRoot, "reference-root-symlink")
    _fnRequire(bool(dictSourcePins), "missing-source-pins")
    dictObserved = {}
    for sRelativePath, dictPin in sorted(dictSourcePins.items()):
        pathRelative = Path(sRelativePath)
        _fnRequire(not pathRelative.is_absolute() and ".." not in pathRelative.parts,
                   "source-path-outside-root")
        pathSource = pathRoot / pathRelative
        _fnRequire(pathSource.resolve(strict=True) == pathSource, "source-path-symlink")
        _fnRequire(type(dictPin.get("iBytes")) is int and 0 <= dictPin["iBytes"] <= I_MAXIMUM_FIXTURE_BYTES,
                   "invalid-source-byte-count")
        baContent = _fbaReadFile(pathSource, dictPin["iBytes"])
        dictObserved[sRelativePath] = {
            "iBytes": len(baContent), "sSha256": hashlib.sha256(baContent).hexdigest(),
        }
        _fnRequire(_fbValuesAgree(dictObserved[sRelativePath], dictPin), "source-pin-mismatch")
    return {
        "dictFiles": dictObserved, "bGitProvenanceVerified": False,
        "sSourcePinSetSha256": _fsComputeDataSha256(dictObserved),
    }


def _fnVerifyLoadedReference(sReferenceRoot, dictSourcePins):
    pathRoot = Path(sReferenceRoot)
    for sName, moduleLoaded in list(sys.modules.items()):
        if sName != "vaibify" and not sName.startswith("vaibify."):
            continue
        sFile = getattr(moduleLoaded, "__file__", None)
        _fnRequire(bool(sFile), "reference-module-without-source")
        pathFile = Path(sFile).resolve(strict=True)
        try:
            sRelative = pathFile.relative_to(pathRoot).as_posix()
        except ValueError as error:
            raise AcceptanceRefused("reference-import-outside-root") from error
        _fnRequire(sRelative in dictSourcePins, "reference-import-without-pin")


class _PinnedReferenceLoader:
    """Compile the pinned source rather than trusting an existing pyc file."""

    def __init__(self, sReferenceRoot, dictSourcePins):
        self.pathRoot = Path(sReferenceRoot)
        self.dictSourcePins = dictSourcePins
        self.dictLoadedOrigins = {}

    def find_spec(self, sFullName, listSearchPaths=None, moduleTarget=None):
        if sFullName != "vaibify" and not sFullName.startswith("vaibify."):
            return None
        sRelative = sFullName.replace(".", "/")
        bPackage = sRelative + "/__init__.py" in self.dictSourcePins
        sRelative += "/__init__.py" if bPackage else ".py"
        if sRelative not in self.dictSourcePins:
            raise ModuleNotFoundError("reference import has no supplied source pin")
        pathSource = self.pathRoot / sRelative
        return importlib.util.spec_from_file_location(
            sFullName, str(pathSource), loader=_PinnedReferenceSourceLoader(
                sFullName, str(pathSource), self.dictSourcePins[sRelative],
                self.dictLoadedOrigins,
            ),
            submodule_search_locations=[str(pathSource.parent)] if bPackage else None,
        )


class _PinnedReferenceSourceLoader(importlib.machinery.SourceFileLoader):
    """Retain package resource lookup while compiling the verified source."""

    def __init__(self, sFullName, sSourcePath, dictPin, dictLoadedOrigins):
        super().__init__(sFullName, sSourcePath)
        self.dictPin = dictPin
        self.dictLoadedOrigins = dictLoadedOrigins

    def get_code(self, sFullName):
        baSource = _fbaReadFile(Path(self.path), self.dictPin["iBytes"])
        _fnRequire(len(baSource) == self.dictPin["iBytes"] and hashlib.sha256(baSource).hexdigest() == self.dictPin["sSha256"], "import-source-pin-mismatch")
        self.dictLoadedOrigins[sFullName] = {
            "sPath": self.path, "sRelativePath": sFullName.replace(".", "/") + ("/__init__.py" if self.is_package(sFullName) else ".py"),
            "sSha256": self.dictPin["sSha256"], "iBytes": len(baSource),
        }
        return compile(baSource, self.path, "exec", dont_inherit=True)


@contextmanager
def _contextLoadReference(sReferenceRoot, dictSourcePins, pathOwned):
    _fnRequire(not any(sName == "vaibify" or sName.startswith("vaibify.") for sName in sys.modules), "reference-already-imported")
    dictLoaderState = {"finder": _PinnedReferenceLoader(sReferenceRoot, dictSourcePins)}
    listOriginalPath = list(sys.path)
    sOriginalPrefix = sys.pycache_prefix
    bOriginalBytecode = sys.dont_write_bytecode
    sOriginalEnvironmentPrefix = os.environ.get("PYTHONPYCACHEPREFIX")
    pathBytecode = pathOwned / "reference-bytecode"
    _fnRequire(not pathBytecode.exists(), "owned-root-already-used")
    pathBytecode.mkdir(mode=0o700)
    sys.path.insert(0, sReferenceRoot)
    sys.meta_path.insert(0, dictLoaderState["finder"])
    sys.pycache_prefix = str(pathBytecode)
    sys.dont_write_bytecode = True
    os.environ["PYTHONPYCACHEPREFIX"] = str(pathBytecode)
    try:
        yield dictLoaderState["finder"].dictLoadedOrigins
    finally:
        sys.meta_path.remove(dictLoaderState["finder"])
        sys.path[:] = listOriginalPath
        sys.pycache_prefix = sOriginalPrefix
        sys.dont_write_bytecode = bOriginalBytecode
        if sOriginalEnvironmentPrefix is None:
            os.environ.pop("PYTHONPYCACHEPREFIX", None)
        else:
            os.environ["PYTHONPYCACHEPREFIX"] = sOriginalEnvironmentPrefix
        for sName in list(sys.modules):
            if sName == "vaibify" or sName.startswith("vaibify."):
                del sys.modules[sName]


def _fsBuildPadding(iCharacters):
    return ("a" * 255 + "\n") * (iCharacters // 256) + "a" * (iCharacters % 256)


def _fbaBuildInput(dictInput):
    if "sRawJson" in dictInput:
        baContent = dictInput["sRawJson"].encode("utf-8")
    elif "sRawHex" in dictInput:
        baContent = bytes.fromhex(dictInput["sRawHex"])
    elif dictInput.get("sFixture") == "wrapped-boundary":
        sPrefix = _fsBuildPadding(1999992)
        sWrapped = "PUBLICDU\nMMYVALUE"
        baContent = (sPrefix + sWrapped + "\n" + _fsBuildPadding(
            4194304 - len(sPrefix) - len(sWrapped) - 1,
        )).encode("ascii")
    elif dictInput.get("sFixture") == "multiline":
        baContent = b"begin PUBLIC\nDUMMYVALUE end\n"
    elif dictInput.get("sFixture") == "oversize":
        baContent = b" " * 262145
    else:
        raise AcceptanceRefused("unknown-byte-fixture")
    _fnRequire(len(baContent) <= I_MAXIMUM_FIXTURE_BYTES, "fixture-byte-limit")
    return baContent


def _fdictObserveJournalBytes(moduleJournal, baContent):
    dictActual = moduleJournal._fdictValidateJournalBytes(baContent)
    dictActual["saOperationIds"] = list(dictActual["dictOperations"])
    dictActual["dictRawBytes"] = _fdictDescribeBytes(baContent)
    return dictActual


def _fdictObserveJournalFile(moduleJournal, dictCase, pathCase, dictOutcome):
    dictInput = dictCase["dictInput"]
    sContainerName = "fixture-name"
    pathJournal = pathCase / (sContainerName + ".operationJournal")
    sOriginalDirectory = moduleJournal._S_JOURNAL_DIRECTORY
    moduleJournal._S_JOURNAL_DIRECTORY = str(pathCase)
    baBefore = None
    iOriginalInode = None
    try:
        if dictInput.get("sFixture") != "absent":
            baBefore = _fbaBuildInput(dictInput)
            if dictInput.get("bSymlink"):
                (pathCase / "sentinel").write_bytes(baBefore)
                pathJournal.symlink_to(pathCase / "sentinel")
            else:
                pathJournal.write_bytes(baBefore)
                iOriginalInode = pathJournal.stat().st_ino
        dictActual = moduleJournal.fdictReadJournalOutcome(sContainerName)
        dictActual["saOperationIds"] = list(dictActual["dictOperations"])
        if dictCase["sOperation"] == "journal-persist":
            dictActual = _fdictPrepareOwnedEffect(
                moduleJournal, pathCase, sContainerName, dictOutcome,
            )
        if pathJournal.is_symlink():
            baAfter = (pathCase / "sentinel").read_bytes()
        else:
            baAfter = _fbaReadFile(pathJournal) if pathJournal.exists() else None
        dictActual["dictBeforeBytes"] = _fdictDescribeBytes(baBefore) if baBefore is not None else None
        dictActual["dictAfterBytes"] = _fdictDescribeBytes(baAfter) if baAfter is not None else None
        dictActual["bOriginalBytesPreserved"] = baBefore == baAfter
        dictActual["bReplacedInode"] = iOriginalInode is not None and pathJournal.stat().st_ino != iOriginalInode
        dictActual["bEffectExists"] = (pathCase / "owned-effect").exists()
        return dictActual
    finally:
        moduleJournal._S_JOURNAL_DIRECTORY = sOriginalDirectory


def _fdictPrepareOwnedEffect(moduleJournal, pathCase, sContainerName, dictOutcome):
    import types

    _fnRequire(isinstance(dictOutcome, dict) and set(dictOutcome) == {"sOperationId", "sClockIso"}, "invalid-persistence-outcome")
    _fnRequire(isinstance(dictOutcome["sOperationId"], str) and re.fullmatch(r"[0-9a-f]{32}", dictOutcome["sOperationId"]) is not None,
               "invalid-controlled-operation-id")
    _fnRequire(isinstance(dictOutcome["sClockIso"], str) and len(dictOutcome["sClockIso"]) <= 512, "invalid-controlled-clock")
    try:
        datetimeClock = datetime.datetime.fromisoformat(dictOutcome["sClockIso"])
    except ValueError as error:
        raise AcceptanceRefused("invalid-controlled-clock") from error
    _fnRequire(datetimeClock.tzinfo is not None, "controlled-clock-without-timezone")
    moduleOriginalSecrets = moduleJournal.secrets
    moduleOriginalOs = moduleJournal.os
    fsOriginalClock = moduleJournal._fsNowIso
    listWriteEvents = []

    def fnObserveSync(iDescriptor):
        os.fsync(iDescriptor)
        listWriteEvents.append("directory-fsync" if stat.S_ISDIR(os.fstat(iDescriptor).st_mode) else "file-fsync")

    def fnObserveReplace(sSource, sDestination):
        os.replace(sSource, sDestination)
        listWriteEvents.append("replace")

    moduleJournal.os = types.SimpleNamespace(**vars(os))
    moduleJournal.os.fsync = fnObserveSync
    moduleJournal.os.replace = fnObserveReplace
    moduleJournal.secrets = types.SimpleNamespace(token_hex=lambda iBytes: dictOutcome["sOperationId"])
    moduleJournal._fsNowIso = lambda: dictOutcome["sClockIso"]
    try:
        try:
            sOperationId = moduleJournal.fsPrepareOperation(sContainerName, "helper", "owned-effect")
        except moduleJournal.OperationJournalError as error:
            return {"sExceptionType": type(error).__name__, "sMessage": str(error)}
        pathJournal = Path(moduleJournal.fsJournalPathFor(sContainerName))
        baPersisted = _fbaReadFile(pathJournal)
        dictReopened = json.loads(baPersisted.decode("utf-8"))
        bPrepared = dictReopened["dictOperations"][sOperationId]["sState"] == "PREPARED"
        _fnRequire(bPrepared, "prepared-record-not-on-disk")
        (pathCase / "owned-effect").write_bytes(b"effect\n")
        return {
            "sOperationId": sOperationId, "dictPersistedPayload": dictReopened,
            "dictPersistedBytes": _fdictDescribeBytes(baPersisted),
            "bPreparedBeforeOwnedEffect": bPrepared,
            "iMode": stat.S_IMODE(pathJournal.stat().st_mode),
            "saWriteEvents": listWriteEvents,
        }
    finally:
        moduleJournal.secrets = moduleOriginalSecrets
        moduleJournal.os = moduleOriginalOs
        moduleJournal._fsNowIso = fsOriginalClock


def _fdictObserveAtomicRefusal(moduleJournal, pathCase):
    pathBlocked = pathCase / "blocked"
    pathBlocked.mkdir(mode=0o700)
    pathSentinel = pathBlocked / "sentinel"
    pathSentinel.write_bytes(b"preserve\n")
    sExceptionType = ""
    try:
        moduleJournal._fnWriteJournalBytesAtomically(str(pathBlocked), b"replacement\n")
    except OSError as error:
        sExceptionType = type(error).__name__
    return {
        "sExceptionType": sExceptionType,
        "bOriginalBytesPreserved": pathBlocked.is_dir() and pathSentinel.read_bytes() == b"preserve\n",
        "saTemporaryNames": sorted(pathFile.name for pathFile in pathCase.glob("*.partialWrite.*")),
    }


def _fdictObserveSanitizer(moduleSanitizer, dictInput):
    baInput = _fbaBuildInput(dictInput)
    if not moduleSanitizer.fbSanitizerAvailable():
        return {"sFacilityStatus": "UNAVAILABLE", "sReason": "sanitizer-dependency-unavailable"}
    sText = baInput.decode("utf-8")
    listSecrets = ["PUBLIC\nDUMMYVALUE"] if dictInput.get("sFixture") == "multiline" else ["PUBLICDUMMYVALUE"]
    if dictInput.get("sMode", "serial") == "parallel":
        if sys.flags.ignore_environment:
            return {"sFacilityStatus": "UNAVAILABLE", "sReason": "worker-bytecode-prefix-not-inherited"}
        [(sSanitized, dictCounts)] = moduleSanitizer.flistSanitizeTextsInParallel([sText], listSecrets)
    else:
        sSanitized, dictCounts = moduleSanitizer.ftResultSanitizeText(sText, listSecrets)
    return {
        "dictInputBytes": _fdictDescribeBytes(baInput),
        "dictOutputBytes": _fdictDescribeBytes(sSanitized.encode("utf-8")),
        "dictCounts": dictCounts,
    }


def _fdictObserveOwnedChildElapsedPs(processChild):
    saCommand = ["ps", "-o", "etime=", "-p", str(processChild.pid)]
    dictDiagnostic = {"sState": "OWNED_CHILD_ONLY_RAW_PS_DIAGNOSTIC_NOT_A_CLOCK_OR_PERMISSION_VERDICT",
        "iOwnedChildPid": processChild.pid, "saCommand": saCommand, "iTimeoutSeconds": 2,
        "iMaximumRetainedBytesPerStream": 4096, "bOwnedChildHeldBeforeProbe": processChild.poll() is None,
        "iExitCode": None, "iErrno": None, "sErrorKind": None, "bTimedOut": False}
    baOutput, baError = b"", b""
    if dictDiagnostic["bOwnedChildHeldBeforeProbe"]:
        try:
            processResult = subprocess.run(saCommand, env={**os.environ, "LC_ALL": "C"},
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=2)
            dictDiagnostic["iExitCode"] = processResult.returncode
            baOutput, baError = processResult.stdout, processResult.stderr
        except subprocess.TimeoutExpired as errorTimeout:
            dictDiagnostic.update({"sErrorKind": type(errorTimeout).__name__, "bTimedOut": True})
            baOutput, baError = errorTimeout.stdout or b"", errorTimeout.stderr or b""
        except OSError as errorProbe:
            dictDiagnostic.update({"sErrorKind": type(errorProbe).__name__, "iErrno": errorProbe.errno})
    for sName, baContent in (("stdout", baOutput), ("stderr", baError)):
        dictDiagnostic[sName] = {"iObservedBytes": len(baContent),
            "sObservedSha256": hashlib.sha256(baContent).hexdigest(),
            "sRetainedBase64": base64.b64encode(baContent[:4096]).decode("ascii"),
            "bAllObservedBytesRetained": len(baContent) <= 4096}
    return dictDiagnostic


def _fdictObserveOwnedIdentity():
    moduleLiveness = importlib.import_module("vaibify.config.processLiveness")
    processChild = subprocess.Popen(
        [sys.executable, "-B", "-s", "-c", "import sys; sys.stdin.buffer.read(1)"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        start_new_session=True,
    )
    try:
        datetimeStart = moduleLiveness.fdatetimeReadProcessStartClock(processChild.pid)
        if datetimeStart is None:
            dictActual = {"sFacilityStatus": "UNAVAILABLE", "sReason": "owned-child-clock-unreadable",
                "dictOwnedChildElapsedPsDiagnostic": _fdictObserveOwnedChildElapsedPs(processChild)}
        else:
            sStaleClaim = (datetimeStart - datetime.timedelta(seconds=10)).isoformat()
            dictActual = {
                "bOwnProcessGroup": os.getpgid(processChild.pid) == processChild.pid,
                "bLiveWithCurrentClaim": moduleLiveness.fbIsProcessAliveSince(processChild.pid, moduleLiveness.fsNowClaimIso()),
                "bStaleClaimRefused": not moduleLiveness.fbIsProcessAliveSince(processChild.pid, sStaleClaim),
            }
        baOutput, baError = processChild.communicate(b"x", timeout=5)
        dictActual.update({
            "iExitCode": processChild.returncode, "bReaped": processChild.poll() is not None,
            "bStreamsEof": baOutput == b"" and baError == b"",
            "bGoneAfterReap": not moduleLiveness.fbIsProcessAlive(processChild.pid),
        })
        return dictActual
    finally:
        if processChild.poll() is None:
            processChild.kill()
        processChild.wait(timeout=5)


def _fnValidateCatalogs(dictCases, dictOracles, dictControlledOutcomes):
    _fnRequire(isinstance(dictCases, dict) and isinstance(dictOracles, dict) and isinstance(dictControlledOutcomes, dict), "catalog-not-object")
    _fnRequire(set(dictCases) == {"listCases"}, "invalid-case-catalog")
    _fnRequire(set(dictOracles) == {"dictOracles"}, "invalid-oracle-catalog")
    _fnRequire(set(dictControlledOutcomes) == {"dictOutcomes"}, "invalid-outcome-catalog")
    _fnRequire(isinstance(dictCases["listCases"], list), "case-set-not-array")
    _fnRequire(isinstance(dictOracles["dictOracles"], dict) and isinstance(dictControlledOutcomes["dictOutcomes"], dict), "oracle-or-outcome-set-not-object")
    setCaseIds = set()
    for dictCase in dictCases["listCases"]:
        _fnRequire(isinstance(dictCase, dict), "case-not-object")
        setExpectedKeys = {"sCaseId", "sOperation", "sDialect", "dictInput", "sOracleId", "sDisposition"}
        if dictCase.get("sOperation") == "journal-persist":
            setExpectedKeys.add("sControlledOutcomeId")
        _fnRequire(set(dictCase) == setExpectedKeys, "invalid-case-fields")
        _fnRequire(all(isinstance(dictCase[sKey], str) for sKey in ("sCaseId", "sOperation", "sDialect", "sOracleId", "sDisposition")), "case-identity-field-not-string")
        _fnRequire(isinstance(dictCase["dictInput"], dict), "case-input-not-object")
        sCaseId = dictCase["sCaseId"]
        _fnRequire(isinstance(sCaseId, str) and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,79}", sCaseId), "invalid-case-id")
        _fnRequire(sCaseId not in setCaseIds, "duplicate-case-id")
        setCaseIds.add(sCaseId)
        _fnRequire(dictCase["sOperation"] in T_OPERATIONS, "unknown-operation")
        _fnRequire(dictCase["sDisposition"] in T_DISPOSITIONS, "unknown-disposition")
        _fnRequire(dictCase["sOracleId"] in dictOracles["dictOracles"], "missing-oracle")
        dictOracle = dictOracles["dictOracles"][dictCase["sOracleId"]]
        _fnRequire(isinstance(dictOracle, dict) and set(dictOracle) == {"listChecks"} and isinstance(dictOracle["listChecks"], list) and bool(dictOracle["listChecks"]), "empty-or-invalid-oracle")
        for dictCheck in dictOracle["listChecks"]:
            _fnRequire(isinstance(dictCheck, dict) and set(dictCheck) == {"sKey", "sPhase", "jsonExpected"}, "invalid-oracle-check")
            _fnRequire(isinstance(dictCheck["sKey"], str) and dictCheck["sPhase"] in ("decode", "type", "transition", "effect", "output", "settlement", "source"), "invalid-oracle-phase-or-key")
        if dictCase["sOperation"] == "journal-persist":
            _fnRequire(isinstance(dictCase.get("sControlledOutcomeId"), str), "controlled-outcome-id-not-string")
            _fnRequire(dictCase.get("sControlledOutcomeId") in dictControlledOutcomes["dictOutcomes"], "missing-controlled-outcome")
        sExpectedDialect = "strict-authority" if dictCase["sOperation"] == "authority-decode" else "python-application"
        _fnRequire(dictCase["sDialect"] == sExpectedDialect, "wrong-decoder-dialect")
        _fnValidateCaseInput(dictCase)
    _fnRequire(bool(setCaseIds), "empty-case-set")


def _fnValidateCaseInput(dictCase):
    dictInput = dictCase["dictInput"]
    sOperation = dictCase["sOperation"]
    if sOperation in ("host-identity", "source-identity", "journal-atomic-refusal"):
        _fnRequire(dictInput == {}, "unexpected-operation-input")
        return
    setByteKeys = set(dictInput) & {"sRawJson", "sRawHex", "sFixture"}
    _fnRequire(len(setByteKeys) == 1, "ambiguous-byte-input")
    setAllowed = set(setByteKeys)
    if sOperation in ("journal-file", "journal-persist"):
        setAllowed.add("bSymlink")
        _fnRequire(type(dictInput.get("bSymlink", False)) is bool, "invalid-symlink-flag")
    if sOperation == "sanitize":
        setAllowed.add("sMode")
        _fnRequire(dictInput.get("sMode", "serial") in ("serial", "parallel"), "unknown-sanitizer-mode")
    _fnRequire(set(dictInput) <= setAllowed, "unknown-input-field")
    for sKey in setByteKeys:
        _fnRequire(isinstance(dictInput[sKey], str), "byte-input-not-string")
    if "sFixture" in dictInput:
        tFixtures = ("wrapped-boundary", "multiline") if sOperation == "sanitize" else ("absent", "oversize")
        _fnRequire(dictInput["sFixture"] in tFixtures, "unknown-operation-fixture")
        _fnRequire(dictInput["sFixture"] != "absent" or sOperation in ("journal-file", "journal-persist"), "absent-not-file-input")


def fdictRunAcceptance(
    dictCases, dictOracles, dictControlledOutcomes, sReferenceRoot, sOwnedRoot,
    dictSourcePins,
):
    """Run the finite Python adapter in an already admitted, isolated process.

    Call once per fresh owned root. Existing cases are refused, preserving their
    artifacts. The caller pins catalog bytes and source provenance externally.
    Backend comparisons can reuse ``fdictCompareObservation`` with these same
    cases/oracles; a later backend must supply its own actual observations.
    """
    listResults = []
    try:
        _fnValidateCatalogs(dictCases, dictOracles, dictControlledOutcomes)
        pathOwned = Path(sOwnedRoot)
        _fnRequire(pathOwned.is_absolute() and pathOwned.resolve(strict=True) == pathOwned, "owned-root-not-canonical")
        pathHome = Path(os.path.expanduser("~")).resolve(strict=True)
        _fnRequire(pathHome == pathOwned or pathOwned in pathHome.parents, "home-outside-owned-root")
        dictIdentityBefore = fdictVerifySourceIdentity(sReferenceRoot, dictSourcePins)
        with _contextLoadReference(sReferenceRoot, dictSourcePins, pathOwned) as dictLoadedOrigins:
            bFacilityStopped = False
            for dictCase in dictCases["listCases"]:
                pathCase = pathOwned / dictCase["sCaseId"]
                if bFacilityStopped:
                    dictActual = {"sFacilityStatus": "INDETERMINATE", "sReason": "preceding-facility-failure"}
                else:
                    try:
                        _fnRequire(not pathCase.exists() and not pathCase.is_symlink(), "case-output-already-exists")
                        pathCase.mkdir(mode=0o700)
                        dictActual = _fdictObserveCase(dictCase, pathCase, sReferenceRoot, dictSourcePins, dictControlledOutcomes)
                    except AcceptanceRefused as error:
                        dictActual = {"sFacilityStatus": "REFUSED", "sReason": str(error)}
                    except subprocess.TimeoutExpired:
                        dictActual = {"sFacilityStatus": "INDETERMINATE", "sReason": "owned-child-deadline"}
                    except (ImportError, OSError) as error:
                        dictActual = {"sFacilityStatus": "UNAVAILABLE", "sExceptionType": type(error).__name__}
                    except Exception as error:
                        dictActual = {"sFacilityStatus": "FAIL", "sExceptionType": type(error).__name__}
                bFacilityStopped = "sFacilityStatus" in dictActual
                listResults.append(fdictCompareObservation(dictCase, dictOracles["dictOracles"][dictCase["sOracleId"]], dictActual))
            dictIdentityAfter = fdictVerifySourceIdentity(sReferenceRoot, dictSourcePins)
            _fnRequire(dictIdentityBefore == dictIdentityAfter, "reference-source-changed")
            _fnVerifyLoadedReference(sReferenceRoot, dictSourcePins)
    except AcceptanceRefused as error:
        return {"sStatus": "REFUSED", "sReason": str(error), "listCases": listResults}
    except (ImportError, OSError) as error:
        return {"sStatus": "UNAVAILABLE", "sExceptionType": type(error).__name__, "listCases": listResults}
    except Exception as error:
        return {"sStatus": "FAIL", "sExceptionType": type(error).__name__, "listCases": listResults}
    listStatuses = [dictResult["sStatus"] for dictResult in listResults]
    sStatus = next((sValue for sValue in ("REFUSED", "FAIL", "UNAVAILABLE", "INDETERMINATE") if sValue in listStatuses), "PASS")
    return {
        "sStatus": sStatus, "sBackend": "python-reference",
        "dictSourceIdentity": dictIdentityAfter,
        "dictInputIdentity": {
            "sCasesSha256": _fsComputeDataSha256(dictCases),
            "sOraclesSha256": _fsComputeDataSha256(dictOracles),
            "sControlledOutcomesSha256": _fsComputeDataSha256(dictControlledOutcomes),
        },
        "dictLoadedReferenceSources": dictLoadedOrigins,
        "bSpawnedWorkerOriginsVerified": False,
        "listCases": listResults,
        "listFirstDivergences": [
            {"sCaseId": dictResult["sCaseId"], "sPhase": dictResult["sFirstDivergencePhase"]}
            for dictResult in listResults if dictResult["listDifferences"]
        ],
    }


def _fdictObserveCase(dictCase, pathCase, sReferenceRoot, dictSourcePins, dictControlledOutcomes):
    sOperation = dictCase["sOperation"]
    if sOperation == "source-identity":
        return fdictVerifySourceIdentity(sReferenceRoot, dictSourcePins)
    if sOperation == "authority-decode":
        return fdictDecodeAuthority(_fbaBuildInput(dictCase["dictInput"]))
    if sOperation == "host-identity":
        return _fdictObserveOwnedIdentity()
    sModule = "vaibify.gui.transcriptSanitizer" if sOperation == "sanitize" else "vaibify.config.operationJournal"
    moduleReference = importlib.import_module(sModule)
    if sOperation == "sanitize":
        return _fdictObserveSanitizer(moduleReference, dictCase["dictInput"])
    if sOperation == "journal-decode":
        return _fdictObserveJournalBytes(moduleReference, _fbaBuildInput(dictCase["dictInput"]))
    if sOperation == "journal-atomic-refusal":
        return _fdictObserveAtomicRefusal(moduleReference, pathCase)
    dictOutcome = dictControlledOutcomes["dictOutcomes"].get(dictCase.get("sControlledOutcomeId"), {})
    return _fdictObserveJournalFile(moduleReference, dictCase, pathCase, dictOutcome)
