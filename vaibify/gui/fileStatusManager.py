"""File-status polling, modification tracking, and step invalidation.

Verification State Machine
--------------------------
Each step carries a ``dictVerification`` with orthogonal state fields:

**Execution verification** (set by test runner / pipeline):
- ``sUnitTest``:      untested | passed | failed | unnecessary
- ``sIntegrity``:     untested | passed | failed | unnecessary
- ``sQualitative``:   untested | passed | failed | unnecessary
- ``sQuantitative``:  untested | passed | failed | unnecessary

``unnecessary`` is the derivation-hook value for a field with nothing
to run AND an answer for that: a category with no commands that states
a reason it does not apply, or belongs to a step that need not answer
(interactive, or declaring no output data file), and the aggregate of
a step with no test command at all. A category with no commands and no
reason on a step that must answer is ``untested``, and the Level 1
gate reads its answer from ``dictTests``, never from this word
(``stepPredicates.fsTestCategoryAnswer``; researcher ruling,
2026-12-27). Where it stands, invalidation skips it and
marker-application leaves it sticky.

**User verification** (set by researcher clicking UI badge):
- ``sUser``:          untested | passed | failed | stale
- ``dictUserVerifiedHashes``: the SHA-256 of every file the sign-off
  covers -- the declared plots, or, for a step with none, the declared
  data outputs -- recorded server-side at sign-off; absent for a
  sign-off made before baselines existed
- ``dictUserVerifiedScriptHashes``: the SHA-256 of each script the
  step's commands name, recorded at the same sign-off as evidence, not
  as something attested; a script it holds, or one the poll hashed,
  is judged by its bytes (``scriptChangeEvidence``), any other by time

**Plot standards** (set by standardize-plots endpoint):
- ``sPlotStandards``: passed | stale

**Invalidation metadata** (set by polling, cleared on acknowledge):
- ``listModifiedFiles``:  list of changed output paths
- ``bUpstreamModified``:  True when an upstream step's outputs changed

**Timestamps** (set by UI / polling):
- ``sLastUserUpdate``:  UTC timestamp when user last set sUser
- ``sLastDepsCheck``:   UTC timestamp when dependencies last passed

State Transitions
~~~~~~~~~~~~~~~~~
A step runs data, then plots, then tests. Outputs are judged by
content: a byte-identical file with a newer mtime changes nothing.

- Step executes      -> sUser is left to the content rule below, for
                        every run, whoever dispatched it
- Data file changes  -> sUnitTest, sIntegrity, sQualitative, sQuantitative
                        are no longer current ("untested"); for a step
                        with no plots the sign-off becomes "stale" too,
                        because its sign-off holds the data bytes
- Plot file changes  -> sUser becomes "stale" (the attested hashes are
                        kept as evidence), AND the step's tests are no
                        longer current: a plot is a declared output
- Upstream changes   -> same resets as data file changes, plus bUpstreamModified = True,
                        judged by the bytes of the upstream files the step
                        names by token against the ones it consumed
- Tests pass/fail    -> sUnitTest, sIntegrity, sQualitative, sQuantitative updated
- User clicks verify -> sUser cycles: untested -> passed -> failed -> untested;
                        a sign-off records the bytes of every file it
                        covers (plots, or a plot-less step's data)
"""

import logging
import posixpath

from ..docker.dockerConnection import fbErrorMeansContainerUnreachable
from ..reproducibility.stepPredicates import (
    fbSignOffCoversDataFiles,
    fbStepTestsPassing,
    fbStepTimingClean,
    fbStepUserApproved,
)


_LIST_CATEGORY_KEYS = (
    ("dictIntegrity", "sIntegrity"),
    ("dictQualitative", "sQualitative"),
    ("dictQuantitative", "sQuantitative"),
)

__all__ = [
    "fdictCollectOutputPathsByStep",
    "fdictContentVouchedPathsByStep",
    "fdictUpstreamEvidenceByEdge",
    "S_CONSUMED_UPSTREAM_DIGESTS_KEY",
    "fdictWithSignedOffPlots",
    "fdictMatchedPathsByStep",
    "fdictOutputMtimesByStep",
    "flistStepSignedOffFilesRepoRelative",
    "ftCaptureSignOffHashes",
    "S_USER_VERIFIED_HASHES_KEY",
    "fsStepFileRepoRelative",
    "fdictCollectInputPathsByStep",
    "fdictHandleCollectScriptPathsByStep",
    "fdictHandleCollectMarkerPathsByStep",
    "fsMarkerNameFromStepDirectory",
    "fsWorkflowSlugFromPath",
    "fbDropContentVouchedModifications",
    "fbReconcileUpstreamFlags",
    "fbReconcileUserVerificationTimestamps",
    "fbStepTestsPassing",
    "fbStepTimingClean",
    "fbStepUserApproved",
    "flistStepRemoteFiles",
    "fbMaybeAutoArchive",
]

def fsMarkerNameFromStepDirectory(sStepDirectory):
    """Return the marker filename for a step directory."""
    return sStepDirectory.strip("/").replace("/", "_") + ".json"


def fsWorkflowSlugFromPath(sWorkflowPath):
    """Return the marker-namespace slug for a workflow JSON path.

    Two workflows in the same project repo namespace their markers by
    workflow JSON basename so they don't clobber each other when steps
    share an ``sDirectory``. Returns an empty string when the path is
    missing — callers treat that as a no-marker state.
    """
    if not sWorkflowPath:
        return ""
    sBase = posixpath.basename(sWorkflowPath)
    if sBase.endswith(".json"):
        sBase = sBase[:-5]
    return sBase


def fdictHandleCollectMarkerPathsByStep(
    dictWorkflow, sProjectRepoPath, sWorkflowPath,
):
    """Return {iStepIndex: sMarkerPath} for each step with a directory.

    Markers live under
    ``<sProjectRepoPath>/.vaibify/test_markers/<workflowSlug>/`` so
    workflows in the same project repo never clobber each other.
    ``sWorkflowPath`` is the workflow JSON's container path (e.g.
    ``dictWorkflow['sPath']``) — its basename minus ``.json`` is the
    namespace slug. An empty ``sProjectRepoPath`` or empty
    ``sWorkflowPath`` yields an empty map; the caller surfaces the
    no-workflow state explicitly rather than falling back silently.
    """
    dictResult = {}
    sSlug = fsWorkflowSlugFromPath(sWorkflowPath)
    if not sProjectRepoPath or not sSlug:
        return dictResult
    sMarkerDir = posixpath.join(
        sProjectRepoPath, ".vaibify", "test_markers", sSlug,
    )
    for iIndex, dictStep in enumerate(
        dictWorkflow.get("listSteps", [])
    ):
        sStepDirectory = dictStep.get("sDirectory", "")
        if not sStepDirectory:
            continue
        sMarkerName = fsMarkerNameFromStepDirectory(sStepDirectory)
        dictResult[iIndex] = posixpath.join(sMarkerDir, sMarkerName)
    return dictResult

from . import pipelineState
from . import scriptChangeEvidence
from . import workflowManager
from .commandUtilities import flistExtractScripts
from .fileIntegrity import _fsNormalizePath
from .pathContract import flistNormalizeModifiedFiles


_T_DATA_SCRIPT_KEYS = ("saDataCommands", "saSetupCommands", "saCommands")
_T_PLOT_SCRIPT_KEYS = ("saPlotCommands",)


def fdictHandleCollectScriptPathsByStep(dictWorkflow):
    """Return {iStepIndex: {"data": [paths...], "plot": [paths...]}}."""
    dictResult = {}
    for iIndex, dictStep in enumerate(
        dictWorkflow.get("listSteps", [])
    ):
        sDir = dictStep.get("sDirectory", "")
        dictResult[iIndex] = {
            "data": _flistScriptPaths(dictStep, sDir, _T_DATA_SCRIPT_KEYS),
            "plot": _flistScriptPaths(dictStep, sDir, _T_PLOT_SCRIPT_KEYS),
        }
    return dictResult


def _flistScriptPaths(dictStep, sDirectory, tKeys):
    """Return normalized script paths for a subset of command categories."""
    listPaths = []
    setAdded = set()
    for sKey in tKeys:
        for sScript in flistExtractScripts(dictStep.get(sKey, [])):
            sPath = _fsNormalizePath(sDirectory, sScript)
            if sPath not in setAdded:
                listPaths.append(sPath)
                setAdded.add(sPath)
    return listPaths

logger = logging.getLogger("vaibify")


def _fnClearStepModificationState(dictWorkflow, iStepIndex):
    """Clear modification flags from a step's verification."""
    listSteps = dictWorkflow.get("listSteps", [])
    if iStepIndex < 0 or iStepIndex >= len(listSteps):
        return
    dictVerify = listSteps[iStepIndex].get("dictVerification", {})
    dictVerify.pop("listModifiedFiles", None)
    dictVerify.pop("bOutputModified", None)


def _fnUpdateModTimeBaseline(
    dictCtx, sContainerId, dictModTimes, dictWorkflow=None,
):
    """Update stored mtimes so the next poll doesn't re-flag files.

    The baseline is per container, and a container can host several
    projects, so it records which project's files it measured. A
    baseline measured for one project is no baseline for another: every
    file of the second is absent from it, and absent reads as changed.
    """
    if "dictPreviousModTimes" not in dictCtx:
        dictCtx["dictPreviousModTimes"] = {}
    dictCtx["dictPreviousModTimes"][sContainerId] = dict(dictModTimes)
    dictCtx.setdefault("dictPreviousModTimeProjects", {})[sContainerId] = (
        _fsBaselineOwnerOfWorkflow(dictWorkflow)
    )


def _fsBaselineOwnerOfWorkflow(dictWorkflow):
    """Return the file a workflow was loaded from, or "" if unknown."""
    return (dictWorkflow or {}).get(workflowManager.S_LOADED_FROM_KEY, "")


def _fdictBaselineForWorkflow(dictCtx, sContainerId, dictWorkflow):
    """Return the stored mtimes when they were measured for this workflow."""
    dictOwners = dictCtx.get("dictPreviousModTimeProjects", {})
    if dictOwners.get(sContainerId, "") != _fsBaselineOwnerOfWorkflow(
        dictWorkflow,
    ):
        return {}
    return dictCtx.get("dictPreviousModTimes", {}).get(sContainerId, {})


def _fnMergeIntoModTimeBaseline(
    dictCtx, sContainerId, dictModTimes, dictWorkflow,
):
    """Overlay freshly measured mtimes on this workflow's poll baseline.

    A partial measurement (an acknowledged step's outputs) must not
    REPLACE the baseline: the poll's baseline also holds inputs,
    scripts and markers, and a path missing from it reads as changed,
    so every declared input of the project was reported modified on
    the next poll. With no baseline for this workflow nothing is
    written; the next poll measures everything and compares nothing.
    """
    dictBaseline = _fdictBaselineForWorkflow(
        dictCtx, sContainerId, dictWorkflow,
    )
    if not dictBaseline:
        return
    dictMerged = dict(dictBaseline)
    dictMerged.update(dictModTimes)
    _fnUpdateModTimeBaseline(dictCtx, sContainerId, dictMerged, dictWorkflow)


def _fdictBuildFileStatusVars(dictWorkflow):
    """Build variable dict for file path resolution."""
    return {
        "sPlotDirectory": dictWorkflow.get("sPlotDirectory", "Plot"),
        "sFigureType": dictWorkflow.get("sFigureType", "pdf"),
        "sRepoRoot": dictWorkflow.get("sProjectRepoPath", ""),
    }


def _fsResolveStepFilePath(sFile, sStepDir, dictVars):
    """Resolve a step-output file to an absolute container path."""
    sResolved = workflowManager.fsResolveVariables(sFile, dictVars)
    if posixpath.isabs(sResolved):
        return sResolved
    if sStepDir:
        sResolved = posixpath.join(sStepDir, sResolved)
    if posixpath.isabs(sResolved):
        return sResolved
    sRepoRoot = (dictVars or {}).get("sRepoRoot", "")
    if sRepoRoot:
        sResolved = posixpath.join(sRepoRoot, sResolved)
    return sResolved


def fdictCollectOutputPathsByStep(dictWorkflow, dictVars=None):
    """Return {iStepIndex: [resolved_paths]} for each step."""
    dictResult = {}
    if dictVars is None:
        dictVars = _fdictBuildFileStatusVars(dictWorkflow)
    for iIndex, dictStep in enumerate(
        dictWorkflow.get("listSteps", [])
    ):
        dictResult[iIndex] = _flistResolveStepPaths(
            dictStep, dictVars,
        )
    return dictResult


def _flistResolveStepPaths(dictStep, dictGlobalVars):
    """Return resolved output paths for a single step."""
    sStepDir = dictStep.get("sDirectory", "")
    listPaths = []
    for sFile in (dictStep.get("saOutputDataFiles", [])
                  + dictStep.get("saPlotFiles", [])):
        listPaths.append(_fsResolveStepFilePath(
            sFile, sStepDir, dictGlobalVars,
        ))
    return listPaths


def _flistCollectOutputPaths(dictWorkflow, dictVars=None):
    """Collect all resolved output file paths from the workflow."""
    dictByStep = fdictCollectOutputPathsByStep(dictWorkflow, dictVars)
    listPaths = []
    for iIndex in sorted(dictByStep.keys()):
        listPaths.extend(dictByStep[iIndex])
    return listPaths


def _flistResolvePlotPaths(dictStep, dictVars):
    """Return list of (resolved_path, basename) for step plot files."""
    sStepDir = dictStep.get("sDirectory", "")
    listResult = []
    for sFile in dictStep.get("saPlotFiles", []):
        sResolved = _fsResolveStepFilePath(sFile, sStepDir, dictVars)
        sBasename = posixpath.basename(sResolved)
        listResult.append((sResolved, sBasename))
    return listResult


