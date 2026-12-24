"""Installed journal protocol, installation modes and fixed latency witnesses.

Called explicitly by checkInstalledDistribution.py. Every observation is emitted
as JSONL containing timings, identities, counts and hashes, never journal values,
notes or wire payloads. Install/build preparation is separate from runtime use:
the production helper never downloads, builds or selects a caller-provided path.
"""

import hashlib
import json
import os
import pathlib
import runpy
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager

_S_INSTALLATION_ERROR = (
    "The operation journal backend is unavailable; reinstall this Vaibify "
    "distribution.")
_S_PROBE = r'''
import json,runpy,sys,sysconfig,vaibify
from vaibify.config import journalRustBridge
if sys.argv[1] == 'refuse':
    try:
        journalRustBridge.fdictDescribeInstalledBackend()
    except journalRustBridge.OperationJournalBackendError as errorCaught:
        assert str(errorCaught) == 'The operation journal backend is unavailable; reinstall this Vaibify distribution.'
        print(json.dumps({'sState':'EXPECTED_ORIGIN_REFUSAL','sErrorType':type(errorCaught).__name__},sort_keys=True))
    else:
        raise AssertionError('the forbidden installed helper was accepted')
else:
    dictOrigin = journalRustBridge.fdictDescribeInstalledBackend()
    assert journalRustBridge.ftCallBackend('classify',[{'iSchemaVersion':1,'dictOperations':{}}]) == ('classify',['valid',{},''])
    dictCandidate = runpy.run_path(sys.argv[2])['fdictObserveInstalledCandidate']()
    assert dictCandidate['dictOrigin']['sDistributionRoot'] == dictOrigin['sDistributionRoot']
    print(json.dumps({'sState':'ACTUAL_INSTALLED_PROTOCOL_PASS','sImportedPath':vaibify.__file__,'dictOrigin':dictOrigin,'dictCandidate':dictCandidate,'sPython':sys.executable,'dictScheme':sysconfig.get_paths()},sort_keys=True))
'''


def _fnEmit(dictObservation):
    print(json.dumps(dictObservation, sort_keys=True, ensure_ascii=True), flush=True)


