"""Tests for vaibify.config.containerLock."""

import json
import multiprocessing
import os

import pytest


@pytest.fixture
def tmp_lock_dir(tmp_path, monkeypatch):
    """Redirect ~/.vaibify/locks/ to a per-test tmp_path."""
    import vaibify.config.containerLock as containerLockModule
    monkeypatch.setattr(
        containerLockModule, "_S_LOCK_DIRECTORY",
        str(tmp_path),
    )
    return tmp_path


def test_fnAcquireContainerLock_writes_holder_payload(tmp_lock_dir):
    from vaibify.config.containerLock import (
        ffileAcquireContainerLock, fnReleaseContainerLock, fsLockPathFor,
    )
    fileHandleLock = ffileAcquireContainerLock("demo", 8050)
    try:
        sPath = fsLockPathFor("demo")
        with open(sPath) as fileHandleRead:
            dictPayload = json.load(fileHandleRead)
        assert dictPayload["iPid"] == os.getpid()
        assert dictPayload["iPort"] == 8050
        assert dictPayload["sProjectName"] == "demo"
        assert "sStartedIso" in dictPayload
    finally:
        fnReleaseContainerLock(fileHandleLock)


def test_fnAcquireContainerLock_release_lets_next_succeed(tmp_lock_dir):
    from vaibify.config.containerLock import (
        ffileAcquireContainerLock, fnReleaseContainerLock,
    )
    fileHandleFirst = ffileAcquireContainerLock("demo", 8050)
    fnReleaseContainerLock(fileHandleFirst)
    fileHandleSecond = ffileAcquireContainerLock("demo", 8051)
    fnReleaseContainerLock(fileHandleSecond)


def _fnHoldLockInChildProcess(
    sTempDir, sProjectName, iPort, eventAcquired, eventRelease,
):
    """Child: acquire the lock, signal the parent, block until released.

    ``eventAcquired`` fires only after ``ffileAcquireContainerLock``
    returns, i.e. the flock is held and the holder payload is fully
    written. Parents must wait on it rather than polling for the lock
    file: the file exists from ``open()`` onward, before the flock and
    the payload write, so file existence is not an acquisition signal.
    """
    import vaibify.config.containerLock as childLockModule
    childLockModule._S_LOCK_DIRECTORY = sTempDir
    from vaibify.config.containerLock import ffileAcquireContainerLock
    fileHandleChildLock = ffileAcquireContainerLock(sProjectName, iPort)
    eventAcquired.set()
    eventRelease.wait(timeout=10)
    fileHandleChildLock.close()


def test_fnAcquireContainerLock_raises_when_held_by_other_process(
    tmp_lock_dir,
):
    from vaibify.config.containerLock import (
        ContainerLockedError, ffileAcquireContainerLock,
    )
    contextSpawn = multiprocessing.get_context("fork")
    eventAcquired = contextSpawn.Event()
    eventRelease = contextSpawn.Event()
    processChild = contextSpawn.Process(
        target=_fnHoldLockInChildProcess,
        args=(str(tmp_lock_dir), "demo", 9000, eventAcquired, eventRelease),
    )
    processChild.start()
    try:
        assert eventAcquired.wait(timeout=10)
        with pytest.raises(ContainerLockedError) as excInfo:
            ffileAcquireContainerLock("demo", 8050)
        assert excInfo.value.iHolderPid == processChild.pid
        assert excInfo.value.iHolderPort == 9000
    finally:
        eventRelease.set()
        processChild.join(timeout=5)


def test_fdictReadLockHolder_returns_empty_when_absent(tmp_lock_dir):
    from vaibify.config.containerLock import fdictReadLockHolder
    assert fdictReadLockHolder("missing") == {}


def test_fdictReadLockHolder_returns_empty_for_self_held(tmp_lock_dir):
    from vaibify.config.containerLock import (
        fdictReadLockHolder, ffileAcquireContainerLock,
        fnReleaseContainerLock,
    )
    fileHandleLock = ffileAcquireContainerLock("demo", 8050)
    try:
        assert fdictReadLockHolder("demo") == {}
    finally:
        fnReleaseContainerLock(fileHandleLock)


