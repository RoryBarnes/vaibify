"""Owned real files and wheel metadata; inert fixture binaries are never executed."""

import base64
import csv
import hashlib
import importlib.metadata
import io
import json
import os
from pathlib import Path
import platform
import stat
import struct
import sys
import zipfile

import pytest
from tools import checkInstalledNativeCandidate as moduleCandidate


def _fbaNativeFixtureHeader():
    if sys.platform == "darwin":
        iCpu = 0x0100000C if platform.machine() == "arm64" else 0x01000007
        iMinimum = 0x000b0000 if iCpu == 0x0100000C else 0x000a0d00
        return (struct.pack("<8I", 0xFEEDFACF, iCpu, 0, 2, 1, 24, 0, 0)
                + struct.pack("<6I", 0x32, 24, 1, iMinimum, 0x000f0500, 0))
    baHeader = bytearray(64)
    baHeader[:7] = b"\x7fELF\x02\x01\x01"
    struct.pack_into("<HH", baHeader, 16, 2, 183 if platform.machine() == "aarch64" else 62)
    return bytes(baHeader)


def _fnSaveRecord(dictFixture):
    fileRecord = io.StringIO(newline="")
    csv.writer(fileRecord, lineterminator="\n").writerows(dictFixture["listRows"])
    (dictFixture["pathMetadata"] / "RECORD").write_text(fileRecord.getvalue())


@pytest.fixture(name="dictCandidateOrigin")
def fdictCreateCandidateOrigin(tmp_path, monkeypatch):
    pathRoot = tmp_path / "owned" / "deep" / "target"
    pathImported = pathRoot / "vaibify" / "__init__.py"
    pathImported.parent.mkdir(parents=True)
    pathImported.write_bytes(b"# inert owned import identity\n")
    pathMetadata = pathRoot / "vaibify-0.fixture.dist-info"
    pathMetadata.mkdir()
    (pathMetadata / "METADATA").write_text("Metadata-Version: 2.1\nName: vaibify\nVersion: 0+fixture\n")
    pathExecutable = pathRoot / "bin" / "vaibify-native-candidate"
    pathExecutable.parent.mkdir()
    baExecutable = _fbaNativeFixtureHeader() + b"inert candidate, never launched\n"
    pathExecutable.write_bytes(baExecutable)
    pathExecutable.chmod(0o755)
    sHash = base64.urlsafe_b64encode(hashlib.sha256(baExecutable).digest()).rstrip(b"=").decode("ascii")
    dictFixture = {"pathRoot":pathRoot,"pathImported":pathImported,"pathMetadata":pathMetadata,
        "pathExecutable":pathExecutable,"baExecutable":baExecutable,"listRows":[
        ["vaibify/__init__.py","",""],["vaibify-0.fixture.dist-info/METADATA","",""],
        ["../../bin/vaibify-native-candidate","sha256="+sHash,str(len(baExecutable))],
        ["vaibify-0.fixture.dist-info/RECORD","",""]]}
    _fnSaveRecord(dictFixture)
    fiterOriginal = importlib.metadata.distributions
    def fiterDiscoverOwnedMetadata(**dictKeywords):
        assert dictKeywords == {"name":"vaibify"}
        return fiterOriginal(path=[str(pathRoot)],name="vaibify")
    monkeypatch.setattr(moduleCandidate.importlib.metadata,"distributions",fiterDiscoverOwnedMetadata)
    monkeypatch.setattr(moduleCandidate.vaibify,"__file__",str(pathImported))
    return dictFixture


