"""A regeneration removes the pair it replaces, and nothing else.

Regenerating a category wrote ``test_<category>_<step>.py`` beside the
file the category had declared before and repointed the category at
the new one. The old file was then run by no command, and because a
category counts every category-named file in the folder, it held the
category at untested for good.

Removing files from a researcher's repository is the dangerous half of
the fix, so these tests are mostly about what must SURVIVE. The real
generator writes the replacement into a real directory, the plan and
its settlement are the route's own functions, and the delete is the
command the route sends, run by a real shell -- a symbolic link is a
real one.

Removed: the pair the category declared before, and the unsuffixed pair
an older generator wrote, when both files are vaibify's unedited
output. Kept, and named: an edited or hand-written test, edited
standards, a file that cannot be read, a pairing the names do not
give, a file outside the folder, a file that changed after it was
judged, a symbolic link -- and every other file of the category,
which may be a benchmark the researcher added on purpose.

WHAT THIS DOES NOT COVER: the admission the delete runs under
(``testRetiredTestsGoUnderTheirOwnAdmission``).
"""

import os
import shlex
import subprocess
from unittest.mock import patch

import pytest

from tests.testPerTestMarkerEndToEnd import LocalProjectConnection
from vaibify.gui import (
    deterministicTestWriter, stepRename, supersededTests, testGenerator,
)

S_CONTAINER_ID = "cid-retired-tests"
S_STEP = "StepOne"
S_OUTPUT = "values.npy"
LIST_REPORTS = [{
    "sFileName": S_OUTPUT, "sFormat": "npy", "bExists": True,
    "iByteSize": 160, "bLoadable": True, "sError": "", "tShape": [4],
    "sDtype": "float64", "iNanCount": 0, "iInfCount": 0,
    "listColumnNames": [], "listJsonTopKeys": [],
    "listBenchmarks": [{
        "sName": "fFirst", "sDataFile": S_OUTPUT,
        "sAccessPath": "index:0", "fValue": 0.5}],
}]
S_UNSUFFIXED_TEST = "test_quantitative.py"
S_UNSUFFIXED_STANDARDS = "quantitative_standards.json"
S_NEW_TEST = "test_quantitative_stepOne.py"
S_NEW_STANDARDS = "quantitative_standards_stepOne.json"


class _DiskConnection(LocalProjectConnection):
    """A real directory standing in for the container's filesystem."""

    def fnWriteFile(self, sContainerId, sPath, baContent, **dictKeywords):
        os.makedirs(os.path.dirname(sPath), exist_ok=True)
        with open(sPath, "wb") as fileOut:
            fileOut.write(baContent)

    def flistContainerPathsExist(self, sContainerId, listPaths):
        return [os.path.lexists(sPath) for sPath in listPaths]


class _DiskConnectionThatCannotReadOneFile(_DiskConnection):
    def __init__(self, sUnreadablePath):
        self.sUnreadablePath = sUnreadablePath

    def fbaFetchFile(self, sContainerId, sPath, iMaxBytes=None, sLane=None):
        if sPath == self.sUnreadablePath:
            raise OSError("read refused")
        return super().fbaFetchFile(sContainerId, sPath)


def _fsUneditedTest():
    return testGenerator.fsBuildQuantitativeTestCode()


def _fsUneditedStandards():
    return testGenerator.fsSerializeStandards(
        {"listStandards": [], "fDefaultRtol": 1e-6})


def _fnWrite(sPath, sText):
    os.makedirs(os.path.dirname(sPath), exist_ok=True)
    with open(sPath, "w", encoding="utf-8") as fileOut:
        fileOut.write(sText)


def _fsTestsDirectory(sRepo, sStep=S_STEP):
    return os.path.join(sRepo, sStep, "tests")


def _fsBuildRepository(tmp_path, dictTestFiles, sStep=S_STEP):
    """Lay down a step whose tests folder holds the given files."""
    sRepo = os.path.realpath(str(tmp_path / "repository"))
    os.makedirs(_fsTestsDirectory(sRepo, sStep))
    for sName, sText in dictTestFiles.items():
        _fnWrite(os.path.join(_fsTestsDirectory(sRepo, sStep), sName), sText)
    return sRepo


