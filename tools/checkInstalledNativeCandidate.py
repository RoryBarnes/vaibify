"""Trusted installed-candidate checks; no production resolver or user path selection.

The journal bridge remains fixed to vaibify-journal. This checker authenticates
only vaibify-native-candidate in the same imported distribution, then exercises
its existing pure CLI. It proves neither HTTP nor native public aliases.
"""

import base64
import csv
import email.parser
import hashlib
import importlib.metadata
import io
import json
import os
from pathlib import Path
import platform
import re
import runpy
import stat
import struct
import subprocess
import sys
import sysconfig
import zipfile

import vaibify
from vaibify.config import journalRustBridge


_S_CANDIDATE = "vaibify-native-candidate"
_SET_NATIVE_NAMES = frozenset({"vaibify-journal", _S_CANDIDATE})
_DICT_NATIVE_METADATA = runpy.run_path(str(Path(__file__).resolve().parent.parent / "nativeExecutableMetadata.py"))


def _ftReadNativeHeader(baHeader):
    if len(baHeader) >= 64 and baHeader[:7] == b"\x7fELF\x02\x01\x01":
        iKind, iMachine = struct.unpack_from("<HH", baHeader, 16)
        if iKind in (2, 3) and iMachine in (62, 183):
            return "ELF64LE", {62: "x86_64", 183: "arm64"}[iMachine]
    if len(baHeader) >= 32:
        tHeader = struct.unpack_from("<8I", baHeader)
        if tHeader[0] == 0xFEEDFACF and tHeader[3] == 2 and tHeader[1] in (0x01000007, 0x0100000C):
            return "MachO64LE", {0x01000007: "x86_64", 0x0100000C: "arm64"}[tHeader[1]]
    raise ValueError("Native payload must be a supported thin ELF64 or Mach-O executable")


def _fnRequireNativeHost(tPlatform):
    sArchitecture = {"x86_64": "x86_64", "arm64": "arm64", "aarch64": "arm64"}.get(platform.machine())
    sFormat = {"linux": "ELF64LE", "darwin": "MachO64LE"}.get(sys.platform)
    if tPlatform != (sFormat, sArchitecture) or sFormat is None or sArchitecture is None:
        raise ValueError("Native executable CPU or format does not match this installed host")


