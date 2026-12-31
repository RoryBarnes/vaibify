"""A regeneration removes the pair it replaces, and nothing else.

Regenerating a category wrote ``test_<category>_<step>.py`` beside the
file the category had declared before and repointed the category at
the new one. The old file was then run by no command, and because a
category counts every category-named file in the folder, it held the
category at untested for good.

Removing files from a researcher's repository is the dangerous half of
the fix, so these tests are mostly about what must SURVIVE. The real
generator writes the replacement into a real directory, the plan, the
request and the reading of the report are the route's own functions,
and the delete is the program the route sends, run by a real
interpreter over real directories -- a symbolic link is a real one, a
hard link a real one, and a folder swapped for a link really is.

Removed: the pair the category declared before, and the unsuffixed pair
an older generator wrote, when both files are vaibify's unedited
output. Kept, and named: an edited or hand-written test, edited
standards, a standards or test file that is there and empty, a file
that cannot be read, a pairing the names do not give, a file outside
the folder, a file that changed after it was judged, a symbolic link,
a file below a folder reached through a link -- and every other file
of the category, which may be a benchmark the researcher added on
purpose. Never touched and never reported: a name that is the
replacement itself.

WHAT THIS DOES NOT COVER: the admission the delete runs under
(``testRetiredTestsGoUnderTheirOwnAdmission``).
"""

import json
import os
import shutil
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from tests.testPerTestMarkerEndToEnd import LocalProjectConnection
from vaibify.docker import confinedRemove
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

    def ftRunProgramWithStdin(self, sContainerId, listCommand, baStdin):
        """Run the program the route sends, with this interpreter.

        The argument vector is the route's own; only the interpreter's
        name is swapped for the one running the tests, as the host leg
        swaps it for the hub's.
        """
        iProgram = listCommand.index("-c")
        processRun = subprocess.run(
            [sys.executable] + listCommand[iProgram - 1:], input=baStdin,
            capture_output=True, check=False)
        return SimpleNamespace(
            iExitCode=processRun.returncode,
            sStdout=processRun.stdout.decode("utf-8"),
            sStderr=processRun.stderr.decode("utf-8"))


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


def _fsStandardsEditedAfterTheirDigest():
    """Return vaibify's standards with a tolerance changed, digest kept."""
    dictStandards = json.loads(_fsUneditedStandards())
    dictStandards["fDefaultRtol"] = 0.5
    return json.dumps(dictStandards)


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


def _flistRemoveAsTheRouteDoes(
    dictResult, connectionDocker=None, listUnjudgedPaths=(), sRepo="",
):
    """Build the removals, run the real program, read its report; return the kept list.

    The three calls are the route's, in the route's order; only the
    carrier that admits the program is absent.
    """
    connectionDocker = connectionDocker or _DiskConnection()
    listRemovals = supersededTests.flistBuildRemovals(
        dictResult, list(listUnjudgedPaths), sRepo)
    baRequest = supersededTests.fbaEncodeSendableRemovals(listRemovals)
    tExecResult = connectionDocker.ftRunProgramWithStdin(
        S_CONTAINER_ID, confinedRemove.flistRemoveProgramArguments(),
        baRequest) if baRequest else None
    supersededTests.fnRecordRemovalReport(
        dictResult, listRemovals, tExecResult)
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
    for sBody, sReason in (
            (_fsUneditedTest() + "\ndef test_added():\n    pass\n",
             "it is not vaibify's unedited output"),
            ("def test_by_hand():\n    assert True\n",
             "it carries no vaibify stamp, so vaibify cannot tell whether "
             "it was edited")):
        pathCase = tmp_path / str(len(sBody))
        pathCase.mkdir()
        sRepo = _fsBuildRepository(pathCase, {
            S_UNSUFFIXED_TEST: sBody,
            S_UNSUFFIXED_STANDARDS: _fsUneditedStandards()})
        dictResult = _fdictRegenerate(sRepo, _fdictWorkflow(sRepo))
        assert _flistRemoveAsTheRouteDoes(dictResult) == [{
            "sFile": S_UNSUFFIXED_TEST, "sReason": sReason}]
        assert _flistTestsFolder(sRepo) == [
            S_UNSUFFIXED_STANDARDS, S_NEW_STANDARDS,
            S_UNSUFFIXED_TEST, S_NEW_TEST]
        assert supersededTests.fsDescribeKeptFiles(dictResult[
            supersededTests.S_SUPERSEDED_KEPT_KEY]).startswith(
            "Kept test_quantitative.py (" + sReason + ").")


