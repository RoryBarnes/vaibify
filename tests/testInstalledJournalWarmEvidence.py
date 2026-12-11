"""Real temporary-file controls for synthetic warm observation metadata.

These controls do not execute a journal helper or establish any CI outcome.
"""

import os
import stat

import pytest

from tools import checkInstalledJournal


def _fdictBuildObservation(sMode, iOrdinal=0, sImplementation="candidate"):
    return {
        "sRecord": "journal-latency-observation",
        "sMode": sMode,
        "sImplementation": sImplementation,
        "iOrdinal": iOrdinal,
        "dictPostcondition": {"sLabel": "café"},
    }


@pytest.mark.parametrize("sMode,iOrdinal", [("warm", 0), ("warmup", -1)])
@pytest.mark.parametrize("sImplementation", ["candidate", "reference"])
def test_warm_observation_retains_exact_private_json(
        tmp_path, monkeypatch, capsys, sMode, iOrdinal, sImplementation):
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    dictObservation = _fdictBuildObservation(sMode, iOrdinal, sImplementation)
    iPreviousMask = os.umask(0)
    try:
        assert checkInstalledJournal._fnRetainWarmObservation(dictObservation) is None
    finally:
        os.umask(iPreviousMask)
    pathEvidence = tmp_path / "vaibify-installed-journal" / "evidence"
    listObservations = list(pathEvidence.glob("observation-*/latencyObservation.json"))
    assert len(listObservations) == 1
    pathObservation = listObservations[0]
    baExpected = (b'{"dictPostcondition": {"sLabel": "caf\\u00e9"}, "iOrdinal": '
        + str(iOrdinal).encode("ascii") + b', "sImplementation": "'
        + sImplementation.encode("ascii") + b'", "sMode": "' + sMode.encode("ascii")
        + b'", "sRecord": "journal-latency-observation"}\n')
    assert pathObservation.read_bytes() == baExpected
    tMetadata = pathObservation.lstat()
    assert stat.S_ISREG(tMetadata.st_mode) and stat.S_IMODE(tMetadata.st_mode) == 0o600
    assert tMetadata.st_uid == os.getuid() and tMetadata.st_nlink == 1
    for pathPrivate in (pathEvidence.parent, pathEvidence, pathObservation.parent):
        tMetadata = pathPrivate.lstat()
        assert stat.S_ISDIR(tMetadata.st_mode) and stat.S_IMODE(tMetadata.st_mode) == 0o700
        assert tMetadata.st_uid == os.getuid()
    assert list(pathObservation.parent.iterdir()) == [pathObservation]
    assert capsys.readouterr() == ("", "")


@pytest.mark.parametrize("sMode", ["fresh", "semantic"])
def test_fresh_and_semantic_observations_do_not_duplicate_child_evidence(tmp_path, monkeypatch, sMode):
    pathAbsent = tmp_path / "unused-runner-directory"
    monkeypatch.setenv("RUNNER_TEMP", str(pathAbsent))
    assert checkInstalledJournal._fnRetainWarmObservation(_fdictBuildObservation(sMode)) is None
    assert not pathAbsent.exists()
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("sMode", ["warm", "warmup"])
def test_missing_runner_temporary_is_an_explicit_local_convenience(tmp_path, monkeypatch, sMode):
    monkeypatch.delenv("RUNNER_TEMP", raising=False)
    monkeypatch.chdir(tmp_path)
    assert checkInstalledJournal._fnRetainWarmObservation(_fdictBuildObservation(sMode)) is None
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("sComponent", ["vaibify-installed-journal", "evidence"])
def test_existing_evidence_component_symlinks_are_rejected(tmp_path, monkeypatch, sComponent):
    pathRunner = tmp_path / "runner"
    pathRunner.mkdir(mode=0o700)
    pathForeign = tmp_path / "foreign"
    pathForeign.mkdir(mode=0o700)
    pathSentinel = pathForeign / "sentinel.bin"
    pathSentinel.write_bytes(b"foreign directory must remain unchanged\n")
    pathRejected = pathRunner / "vaibify-installed-journal"
    if sComponent == "evidence":
        pathRejected.mkdir(mode=0o700)
        pathRejected = pathRejected / "evidence"
    pathRejected.symlink_to(pathForeign, target_is_directory=True)
    monkeypatch.setenv("RUNNER_TEMP", str(pathRunner))
    with pytest.raises(RuntimeError, match="Installed journal evidence requires an owned private directory"):
        checkInstalledJournal._fnRetainWarmObservation(_fdictBuildObservation("warm"))
    assert pathRejected.is_symlink()
    assert list(pathForeign.iterdir()) == [pathSentinel]
    assert pathSentinel.read_bytes() == b"foreign directory must remain unchanged\n"


