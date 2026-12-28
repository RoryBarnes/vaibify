"""FastAPI application with REST and WebSocket routes for workflow viewing."""

import asyncio
import getpass
import hashlib
import json
import logging
import os
import posixpath
import re
import secrets
import signal
import time
import urllib.parse
from contextlib import asynccontextmanager

logger = logging.getLogger("vaibify")

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.middleware.base import BaseHTTPMiddleware
from typing import Dict, List, Optional

WORKSPACE_ROOT = "/workspace"

__all__ = [
    "fappCreateApplication",
    "fappCreateHubApplication",
    "fbIsAllowedHostHeader",
    "fdictBuildContext",
    "fdictCachedSourceCodeDeps",
    "fdictHandleConnect",
    "ffBuildResilientWsCallback",
    "fnDispatchAction",
    "fnHandlePipelineWs",
    "fnPipelineMessageLoop",
    "fnRejectNotConnected",
    "fnRejectTerminalStart",
    "fdictConfinedWriteKeywords",
    "fnRecordSelfWriteOfLoadedWorkflow",
    "fnRejectWriteDenylistedPath",
    "fnRunTerminalSession",
    "fnSignalTerminalAbnormalExit",
    "fnTerminalInputLoop",
    "fnTerminalReadLoop",
    "fsValidatePathWithinRoot",
    "fbHasAgentToken",
    "fbOriginIsLoopback",
    "fbValidateWebSocketOrigin",
    "fsContainerNameForId",
    "fsGetOriginHeader",
    "fdictExtractSettings",
    "fdictFilterNonNone",
    "fdictRequireWorkflow",
    "fdictStepFromRequest",
    "fiGetSyncEpoch",
    "fnBumpSyncEpoch",
    "fsSanitizeExceptionForClient",
    "fsComputeStaticCacheVersion",
    "fdictDiagnoseDockerError",
    "fdictGetDockerStatus",
    "fdictRetryDockerConnection",
    "fdictDetectDockerRuntime",
    "fsRequireWorkflowPath",
    "fsResolveFigurePath",
    "fsResolveWorkflowPath",
    "fdictResolveVariables",
    "flistQueryDirectory",
    "fbaFetchFigureWithFallback",
    "fnIncrementWebSocketCount",
    "fnDecrementWebSocketCount",
]

from . import actionCatalog
from . import agentProjectScope
from . import agentSessionBridge
from . import browserSession
from .backgroundTasks import fnKeepTaskReferenced
from . import conftestManager
from . import containerOwnership
from . import pipelineRunSlots
from . import projectRoots
from . import sessionLifecycle
from .executionTopology import (
    fbConnectionIsRemote,
    fdictExecutionTopology,
    fsExecutionHostname,
)
from . import workflowManager
from ..docker.confinedWrite import T_WRITE_DENYLISTED_NAMES
from ..docker.dockerErrorDiagnosis import fdictDiagnoseDockerError
from .figureServer import fsMimeTypeForFile
from .pipelineRunner import (
    fiRunAllSteps,
    fiRunFromStep,
    fiRunSelectedSteps,
    fiRunAllTests,
    fiVerifyOnly,
)
from .pipelineUtils import fsShellQuote
from .resourceMonitor import fdictGetContainerStats


STATIC_DIRECTORY = os.path.join(os.path.dirname(__file__), "static")

_DICT_KNOWN_ERROR_PATTERNS = {
    "No such container": "Container not found. It may have stopped.",
    "not running": "Container is not running.",
    "connection refused": "Could not connect to container.",
    "timeout": "Operation timed out.",
}


def fsSanitizeExceptionForClient(errorCaught):
    """Return a user-safe error message without leaking internal paths.

    A control-plane refusal is the one exception whose text is written
    FOR the researcher: it names the container, the operation that was
    left unfinished and the reconcile that clears it. Sanitizing it to
    the generic sentence threw that away, so a create that quarantined
    a container answered "Pipeline action failed" and never said
    `vaibify reconcile`. Everything else stays generic on purpose.
    """
    from vaibify.config.mutationAdmission import ControlPlaneRefusalError
    if isinstance(errorCaught, ControlPlaneRefusalError):
        return str(errorCaught)
    sRaw = str(errorCaught)
    for sPattern, sMessage in _DICT_KNOWN_ERROR_PATTERNS.items():
        if sPattern.lower() in sRaw.lower():
            return sMessage
    return "Pipeline action failed. Check server logs for details."


# ---------------------------------------------------------------
# Pydantic request models (shared across route modules)
# ---------------------------------------------------------------

class StepCreateRequest(BaseModel):
    sName: str
    sDirectory: str
    bPlotOnly: bool = False
    bInteractive: bool = False
    bNoInputData: Optional[bool] = None
    saDataCommands: List[str] = []
    saOutputDataFiles: List[str] = []
    saTestCommands: List[str] = []
    saPlotCommands: List[str] = []
    saPlotFiles: List[str] = []
    saInputDataFiles: List[str] = []


class StepUpdateRequest(BaseModel):
    sName: Optional[str] = None
    sDirectory: Optional[str] = None
    # Optional researcher/agent-authored prose on what the step does,
    # shown in the Step Viewer's Description block. Plain text.
    sDescription: Optional[str] = None
    bPlotOnly: Optional[bool] = None
    bInteractive: Optional[bool] = None
    bRunEnabled: Optional[bool] = None
    saDataCommands: Optional[List[str]] = None
    saOutputDataFiles: Optional[List[str]] = None
    saTestCommands: Optional[List[str]] = None
    saPlotCommands: Optional[List[str]] = None
    saPlotFiles: Optional[List[str]] = None
    saInputDataFiles: Optional[List[str]] = None
    # Explicit "this step consumes no raw input data" declaration;
    # the third state (undeclared) is inputs empty + flag False.
    bNoInputData: Optional[bool] = None
    # Remote-pull provenance records: {sPath, sSourceUrl,
    # sDigestBecameCurrentUtc, sSha256} per pulled file. sSourceUrl is inert
    # metadata — never fetched, never rendered as a hyperlink.
    listRemoteData: Optional[List[dict]] = None
    saDependencies: Optional[List[str]] = None
    # Advisory per-step wall-clock ceiling in seconds; when the active
    # step outruns it the dashboard flags it as possibly hung. 0/absent
    # inherits the workflow default (also opt-in). Never gates a run.
    fWallClockBudgetSeconds: Optional[float] = None
    dictVerification: Optional[dict] = None
    dictTests: Optional[dict] = None
    dictRunStats: Optional[dict] = None
    dictPlotFileCategories: Optional[dict] = None
    dictOutputDataFileCategories: Optional[dict] = None
    bConfirmDestructive: bool = False
    # Optional compare-and-swap guard: the workflow fingerprint the
    # caller read. When present and stale, the edit is rejected 409
    # instead of silently clobbering a concurrent writer.
    sBaseFingerprint: Optional[str] = None


class InputDataAddRequest(BaseModel):
    # One repo-relative raw-data path to append to a step's
    # saInputDataFiles; boundary-validated server-side.
    sPath: str


class StepRenameRequest(BaseModel):
    sNewName: str
    # Dry-run returns the change-set (directory move, path rewrites,
    # script warnings) without touching anything; the modal shows it
    # before the researcher confirms the apply.
    bDryRun: bool = True
    sBaseFingerprint: Optional[str] = None


class ReorderRequest(BaseModel):
    iFromIndex: int
    iToIndex: int


class WorkflowSettingsRequest(BaseModel):
    sPlotDirectory: Optional[str] = None
    sFigureType: Optional[str] = None
    iNumberOfCores: Optional[int] = None
    fTolerance: Optional[float] = None
    bAutoArchive: Optional[bool] = None
    # Workflow-wide default wall-clock budget in seconds applied to any
    # step without its own fWallClockBudgetSeconds. 0/absent = no
    # default (feature stays dormant).
    fDefaultWallClockBudgetSeconds: Optional[float] = None


class RunRequest(BaseModel):
    listStepIndices: List[int] = []
    iStartStep: Optional[int] = None


class FileWriteRequest(BaseModel):
    sContent: str
    sBaseHash: Optional[str] = None


class DependencyScanRequest(BaseModel):
    saDataCommands: List[str] = []


class TestGenerateRequest(BaseModel):
    # No raw-key field: with bUseApi the route resolves the stored
    # provider key via secretManager (agent-council design 9.5).
    bUseApi: bool = False
    bDeterministic: bool = True
    bForceOverwrite: bool = False


class TestGenerateCategoryRequest(BaseModel):
    """Body for the agent-safe deterministic generator.

    One optional field, deliberately. Every flag that could select the
    LLM branch or force an overwrite is ABSENT rather than defaulted,
    so no request can carry one and no later edit can loosen a default
    into a bypass.
    """
    sCategory: Optional[str] = None


class FileUploadRequest(BaseModel):
    sFilename: str
    sDestination: str = "/workspace"
    sContentBase64: str


class FilePullRequest(BaseModel):
    sContainerPath: str
    sHostDestination: str


class SyncPushRequest(BaseModel):
    listFilePaths: List[str]
    sCommitMessage: str = "[vaibify] Update outputs"
    sTargetDirectory: Optional[str] = None


class OverleafDiffRequest(BaseModel):
    listFilePaths: List[str]
    sTargetDirectory: str


class GitAddFileRequest(BaseModel):
    sFilePath: str
    sCommitMessage: str = "[vaibify] Add data file"


class SyncSetupRequest(BaseModel):
    sService: str
    sProjectId: Optional[str] = None
    sToken: Optional[str] = None
    sZenodoInstance: Optional[str] = None
    # Store and validate the credential; do NOT record the instance as
    # where this project publishes. A promotion needs a production
    # token for one deposit, and its success path must leave
    # `sZenodoService` alone -- that field lives in project.json,
    # which Level 2 compares, and it is shared with every declared
    # record. Writing it would stale the deposit just minted and send
    # every retained sandbox record to the wrong host.
    bCredentialOnly: bool = False


class SyncTrackingRequest(BaseModel):
    sPath: str
    sService: str
    bTrack: bool


class ArxivConfigureRequest(BaseModel):
    sArxivId: str = ""
    dictPathMap: Dict[str, str] = {}
    bRemove: bool = False


class GitIdentityRequest(BaseModel):
    sName: str
    sEmail: str


class ZenodoCreatorRequest(BaseModel):
    sName: str
    sAffiliation: Optional[str] = ""
    sOrcid: Optional[str] = ""


class ZenodoMetadataRequest(BaseModel):
    sTitle: str
    sDescription: Optional[str] = ""
    listCreators: List[ZenodoCreatorRequest] = []
    sLicense: Optional[str] = "CC-BY-4.0"
    listKeywords: List[str] = []
    sRelatedGithubUrl: Optional[str] = ""


class ZenodoRecordRequest(BaseModel):
    sRecordId: Optional[str] = ""
    sDoi: Optional[str] = ""


class CreateWorkflowRequest(BaseModel):
    sWorkflowName: str
    sFileName: str
    sRepoDirectory: str


class RequestProjectCreationRequest(BaseModel):
    sWorkflowName: Optional[str] = ""
    sRepoDirectory: Optional[str] = ""


class SaveAndRunTestRequest(BaseModel):
    sContent: str
    sFilePath: str


# ---------------------------------------------------------------
# Shared utility functions
# ---------------------------------------------------------------

def _fnRejectControlCharactersInPath(sResolvedPath):
    """Raise 403 if a path carries a newline, NUL, or other control byte.

    Several callers interpolate a validated path into a shell command —
    most sharply the batched existence check, which feeds paths into a
    ``<<'__VAIBIFY_EOF__'`` heredoc. A path containing a newline plus
    the terminator closes the heredoc early and the remainder executes
    under ``/bin/bash -c``. No legitimate workflow path contains a
    control character, so rejecting the whole class here protects every
    caller rather than one call site.
    """
    for sCharacter in sResolvedPath:
        if ord(sCharacter) < 32 or ord(sCharacter) == 127:
            raise HTTPException(
                403, "Control characters are not permitted in paths",
            )


def fsValidatePathWithinRoot(sResolvedPath, sAllowedRoot):
    """Raise 403 if sResolvedPath escapes sAllowedRoot via traversal."""
    _fnRejectControlCharactersInPath(sResolvedPath)
    sNormalized = posixpath.normpath(sResolvedPath)
    sRoot = posixpath.normpath(sAllowedRoot)
    if not sNormalized.startswith(sRoot + "/") and sNormalized != sRoot:
        raise HTTPException(
            403, "Path traversal is not permitted"
        )
    return sNormalized


def fnRejectWriteDenylistedPath(sNormalized, sProjectRepoPath):
    """Refuse writes to vaibify-managed metadata or the project contract file.

    Writes that target paths under ``.git/`` (git internals at any
    depth), under ``.vaibify/`` (vaibify-managed metadata), or that
    match the basename ``project.json`` (which must only be edited via
    the dedicated project routes) are rejected with HTTP 403.

    Lives beside :func:`fsValidatePathWithinRoot` because every route
    that writes caller-supplied content into the project repo must
    apply both, and route modules may not import from one another.
    ``.git/hooks/`` is code execution on the next commit; ``.vaibify/``
    is the metadata-integrity contract the PROOF truth system rests on.
    """
    sRepo = posixpath.normpath(sProjectRepoPath)
    sRelative = posixpath.relpath(sNormalized, sRepo)
    listSegments = sRelative.split("/")
    if ".git" in listSegments:
        raise HTTPException(403, "Writes under .git/ are not permitted")
    if ".vaibify" in listSegments:
        raise HTTPException(
            403, "Writes under .vaibify/ are not permitted")
    if posixpath.basename(sNormalized) == "project.json":
        raise HTTPException(
            403, "Direct writes to project.json are not permitted")


def fdictConfinedWriteKeywords(sProjectRepoPath):
    """Return the keywords that make a container write enforce the denylist.

    The lexical checks above run on the host before the request reaches
    the container. These keywords hand the same boundary to the write
    itself, which walks the path without following symlinks and refuses
    the denylisted names, so a symlink swapped in between the check and
    the write cannot redirect it.
    """
    return {
        "sAuthorizedRoot": posixpath.normpath(sProjectRepoPath),
        "tForbiddenNames": T_WRITE_DENYLISTED_NAMES,
    }


def fdictExtractSettings(dictWorkflow):
    """Return the settings subset from a workflow dict."""
    return {
        "sPlotDirectory": dictWorkflow.get("sPlotDirectory", "Plot"),
        "sFigureType": dictWorkflow.get("sFigureType", "pdf"),
        "iNumberOfCores": dictWorkflow.get("iNumberOfCores", -1),
        "fTolerance": dictWorkflow.get("fTolerance", 1e-6),
        "bAutoArchive": dictWorkflow.get("bAutoArchive", False),
        "fDefaultWallClockBudgetSeconds": dictWorkflow.get(
            "fDefaultWallClockBudgetSeconds", 0.0,
        ),
    }


def fdictFilterNonNone(dictSource):
    """Return a dict with only the non-None values."""
    return {k: v for k, v in dictSource.items() if v is not None}


def fsDeriveStepDirectory(sName, sDirectoryRaw):
    """Return the contract-conforming directory for a new step.

    The final component is always ``slug(sName)``; a provided
    directory contributes only its parent path (its basename is
    auto-corrected — the formula, not the typist, is the law). A
    templated directory (``{token}``) passes through untouched.
    Raises ValueError for an invalid name.
    """
    from .pipelineUtils import fsSlugFromStepName, fsValidateStepName
    sName = fsValidateStepName(sName)
    sDirectory = (sDirectoryRaw or "").strip().strip("/")
    if "{" in sDirectory:
        return sDirectory
    sParent = posixpath.dirname(sDirectory) if sDirectory else ""
    sSlug = fsSlugFromStepName(sName)
    return posixpath.join(sParent, sSlug) if sParent else sSlug


def fdictStepFromRequest(request):
    """Build a step dict from a StepCreateRequest.

    Raises ValueError when the name violates the slug contract's
    alphabet; the directory's final component is derived from the
    name, never taken from the request verbatim.
    """
    return workflowManager.fdictCreateStep(
        sName=request.sName.strip(),
        sDirectory=fsDeriveStepDirectory(
            request.sName, request.sDirectory,
        ),
        bPlotOnly=request.bPlotOnly,
        bInteractive=request.bInteractive,
        bNoInputData=bool(request.bNoInputData),
        saDataCommands=request.saDataCommands,
        saOutputDataFiles=request.saOutputDataFiles,
        saTestCommands=request.saTestCommands,
        saPlotCommands=request.saPlotCommands,
        saPlotFiles=request.saPlotFiles,
        saInputDataFiles=request.saInputDataFiles,
    )


# The refusal a caller can act on: this session holds the resource but
# has no project open in it, which is an ordinary state — the
# no-workflow view is entered on purpose — not a lost connection.
S_REFUSAL_NO_PROJECT_OPEN = "no-project-open"


def _fnRefuseWithNoProjectOpen(sContainerId):
    """Raise the 404 that says which of two things is actually missing.

    This said "Not connected to container", which is false twice over.
    The caller IS connected — ``/api/connect`` answered 200 and minted
    the lease it is presenting — and a host project has no container to
    be connected to, so a researcher who read the message went looking
    for a Docker problem they do not have.

    What is missing is a PROJECT open in this session. The dashboard
    reaches this rarely, because its no-workflow view does not offer
    the controls that need one; the in-container agent reaches it
    whenever it acts while the researcher has none open, and the
    message is the only thing it gets.
    """
    raise HTTPException(404, {
        "sMessage": (
            f"No project is open in '{sContainerId}' for this session. "
            "Open one first — nothing is wrong with the connection."
        ),
        "sRefusal": S_REFUSAL_NO_PROJECT_OPEN,
    })


def fdictRequireWorkflow(dictWorkflowCache, sContainerId):
    """Return the open project's workflow, or refuse saying so.

    The refusal logs what the cache DID hold at that instant: a
    no-project-open answer for a project the researcher can see on
    their own screen went undiagnosable for an afternoon (2026-08-14)
    because nothing recorded whether the cache was empty, held the
    project under another key, or held other projects entirely.
    """
    dictWorkflow = dictWorkflowCache.get(sContainerId)
    if not dictWorkflow:
        logger.warning(
            "Refusing no-project-open for %r; the workflow cache "
            "holds %s", sContainerId, sorted(dictWorkflowCache),
        )
        _fnRefuseWithNoProjectOpen(sContainerId)
    return dictWorkflow


