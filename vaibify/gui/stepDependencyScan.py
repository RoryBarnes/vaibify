"""Scan each step's scripts for reads of other steps' declared outputs.

The scan is READ-ONLY: it fetches scripts (a typed read), finds load
calls, and matches each loaded file against the output declarations of
the steps before it. Its results are hub memory, filed by step id under
the workflow file they came from, and ride on each step as the
transient ``dictDependencyScan`` annotation (``dependencyFindings``
reads them for Level 1). Nothing is written into the project.

Each finding carries what it was found against -- the script's bytes
(SHA-256) and the upstream output declaration it matched -- and each
scan entry records every script it read (an absent one as "") and a
fingerprint of what it matched them against, so a later reader can tell
a scan, a clean one included, that still describes the files from one
that no longer does. A step whose scan raised is recorded FAILED with the
reason, which clears its findings: a failed scan says nothing about the
step, and keeping the old findings would let old data pass or fail it.

A script is filed under its path inside the PROJECT REPOSITORY, the
root the gate hashes it from, so the two always name one file. A command
that names a script outside the repository is recorded as such and the
script is not read: nothing rooted on the repository could check it.

A scan runs at connect, on request, and by itself when a poll sees that
a scanned script changed, or meets a step the scan on file has never
covered (``fdictRescanChangedSteps``): rescanning involves no judgment,
so it is not left to the researcher. Each scan of
one Project file is a FLIGHT with its own token. A result is stored only
while its token is still the newest for that file, so a scan abandoned
as too old, or overtaken by a later one, returns to find nothing left to
write. Tokens come from one counter for the life of the process: the
flight records are swept with their container's other caches, and a
record created again must never reissue a token still in the air.
Whether a scan is running is hub memory read back to the poll,
aged out when read: a scan that never returns cannot clear its own flag.
"""

import asyncio
import hashlib
import itertools
import logging
import posixpath
import time

from vaibify.reproducibility.dependencyFindings import (
    S_CAUSE_CHANGED,
    S_INPUTS_FINGERPRINT_KEY,
    S_OUTSIDE_SCRIPTS_KEY,
    S_SCAN_ANNOTATION_KEY,
    S_SCRIPT_HASHES_KEY,
    S_STATE_FAILED,
    S_STATE_SCANNED,
    flistScannedScriptPaths,
    fsScanInputsFingerprint,
)
from vaibify.reproducibility.manifestPaths import fsResolveStepPathToRepoPath

from .backgroundTasks import fnKeepTaskReferenced
from .pathContract import fsAbsToRepoRelative


__all__ = [
    "F_SCAN_ABANDONED_AFTER_SECONDS",
    "I_SECONDS_BETWEEN_AUTOMATIC_SCANS",
    "S_SCAN_FLIGHTS_KEY",
    "fbScanIsRunning",
    "fdictScanWorkflowDependencies",
    "fdictRescanChangedSteps",
    "fiOpenScanFlight",
    "flistScannedScriptPaths",
    "fnApplyScanToWorkflow",
    "fnScanAndStoreUnlessSuperseded",
    "fnScanAndLogRefusal",
    "fnStoreScanResults",
    "fdictCachedScanByStepId",
    "fdictDeriveIndexDependencies",
    "fnReapplyCachedScan",
    "fdictFailEveryStep",
]

logger = logging.getLogger("vaibify")

I_ERROR_TEXT_MAX_CHARACTERS = 300

# The hub-context key holding ``{sContainerId: {sProjectFile: flight}}``.
S_SCAN_FLIGHTS_KEY = "dictDependencyScanFlights"

# A storm guard, never a performance budget: it bounds a defect that
# leaves a step reading "changed" after a scan of it completed.
I_SECONDS_BETWEEN_AUTOMATIC_SCANS = 30

# Far longer than a scan of a large project takes. Past it a scan reads
# as not running and stops holding the place of the next one.
F_SCAN_ABANDONED_AFTER_SECONDS = 300.0


def _fsWorkflowCacheKey(dictWorkflow):
    from . import workflowManager
    return (dictWorkflow or {}).get(workflowManager.S_LOADED_FROM_KEY, "")


def _fbaFetchScriptBytes(connectionDocker, sContainerId, sAbsoluteScriptPath):
    """Read one script's bytes through the typed-read primitive."""
    return connectionDocker.fbaFetchFile(sContainerId, sAbsoluteScriptPath)