@pytest.mark.parametrize("sComponent", ["vaibify-installed-journal", "evidence"])
def test_existing_evidence_component_hardlinked_files_are_rejected(tmp_path, monkeypatch, sComponent):
    pathRunner = tmp_path / "runner"
    pathRunner.mkdir(mode=0o700)
    pathForeign = tmp_path / "foreign.bin"
    pathForeign.write_bytes(b"hardlinked file cannot be an evidence directory\n")
    pathRejected = pathRunner / "vaibify-installed-journal"
    if sComponent == "evidence":
        pathRejected.mkdir(mode=0o700)
        pathRejected = pathRejected / "evidence"
    os.link(pathForeign, pathRejected)
    tBefore = pathForeign.lstat()
    assert tBefore.st_nlink == 2 and pathRejected.lstat().st_ino == tBefore.st_ino
    monkeypatch.setenv("RUNNER_TEMP", str(pathRunner))
    with pytest.raises(FileExistsError):
        checkInstalledJournal._fnRetainWarmObservation(_fdictBuildObservation("warm"))
    assert pathForeign.read_bytes() == b"hardlinked file cannot be an evidence directory\n"
    assert pathForeign.lstat().st_nlink == 2 and pathRejected.lstat().st_ino == tBefore.st_ino


@pytest.mark.parametrize("sComponent", ["vaibify-installed-journal", "evidence"])
@pytest.mark.parametrize("iMode", [0o755, 0o777])
def test_existing_evidence_components_require_private_modes(tmp_path, monkeypatch, sComponent, iMode):
    pathRunner = tmp_path / "runner"
    pathRunner.mkdir(mode=0o700)
    pathRejected = pathRunner / "vaibify-installed-journal"
    pathRejected.mkdir(mode=0o700)
    if sComponent == "evidence":
        pathRejected = pathRejected / "evidence"
        pathRejected.mkdir(mode=0o700)
    pathRejected.chmod(iMode)
    monkeypatch.setenv("RUNNER_TEMP", str(pathRunner))
    with pytest.raises(RuntimeError, match="Installed journal evidence requires an owned private directory"):
        checkInstalledJournal._fnRetainWarmObservation(_fdictBuildObservation("warm"))
    assert stat.S_IMODE(pathRejected.lstat().st_mode) == iMode
    assert list(pathRejected.iterdir()) == []


@pytest.mark.parametrize("sLeafKind", ["regular", "symlink", "hardlink"])
def test_existing_observation_leaf_is_never_overwritten(tmp_path, monkeypatch, sLeafKind):
    pathEvidence = tmp_path / "vaibify-installed-journal" / "evidence"
    pathEvidence.mkdir(mode=0o700, parents=True)
    pathEvidence.parent.chmod(0o700)
    pathObservation = pathEvidence / "observation-collision"
    pathObservation.mkdir(mode=0o700)
    pathForeign = tmp_path / "foreign.bin"
    pathForeign.write_bytes(b"foreign file must remain unchanged\n")
    pathForeign.chmod(0o600)
    pathLeaf = pathObservation / "latencyObservation.json"
    if sLeafKind == "regular":
        pathLeaf.write_bytes(b"existing observation must remain unchanged\n")
    elif sLeafKind == "symlink":
        pathLeaf.symlink_to(pathForeign)
    else:
        os.link(pathForeign, pathLeaf)
    baBefore = pathLeaf.read_bytes()
    tBefore = pathLeaf.lstat()
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    def fsSelectExistingObservationDirectory(**kwargs):
        assert kwargs == {"prefix": "observation-", "dir": pathEvidence}
        return str(pathObservation)
    monkeypatch.setattr(checkInstalledJournal.tempfile, "mkdtemp", fsSelectExistingObservationDirectory)
    with pytest.raises(FileExistsError):
        checkInstalledJournal._fnRetainWarmObservation(_fdictBuildObservation("warm"))
    tAfter = pathLeaf.lstat()
    assert (tAfter.st_dev, tAfter.st_ino, tAfter.st_mode, tAfter.st_nlink,
        tAfter.st_size, tAfter.st_mtime_ns, tAfter.st_ctime_ns) == (
            tBefore.st_dev, tBefore.st_ino, tBefore.st_mode, tBefore.st_nlink,
            tBefore.st_size, tBefore.st_mtime_ns, tBefore.st_ctime_ns)
    assert pathLeaf.read_bytes() == baBefore
    assert pathForeign.read_bytes() == b"foreign file must remain unchanged\n"
