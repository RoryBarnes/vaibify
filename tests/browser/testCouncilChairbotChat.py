"""The ask-the-chairbot conversation, driven in a real browser.

Lane 1 of ``design/agentCouncilVerificationLanes.md``: the real
frontend, the real routes, the real controller — and a scripted chat
runner, because the browser lane's fake Docker adapter builds no
containers and this proves the UI journey, nothing about real runners.

A green Python suite says nothing about this file's subject. The chat
tab is ~200 lines of JavaScript that no other test executes, and the
specific failures it can have — a button that binds to nothing, a
transcript that never renders, a poll that wipes the composer — are all
invisible to a string-matching contract test.

What this drives that nothing else can:

- the tab renders, the Open button is bound, and the disclosure is on
  screen BEFORE a runner is built;
- a question typed into the composer reaches the backend and its answer
  appears in the transcript through the poll, not through an optimistic
  local append;
- the composer survives a poll tick that changed nothing (the
  render-signature trap: a per-tick value in the signature wipes a
  half-typed question);
- closing removes the conversation and the tab returns to its opening
  state.
"""

import shutil
import tempfile

import pytest

from vaibify.gui import agentCouncilChat
from vaibify.gui import agentCouncilContext
from vaibify.gui import agentCouncilController
from vaibify.gui import agentCouncilDockerGateway
from vaibify.gui import agentCouncilStore

from .fakeDockerAdapter import S_CONTAINER_ID
from .testCouncilPlanningJourney import (  # noqa: F401 — fixtures
    _fdictClaimAndActivate,
    _fdictStore,
    _fnConveneThroughTheForm,
    _fnScriptedProviderSeam,
    _fnIsolateCouncilStore,
    _fnWaitForState,
    _fsNewestCampaignId,
)


pytestmark = pytest.mark.browser

S_SCRIPTED_ANSWER = ("The time-based cache was rejected because an edit "
                     "inside the window returns a stale answer.")


@pytest.fixture(autouse=True)
def _fnScriptChatRunner(monkeypatch):
    """Answer the chat lane's gateway calls with a scripted runner.

    Declared, not permissive: every primitive the chat lane calls is
    listed here with what it returns, and anything else is left
    unpatched so the real one raises for want of a daemon. This is the
    browser lane's fail-closed fake discipline applied to the council's
    conversation half.
    """
    monkeypatch.setattr(
        agentCouncilDockerGateway, "fdockerCreateCouncilClient",
        lambda *args, **kwargs: object())
    # The gateway FACTORY is deliberately NOT patched. It is shared with
    # the campaign read route, which builds a registry-only view through
    # it, so a double returning a dict of its own shape broke an
    # unrelated route with a 500 — caught here and nowhere else, because
    # only this lane loads the page that polls it.
    monkeypatch.setattr(
        agentCouncilDockerGateway, "fsCreateCampaignInternalNetwork",
        lambda dictGateway, sScope: f"vaibifyCouncilEgress-{sScope}")
    monkeypatch.setattr(
        agentCouncilDockerGateway, "fsLaunchAllowlistProxy",
        lambda dictGateway, sScope, saHostnames: "172.30.0.2")
    monkeypatch.setattr(
        agentCouncilDockerGateway, "fdictRemoveCampaignEgressResources",
        lambda dictGateway, sScope: {
            "bProxyAbsenceProven": True, "bNetworkAbsenceProven": True,
            "saIndeterminateResources": []})
    monkeypatch.setattr(
        agentCouncilDockerGateway, "fdictReserveAndCreateRunner",
        lambda *args, **kwargs: {
            "bCreated": True, "sRefusalReason": "",
            "sHandle": "browser-lane-chat-handle",
            "sReservationId": "browser-lane-chat-reservation",
            "sContainerName": "vaibifyCouncilRunnerBrowserLane",
            "sRole": "runner"})
    monkeypatch.setattr(
        agentCouncilDockerGateway, "fnCopySnapshotIntoRunner",
        lambda *args, **kwargs: None)
    monkeypatch.setattr(
        agentCouncilDockerGateway, "fdictDestroyAndSettle",
        lambda dictGateway, sHandle: {
            "sOutcome": "destroyed", "sReason": ""})
    monkeypatch.setattr(
        agentCouncilDockerGateway, "fdictExecuteBoundedTurn",
        _fdictAnswerAfterADeliberateDelay)
    # The credential lane needs a real project login to extract, which
    # the fake adapter has no file to serve; the delivery is proven in
    # tests/testCouncilChat.py against a real staged host file.
    monkeypatch.setattr(
        agentCouncilChat, "_fnDeliverChatCredential",
        lambda dictSession: None)
    from vaibify.gui import agentCouncilProviders
    monkeypatch.setattr(
        agentCouncilProviders, "fsExplainUnusableRunnerCredential",
        lambda *args: "")
    monkeypatch.setattr(
        agentCouncilContext, "fbaReadSealedSnapshotArchive",
        lambda sRoot, sCampaignId: b"browser-lane-snapshot")


