"""Lifespan task registration and background watchdog/sweep loops.

Drives every startup/shutdown hook through one lifespan context and
folds the periodic container sweep, the IO thread-pool install, and the
idle self-shutdown watchdog onto a single ``fnRegisterLifespanTask``
helper. The watchdog's self-exit decision is resolved through
``pipelineServer`` so a patched test double on that module is honoured.
"""

import asyncio

from vaibify.config.journalRustBridge import fgenericAwaitJournalIo
import logging
import math
import os
import signal
import time
from contextlib import asynccontextmanager

from . import containerOwnership

logger = logging.getLogger("vaibify")

__all__ = [
    "fnRegisterLifespanTask",
    "fnIncrementWebSocketCount",
    "fnDecrementWebSocketCount",
    "flistHubBusyReasons",
    "fiCountInFlightCarrierWork",
    "fnSignalHubToShutDown",
]


@asynccontextmanager
async def _fcontextLifespanShared(app):
    """Single lifespan that drives every registered startup/shutdown hook.

    Modules append callables to ``app.state.listLifespanStartup`` and
    ``app.state.listLifespanShutdown`` between app construction and the
    first ASGI request. This replaces the deprecated
    ``@app.on_event("startup"/"shutdown")`` decorators (FastAPI emits
    a DeprecationWarning when those are used; mixing them with
    ``lifespan=`` is also unsupported).

    Each startup hook runs in its own ``try/except`` so a single
    failing hook cannot abort the lifespan before ``yield``; if it
    did, the shutdown loop would be skipped and resources already
    acquired by earlier hooks (e.g. background tasks, container
    locks) would leak. Shutdown hooks likewise run independently so
    one failure does not silence subsequent cleanup.
    """
    for fnStartup in list(getattr(app.state, "listLifespanStartup", [])):
        await _fnRunStartupHookSafely(fnStartup, app)
    yield
    for fnShutdown in list(getattr(app.state, "listLifespanShutdown", [])):
        await _fnRunShutdownHookSafely(fnShutdown, app)


async def _fnRunStartupHookSafely(fnHook, app):
    """Invoke a startup hook, logging any exception without re-raising."""
    try:
        await _fnInvokeMaybeAsync(fnHook, app)
    except Exception as errorAny:
        logger.warning(
            "Lifespan startup hook %s failed: %s",
            getattr(fnHook, "__name__", repr(fnHook)),
            type(errorAny).__name__,
        )


async def _fnRunShutdownHookSafely(fnHook, app):
    """Invoke a shutdown hook, logging any exception without re-raising."""
    try:
        await _fnInvokeMaybeAsync(fnHook, app)
    except Exception as errorAny:
        logger.warning(
            "Lifespan shutdown hook %s failed: %s",
            getattr(fnHook, "__name__", repr(fnHook)),
            type(errorAny).__name__,
        )


async def _fnInvokeMaybeAsync(fnHook, app):
    """Invoke a lifespan hook that may be sync or async."""
    objectResult = fnHook(app)
    if asyncio.iscoroutine(objectResult):
        await objectResult


def fnRegisterLifespanTask(app, fnStart, fnStop):
    """Append a start/stop hook pair to the app's lifespan task lists."""
    app.state.listLifespanStartup.append(fnStart)
    app.state.listLifespanShutdown.append(fnStop)


async def fnCancelBackgroundTask(app, sTaskAttributeName):
    """Cancel a registered background loop and await its clean exit.

    Every background loop here stores its task on ``app.state`` under
    its own attribute name and stops the same way at shutdown; this is
    that one way. A task that already finished is left alone, and both
    ``CancelledError`` and any exception the loop was carrying are
    swallowed so one loop's failure cannot abort the remaining
    shutdown hooks.
    """
    taskBackground = getattr(app.state, sTaskAttributeName, None)
    if taskBackground is None or taskBackground.done():
        return
    taskBackground.cancel()
    try:
        await taskBackground
    except (asyncio.CancelledError, Exception):
        pass


# Interval between periodic container-cache sweeps. The eviction work
# itself is cheap (one Docker list + a handful of dict pops); the cap
# determines worst-case latency between a container disappearing and
# its cached state being dropped, which bounds memory growth across
# multi-week host uptimes without measurably loading the event loop.
F_CONTAINER_SWEEP_INTERVAL_SECONDS = 60.0


def _fnRegisterPeriodicContainerSweep(app, dictCtx, fInterval=None):
    """Install a background asyncio task that evicts caches on a timer.

    Today ``fsetSweepAllContainerCaches`` only fires on
    ``GET /api/registry``; a user who never reopens the picker leaves
    every per-container cache dormant. This loop calls the sweep every
    ``fInterval`` seconds so eviction tracks reality even on idle hubs.
    The task is registered on the lifespan so it is cleanly cancelled
    at shutdown.
    """
    fIntervalEffective = (
        fInterval if fInterval is not None
        else F_CONTAINER_SWEEP_INTERVAL_SECONDS
    )

    async def fnStartSweepTask(app):
        taskSweep = asyncio.create_task(
            _fnPeriodicContainerSweepLoop(dictCtx, fIntervalEffective),
            name="vaibify-container-sweep",
        )
        app.state.taskContainerSweep = taskSweep

    async def fnStopSweepTask(app):
        await fnCancelBackgroundTask(app, "taskContainerSweep")

    fnRegisterLifespanTask(app, fnStartSweepTask, fnStopSweepTask)