def _fbPipelineIsRunning(dictCtx, sContainerId):
    """Return True if the open project's pipeline is currently running.

    Per PROJECT: another project's run in the same container does not
    touch this project's files. A question about the whole container
    -- may it be released, may the hub exit -- is
    ``pipelineState.fbContainerHasLiveRun``.

    Raw read — does not reconcile a vanished runner. Async callers
    must resolve liveness via ``pipelineState.fdictReadReconciledState``
    and pass the resulting boolean down through
    ``_fdictDetectAndInvalidate``; this helper survives as the sync
    fallback for code paths (and tests) that don't have an event loop
    on hand.
    """
    dictState = pipelineState.fdictReadState(
        dictCtx["docker"], sContainerId,
        pipelineState.fsResolveRunStateProjectRepoPath(
            dictCtx, sContainerId,
        ) or "",
    )
    if dictState is None:
        return False
    return dictState.get("bRunning", False)


def _fdictComputeMaxMtimeByStep(dictPathsByStep, dictModTimes):
    """Return {stepIndex: maxMtimeString} for steps with output files."""
    dictResult = {}
    for iIndex, listPaths in dictPathsByStep.items():
        listMtimes = [
            int(dictModTimes[sPath])
            for sPath in listPaths if sPath in dictModTimes
        ]
        if listMtimes:
            dictResult[str(iIndex)] = str(max(listMtimes))
    return dictResult


def _fdictComputeMaxPlotMtimeByStep(dictWorkflow, dictModTimes,
                                     dictVars=None):
    """Return {stepIndex: maxPlotMtimeString} using only plot files."""
    if dictVars is None:
        dictVars = _fdictBuildFileStatusVars(dictWorkflow)
    dictResult = {}
    for iIndex, dictStep in enumerate(
        dictWorkflow.get("listSteps", [])
    ):
        listPlotTuples = _flistResolvePlotPaths(dictStep, dictVars)
        listMtimes = [
            int(dictModTimes[sPath])
            for sPath, _ in listPlotTuples if sPath in dictModTimes
        ]
        if listMtimes:
            dictResult[str(iIndex)] = str(max(listMtimes))
    return dictResult


def _fdictComputeMaxDataMtimeByStep(dictWorkflow, dictModTimes,
                                     dictVars=None):
    """Return {stepIndex: maxDataMtimeString} using only data files."""
    if dictVars is None:
        dictVars = _fdictBuildFileStatusVars(dictWorkflow)
    dictResult = {}
    for iIndex, dictStep in enumerate(
        dictWorkflow.get("listSteps", [])
    ):
        listDataPaths = _flistResolveDataPaths(dictStep, dictVars)
        listMtimes = [
            int(dictModTimes[sPath])
            for sPath in listDataPaths if sPath in dictModTimes
        ]
        if listMtimes:
            dictResult[str(iIndex)] = str(max(listMtimes))
    return dictResult


def _flistResolveTestSourcePaths(dictStep, dictVars):
    """Return container-absolute paths to a step's test source files.

    The test SOURCE mtime represents when the unit-test contract was
    last written. Compared against a downstream step's output mtimes,
    it answers: was the current contract in force when the downstream
    consumed me? Falls back to the empty list when the step defines
    no tests (interactive / plot-only).
    """
    sStepDir = dictStep.get("sDirectory", "")
    if not sStepDir:
        return []
    sRepoRoot = (dictVars or {}).get("sRepoRoot", "")
    listSources = [
        _fsCategoryTestRepoPath(dictStep, sCategory, sStepDir)
        for sCategory in _T_TEST_CATEGORY_KEYS
    ]
    for dictUserTest in dictStep.get(
        "dictTests", {}).get("listUserTests", []):
        sFilePath = dictUserTest.get("sFilePath", "")
        if sFilePath:
            listSources.append(sFilePath)
    return [
        _fsAbsolutizeTestPath(sPath, sRepoRoot)
        for sPath in listSources
    ]


def _fsAbsolutizeTestPath(sPath, sRepoRoot):
    """Resolve a repo-relative or absolute test path into container abs."""
    if posixpath.isabs(sPath):
        return sPath
    if sRepoRoot:
        return posixpath.join(sRepoRoot, sPath)
    return sPath


_T_TEST_CATEGORY_KEYS = ("integrity", "qualitative", "quantitative")

_DICT_CATEGORY_TO_TESTS_KEY = {
    "integrity": "dictIntegrity",
    "qualitative": "dictQualitative",
    "quantitative": "dictQuantitative",
}


def _fsCategoryTestRepoPath(dictStep, sCategory, sStepDir):
    """Return one category's repo-relative test path, recorded first.

    The RECORDED ``dictTests[*].sFilePath`` is the ground truth —
    legacy fixed names and agent-chosen names alike live only there —
    resolved through the manifest writer's single join point so a
    step-relative recording cannot mint a repo-root ghost. A step
    with nothing recorded falls back to the generator's derivation,
    which is step-suffixed since 2026-08-27. Re-deriving
    unconditionally was how a project whose agent named its tests
    ``test_quantitative_<step>.py`` had per-category mtimes that
    silently tracked a file that did not exist.
    """
    from vaibify.reproducibility.manifestWriter import (
        fsResolveTestDeclarationPath,
    )
    dictCategory = (dictStep.get("dictTests") or {}).get(
        _DICT_CATEGORY_TO_TESTS_KEY[sCategory],
    )
    sRecorded = ""
    if isinstance(dictCategory, dict):
        sRecorded = dictCategory.get("sFilePath") or ""
    if sRecorded and "{" not in sRecorded:
        return fsResolveTestDeclarationPath(sRecorded, sStepDir)
    from .testGenerator import (
        fsIntegrityTestPath, fsQualitativeTestPath,
        fsQuantitativeTestPath,
    )
    dictBuilders = {
        "integrity": fsIntegrityTestPath,
        "qualitative": fsQualitativeTestPath,
        "quantitative": fsQuantitativeTestPath,
    }
    return dictBuilders[sCategory](sStepDir)


def _fdictResolveCategoryTestPaths(dictStep, dictVars):
    """Return {category: container_abs_path} for the canonical 3.

    Excludes user-provided tests; those don't fit the per-category
    UI display, which is keyed on the three canonical categories
    surfaced as Run buttons in the step renderer.
    """
    sStepDir = dictStep.get("sDirectory", "")
    if not sStepDir:
        return {}
    sRepoRoot = (dictVars or {}).get("sRepoRoot", "")
    return {
        sCategory: _fsAbsolutizeTestPath(
            _fsCategoryTestRepoPath(dictStep, sCategory, sStepDir),
            sRepoRoot,
        )
        for sCategory in _T_TEST_CATEGORY_KEYS
    }


def _fdictComputeTestCategoryMtimes(
    dictWorkflow, dictModTimes, dictVars=None,
):
    """Return {stepIndex: {category: mtimeString}} per step.

    Only includes categories whose source file is present in
    ``dictModTimes`` (i.e. exists on disk). Steps with no canonical
    test files are omitted entirely. Surfaces per-category contract
    age to the dashboard so a single stale category can be diagnosed
    without inspecting the container by hand.
    """
    if dictVars is None:
        dictVars = _fdictBuildFileStatusVars(dictWorkflow)
    dictResult = {}
    for iIndex, dictStep in enumerate(
        dictWorkflow.get("listSteps", []),
    ):
        dictCategoryPaths = _fdictResolveCategoryTestPaths(
            dictStep, dictVars,
        )
        dictPresent = {
            sCategory: str(int(dictModTimes[sPath]))
            for sCategory, sPath in dictCategoryPaths.items()
            if sPath in dictModTimes
        }
        if dictPresent:
            dictResult[str(iIndex)] = dictPresent
    return dictResult


def _flistResolveDataPaths(dictStep, dictVars):
    """Return resolved data file paths for a single step."""
    sStepDir = dictStep.get("sDirectory", "")
    listPaths = []
    for sFile in dictStep.get("saOutputDataFiles", []):
        listPaths.append(_fsResolveStepFilePath(
            sFile, sStepDir, dictVars,
        ))
    return listPaths


def _flistResolveInputPaths(dictStep, dictVars):
    """Return resolved input-data paths for a single step.

    ``saInputDataFiles`` entries are repo-relative — they resolve
    against the project repo root, never the step directory. Entries
    that stay template-bearing after variable resolution, or that
    cannot be anchored without a repo root, are skipped: callers stat
    and hash these paths.
    """
    listPaths = []
    for sFile in dictStep.get("saInputDataFiles", []):
        sResolved = workflowManager.fsResolveVariables(
            sFile, dictVars or {},
        )
        if "{" in sResolved:
            continue
        if not posixpath.isabs(sResolved):
            sRepoRoot = (dictVars or {}).get("sRepoRoot", "")
            if not sRepoRoot:
                continue
            sResolved = posixpath.join(sRepoRoot, sResolved)
        listPaths.append(sResolved)
    return listPaths


def fdictCollectInputPathsByStep(dictWorkflow, dictVars=None):
    """Return {iStepIndex: [resolved input paths]} for each step."""
    if dictVars is None:
        dictVars = _fdictBuildFileStatusVars(dictWorkflow)
    dictResult = {}
    for iIndex, dictStep in enumerate(
        dictWorkflow.get("listSteps", [])
    ):
        dictResult[iIndex] = _flistResolveInputPaths(dictStep, dictVars)
    return dictResult


def _fdictComputeMaxInputMtimeByStep(dictWorkflow, dictModTimes,
                                     dictVars=None):
    """Return {stepIndex: maxInputMtimeString} using only input files."""
    if dictVars is None:
        dictVars = _fdictBuildFileStatusVars(dictWorkflow)
    dictResult = {}
    for iIndex, dictStep in enumerate(
        dictWorkflow.get("listSteps", [])
    ):
        listInputPaths = _flistResolveInputPaths(dictStep, dictVars)
        listMtimes = [
            int(dictModTimes[sPath])
            for sPath in listInputPaths if sPath in dictModTimes
        ]
        if listMtimes:
            dictResult[str(iIndex)] = str(max(listMtimes))
    return dictResult


def _fdictComputeMarkerMtimeByStep(dictMarkerPathsByStep, dictModTimes):
    """Return {stepIndex: markerMtimeString} for steps whose marker exists."""
    dictResult = {}
    for iIndex, sMarkerPath in dictMarkerPathsByStep.items():
        sMtime = dictModTimes.get(sMarkerPath)
        if sMtime:
            dictResult[str(iIndex)] = str(sMtime)
    return dictResult


def _fdictFindChangedFiles(dictPathsByStep, dictOldModTimes,
                           dictNewModTimes):
    """Return {stepIndex: [changed file paths]} for files with new mtimes."""
    dictChanged = {}
    for iIndex, listPaths in dictPathsByStep.items():
        listChangedPaths = []
        for sPath in listPaths:
            sOldTime = dictOldModTimes.get(sPath)
            sNewTime = dictNewModTimes.get(sPath)
            if sNewTime and sNewTime != sOldTime:
                listChangedPaths.append(sPath)
        if listChangedPaths:
            dictChanged[iIndex] = listChangedPaths
    return dictChanged


def _fbAnyDataFileChanged(listChangedPaths, listDataFiles):
    """Return True if any changed path matches a data file."""
    setDataBasenames = {
        posixpath.basename(sFile) for sFile in listDataFiles
    }
    for sChangedPath in listChangedPaths:
        if posixpath.basename(sChangedPath) in setDataBasenames:
            return True
    return False


def _fbAnyPlotFileChanged(listChangedPaths, listPlotFiles):
    """Return True if any changed path matches a plot file."""
    setPlotBasenames = set()
    for sPlotFile in listPlotFiles:
        setPlotBasenames.add(posixpath.basename(sPlotFile))
    for sChangedPath in listChangedPaths:
        sChangedBasename = posixpath.basename(sChangedPath)
        if sChangedBasename in setPlotBasenames:
            return True
    return False


def _fbPlotNewerThanUserVerification(dictStep, listChangedPaths,
                                     dictModTimes):
    """Return True if a changed plot file is newer than sLastUserUpdate."""
    dictVerification = dictStep.get("dictVerification", {})
    listPlotFiles = dictStep.get("saPlotFiles", [])
    if not _fbAnyPlotFileChanged(listChangedPaths, listPlotFiles):
        return False
    sLastUserUpdate = dictVerification.get("sLastUserUpdate", "")
    if not sLastUserUpdate:
        return True
    iUserEpoch = _fiParseUtcTimestamp(sLastUserUpdate)
    if iUserEpoch is None:
        return True
    return _fbAnyMtimeNewerThan(listChangedPaths, dictModTimes,
                                iUserEpoch)


def _fiParseUtcTimestamp(sTimestamp):
    """Parse 'YYYY-MM-DD HH:MM[:SS] UTC' to Unix epoch seconds."""
    from datetime import datetime, timezone
    try:
        sClean = sTimestamp.replace(" UTC", "").strip()
        for sFmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
            try:
                dtParsed = datetime.strptime(sClean, sFmt)
                dtUtc = dtParsed.replace(tzinfo=timezone.utc)
                return int(dtUtc.timestamp())
            except ValueError:
                continue
        return None
    except AttributeError:
        return None


def _fbAnyMtimeNewerThan(listPaths, dictModTimes, iThreshold):
    """Return True if any path in dictModTimes has mtime > iThreshold."""
    for sPath in listPaths:
        sMtime = dictModTimes.get(sPath)
        if sMtime and int(sMtime) > iThreshold:
            return True
    return False


def _fnResetUserAttestationIfStale(dictVerification):
    """Mark ``sUser`` as ``stale`` while preserving ``sLastUserUpdate``.

    Two-state semantics: ``sUser`` flips to ``stale`` (the researcher
    *did* attest, but the outputs changed since) and ``sLastUserUpdate``
    is preserved as evidence of the prior attestation. ``untested`` is
    reserved for steps that were never attested. Mutations-only; caller
    owns the ``dictStep["dictVerification"] = dictVerification``
    write-back per the dashboard-ground-truth contract — this helper
    never persists.
    """
    dictVerification["sUser"] = "stale"


def _fdictDefaultPlotVars(dictWorkflow):
    """Return the {plot-dir, figure-type} block when caller passed no dictVars."""
    return {
        "sPlotDirectory": dictWorkflow.get("sPlotDirectory", "Plot"),
        "sFigureType": dictWorkflow.get("sFigureType", "pdf"),
    }


_dictLastLoggedStaleByStep = {}


