"""Independent ordinary-string and actual Cargo-candidate step-name contracts."""

import hashlib
import json
import os
from pathlib import Path
import re
from threading import Lock, Thread
import shutil
import signal
import stat
import subprocess
import sys
import time

import pytest

from vaibify.gui.pipelineUtils import fsSlugFromStepName, fsValidateStepName

PATH_TREE = Path(__file__).resolve().parent.parent
PATH_CASES = PATH_TREE / "tests" / "fixtures" / "stepNames" / "independentCases.json"
DICT_CASES = json.loads(PATH_CASES.read_text(encoding="utf-8"))
LIST_CASES = DICT_CASES["listCases"]
assert DICT_CASES["iSchemaVersion"] == 1 and len(LIST_CASES) == 88

# Cargo sends the workspace's compact compiler diagnostics to stderr.
# The candidate itself keeps its separate, much smaller pipe limits.
T_BUILD_OUTPUT_LIMITS = (4 * 1024 * 1024, 8 * 1024 * 1024)


def _fnDrainStepNamePipe(filePipe, pathOutput, iLimit, dictStream, dictCapture, lockOwnership):
    """Own one nonblocking pipe and its bounded raw file until drain settlement."""
    with lockOwnership:
        bOwnPipe = dictStream["sPipeOwner"] == "UNCLAIMED"
        if bOwnPipe:
            dictStream["sPipeOwner"] = "WORKER"
    if not bOwnPipe:
        dictStream["bDone"] = True
        return
    try:
        with pathOutput.open("r+b", buffering=0) as fileOutput:
            os.set_blocking(filePipe.fileno(), False)
            while True:
                try:
                    baChunk = os.read(filePipe.fileno(), 65536)
                except BlockingIOError:
                    if dictCapture["bStop"]:
                        break
                    time.sleep(0.01)
                    continue
                if not baChunk:
                    dictStream["bEof"] = True
                    break
                iRemaining = iLimit - dictStream["iBytes"]
                baKept = baChunk[:max(0, iRemaining)]
                if fileOutput.write(baKept) != len(baKept):
                    raise OSError("step-name capture wrote a partial chunk")
                dictStream["iBytes"] += len(baKept)
                if len(baChunk) > iRemaining:
                    raise RuntimeError("step-name test output exceeded its bound")
            fileOutput.flush()
            os.fsync(fileOutput.fileno())
    except BaseException as errorDrain:
        dictStream["sErrorType"] = type(errorDrain).__name__
    finally:
        try:
            filePipe.close()
        except OSError as errorClose:
            dictStream["sCloseErrorType"] = type(errorClose).__name__
        dictStream["bDone"] = True


