"""The host-agent socket: who may open it, where it runs, what it is keyed by.

The gate, the registry folder and the reserved identity are exercised
through the real application and the real gates
(``tests/testCarrierMigratedRoutes._tConnectGatedClient``); only the
shell is recorded instead of spawned, except in the end-to-end test,
which opens the real socket onto a real host PTY whose ``claude`` is a
fake on ``PATH`` that writes down how it was started, and in the two
after it, which start that same shell in a child process standing in
for the hub and then kill the child, to see what the hub's probes make
of the record it leaves.

The environment's name, its container's name, its container's id and
the shell's resource identity are four different strings wherever the
test can make them so. The one place two coincide is the seal test,
deliberately: there the environment name IS the owner-map key, as it is
in every real hub, because that is the configuration in which the wrong
gate would admit a container.
"""

import json
import multiprocessing
import os
import pathlib
import signal
import sys
import threading
import time
import types

import pytest

from tests.testCarrierMigratedRoutes import (
    DockerDoubleThatCallsTheRealGates,
    _tConnectGatedClient,
)
from tests.testDraftRoutes import S_CONTAINER_ID
from vaibify.config import (
    hostAgentIdentity,
    operationJournal,
    pidFileRegistry,
    projectConfig,
    registryManager,
)
from vaibify.gui import hostAgentBriefing, startupObservations
from vaibify.gui.routes import terminalRoutes
from vaibify.gui.webSocketAuthorization import (
    I_REJECT_AGENT_LANE,
    I_REJECT_BAD_ORIGIN,
    I_REJECT_BAD_TOKEN,
    I_REJECT_INVALID_REQUEST,
)

S_OWNER_KEY = "test-container"
S_ENVIRONMENT_NAME = "ridge environment"
S_CONTAINER_NAME = "ridge-container-7"
S_REPOSITORY_NAME = "analysisPipeline"
DICT_LOOPBACK_ORIGIN = {"origin": "http://localhost"}
DICT_CONTAINER_ORIGIN = {"origin": "http://host.docker.internal:8050"}
PATH_CLAUDE_HELP = (
    pathlib.Path(__file__).resolve().parent / "fixtures" / "hostAgentHelp"
    / "claude-2.1.341.txt"
)


class _RecordedHostShell:
    """Stands in for the PTY: records how the route built it."""

    listBuilt = []

    def __init__(self, connectionHost, sResourceName, dictContainment,
                 dictEnvironmentOverlay=None, sRcfileText=None):
        self.connectionHost = connectionHost
        self.sResourceName = sResourceName
        self.dictContainment = dictContainment
        self.sRcfileText = sRcfileText
        self.sSessionId = "hostAgentSessionEcho"
        self._bRunning = True
        type(self).listBuilt.append(self)

    def fnStart(self):
        return None

    def fbaReadOutput(self):
        self._bRunning = False
        return b"agentPrompt$ "

    def fnSendInput(self, baInput):
        return None

    def fnResize(self, iRows, iColumns):
        return None

    def fnClose(self):
        return None


def fnWriteRegistry(sRegistryDirectory, listProjects):
    os.makedirs(sRegistryDirectory, exist_ok=True)
    with open(os.path.join(sRegistryDirectory, "registry.json"),
              "w") as fileRegistry:
        json.dump({"listProjects": listProjects}, fileRegistry)


def fdictBuildEnvironment(pathRoot, sName, sContainerName):
    """Return a registry entry whose vaibify.yml names one repository."""
    pathFolder = pathRoot / f"folder of {sContainerName}"
    pathFolder.mkdir(parents=True)
    (pathFolder / "vaibify.yml").write_text(
        f"projectName: {sName}\nrepositories:\n"
        f"  - name: {S_REPOSITORY_NAME}\n"
        "    url: https://example.org/analysisPipeline.git\n")
    return {
        "sName": sName, "sDirectory": str(pathFolder),
        "sConfigPath": str(pathFolder / "vaibify.yml"),
        "sContainerName": sContainerName, "sMode": "container",
    }


@pytest.fixture()
def sRegistryDirectory(monkeypatch, tmp_path):
    """Point the registry at a private home's ``.vaibify``."""
    sDirectory = str(tmp_path / "home" / ".vaibify")
    monkeypatch.setattr(registryManager, "_S_REGISTRY_DIRECTORY", sDirectory)
    monkeypatch.setattr(registryManager, "_S_REGISTRY_PATH",
                        os.path.join(sDirectory, "registry.json"))
    monkeypatch.setattr(registryManager, "_S_LOCK_PATH",
                        os.path.join(sDirectory, "registry.lock"))
    return sDirectory


