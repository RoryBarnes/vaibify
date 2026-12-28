"""Fixtures for the browser lane: a real server, a real browser.

The application under test is the real hub built by
``fappCreateHubApplication`` and served by a real uvicorn on an
ephemeral port, so the browser loads the actual IIFE modules, fetches
its own session token, and opens real WebSockets. Only the Docker
adapter is replaced, and only through a test-setup patch of
``pipelineServer._fconnectionCreateDocker`` -- never a production
parameter, environment variable, or "test mode". A runtime switch that
swapped the Docker adapter would be an attack surface, not a
convenience.

``iExpectedPort`` is passed for real, so the DNS-rebinding Host check
runs rather than being opted out of the way the in-process TestClient
harness does.
"""

import contextlib
import json
import os
import pathlib
import shutil
import socket
import tempfile
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from tests.browser.fakeDockerAdapter import (
    FailClosedDockerAdapter,
    S_CONTAINER_NAME,
)
from tests.homeVisibleTempRoot import fpathHomeVisibleTempRoot


S_REQUIRE_BROWSER_ENV = "VAIBIFY_REQUIRE_BROWSER"

# Which engine this run drives. The lane was Chromium-only for its whole
# life, which is a coverage claim it never made out loud: a defect that
# lives in one engine's event or clipboard behavior is invisible to it,
# and the researcher's daily browser is not the one it ran. Engines are
# NOT the OS/Python matrix this lane deliberately refuses -- running the
# same engine 24 times tells you nothing new, whereas a second engine
# executes genuinely different code, which is the entire point.
S_BROWSER_ENGINE_ENV = "VAIBIFY_BROWSER"
S_DEFAULT_BROWSER_ENGINE = "chromium"
T_SUPPORTED_BROWSER_ENGINES = ("chromium", "firefox", "webkit")


def fsSelectedBrowserEngine():
    """Return the engine this run drives, refusing an unknown name."""
    sEngine = os.environ.get(
        S_BROWSER_ENGINE_ENV, S_DEFAULT_BROWSER_ENGINE,
    ).strip().lower() or S_DEFAULT_BROWSER_ENGINE
    if sEngine not in T_SUPPORTED_BROWSER_ENGINES:
        raise ValueError(
            f"{S_BROWSER_ENGINE_ENV}={sEngine!r} is not one of "
            f"{', '.join(T_SUPPORTED_BROWSER_ENGINES)}. A typo must "
            "fail here rather than silently running Chromium and "
            "reporting coverage of an engine that was never driven."
        )
    return sEngine

# The two host projects the lane's registry carries beside the one
# container. Named here so a journey can address them without
# re-deriving the seed.
S_HOST_PROJECT_READY = "hostLaneReady"
S_HOST_PROJECT_MISSING = "hostLaneMissing"

pytestmark = pytest.mark.browser


def _fnRequirePlaywright():
    """Import Playwright, or skip -- unless the run demanded it.

    Same contract as the live-Docker lane: a CI job whose whole purpose
    is browser coverage must not report success because the browser was
    missing.
    """
    try:
        import playwright.sync_api  # noqa: F401
        return
    except ImportError:
        pass
    if os.environ.get(S_REQUIRE_BROWSER_ENV):
        pytest.fail(
            "Playwright is not installed, but "
            f"{S_REQUIRE_BROWSER_ENV} is set: this run was required to "
            "exercise the frontend, so skipping would report a false "
            "green. Install with: pip install -e '.[browser]' && "
            "python -m playwright install chromium"
        )
    pytest.skip(
        "playwright not installed; pip install -e '.[browser]' && "
        "python -m playwright install chromium"
    )


def fsocketBindLoopbackPort():
    """Return a socket HELD on a free loopback port, for uvicorn to serve.

    The lane used to ask the OS for a free port, release it, and let
    uvicorn bind that number moments later. Under parallel workers the
    release is a window: another worker's hub can be handed the same
    number in between, and the loser's readiness probe then connects to
    the WINNER's hub. Holding the bound socket and passing it to
    ``uvicorn.Server.run(sockets=...)`` closes the window, because the
    port is never free again until this hub is done with it.
    """
    socketListening = socket.socket()
    socketListening.bind(("127.0.0.1", 0))
    return socketListening


def _fnWaitUntilServing(iPort, fTimeoutSeconds=20.0):
    """Block until the port accepts a connection, or fail loudly."""
    fDeadline = time.monotonic() + fTimeoutSeconds
    while time.monotonic() < fDeadline:
        try:
            with socket.create_connection(
                ("127.0.0.1", iPort), timeout=0.5,
            ):
                return
        except OSError:
            time.sleep(0.05)
    raise RuntimeError(
        f"The hub never started listening on port {iPort}."
    )


