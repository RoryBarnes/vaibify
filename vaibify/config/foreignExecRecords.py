"""Foreign execs seen starting in a Vaibify container, kept until a stop ends them.

A hub that watches the daemon's exec events records here every exec
that started in one of its containers without a Vaibify registration
(:mod:`vaibify.docker.execRegistry`). Such an exec is something Vaibify
did not start and cannot see the end of: its ``exec_die`` event says
only that the exec's first process exited, never that the processes it
started are gone. So a record is removed only by a positive stop -- the
container died, was destroyed, or is found not running or restarted --
which ends every process in it.

One JSON file per container under ``~/.vaibify``, keyed by container
name and shared by every hub on this machine: several hubs can watch
one daemon and see the same exec, so an exec id is recorded once.
Each change is a locked read-modify-write and an atomic replacement,
so two hubs never lose each other's entries and a reader never sees a
half-written file. The newest :data:`I_RECORDED_EXEC_CAP` execs are
kept in full; older ones are only counted, which bounds the file when
something runs execs in a loop.

A command is kept for the researcher to recognise, never to attribute:
credentials are redacted first, control characters flattened, and the
result cut to :data:`I_COMMAND_CHARACTER_CAP` characters.
"""

import datetime
import json
import os
import re

from vaibify.config.durableFile import fnWriteFileDurably
from vaibify.config.lockedJsonRecord import fnMutateRecordLocked
from vaibify.config.pidFileRegistry import fbIsSafeRegistryName
from vaibify.reproducibility.credentialRedactor import fsRedactCredentials

__all__ = [
    "I_COMMAND_CHARACTER_CAP",
    "I_RECORDED_EXEC_CAP",
    "fbClearForeignExecsStartedBefore",
    "fbHasOpenForeignExecs",
    "fdictReadForeignExecs",
    "fnRecordForeignExec",
    "fsDisplayableCommand",
    "fsForeignExecDirectory",
]

I_RECORDED_EXEC_CAP = 20
I_COMMAND_CHARACTER_CAP = 200

_RE_CONTROL_CHARACTERS = re.compile(r"[\x00-\x1f\x7f]+")


def fsForeignExecDirectory():
    """Return ``~/.vaibify/foreignExecs``, resolved when asked, never at import."""
    return os.path.join(os.path.expanduser("~"), ".vaibify", "foreignExecs")


def fsDisplayableCommand(sCommand):
    """Return a command redacted, on one line, and cut to the cap.

    Redaction runs before the cut: a cut through a token could leave a
    fragment the redactor no longer recognises.
    """
    sFlattened = _RE_CONTROL_CHARACTERS.sub(
        " ", fsRedactCredentials(sCommand or ""),
    ).strip()
    if len(sFlattened) <= I_COMMAND_CHARACTER_CAP:
        return sFlattened
    return sFlattened[:I_COMMAND_CHARACTER_CAP - 1] + "…"


def _fsRecordPath(sContainerName):
    """Return the record file of one container; refuse an unsafe name."""
    if not fbIsSafeRegistryName(sContainerName):
        raise ValueError(f"not a recordable container name: {sContainerName!r}")
    return os.path.join(fsForeignExecDirectory(), sContainerName + ".json")


