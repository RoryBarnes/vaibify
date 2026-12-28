"""Stop one legacy host owner before a coordinated native handover.

This performs only the legacy application's stop/reconcile/release phase.
It is not an admission credential, has no wire opcode, and leaves the
hub's admission gate closed. Native claim/reaper coordination, holder
publication and application lifetime transfer must precede any native
journal admission; a returned summary supplies none of that authority.
"""

import asyncio
import json
import os
import stat

from vaibify.config import containerLock, mutationAdmission, registryManager
from . import containerOwnership, hubQuit, serverLifespan, sessionLifecycle

__all__ = ["HostHandoverRefusedError", "fdictStopPythonHostOwner"]

_I_MAXIMUM_HOLDER_BYTES = 65536


class HostHandoverRefusedError(RuntimeError):
    """The legacy owner could not be conclusively stopped and released."""


def _fdictRequireRegisteredHost(sName, sExpectedProjectUuid):
    if not isinstance(sName, str) or not containerLock.fbIsValidProjectName(sName):
        raise HostHandoverRefusedError("A valid registered project name is required.")
    if not isinstance(sExpectedProjectUuid, str) or not sExpectedProjectUuid:
        raise HostHandoverRefusedError("The observed immutable project UUID is required.")
    dictRegistry = registryManager.fdictLoadRegistryOrRaise()
    listProjects = dictRegistry["listProjects"]
    if any(not isinstance(dictProject, dict) for dictProject in listProjects):
        raise HostHandoverRefusedError("The project registry contains an invalid row.")
    listMatches = [dictProject for dictProject in listProjects
                   if dictProject.get("sName") == sName]
    if len(listMatches) != 1:
        raise HostHandoverRefusedError("Exactly one matching registered project is required.")
    dictProject = listMatches[0]
    if (dictProject.get("sMode") != "host"
            or dictProject.get("sProjectUuid") != sExpectedProjectUuid):
        raise HostHandoverRefusedError("The observed host project identity is no longer current.")
    sDirectory = dictProject.get("sDirectory")
    if not isinstance(sDirectory, str) or not os.path.isabs(sDirectory):
        raise HostHandoverRefusedError("The registered host root is not absolute.")
    return dict(dictProject)


def _ftObserveDirectoryIdentity(sDirectory):
    recordMetadata = os.stat(sDirectory)
    if not stat.S_ISDIR(recordMetadata.st_mode):
        raise HostHandoverRefusedError("The registered host root is not a directory.")
    return (recordMetadata.st_dev, recordMetadata.st_ino)


def _ftObserveCanonicalHolder(app, sName, recordOwner):
    fileHandle = recordOwner.fileHandleLock
    if fileHandle is None or fileHandle.closed:
        raise HostHandoverRefusedError("The Python owner has no open canonical lock.")
    recordHeld = os.fstat(fileHandle.fileno())
    recordNamed = os.stat(containerLock.fsLockPathFor(sName), follow_symlinks=False)
    if (not stat.S_ISREG(recordHeld.st_mode)
            or not stat.S_ISREG(recordNamed.st_mode)
            or recordHeld.st_nlink != 1 or recordNamed.st_nlink != 1
            or (recordHeld.st_dev, recordHeld.st_ino)
            != (recordNamed.st_dev, recordNamed.st_ino)):
        raise HostHandoverRefusedError("The held lock is no longer the canonical named inode.")
    baHolder = os.pread(fileHandle.fileno(), _I_MAXIMUM_HOLDER_BYTES + 1, 0)
    if len(baHolder) > _I_MAXIMUM_HOLDER_BYTES:
        raise HostHandoverRefusedError("The canonical holder record exceeds the control-message bound.")
    dictHolder = json.loads(baHolder.decode("utf-8"))
    if (not isinstance(dictHolder, dict)
            or set(dictHolder) != {"iPid", "iPort", "sStartedIso", "sProjectName"}
            or type(dictHolder["iPid"]) is not int
            or dictHolder["iPid"] != os.getpid()
            or type(dictHolder["iPort"]) is not int
            or dictHolder["iPort"] != app.state.iHubPort
            or dictHolder["sProjectName"] != sName
            or not isinstance(dictHolder["sStartedIso"], str)
            or not dictHolder["sStartedIso"]):
        raise HostHandoverRefusedError("The canonical holder does not identify this Python hub.")
    return ((recordHeld.st_dev, recordHeld.st_ino), baHolder)


def fnAssertHandoverOwnerCurrent(app, dictTransition):
    """Recheck actual app state and fresh physical identities, never a receipt."""
    if getattr(app.state, "dictNativeHostHandover", None) is not dictTransition:
        raise HostHandoverRefusedError("This application does not own the handover transition.")
    if not mutationAdmission.fbOwnsClosedAdmissions(dictTransition["sGateId"]):
        raise HostHandoverRefusedError("The handover no longer owns its nonexpiring admission closure.")
    sName = dictTransition["sName"]
    if dictTransition["bHostControlHandlersSettled"]:
        from . import hostControlChannel
        try:
            hostControlChannel.fnAssertHostControlHandoverSettled(
                app, dictTransition["dictHostControlLifetime"])
        except hostControlChannel.HostControlError as errorControl:
            raise HostHandoverRefusedError(str(errorControl)) from errorControl
    recordOwner = app.state.dictContainerOwners.get(sName)
    if (recordOwner is not dictTransition["recordOwner"]
            or type(recordOwner.iOwnerGeneration) is not int
            or not containerOwnership.fbOwnershipIdentityStillHolds(
                recordOwner, dictTransition["identityOwnership"])):
        raise HostHandoverRefusedError("The observed Python ownership generation changed.")
    dictProject = _fdictRequireRegisteredHost(sName, dictTransition["sProjectUuid"])
    if dictProject != dictTransition["dictProject"]:
        raise HostHandoverRefusedError("The registered project changed during handover.")
    if _ftObserveDirectoryIdentity(dictProject["sDirectory"]) != dictTransition["tProjectRoot"]:
        raise HostHandoverRefusedError("The registered host root changed during handover.")
    if _ftObserveCanonicalHolder(app, sName, recordOwner) != dictTransition["tCanonicalHolder"]:
        raise HostHandoverRefusedError("The canonical holder changed during handover.")