def _fnLogFreshnessCheck(
    iIndex, sLastUserUpdate, iUserEpoch, listPlotPaths, bStale,
):
    """Log freshness at DEBUG per poll, at INFO on a staleness transition."""
    bPreviousStale = _dictLastLoggedStaleByStep.get(iIndex)
    _dictLastLoggedStaleByStep[iIndex] = bStale
    if bPreviousStale is not None and bPreviousStale != bStale:
        logger.info(
            "Freshness transition step %d: bStale %s -> %s "
            "(sLastUserUpdate=%s)",
            iIndex, bPreviousStale, bStale, sLastUserUpdate,
        )
        return
    logger.debug(
        "Freshness check step %d: sLastUserUpdate=%s "
        "iUserEpoch=%s paths=%s bStale=%s",
        iIndex, sLastUserUpdate, iUserEpoch, listPlotPaths, bStale,
    )


def _fdictResolvePlotPathsForAttestedSteps(dictWorkflow, dictVars):
    """Resolve plot paths once per user-attested step.

    Returns ``{iIndex: [resolved_path, ...]}`` skipping any step where
    ``sUser != "passed"`` — the only steps that the stale-attestation
    check needs to inspect. Pre-resolving once at the top of
    ``_fbCheckStaleUserVerification`` keeps the per-poll cost flat as
    the inner loop grows: ``_flistResolvePlotPaths`` is invoked
    exactly once per attested step, not interleaved with the
    evaluation work.
    """
    dictResult = {}
    for iIndex, dictStep in enumerate(
        dictWorkflow.get("listSteps", []),
    ):
        dictV = dictStep.get("dictVerification", {})
        if dictV.get("sUser") != "passed":
            continue
        dictResult[iIndex] = [
            tEntry[0]
            for tEntry in _flistResolvePlotPaths(dictStep, dictVars)
        ]
    return dictResult


def _ftEvaluateFreshness(iIndex, dictStep, dictModTimes, listPlotPaths):
    """Return ``(bChecked, bStale)`` for the stale-attestation check.

    ``listPlotPaths`` is pre-resolved by the caller (see
    ``_fdictResolvePlotPathsForAttestedSteps``). ``bChecked`` is False
    when the step is not user-attested, has no ``sLastUserUpdate``
    field, or carries an unparseable timestamp — in any of those
    cases the caller skips the step. It is False too for a sign-off
    that recorded its plots' bytes (``dictUserVerifiedHashes``): the
    content pass judges that one in both directions, and a timestamp
    verdict here would only be reversed by it on every poll, saving
    the workflow twice for nothing. When ``bChecked`` is True the
    freshness-check log line has been emitted as a side effect.
    """
    dictVerification = dictStep.get("dictVerification", {})
    if dictVerification.get("sUser") != "passed":
        return False, False
    if S_USER_VERIFIED_HASHES_KEY in dictVerification:
        return False, False
    sLastUserUpdate = dictVerification.get("sLastUserUpdate", "")
    if not sLastUserUpdate:
        return False, False
    iUserEpoch = _fiParseUtcTimestamp(sLastUserUpdate)
    if iUserEpoch is None:
        return False, False
    bStale = _fbAnyMtimeNewerThan(
        listPlotPaths, dictModTimes, iUserEpoch,
    )
    _fnLogFreshnessCheck(
        iIndex, sLastUserUpdate, iUserEpoch, listPlotPaths, bStale,
    )
    return True, bStale


def _fbCheckStaleUserVerification(dictWorkflow, dictModTimes,
                                   dictVars=None):
    """Reset sUser if plot files are newer than sLastUserUpdate.

    Returns True if any step was modified, so the caller can save.
    This handles the case where outputs changed before the server
    started, so poll-based delta detection never fires.
    """
    bChanged = False
    if dictVars is None:
        dictVars = _fdictDefaultPlotVars(dictWorkflow)
    dictPathsByStep = _fdictResolvePlotPathsForAttestedSteps(
        dictWorkflow, dictVars,
    )
    for iIndex, dictStep in enumerate(
        dictWorkflow.get("listSteps", []),
    ):
        listPlotPaths = dictPathsByStep.get(iIndex, [])
        bChecked, bStale = _ftEvaluateFreshness(
            iIndex, dictStep, dictModTimes, listPlotPaths,
        )
        if bChecked and _fbApplyStaleVerdict(dictStep, bStale):
            bChanged = True
    return bChanged


def _fbApplyStaleVerdict(dictStep, bStale):
    """Persist a stale verdict on a step. Returns True iff mutated.

    A fresh verdict changes nothing: plots older than the sign-off say
    nothing about the step's data files, so they never clear
    ``listModifiedFiles`` (``fbDropContentVouchedModifications`` does,
    on content evidence).
    """
    if not bStale:
        return False
    dictVerification = dictStep["dictVerification"]
    _fnResetUserAttestationIfStale(dictVerification)
    dictStep["dictVerification"] = dictVerification
    return True


_SET_PASSED_TEST_STATES = frozenset({"passed", "passed-from-marker"})


def _fnApplyDataInvalidation(
    dictVerification, listChangedPaths, listDataFiles,
):
    """Reset ``sUnitTest`` + per-category verifications on a data-file change.

    Mutations-only on ``dictVerification``; outer caller persists.
    Steps whose category is ``unnecessary`` (no commands) stay sticky
    so the dashboard does not show false invalidation. Marker-bootstrapped
    steps (``passed-from-marker``) demote on data change just like fresh
    ``passed`` — the guard short-circuits only the no-op states.
    """
    if dictVerification.get("sUnitTest") not in _SET_PASSED_TEST_STATES:
        return
    if not _fbAnyDataFileChanged(listChangedPaths, listDataFiles):
        return
    _fnDemoteTestVerifications(dictVerification)


def _fnDemoteTestVerifications(dictVerification):
    """Demote sUnitTest and category verifications to ``untested``.

    ``unnecessary`` stays sticky — there is nothing to re-run for a
    category with no commands. Shared by the data, input, and
    downstream invalidation paths.
    """
    dictVerification["sUnitTest"] = "untested"
    for _sCatKey, sVerifKey in _LIST_CATEGORY_KEYS:
        if dictVerification.get(sVerifKey) == "unnecessary":
            continue
        if sVerifKey in dictVerification:
            dictVerification[sVerifKey] = "untested"


def _fnApplyInputInvalidation(
    dictVerification, listChangedPaths, listResolvedInputPaths,
):
    """Reset test verifications when a declared input data file changed.

    Inputs match by full resolved path — they resolve unambiguously
    against the repo root, so the basename shortcut the output
    matchers use (and its collision weakness) is not inherited.
    """
    if dictVerification.get("sUnitTest") not in _SET_PASSED_TEST_STATES:
        return
    if not set(listChangedPaths) & set(listResolvedInputPaths):
        return
    _fnDemoteTestVerifications(dictVerification)


def _fnApplyPlotInvalidation(
    dictStep, dictVerification, listChangedPaths, dictModTimes,
):
    """Reset sUser via _fnResetUserAttestationIfStale on a plot change.

    Mutations-only. The invariant-preserving log line stays here so a
    "why did sUser get reset?" answer is one grep away.
    """
    if dictVerification.get("sUser") != "passed":
        return
    bPlotNewer = _fbPlotNewerThanUserVerification(
        dictStep, listChangedPaths, dictModTimes,
    )
    logger.info(
        "_fnInvalidateStepFiles sUser=%s changed=%s "
        "bPlotNewer=%s sLastUserUpdate=%s",
        dictVerification.get("sUser"), listChangedPaths,
        bPlotNewer, dictVerification.get("sLastUserUpdate"),
    )
    if bPlotNewer:
        _fnResetUserAttestationIfStale(dictVerification)


def _fnInvalidateStepFiles(dictStep, listChangedPaths,
                           dictModTimes=None, sRepoRoot=""):
    """Mark specific files as modified, invalidate verifications.

    ``listChangedPaths`` contains absolute container paths (the same
    form the backend uses internally for stat/exec). They are
    normalized to repo-relative form before persistence so the stored
    ``listModifiedFiles`` always matches the wire-format contract in
    ``pathContract``.
    """
    if dictModTimes is None:
        dictModTimes = {}
    dictVerification = dictStep.get("dictVerification", {})
    _fnApplyDataInvalidation(
        dictVerification, listChangedPaths,
        dictStep.get("saOutputDataFiles", []),
    )
    _fnApplyInputInvalidation(
        dictVerification, listChangedPaths,
        _flistResolveInputPaths(dictStep, {"sRepoRoot": sRepoRoot}),
    )
    _fnApplyPlotInvalidation(
        dictStep, dictVerification, listChangedPaths, dictModTimes,
    )
    if dictVerification.get("sPlotStandards") == "passed":
        if _fbAnyPlotFileChanged(
            listChangedPaths, dictStep.get("saPlotFiles", []),
        ):
            dictVerification["sPlotStandards"] = "stale"
    listExistingRel = flistNormalizeModifiedFiles(
        dictVerification.get("listModifiedFiles", []), sRepoRoot,
    )
    listChangedRel = flistNormalizeModifiedFiles(
        listChangedPaths, sRepoRoot,
    )
    dictVerification["listModifiedFiles"] = sorted(
        set(listExistingRel) | set(listChangedRel),
    )
    dictStep["dictVerification"] = dictVerification


def fbDropContentVouchedModifications(dictWorkflow, dictContentVouchedByStep):
    """Drop modified-file entries whose bytes the newest test run recorded.

    An entry says a file changed since the step's results were obtained.
    Once the poll measures, for that path, the bytes the step's NEWEST
    test run recorded (``fdictContentVouchedPathsByStep``), it has not
    changed -- a checkout moved it and moved it back, or a record was
    moved after a rename -- and the entry goes. Test states it demoted
    stay demoted. Returns True when any step changed; the caller saves.
    """
    sRepoRoot = dictWorkflow.get("sProjectRepoPath", "")
    bChanged = False
    for iIndex, dictStep in enumerate(dictWorkflow.get("listSteps", [])):
        setVouched = (dictContentVouchedByStep or {}).get(iIndex) or set()
        dictVerification = dictStep.get("dictVerification") or {}
        listModified = dictVerification.get("listModifiedFiles") or []
        listKept = [sPath for sPath in listModified if sPath not in setVouched]
        if len(listKept) == len(listModified):
            continue
        if listKept:
            dictVerification["listModifiedFiles"] = (
                flistNormalizeModifiedFiles(listKept, sRepoRoot))
        else:
            dictVerification.pop("listModifiedFiles", None)
        dictStep["dictVerification"] = dictVerification
        bChanged = True
    return bChanged


def _fnInvalidateDownstreamStep(dictStep):
    """Mark a downstream step as affected by upstream changes."""
    dictVerification = dictStep.get("dictVerification", {})
    if dictVerification.get("sUnitTest") in _SET_PASSED_TEST_STATES:
        _fnDemoteTestVerifications(dictVerification)
    dictVerification["bUpstreamModified"] = True
    dictStep["dictVerification"] = dictVerification


def fbReconcileUserVerificationTimestamps(dictWorkflow):
    """Strip ``sLastUserUpdate`` from steps where it carries no evidence.

    ``sLastUserUpdate`` is only meaningful while attestation evidence
    exists. ``"passed"`` (currently attested) and ``"stale"`` (was
    attested, outputs changed since) both retain the timestamp — the
    ``"stale"`` case is the load-bearing distinction that lets the
    dashboard tell *"outputs changed after you verified"* apart from
    *"never verified"*. ``"untested"`` and ``"failed"`` strip the
    timestamp: there was no attestation, so the field is ghost data
    that misleads the UI and re-introduces stale-artifact warnings.
    Returns True when any step changed so the caller persists.
    """
    bAnyChanged = False
    for dictStep in dictWorkflow.get("listSteps", []):
        dictVerify = dictStep.get("dictVerification", {})
        if dictVerify.get("sUser") in ("passed", "stale"):
            continue
        if "sLastUserUpdate" in dictVerify:
            dictVerify.pop("sLastUserUpdate", None)
            dictStep["dictVerification"] = dictVerify
            bAnyChanged = True
    return bAnyChanged


def _fdictNamedUpstreamPaths(dictWorkflow, dictVars):
    """Return ``{(iUpstream, iDownstream): set of paths}`` a step names by token.

    The paths are the upstream outputs a downstream step reads through a
    ``{step:<id>.<stem>}`` token, resolved as the runner resolves them.
    An edge with no such token (a directory overlap, a deprecated
    positional reference) is absent, and the caller compares every
    output of the upstream step instead.
    """
    import re
    dictStepPaths = workflowManager.fdictBuildStepVariables(
        dictWorkflow, dictVars or _fdictBuildFileStatusVars(dictWorkflow))
    dictIdToIndex = workflowManager.fdictStepIdToIndex(dictWorkflow)
    dictResult = {}
    for iDownstream, dictStep in enumerate(dictWorkflow.get("listSteps", [])):
        for sField in workflowManager.T_STEP_REFERENCE_FIELDS:
            for sItem in dictStep.get(sField, []) or []:
                for sId, sStem in re.findall(
                    workflowManager.S_STEP_SYMBOLIC_PATTERN, sItem,
                ):
                    sPath = dictStepPaths.get(f"step:{sId}.{sStem}")
                    if sId in dictIdToIndex and sPath:
                        dictResult.setdefault(
                            (dictIdToIndex[sId], iDownstream), set(),
                        ).add(posixpath.normpath(sPath))
    return dictResult


S_CONSUMED_UPSTREAM_DIGESTS_KEY = "dictConsumedUpstreamDigests"


