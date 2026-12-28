"""What a run records about the upstream bytes a step consumed.

The runner is driven on real files: the step's "commands" are a
function that may change the upstream file while the step runs, and the
digests are hashed from disk. The expected digests are computed here
with hashlib, never read back from the code under test.
"""

import asyncio
import hashlib
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from tests.testCompletionIsStateOnly import (
    ConnectionModellingFiles, S_CONTAINER_ID, S_STATE_PATH, S_WORKFLOW_KEY,
)
from vaibify.config.mutationAdmission import MutationNotAdmittedError
from vaibify.gui import upstreamConsumption
from vaibify.gui.fileStatusManager import fbReconcileUpstreamFlags
from vaibify.gui.interactiveSteps import _fiRunInteractiveAndRecord
from vaibify.gui.pipelineRunner import _fiExecuteAndRecord, fiRunAllSteps
from vaibify.gui.stateManager import (
    fdictInstallWorkflowSection, fdictMergeRunResultsIntoState,
)
from vaibify.reproducibility.repoFiles import HostRepoFiles

pytestmark = pytest.mark.falsification

S_KEY = "dictConsumedUpstreamDigests"
S_UPSTREAM = "Up/a.json"


def _fsSha256(sContent):
    return hashlib.sha256(sContent.encode("utf-8")).hexdigest()


def _fdictWorkflow(sRepo, dictDownFields):
    """The step below reads the upstream data by token, never its plot."""
    return {
        "sProjectRepoPath": sRepo, "sPlotDirectory": "Plot",
        "sFigureType": "png", "listSteps": [
            {"sStepId": "up", "sDirectory": "Up",
             "saDataCommands": ["python up.py"],
             "saOutputDataFiles": ["a.json"], "saPlotFiles": ["up.png"]},
            {"sStepId": "down", "sDirectory": "Down",
             "saDataCommands": ["python down.py {step:up.a}"],
             "saOutputDataFiles": ["b.json"], **dictDownFields}]}


def _fdictRunTheStepBelow(
    pathRepo, sRunMode="full", iExitCode=0, fnWhileRunning=None,
    dictDownFields=None, ffilesOpen=None, fnStatusCallback=None,
):
    """Run step 2 on real files; return its recorded run stats."""
    (pathRepo / "Up").mkdir(exist_ok=True)
    if not (pathRepo / S_UPSTREAM).exists():
        (pathRepo / S_UPSTREAM).write_text("first")
    dictWorkflow = _fdictWorkflow(str(pathRepo), dictDownFields or {})
    dictVariables = {
        "sRepoRoot": str(pathRepo), "sFigureType": "png",
        "sPlotDirectory": str(pathRepo / "Plot")}
    upstreamConsumption.fnPrepareUpstreamPaths(dictWorkflow, dictVariables)

    async def ftRunCommands(*aArguments, **dictKeywords):
        if fnWhileRunning is not None:
            fnWhileRunning()
        return iExitCode, 1.0

    sRunner = "vaibify.gui.pipelineRunner."
    with patch(sRunner + "ftRunStepCommands", new=ftRunCommands), patch(
        sRunner + "_fsetSnapshotDirectory", new=AsyncMock(return_value=set()),
    ), patch(sRunner + "_fnEmitDiscoveredOutputs", new=AsyncMock()), patch(
        "vaibify.gui.workflowManager.flistCleanStepScratchDirs",
        new=MagicMock(),
    ), patch.object(
        upstreamConsumption, "_ffilesOpenProjectRepoFiles",
        new=ffilesOpen or (lambda *aArguments: HostRepoFiles(str(pathRepo))),
    ):
        asyncio.run(_fiExecuteAndRecord(
            MagicMock(), "cid", dictWorkflow["listSteps"][1], 2,
            str(pathRepo), dictVariables, fnStatusCallback or AsyncMock(),
            sRunMode=sRunMode))
    return dictWorkflow["listSteps"][1]["dictRunStats"]


def test_a_successful_run_records_the_bytes_it_read(tmp_path):
    """Kills: recording nothing, so every step falls back to the clock."""
    assert _fdictRunTheStepBelow(tmp_path)[S_KEY] == {
        S_UPSTREAM: _fsSha256("first")}


def test_a_file_changed_while_the_step_ran_is_recorded_as_unconfirmed(tmp_path):
    """Kills: keeping the digest taken before the run, or the one after."""
    dictStats = _fdictRunTheStepBelow(
        tmp_path,
        fnWhileRunning=lambda: (tmp_path / S_UPSTREAM).write_text("second"))
    assert dictStats[S_KEY] == {S_UPSTREAM: None}


def test_a_failed_run_records_nothing(tmp_path):
    """Kills: a failed run claiming the step was built from these bytes."""
    assert S_KEY not in _fdictRunTheStepBelow(tmp_path, iExitCode=3)