def _fdictWorkflow(sRepo, sDeclaredTest=S_UNSUFFIXED_TEST,
                   sDeclaredStandards=S_UNSUFFIXED_STANDARDS, sStep=S_STEP):
    """A step whose quantitative category still names the earlier pair."""
    return {"sProjectRepoPath": sRepo, "listSteps": [{
        "sName": "Step One", "sDirectory": sStep,
        "saOutputDataFiles": [S_OUTPUT],
        "dictTests": {"dictQuantitative": {
            "sFilePath": sStep + "/tests/" + sDeclaredTest,
            "sStandardsPath": (
                sStep + "/tests/" + sDeclaredStandards
                if sDeclaredStandards else ""),
            "saCommands": ["python3 -m pytest tests/" + sDeclaredTest],
        }},
    }]}


def _fdictRegenerate(sRepo, dictWorkflow, connectionDocker=None,
                     bForceOverwrite=False):
    """Write the replacement with the real generator, then plan as the route does."""
    connectionDocker = connectionDocker or _DiskConnection()
    sStep = dictWorkflow["listSteps"][0]["sDirectory"]
    with patch.object(
        testGenerator, "fnEnsureTestsDirectory", lambda *args, **kw: None,
    ), patch.object(
        testGenerator, "fnWriteConftestMarker", lambda *args, **kw: None,
    ):
        dictResult = deterministicTestWriter.fdictWriteAllDeterministicTests(
            connectionDocker, S_CONTAINER_ID, os.path.join(sRepo, sStep),
            LIST_REPORTS, 1e-6, bForceOverwrite, sRepo, "deterministic",
            {"quantitative"})
    assert dictResult["dictQuantitative"]["sFilePath"], dictResult
    supersededTests.fnPlanSupersededRemovals(
        connectionDocker, S_CONTAINER_ID, dictWorkflow, 0, dictResult)
    return dictResult


def _flistRemoveAsTheRouteDoes(dictResult, connectionDocker=None):
    """Settle, send the delete to a real shell, read back; return the kept list."""
    connectionDocker = connectionDocker or _DiskConnection()
    listDue = supersededTests.flistSettleSupersededRemovals(
        connectionDocker, S_CONTAINER_ID, dictResult)
    sCommand = supersededTests.fsBuildRemoveCommand([], listDue, shlex.quote)
    if sCommand:
        subprocess.run(["bash", "-c", sCommand], check=False)
    supersededTests.fnNoteFilesStillPresent(
        connectionDocker, S_CONTAINER_ID, dictResult, listDue)
    return dictResult[supersededTests.S_SUPERSEDED_KEPT_KEY]


def _flistTestsFolder(sRepo, sStep=S_STEP):
    return sorted(os.listdir(_fsTestsDirectory(sRepo, sStep)))


# -------------------------------------------------- what is removed


@pytest.mark.falsification
def testAnUneditedUnsuffixedPairGoesWithItsStandards(tmp_path):
    """Only the regenerated pair remains.

    Kills: planning no removal for a pair judged unedited, which left
    the earlier file to hold its category at untested.
    """
    sRepo = _fsBuildRepository(tmp_path, {
        S_UNSUFFIXED_TEST: _fsUneditedTest(),
        S_UNSUFFIXED_STANDARDS: _fsUneditedStandards()})
    dictResult = _fdictRegenerate(sRepo, _fdictWorkflow(sRepo))
    assert _flistRemoveAsTheRouteDoes(dictResult) == []
    assert _flistTestsFolder(sRepo) == [S_NEW_STANDARDS, S_NEW_TEST]
    dictCategory = dictResult["dictQuantitative"]
    assert supersededTests.S_SUPERSEDED_REMOVALS_KEY not in dictCategory
    assert supersededTests.S_SUPERSEDED_KEPT_KEY not in dictCategory