async def _fnPeriodicContainerSweepLoop(dictCtx, fInterval):
    """Run ``fsetSweepAllContainerCaches`` forever on a fixed cadence.

    Exits cleanly on ``CancelledError`` (lifespan shutdown). Any other
    exception is logged but the loop continues — a transient docker
    error must not silently terminate the sweep for the rest of the
    process lifetime.
    """
    while True:
        try:
            await asyncio.sleep(fInterval)
            await _fnRunOneContainerSweep(dictCtx)
        except asyncio.CancelledError:
            return
        except Exception:
            logger.warning(
                "Periodic container sweep iteration failed",
                exc_info=True,
            )


async def _fnRunOneContainerSweep(dictCtx):
    """Execute a single sweep tick against the current running set."""
    from .fileStatusManager import fsetSweepAllContainerCaches
    from . import reproductionProgress
    reproductionProgress.fnSweepOnTheHubsTick()
    connectionDocker = dictCtx.get("docker") if dictCtx else None
    from vaibify.config.connectionAvailability import (
        fbDockerReachable,
    )
    if not fbDockerReachable(connectionDocker):
        return
    try:
        listContainers = await asyncio.to_thread(
            connectionDocker.flistGetRunningContainers,
        )
    except Exception:
        logger.warning(
            "Could not list running containers for sweep",
            exc_info=True,
        )
        return
    listIds = [
        dictRow.get("sContainerId", "") for dictRow in listContainers
    ]
    fsetSweepAllContainerCaches(
        dictCtx, [sId for sId in listIds if sId],
    )


# How often the hub reclaims disposable containers a crash stranded.
# Ten minutes, not the sixty seconds the cache sweep runs at: what this
# reclaims is created by a crash, so it appears rarely, and each pass
# costs two daemon listings. The cost of waiting is one idle container,
# never a wrong answer on a screen.
F_DISPOSABLE_RECLAIM_INTERVAL_SECONDS = 600.0


def _fnRegisterDisposableReclaim(app, dictCtx, fInterval=None):
    """Install the loop that reclaims crash-stranded disposable containers.

    A disposable is destroyed in a ``finally``, so the only survivors
    are the ones a killed process left behind -- and the lane that
    creates them only looks for survivors when the SAME project runs
    another job, which for most projects is never. This loop is the
    hub's answer to that: it asks the daemon which survivors are
    stamped with a container that no longer exists, and destroys only
    those. See ``disposableContainer`` for why that evidence, rather
    than age, is what makes a sweep safe on a daemon shared with a live
    peer hub.
    """
    del dictCtx
    fIntervalEffective = (
        fInterval if fInterval is not None
        else F_DISPOSABLE_RECLAIM_INTERVAL_SECONDS
    )

    async def fnStartReclaimTask(app):
        taskReclaim = asyncio.create_task(
            _fnDisposableReclaimLoop(fIntervalEffective),
            name="vaibify-disposable-reclaim",
        )
        app.state.taskDisposableReclaim = taskReclaim

    async def fnStopReclaimTask(app):
        await fnCancelBackgroundTask(app, "taskDisposableReclaim")

    fnRegisterLifespanTask(app, fnStartReclaimTask, fnStopReclaimTask)


async def _fnDisposableReclaimLoop(fInterval):
    """Reclaim stranded disposables forever on a fixed cadence."""
    while True:
        try:
            await asyncio.sleep(fInterval)
            await asyncio.to_thread(_fdictReclaimOnce)
        except asyncio.CancelledError:
            return
        except Exception:
            logger.warning(
                "Disposable reclaim iteration failed", exc_info=True,
            )


def _fdictReclaimOnce():
    """Run one reclaim pass. Imported here so host mode never needs Docker."""
    from vaibify.docker import disposableContainer
    return disposableContainer.fdictReclaimStrandedDisposables()


# Docker connection pool ceiling (see ``_fnTuneDockerSessionPool``) is
# 32 simultaneous in-flight HTTP requests against the daemon. Sizing
# the event loop's default ThreadPoolExecutor to at least 32 workers
# stops the pool from becoming the bottleneck for the many concurrent
# ``asyncio.to_thread`` callers (heartbeat, badge fan-out, state
# writer, file-status poll). The ``cpu_count() * 4`` upper bound
# keeps small hosts honest while still scaling with core count on a
# multi-core researcher workstation.
I_VAIBIFY_IO_THREAD_POOL_FLOOR = 32