def fdictUpstreamEvidenceByEdge(dictWorkflow, dictModTimes, dictVars, filesPoll):
    """Return, for each dependency edge, the upstream files the step reads.

    ``{(iUpstream, iDownstream): {"iMtime", "dictDigests",
    "dictMtimeByPath"}}``. The files are the ones the downstream names
    by step token -- a plot it never reads is no reason to flag it -- or
    every upstream output when it names none. ``iMtime`` is their newest
    mtime and ``dictMtimeByPath`` each one's own; ``dictDigests`` maps
    each (repo-relative) to the SHA-256 this poll's snapshot measured,
    ``None`` when it measured none. See :func:`_fsJudgeUpstreamEdge`.
    """
    from . import hashStaleness
    from .pathContract import fsAbsToRepoRelative
    sRepoRoot = _fsResolveRepoRoot(dictWorkflow, dictVars)
    dictHashEntries = hashStaleness.fdictHashEntriesOfSnapshot(filesPoll)
    dictNamed = _fdictNamedUpstreamPaths(dictWorkflow, dictVars)
    dictPathsByStep = fdictCollectOutputPathsByStep(dictWorkflow, dictVars)
    dictMtimes = {
        posixpath.normpath(sPath): int(sMtime)
        for sPath, sMtime in dictModTimes.items()}
    dictResult = {}
    for iUp, setDownstream in workflowManager.fdictBuildDirectDependencies(
        dictWorkflow,
    ).items():
        for iDown in setDownstream:
            listPaths = dictNamed.get((iUp, iDown)) or [
                posixpath.normpath(sPath)
                for sPath in dictPathsByStep.get(iUp, [])]
            dictResult[(iUp, iDown)] = {
                "iMtime": max((dictMtimes[sPath] for sPath in listPaths
                               if sPath in dictMtimes), default=0),
                "dictDigests": {
                    sRelative: (dictHashEntries.get(sRelative) or {}).get(
                        "sSha256")
                    for sRelative in (
                        fsAbsToRepoRelative(sPath, sRepoRoot)
                        for sPath in listPaths)},
                "dictMtimeByPath": {
                    fsAbsToRepoRelative(sPath, sRepoRoot): dictMtimes[sPath]
                    for sPath in listPaths if sPath in dictMtimes},
            }
    return dictResult


def _flistFindFilesNotConsumed(dictVerify, dictEdge):
    """Return the edge's files that are not proven to be the bytes the step used.

    An unmeasured digest or a file with no record proves nothing, so
    each is listed beside a file whose bytes differ.
    """
    dictConsumed = dictVerify.get(S_CONSUMED_UPSTREAM_DIGESTS_KEY) or {}
    return sorted(
        sPath for sPath, sSha256 in dictEdge["dictDigests"].items()
        if not (sSha256 and dictConsumed.get(sPath) == sSha256))


def _fbStepConsumedTheseBytes(dictVerify, dictEdge):
    """Return True when every upstream file the step reads is the bytes it consumed.

    The step recorded the digests while its outputs were newer than
    those files (:func:`_fbRecordConsumedDigests`).
    """
    if not dictEdge or not dictEdge["dictDigests"]:
        return False
    return not _flistFindFilesNotConsumed(dictVerify, dictEdge)


def _fbRecordConsumedDigests(dictVerify, listEdges):
    """Record the upstream bytes a current step consumed; True when it changed.

    Called only while the step is current against every upstream, so
    the files are older than its outputs, or carry the bytes already
    recorded. A digest this poll did not measure is never recorded.
    """
    dictMeasured = {}
    for dictEdge in listEdges:
        for sPath, sSha256 in dictEdge["dictDigests"].items():
            if sSha256:
                dictMeasured[sPath] = sSha256
    dictConsumed = dictVerify.get(S_CONSUMED_UPSTREAM_DIGESTS_KEY) or {}
    if all(dictConsumed.get(sPath) == sSha256
           for sPath, sSha256 in dictMeasured.items()):
        return False
    dictConsumed.update(dictMeasured)
    dictVerify[S_CONSUMED_UPSTREAM_DIGESTS_KEY] = dictConsumed
    return True


def fbReconcileUpstreamFlags(
    dictWorkflow, dictMaxMtimeByStep, dictUpstreamEvidenceByEdge=None,
):
    """Sync bUpstreamModified with the current mtime state on every step.

    Makes ``bUpstreamModified`` a pure derived field rather than an
    edge-triggered flag that lags reality. Sets it on steps whose
    output is older than any upstream's output; clears it on steps
    where current mtimes say nothing is stale. The flag blocks Level 1.

    With ``dictUpstreamEvidenceByEdge`` (see
    :func:`fdictUpstreamEvidenceByEdge`) an upstream is judged by the
    files the step names by token, and by their bytes: while a step is
    current it records the digests of the upstream files it consumed
    (``dictConsumedUpstreamDigests``), and a later upstream file that is
    newer but carries exactly those bytes -- a re-run that reproduced
    them, a touch -- does not flag it. New bytes, or bytes never
    recorded, do. Steps with no output mtime (never run) are left
    alone — no comparison is possible. Returns True when any flag or
    record changed so the caller can persist.
    """
    dictUpstream = _fdictBuildUpstreamMap(dictWorkflow)
    dictEdges = dictUpstreamEvidenceByEdge or {}
    listSteps = dictWorkflow.get("listSteps", [])
    bAnyChanged = False
    for iStep, dictStep in enumerate(listSteps):
        dictVerify = dictStep.setdefault("dictVerification", {})
        iSignal = _fiMtimeStalenessSignal(
            iStep, dictUpstream, dictMaxMtimeByStep, dictVerify, dictEdges,
        )
        if iSignal < 0:
            continue
        bHasFlag = dictVerify.get("bUpstreamModified") is True
        if iSignal == 1 and not bHasFlag:
            dictVerify["bUpstreamModified"] = True
            bAnyChanged = True
        elif iSignal == 0 and bHasFlag:
            dictVerify.pop("bUpstreamModified", None)
            bAnyChanged = True
        listEdges = [
            dictEdges[(iUp, iStep)] for iUp in dictUpstream.get(iStep, set())
            if (iUp, iStep) in dictEdges]
        if iSignal == 0 and _fbRecordConsumedDigests(dictVerify, listEdges):
            bAnyChanged = True
    return bAnyChanged


def _fdictBuildUpstreamMap(dictWorkflow):
    """Invert fdictBuildDirectDependencies to {iStep: set(iUpstream)}."""
    dictDirect = workflowManager.fdictBuildDirectDependencies(
        dictWorkflow,
    )
    dictUpstream = {}
    for iUp, setDown in dictDirect.items():
        for iDown in setDown:
            dictUpstream.setdefault(iDown, set()).add(iUp)
    return dictUpstream


_S_EDGE_CURRENT = "current"
_S_EDGE_STALE = "stale"
_S_EDGE_UNKNOWN = "unknown"


def _fiOutputMtimeOfStep(dictMaxMtimeByStep, iStep):
    """Return the newest mtime of a step's outputs; 0 when it has not run."""
    return int(dictMaxMtimeByStep.get(str(iStep), "0") or 0)


def _fsJudgeUpstreamEdge(iStep, iUp, dictMaxMtimeByStep, dictVerify, dictEdges):
    """Return whether a step is up to date against ONE upstream step.

    ``current``, ``stale``, or ``unknown`` when the step has no output
    to compare. For a step WITH one, ``bUpstreamModified`` is "any edge
    is stale"; with none the flag is left as it stood. The badge draws this.
    """
    iMyMtime = _fiOutputMtimeOfStep(dictMaxMtimeByStep, iStep)
    if not iMyMtime:
        return _S_EDGE_UNKNOWN
    dictEdge = (dictEdges or {}).get((iUp, iStep))
    iUpMtime = dictEdge["iMtime"] if dictEdge else _fiOutputMtimeOfStep(
        dictMaxMtimeByStep, iUp)
    if iUpMtime and iUpMtime > iMyMtime and not (
            _fbStepConsumedTheseBytes(dictVerify or {}, dictEdge)
    ):
        return _S_EDGE_STALE
    return _S_EDGE_CURRENT


def _fiMtimeStalenessSignal(
    iStep, dictUpstream, dictMaxMtimeByStep, dictVerify=None, dictEdges=None,
):
    """Return 1 (stale), 0 (fresh), or -1 (unknown — step not run)."""
    if not _fiOutputMtimeOfStep(dictMaxMtimeByStep, iStep):
        return -1
    return int(any(
        _fsJudgeUpstreamEdge(
            iStep, iUp, dictMaxMtimeByStep, dictVerify, dictEdges,
        ) == _S_EDGE_STALE
        for iUp in dictUpstream.get(iStep, set())))


def _flistNewerPaths(listPaths, dictModTimes, iThreshold):
    """Return paths whose mtime (in dictModTimes) is strictly > iThreshold."""
    listNewer = []
    for sPath in listPaths:
        sMtime = dictModTimes.get(sPath)
        if sMtime is None:
            continue
        try:
            iMtime = int(sMtime)
        except (TypeError, ValueError):
            continue
        if iMtime > iThreshold:
            listNewer.append(sPath)
    return listNewer


def _fiValidatorEpoch(dictVerification, sKey):
    """Return epoch of a validator timestamp, or None if unset."""
    sValue = dictVerification.get(sKey, "")
    if not sValue:
        return None
    return _fiParseUtcTimestamp(sValue)


def _fnAppendStaleArtifacts(
    listTarget, listPaths, sValidator, sCategory,
):
    """Append {sValidator, sCategory, sPath} entries to listTarget."""
    for sPath in listPaths:
        listTarget.append({
            "sValidator": sValidator,
            "sCategory": sCategory,
            "sPath": sPath,
        })


def _fnAppendTestStale(listStale, listBuckets, iEpoch, dictModTimes):
    """Append test-validator stale artifacts for scripts, data, inputs."""
    for sCategory in ("dataScript", "dataFile", "inputFile"):
        _fnAppendStaleArtifacts(listStale, _flistNewerPaths(
            listBuckets[sCategory], dictModTimes, iEpoch,
        ), "test", sCategory)


def _fnAppendUserStale(
    listStale, listBuckets, iEpoch, dictModTimes,
    setJudgedByContent=frozenset(),
):
    """Append user-side stale artifacts; a script judged by content is skipped."""
    for sCategory in ("dataScript", "dataFile",
                      "plotScript", "plotFile", "inputFile"):
        listPaths = [
            sPath for sPath in listBuckets[sCategory]
            if sPath not in setJudgedByContent]
        _fnAppendStaleArtifacts(listStale, _flistNewerPaths(
            listPaths, dictModTimes, iEpoch,
        ), "user", sCategory)


def _ftStepIsPencilStale(
    dictStep, dictStepScripts, listStepOutputPaths, dictModTimes,
    iMarkerMtime=None, setResolvedPlotPaths=None,
    listStepInputPaths=None, setScriptsJudgedByContent=frozenset(),
):
    """Return (bStale, listStaleArtifacts) via timestamp comparisons.

    The ``sLastUserUpdate`` comparison only fires when ``sUser`` is
    currently ``passed`` — if the researcher has not attested (or has
    been flipped back to ``untested``), there is nothing for the
    artifact freshness to be "stale relative to." It skips exactly the
    scripts the content rule judged (``setScriptsJudgedByContent``);
    every other script keeps this rule, whatever the sign-off recorded.
    """
    dictVerify = dictStep.get("dictVerification", {})
    iLastUser = _fiValidatorEpoch(dictVerify, "sLastUserUpdate")
    bUserPassed = dictVerify.get("sUser") == "passed"
    listBuckets = _fdictBuildArtifactBuckets(
        dictStep, dictStepScripts, listStepOutputPaths,
        setResolvedPlotPaths, listStepInputPaths,
    )
    listStale = []
    if iMarkerMtime is not None:
        _fnAppendTestStale(
            listStale, listBuckets, iMarkerMtime, dictModTimes)
    if iLastUser is not None and bUserPassed:
        _fnAppendUserStale(
            listStale, listBuckets, iLastUser, dictModTimes,
            setScriptsJudgedByContent)
    return (len(listStale) > 0, listStale)


def _fdictBuildArtifactBuckets(
    dictStep, dictStepScripts, listStepOutputPaths,
    setResolvedPlotPaths, listStepInputPaths=None,
):
    """Return {category: [paths]} for each artifact bucket."""
    listDataFiles, listPlotFiles = _ftSplitOutputPaths(
        dictStep, listStepOutputPaths, setResolvedPlotPaths,
    )
    return {
        "dataScript": dictStepScripts.get("data", []),
        "plotScript": dictStepScripts.get("plot", []),
        "dataFile": listDataFiles,
        "plotFile": listPlotFiles,
        "inputFile": list(listStepInputPaths or []),
    }


def _fbPathIsPlot(sPath, setResolvedPlotPaths, bByBasename):
    """Return True if sPath should be classified as a plot file."""
    sKey = posixpath.basename(sPath) if bByBasename else sPath
    return sKey in setResolvedPlotPaths


def _ftSplitOutputPaths(
    dictStep, listOutputPaths, setResolvedPlotPaths=None,
):
    """Split a step's output-path list into (data_files, plot_files)."""
    bByBasename = setResolvedPlotPaths is None
    if bByBasename:
        setResolvedPlotPaths = {
            posixpath.basename(sFile)
            for sFile in dictStep.get("saPlotFiles", [])
        }
    listDataFiles = []
    listPlotFiles = []
    for sPath in listOutputPaths:
        if _fbPathIsPlot(
            sPath, setResolvedPlotPaths, bByBasename,
        ):
            listPlotFiles.append(sPath)
        else:
            listDataFiles.append(sPath)
    return listDataFiles, listPlotFiles


def _fdictBuildStepStatusEntry(
    dictStep, dictStepScripts, listOutputs, dictModTimes,
    dictResolvedVars, iMarkerMtime=None, dictManifestCache=None,
    filesRepo=None, setContentVouched=None, dictScriptVerdict=None,
):
    """Compute {sStatus, listStaleArtifacts} for a single step.

    The mtime-based verdict (``_ftStepIsPencilStale``) is the source
    of "may be stale", over the data, input and plot files whose bytes
    no recorded digest vouches for (``setContentVouched``, repo-relative:
    the newest test run's matched digests and the plots matching the
    sign-off) -- the same bytes earn the same verdict. A script keeps
    the timestamp rule unless ``dictScriptVerdict``
    (``scriptChangeEvidence``) judged it by content, which it can only
    for a script the sign-off recorded or this poll hashed. The
    optional manifest short-circuit refines a timestamp
    verdict to "is/isn't actually drifted": if the project repo carries
    a ``MANIFEST.sha256`` that matches every output of this step, it is
    downgraded to ``unchanged``. This prevents a fresh git clone — where
    every mtime is "now" — from false-positively flagging every step as
    modified. It never clears a script the content rule found changed
    and not yet run: matching outputs are not evidence of that run.
    """
    setPlotPaths = {
        sResolved for sResolved, _sBase
        in _flistResolvePlotPaths(dictStep, dictResolvedVars)
    }
    sRepoRoot = (dictResolvedVars or {}).get("sRepoRoot", "")
    _bStale, listStale = _ftStepIsPencilStale(
        dictStep, dictStepScripts,
        _flistWithoutContentVouched(listOutputs, setContentVouched, sRepoRoot),
        dictModTimes,
        iMarkerMtime=iMarkerMtime,
        setResolvedPlotPaths=setPlotPaths,
        listStepInputPaths=_flistWithoutContentVouched(
            _flistResolveInputPaths(dictStep, dictResolvedVars),
            setContentVouched, sRepoRoot,
        ),
        setScriptsJudgedByContent=(
            scriptChangeEvidence.fsetScriptsJudgedByContent(dictScriptVerdict)),
    )
    listAwaitingRerun = scriptChangeEvidence.flistRowsAwaitingRerun(
        dictScriptVerdict)
    listStale = listStale + listAwaitingRerun
    if listStale and not listAwaitingRerun and _fbStepHashesMatchManifest(
        dictStep, dictResolvedVars, dictManifestCache, filesRepo,
    ):
        listStale = []
    return scriptChangeEvidence.fdictBuildStatusEntry(
        listStale, dictScriptVerdict)