@pytest.mark.falsification
def testARenamedStepsEarlierPairIsRetiredByItsDeclaration(tmp_path):
    """A rename leaves the old suffix on the file; regenerating retires it.

    The rename cascade rewrites the directory in the declaration and
    leaves the file's name alone, while the generator derives the new
    name from the new directory. Without this the regeneration wrote a
    second file beside the first.

    Kills: ignoring the pair the step's own declaration named.
    """
    sOldStep, sNewStep = "EarlierName", S_STEP
    sOldTest = "test_quantitative_earlierName.py"
    sOldStandards = "quantitative_standards_earlierName.json"
    sRepo = _fsBuildRepository(tmp_path, {
        sOldTest: _fsUneditedTest(), sOldStandards: _fsUneditedStandards()})
    dictWorkflow = _fdictWorkflow(
        sRepo, sOldTest, sOldStandards, sStep=sOldStep)
    dictStep = dictWorkflow["listSteps"][0]
    stepRename._fnRewriteTestDeclarationPaths(dictStep, sOldStep, sNewStep)
    dictStep["sDirectory"] = sNewStep
    assert dictStep["dictTests"]["dictQuantitative"]["sFilePath"] == (
        sNewStep + "/tests/" + sOldTest)
    assert os.path.basename(
        testGenerator.fsQuantitativeTestPath(sNewStep)) == S_NEW_TEST
    dictResult = _fdictRegenerate(sRepo, dictWorkflow)
    assert _flistRemoveAsTheRouteDoes(dictResult) == []
    assert _flistTestsFolder(sRepo) == [S_NEW_STANDARDS, S_NEW_TEST]


def testATestFileWithNoStandardsBesideItGoesAlone(tmp_path):
    sRepo = _fsBuildRepository(
        tmp_path, {S_UNSUFFIXED_TEST: _fsUneditedTest()})
    dictResult = _fdictRegenerate(sRepo, _fdictWorkflow(sRepo))
    assert _flistRemoveAsTheRouteDoes(dictResult) == []
    assert _flistTestsFolder(sRepo) == [S_NEW_STANDARDS, S_NEW_TEST]


# ----------------------------------------------------- what is kept


@pytest.mark.falsification
def testAnEditedOrHandWrittenTestIsKeptAndNamed(tmp_path):
    """A researcher's test survives regeneration, stamped or not.

    Kills: removing a superseded test file without checking that it is
    vaibify's unedited output.
    """
    for sBody in (_fsUneditedTest() + "\ndef test_added():\n    pass\n",
                  "def test_by_hand():\n    assert True\n"):
        pathCase = tmp_path / str(len(sBody))
        pathCase.mkdir()
        sRepo = _fsBuildRepository(pathCase, {
            S_UNSUFFIXED_TEST: sBody,
            S_UNSUFFIXED_STANDARDS: _fsUneditedStandards()})
        dictResult = _fdictRegenerate(sRepo, _fdictWorkflow(sRepo))
        assert _flistRemoveAsTheRouteDoes(dictResult) == [{
            "sFile": S_UNSUFFIXED_TEST,
            "sReason": supersededTests.S_REASON_EDITED}]
        assert _flistTestsFolder(sRepo) == [
            S_UNSUFFIXED_STANDARDS, S_NEW_STANDARDS,
            S_UNSUFFIXED_TEST, S_NEW_TEST]
        assert supersededTests.fsDescribeKeptFiles(dictResult[
            supersededTests.S_SUPERSEDED_KEPT_KEY]).startswith(
            "Kept test_quantitative.py (it is not vaibify's unedited "
            "output).")


@pytest.mark.falsification
def testEditedStandardsKeepTheWholePair(tmp_path):
    """Tolerances a researcher tuned are not deleted with a template.

    Kills: removing a pair without checking its standards file.
    """
    sRepo = _fsBuildRepository(tmp_path, {
        S_UNSUFFIXED_TEST: _fsUneditedTest(),
        S_UNSUFFIXED_STANDARDS: '{"listStandards": [], "fDefaultRtol": 0.5}'})
    dictResult = _fdictRegenerate(sRepo, _fdictWorkflow(sRepo))
    assert _flistRemoveAsTheRouteDoes(dictResult) == [{
        "sFile": S_UNSUFFIXED_TEST,
        "sReason": supersededTests.S_REASON_STANDARDS_EDITED}]
    assert S_UNSUFFIXED_TEST in _flistTestsFolder(sRepo)
    assert S_UNSUFFIXED_STANDARDS in _flistTestsFolder(sRepo)


def testAnotherGeneratedFileOfTheCategoryIsLeftAlone(tmp_path):
    """Unedited does not mean obsolete: an added benchmark is not superseded.

    The extra pair is vaibify's unedited output, the step never
    declared it, and it does not carry the unsuffixed name. It is
    neither kind of superseded pair, so it is not even considered.
    """
    sExtraTest = "test_quantitative_secondBenchmark.py"
    sExtraStandards = "quantitative_standards_secondBenchmark.json"
    sRepo = _fsBuildRepository(tmp_path, {
        S_UNSUFFIXED_TEST: _fsUneditedTest(),
        S_UNSUFFIXED_STANDARDS: _fsUneditedStandards(),
        sExtraTest: _fsUneditedTest(),
        sExtraStandards: _fsUneditedStandards()})
    dictResult = _fdictRegenerate(sRepo, _fdictWorkflow(sRepo))
    assert _flistRemoveAsTheRouteDoes(dictResult) == []
    assert _flistTestsFolder(sRepo) == sorted([
        sExtraStandards, S_NEW_STANDARDS, sExtraTest, S_NEW_TEST])