def fsResolveWorkflowPath(connectionDocker, sContainerId, sWorkflowPath):
    """Resolve workflow path via discovery if not provided."""
    if sWorkflowPath is not None:
        return sWorkflowPath
    listWorkflows = workflowManager.flistFindWorkflowsInContainer(
        connectionDocker, sContainerId
    )
    return listWorkflows[0]["sPath"] if listWorkflows else None


def fsResolveFigurePath(sWorkflowDirectory, sFilePath, sProjectRoot):
    """Return the absolute path for a figure, log, or download.

    The dashboard strips the leading slash from an absolute path
    before putting it in the URL, because the route's ``{path}``
    segment cannot carry one. The middle branch below puts it back,
    and it used to recognise exactly one root — ``workspace/``, the
    container's, spelled without its slash. A host project's files
    live under the directory the researcher registered, so its run
    logs and figures arrived as ``home/someone/project/...``, were
    read as repo-relative, resolved under the workflow directory and
    answered 404. Every host run's log was unreachable.

    ``sProjectRoot`` therefore has NO DEFAULT. Defaulting it to the
    container root would give a host project the container's answer
    silently, which is the defect this parameter exists to end; a
    caller that forgets it gets a TypeError instead.

    Nothing is loosened. This returns a candidate path — every caller
    validates it against that same root immediately afterwards, and a
    path that does not lie under the root is not restored here at all.
    """
    if sFilePath.startswith("/"):
        return sFilePath
    sRestored = "/" + sFilePath
    if sRestored == sProjectRoot or sRestored.startswith(
        sProjectRoot.rstrip("/") + "/",
    ):
        return sRestored
    return posixpath.join(sWorkflowDirectory, sFilePath)


def fbaFetchFigureWithFallback(
    connectionDocker, sContainerId, sAbsPath,
    sWorkflowDirectory, sWorkdir, sFilePath,
    sProjectRoot=WORKSPACE_ROOT,
):
    """Try primary path, then fallback with sWorkdir prefix.

    Multi-panel scientific figures routinely exceed the small-file
    64 MB cap, so the figure fetch opts out (``iMaxBytes=None``); the
    cap is a default for callers fetching JSON/markers, not for
    user-authored binary content.
    """
    try:
        return connectionDocker.fbaFetchFile(
            sContainerId, sAbsPath, iMaxBytes=None,
        )
    except Exception:
        pass
    if sWorkdir and not sFilePath.startswith("/"):
        return _fbaFetchFallback(
            connectionDocker, sContainerId,
            sWorkflowDirectory, sWorkdir, sFilePath, sProjectRoot,
        )
    raise HTTPException(404, "Figure not found")


def _fbaFetchFallback(
    connectionDocker, sContainerId,
    sWorkflowDirectory, sWorkdir, sFilePath, sProjectRoot,
):
    """Attempt to fetch figure from workdir-relative path."""
    if sWorkdir.startswith("/"):
        sFallback = posixpath.join(sWorkdir, sFilePath)
    else:
        sFallback = posixpath.join(
            sWorkflowDirectory, sWorkdir, sFilePath)
    fsValidatePathWithinRoot(sFallback, sProjectRoot)
    try:
        return connectionDocker.fbaFetchFile(
            sContainerId, sFallback, iMaxBytes=None,
        )
    except Exception as error:
        raise HTTPException(
            404, f"Figure not found: "
            f"{_fsSanitizeServerError(str(error))}")


def flistQueryDirectory(connectionDocker, sContainerId, sAbsPath):
    """List the entries directly inside a directory, by name and type.

    Two typed reads where there used to be one ``find -printf``, a GNU
    extension BSD find rejects outright: on a macOS host project the
    command produced nothing, and since it discarded the exit code and
    redirected the error away, "this failed" and "this is empty"
    arrived as the same answer. The typed reads raise where that
    shrugged, which is the half of the fix that keeps the next failure
    visible. Two round trips, deliberately -- names and types are
    separate declared operations, and probing each entry's type
    separately would be one round trip per file.
    """
    listNames = connectionDocker.flistDirectoryEntries(
        sContainerId, sAbsPath,
    )
    listPaths = [
        posixpath.join(sAbsPath, sName) for sName in listNames
    ]
    listIsDirectory = connectionDocker.flistContainerDirectoriesExist(
        sContainerId, listPaths,
    )
    return [
        {"sName": sName, "sPath": sPath, "bIsDirectory": bIsDirectory}
        for sName, sPath, bIsDirectory
        in zip(listNames, listPaths, listIsDirectory)
    ]


def _fsSanitizeServerError(sRawError):
    """Return a user-friendly error message, log the raw error."""
    logger.error("Raw Docker/server error: %s", sRawError)
    if "no space left on device" in sRawError.lower():
        return "Docker disk full. Run: docker image prune -f"
    if "no such container" in sRawError.lower():
        return "Container not found. It may have stopped."
    if "connection refused" in sRawError.lower():
        return "Cannot connect to Docker. Is it running?"
    if "permission denied" in sRawError.lower():
        return "Permission denied. Check Docker access."
    if len(sRawError) > 500:
        return sRawError[:500] + "..."
    return sRawError


def _fsPlotStandardPath(sBasename):
    """Return the standard PNG filename for a plot basename."""
    return f"{sBasename}_standard.png"


# The formats a standard PNG can be produced from. The converters
# below read PDF/PostScript only, so a raster source is COPIED: its
# standard is the image itself. Before this split, a project whose
# figures were already PNG had no path through here at all — pdftoppm
# and gs each failed on the raster bytes, the trailing `|| true`
# swallowed both, and the route reported a missing ghostscript that
# was installed and working.
T_VECTOR_PLOT_EXTENSIONS = (".pdf", ".ps", ".eps")
T_RASTER_PLOT_EXTENSIONS = (".png",)


def fbPlotFormatIsStandardizable(sBasename):
    """Return True iff a standard PNG can be produced from this plot."""
    sExtension = posixpath.splitext(sBasename)[1].lower()
    return sExtension in T_VECTOR_PLOT_EXTENSIONS + T_RASTER_PLOT_EXTENSIONS


def _fsBuildConvertCommand(sPlotPath, sOutputDir, sBasename):
    """Build a shell command to produce this plot's standard PNG.

    Every branch ends in ``|| true`` so a failure never aborts the
    ``&&``-joined chain of sibling plots. Nothing here reports success:
    the existence check afterwards is the only arbiter, which is what
    lets a per-format command be wrong without being silent.
    """
    sStandardBase = posixpath.splitext(sBasename)[0]
    sStandardPng = posixpath.join(
        sOutputDir, _fsPlotStandardPath(sStandardBase))
    if posixpath.splitext(sBasename)[1].lower() in T_RASTER_PLOT_EXTENSIONS:
        return (
            f"cp -f {fsShellQuote(sPlotPath)} "
            f"{fsShellQuote(sStandardPng)} 2>/dev/null || true"
        )
    sStandardPrefix = posixpath.join(
        sOutputDir, f"{sStandardBase}_standard")
    return (
        f"pdftoppm -png -r 72 -singlefile "
        f"{fsShellQuote(sPlotPath)} "
        f"{fsShellQuote(sStandardPrefix)} "
        f"2>/dev/null || "
        f"gs -q -dNOPAUSE -dBATCH -sDEVICE=pngalpha "
        f"-r72 -dUseCropBox "
        f"-sOutputFile={fsShellQuote(sStandardPng)} "
        f"{fsShellQuote(sPlotPath)} 2>/dev/null || true"
    )


# ---------------------------------------------------------------
# Pipeline WebSocket / dispatch functions
# ---------------------------------------------------------------

async def _fnDispatchRunFrom(
    connectionDocker, sContainerId, dictRequest,
    dictWorkflow, sWorkflowPath, sWorkflowDirectory, fnCallback,
    dictInteractive=None, fdictCommitProvenance=None,
):
    """Dispatch runFrom with the start step from the request."""
    iStartStep = _fiResolveStartStep(dictRequest, dictWorkflow)
    await fiRunFromStep(
        connectionDocker, sContainerId, iStartStep,
        dictWorkflow, sWorkflowPath,
        sWorkflowDirectory, fnCallback,
        dictInteractive=dictInteractive,
        fdictCommitProvenance=fdictCommitProvenance,
    )


def _fiResolveStartStep(dictRequest, dictWorkflow):
    """Return the 1-based start step from index or label in the request.

    ``iStartStep`` is 1-based to match the pipeline runner's convention.
    A ``sStartStepLabel`` like ``"A09"`` resolves to the 0-based index,
    then +1 for the 1-based caller.
    """
    from .pipelineUtils import fiStepIndexFromLabel
    sLabel = dictRequest.get("sStartStepLabel")
    if sLabel:
        return fiStepIndexFromLabel(dictWorkflow, sLabel) + 1
    return dictRequest.get("iStartStep", 1)


def _flistResolveSelectedIndices(dictRequest, dictWorkflow):
    """Return the resolved, deduplicated list of 0-based step indices.

    Accepts ``listStepIndices`` (ints) and ``listStepLabels`` (strings
    like ``"A09"``) together; labels translate via
    ``fiStepIndexFromLabel``. Order follows indices-first then labels.
    """
    from .pipelineUtils import fiStepIndexFromLabel
    listOut = []
    setSeen = set()
    for iValue in dictRequest.get("listStepIndices", []):
        iIndex = int(iValue)
        if iIndex not in setSeen:
            listOut.append(iIndex)
            setSeen.add(iIndex)
    for sLabel in dictRequest.get("listStepLabels", []):
        iIndex = fiStepIndexFromLabel(dictWorkflow, sLabel)
        if iIndex not in setSeen:
            listOut.append(iIndex)
            setSeen.add(iIndex)
    return listOut


async def fnDispatchAction(
    sAction, dictRequest, connectionDocker,
    sContainerId, dictWorkflow, dictWorkflowPathCache,
    sWorkflowDirectory, fnCallback, dictInteractive=None,
    fdictCommitProvenance=None,
):
    """Route a WebSocket pipeline action to the correct runner."""
    sWorkflowPath = dictWorkflowPathCache.get(sContainerId, "")
    logger.info(
        "DISPATCH action=%s container=%s path=%s",
        sAction, sContainerId, sWorkflowPath,
    )
    if sAction == "runAll":
        await fiRunAllSteps(
            connectionDocker, sContainerId, dictWorkflow, sWorkflowPath,
            sWorkflowDirectory, fnCallback,
            dictInteractive=dictInteractive,
            fdictCommitProvenance=fdictCommitProvenance)
    elif sAction == "forceRunAll":
        await fiRunAllSteps(
            connectionDocker, sContainerId, dictWorkflow, sWorkflowPath,
            sWorkflowDirectory, fnCallback, bForceRun=True,
            dictInteractive=dictInteractive,
            fdictCommitProvenance=fdictCommitProvenance)
    elif sAction == "runFrom":
        await _fnDispatchRunFrom(
            connectionDocker, sContainerId, dictRequest,
            dictWorkflow, sWorkflowPath, sWorkflowDirectory, fnCallback,
            dictInteractive=dictInteractive,
            fdictCommitProvenance=fdictCommitProvenance)
    elif sAction == "verify":
        await fiVerifyOnly(
            connectionDocker, sContainerId, dictWorkflow, sWorkflowPath,
            sWorkflowDirectory, fnCallback)
    elif sAction == "runAllTests":
        await fiRunAllTests(
            connectionDocker, sContainerId, dictWorkflow,
            sWorkflowDirectory, fnCallback)
    elif sAction == "runSelected":
        await _fnDispatchSelected(
            connectionDocker, sContainerId, dictRequest,
            dictWorkflow, dictWorkflowPathCache,
            sWorkflowDirectory, fnCallback,
            fdictCommitProvenance=fdictCommitProvenance)


async def _fnDispatchSelected(
    connectionDocker, sContainerId, dictRequest,
    dictWorkflow, dictWorkflowPathCache,
    sWorkflowDirectory, fnCallback, fdictCommitProvenance=None,
):
    """Dispatch the runSelected action."""
    from .pipelineRunner import SET_VALID_RUN_MODES
    listIndices = _flistResolveSelectedIndices(
        dictRequest, dictWorkflow,
    )
    sRunMode = dictRequest.get("sRunMode", "full")
    if sRunMode not in SET_VALID_RUN_MODES:
        raise ValueError(
            f"Unknown sRunMode: {sRunMode!r}. "
            f"Valid values: {sorted(SET_VALID_RUN_MODES)}"
        )
    await fiRunSelectedSteps(
        connectionDocker, sContainerId,
        listIndices,
        dictWorkflow, dictWorkflowPathCache.get(sContainerId),
        sWorkflowDirectory, fnCallback,
        sRunMode=sRunMode,
        fdictCommitProvenance=fdictCommitProvenance,
    )


def _fbExceptionIsWsClosed(errorCaught):
    """Return True iff ``errorCaught`` signals the WebSocket has already closed.

    A closed browser tab, overnight network blip, or background-tab
    throttle used to crash long-running pipelines through the streaming
    chunk emitter; this narrow classification keeps real runtime bugs
    visible while the WS-closed family becomes a benign signal at the
    callback boundary. Callers drop the chunk and continue the run;
    reconnecting clients catch up via ``pipelineState`` polls.
    """
    if isinstance(errorCaught, WebSocketDisconnect):
        return True
    if not isinstance(errorCaught, RuntimeError):
        return False
    sMessage = str(errorCaught).lower()
    return (
        "websocket.send" in sMessage
        or "websocket.close" in sMessage
        or "response already completed" in sMessage
    )


def ffBuildResilientWsCallback(websocket):
    """Return an async callback that swallows WS-closed errors silently.

    The runner is callback-agnostic; this boundary wrapper is the only
    site that knows about WebSocket semantics. After the first closed-WS
    signal, subsequent invocations short-circuit so the runner stays
    decoupled from frontend liveness for the rest of the run.
    """
    dictState = {"bWsClosed": False}

    async def fnCallback(dictEvent):
        if dictState["bWsClosed"]:
            return
        try:
            await websocket.send_json(dictEvent)
        except Exception as errorCaught:
            if not _fbExceptionIsWsClosed(errorCaught):
                raise
            dictState["bWsClosed"] = True
            logger.warning(
                "WebSocket closed mid-run; runner continues. "
                "Reconnecting clients reconcile via pipelineState. "
                "Trigger: %s",
                errorCaught,
            )
    return fnCallback


# Module-level registry of the live runs' interactive contexts, by
# container and then by run id. The terminal route consults it to hand
# the waiting run's context to ``fnTerminalReadLoop`` so an abnormal
# terminal exit posts the runner-unblock sentinel (audit HIGH #9), and
# the socket loop resolves interactive frames through it. Keyed by RUN:
# the run outlives the socket that started it, and a second socket (an
# agent's ``vaibify-do run-*``) must never displace another run's slot.
DICT_INTERACTIVE_CONTEXTS_BY_CONTAINER = {}


def _fnPublishInteractiveContext(sContainerId, dictInteractive):
    """Publish a run's interactive context under its container."""
    DICT_INTERACTIVE_CONTEXTS_BY_CONTAINER.setdefault(
        sContainerId, {},
    )[dictInteractive["sRunId"]] = dictInteractive


def _fnUnpublishInteractiveContext(sContainerId, dictInteractive):
    """Remove a run's interactive context when the run ends."""
    dictRuns = DICT_INTERACTIVE_CONTEXTS_BY_CONTAINER.get(sContainerId, {})
    dictRuns.pop(dictInteractive["sRunId"], None)
    if not dictRuns:
        DICT_INTERACTIVE_CONTEXTS_BY_CONTAINER.pop(sContainerId, None)


def fdictInteractiveContextForContainer(sContainerId, sRunId=""):
    """Return the interactive context a response should reach, or ``None``.

    With ``sRunId`` the named run's context. Without one, the context of
    the run that has been waiting for a response most recently: a client
    that does not name its run answers the pause it was last shown.
    """
    dictRuns = DICT_INTERACTIVE_CONTEXTS_BY_CONTAINER.get(sContainerId, {})
    if sRunId:
        return dictRuns.get(sRunId)
    listWaiting = [
        dictInteractive for dictInteractive in dictRuns.values()
        if dictInteractive["dictPendingEvent"] is not None
    ]
    if not listWaiting:
        return None
    return max(listWaiting, key=lambda dictInteractive: (
        dictInteractive["iPauseSequence"]))


async def _fnReplayPendingInteractiveEvent(fnCallback, sContainerId):
    """Tell a newly connected socket what a paused run is waiting for.

    The pause was sent to the socket that was open when it happened; a
    dashboard that reconnected would otherwise show a run that holds the
    project for up to a day with nothing to answer.
    """
    dictWaiting = fdictInteractiveContextForContainer(sContainerId)
    if dictWaiting is not None:
        await fnCallback(
            {**dictWaiting["dictPendingEvent"], "bReplayed": True})


async def _fnRouteInteractiveFrame(sAction, dictRequest, sContainerId):
    """Deliver an interactive frame to the run it answers."""
    dictInteractive = fdictInteractiveContextForContainer(
        sContainerId, dictRequest.get("sRunId", ""),
    )
    if dictInteractive is None:
        logger.info(
            "Interactive frame '%s' for container %s answered no "
            "waiting run", sAction, sContainerId,
        )
        return
    if sAction == "interactiveComplete":
        _fnHandleInteractiveComplete(dictInteractive, dictRequest)
    else:
        _fnHandleInteractiveResponse(dictInteractive, sAction, dictRequest)


def _fdictParseRunFrame(sFrameText):
    """Return the frame as a dict, or None when it is not a JSON object."""
    try:
        dictRequest = json.loads(sFrameText)
    except ValueError:
        return None
    return dictRequest if isinstance(dictRequest, dict) else None


def _fdictMalformedFrameEvent():
    """Return the refusal sent for a frame that is not a JSON object."""
    return {
        "sType": "runRefused",
        "sAction": "",
        "listStepIndices": [],
        "sMessage": "Refused: the request was not a JSON object.",
    }


def _fdictUnresolvableSelectionRefusal(sAction, dictRequest, dictWorkflow):
    """Return a runRefused event when the frame names a step that cannot resolve.

    An unknown label or a non-integer index used to raise out of the
    message loop before dispatch, closing the socket with no event, so
    a typo in ``vaibify-do`` read as a dropped connection.
    """
    try:
        _flistGateStepIndices(sAction, dictRequest, dictWorkflow or {})
    except (ValueError, TypeError) as error:
        return {
            "sType": "runRefused",
            "sAction": sAction,
            "listStepIndices": [],
            "sMessage": f"Refused '{sAction}': {error}",
        }
    return None