# The workflow the host journey opens and runs. It is a REAL git repo
# with a REAL script, because the point of the host lane is that no
# adapter stands between the dashboard and the machine: the step this
# runs is run by the actual HostConnection, through the actual gated
# and journaled launch, against the actual filesystem.
S_HOST_WORKFLOW_NAME = "hostLaneProject"
S_HOST_STEP_NAME = "MakeNumbers"
S_HOST_STEP_OUTPUT = "numbers.json"
S_HOST_DECLARATION_STEP_NAME = "AI Declaration"

_S_HOST_STEP_SCRIPT = """import argparse
import json

parserArguments = argparse.ArgumentParser()
parserArguments.add_argument("--output", required=True)
namespaceArguments = parserArguments.parse_args()
with open(namespaceArguments.output, "w") as fileOutput:
    json.dump({"listValues": [1, 2, 3]}, fileOutput)
print("wrote " + namespaceArguments.output)
"""


def fdictHostWorkflowDocument():
    """Return the project document the host journey opens."""
    return {
        "sPlotDirectory": "Plot",
        "sFigureType": "png",
        "iNumberOfCores": 1,
        "listSteps": [{
            "sName": S_HOST_STEP_NAME,
            "sStepId": "make-numbers",
            "sDirectory": S_HOST_STEP_NAME,
            "bRunEnabled": True,
            "bPlotOnly": False,
            "saDataCommands": [
                "python3 makeNumbers.py --output " + S_HOST_STEP_OUTPUT,
            ],
            "saOutputDataFiles": [S_HOST_STEP_OUTPUT],
            "saPlotCommands": [],
            "saPlotFiles": [],
        }, {
            # A second step no journey RUNS: the stop test needs a
            # step that can wear an in-flight light while the first
            # step's finished light is backed by (stubbed) server
            # state — one step cannot wear both.
            "sName": "Second Stage",
            "sStepId": "second-stage",
            "sDirectory": "SecondStage",
            "bRunEnabled": True,
            "bPlotOnly": False,
            "saDataCommands": [
                "python3 -c \"print('second stage ran')\"",
            ],
            "saOutputDataFiles": [],
            "saPlotCommands": [],
            "saPlotFiles": [],
        }, {
            # A third step no journey runs, and that CANNOT be run:
            # the declaration kind's command block is empty by
            # construction, which is what the run-light column has to
            # report honestly. Shaped exactly like the one
            # fdictBuildAiDeclarationStep emits, including the
            # slug-conforming directory, so a regression in either
            # lands here.
            "sName": S_HOST_DECLARATION_STEP_NAME,
            "sStepId": "ai-declaration",
            "sDirectory": "AIDeclaration",
            "sStepKind": "ai-declaration",
            "sDeclarationFile": "AI_USAGE.md",
            "bRunEnabled": True,
            "bPlotOnly": False,
            "bInteractive": True,
            "saDataCommands": [],
            "saOutputDataFiles": [],
            "saPlotCommands": [],
            "saPlotFiles": [],
        }],
    }


def fnAnswerTheEntryDialog(page, sChoice="default"):
    """Answer the dialog a click on a project opens, when it opens one.

    A project click either asks how terminals and agent chats start
    (``body[data-entry-state="asking"]``) or goes straight in: Admin >
    Projects kept the environment's terminals live, so there is nothing
    to ask (scriptEntryChoice.js, ruling 1). The page records which as
    it decides, synchronously in the click, so this reads the answer
    instead of guessing with a timeout. Tests that are not about the
    dialog take Default, the first-entry view they were written against.
    """
    page.wait_for_function(
        "() => document.body.dataset.entryState !== 'reading'",
        timeout=20000)
    if page.evaluate("() => document.body.dataset.entryState") != "asking":
        return
    page.check(
        f'#modalEntryChoice input[name="entryChoice"][value="{sChoice}"]')
    page.wait_for_selector(
        "#btnEntryContinue:not([disabled])", timeout=20000)
    page.click("#btnEntryContinue")


