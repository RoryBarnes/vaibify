"""A test path written in full still names the test file.

Steps record their test files relative to the project repository. An
agent, or a hand edit, can record the full container path instead. It
used to be joined to the step's folder again, which named a file that
does not exist, so the test dropped out of the step's test times and of
the published file list without a word.
"""

import json
import posixpath
from unittest.mock import MagicMock, patch

import pytest

from vaibify.gui import workflowManager, workflowMigrations
from vaibify.gui.fileStatusManager import _flistResolveTestSourcePaths
from vaibify.reproducibility.manifestWriter import flistStepTestFileRepoPaths

pytestmark = pytest.mark.falsification

S_REPOSITORY = "/workspace/repo"
S_WORKFLOW_PATH = S_REPOSITORY + "/.vaibify/projects/project.json"
S_TEST_FILE = "simulate/tests/test_integrity.py"
S_STANDARDS_FILE = "simulate/tests/standards.json"


def _fdictWorkflowWithFullPaths():
    """A file already at the current schema, so no migration step runs."""
    dictWorkflow = {
        "sPlotDirectory": "Plot",
        "listSteps": [{
            "sName": "Simulate", "sDirectory": "simulate",
            "saPlotCommands": [], "saPlotFiles": [],
            "dictTests": {
                "dictIntegrity": {
                    "saCommands": ["pytest tests/test_integrity.py"],
                    "sFilePath": posixpath.join(S_REPOSITORY, S_TEST_FILE),
                    "sStandardsPath": posixpath.join(
                        S_REPOSITORY, S_STANDARDS_FILE),
                },
            },
        }],
    }
    workflowMigrations.fnStampCurrentVersion(dictWorkflow)
    return dictWorkflow


def test_loading_cleans_a_path_written_in_full():
    """Every reader then finds the file: the poll and the manifest.

    Kills: cleaning only files older than the current schema
    """
    mockDocker = MagicMock()
    mockDocker.fbaFetchFile.return_value = json.dumps(
        _fdictWorkflowWithFullPaths()).encode("utf-8")
    dictWorkflow = workflowManager.fdictLoadWorkflowFromContainer(
        mockDocker, "containerId", S_WORKFLOW_PATH)
    dictStep = dictWorkflow["listSteps"][0]
    assert posixpath.join(S_REPOSITORY, S_TEST_FILE) in (
        _flistResolveTestSourcePaths(dictStep, {"sRepoRoot": S_REPOSITORY}))
    assert flistStepTestFileRepoPaths(dictStep) == [S_TEST_FILE]


def test_saving_cleans_a_path_written_in_full():
    """One place prepares every save, whichever route asked for it.

    Kills: writing the path as the caller sent it
    """
    dictWorkflow = _fdictWorkflowWithFullPaths()
    with patch.object(workflowManager, "_fnDeriveProofLevel"):
        sJson, _, _, _ = workflowManager.ftPrepareWorkflowForSave(
            MagicMock(), "containerId", dictWorkflow, S_WORKFLOW_PATH)
    for dictSaved in (json.loads(sJson), dictWorkflow):
        dictIntegrity = dictSaved["listSteps"][0]["dictTests"]["dictIntegrity"]
        assert dictIntegrity["sFilePath"] == S_TEST_FILE
        assert dictIntegrity["sStandardsPath"] == S_STANDARDS_FILE
