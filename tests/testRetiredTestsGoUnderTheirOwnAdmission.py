"""The generation routes retire a replaced test pair, under their own admission.

``testARegenerationRetiresWhatItReplaces`` proves which files may go
and that the delete sent to a real shell removes them. This proves the
ROUTE sends it: through the real handler, over the gate-faithful
double, the delete for a superseded pair is one exec under the mode-(a)
synchronous admission the route declares, after the replacement was
written under the drain -- and an edited file draws no delete at all,
force overwrite or not, and is named in the answer.

The double holds the files; whether a delete really removes one is the
other file's claim, made against a real filesystem.
"""

import pytest

from tests.testCarrierMigratedRoutes import (  # noqa: F401 -- fixture
    S_GENERATED_TESTS_DIRECTORY,
    S_PRIMITIVE_EXEC,
    _fnAssertSelectedRanUnder,
    tclientGatedForGeneration,
)
from tests.testDraftRoutes import S_CONTAINER_ID
from vaibify.config import mutationAdmission
from vaibify.gui import testGenerator

S_EARLIER_TEST = S_GENERATED_TESTS_DIRECTORY + "/test_quantitative.py"
S_EARLIER_STANDARDS = (
    S_GENERATED_TESTS_DIRECTORY + "/quantitative_standards.json")


def _fnSeedTheEarlierPair(connectionDocker, sTestBody):
    connectionDocker._dictFiles[S_EARLIER_TEST] = sTestBody.encode("utf-8")
    connectionDocker._dictFiles[S_EARLIER_STANDARDS] = (
        testGenerator.fsSerializeStandards(
            {"listStandards": [], "fDefaultRtol": 1e-6}).encode("utf-8"))


def _flistDeletesNaming(connectionDocker, sPath):
    return [
        dictReached for dictReached in connectionDocker.listAdmittedPrimitives
        if dictReached["sPrimitive"] == S_PRIMITIVE_EXEC
        and "rm -f -- " in dictReached["sCommand"]
        and sPath in dictReached["sCommand"]]


@pytest.mark.falsification
def testTheReplacedPairIsDeletedUnderTheSynchronousAdmission(
    tclientGatedForGeneration,
):
    """One guarded delete names both files of the pair, under mode (a).

    Kills: generating without planning what the regeneration
    supersedes, so the route never sends the delete.
    """
    client, connectionDocker = tclientGatedForGeneration
    _fnSeedTheEarlierPair(
        connectionDocker, testGenerator.fsBuildQuantitativeTestCode())
    responseHttp = client.post(
        f"/api/steps/{S_CONTAINER_ID}/0/generate-test-deterministic",
        json={"sCategory": "quantitative"},
    )
    assert responseHttp.status_code == 200, responseHttp.text
    _fnAssertSelectedRanUnder(
        connectionDocker,
        lambda dictReached: (
            dictReached["sPrimitive"] == S_PRIMITIVE_EXEC
            and "rm -f -- " in dictReached["sCommand"]),
        mutationAdmission.S_ADMISSION_MODE_SYNCHRONOUS,
        "delete of a superseded test pair",
    )
    listDeletes = _flistDeletesNaming(connectionDocker, S_EARLIER_TEST)
    assert len(listDeletes) == 1, connectionDocker.listAdmittedPrimitives
    sCommand = listDeletes[0]["sCommand"]
    assert S_EARLIER_STANDARDS in sCommand
    assert sCommand.count("[ ! -L ") == 4, sCommand
    assert "test_quantitative_stepA.py" not in sCommand
    assert responseHttp.json()["sSupersededNotice"] == ""


def testAnEditedEarlierTestDrawsNoDeleteAndIsNamed(tclientGatedForGeneration):
    """Force overwrite replaces the declared file and deletes no other."""
    client, connectionDocker = tclientGatedForGeneration
    _fnSeedTheEarlierPair(
        connectionDocker, "def test_by_hand():\n    assert True\n")
    responseHttp = client.post(
        f"/api/steps/{S_CONTAINER_ID}/0/generate-test",
        json={"bDeterministic": True, "bForceOverwrite": True},
    )
    assert responseHttp.status_code == 200, responseHttp.text
    assert _flistDeletesNaming(connectionDocker, S_EARLIER_TEST) == []
    assert S_EARLIER_TEST in connectionDocker._dictFiles
    assert responseHttp.json()["sSupersededNotice"].startswith(
        "Kept test_quantitative.py (it is not vaibify's unedited output).")


def testWithNothingSupersededNoDeleteIsSent(tclientGatedForGeneration):
    client, connectionDocker = tclientGatedForGeneration
    responseHttp = client.post(
        f"/api/steps/{S_CONTAINER_ID}/0/generate-test-deterministic",
        json={"sCategory": "quantitative"},
    )
    assert responseHttp.status_code == 200, responseHttp.text
    assert [
        dictReached for dictReached in connectionDocker.listAdmittedPrimitives
        if S_GENERATED_TESTS_DIRECTORY in dictReached["sCommand"]
        and "rm -f" in dictReached["sCommand"]] == []
    assert responseHttp.json()["sSupersededNotice"] == ""