def _fdictCaptureOwner(app, sName, sExpectedProjectUuid, iExpectedOwnerGeneration):
    if type(iExpectedOwnerGeneration) is not int or iExpectedOwnerGeneration <= 0:
        raise HostHandoverRefusedError("A positive observed owner generation is required.")
    dictProject = _fdictRequireRegisteredHost(sName, sExpectedProjectUuid)
    recordOwner = app.state.dictContainerOwners.get(sName)
    if (not isinstance(recordOwner, containerOwnership.OwnerRecord)
            or type(recordOwner.iOwnerGeneration) is not int
            or recordOwner.iOwnerGeneration != iExpectedOwnerGeneration
            or not isinstance(recordOwner.sLeaseId, str) or not recordOwner.sLeaseId
            or not isinstance(recordOwner.sBrowserSessionId, str)):
        raise HostHandoverRefusedError("The observed Python owner is no longer current.")
    identityOwnership = containerOwnership.fidentityRecordOwnership(
        recordOwner, recordOwner.sLeaseId)
    from . import hostControlChannel
    try:
        dictHostControl = hostControlChannel.fdictCaptureHostControlLifetimeForHandover(app)
    except hostControlChannel.HostControlError as errorControl:
        raise HostHandoverRefusedError(str(errorControl)) from errorControl
    return {
        "dictHostControlLifetime": dictHostControl, "bHostControlHandlersSettled": False,
        "bMutationLockAcquired": False,
        "sState": "CAPTURED_NOT_STOPPED", "sName": sName,
        "sProjectUuid": sExpectedProjectUuid, "dictProject": dictProject,
        "recordOwner": recordOwner, "identityOwnership": identityOwnership,
        "tProjectRoot": _ftObserveDirectoryIdentity(dictProject["sDirectory"]),
        "tCanonicalHolder": _ftObserveCanonicalHolder(app, sName, recordOwner),
        "sGateId": "", "errorFailure": None, "dictReleaseResult": None,
        "taskRelease": None, "lockMutation": None, "errorPhysicalFailure": None,
        "bCallerCancelled": False, "bPhysicalTransitionStarted": False,
        "bPhysicalTaskSettled": False, "bMutationLockRetained": False,
        "sPhysicalStage": "NOT_STARTED",
    }


async def fdictStopPythonHostOwner(
    app, dictCtx, sName, sExpectedProjectUuid, iExpectedOwnerGeneration,
):
    """Close admission and release a real legacy owner; never admit native IO.

    There is deliberately no automatic retry, abort/reopen or serialized
    continuation. On failure or cancellation the real app retains the old
    owner, transition and exception as observed, including partial release.
    An operator must reconcile that state before restarting the stopped hub.
    """
    if getattr(app.state, "dictNativeHostHandover", None) is not None:
        raise HostHandoverRefusedError("This hub already retains a handover transition.")
    dictTransition = _fdictCaptureOwner(
        app, sName, sExpectedProjectUuid, iExpectedOwnerGeneration)
    dictTransition["sGateId"] = mutationAdmission.fsCloseAdmissions()
    dictTransition["sState"] = "PYTHON_ADMISSION_CLOSED"
    app.state.dictNativeHostHandover = dictTransition
    try:
        await hubQuit._fnSettle(app, [])
        listReasons = await asyncio.to_thread(
            serverLifespan.flistHubBusyReasons, app, dictCtx)
        if listReasons:
            raise HostHandoverRefusedError("The Python hub is still busy: " + "; ".join(listReasons))
        fnAssertHandoverOwnerCurrent(app, dictTransition)
        dictTransition["sState"] = "RECONCILING_AND_RELEASING_PYTHON_OWNER"
        dictRelease = await sessionLifecycle.fdictReleaseHostOwnerForNativeHandover(
            app, dictCtx, dictTransition)
        dictTransition["dictReleaseResult"] = dictRelease
        if not dictRelease["bPythonOwnerReleased"]:
            raise HostHandoverRefusedError(dictRelease["sRefusal"])
        dictTransition["sState"] = "PYTHON_OWNER_RELEASED_NATIVE_NOT_ADMITTED"
        return {"sState": dictTransition["sState"], "sProjectName": sName,
                "bPythonOwnerReleased": True, "bNativeAdmissionGranted": False}
    except BaseException as errorFailure:
        dictTransition["sState"] = "HANDOVER_HOLD_RECONCILE_ACTUAL_STATE"
        dictTransition["errorFailure"] = errorFailure
        raise