@pytest.fixture()
def fnRecordShells(monkeypatch):
    monkeypatch.setattr(_RecordedHostShell, "listBuilt", [])
    monkeypatch.setattr(terminalRoutes, "HostTerminalSession",
                        _RecordedHostShell)


def fsHostAgentUrl(sToken, sEnvironment, **dictExtra):
    dictQuery = {"sToken": sToken, "sAgent": "claude", "sHub": "environment",
                 "sEnvironment": sEnvironment}
    dictQuery.update(dictExtra)
    from urllib.parse import urlencode
    return "/ws/host-agent?" + urlencode(dictQuery, doseq=True)


def fiCloseCodeOf(client, sUrl, dictHeaders):
    """Return the refusal's close code, or 0 when a session was served.

    A refusal's first message IS the close; an admitted socket's first
    message is the session's "connected", which is reported as 0 at
    once rather than waited past.
    """
    with client.websocket_connect(sUrl, headers=dictHeaders) as websocket:
        dictMessage = websocket.receive()
    if dictMessage["type"] == "websocket.close":
        return dictMessage.get("code", 1000)
    return 0


# ---------------------------------------------------------------------
# The gate.
# ---------------------------------------------------------------------

@pytest.mark.falsification
def testAContainerAgentTokenIsRefusedBeforeAnythingIsBuilt(
    sRegistryDirectory, fnRecordShells, tmp_path, monkeypatch,
):
    """F1: the in-container agent cannot open a host agent.

    It dials in as it really does -- no loopback origin, its own
    environment's genuine agent token -- naming its own environment,
    which is registered. The socket closes with the agent-lane code and
    no identity was minted and no shell was built.

    Kills: gating the socket with the container-session gate, whose
    agent lane admits exactly this caller.
    """
    client, _ = _tConnectGatedClient(DockerDoubleThatCallsTheRealGates())
    fnWriteRegistry(sRegistryDirectory, [fdictBuildEnvironment(
        tmp_path, S_OWNER_KEY, S_OWNER_KEY)])
    listMinted = []
    monkeypatch.setattr(
        terminalRoutes, "fsMintHostAgentResourceId",
        lambda: listMinted.append(1) or "vaibify-host-agent-" + "0" * 45,
    )
    sAgentToken = client.app.state.dictContainerOwners[
        S_OWNER_KEY].sAgentToken
    assert sAgentToken
    iCode = fiCloseCodeOf(
        client, fsHostAgentUrl(sAgentToken, S_OWNER_KEY),
        DICT_CONTAINER_ORIGIN,
    )
    assert iCode == I_REJECT_AGENT_LANE
    assert _RecordedHostShell.listBuilt == []
    assert listMinted == []


@pytest.mark.falsification
def testAnAgentTokenBehindAForgedLoopbackOriginIsStillRefused(
    sRegistryDirectory, fnRecordShells,
):
    """An agent credential is refused first, whatever origin it claims.

    Kills: the gate skipping its agent-credential check.
    """
    client, _ = _tConnectGatedClient(DockerDoubleThatCallsTheRealGates())
    sAgentToken = client.app.state.dictContainerOwners[
        S_OWNER_KEY].sAgentToken
    assert fiCloseCodeOf(
        client, fsHostAgentUrl(sAgentToken, ""), DICT_LOOPBACK_ORIGIN,
    ) == I_REJECT_AGENT_LANE
    dictHeaders = dict(DICT_LOOPBACK_ORIGIN, **{
        "X-Vaibify-Session": "anything"})
    assert fiCloseCodeOf(
        client, fsHostAgentUrl(client.headers["X-Session-Token"], ""),
        dictHeaders,
    ) == I_REJECT_AGENT_LANE
    assert _RecordedHostShell.listBuilt == []


