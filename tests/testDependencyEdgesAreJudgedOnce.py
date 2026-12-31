"""Whether a step is up to date against the step above it is judged once.

``bUpstreamModified`` blocks Level 1, and the Dependencies badge shows
whether a step is up to date against each step it depends on. They were
two judgments: the gate compared the bytes the step consumed, and the
page compared file times, including the times of the upstream step's
TEST files. Rewriting an upstream step's tests from unchanged data then
failed every step below it on screen while the gate said nothing.

One function now answers for one edge
(``fileStatusManager._fsJudgeUpstreamEdge``), and every poll ships each
edge's answer with its sentence (``dependencyEdges``). For a step with a
measured output the flag is "any edge is stale". A step with none is not
judged: its edges read unknown and its flag is left as it stood, so
there the two can differ, and the edge's sentence has to say so. What
this module pins:

* an upstream step's test files being newer than this step's outputs
  changes nothing: no flag, no ``upstream-modified`` blocker, a
  ``current`` edge;
* for a step that has run, an edge is ``stale`` exactly when the flag
  is set, with the expected answer stated per case -- identical bytes,
  changed bytes, no record -- so a judgment that agreed with itself and
  was wrong would still fail;
* a step with no output keeps a flag it already had, and its unknown
  edge says the step has nothing to compare and that it is flagged all
  the same;
* the sentence says which of three different facts holds of a file;
* the upstream step's standing is its Level 1 cell, and a cell that
  says nothing never reads as passed;
* the real poll ships the edges, on every poll.

The first group runs the REAL snapshot program over a real repository.
The step under test is not at index 0, and its id, name, directory and
label are all different strings.
"""

import asyncio
import hashlib
import os

import pytest

from tests.markerPollHarness import MarkerPollProject, S_CONTAINER_ID
from tests.snapshotProgramHarness import LocalSnapshotConnection
from vaibify.gui import dependencyEdges, fileStatusManager
from vaibify.gui.routes import pipelineRoutes
from vaibify.reproducibility import levelGates
from vaibify.reproducibility.repoFiles import SnapshotRepoFiles


S_CONTAINER = "container-id-not-a-name"
I_UPSTREAM = 1
I_DOWNSTREAM = 2
S_UPSTREAM_LABEL = "A02"
S_NUMBERS = "FirstStage/numbers.json"
S_UPSTREAM_TEST = "FirstStage/tests/test_quantitative_firstStage.py"
S_SUMMARY = "SecondStage/summary.json"
BA_NUMBERS = b'{"listValues": [1, 2, 3]}\n'
BA_NUMBERS_CHANGED = b'{"listValues": [1, 2, 4]}\n'

I_NUMBERS_WRITTEN = 1_700_000_100
I_SUMMARY_WRITTEN = 1_700_000_200
I_AFTER_THE_SUMMARY = 1_700_000_300

S_DIFFERS = (
    S_UPSTREAM_LABEL + " wrote " + S_NUMBERS + " after this step last "
    "ran, and it differs from what this step used — re-run this step.")
S_NO_RECORD = (
    S_UPSTREAM_LABEL + " wrote " + S_NUMBERS + " after this step last "
    "ran, and this step has no record of having used it — re-run this "
    "step.")
S_NO_OUTPUT = (
    "This step has no output to compare with " + S_UPSTREAM_LABEL
    + "'s files.")
S_NO_OUTPUT_STILL_FLAGGED = (
    "This step has no output to compare with " + S_UPSTREAM_LABEL
    + "'s files. It is still flagged for a re-run, from an earlier "
    "change in a step it depends on — run this step.")


def _fsSha256(baContent):
    return hashlib.sha256(baContent).hexdigest()


def _fnWrite(sRepo, sRelPath, baContent, iMtimeSeconds):
    """Write a file and set its mtime, so no test depends on the wall clock."""
    sPath = os.path.join(sRepo, sRelPath)
    os.makedirs(os.path.dirname(sPath), exist_ok=True)
    with open(sPath, "wb") as fileOut:
        fileOut.write(baContent)
    os.utime(sPath, ns=(iMtimeSeconds * 10**9, iMtimeSeconds * 10**9))