def _fbStepHashesMatchManifest(
    dictStep, dictResolvedVars, dictManifestCache, filesRepo=None,
):
    """Return True iff the step's pinned files match MANIFEST.sha256.

    The comparison lives in ``hashStaleness.fbStepHashesMatchManifest``,
    which the Level 1 ``script-stale`` gate calls too, so the row and
    the gate cannot disagree. This wrapper only supplies what the poll
    knows: no manifest cache means no proof, and ``filesRepo`` (the
    poll's container snapshot) supersedes the host-path fallback so the
    manifest is read where it actually lives.
    """
    if dictManifestCache is None:
        return False
    sRepoRoot = (dictResolvedVars or {}).get("sRepoRoot", "")
    from . import hashStaleness
    return hashStaleness.fbStepHashesMatchManifest(
        dictStep, sRepoRoot,
        sRepoRoot if filesRepo is None else filesRepo,
        dictManifestCache,
    )


def _flistStepOutputsRepoRelative(dictStep, sRepoRoot):
    """Return repo-relative output + input paths declared on a step.

    Resolves each ``saOutputDataFiles``/``saPlotFiles`` entry against the
    step directory the same way ``_fsResolveStepFilePath`` does, then
    strips the repo root so the result lines up with manifest keys
    (which are repo-relative POSIX strings written by
    ``manifestWriter``). ``saInputDataFiles`` entries append as-is —
    they are repo-relative by contract and the manifest tracks them
    through ``manifestPaths.flistStepInputRepoPaths`` — so the
    fresh-clone short-circuit only fires when the step's inputs are
    manifest-clean too.
    """
    from .pathContract import fsAbsToRepoRelative
    sStepDir = dictStep.get("sDirectory", "")
    listRelative = []
    for sFile in (dictStep.get("saOutputDataFiles", [])
                  + dictStep.get("saPlotFiles", [])):
        if not sFile:
            continue
        sAbs = _fsResolveStepFilePath(
            sFile, sStepDir, {"sRepoRoot": sRepoRoot},
        )
        listRelative.append(fsAbsToRepoRelative(sAbs, sRepoRoot))
    for sFile in dictStep.get("saInputDataFiles", []) or []:
        if not sFile or "{" in sFile:
            continue
        listRelative.append(posixpath.normpath(sFile))
    return listRelative


def _fdictBuildScriptStatus(
    dictWorkflow, dictModTimes, dictVars=None,
    dictMarkerMtimeByStep=None, filesRepo=None,
    dictContentVouchedByStep=None,
):
    """Return per-step pencil status via timestamp staleness comparison.

    ``filesRepo`` is the poll's repo snapshot; when supplied, the
    manifest short-circuit reads container truth instead of probing
    the host filesystem at a container path. A file in
    ``dictContentVouchedByStep`` is judged by its bytes, not its mtime,
    and so is a script whose bytes the step's sign-off recorded.
    """
    dictScriptsByStep = fdictHandleCollectScriptPathsByStep(dictWorkflow)
    dictOutputsByStep = fdictCollectOutputPathsByStep(
        dictWorkflow, dictVars,
    )
    dictResolvedVars = dictVars or _fdictBuildFileStatusVars(dictWorkflow)
    dictMarkerMtimes = dictMarkerMtimeByStep or {}
    dictManifestCache = {}
    dictScriptVerdicts = scriptChangeEvidence.fdictJudgeScriptsByStep(
        dictWorkflow, filesRepo)
    dictResult = {}
    for iIndex, dictStep in enumerate(
        dictWorkflow.get("listSteps", [])
    ):
        dictResult[iIndex] = _fdictBuildStepStatusEntry(
            dictStep,
            dictScriptsByStep.get(iIndex, {}),
            dictOutputsByStep.get(iIndex, []),
            dictModTimes, dictResolvedVars,
            iMarkerMtime=_fiMarkerMtime(dictMarkerMtimes, iIndex),
            dictManifestCache=dictManifestCache,
            filesRepo=filesRepo,
            setContentVouched=(dictContentVouchedByStep or {}).get(iIndex),
            dictScriptVerdict=dictScriptVerdicts.get(iIndex),
        )
    return dictResult


def _fiMarkerMtime(dictMarkerMtimeByStep, iIndex):
    """Return marker mtime as int for step index, or None if absent."""
    sMtime = dictMarkerMtimeByStep.get(str(iIndex))
    if sMtime is None:
        return None
    try:
        return int(sMtime)
    except (TypeError, ValueError):
        return None


def _fdictDetectChangedFiles(dictCtx, sContainerId,
                             dictWorkflow, dictNewModTimes,
                             dictVars=None, bPipelineRunning=None):
    """Return changed files by step index, or empty if none changed.

    ``bPipelineRunning`` is resolved by the async caller via the
    reconciling reader so a vanished runner does not silently suppress
    invalidation. Falling back to the sync read keeps non-async callers
    (e.g. legacy tests) working without observable change.
    """
    dictOldModTimes = _fdictBaselineForWorkflow(
        dictCtx, sContainerId, dictWorkflow,
    )
    _fnUpdateModTimeBaseline(
        dictCtx, sContainerId, dictNewModTimes, dictWorkflow,
    )
    if not dictOldModTimes:
        return {}
    if bPipelineRunning is None:
        bPipelineRunning = _fbPipelineIsRunning(dictCtx, sContainerId)
    if bPipelineRunning:
        return {}
    dictPathsByStep = fdictCollectOutputPathsByStep(
        dictWorkflow, dictVars)
    dictInputsByStep = fdictCollectInputPathsByStep(
        dictWorkflow, dictVars)
    for iIndex, listInputPaths in dictInputsByStep.items():
        if listInputPaths:
            dictPathsByStep[iIndex] = (
                dictPathsByStep.get(iIndex, []) + listInputPaths
            )
    return _fdictFindChangedFiles(
        dictPathsByStep, dictOldModTimes, dictNewModTimes,
    )


def _fdictInvalidateAffectedSteps(dictWorkflow, dictChangedFiles,
                                  dictModTimes=None, sRepoRoot=""):
    """Invalidate changed and downstream steps, return verification map."""
    dictDownstream = workflowManager.fdictBuildDownstreamMap(
        dictWorkflow)
    setDirectChanged = set(dictChangedFiles.keys())
    setDownstream = set()
    for iIndex in setDirectChanged:
        setDownstream |= dictDownstream.get(iIndex, set())
    setDownstream -= setDirectChanged
    listSteps = dictWorkflow.get("listSteps", [])
    for iIndex, listPaths in dictChangedFiles.items():
        if 0 <= iIndex < len(listSteps):
            _fnInvalidateStepFiles(listSteps[iIndex], listPaths,
                                   dictModTimes, sRepoRoot)
    for iIndex in setDownstream:
        if 0 <= iIndex < len(listSteps):
            _fnInvalidateDownstreamStep(listSteps[iIndex])
    setAllAffected = setDirectChanged | setDownstream
    dictInvalidated = {}
    for iIndex in setAllAffected:
        if 0 <= iIndex < len(listSteps):
            dictInvalidated[iIndex] = listSteps[iIndex].get(
                "dictVerification", {})
    return dictInvalidated


def fdictMarkerVerdictsByStep(dictWorkflow, dictMarkersByStep, filesPoll):
    """Return ``{iStepIndex: {listDrifted, listUnknown, dictRunVerdicts}}``.

    Judges every digest each run of each step's marker recorded against
    the poll snapshot (``filesPoll``), which hashed the files inside the
    container: this lane opens nothing itself. A marker whose label or
    directory disagrees with the live step is treated as absent. A step
    is listed when any of its runs drifted or could not be checked, and
    carries each run's own verdict, which the category states read.
    """
    from . import hashStaleness
    dictHashEntries = hashStaleness.fdictHashEntriesOfSnapshot(filesPoll)
    dictResult = {}
    for iIndex, dictStep in enumerate(dictWorkflow.get("listSteps", [])):
        dictMarker = _fdictMarkerForStep(
            dictStep, iIndex, dictMarkersByStep or {},
        )
        if dictMarker is None:
            continue
        dictVerdicts = _fdictVerdictsForOneMarker(dictMarker, dictHashEntries)
        if (
            dictVerdicts["listUnknown"] or dictVerdicts["listDrifted"]
            or {"drift", "unknown"}
            & set(dictVerdicts["dictRunVerdicts"].values())
        ):
            dictResult[iIndex] = dictVerdicts
    return dictResult


def fdictMatchedPathsByStep(dictWorkflow, dictMarkersByStep, filesPoll):
    """Return ``{iStepIndex: {sRunId: [paths]}}`` of digests that still match.

    Listed for EVERY step whose marker matches the live step, not only
    for the steps ``fdictMarkerVerdictsByStep`` keeps: a step whose
    every digest matches is exactly the one whose newer outputs the
    content can vouch for. An unreadable marker vouches for nothing.
    """
    from . import hashStaleness
    dictHashEntries = hashStaleness.fdictHashEntriesOfSnapshot(filesPoll)
    dictResult = {}
    for iIndex, dictStep in enumerate(dictWorkflow.get("listSteps", [])):
        dictMarker = _fdictMarkerForStep(
            dictStep, iIndex, dictMarkersByStep or {},
        )
        if dictMarker is None or dictMarker.get("bMarkerUnreadable"):
            continue
        dictResult[iIndex] = hashStaleness.fdictMatchedPathsByRun(
            dictMarker, dictHashEntries,
        )
    return dictResult


def fdictContentVouchedPathsByStep(dictMarkersByStep, dictMatchedPathsByStep):
    """Return ``{iStepIndex: set of paths}`` the newest run vouches for by content.

    A path is listed when the step's NEWEST test run recorded its
    digest and this poll measured the same bytes. Such a file's mtime
    may move without its content changing (a checkout, a touch, a
    byte-identical redraw), and the poll does not report it modified.
    """
    from . import testMarkerContract
    dictResult = {}
    for iIndex, dictMatchedByRun in (dictMatchedPathsByStep or {}).items():
        sNewestRunId = testMarkerContract.ftLatestRun(
            (dictMarkersByStep or {}).get(iIndex))[0]
        dictResult[iIndex] = set(dictMatchedByRun.get(sNewestRunId) or ())
    return dictResult


def fdictWithSignedOffPlots(dictWorkflow, dictContentVouchedByStep, filesPoll):
    """Return the vouched sets, each joined by files whose bytes match the sign-off.

    A file the sign-off covers (a plot, or a plot-less step's data
    output) is vouched for when the poll snapshot hashed it to exactly
    the SHA-256 the sign-off recorded; an unsampled or unreadable file
    vouches for nothing.
    """
    from . import hashStaleness
    dictHashEntries = hashStaleness.fdictHashEntriesOfSnapshot(filesPoll)
    dictResult = {}
    for iIndex, dictStep in enumerate(dictWorkflow.get("listSteps", [])):
        setVouched = set((dictContentVouchedByStep or {}).get(iIndex) or ())
        dictAttested = (dictStep.get("dictVerification") or {}).get(
            S_USER_VERIFIED_HASHES_KEY) or {}
        for sPath, sSha256 in dictAttested.items():
            if sSha256 and (dictHashEntries.get(sPath) or {}).get(
                "sSha256") == sSha256:
                setVouched.add(sPath)
        if setVouched:
            dictResult[iIndex] = setVouched
    return dictResult


def _flistWithoutContentVouched(listAbsolutePaths, setVouched, sRepoRoot):
    """Return the paths whose bytes no recorded digest vouches for."""
    from .pathContract import fsAbsToRepoRelative
    if not setVouched:
        return list(listAbsolutePaths)
    return [
        sPath for sPath in listAbsolutePaths
        if fsAbsToRepoRelative(sPath, sRepoRoot) not in setVouched]


def _fdictDropContentVouchedChanges(
    dictChangedFiles, dictContentVouchedByStep, sRepoRoot,
):
    """Return the mtime changes left once content-vouched paths are dropped."""
    from .pathContract import fsAbsToRepoRelative
    dictResult = {}
    for iIndex, listPaths in dictChangedFiles.items():
        setVouched = dictContentVouchedByStep.get(iIndex) or set()
        listKept = [
            sPath for sPath in listPaths
            if fsAbsToRepoRelative(sPath, sRepoRoot) not in setVouched]
        if listKept:
            dictResult[iIndex] = listKept
    return dictResult


def fdictOutputMtimesByStep(dictWorkflow, dictRepoRelativeModTimes):
    """Return ``{iStepIndex: {sRepoRelPath: fMtime}}`` for declared outputs.

    Each step's declared data and plot files, resolved by
    ``fsStepFileRepoRelative``, with the mtime the poll measured; a
    path the poll could not stat is left out, as it was from the
    per-step maximum this replaces for test freshness.
    """
    dictResult = {}
    for iIndex, dictStep in enumerate(dictWorkflow.get("listSteps", [])):
        dictMtimes = {}
        for sFile in (dictStep.get("saOutputDataFiles", []) or []) + (
            dictStep.get("saPlotFiles", []) or []
        ):
            if not sFile:
                continue
            sRelative = fsStepFileRepoRelative(dictWorkflow, dictStep, sFile)
            if sRelative in dictRepoRelativeModTimes:
                dictMtimes[sRelative] = float(
                    dictRepoRelativeModTimes[sRelative])
        dictResult[iIndex] = dictMtimes
    return dictResult