def fnOpenTheSeededHostWorkflow(
    pageDashboard, serverHub, bAwaitProjectBlock=False,
    sEntryChoice="default",
):
    """Acknowledge the host warning and open the seeded workflow.

    Ten test modules had a private copy of this, in four variants that
    differed by one wait: five had gained
    ``wait_for_selector(".project-block-header")`` and five had not.
    That is the drift itself -- a shared step that had to agree with
    itself and stopped -- so the wait is a parameter rather than a
    coin flip, and a caller that needs the Project block says so.

    It defaults OFF because that is what the majority did; turning it
    on for everyone would be a behaviour change smuggled in as a
    cleanup, and a test that deliberately reads the page before the
    Project block renders would start reading it after.
    """
    pageDashboard.goto(serverHub.fsBootstrapUrl(), wait_until="load")
    pageDashboard.wait_for_selector(
        f'.container-tile[data-name="{S_HOST_PROJECT_READY}"]',
        timeout=15000,
    )
    # The previous test's page may still hold the tile: a context close
    # does not release a claim (release is decided by the WebSocket
    # closing and the grace reaper, never by an unload beacon), and the
    # hub counts that socket live until its close frame or ping timeout
    # arrives. A test that opened the tile 0.6 s after its neighbour
    # closed clicked a locked tile for thirty seconds (browser-chromium,
    # 2026-09-20). Wait for the tile to be claimable; the bound exceeds
    # the socket ping timeout plus the reap grace.
    pageDashboard.wait_for_selector(
        f'.container-tile[data-name="{S_HOST_PROJECT_READY}"]'
        ':not(.container-tile--locked)',
        timeout=90000,
    )
    pageDashboard.click(
        f'.container-tile[data-name="{S_HOST_PROJECT_READY}"] '
        '.container-tile-main',
    )
    pageDashboard.wait_for_selector("#modalConfirm", timeout=10000)
    pageDashboard.click("#btnConfirmOk")
    pageDashboard.wait_for_selector(
        f"text={S_HOST_WORKFLOW_NAME}", timeout=20000,
    )
    pageDashboard.click(f"text={S_HOST_WORKFLOW_NAME}")
    fnAnswerTheEntryDialog(pageDashboard, sEntryChoice)
    pageDashboard.wait_for_selector(
        f"text={S_HOST_STEP_NAME}", timeout=20000,
    )
    if bAwaitProjectBlock:
        # The BODY, not the banner. Since the block holds its first
        # paint until the lock verdict is in, the banner appears over
        # a "this may take a moment" placeholder with no requirement
        # rows under it -- so waiting on the banner alone returns
        # before anything a caller wants to read exists, and every
        # caller that asked for this wait wants the rendered block.
        pageDashboard.wait_for_selector(
            "#projectBlock .requirement-group", timeout=30000,
        )


S_STORED_CREDENTIAL_SCRIPT = (
    "() => window.sessionStorage.getItem('vaibifySessionCredential')")


def fnOpenTheDashboardUntilItHoldsACredential(page, serverHub):
    """Navigate with a fresh capability, and wait until it is redeemed.

    An idle network is not a redeemed capability. On a slow runner the
    page had not yet stored its credential when the network went
    quiet, and the test's next API call met the session middleware's
    401 (Firefox, 2026-10-13).
    """
    page.goto(serverHub.fsBootstrapUrl(), wait_until="networkidle")
    page.wait_for_function(S_STORED_CREDENTIAL_SCRIPT, timeout=15000)


def fnLoadThePickerUntilItsButtonsListen(pageDashboard, serverHub):
    """Load the dashboard and return once a click on the picker is heard.

    The picker's buttons (``#btnAddContainer`` and its neighbours) are
    static HTML, visible the moment the page loads, but their handlers
    are bound only after the session-token round trip. Waiting for a
    button to be visible therefore returns before a click on it does
    anything; on an idle machine the round trip had finished by the
    click, and under parallel workers the click landed first and was
    lost. A project tile is rendered from a fetch issued after the
    handlers are bound, so it is the earliest proof they are.
    """
    pageDashboard.goto(serverHub.fsBootstrapUrl(), wait_until="load")
    pageDashboard.wait_for_selector(".container-tile", timeout=15000)