def testForceOverwriteWidensNothing(tmp_path):
    """Forcing the replacement's overwrite gives no leave to delete an edit."""
    sRepo = _fsBuildRepository(tmp_path, {
        S_UNSUFFIXED_TEST: "def test_by_hand():\n    assert True\n",
        S_NEW_TEST: "def test_edited_replacement():\n    assert True\n"})
    dictResult = _fdictRegenerate(
        sRepo, _fdictWorkflow(sRepo), bForceOverwrite=True)
    assert [dictKept["sFile"] for dictKept in _flistRemoveAsTheRouteDoes(
        dictResult)] == [S_UNSUFFIXED_TEST]
    assert S_UNSUFFIXED_TEST in _flistTestsFolder(sRepo)


def testAFileThatCannotBeReadIsKept(tmp_path):
    sRepo = _fsBuildRepository(tmp_path, {
        S_UNSUFFIXED_TEST: _fsUneditedTest(),
        S_UNSUFFIXED_STANDARDS: _fsUneditedStandards()})
    connectionDocker = _DiskConnectionThatCannotReadOneFile(os.path.join(
        _fsTestsDirectory(sRepo), S_UNSUFFIXED_STANDARDS))
    dictResult = _fdictRegenerate(
        sRepo, _fdictWorkflow(sRepo), connectionDocker)
    assert _flistRemoveAsTheRouteDoes(dictResult, connectionDocker) == [{
        "sFile": S_UNSUFFIXED_TEST,
        "sReason": supersededTests.S_REASON_UNREADABLE}]
    assert S_UNSUFFIXED_TEST in _flistTestsFolder(sRepo)


def testAPairingTheNamesDoNotGiveIsKept(tmp_path):
    """A declaration naming some other standards file is not guessed at."""
    sRepo = _fsBuildRepository(tmp_path, {
        "test_quantitative_earlier.py": _fsUneditedTest(),
        "tunedStandards.json": _fsUneditedStandards()})
    dictWorkflow = _fdictWorkflow(
        sRepo, "test_quantitative_earlier.py", "tunedStandards.json")
    dictResult = _fdictRegenerate(sRepo, dictWorkflow)
    assert _flistRemoveAsTheRouteDoes(dictResult) == [{
        "sFile": "test_quantitative_earlier.py",
        "sReason": supersededTests.S_REASON_PAIRING_UNCLEAR}]
    assert "tunedStandards.json" in _flistTestsFolder(sRepo)


@pytest.mark.falsification
def testADeclaredFileOutsideTheTestsFolderIsNeverConsidered(tmp_path):
    """The declaration is workflow text; only the step's tests folder is in reach.

    Kills: taking a superseded path from the declaration without
    confining it to the folder the replacement was written into.
    """
    sRepo = _fsBuildRepository(tmp_path, {})
    sElsewhere = os.path.join(sRepo, "Archive", "test_quantitative_kept.py")
    _fnWrite(sElsewhere, _fsUneditedTest())
    dictWorkflow = _fdictWorkflow(sRepo)
    dictWorkflow["listSteps"][0]["dictTests"]["dictQuantitative"].update({
        "sFilePath": "Archive/test_quantitative_kept.py",
        "sStandardsPath": ""})
    dictResult = _fdictRegenerate(sRepo, dictWorkflow)
    assert _flistRemoveAsTheRouteDoes(dictResult) == []
    assert os.path.exists(sElsewhere)


