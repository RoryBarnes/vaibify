"""Append canonical campaign events on one explicitly held POSIX file lock.

This is an API successor, not a rewrite of historical journal bytes. It does
not grant campaign authority or publish a task. Normal effect callers retain
this context through their decision, durable intent and fixed publication.
"""

from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import threading
import time

__all__ = [
    "contextLockJournal", "fdictReadLockedSnapshot", "fdictAppendLockedEvent",
    "fdictPrepareInstruction", "flistProjectVisibleInstructions", "fiAppendJournalLocked",
]

DICT_HELD_JOURNALS = {}
LOCK_HELD_JOURNALS = threading.Lock()


def _fnRequire(bCondition, sReason):
    if not bCondition:
        raise ValueError(sReason)


def _fdictRejectDuplicateKeys(listPairs):
    dictValue = {}
    for sKey, jsonValue in listPairs:
        _fnRequire(sKey not in dictValue, "journal JSON contains a duplicate key")
        dictValue[sKey] = jsonValue
    return dictValue


def _fnRejectNonfinite(sValue):
    raise ValueError("journal JSON contains a nonfinite number")


def _fbaEncodeJson(jsonValue, bCompact=False):
    return json.dumps(jsonValue, sort_keys=True, allow_nan=False,
                      separators=(",", ":") if bCompact else None).encode()


def _fnCheckPlainData(jsonValue):
    if jsonValue is None or type(jsonValue) in (str, bool, int):
        return
    if type(jsonValue) is float:
        _fnRequire(math.isfinite(jsonValue), "nonfinite JSON value")
        return
    if type(jsonValue) is list:
        for jsonChild in jsonValue:
            _fnCheckPlainData(jsonChild)
        return
    _fnRequire(type(jsonValue) is dict, "plain JSON data required")
    for sKey, jsonChild in jsonValue.items():
        _fnRequire(type(sKey) is str, "JSON object keys must be text")
        _fnCheckPlainData(jsonChild)


def _ftGetIdentity(recordFile):
    return (recordFile.st_dev, recordFile.st_ino, recordFile.st_uid,
            recordFile.st_gid, recordFile.st_mode, recordFile.st_nlink)


def _fdictRequireHeld(fileJournal):
    with LOCK_HELD_JOURNALS:
        dictHeld = DICT_HELD_JOURNALS.get(id(fileJournal))
    _fnRequire(dictHeld is not None and dictHeld["iProcess"] == os.getpid()
               and dictHeld["iThread"] == threading.get_ident(),
               "journal descriptor is not held by this context")
    recordDescriptor = os.fstat(fileJournal.fileno())
    recordPath = dictHeld["pathJournal"].lstat()
    _fnRequire(_ftGetIdentity(recordDescriptor) == dictHeld["tIdentity"]
               == _ftGetIdentity(recordPath), "journal inode or metadata changed")
    return dictHeld


