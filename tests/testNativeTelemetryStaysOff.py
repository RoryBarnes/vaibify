"""Every vaibify app keeps FastAPI's native request telemetry off.

FastAPI 0.165 instruments a request whenever OpenTelemetry reports a
configured provider. These tests make OpenTelemetry report one -- a
tracer provider that records being asked for a tracer -- and send a
request through the workflow viewer and the setup wizard. Neither may
ask it for anything: a hub holding credentials must not export request
data, and FastAPI's judgment of "configured" broke every request on
2026-12-04 (see ``vaibify/gui/nativeTelemetry.py``).

The provider is reported through OpenTelemetry's public
``get_tracer_provider``, so the tests keep guarding after FastAPI fixes
its own judgment. Without OpenTelemetry installed FastAPI has no native
telemetry to turn off, and the module is skipped with that reason.
"""

from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from vaibify.gui import pipelineServer
from vaibify.install import setupServer

opentelemetryTrace = pytest.importorskip(
    "opentelemetry.trace",
    reason="without OpenTelemetry, FastAPI has no native telemetry",
)


class _RecordingTracerProvider:
    """A provider OpenTelemetry reports as configured; it records asks."""

    def __init__(self):
        self.listAsked = []

    def get_tracer(self, *args, **kwargs):
        self.listAsked.append(args)
        raise AssertionError("FastAPI asked for a tracer")


def _fnRequireNoTelemetry(app):
    providerRecording = _RecordingTracerProvider()
    with patch.object(opentelemetryTrace, "get_tracer_provider",
                      return_value=providerRecording):
        clientApp = TestClient(app, raise_server_exceptions=False)
        responseHttp = clientApp.get("/")
    assert providerRecording.listAsked == [], (
        "FastAPI instrumented a vaibify request: its native telemetry is "
        "on, so request data can leave the hub")
    assert responseHttp.status_code != 500, responseHttp.text


def testTheWorkflowAppKeepsNativeTelemetryOff():
    """The hub and viewer factory passes the opt-out to FastAPI()."""
    with patch.object(pipelineServer, "_fconnectionCreateDocker",
                      return_value=MagicMock()):
        app = pipelineServer.fappCreateApplication(iExpectedPort=0)
    _fnRequireNoTelemetry(app)


def testTheSetupWizardKeepsNativeTelemetryOff(tmp_path):
    """The setup wizard passes the opt-out to FastAPI()."""
    _fnRequireNoTelemetry(
        setupServer.fappCreateSetupWizard(sOutputDirectory=str(tmp_path)))
