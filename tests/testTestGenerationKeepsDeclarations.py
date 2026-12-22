"""A regeneration never erases or orphans a test the step already declares.

An in-container agent reported (2026-12-03) that
``generate-tests-deterministic`` over a step whose outputs it could not
read replaced the step's working quantitative declaration with an empty
one carrying an error, and answered ``bGenerated: true``. Read in code,
three things combined: every returned category was written into
``dictTests``, error results included; the response always said
``bGenerated: True``; and the overwrite guard checked only the files the
generator was about to write, never the ones the step declared, so a
declaration naming a different file was dropped silently even on a
successful run.

The rulings, not the code, are the oracle here:

* a category whose generation fails keeps an existing declaration and
  its axis untouched, and the response says so, by category, with a
  reason that names the file (design G2.1, G2.2, G2.4);
* re-pointing a category away from a file the step declares asks first,
  unless vaibify proves the file is its own unedited output, which is
  then replaced and removed (D6, decided 2026-12-17);
* a step whose test category is in error never reads green or N/A
  (D5, decided 2026-12-17);
* the rule is generation's, not one generator's: the model lanes --
  model-written tests, and the model's quantitative fallback -- ask
  first by the same rule, before any model is called.

Driven over real HTTP through the real carrier and journal, with the
agent presenting its container's own minted token.
"""

import copy
import json

import pytest

from tests.testDraftRoutes import S_CONTAINER_ID, S_PROJECT_REPO
from tests.testTestGenerationIntegrity import (
    S_ARRAY_OUTPUT,
    S_INTROSPECT_COMMAND_MARKER,
    S_STEP,
    S_TESTS,
    DockerDoubleForGeneration,
    _fdictArrayReport,
    _fdictServedStep,
    _fdictUnloadableReport,
    _flistWritesUnder,
    _fresponseGenerate,
    listModelCalls,  # a fixture, found by pytest under this name
)
from tests.testCarrierMigratedRoutes import _tConnectGatedClient
from vaibify.gui import standardsFiles, testGenerator
from vaibify.gui.routes import testRoutes
from vaibify.gui.testStatusManager import fbRefreshAggregateTestStates


S_HANDWRITTEN_TEST_RELATIVE = "stepA/tests/test_handwritten_values.py"
S_HANDWRITTEN_TEST = S_PROJECT_REPO + "/" + S_HANDWRITTEN_TEST_RELATIVE
S_HANDWRITTEN_BODY = (
    "def test_the_first_value_is_half():\n"
    "    assert abs(0.5 - 0.5) < 1e-12\n"
)
S_LEGACY_TEST_RELATIVE = "stepA/tests/test_quantitative.py"
S_LEGACY_TEST = S_PROJECT_REPO + "/" + S_LEGACY_TEST_RELATIVE
S_LEGACY_STANDARDS_RELATIVE = "stepA/tests/quantitative_standards.json"
S_LEGACY_STANDARDS = S_PROJECT_REPO + "/" + S_LEGACY_STANDARDS_RELATIVE
T_GREEN_OR_NOT_APPLICABLE = ("passed", "passed-from-marker", "unnecessary")


def _fdictWorkingQuantitativeDeclaration(sTestRelative, sStandardsRelative):
    """A declared quantitative tier that runs, as a researcher left it."""
    return {
        "sFilePath": sTestRelative,
        "sStandardsPath": sStandardsRelative,
        "saCommands": [
            "python3 -m pytest tests/" + sTestRelative.rsplit("/", 1)[-1],
        ],
    }


def _fnDeclareQuantitativeTier(client, dictDeclaration, sAxis="passed"):
    """Put a declaration into the hub's open copy of the project."""
    dictStep = _fdictServedStep(client)
    dictStep.setdefault("dictTests", {})["dictQuantitative"] = (
        copy.deepcopy(dictDeclaration)
    )
    dictStep.setdefault("dictVerification", {})["sQuantitative"] = sAxis


def _fnPlaceFile(connectionDocker, sPath, sText):
    connectionDocker._dictFiles[sPath] = sText.encode("utf-8")
    connectionDocker.setExistingPaths.add(sPath)


