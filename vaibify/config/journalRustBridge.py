"""Lossless one-shot transport to the installed journal decision helper."""

__all__ = [
    "OperationJournalBackendError", "OperationJournalBackendInputError",
    "flistEncodeValue", "fjsonDecodeValue", "ftCallBackend",
    "fdictDescribeInstalledBackend", "fgenericAwaitJournalIo",
]

import asyncio
import base64
import csv
import hashlib
import importlib.metadata
import io
import json
import os
import re
import selectors
import stat
import struct
import subprocess
import sysconfig
import time
import urllib.parse

import vaibify

_I_MAXIMUM_FRAME_BYTES = 16777216
_I_MAXIMUM_TOKENS = 524288
_I_MAXIMUM_CODEPOINTS = 1048576
_I_MAXIMUM_LIMBS = 1048576
_I_MAXIMUM_INTEGER_LIMBS = 65536
_I_MAXIMUM_CONTAINERS = 262144
_I_MAXIMUM_STDERR_BYTES = 65536
_F_CALL_TIMEOUT_SECONDS = 60.0
_F_SETTLEMENT_SECONDS = 5.0
_S_EXECUTABLE = "vaibify-journal"
_DICT_ARITIES = {"classify": 1, "amend": 3, "cancel": 2, "poison": 3, "settle": 2}
_RE_WIRE_NUMBER = re.compile("[-+.]|[0-9][eE]|[0-9]{10}")
_BA_CURLY_TO_SQUARE = bytes.maketrans(b"{}", b"[]")
_BA_NO_BRACKETS = bytes(set(range(256)) - set(b"[]{}"))
_DICT_PROFILE = {
    "iProtocolVersion": 1, "sExecutableKind": _S_EXECUTABLE,
    "sProfile": "lossless-journal-v1",
}
_S_INPUT_ERROR = (
    "The operation journal input is outside the supported native bridge "
    "domain; this journal step was not committed."
)
_S_PROTOCOL_ERROR = (
    "The operation journal backend returned an invalid or incomplete "
    "response; this journal step was not committed."
)
_S_TIMEOUT_ERROR = (
    "The operation journal backend did not finish within its bounded "
    "deadline; this journal step was not committed."
)
_S_INSTALLATION_ERROR = (
    "The operation journal backend is unavailable; reinstall this Vaibify "
    "distribution."
)


class OperationJournalBackendError(RuntimeError):
    """A backend failure, distinct from an unreadable journal or refusal."""


class OperationJournalBackendInputError(OperationJournalBackendError):
    """The direct input is outside the selected builtin-value profile."""


def _fdictCreateBudget():
    return {"iTokens": 0, "iCodepoints": 0, "iLimbs": 0, "iContainers": 0}


def _fnChargeBudget(dictBudget, sKey, iCount, iMaximum):
    dictBudget[sKey] += iCount
    if dictBudget[sKey] > iMaximum:
        raise OperationJournalBackendInputError(_S_INPUT_ERROR)


def _flistEncodeInteger(iValue, dictBudget):
    bNegative = iValue < 0
    if iValue.bit_length() > 30 * _I_MAXIMUM_INTEGER_LIMBS:
        raise OperationJournalBackendInputError(_S_INPUT_ERROR)
    iRemainder = abs(iValue)
    listLimbs = []
    while iRemainder:
        if len(listLimbs) >= _I_MAXIMUM_INTEGER_LIMBS:
            raise OperationJournalBackendInputError(_S_INPUT_ERROR)
        iRemainder, iLimb = divmod(iRemainder, 1000000000)
        listLimbs.append(iLimb)
    if not listLimbs:
        listLimbs.append(0)
    if len(listLimbs) > _I_MAXIMUM_INTEGER_LIMBS:
        raise OperationJournalBackendInputError(_S_INPUT_ERROR)
    _fnChargeBudget(dictBudget, "iLimbs", len(listLimbs), _I_MAXIMUM_LIMBS)
    return ["i", bNegative, listLimbs]