async def _ftReadScript(dictCtx, sContainerId, sAbsoluteScriptPath):
    """Return (text, sha256) of a script, or (None, '') when absent.

    Any other read failure propagates, so the step is recorded FAILED
    rather than scanned clean.
    """
    import asyncio
    try:
        baContent = await asyncio.to_thread(
            _fbaFetchScriptBytes, dictCtx["docker"], sContainerId,
            sAbsoluteScriptPath)
    except FileNotFoundError:
        return None, ""
    return (baContent.decode("utf-8", errors="replace"),
            hashlib.sha256(baContent).hexdigest())


def _fsMatchedOutputDeclaration(dictUpstreamStep, sScannedPath):
    """Return the upstream declaration whose stem the scanned file shares."""
    sStem = posixpath.splitext(posixpath.basename(sScannedPath))[0]
    for sDeclared in (list(dictUpstreamStep.get("saOutputDataFiles", []) or [])
                      + list(dictUpstreamStep.get("saPlotFiles", []) or [])):
        if posixpath.splitext(posixpath.basename(sDeclared))[0] == sStem:
            return sDeclared
    return ""


def _fsScriptPathInRepository(sScript, sScriptLocation, dictStep,
                              dictWorkflow):
    """Return the key a script is filed under, or "" outside the repository.

    The key is the script's path inside the project repository, taken
    from where the scan reads it, because the gate hashes it from that
    root. Relative to the directory the repository sits in, a script a
    command names by absolute path is one the gate can never find. A
    location that is not absolute (a workflow that names no repository,
    or a step with no directory of its own) cannot be placed against
    the repository, and keeps the step-relative key.
    """
    sRepoRoot = dictWorkflow.get("sProjectRepoPath", "") or ""
    if not sRepoRoot or not posixpath.isabs(sScriptLocation):
        return fsResolveStepPathToRepoPath(
            sScript, dictStep.get("sDirectory", "") or "")
    if not posixpath.normpath(sScriptLocation).startswith(
            posixpath.normpath(sRepoRoot).rstrip("/") + "/"):
        return ""
    return fsAbsToRepoRelative(sScriptLocation, sRepoRoot)


async def _flistScanOneCommand(dictCtx, sContainerId, dictWorkflow, iStep,
                               sCommand, dictSeen):
    """Return the findings one command's script yields; record what it saw.

    ``dictSeen`` gains the script's hash under its repository path, or
    the script's name when it lies outside the repository and so is
    not read.
    """
    from .commandUtilities import ftExtractScriptPathForLanguage
    from .dependencyScanner import flistScanForLoadCalls
    from .routes.scriptRoutes import (
        _fdictCrossReferenceFiles, _fsAbsoluteStepDirectory,
        _fsJoinStepPath, _fsResolveLanguage,
    )
    dictStep = dictWorkflow["listSteps"][iStep]
    sScript, sLanguage = ftExtractScriptPathForLanguage(sCommand)
    if not sScript:
        return []
    sScriptLocation = _fsJoinStepPath(
        _fsAbsoluteStepDirectory(dictStep, dictWorkflow), sScript)
    sScriptRepoPath = _fsScriptPathInRepository(
        sScript, sScriptLocation, dictStep, dictWorkflow)
    if not sScriptRepoPath:
        dictSeen[S_OUTSIDE_SCRIPTS_KEY].append(sScript)
        return []
    sText, sSha256 = await _ftReadScript(
        dictCtx, sContainerId, sScriptLocation)
    dictSeen[S_SCRIPT_HASHES_KEY][sScriptRepoPath] = sSha256
    if sText is None:
        return []
    sLanguage = _fsResolveLanguage(sLanguage, sScript, sCommand, sText)
    if sLanguage == "unknown":
        return []
    dictMatches = _fdictCrossReferenceFiles(
        flistScanForLoadCalls(sText, sLanguage), dictWorkflow, iStep)
    return [_fdictBuildFinding(dictWorkflow, dictMatch, sScriptRepoPath,
                               sSha256)
            for dictMatch in dictMatches.get("listSuggestions", [])]


def _fdictBuildFinding(dictWorkflow, dictMatch, sScriptRepoPath, sSha256):
    """Return one finding, keyed by the upstream step's id."""
    dictUpstream = dictWorkflow["listSteps"][dictMatch["iSourceStep"] - 1]
    return {
        "sUpstreamStepId": dictUpstream.get("sStepId", ""),
        "sMatchedOutput": _fsMatchedOutputDeclaration(
            dictUpstream, dictMatch.get("sFileName", "")),
        "sScannedPath": dictMatch.get("sFileName", ""),
        "sScriptPath": sScriptRepoPath,
        "sScriptSha256": sSha256,
        "iLineNumber": dictMatch.get("iLineNumber", 0),
        "sLoadFunction": dictMatch.get("sLoadFunction", ""),
    }


