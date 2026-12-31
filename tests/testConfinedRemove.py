"""The confined delete: one program, real directories, both connection legs.

``vaibify.docker.confinedRemove`` deletes named files from one folder
without ever trusting a path string twice. These tests run the program
itself, with a real interpreter, over real directories, real symbolic
links and real hard links, and read what it reports. Nothing here
stands in for the file system.

The container leg and the host leg run the SAME program text; they
differ only in the interpreter that runs it. The container's is not
available to a unit test, so the program is run here with the
interpreter running the tests, and once more through a real
``HostConnection`` -- its gated launch, its journal, its own
interpreter -- which is the host leg exactly as the route reaches it.

WHAT THIS DOES NOT COVER: a live Docker daemon (the program reaching a
container through ``DockerConnection``), and which files a regeneration
asks to remove (``testARegenerationRetiresWhatItReplaces``).
"""

import hashlib
import json
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

from vaibify.config import containerLock, operationJournal
from vaibify.docker import confinedRemove
from vaibify.docker.confinedWrite import S_SHARED_PROGRAM_HELPERS
from vaibify.host import hostScratch
from vaibify.host.hostConnection import HostConnection

S_RESOURCE_NAME = "hostProjectForRemoval"
BA_JUDGED = b"the bytes the caller judged\n"
S_JUDGED_DIGEST = hashlib.sha256(BA_JUDGED).hexdigest()


def _fnWrite(sPath, baContent=BA_JUDGED):
    os.makedirs(os.path.dirname(sPath), exist_ok=True)
    with open(sPath, "wb") as fileOut:
        fileOut.write(baContent)


def _fsBuildRoot(tmp_path, dictFiles):
    """Lay down ``<root>/Step/tests`` holding the given files; return the root."""
    sRoot = os.path.realpath(str(tmp_path / "repository"))
    os.makedirs(os.path.join(sRoot, "Step", "tests"))
    for sName, baContent in dictFiles.items():
        _fnWrite(os.path.join(sRoot, "Step", "tests", sName), baContent)
    return sRoot


def _fsFolder(sRoot):
    return os.path.join(sRoot, "Step", "tests")


def _flistRun(listRemovals, sPrelude=""):
    """Run the program on the removals; return its statuses per removal."""
    listArguments = confinedRemove.flistRemoveProgramArguments()
    processRun = subprocess.run(
        [sys.executable, "-I", "-c", sPrelude + listArguments[-1]],
        input=confinedRemove.fbaEncodeRemoveRequest(listRemovals),
        capture_output=True, check=False)
    return confinedRemove.flistParseRemoveReport(SimpleNamespace(
        iExitCode=processRun.returncode,
        sStdout=processRun.stdout.decode("utf-8"),
        sStderr=processRun.stderr.decode("utf-8")), listRemovals)


def _fdictRemoval(sRoot, listFiles, listProtectedNames=(), sFolder=None):
    dictRemoval = confinedRemove.fdictBuildRemoval(
        sRoot, sFolder or _fsFolder(sRoot), listFiles, listProtectedNames)
    assert dictRemoval, "the fixture built a removal the module refuses"
    return dictRemoval


# ------------------------------------------------------ what is removed


def testAFileWithItsJudgedBytesIsRemoved(tmp_path):
    sRoot = _fsBuildRoot(tmp_path, {"old.py": BA_JUDGED, "other.py": b"x"})
    assert _flistRun([_fdictRemoval(sRoot, [("old.py", S_JUDGED_DIGEST)])]) == [
        [confinedRemove.S_STATUS_REMOVED]]
    assert os.listdir(_fsFolder(sRoot)) == ["other.py"]


def testAFileRecordedWithoutADigestIsConfinedAndRemoved(tmp_path):
    """No digest, no byte check; the walk and the file type still apply."""
    sRoot = _fsBuildRoot(tmp_path, {"old.py": b"anything at all"})
    assert _flistRun([_fdictRemoval(sRoot, [("old.py", None)])]) == [
        [confinedRemove.S_STATUS_REMOVED]]
    assert os.listdir(_fsFolder(sRoot)) == []


def testAnAbsentFileIsReportedAbsent(tmp_path):
    sRoot = _fsBuildRoot(tmp_path, {})
    assert _flistRun([_fdictRemoval(sRoot, [("gone.py", S_JUDGED_DIGEST)])]) == [
        [confinedRemove.S_STATUS_ABSENT]]


# ------------------------------------------- what the walk will not follow