def _flistEncodeValue(jsonValue, dictBudget):
    _fnChargeBudget(dictBudget, "iTokens", 1, _I_MAXIMUM_TOKENS)
    listTokens = []
    listPending = [(False, jsonValue)]
    setActiveContainers = set()
    while listPending:
        bLeaving, jsonCurrent = listPending.pop()
        if bLeaving:
            setActiveContainers.remove(id(jsonCurrent))
            continue
        if jsonCurrent is None:
            listTokens.append(["n"])
        elif type(jsonCurrent) is bool:
            listTokens.append(["b", jsonCurrent])
        elif type(jsonCurrent) is int:
            listTokens.append(_flistEncodeInteger(jsonCurrent, dictBudget))
        elif type(jsonCurrent) is float:
            listTokens.append(["f", struct.pack(">d", jsonCurrent).hex()])
        elif type(jsonCurrent) is str:
            _fnChargeBudget(dictBudget, "iCodepoints", len(jsonCurrent), _I_MAXIMUM_CODEPOINTS)
            listTokens.append(["s", [ord(sCharacter) for sCharacter in jsonCurrent]])
        elif type(jsonCurrent) in (list, dict):
            if len(jsonCurrent) > _I_MAXIMUM_TOKENS or id(jsonCurrent) in setActiveContainers:
                raise OperationJournalBackendInputError(_S_INPUT_ERROR)
            _fnChargeBudget(dictBudget, "iContainers", 1, _I_MAXIMUM_CONTAINERS)
            iChildren = len(jsonCurrent) * (2 if type(jsonCurrent) is dict else 1)
            _fnChargeBudget(dictBudget, "iTokens", iChildren, _I_MAXIMUM_TOKENS)
            setActiveContainers.add(id(jsonCurrent))
            listPending.append((True, jsonCurrent))
            if type(jsonCurrent) is list:
                listTokens.append(["a", len(jsonCurrent)])
                listPending.extend((False, jsonChild) for jsonChild in reversed(jsonCurrent))
            else:
                listTokens.append(["o", len(jsonCurrent)])
                for sKey, jsonChild in reversed(list(jsonCurrent.items())):
                    if type(sKey) is not str:
                        raise OperationJournalBackendInputError(_S_INPUT_ERROR)
                    listPending.extend(((False, jsonChild), (False, sKey)))
        else:
            raise OperationJournalBackendInputError(_S_INPUT_ERROR)
    return listTokens


def flistEncodeValue(jsonValue):
    """Flatten an exact builtin value without normalizing Unicode or numbers."""
    return _flistEncodeValue(jsonValue, _fdictCreateBudget())


def _fnRequireUnsigned(iValue, iMaximum):
    if type(iValue) is not int or not 0 <= iValue <= iMaximum:
        raise OperationJournalBackendError(_S_PROTOCOL_ERROR)


def _fnRequireUnsignedList(listValues, iMaximum):
    if listValues and (set(map(type, listValues)) != {int} or min(listValues) < 0 or max(listValues) > iMaximum):
        raise OperationJournalBackendError(_S_PROTOCOL_ERROR)


def _fjsonDecodeScalar(listToken, dictBudget):
    sTag = listToken[0]
    if sTag == "n" and len(listToken) == 1:
        return None
    if sTag == "b" and len(listToken) == 2 and type(listToken[1]) is bool:
        return listToken[1]
    if sTag == "f" and len(listToken) == 2 and type(listToken[1]) is str:
        if re.fullmatch("[0-9a-f]{16}", listToken[1]):
            return struct.unpack(">d", bytes.fromhex(listToken[1]))[0]
    if sTag == "s" and len(listToken) == 2 and type(listToken[1]) is list:
        _fnChargeBudget(dictBudget, "iCodepoints", len(listToken[1]), _I_MAXIMUM_CODEPOINTS)
        _fnRequireUnsignedList(listToken[1], 1114111)
        return "".join(map(chr, listToken[1]))
    if sTag == "i" and len(listToken) == 3:
        bNegative, listLimbs = listToken[1:]
        if type(bNegative) is not bool or type(listLimbs) is not list or not listLimbs:
            raise OperationJournalBackendError(_S_PROTOCOL_ERROR)
        if len(listLimbs) > _I_MAXIMUM_INTEGER_LIMBS:
            raise OperationJournalBackendError(_S_PROTOCOL_ERROR)
        _fnChargeBudget(dictBudget, "iLimbs", len(listLimbs), _I_MAXIMUM_LIMBS)
        iValue = 0
        for iLimb in reversed(listLimbs):
            _fnRequireUnsigned(iLimb, 999999999)
            iValue = iValue * 1000000000 + iLimb
        if (len(listLimbs) > 1 and listLimbs[-1] == 0) or (bNegative and iValue == 0):
            raise OperationJournalBackendError(_S_PROTOCOL_ERROR)
        return -iValue if bNegative else iValue
    raise OperationJournalBackendError(_S_PROTOCOL_ERROR)