async def _fdictScanOneStep(dictCtx, sContainerId, dictWorkflow, iStep):
    """Return one step's scan entry: its findings, or why the scan failed."""
    from .routes.scriptRoutes import _flistCollectAllCommands
    from vaibify.config.mutationAdmission import fnReRaiseControlPlaneRefusal
    dictStep = dictWorkflow["listSteps"][iStep]
    sInputsFingerprint = fsScanInputsFingerprint(dictWorkflow, dictStep)
    dictSeen = {S_SCRIPT_HASHES_KEY: {}, S_OUTSIDE_SCRIPTS_KEY: []}
    try:
        listFindings = []
        for sCommand in _flistCollectAllCommands(dictStep):
            listFindings.extend(await _flistScanOneCommand(
                dictCtx, sContainerId, dictWorkflow, iStep, sCommand,
                dictSeen))
    except Exception as error:
        fnReRaiseControlPlaneRefusal(error)
        return {"sState": S_STATE_FAILED, "listFindings": [],
                "sError": str(error)[:I_ERROR_TEXT_MAX_CHARACTERS]}
    return _fdictScannedEntry(listFindings, dictSeen, sInputsFingerprint)


def _fdictScannedEntry(listFindings, dictSeen, sInputsFingerprint):
    """Return a completed scan's entry for one step.

    A step that names a script outside the repository keeps no finding:
    part of what it runs was never read, so what was found in the rest
    says nothing about the step.
    """
    listUsable = [dictFinding for dictFinding in listFindings
                  if dictFinding["sUpstreamStepId"]
                  and dictFinding["sMatchedOutput"]]
    dictEntry = {"sState": S_STATE_SCANNED, "listFindings": listUsable,
                 "sError": "",
                 S_SCRIPT_HASHES_KEY: dictSeen[S_SCRIPT_HASHES_KEY],
                 S_INPUTS_FINGERPRINT_KEY: sInputsFingerprint}
    if dictSeen[S_OUTSIDE_SCRIPTS_KEY]:
        dictEntry["listFindings"] = []
        dictEntry[S_OUTSIDE_SCRIPTS_KEY] = dictSeen[S_OUTSIDE_SCRIPTS_KEY]
    return dictEntry


def _fbStepIsInScope(dictStep, setStepIds):
    """True for a step with an id that the scan was asked to cover."""
    return (isinstance(dictStep, dict) and bool(dictStep.get("sStepId"))
            and (setStepIds is None or dictStep["sStepId"] in setStepIds))


async def fdictScanWorkflowDependencies(
    dictCtx, sContainerId, dictWorkflow, setStepIds=None,
):
    """Return ``{sStepId: scan entry}`` for every step that has an id.

    ``setStepIds`` narrows the scan to those steps; ``None`` scans all.
    """
    dictScanByStepId = {}
    for iStep, dictStep in enumerate(dictWorkflow.get("listSteps", []) or []):
        if _fbStepIsInScope(dictStep, setStepIds):
            dictScanByStepId[dictStep["sStepId"]] = await _fdictScanOneStep(
                dictCtx, sContainerId, dictWorkflow, iStep)
    return dictScanByStepId


def fdictFailEveryStep(dictWorkflow, sError, setStepIds=None):
    """Return a scan in which every covered step failed, for a scan that died."""
    return {dictStep["sStepId"]: {
        "sState": S_STATE_FAILED, "listFindings": [],
        "sError": str(sError)[:I_ERROR_TEXT_MAX_CHARACTERS]}
        for dictStep in dictWorkflow.get("listSteps", []) or []
        if _fbStepIsInScope(dictStep, setStepIds)}