def _fsJsonString(sText):
    import json
    return json.dumps(sText)


# Long enough that the answer CANNOT be ready when the ask action's own
# refetch runs, so the only thing that can put it on screen is a poll
# tick. Without the delay the journey passed with the chat poll deleted
# outright — an answer arriving in milliseconds is not the production
# case, and a test built on it proves nothing about the lane that
# actually delivers a minutes-long answer.
F_SCRIPTED_ANSWER_DELAY_SECONDS = 3.0


def _fdictAnswerAfterADeliberateDelay(*args, **kwargs):
    """Return the scripted stream, slowly. Runs on a worker thread."""
    import time
    time.sleep(F_SCRIPTED_ANSWER_DELAY_SECONDS)
    return {
        "iExitCode": 0,
        "sOutput": '{"type": "system", "model": "browser-lane-model"}\n'
                   '{"type": "result", "result": '
                   + _fsJsonString(S_SCRIPTED_ANSWER) + "}\n",
        "bOutputCapExceeded": False, "bWallClockExceeded": False,
        "iOutputBytes": 128, "bOomKilled": False,
        "fElapsedSeconds": F_SCRIPTED_ANSWER_DELAY_SECONDS,
    }


@pytest.mark.falsification
def testTheChairbotConversationRunsInTheBrowser(pageDashboard, serverHub):
    """Open, ask, read the answer, and close — through the real UI.

    Kills: unbinding the Ask and Open buttons, and never polling the
    chat tab (the scripted runner's 3s delay makes the poll the only
    path).
    """
    _fdictClaimAndActivate(pageDashboard, serverHub)
    _fnConveneThroughTheForm(pageDashboard)
    sCampaignId = _fsNewestCampaignId(serverHub)

    pageDashboard.click('.council-tab[data-tab="chat"]')
    pageDashboard.wait_for_selector("#btnCouncilChatOpen", timeout=16000)
    sDisclosure = pageDashboard.inner_text(".council-chat")
    assert "spends this project's provider subscription" in sDisclosure
    assert "cannot accept a plan" in sDisclosure

    pageDashboard.click("#btnCouncilChatOpen")
    pageDashboard.wait_for_selector("#councilChatQuestion", timeout=16000)

    pageDashboard.fill("#councilChatQuestion",
                       "Why did you reject the time-based cache?")
    pageDashboard.click("#btnCouncilChatAsk")
    # The answer is not ready when the action's own refetch runs, so
    # reaching the screen at all means a POLL TICK put it there.
    pageDashboard.wait_for_selector(
        ".council-chat-chairbot", timeout=30000)

    sTranscript = pageDashboard.inner_text(".council-chat-transcript")
    assert "Why did you reject the time-based cache?" in sTranscript
    assert S_SCRIPTED_ANSWER in sTranscript
    # Mechanically recorded from the stream, never the requested alias.
    assert "browser-lane-model" in pageDashboard.inner_text(
        ".council-chat-status")

    pageDashboard.click("#btnCouncilChatClose")
    pageDashboard.wait_for_selector("#btnCouncilChatOpen", timeout=16000)
    dictControllerState = getattr(
        serverHub.app.state,
        agentCouncilController.S_COUNCIL_CONTROLLER_STATE_KEY)
    assert sCampaignId not in dictControllerState[
        agentCouncilChat.S_CHAT_SESSIONS_KEY], (
        "closing the conversation in the UI left the session behind")

    assert pageDashboard.listPageErrors == []
    assert pageDashboard.listConsoleErrors == []


