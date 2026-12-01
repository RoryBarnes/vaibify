"""A sealed container's failed name lookup is the seal working, not a warning.

A web or allowlist container is created with its resolver black-holed
(``--dns 192.0.2.1``) on an internal network, and every HTTP client is
pointed at the project's proxy, which resolves names itself. The
entrypoint's startup probe predated those modes and recognized only
``isolated``, so every sealed start reported "could not resolve a host
this project depends on", pointed at ``vaibify repair dns``, and that
repair called vaibify's own black hole drift (researcher-reported,
2026-11-30, on a web-mode project whose proxied HTTPS worked).

The fixtures are the live record of that report: the readiness marker
the old image wrote and the inspect facts of the container it ran in,
both read from the running container on 2026-11-30. They are the
independent oracle; the code under test never produced them.
"""

import copy
import json
import os
import subprocess
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from vaibify.cli import commandDoctor, commandRepair, doctorProjectChecks
from vaibify.cli.commandRepair import fnRepairCommand
from vaibify.cli.preflightResult import S_LEVEL_OK, S_LEVEL_WARN
from vaibify.docker import containerLifecycleRepair, containerManager
from vaibify.gui.routes import systemRoutes
from vaibify.gui.startupObservations import (
    flistDescribeStartupObservations, flistDropWarningsExplainedBySeal,
)
from tests.cliRunnerStreams import frunnerSeparatingStreams

S_CONTAINER_NAME = "projectAlpha"
S_SEALED_NETWORK = "vaibifyProjectEgress-602a67756bd5498386795159495a2da1"
S_RESOLVER_WARNING = (
    "github.com: dns-resolution-failed: the container could not resolve "
    "a host this project depends on"
)
S_LIVE_MARKER = json.dumps({
    "sStatus": "ok", "sReason": "", "saWarnings": [S_RESOLVER_WARNING],
    "listObservations": [{
        "sCode": "dns-resolution-failed", "sSubject": "github.com",
        "sIso": "2026-11-30T20:04:40Z", "sProbeVersion": "1",
        "sVerdict": "warn",
    }],
    "sEntrypointVersion": "2",
})
JSON_SEALED_INSPECT = {
    "Config": {"Env": ["VAIBIFY_NETWORK_MODE=web"]},
    "HostConfig": {"NetworkMode": S_SEALED_NETWORK, "Dns": ["192.0.2.1"]},
    "NetworkSettings": {"Networks": {S_SEALED_NETWORK: {
        "Gateway": "", "IPAddress": "172.20.0.2",
    }}},
}
JSON_OPEN_INSPECT = {
    "Config": {"Env": []},
    "HostConfig": {"NetworkMode": "bridge"},
    "NetworkSettings": {"Networks": {"bridge": {
        "Gateway": "172.17.0.1", "IPAddress": "172.17.0.2",
    }}},
}
_S_ENTRYPOINT = os.path.abspath(os.path.join(
    os.path.dirname(__file__), "..", "vaibify", "containerImage",
    "entrypoint.sh",
))


# ---------------------------------------------------------------------
# The entrypoint records a sealed container's lookup as not a fault
# ---------------------------------------------------------------------


def _fnWriteExecutable(pathFile, sBody):
    pathFile.write_text(sBody)
    os.chmod(pathFile, 0o755)


def _fdictRunNameObservation(tmp_path, dictEnvironment):
    """Run fnObserveNameResolution with a resolver that always fails."""
    pathFakeBin = tmp_path / "bin"
    pathFakeBin.mkdir()
    pathGetentCalls = tmp_path / "getentCalls"
    _fnWriteExecutable(pathFakeBin / "getent", (
        f'#!/bin/bash\necho "$@" >> "{pathGetentCalls}"\nexit 2\n'))
    _fnWriteExecutable(pathFakeBin / "timeout", '#!/bin/bash\nshift\nexec "$@"\n')
    sExports = "".join(
        f"{sKey}={sValue}\nexport {sKey}\n"
        for sKey, sValue in dictEnvironment.items())
    sScript = (
        "set +e\n"
        f"WORKSPACE={tmp_path}\nexport WORKSPACE\n"
        f"PATH={pathFakeBin}:$PATH\nexport PATH\n{sExports}"
        f"source {_S_ENTRYPOINT}\n"
        'fnObserveNameResolution "github.com" > /dev/null\n'
        'printf "%s\\n" "$(fsBuildObservationsJson)"\n'
        'printf "WARNING-LINE:%s\\n" "${saStartupWarnings[@]}"\n'
    )
    sOutput = subprocess.run(
        ["bash", "-c", sScript], capture_output=True, text=True,
    ).stdout
    sObservationLine, _sNewline, sRest = sOutput.partition("\n")
    return {
        "listObservations": json.loads(sObservationLine),
        "listWarnings": [
            sLine[len("WARNING-LINE:"):] for sLine in sRest.splitlines()
            if sLine.startswith("WARNING-LINE:") and sLine != "WARNING-LINE:"
        ],
        "bGetentCalled": pathGetentCalls.exists(),
    }