def fnApplyScanToWorkflow(dictWorkflow, dictScanByStepId):
    """Annotate each step with its scan entry and its scanned upstream ids.

    ``saSourceCodeDeps`` holds step IDS, so reordering steps can never
    redraw an edge onto the wrong step.
    """
    for dictStep in dictWorkflow.get("listSteps", []) or []:
        if not isinstance(dictStep, dict):
            continue
        dictEntry = (dictScanByStepId or {}).get(dictStep.get("sStepId"))
        if dictEntry is None:
            dictStep.pop(S_SCAN_ANNOTATION_KEY, None)
            dictStep.pop("saSourceCodeDeps", None)
            continue
        dictStep[S_SCAN_ANNOTATION_KEY] = dictEntry
        dictStep["saSourceCodeDeps"] = sorted({
            dictFinding["sUpstreamStepId"]
            for dictFinding in dictEntry.get("listFindings", [])})


def fnStoreScanResults(dictCtx, sContainerId, dictWorkflow, dictScanByStepId):
    """File the scan under the workflow it read, and annotate that workflow."""
    dictCtx["sourceCodeDeps"].setdefault(sContainerId, {})[
        _fsWorkflowCacheKey(dictWorkflow)] = dictScanByStepId
    fnApplyScanToWorkflow(dictWorkflow, dictScanByStepId)


def fnReapplyCachedScan(dictCtx, sContainerId, dictWorkflow):
    """Re-annotate a freshly loaded workflow from the last scan of it.

    The annotation is transient, so a reload from disk drops it; without
    this, a reload made every step read "never scanned" until the next
    connect, and the Level 1 dependency check went quiet.
    """
    dictScan = fdictCachedScanByStepId(dictCtx, sContainerId, dictWorkflow)
    if dictScan is not None:
        fnApplyScanToWorkflow(dictWorkflow, dictScan)


def fdictCachedScanByStepId(dictCtx, sContainerId, dictWorkflow):
    """Return the last scan of THIS workflow, or None if not scanned."""
    dictByWorkflow = (dictCtx.get("sourceCodeDeps") or {}).get(
        sContainerId) or {}
    return dictByWorkflow.get(_fsWorkflowCacheKey(dictWorkflow))


def fdictDeriveIndexDependencies(dictWorkflow, dictScanByStepId):
    """Return ``{iUpstream: set(iDownstream)}`` at the CURRENT step order."""
    dictIndexById = {
        dictStep.get("sStepId"): iIndex for iIndex, dictStep in enumerate(
            dictWorkflow.get("listSteps", []) or [])
        if isinstance(dictStep, dict) and dictStep.get("sStepId")}
    dictDeps = {}
    for sStepId, dictEntry in (dictScanByStepId or {}).items():
        if sStepId not in dictIndexById:
            continue
        for dictFinding in dictEntry.get("listFindings", []):
            iUpstream = dictIndexById.get(dictFinding.get("sUpstreamStepId"))
            if iUpstream is not None:
                dictDeps.setdefault(iUpstream, set()).add(
                    dictIndexById[sStepId])
    return dictDeps


# ---------------------------------------------------------------------------
# Scan flights: one scan of one Project file at a time, newest token wins
# ---------------------------------------------------------------------------


# One counter for the life of the process, never one per flight record:
# a record evicted with its container's caches and created again would
# otherwise hand the next scan the token of one still in the air.
_ITER_FLIGHT_TOKENS = itertools.count(1)


def _ffReadMonotonicSeconds():
    """Return the monotonic clock's reading."""
    return time.monotonic()


def _fdictFlightOf(dictCtx, sContainerId, dictWorkflow):
    """Return this (container, Project file)'s flight record, creating it."""
    dictByContainer = dictCtx.setdefault(S_SCAN_FLIGHTS_KEY, {})
    return dictByContainer.setdefault(sContainerId, {}).setdefault(
        _fsWorkflowCacheKey(dictWorkflow), {
            "iToken": 0, "bRunning": False, "fStartedSeconds": 0.0,
            "fLastAutomaticSeconds": None})


def fiOpenScanFlight(dictCtx, sContainerId, dictWorkflow):
    """Start a flight for this Project file and return its token.

    A newer flight supersedes any still in the air: the older one keeps
    running, and finds on landing that its token is no longer current.
    """
    dictFlight = _fdictFlightOf(dictCtx, sContainerId, dictWorkflow)
    dictFlight["iToken"] = next(_ITER_FLIGHT_TOKENS)
    dictFlight["bRunning"] = True
    dictFlight["fStartedSeconds"] = _ffReadMonotonicSeconds()
    return dictFlight["iToken"]