@pytest.mark.falsification
def testAFolderBelowALinkedAncestorIsRefusedEvenWithoutADigest(tmp_path):
    """The walk is the only guard a digest-less file has, and it holds.

    The step folder is a symbolic link to another tree. The tests
    folder below it is a real directory and the file a real file, so
    nothing about either says anything is wrong.

    Kills: opening the root's parent chain by path instead of walking
    each component from the root.
    """
    sRoot = _fsBuildRoot(tmp_path, {})
    sElsewhere = os.path.join(sRoot, "Elsewhere", "tests", "old.py")
    _fnWrite(sElsewhere)
    os.rmdir(_fsFolder(sRoot))
    os.rmdir(os.path.join(sRoot, "Step"))
    os.symlink(os.path.join(sRoot, "Elsewhere"), os.path.join(sRoot, "Step"))
    assert _flistRun([_fdictRemoval(sRoot, [("old.py", None)])]) == [
        [confinedRemove.S_STATUS_REFUSED]]
    assert os.path.exists(sElsewhere)


def testALinkedTestsFolderIsRefused(tmp_path):
    sRoot = _fsBuildRoot(tmp_path, {})
    sElsewhere = os.path.join(sRoot, "Elsewhere", "old.py")
    _fnWrite(sElsewhere)
    os.rmdir(_fsFolder(sRoot))
    os.symlink(os.path.join(sRoot, "Elsewhere"), _fsFolder(sRoot))
    assert _flistRun([_fdictRemoval(sRoot, [("old.py", S_JUDGED_DIGEST)])]) == [
        [confinedRemove.S_STATUS_REFUSED]]
    assert os.path.exists(sElsewhere)


@pytest.mark.falsification
def testAFolderOutsideItsRootIsRefused(tmp_path):
    """The root is a boundary the program checks, not one its caller promises.

    Kills: walking to a folder without checking that it lies below the
    root the request names.
    """
    sRoot = _fsBuildRoot(tmp_path, {})
    sOutside = os.path.realpath(str(tmp_path / "outside"))
    _fnWrite(os.path.join(sOutside, "old.py"))
    assert _flistRun([_fdictRemoval(
        sRoot, [("old.py", S_JUDGED_DIGEST)], sFolder=sOutside)]) == [
            [confinedRemove.S_STATUS_REFUSED]]
    assert _flistRun([_fdictRemoval(
        sRoot, [("tests", None)], sFolder=sRoot)]) == [
            [confinedRemove.S_STATUS_REFUSED]]
    assert os.path.exists(os.path.join(sOutside, "old.py"))


def testALinkADirectoryOrAPipeIsNotAFile(tmp_path):
    sRoot = _fsBuildRoot(tmp_path, {"target.py": BA_JUDGED})
    sFolder = _fsFolder(sRoot)
    os.symlink(os.path.join(sFolder, "target.py"), os.path.join(sFolder, "link.py"))
    os.mkdir(os.path.join(sFolder, "folder.py"))
    os.mkfifo(os.path.join(sFolder, "pipe.py"))
    for sName in ("link.py", "folder.py", "pipe.py"):
        for sDigest in (S_JUDGED_DIGEST, None):
            assert _flistRun([_fdictRemoval(sRoot, [(sName, sDigest)])]) == [
                [confinedRemove.S_STATUS_NOT_A_FILE]], sName
    assert sorted(os.listdir(sFolder)) == [
        "folder.py", "link.py", "pipe.py", "target.py"]


# ----------------------------------------- bytes, identity, and the group


def testOtherBytesAreNotTheFileThatWasJudged(tmp_path):
    sRoot = _fsBuildRoot(tmp_path, {"old.py": BA_JUDGED + b"edited"})
    assert _flistRun([_fdictRemoval(sRoot, [("old.py", S_JUDGED_DIGEST)])]) == [
        [confinedRemove.S_STATUS_CHANGED]]
    assert os.listdir(_fsFolder(sRoot)) == ["old.py"]


