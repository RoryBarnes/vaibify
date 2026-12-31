"""Whether a step's scripts are the ones its sign-off and its last run saw.

A sign-off attests a step's outputs, and it records beside them the
bytes of the scripts the step's commands name
(``dictUserVerifiedScriptHashes``), so a later poll can tell a script
that CHANGED from one whose timestamp merely moved. A run vaibify
performs records, per script, the bytes that script last ran from
(``dictScriptHashes`` in the step's run statistics), so a changed
script the step has since run asks for no further run.

For a ``passed`` sign-off that holds a script record, each script the
content rule can judge -- one the record holds, or one whose hash this
poll measured -- is judged by content:

* the recorded bytes: no claim, whatever its timestamp;
* a hash this poll did not measure: no claim -- only evidence of
  change counts;
* other bytes, which that script's last successful run under vaibify
  started from: no claim, and the content rule on the outputs decides;
* other bytes, and evidence that the outputs were not made by them:
  the step awaits a run. The evidence is a run that found the script
  changed while it was running, or an output OF THE SCRIPT'S OWN KIND
  that is older than the script. A figure never vouches for a data
  script, nor a data file for a plot script: a plots-only run redraws
  the one without running the other.
* other bytes, when the step declares no output of the script's kind:
  nothing but a run's own record can show it ran, so with no such
  record the step awaits a run from vaibify.

Every other script -- one outside the repository, or one neither
recorded nor hashed -- keeps the timestamp rule it always had, and so
does every script of a sign-off with no script record. No poll writes
a sign-off's script record: one is made when the researcher signs off,
and replaced at the next sign-off. Only a run writes the run's record;
a client's update never does (``pipelineUtils.fdictCarryRunScriptRecord``).
"""

import asyncio
import logging
import posixpath

from .commandUtilities import flistExtractScripts
from .fileIntegrity import _fsNormalizePath
from .pipelineUtils import T_RUN_SCRIPT_RECORD_KEYS


__all__ = [
    "S_AWAITING_RERUN_KEY",
    "S_CHANGED_SINCE_SIGN_OFF_KEY",
    "S_EVIDENCE_CHANGED_DURING_RUN",
    "S_EVIDENCE_NO_RUN_RECORD",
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
    "fsetScriptsJudgedByContent",
    "flistRowsAwaitingRerun",
    "flistScriptPathsToHash",
    "fnCarrySignOffScriptRecord",
]

logger = logging.getLogger("vaibify")

S_SIGN_OFF_SCRIPT_HASHES_KEY = "dictUserVerifiedScriptHashes"
S_RUN_SCRIPT_HASHES_KEY, S_RUN_SCRIPTS_CHANGED_KEY = T_RUN_SCRIPT_RECORD_KEYS

# Keys a step's script-status entry carries when the content rule
# speaks: the Level 1 gate reads both, and both ride its cache key.
S_AWAITING_RERUN_KEY = "listScriptsAwaitingRerun"
S_CHANGED_SINCE_SIGN_OFF_KEY = "listScriptsChangedSinceSignOff"

S_EVIDENCE_OUTPUT_OLDER = "output-older-than-script"
S_EVIDENCE_CHANGED_DURING_RUN = "changed-during-run"
S_EVIDENCE_NO_RUN_RECORD = "no-record-of-a-run"

# A verdict's own note of the scripts it judged, in the form the
# timestamp rule names them; never part of a status entry.
_S_JUDGED_SCRIPTS_KEY = "listJudgedScriptPaths"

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


def _fdictStepScriptPathsByKind(dictStep):
    """Return a step's scripts by kind, as the script-status rows name them.

    ``fdictHandleCollectScriptPathsByStep``'s own collection, so "a
    script" is one set everywhere.
    """
    from .fileStatusManager import (
        _T_DATA_SCRIPT_KEYS, _T_PLOT_SCRIPT_KEYS, _flistScriptPaths,
    )
    sDirectory = dictStep.get("sDirectory", "")
    return {
        "data": _flistScriptPaths(dictStep, sDirectory, _T_DATA_SCRIPT_KEYS),
        "plot": _flistScriptPaths(dictStep, sDirectory, _T_PLOT_SCRIPT_KEYS),
    }


def fdictStepScriptsByKind(dictWorkflow, dictStep):
    """Return a step's scripts by kind, repo-relative: ``{"data", "plot"}``.

    A script outside the project repository is left out: nothing here
    can hash it.
    """
    sRepoRoot = (dictWorkflow or {}).get("sProjectRepoPath", "")
    return {
        sKind: _flistRepoRelative(listPaths, sRepoRoot)
        for sKind, listPaths in _fdictStepScriptPathsByKind(dictStep).items()}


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
    data-only (``pipelineRunner.ftRunStepCommands``). The attestation
    rerun executes none of the PROJECT's scripts: it runs a shadow copy.
    """
    from .pipelineRunner import S_RUN_MODE_RERUN
    if sRunMode == S_RUN_MODE_RERUN:
        return []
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
    reads as a change.
    """
    sRepoRoot = (dictVariables or {}).get("sRepoRoot", "")
    return await _fdictHashInProject(
        connectionDocker, sContainerId, sRepoRoot,
        _flistScriptsRunExecutes(dictStep, sRepoRoot, sRunMode))


