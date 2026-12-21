"""CLI subcommand: vaibify start."""

import json
import os
import re
import subprocess
import sys
import threading
import time

import click

from .configLoader import (
    fconfigResolveProject, fsDockerDir, fsResolveProjectConfigPath,
)
from .imageTrustPrompt import fnConfirmImageTrustOrExit
from .reachApprovalPrompt import fnConfirmReachOrExit
from .portAllocator import (
    PortInUseError, fiResolveProjectPort,
)
from .preflightChecks import fpreflightColimaVersion, fpreflightDaemon
from .preflightResult import PreflightResult, fnPrintPreflightReport


def _fnStartContainer(config, sDockerDir, sCommand):
    """Start the container via the Docker container manager.

    Uses lazy import so the CLI remains usable without Docker installed.
    """
    try:
        from vaibify.docker.containerManager import (
            fnStartContainer,
        )
    except ImportError:
        click.echo(
            "Error: the docker Python package is missing. It installs "
            "with vaibify itself, so this vaibify installation is "
            "broken. Repair it with: pip install --force-reinstall vaibify"
        )
        sys.exit(1)
    saCommand = [sCommand] if sCommand else None
    try:
        fnStartContainer(config, sDockerDir, saCommand=saCommand)
    except RuntimeError as error:
        _fnHandleDockerRuntimeError(error, config.sProjectName)


def _fnStartContainerDetached(config, sDockerDir):
    """Start the container in the background and print its identity.

    The interactive path allocates a TTY (``--rm -it``), which fails on
    a CI runner and blocks the shell everywhere else. The container
    manager has always been able to start detached — this exposes it.
    """
    try:
        from vaibify.docker.containerManager import (
            fsStartContainerDetached,
        )
    except ImportError:
        click.echo(
            "Error: the docker Python package is missing. It installs "
            "with vaibify itself, so this vaibify installation is "
            "broken. Repair it with: pip install --force-reinstall vaibify"
        )
        sys.exit(1)
    try:
        sContainerId = fsStartContainerDetached(config, sDockerDir)
    except RuntimeError as error:
        _fnHandleDockerRuntimeError(error, config.sProjectName)
        return
    click.echo(
        f"Started {config.sProjectName} detached ({sContainerId[:12]})."
    )


# How long the interactive start waits to see its container running
# before it lets the lifecycle lock go anyway. Generous: the image is
# already local (pre-flight checked it), so this bounds only Docker
# creating and starting one container.
F_INTERACTIVE_START_LOCK_SECONDS = 300.0
F_RUNNING_POLL_SECONDS = 0.5


def fdictTakeLifecycleLockOrExit(sProjectName, sOperation):
    """Take the name's lifecycle lock for a CLI command, or exit 1.

    Returns a holder dictionary for ``fnReleaseHeldLifecycleLock``,
    which may be called from more than one thread and releases once.
    """
    from vaibify.config.containerLock import (
        LifecycleLockedError, ffileTakeLifecycleLock,
    )
    try:
        fileHandle = ffileTakeLifecycleLock(sProjectName, sOperation)
    except LifecycleLockedError as error:
        click.echo(f"Error: {error}", err=True)
        sys.exit(1)
    return {"fileHandle": fileHandle, "lockRelease": threading.Lock()}


def fnReleaseHeldLifecycleLock(dictHeld):
    """Release a lock taken by ``fdictTakeLifecycleLockOrExit`` once."""
    from vaibify.config.containerLock import fnReleaseLifecycleLock
    with dictHeld["lockRelease"]:
        fileHandle = dictHeld.pop("fileHandle", None)
        if fileHandle is not None:
            fnReleaseLifecycleLock(fileHandle)


def _fnReleaseOnceRunning(sProjectName, dictHeld):
    """Release the lifecycle lock as soon as the container is running.

    The interactive start attaches a terminal and blocks until the
    container exits, but the lock covers only creating and starting
    it: held for the whole session, it would refuse the ``vaibify
    stop`` a researcher runs from another terminal.
    """
    from vaibify.docker.containerManager import fbContainerIsRunning
    fDeadline = time.monotonic() + F_INTERACTIVE_START_LOCK_SECONDS
    while "fileHandle" in dictHeld and time.monotonic() < fDeadline:
        if fbContainerIsRunning(sProjectName):
            break
        time.sleep(F_RUNNING_POLL_SECONDS)
    fnReleaseHeldLifecycleLock(dictHeld)