def _fdictPassed(dictExtra=None):
    dictVerification = {
        "sUnitTest": "passed", "sIntegrity": "passed",
        "sQualitative": "passed", "sQuantitative": "passed",
        "sUser": "passed"}
    dictVerification.update(dictExtra or {})
    return dictVerification


def _fdictWorkflow(sRepo, dictConsumed):
    """An unrelated step first; first-stage feeds second-stage by a token."""
    dictDownstream = {} if dictConsumed is None else {
        "dictConsumedUpstreamDigests": dict(dictConsumed)}
    return {"sProjectRepoPath": sRepo, "listSteps": [
        {"sStepId": "set-up", "sName": "Preparation",
         "sDirectory": "Preparation", "bNoInputData": True,
         "saDataCommands": ["python prepare.py"],
         "saOutputDataFiles": ["table.csv"], "saPlotFiles": [],
         "dictVerification": _fdictPassed()},
        {"sStepId": "first-stage", "sName": "FirstStage",
         "sDirectory": "FirstStage", "bNoInputData": True,
         "saDataCommands": ["python makeNumbers.py"],
         "saOutputDataFiles": ["numbers.json"], "saPlotFiles": [],
         "dictTests": {"dictQuantitative": {
             "sFilePath": S_UPSTREAM_TEST, "saCommands": [
                 "python3 -m pytest tests/"
                 + os.path.basename(S_UPSTREAM_TEST)]}},
         "dictVerification": _fdictPassed()},
        {"sStepId": "second-stage", "sName": "SecondStage",
         "sDirectory": "SecondStage", "bNoInputData": True,
         "saDataCommands": [
             "python summarize.py {step:first-stage.numbers}"],
         "saOutputDataFiles": ["summary.json"], "saPlotFiles": [],
         "dictVerification": _fdictPassed(dictDownstream)},
    ]}


@pytest.fixture
def sRepo(tmp_path):
    """The repository as it stood when the second stage last ran."""
    sRoot = str(tmp_path / "repo")
    _fnWrite(sRoot, "Preparation/table.csv", b"a,b\n", I_NUMBERS_WRITTEN)
    _fnWrite(sRoot, S_NUMBERS, BA_NUMBERS, I_NUMBERS_WRITTEN)
    _fnWrite(sRoot, S_SUMMARY, b'{"fMean": 2.0}\n', I_SUMMARY_WRITTEN)
    return sRoot


def _fdictModTimes(sRepo):
    """The poll's stat map: absolute path to mtime, for every file there."""
    dictModTimes = {}
    for sDirectory, _listDirectories, listFiles in os.walk(sRepo):
        for sFile in listFiles:
            sPath = os.path.join(sDirectory, sFile)
            dictModTimes[sPath] = str(int(os.stat(sPath).st_mtime))
    return dictModTimes


def _fdictJudge(dictWorkflow, sRepo):
    """One poll's judgment: the flag, the shipped edges, the blockers."""
    dictVars = fileStatusManager._fdictBuildFileStatusVars(dictWorkflow)
    dictModTimes = _fdictModTimes(sRepo)
    filesPoll = SnapshotRepoFiles.ffilesFetch(
        LocalSnapshotConnection(), S_CONTAINER, sRepo,
        listScriptRelPaths=levelGates._flistAllStepScriptPaths(dictWorkflow),
        listHashRelPaths=pipelineRoutes._flistPollHashRelPaths(
            dictWorkflow, sRepo, "", None),
        bHashManifestEntries=True)
    dictEvidence = fileStatusManager.fdictUpstreamEvidenceByEdge(
        dictWorkflow, dictModTimes, dictVars, filesPoll)
    dictMaxMtimeByStep = fileStatusManager._fdictComputeMaxMtimeByStep(
        fileStatusManager.fdictCollectOutputPathsByStep(
            dictWorkflow, dictVars), dictModTimes)
    fileStatusManager.fbReconcileUpstreamFlags(
        dictWorkflow, dictMaxMtimeByStep, dictEvidence)
    dictEdges = dependencyEdges.fdictDescribeEdgesByStep(
        dictWorkflow, dictMaxMtimeByStep, dictEvidence, {})
    return {
        "bFlagged": dictWorkflow["listSteps"][I_DOWNSTREAM][
            "dictVerification"].get("bUpstreamModified") is True,
        "dictEdges": dictEdges,
        "listCriteria": [
            dictBlocker["sCriterion"] for dictBlocker in
            levelGates.flistLevel1Blockers(
                dictWorkflow, dictMaxMtimeByStep, filesPoll)
            if dictBlocker["iStepIndex"] == I_DOWNSTREAM],
    }