def _fjsonDecodeValue(listTokens, dictBudget):
    if type(listTokens) is not list or not listTokens:
        raise OperationJournalBackendError(_S_PROTOCOL_ERROR)
    _fnChargeBudget(dictBudget, "iTokens", len(listTokens), _I_MAXIMUM_TOKENS)
    listValues = []
    for listToken in reversed(listTokens):
        if type(listToken) is not list or not listToken or type(listToken[0]) is not str:
            raise OperationJournalBackendError(_S_PROTOCOL_ERROR)
        sTag = listToken[0]
        if sTag not in ("a", "o"):
            listValues.append(_fjsonDecodeScalar(listToken, dictBudget))
            continue
        if len(listToken) != 2:
            raise OperationJournalBackendError(_S_PROTOCOL_ERROR)
        _fnRequireUnsigned(listToken[1], _I_MAXIMUM_TOKENS)
        _fnChargeBudget(dictBudget, "iContainers", 1, _I_MAXIMUM_CONTAINERS)
        iChildren = listToken[1] * (2 if sTag == "o" else 1)
        if iChildren > len(listValues):
            raise OperationJournalBackendError(_S_PROTOCOL_ERROR)
        if sTag == "a":
            listValues.append([listValues.pop() for _ in range(iChildren)])
        else:
            dictValue = {}
            for _ in range(listToken[1]):
                sKey, jsonChild = listValues.pop(), listValues.pop()
                if type(sKey) is not str or sKey in dictValue:
                    raise OperationJournalBackendError(_S_PROTOCOL_ERROR)
                dictValue[sKey] = jsonChild
            listValues.append(dictValue)
    if len(listValues) != 1:
        raise OperationJournalBackendError(_S_PROTOCOL_ERROR)
    return listValues[0]


def fjsonDecodeValue(listTokens):
    """Reconstruct one checked flat token list without a source-depth limit."""
    try:
        return _fjsonDecodeValue(listTokens, _fdictCreateBudget())
    except OperationJournalBackendInputError as errorCaught:
        raise OperationJournalBackendError(_S_PROTOCOL_ERROR) from errorCaught


def _flistReadRecord(genericDistribution: importlib.metadata.Distribution):
    sRecord = genericDistribution.read_text("RECORD")
    if sRecord is None:
        raise OperationJournalBackendError(_S_INSTALLATION_ERROR)
    listRows = list(csv.reader(io.StringIO(sRecord), strict=True))
    if any(len(listRow) != 3 for listRow in listRows):
        raise OperationJournalBackendError(_S_INSTALLATION_ERROR)
    saNames = [listRow[0] for listRow in listRows]
    if len(set(saNames)) != len(saNames):
        raise OperationJournalBackendError(_S_INSTALLATION_ERROR)
    return listRows


def _fbOwnsImportedPackage(genericDistribution: importlib.metadata.Distribution, listRows, sImported):
    listPackageRows = [listRow for listRow in listRows if listRow[0] == "vaibify/__init__.py"]
    if len(listPackageRows) == 1 and os.path.realpath(genericDistribution.locate_file(
        listPackageRows[0][0],
    )) == sImported:
        return True
    sDirectUrl = genericDistribution.read_text("direct_url.json")
    if sDirectUrl is None:
        return False
    dictDirectUrl = json.loads(sDirectUrl)
    if dictDirectUrl.get("dir_info", {}).get("editable") is not True:
        return False
    tUrl = urllib.parse.urlsplit(dictDirectUrl.get("url", ""))
    if tUrl.scheme != "file" or tUrl.netloc not in ("", "localhost"):
        return False
    sProjectRoot = urllib.parse.unquote(tUrl.path)
    return os.path.realpath(os.path.join(sProjectRoot, "vaibify", "__init__.py")) == sImported


