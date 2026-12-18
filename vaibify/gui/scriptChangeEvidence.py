"""Whether a step's scripts are the ones its sign-off and its last run saw.

A sign-off attests a step's outputs, and it records beside them the
bytes of the scripts the step's commands name
(``dictUserVerifiedScriptHashes``), so a later poll can tell a script
that CHANGED from one whose timestamp merely moved. A run vaibify
performs records the script bytes it started from (``dictScriptHashes``
in the step's run statistics), so a changed script the step has since
run asks for no further run.

For a ``passed`` sign-off that holds a script record, each script the
step's commands name is judged by content:

* the recorded bytes: no claim, whatever its timestamp;
* a hash this poll did not measure: no claim -- only evidence of
  change counts;
* other bytes, which the last successful run vaibify performed started
  from: no claim, and the content rule on the outputs decides;
* other bytes, and evidence that the outputs were not made by them:
  the step awaits a re-run. The evidence is an output the script
  produces that is older than the script, or a run that found the
  script changed while it was running.

A sign-off with no script record is not judged here at all and keeps
the timestamp rule it always had. No poll writes a script record: one
is made when the researcher signs off, and replaced at the next
sign-off.
"""

import asyncio
import logging
import posixpath

from .commandUtilities import flistExtractScripts
from .fileIntegrity import _fsNormalizePath


__all__ = [
    "S_AWAITING_RERUN_KEY",
    "S_CHANGED_SINCE_SIGN_OFF_KEY",
    "S_EVIDENCE_CHANGED_DURING_RUN",
    "S_EVIDENCE_OUTPUT_OLDER",
    "S_RUN_SCRIPTS_CHANGED_KEY",
    "S_RUN_SCRIPT_HASHES_KEY",
    "S_SIGN_OFF_SCRIPT_HASHES_KEY",
    "fbSignOffRecordsScripts",
    "fdictBuildStatusEntry",
    "fdictCaptureSignOffScripts",
    "fdictHashScriptsOfRun",
    "fdictJudgeScriptsByStep",
    "fdictSettleRunScriptRecord",
    "fdictStepScriptsByKind",
    "flistRowsAwaitingRerun",
    "flistScriptPathsToHash",
    "fnCarrySignOffScriptRecord",
]

logger = logging.getLogger("vaibify")

S_SIGN_OFF_SCRIPT_HASHES_KEY = "dictUserVerifiedScriptHashes"
S_RUN_SCRIPT_HASHES_KEY = "dictScriptHashes"
S_RUN_SCRIPTS_CHANGED_KEY = "listScriptsChangedDuringRun"

# Keys a step's script-status entry carries when the content rule
# speaks: the Level 1 gate reads both, and both ride its cache key.
S_AWAITING_RERUN_KEY = "listScriptsAwaitingRerun"
S_CHANGED_SINCE_SIGN_OFF_KEY = "listScriptsChangedSinceSignOff"

S_EVIDENCE_OUTPUT_OLDER = "output-older-than-script"
S_EVIDENCE_CHANGED_DURING_RUN = "changed-during-run"

_T_KINDS = (
    ("data", "dataScript", "saOutputDataFiles"),
    ("plot", "plotScript", "saPlotFiles"),
)


# ---------------------------------------------------------------------------
# Which scripts a step has, and how they are hashed
# ---------------------------------------------------------------------------


def _fsScriptRepoRelative(sScriptPath, sRepoRoot):
    """Return a script's repo-relative path, or "" when it lies outside."""
    if not posixpath.isabs(sScriptPath):
        return posixpath.normpath(sScriptPath)
    sRoot = posixpath.normpath(sRepoRoot or "").rstrip("/")
    sNormal = posixpath.normpath(sScriptPath)
    if sRoot and sNormal.startswith(sRoot + "/"):
        return sNormal[len(sRoot) + 1:]
    return ""


def _flistRepoRelative(listScriptPaths, sRepoRoot):
    """Return the scripts inside the repository, repo-relative, in order."""
    listRelative = []
    for sScriptPath in listScriptPaths:
        sRelative = _fsScriptRepoRelative(sScriptPath, sRepoRoot)
        if sRelative and sRelative not in listRelative:
            listRelative.append(sRelative)
    return listRelative