@pytest.mark.falsification
def testATestWithNoStampIsKeptWithoutAClaimThatItWasEdited(tmp_path):
    """A file written before stamping is not said to have been edited.

    Vaibify cannot tell an old generated file from a hand-written one
    when neither carries a stamp, so it keeps both and says only that.

    Kills: giving an unstamped file the reason of a stamped file whose
    text no longer matches its stamp.
    """
    sRepo = _fsBuildRepository(tmp_path, {
        S_UNSUFFIXED_TEST: '"""Tests generated by vaibify."""\n'
                           "def test_from_an_older_generator():\n"
                           "    assert True\n",
        S_UNSUFFIXED_STANDARDS: _fsUneditedStandards()})
    dictResult = _fdictRegenerate(sRepo, _fdictWorkflow(sRepo))
    assert _flistRemoveAsTheRouteDoes(dictResult) == [{
        "sFile": S_UNSUFFIXED_TEST,
        "sReason": "it carries no vaibify stamp, so vaibify cannot tell "
                   "whether it was edited"}]
    assert S_UNSUFFIXED_TEST in _flistTestsFolder(sRepo)


@pytest.mark.falsification
def testStandardsWithNoDigestKeepThePairWithoutAClaim(tmp_path):
    """Standards written before digests are not said to have been edited.

    Kills: giving a standards file with no digest the reason of one
    whose digest no longer matches.
    """
    sRepo = _fsBuildRepository(tmp_path, {
        S_UNSUFFIXED_TEST: _fsUneditedTest(),
        S_UNSUFFIXED_STANDARDS: '{"listStandards": [], "fDefaultRtol": 0.5}'})
    dictResult = _fdictRegenerate(sRepo, _fdictWorkflow(sRepo))
    assert _flistRemoveAsTheRouteDoes(dictResult) == [{
        "sFile": S_UNSUFFIXED_TEST,
        "sReason": "its standards file carries no vaibify digest, so "
                   "vaibify cannot tell whether it was edited"}]
    assert S_UNSUFFIXED_TEST in _flistTestsFolder(sRepo)
    assert S_UNSUFFIXED_STANDARDS in _flistTestsFolder(sRepo)


@pytest.mark.falsification
def testEditedStandardsKeepTheWholePair(tmp_path):
    """Tolerances a researcher tuned are not deleted with a template.

    Kills: removing a pair without checking its standards file.
    """
    sRepo = _fsBuildRepository(tmp_path, {
        S_UNSUFFIXED_TEST: _fsUneditedTest(),
        S_UNSUFFIXED_STANDARDS: _fsStandardsEditedAfterTheirDigest()})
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

    A planned path becomes a NAME inside the tests folder, so one that
    is not directly inside that folder must never be turned into one:
    its name would point at a different file.

    Kills: turning a planned path into a name without checking that it
    lies directly inside the tests folder.
    """
    sRepo = _fsBuildRepository(tmp_path, {})
    sElsewhere = os.path.join(sRepo, "Archive", "test_quantitative.py")
    _fnWrite(sElsewhere, _fsUneditedTest())
    dictResult = {"dictQuantitative": {
        supersededTests.S_SUPERSEDED_REMOVALS_KEY: [{
            "sRoot": sRepo, "sTestsDirectory": _fsTestsDirectory(sRepo),
            "listProtectedNames": [],
            "listFiles": [{"sPath": sElsewhere, "sSha256": "0" * 64}]}]}}
    assert _flistRemoveAsTheRouteDoes(dictResult) == [{
        "sFile": "test_quantitative.py",
        "sReason": supersededTests.S_REASON_NOT_REMOVED}]
    assert os.path.exists(sElsewhere)


@pytest.mark.falsification
def testAFileEditedAfterItWasJudgedIsKept(tmp_path):
    """The bytes are hashed again by the program, immediately before the delete.

    Kills: unlinking on the plan's verdict without comparing the bytes
    the folder holds now with the digest the plan recorded.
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
    """A link that reads as an unedited test is refused by the program that deletes.

    The link's target holds vaibify's unedited template, so every read
    by path judges it removable. The delete looks at the name without
    following it and takes a regular file only, and says so.

    Kills: unlinking a name without checking that it is a regular file.
    """
    sRepo = _fsBuildRepository(tmp_path, {})
    sTarget = os.path.join(sRepo, "Archive", "keptTemplate.py")
    _fnWrite(sTarget, _fsUneditedTest())
    sLink = os.path.join(_fsTestsDirectory(sRepo), S_UNSUFFIXED_TEST)
    os.symlink(sTarget, sLink)
    dictResult = _fdictRegenerate(sRepo, _fdictWorkflow(sRepo, sDeclaredStandards=""))
    assert _flistRemoveAsTheRouteDoes(dictResult) == [{
        "sFile": S_UNSUFFIXED_TEST,
        "sReason": supersededTests.S_REASON_NOT_A_FILE}]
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