async def fnPipelineMessageLoop(
    websocket, connectionDocker, sContainerId,
    dictWorkflow, dictWorkflowPathCache, sWorkflowDirectory,
    dictPipelineTasks=None, dictDurableContext=None,
    fbFrameCredentialStillActive=None,
    fdictGetLiveWorkflow=None, dictCtx=None,
    fdictReloadBoundWorkflow=None,
):
    """Receive and dispatch pipeline WebSocket messages.

    Events emitted on this socket (read by the dashboard and ``vaibify-do``):

    - ``started``, ``stepStarted``, ``output``, ``outputBatch``, ``stepPass``,
      ``stepFail``, ``testResult``, ``stepStats``, ``commandFailed``,
      ``completed``, ``failed``, ``error`` — status; never ``pipelineError``.
    - ``runRefused`` — a dispatch arrived while another pipeline action
      for the same container was still live; nothing was started.
    - ``wsHeartbeat`` — emitted by ``_fcontextWebSocketHeartbeat`` in
      ``pipelineRunner`` every ``F_WS_HEARTBEAT_INTERVAL`` seconds
      while a single command is running. Pure keepalive: clients must
      ignore it (frontend filter in ``scriptPipelineRunner.js``,
      ``vaibify-do`` filter in ``_fiStreamWsEvents``).
    """
    from .pipelineRunner import fdictCreateInteractiveContext
    fnCallback = ffBuildResilientWsCallback(websocket)
    await _fnReplayPendingInteractiveEvent(fnCallback, sContainerId)

    while True:
        sFrameText = await websocket.receive_text()
        # Per-frame re-auth backstop (design §5, slice 6): a frame
        # already in flight when its session was revoked must be
        # refused, not dispatched — the active close is the
        # authority, this is the backstop behind it.
        if fbFrameCredentialStillActive is not None and (
            not fbFrameCredentialStillActive()
        ):
            await websocket.close(code=4401)
            return
        dictRequest = _fdictParseRunFrame(sFrameText)
        if dictRequest is None:
            await fnCallback(_fdictMalformedFrameEvent())
            continue
        sAction = dictRequest.get("sAction", "")
        if sAction in (
            "interactiveResume", "interactiveSkip", "interactiveComplete",
        ):
            await _fnRouteInteractiveFrame(
                sAction, dictRequest, sContainerId,
            )
            continue
        # The LIVE cache object, re-read per frame: the reload
        # detector REBINDS the cache key, so a workflow captured
        # at socket accept silently runs superseded commands for
        # the socket's whole life (spec D1). Commands already in
        # flight keep the object they started with.
        dictWorkflowBound = dictWorkflow
        if fdictGetLiveWorkflow is not None:
            dictWorkflowBound = (
                fdictGetLiveWorkflow() or dictWorkflow
            )
        dictMisdirectedRefusal = (
            agentProjectScope.fdictBuildMisdirectedRunRefusal(
                sAction, dictRequest, dictWorkflowBound,
                dictWorkflowPathCache.get(sContainerId, ""),
            )
        )
        if dictMisdirectedRefusal is not None:
            await fnCallback(dictMisdirectedRefusal)
            continue
        dictSelectionRefusal = _fdictUnresolvableSelectionRefusal(
            sAction, dictRequest, dictWorkflowBound,
        )
        if dictSelectionRefusal is not None:
            await fnCallback(dictSelectionRefusal)
            continue
        sRunProject = (dictWorkflowBound or {}).get(
            "sProjectRepoPath", "",
        )
        if _fbRefuseWhilePipelineTaskLive(
            dictPipelineTasks, sContainerId, sRunProject,
        ):
            await fnCallback(
                _fdictBusyRefusalEvent(
                    sAction, dictRequest,
                    sHolderProject=_fsNameLivePipelineProject(
                        dictPipelineTasks, sContainerId, sRunProject,
                    ),
                ),
            )
            continue
        sBusyWork = _fsDescribeBlockingMutationWork(
            dictDurableContext,
        )
        if sBusyWork:
            await fnCallback(
                _fdictBusyRefusalEvent(
                    sAction, dictRequest, sBusyWork,
                ),
            )
            continue
        dictFreshnessRefusal = await _fdictStaleWorkflowRefusal(
            dictCtx, sContainerId, sAction, dictRequest,
            dictWorkflowBound, dictWorkflowPathCache,
            fdictReloadBoundWorkflow,
        )
        if dictFreshnessRefusal is not None:
            await fnCallback(dictFreshnessRefusal)
            continue
        dictOverwriteRefusal = await _fdictRemoteOverwriteRefusal(
            sAction, dictRequest, connectionDocker,
            sContainerId, dictWorkflowBound,
        )
        if dictOverwriteRefusal is not None:
            await fnCallback(dictOverwriteRefusal)
            continue
        dictConcurrentNotice = _fdictConcurrentRunNotice(
            connectionDocker, dictPipelineTasks, sContainerId,
            sRunProject,
        )
        if dictConcurrentNotice and not dictRequest.get(
            pipelineRunSlots.S_ACKNOWLEDGE_CONCURRENT_RUN_FIELD,
        ):
            await fnCallback(_fdictConcurrentRunRefusal(
                sAction, dictRequest, dictConcurrentNotice,
            ))
            continue
        if dictConcurrentNotice:
            await fnCallback({
                "sType": "concurrentRunWarning", **dictConcurrentNotice,
            })
        sRunId = secrets.token_hex(8)
        sWorkflowPathFrame, sWorkflowDirectoryFrame = (
            _ftFrameWorkflowPathAndDirectory(
                dictWorkflowBound, dictWorkflowPathCache,
                sContainerId, sWorkflowDirectory,
            )
        )

        def ftaskStartDispatch(
            sActionBound=sAction, dictRequestBound=dictRequest,
            dictWorkflowFrame=dictWorkflowBound,
            sWorkflowPathBound=sWorkflowPathFrame,
            sWorkflowDirectoryBound=sWorkflowDirectoryFrame,
            sRunIdBound=sRunId,
        ):
            dictRunInteractive = fdictCreateInteractiveContext(sRunIdBound)
            _fnPublishInteractiveContext(sContainerId, dictRunInteractive)
            taskRun = asyncio.create_task(
                _fnSafeDispatch(
                    sActionBound, dictRequestBound, connectionDocker,
                    sContainerId, dictWorkflowFrame,
                    {sContainerId: sWorkflowPathBound},
                    sWorkflowDirectoryBound,
                    fnCallback, dictRunInteractive,
                    fdictCommitProvenance=(
                        _ffnBuildRunProvenanceCommitter(
                            dictCtx, sContainerId, sWorkflowPathBound,
                        )
                    ),
                    sRunId=sRunIdBound,
                )
            )
            taskRun.add_done_callback(
                lambda taskDone: _fnUnpublishInteractiveContext(
                    sContainerId, dictRunInteractive,
                )
            )
            return taskRun

        taskPipeline, iOwnerGeneration = await _ftLaunchDispatchTask(
            dictDurableContext, sContainerId, ftaskStartDispatch,
            sRunProject,
        )
        if taskPipeline is None:
            await fnCallback(
                _fdictLaunchRefusalEvent(sAction, dictRequest),
            )
            continue
        if dictPipelineTasks is not None:
            pipelineRunSlots.fnRegisterRun(
                dictPipelineTasks, sContainerId, taskPipeline,
                iOwnerGeneration=iOwnerGeneration,
                dictWorkflow=dictWorkflowBound, sRunId=sRunId,
                dictLastRuns=(dictCtx or {}).get("dictLastRunByProject"),
            )


def _ftFrameWorkflowPathAndDirectory(
    dictWorkflowBound, dictWorkflowPathCache, sContainerId,
    sWorkflowDirectory,
):
    """Return the run's workflow path and directory, both from one project.

    The socket outlives a project switch in the dashboard, so the
    directory captured when it opened can name the PREVIOUS project
    while the workflow read for this frame is the open one -- which ran
    one project's commands in the other's step directories. A workflow
    that records the file it was loaded from supplies both; one that
    does not (a direct library or test caller) keeps the caller's pair.
    """
    sLoadedFrom = (dictWorkflowBound or {}).get(
        workflowManager.S_LOADED_FROM_KEY, "",
    )
    if sLoadedFrom:
        return sLoadedFrom, posixpath.dirname(sLoadedFrom)
    return dictWorkflowPathCache.get(sContainerId, ""), sWorkflowDirectory


def _ffnBuildRunProvenanceCommitter(dictCtx, sContainerId, sWorkflowPath):
    """Return the run's record-unit provenance committer (spec §4.5).

    Built per dispatch because it is bound to the project the run
    started in, which need not be the one open when a step finishes.
    Absent a context (direct library and test callers), the runner
    refreshes provenance in memory only.
    """
    if dictCtx is None:
        return None
    from .provenanceCommitter import ffnBuildProvenanceCommitter
    return ffnBuildProvenanceCommitter(dictCtx, sContainerId, sWorkflowPath)


async def _ftLaunchDispatchTask(
    dictDurableContext, sContainerId, ftaskStartDispatch, sRunProject="",
):
    """Launch a dispatch as a mode-(c) durable task when wired.

    With a durable context (the production WebSocket path) the task is
    registered through the commit-guard carrier: it inherits the
    durable admission, its container-side execs are journaled through
    the create -> journal -> start split, and a concurrent durable
    launch or stale lane tuple is refused as ``(None, 1)`` — the
    caller answers with the honest busy/refusal event. Without a
    durable context (direct library and test callers) the task runs
    exactly as before.
    """
    if dictDurableContext is None:
        return (ftaskStartDispatch(), 1)
    from . import commitCarrier
    try:
        dictLaunch = await commitCarrier.fdictLaunchDurableTask(
            dictDurableContext["appState"], dictDurableContext["sName"],
            sContainerId, dictDurableContext["dictLaneTuple"],
            ftaskStartDispatch,
            sOperation="a pipeline run",
            sJoinableKind=pipelineRunSlots.S_JOINABLE_PIPELINE_WORK,
            sMemberKey=sRunProject,
        )
    except commitCarrier.CommitRefusedError as error:
        logger.warning(
            "Durable dispatch refused for container %s: %s",
            sContainerId, error,
        )
        return (None, 1)
    if not dictLaunch["bLaunched"]:
        return (None, 1)
    return (dictLaunch["taskAsync"], dictLaunch["iOwnerGeneration"])


def _fnRecordDispatchAttribution(
    connectionDocker, sContainerId, dictWorkflow, sAction,
):
    """Record a pipeline dispatch as a Supervised-mode event.

    Cheap no-op when supervision is off; failures are swallowed —
    attribution must never block a run.
    """
    from . import attributionLog
    if not attributionLog.fbSupervisionEnabled(dictWorkflow):
        return
    try:
        from vaibify.reproducibility.repoFiles import ContainerRepoFiles
        attributionLog.fnAppendAttributionEvent(
            ContainerRepoFiles(
                connectionDocker, sContainerId,
                (dictWorkflow or {}).get("sProjectRepoPath") or "",
            ),
            dictWorkflow, "pipeline", "hub", sAction,
        )
    except Exception as errorCaught:  # noqa: BLE001 — never block a run
        logger.warning("Dispatch attribution failed: %s", errorCaught)


async def _fnSafeDispatch(
    sAction, dictRequest, connectionDocker,
    sContainerId, dictWorkflow, dictWorkflowPathCache,
    sWorkflowDirectory, fnCallback, dictInteractive,
    fdictCommitProvenance=None, sRunId="",
):
    """Wrap fnDispatchAction with error handling.

    Tags the failure log with ``sContainerId`` so the host-incident
    ring buffer (consumed by ``pipelineState._fdictReconcileStaleHeartbeat``)
    can pair the exception with the dying container's state file.

    ``sRunId`` is set as this task's run marker, which every container
    command the run starts exports (``pipelineRunner.fsRunMarkerPrefix``).
    """
    from . import attributionLog
    from .pipelineRunner import VAR_RUN_ID
    VAR_RUN_ID.set(sRunId)
    if attributionLog.fbSupervisionEnabled(dictWorkflow):
        # Thread-hop only when supervised: the unsupervised dispatch
        # path must keep its exact timing (and zero extra cost).
        await asyncio.to_thread(
            _fnRecordDispatchAttribution,
            connectionDocker, sContainerId, dictWorkflow, sAction,
        )
    try:
        await fnDispatchAction(
            sAction, dictRequest, connectionDocker,
            sContainerId, dictWorkflow,
            dictWorkflowPathCache, sWorkflowDirectory,
            fnCallback, dictInteractive=dictInteractive,
            fdictCommitProvenance=fdictCommitProvenance,
        )
    except Exception as errorCaught:
        logger.error(
            "Pipeline action '%s' failed: %s", sAction, errorCaught,
            exc_info=True,
            extra={"sContainerId": sContainerId},
        )
        try:
            await fnCallback({
                "sType": "failed",
                "iExitCode": 1,
                "sMessage": fsSanitizeExceptionForClient(errorCaught),
            })
        except Exception:
            pass


# Actions whose dispatch runs workflow commands and therefore must
# pass the freshness gate; interactive responses and kills act on a
# run already in flight, which keeps the workflow it started with.
_SET_RUN_DISPATCH_ACTIONS = {
    "runAll", "forceRunAll", "runFrom", "runSelected",
    "verify", "runAllTests",
}


async def _fdictStaleWorkflowRefusal(
    dictCtx, sContainerId, sAction, dictRequest, dictWorkflowBound,
    dictWorkflowPathCache, fdictReloadBoundWorkflow=None,
):
    """Return a typed ``runRefused`` when the bound workflow is stale.

    The guarantee, in the spec's words: *the bound workflow matched
    the exact bytes read during the pre-dispatch check* — three-way
    agreement between the caller-acknowledged exact-source
    fingerprint, the session record, and the file's bytes read NOW.
    Not "no edit exists": the check is check-then-act, and an edit
    landing after the read is the next dispatch's problem.

    The freshness authority is the EXACT-SOURCE fingerprint (sha256 of
    the file's bytes), never the canonical one — they differ for any
    hand-edited or migrated project. On a disk mismatch the refusal
    RELOADS the cache and publishes through the workflow epoch in the
    same operation, so the researcher is never stranded clicking Run
    against a cache nothing will refresh. A frame with NO
    acknowledgment fields is refused outright (2026-08-15 ruling —
    nothing shipped, so the legacy two-way grandfathering was
    retired): every run caller, browser and ``vaibify-do`` alike,
    must acknowledge the copy it is acting on, and the refusal names
    the rebuild as the fix for an old in-container CLI.
    """
    if dictCtx is None or dictWorkflowBound is None:
        return None
    if sAction not in _SET_RUN_DISPATCH_ACTIONS:
        return None
    sWorkflowPath = dictWorkflowPathCache.get(sContainerId, "")
    sRecordFingerprint = dictWorkflowBound.get("_sSourceFingerprint", "")
    if not sWorkflowPath or not sRecordFingerprint:
        return None
    try:
        baDiskBytes = await asyncio.to_thread(
            dictCtx["docker"].fbaFetchFile, sContainerId, sWorkflowPath,
        )
        sDiskFingerprint = hashlib.sha256(baDiskBytes).hexdigest()
    except Exception as errorRead:
        return _fdictSupersededRefusalEvent(
            sAction, dictRequest, sRecordFingerprint,
            f"project.json could not be read for the pre-dispatch "
            f"check ({fsSanitizeExceptionForClient(errorRead)})",
        )
    if sDiskFingerprint != sRecordFingerprint:
        dictLiveNow = await _fdictReloadTheBoundWorkflow(
            dictCtx, sContainerId, sWorkflowPath, sDiskFingerprint,
            fdictReloadBoundWorkflow,
        )
        return _fdictSupersededRefusalEvent(
            sAction, dictRequest,
            dictLiveNow.get("_sSourceFingerprint", ""),
            "project.json changed on disk after this dashboard loaded "
            "it; the dashboard has been refreshed",
        )
    sAckFingerprint = dictRequest.get("sAcknowledgedSourceFingerprint")
    sAckPath = dictRequest.get("sAcknowledgedWorkflowPath")
    if sAckFingerprint is None and sAckPath is None:
        return _fdictSupersededRefusalEvent(
            sAction, dictRequest, sRecordFingerprint,
            "the run frame carried no acknowledged workflow "
            "fingerprint; this caller predates the acknowledgment "
            "contract — rebuild the container image to update its "
            "vaibify-do",
        )
    if sAckFingerprint != sRecordFingerprint or (
        sAckPath is not None and sAckPath != sWorkflowPath
    ):
        return _fdictSupersededRefusalEvent(
            sAction, dictRequest, sRecordFingerprint,
            "this dashboard was showing a superseded copy of the "
            "project; it has been refreshed",
        )
    return None


async def _fdictReloadTheBoundWorkflow(
    dictCtx, sContainerId, sWorkflowPath, sDiskFingerprint,
    fdictReloadBoundWorkflow,
):
    """Reload the workflow a socket serves after it changed on disk.

    The open project's through the reload detector, which publishes the
    change to the dashboard; an agent's own project through the socket's
    reloader, because the hub's cache does not hold it.
    """
    if fdictReloadBoundWorkflow is not None:
        try:
            return await asyncio.to_thread(fdictReloadBoundWorkflow) or {}
        except (ValueError, FileNotFoundError) as errorReload:
            logger.warning("Agent project reload failed: %s", errorReload)
            return {}
    from . import workflowReloadDetector
    workflowReloadDetector.fdictMaybeReloadWorkflow(
        dictCtx, sContainerId, sWorkflowPath,
        {sWorkflowPath: "present"},
        sPolledFingerprint=sDiskFingerprint,
    )
    return dictCtx["workflows"].get(sContainerId) or {}


def _fdictSupersededRefusalEvent(
    sAction, dictRequest, sCurrentFingerprint, sCause,
):
    """Build the typed stale-workflow refusal.

    ``sReason`` is what the frontend and ``vaibify-do`` branch on —
    the generic refusal toast reads "already running", which is
    actively false here. The current fingerprint rides along so a
    client that has already applied the current workflow can
    re-acknowledge without another round-trip.
    """
    return {
        "sType": "runRefused",
        "sReason": "workflowSuperseded",
        "sAction": sAction,
        "listStepIndices": dictRequest.get("listStepIndices", []),
        "sCurrentSourceFingerprint": sCurrentFingerprint,
        "sMessage": (
            f"Refused '{sAction}': {sCause}. Review the refreshed "
            "project and run again — nothing was started."
        ),
    }