def _fsCanonical(value):
    return json.dumps(value, sort_keys=True)


def _fnAssertAskedBeforeTouchingAnything(
        response, client, connectionDocker, dictDeclaration):
    """Asked first: the file named, nothing written, the declaration as it was."""
    assert response.status_code == 200, response.text
    dictBody = response.json()
    assert dictBody["bNeedsOverwriteConfirm"] is True, dictBody
    assert S_HANDWRITTEN_TEST in dictBody["listFilesNoLongerDeclared"]
    assert _flistWritesUnder(connectionDocker, S_TESTS) == []
    assert _fsCanonical(_fdictServedStep(client)["dictTests"][
        "dictQuantitative"]) == _fsCanonical(dictDeclaration)
    assert connectionDocker._dictFiles[S_HANDWRITTEN_TEST] == (
        S_HANDWRITTEN_BODY.encode("utf-8"))


# ------------------------- G2.1 / G2.2: a failure keeps the declaration


@pytest.mark.falsification
@pytest.mark.parametrize("bAgentRoute", [False, True])
def testAFailedGenerationKeepsTheWorkingDeclaration(
        listModelCalls, bAgentRoute):
    """Kills: writing an error result over a declaration.

    The step runs a quantitative test; its output can no longer be
    read. Afterwards the declaration and its axis are byte-identical,
    ``bGenerated`` is false, and the response names the category, says
    the declaration was kept, and gives a reason naming the file.

    On the researcher's route the container's model would write the
    tier instead, so the release was asked about first (D6) and is
    confirmed here; the model's empty reply then fails it too. The
    agent's route cannot confirm, and needs no confirmation.
    """
    connectionDocker = DockerDoubleForGeneration(
        dictReport=_fdictUnloadableReport())
    client, _ = _tConnectGatedClient(connectionDocker)
    dictDeclaration = _fdictWorkingQuantitativeDeclaration(
        S_HANDWRITTEN_TEST_RELATIVE, "")
    _fnDeclareQuantitativeTier(client, dictDeclaration)
    _fnPlaceFile(connectionDocker, S_HANDWRITTEN_TEST, S_HANDWRITTEN_BODY)
    response = _fresponseGenerate(client, bAgentRoute, bForceOverwrite=True)
    assert response.status_code == 200, response.text
    dictStep = _fdictServedStep(client)
    assert _fsCanonical(dictStep["dictTests"]["dictQuantitative"]) == (
        _fsCanonical(dictDeclaration))
    assert dictStep["dictVerification"]["sQuantitative"] == "passed"
    dictBody = response.json()
    assert dictBody["bGenerated"] is False
    dictByCategory = {
        dictEntry["sCategory"]: dictEntry
        for dictEntry in dictBody["listCategoriesNotGenerated"]
    }
    assert dictByCategory["quantitative"]["bDeclarationKept"] is True
    assert S_ARRAY_OUTPUT in dictByCategory["quantitative"]["sReason"]
    assert dictByCategory["qualitative"]["bDeclarationKept"] is False
    assert "integrity" not in dictByCategory
    assert S_HANDWRITTEN_TEST in connectionDocker._dictFiles


def testACategoryWithNoDeclarationStillRecordsItsError():
    """Unknown, never N/A, exactly as before: nothing was there to keep."""
    client, _ = _tConnectGatedClient(DockerDoubleForGeneration(
        dictReport=_fdictUnloadableReport()))
    response = _fresponseGenerate(client, bAgentRoute=True)
    assert response.status_code == 200, response.text
    dictStep = _fdictServedStep(client)
    assert "unsupported binary format" in (
        dictStep["dictTests"]["dictQuantitative"]["sError"])
    assert dictStep["dictVerification"]["sQuantitative"] == "error"
    assert response.json()["bGenerated"] is False