def _fdictTheEdge(dictJudged):
    assert list(dictJudged["dictEdges"]) == [str(I_DOWNSTREAM)]
    listEdges = dictJudged["dictEdges"][str(I_DOWNSTREAM)]
    assert [dictEdge["iUpstreamStep"] for dictEdge in listEdges] == [
        I_UPSTREAM]
    return listEdges[0]


# --------------------------------------- the report, on the server side


def testUpstreamTestFilesNewerThanTheStepsOutputsChangeNothing(sRepo):
    """The upstream step's tests were rewritten; its data was not.

    No flag, no ``upstream-modified`` blocker and a current edge: the
    judgment reads the upstream files the step consumes, never the
    upstream step's tests.
    """
    _fnWrite(sRepo, S_UPSTREAM_TEST, b"def test_it():\n    pass\n",
             I_AFTER_THE_SUMMARY)
    dictWorkflow = _fdictWorkflow(sRepo, {S_NUMBERS: _fsSha256(BA_NUMBERS)})
    assert os.path.join(sRepo, S_UPSTREAM_TEST) in (
        fileStatusManager._flistResolveTestSourcePaths(
            dictWorkflow["listSteps"][I_UPSTREAM],
            fileStatusManager._fdictBuildFileStatusVars(dictWorkflow)))
    dictJudged = _fdictJudge(dictWorkflow, sRepo)
    assert dictJudged["bFlagged"] is False
    assert "upstream-modified" not in dictJudged["listCriteria"]
    assert _fdictTheEdge(dictJudged) == {
        "iUpstreamStep": I_UPSTREAM, "sUpToDate": "current",
        "sReason": "", "sUpstreamStatus": "unknown"}


# ------------------------------ one judgment: the edge, and so the flag


@pytest.mark.falsification
@pytest.mark.parametrize("baRewritten, bRecorded, sExpected, sSentence", [
    (BA_NUMBERS, True, "current", ""),
    (BA_NUMBERS_CHANGED, True, "stale", S_DIFFERS),
    (BA_NUMBERS, False, "stale", S_NO_RECORD),
])
def testAnEdgeIsStaleExactlyWhenTheFlagIsSet(
    sRepo, baRewritten, bRecorded, sExpected, sSentence,
):
    """The upstream file is rewritten after the step ran; bytes decide.

    Kills: removing the consumed-bytes exemption from the edge's
    judgment, so a rewrite of identical bytes reads stale again.
    """
    _fnWrite(sRepo, S_NUMBERS, baRewritten, I_AFTER_THE_SUMMARY)
    dictConsumed = {S_NUMBERS: _fsSha256(BA_NUMBERS)} if bRecorded else None
    dictJudged = _fdictJudge(_fdictWorkflow(sRepo, dictConsumed), sRepo)
    dictEdge = _fdictTheEdge(dictJudged)
    assert dictEdge["sUpToDate"] == sExpected
    assert dictEdge["sReason"] == sSentence
    assert dictJudged["bFlagged"] is (sExpected == "stale")
    assert ("upstream-modified" in dictJudged["listCriteria"]) is (
        sExpected == "stale")


def testAStepThatHasNotRunIsUnknownAndLeftUnflagged(sRepo):
    """With no output nothing is compared, and the edge says only that."""
    os.remove(os.path.join(sRepo, S_SUMMARY))
    _fnWrite(sRepo, S_NUMBERS, BA_NUMBERS_CHANGED, I_AFTER_THE_SUMMARY)
    dictJudged = _fdictJudge(_fdictWorkflow(sRepo, None), sRepo)
    assert _fdictTheEdge(dictJudged)["sUpToDate"] == "unknown"
    assert _fdictTheEdge(dictJudged)["sReason"] == S_NO_OUTPUT
    assert dictJudged["bFlagged"] is False
    assert "upstream-modified" not in dictJudged["listCriteria"]