def _fnRegisterDefaultThreadPoolExecutor(app):
    """Install a named ``vaibify-io`` ThreadPoolExecutor on startup.

    Python's default executor sizes to ``cpu_count() + 4`` workers,
    which under-provisions vaibify for the concurrent docker-exec
    workload the dashboard generates. The replacement is named so it
    shows up in ``py-spy``/``thread dump`` output, and is shut down
    on lifespan exit so the process exits cleanly.
    """

    async def fnInstallExecutor(app):
        from concurrent.futures import ThreadPoolExecutor
        iWorkers = max(
            I_VAIBIFY_IO_THREAD_POOL_FLOOR,
            (os.cpu_count() or 1) * 4,
        )
        executorIo = ThreadPoolExecutor(
            max_workers=iWorkers,
            thread_name_prefix="vaibify-io",
        )
        app.state.executorIoThreadPool = executorIo
        asyncio.get_running_loop().set_default_executor(executorIo)

    async def fnShutdownExecutor(app):
        executorIo = getattr(app.state, "executorIoThreadPool", None)
        if executorIo is None:
            return
        executorIo.shutdown(wait=False, cancel_futures=True)
        app.state.executorIoThreadPool = None

    fnRegisterLifespanTask(app, fnInstallExecutor, fnShutdownExecutor)


F_HUB_IDLE_TIMEOUT_SECONDS = 1800.0


F_HUB_WATCHDOG_INTERVAL_SECONDS = 60.0


S_HUB_IDLE_TIMEOUT_ENV = "VAIBIFY_HUB_IDLE_TIMEOUT_SECONDS"


def _ffParseIdleTimeoutSeconds(sValue):
    """Parse this hub's idle-timeout string through the shared vocabulary.

    The parser moved to ``preferencesStore`` when the absolute session
    cap and the sliding-idle window became settable the same way: three
    host-global timeouts reading the same strings from the same three
    tiers is the point at which two copies would start to mean
    different things by "never".
    """
    from vaibify.config import preferencesStore
    return preferencesStore.ffParseTimeoutSeconds(sValue)


def _ffIdleTimeoutFromEnvironment():
    """Return the env-override idle timeout, or None when unset/invalid."""
    return _ffParseIdleTimeoutSeconds(
        os.environ.get(S_HUB_IDLE_TIMEOUT_ENV, ""),
    )


def _ffIdleTimeoutFromPreference():
    """Return the stored host-global idle timeout, or None when unset."""
    from vaibify.config import preferencesStore
    return _ffParseIdleTimeoutSeconds(
        preferencesStore.fsIdleTimeoutPreference(),
    )


def _ffDefaultIdleTimeoutForLaunch():
    """Return the launch default: never for a browser launch, else finite.

    The launch signal is the browser-suppression env var the launcher
    sets for a headless/remote start (``S_SUPPRESS_BROWSER_ENV``). A
    browser launch is a researcher sitting at the dashboard, so it must
    never self-retire; a suppressed (headless/remote) launch keeps the
    finite reaper so an abandoned server still retires.
    """
    from vaibify.gui.routes.sessionRoutes import S_SUPPRESS_BROWSER_ENV
    if os.environ.get(S_SUPPRESS_BROWSER_ENV):
        return F_HUB_IDLE_TIMEOUT_SECONDS
    return math.inf


def _ffResolveIdleTimeoutSeconds():
    """Resolve the effective idle timeout across the three precedence tiers.

    Highest first: the ``VAIBIFY_HUB_IDLE_TIMEOUT_SECONDS`` env override
    (deterministic for scripts and tests), then the stored host-global
    Settings preference, then the launch default (see
    ``_ffDefaultIdleTimeoutForLaunch``). ``math.inf`` means never retire.
    """
    fEnvironment = _ffIdleTimeoutFromEnvironment()
    if fEnvironment is not None:
        return fEnvironment
    fPreference = _ffIdleTimeoutFromPreference()
    if fPreference is not None:
        return fPreference
    return _ffDefaultIdleTimeoutForLaunch()


def fnIncrementWebSocketCount(app):
    """Increment the live-WebSocket presence counter on the app state."""
    iCurrent = getattr(app.state, "iActiveWebSockets", 0)
    app.state.iActiveWebSockets = iCurrent + 1


def fnDecrementWebSocketCount(app):
    """Decrement the live-WebSocket presence counter, floored at zero."""
    iCurrent = getattr(app.state, "iActiveWebSockets", 0)
    app.state.iActiveWebSockets = max(0, iCurrent - 1)


def _flistHeldContainerIds(app, dictCtx):
    """Resolve owned container names to running container ids via Docker.

    Owned names are the keys of ``dictContainerOwners`` (the single
    owner-of-record map keyed by project/container name); the
    running-container list maps each name to its id. A Docker failure
    propagates so the caller can fail safe (treat as busy).
    """
    from vaibify.config.registryManager import fbIsHostProject
    dictContainerOwners = getattr(app.state, "dictContainerOwners", {})
    # Host projects are answered by the host busy oracle, never by
    # Docker; leaving them in the held set would force a daemon query
    # (fail-safe busy on error) for a hub that holds no container.
    setHeldNames = {
        sName for sName in dictContainerOwners
        if not fbIsHostProject(sName)
    }
    if not setHeldNames:
        return []
    connectionDocker = dictCtx.get("docker")
    listContainers = connectionDocker.flistGetRunningContainers()
    return [
        dictRow.get("sContainerId", "")
        for dictRow in listContainers
        if dictRow.get("sName", "") in setHeldNames
    ]