@pytest.mark.falsification
def testADoubleClickSpendsOneMessageNotTwo(pageDashboard, serverHub):
    """A double-click on Ask is one paid message, never two.

    The scripted runner's 3s delay keeps the first request in flight
    while the second click lands, which is exactly the window a real
    double-click hits. The pending-action state lives in the module
    state object and is derived into the DOM by the render path, so a
    mid-request re-render cannot silently re-enable the button.

    Kills: the action helper dropping the pending-state suppression.
    """
    _fdictClaimAndActivate(pageDashboard, serverHub)
    _fnConveneThroughTheForm(pageDashboard)
    sCampaignId = _fsNewestCampaignId(serverHub)

    pageDashboard.click('.council-tab[data-tab="chat"]')
    pageDashboard.wait_for_selector("#btnCouncilChatOpen", timeout=16000)
    pageDashboard.click("#btnCouncilChatOpen")
    pageDashboard.wait_for_selector("#councilChatQuestion", timeout=16000)

    pageDashboard.fill("#councilChatQuestion", "asked exactly once?")
    pageDashboard.dblclick("#btnCouncilChatAsk")
    pageDashboard.wait_for_selector(
        ".council-chat-chairbot", timeout=30000)

    dictControllerState = getattr(
        serverHub.app.state,
        agentCouncilController.S_COUNCIL_CONTROLLER_STATE_KEY)
    dictSession = dictControllerState[
        agentCouncilChat.S_CHAT_SESSIONS_KEY][sCampaignId]
    listResearcherMessages = [
        dictMessage for dictMessage in dictSession["listMessages"]
        if dictMessage.get("sAuthor") == "researcher"]
    assert len(listResearcherMessages) == 1, (
        "a double-click submitted the researcher's message twice")
    # The settled action restores its controls: the finally clears the
    # pending flag on refusal and success alike, so a stuck-disabled
    # button would mean the flag leaked.
    assert not pageDashboard.is_disabled("#btnCouncilChatAsk")

    assert pageDashboard.listPageErrors == []
    assert pageDashboard.listConsoleErrors == []


@pytest.mark.falsification
def testAPollTickDoesNotWipeAHalfTypedQuestion(pageDashboard, serverHub):
    """The render-signature trap, driven rather than asserted in a string.

    The panel re-renders whenever its signature changes. The idle
    countdown changes on every tick, so a signature that read it would
    replace the composer — and the researcher's half-typed question with
    it — every few seconds. Nothing but a real browser can show that.

    Kills: the idle countdown entering the render signature (the 30s
    wait is load-bearing; 9s spanned no idle tick).

    The surviving TEXT is no longer sufficient evidence, and the reason
    is worth stating because it is the trap this repository has
    recorded: ``_fnHarvestDraftInputs`` now saves every identified
    field before the innerHTML wipe and restores it after, so a panel
    that re-renders on every tick still hands the researcher their
    words back. The defect became invisible to a value assertion
    WITHOUT the guard being restored — the falsification survived on
    two runners while the guard was intact and correct (2026-08-29).

    So this asserts the re-render itself. A DOM node stamped in the
    browser cannot survive ``elBody.innerHTML = ...``; the stamp is
    gone if and only if the panel re-rendered. The value assertion
    stays, because it is the property the researcher actually cares
    about and the two now fail for different reasons.
    """
    _fdictClaimAndActivate(pageDashboard, serverHub)
    _fnConveneThroughTheForm(pageDashboard)
    # The council keeps moving until its first human gate, and each move
    # redraws the panel for a real reason. On a slow runner one landed
    # inside the wait below and read as an idle tick. Let the council
    # reach the gate and the page read it, so only ticks remain.
    _fnWaitForState(
        pageDashboard, serverHub, _fsNewestCampaignId(serverHub),
        "needsHuman", fTimeoutSeconds=60.0)
    pageDashboard.evaluate(
        "async () => { await VaibifyAgentCouncil.fnPollOnceForTest(); }")

    pageDashboard.click('.council-tab[data-tab="chat"]')
    pageDashboard.wait_for_selector("#btnCouncilChatOpen", timeout=16000)
    pageDashboard.click("#btnCouncilChatOpen")
    pageDashboard.wait_for_selector("#councilChatQuestion", timeout=16000)
    # Opening the chat appends a chairbotChatOpened event, and the next
    # poll that reads it redraws the panel for that real reason. On a
    # slow runner that poll landed inside the window below; read it now.
    pageDashboard.evaluate(
        "async () => { await VaibifyAgentCouncil.fnPollOnceForTest(); }")
    pageDashboard.wait_for_selector("#councilChatQuestion", timeout=16000)

    pageDashboard.fill("#councilChatQuestion", "half typed, do not lose me")
    pageDashboard.evaluate(
        "() => { document.getElementById("
        "'councilChatQuestion').dataset.survivedTheTick = 'yes'; }")
    # Comfortably more than two ticks at the idle cadence. A shorter
    # wait let the "put the countdown in the signature" mutation
    # survive, because no tick had landed yet.
    pageDashboard.wait_for_timeout(30000)

    bSameNode = pageDashboard.evaluate(
        "() => document.getElementById('councilChatQuestion')"
        ".dataset.survivedTheTick === 'yes'")
    assert bSameNode, (
        "the composer was replaced by an idle tick — the countdown is "
        "in the render signature again. The draft machinery hides this "
        "from the researcher, but the panel is still rebuilding itself "
        "every few seconds under their cursor")
    assert pageDashboard.input_value("#councilChatQuestion") == (
        "half typed, do not lose me")
    assert pageDashboard.listPageErrors == []
    assert pageDashboard.listConsoleErrors == []