def fnSeedRunnableHostWorkflow(sProjectDirectory):
    """Make the ready host project a git repo holding a runnable step.

    Every vaibify workflow must live inside a git repository, and the
    project document lives at ``.vaibify/projects/<name>.json`` where
    discovery looks for it. Committing is deliberate: an empty repo has
    no HEAD, and the git badges the workflow view fetches on open would
    then be answering about a repository with no commits rather than
    about an ordinary one.
    """
    import subprocess
    sStepDirectory = os.path.join(sProjectDirectory, S_HOST_STEP_NAME)
    os.makedirs(sStepDirectory, exist_ok=True)
    with open(
        os.path.join(sStepDirectory, "makeNumbers.py"), "w",
    ) as fileScript:
        fileScript.write(_S_HOST_STEP_SCRIPT)
    for sDirectoryName in ("SecondStage", "AIDeclaration"):
        sStageDirectory = os.path.join(
            sProjectDirectory, sDirectoryName,
        )
        os.makedirs(sStageDirectory, exist_ok=True)
        with open(
            os.path.join(sStageDirectory, ".gitkeep"), "w",
        ) as fileKeep:
            fileKeep.write("")
    # One reproducibility-envelope file, so the Level 2 / Level 3
    # published-copy split has something to be disjoint ABOUT. Without
    # it both halves of that assertion pass vacuously: no envelope file
    # exists, so none is misfiled into the Level 2 section either.
    with open(
        os.path.join(sProjectDirectory, "reproduce.sh"), "w",
    ) as fileReproduce:
        fileReproduce.write("#!/bin/sh\necho reproduce\n")
    sProjectsDirectory = os.path.join(
        sProjectDirectory, ".vaibify", "projects",
    )
    os.makedirs(sProjectsDirectory, exist_ok=True)
    with open(
        os.path.join(sProjectsDirectory, S_HOST_WORKFLOW_NAME + ".json"),
        "w",
    ) as fileWorkflow:
        json.dump(fdictHostWorkflowDocument(), fileWorkflow)
    for listCommand in (
        ["git", "init", "-q"],
        ["git", "config", "user.email", "lane@example.invalid"],
        ["git", "config", "user.name", "Browser Lane"],
        ["git", "add", "-A"],
        ["git", "-c", "commit.gpgsign=false", "commit", "-q",
         "-m", "seed"],
    ):
        subprocess.run(
            listCommand, cwd=sProjectDirectory, check=True,
            capture_output=True,
        )


# The rule for where this lands, and why each branch of it exists, is
# in tests/homeVisibleTempRoot.py, shared with the suite-wide redirect
# of the ephemeral secret root.
PATH_BROWSER_LANE_TMP_ROOT = fpathHomeVisibleTempRoot()