def _fbAnyContainerRunning(
    dictCtx, listContainerIds, bCountUnreadable=True,
):
    """Return True if any container id reports a running pipeline."""
    from .pipelineState import fbContainerHasLiveRun
    for sContainerId in listContainerIds:
        if sContainerId and fbContainerHasLiveRun(
            dictCtx, sContainerId, bCountUnreadable=bCountUnreadable,
        ):
            return True
    return False


def _flistBusyCandidateIds(app, dictCtx):
    """Return the container ids whose run should veto idle self-exit.

    Both hub and viewer record their containers in the single
    ``dictContainerOwners`` map. A hub keys it by project name and
    resolves each name to a running container id via Docker; the
    single-container viewer keys it by the served container id directly,
    so a hub is distinguished by the presence of ``iHubPort`` on the app
    state. Reading the one owner map (never a deleted allow-set) is what
    keeps a hub mid-pipeline from self-SIGTERMing.
    """
    dictContainerOwners = getattr(app.state, "dictContainerOwners", {})
    if not dictContainerOwners:
        return []
    if getattr(app.state, "iHubPort", None) is not None:
        return _flistHeldContainerIds(app, dictCtx)
    return list(dictContainerOwners.keys())


def _fbAnyHeldHostProjectBusy(app):
    """Return True while any held HOST project has a live run.

    Host names never appear in Docker's running-container list, so the
    id-resolving candidate walk below is structurally blind to them; a
    watchdog reading only that walk would self-SIGTERM a hub mid
    host-run. Host truth comes from the host busy oracle instead.
    """
    from vaibify.config.registryManager import fbIsHostProject
    from .hostBusyOracle import fbHostProjectHasLiveRun
    dictContainerOwners = getattr(app.state, "dictContainerOwners", {})
    return any(
        fbIsHostProject(sName)
        and fbHostProjectHasLiveRun(app.state, sName)
        for sName in dictContainerOwners
    )


def _fbAnyHeldContainerBusy(app, dictCtx, bCountUnreadable=True):
    """Return True if any held or served resource has a pipeline mid-run.

    Covers the hub (containers it locks, host projects it holds) and
    the viewer (containers it serves). Fail-safe: any Docker error
    while listing or probing is treated as busy so the watchdog never
    retires a session whose container is only briefly unreachable.
    ``bCountUnreadable`` is explained at
    ``pipelineState.fbContainerHasLiveRun``.
    """
    try:
        if _fbAnyHeldHostProjectBusy(app):
            return True
        listIds = _flistBusyCandidateIds(app, dictCtx)
        if not listIds:
            return False
        return _fbAnyContainerRunning(dictCtx, listIds, bCountUnreadable)
    except Exception:
        return True


def _fbHubShouldSelfExit(app, dictCtx, fTimeout):
    """Return True only when no tab is connected, nothing is mid-run,
    and the HTTP-activity clock has been idle at least ``fTimeout``.

    A ``None`` or infinite ``fTimeout`` is the never/disabled case: the
    hub self-retires on no idle span, so the decision is False outright.
    """
    if fTimeout is None or math.isinf(fTimeout):
        return False
    if getattr(app.state, "iActiveWebSockets", 0) > 0:
        return False
    if flistHubBusyReasons(app, dictCtx):
        return False
    fLast = getattr(
        app.state, "fLastActivityMonotonic", time.monotonic(),
    )
    if (time.monotonic() - fLast) < fTimeout:
        return False
    # Asked last, so an idle hub pays for the second read only when it is
    # about to exit: a Quit goes ahead over an unreadable run state.
    return not _fbAnyHeldContainerBusy(app, dictCtx)


def flistHubBusyReasons(app, dictCtx):
    """Return, in a researcher's words, every piece of work this hub holds.

    The one predicate both the idle watchdog and Quit ask: an empty list
    means this hub may stop without cutting anything off. A live
    WebSocket is NOT a reason here -- it is a watchdog-only veto, since
    a researcher who clicks Quit is the open tab.

    Each kind below is invisible to the others by construction. The
    council polls over HTTP rather than holding a socket, and keeps its
    runners out of ``dictContainerOwners`` (design section 21). A
    reproduction holds no container either -- its shadow is created and
    destroyed inside the worker -- and a run that outlives its tab is
    the normal case. A LIVE containerization holds a download that must
    outlive the browser; one waiting for a decision is not counted, since
    stopping only leaves it interrupted and resumable. A rename is a
    hub-owned transaction on the same terms, a copy that must outlive the
    tab. And every
    in-flight carrier mutation and live durable task is named by kind
    and container, so a Quit that waits for one can say which.
    """
    from . import agentCouncilRegistry
    from . import commitCarrier
    from . import conversionLifecycle
    from . import environmentRename
    from . import reproductionProgress
    listReasons = []
    if agentCouncilRegistry.fbHubHasLiveCouncilWork(app):
        listReasons.append("an Agent Council is working")
    if reproductionProgress.fbHubHoldsLiveReproduction():
        listReasons.append("a reproduction of a published project is running")
    if conversionLifecycle.fbHubHoldsLiveConversion():
        listReasons.append("a project is being containerized")
    if environmentRename.fbHubHoldsLiveRename():
        listReasons.append("an environment is being renamed")
    if _fbAnyHeldContainerBusy(app, dictCtx, bCountUnreadable=False):
        listReasons.append("a pipeline is running in an open project")
    for dictLive in commitCarrier.flistDescribeEveryLiveMutation(app.state):
        listReasons.append(
            f"{dictLive['sDescription']} in '{dictLive['sContainerName']}'"
        )
    return listReasons


