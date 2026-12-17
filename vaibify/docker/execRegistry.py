"""The one place a Vaibify process creates a container exec, registered.

Something other than Vaibify can run a command inside a Vaibify
container: a host agent, the researcher's own ``docker exec``, an
editor attaching to it. The daemon reports every exec as
``exec_create``, ``exec_start`` and ``exec_die`` with its exec id, and
each hub follows those events (``vaibify.gui.execEventWatcher``). It can
tell Vaibify's own execs from anyone else's only by the exec id: the
command text is whatever the caller wrote, so it is never used to
attribute.

Every exec a Vaibify process creates is therefore registered BY ID here,
after the daemon assigns the id and before the exec starts. The decision
point is ``exec_start``: an exec whose id is not registered when the
daemon reports its start is foreign. Registration finishes before the
start request is sent, so Vaibify's own execs never race their own
registration.

The record is one empty file per exec id under ``~/.vaibify``, shared by
every hub and CLI process on this machine: several hubs can watch one
daemon, and none may read another's execs as foreign. The directory is
0700 and each file 0600. It lies under ``~/.vaibify``, which the
bind-mount validator refuses to mount into any container, so no
container can write a registration. Entries older than
:data:`F_REGISTRATION_RETENTION_SECONDS` are pruned, at most once per
:data:`F_PRUNE_INTERVAL_SECONDS` per process, so the record stays bounded
however often the dashboard polls.

``tests/testExecRegistrationSeam.py`` fails if any module under
``vaibify/`` creates an exec anywhere but here.
"""

import os
import re
import time

from vaibify.config.pidFileRegistry import fnEnsureDirectory

__all__ = [
    "ExecRegistrationError",
    "F_PRUNE_INTERVAL_SECONDS",
    "F_REGISTRATION_RETENTION_SECONDS",
    "fbIsExecRegistered",
    "fdictCreateRegisteredExec",
    "fiPruneExpiredRegistrations",
    "fnRegisterExecId",
    "fsRegistryDirectory",
    "ftRunRegisteredExec",
]

# A registration is read once, when the daemon reports its exec's start,
# milliseconds after it is written. An hour is generous headroom for a
# hub whose event stream lags, and bounds the directory to roughly an
# hour of execs.
F_REGISTRATION_RETENTION_SECONDS = 3600.0
F_PRUNE_INTERVAL_SECONDS = 600.0

# Docker exec ids are 64 hexadecimal characters. The pattern admits any
# name that is safe as one path component, so a registration can never
# address a file outside the registry directory.
_RE_REGISTRABLE_EXEC_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")

# docker-py's ``exec_run`` passes these to ``exec_start``; every other
# keyword it accepts belongs to ``exec_create``.
_T_EXEC_START_KEYWORDS = ("detach", "stream", "socket", "demux")

_dictPruneClock = {"fLastPruneMonotonic": None}


class ExecRegistrationError(Exception):
    """An exec could not be registered, so it is not started.

    Not an ``OSError``: a failed registration is a refusal to start an
    exec the watchers would read as foreign, never an I/O hiccup for an
    ``except OSError`` to swallow.
    """


def fsRegistryDirectory():
    """Return ``~/.vaibify/execRegistry``, resolved when asked.

    Never a module constant fixed at import: a process whose HOME is
    moved after import -- a test's surrogate home, a child given its own
    -- must register where every other ``~/.vaibify`` store now lives.
    """
    return os.path.join(os.path.expanduser("~"), ".vaibify", "execRegistry")


def _fsRegistrationPath(sExecId):
    """Return the registration file for one exec id; refuse an unsafe id."""
    if not isinstance(sExecId, str) or not _RE_REGISTRABLE_EXEC_ID.match(sExecId):
        raise ExecRegistrationError(
            f"the daemon returned an exec id vaibify cannot register: {sExecId!r}"
        )
    return os.path.join(fsRegistryDirectory(), sExecId)