def fbScanIsRunning(dictCtx, sContainerId, dictWorkflow):
    """True while a scan of this Project file is in flight and not abandoned."""
    dictFlight = _fdictFlightOf(dictCtx, sContainerId, dictWorkflow)
    if not dictFlight["bRunning"]:
        return False
    fElapsedSeconds = _ffReadMonotonicSeconds() - dictFlight["fStartedSeconds"]
    return fElapsedSeconds <= F_SCAN_ABANDONED_AFTER_SECONDS


def _fbFlightIsCurrent(dictCtx, sContainerId, dictWorkflow, iToken):
    """True when no later flight has started for this Project file."""
    return _fdictFlightOf(
        dictCtx, sContainerId, dictWorkflow)["iToken"] == iToken


def _fnCloseScanFlight(dictCtx, sContainerId, dictWorkflow, iToken):
    """Clear the running flag, unless a later flight now owns it."""
    if _fbFlightIsCurrent(dictCtx, sContainerId, dictWorkflow, iToken):
        _fdictFlightOf(dictCtx, sContainerId, dictWorkflow)["bRunning"] = False


def _fdictScanOnRecord(dictCtx, sContainerId, dictWorkflow):
    """Return the scan a partial result is merged onto.

    The cached scan of this Project file; failing that, the annotations
    the workflow itself carries.
    """
    dictCached = fdictCachedScanByStepId(dictCtx, sContainerId, dictWorkflow)
    if dictCached is not None:
        return dict(dictCached)
    return {dictStep["sStepId"]: dictStep[S_SCAN_ANNOTATION_KEY]
            for dictStep in dictWorkflow.get("listSteps", []) or []
            if isinstance(dictStep, dict) and dictStep.get("sStepId")
            and isinstance(dictStep.get(S_SCAN_ANNOTATION_KEY), dict)}


def _fnLandScan(dictCtx, sContainerId, dictWorkflow, dictScanByStepId,
                setStepIds):
    """File a finished scan and annotate the workflow now on screen.

    The workflow may have been reloaded while the scan ran, so the
    object the container holds NOW is annotated too, when it was loaded
    from the same Project file. Another project's is never touched.
    """
    dictMerged = dictScanByStepId
    if setStepIds is not None:
        dictMerged = _fdictScanOnRecord(dictCtx, sContainerId, dictWorkflow)
        dictMerged.update(dictScanByStepId)
    fnStoreScanResults(dictCtx, sContainerId, dictWorkflow, dictMerged)
    dictCurrent = (dictCtx.get("workflows") or {}).get(sContainerId)
    if (isinstance(dictCurrent, dict) and dictCurrent is not dictWorkflow
            and _fsWorkflowCacheKey(dictCurrent)
            == _fsWorkflowCacheKey(dictWorkflow)):
        fnApplyScanToWorkflow(dictCurrent, dictMerged)


async def fnScanAndStoreUnlessSuperseded(
    dictCtx, sContainerId, dictWorkflow, setStepIds=None, iToken=None,
):
    """Scan, then store the result unless a later scan has started.

    A scan that dies records every step it covered FAILED rather than
    keeping the previous findings: old findings would let old data pass
    or fail a step. A control-plane refusal is recorded the same way,
    in its own words, and then passed on to the caller.
    """
    from vaibify.config.mutationAdmission import fnReRaiseControlPlaneRefusal
    if iToken is None:
        iToken = fiOpenScanFlight(dictCtx, sContainerId, dictWorkflow)
    dictScan = None
    try:
        dictScan = await fdictScanWorkflowDependencies(
            dictCtx, sContainerId, dictWorkflow, setStepIds)
    except Exception as error:
        logger.warning("Source-code dep scan failed: %s", error)
        dictScan = fdictFailEveryStep(dictWorkflow, error, setStepIds)
        fnReRaiseControlPlaneRefusal(error)
    finally:
        try:
            if dictScan is not None and _fbFlightIsCurrent(
                    dictCtx, sContainerId, dictWorkflow, iToken):
                _fnLandScan(dictCtx, sContainerId, dictWorkflow, dictScan,
                            setStepIds)
        finally:
            _fnCloseScanFlight(dictCtx, sContainerId, dictWorkflow, iToken)


async def fnScanAndLogRefusal(
    dictCtx, sContainerId, dictWorkflow, setStepIds=None, iToken=None,
):
    """Scan and store, for a caller with no use for a refusal.

    A refused scan has already recorded each covered step FAILED with
    the refusal's own words, which is where the researcher reads it:
    a background task has nobody to raise it to, and the rescan route
    answers with those recorded states.
    """
    from vaibify.config.mutationAdmission import ControlPlaneRefusalError
    try:
        await fnScanAndStoreUnlessSuperseded(
            dictCtx, sContainerId, dictWorkflow, setStepIds, iToken)
    except ControlPlaneRefusalError as error:
        logger.warning("Dependency scan refused: %s", error)