def fiCountInFlightCarrierWork(app):
    """Return how many carrier mutations and durable tasks are live now."""
    from . import commitCarrier
    return len(commitCarrier.flistDescribeEveryLiveMutation(app.state))


def fnSignalHubToShutDown():
    """SIGTERM this process, so uvicorn runs every shutdown hook.

    The idle watchdog and Quit both end the hub this way rather than
    tearing it down directly: the graceful-shutdown hooks are what
    release the container locks and the session slot, and terminate the
    hub's spawned children.
    """
    os.kill(os.getpid(), signal.SIGTERM)


def _fnPruneSpawnedChildrenForApp(app):
    """Drop exited spawn children so the list can't grow between spawns."""
    listChildren = getattr(app.state, "listSpawnedChildren", None)
    if not listChildren:
        return
    from .routes.sessionRoutes import _fnPruneDeadChildren
    _fnPruneDeadChildren(listChildren)


def _fbOwnedNamePipelineRunning(app, dictCtx, sName):
    """Return True when an owned resource's pipeline is mid-run.

    Used by the ownership reaper's busy veto so a claimed-but-disconnected
    owner is never released while its run is still live. A host project
    is asked through the host busy oracle — its truth is never in
    Docker. A Docker failure fails safe to busy (``True``) so a
    transient outage never evicts an owner whose pipeline cannot be
    confirmed idle.
    """
    try:
        from vaibify.config.registryManager import fbIsHostProject
        if fbIsHostProject(sName):
            from .hostBusyOracle import fbHostProjectHasLiveRun
            return fbHostProjectHasLiveRun(app.state, sName)
        return _fbAnyContainerRunning(
            dictCtx, _flistRunningIdsForName(dictCtx, sName),
        )
    except Exception:
        return True


def _flistRunningIdsForName(dictCtx, sName):
    """Return the running container ids matching a single owned name."""
    connectionDocker = dictCtx.get("docker")
    listContainers = connectionDocker.flistGetRunningContainers()
    return [
        dictRow.get("sContainerId", "")
        for dictRow in listContainers
        if dictRow.get("sName", "") == sName
    ]


def _fdictSnapshotPipelineRunningByOwnedName(app, dictCtx):
    """Ask, for every owner record, whether its pipeline is mid-run.

    The answer needs container round trips, so the watchdog runs this
    on a worker thread and hands the result to the reaper, which stays
    on the event loop with the owner map. A name absent from the
    snapshot (claimed after it was taken) reads as busy there.
    """
    if not getattr(app.state, "bReapOwnerships", False):
        return {}
    dictContainerOwners = getattr(app.state, "dictContainerOwners", {})
    return {
        sName: _fbOwnedNamePipelineRunning(app, dictCtx, sName)
        for sName in list(dictContainerOwners.keys())
    }


def _fnReapIdleOwnershipsForApp(
    app, dictCtx, dictPipelineRunningByName=None,
):
    """Release every idle, past-grace owner record that holds no live run.

    ``dictPipelineRunningByName`` is the watchdog's pre-fetched answer
    (:func:`_fdictSnapshotPipelineRunningByOwnedName`); without it the
    pipeline probe runs here, as direct callers expect.

    Only hubs enable this (``bReapOwnerships``); the single-container
    viewer's served record carries no host flock and dies with the
    process, so it is never force-released here. A container with a
    live commit-guard supervisor or durable task is likewise vetoed
    (design §8, case 32): the supervisor is the single releasing
    party, so the reaper may never free a record whose guarded worker
    can still commit.

    Terminal executions gate reaping the same way (design §7, case
    44): a reap-eligible owner's live terminal records are first
    terminated-and-proven (or retained-and-quarantined) — a terminal
    exec that outlived its socket is not a dead terminal — and any
    record still live afterwards vetoes the reap outright.

    An ORPHANED_SESSION record is additionally vetoed while ANY of its
    journaled operation records is unsettled (design §7): the drain
    above may settle its terminals within this same pass, but a record
    it quarantined — or any other unsettled operation — retains the
    orphaned ownership until ``vaibify reconcile`` proves it, so the
    flock is never freed over work whose fate is unproven.
    """
    if not getattr(app.state, "bReapOwnerships", False):
        return
    from . import commitCarrier
    from . import terminalContainment
    dictContainerOwners = getattr(app.state, "dictContainerOwners", {})

    def fbPipelineRunning(sName):
        if dictPipelineRunningByName is None:
            return _fbOwnedNamePipelineRunning(app, dictCtx, sName)
        return dictPipelineRunningByName.get(sName, True)

    def fbGuardedWorkLive(sName):
        return (
            commitCarrier.fbContainerHasLiveMutationWork(app.state, sName)
            or fbPipelineRunning(sName)
        )

    def fbReapIsVetoed(sName):
        """Every reason this record must survive the pass, work or not.

        Presence sits beside the work vetoes rather than inside them
        because it is not work: it says the researcher who claimed this
        is still at the keyboard, waiting on the very screen the claim
        put in front of them.
        """
        return (
            fbGuardedWorkLive(sName)
            or _fbOwningBrowserStillAttends(app, dictContainerOwners, sName)
        )

    _fnDrainTerminalsOfReapableOwners(
        app, dictContainerOwners, fbReapIsVetoed,
    )
    containerOwnership.flistReapIdleOwnerships(
        dictContainerOwners,
        lambda sName: (
            fbReapIsVetoed(sName)
            or terminalContainment.fbContainerHasLiveTerminalRecords(
                app.state, sName,
            )
            or _fbOrphanedOwnerJournalUnsettled(dictContainerOwners, sName)
        ),
        dictSessionOwner=getattr(app.state, "dictSessionOwner", None),
    )