def _ftCaptureStepNameProcess(listArguments, dictEnvironment, pathWorking, pathEvidence,
                            fTimeoutSeconds, tOutputLimits):
    """Bound one test-owned group and retain available raw bytes on every result."""
    pathEvidence.mkdir(mode=0o700)
    (pathEvidence / "command.json").write_text(
        json.dumps({"listArgv": list(map(str, listArguments)),
                    "fTimeoutSeconds": fTimeoutSeconds}, ensure_ascii=True) + "\n",
        encoding="utf-8")
    os.chmod(pathEvidence / "command.json", 0o600)
    dictPaths = {"stdout": pathEvidence / "stdout.bin", "stderr": pathEvidence / "stderr.bin"}
    for pathOutput in dictPaths.values():
        pathOutput.touch(mode=0o600, exist_ok=False)
        os.chmod(pathOutput, 0o600)
    dictStreams = {sPipe: {"iBytes": 0, "bEof": False, "bDone": False,
                         "sErrorType": None, "sCloseErrorType": None,
                         "sPipeOwner": "UNCLAIMED", "bParentClosed": False} for sPipe in dictPaths}
    dictCapture = {"bStop": False}
    lockOwnership = Lock()
    dictThreads = {}
    listCleanupErrors = []
    processChild = None
    errorFailure = None
    bKillRequested = False
    fStarted = time.monotonic()
    try:
        processChild = subprocess.Popen(
            list(map(str, listArguments)), cwd=pathWorking, env=dictEnvironment,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            bufsize=0, close_fds=True, start_new_session=True)
        for sPipe, iLimit in zip(("stdout", "stderr"), tOutputLimits):
            threadDrain = Thread(target=_fnDrainStepNamePipe,
                args=(getattr(processChild, sPipe), dictPaths[sPipe], iLimit,
                      dictStreams[sPipe], dictCapture, lockOwnership), daemon=True)
            dictThreads[sPipe] = threadDrain
            threadDrain.start()
        while True:
            if any(dictStream["sErrorType"] or dictStream["sCloseErrorType"]
                   for dictStream in dictStreams.values()):
                raise RuntimeError("step-name stream drain failed")
            if all(dictStream["bDone"] for dictStream in dictStreams.values()):
                break
            if time.monotonic() - fStarted >= fTimeoutSeconds:
                raise TimeoutError("step-name test process exceeded its capture deadline")
            processChild.poll()
            time.sleep(0.01)
        processChild.wait(timeout=max(0.001, fTimeoutSeconds - (time.monotonic() - fStarted)))
    except BaseException as errorCapture:
        errorFailure = errorCapture
        if processChild is not None and processChild.returncode is None:
            bKillRequested = True
            try:
                os.killpg(processChild.pid, signal.SIGKILL)
            except OSError as errorKill:
                listCleanupErrors.append(type(errorKill).__name__)
            try:
                processChild.wait(timeout=5)
            except (OSError, subprocess.SubprocessError) as errorWait:
                listCleanupErrors.append(type(errorWait).__name__)
    finally:
        dictCapture["bStop"] = True
        if processChild is not None:
            for sPipe in ("stdout", "stderr"):
                with lockOwnership:
                    bClosePipe = dictStreams[sPipe]["sPipeOwner"] == "UNCLAIMED"
                    if bClosePipe:
                        dictStreams[sPipe]["sPipeOwner"] = "PARENT"
                if bClosePipe:
                    try:
                        getattr(processChild, sPipe).close()
                        dictStreams[sPipe]["bParentClosed"] = getattr(processChild, sPipe).closed
                    except OSError as errorClose:
                        listCleanupErrors.append(type(errorClose).__name__)
        fDrainDeadline = time.monotonic() + 5
        for threadDrain in dictThreads.values():
            try:
                threadDrain.join(timeout=max(0, fDrainDeadline - time.monotonic()))
            except RuntimeError:
                listCleanupErrors.append("stream drain ownership was not established")
            if threadDrain.is_alive():
                listCleanupErrors.append("stream drain did not settle")
    dictEof = {sPipe: dictStream["bEof"] for sPipe, dictStream in dictStreams.items()}
    bDrainsSettled = all(dictStream["bDone"] for dictStream in dictStreams.values()) and all(
        not threadDrain.is_alive() for threadDrain in dictThreads.values())
    bStreamsSucceeded = all(not dictStream["sErrorType"] and not dictStream["sCloseErrorType"]
                           for dictStream in dictStreams.values())
    dictRecord = {
        "sRecord": "step-name-owned-process", "listArgv": list(map(str, listArguments)),
        "iPid": None if processChild is None else processChild.pid,
        "iExitCode": None if processChild is None else processChild.returncode,
        "fSeconds": time.monotonic() - fStarted,
        "dictBytes": {sPipe: dictStream["iBytes"] for sPipe, dictStream in dictStreams.items()},
        "dictEof": dictEof, "bKillRequested": bKillRequested,
        "dictStreams": dictStreams, "bDrainsSettled": bDrainsSettled,
        "listCleanupErrors": listCleanupErrors,
        "sErrorType": None if errorFailure is None else type(errorFailure).__name__,
        "dictHashes": {sPipe: (hashlib.sha256(pathFile.read_bytes()).hexdigest()
                       if sPipe not in dictThreads or (dictStreams[sPipe]["bDone"]
                           and not dictThreads[sPipe].is_alive()) else None)
                       for sPipe, pathFile in dictPaths.items()},
        "bDirectChildSettled": processChild is not None and processChild.returncode is not None,
        "bCaptureComplete": all(dictEof.values()) and bDrainsSettled and bStreamsSucceeded,
        "sSettlementScope": ("DIRECT_CHILD_AND_CAPTURED_PIPE_EOF_ONLY" if processChild is not None
            and processChild.returncode is not None and all(dictEof.values()) and bDrainsSettled
            and bStreamsSucceeded and not listCleanupErrors else "SETUP_SETTLEMENT_OR_CAPTURE_UNKNOWN")}
    (pathEvidence / "result.json").write_text(json.dumps(dictRecord, sort_keys=True) + "\n", encoding="utf-8")
    os.chmod(pathEvidence / "result.json", 0o600)
    print(json.dumps(dictRecord, sort_keys=True), flush=True)
    if errorFailure is not None or listCleanupErrors or not bDrainsSettled or not bStreamsSucceeded or processChild is None or processChild.returncode is None or not all(dictEof.values()):
        if isinstance(errorFailure, (KeyboardInterrupt, SystemExit, GeneratorExit)):
            raise errorFailure
        raise RuntimeError("INCONCLUSIVE step-name SETUP process; retain " + str(pathEvidence)) from errorFailure
    return processChild.returncode, dictPaths["stdout"].read_bytes(), dictPaths["stderr"].read_bytes()


