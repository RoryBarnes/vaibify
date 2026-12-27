"""A test file no command names can be deleted from the row that names it.

Researcher-reported: the warning said "Delete it if it is obsolete" and
offered nothing to delete it with, and a regeneration's kept files had
to be removed by hand. The hub now deletes a named test file on
request, with the standards file its name pairs with, and only when it
is PROVEN that no test command of the step names it.

* the plan takes a file no command names, with its unclaimed pair, and
  protects every file a command names and every declared standards
  file;
* it refuses a file a command names, a file whose coverage cannot be
  read, and anything that is not a test file, and refuses the whole
  request when any one name may not go;
* the real program deletes exactly the pair, and keeps a file that is
  the same file as one a command runs, even under another name;
* the route sends one confined delete under its mode-(a) admission, and
  answers 409, deleting nothing, when any requested name may not go;
* a leftover file in a tier the step declares not applicable is named
  in an information note, so it can be offered for deletion at all.

WHAT THIS DOES NOT COVER: the page (``tests/browser``).
"""

import os
import posixpath
import subprocess
import sys
from types import SimpleNamespace

import pytest

from tests.testAnUnnamedTestFileThatStillPassesIsWarnedAbout import (
    S_OLD_INTEGRITY, S_OLD_QUALITATIVE, _fdictState,
    _fnAssertTheStepHoldsLevelOne, _fsBuildProjectWithOldPassingFiles,
    _ftPollASignedOffStep,
)
from tests.testCarrierMigratedRoutes import (
    S_GENERATED_TESTS_DIRECTORY, S_PRIMITIVE_EXEC, _fnAssertSelectedRanUnder,
)
from tests.testDraftRoutes import S_CONTAINER_ID, S_PROJECT_REPO
from tests.testPerTestMarkerEndToEnd import _fdictWorkflowFor
from tests.testRetiredTestsGoUnderTheirOwnAdmission import (
    S_PROGRAM_MARK, _tConnect,
)
from vaibify.config import mutationAdmission
from vaibify.docker import confinedRemove
from vaibify.gui import unusedTestFiles


S_STEP_DIRECTORY = "stepA"
S_DECLARED_TEST = "test_integrity_stepA.py"
S_DECLARED_STANDARDS = "integrity_standards_stepA.json"
S_OLD_TEST = "test_integrity.py"
S_OLD_STANDARDS = "integrity_standards.json"
S_DECLARED_QUALITATIVE = "test_qualitative_x.py"
S_UNNEEDED_NOTE = (
    "test_qualitative_old.py and test_qualitative_x.py are in this step's "
    "tests folder, but this step does not need qualitative tests and none "
    "of its test commands names them. Delete them if they are left over.")


def _fdictStep(listIntegrityCommands=None):
    """A step whose integrity tier runs the declared file only."""
    return {
        "sDirectory": S_STEP_DIRECTORY,
        "saTestCommands": [],
        "dictTests": {"dictIntegrity": {
            "saCommands": listIntegrityCommands or [
                "python3 -m pytest tests/" + S_DECLARED_TEST],
            "sStandardsPath": (
                S_STEP_DIRECTORY + "/tests/" + S_DECLARED_STANDARDS)}},
    }


def _fsTestsFolder(sRepo):
    return posixpath.join(sRepo, S_STEP_DIRECTORY, "tests")


def _fdictPlan(listNames, dictStep=None, sRepo="/workspace/project"):
    return unusedTestFiles.fdictPlanRemoval(
        dictStep or _fdictStep(), listNames, sRepo)


# ------------------------------------------------------------ the plan


@pytest.mark.falsification
def testAFileNoCommandNamesGoesWithItsUnclaimedPair():
    """Kills: deleting the old test file but leaving the standards it read."""
    dictPlan = _fdictPlan([S_OLD_TEST])
    assert dictPlan["listRefused"] == []
    assert dictPlan["listRemovals"] == [{
        "sRoot": "/workspace/project",
        "sDirectory": _fsTestsFolder("/workspace/project"),
        "listProtectedNames": sorted([S_DECLARED_STANDARDS, S_DECLARED_TEST]),
        "listFiles": [{"sName": S_OLD_TEST, "sSha256": None},
                      {"sName": S_OLD_STANDARDS, "sSha256": None}],
    }]


@pytest.mark.falsification
def testAFileACommandNamesIsRefusedAndNothingIsPlanned():
    """Kills: letting the delete take a file a test command names."""
    dictPlan = _fdictPlan([S_OLD_TEST, S_DECLARED_TEST])
    assert dictPlan["listRemovals"] == []
    assert dictPlan["listRefused"] == [{
        "sFile": S_DECLARED_TEST,
        "sReason": unusedTestFiles.S_REASON_NAMED_BY_A_COMMAND}]


