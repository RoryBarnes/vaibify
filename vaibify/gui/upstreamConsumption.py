"""What a step's own run proves about the upstream bytes it consumed.

A poll sees an upstream file and a step's outputs side by side and
cannot tell whether one was built from the other: a file changed while
the step ran, or replaced by one with an older mtime, looks consumed
and was not. Only the run knows. It hashes the upstream files the step
reads before the step's commands and again after them, and records a
digest only where the two agree. A file that changed in between, or
that could not be read, is recorded as ``None``, which matches nothing.

The record belongs to ``dictRunStats`` and is written only by a run
that succeeded and rebuilt every output of the step. The reader is
``fileStatusManager.fbReconcileUpstreamFlags``.
"""

import asyncio
import logging

from vaibify.config.mutationAdmission import fnReRaiseControlPlaneRefusal
from .determinismEnvironment import _ffilesOpenProjectRepoFiles
from .fileStatusManager import (
    S_CONSUMED_UPSTREAM_DIGESTS_KEY, fdictUpstreamPathsByStep,
)
from .outputProvenance import fbSectionRan


__all__ = [
    "fbRunRebuildsEveryOutput",
    "fdictConfirmConsumedDigests",
    "fdictHashUpstreamFiles",
    "fnKeepLastRecord",
    "fnPrepareUpstreamPaths",
]

logger = logging.getLogger("vaibify")

S_UPSTREAM_PATHS_KEY = "__dictUpstreamPathsByStep"


def fnPrepareUpstreamPaths(dictWorkflow, dictVariables):
    """Fix, before any step runs, which upstream files each step reads."""
    dictVariables[S_UPSTREAM_PATHS_KEY] = fdictUpstreamPathsByStep(
        dictWorkflow, dictVariables)


def fbRunRebuildsEveryOutput(dictStep, sRunMode):
    """Return True when this run ran every command the step builds with.

    A plots-only run of a step that also computes data leaves the data
    built from whatever upstream it had before. A step with no command to
    build with rebuilds nothing.
    """
    from .pipelineRunner import S_RUN_MODE_RERUN
    bHasData = fbSectionRan(dictStep, "data")
    bHasPlot = fbSectionRan(dictStep, "plot")
    bRunsData = sRunMode == S_RUN_MODE_RERUN or (
        sRunMode != "plotsOnly" and not dictStep.get("bPlotOnly"))
    return (
        (bHasData or bHasPlot)
        and (bRunsData or not bHasData)
        and (sRunMode != "dataOnly" or not bHasPlot))


async def fdictHashUpstreamFiles(
    connectionDocker, sContainerId, dictVariables, iStepNumber,
):
    """Return ``{path: SHA-256 or None}`` for the upstream files a step reads.

    Never stops the run: files that could not be hashed answer ``None``.
    """
    listPaths = sorted((dictVariables.get(S_UPSTREAM_PATHS_KEY) or {}).get(
        iStepNumber - 1, {}))
    if not listPaths:
        return {}
    filesRepo = _ffilesOpenProjectRepoFiles(
        connectionDocker, sContainerId, dictVariables.get("sRepoRoot", ""))
    try:
        dictHashes = await asyncio.to_thread(
            filesRepo.fdictHashFiles, listPaths)
    except Exception as error:  # noqa: BLE001 -- a record never stops a run
        fnReRaiseControlPlaneRefusal(error)
        logger.warning(
            "upstream files of step %d not hashed: %s", iStepNumber, error)
        dictHashes = {}
    return {sPath: (dictHashes.get(sPath) or {}).get("sSha256")
            for sPath in listPaths}


def fdictConfirmConsumedDigests(dictBefore, dictAfter):
    """Keep each digest the step's commands left unchanged; else ``None``."""
    return {
        sPath: sSha256 if dictAfter.get(sPath) == sSha256 else None
        for sPath, sSha256 in dictBefore.items()}


def fnKeepLastRecord(dictStep, dictPriorStats):
    """Carry the step's last record over run stats that hold none.

    Only a successful run that rebuilt everything says what the step
    consumed. After any other run the last answer still stands, and
    losing it would hand the step to the clock, which cannot see an
    upstream file replaced by one with an older time. The stats are
    replaced, not changed, so the event a run already sent keeps only
    what that run found.
    """
    if S_CONSUMED_UPSTREAM_DIGESTS_KEY in (dictPriorStats or {}):
        dictStep["dictRunStats"] = {
            S_CONSUMED_UPSTREAM_DIGESTS_KEY: dictPriorStats[
                S_CONSUMED_UPSTREAM_DIGESTS_KEY],
            **(dictStep.get("dictRunStats") or {})}