def fdictStepScriptsByKind(dictWorkflow, dictStep):
    """Return a step's scripts by kind, repo-relative: ``{"data", "plot"}``.

    The set the script-status rows judge
    (``fdictHandleCollectScriptPathsByStep``), so "a script" is one set
    everywhere. A script outside the project repository is left out:
    nothing here can hash it.
    """
    from .fileStatusManager import (
        _T_DATA_SCRIPT_KEYS, _T_PLOT_SCRIPT_KEYS, _flistScriptPaths,
    )
    sDirectory = dictStep.get("sDirectory", "")
    sRepoRoot = (dictWorkflow or {}).get("sProjectRepoPath", "")
    return {
        "data": _flistRepoRelative(_flistScriptPaths(
            dictStep, sDirectory, _T_DATA_SCRIPT_KEYS), sRepoRoot),
        "plot": _flistRepoRelative(_flistScriptPaths(
            dictStep, sDirectory, _T_PLOT_SCRIPT_KEYS), sRepoRoot),
    }


def _fdictHashScripts(filesRepo, listRelPaths):
    """Return ``{path: sha256}`` for the scripts that could be hashed.

    A missing or unreadable script is left out: an absent entry proves
    nothing, and is never read as a change.
    """
    if not listRelPaths:
        return {}
    try:
        dictEntries = filesRepo.fdictHashFiles(list(listRelPaths)) or {}
    except (OSError, KeyError, ValueError):
        return {}
    return {
        sPath: dictEntries[sPath]["sSha256"] for sPath in listRelPaths
        if isinstance((dictEntries.get(sPath) or {}).get("sSha256"), str)
        and dictEntries[sPath]["sSha256"]}


# ---------------------------------------------------------------------------
# The sign-off's record
# ---------------------------------------------------------------------------


def fbSignOffRecordsScripts(dictVerification):
    """True when the step's sign-off recorded the bytes of its scripts."""
    return isinstance(
        (dictVerification or {}).get(S_SIGN_OFF_SCRIPT_HASHES_KEY), dict)


def fnCarrySignOffScriptRecord(dictStored, dictUpdate):
    """Keep the stored script record on an update; never take a client's.

    The request replaces the whole verification block, so a record the
    request omits would otherwise vanish and read as a sign-off made
    before scripts were recorded.
    """
    dictUpdate.pop(S_SIGN_OFF_SCRIPT_HASHES_KEY, None)
    if S_SIGN_OFF_SCRIPT_HASHES_KEY in dictStored:
        dictUpdate[S_SIGN_OFF_SCRIPT_HASHES_KEY] = dictStored[
            S_SIGN_OFF_SCRIPT_HASHES_KEY]


def fdictCaptureSignOffScripts(filesRepo, dictWorkflow, dictStep):
    """Return the script record a sign-off made NOW would hold.

    A script that cannot be hashed is left out and the sign-off
    proceeds: the record is evidence about the scripts, never what the
    researcher attested.
    """
    dictByKind = fdictStepScriptsByKind(dictWorkflow, dictStep)
    return _fdictHashScripts(
        filesRepo, dictByKind["data"] + dictByKind["plot"])


def flistScriptPathsToHash(dictWorkflow):
    """Return the scripts the poll must hash to judge recorded sign-offs.

    For each step whose sign-off recorded scripts: the recorded paths
    and the scripts its commands name now, so the content rule reads
    every one from the poll's single snapshot.
    """
    setPaths = set()
    for dictStep in (dictWorkflow or {}).get("listSteps", []) or []:
        if not isinstance(dictStep, dict):
            continue
        dictVerification = dictStep.get("dictVerification") or {}
        if not fbSignOffRecordsScripts(dictVerification):
            continue
        setPaths.update(dictVerification[S_SIGN_OFF_SCRIPT_HASHES_KEY])
        dictByKind = fdictStepScriptsByKind(dictWorkflow, dictStep)
        setPaths.update(dictByKind["data"] + dictByKind["plot"])
    return sorted(setPaths)


# ---------------------------------------------------------------------------
# The run's record
# ---------------------------------------------------------------------------


def _flistScriptsRunExecutes(dictStep, sRepoRoot, sRunMode):
    """Return the scripts of the sections this run mode executes.

    The data section runs unless the mode is plots-only or the step is
    set to plot only; the plot section runs unless the mode is
    data-only (``pipelineRunner.ftRunStepCommands``).
    """
    listCommands = []
    if sRunMode != "plotsOnly" and not dictStep.get("bPlotOnly", False):
        listCommands.extend(dictStep.get("saDataCommands", []) or [])
    if sRunMode != "dataOnly":
        listCommands.extend(dictStep.get("saPlotCommands", []) or [])
    sDirectory = dictStep.get("sDirectory", "")
    return _flistRepoRelative([
        _fsNormalizePath(sDirectory, sScript)
        for sScript in flistExtractScripts(listCommands)], sRepoRoot)