def _fdictRetainCommandOutput(dictObservation, baStdout, baStderr):
    sRunnerTemporary = os.environ.get("RUNNER_TEMP")
    if not sRunnerTemporary:
        return {"sRawOutputScope": "HASH_AND_LENGTH_ONLY_NO_RUNNER_TEMP_RAW_RETENTION_UNAVAILABLE"}
    pathEvidence = pathlib.Path(sRunnerTemporary).resolve(strict=True)
    for sPart in ("vaibify-installed-journal", "evidence"):
        pathEvidence = pathEvidence / sPart
        pathEvidence.mkdir(mode=0o700, exist_ok=True)
        tMetadata = pathEvidence.lstat()
        if (not stat.S_ISDIR(tMetadata.st_mode) or tMetadata.st_uid != os.getuid()
                or stat.S_IMODE(tMetadata.st_mode) != 0o700):
            raise RuntimeError("Installed journal evidence requires an owned private directory")
    pathCommand = pathlib.Path(tempfile.mkdtemp(prefix="command-", dir=pathEvidence))
    dictMetadata = {**dictObservation,
        "sRawOutputScope": "PRIVATE_RAW_FILES_RETAINED_NO_RAW_VALUES_EMITTED",
        "sRawOutputCompleteness": (
            "PARTIAL_TIMEOUT_BYTES_NO_DESCENDANT_SETTLEMENT_CLAIM" if dictObservation["bTimedOut"]
            else "CAPTURED_SUBPROCESS_OUTPUT_NO_DESCENDANT_SETTLEMENT_CLAIM"),
        "dictRawStreamPins": {
            sName: {"sPath": str(pathCommand / (sName + ".bin")), "iBytes": len(baContent),
                "sSha256": hashlib.sha256(baContent).hexdigest()}
            for sName, baContent in (("stdout", baStdout), ("stderr", baStderr))}}
    baMetadata = (json.dumps(dictMetadata, indent=2, sort_keys=True, ensure_ascii=True) + "\n").encode("utf-8")
    for sName, baContent in (("stdout.bin", baStdout), ("stderr.bin", baStderr), ("command.json", baMetadata)):
        iDescriptor = os.open(pathCommand / sName,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        with os.fdopen(iDescriptor, "wb") as fileOutput:
            os.fchmod(fileOutput.fileno(), 0o600)
            fileOutput.write(baContent)
            fileOutput.flush()
            os.fsync(fileOutput.fileno())
    return {"sRawOutputScope": dictMetadata["sRawOutputScope"],
        "sRawOutputCompleteness": dictMetadata["sRawOutputCompleteness"],
        "dictRawEvidencePin": {"sPath": str(pathCommand / "command.json"),
            "iBytes": len(baMetadata), "sSha256": hashlib.sha256(baMetadata).hexdigest()}}


def _fnRetainWarmObservation(dictObservation):
    if dictObservation["sMode"] not in {"warm", "warmup"}:
        return
    sRunnerTemporary = os.environ.get("RUNNER_TEMP")
    if not sRunnerTemporary:
        return
    pathEvidence = pathlib.Path(sRunnerTemporary).resolve(strict=True)
    for sPart in ("vaibify-installed-journal", "evidence"):
        pathEvidence = pathEvidence / sPart
        pathEvidence.mkdir(mode=0o700, exist_ok=True)
        tMetadata = pathEvidence.lstat()
        if (not stat.S_ISDIR(tMetadata.st_mode) or tMetadata.st_uid != os.getuid()
                or stat.S_IMODE(tMetadata.st_mode) != 0o700):
            raise RuntimeError("Installed journal evidence requires an owned private directory")
    pathObservation = pathlib.Path(tempfile.mkdtemp(prefix="observation-", dir=pathEvidence))
    baObservation = (json.dumps(dictObservation, sort_keys=True, ensure_ascii=True) + "\n").encode("utf-8")
    iDescriptor = os.open(pathObservation / "latencyObservation.json",
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    with os.fdopen(iDescriptor, "wb") as fileOutput:
        os.fchmod(fileOutput.fileno(), 0o600)
        fileOutput.write(baObservation)
        fileOutput.flush()
        os.fsync(fileOutput.fileno())


def _fbaRun(listArgv, pathCwd, dictEnvironment, sOperation, iTimeout=600, bMetadataOutput=False):
    iBefore = time.perf_counter_ns()
    errorTimeout = None
    try:
        resultChild = subprocess.run(
            [str(sValue) for sValue in listArgv], cwd=pathCwd, env=dictEnvironment,
            capture_output=True, timeout=iTimeout, check=False)
        baStdout, baStderr = resultChild.stdout, resultChild.stderr
        iExitCode = resultChild.returncode
    except subprocess.TimeoutExpired as errorCaught:
        errorTimeout = errorCaught
        baStdout, baStderr = errorCaught.stdout or b"", errorCaught.stderr or b""
        iExitCode = None
    dictObservation = {
        "sRecord": "installer-or-mode-command", "sOperation": sOperation,
        "listArgv": [str(sValue) for sValue in listArgv], "sCwd": str(pathCwd),
        "iBeforeNs": iBefore, "iAfterNs": time.perf_counter_ns(), "iTimeoutSeconds": iTimeout,
        "iExitCode": iExitCode, "bTimedOut": errorTimeout is not None,
        "sStdoutSha256": hashlib.sha256(baStdout).hexdigest(),
        "sStderrSha256": hashlib.sha256(baStderr).hexdigest(),
        "iStdoutBytes": len(baStdout), "iStderrBytes": len(baStderr),
    }
    dictObservation.update(_fdictRetainCommandOutput(dictObservation, baStdout, baStderr))
    _fnEmit(dictObservation)
    if errorTimeout is not None:
        raise errorTimeout
    if bMetadataOutput:
        for baLine in baStdout.splitlines():
            if baLine.startswith(b'{"'):
                dictRow = json.loads(baLine)
                if str(dictRow.get("sRecord", "")).startswith(("journal-", "reference-")):
                    _fnEmit(dictRow)
    if iExitCode:
        sBuildContext = (
            "; this build boundary requires the prepared backend declared in pyproject.toml; "
            "consult retained pip output for the actual cause"
            if "--check-build-dependencies" in listArgv else "")
        raise RuntimeError(
            f"{sOperation} failed with exit {iExitCode}; "
            f"output retention: {dictObservation['sRawOutputScope']}; "
            "raw output was not emitted by this witness" + sBuildContext)
    return baStdout


def _fdictModeEnvironment(pathMode):
    dictEnvironment = os.environ.copy()
    pathHome = pathMode / "home"
    pathHome.mkdir(parents=True)
    dictEnvironment["HOME"] = str(pathHome)
    dictEnvironment.pop("PYTHONPATH", None)
    dictEnvironment.pop("PYTHONHOME", None)
    return dictEnvironment


def _fpathCreateVirtualEnvironment(pathMode, dictEnvironment):
    pathVenv = pathMode / "venv"
    _fbaRun([sys.executable, "-m", "venv", "--system-site-packages",
              "--without-pip", pathVenv],
             pathMode, dictEnvironment, "create-owned-venv")
    return pathVenv / "bin" / "python"


def _fdictProbe(pathPython, pathMode, dictEnvironment, sExpected="pass", pathTarget=None):
    sProgram = _S_PROBE
    if pathTarget is not None:
        sProgram = "import sys;sys.path.insert(0," + repr(str(pathTarget)) + ")\n" + sProgram
    pathVerifier = pathlib.Path(__file__).resolve().with_name("checkInstalledNativeCandidate.py")
    baResult = _fbaRun([pathPython, "-c", sProgram, sExpected, pathVerifier], pathMode,
                        dictEnvironment, "actual-installed-protocol-" + sExpected,
                        iTimeout=75)
    dictResult = json.loads(baResult)
    _fnEmit({"sRecord": "installed-mode-result", **dictResult})
    return dictResult


def _fnInstallWheel(pathPython, pathWheel, pathMode, dictEnvironment, listExtra=()):
    _fbaRun([pathPython, "-m", "pip", "install", "--no-index", "--no-deps",
              "--no-compile", "--ignore-installed", *listExtra, pathWheel],
             pathMode, dictEnvironment, "install-exact-owned-wheel")


def _fnRequireModeOwnership(dictResult, pathOwnedRoot, pathWheel=None):
    pathlib.Path(dictResult["sImportedPath"]).resolve().relative_to(pathOwnedRoot.resolve())
    dictCandidate = dictResult["dictCandidate"]["dictOrigin"]
    for dictOrigin in (dictResult["dictOrigin"], dictCandidate):
        pathlib.Path(dictOrigin["sExecutablePath"]).resolve().relative_to(pathOwnedRoot.resolve())
        hasherExecutable = hashlib.sha256()
        iBytes = 0
        with pathlib.Path(dictOrigin["sExecutablePath"]).open("rb") as fileExecutable:
            for baChunk in iter(lambda: fileExecutable.read(65536), b""):
                hasherExecutable.update(baChunk)
                iBytes += len(baChunk)
        assert hasherExecutable.hexdigest() == dictOrigin["sSha256"]
        assert iBytes == dictOrigin["iBytes"]
    if pathWheel is not None:
        dictVerifier = runpy.run_path(str(pathlib.Path(__file__).resolve().with_name("checkInstalledNativeCandidate.py")))
        dictVerifier["fnRequireInstalledPairMatchesWheel"](dictResult["dictOrigin"], dictCandidate, pathWheel)


def _fnCheckNormalVenvSymlinkRefusal(pathPython, pathMode, dictEnvironment, dictPositive):
    """The real normal-scheme leaf trap must not hide behind a wrong digest."""
    pathSelected = pathlib.Path(dictPositive["dictOrigin"]["sExecutablePath"])
    pathSaved = pathSelected.with_name("journal-original-retained")
    pathForeign = pathMode / "foreign-same-bytes"
    shutil.copy2(pathSelected, pathForeign)
    assert hashlib.sha256(pathForeign.read_bytes()).hexdigest() == dictPositive["dictOrigin"]["sSha256"]
    pathSelected.rename(pathSaved)
    try:
        pathSelected.symlink_to(pathForeign)
        dictRefusal = _fdictProbe(pathPython, pathMode, dictEnvironment, "refuse")
        assert dictRefusal["sState"] == "EXPECTED_ORIGIN_REFUSAL"
        assert dictRefusal["sErrorType"] == "OperationJournalBackendError"
    finally:
        pathSelected.unlink()
        pathSaved.rename(pathSelected)
    _fnEmit({"sRecord": "actual-normal-venv-symlink-negative", "bPassed": True,
             "bForeignDigestMatchedRecord": True, "bOriginalRestored": True})


def _fnCheckWheelMode(pathWheel, pathModes, sMode):
    pathMode = pathModes / sMode
    pathMode.mkdir()
    dictEnvironment = _fdictModeEnvironment(pathMode)
    pathPython = _fpathCreateVirtualEnvironment(pathMode, dictEnvironment)
    if sMode == "user":
        pathUser = pathMode / "user-base"
        dictEnvironment["PYTHONUSERBASE"] = str(pathUser)
        _fnInstallWheel(pathPython, pathWheel, pathMode, dictEnvironment, ["--user"])
        dictResult = _fdictProbe(pathPython, pathMode, dictEnvironment)
        _fnRequireModeOwnership(dictResult, pathUser, pathWheel)
    elif sMode == "target":
        pathTarget = pathMode / "owned" / "deep" / "target"
        _fnInstallWheel(pathPython, pathWheel, pathMode, dictEnvironment,
                        ["--target", str(pathTarget)])
        pathOutside = pathMode / "owned" / "bin" / "vaibify-journal"
        pathOutside.parent.mkdir(parents=True)
        pathOutside.write_bytes(b"foreign stale target script; never execute\n")
        pathOutside.chmod(0o700)
        dictResult = _fdictProbe(pathPython, pathMode, dictEnvironment, pathTarget=pathTarget)
        _fnRequireModeOwnership(dictResult, pathTarget, pathWheel)
        assert pathOutside.read_bytes() == b"foreign stale target script; never execute\n"
    else:
        _fnInstallWheel(pathPython, pathWheel, pathMode, dictEnvironment)
        dictResult = _fdictProbe(pathPython, pathMode, dictEnvironment)
        _fnRequireModeOwnership(dictResult, pathMode / "venv", pathWheel)
        _fnCheckNormalVenvSymlinkRefusal(pathPython, pathMode, dictEnvironment, dictResult)
    _fnEmit({"sRecord": "actual-install-mode-complete", "sMode": sMode,
             "bPassed": True, "dictActualOrigin": dictResult["dictOrigin"], "dictActualCandidate": dictResult["dictCandidate"]})


def _fnCheckPipxMode(pathWheel, pathModes):
    pathMode = pathModes / "pipx"
    pathMode.mkdir()
    dictEnvironment = _fdictModeEnvironment(pathMode)
    sPipx = shutil.which("pipx")
    if not sPipx:
        raise RuntimeError("the required actual pipx installer is unavailable")
    dictEnvironment["PIPX_HOME"] = str(pathMode / "pipx-home")
    dictEnvironment["PIPX_BIN_DIR"] = str(pathMode / "pipx-bin")
    _fbaRun([sPipx, "--version"], pathMode, dictEnvironment, "observe-pipx-version")
    _fbaRun([sPipx, "install", "--python", sys.executable,
              "--system-site-packages", "--pip-args=--no-deps --no-index", pathWheel],
             pathMode, dictEnvironment, "actual-pipx-install")
    pathPython = pathMode / "pipx-home" / "venvs" / "vaibify" / "bin" / "python"
    dictResult = _fdictProbe(pathPython, pathMode, dictEnvironment)
    _fnRequireModeOwnership(dictResult, pathMode / "pipx-home", pathWheel)
    pathLauncher = pathMode / "pipx-bin" / "vaibify"
    assert pathLauncher.exists()
    _fnEmit({"sRecord": "actual-install-mode-complete", "sMode": "pipx",
             "bPassed": True, "bActualLauncherSymlink": pathLauncher.is_symlink(),
             "dictActualOrigin": dictResult["dictOrigin"], "dictActualCandidate": dictResult["dictCandidate"]})


def _fnCheckEditableMode(pathSourceRoot, pathModes):
    pathMode = pathModes / "editable"
    pathMode.mkdir()
    dictEnvironment = _fdictModeEnvironment(pathMode)
    dictEnvironment["CARGO_NET_OFFLINE"] = "true"
    dictEnvironment["RUSTUP_TOOLCHAIN"] = "1.92.0"
    pathPython = _fpathCreateVirtualEnvironment(pathMode, dictEnvironment)
    pathSource = pathMode / "source"
    _fnCloneExactSource(pathSourceRoot, pathSource, pathMode, dictEnvironment)
    _fnRequirePreparedRustToolchain(pathMode, dictEnvironment)
    _fbaRun([pathPython, "-m", "pip", "install", "--no-build-isolation",
              "--check-build-dependencies", "--no-deps",
              "--editable", pathSource], pathMode, dictEnvironment,
             "actual-pep660-editable-build-install", iTimeout=1200)
    dictResult = _fdictProbe(pathPython, pathMode, dictEnvironment)
    pathlib.Path(dictResult["sImportedPath"]).resolve().relative_to(pathSource.resolve())
    pathlib.Path(dictResult["dictOrigin"]["sExecutablePath"]).resolve().relative_to(
        (pathMode / "venv").resolve())
    pathlib.Path(dictResult["dictCandidate"]["dictOrigin"]["sExecutablePath"]).resolve().relative_to(
        (pathMode / "venv").resolve())
    pathRust = pathSource / "rust" / "vaibify-app" / "src" / "journalMain.rs"
    with pathRust.open("ab") as fileRust:
        fileRust.write(b"\n// Owned editable freshness witness; reinstall is required.\n")
    dictAfter = _fdictProbe(pathPython, pathMode, dictEnvironment)
    assert dictAfter["dictOrigin"]["sSha256"] == dictResult["dictOrigin"]["sSha256"]
    assert dictAfter["dictCandidate"]["dictOrigin"]["sSha256"] == dictResult["dictCandidate"]["dictOrigin"]["sSha256"]
    _fnEmit({"sRecord": "actual-install-mode-complete", "sMode": "editable",
             "bPassed": True, "bAutomaticRustSourceFreshnessClaimed": False,
             "bUnrebuiltSourceChangeWasMade": True,
             "dictActualOrigin": dictAfter["dictOrigin"], "dictActualCandidate": dictAfter["dictCandidate"]})


def _fnCloneExactSource(pathSourceRoot, pathSource, pathMode, dictEnvironment):
    """Keep actual SCM/version inputs in the owned editable source clone."""
    listGit = ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.autocrlf=false",
               "-c", "submodule.recurse=false", "-c", "credential.helper="]
    sCommit = _fbaRun([*listGit, "-C", pathSourceRoot, "rev-parse", "HEAD"],
                     pathMode, dictEnvironment, "observe-source-commit").decode().strip()
    _fbaRun([*listGit, "clone", "--local", "--no-hardlinks", "--no-checkout",
             pathSourceRoot, pathSource], pathMode, dictEnvironment, "clone-owned-editable-source")
    _fbaRun([*listGit, "-C", pathSource, "checkout", "--detach", sCommit],
             pathMode, dictEnvironment, "checkout-exact-editable-source")
    _fnEmit({"sRecord": "editable-source-identity", "sCommit": sCommit,
             "sSourceRoot": str(pathSource), "bHooksDisabled": True})


def fnCheckInstallationModes(pathScratch, pathWheel, pathSourceRoot):
    """Perform real isolated installs; an unavailable mode fails explicitly."""
    if not pathWheel.is_file() or pathWheel.suffix != ".whl":
        raise RuntimeError("exactly one existing selected wheel is required")
    if not (pathSourceRoot / "pyproject.toml").is_file():
        raise RuntimeError("the exact owned source root is required for editable mode")
    pathModes = pathScratch / "journal-install-modes"
    pathModes.mkdir()
    for sMode in ("venv", "user", "target"):
        _fnCheckWheelMode(pathWheel.resolve(), pathModes, sMode)
    _fnCheckPipxMode(pathWheel.resolve(), pathModes)
    _fnCheckEditableMode(pathSourceRoot.resolve(), pathModes)


def fnCheckSelectedJournalProtocol():
    from vaibify.config import journalRustBridge
    dictOrigin = journalRustBridge.fdictDescribeInstalledBackend()
    sDisposition, listValues = journalRustBridge.ftCallBackend(
        "classify", [{"iSchemaVersion": 1, "dictOperations": {}}])
    if (sDisposition, listValues) != ("classify", ["valid", {}, ""]):
        raise RuntimeError("the installed journal helper returned the wrong literal outcome")
    _fnEmit({"sRecord": "actual-installed-journal-protocol", "bPassed": True,
             "dictOrigin": dictOrigin})
    dictVerifier = runpy.run_path(str(pathlib.Path(__file__).resolve().with_name("checkInstalledNativeCandidate.py")))
    dictCandidate = dictVerifier["fdictObserveInstalledCandidate"]()
    if dictCandidate["dictOrigin"]["sDistributionRoot"] != dictOrigin["sDistributionRoot"]:
        raise RuntimeError("the two native executables have different installed owners")
    _fnEmit({"sRecord": "actual-installed-native-candidate", **dictCandidate})


class ForwardingJournalObserver:
    """Observe actual bridge pipes without replacing their bytes or results."""

    def __init__(self, moduleBridge, bObserveBackendCalls=False):
        import threading
        self.moduleBridge = moduleBridge
        self.moduleSubprocess = moduleBridge.subprocess
        self.moduleOs = moduleBridge.os
        self.bObserveBackendCalls = bObserveBackendCalls
        self.fftCallBackend = moduleBridge.ftCallBackend
        self.listBackendCalls = []
        self.lockRecords = threading.RLock()
        self.listChildren = []
        self.dictDescriptors = {}

    def __enter__(self):
        self.moduleBridge.subprocess = _DelegatingModule(
            self.moduleSubprocess, Popen=self.fprocessLaunch)
        self.moduleBridge.os = _DelegatingModule(
            self.moduleOs, read=self.fbaRead, write=self.fiWrite)
        if self.bObserveBackendCalls:
            self.moduleBridge.ftCallBackend = self.ftObserveBackend
        return self

    def __exit__(self, *args):
        self.moduleBridge.subprocess = self.moduleSubprocess
        self.moduleBridge.os = self.moduleOs
        if self.bObserveBackendCalls:
            self.moduleBridge.ftCallBackend = self.fftCallBackend

    def fprocessLaunch(self, *args, **kwargs):
        iBefore = time.perf_counter_ns()
        processChild = self.moduleSubprocess.Popen(*args, **kwargs)
        dictChild = {
            "iPid": processChild.pid, "listArgv": list(args[0]),
            "iBeforeNs": iBefore, "process": processChild,
            "dictStreams": {sStream: {"hash": hashlib.sha256(), "iBytes": 0,
                               "bEof": False} for sStream in ("stdin", "stdout", "stderr")},
            "baProfile": bytearray(),
        }
        if self.bObserveBackendCalls:
            dictChild["dictLaunchKeywords"] = {
                "dictExplicitPipes": {sStream: sStream in kwargs
                    and kwargs[sStream] == self.moduleSubprocess.PIPE
                    for sStream in ("stdin", "stdout", "stderr")},
                "bCloseFdsExplicit": "close_fds" in kwargs,
                "bCloseFdsTrue": kwargs.get("close_fds") is True,
                "bPassFdsExplicit": "pass_fds" in kwargs,
                "listPassFds": list(kwargs.get("pass_fds", ())),
            }
        with self.lockRecords:
            self.listChildren.append(dictChild)
            for sStream in ("stdin", "stdout", "stderr"):
                self.dictDescriptors[getattr(processChild, sStream).fileno()] = (dictChild, sStream)
        return processChild

    def ftObserveBackend(self, sOperation, listArguments):
        dictCall = {"sOperation": sOperation, "iBeforeNs": time.perf_counter_ns()}
        with self.lockRecords:
            dictCall["iFirstChild"] = len(self.listChildren)
        try:
            return self.fftCallBackend(sOperation, listArguments)
        except Exception as errorCaught:
            dictCall.update({"sErrorType": type(errorCaught).__name__,
                "bExactTimeoutType": type(errorCaught) is self.moduleBridge.OperationJournalBackendError,
                "bExactTimeoutMessage": str(errorCaught) == (
                    "The operation journal backend did not finish within its bounded deadline; "
                    "this journal step was not committed."),
                "bTimeoutCause": isinstance(errorCaught.__cause__, TimeoutError)})
            raise
        finally:
            with self.lockRecords:
                dictCall.update({"iAfterNs": time.perf_counter_ns(),
                    "iFinalChild": len(self.listChildren)})
                self.listBackendCalls.append(dictCall)

    def _fnRecordBytes(self, iDescriptor, baBytes, bRead):
        with self.lockRecords:
            tRecord = self.dictDescriptors.get(iDescriptor)
            if tRecord is None:
                return
            dictChild, sStream = tRecord
            dictStream = dictChild["dictStreams"][sStream]
            dictStream["hash"].update(baBytes)
            dictStream["iBytes"] += len(baBytes)
            if bRead and not baBytes:
                dictStream["bEof"] = True
            if sStream == "stdout" and b"\n" not in dictChild["baProfile"]:
                dictChild["baProfile"].extend(baBytes[:1025 - len(dictChild["baProfile"])])

    def fbaRead(self, iDescriptor, iCount):
        baBytes = self.moduleOs.read(iDescriptor, iCount)
        self._fnRecordBytes(iDescriptor, baBytes, True)
        return baBytes

    def fiWrite(self, iDescriptor, baBytes):
        iWritten = self.moduleOs.write(iDescriptor, baBytes)
        self._fnRecordBytes(iDescriptor, baBytes[:iWritten], False)
        return iWritten

    def flistReadChildren(self, iFirst):
        listRecords = []
        for dictChild in self.listChildren[iFirst:]:
            processChild = dictChild["process"]
            iExitBeforeObservation = processChild.returncode
            iExit = processChild.poll()
            baProfile = bytes(dictChild["baProfile"]).split(b"\n", 1)[0]
            try:
                dictProfile = json.loads(baProfile)
            except (ValueError, UnicodeError):
                dictProfile = None
            bProfileValid = dictProfile == {"iProtocolVersion": 1, "sExecutableKind": "vaibify-journal", "sProfile": "lossless-journal-v1"}
            dictStreams = {sStream: {"sSha256": dictStream["hash"].hexdigest(),
                                "iBytes": dictStream["iBytes"], "bEof": dictStream["bEof"]}
                           for sStream, dictStream in dictChild["dictStreams"].items()}
            listRecords.append({"iPid": processChild.pid,
                "listArgv": dictChild["listArgv"], "dictProfile": dictProfile if bProfileValid else None,
                "bProfileValid": bProfileValid,
                "iExitCode": iExit, "bReaped": iExit is not None,
                "iBeforeNs": dictChild["iBeforeNs"], "iObservedReapedNs": time.perf_counter_ns(),
                "dictStreams": dictStreams,
                "bAllPipeHandlesClosed": all(getattr(processChild, sStream).closed for sStream in ("stdin", "stdout", "stderr")),
                "sRawBodies": "NOT_LOGGED_JOURNAL_AND_WIRE_CONTENT_EXCLUDED"})
            if "dictLaunchKeywords" in dictChild:
                listRecords[-1].update({"dictLaunchKeywords": dictChild["dictLaunchKeywords"],
                    "iExitCodeBeforeObservation": iExitBeforeObservation,
                    "bReapedBeforeObservation": iExitBeforeObservation is not None})
        return listRecords


class _DelegatingModule:
    def __init__(self, moduleOriginal, **kwargs):
        self.moduleOriginal = moduleOriginal
        self.__dict__.update(kwargs)

    def __getattr__(self, sName):
        return getattr(self.moduleOriginal, sName)


def _fdictReadFileClosure(pathRoot):
    return {str(pathFile.relative_to(pathRoot)): {
        "sSha256": hashlib.sha256(pathFile.read_bytes()).hexdigest(),
        "iBytes": pathFile.stat().st_size}
        for pathFile in sorted(pathRoot.rglob("*")) if pathFile.is_file()}


def _fnResetDirect(moduleJournal, pathCase, pathFixtures, dictCase):
    pathJournal = pathCase / "journal"
    pathJournal.mkdir(parents=True, exist_ok=True)
    for pathFile in pathJournal.iterdir():
        pathFile.unlink()
    moduleJournal._S_JOURNAL_DIRECTORY = str(pathJournal)
    if dictCase["sFixture"] is not None:
        baFixture = (pathFixtures / dictCase["sFixture"]).read_bytes()
        pathSelected = pathlib.Path(moduleJournal.fsJournalPathFor("fixture-project"))
        pathSelected.write_bytes(baFixture)
        pathSelected.chmod(0o600)


def _fgenericCallDirect(moduleJournal, dictCase):
    sCall = dictCase["sPublicCall"]
    if sCall == "fdictReadJournalOutcome":
        return moduleJournal.fdictReadJournalOutcome("fixture-project")
    dictArguments = dictCase["dictArguments"]
    return getattr(moduleJournal, sCall)("fixture-project", **dictArguments)


def _fnAuditDirect(moduleJournal, pathCase, pathFixtures, dictCase, jsonResult):
    pathSelected = pathlib.Path(moduleJournal.fsJournalPathFor("fixture-project"))
    sOperation = dictCase.get("sOperation")
    if not sOperation:
        assert jsonResult["sReadState"] == ("absent" if dictCase["sFixture"] is None else "valid")
        if dictCase["sFixture"] is None:
            assert not pathSelected.exists()
        else:
            assert pathSelected.read_bytes() == (pathFixtures / dictCase["sFixture"]).read_bytes()
        return
    assert jsonResult is None
    dictExpected = json.loads((pathFixtures / dictCase["sFixture"]).read_bytes())
    dictExpected["sContainerName"] = "fixture-project"
    dictOperations = dictExpected["dictOperations"]
    if sOperation == "cancel":
        dictOperations["operation-001"]["sState"] = "CANCEL_REQUESTED"
    elif sOperation == "poison":
        dictOperations["operation-001"]["sState"] = "NEEDS_RECONCILIATION"
        dictOperations["operation-001"]["sNote"] = "Owned fixture reconciliation note"
    elif sOperation == "settle":
        del dictOperations["operation-001"]
    if not dictOperations:
        assert not pathSelected.exists()
    else:
        assert json.loads(pathSelected.read_bytes()) == dictExpected
    assert not list(pathCase.rglob("*.tmp"))
    assert moduleJournal._LOCK_JOURNAL_WRITE.acquire(blocking=False)
    moduleJournal._LOCK_JOURNAL_WRITE.release()


@contextmanager
def contextServeHttp(app):
    import socket
    import threading
    import uvicorn
    socketListener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    socketListener.bind(("127.0.0.1", 0))
    iPort = socketListener.getsockname()[1]
    app.state.iHubPort = iPort
    app.state.iExpectedPort = iPort
    genericServer = uvicorn.Server(uvicorn.Config(
        app, log_level="critical", access_log=False, lifespan="off"))
    threadServer = threading.Thread(
        target=genericServer.run, kwargs={"sockets": [socketListener]})
    threadServer.start()
    try:
        fDeadline = time.monotonic() + 15
        while not genericServer.started and threadServer.is_alive() and time.monotonic() < fDeadline:
            time.sleep(0.001)
        if not genericServer.started:
            raise RuntimeError("the owned HTTP server did not become ready")
        yield "http://127.0.0.1:" + str(iPort)
    finally:
        genericServer.should_exit = True
        threadServer.join(timeout=20)
        socketListener.close()
        if threadServer.is_alive():
            raise RuntimeError("the owned HTTP server did not settle")

def _ftBuildListing(pathCase, pathFixtures, dictCase):
    import copy
    from contextlib import ExitStack
    from unittest.mock import patch
    from fastapi import FastAPI
    from vaibify.config import containerLock, operationJournal, registryManager
    from vaibify.gui import browserSession, registryRoutes
    pathJournal = pathCase / "journal"
    pathLocks = pathCase / "locks"
    pathJournal.mkdir(parents=True)
    containerLock._S_LOCK_DIRECTORY = str(pathLocks)
    operationJournal._S_JOURNAL_DIRECTORY = str(pathJournal)
    listNames = ["listing-fixture-%03d" % (iIndex + 1) for iIndex in range(dictCase["iListedContainerNames"])]
    listHandles = []
    for sName in listNames[:dictCase["iHeldLiveFlocks"]]:
        listHandles.append(containerLock.ffileAcquireContainerLock(sName, 8129))
    if dictCase["sFixture"]:
        dictFixture = json.loads((pathFixtures / "journalListing.json").read_bytes())
        for sName in listNames:
            dictFixture["sContainerName"] = sName
            pathlib.Path(operationJournal.fsJournalPathFor(sName)).write_text(
                json.dumps(dictFixture, separators=(",", ":"), sort_keys=True) + "\n")
            pathlib.Path(operationJournal.fsJournalPathFor(sName)).chmod(0o600)
    listProjects = [{"sName": sName, "sContainerName": sName,
        "sContainerId": "distinct-resource-%03d" % iIndex,
        "sMode": "container", "sStatus": "running"}
        for iIndex, sName in enumerate(listNames)]
    app = FastAPI()
    app.state.dictContainerOwners = {}
    app.state.dictBrowserSessions = browserSession.fdictCreateBrowserSessionStore()
    registryRoutes._fnRegisterGetRegistry(app, {"docker": None})
    genericPatches = ExitStack()
    genericPatches.enter_context(patch.object(registryManager,
        "flistGetAllProjectsWithStatus", lambda: copy.deepcopy(listProjects)))
    genericPatches.enter_context(patch.object(registryRoutes,
        "_ftDiscoverAllContainers", lambda dictCtx: ([], [])))
    return app, genericPatches, listHandles, listNames


def _ftBuildHostSave(pathCase, pathFixtures, bInitializeBookkeeping=False):
    import asyncio
    from contextlib import ExitStack
    from unittest.mock import patch
    from fastapi import FastAPI
    from vaibify.config import containerLock, operationJournal, registryManager
    from vaibify.host.hostConnection import HostConnection
    from vaibify.gui.connectionRouter import ConnectionRouter
    from vaibify.gui import (browserSession, containerOwnership, pipelineServer,
        routeScope, sessionLifecycle, workflowManager, workflowReloadDetector)
    from vaibify.gui.routes import stepRoutes
    from vaibify.gui.serverMiddleware import SessionTokenMiddleware
    assert type(bInitializeBookkeeping) is bool
    sName = "c2-owned-host-project"
    pathProject = pathCase / "project"
    pathProject.mkdir(parents=True)
    pathRegistry = pathCase / "registry"
    registryManager._S_REGISTRY_DIRECTORY = str(pathRegistry)
    registryManager._S_REGISTRY_PATH = str(pathRegistry / "registry.json")
    registryManager._S_LOCK_PATH = str(pathRegistry / "registry.lock")
    containerLock._S_LOCK_DIRECTORY = str(pathCase / "locks")
    containerLock._S_LIFECYCLE_LOCK_DIRECTORY = str(pathCase / "lifecycle")
    operationJournal._S_JOURNAL_DIRECTORY = str(pathCase / "journal")
    (pathProject / "vaibify.yml").write_text("projectName: " + sName + "\n")
    registryManager.fnAddProject(str(pathProject), sMode="host")
    dictFiles = {".vaibify/projects/workflow.json": "workflowSave.initialProject.json",
        ".vaibify/state.json": "workflowSave.initialState.json",
        ".vaibify/syncStatus.json": "workflowSave.initialSyncStatus.json",
        ".vaibify/.gitignore": "workflowSave.initialGitignore.txt"}
    for sRelative, sFixture in dictFiles.items():
        pathFile = pathProject / sRelative
        pathFile.parent.mkdir(parents=True, exist_ok=True)
        pathFile.write_bytes(b"{}\n" if bInitializeBookkeeping
            and sRelative == ".vaibify/syncStatus.json" else (pathFixtures / sFixture).read_bytes())
    (pathProject / "InitialOutput").mkdir()
    connectionHost = HostConnection()
    connectionRouter = ConnectionRouter(None, connectionHost)
    dictCtx = pipelineServer.fdictBuildContext(connectionRouter)
    pathWorkflow = pathProject / ".vaibify/projects/workflow.json"
    dictWorkflow = workflowManager.fdictLoadWorkflowFromContainer(
        connectionRouter, sName, str(pathWorkflow))
    dictWorkflow["sProjectRepoPath"] = str(pathProject)
    dictCtx["workflows"][sName] = dictWorkflow
    dictCtx["paths"][sName] = str(pathWorkflow)
    workflowReloadDetector.fnRecordSelfWriteFingerprint(
        dictCtx, sName, dictWorkflow.get("_sSourceFingerprint", ""))
    app = FastAPI()
    app.router.route_class = routeScope.ContainerAwareRoute
    app.add_middleware(SessionTokenMiddleware)
    app.state.dictRouteContext = dictCtx
    app.state.dictContainerOwners = containerOwnership.fdictCreateOwnerRegistry()
    app.state.dictSessionOwner = containerOwnership.fdictCreateSessionOwnerIndex()
    app.state.dictBrowserSessions = browserSession.fdictCreateBrowserSessionStore()
    app.state.dictMutationSupervisors = {}
    app.state.dictDurableTaskRecords = {}
    sCapability = browserSession.fsMintBootstrapCapability(app.state.dictBrowserSessions)
    sSessionId, sCredential = browserSession.ftRedeemCapability(
        app.state.dictBrowserSessions, sCapability)
    with patch.object(sessionLifecycle.sleepPrevention, "fnEnsureSessionLaneForClaim"),\
            patch.object(sessionLifecycle.projectEgressLifecycle, "fnPinProjectEgressForClaim"):
        iStatus, dictClaim = asyncio.run(sessionLifecycle.ftClaimWithCardinality(
            app.state, sName, "", 8129, sContainerId=sName,
            sBrowserSessionId=sSessionId, connectionDocker=connectionRouter))
    assert iStatus == 200
    stepRoutes._fnRegisterStepCreate(app, dictCtx)
    pipelineServer._fnRegisterLastResortExceptionHandler(app)
    recordOwner = app.state.dictContainerOwners[sName]
    return app, dictCtx, recordOwner, pathProject, sCredential


def _ftObserveHttp(pathCase, pathFixtures, dictCase):
    import urllib.request
    from vaibify.config import containerLock, operationJournal
    if dictCase["sCase"].startswith("listing-"):
        app, genericPatches, listHandles, listNames = _ftBuildListing(pathCase, pathFixtures, dictCase)
        try:
            dictBefore = _fdictReadFileClosure(pathCase / "journal")
            with contextServeHttp(app) as sBase:
                iBefore = time.perf_counter_ns()
                with urllib.request.urlopen(sBase + "/api/registry", timeout=600) as response:
                    assert response.status == 200
                    dictBody = json.load(response)
                iAfter = time.perf_counter_ns()
            listRows = dictBody["listContainers"]
            assert {dictRow["sContainerName"] for dictRow in listRows} == set(listNames)
            if dictCase["iPresentJournals"]:
                assert all(dictRow["bQuarantined"] and dictRow["bLocked"] for dictRow in listRows)
            else:
                assert all(not dictRow["bQuarantined"] for dictRow in listRows)
            assert _fdictReadFileClosure(pathCase / "journal") == dictBefore
            return iBefore, iAfter, {"bExactNamedSet": True, "bJournalsUnchanged": True,
                "iHeldLiveFlocks": len(listHandles), "sDiscoveryScope": "DECLARED_FIXED_OWNED_ADAPTER_NO_DOCKER"}
        finally:
            genericPatches.close()
            for fileHandle in listHandles:
                containerLock.fnReleaseContainerLock(fileHandle)
    bInitializeBookkeeping = dictCase.get("bInitializeBookkeeping", False)
    assert type(bInitializeBookkeeping) is bool
    app, dictCtx, recordOwner, pathProject, sCredential = _ftBuildHostSave(
        pathCase, pathFixtures, bInitializeBookkeeping)
    sName = "c2-owned-host-project"
    pathWorkflow = pathProject / ".vaibify/projects/workflow.json"
    baOldState = (pathProject / ".vaibify/state.json").read_bytes()
    baOldSync = (pathProject / ".vaibify/syncStatus.json").read_bytes()
    baOldIgnore = (pathProject / ".vaibify/.gitignore").read_bytes()
    dictInitial = json.loads(pathWorkflow.read_bytes())
    dictRequest = {"sName": "Additional output", "sDirectory": "", "bNoInputData": True,
        "bInteractive": False, "bPlotOnly": False, "saDataCommands": [],
        "saInputDataFiles": [], "saOutputDataFiles": [], "saPlotCommands": [],
        "saPlotFiles": [], "saTestCommands": []}
    listRecords = []
    listCommands = []
    listHostChildren = []
    from unittest.mock import patch
    from vaibify.host import hostConnection
    moduleHostSubprocess = hostConnection.subprocess
    fnCollectStreams = hostConnection._ftCollectStreamsBounded
    def fprocessObserveHost(*args, **kwargs):
        processChild = moduleHostSubprocess.Popen(*args, **kwargs)
        listHostChildren.append({"process": processChild, "listArgv": list(args[0]), "iBeforeNs": time.perf_counter_ns(), "bPipeReadersSettled": False})
        return processChild
    def ftObserveStreams(tStreams, iProcessGroup, *args, **kwargs):
        tResult = fnCollectStreams(tStreams, iProcessGroup, *args, **kwargs)
        dictChild = next(dictChild for dictChild in listHostChildren if dictChild["process"].pid == iProcessGroup)
        dictChild["bPipeReadersSettled"] = all(not genericStream.threadReader.is_alive() for genericStream in tStreams)
        return tResult
    fnPrepare = operationJournal.fsPrepareOperation
    fnSettle = operationJournal.fnSettleOperation
    def fsObservePrepare(*args, **kwargs):
        sOperationId = fnPrepare(*args, **kwargs)
        listRecords.append({"sKind": args[1], "sOperationId": sOperationId, "bSettled": False})
        return sOperationId
    def fnObserveSettle(*args, **kwargs):
        fnSettle(*args, **kwargs)
        next(dictRow for dictRow in listRecords if dictRow["sOperationId"] == args[1])["bSettled"] = True
    connectionHost = dictCtx["docker"].connectionHostLeg
    fnExecute = connectionHost.ftResultExecuteCommand
    def ftObserveCommand(*args, **kwargs):
        iBefore = time.perf_counter_ns()
        iFirstChild = len(listHostChildren)
        resultCommand = fnExecute(*args, **kwargs)
        listCommands.append({"iBeforeNs": iBefore, "iAfterNs": time.perf_counter_ns(),
            "iExitCode": resultCommand[0],
            "iaPhysicalPids": [dictChild["process"].pid for dictChild in listHostChildren[iFirstChild:]],
            "sCommandSha256": hashlib.sha256(str(args[1]).encode()).hexdigest()})
        return resultCommand
    try:
        with contextServeHttp(app) as sBase, patch.object(operationJournal, "fsPrepareOperation", fsObservePrepare),\
                patch.object(operationJournal, "fnSettleOperation", fnObserveSettle),\
                patch.object(connectionHost, "ftResultExecuteCommand", ftObserveCommand),\
                patch.object(hostConnection, "subprocess", _DelegatingModule(moduleHostSubprocess, Popen=fprocessObserveHost)),\
                patch.object(hostConnection, "_ftCollectStreamsBounded", ftObserveStreams):
            sUrl = sBase + "/api/steps/" + sName + "/create?sLeaseId=" + recordOwner.sLeaseId + "&sToken=" + sCredential
            request = urllib.request.Request(sUrl, data=json.dumps(dictRequest).encode(),
                headers={"Content-Type": "application/json", "X-Session-Token": sCredential, "X-Vaibify-Lease": recordOwner.sLeaseId}, method="POST")
            iBefore = time.perf_counter_ns()
            with urllib.request.urlopen(request, timeout=600) as response:
                assert response.status == 200
                dictBody = json.load(response)
            iAfter = time.perf_counter_ns()
        assert dictBody["iIndex"] == 1 and dictBody["bShouldWarnHundredSteps"] is False
        dictSaved = json.loads(pathWorkflow.read_bytes())
        assert len(dictSaved["listSteps"]) == 2
        dictExpectedFirst = dict(dictInitial["listSteps"][0])
        del dictExpectedFirst["dictVerification"]
        dictExpectedFirst["dictTests"] = {
            "dictQualitative": {"saCommands": [], "sFilePath": ""},
            "dictQuantitative": {
                "saCommands": [], "sFilePath": "", "sStandardsPath": ""},
            "dictIntegrity": {"saCommands": [], "sFilePath": ""},
            "listUserTests": [],
        }
        dictExpectedFirst["listRemoteData"] = []
        assert dictSaved["listSteps"][0] == dictExpectedFirst
        assert all("dictVerification" not in dictStep for dictStep in dictSaved["listSteps"])
        dictState = json.loads((pathProject / ".vaibify/state.json").read_bytes())
        assert dictState["iStateSchemaVersion"] == 3
        dictSection = dictState["dictWorkflowState"][".vaibify/projects/workflow.json"]
        assert dictSection["iStateSchemaVersion"] == 3
        assert dictSection["bWarnedHundredSteps"] is False
        assert set(dictSection["dictStepState"]).issubset({dictStep["sStepId"] for dictStep in dictSaved["listSteps"]})
        assert dictSaved["listSteps"][1]["sDirectory"] == "AdditionalOutput"
        assert len({dictRow["sStepId"] for dictRow in dictSaved["listSteps"]}) == 2
        assert (pathProject / ".vaibify/state.json.bak").read_bytes() == baOldState
        if bInitializeBookkeeping:
            assert baOldSync == b"{}\n"
            baExpectedSync = json.dumps({"dictProjectBookkeeping": {
                ".vaibify/projects/workflow.json": {"dictSyncStatus": {}}}},
                indent=2, sort_keys=True).encode("utf-8")
            assert (pathProject / ".vaibify/syncStatus.json").read_bytes() == baExpectedSync
        else:
            assert (pathProject / ".vaibify/syncStatus.json").read_bytes() == baOldSync
        assert (pathProject / ".vaibify/.gitignore").read_bytes() == baOldIgnore
        assert (pathProject / ".vaibify/state.json").read_bytes() != baOldState
        assert not pathlib.Path(operationJournal.fsJournalPathFor(sName)).exists()
        iExpectedRecords = 6 if bInitializeBookkeeping else 4
        iExpectedChildren = 5 if bInitializeBookkeeping else 3
        assert len(listRecords) == iExpectedRecords
        assert len({dictRow["sOperationId"] for dictRow in listRecords}) == iExpectedRecords
        assert all(dictRow["bSettled"] for dictRow in listRecords)
        assert len(listCommands) == 3 and all(dictRow["iExitCode"] == 0 for dictRow in listCommands)
        assert len(listHostChildren) == iExpectedChildren
        assert all(len(dictCommand["iaPhysicalPids"]) == 1 for dictCommand in listCommands)
        iaResultPids = [iPid for dictCommand in listCommands for iPid in dictCommand["iaPhysicalPids"]]
        assert len(set(iaResultPids)) == 3
        assert set(iaResultPids) <= {dictChild["process"].pid for dictChild in listHostChildren}
        listHostResults = [{"iPid": dictChild["process"].pid, "listArgv": dictChild["listArgv"],
            "iBeforeNs": dictChild["iBeforeNs"], "iExitCode": dictChild["process"].poll(),
            "bReaped": dictChild["process"].returncode is not None,
            "bPipeReadersSettled": dictChild["bPipeReadersSettled"]} for dictChild in listHostChildren]
        assert all(dictChild["iExitCode"] == 0 and dictChild["bReaped"] and dictChild["bPipeReadersSettled"] for dictChild in listHostResults)
        assert app.state.dictContainerOwners[sName] is recordOwner
        assert recordOwner.fileHandleLock is not None and not recordOwner.fileHandleLock.closed
        return iBefore, iAfter, {"listJournalRecords": listRecords, "listHostCommands": listCommands,
            "listHostChildren": listHostResults,
            "listStreamedOnlyHostChildren": [dictChild for dictChild in listHostResults
                if dictChild["iPid"] not in iaResultPids],
            "sHostCommandObservationScope": "THREE_FT_RESULT_WRAPPER_CALLS_WITH_ACTUAL_CHILD_PIDS_AND_ALL_PHYSICAL_HOST_CHILDREN",
            "bInitializedBookkeeping": bInitializeBookkeeping,
            "dictInitialSidecar": {"iBytes": len(baOldSync), "sSha256": hashlib.sha256(baOldSync).hexdigest()},
            "dictFinalFiles": _fdictReadFileClosure(pathProject),
            "bActualSynchronousSave": True, "bLifetimeFlockRetained": True}
    finally:
        containerLock.fnReleaseContainerLock(recordOwner.fileHandleLock)


def _fdictObserveLatency(pathCase, pathFixtures, dictCase, sMode, iOrdinal, bReference):
    import contextlib
    from vaibify.config import operationJournal
    genericObserverContext = contextlib.nullcontext(None)
    if not bReference:
        from vaibify.config import journalRustBridge
        genericObserverContext = ForwardingJournalObserver(journalRustBridge)
    bInitializeBookkeeping = dictCase.get("bInitializeBookkeeping", False)
    assert type(bInitializeBookkeeping) is bool
    dictResult = {"sRecord": ("journal-save-initialization-observation" if bInitializeBookkeeping
            else "journal-latency-observation"), "sCase": dictCase["sCase"],
        "sMode": "semantic" if bInitializeBookkeeping else sMode, "iOrdinal": iOrdinal,
        "sImplementation": "reference" if bReference else "candidate",
        "bTimingBudgetAssessed": False,
        "sAssessmentScope": ("SUPPLEMENTARY_FIRST_SAVE_SEMANTICS_EXCLUDED_FROM_FIXED22_TIMING_POOL_AND_SLO"
            if bInitializeBookkeeping else "ACTUAL_RESULT_FILE_CHILD_CLOSURE_ONLY_TIMING_GRADED_BY_FIXED_CASE_ASSESSMENT"),
        "bFirstKnownSelectedInstallationInvocationByThisWitness": (not bReference and sMode == "fresh" and iOrdinal == 0 and dictCase["sCase"] == "read-one"),
        "sFixtureSha256": hashlib.sha256((pathFixtures / dictCase["sFixture"]).read_bytes()).hexdigest()
            if dictCase["sFixture"] and not dictCase["sCase"].startswith("workflow-") else None}
    try:
        with genericObserverContext as genericObserver:
            if dictCase["sCase"].startswith(("listing-", "workflow-")):
                iBefore, iAfter, dictPostcondition = _ftObserveHttp(pathCase, pathFixtures, dictCase)
            else:
                _fnResetDirect(operationJournal, pathCase, pathFixtures, dictCase)
                iBefore = time.perf_counter_ns()
                jsonResult = _fgenericCallDirect(operationJournal, dictCase)
                iAfter = time.perf_counter_ns()
                _fnAuditDirect(operationJournal, pathCase, pathFixtures, dictCase, jsonResult)
                dictPostcondition = {"bIndependentFilePostcondition": True,
                    "dictFinalFiles": _fdictReadFileClosure(pathCase)}
            listChildren = [] if bReference else genericObserver.flistReadChildren(0)
            assert bReference or len(listChildren) == dictCase["iExpectedHelperCalls"]
            assert all(dictChild["bProfileValid"] and dictChild["iExitCode"] == 0 and dictChild["bReaped"]
                and all(dictChild["dictStreams"][sStream]["bEof"] for sStream in ("stdout", "stderr"))
                for dictChild in listChildren)
        dictResult.update({"sState": "PASS", "iBeforeNs": iBefore, "iAfterNs": iAfter,
            "iElapsedNs": iAfter - iBefore, "listChildren": listChildren,
            "iActualHelperCalls": len(listChildren), "dictPostcondition": dictPostcondition})
    except BaseException as errorCaught:
        dictResult.update({"sState": "FAIL", "sErrorType": type(errorCaught).__name__,
            "sErrorDetail": "NOT_LOGGED_POTENTIALLY_CONTAINS_JOURNAL_DATA",
            "dictFilesAfterFailure": _fdictReadFileClosure(pathCase),
            "listChildren": [] if bReference else genericObserver.flistReadChildren(0)})
        _fnEmit(dictResult)
        raise
    _fnRetainWarmObservation(dictResult)
    _fnEmit(dictResult)
    return dictResult


def _fnRequireLatencyBudgets(listRows, listCases):
    listFailed = []
    for dictCase in listCases:
        listSelected = [dictRow for dictRow in listRows if dictRow["sCase"] == dictCase["sCase"] and dictRow["sImplementation"] == "candidate"]
        listWarm = sorted(dictRow["iElapsedNs"] for dictRow in listSelected if dictRow["sMode"] == "warm")
        listFresh = [dictRow["iElapsedNs"] for dictRow in listSelected if dictRow["sMode"] == "fresh"]
        listViolations = []
        if len(listWarm) != 30 or len(listFresh) != 10:
            listViolations.append("missing or extra required observations")
        iSorted29 = listWarm[28] if len(listWarm) >= 29 else None
        iWarmMaximum = max(listWarm) if listWarm else None
        iFreshMaximum = max(listFresh) if listFresh else None
        for sMetric, iObserved, sLimit in (
            ("warm sorted observation29", iSorted29, "iWarmSortedObservation29MaximumMilliseconds"),
            ("warm maximum", iWarmMaximum, "iWarmAnyObservationMaximumMilliseconds"),
            ("fresh maximum", iFreshMaximum, "iFreshCallerAnyObservationMaximumMilliseconds"),
        ):
            if iObserved is None or iObserved > dictCase[sLimit] * 1000000:
                listViolations.append(sMetric + " exceeds or lacks its fixed bound")
        _fnEmit({"sRecord": "journal-latency-case-assessment", "sCase": dictCase["sCase"],
            "iWarmRows": len(listWarm), "iFreshRows": len(listFresh),
            "iWarmSorted29Ns": iSorted29, "iWarmMaximumNs": iWarmMaximum,
            "iFreshMaximumNs": iFreshMaximum, "bTimingBudgetAssessed": True,
            "listViolations": listViolations, "sState": "FAIL" if listViolations else "PASS"})
        if listViolations:
            listFailed.append(dictCase["sCase"])
    if listFailed:
        raise RuntimeError("fixed journal latency acceptance failed for: " + ", ".join(listFailed))


def _fpathPrepareReference(pathSourceRoot, pathScratch, dictPlan):
    pathReference = pathScratch / "reference-source"
    dictEnvironment = os.environ.copy()
    listGit = ["git", "-c", "core.hooksPath=/dev/null", "-c", "credential.helper=", "-c", "submodule.recurse=false"]
    _fbaRun([*listGit, "clone", "--local", "--no-hardlinks", "--no-checkout", pathSourceRoot, pathReference],
        pathScratch, dictEnvironment, "clone-whole-exact-h2-reference")
    _fbaRun([*listGit, "-C", pathReference, "checkout", "--detach", dictPlan["sReferenceCommit"]],
        pathScratch, dictEnvironment, "checkout-whole-exact-h2-reference")
    assert hashlib.sha256((pathReference / "vaibify/config/operationJournal.py").read_bytes()).hexdigest() == dictPlan["sReferenceJournalSha256"]
    return pathReference


def _fdictRunLatencyWorker(pathScratch, pathFixtures, pathReference, dictCase, iOrdinal, bReference):
    pathObservation = pathScratch / ("fresh-%02d-%s-%s" % (iOrdinal, dictCase["sCase"], "reference" if bReference else "candidate"))
    pathObservation.mkdir()
    pathInput = pathObservation / "input.json"
    pathInput.write_text(json.dumps({"dictCase": dictCase, "iOrdinal": iOrdinal,
        "sFixtures": str(pathFixtures), "sRoot": str(pathObservation),
        "sReference": str(pathReference) if bReference else None}))
    baOutput = _fbaRun([sys.executable, pathlib.Path(__file__).resolve(), "--latency-worker", pathInput],
        pathScratch, os.environ.copy(), "supplementary-first-save-semantic-caller"
            if dictCase.get("bInitializeBookkeeping", False) else "fresh-owned-latency-caller",
        iTimeout=600, bMetadataOutput=True)
    listRows = [json.loads(sValue) for sValue in baOutput.splitlines() if sValue.startswith(b'{"')]
    sRecord = "journal-save-initialization-observation" if dictCase.get(
        "bInitializeBookkeeping", False) else "journal-latency-observation"
    return next(dictRow for dictRow in listRows if dictRow.get("sRecord") == sRecord)



def _fnEmitHostObservation(sPhase):
    import platform
    import resource
    _fnEmit({"sRecord": "journal-latency-host-observation", "sPhase": sPhase,
        "iUtcNs": time.time_ns(), "iMonotonicNs": time.perf_counter_ns(),
        "sOperatingSystem": platform.platform(), "sInterpreterMachine": platform.machine(),
        "iCpuCount": os.cpu_count(),
        "tLoadAverage": os.getloadavg() if hasattr(os, "getloadavg") else None,
        "iMaximumResidentSetObserved": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        "sResidentSetUnits": "OS_NATIVE_MACOS_BYTES_LINUX_KIB_NOT_POOLED",
        "sCurrentMemorySwapAndOtherHostActivity": "UNAVAILABLE_NOT_INFERRED",
        "dictClock": vars(time.get_clock_info("perf_counter"))})



def _fnRequirePreparedRustToolchain(pathMode, dictEnvironment):
    sInstalledToolchains = _fbaRun(["rustup", "toolchain", "list"], pathMode, dictEnvironment,
        "observe-installed-toolchains-without-install").decode("utf-8")
    if not any(sLine.split()[0].startswith("1.92.0-") or sLine.split()[0] == "1.92.0"
               for sLine in sInstalledToolchains.splitlines() if sLine.split()):
        raise RuntimeError("the fixed Rust1.92 toolchain must already be installed by CI preparation")

def _fnEmitSourceIdentity(pathSourceRoot, pathWheel, pathScratch):
    import platform
    from vaibify.config import journalRustBridge
    dictEnvironment = os.environ.copy()
    listGit = ["git", "-c", "core.hooksPath=/dev/null", "-c", "credential.helper=", "-C", pathSourceRoot]
    sCommit = _fbaRun([*listGit, "rev-parse", "HEAD"], pathScratch, dictEnvironment,
        "observe-candidate-commit").decode().strip()
    sTree = _fbaRun([*listGit, "rev-parse", "HEAD^{tree}"], pathScratch, dictEnvironment,
        "observe-candidate-tree").decode().strip()
    _fnRequirePreparedRustToolchain(pathScratch, dictEnvironment)
    sCompiler = _fbaRun(["rustc", "+1.92.0", "-vV"], pathScratch, dictEnvironment,
        "observe-exact-rust-toolchain").decode("utf-8")
    sCargo = _fbaRun(["cargo", "+1.92.0", "--version"], pathScratch, dictEnvironment,
        "observe-exact-cargo").decode("utf-8").strip()
    pathLock = pathSourceRoot / "Cargo.lock"
    pathVendor = pathSourceRoot / "vendor"
    if not pathLock.is_file() or not pathVendor.is_dir():
        raise RuntimeError("the mandatory committed lock/vendor source closure is unavailable")
    listVendor = [(str(pathFile.relative_to(pathVendor)), hashlib.sha256(pathFile.read_bytes()).hexdigest())
        for pathFile in sorted(pathVendor.rglob("*")) if pathFile.is_file()]
    assert listVendor
    dictOrigin = journalRustBridge.fdictDescribeInstalledBackend()
    sExecutableFormat = _fbaRun(["file", "-b", dictOrigin["sExecutablePath"]], pathScratch,
        dictEnvironment, "observe-actual-installed-native-format").decode("utf-8").strip()
    sInterpreterMachine = platform.machine().lower()
    sRunnerArchitecture = os.environ.get("RUNNER_ARCH", "").lower()
    if sRunnerArchitecture == "arm64" and sInterpreterMachine not in {"arm64", "aarch64"}:
        raise RuntimeError("the translated interpreter is ineligible for the declared arm64 row")
    if sInterpreterMachine in {"arm64", "aarch64"} and not any(sPart in sExecutableFormat.lower() for sPart in ("arm64", "aarch64")):
        raise RuntimeError("the installed helper format does not contain the observed native architecture")
    if sInterpreterMachine in {"x86_64", "amd64"} and not any(sPart in sExecutableFormat.lower() for sPart in ("x86-64", "x86_64")):
        raise RuntimeError("the installed helper format does not contain the observed native architecture")
    _fnEmit({"sRecord": "journal-latency-source-identity", "sCommit": sCommit, "sTree": sTree,
        "sWheelSha256": hashlib.sha256(pathWheel.read_bytes()).hexdigest(),
        "iWheelBytes": pathWheel.stat().st_size, "dictInstalledOrigin": dictOrigin,
        "sLockSha256": hashlib.sha256(pathLock.read_bytes()).hexdigest(),
        "sVendorFileMapSha256": hashlib.sha256(json.dumps(listVendor, separators=(",", ":")).encode()).hexdigest(),
        "iVendorFiles": len(listVendor), "sRustCompiler": sCompiler, "sCargo": sCargo,
        "sExecutableFormat": sExecutableFormat, "sInterpreter": sys.executable,
        "sInterpreterVersion": sys.version, "sMachine": platform.machine(),
        "dictCiIdentity": {sName: os.environ.get(sName) for sName in
            ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "GITHUB_JOB", "RUNNER_OS", "RUNNER_ARCH")},
        "sLinkerInvocationEvidence": "ACTUAL_EXISTING_WHEEL_BUILD_LOG_REQUIRED_SEPARATELY_NOT_INFERRED_FROM_RUSTC",
        "bOriginLookupLaunchedHelper": False})

