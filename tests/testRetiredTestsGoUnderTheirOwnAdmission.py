"""The generation routes retire a replaced test pair, under their own admission.

``testARegenerationRetiresWhatItReplaces`` proves which files may go,
and ``testConfinedRemove`` that the program deleting them never leaves
their folder. This proves the ROUTE sends that program: through the
real handler, over the gate-faithful double, the delete for a
superseded pair is one stdin-fed exec under the mode-(a) synchronous
admission the route declares, after the replacement was written under
the drain. Its request names the project repository as the root, the
tests folder, both files of the pair with the digests the plan
recorded, and the replacement's names to protect -- as data on
standard input, with no path in the command. An edited file draws no
delete at all, force overwrite or not, and is named in the answer. And
the kept list is read from the program's report: a program that
reports nothing removes nothing on paper.

The double holds the files in memory and answers the program through
``tests/confinedRemoveDouble.py``, a model of the program's contract.
"""

import hashlib
import json

import pytest

from tests import confinedRemoveDouble
from tests.testCarrierMigratedRoutes import (
    S_GENERATED_TESTS_DIRECTORY,
    S_PRIMITIVE_EXEC,
    DockerDoubleForTestGeneration,
    _fnAssertSelectedRanUnder,
    _tConnectGatedClient,
)
from tests.testDraftRoutes import S_CONTAINER_ID, S_PROJECT_REPO
from vaibify.config import mutationAdmission
from vaibify.docker import confinedRemove
from vaibify.gui import testGenerator

S_EARLIER_TEST = S_GENERATED_TESTS_DIRECTORY + "/test_quantitative.py"
S_EARLIER_STANDARDS = (
    S_GENERATED_TESTS_DIRECTORY + "/quantitative_standards.json")
S_PROGRAM_MARK = "fiOpenDirectoryBelowRoot"


class DockerDoubleAnsweringTheConfinedDelete(DockerDoubleForTestGeneration):
    """Gates and records the exec, keeps its request, and answers it."""

    def __init__(self, bProgramAnswers=True):
        super().__init__()
        self.bProgramAnswers = bProgramAnswers
        self.listRemoveRequests = []

    def ftRunProgramWithStdin(self, sContainerId, listCommand, baStdin):
        tExecResult = super().ftRunProgramWithStdin(
            sContainerId, listCommand, baStdin)
        if not confinedRemoveDouble.fbIsTheConfinedRemoveProgram(listCommand):
            return tExecResult
        self.listRemoveRequests.append(json.loads(baStdin.decode("utf-8")))
        if not self.bProgramAnswers:
            return tExecResult
        return confinedRemoveDouble.ftAnswerConfinedRemove(
            self._dictFiles, baStdin)


def _tConnect(bProgramAnswers=True):
    return _tConnectGatedClient(
        DockerDoubleAnsweringTheConfinedDelete(bProgramAnswers))


def _fbaStandards():
    return testGenerator.fsSerializeStandards(
        {"listStandards": [], "fDefaultRtol": 1e-6}).encode("utf-8")


def _fnSeedTheEarlierPair(connectionDocker, sTestBody):
    connectionDocker._dictFiles[S_EARLIER_TEST] = sTestBody.encode("utf-8")
    connectionDocker._dictFiles[S_EARLIER_STANDARDS] = _fbaStandards()


def _flistRemoveExecs(connectionDocker):
    return [
        dictReached for dictReached in connectionDocker.listAdmittedPrimitives
        if dictReached["sPrimitive"] == S_PRIMITIVE_EXEC
        and S_PROGRAM_MARK in dictReached["sCommand"]]


def _fresponseRegenerateQuantitative(client):
    return client.post(
        f"/api/steps/{S_CONTAINER_ID}/0/generate-test-deterministic",
        json={"sCategory": "quantitative"},
    )