def fnRegisterExecId(sExecId):
    """Record that this machine's Vaibify created ``sExecId``.

    Called between ``exec_create`` and ``exec_start``. A registration
    that already exists is left as it is. A failure raises
    :class:`ExecRegistrationError`, and the caller must not start the
    exec: started unregistered, it would read as foreign to every hub.
    """
    sPath = _fsRegistrationPath(sExecId)
    try:
        _fnCreateRegistrationFile(sPath)
    except FileNotFoundError:
        fnEnsureDirectory(fsRegistryDirectory())
        _fnCreateRegistrationFileOrRaise(sPath)
    except OSError as error:
        raise ExecRegistrationError(
            f"could not register an exec in {fsRegistryDirectory()}: {error}"
        ) from error
    _fnPruneWhenDue()


def _fnCreateRegistrationFileOrRaise(sPath):
    """Create one registration file, translating a failure to a refusal."""
    try:
        _fnCreateRegistrationFile(sPath)
    except OSError as error:
        raise ExecRegistrationError(
            f"could not register an exec in {fsRegistryDirectory()}: {error}"
        ) from error


def _fnCreateRegistrationFile(sPath):
    """Create an empty 0600 file without following a symlink."""
    try:
        iDescriptor = os.open(
            sPath, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600,
        )
    except FileExistsError:
        return
    os.close(iDescriptor)


def fbIsExecRegistered(sExecId):
    """Return True when a Vaibify process on this machine registered ``sExecId``."""
    try:
        sPath = _fsRegistrationPath(sExecId)
    except ExecRegistrationError:
        return False
    try:
        return os.path.isfile(sPath) and not os.path.islink(sPath)
    except OSError:
        return False


def fiPruneExpiredRegistrations(fNowEpoch=None):
    """Delete registrations older than the retention; return how many."""
    fCutoff = (time.time() if fNowEpoch is None else fNowEpoch) - (
        F_REGISTRATION_RETENTION_SECONDS)
    sDirectory = fsRegistryDirectory()
    try:
        listNames = os.listdir(sDirectory)
    except OSError:
        return 0
    iRemoved = 0
    for sName in listNames:
        sPath = os.path.join(sDirectory, sName)
        try:
            if os.lstat(sPath).st_mtime < fCutoff:
                os.unlink(sPath)
                iRemoved += 1
        except OSError:
            continue
    return iRemoved


def _fnPruneWhenDue():
    """Prune at most once per interval in this process."""
    fNow = time.monotonic()
    fLast = _dictPruneClock["fLastPruneMonotonic"]
    if fLast is not None and fNow - fLast < F_PRUNE_INTERVAL_SECONDS:
        return
    _dictPruneClock["fLastPruneMonotonic"] = fNow
    fiPruneExpiredRegistrations()


def fdictCreateRegisteredExec(dockerClient, sContainer, *listArguments, **dictKeywords):
    """Create an exec as ``dockerClient.api.exec_create`` does, then register it.

    Returns the daemon's answer unchanged, so a caller replaces
    ``client.api.exec_create(...)`` with this and starts the exec as
    before.
    """
    dictCreated = dockerClient.api.exec_create(
        sContainer, *listArguments, **dictKeywords,
    )
    fnRegisterExecId(dictCreated["Id"])
    return dictCreated


def ftRunRegisteredExec(container, *listArguments, **dictExecKeywords):
    """Run an exec as docker-py's ``Container.exec_run`` does, registered first.

    ``exec_run`` creates and starts in one call, which leaves no moment
    to register the id. This is the same two calls with the
    registration between them, and the same ``(exit code, output)``
    answer: the exit code is None when the output is a stream or socket.
    """
    dictStartKeywords = {
        sKey: dictExecKeywords.pop(sKey)
        for sKey in _T_EXEC_START_KEYWORDS if sKey in dictExecKeywords
    }
    dictStartKeywords["tty"] = dictExecKeywords.get("tty", False)
    dockerClient = container.client
    sExecId = dockerClient.api.exec_create(
        container.id, *listArguments, **dictExecKeywords,
    )["Id"]
    fnRegisterExecId(sExecId)
    return _ftStartAndCollect(dockerClient, sExecId, dictStartKeywords)


def _ftStartAndCollect(dockerClient, sExecId, dictStartKeywords):
    """Start a registered exec; return ``(exit code, output)`` as exec_run does."""
    tAnswer = (None, dockerClient.api.exec_start(sExecId, **dictStartKeywords))
    if dictStartKeywords.get("socket") or dictStartKeywords.get("stream"):
        return tAnswer
    return (dockerClient.api.exec_inspect(sExecId)["ExitCode"], tAnswer[1])