@contextlib.contextmanager
def _fnIsolateProjectRegistry():
    """Point the global registry at a throwaway directory.

    ``registryManager`` resolves ``~/.vaibify/registry.json`` at import
    time. Without this the lane reads -- and could write -- the
    researcher's real project list, so a CI-shaped test would behave
    differently on a developer machine and could damage live state.
    Seeded with the one container the fake Docker adapter reports, so
    what the browser renders is fully determined by this file, plus
    two host projects. The host entries are here rather than in a
    fixture of their own because the picker renders one list: a host
    tile that behaved correctly in isolation but broke the container
    tile beside it would pass a separate fixture and fail a user.
    One is READY (its directory and config exist) and one is MISSING
    (nothing on disk), which are the two host states the picker has.
    """
    from vaibify.config import registryManager
    # Beneath the user's home (so the wizard exercises the real path
    # guard) but inside a gitignored subdir (so a killed run's leftover
    # can never be committed) — see PATH_BROWSER_LANE_TMP_ROOT.
    PATH_BROWSER_LANE_TMP_ROOT.mkdir(parents=True, exist_ok=True)
    from tests.conftest import fcontextRedirectEveryStateStore
    with tempfile.TemporaryDirectory(
        dir=str(PATH_BROWSER_LANE_TMP_ROOT),
    ) as sHome, fcontextRedirectEveryStateStore(sHome):
        sRegistry = os.path.join(sHome, "registry.json")
        sReadyDirectory = os.path.join(sHome, S_HOST_PROJECT_READY)
        os.makedirs(sReadyDirectory, exist_ok=True)
        with open(
            os.path.join(sReadyDirectory, "vaibify.yml"), "w",
        ) as fileConfig:
            fileConfig.write(f"projectName: {S_HOST_PROJECT_READY}\n")
        fnSeedRunnableHostWorkflow(sReadyDirectory)
        sContainerDirectory = os.path.join(sHome, "browserLaneProject")
        os.makedirs(sContainerDirectory, exist_ok=True)
        with open(
            os.path.join(sContainerDirectory, "vaibify.yml"), "w",
        ) as fileConfig:
            fileConfig.write(
                f"projectName: {S_CONTAINER_NAME}\nnetworkMode: isolated\n",
            )
        with open(sRegistry, "w") as fileHandle:
            json.dump({"listProjects": [{
                "sName": S_CONTAINER_NAME,
                "sContainerName": S_CONTAINER_NAME,
                "sDirectory": os.path.join(sHome, "browserLaneProject"),
                "sConfigPath": os.path.join(
                    sHome, "browserLaneProject", "vaibify.yml",
                ),
            }, {
                "sName": S_HOST_PROJECT_READY,
                "sContainerName": S_HOST_PROJECT_READY,
                "sMode": "host",
                "sDirectory": sReadyDirectory,
                "sConfigPath": os.path.join(
                    sReadyDirectory, "vaibify.yml",
                ),
            }, {
                "sName": S_HOST_PROJECT_MISSING,
                "sContainerName": S_HOST_PROJECT_MISSING,
                "sMode": "host",
                "sDirectory": os.path.join(
                    sHome, S_HOST_PROJECT_MISSING,
                ),
                "sConfigPath": os.path.join(
                    sHome, S_HOST_PROJECT_MISSING, "vaibify.yml",
                ),
            }]}, fileHandle)
        # Preferences are host-global at ~/.vaibify/preferences.json,
        # and the host-warning acknowledgement is a real write to it.
        # Without this the lane records acknowledgements against the
        # researcher's own preferences file, for temp directories that
        # stop existing the moment the run ends.
        #
        # The JOURNAL and lock directories are redirected for the same
        # reason, found the hard way (2026-08-15): the host journeys
        # write real host-exec and terminal records, and a journey
        # that dies mid-run left IN-FLIGHT records in the
        # researcher's real ~/.vaibify/journal — which then wedged
        # every later hub whose startup resolution met them.
        from vaibify.config import preferencesStore
        from vaibify.config import containerLock, operationJournal
        # The hub's scheduled re-verify stamps its first pass a short
        # delay after start, outside any test's own redirect.
        from vaibify.reproducibility import scheduledReverify
        # A layout save lands a second after a click, and a closing
        # page sends its last one on pagehide: both can arrive after
        # the test that caused them has undone its own redirect.
        from vaibify.config import dashboardRecords
        # The hub binds its control socket at startup, before any
        # test's own redirect. Its directory comes from the system
        # temporary root, not sHome: an AF_UNIX path is capped at 104
        # bytes on macOS, and sHome inside a deep checkout passes that.
        from vaibify.gui import hostControlChannel
        with tempfile.TemporaryDirectory(
            prefix="vaibifyControl",
        ) as sControlDirectory, patch.object(
            hostControlChannel, "_S_CONTROL_DIRECTORY", sControlDirectory,
        ), patch.object(
            scheduledReverify, "fsReverifyStatePath",
            lambda: os.path.join(sHome, "reverifyState.json"),
        ), patch.object(
            dashboardRecords, "fsDashboardStateRoot",
            lambda: os.path.join(sHome, "dashboardState"),
        ), patch.object(
            registryManager, "_S_REGISTRY_DIRECTORY", sHome,
        ), patch.object(
            registryManager, "_S_REGISTRY_PATH", sRegistry,
        ), patch.object(
            registryManager, "_S_LOCK_PATH",
            os.path.join(sHome, "registry.lock"),
        ), patch.object(
            preferencesStore, "_S_PREFERENCES_DIRECTORY", sHome,
        ), patch.object(
            preferencesStore, "_S_PREFERENCES_PATH",
            os.path.join(sHome, "preferences.json"),
        ), patch.object(
            preferencesStore, "_S_LOCK_PATH",
            os.path.join(sHome, "preferences.lock"),
        ), patch.object(
            operationJournal, "_S_JOURNAL_DIRECTORY",
            os.path.join(sHome, "journal"),
        ), patch.object(
            containerLock, "_S_LOCK_DIRECTORY",
            os.path.join(sHome, "locks"),
        ), patch.object(
            containerLock, "_S_LIFECYCLE_LOCK_DIRECTORY",
            os.path.join(sHome, "lifecycleLocks"),
        ):
            yield sHome


def _fnRefuseEgressDockerCall(listArguments, fTimeoutSeconds=None):
    """The lane models no egress daemon, so every egress command is refused."""
    from vaibify.docker.egressProxy import EgressSetupError
    raise EgressSetupError(
        "the browser lane models no Docker daemon for project egress: "
        + " ".join(listArguments[:2]))