def testEveryRequestedCategoryWrittenIsGenerated():
    client, _ = _tConnectGatedClient(DockerDoubleForGeneration())
    response = _fresponseGenerate(client, bAgentRoute=True)
    assert response.status_code == 200, response.text
    dictBody = response.json()
    assert dictBody["bGenerated"] is True
    assert dictBody["listCategoriesNotGenerated"] == []
    assert dictBody["listFilesNoLongerDeclared"] == []


# ---------------------------------- G2.4: the reason is never empty


@pytest.mark.falsification
def testAnOutputThatLoadsButHoldsNoNumbersSaysSo(listModelCalls):
    """Kills: dropping the per-file reason.

    A JSON output that loads and holds only text leaves the
    quantitative tier unknown. The reason must name that file and say
    it holds no numbers; it used to say no output could be loaded.
    """
    sTextOnlyOutput = "labels.json"
    client, _ = _tConnectGatedClient(DockerDoubleForGeneration(
        sOutput=sTextOnlyOutput,
        dictReport={
            "sFileName": sTextOnlyOutput, "sFormat": "json",
            "bExists": True, "iByteSize": 40, "bLoadable": True,
            "sError": "", "listColumnNames": [],
            "listJsonTopKeys": ["label"], "listBenchmarks": [],
        }))
    response = _fresponseGenerate(client, bAgentRoute=True)
    assert response.status_code == 200, response.text
    dictEntry = {
        dictItem["sCategory"]: dictItem
        for dictItem in response.json()["listCategoriesNotGenerated"]
    }["quantitative"]
    assert sTextOnlyOutput in dictEntry["sReason"], dictEntry
    assert "no numeric values" in dictEntry["sReason"], dictEntry
    assert "could be loaded" not in dictEntry["sReason"], dictEntry
    assert listModelCalls == []


# --------------------------------- D5: an error never reads green


@pytest.mark.falsification
def testAStepWithACategoryInErrorNeverReadsGreen():
    """Kills: skipping error axes in the fold.

    One category passed and ran; another could not be generated, so it
    has no commands and an "error" axis. The poll's aggregate refresh
    must not fold that to green, and a step whose only category is in
    error must not fold to N/A.
    """
    dictMixed = {
        "dictTests": {
            "dictIntegrity": {"saCommands": ["python3 -m pytest tests/a.py"]},
            "dictQuantitative": {
                "saCommands": [], "sFilePath": "", "sError": "unreadable",
            },
        },
        "dictVerification": {
            "sUnitTest": "passed", "sIntegrity": "passed",
            "sQuantitative": "error",
        },
    }
    dictOnlyError = {
        "dictTests": {
            "dictQuantitative": {
                "saCommands": [], "sFilePath": "", "sError": "unreadable",
            },
        },
        "dictVerification": {
            "sUnitTest": "unnecessary", "sQuantitative": "error",
        },
    }
    fbRefreshAggregateTestStates(
        {"listSteps": [dictMixed, dictOnlyError]})
    for dictStep in (dictMixed, dictOnlyError):
        assert dictStep["dictVerification"]["sUnitTest"] not in (
            T_GREEN_OR_NOT_APPLICABLE), dictStep


def testTheGenerateResponseAlreadyCarriesTheHonestAggregate():
    """The page adopts the returned step, so it must not wait for a poll."""
    connectionDocker = DockerDoubleForGeneration(
        dictReport=_fdictUnloadableReport())
    client, _ = _tConnectGatedClient(connectionDocker)
    _fdictServedStep(client).setdefault("dictVerification", {})[
        "sUnitTest"] = "passed"
    response = _fresponseGenerate(client, bAgentRoute=True)
    assert response.status_code == 200, response.text
    assert response.json()["dictStep"]["dictVerification"][
        "sUnitTest"] not in T_GREEN_OR_NOT_APPLICABLE


# ------------------- D6: a declared test file is never orphaned silently


