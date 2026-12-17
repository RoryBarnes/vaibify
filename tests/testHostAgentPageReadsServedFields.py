"""The Ask-an-agent page reads exactly the fields the hub serves.

The browser lane answers ``GET /api/host-agents`` with a stand-in
payload, so a renamed field on either side would leave every browser
journey green while the real chooser showed nothing. This test drives
the real route and binds its field names to the ones
``scriptHostAgent.js`` reads.
"""

import re
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from vaibify.config import hostAgents
from vaibify.gui.routes import terminalRoutes

S_PAGE_SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "vaibify" / "gui" / "static" / "scriptHostAgent.js"
)


def _fsetFieldsThePageReads(sObjectName):
    sScript = S_PAGE_SCRIPT.read_text(encoding="utf-8")
    return set(re.findall(sObjectName + r"\.([A-Za-z]+)", sScript))


def _fdictServedPayload(monkeypatch):
    dictAgent = {
        "sAgent": "claude", "sDisplayName": "Claude Code",
        "bEnabled": True, "sAskModeDescription": "asks first",
        "sDisabledReason": "", "bFenceAvailable": True,
        "listAskModeArguments": ["--permission-mode", "manual"],
        "bSystemPromptOption": True,
    }
    monkeypatch.setattr(
        hostAgents, "flistDetectHostAgents", lambda: [dict(dictAgent)])
    app = FastAPI()
    terminalRoutes._fnRegisterHostAgentDetection(app)
    responseHttp = TestClient(app).get("/api/host-agents")
    assert responseHttp.status_code == 200
    return responseHttp.json()


def testThePageReadsOnlyServedAgentFields(monkeypatch):
    dictPayload = _fdictServedPayload(monkeypatch)
    setServedAgentFields = set(dictPayload["listAgents"][0])
    setRead = _fsetFieldsThePageReads("dictAgent")
    assert setRead, "the page reads no agent field; the pattern drifted"
    assert setRead <= setServedAgentFields, setRead - setServedAgentFields


def testThePageReadsOnlyServedGuideAndListFields(monkeypatch):
    dictPayload = _fdictServedPayload(monkeypatch)
    setServedGuideFields = set(dictPayload["listInstallGuides"][0])
    setReadGuide = _fsetFieldsThePageReads("dictGuide")
    assert setReadGuide <= setServedGuideFields, (
        setReadGuide - setServedGuideFields)
    setReadDetection = _fsetFieldsThePageReads("dictDetection")
    assert setReadDetection <= set(dictPayload), (
        setReadDetection - set(dictPayload))


def testTheRouteServesNoLaunchArguments(monkeypatch):
    """The chooser needs names and reasons, not how an agent is run."""
    dictPayload = _fdictServedPayload(monkeypatch)
    for dictAgent in dictPayload["listAgents"]:
        assert "listAskModeArguments" not in dictAgent