def _fsSelectInstalledScript(genericDistribution, listRows, sDistributionRoot, sImported):
    listScripts = [listRow for listRow in listRows if listRow[0].split("/")[-1] == _S_EXECUTABLE]
    if len(listScripts) != 1:
        raise OperationJournalBackendError(_S_INSTALLATION_ERROR)
    sRecordPath = listScripts[0][0]
    setScripts = set()
    listSchemes = [None] + [sScheme for sScheme in ("posix_user", "osx_framework_user") if sScheme in sysconfig.get_scheme_names()]
    for sScheme in listSchemes:
        dictPaths = sysconfig.get_paths() if sScheme is None else sysconfig.get_paths(sScheme)
        if any(os.path.realpath(dictPaths[sKey]) == sDistributionRoot for sKey in ("purelib", "platlib")):
            setScripts.add(os.path.join(os.path.realpath(dictPaths["scripts"]), _S_EXECUTABLE))
    if len(setScripts) == 1:
        sSelected = setScripts.pop()
        sRecorded = os.fspath(genericDistribution.locate_file(sRecordPath))
        sRecorded = os.path.join(os.path.realpath(os.path.dirname(sRecorded)), os.path.basename(sRecorded))
        if sRecorded != sSelected:
            raise OperationJournalBackendError(_S_INSTALLATION_ERROR)
        return sSelected
    if not setScripts and sRecordPath in ("../../bin/vaibify-journal", "bin/vaibify-journal"):
        if os.path.realpath(os.path.join(sDistributionRoot, "vaibify", "__init__.py")) == sImported:
            return os.path.join(sDistributionRoot, "bin", _S_EXECUTABLE)
    raise OperationJournalBackendError(_S_INSTALLATION_ERROR)


def _ftStatIdentity(tStat):
    return (
        tStat.st_dev, tStat.st_ino, tStat.st_mode,
        tStat.st_nlink, tStat.st_uid, tStat.st_gid,
        tStat.st_size, tStat.st_mtime_ns, tStat.st_ctime_ns,
    )


