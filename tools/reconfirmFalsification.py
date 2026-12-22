#!/usr/bin/env python3
"""Re-confirm every falsification test still kills its recorded mutation.

This is the standing "negative control" for the test suite. For each entry
in ``tests.falsificationRegistry.LIST_FALSIFICATIONS`` it:

  1. requires the test to PASS on clean code (precondition -- asked
     once for every node id in a single pytest run, because the answer
     is the same for all of them and a separate interpreter start per
     entry doubled the wall clock; a failing batch falls back to
     per-entry checks so the offender is still named),
  2. applies ``old`` -> ``new`` in the source (``old`` must occur exactly once),
  3. requires the mutated source to still COMPILE (a mutation that breaks
     syntax would make pytest exit nonzero for the wrong reason),
  4. requires the test to then FAIL IN ITS CALL PHASE, read from the
     JUnit XML pytest writes -- a collection error, a fixture-setup or
     teardown error, or a hang is reported as "not a kill", because a
     mutation that merely stops the test from running has defended
     nothing. A JavaScript mutant must also pass ``node --check``
     before it is credited,
  5. restores the source from the in-memory original bytes.

It prints KILLED / SURVIVED / ERROR per entry, lists any
``falsification``-marked test that has no registry entry, and exits
nonzero unless every entry is KILLED and every marked test is covered.

A mutation guarded by a test that needs a FACILITY this host does not
have cannot be evaluated here, and there is no honest way to score it:
crediting it is a false kill, and the child-side requirement -- which
exists so a skip is never misread as a survivor -- turns it into an
ERROR indistinguishable from a broken guard. Such entries are reported
by name as NOT EVALUATED, with the facility named, and left out of the
denominator.

Two facilities are recognised, and the pattern generalises to a third
by adding one row to ``T_DEFERRABLE_FACILITIES``:

* a live Docker daemon (marker ``docker_live``), and
* a browser (marker ``browser``), which the frontend guards need --
  a JavaScript mutation is only observable to a test that loads the
  page, so leaving the frontend out of this harness would mean the
  one surface this repository has already shipped un-executed is also
  the one with no negative control.

Deferral is safe only because these entries ARE evaluated on the lanes
that have the facility. Set ``VAIBIFY_REQUIRE_DOCKER_DAEMON`` and
``VAIBIFY_REQUIRE_BROWSER`` on those lanes so losing the facility turns
them red instead of silently shrinking the denominator.

STRUCTURAL ISOLATION -- this harness never touches your files.
Everything runs inside a disposable git worktree checked out from HEAD
and removed on exit. The previous design mutated the real working tree
and restored it from an in-memory snapshot, which was correct in the
normal case but had two failure modes that both bit in practice:

* Running it beside any other pytest invocation made that other run
  read half-mutated source, producing failures in tests nobody
  touched. Diagnosing this as flakiness or test-order leakage is the
  natural mistake, and it has been made more than once. A snapshot
  cannot fix it -- only not mutating shared files can.
* A crash between write and restore left the developer's checkout
  mutated.

Because the worktree is checked out from HEAD, uncommitted work is NOT
included by default. Silently verifying code you do not have would
defeat the point, so a dirty tree is refused unless you pass
``--include-local-diff``, which copies tracked modifications *and*
untracked non-ignored files into the worktree first.

    python tools/reconfirmFalsification.py
    python tools/reconfirmFalsification.py --include-local-diff
    python tools/reconfirmFalsification.py --only tests/testHostCancel.py

``--only`` narrows the run to entries matching a node-id or source
substring, for the per-chunk re-confirmation the house rhythm asks for
after every commit. It filters AFTER the facility partition, so a
deferred entry is still reported as unevaluated rather than run
without its facility and scored as broken; and it declines to judge
registry completeness, saying so, because a subset cannot.
"""

import argparse
import contextlib
import itertools
import hashlib
import json
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ElementTree


REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

# The tree the mutations are applied to. Rebound by main() to the
# disposable worktree; only the registry import below reads the real
# repository.
PATH_TREE = REPO
PATH_PYTEST_PYTHON = pathlib.Path(sys.executable)
_dictMatchingInstall = {"sRoot": "", "dictEnvironment": {}, "bSettlementUnknown": False}
_T_BUILD_REQUIREMENTS = ("setuptools==82.0.1", "setuptools_scm==9.2.2", "setuptools-rust==1.12.1")

from tests.falsificationRegistry import LIST_FALSIFICATIONS  # noqa: E402
from tests.testDockerConnectionLive import (  # noqa: E402
    S_OUTCOME_FAIL,
    S_OUTCOME_PROCEED,
    _fbDaemonReachable,
    fsDaemonRequirementOutcome,
)

# The env var the Docker-live suites read to turn their convenience
# skip into a failure. Named once here, matching the CI workflows.
S_REQUIRE_DAEMON_ENV = "VAIBIFY_REQUIRE_DOCKER_DAEMON"

# The marker that says a test drives a real container, so no host
# without a daemon can evaluate the mutation guarding it.
S_LIVE_DAEMON_MARKER = "docker_live"

# The same pair for the browser lane.
S_REQUIRE_BROWSER_ENV = "VAIBIFY_REQUIRE_BROWSER"
S_BROWSER_MARKER = "browser"


def _fbPlaywrightInstalled():
    """Return True when the browser lane can actually run here."""
    import importlib.util
    return importlib.util.find_spec("playwright") is not None


# One row per facility a test may need and this host may lack:
# (marker, env var demanding it, availability probe, phrase for the
# NOT EVALUATED line). Adding a facility is adding a row.
#
# The phrase is a bare noun phrase with NO article, because it is read
# in two grammatical positions -- "needs a <phrase>" and "no <phrase>"
# -- and an article baked into it makes one of them wrong. It used to
# read "no a live Docker daemon".
#
# Each probe is wrapped rather than named directly so the lookup
# happens when the partition runs, not when this module is imported --
# otherwise a test could not substitute "no daemon" or "no browser"
# and the two tiers would be unassertable.
T_DEFERRABLE_FACILITIES = (
    (
        S_LIVE_DAEMON_MARKER, S_REQUIRE_DAEMON_ENV,
        lambda: _fbDaemonReachable(), "live Docker daemon",
    ),
    (
        S_BROWSER_MARKER, S_REQUIRE_BROWSER_ENV,
        lambda: _fbPlaywrightInstalled(), "browser",
    ),
)

# One replayed entry may take this long before it is killed and named.
# A mutant can make a test hang (a held lock, an event loop that never
# tears down); without a limit that single entry consumes the whole CI
# shard, as one did for 45 minutes.
F_DEFAULT_ENTRY_TIMEOUT_SECONDS = 600.0

# What the JUnit XML of a mutated run says happened.
S_VERDICT_CALL_FAILED = "call-failed"
S_VERDICT_ERRORED_OUTSIDE_CALL = "errored-outside-call"
S_VERDICT_NO_FAILURE = "no-failure"
S_VERDICT_UNREADABLE = "unreadable"


# The first modification time a source write is stamped with. Python,
# and pytest before 9.2 (which checks a source hash since), judge a
# cached compilation by the source's mtime in whole seconds plus its
# size, so a same-size mutation written within
# the same second as the previous version was served the PREVIOUS
# bytecode: the test passed against code it never ran, and a genuine
# kill read SURVIVED (macOS/py3.14, 2026-07-03). Every Python source
# write is therefore stamped with a time no earlier write in this run
# used, counting up from 2**31: past every real file time until 2038,
# and inside the 32 bits both caches compare. A cached compilation can
# then never be mistaken for another version of its source.
I_FIRST_SOURCE_STAMP = 2 ** 31
_iterSourceStamps = itertools.count(I_FIRST_SOURCE_STAMP)

# The one bytecode cache a harness run shares across its pytest runs,
# or "" outside one. Each run used to get an empty cache instead, which
# closed the stale-bytecode hole by recompiling vaibify and every
# dependency for every entry: a third of a browser entry's time.
_dictSharedBytecodeCache = {"sPrefix": ""}



class MatchingInstallError(RuntimeError):
    """An unevaluated build/install prerequisite, never a behavioral kill."""


class MatchingInstallSettlementError(MatchingInstallError):
    """Stop the worker and retain its owned paths when settlement is unknown."""


@contextlib.contextmanager
def _contextKeepUnsettledInstallDirectory(sPrefix, pathParent):
    sDirectory = tempfile.mkdtemp(prefix=sPrefix, dir=pathParent)
    try:
        yield sDirectory
    finally:
        if _dictMatchingInstall["bSettlementUnknown"]:
            print(f"INCONCLUSIVE: retained unsettled owned setup directory {sDirectory}", flush=True)
        else:
            shutil.rmtree(sDirectory)


