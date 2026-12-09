"""Hub control-plane routes for startup diagnostics and build-only vaibify.yml edits.

All routes operate by registered project name on the hub. Mutating
``vaibify.yml`` is strictly researcher-only: the route refuses agent
session tokens, holds the per-name lifecycle lock, allows only build
fields (``pythonPackages``, ``systemPackages``, and existing
repositories' ``installMethod`` or ``branch``), and rejects unknown keys.
"""

__all__ = ["fnRegisterAll"]

import asyncio
import posixpath
from typing import List, Optional

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field

from vaibify.config import containerLock, projectConfig
from vaibify.config.registryManager import fdictGetProject, fbIsHostProject

from .. import buildConfigPatch, containerMemorySampler, containerMemoryWatch
from ..routeContext import fnRejectAgentTokenLane
from ..routeScope import S_CARRIER_SEPARATE_AUTHORITY, ffnDeclareCarrierMode

_SET_ALLOWED_PATCH_KEYS = frozenset({
    "listAddPythonPackages",
    "listAddSystemPackages",
    "listRepositoryUpdates",
    "bDryRun",
})
_SET_ALLOWED_REPOSITORY_UPDATE_KEYS = frozenset({
    "sName",
    "sInstallMethod",
    "sBranch",
})


class RepositoryUpdateRequest(BaseModel):
    """Allowed field updates for one existing repository entry."""

    sName: str
    sInstallMethod: Optional[str] = None
    sBranch: Optional[str] = None


class BuildConfigPatchRequest(BaseModel):
    """Validated build-only patch payload for a project's host vaibify.yml."""

    listAddPythonPackages: List[str] = Field(default_factory=list)
    listAddSystemPackages: List[str] = Field(default_factory=list)
    listRepositoryUpdates: List[RepositoryUpdateRequest] = Field(
        default_factory=list,
    )
    bDryRun: bool = False


def _fnRejectUnknownPatchKeys(dictRawBody):
    """Refuse HTTP 422 when a patch payload names any non-build field."""
    if not isinstance(dictRawBody, dict):
        raise HTTPException(422, "Patch payload must be a JSON object.")
    listUnknown = sorted(set(dictRawBody) - _SET_ALLOWED_PATCH_KEYS)
    if listUnknown:
        raise HTTPException(
            422,
            "Only build-only fields may be patched here; refused: "
            + ", ".join(listUnknown),
        )
    listUpdates = dictRawBody.get("listRepositoryUpdates")
    if isinstance(listUpdates, list):
        for dictEntry in listUpdates:
            if not isinstance(dictEntry, dict):
                continue
            listBadEntryKeys = sorted(
                set(dictEntry) - _SET_ALLOWED_REPOSITORY_UPDATE_KEYS
            )
            if listBadEntryKeys:
                raise HTTPException(
                    422,
                    "Only sName, sInstallMethod, and sBranch are allowed "
                    "in listRepositoryUpdates; refused: "
                    + ", ".join(listBadEntryKeys),
                )


def _fdictRequireRegisteredProject(sName):
    """Return the registry entry for sName or raise HTTP 404."""
    dictProject = fdictGetProject(sName)
    if dictProject is None:
        raise HTTPException(404, f"Project '{sName}' is not registered")
    return dictProject


def _flistLoadDeclaredPythonPackages(sConfigurationPath):
    """Return declared pythonPackages from vaibify.yml, or [] if unreadable."""
    try:
        configProject = projectConfig.fconfigLoadFromFile(sConfigurationPath)
        return list(configProject.listPythonPackages)
    except (OSError, ValueError, KeyError):
        return []


def _fsResolveWorkspaceRoot(sConfigurationPath):
    """Return configured workspaceRoot or '/workspace' fallback."""
    try:
        configProject = projectConfig.fconfigLoadFromFile(sConfigurationPath)
        return configProject.sWorkspaceRoot or "/workspace"
    except (OSError, ValueError, KeyError):
        return "/workspace"


def _fdictAdHocAnswer(sState, sReason=""):
    """Build a non-measured ad-hoc package answer."""
    return {
        "sState": sState,
        "listTopLevel": [],
        "listTransitive": [],
        "sReason": sReason,
    }