@contextlib.contextmanager
def _fcontextKeepHubHooksOffTheRealDaemon(connectionDocker=None):
    """Keep the hub's own daemon clients away from the developer's daemon.

    The connection factory supplies the fake to ``pipelineServer``;
    registered-project image and status reads use that same finite world.
    Several startup hooks and reapers build their OWN Docker access, and
    on a developer machine they acted on real resources: the egress
    reconcile removed a running project's proxy (2026-11-08, reproduced
    with a decoy), and the council reconcile destroys every council
    runner whose peer lock it cannot see, which in a re-rooted lock
    directory is all of them. Each is refused or emptied here for the
    hub's whole life, not per test, because the hooks run at startup,
    between tests and at shutdown. The X server check is answered
    "absent" so the lane never runs ``xhost`` against the real display.
    """
    if connectionDocker is None:
        connectionDocker = FailClosedDockerAdapter()
    from vaibify.docker import (
        containerManager as moduleContainerManager,
        imageBuilder as moduleImageBuilder,
    )
    from vaibify.config import registryManager as moduleRegistryManager
    fnConvertOriginal = moduleRegistryManager.fnConvertProjectToContainer

    def fnConvertAndRecord(*args, **kwargs):
        fnConvertOriginal(*args, **kwargs)
        sNewName = args[1] if len(args) > 1 else kwargs["sNewName"]
        connectionDocker.fnRecordConvertedContainer(
            moduleRegistryManager.fdictGetProject(sNewName))

    from vaibify.docker import projectEgress
    from vaibify.gui import appFactory, serverLifespan, x11Lifecycle
    with patch.object(
        appFactory, "_fdockerCreateCouncilClientOrNone", lambda: None,
    ), patch.object(
        projectEgress, "_fprocessDocker", _fnRefuseEgressDockerCall,
    ), patch.object(
        x11Lifecycle, "fbXServerAvailable", lambda: False,
    ), patch.object(
        serverLifespan, "_fdictReclaimOnce", lambda: {},
    ), patch.object(
        moduleImageBuilder, "fbImageExists", connectionDocker.fbImageExists,
    ), patch.object(
        moduleImageBuilder, "fsReadStagedImageCreatedIso", connectionDocker.fsReadStagedImageCreatedIso,
    ), patch.object(
        moduleContainerManager, "fdictGetContainerStatus", connectionDocker.fdictGetContainerStatus,
    ), patch.object(
        moduleRegistryManager, "fnConvertProjectToContainer", fnConvertAndRecord,
    ):
        yield


def fconnectionCreateWizardDockerAdapter():
    """Declare the running and unbuilt objects in the browser fixture."""
    connectionDocker = FailClosedDockerAdapter()
    for sName in (
        "browser-codex", "browser-antigravity", "browser-opencode",
        "browser-cline", "browser-openhands", "browser-pi",
    ):
        connectionDocker.dictLifecycleFacts[sName] = {
            "sContainerId": "", "sImageIdentity": "", "bImageExists": False,
            "sState": "not found", "sStagedCreatedIso": "",
        }
    return connectionDocker


# Module scope, NOT session scope. These fixtures hold `patch.object`
# on pipelineServer and registryManager open across the yield; at
# session scope those patches stay live while every other test module
# runs, which silently redirected the whole suite's Docker factory and
# project registry. Module scope tears them down as soon as the browser
# module finishes.
@pytest.fixture(scope="module")
def serverHub():
    """Serve the real hub over the fail-closed Docker adapter."""
    _fnRequirePlaywright()
    import uvicorn
    from vaibify.gui import pipelineServer
    from vaibify.gui.appFactory import fappCreateHubApplication

    from vaibify.gui import browserSession

    adapterDocker = fconnectionCreateWizardDockerAdapter()
    socketListening = fsocketBindLoopbackPort()
    iPort = socketListening.getsockname()[1]
    with socketListening, _fnIsolateProjectRegistry() as sHome, patch.object(
        pipelineServer, "_fconnectionCreateDocker",
        lambda *args, **kwargs: adapterDocker,
    ), _fcontextKeepHubHooksOffTheRealDaemon(adapterDocker):
        app = fappCreateHubApplication(iExpectedPort=iPort)
        # The council's durable store root is derived from $HOME, which
        # this lane does NOT override — so without this the test hub
        # shares the RESEARCHER's ~/.vaibify/agentCouncils, and its
        # startup reconcile classifies their in-flight campaign as
        # `interrupted`. That is not hypothetical: running this suite
        # killed a live council mid-turn (2026-08-24). Re-rooted BEFORE
        # uvicorn starts, because the reconcile runs in the lifespan
        # startup hook.
        from vaibify.gui import agentCouncilStore
        app.state.dictCouncilCampaignStore = (
            agentCouncilStore.fdictCreateCampaignStore(
                sDurableStoreRoot=os.path.join(sHome, "agentCouncils")))
        configServer = uvicorn.Config(
            app, host="127.0.0.1", port=iPort, log_level="warning",
        )
        server = uvicorn.Server(configServer)
        threadServer = threading.Thread(
            target=server.run, kwargs={"sockets": [socketListening]},
            daemon=True,
        )
        threadServer.start()
        sBaseUrl = f"http://127.0.0.1:{iPort}"

        def fsBootstrapUrl():
            """Mint a fresh launch capability and return the bootstrap URL.

            Sweep A retired the shared-token oracle, so the dashboard
            authenticates only by redeeming a capability carried in the URL
            fragment. Each navigation mints its own capability, exactly as
            ``vaibify open`` launches a real browser.
            """
            sCapability = browserSession.fsMintBootstrapCapability(
                app.state.dictBrowserSessions,
            )
            return f"{sBaseUrl}/#bootstrap={sCapability}"

        try:
            _fnWaitUntilServing(iPort)
            yield SimpleNamespace(
                iPort=iPort,
                sBaseUrl=sBaseUrl,
                fsBootstrapUrl=fsBootstrapUrl,
                sHome=sHome,
                adapterDocker=adapterDocker,
                app=app,
                # A closed page does not stop a request the server has
                # already started; a journey that must not leak work
                # into the next one waits for this to reach zero.
                fiCountInFlightRequests=lambda: len(
                    server.server_state.tasks),
                fgenericCallOnTheHubLoop=lambda fnCall: (
                    fgenericCallOnTheLoopOf(server, fnCall)),
            )
        finally:
            server.should_exit = True
            threadServer.join(timeout=10)


