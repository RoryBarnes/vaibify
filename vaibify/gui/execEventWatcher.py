"""Each hub follows the daemon's exec events and records foreign execs.

Vaibify's quiescence claim -- nothing is running in this container that
Vaibify cannot account for -- is only as honest as what it can see. A
host agent, the researcher's own ``docker exec`` or an editor attached
to the container can start work Vaibify never hears of. The daemon
reports every exec, so a hub follows the exec events of the containers
its registry holds and decides at each ``exec_start``: an exec whose id
a Vaibify process did not register (:mod:`vaibify.docker.execRegistry`)
is foreign. Attribution is by exec id alone; the command is shown to
the researcher, redacted and cut, and never used to decide.

A foreign exec makes the claim UNPROVEN, naming when it started and
what it ran, and routes to ``vaibify reconcile``. Only a positive stop
clears it -- the container died, was destroyed, or is found not
running or restarted since -- because every process in the container
then ended. ``exec_die`` never clears: it reports that the exec's first
process exited, not that what it started has.

The claim names when watching began and asserts nothing about any time
before it. Following runs on its own thread, never the event loop; a
stream that ends (a daemon restart) is re-subscribed with backoff, and
each subscription records a new watch start. A daemon reached through
anything but this machine's own socket may run execs that Vaibify on
another machine registered, which this machine cannot see, so there
detection reports itself unavailable rather than guess.
"""

import datetime
import logging
import threading

from vaibify.config import foreignExecRecords
from vaibify.config.processLiveness import fsNowClaimIso
from vaibify.docker import execRegistry

__all__ = [
    "S_CLAIM_NO_FOREIGN_EXEC_SEEN",
    "S_CLAIM_UNAVAILABLE",
    "S_CLAIM_UNPROVEN",
    "fdictBuildExecWatchClaim",
    "fdictComposeExecWatchClaim",
    "fdictCreateExecWatchState",
    "fiSettleForeignExecsForReconcile",
    "fnAnnotateListingWithExecWatch",
    "fnHandleDaemonEvent",
    "fnRegisterExecEventWatcher",
    "fnSettleRecordsByContainerState",
    "fnStartWatching",
    "fnStopWatching",
    "fsetReadWatchedContainerNames",
]

logger = logging.getLogger("vaibify")

S_CLAIM_UNPROVEN = "unproven"
S_CLAIM_NO_FOREIGN_EXEC_SEEN = "no-foreign-exec-seen"
S_CLAIM_UNAVAILABLE = "unavailable"

S_WATCH_NOT_STARTED = "not-started"
S_WATCH_WATCHING = "watching"
S_WATCH_INTERRUPTED = "interrupted"
S_WATCH_UNAVAILABLE = "unavailable"

# exec_start decides; die and destroy are the positive stops. exec_die is
# followed only so that refusing to clear on it is a decision this module
# makes, not an accident of the filter.
_DICT_EVENT_FILTERS = {
    "type": "container",
    "event": ["exec_start", "exec_die", "die", "destroy"],
}
_SET_POSITIVE_STOP_ACTIONS = frozenset({"die", "destroy"})

F_RESUBSCRIBE_INITIAL_SECONDS = 1.0
F_RESUBSCRIBE_MAXIMUM_SECONDS = 30.0
F_STOP_JOIN_SECONDS = 5.0

# docker-py's base URL for a daemon reached through a Unix socket on
# this machine (DOCKER_HOST unset or unix://); tcp:// and ssh:// differ.
_S_LOCAL_SOCKET_BASE_URL = "http+docker://localhost"


def fdictCreateExecWatchState():
    """Return one hub's watch state, before it starts watching."""
    return {
        "dictStatus": _fdictStatus(
            S_WATCH_NOT_STARTED, "", "This hub has not started watching execs."),
        "dockerEvents": None,
        "streamEvents": None,
        "threadFollower": None,
        "eventStop": threading.Event(),
    }


def _fdictStatus(sStatus, sWatchingSinceIso, sReason):
    return {"sStatus": sStatus, "sWatchingSinceIso": sWatchingSinceIso,
            "sReason": sReason}


def _fdockerCreateEventClientOrNone():
    """Return a Docker client for the event stream, or None without a daemon."""
    try:
        from vaibify.docker.dockerConnection import (
            _fmoduleGetDocker, _fnEnsureDockerHost,
        )
        _fnEnsureDockerHost()
        return _fmoduleGetDocker().from_env()
    except Exception:  # noqa: BLE001 -- no daemon is an answer, not an error
        return None


def fbIsDaemonOnLocalSocket(dockerClient):
    """Return True when the client reaches the daemon through a local socket."""
    return getattr(dockerClient.api, "base_url", "") == _S_LOCAL_SOCKET_BASE_URL