@pytest.mark.falsification
def testARenderMidQuestionKeepsTheKeystrokesLanding(pageDashboard,
                                                   serverHub):
    """A panel rebuild while the researcher types leaves them typing.

    Opening the chat appends an event, and the poll that reads it
    rebuilds the panel for that real reason, usually within a second of
    the composer appearing. The rebuild replaces the focused textarea
    through ``innerHTML``. The draft machinery hands back what was
    already typed, but focus went with the old node, so every later
    keystroke landed on nothing.

    Playwright's ``fill`` is two round trips, focus-and-select and then
    an insert into whatever holds focus, so the same rebuild landing
    between them emptied the composer while ``fill`` reported success.
    The Ask click then read an empty box and sent nothing. That is the
    intermittent webkit failure of
    ``testTheChairbotConversationRunsInTheBrowser`` (CI trace,
    2026-10-24): the panel was rebuilt inside the fill, the composer was
    still empty when the wait timed out, and no ``/chat/ask`` request
    was ever issued.

    The rebuild is forced here through the module's real render path,
    and the stamp proves it happened, so the test does not depend on a
    poll landing in a window a few milliseconds wide.

    Kills: the render dropping the focused field's focus and caret.
    """
    _fdictClaimAndActivate(pageDashboard, serverHub)
    _fnConveneThroughTheForm(pageDashboard)

    pageDashboard.click('.council-tab[data-tab="chat"]')
    pageDashboard.wait_for_selector("#btnCouncilChatOpen", timeout=16000)
    pageDashboard.click("#btnCouncilChatOpen")
    pageDashboard.wait_for_selector("#councilChatQuestion", timeout=16000)

    pageDashboard.click("#councilChatQuestion")
    pageDashboard.keyboard.type("Why did you reject the cache?")
    # The caret is placed directly: Home does not move it on webkit,
    # whose macOS key bindings scroll the document instead.
    pageDashboard.evaluate(
        "() => { document.getElementById('councilChatQuestion')"
        ".setSelectionRange(0, 0); }")
    pageDashboard.keyboard.type("So, ")
    pageDashboard.evaluate(
        "() => { document.getElementById("
        "'councilChatQuestion').dataset.renderStamp = 'before'; }")
    pageDashboard.evaluate(
        "() => { VaibifyAgentCouncil.fnSelectTabForTest('chat'); }")
    bRebuilt = pageDashboard.evaluate(
        "() => !document.getElementById('councilChatQuestion')"
        ".dataset.renderStamp")
    assert bRebuilt, "the forced render did not rebuild the composer"

    pageDashboard.keyboard.type("why ")
    assert pageDashboard.input_value("#councilChatQuestion") == (
        "So, why Why did you reject the cache?"), (
        "keystrokes typed after a panel rebuild were lost or landed "
        "away from the caret")
    assert pageDashboard.listPageErrors == []
    assert pageDashboard.listConsoleErrors == []