def fgenericCallOnTheLoopOf(server, fnCall):
    """Run ``fnCall()`` on a served hub's event loop; return its result.

    The hub changes its owner map and its live-work registries on that
    loop, so a check-then-change made from the test thread is not the
    check-then-change the hub makes: the hub can admit work between
    the two. Run on the loop, both happen in one tick, as they do
    inside the hub.
    """
    import asyncio
    loopHub = server.servers[0].get_loop()

    async def fgenericCallInsideTheLoop():
        return fnCall()

    return asyncio.run_coroutine_threadsafe(
        fgenericCallInsideTheLoop(), loopHub,
    ).result(timeout=10)


@pytest.fixture(scope="module")
def serverSetupWizard():
    """Serve the real setup wizard on an ephemeral port, Host check armed.

    The wizard writes ``vaibify.yml`` into a throwaway directory beneath
    the lane's scratch root, so a journey can assert on the file the
    page actually caused to be written.
    """
    _fnRequirePlaywright()
    import uvicorn
    from vaibify.gui import browserSession
    from vaibify.install.setupServer import fappCreateSetupWizard

    PATH_BROWSER_LANE_TMP_ROOT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        dir=str(PATH_BROWSER_LANE_TMP_ROOT),
    ) as sOutputDirectory, fsocketBindLoopbackPort() as socketListening:
        iPort = socketListening.getsockname()[1]
        app = fappCreateSetupWizard(
            sOutputDirectory=sOutputDirectory, iExpectedPort=iPort,
        )
        server = uvicorn.Server(uvicorn.Config(
            app, host="127.0.0.1", port=iPort, log_level="warning",
        ))
        threadServer = threading.Thread(
            target=server.run, kwargs={"sockets": [socketListening]},
            daemon=True,
        )
        threadServer.start()
        sBaseUrl = f"http://127.0.0.1:{iPort}"

        def fsBootstrapUrl():
            sCapability = browserSession.fsMintBootstrapCapability(
                app.state.dictBrowserSessions,
            )
            return f"{sBaseUrl}/#bootstrap={sCapability}"

        try:
            _fnWaitUntilServing(iPort)
            yield SimpleNamespace(
                sBaseUrl=sBaseUrl, fsBootstrapUrl=fsBootstrapUrl,
                sOutputDirectory=sOutputDirectory,
            )
        finally:
            server.should_exit = True
            threadServer.join(timeout=10)


@pytest.fixture(scope="module")
def browserEngine():
    """A single headless browser of the selected engine for the lane."""
    _fnRequirePlaywright()
    from playwright.sync_api import sync_playwright
    sEngine = fsSelectedBrowserEngine()
    with sync_playwright() as playwrightDriver:
        browser = getattr(playwrightDriver, sEngine).launch()
        yield browser
        browser.close()


S_ARTIFACT_DIRECTORY = "test-results"


def fpathArtifactDirectoryForTest(nodeTest):
    """Return the one directory that holds a test's trace, video and log.

    Keyed by the test's MODULE as well as its name, because a name is
    not unique across the lane (two modules each define
    ``test_an_unready_project_is_told_what_is_missing``). Keyed by name
    alone, a passing test's cleanup deleted the directory a same-named
    test was still recording into on another worker -- and, even run
    serially, deleted the failure artifacts an earlier same-named test
    had left for CI to upload.
    """
    return (
        pathlib.Path(S_ARTIFACT_DIRECTORY)
        / f"{nodeTest.path.stem}.{nodeTest.name}"
    )


@pytest.hookimpl(tryfirst=True, hookwrapper=True)
def pytest_runtest_makereport(item, call):
    """Stash each phase's report so fixtures can see the outcome."""
    outcome = yield
    setattr(item, f"report_{call.when}", outcome.get_result())


