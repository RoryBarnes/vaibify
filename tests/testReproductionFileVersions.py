"""A published project keeps Level 3 when vaibify changes nothing it runs.

Found on the first project to reach Level 3 (2026-11-30). Its
``reproduce.sh`` and rerun assessor were attested and archived; a
vaibify upgrade then changed how the assessor's procedure READS a
processor (an arm64 label, a Mac sysctl path) without changing which
settings a run drops or the verdict it reaches, and "Reproduce script
is current" -- an exact comparison with today's render -- took the
project to Level 2. Regenerating would have meant a new attestation and
a new archive version for a published result whose files were sound.

So both files are VERSIONED. An assessor embeds a procedure the ledger
lists as current, accepted (with why) or revoked (with the defect); a
script records its generator version on line 2, and the generator still
renders every accepted version byte for byte. An earlier version
counts as current only while it is accepted, and only exactly as it
writes THIS workflow.

The version-0 pins below were derived independently of this code: the
generator as released before versions existed rendered both fixture
workflows, in a separate checkout, to these digests.
"""

import hashlib
import pathlib
import subprocess

import pytest

from tests.levelGateStubs import fsWriteRerunAssessor
from vaibify.gui.routes import pipelineRoutes
from vaibify.reproducibility import (
    levelGates, reproduceScriptGenerator, rerunAssessment, rerunProcedure,
)
from vaibify.reproducibility.reproduceScriptGenerator import (
    DICT_GENERATOR_VERSIONS, I_CURRENT_GENERATOR_VERSION,
    S_REPRODUCE_SCRIPT_FILENAME, fsGenerateReproduceScript,
    fsRenderReproduceScript,
)
from vaibify.reproducibility.rerunAssessment import (
    DICT_RERUN_PROCEDURES, S_CURRENT_COMPARISON_POLICY,
    S_RERUN_ASSESSMENT_REPO_PATH, S_VERSION_ACCEPTED, S_VERSION_CURRENT,
    S_VERSION_REVOKED, fsRenderRerunAssessmentScript,
)

S_CONTAINER_ID = "containerAlpha"
S_CONTAINER_REPO = "/workspace/projectAlpha"
S_EARLIER_PROCEDURE = (
    "# an earlier procedure, as a vaibify before this one wrote it\n"
    "def fiRunMain(listArguments, dictPlan):\n    return 0\n"
)
S_EARLIER_DIGEST = hashlib.sha256(
    S_EARLIER_PROCEDURE.encode("utf-8")).hexdigest()
S_EARLIER_REASON = "a change that relabels and alters nothing a run does"
DICT_PINNED_SCRIPT_DIGESTS = {
    0: {
        "oneStep":
            "b6b29d804faa4307ea44214c199130a4acc46d71652de19ed6f0b006187cf322",
        "twoSteps":
            "1085b9b082a57f04a38c2ab1ba2d160f651c096454da67273339672f05a71084",
    },
    1: {
        "oneStep":
            "45af37780950b2db320668099e5fe36d08e74f4fa6a1e3a3d49357b30114d46e",
        "twoSteps":
            "bc8911c3a1358c97bb83904827acd84042efb81b4d7aad5f008395bd2bfbc68e",
    },
}


def fdictOneStepWorkflow():
    """Return a generic workflow: one step with data and a plot."""
    return {"listSteps": [{
        "sName": "Step one", "sDirectory": "StepOne", "bRunEnabled": True,
        "saDataCommands": ["python3 make.py"],
        "saOutputDataFiles": ["values.json"], "saPlotFiles": ["figure.png"],
        "saPlotCommands": ["python3 plot.py"],
    }]}


def fdictTwoStepWorkflow():
    """Return a generic workflow: two steps, the first with tests."""
    return {"sPlotDirectory": "Plot", "listSteps": [
        {"sName": "Make data", "sDirectory": "MakeData", "bRunEnabled": True,
         "saDataCommands": ["python3 makeData.py --seed 7"],
         "saOutputDataFiles": ["table.csv"],
         "saTestCommands": ["python3 -m pytest -q test_table.py"]},
        {"sName": "Plot data", "sDirectory": "PlotData", "bRunEnabled": True,
         "saDataCommands": ["python3 summarize.py"],
         "saOutputDataFiles": ["summary.json"],
         "saPlotCommands": ["python3 plotSummary.py"],
         "saPlotFiles": ["summary.pdf"]},
    ]}