def testAFileThatCannotBeReadIsNotRemoved(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("a privileged user can read a file with no read bit")
    sRoot = _fsBuildRoot(tmp_path, {"old.py": BA_JUDGED})
    os.chmod(os.path.join(_fsFolder(sRoot), "old.py"), 0)
    assert _flistRun([_fdictRemoval(sRoot, [("old.py", S_JUDGED_DIGEST)])]) == [
        [confinedRemove.S_STATUS_UNREADABLE]]
    assert os.listdir(_fsFolder(sRoot)) == ["old.py"]


def testAProtectedNameThatIsTheSameFileIsNeverUnlinked(tmp_path):
    """A hard link is two names for one file; the protected one decides."""
    sRoot = _fsBuildRoot(tmp_path, {"kept.py": BA_JUDGED, "pair.json": BA_JUDGED})
    sFolder = _fsFolder(sRoot)
    os.link(os.path.join(sFolder, "kept.py"), os.path.join(sFolder, "alias.py"))
    assert _flistRun([_fdictRemoval(
        sRoot, [("alias.py", S_JUDGED_DIGEST), ("pair.json", S_JUDGED_DIGEST)],
        listProtectedNames=["kept.py"])]) == [[
            confinedRemove.S_STATUS_SAME_FILE,
            confinedRemove.S_STATUS_KEPT_WITH_ITS_GROUP]]
    assert sorted(os.listdir(sFolder)) == ["alias.py", "kept.py", "pair.json"]


@pytest.mark.falsification
def testAGroupGoesWholeOrNotAtAll(tmp_path):
    """One file of a group fails its check, so none of the group is unlinked.

    Kills: unlinking each file as soon as it passes, before the rest of
    its group was judged.
    """
    sRoot = _fsBuildRoot(tmp_path, {
        "first.py": BA_JUDGED, "second.json": BA_JUDGED + b"edited"})
    assert _flistRun([_fdictRemoval(sRoot, [
        ("first.py", S_JUDGED_DIGEST), ("second.json", S_JUDGED_DIGEST)])]) == [[
            confinedRemove.S_STATUS_KEPT_WITH_ITS_GROUP,
            confinedRemove.S_STATUS_CHANGED]]
    assert sorted(os.listdir(_fsFolder(sRoot))) == ["first.py", "second.json"]


def testEachRemovalIsItsOwnGroup(tmp_path):
    sRoot = _fsBuildRoot(tmp_path, {
        "first.py": BA_JUDGED, "second.py": BA_JUDGED + b"edited"})
    assert _flistRun([
        _fdictRemoval(sRoot, [("first.py", S_JUDGED_DIGEST)]),
        _fdictRemoval(sRoot, [("second.py", S_JUDGED_DIGEST)]),
    ]) == [[confinedRemove.S_STATUS_REMOVED], [confinedRemove.S_STATUS_CHANGED]]
    assert os.listdir(_fsFolder(sRoot)) == ["second.py"]


# ------------------------------------------------ nothing is ever assumed


def testAPythonWithoutDirectoryRelativeAccessRemovesNothingAndSaysSo(tmp_path):
    """Fail closed: without descriptor-relative calls there is no confinement."""
    sRoot = _fsBuildRoot(tmp_path, {"old.py": BA_JUDGED})
    assert _flistRun(
        [_fdictRemoval(sRoot, [("old.py", S_JUDGED_DIGEST)])],
        sPrelude="import os\nos.supports_dir_fd.clear()\n") == [
            [confinedRemove.S_STATUS_UNSUPPORTED]]
    assert os.listdir(_fsFolder(sRoot)) == ["old.py"]


@pytest.mark.falsification
@pytest.mark.parametrize("tAnswer", [
    None,
    SimpleNamespace(iExitCode=1, sStdout="", sStderr="Traceback"),
    SimpleNamespace(iExitCode=0, sStdout="", sStderr=""),
    SimpleNamespace(iExitCode=0, sStdout="not json", sStderr=""),
    SimpleNamespace(iExitCode=0, sStdout='{"listOutcomes": []}', sStderr=""),
    SimpleNamespace(
        iExitCode=0, sStdout='{"listOutcomes": [["removed"]]}', sStderr=""),
    SimpleNamespace(
        iExitCode=1, sStdout='{"listOutcomes": [["removed", "removed"]]}',
        sStderr=""),
])
def testAnAnswerThatDoesNotAccountForAFileSaysNotReported(tAnswer):
    """No answer, a failed one, or one of another shape removes nothing on paper.

    Kills: reading a file the program did not report on as removed.
    """
    dictRemoval = confinedRemove.fdictBuildRemoval(
        "/repository", "/repository/Step/tests",
        [("first.py", S_JUDGED_DIGEST), ("second.json", S_JUDGED_DIGEST)])
    assert confinedRemove.flistParseRemoveReport(tAnswer, [dictRemoval]) == [[
        confinedRemove.S_STATUS_NOT_REPORTED,
        confinedRemove.S_STATUS_NOT_REPORTED]]


@pytest.mark.parametrize("tArguments", [
    ("/repository", "/repository/Step/tests", [("a/b.py", None)]),
    ("/repository", "/repository/Step/tests", [("..", None)]),
    ("/repository", "/repository/Step/tests", [("", None)]),
    ("/repository", "/repository/Step/tests", [("a.py", "not-a-digest")]),
    ("/repository", "/repository/Step/tests", [("a.py", "")]),
    ("/repository", "/repository/Step/../tests", [("a.py", None)]),
    ("repository", "/repository/Step/tests", [("a.py", None)]),
    ("", "/repository/Step/tests", [("a.py", None)]),
    ("/repository", "/repository/Step/tests", []),
])
def testARemovalThatCannotBeStatedSafelyIsNotBuilt(tArguments):
    assert confinedRemove.fdictBuildRemoval(*tArguments) == {}


def testAProtectedNameMustBeAPlainNameToo():
    assert confinedRemove.fdictBuildRemoval(
        "/repository", "/repository/Step/tests", [("a.py", None)],
        ["../kept.py"]) == {}


def testTheRequestIsDataAndTheProgramIsFixedText():
    """A path reaches the program on standard input, never in its text."""
    sHostile = "/repository/$(touch pwned)/'; rm -rf x"
    dictRemoval = confinedRemove.fdictBuildRemoval(
        "/repository", sHostile, [("a.py", None)])
    listArguments = confinedRemove.flistRemoveProgramArguments()
    assert sHostile not in " ".join(listArguments)
    assert listArguments[:-1] == ["python3", "-I", "-c"]
    assert json.loads(confinedRemove.fbaEncodeRemoveRequest(
        [dictRemoval]))["listRemovals"][0]["sDirectory"] == sHostile


def testTheWalkIsTheConfinedWritersWalk():
    """One text for how a directory is opened, shared by every confined program."""
    assert S_SHARED_PROGRAM_HELPERS in (
        confinedRemove.flistRemoveProgramArguments()[-1])


# ------------------------------------------------------------ the host leg


@pytest.fixture
def connectionHost(tmp_path, monkeypatch):
    """A real host connection over a temp project, its records under tmp_path."""
    monkeypatch.setattr(
        operationJournal, "_S_JOURNAL_DIRECTORY", str(tmp_path / "journal"))
    monkeypatch.setattr(
        containerLock, "_S_LOCK_DIRECTORY", str(tmp_path / "locks"))
    monkeypatch.setattr(
        hostScratch, "_S_HOST_DIAGNOSTICS_ROOT",
        str(tmp_path / "host-diagnostics"))
    sRoot = _fsBuildRoot(tmp_path, {
        "old.py": BA_JUDGED, "edited.py": BA_JUDGED + b"edited"})
    connection = HostConnection(fnResolveProjectRoot=lambda sResourceId: sRoot)
    connection.sProjectRootForTests = sRoot
    return connection


def testTheHostLegRunsTheSameProgramWithTheHubsOwnInterpreter(connectionHost):
    """Through the real gated launch: one file removed, one kept, one refused."""
    sRoot = connectionHost.sProjectRootForTests
    sElsewhere = os.path.join(sRoot, "Elsewhere", "tests", "old.py")
    _fnWrite(sElsewhere)
    os.symlink(
        os.path.join(sRoot, "Elsewhere"), os.path.join(sRoot, "LinkedStep"))
    listRemovals = [
        _fdictRemoval(sRoot, [("old.py", S_JUDGED_DIGEST)]),
        _fdictRemoval(sRoot, [("edited.py", S_JUDGED_DIGEST)]),
        _fdictRemoval(
            sRoot, [("old.py", S_JUDGED_DIGEST)],
            sFolder=os.path.join(sRoot, "LinkedStep", "tests")),
    ]
    listArguments = confinedRemove.flistRemoveProgramArguments(True)
    assert listArguments[:2] == [sys.executable, "-I"]
    tExecResult = connectionHost.ftRunProgramWithStdin(
        S_RESOURCE_NAME, listArguments,
        confinedRemove.fbaEncodeRemoveRequest(listRemovals))
    assert confinedRemove.flistParseRemoveReport(tExecResult, listRemovals) == [
        [confinedRemove.S_STATUS_REMOVED], [confinedRemove.S_STATUS_CHANGED],
        [confinedRemove.S_STATUS_REFUSED]], tExecResult
    assert os.listdir(_fsFolder(sRoot)) == ["edited.py"]
    assert os.path.exists(sElsewhere)