def testABrowserNeedsALoopbackOriginAndItsOwnCredential(
    sRegistryDirectory, fnRecordShells,
):
    client, _ = _tConnectGatedClient(DockerDoubleThatCallsTheRealGates())
    sCredential = client.headers["X-Session-Token"]
    assert fiCloseCodeOf(
        client, fsHostAgentUrl(sCredential, ""), DICT_CONTAINER_ORIGIN,
    ) == I_REJECT_BAD_ORIGIN
    assert fiCloseCodeOf(
        client, fsHostAgentUrl("not-a-credential", ""), DICT_LOOPBACK_ORIGIN,
    ) == I_REJECT_BAD_TOKEN
    assert _RecordedHostShell.listBuilt == []


@pytest.mark.falsification
@pytest.mark.parametrize("dictBad", [
    {"sAgent": "notAnAgent"}, {"sHub": "dashboard"},
    {"sAbout": "<script>"}, {"sEnvironment": "never registered"},
])
def testAnUnknownNameSaysWhichAndClosesAsInvalid(
    sRegistryDirectory, fnRecordShells, dictBad,
):
    """A name the hub does not know is named, then refused as invalid.

    Kills: the refusal closing with an ordinary close code.
    """
    client, _ = _tConnectGatedClient(DockerDoubleThatCallsTheRealGates())
    sUrl = fsHostAgentUrl(
        client.headers["X-Session-Token"], **dict({"sEnvironment": ""}, **dictBad))
    with client.websocket_connect(
        sUrl, headers=DICT_LOOPBACK_ORIGIN,
    ) as websocket:
        dictError = websocket.receive_json()
        dictClose = websocket.receive()
    assert dictError["sType"] == "error"
    assert dictClose["type"] == "websocket.close"
    assert dictClose["code"] == I_REJECT_INVALID_REQUEST
    assert _RecordedHostShell.listBuilt == []


def testTheDetectionListRefusesTheAgentLane(sRegistryDirectory):
    client, _ = _tConnectGatedClient(DockerDoubleThatCallsTheRealGates())
    responseAgent = client.get(
        "/api/host-agents", headers={"X-Vaibify-Session": "anything"})
    assert responseAgent.status_code in (400, 401, 403)


def testTheDetectionListNamesEveryVendorAndNoPath(
    sRegistryDirectory, monkeypatch,
):
    from vaibify.config import hostAgents
    monkeypatch.setattr(hostAgents.shutil, "which", lambda sName: None)
    client, _ = _tConnectGatedClient(DockerDoubleThatCallsTheRealGates())
    dictAnswer = client.get("/api/host-agents").json()
    assert dictAnswer["listAgents"] == []
    assert [dictGuide["sAgent"] for dictGuide in
            dictAnswer["listInstallGuides"]] == [
        "claude", "gemini", "codex", "antigravity"]
    assert "not signed in on this computer" in dictAnswer[
        "sContainerLoginNote"]


# ---------------------------------------------------------------------
# The folder and the identity.
# ---------------------------------------------------------------------

@pytest.mark.falsification
def testTheFolderIsTheRegistrysWhateverThePageSends(
    sRegistryDirectory, fnRecordShells, tmp_path,
):
    """F4: the shell starts in the registry's folder for the environment.

    The page also sends a folder of its own, by every name a careless
    handler might read. The shell's working directory is still the
    registry's ``sDirectory`` for the named environment.

    Kills: taking the working directory from the request.
    """
    client, _ = _tConnectGatedClient(DockerDoubleThatCallsTheRealGates())
    dictProject = fdictBuildEnvironment(
        tmp_path, S_ENVIRONMENT_NAME, S_CONTAINER_NAME)
    fnWriteRegistry(sRegistryDirectory, [dictProject])
    pathElsewhere = tmp_path / "elsewhere"
    pathElsewhere.mkdir()
    sUrl = fsHostAgentUrl(
        client.headers["X-Session-Token"], S_ENVIRONMENT_NAME,
        sDirectory=str(pathElsewhere), sWorkingDirectory=str(pathElsewhere),
        sFolder=str(pathElsewhere),
    )
    with client.websocket_connect(
        sUrl, headers=DICT_LOOPBACK_ORIGIN,
    ) as websocket:
        assert websocket.receive_json()["sType"] == "connected"
    shellBuilt = _RecordedHostShell.listBuilt[0]
    sFolder = shellBuilt.connectionHost._fnResolveProjectRoot(
        shellBuilt.sResourceName)
    assert sFolder == os.path.realpath(dictProject["sDirectory"])
    assert "elsewhere" not in shellBuilt.sRcfileText


