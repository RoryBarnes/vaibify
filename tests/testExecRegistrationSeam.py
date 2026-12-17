"""Every exec a Vaibify process creates is registered before it starts.

A hub reads an exec as foreign when its id is not registered at the
moment the daemon reports its start (``vaibify.docker.execRegistry``).
So an exec created anywhere but the registration seam reads as foreign
to every hub, and the honest quiescence claim it feeds turns into a
false alarm on Vaibify's own work. Two guards:

- the scan: no module under ``vaibify/`` creates an exec except through
  ``execRegistry`` -- neither docker-py's ``exec_create`` / ``exec_run``
  nor a ``docker exec`` argv;
- the order: on every path that starts an exec, its registration is on
  disk when the start request reaches the daemon.
"""

import ast
import pathlib
from types import SimpleNamespace

import pytest

from vaibify.docker import disposableContainer, execRegistry
from vaibify.docker.dockerConnection import DockerConnection
from vaibify.gui import agentCouncilDockerGateway

PATH_PACKAGE = pathlib.Path(__file__).resolve().parent.parent / "vaibify"
S_SEAM_MODULE = "docker/execRegistry.py"
SET_EXEC_CREATING_ATTRIBUTES = frozenset({"exec_create", "exec_run"})

# The `docker exec -it` launcher the CLI's interactive shell used until it
# moved to an API-created, registered exec (cliShellContainment). It lives
# in a maintainer-gated module, so its deletion is the maintainer's; until
# then it is exempt from the scan only while nothing calls it, which
# testTheRetiredDockerExecLauncherHasNoCaller holds.
T_RETIRED_DOCKER_EXEC_LAUNCHER = (
    "docker/containerManager.py", "fprocessLaunchInteractiveExec",
)


def _fbIsDockerExecArgv(nodeSequence):
    """Return True for a literal argv holding ``"docker", "exec"`` in a row."""
    listValues = [
        nodeElement.value if isinstance(nodeElement, ast.Constant) else None
        for nodeElement in nodeSequence.elts
    ]
    return any(
        listValues[iIndex:iIndex + 2] == ["docker", "exec"]
        for iIndex in range(len(listValues) - 1)
    )


class _BypassFinder(ast.NodeVisitor):
    """Collect each exec creation in one module, named by its function."""

    def __init__(self, sRelativePath):
        self.sRelativePath = sRelativePath
        self.listFunctionNames = ["<module>"]
        self.listBypasses = []

    def _fnVisitFunction(self, nodeFunction):
        self.listFunctionNames.append(nodeFunction.name)
        self.generic_visit(nodeFunction)
        self.listFunctionNames.pop()

    visit_FunctionDef = _fnVisitFunction
    visit_AsyncFunctionDef = _fnVisitFunction

    def _fnRecord(self, nodeAny, sForm):
        self.listBypasses.append(
            f"{self.sRelativePath}:{nodeAny.lineno} "
            f"{self.listFunctionNames[-1]}: {sForm}"
        )

    def visit_Call(self, nodeCall):
        if (isinstance(nodeCall.func, ast.Attribute)
                and nodeCall.func.attr in SET_EXEC_CREATING_ATTRIBUTES
                and self.sRelativePath != S_SEAM_MODULE):
            self._fnRecord(nodeCall, f".{nodeCall.func.attr}(")
        self.generic_visit(nodeCall)

    def _fnVisitSequence(self, nodeSequence):
        tWhere = (self.sRelativePath, self.listFunctionNames[-1])
        if _fbIsDockerExecArgv(nodeSequence) and tWhere != (
                T_RETIRED_DOCKER_EXEC_LAUNCHER):
            self._fnRecord(nodeSequence, '["docker", "exec", ...]')
        self.generic_visit(nodeSequence)

    visit_List = _fnVisitSequence
    visit_Tuple = _fnVisitSequence


def _flistBypassesInSource(sRelativePath, sSource):
    finderBypass = _BypassFinder(sRelativePath)
    finderBypass.visit(ast.parse(sSource))
    return finderBypass.listBypasses


def _flistPackageModules():
    return [
        (pathModule.relative_to(PATH_PACKAGE).as_posix(),
         pathModule.read_text(encoding="utf-8"))
        for pathModule in sorted(PATH_PACKAGE.rglob("*.py"))
    ]


@pytest.mark.falsification
def testEveryExecCreatingCallGoesThroughTheRegistrationSeam():
    """No module but execRegistry creates an exec.

    Kills: dockerConnection.fsExecCreate calling
    ``self._clientDocker.api.exec_create`` directly instead of the seam.
    """
    listBypasses = []
    for sRelativePath, sSource in _flistPackageModules():
        listBypasses.extend(_flistBypassesInSource(sRelativePath, sSource))
    assert listBypasses == [], (
        "these create an exec without registering it, so every hub reads "
        "it as foreign; route them through vaibify.docker.execRegistry:\n  "
        + "\n  ".join(listBypasses)
    )