def fnStartWatching(dictWatch):
    """Start following exec events on a thread, or record why it cannot."""
    dockerEvents = _fdockerCreateEventClientOrNone()
    if dockerEvents is None:
        dictWatch["dictStatus"] = _fdictStatus(
            S_WATCH_UNAVAILABLE, "", "No Docker daemon is reachable from this hub.")
        return
    if not fbIsDaemonOnLocalSocket(dockerEvents):
        _fnCloseQuietly(dockerEvents)
        dictWatch["dictStatus"] = _fdictStatus(
            S_WATCH_UNAVAILABLE, "",
            "The Docker daemon is not reached through this machine's own "
            "socket, so an exec Vaibify started on another machine cannot "
            "be told from a foreign one.")
        return
    dictWatch["dockerEvents"] = dockerEvents
    dictWatch["eventStop"].clear()
    dictWatch["threadFollower"] = threading.Thread(
        target=_fnFollowUntilStopped, args=(dictWatch,),
        name="vaibify-exec-event-watcher", daemon=True,
    )
    dictWatch["threadFollower"].start()


def fnStopWatching(dictWatch):
    """Stop the follower: end its stream, join it, close its client."""
    dictWatch["eventStop"].set()
    _fnCloseQuietly(dictWatch.get("streamEvents"))
    if dictWatch.get("threadFollower") is not None:
        dictWatch["threadFollower"].join(F_STOP_JOIN_SECONDS)
    _fnCloseQuietly(dictWatch.get("dockerEvents"))
    dictWatch["dictStatus"] = _fdictStatus(
        S_WATCH_NOT_STARTED, "", "This hub has stopped watching execs.")


def _fnCloseQuietly(genericClosable):
    if genericClosable is None:
        return
    try:
        genericClosable.close()
    except Exception:  # noqa: BLE001 -- closing is best effort
        logger.debug("could not close an exec-event resource", exc_info=True)


def _fnFollowUntilStopped(dictWatch):
    """Follow, re-subscribing with backoff whenever the stream ends."""
    fBackoffSeconds = F_RESUBSCRIBE_INITIAL_SECONDS
    while not dictWatch["eventStop"].is_set():
        try:
            _fnFollowOneSubscription(dictWatch)
            sReason = "The daemon's event stream ended"
        except Exception as error:  # noqa: BLE001 -- the loop re-subscribes
            sReason = f"The daemon's event stream failed ({type(error).__name__})"
        if dictWatch["eventStop"].is_set():
            return
        if dictWatch["dictStatus"]["sStatus"] == S_WATCH_WATCHING:
            fBackoffSeconds = F_RESUBSCRIBE_INITIAL_SECONDS
        dictWatch["dictStatus"] = _fdictStatus(
            S_WATCH_INTERRUPTED, "", sReason + "; this hub is re-subscribing.")
        dictWatch["eventStop"].wait(fBackoffSeconds)
        fBackoffSeconds = min(2 * fBackoffSeconds, F_RESUBSCRIBE_MAXIMUM_SECONDS)


def _fnFollowOneSubscription(dictWatch):
    """Subscribe, record the watch start, settle missed stops, then follow.

    The watch starts when the daemon has accepted the subscription:
    every event after that moment is delivered. Stops missed before it
    are settled from the containers' state once subscribed, so a stop
    can never fall between the two.
    """
    dockerEvents = dictWatch["dockerEvents"]
    dictWatch["streamEvents"] = dockerEvents.events(
        filters=_DICT_EVENT_FILTERS, decode=True)
    if dictWatch["eventStop"].is_set():
        return
    dictWatch["dictStatus"] = _fdictStatus(S_WATCH_WATCHING, fsNowClaimIso(), "")
    fnSettleRecordsByContainerState(dockerEvents)
    for dictEvent in dictWatch["streamEvents"]:
        if dictWatch["eventStop"].is_set():
            return
        try:
            fnHandleDaemonEvent(dictEvent)
        except Exception:  # noqa: BLE001 -- one bad event must not end watching
            logger.warning("could not handle a daemon exec event", exc_info=True)


def fsetReadWatchedContainerNames():
    """Return the container names of every container-mode registry entry."""
    from vaibify.config.registryManager import flistGetAllProjects
    return {
        dictProject["sContainerName"] for dictProject in flistGetAllProjects()
        if dictProject.get("sMode") != "host" and dictProject.get("sContainerName")
    }


def fnHandleDaemonEvent(dictEvent):
    """Record a foreign exec_start, or clear what a positive stop ended."""
    sAction = str(dictEvent.get("Action") or "").partition(":")[0]
    if sAction == "exec_start":
        _fnRecordWhenForeign(dictEvent)
    elif sAction in _SET_POSITIVE_STOP_ACTIONS:
        _fnClearWhatTheStopEnded(dictEvent, sAction)