def _fbIdleReapIsVetoed(app, dictCtx, sName, dictPipelineRunning):
    from . import commitCarrier
    return (
        dictPipelineRunning.get(sName, True)
        or commitCarrier.fbContainerHasLiveMutationWork(app.state, sName)
        or _fbOwningBrowserStillAttends(
            app, getattr(app.state, "dictContainerOwners", {}), sName,
        )
    )


def _fnCommitPreparedIdleReap(app, dictCtx, sName, recordExpected, iGeneration, dictPipelineRunning):
    from . import terminalContainment
    dictOwners = getattr(app.state, "dictContainerOwners", {})
    recordCurrent = dictOwners.get(sName)
    if recordCurrent is not recordExpected or recordCurrent.iOwnerGeneration != iGeneration:
        return
    containerOwnership.flistReapIdleOwnerships(
        dictOwners,
        lambda sCandidate: (
            sCandidate != sName
            or _fbIdleReapIsVetoed(app, dictCtx, sName, dictPipelineRunning)
            or terminalContainment.fbContainerHasLiveTerminalRecords(app.state, sName)
        ),
        dictSessionOwner=getattr(app.state, "dictSessionOwner", None),
    )


async def _fnReapIdleOwnershipsWithoutBlocking(app, dictCtx, dictPipelineRunning, dictOwnerSnapshot):
    from vaibify.config import operationJournal
    from . import terminalContainment
    if not getattr(app.state, "bReapOwnerships", False):
        return
    for sName, (recordExpected, iGeneration) in dictOwnerSnapshot.items():
        try:
            dictOwners = getattr(app.state, "dictContainerOwners", {})
            recordCurrent = dictOwners.get(sName)
            if recordCurrent is not recordExpected or recordCurrent.iOwnerGeneration != iGeneration:
                continue
            if not containerOwnership.fbOwnerIsReapable(recordCurrent) or _fbIdleReapIsVetoed(app, dictCtx, sName, dictPipelineRunning):
                continue
            if terminalContainment.fbContainerHasLiveTerminalRecords(app.state, sName):
                await fgenericAwaitJournalIo(
                    terminalContainment.fdictDrainTerminalRecordsForContainer, app.state, sName,
                )
            recordCurrent = getattr(app.state, "dictContainerOwners", {}).get(sName)
            if recordCurrent is not recordExpected or recordCurrent.iOwnerGeneration != iGeneration:
                continue
            if _fbIdleReapIsVetoed(app, dictCtx, sName, dictPipelineRunning):
                continue
            if recordCurrent.sState == containerOwnership.S_OWNER_STATE_ORPHANED_SESSION:
                dictOutcomeRead, sSnapshotSha256 = await fgenericAwaitJournalIo(
                    operationJournal.ftReadJournalSnapshot, sName,
                )
                if dictOutcomeRead["sReadState"] not in ("absent", "valid") or dictOutcomeRead["dictOperations"]:
                    continue
                with operationJournal.fcontextHoldJournalSnapshot(sName, sSnapshotSha256) as bCurrent:
                    if bCurrent:
                        _fnCommitPreparedIdleReap(app, dictCtx, sName, recordExpected, iGeneration, dictPipelineRunning)
            else:
                _fnCommitPreparedIdleReap(app, dictCtx, sName, recordExpected, iGeneration, dictPipelineRunning)
        except operationJournal.OperationJournalBackendError:
            logger.warning(
                "Could not inspect the journal for owner %r; retaining ownership",
                sName, exc_info=True,
            )