def _fsReadStepNameSetupTool(listArguments, dictEnvironment, pathEvidence):
    iCode, baOutput, baError = _ftCaptureStepNameProcess(
        listArguments, dictEnvironment, PATH_TREE, pathEvidence, 15, (65536, 65536))
    if iCode != 0:
        raise RuntimeError("existing step-name build tool unavailable: " + baError[-2000:].decode("utf-8", "replace"))
    return baOutput.decode("utf-8").strip()


def _ftBindStepNameBuildTools(pathEvidence):
    dictEnvironment = dict(os.environ)
    for sName in list(dictEnvironment):
        if sName in {"RUSTC", "CARGO", "RUSTC_WRAPPER", "RUSTC_WORKSPACE_WRAPPER", "RUSTC_BOOTSTRAP",
                     "RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS", "CARGO_BUILD_RUSTFLAGS", "CARGO_BUILD_TARGET",
                     "CARGO_BUILD_RUSTC", "CARGO_BUILD_RUSTC_WRAPPER", "CARGO_BUILD_RUSTC_WORKSPACE_WRAPPER"} or (
                sName.startswith("CARGO_TARGET_") and sName.endswith(("_LINKER", "_RUSTFLAGS", "_RUNNER"))):
            del dictEnvironment[sName]
    dictEnvironment.update(RUSTUP_AUTO_INSTALL="0", RUSTUP_TOOLCHAIN="1.92.0", CARGO_NET_OFFLINE="true")
    dictTools = {}
    for sTool in ("rustc", "cargo"):
        sPath = _fsReadStepNameSetupTool(
            ["rustup", "which", "--toolchain", "1.92.0", sTool], dictEnvironment, pathEvidence / (sTool + "-path"))
        pathTool = Path(sPath)
        if not pathTool.is_absolute() or not pathTool.resolve(strict=True).is_file():
            raise RuntimeError("existing step-name build tool is not an absolute regular file")
        pathTool = pathTool.resolve(strict=True)
        dictTools[sTool] = {"sPath": str(pathTool), "sSha256": hashlib.sha256(pathTool.read_bytes()).hexdigest()}
    sRustc = _fsReadStepNameSetupTool([dictTools["rustc"]["sPath"], "--version", "--verbose"],
                                   dictEnvironment, pathEvidence / "rustc-version")
    if "release: 1.92.0" not in sRustc.splitlines():
        raise RuntimeError("the existing step-name compiler is not release1.92.0")
    listHosts = [sLine[6:] for sLine in sRustc.splitlines() if sLine.startswith("host: ")]
    if len(listHosts) != 1 or re.fullmatch(r"[A-Za-z0-9_-]+", listHosts[0]) is None:
        raise RuntimeError("the compiler did not report one native host target")
    sHost = listHosts[0]
    sPath = str(Path(dictTools["cargo"]["sPath"]).parent) + os.pathsep + dictEnvironment.get("PATH", "")
    sLinker = shutil.which("cc", path=sPath)
    if not sLinker:
        raise RuntimeError("the existing native linker driver is unavailable")
    pathLinker = Path(sLinker).resolve(strict=True)
    dictTools["linker"] = {"sPath": str(pathLinker), "sSha256": hashlib.sha256(pathLinker.read_bytes()).hexdigest()}
    dictEnvironment.update(PATH=sPath, RUSTC=dictTools["rustc"]["sPath"], CARGO=dictTools["cargo"]["sPath"],
                           CC=str(pathLinker), CARGO_BUILD_TARGET=sHost)
    dictEnvironment["CARGO_TARGET_" + sHost.upper().replace("-", "_") + "_LINKER"] = str(pathLinker)
    sCargo = _fsReadStepNameSetupTool([dictTools["cargo"]["sPath"], "--version", "--verbose"],
                                   dictEnvironment, pathEvidence / "cargo-version")
    if not sCargo.startswith("cargo 1.92.0 "):
        raise RuntimeError("the existing step-name Cargo is not release1.92.0")
    return dictEnvironment, dictTools, sHost