def fdictHashDriftToInvalidate(dictWorkflow, dictMarkerVerdicts, filesPoll):
    """Return ``{iStepIndex: [paths]}`` of marker drift that invalidates.

    A file the container reports missing invalidates only a step that
    claims results: a sign-off (current or stale) or a passing test.
    A step with neither -- every step after Clean Outputs -- claims
    nothing about its outputs, so their absence is the expected state,
    not a modification; reporting it marked each cleaned step "changed
    after you verified" on every poll (researcher-reported,
    2026-10-13). Dropping it cannot lift a step to Level 1, which
    requires the sign-off. A digest that DIFFERS always invalidates.
    """
    from . import hashStaleness
    dictHashEntries = hashStaleness.fdictHashEntriesOfSnapshot(filesPoll)
    listSteps = dictWorkflow.get("listSteps", [])
    dictResult = {}
    for iIndex, dictVerdicts in dictMarkerVerdicts.items():
        listDrifted = dictVerdicts["listDrifted"]
        if 0 <= iIndex < len(listSteps) and not _fbStepClaimsResults(
            listSteps[iIndex],
        ):
            listDrifted = [
                sPath for sPath in listDrifted
                if not (dictHashEntries.get(sPath) or {}).get("bMissing")
            ]
        if listDrifted:
            dictResult[iIndex] = listDrifted
    return dictResult


def _fbStepClaimsResults(dictStep):
    """Return True if the step holds a sign-off or a passing test."""
    dictVerification = dictStep.get("dictVerification") or {}
    if dictVerification.get("sUser") in ("passed", "stale"):
        return True
    listTestKeys = ["sUnitTest"] + [
        sVerifKey for _sCatKey, sVerifKey in _LIST_CATEGORY_KEYS
    ]
    return any(
        dictVerification.get(sKey) in _SET_PASSED_TEST_STATES
        for sKey in listTestKeys
    )


def _fdictVerdictsForOneMarker(dictMarker, dictHashEntries):
    """Judge a marker's runs, or call an unreadable marker unknown.

    A marker the poll could not read (it was over the batched read's
    ceiling) says nothing about any file, so its step is unknown, and
    the file that could not be read is the one named.
    """
    from . import hashStaleness
    if dictMarker.get("bMarkerUnreadable"):
        return {
            "listDrifted": [], "listUnknown": [dictMarker["sMarkerPath"]],
            "dictRunVerdicts": {},
        }
    return hashStaleness.fdictVerdictsForMarkerRuns(
        dictMarker, dictHashEntries,
    )


def _fdictMarkerForStep(dictStep, iIndex, dictMarkersByStep):
    """Return the marker iff its ``sLabel`` and ``sDirectory`` match the live step."""
    dictMarker = dictMarkersByStep.get(iIndex)
    if not isinstance(dictMarker, dict):
        return None
    if not _fbMarkerIdentityMatchesStep(dictStep, dictMarker):
        return None
    return dictMarker


def _fbMarkerIdentityMatchesStep(dictStep, dictMarker):
    """Return True iff marker label/directory agree with the live step."""
    sLiveLabel = dictStep.get("sLabel", "")
    sLiveDirectory = dictStep.get("sDirectory", "")
    sMarkerLabel = dictMarker.get("sLabel", "")
    sMarkerDirectory = dictMarker.get("sDirectory", "")
    if sLiveLabel and sMarkerLabel and sLiveLabel != sMarkerLabel:
        return False
    if sLiveDirectory and sMarkerDirectory:
        if _fsRepoRelDirectory(sLiveDirectory) != sMarkerDirectory:
            return False
    return True


def _fsRepoRelDirectory(sDirectory):
    """Strip a leading slash so live and marker directories compare cleanly."""
    if not sDirectory:
        return ""
    return sDirectory.lstrip("/")


def _fdictHashStaleAbsPathsByStep(
    dictHashStaleByStep, dictWorkflow, dictVars,
):
    """Translate hash-stale repo-rel paths to absolute container paths.

    Marker hashes are keyed by *repo-relative* paths (the conftestManager
    template's ``_fsRepoRelFromFile`` writes them), so we join
    each entry directly against the project repo root rather than
    re-joining the step directory.
    """
    sRepoRoot = _fsResolveRepoRoot(dictWorkflow, dictVars)
    dictResult = {}
    for iIndex, listRelPaths in dictHashStaleByStep.items():
        dictResult[iIndex] = [
            _fsAbsFromRepoRelative(sRelPath, sRepoRoot)
            for sRelPath in listRelPaths
        ]
    return dictResult


def _fsResolveRepoRoot(dictWorkflow, dictVars):
    """Pick the repo root from ``dictVars`` first, falling back to workflow."""
    sFromVars = (dictVars or {}).get("sRepoRoot", "")
    if sFromVars:
        return sFromVars
    return dictWorkflow.get("sProjectRepoPath", "")


def _fsAbsFromRepoRelative(sRepoRelPath, sRepoRoot):
    """Join a repo-relative posix path against the project repo root."""
    if posixpath.isabs(sRepoRelPath) or not sRepoRoot:
        return sRepoRelPath
    return posixpath.join(sRepoRoot, sRepoRelPath)


def _fdictUnionChangedFiles(dictMtimeChanged, dictHashStaleAbs):
    """Return per-step deduped union of mtime-changed and hash-stale paths."""
    setKeys = set(dictMtimeChanged.keys()) | set(dictHashStaleAbs.keys())
    dictResult = {}
    for iIndex in setKeys:
        setPaths = set(dictMtimeChanged.get(iIndex, []))
        setPaths.update(dictHashStaleAbs.get(iIndex, []))
        dictResult[iIndex] = sorted(setPaths)
    return dictResult


def _fdictDetectAndInvalidate(
    dictCtx, sContainerId, dictWorkflow, dictNewModTimes,
    dictVars=None, dictHashStaleByStep=None, bPipelineRunning=None,
    dictContentVouchedByStep=None,
):
    """Detect mtime drift, merge the hash drift given, and invalidate.

    ``dictHashStaleByStep`` is ``{iStepIndex: [repo-relative paths]}``
    of the files a marker's digest proved drifted (see
    :func:`fdictMarkerVerdictsByStep`); it is computed from the poll
    snapshot by the caller, so this function reads no file. An mtime
    change to a path in ``dictContentVouchedByStep`` (see
    :func:`fdictContentVouchedPathsByStep`) is not a modification: the
    same bytes earn the same verdict, for data and plots alike.
    """
    dictChangedFiles = _fdictDropContentVouchedChanges(
        _fdictDetectChangedFiles(
            dictCtx, sContainerId, dictWorkflow,
            dictNewModTimes, dictVars,
            bPipelineRunning=bPipelineRunning,
        ),
        dictContentVouchedByStep or {},
        _fsResolveRepoRoot(dictWorkflow, dictVars),
    )
    dictHashStaleByStep = dictHashStaleByStep or {}
    if not dictChangedFiles and not dictHashStaleByStep:
        return {}
    dictInvalidated = _fdictApplyInvalidationFromDrifts(
        dictWorkflow, dictChangedFiles, dictHashStaleByStep,
        dictNewModTimes, dictVars,
    )
    dictCtx["save"](sContainerId, dictWorkflow)
    return dictInvalidated


def _fdictApplyInvalidationFromDrifts(
    dictWorkflow, dictChangedFiles, dictHashStaleByStep,
    dictNewModTimes, dictVars,
):
    """Merge mtime + hash drift and invalidate affected steps in-place."""
    sRepoRoot = dictWorkflow.get("sProjectRepoPath", "")
    dictHashStaleAbs = _fdictHashStaleAbsPathsByStep(
        dictHashStaleByStep, dictWorkflow, dictVars,
    )
    dictUnionChanged = _fdictUnionChangedFiles(
        dictChangedFiles, dictHashStaleAbs,
    )
    return _fdictInvalidateAffectedSteps(
        dictWorkflow, dictUnionChanged, dictNewModTimes, sRepoRoot,
    )


def _fdictStatPaths(connectionDocker, sContainerId, listPaths):
    """Return {sAbsPath: sMtime} for paths that exist; one typed read."""
    dictModTimes, _sFingerprint = _ftStatAndFingerprint(
        connectionDocker, sContainerId, listPaths, "",
    )
    return dictModTimes


def _ftStatAndFingerprint(
    connectionDocker, sContainerId, listPaths, sFingerprintPath,
):
    """Return ``({sAbsPath: sMtime}, sFingerprint)`` from typed reads.

    TWO TYPED READS, and it used to be a container WRITE plus an exec.
    The write existed only to carry the path list: a shell argv will
    not hold a thousand paths, so the poll pushed them into
    ``/tmp/vaibifyPoll.list`` and ran ``xargs -a`` over it. A typed
    read embeds the list as a Python literal instead, so the file is
    gone — and with it the dashboard's only container mutation on a
    timer, which is what kept this route outside the commit-guard
    boundary. The round-trip count is unchanged: the tar push was
    itself a round-trip.

    The fingerprint is its own read rather than a second slot in the
    first program. The two are read microseconds apart now instead of
    inside one shell, which is not a weaker guarantee than it looks:
    the old command ran ``stat`` and ``sha256sum`` sequentially too,
    so there was never an instant at which both were true at once.

    A container that vanishes mid-poll answers empty rather than
    raising, as before — the panel's next tick will find it gone.
    """
    if not listPaths and not sFingerprintPath:
        return {}, ""
    try:
        dictModTimes = connectionDocker.fdictStatPathMtimes(
            sContainerId, listPaths,
        )
        sFingerprint = (
            connectionDocker.fsHashContainerFileSha256(
                sContainerId, sFingerprintPath,
            )
            if sFingerprintPath else ""
        )
    except Exception as error:
        if not fbErrorMeansContainerUnreachable(error):
            raise
        logger.info(
            "container vanished mid-poll, container=%s", sContainerId,
        )
        return {}, ""
    return dictModTimes, sFingerprint


def _flistEvictAbsentKeys(dictAll, setKeysToKeep):
    """Drop and return cache keys that aren't in setKeysToKeep."""
    listEvicted = [
        sKey for sKey in list(dictAll.keys())
        if sKey not in setKeysToKeep
    ]
    for sKey in listEvicted:
        dictAll.pop(sKey, None)
    return listEvicted


# Authoritative list of every container-id-keyed dict that lives on
# the shared ``dictCtx`` and grows once per container forever unless
# swept. Two side effects:
#   1. ``fsetSweepAllContainerCaches`` iterates this list to evict stale
#      keys from each dict in lockstep with the running-container set.
#   2. ``fdictBuildContext`` in ``pipelineServer`` initializes most of
#      these keys eagerly. ``dictManifestShaCache`` is the exception:
#      ``pipelineRoutes`` lazily ``setdefault``s it on first access, so
#      it may legitimately be absent from ``dictCtx`` at sweep time.
#      The sweep tolerates that by skipping any name that does not
#      resolve to a dict — adding a new container-keyed cache means
#      appending it here AND either initializing it in
#      ``fdictBuildContext`` or relying on the same isinstance guard.
# ``dictPipelineStateLocks`` is evicted via the dedicated lock helper
# (``pipelineState.fnEvictStateLockForContainer``) so the asyncio.Lock
# objects are released cleanly rather than dropped raw, and is omitted
# from this plain-dict list for that reason.
_LIST_CONTAINER_KEYED_CACHES = (
    "workflows",
    "paths",
    "containerUsers",
    "pipelineTasks",
    "dictLastRunByProject",
    "sourceCodeDeps",
    "dictDependencyScanFlights",
    "lastSelfWriteFingerprints",
    "lastDiscoveredWorkflows",
    "dictSyncEpochs",
    "dictWorkflowEpochs",
    "dictManifestShaCache",
    "dictPreviousModTimes",
    "dictPreviousModTimeProjects",
    "dictLiveImageIdentities",
    "dictPinnedImagePresence",
    "dictProjectCreationRequests",
    "dictWorkflowEpochOrigins",
    "dictResearcherNotices",
    "dictNewestResearcherNoticeId",
    "dictResearcherNoticeOnceKeys",
)


def fsetSweepAllContainerCaches(dictCtx, listRunningContainers):
    """Fan eviction across every per-container cache vaibify keeps.

    Without one coordinator the docker-substrate cache, the state-lock
    dict, and the file-status cache drift out of phase: a container
    that has been gone for hours can still hold an asyncio.Lock or a
    workflow snapshot while the docker handle has already been
    evicted. Call this from the same place that refreshes the running
    list (e.g. the registry route, the periodic background sweep) so
    all sweeps see one consistent snapshot. Returns the union of
    evicted container ids.

    HOST projects are outside this sweep's jurisdiction, exempted HERE
    so every caller is covered: the running list is Docker's answer,
    and a host project is never a Docker container, so sweeping on
    that list alone evicted every host project's workflow ~60 s after
    it was opened. The dashboard kept rendering from its own copy
    while the server had forgotten the project — cache-dependent
    routes answered "no project open" and, once dispatch read the
    live cache, Run was turned away as "Not connected" (found live
    2026-08-12, root-caused 2026-08-14). A host resource's lifetime is
    its registry entry, not any container's.
    """
    setRunning = set(listRunningContainers or [])
    setEvicted = set()
    if dictCtx is None:
        return setEvicted
    setRunning |= _fsetRegisteredHostResourceKeys(dictCtx)
    setEvicted |= _fsetSweepPlainDicts(dictCtx, setRunning)
    setEvicted |= _fsetSweepStateLocks(dictCtx, setRunning)
    setEvicted |= _fsetSweepInteractiveContexts(setRunning)
    _fnFanOutToSiblingModules(dictCtx, setRunning)
    if setEvicted:
        # Logged BY NAME: an eviction of a project somebody has open
        # surfaces later as an unexplained "no project is open"
        # refusal, and a silent eviction cost a full afternoon of
        # remote diagnosis (2026-08-14) because nothing recorded the
        # moment the cache changed.
        logging.getLogger("vaibify").info(
            "Container sweep evicted cached sessions: %s",
            sorted(setEvicted),
        )
    return setEvicted