def _fnRefuseWhileRenamePendingOrExit(sProjectName):
    """Exit 1 while a rename that names this environment has not finished."""
    from vaibify.gui.environmentRename import (
        RenameRefusedError, fnRefuseWhileRenamePending,
    )
    try:
        fnRefuseWhileRenamePending(sProjectName)
    except RenameRefusedError as error:
        click.echo(f"Error: {error}", err=True)
        sys.exit(1)


def _fnLaunchUnderLifecycleLock(config, sDockerDir, bDetach, sCommand):
    """Clear a stale container and start a new one, holding the name.

    Holding the lifecycle lock across the clear, the create and the
    start is what keeps a rename, a destroy or a GUI start of the same
    name from landing between them.
    """
    dictHeld = fdictTakeLifecycleLockOrExit(config.sProjectName, "started")
    try:
        _fnRefuseWhileRenamePendingOrExit(config.sProjectName)
        fnClearStoppedContainerBeforeLaunch(config)
        click.echo(f"Starting container {config.sProjectName} ...")
        if bDetach:
            _fnStartContainerDetached(config, sDockerDir)
            return
        threading.Thread(
            target=_fnReleaseOnceRunning,
            args=(config.sProjectName, dictHeld), daemon=True,
        ).start()
        _fnStartContainer(config, sDockerDir, sCommand)
    finally:
        fnReleaseHeldLifecycleLock(dictHeld)


def _fnRejectCommandWithDetach(sCommand):
    """Exit when a command is passed to a detached start.

    A detached container runs ``sleep infinity`` so the researcher can
    exec into it; honouring a command would mean the container exits as
    soon as the command finishes. Refusing beats silently dropping it.
    """
    if sCommand is None:
        return
    click.echo(
        "Error: --detach starts an idle container; a COMMAND cannot "
        "run in it. Start detached, then: vaibify connect",
        err=True,
    )
    sys.exit(2)


def _fnHandleDockerRuntimeError(error, sProjectName):
    """Print a friendly message for known Docker exit scenarios."""
    sMessage = str(error)
    if "exit 137" in sMessage:
        click.echo(
            f"\nContainer '{sProjectName}' was stopped externally "
            f"(SIGKILL). This is normal when stopping the "
            f"container from another terminal or the GUI."
        )
        sys.exit(0)
    if "exit 130" in sMessage or "exit 143" in sMessage:
        click.echo(
            f"\nContainer '{sProjectName}' exited cleanly."
        )
        sys.exit(0)
    click.echo(f"Error: {sMessage}", err=True)
    sys.exit(1)


def _ffileAcquireProjectLockOrExit(sProjectName, iPort):
    """Acquire the per-container lock or exit with a clear message."""
    from vaibify.config.containerLock import (
        ContainerCoordinationError, ContainerLockedError, ffileAcquireContainerLock,
    )
    try:
        return ffileAcquireContainerLock(sProjectName, iPort)
    except ContainerCoordinationError as error:
        click.echo(f"Refused: {error}", err=True)
        sys.exit(1)
    except ContainerLockedError as error:
        click.echo(
            f"Error: {error}\n"
            f"Stop the other vaibify session or pass a different "
            f"--project.",
            err=True,
        )
        sys.exit(1)


def _ffileAcquireGuiSessionSlotOrExit(iPort):
    """Acquire a session slot for the workflow viewer or exit nonzero."""
    from vaibify.config.sessionRegistry import (
        SessionLimitExceededError, ffileAcquireSessionSlot,
    )
    try:
        return ffileAcquireSessionSlot("viewer", iPort)
    except SessionLimitExceededError as error:
        click.echo(f"Error: {error}", err=True)
        sys.exit(1)


def _fiResolveLaunchPortOrExit(config, iExplicitPort, sConfigPath):
    """Resolve the launch port, exiting with a redacted error on conflict."""
    from vaibify.config.projectConfig import fnSaveToFile
    from vaibify.config.containerLock import ContainerCoordinationError
    try:
        return fiResolveProjectPort(
            config, iExplicitPort, sConfigPath,
            fdictSaveConfig=fnSaveToFile,
        )
    except ContainerCoordinationError as error:
        click.echo(f"Refused: {error}", err=True)
        sys.exit(1)
    except PortInUseError as errorPort:
        click.echo(f"Error: {errorPort}", err=True)
        sys.exit(1)