def _fsNameLivePipelineProject(
    dictPipelineTasks, sContainerId, sProjectRepoPath,
):
    """Return "project 'name' (repo)" for the project's live run, or ""."""
    taskLive = pipelineRunSlots.ftaskLiveRunOfProject(
        dictPipelineTasks, sContainerId, sProjectRepoPath,
    )
    sRepoPath = getattr(taskLive, "sProjectRepoPath", "")
    if not sRepoPath:
        return ""
    sName = getattr(taskLive, "sWorkflowName", "")
    return f"project '{sName}' ({sRepoPath})"


def _fbRefuseWhilePipelineTaskLive(
    dictPipelineTasks, sContainerId, sProjectRepoPath,
):
    """Return True when the project already has a pipeline action running.

    One live pipeline action per PROJECT, enforced at dispatch so the
    guarantee holds for every lane — a duplicated browser tab, a
    reconnected socket after a mid-run detach, and the in-container
    ``vaibify-do`` agent alike. Two runs of one project would write one
    run-state file and one set of outputs. Runs of OTHER projects in the
    container are allowed once acknowledged
    (:func:`_fdictConcurrentRunNotice`), and the carrier refuses a
    second member for the same project as the backstop.
    """
    return pipelineRunSlots.fbProjectRunIsLive(
        dictPipelineTasks, sContainerId, sProjectRepoPath,
    )


def _fdictConcurrentRunNotice(
    connectionDocker, dictPipelineTasks, sContainerId, sRunProject,
):
    """Return the notice for a run joining other projects' runs, or {}.

    The container's limits are read only when there is something to
    warn about, so an ordinary run costs no extra Docker call.
    """
    listOtherRuns = [
        taskRun for taskRun in pipelineRunSlots.flistLiveRuns(
            dictPipelineTasks, sContainerId,
        )
        if taskRun.sProjectRepoPath != sRunProject
    ]
    if not listOtherRuns:
        return {}
    return pipelineRunSlots.fdictBuildConcurrentRunNotice(
        listOtherRuns,
        pipelineRunSlots.fdictReadContainerLimits(
            connectionDocker, sContainerId,
        ),
    )


def _fdictConcurrentRunRefusal(sAction, dictRequest, dictNotice):
    """Return the refusal that asks the caller to acknowledge sharing.

    Not a denial: the dashboard answers it with a confirmation and
    re-sends the frame acknowledged, and ``vaibify-do`` acknowledges on
    the agent's behalf and prints the notice.
    """
    return {
        "sType": "runRefused",
        "sReason": pipelineRunSlots.S_REFUSAL_CONCURRENT_RUN,
        "sAction": sAction,
        "listStepIndices": dictRequest.get("listStepIndices", []),
        "dictOriginalRequest": dictRequest,
        **dictNotice,
        "sMessage": (
            dictNotice["sMessage"] + " Nothing was started; confirm to "
            "run it anyway."
        ),
    }


def _fsDescribeBlockingMutationWork(dictDurableContext):
    """Return what holds this container's mutation lock, or ``""``.

    The blind spot beside :func:`_fbRefuseWhilePipelineTaskLive`, which
    consults ``dictPipelineTasks`` and so sees only pipeline actions
    dispatched over THIS WebSocket. An HTTP route holding the drain —
    a test run, a plot conversion, a clean — is invisible to it, so a
    Run Step arriving mid-test-suite was not refused: it reached
    ``fdictLaunchDurableTask``, blocked on the mutation lock for as
    long as that work took, and the researcher saw an unexplained wait
    with no way to tell a slow container from a wedged one. Refusing at
    once and naming the holder is the rule transfers already follow;
    nothing here waits, and reading the registry cannot itself block.

    Empty without a durable context (the direct-library and test path):
    there is no app state to consult, and manufacturing a refusal would
    refuse callers that never contended for a lock. Note the direction
    that matters — mode-(a) commits (draft, file, settings and workflow
    saves) register NO supervisor and take NO lock, so they never
    appear here and must never block a run.
    """
    if dictDurableContext is None:
        return ""
    from . import commitCarrier
    return commitCarrier.fsDescribeWorkBlockingAJoin(
        dictDurableContext["appState"], dictDurableContext["sName"],
        pipelineRunSlots.S_JOINABLE_PIPELINE_WORK,
    )


_SET_REMOTE_GATED_ACTIONS = frozenset({
    "runAll", "forceRunAll", "runFrom", "runSelected",
})


def _flistGateStepIndices(sAction, dictRequest, dictWorkflow):
    """Return the 0-based indices the action would run; [] when ungated.

    Mirrors the runner's real step selection (``_fbShouldRunStep`` in
    pipelineRunner.py) exactly so the gate never disagrees with what
    executes: ``runAll``/``forceRunAll``/``runFrom`` all honor each
    step's ``bRunEnabled`` flag (forceRunAll only clears run-stats, it
    does not force disabled steps), and ``runFrom`` additionally bounds
    the range by the 1-based start step. ``runSelected`` ignores
    ``bRunEnabled`` because the explicit index set overrides it, again
    matching the runner.
    """
    listSteps = dictWorkflow.get("listSteps", []) or []
    if sAction == "runSelected":
        return [
            iIndex for iIndex in _flistResolveSelectedIndices(
                dictRequest, dictWorkflow,
            )
            if 0 <= iIndex < len(listSteps)
        ]
    if sAction not in ("runAll", "forceRunAll", "runFrom"):
        return []
    iStartStep = (
        _fiResolveStartStep(dictRequest, dictWorkflow)
        if sAction == "runFrom" else 1
    )
    return [
        iIndex for iIndex, dictStep in enumerate(listSteps)
        if isinstance(dictStep, dict)
        and dictStep.get("bRunEnabled", True) is not False
        and (iIndex + 1) >= iStartStep
    ]


def _fdictCollectRemoteOverwritePaths(sAction, dictRequest, dictWorkflow):
    """Return {iStepIndex: [repo-rel paths]} of remote data in the run."""
    listSteps = dictWorkflow.get("listSteps", []) or []
    dictByStep = {}
    for iIndex in _flistGateStepIndices(
        sAction, dictRequest, dictWorkflow,
    ):
        dictStep = listSteps[iIndex]
        if not isinstance(dictStep, dict):
            continue
        listPaths = workflowManager.flistStepRemoteDataPaths(dictStep)
        if listPaths:
            dictByStep[iIndex] = listPaths
    return dictByStep


def _flistExistingRemotePaths(
    connectionDocker, sContainerId, sRepoRoot, listRelPaths,
):
    """Return the subset of repo-relative paths present on disk.

    One container exec; the heredoc form keeps hostile filenames out
    of shell-interpretation reach (same discipline as the existence
    batch in fileRoutes, duplicated here because routes import this
    module, not the other way around).
    """
    if not listRelPaths:
        return []
    listAbsPaths = [
        posixpath.join(sRepoRoot, sRelPath)
        for sRelPath in listRelPaths
    ]
    sJoined = "\n".join(listAbsPaths)
    sScript = (
        "while IFS= read -r p; do "
        "if [ -e \"$p\" ]; then echo \"$p\"; fi; "
        "done <<'__VAIBIFY_EOF__'\n" + sJoined + "\n__VAIBIFY_EOF__"
    )
    _iExit, sOutput = connectionDocker.ftResultExecuteCommand(
        sContainerId, sScript,
    )
    setExisting = {
        sLine for sLine in (sOutput or "").splitlines() if sLine
    }
    return [
        sRelPath
        for sRelPath, sAbsPath in zip(listRelPaths, listAbsPaths)
        if sAbsPath in setExisting
    ]


async def _fdictRemoteOverwriteRefusal(
    sAction, dictRequest, connectionDocker, sContainerId, dictWorkflow,
):
    """Return the remoteDataOverwrite refusal event, or None to proceed.

    The gate fires when a gated run action covers a step whose
    ``listRemoteData`` files already exist on disk and the request
    does not carry ``bConfirmRemoteOverwrite`` — a first-ever pull
    (nothing on disk yet) never prompts. Enforced at dispatch so
    every lane (browser buttons, agent CLI) meets the same gate.
    """
    if dictRequest.get("bConfirmRemoteOverwrite"):
        return None
    if sAction not in _SET_REMOTE_GATED_ACTIONS:
        return None
    dictByStep = _fdictCollectRemoteOverwritePaths(
        sAction, dictRequest, dictWorkflow,
    )
    if not dictByStep:
        return None
    sRepoRoot = dictWorkflow.get("sProjectRepoPath", "")
    if not sRepoRoot:
        return None
    listAllPaths = sorted({
        sPath
        for listPaths in dictByStep.values()
        for sPath in listPaths
    })
    listExisting = await asyncio.to_thread(
        _flistExistingRemotePaths,
        connectionDocker, sContainerId, sRepoRoot, listAllPaths,
    )
    if not listExisting:
        return None
    return _fdictRemoteOverwriteEvent(
        sAction, dictRequest, dictWorkflow, dictByStep, listExisting,
    )


def _fdictRemoteOverwriteEvent(
    sAction, dictRequest, dictWorkflow, dictByStep, listExisting,
):
    """Build the refusal event, echoing what a confirm needs to resend."""
    from .pipelineUtils import fsLabelFromStepIndex
    setExisting = set(listExisting)
    listGatedIndices = sorted(
        iIndex for iIndex, listPaths in dictByStep.items()
        if setExisting & set(listPaths)
    )
    listLabels = [
        fsLabelFromStepIndex(dictWorkflow, iIndex)
        for iIndex in listGatedIndices
    ]
    return {
        "sType": "runRefused",
        "sReason": "remoteDataOverwrite",
        "sAction": sAction,
        "listStepIndices": listGatedIndices,
        "listStepLabels": listLabels,
        "listRemoteOverwritePaths": listExisting,
        "dictOriginalRequest": {
            sKey: dictRequest.get(sKey)
            for sKey in (
                "iStartStep", "sStartStepLabel",
                "listStepIndices", "listStepLabels", "sRunMode",
            )
            if dictRequest.get(sKey) is not None
        },
        "sMessage": (
            f"Refused '{sAction}': step(s) "
            f"{', '.join(listLabels)} pull remote data that would "
            f"overwrite the canonical committed copy "
            f"({', '.join(listExisting)}). Ask the researcher, then "
            "re-issue with bConfirmRemoteOverwrite=true "
            "(CLI: --confirm-remote-overwrite)."
        ),
    }


def _fdictLaunchRefusalEvent(sAction, dictRequest):
    """Return the refusal for a run the carrier would not launch.

    The carrier refuses for one of two reasons a researcher acts on
    differently: the container is busy, or a Quit has closed the
    admission gate. Naming a Quit as "already running" would send them
    to the Kill button for a hub that is going away.
    """
    from vaibify.config.mutationAdmission import (
        S_SHUTTING_DOWN_REFUSAL, fbAdmissionGateClosed,
    )
    if not fbAdmissionGateClosed():
        return _fdictBusyRefusalEvent(sAction, dictRequest)
    return {
        "sType": "runRefused",
        "sAction": sAction,
        "listStepIndices": dictRequest.get("listStepIndices", []),
        "sHolderProject": "",
        "sMessage": f"Refused '{sAction}': {S_SHUTTING_DOWN_REFUSAL}.",
    }


def _fdictBusyRefusalEvent(
    sAction, dictRequest, sBusyDescription="", sHolderProject="",
):
    """Return the honest refusal event for a run-while-busy attempt.

    Carries the refused step indices so the browser can reset only the
    lights it optimistically set to "queued", leaving the in-flight
    run's statuses untouched.

    ``sBusyDescription`` NAMES what holds the container when the
    blocker is a carrier worker rather than a pipeline action: an
    ``asyncio.Lock`` knows only that it is held, and "busy" cannot tell
    a researcher whether to wait two seconds or abandon the attempt.
    The REMEDY differs with the blocker, so it is not shared text — the
    Kill button stops a pipeline action and does nothing to a carrier
    worker, and a refusal that misdescribes its own remedy sends the
    researcher to a control that cannot help.

    ``sHolderProject`` names the project whose pipeline holds the
    container. It matters most when that is NOT the requester's own:
    a container hosting two projects runs one pipeline at a time, and
    "already running" with no name reads as this project's own steps
    running mysteriously (researcher-reported, 2026-09-23).
    """
    sHolder = sHolderProject or "a pipeline action"
    sVerb = "is already running a pipeline" if sHolderProject else (
        "is already running"
    )
    return {
        "sType": "runRefused",
        "sAction": sAction,
        "listStepIndices": dictRequest.get("listStepIndices", []),
        "sHolderProject": sHolderProject,
        "sMessage": (
            f"Refused '{sAction}': {sBusyDescription} is still running "
            "in this container and holds it until it finishes. Retry "
            "when it does."
            if sBusyDescription else
            f"Refused '{sAction}': {sHolder} {sVerb} in this "
            "container. Wait for it to finish, or stop it with the "
            "Kill button, then retry."
        ),
    }


def _fnHandleInteractiveResponse(
    dictInteractive, sAction, dictRequest,
):
    """Set the resume/skip response on the interactive context."""
    from .pipelineRunner import fnSetInteractiveResponse
    iPauseSequence = dictRequest.get("iPauseSequence")
    if sAction == "interactiveResume":
        fnSetInteractiveResponse(
            dictInteractive, "resume", iPauseSequence)
    elif sAction == "interactiveSkip":
        fnSetInteractiveResponse(
            dictInteractive, "skip", iPauseSequence)


def _fnHandleInteractiveComplete(dictInteractive, dictRequest):
    """Signal the command's end; without its exit code nobody knows it."""
    from .pipelineRunner import fnSetInteractiveResponse
    iExitCode = dictRequest.get("iExitCode")
    if type(iExitCode) is not int:
        return
    fnSetInteractiveResponse(
        dictInteractive, f"complete:{iExitCode}",
        dictRequest.get("iPauseSequence"),
    )


# ---------------------------------------------------------------
# Terminal session functions
# ---------------------------------------------------------------

I_TERMINAL_ABNORMAL_EXIT_CODE = 130


def fnSignalTerminalAbnormalExit(dictInteractive, iPauseSequence):
    """Post a complete:130 sentinel to the interactive context.

    The runner's interactive paused-state awaits on
    ``interactiveSteps.fnSetInteractiveResponse``. When the terminal
    WebSocket dies abnormally (subprocess crash, kernel hangup, exec
    pipe break) the runner would otherwise block forever. This helper
    converts the dead terminal into a runner-visible step failure.

    Callers should pass ``dictInteractive`` only when the terminal
    session is tied to an active interactive step. ``None`` is a
    no-op so the helper is safe to call from generic terminal paths.
    ``iPauseSequence`` is the wait the terminal opened during: closing
    an earlier step's terminal must not end a later step's command.
    """
    if dictInteractive is None:
        return
    from .interactiveSteps import fnSetInteractiveResponse
    fnSetInteractiveResponse(
        dictInteractive,
        f"complete:{I_TERMINAL_ABNORMAL_EXIT_CODE}",
        iPauseSequence,
    )


async def _fnApplyPendingResizeAndAcknowledge(
    session, websocket, dictPendingResize,
):
    """Apply a queued PTY resize between reads, then acknowledge it.

    The ioctl happens HERE, in the read loop, so the acknowledgement
    marks an exact point in the OUTPUT stream and the browser can
    reflow without painting old-width text into a re-wrapped buffer.
    Why that ordering, and what it measured, is in
    tests/testTerminalResizeOrdering.py.
    """
    if not dictPendingResize:
        return
    # DRAIN FIRST: the pty still holds frames composed for the OLD
    # width. Acknowledging before forwarding them measured three
    # stale frames on a real pane; draining first, one.
    while True:
        baPending = session.fbaReadOutput()
        if not baPending:
            break
        await websocket.send_bytes(baPending)
    iRows = dictPendingResize.get("iRows", 24)
    iColumns = dictPendingResize.get("iColumns", 80)
    iSequence = dictPendingResize.get("iSequence", 0)
    dictPendingResize.clear()
    session.fnResize(iRows, iColumns)
    await websocket.send_json({
        "sType": "resizeApplied",
        "iSequence": iSequence,
        "iRows": iRows,
        "iColumns": iColumns,
    })


async def _fbReadOnceAndForward(session, websocket):
    """Read one chunk and forward to the websocket; True on success."""
    baOutput = session.fbaReadOutput()
    if baOutput:
        await websocket.send_bytes(baOutput)
    else:
        await asyncio.sleep(0.05)
    return True


async def fnTerminalReadLoop(
    session, websocket, dictInteractive=None, dictPendingResize=None,
    iPauseSequence=None,
):
    """Continuously read terminal output and send to WebSocket.

    Posts ``complete:130`` to ``dictInteractive`` via
    :func:`fnSignalTerminalAbnormalExit` on abnormal exit so a runner
    paused at ``interactiveComplete`` does not block forever. It answers
    the wait ``iPauseSequence`` the terminal was opened for, never the
    one that is current when this loop starts or ends.
    """
    bAbnormal = False
    try:
        while session._bRunning:
            try:
                await _fnApplyPendingResizeAndAcknowledge(
                    session, websocket, dictPendingResize,
                )
                await _fbReadOnceAndForward(session, websocket)
            except Exception:
                bAbnormal = True
                break
    finally:
        if bAbnormal or not session._bRunning:
            fnSignalTerminalAbnormalExit(dictInteractive, iPauseSequence)


async def fnTerminalInputLoop(
    session, websocket, fbFrameCredentialStillActive=None,
    dictPendingResize=None,
):
    """Receive WebSocket messages and route to terminal session.

    Applies the same per-frame re-auth backstop as the pipeline loop:
    keystrokes from a REVOKED browser session are refused, never
    forwarded into the container.
    """
    while True:
        message = await websocket.receive()
        if message.get("type") == "websocket.disconnect":
            break
        if fbFrameCredentialStillActive is not None and (
            not fbFrameCredentialStillActive()
        ):
            await websocket.close(code=4401)
            break
        if "bytes" in message:
            session.fnSendInput(message["bytes"])
        elif "text" in message:
            _fnHandleTerminalText(
                session, message["text"], dictPendingResize,
            )