@pytest.mark.falsification
def testRegeneratingOverADeclaredHandWrittenTestAsksFirst():
    """Kills: guarding only the generator's own target paths.

    The step declares a hand-written quantitative test under another
    name. The agent's generation must stop for the researcher: nothing
    written, the declaration unchanged, and the file named.
    """
    connectionDocker = DockerDoubleForGeneration(
        dictReport=_fdictArrayReport())
    client, _ = _tConnectGatedClient(connectionDocker)
    dictDeclaration = _fdictWorkingQuantitativeDeclaration(
        S_HANDWRITTEN_TEST_RELATIVE, "")
    _fnDeclareQuantitativeTier(client, dictDeclaration)
    _fnPlaceFile(connectionDocker, S_HANDWRITTEN_TEST, S_HANDWRITTEN_BODY)
    connectionDocker.listAdmittedPrimitives.clear()
    response = _fresponseGenerate(client, bAgentRoute=True)
    _fnAssertAskedBeforeTouchingAnything(
        response, client, connectionDocker, dictDeclaration)


def testTheResearchersConfirmationReleasesButKeepsTheHandWrittenFile():
    """Confirmed: the category is re-pointed, the file stays on disk, named."""
    connectionDocker = DockerDoubleForGeneration(
        dictReport=_fdictArrayReport())
    client, _ = _tConnectGatedClient(connectionDocker)
    _fnDeclareQuantitativeTier(client, _fdictWorkingQuantitativeDeclaration(
        S_HANDWRITTEN_TEST_RELATIVE, ""))
    _fnPlaceFile(connectionDocker, S_HANDWRITTEN_TEST, S_HANDWRITTEN_BODY)
    response = _fresponseGenerate(
        client, bAgentRoute=False, bForceOverwrite=True)
    assert response.status_code == 200, response.text
    assert S_HANDWRITTEN_TEST in response.json()["listFilesNoLongerDeclared"]
    assert _fdictServedStep(client)["dictTests"]["dictQuantitative"][
        "sFilePath"] != S_HANDWRITTEN_TEST_RELATIVE
    assert connectionDocker._dictFiles[S_HANDWRITTEN_TEST] == (
        S_HANDWRITTEN_BODY.encode("utf-8"))


@pytest.mark.falsification
def testRegeneratingOverVaibifysOwnUneditedDeclaredFilesRemovesThem():
    """Kills: leaving vaibify's own superseded files declared nowhere.

    The step declares an older, unsuffixed test and standards file, both
    vaibify's own and unedited. Regenerating replaces them: the
    category points at the new files, the old ones are removed, and the
    response names them.
    """
    connectionDocker = DockerDoubleForGeneration(
        dictReport=_fdictArrayReport())
    client, _ = _tConnectGatedClient(connectionDocker)
    _fnDeclareQuantitativeTier(client, _fdictWorkingQuantitativeDeclaration(
        S_LEGACY_TEST_RELATIVE, S_LEGACY_STANDARDS_RELATIVE))
    _fnPlaceFile(
        connectionDocker, S_LEGACY_TEST,
        testGenerator.fsBuildQuantitativeTestCode())
    _fnPlaceFile(
        connectionDocker, S_LEGACY_STANDARDS,
        standardsFiles.fsSerializeStandards(
            {"fDefaultRtol": 1e-6, "listStandards": []}))
    response = _fresponseGenerate(client, bAgentRoute=True)
    assert response.status_code == 200, response.text
    dictBody = response.json()
    assert not dictBody.get("bNeedsOverwriteConfirm"), dictBody
    assert set(dictBody["listFilesNoLongerDeclared"]) == {
        S_LEGACY_TEST, S_LEGACY_STANDARDS}
    assert S_LEGACY_TEST not in connectionDocker._dictFiles
    assert S_LEGACY_STANDARDS not in connectionDocker._dictFiles
    dictQuantitative = _fdictServedStep(client)["dictTests"][
        "dictQuantitative"]
    assert dictQuantitative["sFilePath"] == (
        testGenerator.fsQuantitativeTestPath(S_STEP)[
            len(S_PROJECT_REPO) + 1:])


# ------------- D6 in the model lanes: the same guard, before any model


S_MODEL_STANDARDS_REPLY = json.dumps({"listStandards": [{
    "sName": "fFirst", "sDataFile": S_ARRAY_OUTPUT,
    "sAccessPath": "index:0", "fValue": 0.5, "sUnit": "",
}]})