# --------------------------------- the delete never leaves the tests folder


def _fsSwapTheStepFolderForALink(sRepo):
    """Move the step folder aside and put a link to a twin in its place.

    The twin holds the same files with the same bytes, so every check of
    a file's CONTENT made through the link still agrees with the plan.
    Only the walk can tell that the folder is no longer the one judged.
    """
    sStep = os.path.join(sRepo, S_STEP)
    sTwin = os.path.join(sRepo, "OtherStep")
    shutil.copytree(sStep, sTwin)
    os.rename(sStep, os.path.join(sRepo, "StepOneMovedAside"))
    os.symlink(sTwin, sStep)
    return os.path.join(sTwin, "tests")


@pytest.mark.falsification
def testAStepFolderSwappedForALinkCarriesNoDeleteElsewhere(tmp_path):
    """A linked ancestor is refused; nothing in the folder it leads to is deleted.

    The step folder is swapped for a symbolic link after the plan was
    made. The tests folder below it is a real directory and each file a
    real file with the planned bytes, so a guard that looks only at the
    folder and the file passes them. The delete must walk every
    component from the project repository without following a link.

    Kills: opening a component of the tests folder's path with a call
    that follows a symbolic link.
    """
    sRepo = _fsBuildRepository(tmp_path, {
        S_UNSUFFIXED_TEST: _fsUneditedTest(),
        S_UNSUFFIXED_STANDARDS: _fsUneditedStandards()})
    dictResult = _fdictRegenerate(sRepo, _fdictWorkflow(sRepo))
    sTwinTests = _fsSwapTheStepFolderForALink(sRepo)
    listBefore = sorted(os.listdir(sTwinTests))
    listKept = _flistRemoveAsTheRouteDoes(dictResult)
    assert sorted(os.listdir(sTwinTests)) == listBefore
    assert S_UNSUFFIXED_TEST in listBefore
    assert listKept == [
        {"sFile": sName,
         "sReason": supersededTests.S_REASON_FOLDER_NOT_CONFINED}
        for sName in (S_UNSUFFIXED_TEST, S_UNSUFFIXED_STANDARDS)]


@pytest.mark.falsification
def testANameThatIsTheReplacementItselfIsNeverDeleted(tmp_path):
    """Two names for one file: the earlier name is the replacement, so it stays.

    A declared name that differs from the replacement's only in case IS
    the replacement on a case-insensitive file system, and spelling
    cannot tell. Identity can, on any file system: here the earlier
    name is a hard link to the file the generator then writes. Nothing
    is deleted and nothing is reported as kept, because no earlier file
    exists.

    Kills: deciding "not the file just written" by the name alone.
    """
    sEarlier = "test_quantitative_earlier.py"
    sRepo = _fsBuildRepository(tmp_path, {S_NEW_TEST: _fsUneditedTest()})
    sTests = _fsTestsDirectory(sRepo)
    os.link(os.path.join(sTests, S_NEW_TEST), os.path.join(sTests, sEarlier))
    dictWorkflow = _fdictWorkflow(sRepo, sEarlier, sDeclaredStandards="")
    dictResult = _fdictRegenerate(sRepo, dictWorkflow)
    assert os.path.samefile(
        os.path.join(sTests, S_NEW_TEST), os.path.join(sTests, sEarlier))
    assert _flistRemoveAsTheRouteDoes(dictResult) == []
    assert _flistTestsFolder(sRepo) == [
        S_NEW_STANDARDS, sEarlier, S_NEW_TEST]