def _fnRegisterAdHocPackages(app, dictCtx):
    """Register GET /api/containers/{sName}/ad-hoc-packages."""
    dictReadsInFlight = {}

    @app.get("/api/containers/{sName}/ad-hoc-packages")
    async def fdictGetAdHocPackages(sName: str):
        from vaibify.docker import containerManager
        dictProject = _fdictRequireRegisteredProject(sName)
        if fbIsHostProject(sName):
            return _fdictAdHocAnswer(
                "notApplicable",
                "Host projects do not run inside a Docker image.",
            )
        dictInspect = await asyncio.to_thread(
            containerManager.fjsonInspectContainer, sName,
        )
        if not dictInspect:
            return _fdictAdHocAnswer(
                buildConfigPatch.S_PACKAGE_STATE_UNREADABLE,
                "Docker did not describe the container.",
            )
        if not (dictInspect.get("State") or {}).get("Running"):
            return _fdictAdHocAnswer(
                buildConfigPatch.S_PACKAGE_STATE_NOT_RUNNING,
                "The container is not running.",
            )
        connectionDocker = dictCtx.get("docker")
        if connectionDocker is None:
            return _fdictAdHocAnswer(
                buildConfigPatch.S_PACKAGE_STATE_UNREADABLE,
                "Docker connection is unavailable.",
            )
        try:
            dictSnapshot = await containerMemorySampler.fgenericReadWithDeadline(
                dictReadsInFlight, sName,
                connectionDocker.fdictReadAdHocPackageSnapshot,
                dictInspect.get("Id", ""),
            )
        except Exception as errorRead:
            return _fdictAdHocAnswer(
                buildConfigPatch.S_PACKAGE_STATE_UNREADABLE,
                f"Installed packages could not be read ({type(errorRead).__name__}).",
            )
        if dictSnapshot is None:
            fTimeout = containerMemoryWatch.F_MEMORY_READ_TIMEOUT_SECONDS
            return _fdictAdHocAnswer(
                buildConfigPatch.S_PACKAGE_STATE_TIMEOUT,
                f"The container did not answer within {fTimeout:g} seconds.",
            )
        listDeclared = await asyncio.to_thread(
            _flistLoadDeclaredPythonPackages, dictProject["sConfigPath"],
        )
        return buildConfigPatch.fdictComputeAdHocPackages(
            dictSnapshot, listDeclared,
        )


def _fnRegisterStartupLogs(app, dictCtx):
    """Register GET /api/containers/{sName}/startup-logs."""

    @app.get("/api/containers/{sName}/startup-logs")
    async def fdictGetStartupLogs(
        sName: str,
        requestHttp: Request,
        sSubject: str = "",
        iTailLines: int = 400,
    ):
        from vaibify.docker import containerManager
        fnRejectAgentTokenLane(requestHttp)
        _fdictRequireRegisteredProject(sName)
        if fbIsHostProject(sName):
            raise HTTPException(
                409, "Host projects have no container startup log.",
            )
        dictInspect = await asyncio.to_thread(
            containerManager.fjsonInspectContainer, sName,
        )
        if not dictInspect or not dictInspect.get("Id"):
            raise HTTPException(
                404, f"Container '{sName}' was not found by Docker.",
            )
        connectionDocker = dictCtx.get("docker")
        if connectionDocker is None:
            raise HTTPException(503, "Docker connection is unavailable.")
        try:
            sRawLog = await asyncio.to_thread(
                connectionDocker.fsReadContainerLogsTail,
                dictInspect["Id"], iTailLines,
            )
        except FileNotFoundError as errorMissing:
            raise HTTPException(404, str(errorMissing)) from errorMissing
        except Exception as errorLogs:
            raise HTTPException(
                502,
                f"Could not read container logs ({type(errorLogs).__name__}).",
            ) from errorLogs
        return buildConfigPatch.fdictSliceStartupLogs(
            sRawLog, sSubject=sSubject,
        )