@pytest.mark.parametrize("sRunMode, dictDownFields, bRecords", [
    ("full", {}, True),
    ("plotsOnly", {"saPlotCommands": ["python draw.py"]}, False),
    ("plotsOnly", {"saPlotCommands": ["python draw.py {step:up.a}"],
                   "saDataCommands": []}, True),
    ("dataOnly", {"saPlotCommands": ["python draw.py"]}, False),
    ("dataOnly", {}, True),
    ("full", {"bPlotOnly": True}, False),
    ("rerun", {"bPlotOnly": True}, True),
])
def test_only_a_run_that_rebuilds_every_output_records(
    tmp_path, sRunMode, dictDownFields, bRecords,
):
    """Kills: a plots-only run vouching for data it did not rebuild."""
    dictStats = _fdictRunTheStepBelow(
        tmp_path, sRunMode=sRunMode, dictDownFields=dictDownFields)
    assert (S_KEY in dictStats) is bRecords


def _ffnOpenFilesThatRaise(errorRaised):
    filesRepo = MagicMock()
    filesRepo.fdictHashFiles.side_effect = errorRaised
    return lambda *aArguments: filesRepo


def test_files_that_cannot_be_hashed_are_unconfirmed_and_never_stop_the_run(
    tmp_path,
):
    """Kills: leaving the file out, so the clock could clear the flag."""
    assert _fdictRunTheStepBelow(
        tmp_path, ffilesOpen=_ffnOpenFilesThatRaise(OSError("no container")),
    )[S_KEY] == {S_UPSTREAM: None}


def test_a_control_plane_refusal_is_never_read_as_an_unreadable_file(tmp_path):
    """Kills: absorbing a refused read as a file that could not be hashed."""
    with pytest.raises(MutationNotAdmittedError):
        _fdictRunTheStepBelow(tmp_path, ffilesOpen=_ffnOpenFilesThatRaise(
            MutationNotAdmittedError("refused")))


def test_a_run_with_no_record_keeps_the_last_one():
    """A failed run replaces the times and leaves the digests standing.

    Kills: the whole-block replacement, which dropped the record and
    handed the step back to the clock after any failed run.
    """
    connection = ConnectionModellingFiles({})

    def fdictStatsAfterMerging(dictRunStats):
        dictOutcome = fdictMergeRunResultsIntoState(
            connection, S_CONTAINER_ID, S_STATE_PATH, S_WORKFLOW_KEY,
            {"down": dictRunStats}, {"down": "Down"})
        assert dictOutcome["bPersisted"], dictOutcome
        return json.loads(connection.dictFiles[S_STATE_PATH])[
            "dictWorkflowState"][S_WORKFLOW_KEY]["dictStepState"]["down"][
            "dictRunStats"]

    fdictStatsAfterMerging({"iExitCode": 0, S_KEY: {S_UPSTREAM: "1" * 64}})
    assert fdictStatsAfterMerging({"iExitCode": 1}) == {
        "iExitCode": 1, S_KEY: {S_UPSTREAM: "1" * 64}}
    assert fdictStatsAfterMerging(
        {"iExitCode": 0, S_KEY: {S_UPSTREAM: "2" * 64}}) == {
        "iExitCode": 0, S_KEY: {S_UPSTREAM: "2" * 64}}


def test_a_step_with_nothing_to_build_with_records_nothing(tmp_path):
    """A step that only tests ran no command that read the upstream file.

    Kills: counting a run of no commands as a rebuild of every output
    """
    assert S_KEY not in _fdictRunTheStepBelow(
        tmp_path, dictDownFields={
            "saDataCommands": [], "saDependencies": ["{step:up.a}"]})


@pytest.mark.parametrize("dictRun", [
    {"iExitCode": 3},
    {"sRunMode": "plotsOnly", "dictDownFields": {
        "saPlotCommands": ["python draw.py"]}},
])
def test_the_open_project_keeps_the_last_record_after_any_other_run(
    tmp_path, dictRun,
):
    """The hub polls and saves this same workflow, so memory must agree.

    The upstream file was replaced by one with an older time; only the
    record can see that, so a run that fails must not lose it.

    Kills: letting a run with no record replace the last one in memory
    """
    dictDownFields = {
        **dictRun.get("dictDownFields", {}),
        "dictRunStats": {S_KEY: {S_UPSTREAM: _fsSha256("before")}}}
    dictStats = _fdictRunTheStepBelow(
        tmp_path, **{**dictRun, "dictDownFields": dictDownFields})
    assert dictStats[S_KEY] == {S_UPSTREAM: _fsSha256("before")}
    assert dictStats["iExitCode"] == dictRun.get("iExitCode", 0)
    dictWorkflow = {"listSteps": [
        {}, {"dictRunStats": dictStats, "dictVerification": {}}]}
    fbReconcileUpstreamFlags(dictWorkflow, {1: {
        "listOutputMtimes": [200], "dictUpstreamFiles": {S_UPSTREAM: {
            "iMtime": 100, "sSha256": _fsSha256("first")}}}})
    assert dictWorkflow["listSteps"][1]["dictVerification"] == {
        "bUpstreamModified": True}