async def _fdictHashInProject(
    connectionDocker, sContainerId, sRepoRoot, listRelPaths,
):
    """Hash project scripts where they live; never stop a run doing so."""
    from vaibify.config.mutationAdmission import fnReRaiseControlPlaneRefusal
    from .determinismEnvironment import _ffilesOpenProjectRepoFiles
    if not sRepoRoot or not listRelPaths:
        return {}
    filesRepo = _ffilesOpenProjectRepoFiles(
        connectionDocker, sContainerId, sRepoRoot)
    try:
        return await asyncio.to_thread(
            _fdictHashScripts, filesRepo, listRelPaths)
    except Exception as error:  # noqa: BLE001 -- a record never stops a run
        fnReRaiseControlPlaneRefusal(error)
        logger.warning("run's script bytes not recorded: %s", error)
        return {}


async def fdictHashScriptsOfRun(
    connectionDocker, sContainerId, dictStep, dictVariables, sRunMode,
):
    """Return ``{path: sha256}`` of the scripts a run is about to execute.

    Taken before the first command, so an edit made while the step runs
    reads as a change. The attestation rerun records nothing: its
    statistics describe a shadow copy, never the project.
    """
    from .pipelineRunner import S_RUN_MODE_RERUN
    if sRunMode == S_RUN_MODE_RERUN:
        return {}
    sRepoRoot = (dictVariables or {}).get("sRepoRoot", "")
    return await _fdictHashInProject(
        connectionDocker, sContainerId, sRepoRoot,
        _flistScriptsRunExecutes(dictStep, sRepoRoot, sRunMode))


async def fdictSettleRunScriptRecord(
    connectionDocker, sContainerId, dictVariables, dictAtStart, iExitCode,
):
    """Return the run-statistics keys a finished run records, or ``{}``.

    Only a run that exited 0 records its scripts. A script whose bytes
    at the end differ from the bytes the run started from was edited
    while the step ran, so the outputs came from the earlier version.
    """
    if iExitCode != 0 or not dictAtStart:
        return {}
    dictAtEnd = await _fdictHashInProject(
        connectionDocker, sContainerId,
        (dictVariables or {}).get("sRepoRoot", ""), sorted(dictAtStart))
    listChanged = sorted(
        sPath for sPath, sSha256 in dictAtStart.items()
        if dictAtEnd.get(sPath) and dictAtEnd[sPath] != sSha256)
    dictRecord = {S_RUN_SCRIPT_HASHES_KEY: dict(dictAtStart)}
    if listChanged:
        dictRecord[S_RUN_SCRIPTS_CHANGED_KEY] = listChanged
    return dictRecord


# ---------------------------------------------------------------------------
# The poll's verdict
# ---------------------------------------------------------------------------


def _fiModifiedNanoseconds(dictHashEntry):
    """Return the mtime the snapshot measured for a file, or None."""
    listStatKey = (dictHashEntry or {}).get("listStatKey")
    if isinstance(listStatKey, (list, tuple)) and listStatKey:
        return listStatKey[0]
    return None


def _flistOutputsScriptProduces(dictWorkflow, dictStep, sOutputField):
    """Return the repo-relative outputs one kind of script produces.

    Data files for a data script, plot files for a plot script; when
    the step declares none of that kind, every output it declares.
    """
    from .fileStatusManager import fsStepFileRepoRelative
    listFiles = [sFile for sFile in dictStep.get(sOutputField, []) or []
                 if sFile]
    if not listFiles:
        listFiles = [
            sFile for sFile in (dictStep.get("saOutputDataFiles", []) or [])
            + (dictStep.get("saPlotFiles", []) or []) if sFile]
    return [fsStepFileRepoRelative(dictWorkflow, dictStep, sFile)
            for sFile in listFiles]


def _fbAnOutputPredatesScript(sScript, listOutputs, dictHashEntries):
    """True when a measured output is older than the measured script."""
    iScriptNanoseconds = _fiModifiedNanoseconds(dictHashEntries.get(sScript))
    if iScriptNanoseconds is None:
        return False
    return any(
        iOutputNanoseconds is not None
        and iOutputNanoseconds < iScriptNanoseconds
        for iOutputNanoseconds in (
            _fiModifiedNanoseconds(dictHashEntries.get(sOutput))
            for sOutput in listOutputs))