def _fnHandleTerminalText(session, sText, dictPendingResize=None):
    """Parse a JSON text message and handle resize or kill.

    A resize is QUEUED, not applied: see
    :func:`_fnApplyPendingResizeAndAcknowledge`. ``dictPendingResize``
    is ``None`` only for callers with no read loop (direct-library and
    test paths), which resize at once and get no acknowledgement.
    """
    try:
        dictData = json.loads(sText)
    except (json.JSONDecodeError, ValueError):
        return
    if dictData.get("sType") == "resize":
        iRows = max(1, min(500, int(dictData.get("iRows", 24))))
        iColumns = max(1, min(1000, int(dictData.get("iColumns", 80))))
        if dictPendingResize is None:
            session.fnResize(iRows, iColumns)
            return
        dictPendingResize.update({
            "iRows": iRows,
            "iColumns": iColumns,
            "iSequence": int(dictData.get("iSequence") or 0),
        })
    elif dictData.get("sType") == "kill":
        session.fnKillForeground()


async def fnRejectTerminalStart(websocket, error):
    """Send error and close WebSocket when terminal start fails."""
    await websocket.send_json(
        {"sType": "error", "sMessage": f"Terminal failed: {error}"}
    )
    await websocket.close()


async def fnRejectNotConnected(websocket):
    """Send not-connected error and close WebSocket."""
    await websocket.send_json(
        {"sType": "error", "sMessage": "Not connected"}
    )
    await websocket.close()


async def fnRunTerminalSession(
    session, websocket, dictTerminalSessions, dictInteractive=None,
    fbFrameCredentialStillActive=None, sIntroductionBanner="",
    iPauseSequence=None,
):
    """Manage terminal session lifecycle after successful start.

    ``dictInteractive`` is the context of the run whose interactive step
    asked for this terminal, and ``iPauseSequence`` the wait it asked
    during; a terminal nobody's step asked for has neither. With them,
    ``fnTerminalReadLoop`` posts a ``complete:130`` sentinel on abnormal
    exit so a runner paused at ``interactiveComplete`` does not deadlock
    when the terminal-WS dies (audit HIGH #9).

    ``sIntroductionBanner`` is sent as the session's FIRST output
    bytes, before any shell output reaches the pane — the host lane's
    per-session reminder that the shell runs on the researcher's own
    machine. Empty (the container lane) sends nothing.

    The close path drains the session's containment record BEFORE the
    socket close (design §7: a socket closing is not a terminal dying):
    input is fenced, the recorded process group is terminated and
    PROVEN empty in a worker thread — or the record retains-and-
    quarantines — and only then are the exit keystrokes and socket
    close of ``fnClose`` a mere courtesy instead of the only teardown.
    """
    sSessionId = session.sSessionId
    taskReader = None
    try:
        # Inside the try: a socket closing mid-start still reaches the drain.
        dictTerminalSessions[sSessionId] = session
        await websocket.send_json(
            {"sType": "connected", "sSessionId": sSessionId}
        )
        if sIntroductionBanner:
            await websocket.send_bytes(sIntroductionBanner.encode("utf-8"))
        # The two loops share one slot: the input loop puts a requested
        # resize in, the read loop takes it out and acknowledges it at a
        # known point in the output stream.
        dictPendingResize = {}
        taskReader = asyncio.create_task(
            fnTerminalReadLoop(
                session, websocket, dictInteractive, dictPendingResize,
                iPauseSequence,
            )
        )
        await fnTerminalInputLoop(
            session, websocket,
            fbFrameCredentialStillActive=fbFrameCredentialStillActive,
            dictPendingResize=dictPendingResize,
        )
    except WebSocketDisconnect:
        pass
    except asyncio.CancelledError:
        # Hub shutdown: uvicorn cancels every still-running task once
        # its graceful window expires, and a terminal tab left open is
        # exactly such a task. Exiting cleanly matches how every other
        # long-lived loop here treats shutdown cancellation
        # (serverLifespan's sweepers), and it is only honest because
        # the teardown below runs first and is cancellation-proof, so
        # by the time this returns the containment record is settled
        # or quarantined. Re-raising instead put a full
        # "Exception in ASGI application" traceback on the console of
        # every clean shutdown with a terminal open, which reads as a
        # crash. Logged rather than silent: the shutdown DID interrupt
        # a live shell.
        logger.info(
            "Terminal session %s ended by hub shutdown; its "
            "containment record was drained first", sSessionId,
        )
    finally:
        if taskReader is not None:
            taskReader.cancel()
        await _fnDrainAndCloseTerminalSession(
            session, sSessionId, dictTerminalSessions,
        )


async def _fnDrainAndCloseTerminalSession(
    session, sSessionId, dictTerminalSessions,
):
    """Drain the containment record, then close — surviving cancellation.

    A plain ``await`` here is not enough. One ``task.cancel()`` does
    let a ``finally``'s await finish (verified, not assumed — the
    opposite is the natural guess and it is wrong), but a cancel
    arriving while the drain's blocking Docker probes are still in
    flight makes that await raise, and then ``fnClose`` and the
    registry removal never run at all. That is the shape seen on a
    real shutdown.

    The drain runs in a worker thread, which cannot be interrupted, so
    abandoning the await would not stop it — it would only stop us
    learning whether it PROVED the process group empty, which is the
    single fact the record's honesty rests on. So the await is
    shielded and then re-awaited.

    A second cancellation ends the wait for good; nothing further can
    be done in async-land, and the outcome stays safe because an
    unproven record retains-and-quarantines rather than settling. The
    lifespan shutdown hook's ``fdictDrainAllTerminalRecords`` is the
    backstop, and it runs after task cancellation by uvicorn's own
    ordering. ``fnClose`` and the registry pop are synchronous and sit
    in a ``finally``, so they run on every path.
    """
    import contextlib

    from . import terminalContainment

    taskDrain = asyncio.create_task(
        asyncio.to_thread(
            terminalContainment.fdictDrainSessionRecord, session,
        ),
    )
    try:
        with contextlib.suppress(asyncio.CancelledError):
            try:
                await asyncio.shield(taskDrain)
            except asyncio.CancelledError:
                await taskDrain
    finally:
        session.fnClose()
        dictTerminalSessions.pop(sSessionId, None)


# ---------------------------------------------------------------
# Pipeline WebSocket handler
# ---------------------------------------------------------------

async def fnHandlePipelineWs(
    websocket, dictCtx, sContainerId, fbFrameCredentialStillActive=None,
    sClientWarning="",
):
    """Accept and run the pipeline WebSocket session.

    The workflow is NOT captured for the socket's lifetime: the loop
    receives a live-cache getter, so a reload-detector rebind reaches
    the very next dispatch instead of every later dispatch silently
    running the pre-edit object (spec D1). The ``workflowBound`` event
    tells the client which workflow this socket serves and its current
    exact-source fingerprint, so a caller with no other channel — the
    in-container ``vaibify-do``, whose token names no workflow — can
    echo an acknowledgment in its run frames. A stale in-container
    client is warned INSIDE that event, because the client requires it
    to be the first frame.
    """
    await websocket.accept()
    dictBinding = await _fdictBindSocketToItsProject(
        websocket, dictCtx, sContainerId,
    )
    if dictBinding is None:
        return
    dictWorkflow = dictBinding["fdictGetWorkflow"]()
    sWorkflowPath = dictBinding["dictPaths"][sContainerId]
    dictBoundEvent = {
        "sType": "workflowBound",
        "sWorkflowPath": sWorkflowPath,
        "sProjectDirectory": agentProjectScope.fsProjectDirectoryOfWorkflow(
            sWorkflowPath,
        ),
        "sProjectName": dictWorkflow.get("sWorkflowName", ""),
        "sExactSourceFingerprint": dictWorkflow.get(
            "_sSourceFingerprint", "",
        ),
    }
    if sClientWarning:
        dictBoundEvent["sClientWarning"] = sClientWarning
    await websocket.send_json(dictBoundEvent)
    try:
        await fnPipelineMessageLoop(
            websocket, dictCtx["docker"], sContainerId,
            dictWorkflow, dictBinding["dictPaths"],
            posixpath.dirname(sWorkflowPath),
            dictPipelineTasks=dictCtx["pipelineTasks"],
            dictDurableContext=_fdictBuildDurableDispatchContext(
                websocket, dictCtx, sContainerId,
            ),
            fbFrameCredentialStillActive=fbFrameCredentialStillActive,
            fdictGetLiveWorkflow=dictBinding["fdictGetWorkflow"],
            dictCtx=dictCtx,
            fdictReloadBoundWorkflow=dictBinding["fdictReloadWorkflow"],
        )
    except WebSocketDisconnect:
        pass


async def _fdictBindSocketToItsProject(websocket, dictCtx, sContainerId):
    """Return the project a pipeline socket serves, or None if refused.

    The open project, unless the in-container agent declared another
    one when it connected: a container runs several projects at once,
    and an agent's runs belong to the project it works in, not to
    whichever one the dashboard happens to show.
    """
    sDeclared = websocket.query_params.get(
        agentProjectScope.S_AGENT_PROJECT_QUERY, "",
    )
    if agentProjectScope.fbServesAnotherProject(
        sDeclared, dictCtx["paths"].get(sContainerId, ""),
    ):
        return await _fdictBindToTheAgentsProject(
            websocket, dictCtx, sContainerId, sDeclared,
        )
    if not dictCtx["workflows"].get(sContainerId):
        # The socket twin of fdictRequireWorkflow's logged refusal: a
        # "Not connected" answer for a project the researcher can see
        # rendered went undiagnosable (2026-08-14) because this path
        # said nothing about what the cache held instead.
        logger.warning(
            "Pipeline socket refused not-connected for %r; the "
            "workflow cache holds %s",
            sContainerId, sorted(dictCtx["workflows"]),
        )
        await fnRejectNotConnected(websocket)
        return None
    return {
        "dictPaths": dictCtx["paths"],
        "fdictGetWorkflow": lambda: dictCtx["workflows"].get(sContainerId),
        "fdictReloadWorkflow": None,
    }


async def _fdictBindToTheAgentsProject(
    websocket, dictCtx, sContainerId, sDeclared,
):
    """Bind a socket to the agent's own project, read from its file.

    The workflow is held by this socket alone -- the hub's cache holds
    only the open project -- and the freshness gate reloads it from the
    same file when it changes on disk.
    """
    try:
        sWorkflowPath = await asyncio.to_thread(
            agentProjectScope.fsResolveAgentProjectWorkflowPath,
            dictCtx["docker"], sContainerId, sDeclared,
            projectRoots.fsResolveProjectRoot(sContainerId, WORKSPACE_ROOT),
        )
        dictHolder = {"dictWorkflow": await asyncio.to_thread(
            _fdictLoadAgentProjectWorkflow, dictCtx, sContainerId,
            sWorkflowPath,
        )}
    except (ValueError, FileNotFoundError) as errorBind:
        # A ValueError here is the hub's own sentence naming what it
        # could not find and what to do; collapsing it into a generic
        # failure would leave the agent nothing to act on.
        await websocket.send_json({
            "sType": "runRefused", "sReason": "projectUnresolved",
            "sMessage": (
                str(errorBind) if isinstance(errorBind, ValueError)
                else fsSanitizeExceptionForClient(errorBind)
            ),
        })
        await websocket.close(code=1000)
        return None

    def fdictReloadWorkflow():
        dictHolder["dictWorkflow"] = _fdictLoadAgentProjectWorkflow(
            dictCtx, sContainerId, sWorkflowPath,
        )
        return dictHolder["dictWorkflow"]
    return {
        "dictPaths": {sContainerId: sWorkflowPath},
        "fdictGetWorkflow": lambda: dictHolder["dictWorkflow"],
        "fdictReloadWorkflow": fdictReloadWorkflow,
    }


def _fdictLoadAgentProjectWorkflow(dictCtx, sContainerId, sWorkflowPath):
    """Load a project's workflow as connect does, for a socket to hold."""
    from . import containerGit
    dictWorkflow = workflowManager.fdictLoadWorkflowFromContainer(
        dictCtx["docker"], sContainerId, sWorkflowPath,
    )
    dictWorkflow["sProjectRepoPath"] = (
        containerGit.fsDetectProjectRepoInContainer(
            dictCtx["docker"], sContainerId, sWorkflowPath,
        )
    )
    return dictWorkflow


def _fdictBuildDurableDispatchContext(websocket, dictCtx, sContainerId):
    """Bind the socket's owner name and lane tuple for mode-(c) launches.

    Returns ``None`` when the socket cannot be bound to an owned
    container (a viewer serving an unclaimed container, or a test
    harness with no owner map) — dispatch then runs on the legacy
    unregistered path rather than refusing work the ownership model
    does not yet cover.
    """
    appState = getattr(getattr(websocket, "app", None), "state", None)
    if appState is None:
        return None
    dictContainerOwners = dictCtx.get("dictContainerOwners", {}) or {}
    for sName, recordOwner in dictContainerOwners.items():
        if recordOwner.sContainerId == sContainerId or sName == sContainerId:
            break
    else:
        return None
    from . import commitCarrier
    dictLaneTuple = commitCarrier.fdictBuildLaneTupleFromWebSocket(
        appState, sName, websocket,
    )
    if dictLaneTuple is None:
        return None
    return {
        "appState": appState,
        "sName": sName,
        "dictLaneTuple": dictLaneTuple,
    }


# ---------------------------------------------------------------
# Container connection helpers
# ---------------------------------------------------------------

def _fsResolveContainerUser(dictCtx, sContainerId):
    """Query the container for its built-in user."""
    try:
        iExitCode, sOutput = dictCtx["docker"].ftResultExecuteCommand(
            sContainerId, "printenv CONTAINER_USER",
        )
        if iExitCode == 0 and sOutput.strip():
            return sOutput.strip()
    except Exception:
        pass
    return "researcher"


def _fnAuthorizeContainer(dictCtx, sContainerId, sBrowserSessionId=""):
    """Cache the container's user and register the viewer's served record.

    Hub authorization is decided by the lease recorded at claim time, so
    a hub never adds an ownership record here (doing so would re-open the
    append-only authorization leak the lease model closes). The viewer
    holds exactly one container for its process lifetime and has no claim
    route, so its served container is recorded in ``dictContainerOwners``
    here purely to keep the idle busy-veto honest about a mid-run viewer.
    The browser session id is threaded through so the viewer's
    first-connect ownership is bound to the connecting session.

    A host project takes neither container touch (host-mode decision
    6): the executing user IS the host user — resolved in-process, no
    subprocess — and no agent session is pushed, because no agent
    token exists to deliver and there is no container to write
    ``/tmp/vaibify-session.env`` into.
    """
    _fnRegisterViewerServedContainer(
        dictCtx, sContainerId, sBrowserSessionId,
    )
    from vaibify.config.registryManager import fbIsHostProject
    if fbIsHostProject(sContainerId):
        dictCtx["containerUsers"][sContainerId] = getpass.getuser()
        return
    dictCtx["containerUsers"][sContainerId] = (
        _fsResolveContainerUser(dictCtx, sContainerId)
    )
    _fnPushAgentSession(dictCtx, sContainerId)


def _fnRegisterViewerServedContainer(
    dictCtx, sContainerId, sBrowserSessionId="",
):
    """Establish a viewer's ownership of its served container (first-come).

    The viewer has no claim route, so first connect *establishes*
    ownership: it mints its own lease here and keys the record by the
    SAME canonical name the gate, reaper, and keep-alive teardown use
    (per the owner-map key decision) -- keying by the raw docker id would
    make every gate lookup miss and would stop keep-alive by the wrong
    key on teardown. The record is bound to the connecting browser
    session (``sBrowserSessionId``) so a later connect can be arbitrated:
    the same session (or an unbound, transitional owner) reclaims the
    same lease idempotently, while a DIFFERENT non-empty session is
    refused 409 -- a viewer serves one local researcher, first-come-wins.
    Transitionally (shared-token era) no credential resolves, so
    ``sBrowserSessionId`` is '' and the record is left unbound, preserving
    the current viewer flow. The minted lease is stashed on
    ``dictCtx['sViewerLease']`` so the connect response can hand it to the
    viewer's browser, which then presents it on its WebSockets.
    """
    if dictCtx.get("bIsHub"):
        return
    dictContainerOwners = dictCtx.get("dictContainerOwners")
    if dictContainerOwners is None:
        return
    sName = fsContainerNameForId(dictCtx.get("docker"), sContainerId)
    recordOwner = dictContainerOwners.get(sName)
    if recordOwner is not None:
        _fnAuthorizeExistingViewerOwner(recordOwner, sBrowserSessionId)
        dictCtx["sViewerLease"] = recordOwner.sLeaseId
        return
    # Cardinality on the creation path (design §9): a session that
    # already holds a different container is refused before a second
    # record is minted. This read runs synchronously on the event loop
    # (no await between check and write), so it cannot interleave with
    # the lock-guarded claim path's read-check-write.
    sHeldElsewhereName = containerOwnership.fsConflictingHeldContainer(
        dictCtx.get("dictSessionOwner"), sBrowserSessionId, sName,
    )
    if sHeldElsewhereName:
        raise HTTPException(
            409,
            "This browser session already holds container "
            f"'{sHeldElsewhereName}'; release it before connecting another",
        )
    sLeaseId = containerOwnership.fsMintLease()
    dictContainerOwners[sName] = containerOwnership.OwnerRecord(
        sLeaseId=sLeaseId, fileHandleLock=None,
        sAgentToken=containerOwnership.fsMintAgentToken(sName),
        sContainerId=sContainerId,
        sBrowserSessionId=sBrowserSessionId,
    )
    dictSessionOwner = dictCtx.get("dictSessionOwner")
    if dictSessionOwner is not None and sBrowserSessionId:
        dictSessionOwner[sBrowserSessionId] = sName
    dictCtx["sViewerLease"] = sLeaseId


def _fnAuthorizeExistingViewerOwner(recordOwner, sBrowserSessionId):
    """Refuse a viewer re-connect from a session that is not the owner.

    An unbound owner (transitional, shared-token era) admits any
    re-connect; a bound owner admits only its own session. A different
    non-empty session is a second researcher racing the viewer and is
    refused, mirroring the hub claim's copied-lease arbitration.
    """
    if recordOwner.sBrowserSessionId == "":
        return
    if recordOwner.sBrowserSessionId == sBrowserSessionId:
        return
    raise HTTPException(409, "In use in another browser session")


def _fsAgentTokenForContainerId(dictCtx, sContainerId):
    """Return the owning session's per-container agent token, or ''."""
    dictContainerOwners = dictCtx.get("dictContainerOwners") or {}
    sName = fsContainerNameForId(dictCtx.get("docker"), sContainerId)
    return containerOwnership.fsAgentTokenForName(dictContainerOwners, sName)