def _fsRunInstallPreparation(listArgv, dictEnvironment, fDeadline):
    """Retain command evidence; unknown direct-child/EOF settlement is fatal."""
    fRemaining = fDeadline - time.monotonic()
    if fRemaining <= 0:
        raise MatchingInstallError("matching-install preparation exhausted its bound")
    processSetup = subprocess.Popen(
        [str(sArgument) for sArgument in listArgv], cwd=PATH_TREE,
        env=dictEnvironment, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        start_new_session=True,
    )
    listErrors = []
    try:
        iObservedProcessGroup = os.getpgid(processSetup.pid)
    except OSError as errorGroup:
        iObservedProcessGroup = None
        listErrors.append({"sStage": "observe-process-group", "sErrorType": type(errorGroup).__name__, "iErrno": errorGroup.errno})
    bTimedOut = False
    bCommunicationFailed = False
    errorStop = None
    bOutputComplete = False
    bStdoutAvailable = False
    bStderrAvailable = False
    bKillRequested = False
    bKillRequestSucceeded = False
    baOutput = baError = b""
    try:
        baOutput, baError = processSetup.communicate(timeout=fRemaining)
        bOutputComplete = bStdoutAvailable = bStderrAvailable = True
    except BaseException as errorInitial:
        if isinstance(errorInitial, (KeyboardInterrupt, SystemExit, GeneratorExit)):
            errorStop = errorInitial
        bCommunicationFailed = True
        bTimedOut = isinstance(errorInitial, subprocess.TimeoutExpired)
        listErrors.append({"sStage": "initial-communicate", "sErrorType": type(errorInitial).__name__, "iErrno": getattr(errorInitial, "errno", None)})
        baOutput = getattr(errorInitial, "output", None) or b""
        baError = getattr(errorInitial, "stderr", None) or b""
        bStdoutAvailable = getattr(errorInitial, "output", None) is not None
        bStderrAvailable = getattr(errorInitial, "stderr", None) is not None
        bKillRequested = True
        try:
            os.killpg(processSetup.pid, signal.SIGKILL)
            bKillRequestSucceeded = True
        except OSError as errorKill:
            listErrors.append({"sStage": "kill-request", "sErrorType": type(errorKill).__name__, "iErrno": errorKill.errno})
        try:
            baOutput, baError = processSetup.communicate(timeout=30)
            bOutputComplete = bStdoutAvailable = bStderrAvailable = True
        except BaseException as errorSettlement:
            if errorStop is None and isinstance(errorSettlement, (KeyboardInterrupt, SystemExit, GeneratorExit)):
                errorStop = errorSettlement
            listErrors.append({"sStage": "settlement-communicate", "sErrorType": type(errorSettlement).__name__, "iErrno": getattr(errorSettlement, "errno", None)})
            if getattr(errorSettlement, "output", None) is not None:
                baOutput = errorSettlement.output
                bStdoutAvailable = True
            if getattr(errorSettlement, "stderr", None) is not None:
                baError = errorSettlement.stderr
                bStderrAvailable = True
    if isinstance(baOutput, str):
        baOutput = baOutput.encode("utf-8", "surrogateescape")
    if isinstance(baError, str):
        baError = baError.encode("utf-8", "surrogateescape")
    sOutput = baOutput.decode("utf-8", "surrogateescape")
    sError = baError.decode("utf-8", "surrogateescape")
    bSettled = bOutputComplete and processSetup.returncode is not None
    if not bSettled:
        _dictMatchingInstall["bSettlementUnknown"] = True
    dictRecord = {"sRecord": "matching-install-preparation", "listArgv": list(map(str, listArgv)),
        "iPid": processSetup.pid, "iObservedProcessGroup": iObservedProcessGroup,
        "iExitCode": processSetup.returncode, "bTimedOut": bTimedOut,
        "dictOwnedPaths": {"sTree": str(PATH_TREE), "sWorkerRoot": _dictMatchingInstall["sRoot"],
            "sCargoHome": dictEnvironment.get("CARGO_HOME"), "sCargoTarget": dictEnvironment.get("CARGO_TARGET_DIR")},
        "bOutputComplete": bOutputComplete, "bStdoutAvailable": bStdoutAvailable,
        "bStderrAvailable": bStderrAvailable, "bDirectChildSettled": processSetup.returncode is not None,
        "bKillRequested": bKillRequested, "bKillRequestSucceeded": bKillRequestSucceeded, "listErrors": listErrors,
        "sSettlementScope": "DIRECT_CHILD_AND_PIPE_EOF_ONLY" if bSettled else "OWNED_SETUP_SETTLEMENT_UNKNOWN",
        "bStdoutEofKnown": bOutputComplete, "bStderrEofKnown": bOutputComplete,
        "sOutputScope": "COMPLETE_COMMUNICATE" if bOutputComplete else "AVAILABLE_PARTIAL_FAILURE_BUFFERS",
        "sStdout": sOutput, "sStderr": sError,
        "iStdoutBytes": len(baOutput), "iStderrBytes": len(baError),
        "sStdoutSha256": hashlib.sha256(baOutput).hexdigest(), "sStderrSha256": hashlib.sha256(baError).hexdigest()}
    print(json.dumps(dictRecord, ensure_ascii=True, sort_keys=True), flush=True)
    if not bSettled:
        raise MatchingInstallSettlementError("preparation direct-child/EOF settlement is unknown; worker stopped")
    if errorStop is not None:
        raise errorStop
    if bCommunicationFailed or bTimedOut or processSetup.returncode != 0:
        raise MatchingInstallError("matching-install command failed; see preparation record")
    return sOutput


def _fdictBindExistingBuildTools(dictEnvironment, fDeadline):
    """Bind and record existing native compiler/Cargo/linker, never wrappers."""
    dictSelected = dict(dictEnvironment)
    dictSelected["RUSTUP_AUTO_INSTALL"] = "0"
    listCleared = []
    for sName in list(dictSelected):
        if sName in {"RUSTC", "CARGO", "RUSTC_WRAPPER", "RUSTC_WORKSPACE_WRAPPER", "RUSTC_BOOTSTRAP",
                "RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS", "CARGO_BUILD_RUSTFLAGS", "CARGO_BUILD_TARGET",
                "CARGO_BUILD_BUILD_DIR", "CARGO_BUILD_TARGET_DIR",
                "CARGO_BUILD_RUSTC", "CARGO_BUILD_RUSTC_WRAPPER", "CARGO_BUILD_RUSTC_WORKSPACE_WRAPPER"} or (
                sName.startswith("CARGO_TARGET_") and sName.endswith(("_LINKER", "_RUSTFLAGS", "_RUNNER"))):
            listCleared.append(sName)
            del dictSelected[sName]
    dictTools = {}
    for sTool in ("rustc", "cargo"):
        sPath = _fsRunInstallPreparation(["rustup", "which", "--toolchain", "1.92.0", sTool], dictSelected, fDeadline).strip()
        pathTool = pathlib.Path(sPath).resolve(strict=True)
        if not pathlib.Path(sPath).is_absolute() or not pathTool.is_file():
            raise MatchingInstallError("the selected build tool is not an existing absolute file")
        dictTools[sTool] = {"sPath": str(pathTool), "sSha256": hashlib.sha256(pathTool.read_bytes()).hexdigest()}
    sVersion = _fsRunInstallPreparation([dictTools["rustc"]["sPath"], "--version", "--verbose"], dictSelected, fDeadline)
    if "release: 1.92.0" not in sVersion.splitlines():
        raise MatchingInstallError("the actual selected compiler is not release1.92.0")
    listHosts = [sLine[len("host: "):] for sLine in sVersion.splitlines() if sLine.startswith("host: ")]
    if len(listHosts) != 1 or re.fullmatch(r"[A-Za-z0-9_-]+", listHosts[0]) is None:
        raise MatchingInstallError("the selected compiler did not report one native host target")
    sHost = listHosts[0]
    sPath = os.path.dirname(dictTools["cargo"]["sPath"]) + os.pathsep + dictSelected.get("PATH", "")
    sLinker = shutil.which("cc", path=sPath)
    if not sLinker:
        raise MatchingInstallError("the existing native C linker driver is unavailable")
    pathLinker = pathlib.Path(sLinker).resolve(strict=True)
    dictTools["linker"] = {"sPath": str(pathLinker), "sSha256": hashlib.sha256(pathLinker.read_bytes()).hexdigest()}
    dictSelected.update(PATH=sPath, RUSTC=dictTools["rustc"]["sPath"], CARGO=dictTools["cargo"]["sPath"],
        CC=str(pathLinker), CARGO_BUILD_TARGET=sHost)
    dictSelected["CARGO_TARGET_" + sHost.upper().replace("-", "_") + "_LINKER"] = str(pathLinker)
    sCargoVersion = _fsRunInstallPreparation([dictTools["cargo"]["sPath"], "--version", "--verbose"], dictSelected, fDeadline)
    print(json.dumps({"sRecord": "matching-install-bound-build-tools", "dictTools": dictTools,
        "sRustcVersion": sVersion, "sCargoVersion": sCargoVersion, "sNativeTarget": sHost,
        "saClearedOverrideNames": sorted(listCleared), "bEnvironmentValuesDumped": False}, sort_keys=True), flush=True)
    return dictSelected


def _fnSeedNativeDependencies(pathSource, pathBaseline, dictEnvironment, fDeadline):
    """Reuse this worker's dependencies only for workspace source mutations."""
    pathRelative = pathSource.relative_to(PATH_TREE)
    if (pathRelative.suffix != ".rs" or ".." in pathRelative.parts
            or pathRelative.parts[:3] not in {
                ("rust", "vaibify-domain", "src"), ("rust", "vaibify-runtime", "src"),
                ("rust", "vaibify-app", "src")}):
        return
    if pathBaseline.is_symlink() or any(pathItem.is_symlink() for pathItem in pathBaseline.rglob("*")):
        return
    pathTarget = pathlib.Path(dictEnvironment["CARGO_TARGET_DIR"])
    shutil.copytree(pathBaseline, pathTarget, symlinks=True)
    # Force a rebuild even for same-size edits with indistinguishable file times.
    _fsRunInstallPreparation([
        dictEnvironment["CARGO"], "clean", "--offline", "--locked", "--release",
        "--target", dictEnvironment["CARGO_BUILD_TARGET"],
        "--target-dir", pathTarget, "-p", "vaibify-domain", "-p", "vaibify-runtime",
        "-p", "vaibify-app",
    ], dictEnvironment, fDeadline)