@pytest.mark.falsification
def testASealedContainerRecordsItsLookupAsProxiedNotFailed(tmp_path):
    """Kills: the entrypoint probing a web or allowlist container's
    black-holed resolver and recording the seal as a failure."""
    for sMode in ("web", "allowlist"):
        pathRun = tmp_path / sMode
        pathRun.mkdir()
        dictRun = _fdictRunNameObservation(
            pathRun, {"VAIBIFY_NETWORK_MODE": sMode})
        assert not dictRun["bGetentCalled"], sMode
        assert dictRun["listWarnings"] == [], sMode
        assert [
            (dictObservation["sCode"], dictObservation["sVerdict"])
            for dictObservation in dictRun["listObservations"]
        ] == [("dns-proxied", "info")], sMode


def testAnOpenContainerStillWarnsWhenItCannotResolve(tmp_path):
    dictRun = _fdictRunNameObservation(tmp_path, {})
    assert dictRun["bGetentCalled"]
    assert dictRun["listWarnings"] == [S_RESOLVER_WARNING]
    assert dictRun["listObservations"][0]["sCode"] == "dns-resolution-failed"


def testAnIsolatedContainerIsStillNotApplicable(tmp_path):
    dictRun = _fdictRunNameObservation(
        tmp_path, {"VAIBIFY_NETWORK_ISOLATED": "true"})
    assert not dictRun["bGetentCalled"]
    assert dictRun["listObservations"][0]["sCode"] == "dns-not-applicable"


# ---------------------------------------------------------------------
# The hub reads an OLD image's record against the container's network
# ---------------------------------------------------------------------


def _fdictReadinessFor(jsonInspect):
    """Return the settled readiness payload for the live marker."""
    dictProbed = systemRoutes._fdictBuildReadyResponse(
        systemRoutes._fdictParseReadinessMarker(S_LIVE_MARKER))
    with patch.object(
        systemRoutes, "_fdictProbeContainerReadiness", return_value=dictProbed,
    ), patch.object(
        systemRoutes, "_fconfigForContainerOrNone", return_value=None,
    ), patch.object(
        systemRoutes, "_flistDescribeUnresolvableSecrets", return_value=[],
    ), patch.object(
        systemRoutes, "_ftDescribeConfigurationDrift", return_value=([], []),
    ), patch.object(
        systemRoutes, "_ftDescribeX11Findings", return_value=([], []),
    ), patch.object(
        systemRoutes, "_flistDescribeBindMountDrift", return_value=[],
    ), patch.object(
        systemRoutes, "_flistDescribeResourceLimitDrift", return_value=[],
    ), patch.object(
        systemRoutes, "_flistDescribeResourceAdvisories", return_value=[],
    ), patch.object(
        containerManager, "fjsonInspectContainer", return_value=jsonInspect,
    ):
        return systemRoutes._fdictReadinessWithSecretWarnings(
            None, S_CONTAINER_NAME)


@pytest.mark.falsification
def testTheHubDoesNotShowASealedContainersLookupAsAStartWarning():
    """Kills: the readiness payload passing an old image's resolver
    failure through as a start warning for a sealed container."""
    dictReadiness = _fdictReadinessFor(JSON_SEALED_INSPECT)
    assert dictReadiness["dictNetwork"]["sContainerState"] == "sealed"
    assert dictReadiness["saWarnings"] == []
    assert dictReadiness["iWarningCount"] == 0
    dictObservation = dictReadiness["listStartupObservations"][0]
    assert dictObservation["sCode"] == "dns-resolution-failed"
    assert dictObservation["sVerdict"] == "info"
    assert "proxy" in dictObservation["sSummary"]
    assert dictObservation["sRemedy"] == ""


@pytest.mark.falsification
def testAnOpenContainerKeepsItsResolverWarning():
    """Kills: the hub reading every container as sealed, which would
    hide a real resolver failure."""
    dictReadiness = _fdictReadinessFor(JSON_OPEN_INSPECT)
    assert dictReadiness["saWarnings"] == [S_RESOLVER_WARNING]
    assert dictReadiness["iWarningCount"] == 1
    dictObservation = dictReadiness["listStartupObservations"][0]
    assert dictObservation["sVerdict"] == "warn"
    assert "vaibify repair dns" in dictObservation["sRemedy"]