def _ftBuildStepNameCandidate(pathFixture):
    pathTools = pathFixture / "tools"
    pathTools.mkdir(mode=0o700)
    dictEnvironment, dictTools, sHost = _ftBindStepNameBuildTools(pathTools)
    pathTarget = pathFixture / "target"
    dictEnvironment["CARGO_TARGET_DIR"] = str(pathTarget)
    listInputs = [PATH_TREE / sName for sName in (
        "Cargo.toml", "Cargo.lock", "rust-toolchain.toml", ".cargo/config.toml",
        "rust/vaibify-domain/src/lib.rs", "rust/vaibify-domain/src/stepNames.rs",
        "rust/vaibify-app/Cargo.toml", "rust/vaibify-app/src/lib.rs",
        "rust/vaibify-app/src/nativeBootstrap.rs", "rust/vaibify-app/src/nativeCandidateMain.rs")]
    dictBefore = {str(pathFile.relative_to(PATH_TREE)): hashlib.sha256(pathFile.read_bytes()).hexdigest()
                  for pathFile in listInputs}
    iCode, baOutput, baError = _ftCaptureStepNameProcess(
        [dictTools["cargo"]["sPath"], "build", "--manifest-path", PATH_TREE / "Cargo.toml",
         "--package", "vaibify-app", "--bin", "vaibify-native-candidate", "--locked", "--offline",
         "--target", sHost, "--message-format=json-render-diagnostics,json-diagnostic-short"],
        dictEnvironment, PATH_TREE, pathFixture / "build", 300, T_BUILD_OUTPUT_LIMITS)
    if iCode != 0:
        raise RuntimeError("candidate build failed in SETUP: " + baError[-2000:].decode("utf-8", "replace"))
    if dictBefore != {str(pathFile.relative_to(PATH_TREE)): hashlib.sha256(pathFile.read_bytes()).hexdigest()
                      for pathFile in listInputs}:
        raise RuntimeError("candidate source changed during its SETUP build")
    listArtifacts = [json.loads(baLine) for baLine in baOutput.splitlines() if baLine.strip()]
    listCandidates = [dictArtifact for dictArtifact in listArtifacts
                      if dictArtifact.get("reason") == "compiler-artifact"
                      and dictArtifact.get("target", {}).get("name") == "vaibify-native-candidate"
                      and dictArtifact["target"].get("kind") == ["bin"]
                      and dictArtifact.get("executable")]
    if len(listCandidates) != 1:
        raise RuntimeError("Cargo did not report one actual candidate artifact")
    dictArtifact = listCandidates[0]
    pathCandidate = Path(dictArtifact["executable"])
    pathExpected = pathTarget / sHost / "debug" / "vaibify-native-candidate"
    if pathCandidate != pathExpected or pathCandidate.resolve(strict=True) != pathCandidate or (
            not pathCandidate.is_relative_to(pathTarget.resolve(strict=True))) or (
            Path(dictArtifact["target"]["src_path"]).resolve(strict=True) !=
            (PATH_TREE / "rust/vaibify-app/src/nativeCandidateMain.rs").resolve(strict=True)):
        raise RuntimeError("candidate artifact belongs to another target or source")
    if not stat.S_ISREG(pathCandidate.stat().st_mode) or not os.access(pathCandidate, os.X_OK):
        raise RuntimeError("candidate artifact is not an executable regular file")
    dictOrigin = {"sRecord": "step-name-built-candidate", "sTree": str(PATH_TREE), "sNativeHost": sHost,
                  "dictSourceHashes": dictBefore, "dictBuildTools": dictTools,
                  "sExecutable": str(pathCandidate), "sExecutableSha256": hashlib.sha256(pathCandidate.read_bytes()).hexdigest()}
    (pathFixture / "candidate-origin.json").write_text(json.dumps(dictOrigin, sort_keys=True) + "\n", encoding="utf-8")
    os.chmod(pathFixture / "candidate-origin.json", 0o600)
    print(json.dumps(dictOrigin, sort_keys=True), flush=True)
    return pathCandidate, dictEnvironment, dictOrigin