async def fdictSettleRunScriptRecord(
    connectionDocker, sContainerId, dictStep, dictVariables, sRunMode,
    dictAtStart, iExitCode,
):
    """Return the step's script record as this run leaves it.

    The record is kept PER SCRIPT. A script this run did not execute
    keeps the entry an earlier run gave it, so a plots-only run never
    erases what a full run recorded for the data script. A script this
    run executed gets the bytes the run started from when the run
    exited 0, and is listed as changed during the run when its bytes at
    the end differ: the outputs then came from the earlier version.

    A run that FAILED drops the entries of the scripts it was to
    execute. It may have rewritten some of their outputs before it
    failed, so an earlier run no longer vouches that the outputs on
    disk came from a completed run of the recorded bytes; and it cannot
    say which of its sections ran, so every script it was to execute
    is treated alike. Losing an entry can only ask for a run.
    """
    sRepoRoot = (dictVariables or {}).get("sRepoRoot", "")
    listExecuted = _flistScriptsRunExecutes(dictStep, sRepoRoot, sRunMode)
    dictPrior = dictStep.get("dictRunStats") or {}
    dictHashes = {
        sPath: sSha256 for sPath, sSha256 in (
            dictPrior.get(S_RUN_SCRIPT_HASHES_KEY) or {}).items()
        if sPath not in listExecuted}
    setChanged = {
        sPath for sPath in dictPrior.get(S_RUN_SCRIPTS_CHANGED_KEY) or []
        if sPath not in listExecuted}
    if iExitCode == 0 and dictAtStart:
        dictAtEnd = await _fdictHashInProject(
            connectionDocker, sContainerId, sRepoRoot, sorted(dictAtStart))
        dictHashes.update(dictAtStart)
        setChanged.update(
            sPath for sPath, sSha256 in dictAtStart.items()
            if dictAtEnd.get(sPath) and dictAtEnd[sPath] != sSha256)
    dictRecord = {S_RUN_SCRIPT_HASHES_KEY: dictHashes} if dictHashes else {}
    if setChanged:
        dictRecord[S_RUN_SCRIPTS_CHANGED_KEY] = sorted(setChanged)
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

    Data files for a data script, plot files for a plot script, and
    never the other kind: a run of one section rewrites its own
    outputs without running the other section's scripts.
    """
    from .fileStatusManager import fsStepFileRepoRelative
    return [fsStepFileRepoRelative(dictWorkflow, dictStep, sFile)
            for sFile in dictStep.get(sOutputField, []) or [] if sFile]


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
    """Return why the outputs were not made by these bytes, or "".

    The record holds, per script, the bytes its last successful run
    started from, whatever a later run of another section did. With no
    declared output of the script's kind, that record is the only
    evidence the script ran, and its absence is the verdict.
    """
    dictRunScripts = dictRunStats.get(S_RUN_SCRIPT_HASHES_KEY) or {}
    if dictRunScripts.get(sScript) == sCurrentSha256:
        return ""
    if sScript in (dictRunStats.get(S_RUN_SCRIPTS_CHANGED_KEY) or []):
        return S_EVIDENCE_CHANGED_DURING_RUN
    if not listOutputs:
        return S_EVIDENCE_NO_RUN_RECORD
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
    sRepoRoot = (dictWorkflow or {}).get("sProjectRepoPath", "")
    dictByKind = _fdictStepScriptPathsByKind(dictStep)
    listChanged, listAwaiting, listJudged = [], [], []
    for sKind, sCategory, sOutputField in _T_KINDS:
        for sScriptPath in dictByKind[sKind]:
            sScript = _fsScriptRepoRelative(sScriptPath, sRepoRoot)
            sCurrent = (dictHashEntries.get(sScript) or {}).get("sSha256")
            if not sScript or not (sScript in dictRecorded or sCurrent):
                continue
            listJudged.append(sScriptPath)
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
            S_AWAITING_RERUN_KEY: listAwaiting,
            _S_JUDGED_SCRIPTS_KEY: listJudged}


def fsetScriptsJudgedByContent(dictVerdict):
    """Return the scripts the content rule judged, as the rows name them.

    The timestamp rule skips exactly these. A script the record does not
    hold and this poll did not hash is judged by nothing here, so it
    keeps the timestamp rule: a script outside the repository must not
    stop being watched because the step was signed off again.
    """
    return set((dictVerdict or {}).get(_S_JUDGED_SCRIPTS_KEY) or [])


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