def _fsWhyScriptAwaitsRerun(
    sScript, sCurrentSha256, dictRunStats, listOutputs, dictHashEntries,
):
    """Return why the outputs were not made by these bytes, or ""."""
    bRunSucceeded = dictRunStats.get("iExitCode") == 0
    dictRunScripts = dictRunStats.get(S_RUN_SCRIPT_HASHES_KEY) or {}
    if bRunSucceeded and dictRunScripts.get(sScript) == sCurrentSha256:
        return ""
    if bRunSucceeded and sScript in (
            dictRunStats.get(S_RUN_SCRIPTS_CHANGED_KEY) or []):
        return S_EVIDENCE_CHANGED_DURING_RUN
    if _fbAnOutputPredatesScript(sScript, listOutputs, dictHashEntries):
        return S_EVIDENCE_OUTPUT_OLDER
    return ""


def _fdictJudgeOneStep(dictWorkflow, dictStep, dictHashEntries):
    """Return a step's verdict; None when its sign-off recorded no scripts."""
    dictVerification = dictStep.get("dictVerification") or {}
    if not fbSignOffRecordsScripts(dictVerification) or (
            dictVerification.get("sUser") not in ("passed", "stale")):
        return None
    dictRecorded = dictVerification[S_SIGN_OFF_SCRIPT_HASHES_KEY]
    dictByKind = fdictStepScriptsByKind(dictWorkflow, dictStep)
    listChanged, listAwaiting = [], []
    for sKind, sCategory, sOutputField in _T_KINDS:
        for sScript in dictByKind[sKind]:
            sCurrent = (dictHashEntries.get(sScript) or {}).get("sSha256")
            if not sCurrent or dictRecorded.get(sScript) == sCurrent:
                continue
            if sScript in dictRecorded:
                listChanged.append(sScript)
            sEvidence = _fsWhyScriptAwaitsRerun(
                sScript, sCurrent, dictStep.get("dictRunStats") or {},
                _flistOutputsScriptProduces(
                    dictWorkflow, dictStep, sOutputField), dictHashEntries)
            if sEvidence and dictVerification.get("sUser") == "passed":
                listAwaiting.append({
                    "sPath": sScript, "sCategory": sCategory,
                    "sEvidence": sEvidence})
    return {S_CHANGED_SINCE_SIGN_OFF_KEY: sorted(set(listChanged)),
            S_AWAITING_RERUN_KEY: listAwaiting}


def fdictJudgeScriptsByStep(dictWorkflow, filesPoll):
    """Return ``{iStepIndex: verdict}`` where a sign-off recorded scripts.

    Every hash and time is read from the poll's snapshot, so this costs
    no container read of its own. Anything that is not a snapshot
    answers nothing, and every script then reads unknown.
    """
    from . import hashStaleness
    dictHashEntries = hashStaleness.fdictHashEntriesOfSnapshot(filesPoll)
    dictResult = {}
    for iIndex, dictStep in enumerate(
            (dictWorkflow or {}).get("listSteps", []) or []):
        if not isinstance(dictStep, dict):
            continue
        dictVerdict = _fdictJudgeOneStep(
            dictWorkflow, dictStep, dictHashEntries)
        if dictVerdict is not None:
            dictResult[iIndex] = dictVerdict
    return dictResult


def flistRowsAwaitingRerun(dictVerdict):
    """Return the researcher-side rows for scripts that await a re-run."""
    return [
        {"sValidator": "user", "sCategory": dictScript["sCategory"],
         "sPath": dictScript["sPath"]}
        for dictScript in (dictVerdict or {}).get(S_AWAITING_RERUN_KEY, [])]


def fdictBuildStatusEntry(listStaleArtifacts, dictVerdict):
    """Return a step's script-status entry, with what the content rule found.

    The evidence keys are present only when they hold something, so a
    step the rule says nothing about keeps the entry it always had.
    """
    dictEntry = {
        "sStatus": "modified" if listStaleArtifacts else "unchanged",
        "listStaleArtifacts": listStaleArtifacts,
    }
    for sKey in (S_AWAITING_RERUN_KEY, S_CHANGED_SINCE_SIGN_OFF_KEY):
        if (dictVerdict or {}).get(sKey):
            dictEntry[sKey] = dictVerdict[sKey]
    return dictEntry