def _fiObserveClosedStepNamePipe(pathCandidate, listArguments, sStream, dictEnvironment, pathEvidence):
    """Close the read end before spawn so write failure cannot race the test."""
    pathEvidence.mkdir(mode=0o700)
    iReader, iWriter = os.pipe()
    processChild = None
    errorFailure = None
    listCleanupErrors = []
    bReaderClosed = False
    try:
        os.close(iReader)
        bReaderClosed = True
        dictStreams = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
        dictStreams[sStream] = iWriter
        processChild = subprocess.Popen(
            [str(pathCandidate), *listArguments], cwd=PATH_TREE, env=dictEnvironment,
            stdin=subprocess.DEVNULL, close_fds=True, start_new_session=True, **dictStreams)
        processChild.wait(timeout=10)
    except BaseException as errorCapture:
        errorFailure = errorCapture
        if processChild is not None and processChild.returncode is None:
            try:
                os.killpg(processChild.pid, signal.SIGKILL)
            except OSError as errorKill:
                listCleanupErrors.append(type(errorKill).__name__)
            try:
                processChild.wait(timeout=5)
            except (OSError, subprocess.SubprocessError) as errorWait:
                listCleanupErrors.append(type(errorWait).__name__)
    finally:
        if not bReaderClosed:
            try:
                os.close(iReader)
            except OSError as errorClose:
                listCleanupErrors.append(type(errorClose).__name__)
        try:
            os.close(iWriter)
        except OSError as errorClose:
            listCleanupErrors.append(type(errorClose).__name__)
    dictRecord = {"sRecord": "step-name-closed-read-end", "sStream": sStream,
                  "listArgv": [str(pathCandidate), *listArguments],
                  "bReadEndClosedBeforeSpawn": bReaderClosed,
                  "iExitCode": None if processChild is None else processChild.returncode,
                  "sErrorType": None if errorFailure is None else type(errorFailure).__name__,
                  "listCleanupErrors": listCleanupErrors, "sScope": "DIRECT_CHILD_ONLY"}
    (pathEvidence / "result.json").write_text(json.dumps(dictRecord, sort_keys=True) + "\n", encoding="utf-8")
    os.chmod(pathEvidence / "result.json", 0o600)
    print(json.dumps(dictRecord, sort_keys=True), flush=True)
    if errorFailure is not None or listCleanupErrors or processChild is None or processChild.returncode is None:
        if isinstance(errorFailure, (KeyboardInterrupt, SystemExit, GeneratorExit)):
            raise errorFailure
        raise RuntimeError("INCONCLUSIVE closed-pipe SETUP; retain " + str(pathEvidence)) from errorFailure
    return processChild.returncode