def testANameDifferingOnlyInCaseNeverCostsTheReplacement(tmp_path):
    """Whatever the file system makes of the two spellings, the replacement survives.

    Where case is ignored the earlier name is the replacement: nothing
    is deleted and nothing is reported. Where case matters the earlier
    pair is a different pair, unedited, and goes.
    """
    sEarlierTest = "test_quantitative_stepone.py"
    sEarlierStandards = "quantitative_standards_stepone.json"
    sRepo = _fsBuildRepository(tmp_path, {
        sEarlierTest: _fsUneditedTest(),
        sEarlierStandards: _fsUneditedStandards()})
    sTests = _fsTestsDirectory(sRepo)
    bCaseIsIgnored = os.path.exists(os.path.join(sTests, S_NEW_TEST))
    dictResult = _fdictRegenerate(
        sRepo, _fdictWorkflow(sRepo, sEarlierTest, sEarlierStandards))
    assert _flistRemoveAsTheRouteDoes(dictResult) == []
    assert os.path.exists(os.path.join(sTests, S_NEW_TEST))
    assert os.path.exists(os.path.join(sTests, S_NEW_STANDARDS))
    assert len(_flistTestsFolder(sRepo)) == 2
    if not bCaseIsIgnored:
        assert _flistTestsFolder(sRepo) == [S_NEW_STANDARDS, S_NEW_TEST]


# ------------------------------------ present is not the same as absent


@pytest.mark.falsification
def testAnEmptyStandardsFileKeepsThePair(tmp_path):
    """A standards file that exists and holds nothing is not an absent one.

    Kills: reading an existing standards file with no bytes as "no
    standards file", which scheduled its test for deletion.
    """
    sRepo = _fsBuildRepository(tmp_path, {
        S_UNSUFFIXED_TEST: _fsUneditedTest(), S_UNSUFFIXED_STANDARDS: ""})
    dictResult = _fdictRegenerate(sRepo, _fdictWorkflow(sRepo))
    assert _flistRemoveAsTheRouteDoes(dictResult) == [{
        "sFile": S_UNSUFFIXED_TEST,
        "sReason": supersededTests.S_REASON_STANDARDS_UNREADABLE}]
    assert S_UNSUFFIXED_TEST in _flistTestsFolder(sRepo)
    assert S_UNSUFFIXED_STANDARDS in _flistTestsFolder(sRepo)


@pytest.mark.parametrize("baStandards", [
    b"\xff\xfe\x00not text", b"{not json", b"[]"])
def testAStandardsFileThatIsNotReadableAsStandardsKeepsThePair(
    tmp_path, baStandards,
):
    """Not UTF-8, not JSON, or not an object: kept, and named with the reason."""
    sRepo = _fsBuildRepository(
        tmp_path, {S_UNSUFFIXED_TEST: _fsUneditedTest()})
    with open(os.path.join(
            _fsTestsDirectory(sRepo), S_UNSUFFIXED_STANDARDS), "wb") as fileOut:
        fileOut.write(baStandards)
    dictResult = _fdictRegenerate(sRepo, _fdictWorkflow(sRepo))
    assert _flistRemoveAsTheRouteDoes(dictResult) == [{
        "sFile": S_UNSUFFIXED_TEST,
        "sReason": supersededTests.S_REASON_STANDARDS_UNREADABLE}]
    assert S_UNSUFFIXED_TEST in _flistTestsFolder(sRepo)


@pytest.mark.falsification
def testAnEmptyTestFileIsKeptAndNamed(tmp_path):
    """An earlier test file that exists and holds nothing is not vaibify's output.

    Kills: reading an existing test file with no bytes as "no test
    file", which said nothing about a file left in the folder.
    """
    sRepo = _fsBuildRepository(tmp_path, {
        S_UNSUFFIXED_TEST: "",
        S_UNSUFFIXED_STANDARDS: _fsUneditedStandards()})
    dictResult = _fdictRegenerate(sRepo, _fdictWorkflow(sRepo))
    assert _flistRemoveAsTheRouteDoes(dictResult) == [{
        "sFile": S_UNSUFFIXED_TEST,
        "sReason": supersededTests.S_REASON_UNSTAMPED}]
    assert S_UNSUFFIXED_TEST in _flistTestsFolder(sRepo)
    assert S_UNSUFFIXED_STANDARDS in _flistTestsFolder(sRepo)