def testCandidateSelectsOnlyItsRealRecordOwnedTargetBin(dictCandidateOrigin):
    pathOutside = (dictCandidateOrigin["pathRoot"] / "../../bin/vaibify-native-candidate").resolve()
    pathOutside.parent.mkdir(parents=True)
    pathOutside.write_bytes(b"foreign stale file must never run")
    pathOutside.chmod(0o755)
    dictObserved = moduleCandidate.fdictDescribeInstalledCandidate()
    assert Path(dictObserved["sExecutablePath"]) == dictCandidateOrigin["pathExecutable"]
    assert dictObserved["sSha256"] == hashlib.sha256(dictCandidateOrigin["baExecutable"]).hexdigest()
    assert dictObserved["iBytes"] == len(dictCandidateOrigin["baExecutable"])
    assert dictObserved["iExecutableMode"] == 0o755
    assert pathOutside.read_bytes() == b"foreign stale file must never run"


@pytest.mark.parametrize("sChange", ["missing","duplicate","hash","size","canonical-size","same-size","symlink","directory","mode","foreign-path","foreign-import","missing-record"])
def testActualCandidateOriginRefusalsPrecedeAnyChild(dictCandidateOrigin, monkeypatch, tmp_path, sChange):
    pathCandidate = dictCandidateOrigin["pathExecutable"]
    if sChange == "missing":
        pathCandidate.unlink()
    elif sChange == "duplicate":
        dictCandidateOrigin["listRows"].append(list(dictCandidateOrigin["listRows"][2]))
    elif sChange == "hash":
        dictCandidateOrigin["listRows"][2][1] = "sha256=" + "A" * 43
    elif sChange == "size":
        dictCandidateOrigin["listRows"][2][2] = str(len(dictCandidateOrigin["baExecutable"]) + 1)
    elif sChange == "canonical-size":
        dictCandidateOrigin["listRows"][2][2] = "0" + str(len(dictCandidateOrigin["baExecutable"]))
    elif sChange == "same-size":
        pathCandidate.write_bytes(dictCandidateOrigin["baExecutable"][:-1] + b"!")
    elif sChange == "symlink":
        pathForeign = tmp_path / "foreign-same-bytes"
        pathForeign.write_bytes(dictCandidateOrigin["baExecutable"])
        pathForeign.chmod(0o755)
        pathCandidate.unlink()
        pathCandidate.symlink_to(pathForeign)
    elif sChange == "directory":
        pathCandidate.unlink()
        pathCandidate.mkdir()
    elif sChange == "mode":
        pathCandidate.chmod(0o600)
    elif sChange == "foreign-path":
        dictCandidateOrigin["listRows"][2][0] = "../../../foreign/vaibify-native-candidate"
    elif sChange == "foreign-import":
        monkeypatch.setattr(moduleCandidate.vaibify,"__file__",str(tmp_path / "foreign-import.py"))
    else:
        (dictCandidateOrigin["pathMetadata"] / "RECORD").unlink()
    if sChange != "missing-record":
        _fnSaveRecord(dictCandidateOrigin)
    listChildren = []
    def fgenericRefuseChild(*args, **kwargs):
        listChildren.append((args,kwargs))
        raise AssertionError("an unauthenticated fixture executable was launched")
    monkeypatch.setattr(moduleCandidate.subprocess,"run",fgenericRefuseChild)
    monkeypatch.chdir(tmp_path)
    with pytest.raises((ValueError,OSError,moduleCandidate.journalRustBridge.OperationJournalBackendError)):
        moduleCandidate.fdictObserveInstalledCandidate()
    assert listChildren == []