def testAwaitingAPollWaitsForTheAlreadyRunningRequest(pageDashboard, serverHub):
    """An awaited real tick cannot finish while another events request is held."""
    _fdictClaimAndActivate(pageDashboard, serverHub)
    _fnConveneThroughTheForm(pageDashboard)
    sCampaignId = _fsNewestCampaignId(serverHub)
    _fnWaitForState(
        pageDashboard, serverHub, sCampaignId, "needsHuman",
        fTimeoutSeconds=60.0,
    )
    listHeldRoutes = []
    sEventsSuffix = "/" + sCampaignId + "/events?"

    def fbIsCouncilEvents(sUrl):
        return "/api/agent-councils/" in sUrl and sEventsSuffix in sUrl

    def fnHoldFirstCouncilPoll(genericRoute):
        if listHeldRoutes:
            genericRoute.continue_()
        else:
            listHeldRoutes.append(genericRoute)
            pageDashboard.evaluate(
                "() => { window.bCouncilPollHeld = true; }",
            )

    pageDashboard.evaluate(
        "() => { window.bCouncilPollHeld = false; }",
    )
    pageDashboard.route(fbIsCouncilEvents, fnHoldFirstCouncilPoll)
    try:
        pageDashboard.evaluate("""() => {
            window.dictCouncilPollAwait = {
                bFirstSettled: false, bSecondSettled: false, bFailed: false,
            };
            VaibifyAgentCouncil.fnPollOnceForTest().then(
                () => { window.dictCouncilPollAwait.bFirstSettled = true; },
                () => { window.dictCouncilPollAwait.bFailed = true;
                        window.dictCouncilPollAwait.bFirstSettled = true; });
        }""")
        pageDashboard.wait_for_function(
            "() => window.bCouncilPollHeld",
            timeout=16000,
        )
        assert len(listHeldRoutes) == 1, (
            "the events route was not held before probing the poll promises")
        assert not pageDashboard.evaluate(
            "() => window.dictCouncilPollAwait.bFirstSettled",
        ), "the first awaited tick finished before its real request"
        assert not pageDashboard.evaluate("""async () => {
            VaibifyAgentCouncil.fnPollOnceForTest().then(
                () => { window.dictCouncilPollAwait.bSecondSettled = true; },
                () => { window.dictCouncilPollAwait.bFailed = true;
                        window.dictCouncilPollAwait.bSecondSettled = true; });
            await new Promise(fnResolve => setTimeout(fnResolve, 0));
            return window.dictCouncilPollAwait.bSecondSettled;
        }"""), "awaiting the busy poll returned before the held request"
    finally:
        for genericRoute in listHeldRoutes:
            genericRoute.continue_()
        pageDashboard.unroute(fbIsCouncilEvents, fnHoldFirstCouncilPoll)
    pageDashboard.wait_for_function(
        "() => window.dictCouncilPollAwait.bFirstSettled && "
        "window.dictCouncilPollAwait.bSecondSettled",
        timeout=16000,
    )
    assert not pageDashboard.evaluate(
        "() => window.dictCouncilPollAwait.bFailed",
    )
    assert len(listHeldRoutes) == 1
    assert pageDashboard.listPageErrors == []
    assert pageDashboard.listConsoleErrors == []


def test_isolation_root_is_a_directory(tmp_path):
    """A guard that the isolation import path is intact off the browser."""
    import os
    assert os.path.isdir(str(tmp_path))
    sTemporary = tempfile.mkdtemp(prefix="councilChatLane")
    shutil.rmtree(sTemporary, ignore_errors=True)
    assert agentCouncilStore.S_COUNCIL_CAMPAIGN_STORE_STATE_KEY