@pytest.mark.falsification
def testTheShellsJournalKeyIsOneNoEnvironmentCanOwn(
    sRegistryDirectory, fnRecordShells, tmp_path,
):
    """F5: the host-agent record never shares a journal key with an environment.

    The environment's name is the longest a name may be and spells the
    reserved prefix itself. The shell's key is still a different
    string, is accepted by the journal, and could never be registered
    as an environment: the journal admits one character more than an
    environment name may have, and the key uses it.

    Kills: keying the shell's record by the environment's name.
    """
    sLookalike = hostAgentIdentity.S_HOST_AGENT_RESOURCE_PREFIX + "a" * 44
    assert projectConfig.fbIsStorageSafeName(sLookalike)
    client, _ = _tConnectGatedClient(DockerDoubleThatCallsTheRealGates())
    fnWriteRegistry(sRegistryDirectory, [fdictBuildEnvironment(
        tmp_path, sLookalike, S_CONTAINER_NAME)])
    with client.websocket_connect(fsHostAgentUrl(
        client.headers["X-Session-Token"], sLookalike,
    ), headers=DICT_LOOPBACK_ORIGIN) as websocket:
        assert websocket.receive_json()["sType"] == "connected"
    shellBuilt = _RecordedHostShell.listBuilt[0]
    sKey = shellBuilt.sResourceName
    assert shellBuilt.dictContainment["sContainerName"] == sKey
    assert sKey not in (sLookalike, S_CONTAINER_NAME, S_CONTAINER_ID)
    assert pidFileRegistry.fbIsSafeRegistryName(sKey)
    assert not projectConfig.fbIsStorageSafeName(sKey)
    assert hostAgentIdentity.fbIsHostAgentResourceId(sKey)


def testTheValidatorsDifferByTheOneCharacterTheKeyUses():
    """Pin the margin the identity depends on, read off both validators."""
    assert projectConfig.fbIsStorageSafeName("a" * 63)
    assert not projectConfig.fbIsStorageSafeName("a" * 64)
    assert pidFileRegistry.fbIsSafeRegistryName("a" * 64)
    assert not pidFileRegistry.fbIsSafeRegistryName("a" * 65)
    sKey = hostAgentIdentity.fsMintHostAgentResourceId()
    assert len(sKey) == 64
    assert sKey != hostAgentIdentity.fsMintHostAgentResourceId()


# ---------------------------------------------------------------------
# End to end: the real socket, a real PTY, a fake agent.
# ---------------------------------------------------------------------

def fsWriteFakeClaude(pathBin, pathRecord):
    """Write a ``claude`` that prints the recorded help or logs its launch."""
    pathBin.mkdir()
    pathFake = pathBin / "claude"
    pathFake.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "if sys.argv[1:] == ['--help']:\n"
        f"    sys.stdout.write(open({str(PATH_CLAUDE_HELP)!r}).read())\n"
        "    sys.exit(0)\n"
        "try:\n"
        "    bForeground = os.tcgetpgrp(0) == os.getpgrp()\n"
        "except OSError:\n"
        "    bForeground = False\n"
        f"with open({str(pathRecord)!r}, 'w') as fileRecord:\n"
        "    json.dump({'listArgv': sys.argv, 'sCwd': os.getcwd(),\n"
        "               'bForeground': bForeground}, fileRecord)\n"
        "print('FAKE-CLAUDE-' + 'FINISHED', flush=True)\n"
    )
    pathFake.chmod(0o755)


def fsCollectUntil(websocket, sNeedle, fTimeoutSeconds):
    """Return the socket's output once sNeedle appears, or what came."""
    listChunks = []
    eventFound = threading.Event()

    def fnRead():
        try:
            while not eventFound.is_set():
                dictMessage = websocket.receive()
                if dictMessage["type"] == "websocket.close":
                    break
                baChunk = dictMessage.get("bytes") or b""
                listChunks.append(baChunk.decode("utf-8", "replace"))
                if sNeedle in "".join(listChunks):
                    eventFound.set()
        except Exception:
            eventFound.set()

    threading.Thread(target=fnRead, daemon=True).start()
    eventFound.wait(fTimeoutSeconds)
    return "".join(listChunks)