def _fdictReadExecutable(pathExecutable):
    tBefore = journalRustBridge._ftStatIdentity(os.lstat(pathExecutable))
    if not stat.S_ISREG(tBefore[2]) or not tBefore[2] & 0o111 or tBefore[3] != 1:
        raise ValueError("Installed native executable must be a single-link regular executable")
    iDescriptor = os.open(pathExecutable, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(iDescriptor, "rb") as fileExecutable:
        if journalRustBridge._ftStatIdentity(os.fstat(fileExecutable.fileno())) != tBefore:
            raise ValueError("Installed native executable changed before reading")
        baHeader = fileExecutable.read(64)
        hasherExecutable = hashlib.sha256(baHeader)
        for baChunk in iter(lambda: fileExecutable.read(65536), b""):
            hasherExecutable.update(baChunk)
        tMacMinimum = None
        if baHeader[:4] == bytes.fromhex("cffaedfe"):
            fileExecutable.seek(0)
            _, tMacMinimum = _DICT_NATIVE_METADATA["ftReadMacExecutablePlatform"](fileExecutable, tBefore[6])
        if journalRustBridge._ftStatIdentity(os.fstat(fileExecutable.fileno())) != tBefore:
            raise ValueError("Installed native executable changed during reading")
    if journalRustBridge._ftStatIdentity(os.lstat(pathExecutable)) != tBefore:
        raise ValueError("Installed native executable changed after reading")
    sFormat, sArchitecture = _ftReadNativeHeader(baHeader)
    _fnRequireNativeHost((sFormat, sArchitecture))
    return {"sSha256": hasherExecutable.hexdigest(), "iBytes": tBefore[6],
            "iExecutableMode": stat.S_IMODE(tBefore[2]),
            "sFormat": sFormat, "sArchitecture": sArchitecture, "tMacMinimum": tMacMinimum}


def _ftReadOwnedDistribution():
    sImported = os.path.realpath(vaibify.__file__)
    dictOwners = {}
    for genericDistribution in importlib.metadata.distributions(name="vaibify"):
        if re.sub("[-_.]+", "-", genericDistribution.metadata.get("Name", "")).lower() != "vaibify":
            continue
        if genericDistribution.read_text("RECORD") is None:
            continue
        listRows = journalRustBridge._flistReadRecord(genericDistribution)
        listMetadata = [listRow[0] for listRow in listRows if listRow[0].endswith(".dist-info/METADATA")]
        if len(listMetadata) == 1 and journalRustBridge._fbOwnsImportedPackage(genericDistribution, listRows, sImported):
            sMetadata = os.path.realpath(genericDistribution.locate_file(listMetadata[0]))
            dictOwners[sMetadata] = (genericDistribution, listRows)
    if len(dictOwners) != 1:
        raise ValueError("Candidate requires exactly one distribution owning the imported package")
    sMetadata, (genericDistribution, listRows) = next(iter(dictOwners.items()))
    return genericDistribution, listRows, sMetadata, sImported


def _fsSelectCandidatePath(genericDistribution, listRows, sRoot, sImported):
    listScripts = [listRow for listRow in listRows if listRow[0].split("/")[-1] == _S_CANDIDATE]
    if len(listScripts) != 1:
        raise ValueError("Candidate requires one unique owning RECORD row")
    sRecordedPath = listScripts[0][0]
    setScripts = set()
    listSchemes = [None] + [sScheme for sScheme in ("posix_user", "osx_framework_user") if sScheme in sysconfig.get_scheme_names()]
    for sScheme in listSchemes:
        dictPaths = sysconfig.get_paths() if sScheme is None else sysconfig.get_paths(sScheme)
        if any(os.path.realpath(dictPaths[sKey]) == sRoot for sKey in ("purelib", "platlib")):
            setScripts.add(os.path.join(os.path.realpath(dictPaths["scripts"]), _S_CANDIDATE))
    if len(setScripts) == 1:
        sSelected = setScripts.pop()
        sRecorded = os.fspath(genericDistribution.locate_file(sRecordedPath))
        sRecorded = os.path.join(os.path.realpath(os.path.dirname(sRecorded)), os.path.basename(sRecorded))
        if sSelected != sRecorded:
            raise ValueError("Candidate RECORD path does not match the normal install scheme")
        return sSelected
    if not setScripts and sRecordedPath in ("../../bin/" + _S_CANDIDATE, "bin/" + _S_CANDIDATE):
        if os.path.realpath(os.path.join(sRoot, "vaibify", "__init__.py")) == sImported:
            return os.path.join(sRoot, "bin", _S_CANDIDATE)
    raise ValueError("Candidate RECORD path is outside the owning install scheme")


def fdictDescribeInstalledCandidate():
    genericDistribution, listRows, sMetadata, sImported = _ftReadOwnedDistribution()
    sRoot = os.path.dirname(os.path.dirname(sMetadata))
    sExecutable = _fsSelectCandidatePath(genericDistribution, listRows, sRoot, sImported)
    listRow = next(listRow for listRow in listRows if listRow[0].split("/")[-1] == _S_CANDIDATE)
    sDigest, sSize = listRow[1:]
    if re.fullmatch(r"sha256=[A-Za-z0-9_-]{43}", sDigest) is None or re.fullmatch(r"0|[1-9][0-9]*", sSize) is None:
        raise ValueError("Candidate RECORD digest or byte count is not canonical")
    dictFile = _fdictReadExecutable(Path(sExecutable))
    sObserved = base64.urlsafe_b64encode(bytes.fromhex(dictFile["sSha256"])).rstrip(b"=").decode("ascii")
    if sDigest != "sha256=" + sObserved or int(sSize) != dictFile["iBytes"]:
        raise ValueError("Installed candidate bytes do not match the owning RECORD")
    return {"sExecutablePath": sExecutable, "sDistributionRoot": sRoot,
            "sMetadataPath": sMetadata, **dictFile}


def fdictReadWheelNativePayloads(pathWheel):
    with zipfile.ZipFile(pathWheel) as fileArchive:
        listNames = fileArchive.namelist()
        if len(listNames) != len(set(listNames)):
            raise ValueError("Wheel has duplicate member names")
        listExecutables = [sName for sName in listNames if re.fullmatch(r"vaibify-[^/]+\.data/scripts/[^/]+", sName)]
        listMetadata = [sName for sName in listNames if re.fullmatch(r"vaibify-[^/]+\.dist-info/WHEEL", sName)]
        if len(listExecutables) != 2 or {sName.rsplit("/", 1)[-1] for sName in listExecutables} != _SET_NATIVE_NAMES or len(listMetadata) != 1:
            raise ValueError("Wheel requires exactly the two native scripts and unique metadata")
        sRecord = listMetadata[0].rsplit("/", 1)[0] + "/RECORD"
        listRows = list(csv.reader(io.StringIO(fileArchive.read(sRecord).decode("utf-8")), strict=True))
        if any(len(listRow) != 3 for listRow in listRows) or len({listRow[0] for listRow in listRows}) != len(listRows):
            raise ValueError("Wheel RECORD has malformed or duplicate rows")
        dictRows = {listRow[0]: listRow for listRow in listRows}
        dictPayloads = {}
        for sExecutable in listExecutables:
            recordMember = fileArchive.getinfo(sExecutable)
            iMode = recordMember.external_attr >> 16
            if not stat.S_ISREG(iMode) or not iMode & 0o111:
                raise ValueError("Wheel native script must be a regular executable")
            with fileArchive.open(recordMember) as fileExecutable:
                baHeader = fileExecutable.read(64)
                hasherExecutable = hashlib.sha256(baHeader)
                iBytes = len(baHeader)
                for baChunk in iter(lambda: fileExecutable.read(65536), b""):
                    iBytes += len(baChunk)
                    hasherExecutable.update(baChunk)
                tMacMinimum = None
                if baHeader[:4] == bytes.fromhex("cffaedfe"):
                    fileExecutable.seek(0)
                    _, tMacMinimum = _DICT_NATIVE_METADATA["ftReadMacExecutablePlatform"](fileExecutable, recordMember.file_size)
            sDigest = base64.urlsafe_b64encode(hasherExecutable.digest()).rstrip(b"=").decode("ascii")
            if iBytes != recordMember.file_size or dictRows.get(sExecutable) != [sExecutable, "sha256=" + sDigest, str(iBytes)]:
                raise ValueError("Wheel native script does not match its RECORD")
            sFormat, sArchitecture = _ftReadNativeHeader(baHeader)
            _fnRequireNativeHost((sFormat, sArchitecture))
            dictPayloads[sExecutable.rsplit("/", 1)[-1]] = {"sSha256": hasherExecutable.hexdigest(),
                "iBytes": iBytes, "iExecutableMode": stat.S_IMODE(iMode),
                "sFormat": sFormat, "sArchitecture": sArchitecture, "tMacMinimum": tMacMinimum}
        dictMetadata = email.parser.Parser().parsestr(fileArchive.read(listMetadata[0]).decode("utf-8"))
        listTags = dictMetadata.get_all("Tag", [])
        sArchitecture = dictPayloads[_S_CANDIDATE]["sArchitecture"]
        sTagArchitecture = "aarch64" if sys.platform == "linux" and sArchitecture == "arm64" else sArchitecture
        sPlatformPattern = (r"macosx_([0-9]+)_([0-9]+)_" if sys.platform == "darwin"
                            else r"(?:linux|manylinux_[0-9]+_[0-9]+)_") + sTagArchitecture
        if dictMetadata.get("Root-Is-Purelib") != "false" or not listTags:
            raise ValueError("Wheel must declare non-pure native tags")
        for sTag in listTags:
            matchTag = re.fullmatch(r"[^-\s]+-[^-\s]+-" + sPlatformPattern, sTag)
            if matchTag is None:
                raise ValueError("Wheel tags do not describe these native payloads")
            if sys.platform == "darwin":
                tMinimum = max(dictPayload["tMacMinimum"] for dictPayload in dictPayloads.values())
                tMinimum = (tMinimum[0], 0) if tMinimum[0] > 10 else tMinimum
                if (int(matchTag[1]), int(matchTag[2])) < tMinimum:
                    raise ValueError("Wheel macOS tag understates a native executable minimum")
    return dictPayloads


def fnRequireInstalledPairMatchesWheel(dictJournal, dictCandidate, pathWheel):
    dictPayloads = fdictReadWheelNativePayloads(pathWheel)
    for sName, dictOrigin in (("vaibify-journal", dictJournal), (_S_CANDIDATE, dictCandidate)):
        dictActual = _fdictReadExecutable(Path(dictOrigin["sExecutablePath"]))
        if dictActual != dictPayloads[sName] or dictActual["sSha256"] != dictOrigin["sSha256"]:
            raise ValueError("Installed native bytes, CPU or mode differ from the selected wheel")


def fdictObserveInstalledCandidate():
    pathCheckerRoot = Path(__file__).resolve().parent.parent
    try:
        Path.cwd().resolve().relative_to(pathCheckerRoot)
    except ValueError:
        pass
    else:
        raise ValueError("Run the installed candidate witness outside its source checkout")
    dictOrigin = fdictDescribeInstalledCandidate()
    listCases = [
        (["step-labels", "A", "I", "A"], b"", 0, b"A01 I01 A02\n", b""),
        (["step-name", "  Alpha Beta  "], b"", 0, b"Alpha Beta\nAlphaBeta\n", b""),
        (["workflow-dependencies"], b'{"listSteps":[]}', 0,
         b'{"iStepCount":0,"listEdges":[],"listReverseOrder":[],"sOrderPolicy":"ascending-adjacency-kahn-fifo-reversed"}\n', b""),
        (["step-labels", "wrong"], b"", 64, b"", b"step kind must be A or I\n"),
    ]
    listCommands = []
    for saArguments, baInput, iExpected, baOutput, baError in listCases:
        try:
            resultChild = subprocess.run([dictOrigin["sExecutablePath"], *saArguments],
                input=baInput, capture_output=True, timeout=15, check=False)
        except subprocess.TimeoutExpired as errorTimeout:
            raise RuntimeError(json.dumps({"sState":"CANDIDATE_COMMAND_TIMEOUT",
                "saArguments":saArguments,"sStdoutHex":(errorTimeout.stdout or b"").hex(),
                "sStderrHex":(errorTimeout.stderr or b"").hex()})) from errorTimeout
        dictCommand = {"saArguments":saArguments,"iExitCode":resultChild.returncode,
            "sStdinHex":baInput.hex(),"sStdoutHex":resultChild.stdout.hex(),"sStderrHex":resultChild.stderr.hex()}
        listCommands.append(dictCommand)
        if (resultChild.returncode, resultChild.stdout, resultChild.stderr) != (iExpected, baOutput, baError):
            raise RuntimeError("Installed candidate literal command failed: " + json.dumps(dictCommand))
    return {"sState":"ACTUAL_INSTALLED_PURE_CANDIDATE_SUBSET_PASS",
            "dictOrigin":dictOrigin,"listCommands":listCommands,
            "bNativeHttpOrPublicAliasesClaimed":False}