# ---------------------------------------------------------------------------
# The automatic rescan a poll starts when a scanned script changed
# ---------------------------------------------------------------------------


def _fsetStepIdsWhoseScriptsChanged(dictWorkflow, listBlockers):
    """Return the ids of steps whose scan is not current BECAUSE of a change.

    Never a failed scan and never an unreadable script: nothing says a
    retry of either would answer differently, and retrying on every
    poll is a storm.
    """
    listSteps = dictWorkflow.get("listSteps", []) or []
    setStepIds = set()
    for dictBlocker in listBlockers or []:
        iStepIndex = dictBlocker.get("iStepIndex", -1)
        if dictBlocker.get("sDependencyCause") != S_CAUSE_CHANGED:
            continue
        if isinstance(iStepIndex, int) and 0 <= iStepIndex < len(listSteps):
            sStepId = (listSteps[iStepIndex] or {}).get("sStepId")
            if sStepId:
                setStepIds.add(sStepId)
    return setStepIds


def _fsetStepIdsNeverScanned(dictCtx, sContainerId, dictWorkflow):
    """Return the ids of steps the scan on file has never covered.

    A step added to an open project carries no annotation, so it makes
    no dependency claim and no blocker will ever name it. Asked only
    once a scan of this Project file has landed: until then the first
    scan is still to come and covers every step. Each step a scan
    covers is annotated, scanned or failed, so none is asked for twice.
    """
    if fdictCachedScanByStepId(dictCtx, sContainerId, dictWorkflow) is None:
        return set()
    return {dictStep["sStepId"]
            for dictStep in dictWorkflow.get("listSteps", []) or []
            if isinstance(dictStep, dict) and dictStep.get("sStepId")
            and not isinstance(dictStep.get(S_SCAN_ANNOTATION_KEY), dict)}


def _fbAutomaticScanMayStart(dictCtx, sContainerId, dictWorkflow):
    """True when no scan is in flight and the spacing since the last has passed."""
    if fbScanIsRunning(dictCtx, sContainerId, dictWorkflow):
        return False
    fLastSeconds = _fdictFlightOf(
        dictCtx, sContainerId, dictWorkflow)["fLastAutomaticSeconds"]
    return fLastSeconds is None or (
        _ffReadMonotonicSeconds() - fLastSeconds
        >= I_SECONDS_BETWEEN_AUTOMATIC_SCANS)


def _fnLaunchAutomaticScan(dictCtx, sContainerId, dictWorkflow, setStepIds):
    """Start a background rescan of the given steps, and note when."""
    try:
        loopRunning = asyncio.get_running_loop()
    except RuntimeError:
        logger.debug("No event loop for the automatic dependency rescan")
        return
    _fdictFlightOf(dictCtx, sContainerId, dictWorkflow)[
        "fLastAutomaticSeconds"] = _ffReadMonotonicSeconds()
    iToken = fiOpenScanFlight(dictCtx, sContainerId, dictWorkflow)
    fnKeepTaskReferenced(loopRunning.create_task(fnScanAndLogRefusal(
        dictCtx, sContainerId, dictWorkflow, setStepIds, iToken)))


def fdictRescanChangedSteps(dictCtx, sContainerId, dictWorkflow, listBlockers):
    """Rescan steps whose scripts changed; report whether a scan is running.

    Called once per poll with the Level 1 blockers that poll computed.
    A step the scan on file has never covered is rescanned with them.
    The poll awaits no container read here: the scan is a background
    task, and the answer is ``{"bDependencyScanRunning": bool}``, true
    only while a scan of this Project file is in flight.
    """
    setStepIds = _fsetStepIdsWhoseScriptsChanged(dictWorkflow, listBlockers)
    setStepIds |= _fsetStepIdsNeverScanned(dictCtx, sContainerId, dictWorkflow)
    if setStepIds and _fbAutomaticScanMayStart(
            dictCtx, sContainerId, dictWorkflow):
        _fnLaunchAutomaticScan(dictCtx, sContainerId, dictWorkflow, setStepIds)
    return {"bDependencyScanRunning": fbScanIsRunning(
        dictCtx, sContainerId, dictWorkflow)}
