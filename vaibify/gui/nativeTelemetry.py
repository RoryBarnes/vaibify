"""Keep FastAPI's own request telemetry off in every vaibify app.

FastAPI 0.165 instruments every request through OpenTelemetry whenever
it judges a provider configured, and can export spans, metrics and logs
(exception messages and stack traces included) to an endpoint named by
an environment variable. A hub that holds a researcher's credentials
has no use for that, and must not send request data wherever a shell
variable points. The judgment is also fragile: opentelemetry-api 1.46.0
moved its default logger provider, FastAPI read the unconfigured default
as configured, and every request answered 500 (2026-12-04). 1.46.1 ended
the 500s the same day, but FastAPI still instruments every request with
nothing configured. Turning the signals off skips the instrumentation
whatever the providers say. A
FastAPI without the option has no native telemetry, so it is given
nothing.
"""

import inspect

from fastapi import FastAPI

__all__ = ["fdictBuildTelemetryOptOutKeywords"]

DICT_NATIVE_TELEMETRY_OFF = {
    "tracing": False,
    "metrics": False,
    "logs": False,
    "auto_configure": False,
}


def fdictBuildTelemetryOptOutKeywords():
    """Return the ``FastAPI()`` keywords that switch its telemetry off."""
    if "telemetry" not in inspect.signature(FastAPI.__init__).parameters:
        return {}
    return {"telemetry": dict(DICT_NATIVE_TELEMETRY_OFF)}