@pytest.mark.falsification
def testAFileWhoseCoverageCannotBeReadIsRefused():
    """Kills: deleting a file a command vaibify cannot read may be running."""
    dictPlan = _fdictPlan(
        [S_OLD_TEST], _fdictStep(["bash runIntegrity.sh"]))
    assert dictPlan["listRemovals"] == []
    assert dictPlan["listRefused"] == [{
        "sFile": S_OLD_TEST,
        "sReason": unusedTestFiles.S_REASON_COVERAGE_UNKNOWN}]


@pytest.mark.falsification
def testAnythingButATestFileIsRefused():
    """Kills: accepting a name because no command names it, test file or not."""
    for sName in ("conftest.py", "../" + S_OLD_TEST, "sub/" + S_OLD_TEST,
                  S_OLD_STANDARDS, "test_notes.txt"):
        dictPlan = _fdictPlan([sName])
        assert dictPlan["listRemovals"] == [], sName
        assert dictPlan["listRefused"] == [{
            "sFile": sName,
            "sReason": unusedTestFiles.S_REASON_NOT_A_TEST_FILE}], sName


@pytest.mark.falsification
def testADeclaredStandardsFileIsNeverPairedForDeletion():
    """Kills: deleting a standards file a category of the step declares."""
    dictStep = _fdictStep()
    dictStep["dictTests"]["dictIntegrity"]["sStandardsPath"] = (
        S_STEP_DIRECTORY + "/tests/" + S_OLD_STANDARDS)
    dictPlan = _fdictPlan([S_OLD_TEST], dictStep)
    assert dictPlan["listRemovals"][0]["listFiles"] == [
        {"sName": S_OLD_TEST, "sSha256": None}]


def testTheRefusalSaysWhatStaysAndWhy():
    sMessage = unusedTestFiles.fsDescribeRefusal(
        _fdictPlan([S_DECLARED_TEST])["listRefused"])
    assert sMessage == (
        "Nothing was deleted. test_integrity_stepA.py cannot be deleted "
        "here: a test command names it.")


# ------------------------------------------------------ the real program


def _fsBuildRepo(tmp_path, listNames):
    sRepo = str(tmp_path / "repo")
    os.makedirs(_fsTestsFolder(sRepo))
    for sName in listNames:
        with open(os.path.join(_fsTestsFolder(sRepo), sName), "w") as fileOut:
            fileOut.write(sName)
    return sRepo


def _fdictRunTheDelete(sRepo, listNames):
    """Plan, run the real program on this host, and describe what it did."""
    dictPlan = _fdictPlan(listNames, sRepo=sRepo)
    assert dictPlan["listRefused"] == []
    listArguments = confinedRemove.flistRemoveProgramArguments(True)
    processRun = subprocess.run(
        [sys.executable, "-I", "-c", listArguments[-1]],
        input=confinedRemove.fbaEncodeRemoveRequest(dictPlan["listRemovals"]),
        capture_output=True, check=False)
    return unusedTestFiles.fdictDescribeOutcome(
        dictPlan["listRemovals"], SimpleNamespace(
            iExitCode=processRun.returncode,
            sStdout=processRun.stdout.decode("utf-8"),
            sStderr=processRun.stderr.decode("utf-8")), "A01")


@pytest.mark.skipif(not hasattr(os, "supports_dir_fd") or
                    os.unlink not in os.supports_dir_fd,
                    reason="this Python cannot remove relative to a folder")
def testTheDeleteRemovesThePairAndNothingElse(tmp_path):
    sRepo = _fsBuildRepo(tmp_path, [
        S_DECLARED_TEST, S_DECLARED_STANDARDS, S_OLD_TEST, S_OLD_STANDARDS,
        "conftest.py"])
    dictOutcome = _fdictRunTheDelete(sRepo, [S_OLD_TEST])
    assert dictOutcome == {
        "listRemoved": [S_OLD_TEST, S_OLD_STANDARDS], "listKept": [],
        "sMessage": ("Deleted test_integrity.py and integrity_standards.json "
                     "from step A01's tests folder.")}
    assert sorted(os.listdir(_fsTestsFolder(sRepo))) == sorted(
        ["conftest.py", S_DECLARED_STANDARDS, S_DECLARED_TEST])


@pytest.mark.falsification
@pytest.mark.skipif(not hasattr(os, "supports_dir_fd") or
                    os.unlink not in os.supports_dir_fd,
                    reason="this Python cannot remove relative to a folder")
def testAHardLinkToTheFileACommandRunsIsKept(tmp_path):
    """Kills: sending the delete without the step's own files as protected."""
    sRepo = _fsBuildRepo(tmp_path, [S_DECLARED_TEST])
    os.link(os.path.join(_fsTestsFolder(sRepo), S_DECLARED_TEST),
            os.path.join(_fsTestsFolder(sRepo), S_OLD_TEST))
    dictOutcome = _fdictRunTheDelete(sRepo, [S_OLD_TEST])
    assert dictOutcome["listRemoved"] == []
    assert dictOutcome["listKept"] == [{
        "sFile": S_OLD_TEST,
        "sReason": "it is the same file as one the step's tests use"}]
    assert sorted(os.listdir(_fsTestsFolder(sRepo))) == sorted(
        [S_DECLARED_TEST, S_OLD_TEST])