@pytest.mark.falsification
def testAStepWithNoOutputKeepsItsFlagAndItsEdgeSaysSo(sRepo):
    """The step's output is gone, and the upstream file then changes.

    The poll's own invalidation flags the step. With no output nothing
    is compared, so every later poll leaves the flag standing and the
    edge reads unknown: here the flag is NOT "any edge is stale". The
    edge's sentence has to say both, or the row sits beside a flag, and
    an ``upstream-modified`` blocker, that it does not explain.

    Kills: an unjudged edge saying nothing of the flag that still stands.
    """
    os.remove(os.path.join(sRepo, S_SUMMARY))
    dictWorkflow = _fdictWorkflow(sRepo, {S_NUMBERS: _fsSha256(BA_NUMBERS)})
    _fnWrite(sRepo, S_NUMBERS, BA_NUMBERS_CHANGED, I_AFTER_THE_SUMMARY)
    fileStatusManager._fdictInvalidateAffectedSteps(
        dictWorkflow, {I_UPSTREAM: [os.path.join(sRepo, S_NUMBERS)]},
        _fdictModTimes(sRepo), sRepo)
    for _iPoll in range(2):
        dictJudged = _fdictJudge(dictWorkflow, sRepo)
        assert dictJudged["bFlagged"] is True
        assert "upstream-modified" in dictJudged["listCriteria"]
        dictEdge = _fdictTheEdge(dictJudged)
        assert dictEdge["sUpToDate"] == "unknown"
        assert dictEdge["sReason"] == S_NO_OUTPUT_STILL_FLAGGED


def _fdictTwoUpstreamWorkflow():
    """Step 2 reads step 0 and step 1; only step 1's file moved."""
    return {"sProjectRepoPath": "/repo", "listSteps": [
        {"sStepId": "left", "sDirectory": "Left",
         "saOutputDataFiles": ["a.json"], "dictVerification": {}},
        {"sStepId": "right", "sDirectory": "Right",
         "saOutputDataFiles": ["b.json"], "dictVerification": {}},
        {"sStepId": "join", "sDirectory": "Join",
         "saOutputDataFiles": ["c.json"],
         "saDataCommands": [
             "python join.py {step:left.a} {step:right.b}"],
         "dictVerification": {}},
    ]}


@pytest.mark.falsification
def testOneStaleEdgeAmongSeveralSetsTheFlag():
    """Kills: setting the flag only when every edge of the step is stale."""
    dictWorkflow = _fdictTwoUpstreamWorkflow()
    dictMaxMtimeByStep = {"0": "100", "1": "300", "2": "200"}
    fileStatusManager.fbReconcileUpstreamFlags(
        dictWorkflow, dictMaxMtimeByStep, None)
    dictEdges = dependencyEdges.fdictDescribeEdgesByStep(
        dictWorkflow, dictMaxMtimeByStep, None, {})
    assert [(dictEdge["iUpstreamStep"], dictEdge["sUpToDate"])
            for dictEdge in dictEdges["2"]] == [(0, "current"), (1, "stale")]
    assert dictWorkflow["listSteps"][2]["dictVerification"][
        "bUpstreamModified"] is True
    assert dictEdges["2"][1]["sReason"] == (
        "A02's outputs are newer than this step's — re-run this step.")


# ------------------------------------------------------- the sentence


def _fsSentence(dictDigests, dictMtimeByPath, dictConsumed):
    return dependencyEdges.fsDescribeStaleEdge(
        "A01", {"iMtime": 300, "dictDigests": dictDigests,
                "dictMtimeByPath": dictMtimeByPath},
        {"dictConsumedUpstreamDigests": dictConsumed}, 200)


def testTheSentenceSaysWhichOfThreeFactsHoldsOfAFile():
    """Different bytes, no record, and unread are never said as one."""
    assert _fsSentence(
        {"Up/a.json": "2" * 64}, {"Up/a.json": 300},
        {"Up/a.json": "1" * 64}) == (
        "A01 wrote Up/a.json after this step last ran, and it differs "
        "from what this step used — re-run this step.")
    assert _fsSentence({"Up/a.json": "2" * 64}, {"Up/a.json": 300}, {}) == (
        "A01 wrote Up/a.json after this step last ran, and this step has "
        "no record of having used it — re-run this step.")
    assert _fsSentence(
        {"Up/a.json": None}, {"Up/a.json": 300},
        {"Up/a.json": "1" * 64}) == (
        "A01 wrote Up/a.json after this step last ran, and vaibify could "
        "not read it to compare — re-run this step.")