def _fnSweepSleepPreventionForApp(app, dictCtx):
    """Re-decide every work-lane keep-alive from evidence, after the reap.

    Placed immediately after the reaper so a record dropped on this
    tick is re-examined as WORK on the same tick: the reap stops the
    session-lane keep-alive, and this pass puts a work-lane one back
    when the daemon still reports a running exec. Only hubs sweep
    (``bReapOwnerships``); the single-container viewer holds no host
    registry to sweep. A failure is logged and the loop continues —
    sleep prevention must never be the thing that kills the watchdog.
    """
    if not getattr(app.state, "bReapOwnerships", False):
        return
    from . import sleepPrevention
    try:
        sleepPrevention.fnSweepWorkLaneKeepAlives(app.state, dictCtx)
    except Exception:
        logger.warning("Sleep-prevention sweep failed", exc_info=True)


def _fbOwningBrowserStillAttends(app, dictContainerOwners, sName):
    """Veto the reap of a socketless claim whose browser is still here.

    The window between a claim and its first socket is the one stretch
    where nothing stamps the record's liveness, and it is exactly where
    the product asks a researcher to wait — on container readiness, or
    on the host-mode disclosure. The predicate lives in
    ``sessionLifecycle``, which owns the browser-session clocks; this
    is only the reaper's call into it.
    """
    from . import sessionLifecycle
    recordOwner = dictContainerOwners.get(sName)
    if recordOwner is None:
        return False
    return sessionLifecycle.fbOwningBrowserIsPresentBeforeFirstSocket(
        app.state, recordOwner,
    )


def _fbOrphanedOwnerJournalUnsettled(dictContainerOwners, sName):
    """Veto an ORPHANED record's reap while its journal is unsettled.

    Design §7: ORPHANED→RELEASED requires EVERY journaled operation
    record settled, and a journal that cannot be read as valid counts
    as unsettled (fail closed). ACTIVE records keep today's idle-grace
    reap: their in-process work is already vetoed through the live
    supervisor, durable-task, and terminal checks, and the write-ahead
    journal still blocks the NEXT claim at flock acquisition.
    """
    recordOwner = dictContainerOwners.get(sName)
    if recordOwner is None or recordOwner.sState != (
        containerOwnership.S_OWNER_STATE_ORPHANED_SESSION
    ):
        return False
    from vaibify.config import operationJournal
    try:
        dictOutcomeRead = operationJournal.fdictReadJournalOutcome(sName)
    except operationJournal.OperationJournalBackendError:
        logger.warning("Could not inspect the journal for owner %r; retaining ownership",
                       sName, exc_info=True)
        return True
    if dictOutcomeRead["sReadState"] not in ("absent", "valid"):
        return True
    return bool(dictOutcomeRead["dictOperations"])


def _fnDrainTerminalsOfReapableOwners(
    app, dictContainerOwners, fbReapIsVetoed,
):
    """Terminate-and-prove the terminals of every reap-eligible owner.

    Runs only for records the reaper would otherwise release (idle
    past grace, no guarded work), so a live session's open terminal is
    never touched. After the drain each of those records is settled or
    quarantined; anything still live vetoes the reap in the caller.
    """
    from vaibify.config import operationJournal
    from . import terminalContainment
    for sName in list(dictContainerOwners.keys()):
        recordOwner = dictContainerOwners.get(sName)
        if recordOwner is None:
            continue
        if not terminalContainment.fbContainerHasLiveTerminalRecords(
            app.state, sName,
        ):
            continue
        if not containerOwnership.fbOwnerIsReapable(recordOwner):
            continue
        if fbReapIsVetoed(sName):
            continue
        try:
            terminalContainment.fdictDrainTerminalRecordsForContainer(
                app.state, sName,
            )
        except operationJournal.OperationJournalBackendError:
            logger.warning("Could not drain terminals for owner %r; retaining ownership",
                           sName, exc_info=True)


def _ffCurrentIdleTimeout(app, fFallback):
    """Return the timeout the watchdog must honour on this tick.

    Read live from ``app.state.fIdleTimeoutSeconds`` so a Settings change
    takes effect on the next tick without relaunching the hub. Falls back
    to the value captured at registration when the attribute is absent
    (e.g. a fake app in a unit test that drives the loop directly).
    """
    return getattr(app.state, "fIdleTimeoutSeconds", fFallback)