def _ftCreateMatchingInstall(pathInstall, fDeadline, pathSource=None):
    """Build one exact-tree helper in a private venv and Cargo target."""
    pathRoot = pathlib.Path(_dictMatchingInstall["sRoot"])
    pathVenv = pathInstall / "venv"
    dictEnvironment = dict(os.environ)
    dictEnvironment.pop("PYTHONPATH", None)
    dictEnvironment.pop("PYTHONHOME", None)
    dictEnvironment.pop("VIRTUAL_ENV", None)
    dictEnvironment.update({"PIP_CACHE_DIR": str(pathRoot / "pip-cache"),
        "CARGO_HOME": str(pathRoot / "cargo-home"), "CARGO_TARGET_DIR": str(pathInstall / "target"),
        "CARGO_NET_OFFLINE": "true", "RUSTUP_TOOLCHAIN": "1.92.0"})
    dictEnvironment = _fdictBindExistingBuildTools(dictEnvironment, fDeadline)
    if pathSource is not None:
        _fnSeedNativeDependencies(pathSource, pathRoot / "baseline" / "target", dictEnvironment, fDeadline)
    _fsRunInstallPreparation([sys.executable, "-m", "venv", "--system-site-packages", pathVenv], dictEnvironment, fDeadline)
    pathPython = pathVenv / "bin" / "python"
    _fsRunInstallPreparation([pathPython, "-m", "pip", "--isolated", "--disable-pip-version-check", "install", "--no-index", "--ignore-installed",
        "--find-links", pathRoot / "build-wheels", *_T_BUILD_REQUIREMENTS], dictEnvironment, fDeadline)
    _fsRunInstallPreparation([pathPython, "-m", "pip", "--isolated", "--disable-pip-version-check", "install", "--no-index", "--no-deps",
        "--no-build-isolation", "--ignore-installed", "--editable", PATH_TREE], dictEnvironment, fDeadline)
    dictEnvironment["PYTHONPATH"] = str(PATH_TREE)
    dictEnvironment["PATH"] = str(pathVenv / "bin") + os.pathsep + dictEnvironment.get("PATH", "")
    sProbe = ("import json,vaibify;from vaibify.config import journalRustBridge as b;"
        "print(json.dumps({'sImportedPath':vaibify.__file__,'dictOrigin':b.fdictDescribeInstalledBackend()}))")
    if pathSource is None:
        sProbe += ";assert b.ftCallBackend('classify',[{'iSchemaVersion':1,'dictOperations':{}}])==('classify',['valid',{},''])"
    dictProbe = json.loads(_fsRunInstallPreparation([pathPython, "-c", sProbe], dictEnvironment, fDeadline))
    if os.path.realpath(dictProbe["sImportedPath"]) != os.path.realpath(PATH_TREE / "vaibify" / "__init__.py"):
        raise MatchingInstallError("the matching-install probe imported another source tree")
    pathlib.Path(dictProbe["dictOrigin"]["sExecutablePath"]).resolve().relative_to(pathVenv.resolve())
    return str(pathPython), dictEnvironment


@contextlib.contextmanager
def _contextPrepareWorkerInstall(fTimeoutSeconds):
    """Prepare once per existing worker; no global editable reinstall."""
    global PATH_PYTEST_PYTHON
    pathPreviousPython = PATH_PYTEST_PYTHON
    with _contextKeepUnsettledInstallDirectory("matching-install-", PATH_TREE.parent) as sRoot:
        _dictMatchingInstall["sRoot"] = sRoot
        pathRoot = pathlib.Path(sRoot)
        (pathRoot / "build-wheels").mkdir()
        fDeadline = time.monotonic() + fTimeoutSeconds
        dictEnvironment = dict(os.environ, PIP_CACHE_DIR=str(pathRoot / "pip-cache"))
        dictEnvironment.pop("PYTHONPATH", None)
        dictEnvironment.pop("PYTHONHOME", None)
        try:
            _fsRunInstallPreparation([sys.executable, "-m", "pip", "--isolated", "--disable-pip-version-check", "download", "--only-binary=:all:",
                "--dest", pathRoot / "build-wheels", *_T_BUILD_REQUIREMENTS], dictEnvironment, fDeadline)
            sPython, dictEnvironment = _ftCreateMatchingInstall(pathRoot / "baseline", fDeadline)
            PATH_PYTEST_PYTHON = pathlib.Path(sPython)
            _dictMatchingInstall["dictEnvironment"] = dictEnvironment
        except (OSError, ValueError, KeyError, MatchingInstallError) as errorSetup:
            _dictMatchingInstall.update(sRoot="", dictEnvironment={})
            if isinstance(errorSetup, MatchingInstallSettlementError):
                raise
            raise MatchingInstallError(f"worker baseline installation is INCONCLUSIVE: {errorSetup}") from errorSetup
        try:
            yield
        finally:
            PATH_PYTEST_PYTHON = pathPreviousPython
            _dictMatchingInstall.update(sRoot="", dictEnvironment={})


@contextlib.contextmanager
def _contextUseNativeMutantInstall(pathSource, fTimeoutSeconds):
    """Only build-input changes require a distinct compiled mutant install."""
    global PATH_PYTEST_PYTHON
    sRelative = pathSource.relative_to(PATH_TREE).as_posix()
    bNative = sRelative.startswith(("rust/", "vendor/", ".cargo/")) or sRelative in {
        "Cargo.toml", "Cargo.lock", "rust-toolchain.toml", "pyproject.toml", "MANIFEST.in", "setup.py", "buildWheel.py"}
    if not bNative:
        yield fTimeoutSeconds
        return
    if not _dictMatchingInstall["sRoot"]:
        raise MatchingInstallError("no owned baseline installation was prepared")
    pathPreviousPython = PATH_PYTEST_PYTHON
    dictPreviousEnvironment = _dictMatchingInstall["dictEnvironment"]
    fDeadline = time.monotonic() + fTimeoutSeconds
    with _contextKeepUnsettledInstallDirectory("mutant-", _dictMatchingInstall["sRoot"]) as sInstall:
        try:
            sPython, dictEnvironment = _ftCreateMatchingInstall(pathlib.Path(sInstall), fDeadline, pathSource)
            PATH_PYTEST_PYTHON = pathlib.Path(sPython)
            _dictMatchingInstall["dictEnvironment"] = dictEnvironment
            fRemaining = fDeadline - time.monotonic()
            if fRemaining <= 0:
                raise MatchingInstallError("native mutation setup exhausted the entry bound")
        except (OSError, ValueError, KeyError, MatchingInstallError) as errorSetup:
            PATH_PYTEST_PYTHON = pathPreviousPython
            _dictMatchingInstall["dictEnvironment"] = dictPreviousEnvironment
            if isinstance(errorSetup, MatchingInstallSettlementError):
                raise
            raise MatchingInstallError(f"native mutation installation is INCONCLUSIVE: {errorSetup}") from errorSetup
        try:
            yield fRemaining
        finally:
            PATH_PYTEST_PYTHON = pathPreviousPython
            _dictMatchingInstall["dictEnvironment"] = dictPreviousEnvironment


def _fnWriteSourceWithFreshStamp(pathSource, sText):
    """Keep Python bytecode fresh without invalidating Rust between binaries."""
    pathSource.write_text(sText, encoding="utf-8")
    if pathSource.suffix == ".rs":
        # Each mutation rebuilds workspace packages in a private target.
        # Future timestamps make Cargo rebuild them again for the next binary.
        return
    iStamp = next(_iterSourceStamps)
    os.utime(pathSource, (iStamp, iStamp))


@contextlib.contextmanager
def _contextShareOneBytecodeCache():
    """Let every pytest run inside this block share one warm cache.

    Every Python source write receives a fresh timestamp through
    :func:`_fnWriteSourceWithFreshStamp` to prevent stale bytecode.
    """
    sPrefix = tempfile.mkdtemp()
    _dictSharedBytecodeCache["sPrefix"] = sPrefix
    try:
        yield sPrefix
    finally:
        _dictSharedBytecodeCache["sPrefix"] = ""
        if _dictMatchingInstall["bSettlementUnknown"]:
            print(f"INCONCLUSIVE: retained worker bytecode cache {sPrefix}", flush=True)
        else:
            _fnDiscardPycachePrefix(sPrefix, ["<the whole harness run>"])


def _fdictBuildPytestEnvironment(sPycachePrefix):
    """Return the environment every replayed pytest run is given.

    The bytecode cache (PYTHONPYCACHEPREFIX) is the run's shared one
    when there is one, and private to this pytest run otherwise; why it
    may be shared at all is told at :data:`I_FIRST_SOURCE_STAMP`.
    """
    dictEnvironment = dict(_dictMatchingInstall["dictEnvironment"] or os.environ)
    # An editable install resolves ``vaibify`` to the real checkout, so
    # without this the worktree's tests would import the very sources
    # the isolation exists to leave alone.
    dictEnvironment["PYTHONPATH"] = str(PATH_TREE)
    # A Docker-live falsification test skips when no daemon answers, and
    # a skip exits 0 -- which this harness would read as "the mutant
    # survived". Requiring the daemon turns that skip into a failure, so
    # a machine with no Docker reports an ERROR it can act on instead of
    # five phantom survivors.
    dictEnvironment[S_REQUIRE_DAEMON_ENV] = "1"
    # Same argument for the browser lane: without Playwright those
    # tests skip, a skip exits 0, and this harness would score every
    # frontend mutant as having survived.
    dictEnvironment[S_REQUIRE_BROWSER_ENV] = "1"
    dictEnvironment["PYTHONPYCACHEPREFIX"] = sPycachePrefix
    return dictEnvironment


def _ftRunPytest(listArguments, fTimeoutSeconds=None):
    """Run pytest in its own process group; return (code, stdout, bTimedOut).

    The group is what makes the limit real: a hung test's hub or
    browser child would otherwise outlive a kill of pytest alone and
    keep the pipe open, so the wait would never return.
    """
    sSharedPrefix = _dictSharedBytecodeCache["sPrefix"]
    sPycachePrefix = sSharedPrefix or tempfile.mkdtemp()
    processPytest = subprocess.Popen(
        [str(PATH_PYTEST_PYTHON), "-m", "pytest", *listArguments, "-q",
         "-p", "no:cacheprovider", "-rs"],
        cwd=PATH_TREE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, start_new_session=True,
        env=_fdictBuildPytestEnvironment(sPycachePrefix),
    )
    bTimedOut = False
    try:
        sOutput, _sError = processPytest.communicate(timeout=fTimeoutSeconds)
    except subprocess.TimeoutExpired:
        bTimedOut = True
        sOutput = _fsKillProcessGroup(processPytest)
    finally:
        if not sSharedPrefix:
            _fnDiscardPycachePrefix(sPycachePrefix, listArguments)
    return processPytest.returncode, sOutput, bTimedOut