def _fnServeGuiUnderLock(config, iPort):
    """Bind the GUI app to iPort while holding the container lock."""
    from vaibify.gui.pipelineServer import fappCreateApplication
    from vaibify.config.containerLock import fnReleaseContainerLock
    from .serverLaunch import fnRunServer
    fileHandleLock = _ffileAcquireProjectLockOrExit(
        config.sProjectName, iPort,
    )
    try:
        app = fappCreateApplication(
            sWorkspaceRoot=config.sWorkspaceRoot, iExpectedPort=iPort,
        )
        fnRunServer(app, iPort)
    finally:
        fnReleaseContainerLock(fileHandleLock)


def fnLaunchGui(config, iExplicitPort, sConfigPath=None):
    """Launch the workflow viewer GUI bound to the given port."""
    from vaibify.config.sessionRegistry import fnReleaseSessionSlot
    click.echo("Launching workflow viewer ...")
    iPort = _fiResolveLaunchPortOrExit(config, iExplicitPort, sConfigPath)
    fileHandleSession = _ffileAcquireGuiSessionSlotOrExit(iPort)
    try:
        _fnServeGuiUnderLock(config, iPort)
    finally:
        fnReleaseSessionSlot(fileHandleSession)


def _fpreflightImage(config):
    """Pre-flight: project image built locally."""
    from vaibify.docker import fbImageExists
    sTag = f"{config.sProjectName}:latest"
    if fbImageExists(sTag):
        return PreflightResult(
            sName="image", sLevel="ok",
            sMessage=f"Image {sTag} present",
        )
    return PreflightResult(
        sName="image", sLevel="fail",
        sMessage=f"Image {sTag} not found",
        sRemediation="Run 'vaibify build' first.",
    )


def _flistPreflightPorts(config):
    """Pre-flight every host port forwarding entry; return all results."""
    from vaibify.docker import fbForwardedHostPortFree
    listResults = []
    for dictPort in getattr(config, "listPorts", []) or []:
        iHost = int(dictPort.get("host", dictPort.get("container")))
        listResults.append(
            _fpreflightSinglePort(iHost, fbForwardedHostPortFree),
        )
    return listResults


def _fpreflightSinglePort(iHost, fbCheck):
    """Build one PreflightResult for the given host port."""
    if fbCheck(iHost):
        return PreflightResult(
            sName=f"port-{iHost}", sLevel="ok",
            sMessage=f"Host port {iHost} free",
        )
    sRemediation = (
        f"Edit vaibify.yml's `ports:` section to choose a free "
        f"host port, or stop the conflicting process. Find the "
        f"process holding the port with: `lsof -i :{iHost}`"
    )
    return PreflightResult(
        sName=f"port-{iHost}", sLevel="fail",
        sMessage=f"Host port {iHost} already in use",
        sRemediation=sRemediation,
    )


def _fpreflightContainerName(config):
    """Pre-flight: OBSERVE whether the container name is already taken.

    Purely observational, on every path. It used to call
    ``fnRemoveStopped`` -- a ``docker rm`` -- so ``vaibify doctor``,
    the command a researcher runs to investigate a container that
    stopped unexpectedly, destroyed that container's writable layer
    and its ``HostConfig`` before anything could read them. The
    diagnostic deleted its own evidence, and the researcher had to
    reproduce the failure to look at it.

    ``vaibify start`` still clears a stale container; it does so in
    :func:`fnClearStoppedContainerBeforeLaunch`, AFTER pre-flight has
    passed, where the cleanup is part of the launch rather than part
    of the diagnosis.
    """
    from vaibify.docker.containerManager import fdictGetContainerStatus
    dictStatus = fdictGetContainerStatus(config.sProjectName)
    if not dictStatus["bExists"]:
        return PreflightResult(
            sName="container-name", sLevel="ok",
            sMessage=f"Container '{config.sProjectName}' name available",
        )
    if dictStatus["bRunning"]:
        return _fpreflightRunningContainer(config.sProjectName)
    return _fpreflightStaleContainer(
        config.sProjectName, dictStatus["sStatus"],
    )


def _fpreflightStaleContainer(sProjectName, sStatus):
    """Build a warn-level PreflightResult for a container in the way."""
    return PreflightResult(
        sName="container-name", sLevel="warn",
        sMessage=(
            f"Container '{sProjectName}' still exists from a prior "
            f"session and is {sStatus}."
        ),
        sRemediation=(
            "`vaibify start` removes it as part of the launch. Remove "
            "it yourself only if you do not want its writable layer."
        ),
        sCommand=f"docker rm {sProjectName}",
    )