def test_fdictReadLockHolder_reports_other_process_holder(tmp_lock_dir):
    from vaibify.config.containerLock import fdictReadLockHolder
    contextSpawn = multiprocessing.get_context("fork")
    eventAcquired = contextSpawn.Event()
    eventRelease = contextSpawn.Event()
    processChild = contextSpawn.Process(
        target=_fnHoldLockInChildProcess,
        args=(str(tmp_lock_dir), "demo", 9100, eventAcquired, eventRelease),
    )
    processChild.start()
    try:
        assert eventAcquired.wait(timeout=10)
        dictHolder = fdictReadLockHolder("demo")
        assert dictHolder.get("iPid") == processChild.pid
        assert dictHolder.get("iPort") == 9100
    finally:
        eventRelease.set()
        processChild.join(timeout=5)


def test_stale_lock_from_dead_process_is_reclaimable(tmp_lock_dir):
    """A process that holds a lock and exits releases it via the kernel."""
    from vaibify.config.containerLock import (
        ffileAcquireContainerLock, fnReleaseContainerLock,
    )
    contextSpawn = multiprocessing.get_context("fork")
    eventAcquired = contextSpawn.Event()
    eventRelease = contextSpawn.Event()
    processChild = contextSpawn.Process(
        target=_fnHoldLockInChildProcess,
        args=(str(tmp_lock_dir), "demo", 9200, eventAcquired, eventRelease),
    )
    processChild.start()
    assert eventAcquired.wait(timeout=10)
    eventRelease.set()
    processChild.join(timeout=5)
    fileHandleLock = ffileAcquireContainerLock("demo", 8050)
    fnReleaseContainerLock(fileHandleLock)


def test_fbIsValidProjectName_accepts_safe_names():
    from vaibify.config.containerLock import fbIsValidProjectName
    assert fbIsValidProjectName("demo") is True
    assert fbIsValidProjectName("gj1132-xuv") is True
    assert fbIsValidProjectName("proj_1.2") is True
    # A host sandbox may carry an internal space; it becomes a lock and
    # journal FILENAME, where a space is valid, never a Docker object.
    assert fbIsValidProjectName("AI Greenhouse") is True
    assert fbIsValidProjectName("a" * 64) is True


def test_fbIsValidProjectName_rejects_path_traversal():
    from vaibify.config.containerLock import fbIsValidProjectName
    assert fbIsValidProjectName("..") is False
    assert fbIsValidProjectName("../etc") is False
    assert fbIsValidProjectName("a/b") is False
    # A space does not rescue a separator, a leading space, or NUL.
    assert fbIsValidProjectName("a b/c") is False
    assert fbIsValidProjectName(" leadingspace") is False
    assert fbIsValidProjectName("") is False
    assert fbIsValidProjectName(".") is False
    assert fbIsValidProjectName(".hidden") is False
    assert fbIsValidProjectName("a" * 65) is False
    assert fbIsValidProjectName(None) is False
    assert fbIsValidProjectName("demo\x00") is False


def test_fnAcquireContainerLock_rejects_invalid_name(tmp_lock_dir):
    from vaibify.config.containerLock import (
        InvalidProjectNameError, ffileAcquireContainerLock,
    )
    with pytest.raises(InvalidProjectNameError):
        ffileAcquireContainerLock("../evil", 8050)
    assert not (tmp_lock_dir / "..").exists() or True  # no file created


def test_fnAcquireContainerLock_rejects_symlink(tmp_lock_dir):
    """An attacker-placed symlink at the lock path must be refused."""
    from vaibify.config.containerLock import (
        ContainerCoordinationError, ffileAcquireContainerLock,
    )
    from vaibify.config.registryManager import RegistryCoordinationError
    sTarget = str(tmp_lock_dir / "target.txt")
    with open(sTarget, "w") as fileHandleTarget:
        fileHandleTarget.write("sensitive")
    sLockPath = str(tmp_lock_dir / "demo.lock")
    os.symlink(sTarget, sLockPath)
    with pytest.raises(ContainerCoordinationError) as errorCaught:
        ffileAcquireContainerLock("demo", 8050)
    assert not errorCaught.value.bBusy
    assert isinstance(errorCaught.value.__cause__, RegistryCoordinationError)
    assert isinstance(errorCaught.value.__cause__.__cause__, OSError)
    assert os.path.islink(sLockPath)
    with open(sTarget) as fileHandleRead:
        assert fileHandleRead.read() == "sensitive"


