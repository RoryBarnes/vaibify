"""Ask an agent, end to end through the real page.

The other journeys answer the agent list and the socket with stand-ins
so they can assert exactly what the page sends. This one stands in for
nothing but the agent: the real page asks the real hub which agents are
installed, dials the real host-agent socket with the browser's own
credential, and the hub starts a journaled shell on this machine that
runs ``vaibify agent``, which starts a fake ``claude`` that writes down
how it was started. It is the only journey that proves the names the
page sends are the names the hub accepts.

The hub runs in this process, so HOME and PATH are the test's own: the
home-folder default lands in a temporary directory and no real agent can
be found.
"""

import json
import os

import pytest

from tests.testHostAgentSocket import fsWriteFakeClaude

pytestmark = pytest.mark.browser

S_FINISHED_MARKER = "FAKE-CLAUDE-FINISHED"


def _fsReadPanelText(pageDashboard):
    return pageDashboard.evaluate(
        """() => {
            var elRows = document.querySelector("#hostAgentPanel .xterm-rows");
            return elRows ? elRows.textContent : "";
        }""")


@pytest.mark.falsification
def testThePageStartsAnInstalledAgentInAskModeAtHome(
    pageDashboard, serverHub, tmp_path, monkeypatch,
):
    """The real page, the real hub and a real shell start the agent.

    Kills: the page naming a parameter the hub's validator does not read.
    """
    pathHome = tmp_path / "home"
    pathHome.mkdir()
    pathRecord = tmp_path / "fakeClaudeLaunch.json"
    fsWriteFakeClaude(tmp_path / "agentBin", pathRecord)
    monkeypatch.setenv("HOME", str(pathHome))
    monkeypatch.setenv("PATH", f"{tmp_path / 'agentBin'}:/usr/bin:/bin")
    pageDashboard.goto(serverHub.fsBootstrapUrl(), wait_until="load")
    pageDashboard.wait_for_selector(".container-tile", timeout=15000)
    pageDashboard.click("#btnHubHelp")
    pageDashboard.click("#modalInfo .host-agent-ask")
    pageDashboard.wait_for_selector(
        "#modalInfo .host-agent-chooser", timeout=20000)
    elChoice = pageDashboard.locator(
        '#modalInfo .host-agent-choice button:has-text("Claude Code")')
    assert elChoice.is_enabled()
    elChoice.click()
    pageDashboard.wait_for_function(
        """(sMarker) => {
            var elRows = document.querySelector("#hostAgentPanel .xterm-rows");
            var sText = elRows ? elRows.textContent : "";
            return sText.indexOf(sMarker) >= 0 ||
                sText.indexOf("Error:") >= 0;
        }""",
        arg=S_FINISHED_MARKER, timeout=120000,
    )
    sPanel = _fsReadPanelText(pageDashboard)
    assert "Error:" not in sPanel, sPanel
    assert "YOUR OWN machine" in sPanel
    dictLaunch = json.loads(pathRecord.read_text())
    assert dictLaunch["listArgv"][1:3] == ["--permission-mode", "manual"]
    assert dictLaunch["sCwd"] == os.path.realpath(str(pathHome))
    pageDashboard.click("#btnHostAgentClose")
    pageDashboard.click("#btnConfirmOk")
    pageDashboard.wait_for_selector("#hostAgentPanel", state="hidden")
    assert pageDashboard.listPageErrors == []
