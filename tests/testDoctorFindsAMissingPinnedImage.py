"""`vaibify doctor --start` says whether the pinned environment is here.

A verification of an image the daemon no longer holds fails without
saying why; the usual causes are a prune, a new laptop, or a Docker
reset. The check reads the host copy of the project's envelope, so it
needs no running container, and asks the daemon three-state: an
unreachable daemon is "not checked", never "missing".
"""

import json

import pytest

from vaibify.cli import doctorProjectChecks
from vaibify.cli.preflightResult import S_SCOPE_PROJECT
from vaibify.reproducibility import environmentSnapshot


S_PINNED = "sha256:" + "c" * 64
S_DOI = "10.5281/zenodo.1234567"


class _ConfigStub:
    sProjectName = "envalpha"


def _fnRegisterProjectWithEnvelope(monkeypatch, tmp_path, dictContainer):
    """Register ``envalpha`` at ``tmp_path`` with the given envelope block."""
    (tmp_path / ".vaibify").mkdir()
    (tmp_path / ".vaibify" / "environment.json").write_text(
        json.dumps({"dictContainer": dictContainer}))
    monkeypatch.setattr(
        "vaibify.config.registryManager.fdictGetProject",
        lambda sName: {"sName": "envalpha", "sDirectory": str(tmp_path)}
        if sName == "envalpha" else None)


def _fnDaemonAnswers(monkeypatch, bPresent):
    """Make the daemon answer ``bPresent`` for the pinned reference only."""
    def _fbExists(sReference):
        assert sReference == S_PINNED
        return bPresent
    monkeypatch.setattr(environmentSnapshot, "fbImageExistsLocally", _fbExists)


def testAMissingPinnedImageIsAWarningNamingTheArchive(monkeypatch, tmp_path):
    _fnRegisterProjectWithEnvelope(monkeypatch, tmp_path, {
        "sImageDigest": S_PINNED,
        "dictImageArchive": {"sVersionDoi": S_DOI},
    })
    _fnDaemonAnswers(monkeypatch, False)
    listResults = doctorProjectChecks.flistCheckPinnedEnvironmentPresent(
        _ConfigStub())
    assert [(r.sName, r.sLevel, r.sScope) for r in listResults] == [
        ("pinned-environment-present", "warn", S_SCOPE_PROJECT)]
    assert "is not on this machine" in listResults[0].sMessage
    assert listResults[0].sRemediation == (
        f"Obtain it again from {S_DOI} before re-verifying.")


def testAPresentPinnedImageIsOk(monkeypatch, tmp_path):
    _fnRegisterProjectWithEnvelope(
        monkeypatch, tmp_path, {"sImageDigest": S_PINNED})
    _fnDaemonAnswers(monkeypatch, True)
    listResults = doctorProjectChecks.flistCheckPinnedEnvironmentPresent(
        _ConfigStub())
    assert [r.sLevel for r in listResults] == ["ok"]


def testAnUnaskableDaemonIsNotCheckedNeverMissing(monkeypatch, tmp_path):
    _fnRegisterProjectWithEnvelope(
        monkeypatch, tmp_path, {"sImageDigest": S_PINNED})
    _fnDaemonAnswers(monkeypatch, None)
    listResults = doctorProjectChecks.flistCheckPinnedEnvironmentPresent(
        _ConfigStub())
    assert [r.sLevel for r in listResults] == ["not-checked"]
    assert "not on this machine" not in listResults[0].sMessage


@pytest.mark.parametrize("dictContainer", [{}, {"sImageDigest": None}])
def testAnEnvelopeThatPinsNothingHasNothingToCheck(
    monkeypatch, tmp_path, dictContainer,
):
    _fnRegisterProjectWithEnvelope(monkeypatch, tmp_path, dictContainer)
    monkeypatch.setattr(
        environmentSnapshot, "fbImageExistsLocally",
        lambda sReference: pytest.fail("the daemon was asked"))
    assert doctorProjectChecks.flistCheckPinnedEnvironmentPresent(
        _ConfigStub()) == []


def testTheCheckRidesTheStartScope(monkeypatch, tmp_path):
    from vaibify.cli import commandDoctor
    _fnRegisterProjectWithEnvelope(
        monkeypatch, tmp_path, {"sImageDigest": S_PINNED})
    _fnDaemonAnswers(monkeypatch, False)
    for sName in ("_fpreflightImage", "flistPreflightSecrets",
                  "_flistPreflightPorts", "_fpreflightContainerName",
                  "_flistPreflightBindMounts",
                  "_flistPreflightBindMountFormats",
                  "_flistPreflightColimaSharedRoots"):
        monkeypatch.setattr(
            "vaibify.cli.commandStart." + sName,
            (lambda *tArgs: []) if "flist" in sName else (lambda *tArgs: None))
    monkeypatch.setattr(commandDoctor, "flistCheckX11Host", lambda config: [])
    for sName in ("flistCheckNetworkModeStated", "flistCheckReachApproval"):
        monkeypatch.setattr(doctorProjectChecks, sName, lambda config: [])
    listResults = [
        r for r in commandDoctor._flistStartOnlyChecks(_ConfigStub())
        if r is not None]
    assert [r.sName for r in listResults] == ["pinned-environment-present"]