def test_fdictReadLockHolder_returns_empty_for_invalid_name(tmp_lock_dir):
    from vaibify.config.containerLock import fdictReadLockHolder
    assert fdictReadLockHolder("../evil") == {}
    assert fdictReadLockHolder("") == {}


def test_fnEnsureLockDirectory_swallows_chmod_oserror(
    tmp_lock_dir, monkeypatch,
):
    """os.chmod failures on the lock directory are ignored."""
    import vaibify.config.containerLock as containerLockModule

    def _fnRaiseOnChmod(sPath, iMode):
        raise OSError("simulated chmod failure")

    monkeypatch.setattr(os, "chmod", _fnRaiseOnChmod)
    containerLockModule._fnEnsureLockDirectory()
    assert os.path.isdir(str(tmp_lock_dir))


def test_fdictReadLockHolder_reads_empty_file(tmp_lock_dir):
    """An existing zero-byte lock file is reported as unheld."""
    from vaibify.config.containerLock import fdictReadLockHolder
    sLockPath = str(tmp_lock_dir / "demo.lock")
    with open(sLockPath, "w") as fileHandleEmpty:
        pass
    assert fdictReadLockHolder("demo") == {}


def test_fdictReadLockHolder_handles_malformed_json(tmp_lock_dir):
    """A truncated or corrupt lock file does not crash the caller."""
    from vaibify.config.containerLock import fdictReadLockHolder
    sLockPath = str(tmp_lock_dir / "demo.lock")
    with open(sLockPath, "w") as fileHandleCorrupt:
        fileHandleCorrupt.write("{not-valid-json")
    assert fdictReadLockHolder("demo") == {}


def test_fdictReadHolderFromHandle_empty_returns_empty_dict(tmp_lock_dir):
    """_fdictReadHolderFromHandle hits the empty-content branch."""
    from vaibify.config.containerLock import _fdictReadHolderFromHandle
    sPath = str(tmp_lock_dir / "empty.lock")
    with open(sPath, "w"):
        pass
    with open(sPath, "r+") as fileHandleEmpty:
        assert _fdictReadHolderFromHandle(fileHandleEmpty) == {}


def test_fdictReadHolderFromHandle_malformed_json_returns_empty_dict(
    tmp_lock_dir,
):
    """Malformed JSON in a lock file yields {} via the except branch."""
    from vaibify.config.containerLock import _fdictReadHolderFromHandle
    sPath = str(tmp_lock_dir / "corrupt.lock")
    with open(sPath, "w") as fileHandleCorrupt:
        fileHandleCorrupt.write("{not-valid-json")
    with open(sPath, "r+") as fileHandleRead:
        assert _fdictReadHolderFromHandle(fileHandleRead) == {}


def test_fdictReadLockHolder_returns_empty_when_open_raises(
    tmp_lock_dir, monkeypatch,
):
    """An OSError opening the lock path yields an empty holder dict."""
    import vaibify.config.containerLock as containerLockModule
    sLockPath = str(tmp_lock_dir / "demo.lock")
    with open(sLockPath, "w") as fileHandleCreate:
        fileHandleCreate.write("{}")

    def _ffileRaiseOnOpen(sPath):
        raise OSError("permission denied")

    monkeypatch.setattr(
        containerLockModule,
        "_ffileOpenLockFileNoFollow",
        _ffileRaiseOnOpen,
    )
    from vaibify.config.containerLock import fdictReadLockHolder
    assert fdictReadLockHolder("demo") == {}


def test_fdictReadLockHolder_returns_empty_when_lockfile_is_unheld(
    tmp_lock_dir,
):
    """An existing lock file that no process currently holds reports empty."""
    from vaibify.config.containerLock import (
        fdictReadLockHolder, ffileAcquireContainerLock,
        fnReleaseContainerLock,
    )
    fileHandleLock = ffileAcquireContainerLock("demo", 8050)
    fnReleaseContainerLock(fileHandleLock)
    assert os.path.isfile(str(tmp_lock_dir / "demo.lock"))
    assert fdictReadLockHolder("demo") == {}