def testTheRealSocketStartsTheAgentInAskModeInTheRegistryFolder(
    sRegistryDirectory, tmp_path, monkeypatch,
):
    """The whole path: socket, journaled PTY, rcfile, `vaibify agent`, exec.

    HOME and PATH are the test's own, so the shell reads no real
    ``~/.bashrc`` and no real agent can be found. The fake records its
    argv, its working directory, and whether it owns the terminal.
    """
    pathHome = tmp_path / "home"
    monkeypatch.setenv("HOME", str(pathHome))
    pathRecord = tmp_path / "fakeClaudeLaunch.json"
    fsWriteFakeClaude(tmp_path / "agentBin", pathRecord)
    monkeypatch.setenv("PATH", f"{tmp_path / 'agentBin'}:/usr/bin:/bin")
    dictProject = fdictBuildEnvironment(
        tmp_path, S_ENVIRONMENT_NAME, S_CONTAINER_NAME)
    fnWriteRegistry(sRegistryDirectory, [dictProject])
    client, _ = _tConnectGatedClient(DockerDoubleThatCallsTheRealGates())
    sUrl = fsHostAgentUrl(
        client.headers["X-Session-Token"], S_ENVIRONMENT_NAME,
        sAbout="doctorReport",
        sWarning=["pip-install:cassiopeia$(touch PWNED)",
                  f"clone-auth:{S_REPOSITORY_NAME}"],
    )
    with client.websocket_connect(
        sUrl, headers=DICT_LOOPBACK_ORIGIN,
    ) as websocket:
        assert websocket.receive_json()["sType"] == "connected"
        sOutput = fsCollectUntil(websocket, "FAKE-CLAUDE-FINISHED", 120.0)
        listJournals = os.listdir(operationJournal._S_JOURNAL_DIRECTORY)
    assert "FAKE-CLAUDE-FINISHED" in sOutput, sOutput[-2000:]
    assert "YOUR OWN machine" in sOutput
    assert "Starting Claude Code on this computer" in sOutput
    dictLaunch = json.loads(pathRecord.read_text())
    listArgv = dictLaunch["listArgv"]
    assert listArgv[1:3] == ["--permission-mode", "manual"]
    assert dictLaunch["sCwd"] == os.path.realpath(dictProject["sDirectory"])
    assert dictLaunch["bForeground"] is True
    sMessage = listArgv[listArgv.index("--") + 1]
    assert f'environment "{S_ENVIRONMENT_NAME}"' in sMessage
    assert hostAgentBriefing.DICT_BANNER_TOPICS["doctorReport"] in sMessage
    assert startupObservations.DICT_OBSERVATION_MEANINGS[
        "pip-install"][0] in sMessage
    assert f"- {S_REPOSITORY_NAME}: " in sMessage
    assert "cassiopeia" not in sMessage and "PWNED" not in sMessage
    assert not (pathHome / "PWNED").exists()
    assert not os.path.exists(os.path.join(dictProject["sDirectory"], "PWNED"))
    assert len(listJournals) == 1
    assert listJournals[0].startswith(
        hostAgentIdentity.S_HOST_AGENT_RESOURCE_PREFIX)
    assert os.listdir(operationJournal._S_JOURNAL_DIRECTORY) == [], (
        "closing the panel must drain and prove the shell, leaving no record"
    )


# ---------------------------------------------------------------------
# A hub that dies under its agent.
# ---------------------------------------------------------------------

F_HANGUP_SECONDS = 10.0


class _DockerLegThatNeverCreatedThisName:
    """Stands in for the daemon, which never made a container by this name.

    The hub's router sends a name no registry entry holds to its Docker
    leg. Every call is logged and answered with nothing, the daemon's
    answer for a container it does not have.
    """

    def __init__(self):
        self.listCalls = []

    def __getattr__(self, sName):
        if sName.startswith("_"):
            raise AttributeError(sName)

        def fnAnswerWithNothing(*tArguments, **dictKeywords):
            self.listCalls.append(sName)
            return None

        return fnAnswerWithNothing