def fnClearStoppedContainerBeforeLaunch(config):
    """Remove a stopped container of this name, just before launching.

    The deliberate half of the split described in
    :func:`_fpreflightContainerName`: a launch needs the name, so the
    stale container goes -- but only on the command that is about to
    create a new one, and only after pre-flight has already passed.
    """
    from vaibify.docker.containerManager import (
        fdictGetContainerStatus, fnRemoveStopped,
    )
    from vaibify.gui.containerMemorySampler import fdictReadExitedOomEvidence
    from vaibify.gui.containerMemoryWatch import fsDescribeExitedOomEvidence
    dictStatus = fdictGetContainerStatus(config.sProjectName)
    if not dictStatus["bExists"] or dictStatus["bRunning"]:
        return
    dictEvidence = fdictReadExitedOomEvidence(config.sProjectName)
    fnRemoveStopped(config.sProjectName)
    click.echo(
        f"Removed stopped container '{config.sProjectName}' "
        "from a prior session."
    )
    if dictEvidence["bOomKilled"]:
        click.echo(fsDescribeExitedOomEvidence(dictEvidence))


def _fpreflightRunningContainer(sProjectName):
    """Build a fail-level PreflightResult for an already-running container."""
    sRemediation = (
        "Use `vaibify stop` first, or attach with `vaibify connect`."
    )
    return PreflightResult(
        sName="container-name", sLevel="fail",
        sMessage=f"Container '{sProjectName}' is already running.",
        sRemediation=sRemediation,
    )


def _flistPreflightBindMounts(config):
    """Pre-flight every bind-mount source path; return all results."""
    listResults = []
    for dictMount in getattr(config, "listBindMounts", []) or []:
        listResults.append(_fpreflightSingleBindMount(dictMount))
    return listResults


def _fpreflightSingleBindMount(dictMount):
    """Build one PreflightResult for the given bind-mount entry."""
    sHostPath = dictMount.get("host", "")
    if sHostPath and os.path.exists(sHostPath):
        return PreflightResult(
            sName=f"bind-mount:{sHostPath}", sLevel="ok",
            sMessage=f"Bind-mount source {sHostPath} exists",
        )
    sRemediation = (
        "Edit vaibify.yml's `bindMounts` to remove or update this "
        "path, or create the path on the host."
    )
    return PreflightResult(
        sName=f"bind-mount:{sHostPath}", sLevel="fail",
        sMessage=f"Bind-mount source path missing: {sHostPath}",
        sRemediation=sRemediation,
    )


_RE_BIND_MOUNT_PATH_OK = re.compile(r"^[\w./~ -]+$", re.ASCII)


def _flistPreflightBindMountFormats(config):
    """Pre-flight every bind-mount source path's format; return all results."""
    listResults = []
    for dictMount in getattr(config, "listBindMounts", []) or []:
        resultPath = _fpreflightBindMountPathFormat(dictMount)
        if resultPath is not None:
            listResults.append(resultPath)
    return listResults


def _fpreflightBindMountPathFormat(dictMount):
    """Warn if dictMount["host"] has spaces or non-ASCII characters."""
    sHostPath = dictMount.get("host", "")
    if not sHostPath:
        return None
    if _RE_BIND_MOUNT_PATH_OK.match(sHostPath) and " " not in sHostPath:
        return None
    return _fpreflightBindMountFormatWarn(sHostPath)


def _fpreflightBindMountFormatWarn(sHostPath):
    """Build the warn-level PreflightResult for a flagged bind-mount path."""
    sRemediation = (
        "Colima usually handles spaces and non-ASCII characters, "
        "but if the mount appears empty inside the container "
        "consider renaming the host path."
    )
    return PreflightResult(
        sName=f"bind-mount-format:{sHostPath}", sLevel="warn",
        sMessage=(
            f"Bind-mount source path has spaces or non-ASCII "
            f"characters: {sHostPath}"
        ),
        sRemediation=sRemediation,
    )


_LIST_COLIMA_DEFAULT_SHARED_ROOTS = ("/Users", "/private/tmp")