def _fnRegisterWarningPackageHints(app, dictCtx):
    """Register GET /api/containers/{sName}/warning-package-hints."""
    dictReadsInFlight = {}

    @app.get("/api/containers/{sName}/warning-package-hints")
    async def fdictGetWarningPackageHints(
        sName: str,
        requestHttp: Request,
        sSubject: str = "",
        sPackages: str = "",
    ):
        from vaibify.docker import containerManager
        fnRejectAgentTokenLane(requestHttp)
        dictProject = _fdictRequireRegisteredProject(sName)
        listCandidates = [
            sItem.strip() for sItem in sPackages.split(",") if sItem.strip()
        ]
        sCleanSubject = sSubject.strip()
        if (
            fbIsHostProject(sName)
            or not listCandidates
            or not projectConfig._fbIsSafeRepositoryName(sCleanSubject)
        ):
            return {"bChecked": False, "listImported": []}
        dictInspect = await asyncio.to_thread(
            containerManager.fjsonInspectContainer, sName,
        )
        if not dictInspect or not (dictInspect.get("State") or {}).get("Running"):
            return {"bChecked": False, "listImported": []}
        connectionDocker = dictCtx.get("docker")
        if connectionDocker is None:
            return {"bChecked": False, "listImported": []}
        sWorkspaceRoot = await asyncio.to_thread(
            _fsResolveWorkspaceRoot, dictProject["sConfigPath"],
        )
        sRepositoryPath = posixpath.join(sWorkspaceRoot, sCleanSubject)
        try:
            dictImports = await containerMemorySampler.fgenericReadWithDeadline(
                dictReadsInFlight, f"{sName}:{sCleanSubject}",
                connectionDocker.fdictReadRepositoryImports,
                dictInspect.get("Id", ""), sRepositoryPath,
            )
        except Exception:
            return {"bChecked": False, "listImported": []}
        if dictImports is None:
            return {"bChecked": False, "listImported": []}
        return {
            "bChecked": True,
            "listImported": buildConfigPatch.flistMatchImportedPackages(
                listCandidates, dictImports,
            ),
        }


def _fiStatusCodeForPatchError(sMessage):
    """Classify ValueError into 409 conflict vs 400 invalid argument."""
    if (
        "edit it by hand" in sMessage
        or "was not found in vaibify.yml" in sMessage
        or "failed configuration validation" in sMessage
    ):
        return 409
    return 400


def _fdictRunBuildConfigPatch(
    sName, sConfigurationPath, listRepositoryDicts, request,
):
    """Run buildConfigPatch under lifecycle lock when mutating vaibify.yml."""
    if request.bDryRun:
        return buildConfigPatch.fdictApplyBuildConfigPatch(
            sConfigurationPath,
            listAddPythonPackages=request.listAddPythonPackages,
            listAddSystemPackages=request.listAddSystemPackages,
            listRepositoryUpdates=listRepositoryDicts,
            bDryRun=True,
        )
    with containerLock.fcontextHoldLifecycleLock(sName, "config-patch"):
        return buildConfigPatch.fdictApplyBuildConfigPatch(
            sConfigurationPath,
            listAddPythonPackages=request.listAddPythonPackages,
            listAddSystemPackages=request.listAddSystemPackages,
            listRepositoryUpdates=listRepositoryDicts,
            bDryRun=False,
        )


def _fnRegisterApplyBuildConfigPatch(app, dictCtx):
    """Register POST /api/containers/{sName}/config-patch."""

    @app.post("/api/containers/{sName}/config-patch")
    @ffnDeclareCarrierMode(S_CARRIER_SEPARATE_AUTHORITY)
    async def fdictPatchBuildConfig(
        sName: str,
        request: BuildConfigPatchRequest,
        requestHttp: Request,
    ):
        fnRejectAgentTokenLane(requestHttp)
        _fnRejectUnknownPatchKeys(await requestHttp.json())
        dictProject = _fdictRequireRegisteredProject(sName)
        sConfigurationPath = dictProject["sConfigPath"]
        listRepositoryDicts = [
            {
                "sName": requestUpdate.sName,
                "sInstallMethod": requestUpdate.sInstallMethod,
                "sBranch": requestUpdate.sBranch,
            }
            for requestUpdate in request.listRepositoryUpdates
        ]
        try:
            return await asyncio.to_thread(
                _fdictRunBuildConfigPatch,
                sName, sConfigurationPath, listRepositoryDicts, request,
            )
        except containerLock.LifecycleLockedError as errorLocked:
            raise HTTPException(409, str(errorLocked)) from errorLocked
        except FileNotFoundError as errorMissing:
            raise HTTPException(
                404, f"vaibify.yml not found: {errorMissing}",
            ) from errorMissing
        except ValueError as errorValue:
            sMessage = str(errorValue)
            raise HTTPException(
                _fiStatusCodeForPatchError(sMessage), sMessage,
            ) from errorValue
        except OSError as errorIo:
            raise HTTPException(
                500, f"Could not update vaibify.yml: {errorIo}",
            ) from errorIo


def fnRegisterAll(app, dictCtx):
    """Register all startup-diagnostic and build-config patch routes."""
    _fnRegisterAdHocPackages(app, dictCtx)
    _fnRegisterStartupLogs(app, dictCtx)
    _fnRegisterWarningPackageHints(app, dictCtx)
    _fnRegisterApplyBuildConfigPatch(app, dictCtx)