def test_the_event_a_run_sends_holds_only_what_that_run_found(tmp_path):
    """The saved file keeps the last record itself, and must see the gap.

    Kills: sending the carried-over record as if this run had made it
    """
    fnStatusCallback = AsyncMock()
    _fdictRunTheStepBelow(
        tmp_path, iExitCode=3, fnStatusCallback=fnStatusCallback,
        dictDownFields={"dictRunStats": {S_KEY: {S_UPSTREAM: "1" * 64}}})
    listStats = [
        callStatus.args[0]["dictRunStats"]
        for callStatus in fnStatusCallback.call_args_list
        if callStatus.args[0]["sType"] == "stepStats"]
    assert len(listStats) == 1 and S_KEY not in listStats[0]


def test_starting_a_forced_run_keeps_the_last_record():
    """Kills: clearing the record before a run that may never reach it."""
    dictStep = {"dictRunStats": {
        "iExitCode": 0, S_KEY: {S_UPSTREAM: "1" * 64}}}
    dictNeverRun = {"dictRunStats": {"iExitCode": 0}}
    with patch("vaibify.gui.pipelineRunner._fiRunWithLogging",
               new=AsyncMock(return_value=0)):
        asyncio.run(fiRunAllSteps(
            MagicMock(), "cid", {"listSteps": [dictStep, dictNeverRun]},
            "/repo/project.json", "/repo", AsyncMock(), bForceRun=True))
    assert dictStep["dictRunStats"] == {S_KEY: {S_UPSTREAM: "1" * 64}}
    assert dictNeverRun["dictRunStats"] == {}


def test_an_interactive_run_keeps_the_last_record():
    """Kills: an interactive session dropping the record on completion."""
    dictStep = {"dictRunStats": {S_KEY: {S_UPSTREAM: "1" * 64}}}
    sSteps = "vaibify.gui.interactiveSteps."
    with patch(sSteps + "_fnEmitTerminalStart", new=AsyncMock()), patch(
        sSteps + "_ftAwaitInteractiveComplete",
        new=AsyncMock(return_value=(0, False)),
    ), patch(sSteps + "_fnClearAwaiting", new=MagicMock()):
        asyncio.run(_fiRunInteractiveAndRecord(
            MagicMock(), "cid", dictStep, 1, AsyncMock(), {}))
    assert dictStep["dictRunStats"][S_KEY] == {S_UPSTREAM: "1" * 64}
    assert dictStep["dictRunStats"]["iExitCode"] == 0


@pytest.mark.parametrize("dictRunStats, bStillFlagged", [
    ({"iExitCode": 0, S_KEY: {S_UPSTREAM: "2" * 64}}, False),
    ({"iExitCode": 0, S_KEY: {S_UPSTREAM: None}}, True),
    ({"iExitCode": 0}, True),
    ({"iExitCode": 1}, True),
])
def test_only_a_confirmed_run_clears_the_saved_upstream_flag(
    dictRunStats, bStillFlagged,
):
    """The saved file is read by commands that never wait for a poll.

    Kills: clearing the flag after any run, a failed one included
    """
    connection = ConnectionModellingFiles({S_STATE_PATH: json.dumps(
        fdictInstallWorkflowSection({}, S_WORKFLOW_KEY, {"dictStepState": {
            "down": {
                "dictRunStats": {S_KEY: {S_UPSTREAM: "1" * 64}},
                "dictVerification": {
                    "bUpstreamModified": True, "bOutputModified": True},
            }}})).encode("utf-8")})
    fdictMergeRunResultsIntoState(
        connection, S_CONTAINER_ID, S_STATE_PATH, S_WORKFLOW_KEY,
        {"down": dictRunStats}, {"down": "Down"})
    dictVerification = json.loads(connection.dictFiles[S_STATE_PATH])[
        "dictWorkflowState"][S_WORKFLOW_KEY]["dictStepState"]["down"][
        "dictVerification"]
    assert ("bUpstreamModified" in dictVerification) is bStillFlagged
    assert "bOutputModified" not in dictVerification


@pytest.mark.parametrize("bInteractive, bFlagged", [
    (True, False), (False, True)])
def test_an_interactive_step_is_judged_by_time(bInteractive, bFlagged):
    """No run of an interactive step can renew a record, so none is used.

    Kills: comparing against a record the step can never replace
    """
    dictStep = {
        "bInteractive": bInteractive, "dictVerification": {},
        "dictRunStats": {S_KEY: {S_UPSTREAM: "1" * 64}}}
    fbReconcileUpstreamFlags({"listSteps": [dictStep]}, {0: {
        "listOutputMtimes": [200], "dictUpstreamFiles": {S_UPSTREAM: {
            "iMtime": 100, "sSha256": "2" * 64}}}})
    assert ("bUpstreamModified" in dictStep["dictVerification"]) is bFlagged