def _fnPushAgentSession(dictCtx, sContainerId):
    """Write the vaibify-do session + catalog into the container.

    The agent receives this container's own per-container token, never
    the hub-wide session token, so its credential authorizes only the
    container it runs inside.
    """
    sAgentToken = _fsAgentTokenForContainerId(dictCtx, sContainerId)
    try:
        agentSessionBridge.fnPushAgentSessionToContainer(
            dictCtx["docker"], sContainerId,
            sAgentToken, dictCtx.get("iPort", 0),
        )
    except Exception as error:
        logger.warning(
            "Agent session push failed for %s: %s",
            sContainerId, error,
        )


def _fdictConnectNoWorkflow(dictCtx, sContainerId, sBrowserSessionId=""):
    """Return response for no-workflow mode."""
    _fnAuthorizeContainer(dictCtx, sContainerId, sBrowserSessionId)
    return {
        "sContainerId": sContainerId,
        "sWorkflowPath": None,
        "dictWorkflow": None,
        "sLeaseId": dictCtx.get("sViewerLease", ""),
        "sProjectMode": fsProjectModeOfResource(sContainerId),
        "sWorkspaceRoot": fsWorkspaceRootOfResource(sContainerId),
        "dictExecutionTopology": fdictExecutionTopology(
            fsProjectModeOfResource(sContainerId),
        ),
        "sExecutionHostname": fsExecutionHostname(),
        "bRemoteSession": fbConnectionIsRemote(
            dictCtx.get("dictBrowserSessions"),
            sBrowserSessionId,
        ),
        "fReconnectWindowSeconds": (
            sessionLifecycle.ffReconnectWindowSecondsForSession(
                sBrowserSessionId, dictCtx.get("dictBrowserSessions"),
            )
        ),
    }


def fsWorkspaceRootOfResource(sResourceId):
    """Return the root this resource's files live under, for the client.

    The frontend has always written ``/workspace`` as a constant, which
    is true of a container and false of a host project, whose files
    live in the directory the researcher registered. Answered by the
    server for the same reason the mode is: a root the dashboard
    derives for itself is one it can be wrong about, and the wrong
    answer here browses a directory that does not exist and reports a
    project as empty.

    A host entry with no directory has no honest answer; rather than
    fail the connect, fall back to the container root and let the
    server-side guards refuse the paths built from it -- the connect
    path's own resolution already raises where it matters.
    """
    from .projectRoots import fsResolveProjectRoot
    try:
        return fsResolveProjectRoot(sResourceId, WORKSPACE_ROOT)
    except ValueError:
        return WORKSPACE_ROOT


def fsProjectModeOfResource(sResourceId):
    """Return ``"host"`` or ``"container"`` for a resource id.

    Answered by the server on the connect handshake, so the dashboard
    learns the mode on EVERY entry path -- a tile click, a reload, a
    direct link -- rather than only on the one that happened to know
    it. The uncontained badge is a permanent claim about where the
    researcher's commands will run; a claim the dashboard derives for
    itself is one it can be wrong about.
    """
    from vaibify.config.registryManager import fbIsHostProject
    return "host" if fbIsHostProject(sResourceId) else "container"


async def _fnScanDependenciesBackground(
    dictCtx, sContainerId, dictWorkflow,
):
    """Scan every step's scripts for dependencies and file the result.

    A scan that dies records every step FAILED rather than keeping the
    previous findings: old findings would let old data pass or fail a
    step (``stepDependencyScan``).
    """
    from . import stepDependencyScan
    try:
        dictScan = await stepDependencyScan.fdictScanWorkflowDependencies(
            dictCtx, sContainerId, dictWorkflow,
        )
    except Exception as error:
        logger.warning("Source-code dep scan failed: %s", error)
        dictScan = stepDependencyScan.fdictFailEveryStep(dictWorkflow, error)
    stepDependencyScan.fnStoreScanResults(
        dictCtx, sContainerId, dictWorkflow, dictScan,
    )


def fdictCachedSourceCodeDeps(dictCtx, sContainerId, dictWorkflow):
    """Return the scanned edges of THIS workflow, or None if not scanned.

    Filed under the workflow file the scan read, because a container
    hosts several projects: a scan of one project finishing after the
    dashboard switched to another used to replace the other's edges.
    Stored by step id and returned at the CURRENT step order, so a
    reordered workflow never draws an edge onto the wrong step.
    """
    from . import stepDependencyScan
    dictScan = stepDependencyScan.fdictCachedScanByStepId(
        dictCtx, sContainerId, dictWorkflow,
    )
    if dictScan is None:
        return None
    return stepDependencyScan.fdictDeriveIndexDependencies(
        dictWorkflow, dictScan,
    )


def _fsValidateConnectWorkflowPath(sWorkflowPath, sProjectRoot):
    """Normalize and validate a connect-supplied workflow path.

    ``sProjectRoot`` is the boundary the path must fall inside: the
    container workspace volume for a container project, the registered
    directory for a host one. It is passed rather than assumed so a
    host path can never be measured against a container root, which
    would refuse every legitimate host project.
    """
    sNormalized = posixpath.normpath(sWorkflowPath)
    fsValidatePathWithinRoot(sNormalized, sProjectRoot)
    if not sNormalized.endswith(".json"):
        raise HTTPException(
            400, "The project file's path must end in .json.")
    # The shapes admitted here are exactly the ones discovery offers:
    # the two .vaibify directories, plus the legacy repo-root
    # project.json through the shared predicate — a shape this guard
    # refused after discovery began listing it, so the researcher was
    # offered a project the connect then bounced.
    if not any(
        sSuffix in sNormalized
        for sSuffix in workflowManager.T_VAIBIFY_PROJECT_SUFFIXES
    ) and not workflowManager.fbWorkflowPathIsLegacyRootFile(sNormalized):
        raise HTTPException(
            400,
            "The project file must be a .json file under "
            ".vaibify/projects/ in the repository, or a project.json "
            "at the repository root.",
        )
    return sNormalized


def _fnCheckSupervisedIntervalAtConnect(
    dictCtx, sContainerId, dictWorkflow,
):
    """Close or breach the supervised interval on reconnect.

    Compares the live manifest digest to the one recorded when the
    hub last watched this repo: equal → the downtime changed nothing
    and the interval closes cleanly; different → the repo changed
    while nobody was watching, which is a permanent
    ``unsupervised-gap`` flag. Either way the recorded digest
    ratchets to the live value. Failures are logged, never raised —
    connect must not break on a supervision hiccup.
    """
    from . import attributionLog
    if not attributionLog.fbSupervisionEnabled(dictWorkflow):
        return
    try:
        from .routeContext import ffilesForWorkflow
        from vaibify.reproducibility.l3Attestation import (
            fsCurrentManifestDigest,
        )
        filesRepo = ffilesForWorkflow(dictCtx, sContainerId, dictWorkflow)
        sLiveDigest = fsCurrentManifestDigest(filesRepo)
        dictProvenance = dictWorkflow.setdefault("dictAiProvenance", {})
        dictSupervision = dict(
            dictProvenance.get("dictSupervision") or {},
        )
        sRecorded = dictSupervision.get("sLastManifestDigest") or ""
        if sRecorded and sRecorded != sLiveDigest:
            attributionLog.fdictAppendFlag(
                filesRepo, "unsupervised-gap",
                "manifest digest changed while the hub was not "
                "watching (" + sRecorded + " -> " + sLiveDigest + ")",
            )
            dictSupervision["iUnattributedFlagCount"] = len(
                attributionLog.flistLoadFlags(filesRepo),
            )
            logger.warning(
                "SUPERVISION unsupervised gap detected in %s",
                sContainerId,
            )
        dictSupervision["sLastManifestDigest"] = sLiveDigest
        dictProvenance["dictSupervision"] = dictSupervision
        dictCtx["save"](sContainerId, dictWorkflow)
    except Exception as errorCaught:  # noqa: BLE001 — connect must survive
        logger.warning(
            "Supervised interval check failed for %s: %s",
            sContainerId, errorCaught,
        )


def fnCaptureLiveImageIdentityAtConnect(
    dictCtx, sContainerId, dictWorkflow=None,
):
    """Record which image this container is RUNNING, once per session.

    The envelope pins the image a project's results claim to come
    from; nothing compared that pin against the container actually
    open on screen, so a researcher who rebuilt and forgot to
    regenerate the snapshot had every verification silently grade the
    old image (researcher-reported, 2026-09-01). A container's image
    cannot change while it runs, so one capture here is truth for the
    session, and every later comparison is a pure dict read — the
    poll path adds no exec and no daemon call.

    Failure records nothing: an absent capture reads as "could not
    determine" everywhere downstream, never as a claim either way.
    """
    from vaibify.config.registryManager import fbIsHostProject
    from vaibify.reproducibility.environmentSnapshot import (
        fdictCaptureLiveImageIdentity,
    )
    try:
        if fbIsHostProject(sContainerId):
            return
        dictIdentity = fdictCaptureLiveImageIdentity(sContainerId)
        # Two facts kept apart: what the container RUNS, and whether
        # that image is the pinned base itself or one derived from it
        # by stacking agent overlays -- read from the project's origin
        # record, when it has one that is not stale.
        dictIdentity["dictDerivation"] = _fdictDescribeImageDerivation(
            dictCtx, sContainerId, dictIdentity,
        )
        dictCtx.setdefault("dictLiveImageIdentities", {})[sContainerId] = (
            dictIdentity
        )
        _fnCapturePinnedImagePresence(dictCtx, sContainerId, dictWorkflow)
    except Exception as errorCapture:  # noqa: BLE001 — absent reads as unknown
        logger.warning(
            "Could not capture the live image identity for %s: %s",
            sContainerId, errorCapture,
        )


def _fnCapturePinnedImagePresence(dictCtx, sContainerId, dictWorkflow):
    """Record whether the daemon still holds the image the envelope pins.

    Captured HERE because the poll may make no daemon call, and read
    by the environment-archive row to tell "not archived" from CLOSED
    -- declined, with the image gone, so Level 3 is unreachable for
    this result and no amount of work reopens it. That is a strong
    statement, so it rests on a probe that positively answered "no";
    a probe that could not run records ``None`` and the row falls back
    to the weaker, always-true reading.

    An image is a mutable local resource, so this can go stale within
    a session (a prune while the tab is open). Stale in the safe
    direction: the row keeps saying the opportunity is open a little
    after it closed, rather than announcing a loss that has not
    happened.
    """
    from .routeContext import ffilesForWorkflow
    from vaibify.reproducibility.environmentSnapshot import (
        _fsExtractImageDigest, fbImageExistsLocally,
        fdictReadEnvironmentJson,
    )
    if not (dictWorkflow or {}).get("sProjectRepoPath"):
        return
    # ``sProjectRepoPath`` is a CONTAINER path. Read as a host path it
    # names nothing, the pin comes back empty, the probe records None
    # and CLOSED is unreachable in production -- while every test
    # that hands the same string to a host adapter passes.
    sPinned = _fsExtractImageDigest(
        fdictReadEnvironmentJson(
            ffilesForWorkflow(dictCtx, sContainerId, dictWorkflow),
        ) or {},
    )
    dictCtx.setdefault("dictPinnedImagePresence", {})[sContainerId] = (
        fbImageExistsLocally(sPinned)
    )


def fbPinnedImageIsInLocalStore(dictCtx, sContainerId):
    """Return the connect-time presence answer: True, False, or None."""
    return (
        dictCtx.get("dictPinnedImagePresence") or {}
    ).get(sContainerId)


def _fdictDescribeImageDerivation(dictCtx, sContainerId, dictIdentity):
    """Return the running image's relation to an OBTAINED pin, or ``None``.

    ``{sPinnedBaseImageId, sPinnedImageReference, bRunningIsBase}``
    from a non-stale origin record; ``None`` for a project that builds
    its image, which is what every reader treats as "nothing to say".
    """
    from vaibify.docker.containerManager import fdictLiveImageOriginForProject
    dictOrigin = fdictLiveImageOriginForProject(
        fsContainerNameForId(dictCtx.get("docker"), sContainerId),
    )
    if dictOrigin is None:
        return None
    sBase = str(dictOrigin.get("sBaseImageId") or "")
    return {
        "sPinnedBaseImageId": sBase,
        "sPinnedImageReference": str(
            dictOrigin.get("sPinnedImageReference") or "",
        ),
        "bRunningIsBase": bool(sBase) and (
            str(dictIdentity.get("sImageId") or "") == sBase
        ),
    }


def fbEnvironmentWasObtained(dictCtx, sContainerId):
    """True iff the open container runs an image OBTAINED from the author's pin.

    The one predicate behind two refusals -- the Regenerate button and
    the regenerate route -- so the ruling that an obtained envelope is
    the author's and must not be re-pinned to this machine is cheap to
    flip in one place.
    """
    dictIdentity = (
        dictCtx.get("dictLiveImageIdentities") or {}
    ).get(sContainerId) or {}
    return dictIdentity.get("dictDerivation") is not None


def fdictBuildImageArchiveDetail(
    dictWorkflow, filesPoll, sContainerId, bPinnedImageInLocalStore=None,
):
    """Return the environment-archive row payload for one poll.

    Pure file reads and in-process state: no container exec and no
    network, which is the standing rule for this envelope. The
    consequence is that "the image is gone from the daemon" is read
    from the identity captured at connect rather than probed here --
    and when nothing was captured the row says NOT ARCHIVED rather
    than CLOSED, because claiming the archiving opportunity has
    passed needs positive evidence of absence.
    """
    from vaibify.gui import archiveProgress
    from vaibify.config.registryManager import fbIsHostProject
    from vaibify.reproducibility import (
        archiveDepositPlan, archivePermanence, imageArchive, levelGates,
    )
    from vaibify.reproducibility.environmentSnapshot import (
        fdictReadEnvironmentJson,
    )
    from vaibify.reproducibility.repoFiles import (
        ffilesEnsureRepoFiles, fsRepoRootOf,
    )
    filesRepo = ffilesEnsureRepoFiles(filesPoll)
    if not fsRepoRootOf(filesRepo):
        return None
    dictEnvironment = fdictReadEnvironmentJson(filesRepo)
    dictDeposit = archiveProgress.fdictReadDeposit(
        sContainerId, fsRepoRootOf(filesRepo),
    )
    # Both halves from the one authority, so the issue list and the
    # unchecked reason cannot describe different reads.
    try:
        listIssues = imageArchive.flistDescribeArchiveMismatch(
            dictEnvironment,
        )
        sUncheckedReason = ""
    except LookupError as errorLookup:
        listIssues = []
        sUncheckedReason = str(errorLookup)
    sState = imageArchive.fsResolveArchiveState(
        dictEnvironment, dictWorkflow,
        sCheckState=_fsArchiveCheckState(dictDeposit),
        bPinnedImageInLocalStore=bPinnedImageInLocalStore,
        bHostProject=fbIsHostProject(sContainerId),
    )
    return {
        "sState": sState,
        # The row renders a cell per level from this one payload, so
        # the LEVEL 2 half travels as the gate's own verdict. Deriving
        # it in JavaScript would make the frontend a second authority
        # on a question that has one.
        "bAnswered": levelGates.fbImageArchiveQuestionSettled(
            dictWorkflow, filesRepo,
        ),
        # WHICH answer, so the form can show it back. `bAnswered`
        # cannot serve: it is true for a deposit record carrying no
        # recorded answer, and never says which of the three.
        "sAnswer": _fsReadRecordedArchiveAnswer(dictWorkflow),
        "dictRecord": imageArchive.fdictReadArchiveRecord(dictEnvironment),
        "listIssues": listIssues,
        # WHY nothing could be compared, in its own key so it can
        # never read as a difference that was found.
        "sUncheckedReason": sUncheckedReason,
        "dictDeposit": dictDeposit,
        # A sandbox deposit really does hold matching bytes, so this
        # rides BESIDE the state rather than replacing it: the row
        # keeps its computed colour and gains a warning. Classified
        # from the deposit record, whose own sZenodoService says where
        # those bytes went; "unknown" renders exactly as today.
        "sPermanence": archivePermanence.fsClassifyDepositRecord(
            imageArchive.fdictReadArchiveRecord(dictEnvironment),
        ),
        # Where a deposit from this row can go, the deposit this
        # project made before, and which choice is recommended -- from
        # the module the deposit route resolves the choice through, so
        # the row cannot name a destination the upload does not use.
        "dictDepositPlan": archiveDepositPlan.fdictBuildDepositPlan(
            (dictEnvironment or {}).get("dictContainer"),
            bCovered=(sState == "attained"),
        ),
    }


def _fsReadRecordedArchiveAnswer(dictWorkflow):
    """Return the recorded environment-archive answer, or ``""``.

    Both key names come from the question definition that owns them,
    so the answer key stays spelled in exactly one place.
    """
    from vaibify.reproducibility import imageArchive
    dictAnswers = (dictWorkflow or {}).get(
        imageArchive.S_IMAGE_ARCHIVE_KEY,
    )
    if not isinstance(dictAnswers, dict):
        return ""
    return str(dictAnswers.get(
        imageArchive.DICT_IMAGE_ARCHIVE_QUESTION["sAnswerKey"],
    ) or "")


def _fsArchiveCheckState(dictDeposit):
    """Map a deposit IN FLIGHT onto the row's check state, or ``""``.

    Only a live deposit moves the row. One that failed established
    nothing -- no DOI, no record -- so the row keeps the state the
    envelope earns on its own (not archived, or mismatched against
    an older record) and the failure reason travels beside it in
    ``dictDeposit``. Painting a failed attempt UNCHECKED would turn a
    red row grey, which reads as an improvement over the attempt that
    failed.
    """
    sPhase = (dictDeposit or {}).get("sPhase") or ""
    from vaibify.gui import archiveProgress
    # The progress record's own list of live phases: a copy here once
    # left out "verifying", so the row stopped reading as in progress
    # during the last check before the publish.
    return "checking" if archiveProgress.fbPhaseIsLive(sPhase) else ""