def testSeveralFilesOfOneKindTakeAPluralThatFitsItsClause():
    dictTimes = {"Up/a.json": 300, "Up/b.json": 250}
    dictNow = {"Up/a.json": "2" * 64, "Up/b.json": "3" * 64}
    assert _fsSentence(dictNow, dictTimes, {
        "Up/a.json": "1" * 64, "Up/b.json": "1" * 64}) == (
        "A01 wrote Up/a.json, Up/b.json after this step last ran, and "
        "they differ from what this step used — re-run this step.")
    assert _fsSentence(dictNow, dictTimes, {}) == (
        "A01 wrote Up/a.json, Up/b.json after this step last ran, and "
        "this step has no record of having used them — re-run this step.")
    assert _fsSentence(
        {"Up/a.json": None, "Up/b.json": None}, dictTimes, {}) == (
        "A01 wrote Up/a.json, Up/b.json after this step last ran, and "
        "vaibify could not read them to compare — re-run this step.")


def testTwoFilesOfDifferentKindsAreEachNamed():
    """No pronoun once two clauses follow the files that were written."""
    assert _fsSentence(
        {"Up/a.json": None, "Up/b.json": "3" * 64},
        {"Up/a.json": 300, "Up/b.json": 100},
        {"Up/a.json": "1" * 64, "Up/b.json": "1" * 64}) == (
        "A01 wrote Up/a.json after this step last ran, and Up/b.json "
        "differs from what this step used; vaibify could not read "
        "Up/a.json to compare — re-run this step.")


def testAnEdgeWithNoFileEvidenceClaimsNoMoreThanTheTimes():
    assert dependencyEdges.fsDescribeStaleEdge("A01", None, {}, 200) == (
        "A01's outputs are newer than this step's — re-run this step.")


# ------------------------------------------- the upstream step's standing


def _fsStandingFor(dictStepLevels):
    dictWorkflow = _fdictTwoUpstreamWorkflow()
    dictEdges = dependencyEdges.fdictDescribeEdgesByStep(
        dictWorkflow, {"0": "100", "1": "100", "2": "200"}, None,
        dictStepLevels)
    return dictEdges["2"][0]["sUpstreamStatus"]


@pytest.mark.falsification
@pytest.mark.parametrize("sCellState, sExpected", [
    ("attained", "passed"),
    ("partial", "failed"), ("none", "failed"),
    ("unassessed", "failed"), ("not-started", "failed"),
    ("unknown", "unknown"), ("not-applicable", "passed"),
])
def testTheUpstreamStandingIsItsLevelOneCell(sCellState, sExpected):
    """Kills: a Level 1 cell that says nothing reading as passed.

    A not-applicable cell (the AI declaration has no Level 1
    requirement) holds no step below it back, and reads passed: the
    gate's upstream requirement reads the same function, and a row
    reading unknown beside a step the gate lets attain Level 1 would be
    a row the cell outranks.
    """
    assert _fsStandingFor(
        {"0": {"s1": {"sState": sCellState}}}) == sExpected


def testAnUpstreamStepWithNoCellIsUnknown():
    assert _fsStandingFor({}) == "unknown"
    assert _fsStandingFor({"0": {}}) == "unknown"


def testAStepWithNoUpstreamIsAbsent():
    dictWorkflow = _fdictTwoUpstreamWorkflow()
    dictEdges = dependencyEdges.fdictDescribeEdgesByStep(
        dictWorkflow, {"0": "100", "1": "100", "2": "200"}, None, {})
    assert sorted(dictEdges) == ["2"]


# ------------------------------------------------ the real poll ships it


def _fdictRealPoll(project):
    return asyncio.run(pipelineRoutes._fdictFetchOutputStatus(
        project.dictCtx, S_CONTAINER_ID, project.dictWorkflow,
        fileStatusManager._fdictBuildFileStatusVars(project.dictWorkflow)))