def _flistColimaSharedRoots():
    """Return the list of host paths Colima is currently sharing.

    Falls back to a static default list (``$HOME``, ``/Users``,
    ``/private/tmp``) if ``colima list --json`` is unavailable or
    its output cannot be parsed; current Colima releases share these
    roots by default.
    """
    listParsed = _flistParseColimaSharedRoots()
    if listParsed:
        return listParsed
    return _flistColimaDefaultSharedRoots()


def _flistColimaDefaultSharedRoots():
    """Return the static default Colima shared-root list."""
    listRoots = [os.path.expanduser("~")]
    listRoots.extend(_LIST_COLIMA_DEFAULT_SHARED_ROOTS)
    return listRoots


def _flistParseColimaSharedRoots():
    """Try to parse ``colima list --json`` for the active VM's mounts."""
    try:
        processResult = subprocess.run(
            ["colima", "list", "--json"],
            capture_output=True, text=True, timeout=5, encoding="utf-8",
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return []
    if processResult.returncode != 0:
        return []
    return _flistParseColimaJsonMounts(processResult.stdout)


def _flistParseColimaJsonMounts(sStdout):
    """Extract mount-source paths from colima JSON output."""
    listRoots = []
    for sLine in (sStdout or "").splitlines():
        sLine = sLine.strip()
        if not sLine:
            continue
        try:
            dictRow = json.loads(sLine)
        except (ValueError, TypeError):
            continue
        listRoots.extend(_flistRootsFromColimaRow(dictRow))
    return listRoots


def _flistRootsFromColimaRow(dictRow):
    """Pull mount source paths out of one ``colima list --json`` row."""
    listRoots = []
    for dictMount in dictRow.get("mounts", []) or []:
        sLocation = dictMount.get("location", "")
        if sLocation:
            listRoots.append(sLocation)
    return listRoots


def _fbHostPathInsideRoots(sHostPath, listRoots):
    """Return True if sHostPath resolves under any path in listRoots."""
    sResolved = os.path.realpath(os.path.expanduser(sHostPath))
    for sRoot in listRoots:
        sResolvedRoot = os.path.realpath(os.path.expanduser(sRoot))
        if _fbPathStartsWith(sResolved, sResolvedRoot):
            return True
    return False


def _fbPathStartsWith(sPath, sPrefix):
    """True iff sPath equals sPrefix or is a descendant directory."""
    if sPath == sPrefix:
        return True
    sPrefixSlash = sPrefix.rstrip(os.sep) + os.sep
    return sPath.startswith(sPrefixSlash)


def _flistPreflightColimaSharedRoots(config):
    """Pre-flight: every bind-mount lives under a Colima shared root."""
    from vaibify.docker.dockerContext import fbColimaActive
    if not fbColimaActive():
        return []
    listRoots = _flistColimaSharedRoots()
    listResults = []
    for dictMount in getattr(config, "listBindMounts", []) or []:
        sHostPath = dictMount.get("host", "")
        if not sHostPath:
            continue
        if _fbHostPathInsideRoots(sHostPath, listRoots):
            continue
        listResults.append(_fpreflightColimaShareMissing(sHostPath))
    return listResults


def _fpreflightColimaShareMissing(sHostPath):
    """Build a fail-level PreflightResult for a path Colima is not sharing."""
    sRemediation = (
        f"Stop and restart Colima with "
        f"`colima start --mount '{sHostPath}:w'`."
    )
    return PreflightResult(
        sName=f"colima-share:{sHostPath}", sLevel="fail",
        sMessage=f"Colima isn't sharing '{sHostPath}'.",
        sRemediation=sRemediation,
    )


def flistPreflightSecrets(config):
    """Return one warn-level result per secret this host cannot resolve.

    WARN rather than FAIL, deliberately: an unresolvable secret no
    longer stops the start (ruled 2026-09-05), so failing here would
    contradict the behaviour a few lines later. What it must do is
    arrive BEFORE the start rather than as a puzzle hours after a
    wizard toggle, naming the secret, the cost and the remedy -- three
    methods have three remedies, and "a secret is unavailable" names
    none of them.
    """
    from vaibify.config.secretAvailability import (
        flistFindUnresolvableSecrets,
    )
    return [
        PreflightResult(
            sName="secret:" + (dictRecord["sName"] or "?"),
            sLevel="warn",
            sMessage=(
                f"secret '{dictRecord['sName']}' "
                f"({dictRecord['sMethod']}) cannot be resolved on this "
                f"host: {dictRecord['sReason']}; "
                f"{dictRecord['sCost']}"
            ),
            sRemediation=dictRecord["sRemedy"],
        )
        for dictRecord in flistFindUnresolvableSecrets(
            getattr(config, "listSecrets", []),
        )
    ]


def flistRunStartPreflight(config):
    """Run all pre-flight checks for `vaibify start`; return all results."""
    listResults = [fpreflightDaemon("start")]
    if listResults[0].sLevel == "fail":
        return listResults
    listResults.append(_fpreflightImage(config))
    listResults.extend(flistPreflightSecrets(config))
    listResults.extend(_flistPreflightResourceAdvisories(config))
    listResults.extend(_flistPreflightPorts(config))
    listResults.append(_fpreflightContainerName(config))
    listResults.extend(_flistPreflightBindMounts(config))
    listResults.extend(_flistPreflightBindMountFormats(config))
    listResults.extend(_flistPreflightColimaSharedRoots(config))
    resultColimaVersion = fpreflightColimaVersion()
    if resultColimaVersion is not None:
        listResults.append(resultColimaVersion)
    return listResults


def _flistPreflightResourceAdvisories(config):
    """Return the agent-memory advisories ``vaibify doctor`` also gives."""
    from .doctorHostChecks import flistPreflightResourceAdvisories
    return flistPreflightResourceAdvisories(config)


def _fnPrintWarningsIfAny(listResults):
    """Print only warn-level entries (passes are silent on the happy path)."""
    listWarnings = [r for r in listResults if r.sLevel == "warn"]
    if listWarnings:
        fnPrintPreflightReport(listWarnings)


def _fnEnforcePreflightOrExit(listResults):
    """Print and exit if any pre-flight result failed."""
    if any(r.sLevel == "fail" for r in listResults):
        fnPrintPreflightReport(listResults)
        sys.exit(1)


@click.command("start")
@click.option(
    "--gui",
    "bGui",
    is_flag=True,
    default=False,
    help="Also launch the workflow viewer GUI.",
)
@click.option(
    "--jupyter",
    "bJupyter",
    is_flag=True,
    default=False,
    help="Enable Jupyter overlay with port forwarding.",
)
@click.option(
    "--port", "iPort", default=None, type=int,
    help="Port for the workflow viewer GUI (default: 8050, "
    "auto-shifts upward if taken).",
)
@click.option(
    "--project", "-p", "sProjectName", default=None,
    help="Project name (omit if in a project directory "
    "or only one project exists).",
)
@click.option(
    "--detach", "-d", "bDetach", is_flag=True, default=False,
    help="Start in the background instead of attaching a terminal.",
)
@click.option(
    "--image-trust", "sImageTrust", default=None,
    type=click.Choice(["restricted", "as-built", "inspect"]),
    help="How an image vaibify did not build may run. Required without "
    "a terminal for such an image; asked interactively otherwise.",
)
@click.option(
    "--with-credentials", "bWithCredentials", is_flag=True, default=False,
    help="Let the image's code read your stored credentials (needs "
    "--image-trust; off unless given).",
)
@click.option(
    "--approve-reach", "bApproveReach", is_flag=True, default=False,
    help="Approve the settings in vaibify.yml that widen what the "
    "container reaches (open network mode, X11, bind mounts, allowed "
    "hosts). Required without a terminal when they are not yet approved "
    "on this computer; asked interactively otherwise.",
)
@click.argument("command", required=False, default=None)
def fnStartCommand(
    bGui, bJupyter, iPort, sProjectName, bDetach, sImageTrust,
    bWithCredentials, bApproveReach, command,
):
    """Start the Vaibify environment."""
    config = fconfigResolveProject(sProjectName)
    sConfigPath = fsResolveProjectConfigPath(sProjectName)
    listPreflight = flistRunStartPreflight(config)
    _fnEnforcePreflightOrExit(listPreflight)
    _fnPrintWarningsIfAny(listPreflight)
    fnConfirmImageTrustOrExit(config, sImageTrust, bWithCredentials)
    fnConfirmReachOrExit(config, bApproveReach)
    if bDetach:
        _fnRejectCommandWithDetach(command)
    _fnLaunchUnderLifecycleLock(config, fsDockerDir(), bDetach, command)
    if bGui:
        fnLaunchGui(config, iPort, sConfigPath)