def _fpathWriteNativeWheel(pathRoot, sChange="valid"):
    baHeader = _fbaNativeFixtureHeader()
    dictFiles = {"vaibify-0.data/scripts/vaibify-journal":baHeader+b"journal\n",
                 "vaibify-0.data/scripts/vaibify-native-candidate":baHeader+b"candidate\n"}
    if sChange == "third":
        dictFiles["vaibify-0.data/scripts/foreign"] = baHeader
    if sChange == "missing":
        del dictFiles["vaibify-0.data/scripts/vaibify-native-candidate"]
    sArchitecture = "arm64" if platform.machine() in ("arm64","aarch64") else "x86_64"
    sPlatform = "macosx_11_0_" if sys.platform == "darwin" else "manylinux_2_35_"
    dictFiles["vaibify-0.dist-info/WHEEL"] = ("Wheel-Version: 1.0\nRoot-Is-Purelib: false\nTag: cp39-cp39-"+sPlatform+("aarch64" if sys.platform == "linux" and sArchitecture == "arm64" else sArchitecture)+"\n").encode()
    if sChange == "tag":
        dictFiles["vaibify-0.dist-info/WHEEL"] = b"Root-Is-Purelib: false\nTag: cp39-cp39-notlinux_x86_64\n"
    listRows = [[sName,"sha256="+base64.urlsafe_b64encode(hashlib.sha256(baData).digest()).rstrip(b"=").decode(),str(len(baData))] for sName,baData in dictFiles.items()]
    if sChange == "duplicate-record":
        listRows.append(list(listRows[1]))
    if sChange == "wrong-digest":
        listRows[1][1] = "sha256=" + "A"*43
    fileRecord = io.StringIO(newline="")
    csv.writer(fileRecord,lineterminator="\n").writerows(listRows)
    dictFiles["vaibify-0.dist-info/RECORD"] = fileRecord.getvalue().encode()
    pathWheel = pathRoot / "native.whl"
    with zipfile.ZipFile(pathWheel,"w") as fileArchive:
        for sName,baData in dictFiles.items():
            recordMember = zipfile.ZipInfo(sName)
            iMode = 0o600 if sChange == "mode" and sName.endswith("native-candidate") else 0o755
            recordMember.external_attr = (stat.S_IFREG | iMode) << 16
            fileArchive.writestr(recordMember,baData)
    return pathWheel


def testActualWheelRecordAuthenticatesBothDistinctPayloads(tmp_path):
    pathWheel = _fpathWriteNativeWheel(tmp_path)
    dictPayloads = moduleCandidate.fdictReadWheelNativePayloads(pathWheel)
    assert set(dictPayloads) == {"vaibify-journal","vaibify-native-candidate"}
    assert dictPayloads["vaibify-journal"]["sSha256"] != dictPayloads["vaibify-native-candidate"]["sSha256"]
    assert all(dictPayload["iExecutableMode"] == 0o755 for dictPayload in dictPayloads.values())


@pytest.mark.parametrize("sChange", ["third","missing","duplicate-record","wrong-digest","mode","tag"])
def testRealWheelFilesRejectMalformedNativePair(tmp_path,sChange):
    pathWheel = _fpathWriteNativeWheel(tmp_path,sChange)
    with pytest.raises(ValueError):
        moduleCandidate.fdictReadWheelNativePayloads(pathWheel)



def testInstalledPairMustMatchTheExactWheelBytesAndModes(tmp_path):
    pathWheel = _fpathWriteNativeWheel(tmp_path)
    dictOrigins = {}
    with zipfile.ZipFile(pathWheel) as fileArchive:
        for sName in ("vaibify-journal", "vaibify-native-candidate"):
            pathExecutable = tmp_path / sName
            baExecutable = fileArchive.read("vaibify-0.data/scripts/" + sName)
            pathExecutable.write_bytes(baExecutable)
            pathExecutable.chmod(0o755)
            dictOrigins[sName] = {"sExecutablePath":str(pathExecutable),
                "sSha256":hashlib.sha256(baExecutable).hexdigest()}
    moduleCandidate.fnRequireInstalledPairMatchesWheel(
        dictOrigins["vaibify-journal"],dictOrigins["vaibify-native-candidate"],pathWheel)
    pathCandidate = Path(dictOrigins["vaibify-native-candidate"]["sExecutablePath"])
    baOriginal = pathCandidate.read_bytes()
    pathCandidate.write_bytes(baOriginal[:-1] + b"!")
    with pytest.raises(ValueError):
        moduleCandidate.fnRequireInstalledPairMatchesWheel(
            dictOrigins["vaibify-journal"],dictOrigins["vaibify-native-candidate"],pathWheel)
    pathCandidate.write_bytes(baOriginal)
    pathCandidate.chmod(0o700)
    with pytest.raises(ValueError):
        moduleCandidate.fnRequireInstalledPairMatchesWheel(
            dictOrigins["vaibify-journal"],dictOrigins["vaibify-native-candidate"],pathWheel)