def _fsetRegisteredHostResourceKeys(dictCtx):
    """Return every cached key that names a registered HOST project.

    Consulted per sweep rather than cached: a project can be
    registered or re-registered between ticks, and a stale "not a
    host project" answer is an eviction. The candidate population is
    every key any swept cache holds — including the state locks and
    the module-global interactive contexts — so a host key cannot be
    spared in one cache and swept from another.
    """
    from vaibify.config.registryManager import fbIsHostProject
    from .pipelineServer import DICT_INTERACTIVE_CONTEXTS_BY_CONTAINER
    setCandidates = set()
    for sCacheName in _LIST_CONTAINER_KEYED_CACHES:
        dictCache = dictCtx.get(sCacheName)
        if isinstance(dictCache, dict):
            setCandidates |= set(dictCache.keys())
    setCandidates |= set(
        (dictCtx.get("dictPipelineStateLocks") or {}).keys(),
    )
    setCandidates |= set(DICT_INTERACTIVE_CONTEXTS_BY_CONTAINER.keys())
    return {
        sResourceId for sResourceId in setCandidates
        if fbIsHostProject(sResourceId)
    }


def _fsetSweepPlainDicts(dictCtx, setRunning):
    """Evict stale keys from every dict named in _LIST_CONTAINER_KEYED_CACHES."""
    setEvicted = set()
    for sCacheName in _LIST_CONTAINER_KEYED_CACHES:
        dictCache = dictCtx.get(sCacheName)
        if not isinstance(dictCache, dict):
            continue
        for sContainerId in list(dictCache.keys()):
            if sContainerId not in setRunning:
                dictCache.pop(sContainerId, None)
                setEvicted.add(sContainerId)
    return setEvicted


def _fsetSweepStateLocks(dictCtx, setRunning):
    """Evict pipeline-state asyncio locks for absent containers."""
    setEvicted = set()
    dictLocks = dictCtx.get("dictPipelineStateLocks") or {}
    for sContainerId in list(dictLocks.keys()):
        if sContainerId not in setRunning:
            pipelineState.fnEvictStateLockForContainer(
                dictCtx, sContainerId,
            )
            setEvicted.add(sContainerId)
    return setEvicted


def _fsetSweepInteractiveContexts(setRunning):
    """Evict module-level interactive-context registrations for absent ids.

    ``DICT_INTERACTIVE_CONTEXTS_BY_CONTAINER`` is published from
    ``fnPipelineMessageLoop``'s own ``finally`` block, but a crashed
    container that never reaches the finally (process kill, ws abort)
    can leak its registration; this sweep is the safety net.
    """
    setEvicted = set()
    try:
        from . import pipelineServer
    except ImportError:
        return setEvicted
    dictContexts = getattr(
        pipelineServer, "DICT_INTERACTIVE_CONTEXTS_BY_CONTAINER", None,
    )
    if not isinstance(dictContexts, dict):
        return setEvicted
    for sContainerId in list(dictContexts.keys()):
        if sContainerId not in setRunning:
            dictContexts.pop(sContainerId, None)
            setEvicted.add(sContainerId)
    return setEvicted


def _fnFanOutToSiblingModules(dictCtx, setRunning):
    """Notify sibling modules (docker pool, host incidents) of the sweep.

    Each fan-out is wrapped so a missing module or one-off failure
    cannot abort the rest of the sweep.
    """
    connectionDocker = dictCtx.get("docker") if dictCtx else None
    if connectionDocker is not None:
        try:
            connectionDocker.fnEvictAbsentContainers(setRunning)
        except Exception:
            logging.getLogger("vaibify").debug(
                "fnEvictAbsentContainers failed during sweep",
                exc_info=True,
            )
    try:
        from . import hostIncidents
    except ImportError:
        return
    _fnEvictHostIncidentBuckets(hostIncidents, setRunning)


def _fnEvictHostIncidentBuckets(moduleHostIncidents, setRunning):
    """Drop per-container incident deques for ids no longer running."""
    dictIncidents = getattr(
        moduleHostIncidents, "_dictHostIncidents", None,
    )
    if not isinstance(dictIncidents, dict):
        return
    for sContainerId in list(dictIncidents.keys()):
        if sContainerId not in setRunning:
            moduleHostIncidents.fnEvictHostIncidentsForContainer(
                sContainerId,
            )


def _fdictGetModTimes(connectionDocker, sContainerId, listPaths):
    """Return {sAbsPath: sMtime} for each polled path that exists.

    Stats every requested path directly in one typed read via
    ``_fdictStatPaths``. The previous design indirected through
    a parent-directory mtime cache so unchanged subtrees could skip
    per-child stat, but POSIX does not bump a directory's mtime when
    an existing child is rewritten in place — only add/remove/rename
    do. Out-of-band in-place edits (an in-container agent rewriting
    ``project.json`` or a step script through the ``Edit`` tool,
    ``vim :w``, ``sed -i`` on some platforms) therefore left the cache
    returning the pre-edit mtime, and the reload detector / "step
    source modified" invalidation silently no-op'd. Stat-the-children
    directly removes the silent-stale failure mode at the cost of one
    extra path-list per poll (still one round-trip).
    """
    if not listPaths:
        return {}
    return _fdictStatPaths(
        connectionDocker, sContainerId, listPaths,
    )


def ftGetModTimesAndFingerprint(
    connectionDocker, sContainerId, listPaths, sFingerprintPath,
):
    """Return ``(dictModTimes, sFingerprint)`` from the poll's reads.

    Same contract as :func:`_fdictGetModTimes` plus the sha256 content
    fingerprint of ``sFingerprintPath``, so the workflow reload
    detector's content comparison costs one typed read rather than a
    poll of its own.
    """
    return _ftStatAndFingerprint(
        connectionDocker, sContainerId, listPaths, sFingerprintPath,
    )


# ---------------------------------------------------------------------------
# Auto Archive: full-verification transition trigger
# ---------------------------------------------------------------------------

# fbStepUserApproved, fbStepTimingClean, fbStepTestsPassing are re-exported
# from vaibify.reproducibility.stepPredicates (imported at module top) so
# existing callers continue to import them from this module.


def flistStepRemoteFiles(dictWorkflow, iStepIndex, sService):
    """Return repo-relative paths for a step's files tracked on sService.

    ``sService`` is "Overleaf" or "Zenodo". Files are enumerated from
    the step's saPlotFiles + saOutputDataFiles, resolved against the repo
    root, then filtered by the matching b<Service> flag in
    dictSyncStatus.
    """
    listSteps = dictWorkflow.get("listSteps", [])
    if iStepIndex < 0 or iStepIndex >= len(listSteps):
        return []
    sBoolKey = f"b{sService}"
    sRepoRoot = dictWorkflow.get("sProjectRepoPath", "")
    dictSyncStatus = dictWorkflow.get("dictSyncStatus", {}) or {}
    dictVars = _fdictBuildFileStatusVars(dictWorkflow)
    listResolved = _flistResolveStepPaths(
        listSteps[iStepIndex], dictVars,
    )
    listResult = []
    for sAbs in listResolved:
        sRel = workflowManager.fsToSyncStatusKey(sAbs, sRepoRoot)
        dictEntry = workflowManager.fdictLookupSyncEntry(
            dictSyncStatus, sRel, sRepoRoot,
        )
        if dictEntry and dictEntry.get(sBoolKey):
            listResult.append(sRel)
    return listResult


def _fsBoundAutoArchiveTarget(connectionDocker, sContainerId, dictWorkflow, sService):
    """Return the researcher-confirmed target for an unattended push, or ''.

    The auto-archive spends the researcher's token with nobody watching,
    so its target comes from the host-side binding record and never
    from ``project.json``, which the in-container agent can edit. A
    missing or disagreeing binding is logged and refuses the push; the
    manual sync UI, which names the disagreement, is the recovery path.
    """
    from fastapi import HTTPException
    from . import remoteBindingContext
    dictCtx = {"docker": connectionDocker}
    try:
        if sService == "overleaf":
            return remoteBindingContext.fsRequireBoundOverleafProjectId(
                dictCtx, sContainerId, dictWorkflow,
            )
        return remoteBindingContext.fdictRequireBoundZenodoTarget(
            dictCtx, sContainerId, dictWorkflow, "project",
        )["sInstance"]
    except HTTPException as error:
        logging.getLogger("vaibify").warning(
            "Auto Archive: %s push refused: %s", sService,
            (error.detail or {}).get("sMessage", "")
            if isinstance(error.detail, dict) else error.detail,
        )
        return ""


def _fbPushOverleafForAutoArchive(
    connectionDocker, sContainerId, dictWorkflow, listFiles,
):
    """Push files to Overleaf for the auto-archive flow."""
    from . import syncDispatcher
    if not listFiles:
        return False
    sProjectId = _fsBoundAutoArchiveTarget(
        connectionDocker, sContainerId, dictWorkflow, "overleaf",
    )
    if not sProjectId:
        return False
    sTargetDirectory = dictWorkflow.get(
        "sOverleafTargetDirectory", ""
    )
    iExit, _sOut = syncDispatcher.ftResultPushToOverleaf(
        connectionDocker, sContainerId,
        listFiles, sProjectId, sTargetDirectory,
        dictWorkflow,
    )
    if iExit != 0:
        return False
    workflowManager.fnUpdateSyncStatus(
        dictWorkflow, listFiles, "Overleaf",
    )
    return True


def _fbArchiveZenodoForAutoArchive(
    connectionDocker, sContainerId, dictWorkflow, listFiles,
):
    """Archive files to Zenodo for the auto-archive flow."""
    from . import syncDispatcher
    from ..reproducibility import syncBookkeeping
    if not listFiles:
        return False
    sZenodoService = _fsBoundAutoArchiveTarget(
        connectionDocker, sContainerId, dictWorkflow, "zenodo",
    )
    if not sZenodoService:
        return False
    # The same local refusal the manual archive raises. Unattended,
    # the remote 404 would land in a log nobody reads and the
    # auto-archive would report a failure with no cause attached.
    sRefusal = syncBookkeeping.fsDescribeCrossInstanceParent(
        dictWorkflow, sZenodoService,
    )
    if sRefusal:
        logging.getLogger("vaibify").warning(
            "Auto Archive: Zenodo archive refused: %s", sRefusal,
        )
        return False
    iParentDepositId = syncBookkeeping.fiResolveZenodoParentDepositId(
        dictWorkflow,
    )
    iExit, _sOut = syncDispatcher.ftResultArchiveToZenodo(
        connectionDocker, sContainerId,
        sZenodoService, listFiles, None, iParentDepositId,
    )
    if iExit != 0:
        return False
    workflowManager.fnUpdateSyncStatus(
        dictWorkflow, listFiles, "Zenodo",
    )
    _fnPersistAutoArchiveZenodoDigests(
        connectionDocker, sContainerId, dictWorkflow,
        listFiles, sZenodoService,
    )
    return True


def _fnPersistAutoArchiveZenodoDigests(
    connectionDocker, sContainerId, dictWorkflow,
    listFiles, sZenodoService,
):
    """Best-effort post-archive digest stamping for the auto-archive flow.

    Failures are logged and swallowed: the archive itself already
    succeeded, so the auto-archive return value should reflect that
    rather than the digest snapshot. A missing digest stamp leaves the
    badge as drifted, which is the honest state.
    """
    try:
        dictDigests = _fdictAutoArchiveZenodoDigests(
            connectionDocker, sContainerId, dictWorkflow, listFiles,
        )
        workflowManager.fnUpdateZenodoDigests(
            dictWorkflow, dictDigests, sZenodoService=sZenodoService,
        )
    except Exception as errorCaught:
        logging.getLogger("vaibify").warning(
            "Auto Archive: Zenodo digest stamp failed: %s", errorCaught,
        )


def _fdictAutoArchiveZenodoDigests(
    connectionDocker, sContainerId, dictWorkflow, listFiles,
):
    """Compute post-archive blob SHAs scoped to the workflow's repo.

    Mirrors ``syncRoutes._fdictComputePostArchiveZenodoDigests``;
    duplicated here so the auto-archive path does not import a
    route-private helper.
    """
    from . import containerGit
    sRepo = dictWorkflow.get("sProjectRepoPath", "")
    if not sRepo:
        return {}
    listRepoRel = [
        workflowManager.fsToSyncStatusKey(sPath, sRepo)
        for sPath in listFiles
    ]
    dictShas = containerGit.fdictComputeBlobShasInContainer(
        connectionDocker, sContainerId, listRepoRel, sWorkspace=sRepo,
    )
    return {
        sPath: dictShas.get(
            workflowManager.fsToSyncStatusKey(sPath, sRepo), "",
        )
        for sPath in listFiles
    }


def _ffilesForWorkflowRepo(dictWorkflow, connectionDocker, sContainerId):
    """Return the repo-file adapter for the workflow's project repo.

    ``sProjectRepoPath`` is a *container* path, so the honest adapter is a
    ``ContainerRepoFiles`` whenever a docker connection is in hand. Without one
    (legacy callers, unit tests on host clones) the raw path string is returned
    (a misnaming tracked in LIST_REVIEW_TRACKED_MISNAMINGS) and the
    reproducibility entry points' dual-accept wraps it in a host adapter.
    """
    sProjectRepoPath = dictWorkflow.get("sProjectRepoPath", "")
    from vaibify.config.connectionAvailability import (
        fbDockerReachable,
    )
    if not fbDockerReachable(connectionDocker) or not sContainerId:
        return sProjectRepoPath
    from vaibify.reproducibility.repoFiles import ContainerRepoFiles
    return ContainerRepoFiles(
        connectionDocker, sContainerId, sProjectRepoPath,
    )