def fnCheckJournalLatency(pathScratch, pathSourceRoot, pathWheel):
    """Execute the fixed cohorts; every row is retained, with no pooling."""
    import platform
    pathFixtures = pathSourceRoot / "tests/fixtures/journalLatency"
    dictPlan = json.loads((pathFixtures / "plan.json").read_bytes())
    listCases = dictPlan["listCases"]
    pathLatency = pathScratch / "journal-latency"
    pathLatency.mkdir()
    _fnEmitSourceIdentity(pathSourceRoot, pathWheel, pathLatency)
    pathReference = _fpathPrepareReference(pathSourceRoot, pathLatency, dictPlan)
    _fnEmit({"sRecord": "journal-latency-environment", "sPython": sys.executable,
        "sPythonVersion": sys.version, "sOperatingSystem": platform.platform(),
        "sMachine": platform.machine(), "iCpuCount": os.cpu_count(),
        "tLoadAverage": os.getloadavg() if hasattr(os, "getloadavg") else None,
        "dictClock": vars(time.get_clock_info("perf_counter")),
        "sPlanSha256": hashlib.sha256((pathFixtures / "plan.json").read_bytes()).hexdigest(),
        "sReferenceCommit": dictPlan["sReferenceCommit"],
        "sMemorySwapCompilerTargetAndCiIdentity": "RETAINED_BY_EXISTING_CI_BUILD_METADATA_OR_UNAVAILABLE_NOT_INFERRED",
        "bPriorKnownHelperUseInThisWitness": False,
        "sOtherHostActivity": "UNKNOWN_NO_OS_CACHE_FLUSH_OR_TUNING"})
    listRows = []
    _fnEmitHostObservation("before-fresh-block")
    for iOrdinal in range(10):
        for dictCase in listCases:
            listImplementations = [False]
            if dictCase["bMatchedPythonReferenceTimingRequired"] or dictCase["sCase"].startswith("workflow-"):
                listImplementations = [True, False] if iOrdinal % 2 == 0 else [False, True]
            for bReference in listImplementations:
                listRows.append(_fdictRunLatencyWorker(pathLatency, pathFixtures, pathReference, dictCase, iOrdinal, bReference))
    _fnEmitHostObservation("after-fresh-block")
    _fnEmitHostObservation("before-warm-block")
    with OwnedReferenceCaller(pathLatency, pathFixtures, pathReference) as genericReference:
        for iOrdinal in range(-1, 30):
            listOrdered = listCases if iOrdinal == -1 or iOrdinal % 2 == 0 else list(reversed(listCases))
            for dictCase in listOrdered:
                listImplementations = [False]
                if dictCase["bMatchedPythonReferenceTimingRequired"] or dictCase["sCase"].startswith("workflow-"):
                    listImplementations = [True, False] if iOrdinal % 2 == 0 else [False, True]
                for bReference in listImplementations:
                    if bReference:
                        listRows.append(genericReference.fdictObserve(dictCase, iOrdinal))
                    else:
                        pathCase = pathLatency / ("warm-%02d-%s" % (iOrdinal, dictCase["sCase"]))
                        pathCase.mkdir()
                        listRows.append(_fdictObserveLatency(pathCase, pathFixtures, dictCase,
                            "warmup" if iOrdinal == -1 else "warm", iOrdinal, False))
    _fnEmitHostObservation("after-warm-block")
    _fnRequireLatencyBudgets(listRows, listCases)
    dictInitializationCase = dict(next(dictCase for dictCase in listCases
        if dictCase["sCase"] == "workflow-save-http-host-absent"))
    dictInitializationCase.update({"sCase": "workflow-save-http-host-first-save",
        "bInitializeBookkeeping": True, "iExpectedHelperCalls": 29})
    for bReference in (True, False):
        dictInitialization = _fdictRunLatencyWorker(pathLatency, pathFixtures, pathReference,
            dictInitializationCase, 0, bReference)
        assert dictInitialization["sState"] == "PASS"
        assert dictInitialization["sRecord"] == "journal-save-initialization-observation"
        assert dictInitialization["bTimingBudgetAssessed"] is False



