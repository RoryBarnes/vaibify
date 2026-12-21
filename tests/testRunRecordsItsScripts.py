"""A run vaibify performs records the script bytes it started from.

The record rides in the step's run statistics (``dictScriptHashes``)
and is the evidence that the step has run with a script the sign-off
never saw, so a run that leaves its outputs' timestamps untouched still
counts. Four properties keep it honest:

* the bytes are read BEFORE the first command, so an edit made while
  the step runs reads as a change, and the run says which scripts it
  found changed at its end;
* only a run that exits 0 records the scripts it ran;
* only the scripts of the sections the run executed are recorded: a
  plots-only run, or a step set to plot only, never vouches for a data
  script;
* the record is kept PER SCRIPT: a run leaves standing the entry of
  every script it did not execute, so a later plots-only run does not
  erase what an earlier full run recorded for the data script;
* a run that fails drops the entries of the scripts it was to execute
  and no others: it may have rewritten part of their outputs, so no
  earlier run still vouches for those;
* statistics written with no record at all (an interactive session,
  whose commands vaibify does not execute) keep the stored one;
* the attestation rerun records nothing, because its statistics
  describe a shadow copy.

The scripts are real files hashed by a double that answers as the
container's typed read does; the runner is driven with its command
executor replaced by one that edits a script mid-run.
"""

import asyncio
import hashlib
import os
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from vaibify.gui import pipelineRunner, scriptChangeEvidence
from vaibify.gui.pipelineRunner import S_RUN_MODE_RERUN, _fiExecuteAndRecord


S_CONTAINER = "container-id-not-a-name"
S_DATA_SCRIPT = "FitModel/fitModel.py"
S_PLOT_SCRIPT = "FitModel/plotFit.py"
BA_DATA_SOURCE = b"print('fit the model')\n"
BA_PLOT_SOURCE = b"print('plot the fit')\n"
BA_PLOT_EDITED = BA_PLOT_SOURCE + b"# edited while the step ran\n"


def _fsSha256(baContent):
    return hashlib.sha256(baContent).hexdigest()


class _HashingDocker(MagicMock):
    """Hashes real files under the repository root, as the typed read does."""

    def fdictHashContainerRepoPaths(self, sContainerId, sRoot, listRelPaths):
        dictAnswer = {}
        for sRelPath in listRelPaths:
            try:
                with open(os.path.join(sRoot, sRelPath), "rb") as fileIn:
                    dictAnswer[sRelPath] = {
                        "sSha256": _fsSha256(fileIn.read())}
            except FileNotFoundError:
                dictAnswer[sRelPath] = {"sSha256": None, "bMissing": True}
        return dictAnswer


@pytest.fixture
def sRepo(tmp_path):
    pathStep = tmp_path / "repo" / "FitModel"
    pathStep.mkdir(parents=True)
    (pathStep / "fitModel.py").write_bytes(BA_DATA_SOURCE)
    (pathStep / "plotFit.py").write_bytes(BA_PLOT_SOURCE)
    return str(tmp_path / "repo")


def _fdictStep(bPlotOnly=False):
    return {"sStepId": "fit-model", "sName": "FitModel",
            "sDirectory": "FitModel", "bPlotOnly": bPlotOnly,
            "saDataCommands": ["python fitModel.py"],
            "saPlotCommands": ["python plotFit.py"]}


def _fdictRunStep(sRepo, dictStep, sRunMode="full", iExitCode=0,
                  fnDuringRun=None):
    """Drive the runner once; return the run statistics it recorded."""
    async def ftRunCommands(*args, **kwargs):
        if fnDuringRun is not None:
            fnDuringRun()
        return (iExitCode, 1.0)

    async def fnDiscard(dictEvent):
        del dictEvent

    with patch.object(pipelineRunner, "ftRunStepCommands", ftRunCommands), \
            patch.object(pipelineRunner, "_fsetSnapshotDirectory",
                         AsyncMock(return_value=set())), \
            patch.object(pipelineRunner, "_fnEmitDiscoveredOutputs",
                         AsyncMock()), \
            patch.object(pipelineRunner, "_fdictRecordRemoteDataProvenance",
                         AsyncMock()), \
            patch("vaibify.gui.workflowManager.flistCleanStepScratchDirs",
                  MagicMock()):
        asyncio.run(_fiExecuteAndRecord(
            _HashingDocker(), S_CONTAINER, dictStep, 1, sRepo,
            {"sRepoRoot": sRepo}, fnDiscard, sRunMode=sRunMode))
    return dictStep["dictRunStats"]


def _fnEditPlotScript(sRepo):
    with open(os.path.join(sRepo, S_PLOT_SCRIPT), "wb") as fileOut:
        fileOut.write(BA_PLOT_EDITED)