def fdictReadForeignExecs(sContainerName):
    """Return the container's record: ``{}`` when none, flagged when unreadable.

    An unreadable record is never read as empty: a record that cannot
    be read cannot show that no foreign exec is open, so it comes back
    as ``{"bUnreadable": True}`` and the claim stays unproven.
    """
    sPath = _fsRecordPath(sContainerName)
    try:
        iDescriptor = os.open(sPath, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return {}
    except OSError:
        return {"bUnreadable": True}
    try:
        with os.fdopen(iDescriptor, "r", encoding="utf-8") as fileHandle:
            dictRecord = json.load(fileHandle)
    except (OSError, ValueError):
        return {"bUnreadable": True}
    if not isinstance(dictRecord, dict) or not isinstance(
            dictRecord.get("listForeignExecs"), list):
        return {"bUnreadable": True}
    return dictRecord


def _fdictReadForChange(sContainerName):
    """Return the record to change; an unreadable one is started afresh."""
    dictRecord = fdictReadForeignExecs(sContainerName)
    return {} if dictRecord.get("bUnreadable") else dictRecord


def _fnWriteRecord(sContainerName, dictRecord):
    fnWriteFileDurably(
        _fsRecordPath(sContainerName),
        json.dumps(dictRecord, indent=2, sort_keys=True).encode("utf-8"),
        iMode=0o600,
    )


def fnRecordForeignExec(sContainerName, sContainerId, dictForeignExec):
    """Add one foreign exec to its container's record, once per exec id.

    ``dictForeignExec`` carries ``sExecId``, ``sStartedIso`` and the
    command as seen, ``sCommand``. A record of a different container id
    belonged to a container that has since been replaced, so it is
    started afresh.
    """
    dictEntry = {
        "sExecId": str(dictForeignExec["sExecId"]),
        "sStartedIso": str(dictForeignExec["sStartedIso"]),
        "sCommand": fsDisplayableCommand(dictForeignExec.get("sCommand")),
    }

    def fnAddEntry(dictRecord):
        if dictRecord.get("sContainerId") != sContainerId:
            dictRecord.clear()
        dictRecord.update(sContainerName=sContainerName, sContainerId=sContainerId)
        listEntries = dictRecord.setdefault("listForeignExecs", [])
        if any(dictOld.get("sExecId") == dictEntry["sExecId"]
               for dictOld in listEntries):
            return
        listEntries.append(dictEntry)
        listEntries.sort(key=lambda dictOld: _fdatetimeOf(dictOld["sStartedIso"]))
        _fnCountOmittedBeyondCap(dictRecord)

    fnMutateRecordLocked(
        _fsRecordPath(sContainerName),
        lambda: _fdictReadForChange(sContainerName), fnAddEntry,
        lambda dictRecord: _fnWriteRecord(sContainerName, dictRecord),
    )


def _fnCountOmittedBeyondCap(dictRecord):
    """Move the oldest entries past the cap into a count and a newest time."""
    listEntries = dictRecord["listForeignExecs"]
    while len(listEntries) > I_RECORDED_EXEC_CAP:
        dictOmitted = listEntries.pop(0)
        dictRecord["iOmittedCount"] = dictRecord.get("iOmittedCount", 0) + 1
        dictRecord["sNewestOmittedIso"] = max(
            [dictOmitted["sStartedIso"], dictRecord.get("sNewestOmittedIso", "")],
            key=_fdatetimeOf,
        )


class _RecordUnchangedError(Exception):
    """Abandons a locked rewrite that would change nothing."""


def fbClearForeignExecsStartedBefore(
    sContainerName, sContainerId, sStopIso, sStopReason, bEveryExecEnded=False,
):
    """Drop the execs a positive stop at ``sStopIso`` ended; return True if any.

    By default only execs that started at or before the stop are
    dropped, and only from a record of ``sContainerId``: an exec another
    hub recorded after a restart is still open, and a record of another
    container id was not this stop's. ``bEveryExecEnded`` is for a
    container found not running, gone, or replaced under its name: then
    nothing recorded can still run, and even an unreadable record is
    reset. A stop that ended something is kept as ``sLastStopIso`` /
    ``sLastStopReason``. A rewrite that would change nothing is never
    written, so an entry another hub adds meanwhile stays open.
    """
    if not fbHasOpenForeignExecs(fdictReadForeignExecs(sContainerName)):
        return False

    def fnDropEnded(dictRecord):
        if dictRecord.get("bUnreadable") and not bEveryExecEnded:
            raise _RecordUnchangedError()
        if not bEveryExecEnded and dictRecord.get("sContainerId") != sContainerId:
            raise _RecordUnchangedError()
        _fnDropExecsEndedBy(dictRecord, sStopIso, bEveryExecEnded)
        dictRecord.update(
            sContainerName=sContainerName, sContainerId=sContainerId,
            sLastStopIso=sStopIso, sLastStopReason=sStopReason,
        )

    try:
        fnMutateRecordLocked(
            _fsRecordPath(sContainerName),
            lambda: fdictReadForeignExecs(sContainerName), fnDropEnded,
            lambda dictRecord: _fnWriteRecord(sContainerName, dictRecord),
        )
    except _RecordUnchangedError:
        return False
    return True


def _fnDropExecsEndedBy(dictRecord, sStopIso, bEveryExecEnded):
    """Remove what the stop ended; raise when it ended nothing recorded."""
    datetimeStop = _fdatetimeOf(sStopIso)
    listEntries = dictRecord.get("listForeignExecs") or []
    listOpen = [] if bEveryExecEnded else [
        dictEntry for dictEntry in listEntries
        if _fdatetimeOf(dictEntry["sStartedIso"]) > datetimeStop]
    bOmittedEnded = bool(dictRecord.get("iOmittedCount")) and (
        bEveryExecEnded
        or _fdatetimeOf(dictRecord.get("sNewestOmittedIso", "")) <= datetimeStop)
    bWasUnreadable = bool(dictRecord.pop("bUnreadable", False))
    if not (bWasUnreadable or bOmittedEnded or len(listOpen) < len(listEntries)):
        raise _RecordUnchangedError()
    if bOmittedEnded:
        dictRecord.pop("iOmittedCount", None)
        dictRecord.pop("sNewestOmittedIso", None)
    dictRecord["listForeignExecs"] = listOpen


def fbHasOpenForeignExecs(dictRecord):
    """Return True when a record holds an open exec or cannot be read."""
    return bool(dictRecord.get("bUnreadable") or dictRecord.get("listForeignExecs")
                or dictRecord.get("iOmittedCount"))


def _fdatetimeOf(sIso):
    """Parse a recorded UTC ISO time; an unparseable one sorts first."""
    try:
        datetimeParsed = datetime.datetime.fromisoformat(sIso)
    except (TypeError, ValueError):
        return datetime.datetime.min.replace(tzinfo=datetime.timezone.utc)
    if datetimeParsed.tzinfo is None:
        return datetimeParsed.replace(tzinfo=datetime.timezone.utc)
    return datetimeParsed