def testASealedFlagBesideAGatewayKeepsItsResolverWarning():
    jsonInspect = copy.deepcopy(JSON_SEALED_INSPECT)
    jsonInspect["NetworkSettings"]["Networks"][S_SEALED_NETWORK][
        "Gateway"] = "172.20.0.254"
    dictReadiness = _fdictReadinessFor(jsonInspect)
    assert dictReadiness["dictNetwork"]["sContainerState"] == "disagreement"
    assert dictReadiness["saWarnings"] == [S_RESOLVER_WARNING]


def testOnlyTheResolverLineIsDroppedUnderTheSeal():
    sCloneWarning = "projectAlpha: clone-auth: a repository clone needed credentials"
    listWarnings = [S_RESOLVER_WARNING, sCloneWarning]
    assert flistDropWarningsExplainedBySeal(listWarnings) == [sCloneWarning]


def testDescribingTwiceUnderTheSealIsTheSameAsOnce():
    listRaw = json.loads(S_LIVE_MARKER)["listObservations"]
    listOnce = flistDescribeStartupObservations(listRaw, bSealedNetwork=True)
    listTwice = flistDescribeStartupObservations(
        flistDescribeStartupObservations(listRaw), bSealedNetwork=True)
    assert listOnce == listTwice


# ---------------------------------------------------------------------
# vaibify doctor reads the record the same way
# ---------------------------------------------------------------------


class _MarkerReads:
    """The one container read the startup-observations check makes."""

    def fbaFetchFile(self, sContainerName, sPath):
        return S_LIVE_MARKER.encode("utf-8")


@pytest.mark.parametrize("bSealedNetwork, sExpectedLevel", [
    (True, S_LEVEL_OK), (False, S_LEVEL_WARN),
])
def testDoctorReadsTheRecordAgainstTheNetwork(bSealedNetwork, sExpectedLevel):
    preflightResult = doctorProjectChecks.flistReportStartupObservations(
        _MarkerReads(), S_CONTAINER_NAME, "/workspace", bSealedNetwork,
    )[0]
    assert preflightResult.sLevel == sExpectedLevel


@pytest.mark.parametrize("fnInspect, bExpected", [
    (lambda sName: JSON_SEALED_INSPECT, True),
    (lambda sName: JSON_OPEN_INSPECT, False),
    (lambda sName: (_ for _ in ()).throw(RuntimeError("daemon gone")), False),
])
def testDoctorAsksTheDaemonWhetherTheContainerIsSealed(
    monkeypatch, fnInspect, bExpected,
):
    monkeypatch.setattr(containerManager, "fjsonInspectContainer", fnInspect)
    assert commandDoctor._fbContainerIsSealedQuietly(S_CONTAINER_NAME) is bExpected


# ---------------------------------------------------------------------
# vaibify repair dns refuses to "repair" the seal
# ---------------------------------------------------------------------


class _RepairReads:
    """The container reads a DNS repair may make, each one recorded."""

    def __init__(self):
        self.listReads = []

    def fbaFetchFile(self, sContainerName, sPath):
        self.listReads.append(sPath)
        return b"nameserver 192.0.2.1\n"

    def fdictResolveHostnameInContainer(self, sContainerName, sHost, *args):
        self.listReads.append(sHost)
        return {"bAnswered": True, "listAddresses": []}


@pytest.mark.falsification
@pytest.mark.parametrize("listArguments", [
    ["dns", "--yes"], ["dns", "--recreate", "--yes"],
])
def testRepairRefusesASealedContainerAndChangesNothing(
    monkeypatch, listArguments,
):
    """Kills: repair dns restarting or recreating a sealed container
    whose resolver vaibify black-holed on purpose."""
    connectionRepair = _RepairReads()
    listRepairs = []
    monkeypatch.setattr(
        commandRepair, "fconfigResolveProject",
        lambda sName: SimpleNamespace(sProjectName=S_CONTAINER_NAME),
    )
    monkeypatch.setattr(
        commandRepair, "_fconnectionOpenDockerOrExit",
        lambda sName: connectionRepair,
    )
    monkeypatch.setattr(
        containerManager, "fjsonInspectContainer",
        lambda sName: JSON_SEALED_INSPECT,
    )
    monkeypatch.setattr(
        containerLifecycleRepair, "fdictRepairDirectlyUnderFlock",
        lambda *args: listRepairs.append(args),
    )
    resultInvoke = frunnerSeparatingStreams().invoke(fnRepairCommand, listArguments)
    assert resultInvoke.exit_code == 1
    assert "Refused:" in resultInvoke.stderr
    assert "only through vaibify's proxy" in resultInvoke.stderr
    assert "Nothing was changed." in resultInvoke.stderr
    assert listRepairs == []
    assert connectionRepair.listReads == []