def fdictDescribeInstalledBackend():
    """Bind the imported package to exactly one RECORD-owned executable."""
    genericDistribution: importlib.metadata.Distribution
    try:
        sImported = os.path.realpath(vaibify.__file__)
        dictOwners = {}
        for genericDistribution in importlib.metadata.distributions(name="vaibify"):
            if re.sub("[-_.]+", "-", genericDistribution.metadata.get("Name", "")).lower() != "vaibify":
                continue
            if genericDistribution.read_text("RECORD") is None:
                continue
            listRows = _flistReadRecord(genericDistribution)
            listMetadata = [listRow[0] for listRow in listRows if listRow[0].endswith(".dist-info/METADATA")]
            if len(listMetadata) != 1 or not _fbOwnsImportedPackage(genericDistribution, listRows, sImported):
                continue
            sMetadata = os.path.realpath(genericDistribution.locate_file(listMetadata[0]))
            dictOwners[sMetadata] = (genericDistribution, listRows)
        if len(dictOwners) != 1:
            raise OperationJournalBackendError(_S_INSTALLATION_ERROR)
        sMetadata, (genericDistribution, listRows) = next(iter(dictOwners.items()))
        sRoot = os.path.dirname(os.path.dirname(sMetadata))
        sExecutable = _fsSelectInstalledScript(genericDistribution, listRows, sRoot, sImported)
        listScriptRow = next(listRow for listRow in listRows if listRow[0].split("/")[-1] == _S_EXECUTABLE)
        sDigest, sSize = listScriptRow[1:]
        if re.fullmatch(r"sha256=[A-Za-z0-9_-]{43}", sDigest) is None or re.fullmatch(r"0|[1-9][0-9]*", sSize) is None:
            raise OperationJournalBackendError(_S_INSTALLATION_ERROR)
        tStatBefore = _ftStatIdentity(os.lstat(sExecutable))
        if not stat.S_ISREG(tStatBefore[2]) or not os.access(sExecutable, os.X_OK) or tStatBefore[6] != int(sSize):
            raise OperationJournalBackendError(_S_INSTALLATION_ERROR)
        iDescriptor = os.open(sExecutable, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(iDescriptor, "rb") as fileExecutable:
            if _ftStatIdentity(os.fstat(fileExecutable.fileno())) != tStatBefore:
                raise OperationJournalBackendError(_S_INSTALLATION_ERROR)
            hasherExecutable = hashlib.sha256()
            for baChunk in iter(lambda: fileExecutable.read(65536), b""):
                hasherExecutable.update(baChunk)
            if _ftStatIdentity(os.fstat(fileExecutable.fileno())) != tStatBefore:
                raise OperationJournalBackendError(_S_INSTALLATION_ERROR)
        if _ftStatIdentity(os.lstat(sExecutable)) != tStatBefore:
            raise OperationJournalBackendError(_S_INSTALLATION_ERROR)
        sObserved = base64.urlsafe_b64encode(hasherExecutable.digest()).rstrip(b"=").decode("ascii")
        if sDigest != "sha256=" + sObserved:
            raise OperationJournalBackendError(_S_INSTALLATION_ERROR)
        return {"sExecutablePath": sExecutable, "sDistributionRoot": sRoot, "sSha256": hasherExecutable.hexdigest(), "iBytes": tStatBefore[6]}
    except OperationJournalBackendError:
        raise
    except (OSError, ValueError, TypeError, AttributeError, csv.Error) as errorCaught:
        raise OperationJournalBackendError(_S_INSTALLATION_ERROR) from errorCaught


def _fbaEncodeFrame(dictFrame):
    sFrame = json.JSONEncoder(
        sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False,
    ).encode(dictFrame)
    if len(sFrame) >= _I_MAXIMUM_FRAME_BYTES:
        raise OperationJournalBackendInputError(_S_INPUT_ERROR)
    return sFrame.encode("ascii") + b"\n"


def _fnCheckWireScalars(dictFrame):
    listPending = [iter((dictFrame,))]
    while listPending:
        try:
            jsonCurrent = next(listPending[-1])
        except StopIteration:
            listPending.pop()
            continue
        if type(jsonCurrent) is str:
            if len(jsonCurrent) > 128 or not jsonCurrent.isascii():
                raise OperationJournalBackendError(_S_PROTOCOL_ERROR)
        elif type(jsonCurrent) is int:
            _fnRequireUnsigned(jsonCurrent, 999999999)
        elif type(jsonCurrent) is list:
            if set(map(type, jsonCurrent)) == {int}:
                _fnRequireUnsignedList(jsonCurrent, 999999999)
            else:
                listPending.append(iter(jsonCurrent))
        elif type(jsonCurrent) is dict:
            listPending.append(iter(jsonCurrent.values()))
            listPending.append(iter(jsonCurrent.keys()))
        elif jsonCurrent is not None and type(jsonCurrent) is not bool:
            raise OperationJournalBackendError(_S_PROTOCOL_ERROR)


def _fdictRejectDuplicateKeys(listPairs):
    dictValue = {}
    for sKey, jsonValue in listPairs:
        if sKey in dictValue:
            raise ValueError("duplicate protocol key")
        dictValue[sKey] = jsonValue
    return dictValue


def _fnRequireWireBounds(baFrame):
    """Refuse long numbers and deep nesting before the frame is parsed.

    No step may visit single bytes in Python: a frame is checked at every
    journal call, and coverage measurement slows such a loop many times.
    A frame can have 16 MiB, so the steps build few objects. The texts are
    cut out of a str, because joining many pieces of bytes costs far more.
    Eight rounds, each of which removes the innermost pairs, leave nothing
    only if every bracket closes and none is nested deeper than eight levels.
    """
    sPlain = baFrame.decode("latin-1").replace("\\\\", "").replace('\\"', "")
    sBare = re.sub('"[^"]*"', '"', sPlain)
    if sPlain.count('"') % 2 or _RE_WIRE_NUMBER.search(sBare):
        raise OperationJournalBackendError(_S_PROTOCOL_ERROR)
    baBrackets = sBare.encode("latin-1").translate(_BA_CURLY_TO_SQUARE, _BA_NO_BRACKETS)
    for _ in range(8):
        baBrackets = baBrackets.replace(b"[]", b"")
    if baBrackets:
        raise OperationJournalBackendError(_S_PROTOCOL_ERROR)


def _fdictParseFrame(baFrame):
    _fnRequireWireBounds(baFrame)
    try:
        dictFrame = json.loads(baFrame.decode("ascii"), object_pairs_hook=_fdictRejectDuplicateKeys)
        if type(dictFrame) is not dict:
            raise ValueError("protocol frame is not an object")
        _fnCheckWireScalars(dictFrame)
        if _fbaEncodeFrame(dictFrame) != baFrame:
            raise ValueError("noncanonical protocol frame")
        return dictFrame
    except (ValueError, UnicodeError, RecursionError, OperationJournalBackendInputError) as errorCaught:
        raise OperationJournalBackendError(_S_PROTOCOL_ERROR) from errorCaught


def _fbaExchangeFrames(dictBackend, baRequest):
    fDeadline = time.monotonic() + _F_CALL_TIMEOUT_SECONDS
    processChild = None
    try:
        processChild = subprocess.Popen(
            [dictBackend["sExecutablePath"], "--journal-v1"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=dictBackend["sDistributionRoot"], env={"LANG": "C", "LC_ALL": "C"},
            close_fds=True, pass_fds=(),
        )
        for filePipe in (processChild.stdin, processChild.stdout, processChild.stderr):
            os.set_blocking(filePipe.fileno(), False)
        iaReadDescriptors = [processChild.stdout.fileno(), processChild.stderr.fileno()]
        iaWriteDescriptors = []
        baStdout = bytearray()
        baStderr = bytearray()
        iSent = 0
        bProfile = False
        bInputClosed = False
        with selectors.DefaultSelector() as selectorExchange:
            for iDescriptor in iaReadDescriptors:
                selectorExchange.register(iDescriptor, selectors.EVENT_READ)
            while iaReadDescriptors or iaWriteDescriptors or processChild.poll() is None:
                fRemaining = fDeadline - time.monotonic()
                if fRemaining <= 0:
                    raise TimeoutError
                if not iaReadDescriptors and not iaWriteDescriptors and bInputClosed:
                    try:
                        processChild.wait(timeout=fRemaining)
                    except subprocess.TimeoutExpired as errorCaught:
                        raise TimeoutError from errorCaught
                    break
                listReady = selectorExchange.select(min(fRemaining, 0.1))
                iaReadable = [tReady[0].fd for tReady in listReady if tReady[1] & selectors.EVENT_READ]
                iaWritable = [tReady[0].fd for tReady in listReady if tReady[1] & selectors.EVENT_WRITE]
                for iDescriptor in iaWritable:
                    try:
                        iSent += os.write(iDescriptor, baRequest[iSent:iSent + 65536])
                    except BlockingIOError:
                        continue
                    if iSent == len(baRequest):
                        selectorExchange.unregister(iDescriptor)
                        iaWriteDescriptors.clear()
                        processChild.stdin.close()
                        bInputClosed = True
                for iDescriptor in iaReadable:
                    bStdout = iDescriptor == processChild.stdout.fileno()
                    baTarget = baStdout if bStdout else baStderr
                    iCap = _I_MAXIMUM_FRAME_BYTES if bStdout else _I_MAXIMUM_STDERR_BYTES
                    try:
                        baChunk = os.read(iDescriptor, min(65536, iCap - len(baTarget) + 1))
                    except BlockingIOError:
                        continue
                    if not baChunk:
                        selectorExchange.unregister(iDescriptor)
                        iaReadDescriptors.remove(iDescriptor)
                        continue
                    baTarget.extend(baChunk)
                    if len(baTarget) > iCap:
                        raise OperationJournalBackendError(_S_PROTOCOL_ERROR)
                    if not bProfile and bStdout:
                        iNewline = baStdout.find(b"\n")
                        if iNewline == -1:
                            if len(baStdout) > 1024:
                                raise OperationJournalBackendError(_S_PROTOCOL_ERROR)
                        else:
                            dictProfile = _fdictParseFrame(bytes(baStdout[:iNewline + 1]))
                            if iNewline + 1 > 1024 or dictProfile != _DICT_PROFILE or type(dictProfile.get("iProtocolVersion")) is not int:
                                raise OperationJournalBackendError(_S_PROTOCOL_ERROR)
                            bProfile = True
                            iaWriteDescriptors.append(processChild.stdin.fileno())
                            selectorExchange.register(processChild.stdin.fileno(), selectors.EVENT_WRITE)
                if not iaReadDescriptors and not bInputClosed and not iaWriteDescriptors:
                    raise OperationJournalBackendError(_S_PROTOCOL_ERROR)
        if processChild.returncode != 0 or not bProfile or not bInputClosed:
            raise OperationJournalBackendError(_S_PROTOCOL_ERROR)
        return bytes(baStdout[baStdout.find(b"\n") + 1:])
    except TimeoutError as errorCaught:
        raise OperationJournalBackendError(_S_TIMEOUT_ERROR) from errorCaught
    except (OSError, ValueError) as errorCaught:
        sMessage = _S_INSTALLATION_ERROR if processChild is None else _S_PROTOCOL_ERROR
        raise OperationJournalBackendError(sMessage) from errorCaught
    finally:
        if processChild is not None:
            for filePipe in (processChild.stdin, processChild.stdout, processChild.stderr):
                if filePipe is not None:
                    filePipe.close()
            if processChild.poll() is None:
                processChild.kill()
                try:
                    processChild.wait(timeout=_F_SETTLEMENT_SECONDS)
                except subprocess.TimeoutExpired as errorCaught:
                    raise OperationJournalBackendError(_S_PROTOCOL_ERROR) from errorCaught



_SET_RECORD_STRING_FIELDS = frozenset({
    "sState", "sKind", "sTarget", "sPreparedIso", "sInFlightIso",
    "sDockerExecId", "sDockerContainerId", "sReservationLabel",
    "sExpectedSha256", "sPriorSha256", "sNote",
})
_SET_RECORD_INTEGER_FIELDS = frozenset({"iHolderPid", "iHolderProcessGroup", "iOwnerGeneration"})
_SET_REQUIRED_RECORD_FIELDS = frozenset({"sState", "sKind", "sTarget", "sPreparedIso"})


def _fnRequireOperationsShape(dictOperations):
    """Require the closed reply ABI, without deciding record state/admission."""
    if type(dictOperations) is not dict or len(dictOperations) > 128:
        raise OperationJournalBackendError(_S_PROTOCOL_ERROR)
    for sOperationId, dictRecord in dictOperations.items():
        if type(sOperationId) is not str or not 0 < len(sOperationId) <= 512 or type(dictRecord) is not dict:
            raise OperationJournalBackendError(_S_PROTOCOL_ERROR)
        if not _SET_REQUIRED_RECORD_FIELDS <= set(dictRecord) or not set(dictRecord) <= (_SET_RECORD_STRING_FIELDS | _SET_RECORD_INTEGER_FIELDS):
            raise OperationJournalBackendError(_S_PROTOCOL_ERROR)
        for sField, jsonValue in dictRecord.items():
            if sField in _SET_RECORD_STRING_FIELDS:
                if type(jsonValue) is not str or len(jsonValue) > 512:
                    raise OperationJournalBackendError(_S_PROTOCOL_ERROR)
            elif type(jsonValue) is not int:
                raise OperationJournalBackendError(_S_PROTOCOL_ERROR)


def _fnValidateResponse(sOperation, listArguments, sDisposition, listValues):
    if sOperation == "classify":
        if sDisposition == "classify" and len(listValues) == 3:
            sState, dictOperations, sDetail = listValues
            if type(sState) is str and sState in ("valid", "malformed", "requiresUpgrade") and type(dictOperations) is dict and type(sDetail) is str:
                if sState == "valid" and not sDetail:
                    _fnRequireOperationsShape(dictOperations)
                    return
                if sState != "valid" and not dictOperations:
                    return
    elif sDisposition == "remove" and sOperation == "settle" and not listValues:
        return
    elif sDisposition == "write" and len(listValues) == 1:
        dictPayload = listValues[0]
        if type(dictPayload) is dict and set(dictPayload) == {"iSchemaVersion", "sContainerName", "dictOperations"}:
            if type(dictPayload["iSchemaVersion"]) is int and dictPayload["iSchemaVersion"] == 1 and type(dictPayload["sContainerName"]) is str and dictPayload["sContainerName"] == listArguments[0]["sContainerName"]:
                _fnRequireOperationsShape(dictPayload["dictOperations"])
                return
    elif sDisposition == "refuse" and len(listValues) == 2:
        sReason, dictContext = listValues
        dictKeys = {
            "empty-holder-identity": (set(), ("amend",)),
            "operation-missing": ({"sOperationId"}, ("amend", "cancel", "poison", "settle")),
            "not-in-flight": ({"sOperationId", "sState"}, ("amend", "cancel")),
            "holder-identity-changed": ({"sOperationId", "sIdentityKey"}, ("amend",)),
            "needs-reconciliation": ({"sOperationId"}, ("settle",)),
        }
        if type(sReason) is str and sReason in dictKeys and type(dictContext) is dict:
            setKeys, saOperations = dictKeys[sReason]
            if set(dictContext) == setKeys and sOperation in saOperations and all(type(sValue) is str for sValue in dictContext.values()):
                if setKeys and dictContext["sOperationId"] != listArguments[1]:
                    raise OperationJournalBackendError(_S_PROTOCOL_ERROR)
                if sReason == "not-in-flight" and dictContext["sState"] != listArguments[0]["dictOperations"][listArguments[1]]["sState"]:
                    raise OperationJournalBackendError(_S_PROTOCOL_ERROR)
                if sReason == "holder-identity-changed" and dictContext["sIdentityKey"] not in listArguments[2]:
                    raise OperationJournalBackendError(_S_PROTOCOL_ERROR)
                return
    raise OperationJournalBackendError(_S_PROTOCOL_ERROR)


def ftCallBackend(sOperation, listValues):
    """Make exactly one associated, bounded request to the owned artifact."""
    if type(sOperation) is not str or sOperation not in _DICT_ARITIES or type(listValues) is not list or len(listValues) != _DICT_ARITIES[sOperation]:
        raise OperationJournalBackendInputError(_S_INPUT_ERROR)
    dictBudget = _fdictCreateBudget()
    dictBody = {"iProtocolVersion": 1, "sOperation": sOperation, "listValues": [_flistEncodeValue(jsonValue, dictBudget) for jsonValue in listValues]}
    sDigest = hashlib.sha256(_fbaEncodeFrame(dictBody)).hexdigest()
    baRequest = _fbaEncodeFrame(dict(dictBody, sRequestSha256=sDigest))
    if len(baRequest) > _I_MAXIMUM_FRAME_BYTES:
        raise OperationJournalBackendInputError(_S_INPUT_ERROR)
    dictReply = _fdictParseFrame(_fbaExchangeFrames(fdictDescribeInstalledBackend(), baRequest))
    if set(dictReply) != {"iProtocolVersion", "sRequestSha256", "sDisposition", "listValues"} or type(dictReply["iProtocolVersion"]) is not int or dictReply["iProtocolVersion"] != 1 or dictReply["sRequestSha256"] != sDigest or type(dictReply["sDisposition"]) is not str or type(dictReply["listValues"]) is not list:
        raise OperationJournalBackendError(_S_PROTOCOL_ERROR)
    dictBudget = _fdictCreateBudget()
    try:
        listDecoded = [_fjsonDecodeValue(listTokens, dictBudget) for listTokens in dictReply["listValues"]]
    except OperationJournalBackendInputError as errorCaught:
        raise OperationJournalBackendError(_S_PROTOCOL_ERROR) from errorCaught
    try:
        _fnValidateResponse(sOperation, listValues, dictReply["sDisposition"], listDecoded)
    except (KeyError, TypeError, IndexError) as errorCaught:
        raise OperationJournalBackendError(_S_PROTOCOL_ERROR) from errorCaught
    return dictReply["sDisposition"], listDecoded


async def fgenericAwaitJournalIo(fgenericCall, *args, **kwargs):
    """Keep submitted journal work owned until it actually finishes."""
    taskJournal = asyncio.create_task(asyncio.to_thread(fgenericCall, *args, **kwargs))
    bCancelled = False
    while not taskJournal.done():
        try:
            await asyncio.shield(taskJournal)
        except asyncio.CancelledError:
            bCancelled = True
        except BaseException:
            break
    if bCancelled:
        try:
            taskJournal.result()
        finally:
            raise asyncio.CancelledError
    return taskJournal.result()