def _fsKillProcessGroup(processPytest):
    """Kill pytest and everything it started; return what it had printed."""
    try:
        os.killpg(processPytest.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    try:
        return processPytest.communicate(timeout=30)[0] or ""
    except subprocess.TimeoutExpired:
        return ""


def _fsReadJunitVerdict(sJunitPath, sNodeId=""):
    """Only nonempty reports without setup/teardown/skips can show a kill."""
    try:
        elementRoot = ElementTree.parse(sJunitPath).getroot()
    except (OSError, ElementTree.ParseError):
        return S_VERDICT_UNREADABLE
    listCases = list(elementRoot.iter("testcase"))
    if not listCases:
        return S_VERDICT_UNREADABLE
    if sNodeId:
        sClass, sName = _ftJunitCaseOfNodeId(sNodeId)
        if any(genericCase.get("classname", "") != sClass or not (
                genericCase.get("name", "") == sName or genericCase.get("name", "").startswith(sName + "["))
                for genericCase in listCases):
            return S_VERDICT_UNREADABLE
    if any(True for _ in elementRoot.iter("error")) or any(True for _ in elementRoot.iter("skipped")):
        return S_VERDICT_ERRORED_OUTSIDE_CALL
    if any(True for _ in elementRoot.iter("failure")):
        return S_VERDICT_CALL_FAILED
    return S_VERDICT_NO_FAILURE


def _flistCollectSelectedTestCases(listNodeIds):
    """Bind concrete parameter rows before treating any selected node as clean."""
    iCode, sOutput, bTimedOut = _ftRunPytest(
        [*listNodeIds, "--collect-only"], F_DEFAULT_ENTRY_TIMEOUT_SECONDS)
    if iCode != 0 or bTimedOut:
        return None
    listCollected = [sLine.strip() for sLine in sOutput.splitlines()
        if "::" in sLine and not sLine.startswith(" ")]
    if not listCollected or len(listCollected) != len(set(listCollected)):
        return None
    for sSelected in listNodeIds:
        if not any(sCase == sSelected or sCase.startswith(sSelected + "[") or sCase.startswith(sSelected + "::")
                for sCase in listCollected):
            return None
    if any(not any(sCase == sSelected or sCase.startswith(sSelected + "[") or sCase.startswith(sSelected + "::")
            for sSelected in listNodeIds) for sCase in listCollected):
        return None
    return listCollected


def _fbJunitShowsSelectedPasses(sJunitPath, listCollectedNodeIds):
    try:
        genericRoot = ElementTree.parse(sJunitPath).getroot()
    except (OSError, ElementTree.ParseError):
        return False
    listCases = list(genericRoot.iter("testcase"))
    if not listCollectedNodeIds or not listCases or any(genericElement.tag in ("failure", "error", "skipped") for genericElement in genericRoot.iter()):
        return False
    listObserved = [(genericCase.get("classname", ""), genericCase.get("name", "")) for genericCase in listCases]
    return len(listObserved) == len(set(listObserved)) and set(listObserved) == set(map(_ftJunitCaseOfNodeId, listCollectedNodeIds))


def _fsRunMutatedTestAndJudge(sNodeId, fTimeoutSeconds):
    """Run one test against the mutated tree; return the harness status."""
    sNonCallDetails = ""
    with tempfile.TemporaryDirectory() as sJunitDirectory:
        sJunitPath = os.path.join(sJunitDirectory, "junit.xml")
        iCode, sOutput, bTimedOut = _ftRunPytest(
            [sNodeId, f"--junitxml={sJunitPath}"], fTimeoutSeconds,
        )
        sVerdict = _fsReadJunitVerdict(sJunitPath, sNodeId)
        if sVerdict == S_VERDICT_ERRORED_OUTSIDE_CALL:
            try:
                elementRoot = ElementTree.parse(sJunitPath).getroot()
                listDetails = [{"sTag": elementDetail.tag,
                    "sType": elementDetail.get("type", "")[:64],
                    "sMessage": elementDetail.get("message", "")[:256]}
                    for elementDetail in elementRoot.iter()
                    if elementDetail.tag in ("error", "skipped")]
                sNonCallDetails = json.dumps(listDetails[:4], ensure_ascii=True)
            except (OSError, ElementTree.ParseError):
                sNonCallDetails = "JUnit non-call details could not be read"
    if bTimedOut:
        return (
            f"ERROR: timed out after {fTimeoutSeconds:g}s, not a kill "
            f"(the mutated test hung): {sNodeId}"
        )
    if iCode == 0 and _fbOutputReportsASkip(sOutput):
        return (
            "ERROR: the test SKIPPED, so the mutation was never "
            "evaluated (a skip is not a surviving mutant)"
        )
    if iCode == 0 and sVerdict == S_VERDICT_NO_FAILURE:
        return "SURVIVED: test did NOT catch the mutation"
    if iCode == 1 and sVerdict == S_VERDICT_CALL_FAILED:
        print(json.dumps({
            "sRecord": "falsification-mutant-call-failure",
            "sNodeId": sNodeId, "iPytestExitCode": iCode,
            "sJunitVerdict": sVerdict,
            "sFailureSummary": _fsSummarizePytestFailure(sOutput),
        }, ensure_ascii=True), flush=True)
        return "KILLED"
    sFailureSummary = _fsSummarizePytestFailure(sOutput)
    return (
        f"ERROR: not a kill: INCONCLUSIVE pytest exit {iCode} with JUnit verdict "
        f"{sVerdict!r}; the test did not fail in its call phase"
        + (f"; pytest stdout summary: {sFailureSummary}" if sFailureSummary else "")
        + (f"; JUnit non-call details: {sNonCallDetails}" if sNonCallDetails else "")
    )


def _fnDiscardPycachePrefix(sPycachePrefix, listNodeIds):
    """Remove the bytecode cache, and never fail the run over it.

    ``TemporaryDirectory`` raised ``Directory not empty`` here the
    first time the browser entries were ever re-confirmed: a test's
    uvicorn hub or its Chromium outlived the pytest process, kept
    importing, and kept writing bytecode into this tree while it was
    being removed. The entry it was judging had already passed.

    Failing a whole lane because a leftover grandchild wrote one more
    ``.pyc`` into a throwaway cache is the wrong trade. Saying nothing
    would be the other wrong trade, so the leftover is named: it is a
    process that outlived its test, which is worth knowing about even
    though it is not this tool's to fix.
    """
    try:
        shutil.rmtree(sPycachePrefix)
    except OSError as error:
        print(
            f"note: left the bytecode cache {sPycachePrefix} behind "
            f"({error}). Something these tests started was still "
            f"writing into it after pytest exited: {listNodeIds}. "
            f"What it had written: {_flistNameCacheContents(sPycachePrefix)}"
        )


def _flistNameCacheContents(sPycachePrefix):
    """Return the first few paths under the cache, for diagnosis.

    The leftover tree mirrors the source path of whatever was still
    importing, so its contents name the process that outlived its
    test. Without this the note says only that SOMETHING leaked, which
    is what the first occurrence said -- and three attempts to
    reproduce it from that description found nothing.
    """
    listFound = []
    for pathEntry in pathlib.Path(sPycachePrefix).rglob("*.pyc"):
        listFound.append(str(pathEntry.relative_to(sPycachePrefix)))
        if len(listFound) >= 5:
            break
    return listFound or ["<nothing readable>"]


def _fbOutputReportsASkip(sOutput):
    """Return True when pytest's summary line counts a skip."""
    return bool(re.search(r"\b\d+ skipped\b", sOutput or ""))


def _fbMutationCompiles(sMutated, pathSource):
    """Return True when the mutated Python source is still syntactically valid.

    The check separates "the test failed because of the mutation" from
    "the test failed because the file no longer parses". Other source
    types are judged by :func:`_fsDescribeSyntaxProblem`, which knows
    how to ask node about JavaScript; a shell hook or a template is
    accepted unparsed, and is still only credited on a call-phase
    failure.
    """
    if pathSource.suffix != ".py":
        return True
    try:
        compile(sMutated, str(pathSource), "exec")
        return True
    except SyntaxError:
        return False


def _fsFindNodeExecutable():
    """Return a node binary: the one on PATH, else Playwright's bundled one."""
    sOnPath = shutil.which("node")
    if sOnPath:
        return sOnPath
    import importlib.util
    specPlaywright = importlib.util.find_spec("playwright")
    if specPlaywright is None or not specPlaywright.submodule_search_locations:
        return ""
    pathBundled = pathlib.Path(
        list(specPlaywright.submodule_search_locations)[0], "driver", "node",
    )
    return str(pathBundled) if pathBundled.exists() else ""


def _fsDescribeJavaScriptSyntaxProblem(sMutated):
    """Return "" when node parses the JavaScript, else why it does not.

    A typo in a JS mutant makes the page fail to load, so every browser
    test fails and the entry reads as a kill. 175 entries are credited
    to browser tests; none of them had ever had its mutant parsed.
    """
    sNode = _fsFindNodeExecutable()
    if not sNode:
        return (
            "no node executable on PATH or bundled with Playwright, so "
            "a JavaScript mutant cannot be syntax-checked"
        )
    with tempfile.TemporaryDirectory() as sDirectory:
        pathScript = pathlib.Path(sDirectory, "mutant.js")
        pathScript.write_text(sMutated, encoding="utf-8")
        result = subprocess.run(
            [sNode, "--check", str(pathScript)],
            capture_output=True, text=True, timeout=60,
        )
    return "" if result.returncode == 0 else result.stderr.strip()[:300]


def _fsDescribeSyntaxProblem(sMutated, pathSource):
    """Return "" when the mutant parses, else a short reason it does not."""
    if pathSource.suffix == ".js":
        return _fsDescribeJavaScriptSyntaxProblem(sMutated)
    if not _fbMutationCompiles(sMutated, pathSource):
        return "the Python mutation does not compile"
    return ""


def _fsetSelectPreconditionSuspects(listEntries):
    """Return the node ids whose clean-code pass the batch did not show.

    The precondition -- "this test passes before the mutation" -- is
    identical for every entry and costs a full interpreter start plus a
    vaibify import each time it is checked separately. Asking it once
    for all node ids halves the process count for the whole run, which
    is the difference between finishing inside CI's ceiling and timing
    out. Only the tests the batch did not pass are checked again alone,
    so one flake costs one rerun. Re-checking EVERY entry after any
    failure doubled the run and timed it out with the offender unnamed.
    When the batch failed and its report cannot say which test did,
    every entry is a suspect.
    """
    listNodeIds = sorted({entry.nodeid for entry in listEntries})
    if not listNodeIds:
        return set()
    listCollectedNodeIds = _flistCollectSelectedTestCases(listNodeIds)
    if listCollectedNodeIds is None:
        return set(listNodeIds)
    with tempfile.TemporaryDirectory() as sJunitDirectory:
        sJunitPath = os.path.join(sJunitDirectory, "junit.xml")
        iCode, sOutput, bTimedOut = _ftRunPytest(
            [*listNodeIds, f"--junitxml={sJunitPath}"])
        if iCode == 0 and not bTimedOut and not _fbOutputReportsASkip(
                sOutput) and _fbJunitShowsSelectedPasses(sJunitPath, listCollectedNodeIds):
            return set()
        setSuspects = _fsetReadUnpassedNodeIds(sJunitPath, listNodeIds, listCollectedNodeIds)
    if not setSuspects:
        print("batched precondition run failed and its report names no "
              "registered test; every entry re-checks its own precondition")
        return set(listNodeIds)
    print(f"batched precondition run did not pass {len(setSuspects)} "
          "test(s); each re-checks its own precondition:")
    for sNodeId in sorted(setSuspects):
        print(f"  {sNodeId}", flush=True)
    return setSuspects


def _fsetReadUnpassedNodeIds(sJunitPath, listNodeIds, listCollectedNodeIds=None):
    """Every selector not fully demonstrated passing remains a suspect."""
    if listCollectedNodeIds is None:
        listCollectedNodeIds = listNodeIds
    if not listCollectedNodeIds:
        return set()
    try:
        genericRoot = ElementTree.parse(sJunitPath).getroot()
    except (OSError, ElementTree.ParseError):
        return set()
    setExpected = set(map(_ftJunitCaseOfNodeId, listCollectedNodeIds))
    setSeen = set()
    setClean = set()
    for genericCase in genericRoot.iter("testcase"):
        tCase = (genericCase.get("classname", ""), genericCase.get("name", ""))
        if tCase not in setExpected or tCase in setSeen:
            return set()
        setSeen.add(tCase)
        if not any(genericChild.tag in ("failure", "error", "skipped") for genericChild in genericCase):
            setClean.add(tCase)
    if any(genericError.tag == "error" for genericError in genericRoot.iter()):
        return set()
    setSuspects = set()
    for sSelected in listNodeIds:
        setSelectedCases = {_ftJunitCaseOfNodeId(sCase) for sCase in listCollectedNodeIds
            if sCase == sSelected or sCase.startswith(sSelected + "[") or sCase.startswith(sSelected + "::")}
        if not setSelectedCases or not setSelectedCases <= setClean:
            setSuspects.add(sSelected)
    return setSuspects


def _ftJunitCaseOfNodeId(sNodeId):
    """Preserve parameter IDs, including literal double colons in their text."""
    sHead, sBracket, sParameters = sNodeId.partition("[")
    listParts = sHead.split("::")
    sModule = listParts[0][:-len(".py")].replace("/", ".")
    return (".".join([sModule, *listParts[1:-1]]), listParts[-1] + sBracket + sParameters)


def _fsDescribeCleanRunFailure(sNodeId, fTimeoutSeconds):
    """Return "" when the test passes on clean code, else what pytest said.

    The verdict used to be the bare phrase, so a test that failed only
    on a CI runner was named but never explained, and the next push was
    a guess. The failure's own lines travel with it.
    """
    listCollectedNodeIds = _flistCollectSelectedTestCases([sNodeId])
    if listCollectedNodeIds is None:
        return "INCONCLUSIVE: selected clean cases could not be collected"
    with tempfile.TemporaryDirectory() as sDirectory:
        sJunitPath = os.path.join(sDirectory, "clean.xml")
        iCode, sOutput, bTimedOut = _ftRunPytest([sNodeId, f"--junitxml={sJunitPath}"], fTimeoutSeconds)
        bSelectedPass = _fbJunitShowsSelectedPasses(sJunitPath, listCollectedNodeIds)
    if bTimedOut:
        return f"timed out after {fTimeoutSeconds:g}s"
    if iCode == 0 and bSelectedPass and not _fbOutputReportsASkip(sOutput):
        return ""
    return _fsSummarizePytestFailure(sOutput) or f"INCONCLUSIVE pytest exit {iCode}, selected pass={bSelectedPass}"


def _fsSummarizePytestFailure(sOutput):
    """Return pytest's own failure lines, short enough for one log line."""
    listLines = [
        sLine.strip() for sLine in (sOutput or "").splitlines()
        if sLine.startswith(("FAILED", "ERROR", "SKIPPED", "E "))
    ]
    return " | ".join(listLines[:8])[:800]


def _fsReconfirmOne(
    entry, sOriginal, bPreconditionKnownGood=False,
    fTimeoutSeconds=F_DEFAULT_ENTRY_TIMEOUT_SECONDS,
):
    """Apply one mutation, return the kill status, always restore the file."""
    pathSource = PATH_TREE / entry.source
    if entry.old not in sOriginal:
        return "ERROR: old-text absent"
    iFound = sOriginal.count(entry.old)
    if iFound != entry.iExpectedOccurrences:
        # Drift in EITHER direction is a real signal: a copy deleted, or
        # a fourth added that this mutation would now leave standing.
        return (f"ERROR: old-text occurs {iFound}x, entry expects "
                f"{entry.iExpectedOccurrences}x")
    sMutated = sOriginal.replace(
        entry.old, entry.new, entry.iExpectedOccurrences,
    )
    sSyntaxProblem = _fsDescribeSyntaxProblem(sMutated, pathSource)
    if sSyntaxProblem:
        return f"ERROR: mutation does not parse, not a kill: {sSyntaxProblem}"
    if not bPreconditionKnownGood:
        sCleanFailure = _fsDescribeCleanRunFailure(
            entry.nodeid, fTimeoutSeconds)
        if sCleanFailure:
            return f"ERROR: test does not pass on clean code: {sCleanFailure}"
    try:
        _fnWriteSourceWithFreshStamp(pathSource, sMutated)
        with _contextUseNativeMutantInstall(pathSource, fTimeoutSeconds) as fRemaining:
            return _fsRunMutatedTestAndJudge(entry.nodeid, fRemaining)
    except MatchingInstallSettlementError:
        raise
    except MatchingInstallError as errorSetup:
        return f"INCONCLUSIVE: setup/build failed, not a kill: {errorSetup}"
    finally:
        if _dictMatchingInstall["bSettlementUnknown"]:
            print(f"INCONCLUSIVE: retained unsettled mutant source {pathSource}", flush=True)
        else:
            _fnWriteSourceWithFreshStamp(pathSource, sOriginal)


def _flistMarkedTestsWithoutEntry():
    """Return falsification-marked test node ids absent from the registry."""
    result = subprocess.run(
        [str(PATH_PYTEST_PYTHON), "-m", "pytest", "-m", "falsification",
         "--collect-only", "-q", "-p", "no:cacheprovider"],
        cwd=PATH_TREE, capture_output=True, text=True,
        env=_fdictBuildPytestEnvironment(_dictSharedBytecodeCache["sPrefix"]),
    )
    if result.returncode != 0:
        raise MatchingInstallError("INCONCLUSIVE: registry collection failed: " + result.stdout + result.stderr)
    setMarked = {
        sLine.strip() for sLine in result.stdout.splitlines()
        if "::" in sLine and not sLine.startswith(" ")
    }
    if not setMarked and LIST_FALSIFICATIONS:
        raise MatchingInstallError("INCONCLUSIVE: falsification collection selected no tests")
    listRegistered = [entry.nodeid for entry in LIST_FALSIFICATIONS]

    def fbCovered(sMarked):
        return any(
            sMarked == sReg or sMarked.startswith(sReg + "[")
            for sReg in listRegistered
        )

    return sorted(s for s in setMarked if not fbCovered(s))


def _fdictCaptureOriginals():
    """Snapshot every registry source file's bytes before any mutation."""
    return {
        sSource: (PATH_TREE / sSource).read_text(encoding="utf-8")
        for sSource in sorted({entry.source for entry in LIST_FALSIFICATIONS})
    }


def _fnRestoreOriginals(dictOriginal):
    """Restore each source from its snapshot; git-checkout only on write failure."""
    listFailed = []
    for sSource, sBytes in dictOriginal.items():
        try:
            _fnWriteSourceWithFreshStamp(PATH_TREE / sSource, sBytes)
        except OSError:
            listFailed.append(sSource)
    if listFailed:
        subprocess.run(["git", "checkout", "--", *listFailed], cwd=PATH_TREE)


def _flistUncommittedChanges():
    """Return ``git status --porcelain`` lines for the real checkout."""
    result = subprocess.run(
        ["git", "status", "--porcelain"], cwd=REPO,
        capture_output=True, text=True, check=True,
    )
    return [sLine for sLine in result.stdout.splitlines() if sLine.strip()]


def _flistUntrackedFiles():
    """Return repo-relative paths git knows about but does not track."""
    result = subprocess.run(
        ["git", "ls-files", "--others", "--exclude-standard"], cwd=REPO,
        capture_output=True, text=True, check=True,
    )
    return [sLine for sLine in result.stdout.splitlines() if sLine.strip()]


def fsCreateDisposableWorktree():
    """Return the path of a fresh detached worktree checked out at HEAD.

    The LEAF name is unique, not just the parent directory. Git names
    its bookkeeping entry after the leaf basename and disambiguates a
    collision by appending a number -- and that disambiguation is not
    atomic across processes. Four workers each asking for a worktree
    called ``tree`` raced on ``.git/worktrees/tree2/`` and one died
    with "failed to read ... commondir: Success", after its three
    siblings had each re-confirmed their slice perfectly.

    Borrowing the parent's random suffix keeps the name unique without
    inventing a second source of randomness.
    """
    sParent = tempfile.mkdtemp(prefix="vaibify-falsification-")
    sWorktree = str(
        pathlib.Path(sParent) / ("tree-" + pathlib.Path(sParent).name[-8:])
    )
    # Retried, boundedly: unique leaf names remove the NAME collision,
    # but ``git worktree add`` still validates every existing entry in
    # ``.git/worktrees/``, and a sibling worker's ``worktree remove``
    # can delete an entry between the reader's listing and its
    # ``commondir`` read -- "failed to read .../commondir: Success",
    # observed on CI shard 3, 2026-08-14, with every replayed entry
    # KILLED. The window is the removal itself, so one short-delay
    # retry is enough; the final attempt keeps ``check=True`` so a
    # genuine failure still dies loudly.
    for _ in range(2):
        processAdd = subprocess.run(
            ["git", "worktree", "add", "--detach", "--quiet", sWorktree,
             "HEAD"],
            cwd=REPO, capture_output=True,
        )
        if processAdd.returncode == 0:
            return sWorktree
        time.sleep(0.5)
    subprocess.run(
        ["git", "worktree", "add", "--detach", "--quiet", sWorktree,
         "HEAD"],
        cwd=REPO, check=True,
    )
    return sWorktree


def fnCopyLocalChangesIntoWorktree(sWorktree):
    """Replay tracked edits and untracked files into the worktree.

    Untracked files matter as much as the diff: a newly written test
    and its registry entry are both untracked on the run that first
    confirms them, and a worktree without them reports the entry as
    uncovered rather than killed.
    """
    sDiff = subprocess.run(
        ["git", "diff", "HEAD"], cwd=REPO,
        capture_output=True, text=True, check=True,
    ).stdout
    if sDiff.strip():
        subprocess.run(
            ["git", "apply", "-"], cwd=sWorktree,
            input=sDiff, text=True, check=True,
        )
    for sRelative in _flistUntrackedFiles():
        if sRelative.endswith("/"):
            # git lists a nested repository (a .claude/worktrees/
            # checkout) as one directory entry; it is never part of
            # the change being confirmed, and copying it as a file
            # raised IsADirectoryError and killed the run.
            continue
        pathTarget = pathlib.Path(sWorktree) / sRelative
        pathTarget.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copy2(REPO / sRelative, pathTarget)
        except (FileNotFoundError, NotADirectoryError):
            # The listing and the copy are two moments, and a test run
            # in this checkout creates and deletes temp directories
            # between them. A file that no longer exists cannot be part
            # of the change being confirmed, so skipping it is right --
            # and dying instead made the harness unusable whenever a
            # suite happened to be running, which is the same
            # shared-working-tree hazard the module docstring already
            # warns about, arriving from the other direction.
            continue


def fnRemoveDisposableWorktree(sWorktree):
    """Remove the worktree and the temporary directory holding it."""
    subprocess.run(
        ["git", "worktree", "remove", "--force", sWorktree],
        cwd=REPO, check=False, capture_output=True,
    )
    shutil.rmtree(pathlib.Path(sWorktree).parent, ignore_errors=True)


def fsetSelectNodeIdsCarryingMarker(sMarker):
    """Return the node ids pytest reports as carrying one marker.

    Asked of pytest rather than matched against file or test names: the
    marker is what makes a test need its facility, and a hand-kept list
    goes stale the first time a marked test is added, renamed, or moved
    -- silently, and in the direction that drops entries.
    """
    result = subprocess.run(
        [str(PATH_PYTEST_PYTHON), "-m", "pytest", "--collect-only", "-q",
         "-m", sMarker, "-p", "no:cacheprovider"],
        cwd=PATH_TREE, capture_output=True, text=True,
        env=_fdictBuildPytestEnvironment(_dictSharedBytecodeCache["sPrefix"]),
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"INCONCLUSIVE: could not ask pytest which tests carry the {sMarker!r} "
            "marker, so the registry cannot be partitioned honestly:\n"
            + (result.stdout or "") + (result.stderr or "")
        )
    setNodeIds = set()
    for sLine in result.stdout.splitlines():
        sNodeId = sLine.strip()
        if not (sNodeId.startswith("tests/") and "::" in sNodeId):
            continue
        setNodeIds.add(sNodeId)
        # A parametrized test is collected once per parameter set, with
        # the set in brackets, while the registry names the TEST. The
        # bare id carries the marker too; without it a parametrized
        # browser entry read as shareable and ran on a shard with no
        # Playwright (CI, 2026-10-14).
        setNodeIds.add(sNodeId.split("[", 1)[0])
    return setNodeIds


def _fdictSelectDeferredNodeIdsByReason():
    """Return ``{node id: phrase}`` for what this host cannot evaluate.

    A mutation guarded by a test needing a facility this host lacks
    cannot be evaluated, and the harness must not pretend otherwise in
    either direction: crediting it would be a false kill, and the
    unconditional child-side requirement turns it into an ERROR that
    reads like a broken guard. Naming it as unevaluated, with the
    facility, is the only honest third answer -- and the entries are
    still evaluated on every lane that HAS the facility, which is what
    makes the deferral safe rather than a hole. Setting a requirement
    env var refuses the deferral outright, so a lane that is supposed
    to have the facility goes red when it loses it instead of quietly
    dropping to a smaller denominator.
    """
    dictReasonByNodeId = {}
    for sMarker, sEnvVar, fbAvailable, sPhrase in T_DEFERRABLE_FACILITIES:
        sOutcome = fsDaemonRequirementOutcome(
            fbAvailable(), bool(os.environ.get(sEnvVar)),
        )
        if sOutcome == S_OUTCOME_PROCEED:
            continue
        if sOutcome == S_OUTCOME_FAIL:
            print(
                f"Refusing to run: this host has no {sPhrase} but "
                f"{sEnvVar} is set, so this run was required to "
                f"evaluate the entries guarded by {sMarker!r} tests. "
                "Deferring them here would report a smaller "
                "denominator as success.",
                file=sys.stderr,
            )
            sys.exit(2)
        for sNodeId in fsetSelectNodeIdsCarryingMarker(sMarker):
            dictReasonByNodeId.setdefault(sNodeId, sPhrase)
    return dictReasonByNodeId


def _tPartitionRegistryForThisHost():
    """Split the registry into what this host can evaluate and what it cannot.

    Returns ``(evaluable, [(entry, phrase), ...])`` so the report can
    name WHICH facility each deferred entry was waiting on; "not
    evaluated" without the reason is the shape of message a reader
    stops acting on.
    """
    dictReasonByNodeId = _fdictSelectDeferredNodeIdsByReason()
    if not dictReasonByNodeId:
        return LIST_FALSIFICATIONS, []
    return (
        [e for e in LIST_FALSIFICATIONS
         if e.nodeid not in dictReasonByNodeId],
        [(e, dictReasonByNodeId[e.nodeid]) for e in LIST_FALSIFICATIONS
         if e.nodeid in dictReasonByNodeId],
    )


S_CLASS_EXCLUSIVE = "exclusive"
S_CLASS_SHAREABLE = "shareable"

# The markers that mean "this entry holds something the MACHINE owns".
# `browser` spins a real uvicorn hub and a real Chromium; `docker_live`
# drives a real container through one daemon; `exclusive` is the file
# marker for a bound port or unix socket. Two of any of them on one
# machine contend however isolated their source trees are -- which is
# the whole reason the worker lane must never be handed one.
#
# Sharding across MACHINES does not need this: every runner has its own
# daemon, its own ports and its own browser. Workers within a machine
# do, and that is the distinction the class split exists to hold.
T_EXCLUSIVE_MARKERS = ("exclusive", "browser", "docker_live")


def _fsetSelectExclusiveNodeIds():
    """Return the node ids that must not run beside another of their kind."""
    setNodeIds = set()
    for sMarker in T_EXCLUSIVE_MARKERS:
        setNodeIds |= fsetSelectNodeIdsCarryingMarker(sMarker)
    return setNodeIds


def _tSelectContentionClass(listEvaluable, listDeferred, sClass):
    """Narrow both partitions to one contention class.

    Applied AFTER the facility partition, exactly as ``--only`` and
    ``--shard`` are: a class filter reaching the raw registry would
    hand a facility-gated entry to a host that lacks the facility and
    report the skip as a broken guard.
    """
    if not sClass:
        return listEvaluable, listDeferred
    setExclusive = _fsetSelectExclusiveNodeIds()
    bWantExclusive = sClass == S_CLASS_EXCLUSIVE
    return (
        [e for e in listEvaluable
         if (e.nodeid in setExclusive) is bWantExclusive],
        [(e, sPhrase) for e, sPhrase in listDeferred
         if (e.nodeid in setExclusive) is bWantExclusive],
    )


def _fbEntryMatchesAnyNeedle(entry, listNeedles):
    """Return True when a --only needle names this entry."""
    return any(
        sNeedle in entry.nodeid or sNeedle in entry.source
        for sNeedle in listNeedles
    )


def _tSelectRequestedEntries(listEvaluable, listDeferred, listNeedles):
    """Narrow both partitions to the entries ``--only`` asked for.

    Applied AFTER the facility partition, never instead of it. A
    selector that filtered the raw registry would hand a
    ``docker_live`` entry to a daemon-less run, whose child sets
    ``VAIBIFY_REQUIRE_DOCKER_DAEMON`` and turns the skip into a
    failure — reported as "does not pass on clean code", which is a
    deferral wearing a defect's clothes. That is the exact confusion
    the NOT-EVALUATED tier exists to prevent, and it is easy to
    reintroduce by filtering one line too early.
    """
    if not listNeedles:
        return listEvaluable, listDeferred
    return (
        [e for e in listEvaluable
         if _fbEntryMatchesAnyNeedle(e, listNeedles)],
        [(e, sPhrase) for e, sPhrase in listDeferred
         if _fbEntryMatchesAnyNeedle(e, listNeedles)],
    )


def _tSelectShard(listEvaluable, listDeferred, tShard):
    """Narrow both partitions to one shard of a ``I/N`` split.

    Applied AFTER the facility partition, for the same reason
    ``--only`` is: a selector reaching the raw registry hands a
    facility-gated entry to a host that lacks the facility, and its
    skip is then reported as a broken guard.

    The split is by STRIDE, not by block. Entries sit in the registry
    grouped by the feature they defend, so consecutive ones cost
    similar amounts and a block split would hand one shard the browser
    entries and another the cheap unit ones. Striding interleaves
    them, which is the closest thing to balance available without
    timing every entry.

    Both lists are split, so the union of all N shards is exactly the
    registry — the deferred entries included, since each shard reports
    its own slice of them and the summary job adds the slices up.
    """
    if tShard is None:
        return listEvaluable, listDeferred
    iShard, iShards = tShard
    return (
        listEvaluable[iShard - 1::iShards],
        listDeferred[iShard - 1::iShards],
    )


def _flistReconfirmEntries(
    listEvaluable, dictOriginal, setPreconditionSuspects, fTimeoutSeconds,
):
    """Judge each entry and print its line the moment it is known.

    Flushed per entry, not collected and printed at the end: a CI job
    that is killed at its ceiling must leave a log that names every
    entry it finished and the one it was inside.
    """
    listResults = []
    for entry in listEvaluable:
        print(f"... {entry.nodeid}", flush=True)
        sStatus = _fsReconfirmOne(
            entry, dictOriginal[entry.source],
            bPreconditionKnownGood=(
                entry.nodeid not in setPreconditionSuspects),
            fTimeoutSeconds=fTimeoutSeconds,
        )
        listResults.append((entry.nodeid, sStatus))
        print(f"{sStatus:48}  {entry.nodeid}", flush=True)
    return listResults


def fnReconfirmAll(
    listOnly=(), tShard=None, sSummaryPath="", sClass="",
    fTimeoutSeconds=F_DEFAULT_ENTRY_TIMEOUT_SECONDS,
):
    """Re-confirm entries; exit nonzero on any failure or coverage gap.

    ``listOnly`` narrows the run to entries whose node id or source
    file contains one of the given substrings. It exists because the
    house rhythm re-confirms a chunk's own entries after every commit
    and the full registry takes far longer than a chunk does — but a
    narrowed run is NOT the standing negative control, so it declines
    to judge registry completeness and says so rather than reporting a
    clean coverage check it did not perform.

    ``tShard`` is ``(I, N)`` and splits the registry across N machines
    that each run one slice. A shard makes a WEAKER claim than a
    narrowed run makes, not a stronger one: it judges only its slice,
    and the standing negative control is the union of all N shards,
    which only the summary job can see. So a shard declines the
    completeness check too, and says which claim belongs where.
    """
    listEvaluable, listDeferred = _tSelectShard(
        *_tSelectContentionClass(
            *_tSelectRequestedEntries(
                *_tPartitionRegistryForThisHost(),
                listNeedles=list(listOnly),
            ),
            sClass=sClass,
        ),
        tShard=tShard,
    )
    if not listEvaluable and not listDeferred:
        print(f"INCONCLUSIVE: no registry entries selected for {list(listOnly)}")
        sys.exit(2)
    dictOriginal = _fdictCaptureOriginals()
    with _contextShareOneBytecodeCache():
        setPreconditionSuspects = _fsetSelectPreconditionSuspects(
            listEvaluable)
        try:
            listResults = _flistReconfirmEntries(
                listEvaluable, dictOriginal, setPreconditionSuspects,
                fTimeoutSeconds,
            )
        finally:
            if not _dictMatchingInstall["bSettlementUnknown"]:
                _fnRestoreOriginals(dictOriginal)
    for entry, sPhrase in listDeferred:
        print(f"{'NOT EVALUATED: needs a ' + sPhrase:48}  "
              f"{entry.nodeid}")
    listBad = [r for r in listResults if not r[1].startswith("KILLED")]
    # A narrowed run cannot speak to registry COMPLETENESS: almost every
    # marked test is outside the selection by construction, so running
    # the check would report a wall of phantom gaps. Announced rather
    # than silently skipped -- a check that can be skipped must say
    # what the skip reported.
    listUncovered = (
        [] if listOnly or tShard or sClass
        else _flistMarkedTestsWithoutEntry()
    )
    print(f"\n{len(listResults) - len(listBad)}/{len(listResults)} "
          "kill-confirmed")
    if tShard:
        print(
            f"SHARD {tShard[0]} of {tShard[1]}: this leg judged its own "
            "slice and nothing else. The standing negative control is "
            "the UNION of all shards, which only the summary job can "
            "see -- it is where registry completeness is checked and "
            "where a missing shard is caught."
        )
    if listOnly:
        print(
            f"NARROWED run (--only {' '.join(listOnly)}): this is not "
            "the standing negative control. Registry completeness was "
            "NOT checked, and every entry outside the selection was "
            "neither run nor judged."
        )
    if listDeferred:
        setPhrases = sorted({sPhrase for _, sPhrase in listDeferred})
        print(f"{len(listDeferred)} entr"
              f"{'y' if len(listDeferred) == 1 else 'ies'} NOT evaluated "
              f"on this host: no {', no '.join(setPhrases)}. They are "
              "evaluated on every lane that has the facility; set the "
              "matching requirement variable "
              f"({S_REQUIRE_DAEMON_ENV}, {S_REQUIRE_BROWSER_ENV}) to "
              "refuse the deferral instead.")
    if listUncovered:
        print(f"\n{len(listUncovered)} falsification-marked test(s) with "
              "no registry entry:")
        for sNodeId in listUncovered:
            print("  " + sNodeId)
    if sSummaryPath:
        _fnWriteShardSummary(
            sSummaryPath, tShard, listResults, listBad, listDeferred,
        )
    if listBad or listUncovered:
        sys.exit(1)


def _fnWriteShardSummary(
    sSummaryPath, tShard, listResults, listBad, listDeferred,
):
    """Write this shard's counts for the summary job to add up.

    The node ids of the FAILURES travel, so the summary can name them
    without a reader opening thirty-two job logs to find which shard
    holds the survivor. The passes travel only as a count: they are
    the bulk, and nothing downstream needs their names.
    """
    import json
    dictSummary = {
        "iShard": tShard[0] if tShard else 1,
        "iShards": tShard[1] if tShard else 1,
        "iRan": len(listResults),
        "iKilled": len(listResults) - len(listBad),
        "iDeferred": len(listDeferred),
        "listSurvivors": [
            {"sNodeId": sNodeId, "sStatus": sStatus}
            for sNodeId, sStatus in listBad
        ],
    }
    pathlib.Path(sSummaryPath).parent.mkdir(
        parents=True, exist_ok=True,
    )
    pathlib.Path(sSummaryPath).write_text(
        json.dumps(dictSummary, indent=2) + "\n", encoding="utf-8",
    )


def _fiReportRegistryCompleteness():
    """Print the coverage verdict for the whole registry; return an exit code.

    No worktree and no mutation: this reads which tests carry the
    falsification mark and which node ids the registry names, so it is
    a collection-level question that a sharded run can answer once
    rather than N times over slices that each see almost none of it.
    """
    listUncovered = _flistMarkedTestsWithoutEntry()
    if not listUncovered:
        print(
            f"registry completeness: every falsification-marked test "
            f"of {len(LIST_FALSIFICATIONS)} entries has an entry"
        )
        return 0
    print(f"{len(listUncovered)} falsification-marked test(s) with no "
          "registry entry:")
    for sNodeId in listUncovered:
        print("  " + sNodeId)
    return 1


def _tSubShardForWorker(tShard, iWorker, iWorkers):
    """Return the ``(I, N)`` a worker runs, given its parent's shard.

    A worker takes a slice of a slice, and the arithmetic has to be a
    partition or the whole scheme silently drops entries. Shard ``i``
    of ``N`` is every index congruent to ``i-1`` modulo ``N``; the
    workers split it into ``i + N*(w-1)`` of ``N*W``, whose union is
    exactly the parent's residue class again, because
    ``(i-1 + N*(w-1)) mod N == i-1`` for every ``w``.
    """
    iShard, iShards = tShard or (1, 1)
    return (iShard + iShards * (iWorker - 1), iShards * iWorkers)


def _fiRunWorkersAndSummarize(args, tShard):
    """Run W child harnesses concurrently, one worktree each; return an exit code.

    Child PROCESSES rather than threads, because the harness tracks the
    tree it is mutating in a module global and two threads would share
    it -- which is the shape of the bug this repository already has a
    Lessons entry about, one working tree and two writers.

    Each child is an ordinary invocation of this tool, so the isolation
    it gets is the isolation that has been exercised all along: its own
    disposable worktree, checked out from HEAD.
    """
    import concurrent.futures
    import tempfile
    with tempfile.TemporaryDirectory() as sSummaryDirectory:
        listCommands = [
            (iWorker, _flistBuildWorkerCommand(
                args, _tSubShardForWorker(
                    tShard, iWorker, args.iWorkers,
                ),
                os.path.join(
                    sSummaryDirectory, f"worker{iWorker}.json",
                ),
            ))
            for iWorker in range(1, args.iWorkers + 1)
        ]
        with concurrent.futures.ThreadPoolExecutor(
            max_workers=args.iWorkers,
        ) as executor:
            listResults = list(executor.map(
                lambda t: (t[0], _tRunOneWorker(*t)), listCommands,
            ))
        return _fiReportWorkerResults(
            listResults, sSummaryDirectory, args, tShard,
        )


def _flistBuildWorkerCommand(args, tSubShard, sSummaryPath):
    """Return the argv for one worker's child harness."""
    listCommand = [
        sys.executable, os.path.abspath(__file__),
        "--shard", f"{tSubShard[0]}/{tSubShard[1]}",
        "--summary-json", sSummaryPath,
    ]
    if args.sClass:
        listCommand += ["--class", args.sClass]
    if args.include_local_diff:
        listCommand.append("--include-local-diff")
    listCommand += ["--entry-timeout", str(args.fEntryTimeoutSeconds)]
    return listCommand


def _tRunOneWorker(iWorker, listCommand):
    """Run one worker to completion; return ``(returncode, output)``.

    Its lines are echoed, prefixed and flushed, as they arrive. Capturing
    them until the worker exits meant a CI job killed at its ceiling left
    no log at all.
    """
    processWorker = subprocess.Popen(
        listCommand, cwd=REPO, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True,
    )
    listLines = []
    for sLine in processWorker.stdout:
        listLines.append(sLine)
        print(f"[worker {iWorker}] {sLine}", end="", flush=True)
    processWorker.wait()
    return processWorker.returncode, "".join(listLines)


def _fiReportWorkerResults(listResults, sSummaryDirectory, args, tShard):
    """Print each worker's exit code, then the combined verdict.

    The workers' own lines were already echoed live.
    """
    import json
    iRan = iKilled = iDeferred = 0
    for iWorker, (iCode, _sOutput) in listResults:
        print(f"----- worker {iWorker} (exit {iCode}) -----", flush=True)
        pathSummary = pathlib.Path(
            sSummaryDirectory, f"worker{iWorker}.json",
        )
        if not pathSummary.exists():
            continue
        dictSummary = json.loads(pathSummary.read_text(encoding="utf-8"))
        iRan += dictSummary["iRan"]
        iKilled += dictSummary["iKilled"]
        iDeferred += dictSummary["iDeferred"]
    listFailed = [i for i, (iCode, _s) in listResults if iCode != 0]
    print(f"\n{iKilled}/{iRan} kill-confirmed across "
          f"{len(listResults)} workers"
          + (f", {iDeferred} not evaluated" if iDeferred else ""))
    if listFailed:
        print(f"worker(s) {listFailed} exited nonzero; their output is "
              "above, and the entries they name are the ones to read")
    if args.sSummaryPath:
        pathlib.Path(args.sSummaryPath).parent.mkdir(
            parents=True, exist_ok=True,
        )
        pathlib.Path(args.sSummaryPath).write_text(json.dumps({
            "iShard": tShard[0] if tShard else 1,
            "iShards": tShard[1] if tShard else 1,
            "iRan": iRan, "iKilled": iKilled, "iDeferred": iDeferred,
            "listSurvivors": _flistCollectWorkerSurvivors(
                sSummaryDirectory,
            ),
        }, indent=2) + "\n", encoding="utf-8")
    return 1 if listFailed else 0


def _flistCollectWorkerSurvivors(sSummaryDirectory):
    """Return every survivor any worker reported, for the parent summary."""
    import json
    listSurvivors = []
    for pathSummary in sorted(
        pathlib.Path(sSummaryDirectory).glob("worker*.json"),
    ):
        dictSummary = json.loads(pathSummary.read_text(encoding="utf-8"))
        listSurvivors.extend(dictSummary.get("listSurvivors", []))
    return listSurvivors


def _tParseShardArgument(sShard):
    """Return ``(I, N)`` from an ``I/N`` argument, or None when absent.

    Refuses anything it cannot read rather than guessing, because
    every wrong reading here is silent: a shard index past the count
    runs NO entries and reports "0/0 kill-confirmed", which is a green
    lane that checked nothing.
    """
    if not sShard:
        return None
    try:
        iShard, iShards = (int(sPart) for sPart in sShard.split("/", 1))
    except ValueError:
        raise SystemExit(
            f"--shard wants I/N with two integers, not {sShard!r}"
        )
    if iShards < 1 or not 1 <= iShard <= iShards:
        raise SystemExit(
            f"--shard {sShard} is out of range: I must be between 1 "
            f"and N, and N at least 1"
        )
    return (iShard, iShards)


def main():
    """Run the re-confirmation inside a disposable worktree."""
    global PATH_TREE
    parser = argparse.ArgumentParser(
        description=(
            "Re-confirm every falsification test still kills its "
            "recorded mutation, inside a disposable git worktree."
        ),
    )
    parser.add_argument(
        "--include-local-diff", action="store_true",
        help=(
            "Replay uncommitted tracked edits and untracked files into "
            "the worktree. Without it a dirty checkout is refused, "
            "because verifying HEAD while you hold local changes "
            "reports on code you do not have."
        ),
    )
    parser.add_argument(
        "--only", dest="listOnly", action="append", default=[],
        metavar="SUBSTRING",
        help=(
            "Re-confirm only the entries whose pytest node id or source "
            "file contains SUBSTRING (repeatable). For checking a "
            "chunk's own entries after a commit; the result is NOT the "
            "standing negative control, and the run says so."
        ),
    )
    parser.add_argument(
        "--shard", dest="sShard", default="", metavar="I/N",
        help=(
            "Re-confirm only shard I of an N-way split, so N machines "
            "can cover the registry between them. The union of the "
            "shards is the standing negative control; a single shard "
            "is not, and says so."
        ),
    )
    parser.add_argument(
        "--class", dest="sClass", default="",
        choices=[S_CLASS_EXCLUSIVE, S_CLASS_SHAREABLE],
        help=(
            "Run only one contention class. `exclusive` entries hold "
            "something the machine owns -- a port, a socket, the "
            "Docker daemon, a browser -- so they get a lane to "
            "themselves; `shareable` entries hold nothing and may run "
            "under workers."
        ),
    )
    parser.add_argument(
        "--workers", dest="iWorkers", type=int, default=1,
        metavar="W",
        help=(
            "Run W child harnesses concurrently, each in its own "
            "disposable worktree. Only safe for the `shareable` class, "
            "and refused without it."
        ),
    )
    parser.add_argument(
        "--entry-timeout", dest="fEntryTimeoutSeconds", type=float,
        default=F_DEFAULT_ENTRY_TIMEOUT_SECONDS, metavar="SECONDS",
        help=(
            "Wall-clock limit for each replayed entry. An entry whose "
            "mutated test hangs is killed at the limit, named in the "
            "output, and reported as not a kill, so one hang can never "
            "consume a whole CI shard."
        ),
    )
    parser.add_argument(
        "--completeness-only", action="store_true",
        help=(
            "Run ONLY the whole-registry coverage check -- every "
            "falsification-marked test has an entry -- and skip every "
            "replay. For the summary job over a sharded run, where no "
            "single shard can make that claim."
        ),
    )
    parser.add_argument(
        "--summary-json", dest="sSummaryPath", default="",
        metavar="PATH",
        help=(
            "Write this run's counts and any survivors to PATH as "
            "JSON, for a summary job to add up across shards."
        ),
    )
    args = parser.parse_args()
    if args.fEntryTimeoutSeconds <= 0:
        parser.error("--entry-timeout must be a positive number of seconds")
    tShard = _tParseShardArgument(args.sShard)
    if args.iWorkers > 1 and args.sClass != S_CLASS_SHAREABLE:
        parser.error(
            "--workers is only safe for --class shareable. The "
            "exclusive entries hold a port, a socket, the Docker "
            "daemon or a browser, and two of those on one machine "
            "contend however isolated their source trees are."
        )
    if args.iWorkers > 1 and args.listOnly:
        parser.error(
            "--workers and --only do not compose: a narrowed run is "
            "already short, and slicing it further produces workers "
            "with nothing to do."
        )
    if tShard and args.listOnly:
        parser.error(
            "--shard and --only answer different questions: one splits "
            "the whole registry across machines, the other narrows it "
            "to a chunk you are working on. Combining them would "
            "produce a slice of a subset that nothing can reason about."
        )

    if args.completeness_only:
        sys.exit(_fiReportRegistryCompleteness())

    listDirty = _flistUncommittedChanges()
    if listDirty and not args.include_local_diff:
        print(
            "Refusing to run: the working tree has uncommitted changes "
            "and this harness checks out HEAD, so it would report on "
            "code you do not have.\nRe-run with --include-local-diff to "
            "replay them into the worktree, or commit/stash first.",
            file=sys.stderr,
        )
        for sLine in listDirty[:20]:
            print("  " + sLine, file=sys.stderr)
        sys.exit(2)

    if args.iWorkers > 1:
        sys.exit(_fiRunWorkersAndSummarize(args, tShard))

    sWorktree = fsCreateDisposableWorktree()
    try:
        if args.include_local_diff:
            fnCopyLocalChangesIntoWorktree(sWorktree)
        PATH_TREE = pathlib.Path(sWorktree)
        with _contextPrepareWorkerInstall(args.fEntryTimeoutSeconds):
            fnReconfirmAll(
                args.listOnly, tShard, args.sSummaryPath, args.sClass,
                args.fEntryTimeoutSeconds,
            )
    except MatchingInstallError as errorSetup:
        print(f"INCONCLUSIVE: matching-install prerequisite failed: {errorSetup}", file=sys.stderr)
        sys.exit(2)
    finally:
        PATH_TREE = REPO
        if _dictMatchingInstall["bSettlementUnknown"]:
            print(f"INCONCLUSIVE: retained worktree for unsettled owned setup {sWorktree}", flush=True)
        else:
            fnRemoveDisposableWorktree(sWorktree)


if __name__ == "__main__":
    main()