def fnWriteLingeringClaude(pathBin, pathAlive, bIgnoreHangup):
    """Write a ``claude`` that says it is running, then waits.

    With ``bIgnoreHangup`` it outlives the hangup its hub's death sends,
    as a process an agent started and left running would.
    """
    pathBin.mkdir()
    pathFake = pathBin / "claude"
    sPartial = str(pathAlive) + ".partial"
    pathFake.write_text(
        f"#!{sys.executable}\n"
        "import json, os, signal, sys, time\n"
        "if sys.argv[1:] == ['--help']:\n"
        f"    sys.stdout.write(open({str(PATH_CLAUDE_HELP)!r}).read())\n"
        "    sys.exit(0)\n"
        + ("signal.signal(signal.SIGHUP, signal.SIG_IGN)\n"
           if bIgnoreHangup else "")
        + f"with open({sPartial!r}, 'w') as fileAlive:\n"
        "    json.dump({'iPid': os.getpid(), 'iSession': os.getsid(0)},\n"
        "              fileAlive)\n"
        f"os.rename({sPartial!r}, {str(pathAlive)!r})\n"
        "time.sleep(300)\n"
    )
    pathFake.chmod(0o755)


def _fnBeTheHubOfOneHostAgent(dictRequest):
    """Start the panel's shell as the socket does, then relay it forever."""
    appHub = types.SimpleNamespace(state=types.SimpleNamespace())
    session = terminalRoutes._fsessionBuildHostAgent(appHub, dictRequest)
    session.fnStart()
    while True:
        if not session.fbaReadOutput():
            time.sleep(0.05)


