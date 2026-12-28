"""Finish a step rename that moved the marker but left its digests behind.

Until 2026-12-14 the step-rename cascade moved a step's verification
marker and rewrote its ``sDirectory`` but left every digest it recorded
on the old directory, and a rename made by hand did the same. Such a
marker names the step's live directory while recording its outputs under
a directory that no longer exists, so the poll judges each one missing,
calls it drift, and re-flags the step as modified on every poll -- an
acknowledge or a test run clears the flag and the next poll restores it.

The poll finishes those renames once, from evidence narrow enough that
only a marker a rename produced is ever touched, and through the same
moves the cascade now makes (``stepRename``). Moving a digest cannot
make a step read current that is not: the poll still judges the new
path's bytes against the digest the test run recorded.

The inference is pure; the apply re-reads each marker before writing it.
"""

import json
import logging
import posixpath

from .fileStatusManager import fsStepFileRepoRelative
from .stepRename import (
    flistMarkerRunRecords,
    fnMoveMarkerDigests,
    fnMoveVerificationPaths,
    fnWriteMarker,
    fsMarkerRelativePath,
)

__all__ = [
    "fbApplyUnfinishedRenames",
    "flistInferUnfinishedRenames",
]

logger = logging.getLogger("vaibify")


def flistInferUnfinishedRenames(dictWorkflow, dictMarkersByStep, dictHashEntries):
    """Return ``[(iStepIndex, sOldDirectory, sNewDirectory)]`` to finish.

    ``dictMarkersByStep`` is the poll's ``{iStepIndex: marker}`` and
    ``dictHashEntries`` its snapshot's ``{repo-relative path: entry}``.
    Pure: reads nothing and writes nothing. Runs on every poll, so the
    declared outputs are resolved only once some marker records a
    vanished path outside its step's directory.
    """
    listSteps = dictWorkflow.get("listSteps") or []
    setClaimedDirectories = None
    listRenames = []
    for iIndex, dictStep in enumerate(listSteps):
        dictMarker = (dictMarkersByStep or {}).get(iIndex)
        if not _fbMarkerRecordsAVanishedOutsider(
                dictStep, dictMarker, dictHashEntries):
            continue
        if setClaimedDirectories is None:
            setClaimedDirectories = _fsetClaimedDirectories(dictWorkflow)
        sOldDirectory = _fsInferOldDirectory(
            dictWorkflow, dictStep, dictMarker, dictHashEntries,
            setClaimedDirectories,
        )
        if sOldDirectory:
            listRenames.append(
                (iIndex, sOldDirectory, dictStep["sDirectory"].strip("/")))
    return listRenames


def _fbMarkerRecordsAVanishedOutsider(dictStep, dictMarker, dictHashEntries):
    """Return True when the marker records a gone output outside the step."""
    sLiveDirectory = _fsLiveDirectoryOfMarkedStep(dictStep, dictMarker)
    if not sLiveDirectory:
        return False
    return any(
        not sRecorded.startswith(sLiveDirectory + "/")
        and (dictHashEntries.get(sRecorded) or {}).get("bMissing")
        for sRecorded in _fsetRecordedOutputPaths(dictMarker)
    )


def _fsInferOldDirectory(
    dictWorkflow, dictStep, dictMarker, dictHashEntries, setClaimedDirectories,
):
    """Return the directory a moved step's marker still records, or ''.

    Every condition is required. The marker names the step's live
    directory. A recorded output sits under a SIBLING directory that
    nothing live claims, and the container found nothing there. The
    same path under the live directory is an output the step declares
    and the marker never recorded. Every recorded output that qualifies
    must point at one directory; two candidates infer nothing.
    """
    sLiveDirectory = _fsLiveDirectoryOfMarkedStep(dictStep, dictMarker)
    if not sLiveDirectory:
        return ""
    dictDeclaredByRest = _fdictDeclaredOutputsByRest(
        dictWorkflow, dictStep, sLiveDirectory)
    setRecorded = _fsetRecordedOutputPaths(dictMarker)
    setOldDirectories = set()
    for sRecorded in setRecorded:
        sCandidate, sRest = _ftSplitUnderSibling(sRecorded, sLiveDirectory)
        if (not sCandidate or sCandidate in setClaimedDirectories
                or sRest not in dictDeclaredByRest
                or dictDeclaredByRest[sRest] in setRecorded
                or not (dictHashEntries.get(sRecorded) or {}).get(
                    "bMissing")):
            continue
        setOldDirectories.add(sCandidate)
    if len(setOldDirectories) != 1:
        return ""
    return setOldDirectories.pop()


def _fsLiveDirectoryOfMarkedStep(dictStep, dictMarker):
    """Return the step's directory when its marker names exactly it, else ''."""
    if not isinstance(dictStep, dict) or not isinstance(dictMarker, dict):
        return ""
    if dictMarker.get("bMarkerUnreadable"):
        return ""
    sLiveDirectory = (dictStep.get("sDirectory") or "").strip("/")
    if not sLiveDirectory or "{" in sLiveDirectory:
        return ""
    if (dictMarker.get("sDirectory") or "").strip("/") != sLiveDirectory:
        return ""
    return sLiveDirectory