def _fnRefreshEnvelopeIfLevel1(
    dictWorkflow, sContainerId=None, connectionDocker=None,
):
    """Regenerate the L3 reproducibility envelope on L1 transition.

    Called from the same hook that drives auto-archive. Failures are
    logged and swallowed — the manifest is best-effort here; the
    manual Archive button remains the recovery path. The envelope is
    regenerated regardless of bAutoArchive so the local repo always
    reflects the latest verified state. ``sContainerId`` is threaded
    through so the Tier 3 environment.json (which requires the
    running container's image digest) is written, not silently
    skipped. With ``connectionDocker`` supplied the envelope is read
    and written *inside the container*, where the project repo lives.
    """
    from vaibify.reproducibility import gitEvidence
    from vaibify.reproducibility.levelGates import fbAtLeastLevel1
    filesRepo = _ffilesForWorkflowRepo(
        dictWorkflow, connectionDocker, sContainerId,
    )
    if not fbAtLeastLevel1(dictWorkflow, filesRepo):
        return
    # Never over somebody else's manifest. A clone crosses Level 1
    # the moment its reader approves the steps, and this refresh then
    # replaced the AUTHOR's MANIFEST.sha256, lock and envelope with the
    # reader's own -- silently, so the manifest check went on passing
    # against a self-comparison (researcher-reported, 2026-09-13). A
    # git that cannot say whose manifest it is refuses too.
    sOwnership = gitEvidence.fsManifestOwnershipForRepoFiles(filesRepo)
    if sOwnership != gitEvidence.S_MANIFEST_OWNERSHIP_OWN:
        logger.warning(
            "L1-transition envelope refresh skipped: the manifest at HEAD "
            "is %s; regenerate explicitly if you mean to replace it",
            sOwnership,
        )
        return
    try:
        from vaibify.reproducibility import dataArchiver
        dataArchiver.fdictGenerateReproducibilityEnvelope(
            filesRepo, dictWorkflow,
            sContainerName=sContainerId,
            listHostBinaries=dictWorkflow.get("saHostBinaries"),
        )
    except Exception as error:
        logger.warning(
            "L1-transition envelope refresh failed: %s", error,
        )


def _fnDispatchEnvelopeRefreshIfPromoted(
    dictWorkflow, sContainerId, bPromoted, connectionDocker=None,
):
    """Refresh L3 envelope on the L0->L1 transition.

    Runs BEFORE the ``bAutoArchive`` gate in the caller — the local
    repo's manifest must reflect the latest verified state regardless
    of whether the researcher opted into automatic remote pushes.
    Auto-archive trap: do not collapse this into the bAutoArchive
    branch.
    """
    if bPromoted:
        _fnRefreshEnvelopeIfLevel1(
            dictWorkflow, sContainerId, connectionDocker,
        )


def _fbDispatchOverleafAutoPush(
    connectionDocker, sContainerId, dictWorkflow, iStepIndex,
):
    """Push the step's Overleaf-tracked files; True iff anything was pushed.

    The exception handler stays in this dispatcher: a failure must
    surface in logs but never block the auto-archive caller, so the
    manual sync UI remains the recovery path.
    """
    listOverleaf = flistStepRemoteFiles(
        dictWorkflow, iStepIndex, "Overleaf",
    )
    if not listOverleaf:
        return False
    try:
        return _fbPushOverleafForAutoArchive(
            connectionDocker, sContainerId, dictWorkflow, listOverleaf,
        )
    except Exception as error:
        logger.warning(
            "Auto Archive: Overleaf push failed for step %d: %s",
            iStepIndex, error,
        )
        return False


def _fbDispatchZenodoAutoArchive(
    connectionDocker, sContainerId, dictWorkflow, iStepIndex,
):
    """Archive the step's Zenodo-tracked files; True iff anything was archived.

    Same swallow-and-log policy as the Overleaf dispatcher.
    """
    listZenodo = flistStepRemoteFiles(
        dictWorkflow, iStepIndex, "Zenodo",
    )
    if not listZenodo:
        return False
    try:
        return _fbArchiveZenodoForAutoArchive(
            connectionDocker, sContainerId, dictWorkflow, listZenodo,
        )
    except Exception as error:
        logger.warning(
            "Auto Archive: Zenodo push failed for step %d: %s",
            iStepIndex, error,
        )
        return False


def fbMaybeAutoArchive(
    connectionDocker, sContainerId, dictWorkflow, iStepIndex,
    iProofLevelBefore,
):
    """Push step's tracked files to Overleaf/Zenodo on L1 transition.

    SYNCHRONOUS by carrier requirement: it reads whether the project
    is at Level 1 (``fiComputeProofLevelUpToOne`` -- the full ladder
    hashed every published file for an answer only the crossing of 1
    reads) then writes the L3 envelope and pushes, so an
    enforced-branch caller must run it inside a carrier admission, and
    mode (b)'s worker runs in a thread that cannot await.

    Fires only when this step's transition promoted the workflow to
    ``iProofLevel >= 1`` (was below 1, is now at or above) AND the
    workflow's bAutoArchive setting is True. Pushes never block the
    caller: failures are logged and the manual sync UI remains the
    recovery path. Returns True when at least one remote was pushed
    (callers use this to know whether to refresh badges).

    Also refreshes the L3 reproducibility envelope (MANIFEST.sha256 +
    requirements.lock + .vaibify/environment.json) when this step's
    transition leaves the workflow at L1 or higher. The refresh runs
    independently of bAutoArchive so the local repo's manifest always
    reflects the latest fully-verified state.
    """
    from vaibify.reproducibility.levelGates import (
        fiComputeProofLevelUpToOne,
    )
    filesRepo = _ffilesForWorkflowRepo(
        dictWorkflow, connectionDocker, sContainerId,
    )
    iLevelNow = fiComputeProofLevelUpToOne(dictWorkflow, filesRepo)
    bPromoted = iProofLevelBefore < 1 <= iLevelNow
    _fnDispatchEnvelopeRefreshIfPromoted(
        dictWorkflow, sContainerId, bPromoted, connectionDocker,
    )
    if not dictWorkflow.get("bAutoArchive") or not bPromoted:
        return False
    listSteps = dictWorkflow.get("listSteps", [])
    if iStepIndex < 0 or iStepIndex >= len(listSteps):
        return False
    bAnyPushed = _fbDispatchOverleafAutoPush(
        connectionDocker, sContainerId, dictWorkflow, iStepIndex,
    )
    bAnyPushed |= _fbDispatchZenodoAutoArchive(
        connectionDocker, sContainerId, dictWorkflow, iStepIndex,
    )
    return bAnyPushed


S_USER_VERIFIED_HASHES_KEY = "dictUserVerifiedHashes"


def ftCaptureSignOffHashes(dictWorkflow, dictStep, filesRepo):
    """Return ``(dictHashes, listUnhashed, listMissing)`` for a sign-off's files.

    ``dictHashes`` maps each covered file that hashed to its SHA-256;
    ``listUnhashed`` names every covered file that is missing,
    unreadable, unsampled, or answered with no hash; ``listMissing`` is
    the part of it the container reported deleted (``bMissing``), the
    only absence that is evidence. A capture is COMPLETE only when
    ``listUnhashed`` is empty: a partial map must never be taken for the
    whole, because a file it omits would then compare as "nothing to
    compare" rather than as a difference.
    """
    listPaths = flistStepSignedOffFilesRepoRelative(dictWorkflow, dictStep)
    if not listPaths:
        return {}, [], []
    try:
        dictEntries = filesRepo.fdictHashFiles(listPaths)
    except (OSError, KeyError, ValueError):
        # A control-plane refusal is not one of these, so it passes
        # through to the route rather than reading as an unreadable file.
        return {}, list(listPaths), []
    dictHashes = {}
    for sPath in listPaths:
        sSha256 = (dictEntries.get(sPath) or {}).get("sSha256")
        if sSha256:
            dictHashes[sPath] = sSha256
    listUnhashed = [s for s in listPaths if s not in dictHashes]
    return dictHashes, listUnhashed, [
        s for s in listUnhashed if (dictEntries.get(s) or {}).get("bMissing")]


def fsStepFileRepoRelative(dictWorkflow, dictStep, sFile):
    """Return one declared output of a step as a repo-relative path.

    THE resolution of a declared data or plot path, shared by the
    poll's per-path freshness, the sign-off capture and its content
    reconciliation: the workflow's variables are filled exactly as the
    runner fills them (``fdictBuildGlobalVariablesForRoot``, so
    ``{sPlotDirectory}`` names the repo's plot directory, never one
    under the step), a relative result is joined onto the step
    directory and then the repo root, and the repo root is stripped
    again. The container's marker plugin cannot import this and carries
    a mirror of it; a parity test holds the two together.
    """
    from .pathContract import fsAbsToRepoRelative
    sRepoRoot = dictWorkflow.get("sProjectRepoPath", "")
    dictVariables = workflowManager.fdictBuildGlobalVariablesForRoot(
        dictWorkflow, sRepoRoot)
    sAbsolute = _fsResolveStepFilePath(
        sFile, dictStep.get("sDirectory", ""), dictVariables)
    return fsAbsToRepoRelative(sAbsolute, sRepoRoot)


def flistStepSignedOffFilesRepoRelative(dictWorkflow, dictStep):
    """Return, repo-relative, the files a sign-off of this step covers.

    The declared plots; for a step that declares none, its declared
    data outputs (``fbSignOffCoversDataFiles``).
    """
    sKey = ("saOutputDataFiles" if fbSignOffCoversDataFiles(dictStep)
            else "saPlotFiles")
    listRelative = []
    for sFile in dictStep.get(sKey, []) or []:
        if not sFile:
            continue
        sRelative = fsStepFileRepoRelative(dictWorkflow, dictStep, sFile)
        if sRelative:
            listRelative.append(sRelative)
    return listRelative


def fbReconcileUserVerificationByContentHash(
    dictWorkflow, filesRepo, sRepoRoot,
):
    """Hold each sign-off to the bytes it attested; True when any step changed.

    A sign-off attests the exact bytes of every file it covers -- the
    declared plots, or, for a step with none, the declared data
    outputs -- recorded server-side at the moment of sign-off
    (``dictUserVerifiedHashes``, see ``stepRoutes``). Judged by content,
    never by clock:

    * ``passed`` with a recorded baseline goes ``stale`` on evidence of
      change: different bytes, a covered file the container reports
      deleted, or a change in which files are covered. A covered file
      vaibify could not hash proves nothing and leaves it ``passed``
      (ruled 2026-12-14). The baseline is KEPT as evidence of what was
      attested. It is never replaced by what is on disk now.
    * ``stale`` is restored to ``passed`` when a non-empty baseline
      matches every covered file again: the mtime moved (a git
      checkout stamps every file), the content did not.
    * A ``passed`` sign-off with NO baseline was made before baselines
      were recorded. A plot sign-off is recorded once, trusting the
      plots as they are on first use, and only from a COMPLETE
      capture; a capture missing a deleted plot makes it ``stale``,
      one missing only unanswered plots waits for a later poll. A data
      sign-off is never trusted on first use (ruled 2026-12-14): it
      goes ``stale``. A legacy sign-off made stale
      cannot heal, because there is nothing to match against; the
      researcher signs off again.

    Absence of the key means "never recorded"; a present ``{}`` means a
    step that covered no files was captured at sign-off. A plot-less
    step that declares data and carries ``{}`` was signed off before a
    sign-off recorded data, so its capture differs and it goes
    ``stale`` for good: the strict rule, by construction. Returns True
    when any step changed, so the caller can persist; this never saves.
    ``sRepoRoot`` is unused: every path resolves through
    ``fsStepFileRepoRelative`` from the workflow's own root.

    The AI Declaration step is EXCLUDED, explicitly: its ``stale`` is
    a latched verdict about OTHER steps' files, and only a new
    researcher sign-off may clear it (``declarationFreshness``).
    """
    from vaibify.reproducibility.aiDeclarationStep import (
        fbStepIsAiDeclaration,
    )
    del sRepoRoot
    bChanged = False
    for dictStep in dictWorkflow.get("listSteps", []) or []:
        if fbStepIsAiDeclaration(dictStep):
            continue
        dictVerification = dictStep.get("dictVerification") or {}
        if dictVerification.get("sUser") not in ("passed", "stale"):
            continue
        if _fbReconcileOneSignOff(dictWorkflow, dictStep, filesRepo):
            dictStep["dictVerification"] = dictVerification
            bChanged = True
    return bChanged


def _fbReconcileOneSignOff(dictWorkflow, dictStep, filesRepo):
    """Apply the content rule to one attested step; True when it changed."""
    dictVerification = dictStep["dictVerification"]
    dictCurrent, listUnhashed, listMissing = ftCaptureSignOffHashes(
        dictWorkflow, dictStep, filesRepo)
    bComplete = not listUnhashed
    bRecorded = S_USER_VERIFIED_HASHES_KEY in dictVerification
    dictRecorded = dictVerification.get(S_USER_VERIFIED_HASHES_KEY)
    bMatches = bRecorded and bComplete and dictCurrent == dictRecorded
    if dictVerification["sUser"] == "stale":
        if bMatches and dictRecorded:
            dictVerification["sUser"] = "passed"
            return True
        return False
    sVerdict = _fsPassedSignOffVerdict(
        dictStep, dictCurrent, listUnhashed, listMissing)
    if sVerdict == "record":
        dictVerification[S_USER_VERIFIED_HASHES_KEY] = dictCurrent
        return True
    if sVerdict == "keep":
        return False
    dictVerification["sUser"] = "stale"
    return True


def _fsPassedSignOffVerdict(dictStep, dictCurrent, listUnhashed, listMissing):
    """Return ``record``, ``keep`` or ``stale`` for a ``passed`` sign-off.

    Only evidence of change makes it stale (ruled 2026-12-14): a covered
    file the container reports deleted, a file whose bytes differ from
    the baseline, or a change in which files are covered. A covered file
    vaibify could not hash proves nothing and leaves the sign-off as it
    was; the marker lane reports such a step as unchecked. A sign-off
    with no baseline records a COMPLETE plot capture once, and a data
    sign-off with none is never trusted on first use.
    """
    dictVerification = dictStep["dictVerification"]
    if listMissing:
        return "stale"
    if S_USER_VERIFIED_HASHES_KEY not in dictVerification:
        if fbSignOffCoversDataFiles(dictStep):
            return "stale"
        return "keep" if listUnhashed else "record"
    dictRecorded = dictVerification[S_USER_VERIFIED_HASHES_KEY] or {}
    if set(dictRecorded) - set(dictCurrent) - set(listUnhashed):
        return "stale"
    if any(dictRecorded.get(sPath) != sSha256
           for sPath, sSha256 in dictCurrent.items()):
        return "stale"
    return "keep"