class DockerDoubleWithoutClaude(DockerDoubleForGeneration):
    """The generation double, in a container with no Claude CLI."""

    def ftResultExecuteCommand(self, sContainerId, sCommand, sWorkdir=None,
                               sLane=None):
        tExec = super().ftResultExecuteCommand(
            sContainerId, sCommand, sWorkdir, sLane)
        if sCommand == "which claude":
            return (1, "")
        return tExec


class DockerDoubleWhoseIntrospectionFails(DockerDoubleForGeneration):
    """The generation double, where the introspection program fails.

    Vaibify then understands none of the outputs, so the consented model
    writes every tier: the only way into the model lane.
    """

    def ftResultExecuteCommand(self, sContainerId, sCommand, sWorkdir=None,
                               sLane=None):
        tExec = super().ftResultExecuteCommand(
            sContainerId, sCommand, sWorkdir, sLane)
        if S_INTROSPECT_COMMAND_MARKER in sCommand:
            return (1, "the introspection program failed")
        return tExec


def _fresponseGenerateByModel(client, monkeypatch, bForceOverwrite=False):
    """Generate where every tier falls back to the stored key's model."""
    monkeypatch.setattr(
        testRoutes, "_fsRequireConfiguredProviderKey",
        lambda: "placeholder-not-a-key")
    return client.post(
        f"/api/steps/{S_CONTAINER_ID}/0/generate-test",
        json={"bUseApi": True, "bForceOverwrite": bForceOverwrite},
    )


def _fnAnswerEveryModelCallWithStandards(monkeypatch):
    """A model whose every reply holds one quantitative standard.

    The reply is also valid Python, so the integrity and qualitative
    tiers it is asked for are written too.
    """
    monkeypatch.setattr(
        testGenerator, "_fsInvokeLlm",
        lambda *args, **kwargs: S_MODEL_STANDARDS_REPLY)


def _tclientDeclaringTheHandWrittenTest(connectionDocker):
    """A client whose step runs the hand-written quantitative test."""
    client, _ = _tConnectGatedClient(connectionDocker)
    dictDeclaration = _fdictWorkingQuantitativeDeclaration(
        S_HANDWRITTEN_TEST_RELATIVE, "")
    _fnDeclareQuantitativeTier(client, dictDeclaration)
    _fnPlaceFile(connectionDocker, S_HANDWRITTEN_TEST, S_HANDWRITTEN_BODY)
    connectionDocker.listAdmittedPrimitives.clear()
    return client, dictDeclaration


@pytest.mark.falsification
def testAModelWrittenRegenerationOverADeclaredHandWrittenTestAsksFirst(
        listModelCalls, monkeypatch):
    """Kills: the model lane guarding only its own target paths.

    Introspection fails, so the model would write every tier, and the
    step declares a hand-written quantitative test under another name.
    It must stop for the researcher before any model is called: nothing
    written, the declaration unchanged, and the file named.
    """
    connectionDocker = DockerDoubleWhoseIntrospectionFails()
    client, dictDeclaration = _tclientDeclaringTheHandWrittenTest(
        connectionDocker)
    response = _fresponseGenerateByModel(client, monkeypatch)
    _fnAssertAskedBeforeTouchingAnything(
        response, client, connectionDocker, dictDeclaration)
    assert listModelCalls == []


@pytest.mark.falsification
def testTheModelFallbackAsksBeforeAnythingIsWritten(listModelCalls):
    """Kills: the quantitative fallback re-pointing a declaration unasked.

    The output cannot be read, so the container's model would write the
    quantitative tier, and the step declares a hand-written test. The
    deterministic writer asks on the model's behalf, before it writes
    any tier and before the model is called.
    """
    connectionDocker = DockerDoubleForGeneration(
        dictReport=_fdictUnloadableReport())
    client, dictDeclaration = _tclientDeclaringTheHandWrittenTest(
        connectionDocker)
    response = _fresponseGenerate(client, bAgentRoute=False)
    _fnAssertAskedBeforeTouchingAnything(
        response, client, connectionDocker, dictDeclaration)
    assert listModelCalls == []