def fdictAssessEnvelopeImageCurrency(dictCtx, sContainerId, filesRepo):
    """Compare the envelope's pinned image against the running one.

    Returns ``bPinnedImageIsLive`` as a THREE-state answer: True
    (same image), False (the container runs an image the envelope
    does not pin — regenerate or the published claim does not cover
    current work), or None (no pin, no capture, or a host project —
    nothing was determined, and no surface may paint a warning from
    it). The pin matches if it equals EITHER identity form, because
    an image pushed to a registry after the capture gains a registry
    digest without changing.
    """
    from vaibify.reproducibility.environmentSnapshot import (
        _fsExtractImageDigest,
        fdictCompareEnvelopePin,
        fdictReadEnvironmentJson,
    )
    dictIdentity = (
        dictCtx.get("dictLiveImageIdentities") or {}
    ).get(sContainerId) or {}
    try:
        sPinned = _fsExtractImageDigest(
            fdictReadEnvironmentJson(filesRepo) or {},
        )
    except (OSError, ValueError, KeyError):
        sPinned = ""
    dictAnswer = fdictCompareEnvelopePin(
        sPinned,
        dictIdentity.get("sImageDigest") or "",
        dictIdentity.get("sImageId") or "",
        dictIdentity.get("sEnvironmentImageDigest") or "",
        dictIdentity.get("sEnvironmentImageId") or "",
    )
    dictDerivation = dictIdentity.get("dictDerivation")
    dictAnswer["bEnvironmentObtained"] = dictDerivation is not None
    if dictDerivation is None or not sPinned:
        return dictAnswer
    if sPinned != dictDerivation.get("sPinnedImageReference"):
        return dictAnswer
    # An OBTAINED image answers to its ID on this daemon, so the value
    # comparison above cannot see that the container runs the pin. The
    # origin record can: the running image IS the base (the pin, live)
    # or is DERIVED from it by agent overlays -- a note, never a
    # warning, and never reported as the pin.
    if dictDerivation.get("bRunningIsBase"):
        dictAnswer["bPinnedImageIsLive"] = True
        dictAnswer["sRelation"] = "base"
        return dictAnswer
    dictAnswer["bPinnedImageIsLive"] = None
    dictAnswer["sRelation"] = "derived"
    dictAnswer["sPinnedBaseImageId"] = dictDerivation.get("sPinnedBaseImageId")
    dictAnswer["sRunningImageId"] = dictIdentity.get("sImageId") or ""
    return dictAnswer


async def fdictHandleConnect(
    dictCtx, sContainerId, sWorkflowPath, sBrowserSessionId="",
):
    """Load workflow, cache it, return connection response."""
    if sWorkflowPath is None:
        return _fdictConnectNoWorkflow(
            dictCtx, sContainerId, sBrowserSessionId,
        )
    try:
        sProjectRoot = projectRoots.fsResolveProjectRoot(
            sContainerId, WORKSPACE_ROOT,
        )
    except ValueError as error:
        raise HTTPException(409, detail={"sMessage": str(error)})
    sWorkflowPath = _fsValidateConnectWorkflowPath(
        sWorkflowPath, sProjectRoot,
    )
    try:
        dictWorkflow = workflowManager.fdictLoadWorkflowFromContainer(
            dictCtx["docker"], sContainerId, sWorkflowPath
        )
        from .stepDependencyScan import fnReapplyCachedScan
        fnReapplyCachedScan(dictCtx, sContainerId, dictWorkflow)
        dictCtx["workflows"][sContainerId] = dictWorkflow
        # The cache's POPULATION logs beside its eviction and its
        # refusals: a session whose project was never cached is
        # indistinguishable from one whose project was torn down
        # unless the log records both ends (2026-08-14 diagnosis).
        logger.info(
            "CONNECT cached project under key %r (path %s)",
            sContainerId, sWorkflowPath,
        )
        _fnAuthorizeContainer(dictCtx, sContainerId, sBrowserSessionId)
        sResolved = fsResolveWorkflowPath(
            dictCtx["docker"], sContainerId, sWorkflowPath
        )
        dictCtx["paths"][sContainerId] = sResolved
        from . import containerGit
        dictWorkflow["sProjectRepoPath"] = (
            containerGit.fsDetectProjectRepoInContainer(
                dictCtx["docker"], sContainerId, sResolved,
            )
        )
        await _fnRefreshConftestsAndMigrateMarkers(
            dictCtx, sContainerId, dictWorkflow, sResolved,
        )
        from .workflowReloadDetector import (
            fnRecordSelfWriteFingerprint,
        )
        fnRecordSelfWriteFingerprint(
            dictCtx, sContainerId,
            dictWorkflow.get("_sSourceFingerprint", ""),
        )
        if workflowManager.fbMigrateArchiveToTracking(dictWorkflow):
            dictCtx["save"](sContainerId, dictWorkflow)
        if workflowManager.fbMigrateModifiedFilesToRepoRelative(
            dictWorkflow,
        ):
            dictCtx["save"](sContainerId, dictWorkflow)
        await asyncio.to_thread(
            _fnCheckSupervisedIntervalAtConnect,
            dictCtx, sContainerId, dictWorkflow,
        )
        await asyncio.to_thread(
            fnCaptureLiveImageIdentityAtConnect, dictCtx, sContainerId,
            dictWorkflow,
        )
        # Zenodo tokens leave the container at every connect until each
        # slot is finished; a pass that fails is retried, never the
        # connect's failure.
        from .zenodoTokenMigration import fnRunMigrationPassQuietly
        await asyncio.to_thread(
            fnRunMigrationPassQuietly, dictCtx["docker"], sContainerId,
        )
        _fnLaunchDependencyScan(
            dictCtx, sContainerId, dictWorkflow,
        )
        dictFileStatus = await _fdictComputeConnectFileStatus(
            dictCtx, sContainerId, dictWorkflow,
        )
        from .pipelineUtils import fdictWorkflowWithLabels
        from .workflowReloadDetector import fiGetWorkflowEpoch
        return {
            "sContainerId": sContainerId,
            "sWorkflowPath": sResolved,
            "dictWorkflow": fdictWorkflowWithLabels(dictWorkflow),
            "dictFileStatus": dictFileStatus,
            "sLeaseId": dictCtx.get("sViewerLease", ""),
            "iWorkflowEpoch": fiGetWorkflowEpoch(
                dictCtx, sContainerId,
            ),
            "sWorkflowFingerprint": (
                workflowManager.fsComputeWorkflowFingerprint(dictWorkflow)
            ),
            "sProjectMode": fsProjectModeOfResource(sContainerId),
            "sWorkspaceRoot": fsWorkspaceRootOfResource(sContainerId),
            "dictExecutionTopology": fdictExecutionTopology(
                fsProjectModeOfResource(sContainerId),
            ),
            "sExecutionHostname": fsExecutionHostname(),
            "bRemoteSession": fbConnectionIsRemote(
                dictCtx.get("dictBrowserSessions"), sBrowserSessionId,
            ),
            "fReconnectWindowSeconds": (
                sessionLifecycle.ffReconnectWindowSecondsForSession(
                    sBrowserSessionId, dictCtx.get("dictBrowserSessions"),
                )
            ),
        }
    except HTTPException:
        raise
    except Exception as error:
        # The sentence names the file and what is wrong with it: a
        # missing key, a schema written by a newer vaibify, a host file
        # that could not be read. "Workflow load failed" alone sent a
        # researcher to the log for the one line that told them what
        # to fix.
        logger.error("Workflow load failed: %s", error)
        raise HTTPException(400, detail={"sMessage": (
            f"The project file could not be loaded: {error}"
        )})


async def _fnRefreshConftestsAndMigrateMarkers(
    dictCtx, sContainerId, dictWorkflow, sWorkflowPath,
):
    """Refresh stale conftests and migrate flat markers at connect time.

    Both operations are process-cached inside ``conftestManager`` so
    poll-time calls in ``pipelineRoutes._fdictFetchTestStatus`` become
    no-ops after the first sweep here. The migration is namespaced by the
    workflow slug from ``sWorkflowPath`` so flat markers land in the
    same per-slug subdirectory the poll path reads. Failures log and
    swallow so a connect handshake never fails on a migration issue.
    """
    sProjectRepoPath = dictWorkflow.get("sProjectRepoPath", "")
    if not sProjectRepoPath:
        return
    listStepDirs = [
        dictStep.get("sDirectory", "")
        for dictStep in dictWorkflow.get("listSteps", [])
        if dictStep.get("sDirectory", "")
    ]
    try:
        await asyncio.to_thread(
            conftestManager.fnEnsureConftestsCurrent,
            dictCtx["docker"], sContainerId, listStepDirs,
            sProjectRepoPath,
        )
        await asyncio.to_thread(
            conftestManager.fnMigrateFlatMarkers,
            dictCtx["docker"], sContainerId, sProjectRepoPath,
            fsWorkflowSlugFromPath(sWorkflowPath),
        )
    except Exception as error:
        logger.warning(
            "Conftest refresh / marker migration failed: %s", error,
        )


async def _fdictComputeConnectFileStatus(
    dictCtx, sContainerId, dictWorkflow,
):
    """Compute file-status payload for the connect response."""
    from .routes.pipelineRoutes import fdictComputeFileStatus
    try:
        dictVars = dictCtx["variables"](sContainerId)
        return await fdictComputeFileStatus(
            dictCtx, sContainerId, dictWorkflow, dictVars,
        )
    except Exception as error:
        logger.warning(
            "Connect file-status precompute failed: %s", error,
        )
        return None


def _fnLaunchDependencyScan(
    dictCtx, sContainerId, dictWorkflow,
):
    """Schedule background source-code dependency scan."""
    try:
        loopRunning = asyncio.get_running_loop()
        fnKeepTaskReferenced(loopRunning.create_task(
            _fnScanDependenciesBackground(
                dictCtx, sContainerId, dictWorkflow,
            )
        ))
    except RuntimeError:
        logger.debug("No event loop for dependency scan")


# ---------------------------------------------------------------
# WebSocket origin validation
# ---------------------------------------------------------------

def fsContainerNameForId(connectionDocker, sContainerId):
    """Resolve a docker container id to its canonical project name.

    The owner-of-record map is keyed by container NAME (the project name
    the claim route writes), but the WebSocket routes receive the docker
    id in their path because the downstream ``docker exec`` needs it. This
    single conversion lets the name-keyed gate, reaper, and keep-alive
    teardown stay consistent with the name-keyed claim writes. Falls back
    to the supplied identifier when Docker is unavailable or the container
    is not in the running set, so a caller that already holds a name (the
    viewer, or a test fixture where name == id) is unaffected.
    """
    from vaibify.config.connectionAvailability import (
        fbDockerReachable,
    )
    from vaibify.config.registryManager import fbIsHostProject
    if fbIsHostProject(sContainerId):
        return sContainerId
    if not fbDockerReachable(connectionDocker):
        return sContainerId
    try:
        for dictRow in connectionDocker.flistGetRunningContainers():
            if dictRow.get("sContainerId") == sContainerId:
                return dictRow.get("sName") or sContainerId
    except Exception:
        return sContainerId
    return sContainerId


def fbValidateWebSocketOrigin(websocket: WebSocket, sExpectedToken=None):
    """Return True if the WebSocket carries a trusted origin or agent token.

    Browser clients identify themselves by a loopback ``Origin`` header.
    In-container ``vaibify-do`` agents dial in via
    ``host.docker.internal`` and can't set a loopback origin, so they
    authenticate by presenting the backend's session token in the
    ``X-Vaibify-Session`` header or ``sToken`` query parameter; when
    that matches, origin validation is bypassed because the token is
    already the authoritative credential.
    """
    if sExpectedToken and fbHasAgentToken(websocket, sExpectedToken):
        return True
    return fbOriginIsLoopback(fsGetOriginHeader(websocket))


_SET_LOOPBACK_ORIGIN_HOSTS = frozenset(
    {"127.0.0.1", "localhost", "::1"}
)


def fbOriginIsLoopback(sOrigin):
    """Return True when an Origin header names an http(s) loopback host.

    A prefix comparison would accept ``http://localhost.evil.example``
    — the same prefix-attack class ``fsValidatePathWithinRoot`` already
    defends against — so the origin is parsed and its host must equal a
    loopback name exactly. ``urlsplit`` strips the brackets from an
    IPv6 authority, hence the bare ``::1``.
    """
    if not sOrigin:
        return False
    tParsed = urllib.parse.urlsplit(sOrigin)
    if tParsed.scheme not in ("http", "https"):
        return False
    return (tParsed.hostname or "") in _SET_LOOPBACK_ORIGIN_HOSTS


def fsGetOriginHeader(websocket: WebSocket):
    """Return the Origin header value or empty string."""
    for sKey, sVal in websocket.headers.items():
        if sKey.lower() == "origin":
            return sVal
    return ""


def fbHasAgentToken(websocket: WebSocket, sExpectedToken):
    """Return True if the WS carries the expected agent token."""
    sHeaderToken = ""
    sHeaderName = actionCatalog.S_SESSION_HEADER_NAME.lower()
    for sKey, sVal in websocket.headers.items():
        if sKey.lower() == sHeaderName:
            sHeaderToken = sVal
            break
    if sHeaderToken and secrets.compare_digest(sHeaderToken, sExpectedToken):
        return True
    sQueryToken = websocket.query_params.get("sToken", "")
    return bool(sQueryToken) and secrets.compare_digest(
        sQueryToken, sExpectedToken,
    )


# ---------------------------------------------------------------
# Static file serving
# ---------------------------------------------------------------

def fsComputeStaticCacheVersion():
    """Return a version string derived from static file mtimes."""
    iMaxMtime = 0
    for sName in os.listdir(STATIC_DIRECTORY):
        sPath = os.path.join(STATIC_DIRECTORY, sName)
        if os.path.isfile(sPath) and sName != "index.html":
            iMtime = int(os.path.getmtime(sPath))
            if iMtime > iMaxMtime:
                iMaxMtime = iMtime
    return str(iMaxMtime)


# HTTP status per transfer outcome (design §6.1): the redemption
# endpoint reports the transaction's verdict honestly — 200 only for a
# committed (or replayed) transfer, 404 for a record reaped between
# mint and redeem ("claim normally"), 410 for a capability that must be
# minted afresh, and 409 for busy-retry, the stale-generation ABA
# refusal, and every retained refusal.
_DICT_TRANSFER_OUTCOME_STATUS = {
    sessionLifecycle.S_TRANSFER_TRANSFERRED: 200,
    sessionLifecycle.S_TRANSFER_BUSY_RETRY: 409,
    sessionLifecycle.S_TRANSFER_STALE_GENERATION: 409,
    sessionLifecycle.S_TRANSFER_REFUSED: 409,
    sessionLifecycle.S_TRANSFER_UNOWNED: 404,
    sessionLifecycle.S_TRANSFER_EXPIRED: 410,
}


def _fnRegisterStaticFiles(app, dictCtx):
    """Register index page, token endpoint, and static file mount."""

    @app.get("/")
    async def fresponseServeIndex():
        sIndexPath = os.path.join(STATIC_DIRECTORY, "index.html")
        with open(sIndexPath, "r", encoding="utf-8") as fileIndex:
            sContent = fileIndex.read()
        sVersion = fsComputeStaticCacheVersion()
        sContent = sContent.replace("__CACHE_VERSION__", sVersion)
        return Response(
            content=sContent,
            media_type="text/html",
            headers={"Cache-Control": "no-cache, no-store"},
        )

    @app.post("/api/bootstrap")
    async def fdictBootstrapSession(request: Request):
        """Exchange a launch capability for a per-browser credential.

        The capability is carried in the browser's URL fragment and
        posted here once; the container never holds it, so the agent lane
        is refused outright. Redemption is bounded-replay: a retried
        exchange within the capability's TTL returns the same credential.
        """
        if request.headers.get(
            actionCatalog.S_SESSION_HEADER_NAME.lower(), "",
        ):
            raise HTTPException(
                status_code=403,
                detail="The in-container agent must not bootstrap a "
                "browser session.",
            )
        try:
            dictBody = await request.json()
        except Exception:  # noqa: BLE001 — malformed body is just invalid
            dictBody = {}
        sCapability = (dictBody or {}).get("sCapability", "")
        sSessionId, sCredential = browserSession.ftRedeemCapability(
            dictCtx["dictBrowserSessions"], sCapability,
        )
        if not sCredential:
            raise HTTPException(
                status_code=401,
                detail="Invalid or expired bootstrap capability.",
            )
        return {"sSessionId": sSessionId, "sCredential": sCredential}

    @app.post("/api/transfer")
    async def fresponseRedeemTransferCapability(request: Request):
        """Redeem a host-minted transfer capability (design §6, slice 5).

        The commit half of ``vaibify open``: the capability was minted
        over the peer-authenticated host control socket and redeeming
        it commits ``sessionLifecycle.ftTransferOwnership``. Bounded
        replay is deliberate — the CLI redeems first so the outcome
        lands in the terminal, and the launched browser replays the
        same capability from its URL fragment for the same tuple.
        """
        from fastapi.responses import JSONResponse
        if request.headers.get(
            actionCatalog.S_SESSION_HEADER_NAME.lower(), "",
        ):
            raise HTTPException(
                status_code=403,
                detail="The in-container agent must not redeem a "
                "transfer capability.",
            )
        try:
            dictBody = await request.json()
        except Exception:  # noqa: BLE001 — malformed body is just invalid
            dictBody = {}
        sCapability = (dictBody or {}).get("sCapability", "")
        sOutcome, dictPayload = await sessionLifecycle.ftTransferOwnership(
            request.app.state, sCapability,
        )
        return JSONResponse(
            status_code=_DICT_TRANSFER_OUTCOME_STATUS.get(sOutcome, 409),
            content=dict(dictPayload, sOutcome=sOutcome),
        )

    if os.path.isdir(STATIC_DIRECTORY):
        app.mount(
            "/static",
            StaticFiles(directory=STATIC_DIRECTORY),
            name="static",
        )


# ---------------------------------------------------------------
# Re-exports from fileStatusManager and testStatusManager
# ---------------------------------------------------------------

from .fileStatusManager import (  # noqa: F401
    _fbAnyDataFileChanged,
    _fbAnyMtimeNewerThan,
    _fbAnyPlotFileChanged,
    _fbCheckStaleUserVerification,
    _fbPipelineIsRunning,
    _fbPlotNewerThanUserVerification,
    _ftStepIsPencilStale,
    _fdictBuildFileStatusVars,
    _fdictBuildScriptStatus,
    _fdictComputeMaxMtimeByStep,
    _fdictComputeMaxPlotMtimeByStep,
    _fdictDetectChangedFiles,
    _fdictFindChangedFiles,
    _fdictGetModTimes,
    _fdictInvalidateAffectedSteps,
    _fiParseUtcTimestamp,
    _flistCollectOutputPaths,
    _fdictDetectAndInvalidate,
    _flistResolvePlotPaths,
    _flistResolveStepPaths,
    _fnClearStepModificationState,
    _fnInvalidateDownstreamStep,
    _fnInvalidateStepFiles,
    _fnUpdateModTimeBaseline,
    fbStepTestsPassing,
    fbStepTimingClean,
    fbStepUserApproved,
    fbDropContentVouchedModifications,
    fbReconcileUpstreamFlags,
    fbReconcileUserVerificationTimestamps,
    fdictCollectInputPathsByStep,
    fdictCollectOutputPathsByStep,
    fdictContentVouchedPathsByStep,
    fdictUpstreamEvidenceByStep,
    fdictUpstreamPathsByStep,
    S_CONSUMED_UPSTREAM_DIGESTS_KEY,
    fdictMatchedPathsByStep,
    fdictWithSignedOffPlots,
    fdictOutputMtimesByStep,
    flistStepSignedOffFilesRepoRelative,
    flistStepRemoteFiles,
    fsStepFileRepoRelative,
    ftCaptureSignOffHashes,
    S_USER_VERIFIED_HASHES_KEY,
    fdictFormerMarkerPathsByStep,
    fdictHandleCollectMarkerPathsByStep,
    fdictMarkerPathsInUse,
    fdictHandleCollectScriptPathsByStep,
    fbMaybeAutoArchive,
    fsMarkerNameFromStepDirectory,
    fsWorkflowSlugFromPath,
)

