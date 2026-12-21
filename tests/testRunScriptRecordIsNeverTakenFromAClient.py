"""The script bytes a run started from are written by the run alone.

A step's run statistics hold the record that says "the step has run
with these script bytes" (``dictScriptHashes``, and the scripts a run
found changed at its end). A script the sign-off never saw reads as run
on the strength of that record, so it is evidence, and the step-update
route accepts a whole ``dictRunStats`` block from the researcher's
browser. Two things followed, and both are closed at the one function
every client update passes through:

* a client could PLANT a record, and an edited script that never ran
  then read as run;
* the page PUTs its own copy of a step's state, and a copy taken before
  a run finished could CLOBBER the record that run wrote.

The record's keys are never taken from a client. Whatever the update
carries, the stored ones stand, exactly as the sign-off's script record
is carried. Every other key of the block is the client's to write, as
it was.

Driven over HTTP through the real route, with a container double whose
id and name differ.
"""

import copy
import json

import pytest

from tests import testAgentLaneEnforcement as agentLaneModule
from tests.testAgentUpdateStepAllowlist import (
    ClockedDockerDouble,
    S_CONTAINER_ID,
    ftBuildLanes,
)

S_DATA_SCRIPT = "stepA/dataGenerate.py"
S_PLOT_SCRIPT = "stepA/makeFigure.py"
DICT_STORED_RECORD = {
    "dictScriptHashes": {S_DATA_SCRIPT: "a" * 64},
    "listScriptsChangedDuringRun": [S_PLOT_SCRIPT],
}


def _fdictWorkflowHoldingARunRecord():
    dictWorkflow = copy.deepcopy(agentLaneModule.DICT_WORKFLOW)
    dictWorkflow["listSteps"][0]["dictRunStats"] = dict(
        copy.deepcopy(DICT_STORED_RECORD), iExitCode=0, fWallClock=1.5)
    return dictWorkflow


class NoRecordDockerDouble(ClockedDockerDouble):
    """A container whose step has run statistics and no script record."""

    dictWorkflow = copy.deepcopy(agentLaneModule.DICT_WORKFLOW)

    def fbaFetchFile(self, sContainerId, sPath, iMaxBytes=None, sLane=None):
        if sPath not in self._dictFiles and sPath.endswith(".json"):
            return json.dumps(self.dictWorkflow).encode("utf-8")
        return super().fbaFetchFile(sContainerId, sPath, iMaxBytes, sLane)


class RecordedRunDockerDouble(NoRecordDockerDouble):
    """A container whose step's last run left a script record."""

    dictWorkflow = _fdictWorkflowHoldingARunRecord()


def _fdictStoredRunStats(clientBrowser):
    responseHttp = clientBrowser.get(f"/api/steps/{S_CONTAINER_ID}/0")
    assert responseHttp.status_code == 200, responseHttp.text
    return responseHttp.json()["dictRunStats"]


def _fnPutRunStats(clientBrowser, dictRunStats):
    responseHttp = clientBrowser.put(
        f"/api/steps/{S_CONTAINER_ID}/0", json={"dictRunStats": dictRunStats})
    assert responseHttp.status_code == 200, responseHttp.text


@pytest.mark.falsification
def test_a_client_cannot_plant_the_bytes_a_run_started_from():
    """Kills: storing a script record that arrived in a client's update."""
    clientBrowser, _clientAgent, _app = ftBuildLanes(NoRecordDockerDouble)
    assert _fdictStoredRunStats(clientBrowser) == {}
    _fnPutRunStats(clientBrowser, {
        "iExitCode": 0, "fWallClock": 2.5,
        "dictScriptHashes": {S_PLOT_SCRIPT: "b" * 64},
        "listScriptsChangedDuringRun": [S_DATA_SCRIPT]})
    assert _fdictStoredRunStats(clientBrowser) == {
        "iExitCode": 0, "fWallClock": 2.5}


@pytest.mark.falsification
def test_a_clients_copy_cannot_clobber_the_record_a_run_wrote():
    """Kills: a client's run statistics replacing the stored script record.

    The page's copy of the block predates the run that wrote the record,
    so it carries none; a second update offers a different one.
    """
    clientBrowser, _clientAgent, _app = ftBuildLanes(RecordedRunDockerDouble)
    _fnPutRunStats(clientBrowser, {"iExitCode": 0, "fWallClock": 9.0})
    assert _fdictStoredRunStats(clientBrowser) == dict(
        DICT_STORED_RECORD, iExitCode=0, fWallClock=9.0)
    _fnPutRunStats(clientBrowser, {
        "dictScriptHashes": {S_DATA_SCRIPT: "f" * 64},
        "listScriptsChangedDuringRun": []})
    assert _fdictStoredRunStats(clientBrowser) == DICT_STORED_RECORD
