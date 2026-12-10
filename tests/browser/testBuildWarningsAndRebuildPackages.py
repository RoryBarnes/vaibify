"""Browser verification for startup warning actions and pre-rebuild packages.

Drives ``scriptConfigPatch.js`` inside a real browser against the live
hub app, checking:
- Per-warning action buttons rendered from ``listParsedWarnings``.
- Dropped-package checklist, import hints, diff preview, preview
  invalidation when selection changes, and apply -> Rebuild now flow.
- Redacted startup-log modal filtering and full-tail toggle.
- Pre-rebuild ad-hoc package checklist inside ``#modalConfirm``, including
  aborting before stopping/building when ``/config-patch`` fails.
"""

import json

import pytest

from tests.browser.conftest import fnOpenTheSeededHostWorkflow
from tests.browser.fakeDockerAdapter import S_CONTAINER_NAME
from tests.browser.testContainerizeFromPinnedImage import (
    _fnListTheTileAsBuiltWithAnObtainablePin,
    _fnWaitForPicker,
)

pytestmark = pytest.mark.browser

S_TILE = f'.container-tile[data-name="{S_CONTAINER_NAME}"]'
S_PREVIEW_MEASURED = (
    "Files in the container's writable layer, including 12 KB in /tmp, "
    "are discarded; mounted volumes and host directories are preserved."
)


def _fnSurfaceSampleWarnings(page):
    page.evaluate(
        """(sName) => {
            VaibifyContainerManager.fnSurfaceReadinessOutcome({
                sStatus: "ok",
                bReady: true,
                saWarnings: [
                    "sample-repo: requirements-dropped: absent: pyyaml unused-tool",
                    "helper-repo: pip-not-a-package: no setup.py",
                    "helper-repo: clone-branch: missing branch",
                    "engine-repo: c-build: make opt succeeded but bin/ has no executables",
                    "Secret token unavailable: run gh auth login.",
                ],
                listParsedWarnings: [
                    {
                        sLine: "sample-repo: requirements-dropped: absent: pyyaml unused-tool",
                        sSubject: "sample-repo",
                        sCode: "requirements-dropped",
                        sReason: "absent: pyyaml unused-tool",
                        sAction: "add-packages",
                        listDroppedPackages: ["pyyaml", "unused-tool"],
                    },
                    {
                        sLine: "helper-repo: pip-not-a-package: no setup.py",
                        sSubject: "helper-repo",
                        sCode: "pip-not-a-package",
                        sReason: "no setup.py",
                        sAction: "set-reference",
                        listDroppedPackages: [],
                    },
                    {
                        sLine: "helper-repo: clone-branch: missing branch",
                        sSubject: "helper-repo",
                        sCode: "clone-branch",
                        sReason: "missing branch",
                        sAction: "change-branch",
                        listDroppedPackages: [],
                    },
                    {
                        sLine: "engine-repo: c-build: make opt succeeded but bin/ has no executables",
                        sSubject: "engine-repo",
                        sCode: "c-build",
                        sReason: "make opt succeeded but bin/ has no executables",
                        sAction: "view-log",
                        listDroppedPackages: [],
                    },
                    {
                        sLine: "Secret token unavailable: run gh auth login.",
                        sSubject: "",
                        sCode: "",
                        sReason: "Secret token unavailable: run gh auth login.",
                        sAction: "",
                        listDroppedPackages: [],
                    },
                ],
            }, "cid-distinct-0001", sName);
        }""",
        S_CONTAINER_NAME,
    )


def testDroppedPackagesModalPreviewsInvalidatesAndApplies(pageDashboard, serverHub):
    listPatchBodies = []
    pageDashboard.route(
        "**/api/containers/*/warning-package-hints*",
        lambda route: route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps({"bChecked": True, "listImported": ["pyyaml"]}),
        ),
    )

    def fnHandlePatch(route):
        dictBody = json.loads(route.request.post_data or "{}")
        listPatchBodies.append(dictBody)
        listPkgs = dictBody.get("listAddPythonPackages", [])
        sDiff = "--- vaibify.yml (current)\n+++ vaibify.yml (proposed)\n" + "".join(
            f"+  - {sPkg}\n" for sPkg in listPkgs
        )
        route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps({
                "bApplied": not dictBody.get("bDryRun", False),
                "bChanged": bool(listPkgs),
                "bRebuildRequired": bool(listPkgs),
                "sDiff": sDiff,
                "listAddedPythonPackages": listPkgs,
                "listAddedSystemPackages": [],
                "listAppliedRepositoryUpdates": [],
                "listSkippedAlreadyPresent": [],
            }),
        )

    pageDashboard.route("**/api/containers/*/config-patch", fnHandlePatch)
    fnOpenTheSeededHostWorkflow(pageDashboard, serverHub)
    _fnSurfaceSampleWarnings(pageDashboard)

    assert pageDashboard.locator(".build-warning-action").count() == 4
    pageDashboard.click('.build-warning-action[data-warning-action="add-packages"]')
    pageDashboard.wait_for_selector("#modalConfigPatch", timeout=5000)
    pageDashboard.wait_for_selector("#btnConfigPatchSelectImported:visible", timeout=5000)
    assert pageDashboard.is_disabled("#btnConfigPatchApply")

    pageDashboard.click("#btnConfigPatchSelectImported")
    assert pageDashboard.is_checked('.config-patch-pkg-list input[value="pyyaml"]')
    assert not pageDashboard.is_checked('.config-patch-pkg-list input[value="unused-tool"]')

    pageDashboard.click("#btnConfigPatchPreview")
    pageDashboard.wait_for_selector("#btnConfigPatchApply:enabled", timeout=5000)
    assert "+  - pyyaml" in pageDashboard.text_content(".config-patch-diff")

    pageDashboard.check('.config-patch-pkg-list input[value="unused-tool"]')
    assert pageDashboard.is_disabled("#btnConfigPatchApply")

    pageDashboard.click("#btnConfigPatchPreview")
    pageDashboard.wait_for_selector("#btnConfigPatchApply:enabled", timeout=5000)
    pageDashboard.click("#btnConfigPatchApply")
    pageDashboard.wait_for_selector("#btnConfigPatchRebuild", timeout=5000)

    assert listPatchBodies[0]["bDryRun"] is True
    assert listPatchBodies[0]["listAddPythonPackages"] == ["pyyaml"]
    assert listPatchBodies[2]["bDryRun"] is False
    assert listPatchBodies[2]["listAddPythonPackages"] == ["pyyaml", "unused-tool"]
    assert pageDashboard.listPageErrors == []


