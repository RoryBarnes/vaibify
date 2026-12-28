"""Real owned metadata/file adversaries for the installed-origin selector.

These fixtures exercise RECORD authentication and path ownership only. Their
inert executable bytes are never launched and do not prove a working install;
the installed-distribution witness separately launches the real Rust artifact.
"""

import base64
import csv
import hashlib
import importlib.metadata
import io
import pathlib

import pytest

from vaibify.config import journalRustBridge


@pytest.fixture
def dictOriginFixture(tmp_path, monkeypatch):
    pathTarget = tmp_path / "owned" / "deep" / "target"
    pathPackage = pathTarget / "vaibify"
    pathPackage.mkdir(parents=True)
    pathImported = pathPackage / "__init__.py"
    pathImported.write_bytes(b"# inert imported-file identity fixture\n")
    pathMetadata = pathTarget / "vaibify-0.fixture.dist-info"
    pathMetadata.mkdir()
    (pathMetadata / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: vaibify\nVersion: 0+fixture\n")
    pathExecutable = pathTarget / "bin" / "vaibify-journal"
    pathExecutable.parent.mkdir()
    baExecutable = b"inert origin fixture: never execute\n"
    pathExecutable.write_bytes(baExecutable)
    pathExecutable.chmod(0o700)
    listRows = [
        ["vaibify/__init__.py", "", ""],
        ["vaibify-0.fixture.dist-info/METADATA", "", ""],
        ["../../bin/vaibify-journal", "sha256=" + base64.urlsafe_b64encode(
            hashlib.sha256(baExecutable).digest()).rstrip(b"=").decode(),
         str(len(baExecutable))],
        ["vaibify-0.fixture.dist-info/RECORD", "", ""],
    ]
    dictFixture = {
        "pathTarget": pathTarget, "pathImported": pathImported,
        "pathMetadata": pathMetadata, "pathExecutable": pathExecutable,
        "baExecutable": baExecutable, "listRows": listRows,
    }
    _fnSaveRecord(dictFixture)
    fiterOriginalDistributions = importlib.metadata.distributions

    def fiterDiscoverOwnedMetadata(**dictKeywords):
        assert dictKeywords == {"name": "vaibify"}
        return fiterOriginalDistributions(path=[str(pathTarget)], name="vaibify")

    monkeypatch.setattr(
        journalRustBridge.importlib.metadata, "distributions", fiterDiscoverOwnedMetadata)
    monkeypatch.setattr(journalRustBridge.vaibify, "__file__", str(pathImported))
    return dictFixture


def _fnSaveRecord(dictFixture):
    bufferRecord = io.StringIO(newline="")
    csv.writer(bufferRecord, lineterminator="\n").writerows(dictFixture["listRows"])
    (dictFixture["pathMetadata"] / "RECORD").write_text(bufferRecord.getvalue())


def _fnRequireInstallationRefusal():
    with pytest.raises(journalRustBridge.OperationJournalBackendError) as errorCaught:
        journalRustBridge.fdictDescribeInstalledBackend()
    assert str(errorCaught.value) == (
        "The operation journal backend is unavailable; reinstall this Vaibify "
        "distribution.")


def testTargetRemapAuthenticatesOnlyTheOwnedBin(dictOriginFixture):
    pathOutside = (dictOriginFixture["pathTarget"] / "../../bin/vaibify-journal").resolve()
    pathOutside.parent.mkdir(parents=True)
    pathOutside.write_bytes(b"foreign stale RECORD target")
    pathOutside.chmod(0o700)
    dictObserved = journalRustBridge.fdictDescribeInstalledBackend()
    assert pathlib.Path(dictObserved["sExecutablePath"]) == dictOriginFixture["pathExecutable"]
    assert dictObserved["sSha256"] == hashlib.sha256(
        dictOriginFixture["baExecutable"]).hexdigest()
    assert dictObserved["iBytes"] == len(dictOriginFixture["baExecutable"])
    assert pathOutside.read_bytes() == b"foreign stale RECORD target"


def testMissingTargetBinCannotFallBackToTheStaleOutsideFile(dictOriginFixture):
    pathOutside = (dictOriginFixture["pathTarget"] / "../../bin/vaibify-journal").resolve()
    pathOutside.parent.mkdir(parents=True)
    pathOutside.write_bytes(dictOriginFixture["baExecutable"])
    pathOutside.chmod(0o700)
    dictOriginFixture["pathExecutable"].unlink()
    _fnRequireInstallationRefusal()


@pytest.mark.parametrize("sChange", [
    "duplicate-script", "missing-script", "empty-hash", "empty-size",
    "wrong-hash", "wrong-size", "noncanonical-size", "malformed-row",
    "duplicate-package-row", "foreign-script-layout",
])
def testMalformedRecordCannotAuthenticateAnExecutable(sChange, dictOriginFixture):
    listRows = dictOriginFixture["listRows"]
    if sChange == "duplicate-script":
        listRows.append(list(listRows[2]))
    elif sChange == "missing-script":
        del listRows[2]
    elif sChange == "empty-hash":
        listRows[2][1] = ""
    elif sChange == "empty-size":
        listRows[2][2] = ""
    elif sChange == "wrong-hash":
        listRows[2][1] = "sha256=" + "A" * 43
    elif sChange == "wrong-size":
        listRows[2][2] = str(len(dictOriginFixture["baExecutable"]) + 1)
    elif sChange == "noncanonical-size":
        listRows[2][2] = "0" + listRows[2][2]
    elif sChange == "malformed-row":
        listRows.append(["unexpected", "four", "field", "row"])
    elif sChange == "duplicate-package-row":
        listRows.append(list(listRows[0]))
    else:
        listRows[2][0] = "../../../foreign/vaibify-journal"
    _fnSaveRecord(dictOriginFixture)
    _fnRequireInstallationRefusal()


def testHelperByteChangeIsRefusedEvenWithTheSameMetadataVersion(dictOriginFixture):
    dictOriginFixture["pathExecutable"].write_bytes(
        b"foreign bytes with same version and basename\n")
    _fnRequireInstallationRefusal()


def testNonExecutableRegularFileIsRefused(dictOriginFixture):
    dictOriginFixture["pathExecutable"].chmod(0o600)
    _fnRequireInstallationRefusal()


def testHelperSymlinkCannotBorrowAnotherFileDigest(dictOriginFixture):
    pathExecutable = dictOriginFixture["pathExecutable"]
    pathForeign = pathExecutable.with_name("foreign-artifact")
    pathForeign.write_bytes(dictOriginFixture["baExecutable"])
    pathForeign.chmod(0o700)
    pathExecutable.unlink()
    pathExecutable.symlink_to(pathForeign)
    _fnRequireInstallationRefusal()


def testDirectoryCannotStandInForTheExecutable(dictOriginFixture):
    pathExecutable = dictOriginFixture["pathExecutable"]
    pathExecutable.unlink()
    pathExecutable.mkdir()
    _fnRequireInstallationRefusal()


def testImportedCheckoutCannotBorrowVisibleWheelMetadata(dictOriginFixture, monkeypatch):
    pathShadow = dictOriginFixture["pathTarget"].parent / "checkout" / "vaibify" / "__init__.py"
    pathShadow.parent.mkdir(parents=True)
    pathShadow.write_bytes(b"# unrelated checkout\n")
    monkeypatch.setattr(journalRustBridge.vaibify, "__file__", str(pathShadow))
    _fnRequireInstallationRefusal()


def testMissingRecordIsNotAnAdmittedLegacyInstall(dictOriginFixture):
    (dictOriginFixture["pathMetadata"] / "RECORD").unlink()
    _fnRequireInstallationRefusal()


def testDistinctOwningMetadataIsAmbiguous(dictOriginFixture):
    pathSecond = dictOriginFixture["pathTarget"] / "vaibify-1.fixture.dist-info"
    pathSecond.mkdir()
    (pathSecond / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: vaibify\nVersion: 1+fixture\n")
    listRows = [list(listRow) for listRow in dictOriginFixture["listRows"]]
    listRows[1][0] = "vaibify-1.fixture.dist-info/METADATA"
    listRows[-1][0] = "vaibify-1.fixture.dist-info/RECORD"
    bufferRecord = io.StringIO(newline="")
    csv.writer(bufferRecord, lineterminator="\n").writerows(listRows)
    (pathSecond / "RECORD").write_text(bufferRecord.getvalue())
    _fnRequireInstallationRefusal()


def testPathExecutableCannotOverrideTheRecordOwnedSelection(dictOriginFixture, monkeypatch):
    pathTrap = dictOriginFixture["pathTarget"].parent / "path-trap"
    pathTrap.mkdir()
    (pathTrap / "vaibify-journal").write_bytes(b"foreign PATH artifact")
    (pathTrap / "vaibify-journal").chmod(0o700)
    monkeypatch.setenv("PATH", str(pathTrap))
    dictObserved = journalRustBridge.fdictDescribeInstalledBackend()
    assert pathlib.Path(dictObserved["sExecutablePath"]) == dictOriginFixture["pathExecutable"]
