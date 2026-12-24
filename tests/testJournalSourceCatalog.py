"""Ordinary real-file catalog boundaries; no compiler or formal-proof execution."""

import hashlib
import json

import pytest

from tools import checkJournalCompilerNegative
from tools import checkJournalTransitionProof


def _fnWriteSnapshotFixture(pathRoot, iTotalBytes):
    listFixedFiles = [
        ("Cargo.toml", b"[workspace]\n"),
        ("Cargo.lock", b"version = 3\n"),
        ("rust-toolchain.toml", b'[toolchain]\nchannel = "1.92.0"\n'),
        (".cargo/config.toml", b"[net]\noffline = true\n"),
        ("rust/lib.rs", b"pub fn fnKeepSource() {}\n"),
    ]
    pathRoot.mkdir()
    for sRelativePath, baContent in listFixedFiles:
        pathFile = pathRoot / sRelativePath
        pathFile.parent.mkdir(parents=True, exist_ok=True)
        pathFile.write_bytes(baContent)
    (pathRoot / "vendor").mkdir()
    iRemainingBytes = iTotalBytes - sum(len(baContent) for _, baContent in listFixedFiles)
    assert iRemainingBytes >= 0
    for iIndex in range(4):
        iFileBytes = iRemainingBytes // (4 - iIndex)
        assert iFileBytes <= checkJournalTransitionProof.I_MAXIMUM_FILE_BYTES
        with (pathRoot / "vendor" / ("payload" + str(iIndex) + ".bin")).open("wb") as fileOutput:
            fileOutput.truncate(iFileBytes)
        iRemainingBytes -= iFileBytes
    assert iRemainingBytes == 0


@pytest.mark.parametrize("iExtraBytes", [0, 1])
def testSourceCatalogAcceptsTheExactRealFileBoundAndRefusesOneMoreByte(tmp_path, iExtraBytes):
    assert checkJournalTransitionProof.I_MAXIMUM_SOURCE_BYTES == 268435456
    pathSource = tmp_path / "source"
    _fnWriteSnapshotFixture(pathSource, 268435456 + iExtraBytes)
    if iExtraBytes:
        with pytest.raises(checkJournalTransitionProof.JournalProofError,
                           match="^Proof source bytes exceed fixed bound$"):
            checkJournalTransitionProof.fdictSnapshot(pathSource)
    else:
        dictSnapshot = checkJournalTransitionProof.fdictSnapshot(pathSource)
        assert len(dictSnapshot) == 9
        assert sum(dictPin["iBytes"] for dictPin in dictSnapshot.values()) == 268435456
        assert max(dictPin["iBytes"] for dictPin in dictSnapshot.values()) <= 67108864


def testSourceCopyPreservesEveryBeforeAfterPinAndDetectsSameSizeMutation(tmp_path):
    pathSource = tmp_path / "source"
    pathCopy = tmp_path / "copy"
    _fnWriteSnapshotFixture(pathSource, 1024)
    setExpectedPaths = {
        "Cargo.toml", "Cargo.lock", "rust-toolchain.toml", ".cargo/config.toml",
        "rust/lib.rs", "vendor/payload0.bin", "vendor/payload1.bin",
        "vendor/payload2.bin", "vendor/payload3.bin",
    }
    dictBefore = checkJournalTransitionProof.fdictSnapshot(pathSource)
    assert set(dictBefore) == setExpectedPaths
    checkJournalTransitionProof.fnCopySource(pathSource, pathCopy, dictBefore)
    assert checkJournalTransitionProof.fdictSnapshot(pathSource) == dictBefore
    dictCopied = checkJournalTransitionProof.fdictSnapshot(pathCopy)
    assert set(dictCopied) == setExpectedPaths
    for sRelativePath in setExpectedPaths:
        baOriginal = (pathSource / sRelativePath).read_bytes()
        baCopied = (pathCopy / sRelativePath).read_bytes()
        assert baCopied == baOriginal
        assert dictCopied[sRelativePath]["iBytes"] == len(baOriginal)
        assert dictCopied[sRelativePath]["sSha256"] == hashlib.sha256(baOriginal).hexdigest()
    pathChanged = pathCopy / "vendor/payload0.bin"
    baOriginal = pathChanged.read_bytes()
    pathChanged.write_bytes(b"x" + baOriginal[1:])
    dictChanged = checkJournalTransitionProof.fdictSnapshot(pathCopy)
    assert dictChanged["vendor/payload0.bin"]["iBytes"] == dictCopied["vendor/payload0.bin"]["iBytes"]
    assert dictChanged["vendor/payload0.bin"]["sSha256"] != dictCopied["vendor/payload0.bin"]["sSha256"]
    assert all(dictChanged[sPath] == dictCopied[sPath]
               for sPath in setExpectedPaths - {"vendor/payload0.bin"})
    assert checkJournalTransitionProof.fdictSnapshot(pathSource) == dictBefore


def testSourceRefusalStopsTheActualCompilerProbeBeforeAnyChildLaunch(tmp_path, monkeypatch):
    pathSource = tmp_path / "source"
    _fnWriteSnapshotFixture(pathSource, 268435457)
    pathRunner = tmp_path / "runner"
    pathEvidence = pathRunner / "vaibify-journal-proof/evidence/compiler-negative"
    pathEvidence.parent.mkdir(parents=True)
    monkeypatch.setenv("RUNNER_TEMP", str(pathRunner))
    monkeypatch.setattr(checkJournalCompilerNegative, "__file__",
                        str(pathSource / "tools/checkJournalCompilerNegative.py"))
    monkeypatch.setattr(checkJournalCompilerNegative.sys, "argv", ["checkJournalCompilerNegative.py"])
    monkeypatch.setattr(checkJournalCompilerNegative, "fdictReadRuntimeTools", lambda pathEvidence: {})

    def fnRefuseChildLaunch(*args, **kwargs):
        pytest.fail("An over-limit real source catalog must stop before compiler launch")

    monkeypatch.setattr(checkJournalCompilerNegative, "fdictRunCompiler", fnRefuseChildLaunch)
    monkeypatch.setattr(checkJournalCompilerNegative.checkJournalTransitionProof.subprocess,
                        "Popen", fnRefuseChildLaunch)
    with pytest.raises(SystemExit) as errorExit:
        checkJournalCompilerNegative.fnMain()
    assert errorExit.value.code == 1
    dictOutcome = json.loads((pathEvidence / "assessment.json").read_text())
    assert dictOutcome["sOutcome"] == "INCONCLUSIVE"
    assert dictOutcome["sReason"] == "JournalProofError: Proof source bytes exceed fixed bound"
    assert dictOutcome["bValidConsumerCompiled"] is False
    assert dictOutcome["bIntendedCompilerRefusalObserved"] is False
    assert set(pathFile.name for pathFile in pathEvidence.iterdir()) == {
        "actual-runtime-tools.json", "assessment.json",
    }
