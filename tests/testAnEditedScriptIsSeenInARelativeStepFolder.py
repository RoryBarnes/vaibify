"""An edited script marks its step out of date wherever the step lives.

A step's folder is written relative to the project, and the container
reads file times from its own working folder, not the project's. The
poll once asked for ``stepOne/run.py`` as it stood, got no time back, and
called the script unchanged. The outputs it was compared with were
already asked for by their full path.
"""

import os

import pytest

from vaibify.gui.fileIntegrity import flistExtractAllScriptPaths
from vaibify.gui.fileStatusManager import _fdictBuildScriptStatus

pytestmark = pytest.mark.falsification

I_TESTED = 1_000


def _fdictWorkflowAt(pathRepo):
    return {
        "sProjectRepoPath": str(pathRepo),
        "listSteps": [{
            "sDirectory": "stepOne",
            "saDataCommands": ["python run.py"],
            "saPlotCommands": ["python draw.py"],
            "saOutputDataFiles": ["out.dat"],
            "saPlotFiles": ["out.pdf"],
            "dictVerification": {
                "sUser": "passed",
                "sLastUserUpdate": "1970-01-01 00:16:40 UTC"},
        }],
    }


def _fnWriteStep(pathRepo, dictMtimes):
    pathStep = pathRepo / "stepOne"
    pathStep.mkdir(parents=True)
    for sName in ("run.py", "draw.py", "out.dat", "out.pdf"):
        (pathStep / sName).write_text(sName)
        iMtime = dictMtimes.get(sName, I_TESTED - 100)
        os.utime(pathStep / sName, (iMtime, iMtime))


def _fdictMeasure(listPaths, pathWorkingFolder):
    """Stat each path as the container does: from another folder."""
    dictModTimes = {}
    for sPath in listPaths:
        sResolved = os.path.join(str(pathWorkingFolder), sPath)
        if os.path.isfile(sResolved):
            dictModTimes[sPath] = str(int(os.stat(sResolved).st_mtime))
    return dictModTimes


def _fdictStatusAfter(tmp_path, dictMtimes):
    pathRepo = tmp_path / "repo"
    _fnWriteStep(pathRepo, dictMtimes)
    dictWorkflow = _fdictWorkflowAt(pathRepo)
    dictModTimes = _fdictMeasure(
        flistExtractAllScriptPaths(dictWorkflow), tmp_path)
    return _fdictBuildScriptStatus(
        dictWorkflow, dictModTimes, {"sRepoRoot": str(pathRepo)},
        dictMarkerMtimeByStep={"0": str(I_TESTED)})[0]


@pytest.mark.parametrize("sEdited", ["run.py", "draw.py"])
def test_a_script_edited_after_the_tests_marks_the_step(tmp_path, sEdited):
    """The poll asks for the script where it really is, and finds it newer.

    Kills: joining the script to its step folder alone, so the time is
    asked for in the container's own working folder
    """
    dictStatus = _fdictStatusAfter(tmp_path, {sEdited: I_TESTED + 50})
    assert dictStatus["sStatus"] == "modified"
    assert str(tmp_path / "repo" / "stepOne" / sEdited) in str(
        dictStatus["listStaleArtifacts"])


def test_scripts_older_than_the_tests_leave_the_step_alone(tmp_path):
    """The other side of the comparison, so "modified" is not a constant.

    Kills: calling every step modified
    """
    assert _fdictStatusAfter(tmp_path, {})["sStatus"] == "unchanged"


def test_an_absolute_script_path_is_not_moved(tmp_path):
    """A script named by its full path is measured where it says.

    Kills: putting the project folder in front of an absolute path
    """
    dictWorkflow = _fdictWorkflowAt(tmp_path)
    dictWorkflow["listSteps"][0]["saDataCommands"] = ["python /opt/run.py"]
    dictWorkflow["listSteps"][0]["saPlotCommands"] = []
    assert flistExtractAllScriptPaths(dictWorkflow) == ["/opt/run.py"]
    dictWorkflow["listSteps"][0]["sDirectory"] = "/data/stepOne"
    dictWorkflow["listSteps"][0]["saDataCommands"] = ["python run.py"]
    assert flistExtractAllScriptPaths(dictWorkflow) == [
        "/data/stepOne/run.py"]