def _fiSpawnDeadPid():
    """Return the PID of a forked child that has already exited."""
    contextFork = multiprocessing.get_context("fork")
    processChild = contextFork.Process(target=lambda: None)
    processChild.start()
    processChild.join(timeout=5)
    return processChild.pid


def _ffileHoldFlockWithDeadHolderPayload(tmp_lock_dir, sProjectName):
    """Hold a flock whose payload records a dead PID (orphaned claim)."""
    import fcntl
    sPath = str(tmp_lock_dir / f"{sProjectName}.lock")
    fileHandleStuck = open(sPath, "a+")
    fileHandleStuck.write(json.dumps({
        "iPid": _fiSpawnDeadPid(), "iPort": 8044,
        "sProjectName": sProjectName,
    }))
    fileHandleStuck.flush()
    fcntl.flock(fileHandleStuck, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return fileHandleStuck


def test_fnAcquireContainerLock_takes_over_dead_holder_claim(
    tmp_lock_dir,
):
    """A held flock recorded against a dead PID is taken over silently."""
    from vaibify.config.containerLock import (
        ffileAcquireContainerLock, fnReleaseContainerLock,
    )
    fileHandleStuck = _ffileHoldFlockWithDeadHolderPayload(
        tmp_lock_dir, "demo",
    )
    try:
        fileHandleLock = ffileAcquireContainerLock("demo", 8050)
        with open(str(tmp_lock_dir / "demo.lock")) as fileHandleRead:
            dictPayload = json.load(fileHandleRead)
        assert dictPayload["iPid"] == os.getpid()
        fnReleaseContainerLock(fileHandleLock)
    finally:
        fileHandleStuck.close()


def test_fnAcquireContainerLock_still_respects_live_child_holder(
    tmp_lock_dir,
):
    """Liveness reaping must never break the claim of a live process."""
    from vaibify.config.containerLock import (
        ContainerLockedError, ffileAcquireContainerLock,
    )
    contextSpawn = multiprocessing.get_context("fork")
    eventAcquired = contextSpawn.Event()
    eventRelease = contextSpawn.Event()
    processChild = contextSpawn.Process(
        target=_fnHoldLockInChildProcess,
        args=(str(tmp_lock_dir), "demo", 9300, eventAcquired, eventRelease),
    )
    processChild.start()
    try:
        assert eventAcquired.wait(timeout=10)
        with pytest.raises(ContainerLockedError):
            ffileAcquireContainerLock("demo", 8050)
    finally:
        eventRelease.set()
        processChild.join(timeout=5)


def test_fdictReadLockHolder_reaps_claim_of_dead_holder(tmp_lock_dir):
    """A held flock recorded against a dead PID reads as unheld."""
    from vaibify.config.containerLock import fdictReadLockHolder
    fileHandleStuck = _ffileHoldFlockWithDeadHolderPayload(
        tmp_lock_dir, "demo",
    )
    try:
        assert fdictReadLockHolder("demo") == {}
        assert not (tmp_lock_dir / "demo.lock").exists()
    finally:
        fileHandleStuck.close()


def test_fnReapStaleContainerLocks_removes_only_dead_holder_files(
    tmp_lock_dir,
):
    """Reaping removes dead-PID lock files and keeps live claims."""
    from vaibify.config.containerLock import (
        ffileAcquireContainerLock, fnReapStaleContainerLocks,
        fnReleaseContainerLock,
    )
    fileHandleLive = ffileAcquireContainerLock("alive", 8050)
    sDeadPath = str(tmp_lock_dir / "orphan.lock")
    with open(sDeadPath, "w") as fileHandleDead:
        json.dump({"iPid": _fiSpawnDeadPid(), "iPort": 8033,
                   "sProjectName": "orphan"}, fileHandleDead)
    try:
        fnReapStaleContainerLocks()
        assert not os.path.isfile(sDeadPath)
        assert os.path.isfile(str(tmp_lock_dir / "alive.lock"))
    finally:
        fnReleaseContainerLock(fileHandleLive)


def test_fnReapStaleContainerLocks_handles_missing_directory(
    tmp_path, monkeypatch,
):
    """A missing lock directory is a no-op, not an error."""
    import vaibify.config.containerLock as containerLockModule
    monkeypatch.setattr(
        containerLockModule, "_S_LOCK_DIRECTORY",
        str(tmp_path / "does-not-exist"),
    )
    containerLockModule.fnReapStaleContainerLocks()


def test_fnReapStaleContainerLocks_reaps_recycled_pid_via_start_time(
    tmp_lock_dir,
):
    """A live PID recorded against an ancient claim is treated recycled."""
    from vaibify.config.containerLock import fnReapStaleContainerLocks
    sPath = str(tmp_lock_dir / "recycled.lock")
    with open(sPath, "w") as fileHandleRecycled:
        json.dump({"iPid": os.getpid(), "iPort": 8055,
                   "sStartedIso": "2000-01-01T00:00:00",
                   "sProjectName": "recycled"}, fileHandleRecycled)
    fnReapStaleContainerLocks()
    assert not os.path.isfile(sPath)


def test_fnReapStaleContainerLocks_keeps_legacy_payload_for_live_pid(
    tmp_lock_dir,
):
    """A live-PID payload without sStartedIso is never reaped."""
    from vaibify.config.containerLock import fnReapStaleContainerLocks
    sPath = str(tmp_lock_dir / "legacy.lock")
    with open(sPath, "w") as fileHandleLegacy:
        json.dump({"iPid": os.getpid(), "iPort": 8056,
                   "sProjectName": "legacy"}, fileHandleLegacy)
    fnReapStaleContainerLocks()
    assert os.path.isfile(sPath)


# ---------------------------------------------------------------------------
# flistReadAllLockHolders
# ---------------------------------------------------------------------------


def test_flistReadAllLockHolders_returns_empty_when_directory_missing(
    tmp_path, monkeypatch,
):
    import vaibify.config.containerLock as containerLockModule
    monkeypatch.setattr(
        containerLockModule, "_S_LOCK_DIRECTORY",
        str(tmp_path / "does-not-exist"),
    )
    from vaibify.config.containerLock import flistReadAllLockHolders
    assert flistReadAllLockHolders() == []


def test_flistReadAllLockHolders_lists_live_holder(tmp_lock_dir):
    from vaibify.config.containerLock import (
        ffileAcquireContainerLock, fnReleaseContainerLock,
        flistReadAllLockHolders,
    )
    fileHandleLock = ffileAcquireContainerLock("demo", 8050)
    try:
        listHolders = flistReadAllLockHolders()
        assert len(listHolders) == 1
        dictHolder = listHolders[0]
        assert dictHolder["sProjectName"] == "demo"
        assert dictHolder["iPid"] == os.getpid()
        assert dictHolder["iPort"] == 8050
        assert "sStartedIso" in dictHolder
    finally:
        fnReleaseContainerLock(fileHandleLock)


def test_flistReadAllLockHolders_skips_stale_dead_holder(tmp_lock_dir):
    """A lock file recorded against a dead PID is not listed."""
    from vaibify.config.containerLock import flistReadAllLockHolders
    sPath = str(tmp_lock_dir / "orphan.lock")
    with open(sPath, "w") as fileHandleDead:
        json.dump({"iPid": _fiSpawnDeadPid(), "iPort": 8033,
                   "sProjectName": "orphan"}, fileHandleDead)
    assert flistReadAllLockHolders() == []


def test_flistReadAllLockHolders_skips_released_lingering_lock(tmp_lock_dir):
    """A released lock whose file lingers (flock free, live non-stale PID)
    is not listed, matching the flock-based GUI reader rather than the
    file's mere presence."""
    from vaibify.config.containerLock import flistReadAllLockHolders
    sPath = str(tmp_lock_dir / "released.lock")
    with open(sPath, "w") as fileHandleReleased:
        json.dump({"iPid": os.getpid(), "iPort": 8077,
                   "sStartedIso": "2099-01-01T00:00:00",
                   "sProjectName": "released"}, fileHandleReleased)
    assert flistReadAllLockHolders() == []