@pytest.mark.parametrize("sSource, sForm", [
    ("def fnRun(client):\n    client.api.exec_create('c', 'ls')\n",
     ".exec_create("),
    ("def fnRun(container):\n    container.exec_run('ls')\n", ".exec_run("),
    ("import subprocess\ndef fnRun():\n"
     "    subprocess.run(['docker', 'exec', 'c', 'ls'])\n",
     '["docker", "exec", ...]'),
    ("def fnRun(s):\n    return ('docker', 'exec', '-it', s)\n",
     '["docker", "exec", ...]'),
])
def testTheScanCatchesEachWayToCreateAnExec(sSource, sForm):
    listBypasses = _flistBypassesInSource("gui/someModule.py", sSource)
    assert len(listBypasses) == 1 and listBypasses[0].endswith(sForm)


def testTheScanExemptsOnlyTheSeamAndTheRetiredLauncher():
    sCreate = "def fnRun(client):\n    client.api.exec_create('c', 'ls')\n"
    assert _flistBypassesInSource(S_SEAM_MODULE, sCreate) == []
    sLauncher = (
        "def fprocessLaunchInteractiveExec(s):\n"
        "    return ['docker', 'exec', '-it', s]\n"
        "def fnOther(s):\n    return ['docker', 'exec', s]\n"
    )
    listBypasses = _flistBypassesInSource(
        T_RETIRED_DOCKER_EXEC_LAUNCHER[0], sLauncher)
    assert [sLine.split(" ")[1] for sLine in listBypasses] == ["fnOther:"]


def testTheRetiredDockerExecLauncherHasNoCaller():
    """The scan's one exemption shields no live path."""
    sLauncher = T_RETIRED_DOCKER_EXEC_LAUNCHER[1]
    listCallers = []
    for sRelativePath, sSource in _flistPackageModules():
        for nodeAny in ast.walk(ast.parse(sSource)):
            if isinstance(nodeAny, ast.Call) and sLauncher in {
                    getattr(nodeAny.func, "attr", None),
                    getattr(nodeAny.func, "id", None)}:
                listCallers.append(f"{sRelativePath}:{nodeAny.lineno}")
    assert listCallers == [], (
        f"{sLauncher} runs an unregistered `docker exec`; it may not be "
        f"called: {listCallers}"
    )


class _SocketDouble:
    def settimeout(self, fSeconds):
        pass


class RecordingDaemon:
    """A docker-py API double noting, at each start, whether the exec was registered."""

    def __init__(self):
        self.iCreated = 0
        self.listRegisteredAtStart = []

    def exec_create(self, sContainer, *listArguments, **dictKeywords):
        self.iCreated += 1
        return {"Id": f"{self.iCreated:064x}"}

    def exec_start(self, sExecId, **dictKeywords):
        self.listRegisteredAtStart.append(
            execRegistry.fbIsExecRegistered(sExecId))
        if dictKeywords.get("socket"):
            return _SocketDouble()
        return (b"", b"") if dictKeywords.get("demux") else b""

    def exec_inspect(self, sExecId):
        return {"ExitCode": 0}


def _fconnectionOver(daemonRecording):
    dockerClient = SimpleNamespace(api=daemonRecording)
    container = SimpleNamespace(
        id="c" * 64, client=dockerClient,
        attrs={"Config": {"User": "researcher", "Env": []}},
        image=SimpleNamespace(attrs={"Config": {"User": "researcher"}}),
    )
    connection = DockerConnection.__new__(DockerConnection)
    connection._clientDocker = dockerClient
    connection.fcontainerGetById = lambda sContainerId: container
    return connection


def _fnStartStreamedCommand(daemonRecording):
    _fconnectionOver(daemonRecording).ftRunInContainerStreamed(
        "c" * 64, "true", sUser="root")


def _fnStartRootShellProbe(daemonRecording):
    _fconnectionOver(daemonRecording).ftRunRootShellProbe("c" * 64, "true")


def _fnStartInteractiveExec(daemonRecording):
    connection = _fconnectionOver(daemonRecording)
    sExecId = connection.fsExecCreate(
        "c" * 64, sUser="researcher", listCommand=["/bin/sh"])
    connection.fsocketExecStart(sExecId)


def _fnStartDisposableExec(daemonRecording):
    disposableContainer._ftStartExecStream(
        SimpleNamespace(api=daemonRecording),
        {"sContainerId": "c" * 64, "sExecUser": "researcher"}, ["true"], False)


def _fnStartCouncilExec(daemonRecording):
    agentCouncilDockerGateway._ftStartExecStream(
        SimpleNamespace(api=daemonRecording), "c" * 64, ["true"], False)


@pytest.mark.falsification
@pytest.mark.parametrize("fnStartExec", [
    _fnStartStreamedCommand, _fnStartRootShellProbe, _fnStartInteractiveExec,
    _fnStartDisposableExec, _fnStartCouncilExec,
], ids=lambda fnStartExec: fnStartExec.__name__.removeprefix("_fnStart"))
def testEveryExecIsRegisteredBeforeItStarts(fnStartExec):
    """The registration is on disk when the start reaches the daemon.

    Kills: ftRunRegisteredExec starting the exec before registering it.
    """
    daemonRecording = RecordingDaemon()
    fnStartExec(daemonRecording)
    assert daemonRecording.listRegisteredAtStart == [True], (
        "an exec started before its registration existed; a hub reads "
        f"it as foreign: {daemonRecording.listRegisteredAtStart}"
    )