@pytest.fixture(scope="module", name="dictNativeStepNameResults")
def fdictPrepareNativeStepNameResults(request):
    """All process/build/timeout failures occur in SETUP, never a kill's CALL."""
    pathFixture = request.getfixturevalue("tmp_path_factory").mktemp("step-name-candidate").resolve(strict=True)
    os.chmod(pathFixture, 0o700)
    pathCandidate, dictEnvironment, dictOrigin = _ftBuildStepNameCandidate(pathFixture)
    listCases = [
        ("length100", ["step-name", "a" * 100]),
        ("trim-controls", ["step-name", "\x1ca\x1f"]),
        ("uppercase", ["step-name", "a"]),
        ("mixed", ["step-name", "  ab cDef  "]),
        ("labels", ["step-labels", "A", "I", "A"]),
        ("missing-name", ["step-name"]),
        ("empty-name", ["step-name", ""]),
        ("no-letter", ["step-name", "---"]),
        ("non-utf8", ["step-name", os.fsdecode(b"\xff")]),
    ]
    dictResults = {}
    for sCase, listArguments in listCases:
        tResult = _ftCaptureStepNameProcess(
            [pathCandidate, *listArguments], dictEnvironment, PATH_TREE,
            pathFixture / ("run-" + sCase), 10, (65536, 65536))
        if tResult[0] not in (0, 64):
            raise RuntimeError("candidate panic/signal/unexpected exit in SETUP, not a behavioral kill")
        dictResults[sCase] = tResult
    dictResults["closed-stdout"] = _fiObserveClosedStepNamePipe(
        pathCandidate, ["step-name", "a"], "stdout", dictEnvironment, pathFixture / "closed-stdout")
    dictResults["closed-stderr"] = _fiObserveClosedStepNamePipe(
        pathCandidate, ["step-name"], "stderr", dictEnvironment, pathFixture / "closed-stderr")
    if hashlib.sha256(pathCandidate.read_bytes()).hexdigest() != dictOrigin["sExecutableSha256"]:
        raise RuntimeError("candidate executable changed during its SETUP cases")
    return dictResults


@pytest.mark.parametrize("dictCase", LIST_CASES, ids=lambda dictCase: dictCase["sCase"])
def testThePythonNameAndSlugMatchTheIndependentCases(dictCase):
    sName = "".join(chr(iCodepoint) for iCodepoint in dictCase["listCodepoints"])
    dictExpected = dictCase["dictExpected"]
    if dictExpected["sOutcome"] == "REFUSED":
        assert dictExpected["sExceptionType"] == "ValueError"
        with pytest.raises(ValueError) as errorFailure:
            fsValidateStepName(sName)
        assert str(errorFailure.value) == dictExpected["sMessage"]
    else:
        assert dictExpected["sOutcome"] == "VALUE"
        sTrimmed = fsValidateStepName(sName)
        assert sTrimmed == dictExpected["sTrimmedName"]
        assert fsSlugFromStepName(sTrimmed) == dictExpected["sSlug"]


def testTheNativeNameAcceptsOneHundredCodepoints(dictNativeStepNameResults):
    assert dictNativeStepNameResults["length100"] == (0, ("a" * 100 + "\nA" + "a" * 99 + "\n").encode(), b"")