def _projectWithTheUpstreamNewer(dictConsumed):
    """Step A's output is newer than step B's; B reads A by a token."""
    project = MarkerPollProject(dictMtimeByRelativePath={
        "StepA/out.dat": "1700000300", "StepB/out.dat": "1700000200",
        "StepC/out.dat": "1700000100"})
    if dictConsumed is not None:
        project.fdictVerificationOf("B")[
            "dictConsumedUpstreamDigests"] = dict(dictConsumed)
    return project


@pytest.mark.falsification
def testEveryPollShipsEachEdgeAsTheFlagJudgedIt():
    """The real poll, twice: the edges ride on both answers.

    Kills: the poll no longer shipping the dependency edges.
    """
    project = _projectWithTheUpstreamNewer({"StepA/out.dat": "9" * 64})
    for _iPoll in range(2):
        dictAnswer = _fdictRealPoll(project)
        assert dictAnswer["dictDependencyEdgesByStep"] == {"1": [{
            "iUpstreamStep": 0, "sUpToDate": "stale",
            "sReason": (
                "A01 wrote StepA/out.dat after this step last ran, and it "
                "differs from what this step used — re-run this step."),
            "sUpstreamStatus": "passed"}]}
        assert dictAnswer["dictStepLevels"]["0"]["s1"]["sState"] == (
            "attained")
        assert project.fdictVerificationOf("B")["bUpstreamModified"] is True


def testThePollCallsIdenticalBytesCurrentAndSetsNoFlag():
    project = _projectWithTheUpstreamNewer({"StepA/out.dat": "0" * 64})
    dictAnswer = _fdictRealPoll(project)
    assert dictAnswer["dictDependencyEdgesByStep"]["1"][0][
        "sUpToDate"] == "current"
    assert not project.fdictVerificationOf("B").get("bUpstreamModified")
    assert "dictTestSourceMtimeByStep" not in dictAnswer


# ------------------------------------------ the badge's verdict is the hub's


def _fdictEdge(sUpstreamStatus, sUpToDate):
    return {"iUpstreamStep": 0, "sUpstreamStatus": sUpstreamStatus,
            "sUpToDate": sUpToDate, "sReason": ""}


@pytest.mark.falsification
@pytest.mark.parametrize("listEdges,sExpected", [
    ([_fdictEdge("passed", "current")], "passed"),
    ([_fdictEdge("failed", "current")], "failed"),
    ([_fdictEdge("passed", "stale")], "failed"),
    ([_fdictEdge("unknown", "current")], "untested"),
    ([_fdictEdge("passed", "unknown")], "untested"),
    ([_fdictEdge("passed", "current"), _fdictEdge("passed", "unknown")],
     "untested"),
    ([_fdictEdge("passed", "unknown"), _fdictEdge("failed", "current")],
     "failed"),
])
def testTheDependenciesVerdictIsFoldedByTheHub(listEdges, sExpected):
    """The badge fails on a failing or stale edge, and is unknown otherwise
    unless every edge is known good.

    The fold the page once did for itself, stated as a table: an
    upstream step that does not hold Level 1, or a stale edge, fails
    the badge; an edge the hub could not judge leaves it untested; only
    edges that are all current under steps that all hold Level 1 pass.

    Kills: reading an edge the hub could not judge as passed.
    """
    assert dependencyEdges.fsFoldEdgeVerdicts(listEdges) == sExpected


@pytest.mark.falsification
def testEveryPollShipsTheDependenciesVerdict():
    """The real poll carries each step's folded verdict beside its edges.

    Step B (index 1, label A02) reads step A by a token and A's file
    differs from what B used, so B's verdict is failed. Steps A and C
    have no upstream step and are absent.

    Kills: the poll no longer shipping the Dependencies verdict.
    """
    project = _projectWithTheUpstreamNewer({"StepA/out.dat": "9" * 64})
    dictAnswer = _fdictRealPoll(project)
    assert dictAnswer["dictDependencyVerdictByStep"] == {"1": "failed"}
    projectCurrent = _projectWithTheUpstreamNewer({"StepA/out.dat": "0" * 64})
    assert _fdictRealPoll(projectCurrent)[
        "dictDependencyVerdictByStep"] == {"1": "passed"}
