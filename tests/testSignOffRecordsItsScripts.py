"""A sign-off records the bytes of the scripts its step's commands name.

The record (``dictUserVerifiedScriptHashes``) is what lets a later poll
tell a script that CHANGED from one whose timestamp moved. It is
evidence about the scripts, never what the researcher attested, so it
follows the output baseline's rules where they protect it and departs
from them where they would refuse a sign-off:

* it is made server-side at the moment ``sUser`` becomes ``passed``,
  over every script the step's data and plot commands name;
* a script that cannot be hashed is left out and the sign-off proceeds;
* a client-supplied record is discarded;
* an update that omits it keeps the stored one, because the browser's
  PUT replaces the whole verification block;
* it is made at a sign-off and at no other time.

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

S_KEY = "dictUserVerifiedScriptHashes"
S_DATA_SCRIPT = "stepA/dataGenerate.py"
S_PLOT_SCRIPT = "stepA/makeFigure.py"
S_FIGURE = "stepA/figure.pdf"
DICT_RECORD_ON_DISK = {S_DATA_SCRIPT: "a" * 64, S_PLOT_SCRIPT: "b" * 64}


def _fdictWorkflowWithAFigure():
    dictWorkflow = copy.deepcopy(agentLaneModule.DICT_WORKFLOW)
    dictStep = dictWorkflow["listSteps"][0]
    dictStep["saPlotCommands"] = ["python makeFigure.py"]
    dictStep["saPlotFiles"] = ["figure.pdf"]
    return dictWorkflow


class ScriptsDockerDouble(ClockedDockerDouble):
    """A container whose step runs two scripts and hashes files as told."""

    dictWorkflow = _fdictWorkflowWithAFigure()
    dictHashAnswers = dict(
        DICT_RECORD_ON_DISK, **{S_FIGURE: "1" * 64})

    def fbaFetchFile(self, sContainerId, sPath, iMaxBytes=None, sLane=None):
        if sPath not in self._dictFiles and sPath.endswith(".json"):
            return json.dumps(self.dictWorkflow).encode("utf-8")
        return super().fbaFetchFile(sContainerId, sPath, iMaxBytes, sLane)

    def fdictHashContainerRepoPaths(self, sContainerId, sRoot, listRelPaths):
        return {
            sPath: {"sSha256": self.dictHashAnswers.get(sPath)}
            for sPath in listRelPaths
        }


class UnreadableScriptDockerDouble(ScriptsDockerDouble):
    dictHashAnswers = {
        S_DATA_SCRIPT: "a" * 64, S_PLOT_SCRIPT: None, S_FIGURE: "1" * 64}


def _fdictStored(clientBrowser):
    responseHttp = clientBrowser.get(f"/api/steps/{S_CONTAINER_ID}/0")
    assert responseHttp.status_code == 200, responseHttp.text
    return responseHttp.json()["dictVerification"]


def _fresponsePut(clientBrowser, dictVerification):
    return clientBrowser.put(
        f"/api/steps/{S_CONTAINER_ID}/0",
        json={"dictVerification": dictVerification})


def _fdictSignOff(clientBrowser):
    dictVerification = dict(_fdictStored(clientBrowser), sUser="passed")
    responseHttp = _fresponsePut(clientBrowser, dictVerification)
    assert responseHttp.status_code == 200, responseHttp.text
    return _fdictStored(clientBrowser)


@pytest.mark.falsification
def test_a_sign_off_records_the_bytes_of_every_script_its_commands_name():
    """Kills: a sign-off that records no scripts."""
    clientBrowser, _clientAgent, _app = ftBuildLanes(ScriptsDockerDouble)
    assert S_KEY not in _fdictStored(clientBrowser)
    dictStored = _fdictSignOff(clientBrowser)
    assert dictStored[S_KEY] == DICT_RECORD_ON_DISK
    assert dictStored["dictUserVerifiedHashes"] == {S_FIGURE: "1" * 64}


def test_a_script_that_cannot_be_hashed_is_left_out_and_the_sign_off_proceeds():
    """The record is evidence, so an unreadable script refuses nothing."""
    clientBrowser, _clientAgent, _app = ftBuildLanes(
        UnreadableScriptDockerDouble)
    dictStored = _fdictSignOff(clientBrowser)
    assert dictStored["sUser"] == "passed"
    assert dictStored[S_KEY] == {S_DATA_SCRIPT: "a" * 64}


@pytest.mark.falsification
def test_a_client_supplied_script_record_is_discarded():
    """Kills: taking the script record from the request."""
    clientBrowser, _clientAgent, _app = ftBuildLanes(ScriptsDockerDouble)
    responseHttp = _fresponsePut(clientBrowser, {
        "sUnitTest": "untested", "sUser": "untested",
        S_KEY: {S_PLOT_SCRIPT: "f" * 64}})
    assert responseHttp.status_code == 200, responseHttp.text
    assert S_KEY not in _fdictStored(clientBrowser)
    responseHttp = _fresponsePut(clientBrowser, {
        "sUnitTest": "untested", "sUser": "passed",
        S_KEY: {S_PLOT_SCRIPT: "f" * 64}})
    assert responseHttp.status_code == 200, responseHttp.text
    assert _fdictStored(clientBrowser)[S_KEY] == DICT_RECORD_ON_DISK


@pytest.mark.falsification
def test_an_update_that_omits_the_script_record_keeps_it():
    """Kills: an update that omits the record dropping it from the step.

    The browser saves a test result by PUTting its whole verification
    block, which carries no record; the route stores the block in place
    of the old one.
    """
    clientBrowser, _clientAgent, _app = ftBuildLanes(ScriptsDockerDouble)
    dictSigned = _fdictSignOff(clientBrowser)
    dictTestResult = {
        sKey: value for sKey, value in dictSigned.items() if sKey != S_KEY}
    dictTestResult["sUnitTest"] = "passed"
    responseHttp = _fresponsePut(clientBrowser, dictTestResult)
    assert responseHttp.status_code == 200, responseHttp.text
    assert _fdictStored(clientBrowser)[S_KEY] == DICT_RECORD_ON_DISK


def test_a_standing_sign_off_keeps_the_record_it_was_given_with(monkeypatch):
    """The record is made at a sign-off; a later save does not refresh it."""
    clientBrowser, _clientAgent, _app = ftBuildLanes(ScriptsDockerDouble)
    dictSigned = _fdictSignOff(clientBrowser)
    monkeypatch.setattr(ScriptsDockerDouble, "dictHashAnswers", {
        S_DATA_SCRIPT: "c" * 64, S_PLOT_SCRIPT: "d" * 64,
        S_FIGURE: "1" * 64})
    responseHttp = _fresponsePut(clientBrowser, dict(dictSigned))
    assert responseHttp.status_code == 200, responseHttp.text
    assert _fdictStored(clientBrowser)[S_KEY] == DICT_RECORD_ON_DISK