@pytest.fixture
def fnKeepBrowserLifecycleReadsOnTheDeclaredAdapter(
    fnStubTheDockerBinaryStatusProbes, serverHub, monkeypatch,
):
    """Apply the browser's declared state after the ordinary daemon stubs."""
    del fnStubTheDockerBinaryStatusProbes
    from vaibify.docker import (
        containerManager as moduleContainerManager,
        imageBuilder as moduleImageBuilder,
    )
    monkeypatch.setattr(
        moduleImageBuilder, "fbImageExists", serverHub.adapterDocker.fbImageExists,
    )
    monkeypatch.setattr(
        moduleImageBuilder, "fsReadStagedImageCreatedIso",
        serverHub.adapterDocker.fsReadStagedImageCreatedIso,
    )
    monkeypatch.setattr(
        moduleContainerManager, "fdictGetContainerStatus",
        serverHub.adapterDocker.fdictGetContainerStatus,
    )


@pytest.fixture
def pageDashboard(
    browserEngine, serverHub, request, fnKeepBrowserLifecycleReadsOnTheDeclaredAdapter,
):
    """A fresh page that records every console error and page error.

    The recorded lists are attached to the page object so a journey can
    assert on them. Console noise is not filtered: the bar for this
    application is zero errors, because a single ReferenceError means a
    module failed to evaluate and every module below it in load order
    is dead.

    Tracing and video are configured HERE rather than through
    pytest-playwright's ``--tracing`` / ``--video`` options. Those are
    implemented inside the plugin's own ``context`` fixture, and this
    fixture builds its context directly, so passing those flags on the
    command line produced no artifacts at all -- a CI step that
    promised a trace on failure and uploaded an empty directory.
    """
    del fnKeepBrowserLifecycleReadsOnTheDeclaredAdapter
    pathArtifacts = fpathArtifactDirectoryForTest(request.node)
    pathArtifacts.mkdir(parents=True, exist_ok=True)
    contextBrowser = browserEngine.new_context(
        record_video_dir=str(pathArtifacts),
    )
    contextBrowser.tracing.start(screenshots=True, snapshots=True)
    page = contextBrowser.new_page()
    page.listConsoleErrors = []
    page.listPageErrors = []
    page.on("console", lambda message: (
        page.listConsoleErrors.append(message.text)
        if message.type == "error" else None
    ))
    page.on("pageerror", lambda error: page.listPageErrors.append(
        str(error)
    ))

    yield page

    # A polled request can be inside a route handler when the journey
    # ends; closing the context then disposes the response the handler
    # is still reading, and the sync API raises that handler's error at
    # the NEXT call on the connection -- the next journey's
    # new_context (Firefox, CI, 2026-10-16). Unrouting first, ignoring
    # the errors of handlers already running, keeps each journey's
    # routes from failing the one after it.
    page.unroute_all(behavior="ignoreErrors")
    bFailed = any(
        getattr(getattr(request.node, f"report_{sPhase}", None),
                "failed", False)
        for sPhase in ("setup", "call")
    )
    if bFailed:
        contextBrowser.tracing.stop(
            path=str(pathArtifacts / "trace.zip")
        )
        page.screenshot(path=str(pathArtifacts / "failure.png"))
        (pathArtifacts / "console.log").write_text(
            "\n".join(page.listConsoleErrors + page.listPageErrors)
        )
        contextBrowser.close()
    else:
        contextBrowser.tracing.stop()
        contextBrowser.close()
        shutil.rmtree(pathArtifacts, ignore_errors=True)
    fnWaitForTheHubToDrain(serverHub)


F_HUB_DRAIN_TIMEOUT_SECONDS = 20.0


def fnWaitForTheHubToDrain(serverHub):
    """Return once the closed page's requests and their execs have finished.

    Closing a page does not stop a request the server already started;
    its handler runs on, and its execs are journaled against the
    project. A journey's own teardown then dropped its claims under
    that work, and the next journey found the project BUSY -- its tile
    locked before the click -- in nine runs of ten on one file and now
    and then on others (measured, 2026-10-11). This runs in the page's
    teardown, which pytest runs before every autouse claim-dropping
    fixture's, so each journey's work settles while its claim stands.
    Bounded, and a timeout fails naming what was still pending.
    """
    from vaibify.config import operationJournal
    fDeadline = time.monotonic() + F_HUB_DRAIN_TIMEOUT_SECONDS
    while True:
        iInFlight = serverHub.fiCountInFlightRequests()
        listBusy = [
            sName for sName in operationJournal.flistJournaledContainerNames()
            if operationJournal.fdictResolveContainerJournal(
                sName, None, bPersistResolution=False,
            )["sResolution"] == operationJournal.S_RESOLUTION_BUSY]
        if iInFlight == 0 and not listBusy:
            return
        if time.monotonic() > fDeadline:
            pytest.fail(
                f"the journey left {iInFlight} request(s) in flight and "
                f"these projects busy: {listBusy} after "
                f"{F_HUB_DRAIN_TIMEOUT_SECONDS:g} s")
        time.sleep(0.05)