@contextmanager
def contextLockJournal(pathJournal, iMaximumBytes=33554432, fLockTimeout=5.0):
    """Hold one existing, single-link regular journal descriptor until exit."""
    _fnRequire(type(iMaximumBytes) is int and iMaximumBytes > 0,
               "journal byte bound must be a positive integer")
    _fnRequire(type(fLockTimeout) in (int, float) and math.isfinite(fLockTimeout)
               and fLockTimeout >= 0, "invalid journal lock timeout")
    pathJournal = Path(pathJournal)
    _fnRequire(pathJournal.is_absolute()
               and pathJournal.parent.resolve(strict=True) == pathJournal.parent,
               "journal parent must be an absolute unaliased directory")
    iDescriptor = os.open(str(pathJournal), os.O_RDWR | os.O_NOFOLLOW
                          | os.O_CLOEXEC | os.O_NONBLOCK)
    with os.fdopen(iDescriptor, "r+b", buffering=0) as fileJournal:
        recordFile = os.fstat(fileJournal.fileno())
        _fnRequire(stat.S_ISREG(recordFile.st_mode) and recordFile.st_nlink == 1,
                   "journal must be a single-link regular file")
        tIdentity = _ftGetIdentity(recordFile)
        with LOCK_HELD_JOURNALS:
            _fnRequire(not any(dictHeld["iProcess"] == os.getpid()
                and dictHeld["tIdentity"][:2] == tIdentity[:2]
                for dictHeld in DICT_HELD_JOURNALS.values()),
                "nested same-process journal lock is forbidden")
            DICT_HELD_JOURNALS[id(fileJournal)] = {
                "pathJournal": pathJournal, "tIdentity": tIdentity,
                "iMaximumBytes": iMaximumBytes, "iProcess": os.getpid(),
                "iThread": threading.get_ident(),
            }
        bLocked = False
        try:
            fDeadline = time.monotonic() + fLockTimeout
            while not bLocked:
                try:
                    fcntl.flock(fileJournal.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    bLocked = True
                except BlockingIOError:
                    if time.monotonic() >= fDeadline:
                        raise ValueError("journal serialization lock timed out")
                    time.sleep(min(0.01, max(0, fDeadline - time.monotonic())))
            _fdictRequireHeld(fileJournal)
            yield fileJournal, fdictReadLockedSnapshot(fileJournal)
        finally:
            with LOCK_HELD_JOURNALS:
                DICT_HELD_JOURNALS.pop(id(fileJournal), None)
            if bLocked:
                fcntl.flock(fileJournal.fileno(), fcntl.LOCK_UN)


def fdictReadLockedSnapshot(fileJournal):
    """Read bounded actual bytes without altering or normalizing old objects."""
    dictHeld = _fdictRequireHeld(fileJournal)
    recordBefore = os.fstat(fileJournal.fileno())
    _fnRequire(recordBefore.st_size <= dictHeld["iMaximumBytes"],
               "journal exceeds its byte bound")
    fileJournal.seek(0)
    baContent = fileJournal.read(dictHeld["iMaximumBytes"] + 1)
    recordAfter = os.fstat(fileJournal.fileno())
    _fdictRequireHeld(fileJournal)
    _fnRequire(len(baContent) == recordBefore.st_size == recordAfter.st_size
               and recordBefore.st_mtime_ns == recordAfter.st_mtime_ns
               and recordBefore.st_ctime_ns == recordAfter.st_ctime_ns,
               "journal changed while reading")
    _fnRequire(not baContent or baContent.endswith(b"\n"), "journal has a torn tail")
    listEvents = []
    iPrevious = 0
    for baLine in baContent.splitlines():
        dictEvent = json.loads(baLine, object_pairs_hook=_fdictRejectDuplicateKeys,
                               parse_constant=_fnRejectNonfinite)
        _fnRequire(type(dictEvent) is dict and type(dictEvent.get("iSequence")) is int
                   and dictEvent["iSequence"] > iPrevious,
                   "canonical event sequence is malformed")
        iPrevious = dictEvent["iSequence"]
        listEvents.append(dictEvent)
    return {"iSequence": iPrevious, "sJournalSha256": hashlib.sha256(baContent).hexdigest(),
            "iBytes": len(baContent), "listEvents": listEvents}


def fdictPrepareInstruction(dictInstruction, listEvents):
    """Validate the generic canonical instruction/digest/supersession contract.

    The bridge verifies actual membership, packet and output bindings. Historical
    malformed instructions remain immutable; a valid explicit same-task repair
    can supersede one without changing its bytes or digest.
    """
    _fnCheckPlainData(dictInstruction)
    _fnRequire(type(dictInstruction) is dict and "iSequence" not in dictInstruction,
               "instruction must be an unsequenced object")
    dictPrepared = json.loads(_fbaEncodeJson(dictInstruction))
    for sField in ("sInstructionId", "sTaskId", "sInstructionType", "sPhase",
                   "sRound", "sScope", "sInstruction"):
        _fnRequire(type(dictPrepared.get(sField)) is str
                   and bool(dictPrepared[sField].strip()), "instruction required text is missing")
    _fnRequire(re.fullmatch(r"[a-z][a-z0-9-]{0,127}", dictPrepared["sInstructionId"]),
               "instruction ID is malformed")
    listPrevious = [dictEvent["dictInstruction"] for dictEvent in listEvents
                    if dictEvent.get("sEventKind") == "council-instruction-published"]
    _fnRequire(not any(dictPrior.get("sInstructionId") == dictPrepared["sInstructionId"]
                      for dictPrior in listPrevious), "instruction ID already exists")
    saRoles = dictPrepared.get("saTargetRoles")
    dictAssignments = dictPrepared.get("dictAssignments")
    _fnRequire(type(saRoles) is list and bool(saRoles)
               and all(type(sRole) is str and sRole for sRole in saRoles)
               and len(saRoles) == len(set(saRoles)) and type(dictAssignments) is dict
               and set(dictAssignments) == set(saRoles), "instruction target shape is malformed")
    for dictAssignment in dictAssignments.values():
        _fnRequire(type(dictAssignment) is dict and all(type(dictAssignment.get(sField)) is str
            and dictAssignment[sField].strip() for sField in (
                "sExpectedConversationId", "sPacketPath", "sOutputPath", "sPacketDigest"))
            and re.fullmatch(r"[0-9a-f]{64}", dictAssignment["sPacketDigest"]),
            "instruction packet or output shape is malformed")
    if "sSupersedesInstructionId" in dictPrepared:
        listPrior = [dictPrior for dictPrior in listPrevious
                     if dictPrior.get("sInstructionId") == dictPrepared["sSupersedesInstructionId"]]
        _fnRequire(len(listPrior) == 1 and all(listPrior[0].get(sField) == dictPrepared.get(sField)
            for sField in ("sTaskId", "saTargetRoles")), "supersession must name prior same task and targets")
    sDigest = hashlib.sha256(_fbaEncodeJson({sKey: jsonValue for sKey, jsonValue in dictPrepared.items()
        if sKey not in ("iSequence", "sInstructionDigest")}, True)).hexdigest()
    _fnRequire("sInstructionDigest" not in dictPrepared
               or dictPrepared["sInstructionDigest"] == sDigest, "instruction digest does not match")
    dictPrepared["sInstructionDigest"] = sDigest
    return dictPrepared


def _fiRequireHistoricalPrefix(listEvents, dictHistoricalPrefix):
    if dictHistoricalPrefix is None:
        return 1
    _fnRequire(type(dictHistoricalPrefix) is dict and set(dictHistoricalPrefix) == {
        "iSequence", "sSha256", "baPrefix"}, "historical instruction prefix carrier is not closed")
    iSequence = dictHistoricalPrefix["iSequence"]
    baPrefix = dictHistoricalPrefix["baPrefix"]
    _fnRequire(type(iSequence) is int and iSequence > 0
        and type(baPrefix) is bytes and 0 < len(baPrefix) <= 33554432
        and baPrefix.endswith(b"\n")
        and type(dictHistoricalPrefix["sSha256"]) is str
        and hashlib.sha256(baPrefix).hexdigest() == dictHistoricalPrefix["sSha256"],
        "historical instruction prefix bytes or frozen digest differ")
    listPrefix = [json.loads(baLine, object_pairs_hook=_fdictRejectDuplicateKeys,
        parse_constant=_fnRejectNonfinite) for baLine in baPrefix.splitlines()]
    _fnRequire(all(type(dictEvent) is dict and type(dictEvent.get("iSequence")) is int
        and dictEvent["iSequence"] > 0 for dictEvent in listPrefix)
        and all(dictBefore["iSequence"] < dictAfter["iSequence"]
            for dictBefore, dictAfter in zip(listPrefix, listPrefix[1:]))
        and listPrefix[-1]["iSequence"] == iSequence
        and _fbaEncodeJson(listPrefix) == _fbaEncodeJson(listEvents[:len(listPrefix)])
        and (len(listEvents) == len(listPrefix) or listEvents[len(listPrefix)]["iSequence"] > iSequence),
        "historical instruction prefix is not the exact canonical event prefix")
    return iSequence + 1


def flistProjectVisibleInstructions(listEvents, dictHistoricalPrefix=None):
    """Preserve authenticated old views; new publication and supersession stay strict."""
    iFirstModernSequence = _fiRequireHistoricalPrefix(listEvents, dictHistoricalPrefix)
    setSuperseded = set()
    setIdentifiers = set()
    for iIndex, dictEvent in enumerate(listEvents):
        if dictEvent.get("sEventKind") != "council-instruction-published":
            continue
        dictInstruction = dictEvent["dictInstruction"]
        sIdentifier = dictInstruction.get("sInstructionId")
        _fnRequire(type(sIdentifier) is str and sIdentifier not in setIdentifiers,
                   "canonical instruction ID is malformed or duplicated")
        setIdentifiers.add(sIdentifier)
        if "sSupersedesInstructionId" in dictInstruction:
            try:
                dictPrepared = fdictPrepareInstruction(dictInstruction, listEvents[:iIndex])
            except (ValueError, TypeError, KeyError):
                continue
            if dictEvent.get("sActorId") == "chair" and dictPrepared == dictInstruction:
                setSuperseded.add(dictInstruction["sSupersedesInstructionId"])
    listVisible = []
    for iIndex, dictEvent in enumerate(listEvents):
        if (dictEvent.get("sEventKind") != "council-instruction-published"
                or dictEvent["dictInstruction"]["sInstructionId"] in setSuperseded):
            continue
        dictInstruction = dictEvent["dictInstruction"]
        if dictEvent["iSequence"] < iFirstModernSequence:
            _fnCheckPlainData(dictInstruction)
            sDigest = hashlib.sha256(_fbaEncodeJson({sKey: jsonValue
                for sKey, jsonValue in dictInstruction.items()
                if sKey not in ("iSequence", "sInstructionDigest")}, True)).hexdigest()
            _fnRequire(dictEvent.get("sActorId") == "chair"
                and re.fullmatch(r"[a-z][a-z0-9-]{0,127}", dictInstruction["sInstructionId"])
                and dictInstruction.get("sInstructionDigest") == sDigest,
                "historical visible instruction ID, digest or actor is invalid")
        else:
            dictPrepared = fdictPrepareInstruction(dictInstruction, listEvents[:iIndex])
            _fnRequire(dictEvent.get("sActorId") == "chair" and dictPrepared == dictInstruction,
                       "visible canonical instruction is malformed")
        listVisible.append(dict(dictInstruction, iSequence=dictEvent["iSequence"]))
    return listVisible


def fdictAppendLockedEvent(fileJournal, dictExpectedSnapshot, dictEvent):
    """CAS the actual descriptor prefix, append canonical bytes, flush and fsync."""
    dictActual = fdictReadLockedSnapshot(fileJournal)
    _fnRequire(type(dictExpectedSnapshot) is dict
               and dictExpectedSnapshot == dictActual, "stale journal snapshot")
    _fnCheckPlainData(dictEvent)
    _fnRequire(type(dictEvent) is dict and set(dictEvent) in (
        {"sActorId", "sEventKind", "dictData"},
        {"sActorId", "sEventKind", "dictData", "dictInstruction"}),
        "journal event has an unexpected schema")
    _fnRequire(dictEvent["sActorId"] == "chair" and type(dictEvent["sEventKind"]) is str
               and bool(dictEvent["sEventKind"].strip()) and type(dictEvent["dictData"]) is dict,
               "journal event envelope is malformed")
    dictPrepared = json.loads(_fbaEncodeJson(dictEvent))
    if dictPrepared["sEventKind"] == "council-instruction-published":
        _fnRequire(not dictPrepared["dictData"] and "dictInstruction" in dictPrepared,
                   "instruction publication needs its dedicated envelope")
        dictPrepared["dictInstruction"] = fdictPrepareInstruction(
            dictPrepared["dictInstruction"], dictActual["listEvents"])
    else:
        _fnRequire("dictInstruction" not in dictPrepared, "instruction envelope requires its event kind")
    dictPrepared.update({"iSequence": dictActual["iSequence"] + 1,
                         "sTimestamp": datetime.now(timezone.utc).isoformat()})
    baLine = _fbaEncodeJson(dictPrepared) + b"\n"
    dictHeld = _fdictRequireHeld(fileJournal)
    _fnRequire(dictActual["iBytes"] + len(baLine) <= dictHeld["iMaximumBytes"],
               "journal append exceeds its byte bound")
    fileJournal.seek(0, os.SEEK_END)
    iWritten = fileJournal.write(baLine)
    if iWritten != len(baLine):
        raise OSError("short journal append; retain the torn prefix and reconcile")
    fileJournal.flush()
    os.fsync(fileJournal.fileno())
    dictNextSnapshot = fdictReadLockedSnapshot(fileJournal)
    _fnRequire(dictNextSnapshot["iSequence"] == dictPrepared["iSequence"],
               "journal sequence changed after append")
    return dictNextSnapshot


def fiAppendJournalLocked(fileJournal, sEventKind, dictData, dictInstruction=None):
    """Append through the caller's registered held descriptor without reopening it."""
    dictSnapshot = fdictReadLockedSnapshot(fileJournal)
    dictEvent = {"sActorId": "chair", "sEventKind": sEventKind, "dictData": dictData}
    if dictInstruction is not None:
        dictEvent["dictInstruction"] = dictInstruction
    return fdictAppendLockedEvent(fileJournal, dictSnapshot, dictEvent)["iSequence"]
