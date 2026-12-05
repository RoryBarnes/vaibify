"""Put an environment's registered name back into its vaibify.yml.

The second remedy the environments page offers when a vaibify.yml names
its environment differently from the registry (the first is the
existing rename, to the file's name). The researcher's alone: it
rewrites the project's own vaibify.yml, so the route is absent from the
agent catalog (``SET_INTENTIONALLY_EXCLUDED_PATHS``) and the handler
refuses the agent token lane as well. The request names no path; the
file is the one the registry holds for the environment.
"""

__all__ = ["fnRegisterAll"]

import asyncio

from fastapi import HTTPException, Request

from vaibify.config.containerLock import LifecycleLockedError
from vaibify.config.registryManager import fdictGetProject

from ..environmentNameAgreement import fdictRestoreRegisteredName
from ..routeContext import fnRejectAgentTokenLane
from ..routeScope import (
    S_CARRIER_LIFECYCLE_TRANSACTION, ffnDeclareCarrierMode,
)


def _fdictRequireRegisteredProject(sName):
    """Return the registry entry, or raise 404."""
    dictProject = fdictGetProject(sName)
    if dictProject is None:
        raise HTTPException(404, f"Project '{sName}' is not registered")
    return dictProject


def _fnRegisterRestoreName(app, dictCtx):
    """Register POST /api/registry/{sName}/restore-environment-name."""
    del dictCtx

    # A lifecycle transaction: the write runs under the name's lifecycle
    # lock, taken inside fdictRestoreRegisteredName, and touches no
    # container.
    @app.post("/api/registry/{sName}/restore-environment-name")
    @ffnDeclareCarrierMode(S_CARRIER_LIFECYCLE_TRANSACTION)
    async def fdictRestoreEnvironmentName(requestHttp: Request, sName: str):
        fnRejectAgentTokenLane(requestHttp)
        dictProject = _fdictRequireRegisteredProject(sName)
        try:
            return await asyncio.to_thread(
                fdictRestoreRegisteredName, dictProject)
        except (LifecycleLockedError, ValueError, OSError) as error:
            raise HTTPException(409, detail={"sMessage": str(error)})


def fnRegisterAll(app, dictCtx):
    """Register the environment-name routes."""
    _fnRegisterRestoreName(app, dictCtx)