DICT_FIXTURE_WORKFLOWS = {
    "oneStep": fdictOneStepWorkflow, "twoSteps": fdictTwoStepWorkflow,
}


def fsWithoutVersionLine(sScript):
    """Return a script with its second line removed: version 0, by construction."""
    listLines = sScript.splitlines(True)
    return "".join(listLines[:1] + listLines[2:])


def fsAssessorWithEarlierProcedure(dictWorkflow):
    """Return today's assessor with the earlier procedure in its place."""
    sCurrent = fsRenderRerunAssessmentScript(
        dictWorkflow, S_CURRENT_COMPARISON_POLICY)
    return sCurrent.replace(
        rerunAssessment.fsReadModuleSource(rerunProcedure),
        S_EARLIER_PROCEDURE)


@pytest.fixture
def pathRepo(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    return tmp_path


@pytest.fixture
def fnRecordEarlierProcedure(monkeypatch):
    """Return a function that lists the earlier procedure with a status."""
    def fnRecord(sStatus):
        monkeypatch.setitem(
            DICT_RERUN_PROCEDURES, S_EARLIER_DIGEST,
            (sStatus, S_EARLIER_REASON))
    return fnRecord


def fnWriteFiles(pathRepo, sScript, sAssessor):
    """Write both reproduction files into the fixture repository."""
    (pathRepo / S_REPRODUCE_SCRIPT_FILENAME).write_text(sScript)
    pathAssessor = pathRepo / S_RERUN_ASSESSMENT_REPO_PATH
    pathAssessor.parent.mkdir(parents=True, exist_ok=True)
    pathAssessor.write_text(sAssessor)


def fbIsCurrent(pathRepo, dictWorkflow):
    """Return the Level 3 currency criterion's answer for the fixture."""
    return levelGates.fbVerifyReproduceScriptCurrent(
        str(pathRepo), dictWorkflow)


# ---------------------------------------------------------------------
# The ledgers force a decision on every change
# ---------------------------------------------------------------------


@pytest.mark.falsification
def testTheProcedureLedgerNamesTheModuleAsCurrent():
    """No edit to the procedure lands without a recorded decision.

    Kills: editing rerunProcedure.py without deciding, in
    DICT_RERUN_PROCEDURES, whether the version it replaces is accepted
    or revoked.
    """
    with open(rerunProcedure.__file__, "rb") as fileSource:
        sDigest = hashlib.sha256(fileSource.read()).hexdigest()
    listCurrent = [
        sKey for sKey, tEntry in DICT_RERUN_PROCEDURES.items()
        if tEntry[0] == S_VERSION_CURRENT]
    assert listCurrent == [sDigest]


@pytest.mark.parametrize("dictLedger", [
    DICT_RERUN_PROCEDURES, DICT_GENERATOR_VERSIONS,
])
def testEveryEarlierVersionSaysWhy(dictLedger):
    setStatuses = {S_VERSION_CURRENT, S_VERSION_ACCEPTED, S_VERSION_REVOKED}
    for sStatus, sReason in dictLedger.values():
        assert sStatus in setStatuses
        assert bool(sReason) == (sStatus != S_VERSION_CURRENT)
    assert [tEntry[0] for tEntry in dictLedger.values()].count(
        S_VERSION_CURRENT) == 1


def testTheGeneratorLedgerNamesTheCurrentVersion():
    assert DICT_GENERATOR_VERSIONS[I_CURRENT_GENERATOR_VERSION][0] == (
        S_VERSION_CURRENT)


@pytest.mark.falsification
def testEveryRenderableGeneratorVersionWritesItsPinnedBytes():
    """An earlier version keeps its bytes, or the change must revoke it.

    Kills: a change to text every version writes -- here the script's
    opening comment -- without a new version and a decision about the
    earlier ones.
    """
    for iVersion, tEntry in DICT_GENERATOR_VERSIONS.items():
        if tEntry[0] == S_VERSION_REVOKED:
            continue
        assert iVersion in DICT_PINNED_SCRIPT_DIGESTS, (
            f"generator version {iVersion} renders but nothing pins it")
        for sName, fdictWorkflow in DICT_FIXTURE_WORKFLOWS.items():
            sScript = fsRenderReproduceScript(fdictWorkflow(), iVersion)
            assert hashlib.sha256(sScript.encode("utf-8")).hexdigest() == (
                DICT_PINNED_SCRIPT_DIGESTS[iVersion][sName]), (iVersion, sName)


@pytest.mark.parametrize("sName", sorted(DICT_FIXTURE_WORKFLOWS))
def testVersionZeroIsTheCurrentScriptWithoutItsVersionLine(sName):
    dictWorkflow = DICT_FIXTURE_WORKFLOWS[sName]()
    sCurrent = fsRenderReproduceScript(dictWorkflow)
    assert sCurrent.splitlines()[1] == (
        f"# vaibify-reproduce-generator: {I_CURRENT_GENERATOR_VERSION}")
    assert fsRenderReproduceScript(dictWorkflow, 0) == (
        fsWithoutVersionLine(sCurrent))


# ---------------------------------------------------------------------
# An assessor that embeds an earlier procedure
# ---------------------------------------------------------------------


@pytest.mark.falsification
def testAnAssessorWithAnAcceptedEarlierProcedureIsCurrent(
    pathRepo, fnRecordEarlierProcedure,
):
    """Kills: the ledger's acceptance going unread, so every upgrade of
    the procedure takes a published project's level."""
    fnRecordEarlierProcedure(S_VERSION_ACCEPTED)
    dictWorkflow = fdictOneStepWorkflow()
    fnWriteFiles(pathRepo, fsRenderReproduceScript(dictWorkflow),
                 fsAssessorWithEarlierProcedure(dictWorkflow))
    assert fbIsCurrent(pathRepo, dictWorkflow) is True


@pytest.mark.falsification
@pytest.mark.parametrize("sStatus", [S_VERSION_REVOKED, None])
def testAnAssessorWithARevokedOrUnlistedProcedureIsStale(
    pathRepo, fnRecordEarlierProcedure, sStatus,
):
    """Kills: accepting any procedure the ledger does not accept, which
    would keep a project at Level 3 on a procedure known to be unsound."""
    if sStatus is not None:
        fnRecordEarlierProcedure(sStatus)
    dictWorkflow = fdictOneStepWorkflow()
    fnWriteFiles(pathRepo, fsRenderReproduceScript(dictWorkflow),
                 fsAssessorWithEarlierProcedure(dictWorkflow))
    assert fbIsCurrent(pathRepo, dictWorkflow) is False


@pytest.mark.falsification
def testAnAcceptedProcedureExcusesNoOtherDifference(
    pathRepo, fnRecordEarlierProcedure,
):
    """The header changes length-for-length, so only the prefix check sees it.

    Kills: locating the procedure by position alone, without requiring
    every byte before it to agree with today's render.
    """
    fnRecordEarlierProcedure(S_VERSION_ACCEPTED)
    dictWorkflow = fdictOneStepWorkflow()
    sAssessor = fsAssessorWithEarlierProcedure(dictWorkflow).replace(
        "do not edit", "do not EDIT", 1)
    fnWriteFiles(pathRepo, fsRenderReproduceScript(dictWorkflow), sAssessor)
    assert fbIsCurrent(pathRepo, dictWorkflow) is False


def testAnAcceptedProcedureBesideAChangedWorkflowIsStale(
    pathRepo, fnRecordEarlierProcedure,
):
    fnRecordEarlierProcedure(S_VERSION_ACCEPTED)
    dictWorkflow = fdictTwoStepWorkflow()
    fnWriteFiles(pathRepo, fsRenderReproduceScript(dictWorkflow),
                 fsAssessorWithEarlierProcedure(fdictOneStepWorkflow()))
    assert fbIsCurrent(pathRepo, dictWorkflow) is False


# ---------------------------------------------------------------------
# A script written by an earlier generator version
# ---------------------------------------------------------------------


def fnWriteScriptBesideCurrentAssessor(pathRepo, dictWorkflow, sScript):
    """Write a script beside today's assessor for the same workflow."""
    (pathRepo / S_REPRODUCE_SCRIPT_FILENAME).write_text(sScript)
    fsWriteRerunAssessor(pathlib.Path(pathRepo), dictWorkflow)


@pytest.mark.falsification
def testAnUnversionedScriptOfThisWorkflowIsCurrent(pathRepo):
    """The script every project published before versions existed.

    Kills: version 0 going unaccepted, which would take every such
    project's level for a line it could not have carried.
    """
    dictWorkflow = fdictTwoStepWorkflow()
    fnWriteScriptBesideCurrentAssessor(
        pathRepo, dictWorkflow,
        fsWithoutVersionLine(fsRenderReproduceScript(dictWorkflow)))
    assert fbIsCurrent(pathRepo, dictWorkflow) is True


def testAnUnversionedScriptOfAChangedWorkflowIsStale(pathRepo):
    dictWorkflow = fdictTwoStepWorkflow()
    fnWriteScriptBesideCurrentAssessor(
        pathRepo, dictWorkflow,
        fsRenderReproduceScript(fdictOneStepWorkflow(), 0))
    assert fbIsCurrent(pathRepo, dictWorkflow) is False


@pytest.mark.falsification
@pytest.mark.parametrize("sCase", ["revoked", "unknown"])
def testARevokedOrUnknownGeneratorVersionIsStale(
    pathRepo, monkeypatch, sCase,
):
    """A version found unable to check a reproduction drops the level.

    Kills: reading an earlier script's version without asking whether
    the ledger still accepts it.
    """
    dictWorkflow = fdictOneStepWorkflow()
    sUnversioned = fsWithoutVersionLine(fsRenderReproduceScript(dictWorkflow))
    if sCase == "revoked":
        monkeypatch.setitem(DICT_GENERATOR_VERSIONS, 0, (
            S_VERSION_REVOKED, "cannot honestly check a reproduction"))
        sScript = sUnversioned
    else:
        sScript = fsRenderReproduceScript(dictWorkflow).replace(
            "# vaibify-reproduce-generator: 1",
            "# vaibify-reproduce-generator: 7", 1)
    fnWriteScriptBesideCurrentAssessor(pathRepo, dictWorkflow, sScript)
    assert fbIsCurrent(pathRepo, dictWorkflow) is False


def testAMalformedVersionLineIsStale(pathRepo):
    dictWorkflow = fdictOneStepWorkflow()
    sScript = fsRenderReproduceScript(dictWorkflow).replace(
        "# vaibify-reproduce-generator: 1",
        "# vaibify-reproduce-generator: one", 1)
    fnWriteScriptBesideCurrentAssessor(pathRepo, dictWorkflow, sScript)
    assert fbIsCurrent(pathRepo, dictWorkflow) is False


# ---------------------------------------------------------------------
# Generating never replaces an accepted earlier file
# ---------------------------------------------------------------------


class _ContainerFiles:
    """A container's files as the generator reads and writes them."""

    def __init__(self, dictFiles):
        self.dictFiles = dict(dictFiles)
        self.listWritten = []

    def fbaFetchFile(self, sContainerId, sFilePath):
        if sFilePath not in self.dictFiles:
            raise FileNotFoundError(sFilePath)
        return self.dictFiles[sFilePath].encode("utf-8")

    def fnWriteFile(self, sContainerId, sFilePath, baContent):
        self.listWritten.append(sFilePath)
        self.dictFiles[sFilePath] = baContent.decode("utf-8")

    def ftResultExecuteCommand(self, sContainerId, sCommand):
        return (0, "")


def fsContainerPath(sRelativePath):
    return S_CONTAINER_REPO + "/" + sRelativePath


def flistGenerate(dictWorkflow, dictFiles):
    """Run the generator over a container's files; return what it wrote."""
    containerFiles = _ContainerFiles(dictFiles)
    fsGenerateReproduceScript(
        S_CONTAINER_REPO, dictWorkflow, connectionDocker=containerFiles,
        sContainerId=S_CONTAINER_ID)
    return sorted(containerFiles.listWritten)


@pytest.mark.falsification
def testGeneratingKeepsAcceptedEarlierFiles(fnRecordEarlierProcedure):
    """Generate is offered at Level 3, so it must not take Level 3.

    Kills: writing today's render over an accepted earlier file, which
    moves pinned, published bytes for no change in the project.
    """
    fnRecordEarlierProcedure(S_VERSION_ACCEPTED)
    dictWorkflow = fdictOneStepWorkflow()
    assert flistGenerate(dictWorkflow, {
        fsContainerPath(S_REPRODUCE_SCRIPT_FILENAME):
            fsWithoutVersionLine(fsRenderReproduceScript(dictWorkflow)),
        fsContainerPath(S_RERUN_ASSESSMENT_REPO_PATH):
            fsAssessorWithEarlierProcedure(dictWorkflow),
    }) == []


def testGeneratingWritesTodaysFilesOverStaleOnes(fnRecordEarlierProcedure):
    fnRecordEarlierProcedure(S_VERSION_REVOKED)
    dictWorkflow = fdictOneStepWorkflow()
    listExpected = sorted([
        fsContainerPath(S_REPRODUCE_SCRIPT_FILENAME),
        fsContainerPath(S_RERUN_ASSESSMENT_REPO_PATH),
    ])
    assert flistGenerate(dictWorkflow, {
        fsContainerPath(S_REPRODUCE_SCRIPT_FILENAME): "#!/bin/sh\n",
        fsContainerPath(S_RERUN_ASSESSMENT_REPO_PATH):
            fsAssessorWithEarlierProcedure(dictWorkflow),
    }) == listExpected
    assert flistGenerate(dictWorkflow, {}) == listExpected


# ---------------------------------------------------------------------
# The dashboard says why a kept file counts
# ---------------------------------------------------------------------


@pytest.mark.falsification
def testTheReproduceRowCarriesTheServersNote(
    pathRepo, fnRecordEarlierProcedure,
):
    """Kills: the row's payload dropping the note, so a file the ladder
    counts as current differs from today's render with no word why."""
    fnRecordEarlierProcedure(S_VERSION_ACCEPTED)
    dictWorkflow = fdictOneStepWorkflow()
    fnWriteFiles(
        pathRepo,
        fsWithoutVersionLine(fsRenderReproduceScript(dictWorkflow)),
        fsAssessorWithEarlierProcedure(dictWorkflow))
    dictArtifacts = pipelineRoutes._fdictEnvelopeArtifacts(
        dictWorkflow, levelGates.ffilesEnsureRepoFiles(str(pathRepo)))
    sNote = dictArtifacts["reproduceScript"]["sNote"]
    assert S_REPRODUCE_SCRIPT_FILENAME in sNote
    assert S_RERUN_ASSESSMENT_REPO_PATH in sNote
    assert S_EARLIER_REASON in sNote
    assert dictArtifacts["manifest"]["sNote"] == ""


def testTodaysFilesCarryNoNote(pathRepo):
    dictWorkflow = fdictOneStepWorkflow()
    fnWriteScriptBesideCurrentAssessor(
        pathRepo, dictWorkflow, fsRenderReproduceScript(dictWorkflow))
    assert levelGates.fsDescribeAcceptedReproductionFiles(
        str(pathRepo), dictWorkflow) == ""


def testTheVersionReaderTreatsAMissingLineAsVersionZero():
    assert reproduceScriptGenerator.fiReadGeneratorVersion(
        "#!/usr/bin/env bash\n# Auto-generated by vaibify.\n") == 0