def testStartupLogModalFiltersAndShowsFullTail(pageDashboard, serverHub):
    listSubjects = []

    def fnHandleLogs(route):
        sUrl = route.request.url
        bFiltered = "sSubject=engine-repo" in sUrl
        listSubjects.append("engine-repo" if bFiltered else "")
        route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps({
                "sState": "available",
                "sSubject": "engine-repo" if bFiltered else "",
                "bFiltered": bFiltered,
                "bTruncated": False,
                "iLineCount": 2 if bFiltered else 4,
                "sLog": "[vaib] engine-repo filtered" if bFiltered else "[vaib] full log tail",
            }),
        )

    pageDashboard.route("**/api/containers/*/startup-logs*", fnHandleLogs)
    fnOpenTheSeededHostWorkflow(pageDashboard, serverHub)
    _fnSurfaceSampleWarnings(pageDashboard)

    pageDashboard.click('.build-warning-action[data-warning-action="view-log"]')
    pageDashboard.wait_for_selector("#modalStartupLogs", timeout=5000)
    pageDashboard.wait_for_selector("#btnStartupLogFull:visible", timeout=5000)
    assert "engine-repo filtered" in pageDashboard.text_content(".config-patch-log")

    pageDashboard.click("#btnStartupLogFull")
    pageDashboard.wait_for_function(
        "() => (document.querySelector('.config-patch-log')?.textContent || '').includes('full log tail')",
        timeout=5000,
    )
    pageDashboard.click("#btnStartupLogClose")
    assert listSubjects == ["engine-repo", ""]
    assert pageDashboard.listPageErrors == []


def testRebuildModalAbortsBeforeStopWhenConfigPatchFails(pageDashboard, serverHub):
    listStopCalls = []
    listPreflightCalls = []
    pageDashboard.route(
        "**/api/containers/*/writable-layer-preview",
        lambda route: route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps({
                "sState": "measured", "iTmpBytes": 12288,
                "sSentence": S_PREVIEW_MEASURED,
            }),
        ),
    )
    pageDashboard.route(
        "**/api/containers/*/ad-hoc-packages",
        lambda route: route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps({
                "sState": "measured",
                "listTopLevel": ["fresh-pkg"],
                "listTransitive": ["sub-dep"],
                "sReason": "",
            }),
        ),
    )
    pageDashboard.route(
        "**/api/containers/*/config-patch",
        lambda route: route.fulfill(
            status=409, content_type="application/json",
            body=json.dumps({"detail": "pythonPackages is inline; edit by hand"}),
        ),
    )
    pageDashboard.route(
        "**/api/containers/*/stop",
        lambda route: (listStopCalls.append(route.request.url), route.abort()),
    )
    pageDashboard.route(
        "**/api/containers/*/build*",
        lambda route: (listPreflightCalls.append(route.request.url), route.abort()),
    )

    _fnListTheTileAsBuiltWithAnObtainablePin(pageDashboard, "running")
    _fnWaitForPicker(pageDashboard, serverHub)
    pageDashboard.click(f"{S_TILE} .container-tile-actions")
    pageDashboard.click(f'{S_TILE} .container-menu-item[data-action="rebuild"]')
    pageDashboard.wait_for_selector("#btnConfirmOk:enabled", timeout=5000)
    pageDashboard.wait_for_selector(".adhoc-packages-box", timeout=5000)
    assert "Transitive dependencies (1)" in pageDashboard.text_content(".adhoc-packages-box")

    pageDashboard.click(".adhoc-select-top")
    assert pageDashboard.is_checked('.adhoc-top-list input[value="fresh-pkg"]')
    pageDashboard.click("#btnConfirmOk")
    pageDashboard.wait_for_timeout(400)

    # The Rebuild asks its preflight before the first confirmation
    # (2026-12-09); a failed patch then sends no build, stops nothing,
    # and never reaches the second confirmation.
    assert all("bPreflightOnly=true" in sUrl for sUrl in listPreflightCalls)
    assert listStopCalls == []
    assert pageDashboard.locator(
        "#modalConfirm h2:has-text('Rebuild the environment?')").count() == 0
    assert pageDashboard.listPageErrors == []