# -------------------- the files of a category that became not applicable


def _flistNotApplicablePaths(sRepo):
    return [os.path.join(_fsTestsDirectory(sRepo), sName)
            for sName in (S_NEW_TEST, S_NEW_STANDARDS)]


def testTheFilesOfACategoryThatNoLongerAppliesGoThroughTheSameDelete(tmp_path):
    """They ride the same confined program, by the route's same three calls."""
    sRepo = _fsBuildRepository(tmp_path, {
        S_NEW_TEST: _fsUneditedTest(), S_NEW_STANDARDS: _fsUneditedStandards(),
        "test_quantitative_mine.py": "def test_mine():\n    assert True\n"})
    assert _flistRemoveAsTheRouteDoes(
        {}, listUnjudgedPaths=_flistNotApplicablePaths(sRepo),
        sRepo=sRepo) == []
    assert _flistTestsFolder(sRepo) == ["test_quantitative_mine.py"]


def testTheyAreConfinedToTheProjectRepositoryToo(tmp_path):
    """No digest was recorded for them; the walk still refuses a linked folder."""
    sRepo = _fsBuildRepository(tmp_path, {
        S_NEW_TEST: _fsUneditedTest(), S_NEW_STANDARDS: _fsUneditedStandards()})
    listPaths = _flistNotApplicablePaths(sRepo)
    sTwinTests = _fsSwapTheStepFolderForALink(sRepo)
    assert _flistRemoveAsTheRouteDoes(
        {}, listUnjudgedPaths=listPaths, sRepo=sRepo) == [
            {"sFile": sName,
             "sReason": supersededTests.S_REASON_FOLDER_NOT_CONFINED}
            for sName in (S_NEW_TEST, S_NEW_STANDARDS)]
    assert sorted(os.listdir(sTwinTests)) == [S_NEW_STANDARDS, S_NEW_TEST]


def testWithoutAProjectRepositoryNothingIsSentAndTheFilesAreNamed(tmp_path):
    """A removal that cannot be confined is not attempted, and says so."""
    sRepo = _fsBuildRepository(tmp_path, {S_NEW_TEST: _fsUneditedTest()})
    connectionDocker = _DiskConnection()
    connectionDocker.ftRunProgramWithStdin = None
    assert _flistRemoveAsTheRouteDoes(
        {}, connectionDocker,
        listUnjudgedPaths=_flistNotApplicablePaths(sRepo)[:1], sRepo="") == [
            {"sFile": S_NEW_TEST,
             "sReason": supersededTests.S_REASON_NOT_REMOVED}]
    assert _flistTestsFolder(sRepo) == [S_NEW_TEST]


def testAProjectRepositoryPathWithATrailingSlashStillConfinesAndRemoves(
    tmp_path,
):
    """The root is put in its normal form, not refused for how it was spelled."""
    sRepo = _fsBuildRepository(tmp_path, {
        S_UNSUFFIXED_TEST: _fsUneditedTest(),
        S_UNSUFFIXED_STANDARDS: _fsUneditedStandards(),
        S_NEW_TEST: _fsUneditedTest()})
    dictWorkflow = _fdictWorkflow(sRepo)
    dictWorkflow["sProjectRepoPath"] = sRepo + "/"
    dictResult = _fdictRegenerate(sRepo, dictWorkflow)
    assert _flistRemoveAsTheRouteDoes(dictResult) == []
    assert _flistTestsFolder(sRepo) == [S_NEW_STANDARDS, S_NEW_TEST]
    assert _flistRemoveAsTheRouteDoes(
        {}, sRepo=sRepo + "/", listUnjudgedPaths=[
            os.path.join(_fsTestsDirectory(sRepo), S_NEW_TEST)]) == []
    assert _flistTestsFolder(sRepo) == [S_NEW_STANDARDS]