def _fsetClaimedDirectories(dictWorkflow):
    """Return every directory something live claims.

    A step's directory, the workflow's plot directory, and every
    directory a declared output lives in. A rename's old directory is
    none of these: the step that owned it has moved away from it.
    """
    listSteps = [
        dictStep for dictStep in dictWorkflow.get("listSteps") or []
        if isinstance(dictStep, dict)
    ]
    setClaimed = {
        (dictStep.get("sDirectory") or "").strip("/") for dictStep in listSteps
    }
    setClaimed.add((dictWorkflow.get("sPlotDirectory") or "Plot").strip("/"))
    for dictStep in listSteps:
        for sPath in _flistDeclaredOutputPaths(dictWorkflow, dictStep):
            listParts = sPath.split("/")[:-1]
            setClaimed.update(
                "/".join(listParts[:iDepth])
                for iDepth in range(1, len(listParts) + 1))
    return setClaimed


def _flistDeclaredOutputPaths(dictWorkflow, dictStep):
    """Return a step's declared data and plot outputs as repo paths."""
    return [
        fsStepFileRepoRelative(dictWorkflow, dictStep, sFile)
        for sFile in (dictStep.get("saOutputDataFiles") or []) + (
            dictStep.get("saPlotFiles") or [])
        if sFile
    ]


def _fdictDeclaredOutputsByRest(dictWorkflow, dictStep, sLiveDirectory):
    """Return ``{path below the directory: repo path}`` of declared outputs."""
    sPrefix = sLiveDirectory + "/"
    return {
        sPath[len(sPrefix):]: sPath
        for sPath in _flistDeclaredOutputPaths(dictWorkflow, dictStep)
        if sPath.startswith(sPrefix)
    }


def _fsetRecordedOutputPaths(dictMarker):
    """Return every output path any of the marker's runs recorded."""
    setPaths = set()
    for dictRecord in flistMarkerRunRecords(dictMarker):
        if isinstance(dictRecord.get("dictOutputHashes"), dict):
            setPaths.update(dictRecord["dictOutputHashes"])
    return setPaths


def _ftSplitUnderSibling(sRecordedPath, sLiveDirectory):
    """Split a path under a sibling of the live directory; ('', '') otherwise."""
    iDepth = len(sLiveDirectory.split("/"))
    listParts = sRecordedPath.split("/")
    if len(listParts) <= iDepth:
        return "", ""
    sCandidate = "/".join(listParts[:iDepth])
    if sCandidate == sLiveDirectory or posixpath.dirname(
            sCandidate) != posixpath.dirname(sLiveDirectory):
        return "", ""
    return sCandidate, "/".join(listParts[iDepth:])


def fbApplyUnfinishedRenames(
    filesRepo, dictWorkflow, dictMarkersByStep, dictHashEntries,
    sWorkflowPath, listRenames,
):
    """Finish each inferred rename; True when any step changed.

    Each marker is re-read from disk and judged again, so one a test run
    rewrote since the poll read it is left alone; then its digests move,
    it is written back, the poll's copy is replaced, and every step's
    verification records move with it. The caller persists the workflow.
    """
    bChanged = False
    for iIndex, sOldDirectory, sNewDirectory in listRenames:
        sReadPath = dictMarkersByStep[iIndex].get("sMarkerPath", "")
        dictMarker = _fdictFinishMarkerOnDisk(
            filesRepo, dictWorkflow, dictHashEntries,
            _fsMarkerPathThePollRead(sWorkflowPath, sNewDirectory, sReadPath),
            (iIndex, sOldDirectory, sNewDirectory),
        )
        if dictMarker is None:
            continue
        if sReadPath:
            dictMarker["sMarkerPath"] = sReadPath
        dictMarkersByStep[iIndex] = dictMarker
        fnMoveVerificationPaths(dictWorkflow, sOldDirectory, sNewDirectory)
        logger.info(
            "Finished an earlier rename of step %d: moved its recorded "
            "paths from '%s' to '%s'", iIndex, sOldDirectory, sNewDirectory,
        )
        bChanged = True
    return bChanged


def _fsMarkerPathThePollRead(sWorkflowPath, sDirectory, sReadPath):
    """Return, repo-relative, the marker file the poll took for this step.

    A marker an older version wrote keeps its former filename until the
    step's tests run again, so the current filename can name no file.
    """
    sCurrentPath = fsMarkerRelativePath(sWorkflowPath, sDirectory)
    return posixpath.join(
        posixpath.dirname(sCurrentPath),
        posixpath.basename(sReadPath or sCurrentPath),
    )


def _fdictFinishMarkerOnDisk(
    filesRepo, dictWorkflow, dictHashEntries, sMarkerPath, tRename,
):
    """Move one marker's digests on disk; return it, or None if it changed."""
    iIndex, sOldDirectory, sNewDirectory = tRename
    try:
        dictMarker = json.loads(filesRepo.fsReadText(sMarkerPath))
    except (OSError, ValueError) as error:
        logger.warning(
            "Could not re-read marker '%s' to finish a rename: %s",
            sMarkerPath, error,
        )
        return None
    if flistInferUnfinishedRenames(
        dictWorkflow, {iIndex: dictMarker}, dictHashEntries,
    ) != [tRename]:
        return None
    fnMoveMarkerDigests(dictMarker, sOldDirectory, sNewDirectory)
    try:
        fnWriteMarker(filesRepo, sMarkerPath, dictMarker)
    except OSError as error:
        logger.warning(
            "Could not write marker '%s' to finish a rename: %s",
            sMarkerPath, error,
        )
        return None
    return dictMarker