async def _fnIdleShutdownWatchdogLoop(app, dictCtx, fInterval, fTimeout):
    """Self-SIGTERM once the hub is idle past the live timeout; else poll on.

    The timeout is re-read from ``app.state`` every tick
    (``_ffCurrentIdleTimeout``) so a Settings change applies without a
    relaunch; ``fTimeout`` is the registration-time fallback. SIGTERM
    (not a direct teardown) lets uvicorn run the existing graceful-shutdown
    hooks that release container locks and the session slot. Exits cleanly
    on ``CancelledError`` at shutdown.
    """
    while True:
        try:
            await asyncio.sleep(fInterval)
            dictOwnerSnapshot = {
                sName: (recordOwner, recordOwner.iOwnerGeneration)
                for sName, recordOwner in getattr(app.state, "dictContainerOwners", {}).items()
            }
            dictPipelineRunning = await fgenericAwaitJournalIo(
                _fdictSnapshotPipelineRunningByOwnedName, app, dictCtx,
            )
            _fnPruneSpawnedChildrenForApp(app)
            await _fnReapIdleOwnershipsWithoutBlocking(
                app, dictCtx, dictPipelineRunning, dictOwnerSnapshot,
            )
            await asyncio.to_thread(
                _fnSweepSleepPreventionForApp, app, dictCtx,
            )
            from . import pipelineServer
            fLiveTimeout = _ffCurrentIdleTimeout(app, fTimeout)
            if await asyncio.to_thread(
                pipelineServer._fbHubShouldSelfExit,
                app, dictCtx, fLiveTimeout,
            ):
                logger.warning(
                    "Hub idle for longer than its %s s timeout with no "
                    "browser, running work, or council; exiting",
                    fLiveTimeout,
                )
                fnSignalHubToShutDown()
                return
        except asyncio.CancelledError:
            return
        except Exception:
            logger.warning(
                "Idle-shutdown watchdog iteration failed", exc_info=True,
            )


def _fnRegisterIdleShutdownWatchdog(app, dictCtx, fInterval=None):
    """Install the idle self-shutdown watchdog on the lifespan.

    Mirrors ``_fnRegisterPeriodicContainerSweep``: starts an asyncio
    task at startup and cancels it cleanly at shutdown. The effective
    timeout is resolved at startup and published on
    ``app.state.fIdleTimeoutSeconds`` so the loop and the Settings route
    share one live source; a Settings change updates that attribute and
    the loop reads it on its next tick (no relaunch).
    """
    fIntervalEffective = (
        fInterval if fInterval is not None
        else F_HUB_WATCHDOG_INTERVAL_SECONDS
    )

    async def fnStartWatchdog(app):
        app.state.fLastActivityMonotonic = time.monotonic()
        fTimeout = _ffResolveIdleTimeoutSeconds()
        app.state.fIdleTimeoutSeconds = fTimeout
        app.state.taskIdleWatchdog = asyncio.create_task(
            _fnIdleShutdownWatchdogLoop(
                app, dictCtx, fIntervalEffective, fTimeout,
            ),
            name="vaibify-idle-watchdog",
        )

    async def fnStopWatchdog(app):
        await fnCancelBackgroundTask(app, "taskIdleWatchdog")

    fnRegisterLifespanTask(app, fnStartWatchdog, fnStopWatchdog)


async def _fnSessionLifecycleEvaluatorLoop(app, fInterval):
    """Run the session-lifecycle evaluator forever on its own cadence.

    Exits cleanly on ``CancelledError`` (lifespan shutdown). Any other
    exception is logged and the loop continues: one failed pass must
    never leave the hub with no orphan trigger and no session expiry
    for the rest of the process lifetime.
    """
    from . import sessionLifecycle
    while True:
        try:
            await asyncio.sleep(fInterval)
            await sessionLifecycle.fnEvaluateSessionLifecycle(app.state)
        except asyncio.CancelledError:
            return
        except Exception:
            logger.warning(
                "Session-lifecycle evaluator iteration failed",
                exc_info=True,
            )


def _fnRegisterSessionLifecycleEvaluator(app, fInterval=None):
    """Install the session-lifecycle evaluator on the lifespan.

    A SEPARATE loop from the 60 s idle watchdog, on the design §11
    cadence (``F_LIFECYCLE_EVALUATOR_CADENCE_SECONDS``, ~5 s), because
    the watchdog's period is coarser than the reconnect window it would
    be policing: a 15 s window evaluated once a minute behaves as a
    60 s window.

    Worst-case detection latency: a condition that becomes true one
    instant after a tick starts is committed on the NEXT tick, so the
    lag between a condition holding and its commit is at most one
    cadence plus one pass's duration. End to end that makes the worst
    case ``F_RECONNECT_WINDOW_SECONDS`` + ~5 s from the last socket
    close to the orphan commit, and ``F_SLIDING_IDLE_SECONDS`` + ~5 s
    from the last request to a session's expiry.

    The task is cancelled by the lifespan's shutdown hooks like the
    sweep and the watchdog. It is registered here, alongside them and
    before the thread-pool executor, so the design §8 ordered shutdown
    — close admissions, drain the guarded workers, stop keep-alive,
    release the flocks — is untouched; a pass that lands during that
    sequence can only orphan (which retains the flock and the work) or
    revoke a credential, never release a record.
    """
    from . import sessionLifecycle
    fIntervalEffective = (
        fInterval if fInterval is not None
        else sessionLifecycle.F_LIFECYCLE_EVALUATOR_CADENCE_SECONDS
    )

    async def fnStartEvaluator(app):
        app.state.taskSessionLifecycleEvaluator = asyncio.create_task(
            _fnSessionLifecycleEvaluatorLoop(app, fIntervalEffective),
            name="vaibify-session-lifecycle",
        )

    async def fnStopEvaluator(app):
        await fnCancelBackgroundTask(app, "taskSessionLifecycleEvaluator")

    fnRegisterLifespanTask(app, fnStartEvaluator, fnStopEvaluator)