from .testStatusManager import (  # noqa: F401
    _LIST_TEST_CATEGORIES,
    _fdictBuildTestResponse,
    _flistResolveTestCommands,
    _fnClearDownstreamUpstreamFlags,
    _fnRecordTestResult,
    _fnRegisterTestCommand,
    _fnRemoveTestDirectory,
    _fnRemoveTestFiles,
    _fnUpdateAggregateTestState,
    _fsBuildPytestCommand,
    fbRefreshAggregateTestStates,
)


# ---------------------------------------------------------------
# Lazy re-exports from route modules (backward compatibility)
# ---------------------------------------------------------------

_DICT_ROUTE_RE_EXPORTS = {
    # pipelineRoutes
    "_fbCancelPipelineTask": "routes.pipelineRoutes",
    "_fbMarkerStale": "routes.pipelineRoutes",
    "_fdictBuildTestFileChanges": "routes.pipelineRoutes",
    "_fdictBuildTestMarkerStatus": "routes.pipelineRoutes",
    "_flistBuildCleanCommands": "routes.pipelineRoutes",
    "_flistExtractKillPatterns": "routes.pipelineRoutes",
    "_flistExtractStepDirectories": "routes.pipelineRoutes",
    "_flistFindCustomTestFiles": "routes.pipelineRoutes",
    "_fbApplyCategoryStates": "routes.pipelineRoutes",
    "_fbApplyExternalTestResults": "routes.pipelineRoutes",
    "_fiMarkPipelineStopped": "routes.pipelineRoutes",
    "_fsetExtractRegisteredTestFiles": "routes.pipelineRoutes",
    # syncRoutes
    "_fdictBuildOverleafArgs": "routes.syncRoutes",
    # scriptRoutes
    "_fdictFindStemMatch": "routes.scriptRoutes",
    "_flistCollectUpstreamOutputs": "routes.scriptRoutes",
    "_flistFilterOwnOutputs": "routes.scriptRoutes",
    "_fnClassifyDetectedItem": "routes.scriptRoutes",
    "_fnStoreCommitHash": "routes.scriptRoutes",
    "_fsJoinStepPath": "routes.scriptRoutes",
    "_fsResolveLanguage": "routes.scriptRoutes",
    "_fsetCollectCurrentStepOutputs": "routes.scriptRoutes",
    # testRoutes
    "_fbNeedsClaudeFallback": "routes.testRoutes",
    "_fdictBuildGenerateResponse": "routes.testRoutes",
    "_fdictRunAllTestCategories": "routes.testRoutes",
    "_fdictRunOneTestCategory": "routes.testRoutes",
    "_fdictRunTestGeneration": "routes.testRoutes",
    "_fnApplyGeneratedTests": "routes.testRoutes",
    # plotRoutes
    "_fdictCheckStandardsExist": "routes.plotRoutes",
    "_flistConvertToStandards": "routes.plotRoutes",
    "_flistStandardizedBasenames": "routes.plotRoutes",
    "_flistVerifyConverted": "routes.plotRoutes",
    "_fsFindPlotPath": "routes.plotRoutes",
    "_fsFindStandardForFile": "routes.plotRoutes",
    # figureRoutes
    "_flistBuildFigureCheckPaths": "routes.figureRoutes",
    # fileRoutes
    "_fnRefuseDirectorySource": "routes.fileRoutes",
    "_fsPullContainerFileToHost": "routes.fileRoutes",
    "_fnValidateHostDestination": "routes.fileRoutes",
    # workflowRoutes
    "_fnRejectDuplicateWorkflowName": "routes.workflowRoutes",
    "_fsValidateRepoDirectory": "routes.workflowRoutes",
}


def __getattr__(sName):
    """Lazily import re-exported symbols from route modules."""
    if sName in _DICT_ROUTE_RE_EXPORTS:
        import importlib
        sModule = _DICT_ROUTE_RE_EXPORTS[sName]
        module = importlib.import_module(
            f".{sModule}", package="vaibify.gui"
        )
        value = getattr(module, sName)
        globals()[sName] = value
        return value
    raise AttributeError(
        f"module {__name__!r} has no attribute {sName!r}"
    )


# ---------------------------------------------------------------
# Application context builder
# ---------------------------------------------------------------


def fsRequireWorkflowPath(dictPaths, sContainerId):
    """Return the open project's path, or refuse saying so.

    The same refusal as :func:`fdictRequireWorkflow` and deliberately
    the same shape: the two caches are written together by the connect
    handler, so a caller that finds one empty finds the other empty,
    and two different sentences for one state would send the same
    researcher to two different explanations.
    """
    sPath = dictPaths.get(sContainerId)
    if not sPath:
        _fnRefuseWithNoProjectOpen(sContainerId)
    return sPath


def fdictResolveVariables(dictWorkflows, dictPaths, sContainerId):
    """Build resolved variable dict for a container."""
    dictWorkflow = dictWorkflows.get(sContainerId)
    sPath = dictPaths.get(sContainerId)
    if not dictWorkflow or not sPath:
        return {}
    return workflowManager.fdictBuildGlobalVariables(dictWorkflow, sPath)


def fnRecordSelfWriteOfLoadedWorkflow(dictCtx, sContainerId, dictSaved):
    """Record that the LOADED project's file now holds ``dictSaved``'s bytes.

    A self-write moves the session record and the exact-source
    fingerprint ATOMICALLY: the file's bytes are now exactly the
    serializer's output, so the canonical and exact-source fingerprints
    coincide until the next out-of-band edit. This is why vaibify's own
    step edit never trips the dispatch freshness gate — the record moved
    with the file, not because any baseline suppresses the check. Only
    the project loaded for ``sContainerId`` may be recorded: the record
    is keyed by the container, so a save of another project file must
    never call this.
    """
    from .workflowReloadDetector import fnRecordSelfWriteFingerprint
    sSavedFingerprint = workflowManager.fsComputeWorkflowFingerprint(
        dictSaved,
    )
    dictSaved["_sSourceFingerprint"] = sSavedFingerprint
    fnRecordSelfWriteFingerprint(dictCtx, sContainerId, sSavedFingerprint)


def _ftBuildHelpers(dictRaw, dictWorkflows, dictPaths):
    """Build closure-based helper functions for the context.

    Closures look up ``dictRaw["docker"]`` dynamically rather than
    capturing the connection at build time, so a runtime swap (after a
    successful ``/api/system/docker-status/retry``) is visible to all
    routes without restarting vaibify.
    """

    def fnRequire(sResourceId=None):
        _fnRequireDocker(dictRaw["docker"], sResourceId=sResourceId)

    def fnSave(sContainerId, dictWorkflow):
        from .routeContext import fnRefuseSaveIntoAnotherProject
        sPath = fsRequireWorkflowPath(dictPaths, sContainerId)
        fnRefuseSaveIntoAnotherProject(dictPaths, sContainerId, dictWorkflow)
        workflowManager.fnSaveWorkflowToContainer(
            dictRaw["docker"], sContainerId, dictWorkflow, sPath)
        fnRecordSelfWriteOfLoadedWorkflow(dictRaw, sContainerId, dictWorkflow)

    def fdictBuildVariables(sContainerId):
        return fdictResolveVariables(dictWorkflows, dictPaths, sContainerId)

    def fsBuildWorkflowDirectory(sContainerId):
        sPath = dictPaths.get(sContainerId)
        if not sPath:
            return projectRoots.fsResolveProjectRoot(
                sContainerId, WORKSPACE_ROOT,
            )
        return workflowManager.fsDeriveRepoRootFromDirectory(
            posixpath.dirname(sPath),
        )

    def ffilesBuildRepoFiles(sContainerId):
        from vaibify.reproducibility.repoFiles import ContainerRepoFiles
        dictWorkflow = dictWorkflows.get(sContainerId) or {}
        sRepoPath = dictWorkflow.get("sProjectRepoPath", "")
        return ContainerRepoFiles(
            dictRaw["docker"], sContainerId, sRepoPath,
        )

    return fnRequire, fnSave, fdictBuildVariables, fsBuildWorkflowDirectory, ffilesBuildRepoFiles


def fnBumpSyncEpoch(dictCtx, sContainerId):
    """Increment the per-container sync epoch.

    Every sync-mutating route (push, add-file, commit-canonical,
    pull/fetch/refresh of the project repo) bumps this counter so the
    state poll can detect that remote-facing git state may have
    changed and trigger exactly one badge refresh — no timers, no
    extra polling loops.
    """
    dictEpochs = dictCtx.setdefault("dictSyncEpochs", {})
    dictEpochs[sContainerId] = dictEpochs.get(sContainerId, 0) + 1


def fiGetSyncEpoch(dictCtx, sContainerId):
    """Return the current sync epoch for a container (0 when untouched)."""
    return dictCtx.get("dictSyncEpochs", {}).get(sContainerId, 0)


def fdictBuildContext(connectionDocker):
    """Build the shared context for route handlers.

    Returns a RouteContext that supports both attribute access
    (``dictCtx.docker``) and dict access (``dictCtx["docker"]``)
    for backward compatibility.
    """
    from .routeContext import RouteContext

    dictWorkflows = {}
    dictPaths = {}
    dictTerminals = {}
    dictRaw = {
        "docker": connectionDocker,
        "workflows": dictWorkflows,
        "paths": dictPaths,
        "terminals": dictTerminals,
        "containerUsers": {},
        "pipelineTasks": {},
        "dictLastRunByProject": {},
        "sourceCodeDeps": {},
        "lastSelfWriteFingerprints": {},
        "lastDiscoveredWorkflows": {},
        "dictProjectCreationRequests": {},
        "dictPipelineStateLocks": {},
        "dictSyncEpochs": {},
        "dictWorkflowEpochs": {},
    }
    fnRequire, fnSave, fdictBuildVariables, fsBuildWorkflowDirectory, ffilesBuildRepoFiles = (
        _ftBuildHelpers(dictRaw, dictWorkflows, dictPaths)
    )
    dictRaw["require"] = fnRequire
    dictRaw["save"] = fnSave
    dictRaw["variables"] = fdictBuildVariables
    dictRaw["workflowDir"] = fsBuildWorkflowDirectory
    dictRaw["files"] = ffilesBuildRepoFiles
    return RouteContext(dictRaw)


# ---------------------------------------------------------------
# Route registration (delegates to route modules)
# ---------------------------------------------------------------

def _fnRegisterAllRoutes(app, dictCtx, sWorkspaceRoot):
    """Register all API routes on the app."""
    from . import routes

    routes.workflowRoutes.fnRegisterAll(app, dictCtx)
    routes.downloadRoutes.fnRegisterAll(app, dictCtx, sWorkspaceRoot)
    routes.fileRoutes.fnRegisterAll(app, dictCtx, sWorkspaceRoot)
    routes.uploadRoutes.fnRegisterAll(app, dictCtx, sWorkspaceRoot)
    routes.draftRoutes.fnRegisterAll(app, dictCtx)
    routes.syncRoutes.fnRegisterAll(app, dictCtx)
    routes.scriptRoutes.fnRegisterAll(app, dictCtx)
    routes.settingsRoutes.fnRegisterAll(app, dictCtx)
    routes.stepRoutes.fnRegisterAll(app, dictCtx)
    routes.testRoutes.fnRegisterAll(app, dictCtx)
    routes.plotRoutes.fnRegisterAll(app, dictCtx)
    routes.figureRoutes.fnRegisterAll(app, dictCtx)
    routes.systemRoutes.fnRegisterAll(app, dictCtx)
    routes.pipelineRoutes.fnRegisterAll(app, dictCtx)
    routes.terminalRoutes.fnRegisterAll(app, dictCtx)
    routes.repoRoutes.fnRegisterAll(app, dictCtx)
    routes.gitRoutes.fnRegisterAll(app, dictCtx)
    routes.sessionRoutes.fnRegisterAll(app, dictCtx)
    routes.levelRoutes.fnRegisterAll(app, dictCtx)
    routes.reproducibilityRoutes.fnRegisterAll(app, dictCtx)
    routes.committedFileRoutes.fnRegisterAll(app, dictCtx)
    routes.bindingRoutes.fnRegisterAll(app, dictCtx)
    routes.dashboardStateRoutes.fnRegisterAll(app, dictCtx)
    routes.zenodoTokenRoutes.fnRegisterAll(app, dictCtx)
    routes.environmentArchiveRoutes.fnRegisterAll(app, dictCtx)
    routes.promotionRecoveryRoutes.fnRegisterAll(app, dictCtx)
    routes.reproductionRoutes.fnRegisterAll(app, dictCtx)
    routes.falsificationRoutes.fnRegisterAll(app, dictCtx)
    routes.replayRoutes.fnRegisterAll(app, dictCtx)
    routes.promptRecordViewerRoutes.fnRegisterAll(app, dictCtx)
    routes.preferencesRoutes.fnRegisterAll(app, dictCtx)
    routes.remoteRefreshRoutes.fnRegisterAll(app, dictCtx)
    routes.councilRoutes.fnRegisterAll(app, dictCtx)
    routes.councilChatRoutes.fnRegisterAll(app, dictCtx)
    routes.councilCredentialRoutes.fnRegisterAll(app, dictCtx)
    routes.councilSnapshotRoutes.fnRegisterAll(app, dictCtx)
    _fnRegisterStaticFiles(app, dictCtx)


# ---------------------------------------------------------------
# Application factories
# ---------------------------------------------------------------


def _fnRegisterLastResortExceptionHandler(app):
    """Convert any unhandled route exception into a sanitized 500 JSON.

    Without this handler an unexpected exception becomes a bare 500
    whose traceback goes only to uvicorn's stderr — never to the
    vaibify log file — and the client receives no structured body.
    The full traceback is logged to the "vaibify" logger; the client
    sees only ``fsSanitizeExceptionForClient`` output so internal
    paths and credentials can never leak.
    """
    from fastapi.responses import JSONResponse

    @app.exception_handler(Exception)
    async def fresponseHandleUnexpectedRouteException(request, errorCaught):
        logger.error(
            "Unhandled exception on %s %s",
            request.method, request.url.path, exc_info=errorCaught,
        )
        return JSONResponse(
            status_code=500,
            content={"detail": fsSanitizeExceptionForClient(errorCaught)},
        )


# ---------------------------------------------------------------
# Re-exports from the extracted server modules (backward compat).
# Internal callers should import from the canonical module; these
# bindings keep external importers and the test patch surface
# (e.g. ``pipelineServer._fconnectionCreateDocker``) working.


def fconnectionBuildRouted():
    """Build the two-leg connection router the hub context holds.

    The Docker leg comes from ``_fconnectionCreateDocker`` resolved
    through this module's globals AT CALL TIME, so the browser
    lane's conftest patch of that symbol is honored and its fake
    becomes the router's Docker leg.
    """
    from vaibify.host.hostConnection import HostConnection
    from .connectionRouter import ConnectionRouter
    return ConnectionRouter(_fconnectionCreateDocker(), HostConnection())
# ---------------------------------------------------------------

from .dockerStatus import (  # noqa: E402,F401
    _dictDockerStatus,
    _fbCaffeinateRunning,
    _fconnectionCreateDocker,
    _fdictSleepWarningForContext,
    _fnClearDockerError,
    _fnRecordDockerError,
    _fnRequireDocker,
    _fsBuildDockerUnavailableDetail,
    fdictGetDockerStatus,
    fdictRetryDockerConnection,
    fdictDetectDockerRuntime,
)
from .serverMiddleware import (  # noqa: E402,F401
    ActivityTrackingMiddleware,
    SecurityHeadersMiddleware,
    SessionTokenMiddleware,
    _SET_LOCAL_HOST_NAMES,
    _fbRequestHasAllowedHost,
    _ftSplitHostPort,
    fbIsAllowedHostHeader,
    fnRegisterMiddleware,
)
from .serverLifespan import (  # noqa: E402,F401
    F_CONTAINER_SWEEP_INTERVAL_SECONDS,
    F_HUB_IDLE_TIMEOUT_SECONDS,
    F_HUB_WATCHDOG_INTERVAL_SECONDS,
    I_VAIBIFY_IO_THREAD_POOL_FLOOR,
    S_HUB_IDLE_TIMEOUT_ENV,
    _fcontextLifespanShared,
    _fbAnyContainerRunning,
    _fbAnyHeldContainerBusy,
    _fbHubShouldSelfExit,
    _fbOwnedNamePipelineRunning,
    _flistBusyCandidateIds,
    _flistHeldContainerIds,
    _flistRunningIdsForName,
    _fnIdleShutdownWatchdogLoop,
    _fnInvokeMaybeAsync,
    _fnPeriodicContainerSweepLoop,
    _fnPruneSpawnedChildrenForApp,
    _fnReapIdleOwnershipsForApp,
    _fnRegisterDefaultThreadPoolExecutor,
    _fnRegisterIdleShutdownWatchdog,
    _fnRegisterPeriodicContainerSweep,
    _fnRegisterSessionLifecycleEvaluator,
    _fnRunOneContainerSweep,
    _fnSessionLifecycleEvaluatorLoop,
    _fnRunShutdownHookSafely,
    _fnRunStartupHookSafely,
    fnDecrementWebSocketCount,
    fnIncrementWebSocketCount,
    fnRegisterLifespanTask,
)
from .appFactory import (  # noqa: E402,F401
    _fnRegisterHubLockLifecycle,
    _fnRegisterHubShutdownReleaseLocks,
    _fnRegisterHubShutdownStopKeepAlive,
    _fnRegisterHubStartupReapStaleClaims,
    fappCreateApplication,
    fappCreateHubApplication,
)
