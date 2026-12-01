"""A Zenodo download that fails says nothing about what the archive holds.

Level 3 requires the archive to carry a rebuild attestation covering its
own manifest. On 2026-12-01 a published Level 3 project dropped to
Level 2 overnight: the scheduled verify hashed every archived file,
including the attestation, then downloaded the attestation a SECOND time
to read it, and that download failed (Zenodo was answering 504 that
day). The failure was swallowed, read as "the record serves no
attestation", and written over a verdict that had been true, while the
same verify's own comparison listed the archived attestation's hash.

The verify now reads each record's attestation once, hashes those bytes
for the comparison, and judges them; a download that fails fails the
verify, which writes nothing, so the previous verdict stands. Every
server here is a real socket on loopback (``remoteAccessServer``).
"""

import hashlib
import json
import os

import pytest

from tests.remoteAccessServer import fixtureRemoteAccessServer  # noqa: F401
from tests.syncStatusFixtures import fdictBuildCachedVerify, fsRecentVerifyIso
from vaibify.reproducibility import scheduledReverify, zenodoClient
from vaibify.reproducibility.zenodoClient import (
    fdictObserveRecord as fdictObserveRecordUnpatched,
)


BA_DATA = b"a,b\n1,2\n"
BA_MANIFEST = b"0" * 64 + b"  step01/data.csv\n"
BA_ATTESTATION = json.dumps({
    "sStatus": "passed",
    "sManifestDigestAtAttestation":
        "sha256:" + hashlib.sha256(BA_MANIFEST).hexdigest(),
}).encode("utf-8")
S_ATTESTATION_FILE_PATH = "/api/records/1/files/l3_attestation.json"
DICT_COVERS = {"bCoversArchivedManifest": True, "sReason": "covers"}


@pytest.fixture
def fixtureZenodoOnLoopback(monkeypatch, fixtureRemoteAccessServer):
    """Point the sandbox service, and the REAL observer, at loopback."""
    monkeypatch.setitem(
        zenodoClient._SERVICES, "sandbox", fixtureRemoteAccessServer.sBaseUrl)
    monkeypatch.setattr(
        zenodoClient, "fdictObserveRecord", fdictObserveRecordUnpatched)
    return fixtureRemoteAccessServer


@pytest.fixture
def fixtureProjectRepo(tmp_path):
    """A project whose data, manifest and attestation match the archive."""
    sRepo = str(tmp_path / "project")
    for sRelativePath, baContent in (
            ("step01/data.csv", BA_DATA),
            ("MANIFEST.sha256", BA_MANIFEST),
            (".vaibify/l3_attestation.json", BA_ATTESTATION)):
        sPath = os.path.join(sRepo, sRelativePath)
        os.makedirs(os.path.dirname(sPath), exist_ok=True)
        with open(sPath, "wb") as fileOut:
            fileOut.write(baContent)
    return sRepo


def _fnServeTheArchive(serverAccess):
    serverAccess.fnServeZenodoRecord("1", "open", {
        "data.csv": BA_DATA, "MANIFEST.sha256": BA_MANIFEST,
        "l3_attestation.json": BA_ATTESTATION,
    })


def _fdictWorkflow(sRepo):
    return {
        "sWorkflowId": "wf01", "sProjectRepoPath": sRepo,
        "dictRemotes": {"zenodo": {
            "sRecordId": "1", "sService": "sandbox",
            "sDoi": "10.5072/zenodo.1", "listRecords": [],
        }},
        "listSteps": [{
            "sDirectory": "step01", "saOutputDataFiles": ["data.csv"],
            "saPlotFiles": [],
        }],
    }


def _fdictAttemptZenodo(sRepo):
    return scheduledReverify.fdictAttemptOneVerify(
        sRepo, _fdictWorkflow(sRepo), "zenodo", fsRecentVerifyIso())


def _fdictReadCachedEntry(sRepo):
    sPath = os.path.join(sRepo, ".vaibify", "syncStatus.json")
    with open(sPath, encoding="utf-8") as fileIn:
        return json.load(fileIn)["zenodo"]


def _fdictWriteCoveringCache(sRepo):
    """Leave yesterday's verdict: the archive's attestation covers it."""
    dictCovering = fdictBuildCachedVerify(
        sService="zenodo", listComparedPaths=["step01/data.csv"],
        sLastVerified="2026-11-30T12:00:00Z",
    )
    dictCovering["dictArchivedAttestation"] = dict(DICT_COVERS)
    scheduledReverify.fnWriteSyncStatus(sRepo, dictCovering)
    return dictCovering


def test_an_archive_that_serves_its_attestation_is_judged_covered(
    fixtureZenodoOnLoopback, fixtureProjectRepo,
):
    """The positive control for both tests below: Zenodo answers, so the
    verify compares every file and finds the attestation covering."""
    _fnServeTheArchive(fixtureZenodoOnLoopback)
    assert _fdictAttemptZenodo(fixtureProjectRepo)["sStatus"] == "ok"
    dictEntry = _fdictReadCachedEntry(fixtureProjectRepo)
    assert dictEntry["dictArchivedAttestation"] == DICT_COVERS
    assert dictEntry["listDiverged"] == []
    assert ".vaibify/l3_attestation.json" in dictEntry["listComparedPaths"]


@pytest.mark.falsification
def test_a_failed_attestation_download_keeps_the_previous_verdict(
    fixtureZenodoOnLoopback, fixtureProjectRepo,
):
    """A 504 on the attestation is a failed verify, never "no attestation".

    The local attestation is removed, so the comparison does not ask
    for the archived one and only the verdict's read reaches it: the
    archive is judged on its own, whatever the researcher's disk holds,
    and that read is the one that swallowed the failure.

    Kills: fbaReadRecordFile reading through the forgiving fetch, which
    answers None for a failed download as for a missing file.
    """
    os.remove(os.path.join(fixtureProjectRepo, ".vaibify", "l3_attestation.json"))
    _fnServeTheArchive(fixtureZenodoOnLoopback)
    fixtureZenodoOnLoopback.fnServe(
        S_ATTESTATION_FILE_PATH, 504, b"<html>504 Gateway Time-out</html>",
        {"Content-Type": "text/html"})
    dictCovering = _fdictWriteCoveringCache(fixtureProjectRepo)
    dictResult = _fdictAttemptZenodo(fixtureProjectRepo)
    assert dictResult["sStatus"] == "error", dictResult
    assert "504" in dictResult["sError"]
    assert _fdictReadCachedEntry(fixtureProjectRepo) == dictCovering


@pytest.mark.falsification
def test_the_attestation_is_downloaded_once_per_verify(
    fixtureZenodoOnLoopback, fixtureProjectRepo,
):
    """The comparison hashes the bytes the verdict reads; no second request.

    The attestation is a compared file, so the hash pass used to
    download it and the verdict then asked again, doubling the chance
    that a flaky archive turned a sound record red.

    Kills: _fdictHashZenodoObservations asking the hash pass for the
    attestation as well as reading it for the verdict.
    """
    _fnServeTheArchive(fixtureZenodoOnLoopback)
    assert _fdictAttemptZenodo(fixtureProjectRepo)["sStatus"] == "ok"
    assert len(fixtureZenodoOnLoopback.flistRequestsTo(
        S_ATTESTATION_FILE_PATH)) == 1
    dictEntry = _fdictReadCachedEntry(fixtureProjectRepo)
    assert dictEntry["dictArchivedAttestation"] == DICT_COVERS