def _ftActorOf(dictEvent):
    """Return (container id, container name, attributes) of an event."""
    dictActor = dictEvent.get("Actor") or {}
    dictAttributes = dictActor.get("Attributes") or {}
    return (str(dictActor.get("ID") or dictEvent.get("id") or ""),
            str(dictAttributes.get("name") or ""), dictAttributes)


def _fnRecordWhenForeign(dictEvent):
    """At exec_start: an exec no Vaibify process registered is foreign."""
    sContainerId, sContainerName, dictAttributes = _ftActorOf(dictEvent)
    sExecId = str(dictAttributes.get("execID") or "")
    if execRegistry.fbIsExecRegistered(sExecId):
        return
    if sContainerName not in fsetReadWatchedContainerNames():
        return
    sStartedIso = fsIsoFromEvent(dictEvent)
    foreignExecRecords.fnRecordForeignExec(sContainerName, sContainerId, {
        "sExecId": sExecId or f"unidentified-{sStartedIso}",
        "sStartedIso": sStartedIso,
        "sCommand": str(dictEvent.get("Action") or "").partition(": ")[2],
    })


def _fnClearWhatTheStopEnded(dictEvent, sAction):
    """At die or destroy: every exec that started before it has ended."""
    sContainerId, sContainerName, _ = _ftActorOf(dictEvent)
    if sContainerName not in fsetReadWatchedContainerNames():
        return
    foreignExecRecords.fbClearForeignExecsStartedBefore(
        sContainerName, sContainerId, fsIsoFromEvent(dictEvent),
        f"the container's {sAction} event",
    )