def fbProcessIsAlive(iPid):
    try:
        os.kill(iPid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def fbAwaitProcessEnd(iPid, fTimeoutSeconds):
    fDeadline = time.monotonic() + fTimeoutSeconds
    while fbProcessIsAlive(iPid):
        if time.monotonic() >= fDeadline:
            return False
        time.sleep(0.1)
    return True


def fdictAwaitAgentAlive(pathAlive, processHub):
    """Return the fake agent's pid and session once it says it runs."""
    fDeadline = time.monotonic() + 120.0
    while not pathAlive.exists():
        assert processHub.is_alive(), (
            f"the hub child exited with {processHub.exitcode}")
        assert time.monotonic() < fDeadline, "the agent never started"
        time.sleep(0.2)
    return json.loads(pathAlive.read_text())


def fnEndAgentIfStillItself(dictAgent):
    """SIGKILL the agent only while its pid still wears its session."""
    try:
        if os.getsid(dictAgent["iPid"]) == dictAgent["iSession"]:
            os.kill(dictAgent["iPid"], signal.SIGKILL)
    except OSError:
        pass


@pytest.fixture()
def fdictStrandHostAgent(sRegistryDirectory, tmp_path, monkeypatch):
    """Return a function that leaves one host-agent record behind its hub.

    The panel's shell is started in a forked child exactly as the
    socket starts it, under the test's own HOME and PATH, and relayed
    there until its fake agent says it runs. The child is then
    SIGKILLed: no drain runs, the kernel closes the PTY master, and the
    record stays in flight as the dead hub wrote it. What is left
    running is ended at teardown.
    """
    listHubs, listAgents = [], []

    def fdictStrand(bIgnoreHangup):
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
        pathAlive = tmp_path / "agentAlive.json"
        fnWriteLingeringClaude(tmp_path / "agentBin", pathAlive, bIgnoreHangup)
        monkeypatch.setenv("PATH", f"{tmp_path / 'agentBin'}:/usr/bin:/bin")
        dictProject = fdictBuildEnvironment(
            tmp_path, S_ENVIRONMENT_NAME, S_CONTAINER_NAME)
        fnWriteRegistry(sRegistryDirectory, [dictProject])
        processHub = multiprocessing.get_context("fork").Process(
            target=_fnBeTheHubOfOneHostAgent, args=({
                "sAgent": "claude", "sHub": "environment",
                "sEnvironmentName": S_ENVIRONMENT_NAME, "sAbout": "",
                "listWarnings": [], "sWorkingDirectory": os.path.realpath(
                    dictProject["sDirectory"]),
            },))
        processHub.start()
        listHubs.append(processHub)
        dictAgent = fdictAwaitAgentAlive(pathAlive, processHub)
        listAgents.append(dictAgent)
        listNames = operationJournal.flistJournaledContainerNames()
        assert len(listNames) == 1
        assert hostAgentIdentity.fbIsHostAgentResourceId(listNames[0])
        (sOperationId, dictRecord), = operationJournal.fdictReadJournalOutcome(
            listNames[0])["dictOperations"].items()
        assert dictRecord["sState"] == (
            operationJournal.S_OPERATION_STATE_IN_FLIGHT)
        assert dictRecord["iHolderPid"] == dictAgent["iSession"]
        processHub.kill()
        processHub.join(F_HANGUP_SECONDS)
        assert fbAwaitProcessEnd(dictRecord["iHolderPid"], F_HANGUP_SECONDS), (
            "the PTY hangup did not end the shell")
        return {"sResourceId": listNames[0], "sOperationId": sOperationId,
                "dictAgent": dictAgent}

    yield fdictStrand
    for processHub in listHubs:
        if processHub.is_alive():
            processHub.kill()
            processHub.join(F_HANGUP_SECONDS)
    for dictAgent in listAgents:
        fnEndAgentIfStillItself(dictAgent)


@pytest.mark.falsification
def testAnAgentThatOutlivesItsHubKeepsItsRecordUnsettled(
    fdictStrandHostAgent, monkeypatch,
):
    """F7: a stranded host-agent record is never settled over a live agent.

    The agent ignores the hangup that ends its shell. A hub still
    running finds the record on its reaper cadence and probes it with
    its router, whose Docker leg is the only one that could answer for
    a name no registry entry holds, and answers that nothing is there; a
    restarted hub then probes it at startup with no connection at all.
    Neither settles it: the record is quarantined naming the live
    member, the agent still runs, and the Docker leg was never asked.
    Once the agent has ended, ``vaibify reconcile`` accepts the identity
    and proves the record settled.

    Kills: settling the record on anything but the host's own proof,
    here the Docker leg's answer that no such container exists.
    """
    from vaibify.cli import commandReconcile
    from vaibify.config.containerLock import fnReapStaleContainerLocks
    from vaibify.gui import remnantReapers
    from vaibify.gui.appFactory import _fdictReapOrphanedTerminals
    from vaibify.gui.connectionRouter import ConnectionRouter
    from vaibify.host.hostConnection import HostConnection
    dictStranded = fdictStrandHostAgent(bIgnoreHangup=True)
    sResourceId = dictStranded["sResourceId"]
    dockerLeg = _DockerLegThatNeverCreatedThisName()
    dictReaped = _fdictReapOrphanedTerminals(
        {"docker": ConnectionRouter(dockerLeg, HostConnection())})
    assert dictReaped["sOutcome"] == remnantReapers.S_OUTCOME_RAN
    assert dictReaped["iRemoved"] == 0
    dictRecord = operationJournal.fdictReadJournalOutcome(
        sResourceId)["dictOperations"].get(dictStranded["sOperationId"])
    assert dictRecord is not None, "settled while its agent still ran"
    assert dictRecord["sState"] == (
        operationJournal.S_OPERATION_STATE_NEEDS_RECONCILIATION)
    assert "live member" in dictRecord["sNote"]
    fnReapStaleContainerLocks()
    assert operationJournal.fdictReadJournalOutcome(sResourceId)[
        "dictOperations"] == {dictStranded["sOperationId"]: dictRecord}
    assert fbProcessIsAlive(dictStranded["dictAgent"]["iPid"])
    assert dockerLeg.listCalls == []
    fnEndAgentIfStillItself(dictStranded["dictAgent"])
    assert fbAwaitProcessEnd(
        dictStranded["dictAgent"]["iPid"], F_HANGUP_SECONDS)
    monkeypatch.setattr(
        commandReconcile, "_fconnectionCreateDockerQuietly", lambda: dockerLeg)
    assert commandReconcile.fiRunReconcileCommand(sResourceId, True) == 0
    assert operationJournal.flistJournaledContainerNames() == []
    assert dockerLeg.listCalls == []


def testAnAgentThatHangsUpWithItsHubIsSettledByProof(fdictStrandHostAgent):
    """An ordinary agent ends with its hub's hangup, and startup proves it.

    Nothing of vaibify runs between the hub's death and the agent's: the
    PTY hangup ends the shell and the agent. The restarted hub's startup
    sweep then proves the recorded session empty and removes the record.
    """
    from vaibify.config.containerLock import fnReapStaleContainerLocks
    dictStranded = fdictStrandHostAgent(bIgnoreHangup=False)
    assert fbAwaitProcessEnd(
        dictStranded["dictAgent"]["iPid"], F_HANGUP_SECONDS), (
        "the PTY hangup did not end the agent")
    fnReapStaleContainerLocks()
    assert operationJournal.flistJournaledContainerNames() == []