def testTheNativeNameTrimsPythonControlWhitespace(dictNativeStepNameResults):
    assert dictNativeStepNameResults["trim-controls"] == (0, b"a\nA\n", b"")


def testTheNativeNameCapitalizesItsFirstCharacter(dictNativeStepNameResults):
    assert dictNativeStepNameResults["uppercase"] == (0, b"a\nA\n", b"")


def testTheNativeStepNameCliPreservesLabelsAndRefusals(dictNativeStepNameResults):
    assert dictNativeStepNameResults["mixed"] == (0, b"ab cDef\nAbCDef\n", b"")
    assert dictNativeStepNameResults["labels"] == (0, b"A01 I01 A02\n", b"")
    assert dictNativeStepNameResults["missing-name"] == (64, b"", b"usage: vaibify-native-candidate step-name <name>\n")
    assert dictNativeStepNameResults["empty-name"] == (64, b"", b"The step name must not be empty\n")
    assert dictNativeStepNameResults["no-letter"] == (64, b"", b"Step names need at least one letter or digit\n")
    assert dictNativeStepNameResults["non-utf8"] == (64, b"", b"step name must be valid Unicode\n")


def testTheNativeCandidateReportsPipeWriteFailureWithoutPanicking(dictNativeStepNameResults):
    assert dictNativeStepNameResults["closed-stdout"] == 74
    assert dictNativeStepNameResults["closed-stderr"] == 74


@pytest.mark.parametrize("sPipe,iDescriptor", [("stdout", 1), ("stderr", 2)])
def testStepNameCaptureRejectsOneByteBeyondEitherLimit(tmp_path, sPipe, iDescriptor):
    """Keep the exact prefix and refuse to use a truncated capture."""
    pathEvidence = tmp_path / "overflow"
    listArguments = [sys.executable, "-c", f"import os; os.write({iDescriptor}, b'12345')"]
    tLimits = (4, 8) if sPipe == "stdout" else (8, 4)
    with pytest.raises(RuntimeError, match="INCONCLUSIVE step-name SETUP"):
        _ftCaptureStepNameProcess(
            listArguments, dict(os.environ), PATH_TREE, pathEvidence, 5, tLimits)
    dictRecord = json.loads((pathEvidence / "result.json").read_text(encoding="utf-8"))
    assert dictRecord["bDirectChildSettled"] and dictRecord["bDrainsSettled"]
    assert not dictRecord["bCaptureComplete"]
    assert dictRecord["dictStreams"][sPipe]["sErrorType"] == "RuntimeError"
    assert (pathEvidence / (sPipe + ".bin")).read_bytes() == b"1234"


def testTheStepNameCaptureClosesUnclaimedPipesWhenThreadStartRefuses(request):
    """A real child and real pipes must settle when no drain worker starts."""
    def fnRefuseThreadStart(self):
        raise RuntimeError("injected ordinary Thread.start refusal")

    request.getfixturevalue("monkeypatch").setattr(Thread, "start", fnRefuseThreadStart)
    pathEvidence = request.getfixturevalue("tmp_path").resolve(strict=True) / "start-refusal"
    with pytest.raises(RuntimeError, match="INCONCLUSIVE step-name SETUP"):
        _ftCaptureStepNameProcess(
            [sys.executable, "-c", "import time; time.sleep(30)"], dict(os.environ),
            PATH_TREE, pathEvidence, 2, (65536, 65536))
    dictRecord = json.loads((pathEvidence / "result.json").read_text(encoding="utf-8"))
    assert isinstance(dictRecord["iPid"], int) and dictRecord["iPid"] > 0
    assert dictRecord["bDirectChildSettled"] is True
    assert dictRecord["iExitCode"] is not None
    assert dictRecord["sErrorType"] == "RuntimeError"
    assert dictRecord["bCaptureComplete"] is False
    assert all(dictStream["sPipeOwner"] == "PARENT" and dictStream["bParentClosed"] is True
               for dictStream in dictRecord["dictStreams"].values())