class OwnedReferenceCaller:
    """Keep one ready Python reference caller; every helper remains one-shot."""

    def __init__(self, pathScratch, pathFixtures, pathReference):
        self.pathScratch = pathScratch
        self.pathFixtures = pathFixtures
        self.pathReference = pathReference
        self.iSequence = 0

    def __enter__(self):
        import tempfile
        self.fileStderr = tempfile.TemporaryFile()
        pathInput = self.pathScratch / "reference-session.json"
        pathInput.write_text(json.dumps({"sReference": str(self.pathReference)}))
        self.processCaller = subprocess.Popen(
            [sys.executable, str(pathlib.Path(__file__).resolve()), "--latency-session", str(pathInput)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.fileStderr,
            cwd=self.pathScratch, env=os.environ.copy())
        self.baPending = bytearray()
        return self

    def fdictObserve(self, dictCase, iOrdinal):
        import select
        self.iSequence += 1
        pathCase = self.pathScratch / ("reference-warm-%04d" % self.iSequence)
        pathCase.mkdir()
        dictInput = {"dictCase": dictCase, "iOrdinal": iOrdinal,
            "sFixtures": str(self.pathFixtures), "sRoot": str(pathCase),
            "sMode": "warmup" if iOrdinal == -1 else "warm"}
        self.processCaller.stdin.write(json.dumps(dictInput).encode() + b"\n")
        self.processCaller.stdin.flush()
        fDeadline = time.monotonic() + 600
        while time.monotonic() < fDeadline:
            if b"\n" not in self.baPending:
                listReady, _, _ = select.select([self.processCaller.stdout], [], [],
                    max(0, fDeadline - time.monotonic()))
                if not listReady:
                    break
                baChunk = os.read(self.processCaller.stdout.fileno(), 65536)
                if not baChunk:
                    raise RuntimeError("the reference caller ended before its observation")
                self.baPending.extend(baChunk)
                if len(self.baPending) > 4 * 1024 * 1024:
                    raise RuntimeError("the reference metadata row exceeded its finite bound")
                continue
            baLine, _, baRemaining = self.baPending.partition(b"\n")
            self.baPending = bytearray(baRemaining)
            if baLine.startswith(b'{"'):
                dictRow = json.loads(baLine)
                _fnEmit(dictRow)
                if dictRow.get("sRecord") == "journal-latency-observation":
                    assert dictRow["sState"] == "PASS" and dictRow["sCase"] == dictCase["sCase"]
                    assert dictRow["iOrdinal"] == iOrdinal and dictRow["sMode"] == dictInput["sMode"]
                    return dictRow
        raise RuntimeError("the owned reference caller did not settle its observation")

    def __exit__(self, *args):
        self.processCaller.stdin.close()
        try:
            iExit = self.processCaller.wait(timeout=20)
        except subprocess.TimeoutExpired:
            self.processCaller.kill()
            self.processCaller.wait(timeout=5)
            raise RuntimeError("the owned comparison caller failed to settle")
        finally:
            self.processCaller.stdout.close()
            self.fileStderr.seek(0)
            baStderr = self.fileStderr.read()
            self.fileStderr.close()
            _fnEmit({"sRecord": "reference-caller-closure", "iPid": self.processCaller.pid,
                "iExitCode": self.processCaller.returncode, "bReaped": True,
                "iStderrBytes": len(baStderr), "sStderrSha256": hashlib.sha256(baStderr).hexdigest(),
                "sRawStderr": "NOT_EMITTED_NO_JOURNAL_CONTENT_LOGGING"})
        assert iExit == 0





class InstalledBoundaryAssertion(AssertionError):
    def __init__(self, sBoundary, dictFacts):
        super().__init__(sBoundary)
        self.sBoundary = sBoundary
        self.dictFacts = dictFacts


def _fnRequireInstalledBoundary(bCondition, sBoundary, dictFacts):
    if not bCondition:
        raise InstalledBoundaryAssertion(sBoundary, dictFacts)



def _fnWriteBoundaryBaseline(pathBaseline, dictBaseline):
    baRecord = (json.dumps(dictBaseline, sort_keys=True) + "\n").encode("utf-8")
    iDescriptor = os.open(pathBaseline,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    with os.fdopen(iDescriptor, "wb") as fileRecord:
        os.fchmod(fileRecord.fileno(), 0o600)
        fileRecord.write(baRecord)
        fileRecord.flush()
        os.fsync(fileRecord.fileno())


def _fdictProbeJournalMutexFromThread(lockJournal):
    import threading
    dictProbe = {"iCallerThreadId": threading.get_ident()}

    def fnAcquireAndRelease():
        bAcquired = lockJournal.acquire(blocking=False)
        dictProbe.update({"iProbeThreadId": threading.get_ident(), "bAcquired": bAcquired})
        if bAcquired:
            lockJournal.release()

    threadProbe = threading.Thread(target=fnAcquireAndRelease)
    threadProbe.start()
    threadProbe.join(timeout=5)
    assert not threadProbe.is_alive(), "the nonblocking mutex probe thread did not settle"
    assert dictProbe["iProbeThreadId"] != dictProbe["iCallerThreadId"]
    return dictProbe


def _fdictProbeOwnerFlockFromProcess(pathLock):
    sProgram = """import fcntl,json,os,sys
with open(sys.argv[1], 'r+b') as fileLock:
    bAcquired = False
    try:
        fcntl.flock(fileLock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        bAcquired = True
    except BlockingIOError:
        pass
    finally:
        if bAcquired:
            fcntl.flock(fileLock, fcntl.LOCK_UN)
print(json.dumps({'iProbePid':os.getpid(),'bAcquired':bAcquired},sort_keys=True))
"""
    resultProbe = subprocess.run([sys.executable, "-I", "-S", "-B", "-c", sProgram,
        str(pathLock)], capture_output=True, timeout=10, check=False,
        close_fds=True, pass_fds=())
    assert resultProbe.returncode == 0 and not resultProbe.stderr, "the independent flock probe failed setup"
    dictProbe = json.loads(resultProbe.stdout)
    assert type(dictProbe) is dict and set(dictProbe) == {"iProbePid", "bAcquired"}
    assert type(dictProbe["iProbePid"]) is int and dictProbe["iProbePid"] != os.getpid()
    assert type(dictProbe["bAcquired"]) is bool
    return {"iCallerPid": os.getpid(), **dictProbe, "bProbeReaped": True,
        "iProbeExitCode": resultProbe.returncode,
        "bNonblocking": True, "bCloseFds": True, "iPassedDescriptors": 0}


def _fnRequireBoundaryLaunchKeywords(listChildren, bExpectLeak=False):
    for dictChild in listChildren:
        dictLaunch = dictChild["dictLaunchKeywords"]
        assert dictLaunch["dictExplicitPipes"] == dict.fromkeys(("stdin", "stdout", "stderr"), True)
        assert dictLaunch["bCloseFdsExplicit"] and dictLaunch["bCloseFdsTrue"] is (not bExpectLeak)
        assert dictLaunch["bPassFdsExplicit"] and dictLaunch["listPassFds"] == []


def _fnCleanOwnedBoundaryChildren(genericObserver):
    listBefore = genericObserver.flistReadChildren(0)
    iaKilledByCleanup = []
    for dictChild in genericObserver.listChildren:
        processChild = dictChild["process"]
        if processChild.poll() is None:
            iaKilledByCleanup.append(processChild.pid)
            processChild.kill()
            processChild.wait(timeout=5)
        for sStream in ("stdin", "stdout", "stderr"):
            filePipe = getattr(processChild, sStream)
            if filePipe is not None and not filePipe.closed:
                filePipe.close()
    listAfter = genericObserver.flistReadChildren(0)
    assert all(dictChild["bReaped"] and dictChild["bAllPipeHandlesClosed"] for dictChild in listAfter)
    _fnEmit({"sRecord": "journal-installed-owned-child-cleanup",
        "listChildrenBeforeCleanup": listBefore, "listChildrenAfterCleanup": listAfter,
        "iaKnownOwnedChildrenKilledByCleanup": iaKilledByCleanup,
        "sScope": "TEST_CLEANUP_ONLY_NOT_PRODUCTION_REAP_OR_PIPE_CLOSURE_CREDIT"})


_DICT_INSTALLED_C1_NEGATIVES = {
    "offload": {
        "sNative": "hung", "sPhase": "hung-async", "sBoundary": "unrelated-http-progress",
        "sSource": "vaibify/gui/registryRoutes.py",
        "sOld": "            return await fgenericAwaitJournalIo(\n                _fdictReadQuarantineExplanation, sName, dictCtx.get(\"docker\"),\n            )",
        "sNew": "            return _fdictReadQuarantineExplanation(sName, dictCtx.get(\"docker\"))",
    },
    "poll": {
        "sNative": "normal", "sPhase": "same-hub", "sBoundary": "same-hub-settle-progress",
        "sSource": "vaibify/gui/registryRoutes.py",
        "sOld": "        dictResolution = await fgenericAwaitJournalIo(\n            operationJournal.fdictResolveContainerJournal,\n            sName, dictCtx.get(\"docker\"), bPersistResolution=False,\n        )",
        "sNew": "        dictResolution = operationJournal.fdictResolveContainerJournal(\n            sName, dictCtx.get(\"docker\"), bPersistResolution=False,\n        )",
    },
    "timeout-type": {
        "sNative": "hung", "sPhase": "hung-sync-save", "sBoundary": "typed-backend-timeout",
        "sSource": "vaibify/config/journalRustBridge.py",
        "sOld": "        raise OperationJournalBackendError(_S_TIMEOUT_ERROR) from errorCaught",
        "sNew": "        raise RuntimeError(_S_TIMEOUT_ERROR) from errorCaught",
    },
    "pipe-close": {
        "sNative": "hung", "sPhase": "hung-sync-save", "sBoundary": "closed-helper-pipes",
        "sSource": "vaibify/config/journalRustBridge.py",
        "sOld": "                if filePipe is not None:\n                    filePipe.close()",
        "sNew": "                if filePipe is not None:\n                    pass",
    },
    "child-reap": {
        "sNative": "hung", "sPhase": "hung-sync-save", "sBoundary": "reaped-helper-child",
        "sSource": "vaibify/config/journalRustBridge.py",
        "sOld": "            if processChild.poll() is None:\n                processChild.kill()",
        "sNew": "            if False:\n                processChild.kill()",
    },
    "mutex-release": {
        "sNative": "hung", "sPhase": "hung-sync-save", "sBoundary": "journal-mutex-release",
        "sSource": "vaibify/config/operationJournal.py", "sFunction": "fnPromoteOperationToInFlight",
        "sOld": "    with _LOCK_JOURNAL_WRITE:",
        "sNew": "    _LOCK_JOURNAL_WRITE.acquire()\n    if True:",
    },
    "flock-release": {
        "sNative": "hung", "sPhase": "hung-sync-save", "sBoundary": "owner-flock-release",
        "sSource": "vaibify/config/containerLock.py",
        "sOld": "def fnReleaseContainerLock(fileHandle):\n    \"\"\"Release a lock previously acquired via ffileAcquireContainerLock.\"\"\"\n    try:\n        fcntl.flock(fileHandle, fcntl.LOCK_UN)\n    finally:\n        fileHandle.close()",
        "sNew": "def fnReleaseContainerLock(fileHandle):\n    \"\"\"Release a lock previously acquired via ffileAcquireContainerLock.\"\"\"\n    return None",
    },
}

def _fpathBuildInstalledControl(pathScratch, pathWheel, pathSourceRoot, sControl):
    if sControl not in {"hung", "descriptors"} | {"negative-" + sName for sName in _DICT_INSTALLED_C1_NEGATIVES}:
        raise ValueError("unknown fixed installed boundary control")
    pathMode = pathScratch / ("native-control-" + sControl)
    pathMode.mkdir()
    dictEnvironment = _fdictModeEnvironment(pathMode)
    dictEnvironment["CARGO_NET_OFFLINE"] = "true"
    dictEnvironment["RUSTUP_TOOLCHAIN"] = "1.92.0"
    pathSource = pathMode / "source"
    _fnCloneExactSource(pathSourceRoot, pathSource, pathMode, dictEnvironment)
    dictNegative = (_DICT_INSTALLED_C1_NEGATIVES[sControl[9:]]
        if sControl.startswith("negative-") else None)
    sNative = dictNegative["sNative"] if dictNegative else sControl
    pathMain = pathSource / "rust/vaibify-app/src/journalMain.rs"
    sBefore = pathMain.read_text()
    sOld = "fn main() {\n"
    assert sBefore.count(sOld) == 1
    if sNative == "hung":
        sNew = sOld + "    std::thread::sleep(std::time::Duration::from_secs(120));\n"
    elif sNative == "descriptors":
        sNew = sOld + '''    extern "C" { fn fcntl(iDescriptor: i32, iCommand: i32, ...) -> i32; }
    for iDescriptor in 3..4096 {
        if unsafe { fcntl(iDescriptor, 1) } != -1 { std::process::exit(65); }
    }
    std::thread::sleep(std::time::Duration::from_secs(10));
'''
    else:
        assert sNative == "normal"
        sNew = sOld
    pathMain.write_text(sBefore.replace(sOld, sNew))
    _fnEmit({"sRecord": "installed-control-source", "sControl": sControl,
        "sOriginalMainSha256": hashlib.sha256(sBefore.encode()).hexdigest(),
        "sMutatedMainSha256": hashlib.sha256(pathMain.read_bytes()).hexdigest(),
        "sOld": sOld, "sNew": sNew, "bBehavioralKillClaimed": False})
    dictMutation = None
    dictBaselineEvidence = None
    if dictNegative:
        pathBaseline = pathScratch / ("baseline-" + dictNegative["sPhase"] + ".json")
        baBaseline = pathBaseline.read_bytes()
        dictBaseline = json.loads(baBaseline)
        assert dictBaseline["sState"] == "PASS" and dictBaseline["sPhase"] == dictNegative["sPhase"]
        assert dictBaseline["sNative"] == sNative
        assert dictBaseline["sMainSourceSha256"] == hashlib.sha256(pathMain.read_bytes()).hexdigest()
        assert set(dictBaseline["dictSources"]) == {dictRow["sSource"] for dictRow in _DICT_INSTALLED_C1_NEGATIVES.values()}
        assert dictBaseline["dictSources"] == {sRelative: hashlib.sha256((pathSource / sRelative).read_bytes()).hexdigest()
            for sRelative in dictBaseline["dictSources"]}
        dictBaselineEvidence = {"dictReceipt": dictBaseline,
            "dictPin": {"sPath": str(pathBaseline), "iBytes": len(baBaseline),
                "sSha256": hashlib.sha256(baBaseline).hexdigest()}}
        import ast
        pathMutation = pathSource / dictNegative["sSource"]
        sOriginal = pathMutation.read_text()
        sTarget = sOriginal
        if dictNegative.get("sFunction"):
            nodeTree = ast.parse(sOriginal)
            listTargets = [nodeFunction for nodeFunction in nodeTree.body
                if isinstance(nodeFunction, ast.FunctionDef)
                and nodeFunction.name == dictNegative["sFunction"]]
            assert len(listTargets) == 1
            sTarget = ast.get_source_segment(sOriginal, listTargets[0])
        assert sTarget.count(dictNegative["sOld"]) == 1
        sMutated = sOriginal.replace(sTarget,
            sTarget.replace(dictNegative["sOld"], dictNegative["sNew"], 1), 1)
        pathMutation.write_text(sMutated)
        dictMutation = {"sSource": dictNegative["sSource"],
            "sOld": dictNegative["sOld"], "sNew": dictNegative["sNew"],
            "sOriginalSha256": hashlib.sha256(sOriginal.encode()).hexdigest(),
            "sMutantSha256": hashlib.sha256(sMutated.encode()).hexdigest(),
            "sExpectedBoundary": dictNegative["sBoundary"]}
        _fnEmit({"sRecord": "journal-installed-causal-control-source",
            "sControl": sControl, "dictMutation": dictMutation, "bBehavioralKillClaimed": False})
    dictSources = {sRelative: hashlib.sha256((pathSource / sRelative).read_bytes()).hexdigest()
        for sRelative in sorted({dictRow["sSource"] for dictRow in _DICT_INSTALLED_C1_NEGATIVES.values()})}
    pathWheels = pathMode / "wheels"
    pathWheels.mkdir()
    _fnRequirePreparedRustToolchain(pathMode, dictEnvironment)
    _fbaRun([sys._base_executable, "-m", "pip", "wheel", "--no-deps",
        "--no-build-isolation", "--check-build-dependencies", "--wheel-dir",
        pathWheels, pathSource], pathMode, dictEnvironment,
        "build-owned-exact-installed-native-control", iTimeout=1200)
    listWheels = list(pathWheels.glob("*.whl"))
    assert len(listWheels) == 1
    pathPython = _fpathCreateVirtualEnvironment(pathMode, dictEnvironment)
    _fnInstallWheel(pathPython, listWheels[0], pathMode, dictEnvironment)
    listPhases = ((dictNegative["sPhase"],) if dictNegative else
        ("hung-async", "hung-sync-save") if sControl == "hung" else ("descriptors",))
    for sPhase in listPhases:
        pathPhase = pathMode / sPhase
        pathPhase.mkdir(mode=0o700)
        pathInput = pathMode / (sPhase + "-input.json")
        pathInput.write_text(json.dumps({"sControl": sPhase, "sRoot": str(pathPhase),
            "sFixtures": str(pathSourceRoot / "tests/fixtures/journalLatency"),
            "dictExpectedSources": dictSources, "dictMutation": dictMutation,
            "dictBaselineEvidence": dictBaselineEvidence,
            "sNegativeControl": sControl[9:] if dictNegative else None}))
        baPhaseOutput = _fbaRun([pathPython, pathlib.Path(__file__).resolve(), "--boundary-worker", pathInput],
            pathMode, dictEnvironment, "actual-installed-boundary-control-" + sControl + "-" + sPhase,
            iTimeout=240, bMetadataOutput=True)
        listPhaseRecords = [json.loads(baLine) for baLine in baPhaseOutput.splitlines()
            if baLine.startswith(b'{"')]
        listSetup = [dictRow for dictRow in listPhaseRecords
            if dictRow.get("sRecord") == "journal-installed-boundary-origin"]
        assert len(listSetup) == 1 and listSetup[0]["sState"] == "SETUP_COMPLETE"
        if dictNegative:
            listKilled = [dictRow for dictRow in listPhaseRecords
                if dictRow.get("sRecord") == "journal-installed-causal-control-result"]
            assert len(listKilled) == 1 and listKilled[0]["sState"] == "KILLED"
            assert listKilled[0]["sBoundary"] == dictNegative["sBoundary"]
        else:
            sRecord = {"descriptors": "journal-installed-descriptor-boundary",
                "hung-async": "journal-installed-real-http-timeout",
                "hung-sync-save": "journal-installed-sync-save-pre-effect-timeout"}[sPhase]
            listSettled = [dictRow for dictRow in listPhaseRecords if dictRow.get("sRecord") == sRecord]
            assert len(listSettled) == 1 and listSettled[0]["sState"] == "PASS"
            if sPhase == "hung-async":
                assert listSettled[0]["bGlobalMutexReleased"]
                assert listSettled[0]["bOwnerFlockReleasedAndReacquired"]
                assert len(listSettled[0]["listChildren"]) == 3
            pathBaseline = pathScratch / ("baseline-" + sPhase + ".json")
            _fnWriteBoundaryBaseline(pathBaseline, {"sState": "PASS", "sPhase": sPhase,
                "sNative": sNative, "dictSources": dictSources,
                "sMainSourceSha256": hashlib.sha256(pathMain.read_bytes()).hexdigest(),
                "dictSetup": listSetup[0], "dictActualBaseline": listSettled[0]})
    if sControl == "descriptors":
        _fnBuildAndCheckDescriptorGuardNegative(pathSource, pathMode, dictEnvironment)
    return pathMode


def fnCheckInstalledBoundaryControls(pathScratch, pathWheel, pathSourceRoot):
    pathWait = pathScratch / "same-hub-control"
    pathWait.mkdir()
    pathInput = pathWait / "input.json"
    dictSources = {sRelative: hashlib.sha256((pathSourceRoot / sRelative).read_bytes()).hexdigest()
        for sRelative in sorted({dictRow["sSource"] for dictRow in _DICT_INSTALLED_C1_NEGATIVES.values()})}
    pathInput.write_text(json.dumps({"sControl": "same-hub", "sRoot": str(pathWait),
        "sFixtures": str(pathSourceRoot / "tests/fixtures/journalLatency"),
        "dictExpectedSources": dictSources}))
    baBaseline = _fbaRun([sys.executable, pathlib.Path(__file__).resolve(), "--boundary-worker", pathInput],
        pathWait, os.environ.copy(), "actual-installed-same-hub-settle-wait", iTimeout=60, bMetadataOutput=True)
    listRows = [json.loads(baLine) for baLine in baBaseline.splitlines() if baLine.startswith(b'{"')]
    listSetup = [dictRow for dictRow in listRows if dictRow.get("sRecord") == "journal-installed-boundary-origin"]
    listPassed = [dictRow for dictRow in listRows if dictRow.get("sRecord") == "journal-real-http-same-hub-settle-wait"]
    assert len(listSetup) == len(listPassed) == 1
    assert listSetup[0]["sState"] == "SETUP_COMPLETE" and listPassed[0]["sState"] == "PASS"
    pathBaseline = pathScratch / "baseline-same-hub.json"
    _fnWriteBoundaryBaseline(pathBaseline, {"sState": "PASS", "sPhase": "same-hub", "sNative": "normal",
        "dictSources": dictSources, "dictSetup": listSetup[0], "dictActualBaseline": listPassed[0],
        "sMainSourceSha256": hashlib.sha256((pathSourceRoot / "rust/vaibify-app/src/journalMain.rs").read_bytes()).hexdigest()})
    for sControl in ("descriptors", "hung"):
        _fpathBuildInstalledControl(pathScratch, pathWheel, pathSourceRoot, sControl)
    for sNegative in _DICT_INSTALLED_C1_NEGATIVES:
        _fpathBuildInstalledControl(pathScratch, pathWheel, pathSourceRoot, "negative-" + sNegative)


def _fnCheckInheritedDescriptors(pathRoot, bExpectLeak=False):
    import socket
    from vaibify.config import journalRustBridge, operationJournal, containerLock
    containerLock._S_LOCK_DIRECTORY = str(pathRoot / "descriptor-locks")
    operationJournal._S_JOURNAL_DIRECTORY = str(pathRoot / "descriptor-journals")
    fileOwner = containerLock.ffileAcquireContainerLock("descriptor-owned-project", 0)
    pathJournal = pathlib.Path(operationJournal.fsJournalPathFor("descriptor-owned-project"))
    pathJournal.parent.mkdir(parents=True)
    pathJournal.write_bytes(b'{"iSchemaVersion":1,"dictOperations":{}}\n')
    pathJournal.chmod(0o600)
    pathSentinel = pathRoot / "sentinel-owned-file"
    pathSentinel.write_bytes(b"an inherited descriptor must never reach the helper")
    with fileOwner, pathJournal.open("rb") as fileJournal, pathSentinel.open("rb") as fileSentinel, socket.socket() as socketSentinel:
        os.set_inheritable(fileOwner.fileno(), True)
        os.set_inheritable(fileJournal.fileno(), True)
        os.set_inheritable(fileSentinel.fileno(), True)
        os.set_inheritable(socketSentinel.fileno(), True)
        dictSentinels = {"journal": fileJournal.fileno(), "owner-flock": fileOwner.fileno(),
            "regular-file": fileSentinel.fileno(), "socket": socketSentinel.fileno()}
        assert len(set(dictSentinels.values())) == 4
        assert all(3 <= iDescriptor < 4096 for iDescriptor in dictSentinels.values())
        assert all(os.get_inheritable(iDescriptor) for iDescriptor in dictSentinels.values())
        with ForwardingJournalObserver(journalRustBridge, bObserveBackendCalls=True) as genericObserver:
            try:
                tActual = journalRustBridge.ftCallBackend("classify", [
                    {"iSchemaVersion": 1, "dictOperations": {}}])
            except journalRustBridge.OperationJournalBackendError as errorBackend:
                if not bExpectLeak:
                    raise
                assert str(errorBackend) == "The operation journal backend returned an invalid or incomplete response; this journal step was not committed."
            else:
                assert not bExpectLeak, "the broken descriptor guard did not trigger the independent installed probe"
                assert tActual == ("classify", ["valid", {}, ""])
        listChildren = genericObserver.flistReadChildren(0)
        assert len(listChildren) == 1 and listChildren[0]["bReaped"] and listChildren[0]["bReapedBeforeObservation"]
        assert listChildren[0]["iExitCode"] == (65 if bExpectLeak else 0)
        assert listChildren[0]["bProfileValid"] is (not bExpectLeak)
        _fnRequireBoundaryLaunchKeywords(listChildren, bExpectLeak)
        assert fileSentinel.read() == b"an inherited descriptor must never reach the helper"
    _fnEmit({"sRecord": "journal-installed-descriptor-boundary", "sState": "KILLED" if bExpectLeak else "PASS",
        "sProbeRange": "actual compiled fcntl F_GETFD checks descriptors3..4095",
        "bExpectDescriptorLeak": bExpectLeak, "dictActualInheritableSentinels": dictSentinels,
        "bInheritedJournalFlockRegularFileAndSocketExcluded": not bExpectLeak,
        "listChildren": listChildren,
        "sLimit": "FINITE_DESCRIPTOR_RANGE_NOT_UNBOUNDED_ALL_FD_PROOF"})


def _fnCheckHungHelperHttp(pathRoot, pathFixtures):
    import concurrent.futures
    import threading
    from unittest.mock import patch
    import urllib.error
    import urllib.request
    from fastapi import FastAPI
    from vaibify.config import journalRustBridge, operationJournal, containerLock, registryManager
    from vaibify.gui import registryRoutes, browserSession, routeScope, containerOwnership, startReservation
    from vaibify.gui.serverMiddleware import SessionTokenMiddleware
    from vaibify.gui.routes import systemRoutes
    pathJournal = pathRoot / "quarantine-journal"
    pathJournal.mkdir()
    operationJournal._S_JOURNAL_DIRECTORY = str(pathJournal)
    containerLock._S_LOCK_DIRECTORY = str(pathRoot / "quarantine-locks")
    fileOwner = containerLock.ffileAcquireContainerLock("slow-owned-project", 0)
    genericObserver = None
    try:
        pathSelected = pathlib.Path(operationJournal.fsJournalPathFor("slow-owned-project"))
        pathSelected.write_bytes((pathFixtures / "journalOne.json").read_bytes())
        pathSelected.chmod(0o600)
        baJournalBefore = pathSelected.read_bytes()
        pathRegistered = pathRoot / "declared-container-project"
        pathRegistered.mkdir()
        (pathRegistered / "vaibify.yml").write_text("projectName: slow-owned-project\n")
        pathRegistry = pathRoot / "quarantine-registry"
        registryManager._S_REGISTRY_DIRECTORY = str(pathRegistry)
        registryManager._S_REGISTRY_PATH = str(pathRegistry / "registry.json")
        registryManager._S_LOCK_PATH = str(pathRegistry / "registry.lock")
        registryManager.fnAddProject(str(pathRegistered), sMode="container")
        app = FastAPI()
        app.router.route_class = routeScope.ContainerAwareRoute
        app.add_middleware(SessionTokenMiddleware)
        app.state.dictContainerOwners = {}
        app.state.dictBrowserSessions = browserSession.fdictCreateBrowserSessionStore()
        sCapability = browserSession.fsMintBootstrapCapability(app.state.dictBrowserSessions)
        sSessionId, sCredential = browserSession.ftRedeemCapability(app.state.dictBrowserSessions, sCapability)
        recordOwner = containerOwnership.OwnerRecord("owned-lease", fileOwner,
            sContainerId="declared-distinct-container", sBrowserSessionId=sSessionId)
        recordOwner.reservation = startReservation.StartReservation("c" * 32,
            startReservation.StartTaskRecord("owned-start-task", "operation-001"))
        app.state.dictContainerOwners["slow-owned-project"] = recordOwner
        registryRoutes._fnRegisterStartContainer(app, {"docker": None})
        registryRoutes._fnRegisterQuarantineDetail(app, {"docker": None})
        systemRoutes._fnRegisterUserInfo(app)
        from vaibify.gui import pipelineServer
        pipelineServer._fnRegisterLastResortExceptionHandler(app)

        def ftRequest(sUrl, sMethod="GET"):
            try:
                with urllib.request.urlopen(urllib.request.Request(sUrl, headers={"X-Session-Token": sCredential, "X-Vaibify-Lease": recordOwner.sLeaseId}, method=sMethod), timeout=220) as response:
                    return response.status, json.load(response)
            except urllib.error.HTTPError as errorHttp:
                return errorHttp.code, json.loads(errorHttp.read())

        eventResolveEntered = threading.Event()
        fdictResolve = operationJournal.fdictResolveContainerJournal

        def fdictObserveResolve(*args, **kwargs):
            eventResolveEntered.set()
            return fdictResolve(*args, **kwargs)

        with ForwardingJournalObserver(journalRustBridge, bObserveBackendCalls=True) as genericObserver, \
                patch.object(operationJournal, "fdictResolveContainerJournal", fdictObserveResolve), \
                contextServeHttp(app) as sBase, concurrent.futures.ThreadPoolExecutor(max_workers=3) as executorRequests:
            futureMutation = executorRequests.submit(operationJournal.fnAmendInFlightHolderIdentity,
                "slow-owned-project", "operation-001", {"iOwnerGeneration": 11})
            fDeadline = time.monotonic() + 10
            while not genericObserver.listChildren and time.monotonic() < fDeadline:
                time.sleep(0.005)
            assert operationJournal._LOCK_JOURNAL_WRITE.locked() and len(genericObserver.listChildren) == 1
            futureSlow = executorRequests.submit(ftRequest, sBase + "/api/registry/slow-owned-project/quarantine")
            bResolveEntered = eventResolveEntered.wait(max(0.0, fDeadline - time.monotonic()))
            dictQueued = {"sRecord": "journal-installed-hung-queued-read", "bResolveEntered": bResolveEntered,
                "bWriterMutexHeld": operationJournal._LOCK_JOURNAL_WRITE.locked(),
                "iNativeChildren": len(genericObserver.listChildren), "bHttpDone": futureSlow.done()}
            if futureSlow.done():
                try:
                    dictQueued["iHttpStatus"] = futureSlow.result()[0]
                except Exception as errorObserved:
                    dictQueued["sHttpErrorType"] = type(errorObserved).__name__
            _fnEmit(dictQueued)
            assert bResolveEntered and not futureSlow.done()
            assert operationJournal._LOCK_JOURNAL_WRITE.locked() and len(genericObserver.listChildren) == 1
            futureCancel = executorRequests.submit(ftRequest, sBase + "/api/containers/slow-owned-project/start/cancel", "POST")
            assert not futureMutation.done() and not futureCancel.done() and not futureSlow.done()
            iBefore = time.perf_counter_ns()
            iUserCode, dictUser = ftRequest(sBase + "/api/user")
            iElapsed = time.perf_counter_ns() - iBefore
            _fnRequireInstalledBoundary(
                iUserCode == 200 and isinstance(dictUser, dict) and iElapsed < 2_000_000_000,
                "unrelated-http-progress", {"iHttpStatus": iUserCode,
                    "iElapsedNs": iElapsed, "bUserBodyDictionary": isinstance(dictUser, dict),
                    "bResolverEntered": bResolveEntered,
                    "bWriterMutexHeldAtRequest": dictQueued["bWriterMutexHeld"],
                    "bSlowHttpPendingAtRequest": not dictQueued["bHttpDone"]})
            assert operationJournal._LOCK_JOURNAL_WRITE.locked() and not futureCancel.done()
            while not recordOwner.reservation.recordStartTask.bCancelRequested and time.monotonic() < fDeadline:
                time.sleep(0.005)
            dictQueuedCancel = {"sRecord": "journal-installed-hung-queued-cancel",
                "bCancelRequested": recordOwner.reservation.recordStartTask.bCancelRequested,
                "bHttpDone": futureCancel.done(), "iNativeChildren": len(genericObserver.listChildren)}
            if futureCancel.done():
                try:
                    dictQueuedCancel["iHttpStatus"] = futureCancel.result()[0]
                except Exception as errorObserved:
                    dictQueuedCancel["sHttpErrorType"] = type(errorObserved).__name__
            _fnEmit(dictQueuedCancel)
            assert recordOwner.reservation.recordStartTask.bCancelRequested
            try:
                futureMutation.result(timeout=75)
            except Exception as errorBackend:
                _fnRequireInstalledBoundary(
                    type(errorBackend) is journalRustBridge.OperationJournalBackendError
                    and str(errorBackend) == "The operation journal backend did not finish within its bounded deadline; this journal step was not committed."
                    and isinstance(errorBackend.__cause__, TimeoutError),
                    "typed-backend-timeout", {"sErrorType": type(errorBackend).__name__,
                        "bTimeoutCause": isinstance(errorBackend.__cause__, TimeoutError)})
            else:
                raise AssertionError("the installed hung mutation did not time out")
            setDone, setPending = concurrent.futures.wait((futureSlow, futureCancel),
                timeout=75, return_when=concurrent.futures.FIRST_COMPLETED)
            assert setDone
            dictResponses = {futureRequest: futureRequest.result() for futureRequest in setDone}
            for futureRequest in setPending:
                dictResponses[futureRequest] = futureRequest.result(timeout=80)
            iSlowCode, dictSlow = dictResponses[futureSlow]
            assert iSlowCode == 503
            assert dictSlow == {"detail": "The operation journal backend did not finish within its bounded deadline; this journal step was not committed."}
            iCancelCode, dictCancel = dictResponses[futureCancel]
            assert iCancelCode == 500 and dictCancel == {"detail": "Pipeline action failed. Check server logs for details."}
        listChildren = genericObserver.flistReadChildren(0)
        assert len(listChildren) == 3 and all(dictChild["bReaped"] and dictChild["bReapedBeforeObservation"] for dictChild in listChildren)
        _fnRequireInstalledBoundary(all(dictChild["bAllPipeHandlesClosed"] for dictChild in listChildren),
            "closed-helper-pipes", {"listChildren": listChildren})
        _fnRequireBoundaryLaunchKeywords(listChildren)
        assert pathSelected.read_bytes() == baJournalBefore
        dictMutex = _fdictProbeJournalMutexFromThread(operationJournal._LOCK_JOURNAL_WRITE)
        _fnRequireInstalledBoundary(dictMutex["bAcquired"], "journal-mutex-release", dictMutex)
        assert not operationJournal._LOCK_JOURNAL_WRITE.locked()
        assert app.state.dictContainerOwners["slow-owned-project"] is recordOwner and not fileOwner.closed
        dictFlockHeld = _fdictProbeOwnerFlockFromProcess(containerLock.fsLockPathFor("slow-owned-project"))
        assert not dictFlockHeld["bAcquired"], "the valid lifetime owner lost its flock"
        _fnEmit({"sRecord": "journal-installed-hung-http-settled", "sState": "PASS",
            "iQuarantineStatus": iSlowCode, "iQueuedCancelStatus": iCancelCode,
            "iUnrelatedUserElapsedNs": iElapsed, "listChildren": listChildren,
            "bChildPipesClosed": True, "bJournalBytesUnchanged": True,
            "bGlobalMutexReleased": True,
            "sScope": "HTTP_AND_THREE_HELPERS_SETTLED_BEFORE_FLOCK_ONLY_PROBE"})
        containerLock.fnReleaseContainerLock(fileOwner)
        dictFlockReleased = _fdictProbeOwnerFlockFromProcess(containerLock.fsLockPathFor("slow-owned-project"))
        _fnRequireInstalledBoundary(dictFlockReleased["bAcquired"], "owner-flock-release", dictFlockReleased)
        assert fileOwner.closed
        _fnEmit({"sRecord": "journal-installed-real-http-timeout", "sState": "PASS",
            "iUnrelatedUserElapsedNs": iElapsed, "iQuarantineStatus": iSlowCode,
            "iQueuedCancelStatus": iCancelCode, "bRealGlobalMutexContender": True,
            "listChildren": listChildren, "bChildPipesClosed": True,
            "bJournalBytesUnchanged": True, "bGlobalMutexReleased": True,
            "bResolveEnteredWhileWriterHeld": True, "bOwnerFlockReleasedAndReacquired": True,
            "dictJournalMutexProbe": dictMutex, "dictOwnerFlockHeldProbe": dictFlockHeld,
            "dictOwnerFlockReleasedProbe": dictFlockReleased,
            "listBackendCalls": genericObserver.listBackendCalls,
            "sOwnerFlockProbe": "INDEPENDENT_PROCESS_NONBLOCKING_BEFORE_AND_AFTER_NORMAL_OWNER_RELEASE",
            "iHttpClientTimeoutSeconds": 220,
            "sExternalScope": "DECLARED_CONTAINER_METADATA_ONLY_NO_DOCKER_START_OR_SIGNAL",
            "sScope": "ACTUAL_COMPILED_INSTALLED_HUNG_CONTROL_REAL_LOOPBACK_HTTP"})
    finally:
        if genericObserver is not None:
            _fnCleanOwnedBoundaryChildren(genericObserver)
        if not fileOwner.closed:
            fileOwner.close()
        _fnEmit({"sRecord": "journal-installed-boundary-cleanup",
            "sScope": "ONLY_OBSERVED_OWNED_CHILDREN_PIPES_AND_THIS_TEST_OWNER_FLOCK",
            "bOwnerHandleClosed": fileOwner.closed,
            "listChildrenAfterCleanup": [] if genericObserver is None else genericObserver.flistReadChildren(0)})


def _fnCheckHungHelperSave(pathRoot, pathFixtures, bCleanupOwnedMutex=False):
    """Keep the legacy synchronous pre-effect timeout in its own bounded worker."""
    import urllib.error
    import urllib.request
    from vaibify.config import journalRustBridge, operationJournal, containerLock
    pathSave = pathRoot / "sync-save-timeout"
    pathSave.mkdir()
    app, dictCtx, recordOwner, pathProject, sCredential = _ftBuildHostSave(pathSave, pathFixtures)
    dictBefore = _fdictReadFileClosure(pathProject)
    import urllib.parse
    dictRequest = json.loads((pathFixtures / "workflowSaveFixture.PROPOSED.json").read_bytes())["dictRequest"]
    genericObserver = None
    bRecoveredOwnedMutex = False
    try:
        with ForwardingJournalObserver(journalRustBridge, bObserveBackendCalls=True) as genericObserver, contextServeHttp(app) as sBase:
            request = urllib.request.Request(sBase + "/api/steps/c2-owned-host-project/create?" + urllib.parse.urlencode(
                {"sToken": sCredential, "sLeaseId": recordOwner.sLeaseId}),
                data=json.dumps(dictRequest).encode(), headers={"Content-Type": "application/json",
                    "X-Session-Token": sCredential, "X-Vaibify-Lease": recordOwner.sLeaseId}, method="POST")
            try:
                urllib.request.urlopen(request, timeout=80)
            except urllib.error.HTTPError as errorHttp:
                assert errorHttp.code == 500
                dictFailure = json.loads(errorHttp.read())
                assert dictFailure == {"detail": "Pipeline action failed. Check server logs for details."}
            else:
                raise AssertionError("a pre-effect timed-out helper did not fail the save")
        listBackendCalls = genericObserver.listBackendCalls
        _fnRequireInstalledBoundary(len(listBackendCalls) == 1
            and listBackendCalls[0]["sOperation"] == "classify"
            and all(listBackendCalls[0].get(sKey) is True for sKey in
                ("bExactTimeoutType", "bExactTimeoutMessage", "bTimeoutCause")),
            "typed-backend-timeout", {"listActualBackendCalls": listBackendCalls})
        assert _fdictReadFileClosure(pathProject) == dictBefore
        dictJournal = json.loads(pathlib.Path(operationJournal.fsJournalPathFor("c2-owned-host-project")).read_bytes())
        assert len(dictJournal["dictOperations"]) == 1
        assert next(iter(dictJournal["dictOperations"].values()))["sState"] == "PREPARED"
        assert app.state.dictContainerOwners["c2-owned-host-project"] is recordOwner
        assert not recordOwner.fileHandleLock.closed
        listChildren = genericObserver.flistReadChildren(0)
        assert len(listChildren) == 1
        _fnRequireInstalledBoundary(listChildren[0]["bReaped"] and listChildren[0]["bReapedBeforeObservation"],
            "reaped-helper-child", {"listChildren": listChildren})
        _fnRequireInstalledBoundary(listChildren[0]["bAllPipeHandlesClosed"],
            "closed-helper-pipes", {"listChildren": listChildren})
        _fnRequireBoundaryLaunchKeywords(listChildren)
        dictMutex = _fdictProbeJournalMutexFromThread(operationJournal._LOCK_JOURNAL_WRITE)
        _fnRequireInstalledBoundary(dictMutex["bAcquired"], "journal-mutex-release", dictMutex)
        dictFlockHeld = _fdictProbeOwnerFlockFromProcess(containerLock.fsLockPathFor("c2-owned-host-project"))
        assert not dictFlockHeld["bAcquired"], "the valid lifetime owner lost its flock"
        containerLock.fnReleaseContainerLock(recordOwner.fileHandleLock)
        dictFlockReleased = _fdictProbeOwnerFlockFromProcess(containerLock.fsLockPathFor("c2-owned-host-project"))
        _fnRequireInstalledBoundary(dictFlockReleased["bAcquired"], "owner-flock-release", dictFlockReleased)
        assert recordOwner.fileHandleLock.closed
        _fnEmit({"sRecord": "journal-installed-sync-save-pre-effect-timeout", "sState": "PASS",
            "iHttpStatus": 500, "bOwnedFilesUnchanged": True,
            "bPreparedMarkerRetained": True, "bMutexReleased": True,
            "bLifetimeOwnerFlockRetained": True, "listChildren": listChildren,
            "listActualBackendCalls": listBackendCalls, "dictJournalMutexProbe": dictMutex,
            "dictOwnerFlockHeldProbe": dictFlockHeld, "dictOwnerFlockReleasedProbe": dictFlockReleased,
            "bOwnerFlockNormallyReleasedAndIndependentlyReacquired": True,
            "bChildPipesClosed": True,
            "bUnrelatedResponsivenessWhileLegacySyncSaveClaimed": False})
    finally:
        if genericObserver is not None:
            _fnCleanOwnedBoundaryChildren(genericObserver)
        if bCleanupOwnedMutex and operationJournal._LOCK_JOURNAL_WRITE.locked():
            operationJournal._LOCK_JOURNAL_WRITE.release()
            bRecoveredOwnedMutex = True
        if not recordOwner.fileHandleLock.closed:
            recordOwner.fileHandleLock.close()
        _fnEmit({"sRecord": "journal-installed-boundary-cleanup",
            "sScope": "ONLY_OBSERVED_OWNED_CHILDREN_PIPES_AND_THIS_TEST_OWNER_FLOCK",
            "bOwnerHandleClosed": recordOwner.fileHandleLock.closed,
            "bIsolatedMutantMutexRecovered": bRecoveredOwnedMutex,
            "listChildrenAfterCleanup": [] if genericObserver is None else genericObserver.flistReadChildren(0)})


def _fnCheckSameHubSettleWait(pathRoot, pathFixtures):
    """Real rename dry-run/settle-wait; the scheduling barrier returns no verdict."""
    import asyncio
    import threading
    import urllib.request
    import urllib.error
    from unittest.mock import patch
    from vaibify.config import operationJournal, containerLock, journalRustBridge
    from vaibify.gui import browserSession, containerOwnership, registryRoutes
    pathCase = pathRoot / "same-hub-wait"
    pathCase.mkdir()
    app, dictCtx, recordOwner, pathProject, sCredential = _ftBuildHostSave(pathCase, pathFixtures)
    sName = "c2-owned-host-project"
    # The dry-run's normal contract is an unowned project; release through its authority.
    sSession = browserSession.fsSessionIdForCredential(app.state.dictBrowserSessions, sCredential)
    assert containerOwnership.fbReleaseOwnership(app.state.dictContainerOwners,
        sName, recordOwner.sLeaseId, sBrowserSessionId=sSession,
        dictSessionOwner=app.state.dictSessionOwner)
    registryRoutes._fnRegisterRenameEnvironment(app, dictCtx)
    eventPrepared = threading.Event()
    eventResolvedBusy = threading.Event()
    eventSettled = threading.Event()
    pathEffect = pathCase / "owned-effect"
    listOriginalIds = []
    listBoundaryFailures = []
    dictBefore = _fdictReadFileClosure(pathProject)
    fnResolve = operationJournal.fdictResolveContainerJournal

    @app.middleware("http")
    async def fresponseObserveLoop(request, fnNext):
        app.state.loopOwned = asyncio.get_running_loop()
        return await fnNext(request)

    def fdictObserveBusyThenWait(*args, **kwargs):
        dictResolution = fnResolve(*args, **kwargs)
        if dictResolution["sResolution"] == "BUSY" and not eventResolvedBusy.is_set():
            eventResolvedBusy.set()
            bSettled = eventSettled.wait(1.5)
            try:
                _fnRequireInstalledBoundary(bSettled, "same-hub-settle-progress",
                    {"bActualBusyResolution": dictResolution["sResolution"] == "BUSY",
                        "bOwnedMutationPrepared": eventPrepared.is_set(),
                        "bSameLoopSettled": bSettled})
            except InstalledBoundaryAssertion as errorBoundary:
                listBoundaryFailures.append(errorBoundary)
                raise
        return dictResolution

    async def fnOwnedMutation():
        from vaibify.config.journalRustBridge import fgenericAwaitJournalIo
        sOperation = await fgenericAwaitJournalIo(operationJournal.fsPrepareOperation,
            sName, "helper", "same-hub-owned-effect")
        listOriginalIds.append(sOperation)
        await fgenericAwaitJournalIo(operationJournal.fnPromoteOperationToInFlight,
            sName, sOperation, {"iHolderPid": os.getpid(), "iHolderProcessGroup": os.getpgrp()})
        eventPrepared.set()
        try:
            while not eventResolvedBusy.is_set():
                await asyncio.sleep(0.001)
            pathEffect.write_bytes(b"the same loop completed its owned effect")
            await fgenericAwaitJournalIo(operationJournal.fnSettleOperation, sName, sOperation)
        finally:
            eventSettled.set()

    from vaibify.gui.routes import systemRoutes
    systemRoutes._fnRegisterUserInfo(app)
    genericObserver = None
    futureEffect = None
    try:
        with ForwardingJournalObserver(journalRustBridge, bObserveBackendCalls=True) as genericObserver, contextServeHttp(app) as sBase:
            try:
                with urllib.request.urlopen(urllib.request.Request(sBase + "/api/user",
                        headers={"X-Session-Token": sCredential}), timeout=10) as response:
                    assert response.status == 200
                    response.read()
                with patch.object(operationJournal, "fdictResolveContainerJournal", fdictObserveBusyThenWait):
                    futureEffect = asyncio.run_coroutine_threadsafe(fnOwnedMutation(), app.state.loopOwned)
                    assert eventPrepared.wait(10)
                    request = urllib.request.Request(sBase + "/api/registry/" + sName + "/rename",
                        data=json.dumps({"sNewName": "renamed-owned-fixture", "bDryRun": True}).encode(),
                        headers={"Content-Type": "application/json", "X-Session-Token": sCredential}, method="POST")
                    try:
                        with urllib.request.urlopen(request, timeout=10) as response:
                            assert response.status == 200
                            dictAnswer = json.load(response)
                    except urllib.error.HTTPError as errorHttp:
                        if not listBoundaryFailures:
                            raise
                        assert errorHttp.code == 500
                        listBoundaryFailures[0].dictFacts["iHttpStatus"] = errorHttp.code
                    futureEffect.result(timeout=10)
                    if listBoundaryFailures:
                        raise listBoundaryFailures[0]
            finally:
                if futureEffect is not None and not futureEffect.done():
                    eventResolvedBusy.set()
                    futureEffect.result(timeout=10)
        assert eventResolvedBusy.is_set() and eventSettled.is_set()
        assert len(listOriginalIds) == 1
        assert pathEffect.read_bytes() == b"the same loop completed its owned effect"
        assert dictAnswer["listMoves"][0] == {"sKind": "registry entry",
            "sFrom": sName, "sTo": "renamed-owned-fixture"}
        assert _fdictReadFileClosure(pathProject) == dictBefore
        assert not pathlib.Path(operationJournal.fsJournalPathFor(sName)).exists()
        listChildren = genericObserver.flistReadChildren(0)
        assert listChildren and all(dictChild["bReaped"] and dictChild["bReapedBeforeObservation"] and dictChild["bProfileValid"]
            and dictChild["iExitCode"] == 0 and dictChild["bAllPipeHandlesClosed"] for dictChild in listChildren)
        _fnRequireBoundaryLaunchKeywords(listChildren)
        _fnEmit({"sRecord": "journal-real-http-same-hub-settle-wait", "sState": "PASS",
            "bActualProductionRenameDryRunAndBusyWait": True,
            "bSameLoopOwnedMutationSettled": True, "bRenameEffectPerformed": False,
            "sSchedulingScope": "DECLARED_TEST_RETURN_BARRIER_AFTER_REAL_BUSY_RESOLUTION_NO_FAKE_VERDICT",
            "listOriginalOperationIds": listOriginalIds, "listChildren": listChildren})
    finally:
        if genericObserver is not None:
            _fnCleanOwnedBoundaryChildren(genericObserver)
            _fnEmit({"sRecord": "journal-installed-boundary-cleanup",
                "sScope": "ONLY_OBSERVED_OWNED_CHILDREN_AND_PIPES",
                "listChildrenAfterCleanup": genericObserver.flistReadChildren(0)})


_S_PARENT_EXIT_CONTROL = r'''
import hashlib,json,os,pathlib,sys
sys.path.insert(0,sys.argv[2])
from checkInstalledJournal import _DelegatingModule
from vaibify.config import containerLock,operationJournal,journalRustBridge
pathRoot=pathlib.Path(sys.argv[1])
containerLock._S_LOCK_DIRECTORY=str(pathRoot/'parent-locks')
operationJournal._S_JOURNAL_DIRECTORY=str(pathRoot/'parent-journals')
fileOwner=containerLock.ffileAcquireContainerLock('descriptor-owned-parent',0)
os.set_inheritable(fileOwner.fileno(),True)
assert 3 <= fileOwner.fileno() < 4096
moduleOriginal=journalRustBridge.subprocess
def fprocessObserveThenExit(*args,**kwargs):
    processChild=moduleOriginal.Popen(*args,**kwargs)
    dictRecord={'iParentPid':os.getpid(),'iParentProcessGroup':os.getpgrp(),
        'iHelperPid':processChild.pid,'iHelperProcessGroup':os.getpgid(processChild.pid),'listArgv':args[0],
        'sLockPath':containerLock.fsLockPathFor('descriptor-owned-parent'),
        'iInheritableOwnerDescriptor':fileOwner.fileno()}
    iDescriptor=os.open(str(pathRoot/'parent-exit.json'),os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(iDescriptor,'w') as fileRecord:
        json.dump(dictRecord,fileRecord,sort_keys=True);fileRecord.flush();os.fsync(fileRecord.fileno())
    os._exit(0)
journalRustBridge.subprocess=_DelegatingModule(moduleOriginal,Popen=fprocessObserveThenExit)
journalRustBridge.ftCallBackend('classify',[{'iSchemaVersion':1,'dictOperations':{}}])
raise AssertionError('the actual launched parent did not exit at its owned seam')
'''


def _fnCheckActualParentExitReleasesItsFlock(pathRoot):
    import fcntl
    pathParent = pathRoot / "actual-parent-exit"
    pathParent.mkdir()
    _fbaRun([sys.executable, "-c", _S_PARENT_EXIT_CONTROL, pathParent,
        pathlib.Path(__file__).resolve().parent], pathParent, os.environ.copy(),
        "actual-owned-parent-exit-at-real-helper-launch", iTimeout=20)
    dictActual = json.loads((pathParent / "parent-exit.json").read_bytes())
    iHelperPid = dictActual["iHelperPid"]
    # The installed control waits 10 seconds after its actual FD enumeration.
    os.kill(iHelperPid, 0)
    iHelperGroupAtProbe = os.getpgid(iHelperPid)
    with open(dictActual["sLockPath"], "r+b") as fileContender:
        fcntl.flock(fileContender, fcntl.LOCK_EX | fcntl.LOCK_NB)
        os.kill(iHelperPid, 0)
        assert os.getpgid(iHelperPid) == iHelperGroupAtProbe
        fcntl.flock(fileContender, fcntl.LOCK_UN)
    fDeadline = time.monotonic() + 15
    bAbsent = False
    while time.monotonic() < fDeadline:
        try:
            os.kill(iHelperPid, 0)
        except ProcessLookupError:
            bAbsent = True
            break
        time.sleep(0.01)
    assert bAbsent, "the finite owned helper did not disappear after its parent exited"
    _fnEmit({"sRecord": "journal-installed-actual-parent-exit", "sState": "PASS",
        "dictActualLaunch": dictActual, "iActualParentExitCode": 0,
        "iObservedHelperProcessGroup": iHelperGroupAtProbe, "bGroupLeadershipAssumed": False,
        "bHelperAliveWhileIndependentFlockAcquired": True,
        "bHelperNowAbsent": bAbsent, "iHelperExitCode": None,
        "sHelperExitCodeScope": "GRANDCHILD_NOT_WAITABLE_NO_EXIT_CODE_INVENTED",
        "bAdditionalSignalSent": False})


def _fnBuildAndCheckDescriptorGuardNegative(pathSource, pathMode, dictEnvironment):
    """Build/install the exact Python guard mutation; setup is never a kill."""
    pathBridge = pathSource / "vaibify/config/journalRustBridge.py"
    baBefore = pathBridge.read_bytes()
    baOld, baNew = b"close_fds=True", b"close_fds=False"
    assert baBefore.count(baOld) == 1
    pathBridge.write_bytes(baBefore.replace(baOld, baNew))
    pathNegative = pathMode / "descriptor-guard-negative"
    pathNegative.mkdir()
    pathWheels = pathNegative / "wheels"
    pathWheels.mkdir()
    dictNegativeEnvironment = _fdictModeEnvironment(pathNegative)
    dictNegativeEnvironment["CARGO_NET_OFFLINE"] = "true"
    dictNegativeEnvironment["RUSTUP_TOOLCHAIN"] = "1.92.0"
    try:
        _fbaRun([sys._base_executable, "-m", "pip", "wheel", "--no-deps",
            "--no-build-isolation", "--check-build-dependencies", "--wheel-dir",
            pathWheels, pathSource], pathNegative, dictEnvironment,
            "build-exact-descriptor-guard-negative-wheel", iTimeout=1200)
        listWheels = list(pathWheels.glob("*.whl"))
        assert len(listWheels) == 1
        pathPython = _fpathCreateVirtualEnvironment(pathNegative, dictNegativeEnvironment)
        _fnInstallWheel(pathPython, listWheels[0], pathNegative, dictNegativeEnvironment)
        pathInput = pathNegative / "input.json"
        pathInput.write_text(json.dumps({"sControl": "descriptors", "sRoot": str(pathNegative),
            "bExpectDescriptorLeak": True,
            "dictExpectedSources": {sRelative: hashlib.sha256((pathSource / sRelative).read_bytes()).hexdigest()
                for sRelative in sorted({dictRow["sSource"] for dictRow in _DICT_INSTALLED_C1_NEGATIVES.values()})},
            "sOriginalBridgeSha256": hashlib.sha256(baBefore).hexdigest(),
            "sMutantBridgeSha256": hashlib.sha256(pathBridge.read_bytes()).hexdigest()}))
        _fbaRun([pathPython, pathlib.Path(__file__).resolve(), "--boundary-worker", pathInput],
            pathNegative, dictNegativeEnvironment, "actual-installed-descriptor-guard-negative",
            iTimeout=90, bMetadataOutput=True)
    finally:
        pathBridge.write_bytes(baBefore)
        assert pathBridge.read_bytes() == baBefore
    _fnEmit({"sRecord": "journal-installed-descriptor-mutation-provenance",
        "sOld": baOld.decode(), "sNew": baNew.decode(),
        "sOriginalBridgeSha256": hashlib.sha256(baBefore).hexdigest(),
        "sMutantBridgeSha256": hashlib.sha256(baBefore.replace(baOld, baNew)).hexdigest(),
        "bSeparateActualWheelAndVenv": True, "bOriginalOwnedSourceRestored": True})

def fiMain():
    import argparse
    parserArguments = argparse.ArgumentParser(description=__doc__)
    parserGroup = parserArguments.add_mutually_exclusive_group(required=True)
    parserGroup.add_argument("--latency-worker", type=pathlib.Path)
    parserGroup.add_argument("--latency-session", type=pathlib.Path)
    parserGroup.add_argument("--boundary-worker", type=pathlib.Path)
    namespaceArguments = parserArguments.parse_args()
    pathInput = namespaceArguments.latency_worker or namespaceArguments.latency_session or namespaceArguments.boundary_worker
    dictInput = json.loads(pathInput.read_bytes())
    if dictInput.get("sReference") is not None:
        sys.path.insert(0, dictInput["sReference"])
    if namespaceArguments.boundary_worker:
        import vaibify
        from vaibify.config import journalRustBridge
        pathRoot = pathlib.Path(dictInput["sRoot"])
        pathPackage = pathlib.Path(vaibify.__file__).resolve().parent
        pathPackage.relative_to(pathlib.Path(sys.prefix).resolve())
        dictOrigin = journalRustBridge.fdictDescribeInstalledBackend()
        pathlib.Path(dictOrigin["sExecutablePath"]).resolve().relative_to(pathlib.Path(sys.prefix).resolve())
        assert journalRustBridge._F_CALL_TIMEOUT_SECONDS == 60.0
        assert journalRustBridge._F_SETTLEMENT_SECONDS == 5.0
        dictSources = {sRelative: hashlib.sha256(
            (pathPackage / sRelative.removeprefix("vaibify/")).read_bytes()).hexdigest()
            for sRelative in sorted({dictRow["sSource"] for dictRow in _DICT_INSTALLED_C1_NEGATIVES.values()})}
        dictExpectedSources = dictInput["dictExpectedSources"]
        assert type(dictExpectedSources) is dict and set(dictExpectedSources) == set(dictSources)
        assert all(dictSources[sRelative] == sDigest for sRelative, sDigest in dictExpectedSources.items())
        sNegative = dictInput.get("sNegativeControl")
        dictNegative = _DICT_INSTALLED_C1_NEGATIVES[sNegative] if sNegative is not None else None
        if dictNegative:
            assert dictInput["sControl"] == dictNegative["sPhase"]
            dictMutation = dictInput["dictMutation"]
            assert dictMutation["sSource"] == dictNegative["sSource"]
            assert dictMutation["sOld"] == dictNegative["sOld"] and dictMutation["sNew"] == dictNegative["sNew"]
            assert dictSources[dictNegative["sSource"]] == dictMutation["sMutantSha256"]
            dictBaselineEvidence = dictInput["dictBaselineEvidence"]
            dictBaseline = dictBaselineEvidence["dictReceipt"]
            assert dictBaseline["sState"] == "PASS" and dictBaseline["sPhase"] == dictNegative["sPhase"]
            assert dictBaseline["sNative"] == dictNegative["sNative"]
            assert set(dictBaseline["dictSources"]) == set(dictSources)
            assert dictBaseline["dictSources"][dictNegative["sSource"]] == dictMutation["sOriginalSha256"]
            assert all(sRelative == dictNegative["sSource"] or sDigest == dictSources[sRelative]
                for sRelative, sDigest in dictBaseline["dictSources"].items())
        _fnEmit({"sRecord": "journal-installed-boundary-origin", "sState": "SETUP_COMPLETE",
            "sControl": dictInput["sControl"], "sNegativeControl": sNegative,
            "dictActualOrigin": dictOrigin, "dictInstalledSourceSha256": dictSources,
            "bSourceFilesMatchedExpected": True, "sInterpreter": sys.executable,
            "bOwningVenvVerified": True, "bHelperLaunchedDuringOriginLookup": False,
            "iCallDeadlineSeconds": 60, "iChildSettlementSeconds": 5})
        try:
            if dictInput["sControl"] == "descriptors":
                bExpectLeak = dictInput.get("bExpectDescriptorLeak", False)
                assert type(bExpectLeak) is bool
                _fnCheckInheritedDescriptors(pathRoot, bExpectLeak)
                if not bExpectLeak:
                    _fnCheckActualParentExitReleasesItsFlock(pathRoot)
            elif dictInput["sControl"] == "same-hub":
                _fnCheckSameHubSettleWait(pathRoot, pathlib.Path(dictInput["sFixtures"]))
            elif dictInput["sControl"] == "hung-async":
                _fnCheckHungHelperHttp(pathRoot, pathlib.Path(dictInput["sFixtures"]))
            elif dictInput["sControl"] == "hung-sync-save":
                _fnCheckHungHelperSave(pathRoot, pathlib.Path(dictInput["sFixtures"]),
                    bCleanupOwnedMutex=sNegative == "mutex-release")
            else:
                raise ValueError("unknown installed boundary control phase")
        except InstalledBoundaryAssertion as errorBoundary:
            if dictNegative is None or errorBoundary.sBoundary != dictNegative["sBoundary"]:
                raise
            dictFacts = errorBoundary.dictFacts
            if sNegative == "offload":
                assert dictFacts["iHttpStatus"] == 200 and dictFacts["bUserBodyDictionary"]
                assert dictFacts["iElapsedNs"] >= 2_000_000_000
                assert all(dictFacts[sKey] for sKey in
                    ("bResolverEntered", "bWriterMutexHeldAtRequest", "bSlowHttpPendingAtRequest"))
            elif sNegative == "poll":
                assert dictFacts["bActualBusyResolution"] and dictFacts["bOwnedMutationPrepared"]
                assert dictFacts["bSameLoopSettled"] is False and dictFacts["iHttpStatus"] == 500
            elif sNegative == "timeout-type":
                listCalls = dictFacts["listActualBackendCalls"]
                assert len(listCalls) == 1 and listCalls[0]["sOperation"] == "classify"
                assert listCalls[0]["sErrorType"] == "RuntimeError"
                assert listCalls[0]["bExactTimeoutType"] is False
                assert listCalls[0]["bExactTimeoutMessage"] and listCalls[0]["bTimeoutCause"]
            elif sNegative in ("pipe-close", "child-reap"):
                listChildren = dictFacts["listChildren"]
                assert len(listChildren) == 1
                assert listChildren[0]["bReaped"] is (sNegative == "pipe-close")
                assert listChildren[0]["bReapedBeforeObservation"] is (sNegative == "pipe-close")
                assert listChildren[0]["bAllPipeHandlesClosed"] is (sNegative == "child-reap")
            elif sNegative == "mutex-release":
                assert dictFacts["bAcquired"] is False
                assert dictFacts["iCallerThreadId"] != dictFacts["iProbeThreadId"]
            elif sNegative == "flock-release":
                assert dictFacts["bAcquired"] is False and dictFacts["iProbeExitCode"] == 0
                assert dictFacts["iCallerPid"] != dictFacts["iProbePid"]
                assert dictFacts["bProbeReaped"] and dictFacts["bNonblocking"]
            else:
                raise AssertionError("unknown installed causal control")
            _fnEmit({"sRecord": "journal-installed-causal-control-result", "sState": "KILLED",
                "sControl": sNegative, "sBoundary": errorBoundary.sBoundary,
                "dictActualFailedAssertion": errorBoundary.dictFacts,
                "dictActualOrigin": dictOrigin, "dictMutation": dictMutation,
                "dictBaselineEvidence": dictBaselineEvidence,
                "bExpectedAssertionFailedAfterSetup": True,
                "bBuildImportOuterTimeoutCountedAsKill": False})
        else:
            if dictNegative is not None:
                raise AssertionError("the installed causal control survived its designated assertion")
    elif namespaceArguments.latency_session:
        for baLine in sys.stdin.buffer:
            dictInput = json.loads(baLine)
            _fdictObserveLatency(pathlib.Path(dictInput["sRoot"]), pathlib.Path(dictInput["sFixtures"]),
                dictInput["dictCase"], dictInput["sMode"], dictInput["iOrdinal"], True)
    else:
        _fdictObserveLatency(pathlib.Path(dictInput["sRoot"]), pathlib.Path(dictInput["sFixtures"]),
            dictInput["dictCase"], "fresh", dictInput["iOrdinal"], dictInput["sReference"] is not None)
    return 0


if __name__ == "__main__":
    sys.exit(fiMain())