# ------------------------------------------------------------ the route


def _fresponseDelete(client, listNames):
    return client.post(
        f"/api/steps/{S_CONTAINER_ID}/0/delete-unused-test-files",
        json={"listTestFileNames": listNames})


def testTheRouteSendsOneConfinedDeleteUnderTheSynchronousAdmission():
    client, connectionDocker = _tConnect()
    sOldTest = S_GENERATED_TESTS_DIRECTORY + "/test_quantitative.py"
    sOldStandards = (S_GENERATED_TESTS_DIRECTORY +
                     "/quantitative_standards.json")
    connectionDocker._dictFiles[sOldTest] = b"old test"
    connectionDocker._dictFiles[sOldStandards] = b"{}"
    responseHttp = _fresponseDelete(client, ["test_quantitative.py"])
    assert responseHttp.status_code == 200, responseHttp.text
    _fnAssertSelectedRanUnder(
        connectionDocker,
        lambda dictReached: (
            dictReached["sPrimitive"] == S_PRIMITIVE_EXEC
            and S_PROGRAM_MARK in dictReached["sCommand"]),
        mutationAdmission.S_ADMISSION_MODE_SYNCHRONOUS,
        "delete of a test file no command names",
    )
    dictRemoval = connectionDocker.listRemoveRequests[0]["listRemovals"][0]
    assert dictRemoval["sRoot"] == S_PROJECT_REPO
    assert dictRemoval["sDirectory"] == S_GENERATED_TESTS_DIRECTORY
    assert dictRemoval["listFiles"] == [
        {"sName": "test_quantitative.py", "sSha256": None},
        {"sName": "quantitative_standards.json", "sSha256": None}]
    assert sOldTest not in connectionDocker._dictFiles
    assert sOldStandards not in connectionDocker._dictFiles
    assert responseHttp.json()["listRemoved"] == [
        "test_quantitative.py", "quantitative_standards.json"]


@pytest.mark.falsification
def testTheRouteRefusesTheWholeRequestWhenOneNameMayNotGo():
    """One name the hub refuses keeps every file, and nothing is sent.

    Kills: the route running the delete over the plan's refusal.
    """
    client, connectionDocker = _tConnect()
    responseHttp = _fresponseDelete(
        client, ["test_quantitative.py", "conftest.py"])
    assert responseHttp.status_code == 409, responseHttp.text
    assert responseHttp.json()["detail"]["sRefusal"] == (
        unusedTestFiles.S_REFUSAL_NOT_UNUSED)
    assert connectionDocker.listRemoveRequests == []


# ------------------------------------------------ a tier the step skips


@pytest.mark.falsification
def testALeftoverInATierTheStepDoesNotNeedIsNamedAsInformation(tmp_path):
    """Kills: leaving a not-applicable tier's leftover file unnamed.

    The step states a reason its qualitative tier does not apply, so
    no warning is written for it. Its files are still in
    the folder -- the old one and the one its commands used to name --
    and the researcher can delete only what is named: the hub names
    them in a note of their own. The step keeps Level 1.
    """
    sRepo = _fsBuildProjectWithOldPassingFiles(tmp_path, [S_OLD_QUALITATIVE])
    dictWorkflow = _fdictWorkflowFor(sRepo)
    dictStep = dictWorkflow["listSteps"][0]
    dictStep["dictTests"]["dictQualitative"] = {
        "saCommands": [], "sFilePath": "",
        "sNotApplicableReason": "The outputs have no names to check."}
    dictStep["dictVerification"]["sQualitative"] = "unnecessary"
    dictWorkflow, _dictCtx, dictAnswer = _ftPollASignedOffStep(
        sRepo, dictWorkflow)
    dictQualitative = _fdictState(dictAnswer, "qualitative")
    assert dictQualitative.get("listUnneededTierFiles") == [
        S_OLD_QUALITATIVE, S_DECLARED_QUALITATIVE]
    assert dictQualitative.get("sUnneededTierNote") == S_UNNEEDED_NOTE
    assert dictQualitative["sUndeclaredPassingNote"] == ""
    _fnAssertTheStepHoldsLevelOne(dictWorkflow, dictAnswer)


def testATierTheStepCountsNamesNoUnneededFile(tmp_path):
    """The control: the same old file in a counted tier is a warning instead."""
    sRepo = _fsBuildProjectWithOldPassingFiles(tmp_path, [S_OLD_INTEGRITY])
    _dictWorkflow, _dictCtx, dictAnswer = _ftPollASignedOffStep(sRepo)
    dictIntegrity = _fdictState(dictAnswer, "integrity")
    assert dictIntegrity["listUnneededTierFiles"] == []
    assert dictIntegrity["sUnneededTierNote"] == ""
    assert dictIntegrity["listUndeclaredPassingFiles"] == [S_OLD_INTEGRITY]