@pytest.mark.falsification
def testTheReplacedPairIsDeletedUnderTheSynchronousAdmission():
    """One confined delete names both files of the pair, under mode (a).

    Kills: generating without planning what the regeneration
    supersedes, so the route never sends the delete.
    """
    client, connectionDocker = _tConnect()
    sTestBody = testGenerator.fsBuildQuantitativeTestCode()
    _fnSeedTheEarlierPair(connectionDocker, sTestBody)
    responseHttp = _fresponseRegenerateQuantitative(client)
    assert responseHttp.status_code == 200, responseHttp.text
    _fnAssertSelectedRanUnder(
        connectionDocker,
        lambda dictReached: (
            dictReached["sPrimitive"] == S_PRIMITIVE_EXEC
            and S_PROGRAM_MARK in dictReached["sCommand"]),
        mutationAdmission.S_ADMISSION_MODE_SYNCHRONOUS,
        "delete of a superseded test pair",
    )
    assert len(_flistRemoveExecs(connectionDocker)) == 1
    assert connectionDocker.listRemoveRequests == [{"listRemovals": [{
        "sRoot": S_PROJECT_REPO,
        "sDirectory": S_GENERATED_TESTS_DIRECTORY,
        "listProtectedNames": [
            "test_quantitative_stepA.py",
            "quantitative_standards_stepA.json"],
        "listFiles": [
            {"sName": "test_quantitative.py", "sSha256": hashlib.sha256(
                sTestBody.encode("utf-8")).hexdigest()},
            {"sName": "quantitative_standards.json",
             "sSha256": hashlib.sha256(_fbaStandards()).hexdigest()}],
    }]}]
    assert S_EARLIER_TEST not in connectionDocker._dictFiles
    assert S_EARLIER_STANDARDS not in connectionDocker._dictFiles
    assert responseHttp.json()["sSupersededNotice"] == ""


def testNoPathEverReachesTheCommand():
    """The command is the fixed program; the paths ride on standard input."""
    client, connectionDocker = _tConnect()
    _fnSeedTheEarlierPair(
        connectionDocker, testGenerator.fsBuildQuantitativeTestCode())
    _fresponseRegenerateQuantitative(client)
    sCommand = _flistRemoveExecs(connectionDocker)[0]["sCommand"]
    assert sCommand == " ".join(confinedRemove.flistRemoveProgramArguments())
    assert S_PROJECT_REPO not in sCommand
    assert "test_quantitative.py" not in sCommand


@pytest.mark.falsification
def testAProgramThatReportsNothingRemovesNothingOnPaper():
    """The kept list comes from the report: no report, every file is named.

    The double runs the exec and answers with no report, as a program
    that died would. The files are still there, and the answer must
    not say otherwise.

    Kills: recording nothing about a removal whose report is missing.
    """
    client, connectionDocker = _tConnect(bProgramAnswers=False)
    _fnSeedTheEarlierPair(
        connectionDocker, testGenerator.fsBuildQuantitativeTestCode())
    responseHttp = _fresponseRegenerateQuantitative(client)
    assert responseHttp.status_code == 200, responseHttp.text
    assert len(connectionDocker.listRemoveRequests) == 1
    assert S_EARLIER_TEST in connectionDocker._dictFiles
    assert responseHttp.json()["sSupersededNotice"].startswith(
        "Kept test_quantitative.py (it could not be removed); "
        "quantitative_standards.json (it could not be removed).")


def testAnEditedEarlierTestDrawsNoDeleteAndIsNamed():
    """Force overwrite replaces the declared file and deletes no other."""
    client, connectionDocker = _tConnect()
    _fnSeedTheEarlierPair(
        connectionDocker, "def test_by_hand():\n    assert True\n")
    responseHttp = client.post(
        f"/api/steps/{S_CONTAINER_ID}/0/generate-test",
        json={"bDeterministic": True, "bForceOverwrite": True},
    )
    assert responseHttp.status_code == 200, responseHttp.text
    assert connectionDocker.listRemoveRequests == []
    assert S_EARLIER_TEST in connectionDocker._dictFiles
    assert responseHttp.json()["sSupersededNotice"].startswith(
        "Kept test_quantitative.py (it carries no vaibify stamp, so "
        "vaibify cannot tell whether it was edited).")


def testAnEmptyStandardsFileKeepsThePairThroughTheRoute():
    """Present and empty is not absent: no delete, and the answer says why."""
    client, connectionDocker = _tConnect()
    _fnSeedTheEarlierPair(
        connectionDocker, testGenerator.fsBuildQuantitativeTestCode())
    connectionDocker._dictFiles[S_EARLIER_STANDARDS] = b""
    responseHttp = _fresponseRegenerateQuantitative(client)
    assert responseHttp.status_code == 200, responseHttp.text
    assert connectionDocker.listRemoveRequests == []
    assert S_EARLIER_TEST in connectionDocker._dictFiles
    assert responseHttp.json()["sSupersededNotice"].startswith(
        "Kept test_quantitative.py (its standards file is empty or cannot "
        "be read as standards).")


def testWithNothingSupersededNoDeleteIsSent():
    client, connectionDocker = _tConnect()
    responseHttp = _fresponseRegenerateQuantitative(client)
    assert responseHttp.status_code == 200, responseHttp.text
    assert _flistRemoveExecs(connectionDocker) == []
    assert connectionDocker.listRemoveRequests == []
    assert responseHttp.json()["sSupersededNotice"] == ""