@pytest.mark.falsification
def test_a_successful_run_records_the_bytes_its_scripts_started_from(sRepo):
    """The plot script is edited mid-run; the record holds what ran.

    Kills: the runner recording no scripts for a run.
    """
    dictRunStats = _fdictRunStep(
        sRepo, _fdictStep(), fnDuringRun=lambda: _fnEditPlotScript(sRepo))
    assert dictRunStats["iExitCode"] == 0
    assert dictRunStats["dictScriptHashes"] == {
        S_DATA_SCRIPT: _fsSha256(BA_DATA_SOURCE),
        S_PLOT_SCRIPT: _fsSha256(BA_PLOT_SOURCE)}
    assert dictRunStats["listScriptsChangedDuringRun"] == [S_PLOT_SCRIPT]


def test_a_run_that_changes_no_script_names_none(sRepo):
    dictRunStats = _fdictRunStep(sRepo, _fdictStep())
    assert dictRunStats["dictScriptHashes"] == {
        S_DATA_SCRIPT: _fsSha256(BA_DATA_SOURCE),
        S_PLOT_SCRIPT: _fsSha256(BA_PLOT_SOURCE)}
    assert "listScriptsChangedDuringRun" not in dictRunStats


@pytest.mark.falsification
def test_the_record_holds_the_bytes_at_the_start_never_those_at_the_end(
    sRepo,
):
    """Kills: recording the bytes found at the end as the bytes that ran."""
    dictAtStart = {S_PLOT_SCRIPT: _fsSha256(BA_PLOT_SOURCE)}
    _fnEditPlotScript(sRepo)
    dictRecord = asyncio.run(scriptChangeEvidence.fdictSettleRunScriptRecord(
        _HashingDocker(), S_CONTAINER, _fdictStep(), {"sRepoRoot": sRepo},
        "plotsOnly", dictAtStart, 0))
    assert dictRecord == {
        "dictScriptHashes": {S_PLOT_SCRIPT: _fsSha256(BA_PLOT_SOURCE)},
        "listScriptsChangedDuringRun": [S_PLOT_SCRIPT]}


@pytest.mark.falsification
def test_a_run_that_failed_records_no_scripts(sRepo):
    """Kills: a failed run vouching for the scripts it started from."""
    dictRunStats = _fdictRunStep(sRepo, _fdictStep(), iExitCode=3)
    assert dictRunStats["iExitCode"] == 3
    assert "dictScriptHashes" not in dictRunStats
    assert "listScriptsChangedDuringRun" not in dictRunStats


@pytest.mark.falsification
def test_a_run_records_only_the_scripts_of_the_sections_it_ran(sRepo):
    """Kills: a run that skipped the data section vouching for a data script."""
    dictPlotOnly = {S_PLOT_SCRIPT: _fsSha256(BA_PLOT_SOURCE)}
    assert _fdictRunStep(sRepo, _fdictStep(), sRunMode="plotsOnly")[
        "dictScriptHashes"] == dictPlotOnly
    assert _fdictRunStep(sRepo, _fdictStep(bPlotOnly=True))[
        "dictScriptHashes"] == dictPlotOnly
    assert _fdictRunStep(sRepo, _fdictStep(), sRunMode="dataOnly")[
        "dictScriptHashes"] == {S_DATA_SCRIPT: _fsSha256(BA_DATA_SOURCE)}


# ------------------------------------------- the record is per script


def _fdictBothRecorded():
    return {S_DATA_SCRIPT: _fsSha256(BA_DATA_SOURCE),
            S_PLOT_SCRIPT: _fsSha256(BA_PLOT_SOURCE)}


@pytest.mark.falsification
def test_a_later_run_keeps_the_entry_of_a_script_it_did_not_execute(sRepo):
    """A full run records both scripts; a plots-only run redraws and keeps both.

    Kills: a run replacing the whole record with the scripts it executed.
    """
    dictStep = _fdictStep()
    assert _fdictRunStep(sRepo, dictStep)[
        "dictScriptHashes"] == _fdictBothRecorded()
    _fnEditPlotScript(sRepo)
    dictRunStats = _fdictRunStep(sRepo, dictStep, sRunMode="plotsOnly")
    assert dictRunStats["dictScriptHashes"] == {
        S_DATA_SCRIPT: _fsSha256(BA_DATA_SOURCE),
        S_PLOT_SCRIPT: _fsSha256(BA_PLOT_EDITED)}


@pytest.mark.falsification
def test_a_failed_run_drops_its_own_scripts_entries_and_keeps_the_others(
    sRepo,
):
    """A plots-only run fails after a full run recorded both scripts.

    The failed run may have rewritten part of the figure, so the earlier
    run no longer vouches for the plot script; it never touched the data
    section, whose entry stands.

    Kills: a failed run leaving its own scripts' earlier entries standing.
    """
    dictStep = _fdictStep()
    _fdictRunStep(sRepo, dictStep)
    dictRunStats = _fdictRunStep(
        sRepo, dictStep, sRunMode="plotsOnly", iExitCode=3)
    assert dictRunStats["iExitCode"] == 3
    assert dictRunStats["dictScriptHashes"] == {
        S_DATA_SCRIPT: _fsSha256(BA_DATA_SOURCE)}