def fsIsoFromEvent(dictEvent):
    """Return an event's time as a UTC ISO string, to the microsecond."""
    iNanoseconds = dictEvent.get("timeNano")
    if not isinstance(iNanoseconds, int):
        iNanoseconds = int(dictEvent.get("time") or 0) * 1_000_000_000
    iSeconds, iRemainder = divmod(iNanoseconds, 1_000_000_000)
    datetimeEvent = datetime.datetime.fromtimestamp(
        iSeconds, tz=datetime.timezone.utc,
    ) + datetime.timedelta(microseconds=iRemainder // 1000)
    return datetimeEvent.isoformat(timespec="microseconds")


def fnSettleRecordsByContainerState(dockerClient, setContainerNames=None):
    """Clear each record whose container has since positively stopped.

    For stops no event delivered -- this hub was not watching. The
    container is asked for by name: gone, not running, or replaced by
    another container under its name, nothing recorded can still run;
    running since a start later than an exec, that exec has ended. A
    daemon that cannot answer clears nothing.
    """
    if setContainerNames is None:
        setContainerNames = fsetReadWatchedContainerNames()
    for sContainerName in sorted(setContainerNames):
        dictRecord = foreignExecRecords.fdictReadForeignExecs(sContainerName)
        if not foreignExecRecords.fbHasOpenForeignExecs(dictRecord):
            continue
        sRecordedId = str(dictRecord.get("sContainerId") or "")
        tStop = _ftPositiveStopOrNone(dockerClient, sContainerName, sRecordedId)
        if tStop is not None:
            foreignExecRecords.fbClearForeignExecsStartedBefore(
                sContainerName, sRecordedId, *tStop)


def _ftPositiveStopOrNone(dockerClient, sContainerName, sRecordedId):
    """Return (stop time, reason, every exec ended) for a positive stop, or None."""
    from vaibify.gui.containerMemoryWatch import fsNormalizeDockerTime
    try:
        dictInspect = dockerClient.api.inspect_container(sContainerName)
    except Exception as error:  # noqa: BLE001 -- only NotFound is a stop
        if getattr(getattr(error, "response", None), "status_code", None) == 404:
            return (fsNowClaimIso(), "the container no longer exists", True)
        return None
    if sRecordedId and dictInspect.get("Id") != sRecordedId:
        return (fsNowClaimIso(), "the container was replaced", True)
    if not dictInspect["State"].get("Running"):
        return (fsNowClaimIso(), "the container is not running", True)
    sStartedIso = fsNormalizeDockerTime(dictInspect["State"].get("StartedAt", ""))
    if not sStartedIso:
        return None
    return (sStartedIso, "the container restarted", False)


def fdictComposeExecWatchClaim(sEnvironmentName, dictStatus, dictRecord):
    """Return the exec-watch claim for one environment, from its parts."""
    listForeignExecs = list(dictRecord.get("listForeignExecs") or [])
    iForeignExecCount = len(listForeignExecs) + int(
        dictRecord.get("iOmittedCount") or 0)
    dictClaim = {
        "sState": S_CLAIM_UNPROVEN, "sWatchStatus": dictStatus["sStatus"],
        "sWatchingSinceIso": dictStatus["sWatchingSinceIso"],
        "listForeignExecs": listForeignExecs,
        "iForeignExecCount": iForeignExecCount,
        "sLastStopIso": str(dictRecord.get("sLastStopIso") or ""),
        "sRemedy": f"vaibify reconcile {sEnvironmentName}",
    }
    if dictRecord.get("bUnreadable"):
        dictClaim["sReason"] = (
            "The record of execs from outside Vaibify in this container "
            "could not be read, so none can be ruled out.")
    elif iForeignExecCount:
        dictClaim["sReason"] = _fsDescribeForeignExecs(
            listForeignExecs, iForeignExecCount)
    elif dictStatus["sStatus"] == S_WATCH_WATCHING:
        dictClaim.update(sState=S_CLAIM_NO_FOREIGN_EXEC_SEEN, sRemedy="", sReason=(
            f"Watched since {dictStatus['sWatchingSinceIso']}: no exec from "
            "outside Vaibify is open in this container. Nothing is known "
            "about any time before then."))
    else:
        dictClaim.update(sState=S_CLAIM_UNAVAILABLE, sRemedy="",
                         sReason=dictStatus["sReason"])
    return dictClaim


def _fsDescribeForeignExecs(listForeignExecs, iForeignExecCount):
    dictLatest = listForeignExecs[-1] if listForeignExecs else {}
    sLatest = (
        f" The latest started at {dictLatest['sStartedIso']}: "
        f"{dictLatest['sCommand'] or '(no command reported)'}."
        if dictLatest else "")
    return (
        f"{iForeignExecCount} exec(s) not started by Vaibify ran in this "
        f"container.{sLatest} Vaibify cannot see when what they started "
        "ends, so whether the container is quiet is unproven until it "
        "stops or restarts.")


def fdictBuildExecWatchClaim(sEnvironmentName, sContainerName, dictWatch):
    """Return the claim for one environment from its record and the hub's watch."""
    dictStatus = (dictWatch or {}).get("dictStatus") or _fdictStatus(
        S_WATCH_NOT_STARTED, "", "This hub is not watching execs.")
    return fdictComposeExecWatchClaim(
        sEnvironmentName, dictStatus,
        foreignExecRecords.fdictReadForeignExecs(sContainerName),
    )


def fnAnnotateListingWithExecWatch(listContainers, app):
    """Put ``dictExecWatch`` on every container-mode environment in a listing."""
    dictWatch = getattr(app.state, "dictExecWatch", None)
    for dictContainer in listContainers:
        sContainerName = dictContainer.get("sContainerName")
        if (dictContainer.get("sMode") == "host" or not sContainerName
                or not dictContainer.get("sName")):
            continue
        try:
            dictContainer["dictExecWatch"] = fdictBuildExecWatchClaim(
                dictContainer["sName"], sContainerName, dictWatch)
        except ValueError:
            continue


def fnRegisterExecEventWatcher(app):
    """Give the hub its watch state; follow events from startup to shutdown."""
    from . import serverLifespan
    app.state.dictExecWatch = fdictCreateExecWatchState()

    async def fnStartExecWatch(app):
        fnStartWatching(app.state.dictExecWatch)

    async def fnStopExecWatch(app):
        import asyncio
        await asyncio.to_thread(fnStopWatching, app.state.dictExecWatch)

    serverLifespan.fnRegisterLifespanTask(app, fnStartExecWatch, fnStopExecWatch)


def fiSettleForeignExecsForReconcile(sEnvironmentName, fnEcho):
    """Report an environment's open foreign execs; clear those a stop ended.

    Returns 0 when none is open, 1 when some remain: nothing but a stop
    or restart of the container ends them, and this says so.
    """
    from vaibify.config.registryManager import fdictGetProject
    dictProject = fdictGetProject(sEnvironmentName) or {}
    if dictProject.get("sMode") == "host":
        return 0
    sContainerName = dictProject.get("sContainerName") or sEnvironmentName
    dockerClient = _fdockerCreateEventClientOrNone()
    if dockerClient is not None:
        fnSettleRecordsByContainerState(dockerClient, {sContainerName})
        _fnCloseQuietly(dockerClient)
    dictClaim = fdictBuildExecWatchClaim(sEnvironmentName, sContainerName, None)
    if dictClaim["sState"] != S_CLAIM_UNPROVEN:
        return 0
    fnEcho(dictClaim["sReason"])
    for dictForeignExec in dictClaim["listForeignExecs"]:
        fnEcho(f"  {dictForeignExec['sStartedIso']}  exec "
               f"{dictForeignExec['sExecId'][:12]}  {dictForeignExec['sCommand']}")
    fnEcho(f"Stop or restart the container (vaibify stop {sEnvironmentName}), "
           f"then run 'vaibify reconcile {sEnvironmentName}' again.")
    return 1