def testWithNoConsentedModelTheFallbackAsksNothing(listModelCalls):
    """No model will write the tier, so nothing is released or asked about."""
    connectionDocker = DockerDoubleWithoutClaude(
        dictReport=_fdictUnloadableReport())
    client, dictDeclaration = _tclientDeclaringTheHandWrittenTest(
        connectionDocker)
    response = _fresponseGenerate(client, bAgentRoute=False)
    assert response.status_code == 200, response.text
    dictBody = response.json()
    assert not dictBody.get("bNeedsOverwriteConfirm"), dictBody
    assert dictBody["listFilesNoLongerDeclared"] == []
    assert _fsCanonical(_fdictServedStep(client)["dictTests"][
        "dictQuantitative"]) == _fsCanonical(dictDeclaration)
    assert listModelCalls == []


def testAConfirmedFallbackNamesTheFileItReleased(monkeypatch):
    """Confirmed: the model's tier is declared, the hand-written file named."""
    _fnAnswerEveryModelCallWithStandards(monkeypatch)
    connectionDocker = DockerDoubleForGeneration(
        dictReport=_fdictUnloadableReport())
    client, _ = _tclientDeclaringTheHandWrittenTest(connectionDocker)
    response = _fresponseGenerate(
        client, bAgentRoute=False, bForceOverwrite=True)
    assert response.status_code == 200, response.text
    dictBody = response.json()
    assert dictBody["dictQuantitative"]["sGenerator"] == "llm-fallback"
    assert dictBody["listFilesNoLongerDeclared"] == [S_HANDWRITTEN_TEST]
    assert _fdictServedStep(client)["dictTests"]["dictQuantitative"][
        "sFilePath"] == testGenerator.fsQuantitativeTestPath(S_STEP)[
            len(S_PROJECT_REPO) + 1:]
    assert connectionDocker._dictFiles[S_HANDWRITTEN_TEST] == (
        S_HANDWRITTEN_BODY.encode("utf-8"))


@pytest.mark.falsification
def testAConfirmedModelRegenerationReplacesWhatWasConfirmed(monkeypatch):
    """Kills: the model's quantitative writer ignoring the confirmation.

    Introspection fails, so the model writes every tier. The researcher
    edited vaibify's quantitative test and also declares a hand-written
    one. Asked, they confirm: the model's tier replaces
    the edited test and the category runs it, and the hand-written file
    is named and stays on disk.
    """
    _fnAnswerEveryModelCallWithStandards(monkeypatch)
    connectionDocker = DockerDoubleWhoseIntrospectionFails()
    client, _ = _tclientDeclaringTheHandWrittenTest(connectionDocker)
    sTargetTest = testGenerator.fsQuantitativeTestPath(S_STEP)
    _fnPlaceFile(connectionDocker, sTargetTest, S_HANDWRITTEN_BODY)
    assert _fresponseGenerateByModel(client, monkeypatch).json()[
        "bNeedsOverwriteConfirm"] is True
    response = _fresponseGenerateByModel(
        client, monkeypatch, bForceOverwrite=True)
    assert response.status_code == 200, response.text
    dictBody = response.json()
    assert not dictBody.get("bNeedsOverwriteConfirm"), dictBody
    assert dictBody["listFilesNoLongerDeclared"] == [S_HANDWRITTEN_TEST]
    assert connectionDocker._dictFiles[sTargetTest] == (
        testGenerator.fsBuildQuantitativeTestCode().encode("utf-8"))
    dictQuantitative = _fdictServedStep(client)["dictTests"][
        "dictQuantitative"]
    assert dictQuantitative["sFilePath"] == (
        sTargetTest[len(S_PROJECT_REPO) + 1:])
    assert dictQuantitative["saCommands"], dictQuantitative
    assert connectionDocker._dictFiles[S_HANDWRITTEN_TEST] == (
        S_HANDWRITTEN_BODY.encode("utf-8"))