@pytest.mark.falsification
def testAPlannedPathOutsideItsFolderIsRefusedAtTheDelete(tmp_path):
    """The delete re-confines every path, whatever the plan said.

    Kills: trusting a planned path at settlement without confining it.
    """
    sRepo = _fsBuildRepository(tmp_path, {})
    sElsewhere = os.path.join(sRepo, "Archive", "test_quantitative.py")
    _fnWrite(sElsewhere, _fsUneditedTest())
    dictResult = {"dictQuantitative": {
        supersededTests.S_SUPERSEDED_REMOVALS_KEY: [{
            "sTestsDirectory": _fsTestsDirectory(sRepo),
            "listFiles": [{"sPath": sElsewhere, "sSha256": "0" * 64}]}]}}
    assert _flistRemoveAsTheRouteDoes(dictResult) == [{
        "sFile": "test_quantitative.py",
        "sReason": supersededTests.S_REASON_NOT_REMOVED}]
    assert os.path.exists(sElsewhere)


@pytest.mark.falsification
def testAFileEditedAfterItWasJudgedIsKept(tmp_path):
    """The bytes are read again immediately before the delete.

    Kills: deleting on the plan's verdict without re-reading the file.
    """
    sRepo = _fsBuildRepository(tmp_path, {
        S_UNSUFFIXED_TEST: _fsUneditedTest(),
        S_UNSUFFIXED_STANDARDS: _fsUneditedStandards()})
    dictResult = _fdictRegenerate(sRepo, _fdictWorkflow(sRepo))
    _fnWrite(os.path.join(_fsTestsDirectory(sRepo), S_UNSUFFIXED_TEST),
             _fsUneditedTest() + "\ndef test_added_meanwhile():\n    pass\n")
    assert _flistRemoveAsTheRouteDoes(dictResult) == [{
        "sFile": S_UNSUFFIXED_TEST,
        "sReason": supersededTests.S_REASON_CHANGED_MEANWHILE}]
    assert S_UNSUFFIXED_TEST in _flistTestsFolder(sRepo)
    assert S_UNSUFFIXED_STANDARDS in _flistTestsFolder(sRepo)


@pytest.mark.falsification
def testASymbolicLinkIsNeverDeletedThrough(tmp_path):
    """A link that reads as an unedited test is refused by the shell that deletes.

    The link's target holds vaibify's unedited template, so every read
    judges it removable. The delete itself checks for a link, and what
    was left in place is read back and reported.

    Kills: sending a bare ``rm`` for a superseded file.
    """
    sRepo = _fsBuildRepository(tmp_path, {})
    sTarget = os.path.join(sRepo, "Archive", "keptTemplate.py")
    _fnWrite(sTarget, _fsUneditedTest())
    sLink = os.path.join(_fsTestsDirectory(sRepo), S_UNSUFFIXED_TEST)
    os.symlink(sTarget, sLink)
    dictResult = _fdictRegenerate(sRepo, _fdictWorkflow(sRepo, sDeclaredStandards=""))
    assert _flistRemoveAsTheRouteDoes(dictResult) == [{
        "sFile": S_UNSUFFIXED_TEST,
        "sReason": supersededTests.S_REASON_NOT_REMOVED}]
    assert os.path.islink(sLink)
    assert os.path.exists(sTarget)


# ------------------------------------------- when nothing is planned


@pytest.mark.parametrize("dictCategory", [
    {"sFilePath": "", "sError": "could not derive", "saCommands": []},
    {"sFilePath": "", "sNotApplicableReason": "no numbers", "saCommands": []},
    {"bNeedsOverwriteConfirm": True, "sFilePath": "/r/tests/t.py"},
])
def testNothingIsPlannedForACategoryThatWasNotWritten(tmp_path, dictCategory):
    """No replacement landed, so nothing was superseded."""
    sRepo = _fsBuildRepository(tmp_path, {
        S_UNSUFFIXED_TEST: _fsUneditedTest()})
    dictResult = {"dictQuantitative": dict(dictCategory)}
    supersededTests.fnPlanSupersededRemovals(
        _DiskConnection(), S_CONTAINER_ID, _fdictWorkflow(sRepo), 0,
        dictResult)
    assert dictResult == {"dictQuantitative": dictCategory}


def testTheRegeneratedPairIsNeverItsOwnPredecessor(tmp_path):
    """Regenerating in place supersedes nothing."""
    sRepo = _fsBuildRepository(tmp_path, {})
    dictWorkflow = _fdictWorkflow(sRepo, S_NEW_TEST, S_NEW_STANDARDS)
    _fdictRegenerate(sRepo, dictWorkflow)
    dictResult = _fdictRegenerate(sRepo, dictWorkflow)
    assert _flistRemoveAsTheRouteDoes(dictResult) == []
    assert _flistTestsFolder(sRepo) == [S_NEW_STANDARDS, S_NEW_TEST]
