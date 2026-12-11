"""Transient snapshot errors retry one pinned URL; incomplete reads never verify."""
import gzip
import io
from types import SimpleNamespace
import urllib.error

import pytest

from tools import checkToolchainEpoch

S_FIXED_URL = (
    "https://snapshot.ubuntu.com/ubuntu/20260918T000000Z/"
    "dists/noble/main/binary-amd64/Packages.gz"
)
BA_INDEX = gzip.compress(b"Package: libc6\nVersion: 2.39-0ubuntu8.8\n")


@pytest.mark.parametrize("iStatus", [500, 502, 503, 504])
@pytest.mark.parametrize("bErrorBody", [False, True])
def testTransientServerErrorsRetryTheSamePinnedIndexAndRecover(
    monkeypatch, iStatus, bErrorBody,
):
    listAttempts = []
    listDelays = []
    listErrorBodies = []
    dictClock = {"fNow": 0.0}

    def ffileOpenSnapshotResponse(sUrl, timeout):
        listAttempts.append((sUrl, timeout))
        if len(listAttempts) < 3:
            fileBody = io.BytesIO(b"temporary server failure") if bErrorBody else None
            listErrorBodies.append(fileBody)
            raise urllib.error.HTTPError(sUrl, iStatus, "server unavailable", {}, fileBody)
        return io.BytesIO(BA_INDEX)

    def fnWait(fDelay):
        listDelays.append(fDelay)
        dictClock["fNow"] += fDelay

    monkeypatch.setattr(checkToolchainEpoch.urllib.request, "urlopen", ffileOpenSnapshotResponse)
    monkeypatch.setattr(checkToolchainEpoch, "time", SimpleNamespace(
        monotonic=lambda: dictClock["fNow"], sleep=fnWait))
    assert checkToolchainEpoch._fbaReadSnapshotIndex(S_FIXED_URL) == BA_INDEX
    assert listAttempts == [(S_FIXED_URL, 120.0), (S_FIXED_URL, 119.0),
                            (S_FIXED_URL, 117.0)]
    assert listDelays == [1.0, 2.0]
    assert len(listErrorBodies) == 2
    assert all(fileBody.closed for fileBody in listErrorBodies if fileBody is not None)


def testPersistentServerErrorsLeaveTheWholeArchitectureUnchecked(monkeypatch):
    dictAttempts = {}
    listDelays = []

    def ffileOpenSnapshotResponse(sUrl, timeout):
        dictAttempts[sUrl] = dictAttempts.get(sUrl, 0) + 1
        if sUrl == S_FIXED_URL:
            raise urllib.error.HTTPError(sUrl, 503, "server unavailable", {}, None)
        return io.BytesIO(BA_INDEX)

    monkeypatch.setattr(checkToolchainEpoch.urllib.request, "urlopen", ffileOpenSnapshotResponse)
    monkeypatch.setattr(checkToolchainEpoch, "time", SimpleNamespace(
        monotonic=lambda: 0.0, sleep=listDelays.append))
    with pytest.raises(RuntimeError) as errorRaised:
        checkToolchainEpoch.fdictFetchSnapshotVersions(
            "20260918", ["libc6"], "amd64")
    assert "NOT checked" in str(errorRaised.value)
    assert S_FIXED_URL in str(errorRaised.value)
    assert "503" in str(errorRaised.value)
    assert dictAttempts[S_FIXED_URL] == 3
    assert len(dictAttempts) == 16
    assert sum(dictAttempts.values()) == 18
    assert all("/20260918T000000Z/" in sUrl and "/binary-amd64/" in sUrl
               for sUrl in dictAttempts)
    assert listDelays == [1.0, 2.0]


def testAMissingSnapshotIndexIsRefusedWithoutRetry(monkeypatch):
    listAttempts = []
    listDelays = []

    def ffileOpenSnapshotResponse(sUrl, timeout):
        listAttempts.append(sUrl)
        raise urllib.error.HTTPError(sUrl, 404, "snapshot absent", {}, None)

    monkeypatch.setattr(checkToolchainEpoch.urllib.request, "urlopen", ffileOpenSnapshotResponse)
    monkeypatch.setattr(checkToolchainEpoch, "time", SimpleNamespace(
        monotonic=lambda: 0.0, sleep=listDelays.append))
    with pytest.raises(urllib.error.HTTPError) as errorRaised:
        checkToolchainEpoch._fbaReadSnapshotIndex(S_FIXED_URL)
    assert errorRaised.value.code == 404
    assert listAttempts == [S_FIXED_URL]
    assert listDelays == []


def testARetryNeverWaitsBeyondTheOriginalIndexBudget(monkeypatch):
    listAttempts = []
    listDelays = []
    dictClock = {"fNow": 0.0}

    def ffileOpenSnapshotResponse(sUrl, timeout):
        listAttempts.append((sUrl, timeout))
        dictClock["fNow"] = 119.5
        raise urllib.error.HTTPError(sUrl, 503, "server unavailable", {}, None)

    monkeypatch.setattr(checkToolchainEpoch.urllib.request, "urlopen", ffileOpenSnapshotResponse)
    monkeypatch.setattr(checkToolchainEpoch, "time", SimpleNamespace(
        monotonic=lambda: dictClock["fNow"], sleep=listDelays.append))
    with pytest.raises(urllib.error.HTTPError) as errorRaised:
        checkToolchainEpoch._fbaReadSnapshotIndex(S_FIXED_URL)
    assert errorRaised.value.code == 503
    assert listAttempts == [(S_FIXED_URL, 120.0)]
    assert listDelays == []


def testAReadableButCorruptIndexIsNeverAcceptedOrRetried(monkeypatch):
    listAttempts = []

    def ffileOpenSnapshotResponse(sUrl, timeout):
        listAttempts.append(sUrl)
        return io.BytesIO(b"not a gzip index")

    monkeypatch.setattr(checkToolchainEpoch.urllib.request, "urlopen", ffileOpenSnapshotResponse)
    with pytest.raises(gzip.BadGzipFile):
        checkToolchainEpoch.fdictFetchSnapshotVersions(
            "20260918", ["libc6"], "amd64")
    assert listAttempts == [S_FIXED_URL]