@pytest.mark.parametrize("sRecordMode", ["normal-match", "parent-bin-mismatch", "local-bin-mismatch"])
def testNormalSchemeCannotFallThroughToAValidWrongPlaceFile(
    dictCandidateOrigin, monkeypatch, tmp_path, sRecordMode,
):
    pathRoot = dictCandidateOrigin["pathRoot"]
    pathNormal = tmp_path / "normal-scheme" / "scripts" / "vaibify-native-candidate"
    pathFallback = dictCandidateOrigin["pathExecutable"]
    pathParentRecord = (pathRoot / "../../bin/vaibify-native-candidate").resolve()
    assert len({pathNormal.resolve(), pathParentRecord, pathFallback.resolve()}) == 3
    for pathExecutable in (pathNormal, pathParentRecord):
        pathExecutable.parent.mkdir(parents=True, exist_ok=True)
        pathExecutable.write_bytes(dictCandidateOrigin["baExecutable"])
        pathExecutable.chmod(0o755)
    assert all(hashlib.sha256(pathExecutable.read_bytes()).hexdigest()
               == hashlib.sha256(dictCandidateOrigin["baExecutable"]).hexdigest()
               for pathExecutable in (pathNormal, pathParentRecord, pathFallback))
    dictPaths = {"purelib":str(pathRoot), "platlib":str(pathRoot), "scripts":str(pathNormal.parent)}
    def fdictReadNormalScheme(*args, **kwargs):
        assert args == () and kwargs == {}
        return dictPaths.copy()
    monkeypatch.setattr(moduleCandidate.sysconfig,"get_scheme_names",lambda: ())
    monkeypatch.setattr(moduleCandidate.sysconfig,"get_paths",fdictReadNormalScheme)
    dictRecordPaths = {"normal-match":os.path.relpath(pathNormal,pathRoot),
        "parent-bin-mismatch":"../../bin/vaibify-native-candidate",
        "local-bin-mismatch":"bin/vaibify-native-candidate"}
    dictCandidateOrigin["listRows"][2][0] = dictRecordPaths[sRecordMode]
    _fnSaveRecord(dictCandidateOrigin)
    pathRecorded = (pathRoot / dictRecordPaths[sRecordMode]).resolve()
    listChildren = []
    def fnRefuseUnexpectedChild(*args, **kwargs):
        listChildren.append((args,kwargs))
        raise AssertionError("normal-scheme mismatch reached a child launch")
    monkeypatch.setattr(moduleCandidate.subprocess,"run",fnRefuseUnexpectedChild)
    monkeypatch.chdir(tmp_path)
    if sRecordMode == "normal-match":
        assert pathRecorded == pathNormal.resolve() and pathRecorded != pathFallback.resolve()
        dictObserved = moduleCandidate.fdictDescribeInstalledCandidate()
        assert Path(dictObserved["sExecutablePath"]).resolve() == pathNormal.resolve()
        assert Path(dictObserved["sExecutablePath"]).resolve() != pathFallback.resolve()
        assert dictObserved["sSha256"] == hashlib.sha256(dictCandidateOrigin["baExecutable"]).hexdigest()
    else:
        assert pathRecorded != pathNormal.resolve()
        if sRecordMode == "parent-bin-mismatch":
            assert len({pathNormal.resolve(),pathRecorded,pathFallback.resolve()}) == 3
        with pytest.raises(ValueError):
            moduleCandidate.fdictObserveInstalledCandidate()
    assert listChildren == []
    assert pathFallback.read_bytes() == dictCandidateOrigin["baExecutable"]
    assert pathParentRecord.read_bytes() == dictCandidateOrigin["baExecutable"]