def test_the_changed_during_run_list_follows_each_script_separately(sRepo):
    """A data-only run leaves the plot script's mark; its own next run lifts it."""
    dictStep = _fdictStep()
    _fdictRunStep(sRepo, dictStep, fnDuringRun=lambda: _fnEditPlotScript(sRepo))
    dictRunStats = _fdictRunStep(sRepo, dictStep, sRunMode="dataOnly")
    assert dictRunStats["listScriptsChangedDuringRun"] == [S_PLOT_SCRIPT]
    dictRunStats = _fdictRunStep(sRepo, dictStep, sRunMode="plotsOnly")
    assert "listScriptsChangedDuringRun" not in dictRunStats
    assert dictRunStats["dictScriptHashes"][S_PLOT_SCRIPT] == _fsSha256(
        BA_PLOT_EDITED)


@pytest.mark.falsification
def test_statistics_written_with_no_record_keep_the_stored_one(sRepo):
    """An interactive session's statistics say nothing about scripts.

    vaibify does not execute an interactive step's commands, so that
    write passes no record; the one a run left must survive it.

    Kills: a statistics write that passes no record erasing the stored one.
    """
    from vaibify.gui.pipelineUtils import _fnRecordRunStats
    dictStep = _fdictStep()
    _fdictRunStep(sRepo, dictStep, fnDuringRun=lambda: _fnEditPlotScript(sRepo))
    _fnRecordRunStats(dictStep, 0.0, 0.0, iExitCode=0)
    assert dictStep["dictRunStats"]["dictScriptHashes"] == _fdictBothRecorded()
    assert dictStep["dictRunStats"]["listScriptsChangedDuringRun"] == [
        S_PLOT_SCRIPT]


@pytest.mark.falsification
def test_a_forced_run_of_every_step_clears_the_statistics_and_keeps_the_record(
    sRepo,
):
    """The forced run empties each step's statistics before it starts.

    A step it then skips, or a section it does not execute, would lose
    the only evidence that its script ran.

    Kills: the forced run's reset erasing each step's script record.
    """
    dictStep = _fdictStep()
    _fdictRunStep(sRepo, dictStep)
    dictWorkflow = {"listSteps": [dictStep]}
    with patch.object(pipelineRunner, "_fiRunWithLogging",
                      AsyncMock(return_value=0)):
        asyncio.run(pipelineRunner.fiRunAllSteps(
            _HashingDocker(), S_CONTAINER, dictWorkflow, "", sRepo,
            AsyncMock(), bForceRun=True))
    assert dictStep["dictRunStats"] == {
        "dictScriptHashes": _fdictBothRecorded()}


def test_the_attestation_rerun_records_nothing(sRepo):
    """Its statistics describe a shadow copy, never the project."""
    dictRunStats = _fdictRunStep(
        sRepo, _fdictStep(), sRunMode=S_RUN_MODE_RERUN)
    assert "dictScriptHashes" not in dictRunStats


def test_a_script_that_cannot_be_read_is_left_out_of_the_record(sRepo):
    """An absent entry proves nothing; the rest of the record stands."""
    os.remove(os.path.join(sRepo, S_PLOT_SCRIPT))
    dictRunStats = _fdictRunStep(sRepo, _fdictStep())
    assert dictRunStats["dictScriptHashes"] == {
        S_DATA_SCRIPT: _fsSha256(BA_DATA_SOURCE)}


def test_a_hash_that_raises_never_stops_the_run(sRepo):
    """A record never stops a run: the step still runs and reports."""
    class _FailingDocker(_HashingDocker):
        def fdictHashContainerRepoPaths(self, sContainerId, sRoot, listPaths):
            raise RuntimeError("the daemon went away")

    with patch.object(pipelineRunner, "_fsetSnapshotDirectory",
                      AsyncMock(return_value=set())), \
            patch.object(pipelineRunner, "_fnEmitDiscoveredOutputs",
                         AsyncMock()), \
            patch.object(pipelineRunner, "_fdictRecordRemoteDataProvenance",
                         AsyncMock()), \
            patch.object(pipelineRunner, "ftRunStepCommands",
                         AsyncMock(return_value=(0, 1.0))), \
            patch("vaibify.gui.workflowManager.flistCleanStepScratchDirs",
                  MagicMock()):
        dictStep = _fdictStep()
        iExitCode = asyncio.run(_fiExecuteAndRecord(
            _FailingDocker(), S_CONTAINER, dictStep, 1, sRepo,
            {"sRepoRoot": sRepo}, AsyncMock()))
    assert iExitCode == 0
    assert "dictScriptHashes" not in dictStep["dictRunStats"]
