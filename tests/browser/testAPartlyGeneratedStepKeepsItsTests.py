"""A generation that wrote only some tiers is shown as it was saved.

``bGenerated`` is true only when every requested tier was written. A
tier that failed keeps the tests the step already ran, and files the
step no longer runs are named. The page used to treat any false
``bGenerated`` as "No tests generated" and drop the step the hub had
saved, so the tiers that WERE written never reached the screen.
"""

import json

import pytest

from tests.browser.conftest import fnOpenTheSeededHostWorkflow


pytestmark = pytest.mark.browser

S_KEPT_REASON = (
    "No quantitative standards could be derived (series.dat: "
    "unsupported binary format).")
S_RELEASED_FILE = "/workspace/stepOne/tests/test_quantitative.py"
S_HANDWRITTEN_FILE = "/workspace/stepOne/tests/test_by_hand.py"


@pytest.fixture(autouse=True)
def fixtureDropClaimsBetweenTests(serverHub):
    """Give every claim back after each test (the hub is module-scoped)."""
    yield
    from vaibify.config.containerLock import fnReleaseContainerLock
    dictContainerOwners = serverHub.app.state.dictContainerOwners
    for _sName, recordOwner in list(dictContainerOwners.items()):
        fileHandle = getattr(recordOwner, "fileHandleLock", None)
        if fileHandle is not None:
            try:
                fnReleaseContainerLock(fileHandle)
            except OSError:
                pass
    dictContainerOwners.clear()
    serverHub.app.state.dictSessionOwner.clear()


def _fdictPartlyGeneratedPayload():
    dictIntegrity = {
        "saCommands": ["python3 -m pytest tests/test_integrity.py"],
        "sFilePath": "stepOne/tests/test_integrity.py",
        "sGenerator": "deterministic",
    }
    dictKeptQuantitative = {
        "saCommands": ["python3 -m pytest tests/test_by_hand.py"],
        "sFilePath": "stepOne/tests/test_by_hand.py",
    }
    return {
        "bGenerated": False,
        "listCategoriesNotGenerated": [{
            "sCategory": "quantitative", "sReason": S_KEPT_REASON,
            "bDeclarationKept": True,
        }],
        "listFilesNoLongerDeclared": [S_RELEASED_FILE],
        "dictIntegrity": dict(dictIntegrity),
        "dictQuantitative": {
            "saCommands": [], "sFilePath": "", "sError": S_KEPT_REASON,
        },
        "dictStep": {
            "dictTests": {
                "dictIntegrity": dict(dictIntegrity),
                "dictQuantitative": dict(dictKeptQuantitative),
            },
            "dictVerification": {
                "sUnitTest": "untested", "sUser": "untested",
                "sIntegrity": "untested", "sQuantitative": "passed",
            },
            "saTestCommands": [],
        },
    }


def _fnServe(pageDashboard, dictPayload):
    pageDashboard.route(
        "**/api/steps/**/generate-test",
        lambda route: route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps(dictPayload)))


def _fnGenerateForFirstStep(pageDashboard):
    pageDashboard.evaluate(
        "() => { VaibifyApp.fdictGetWorkflow().listSteps[0]"
        ".saTestCommands = []; VaibifyTestManager.fnGenerateTests(0); }")


@pytest.mark.falsification
def testAPartlyGeneratedStepIsAdoptedAndSaysWhatItKept(
        pageDashboard, serverHub):
    """Kills: reading any false bGenerated as "No tests generated".

    The page adopts the step the hub saved (the kept hand-written tier
    included), says the existing tests were kept, and names the file
    the step no longer runs.
    """
    fnOpenTheSeededHostWorkflow(pageDashboard, serverHub)
    _fnServe(pageDashboard, _fdictPartlyGeneratedPayload())
    _fnGenerateForFirstStep(pageDashboard)
    pageDashboard.wait_for_selector(
        "#modalError", state="visible", timeout=5000)
    sModal = pageDashboard.inner_text("#modalError")
    assert "series.dat: unsupported binary format" in sModal, sModal
    assert "existing tests were kept" in sModal, sModal
    assert "Quantitative Tests" in sModal, sModal
    assert pageDashboard.evaluate(
        "() => VaibifyApp.fdictGetWorkflow().listSteps[0].dictTests"
        ".dictQuantitative.sFilePath") == "stepOne/tests/test_by_hand.py"
    pageDashboard.wait_for_function(
        "(s) => Array.from(document.querySelectorAll("
        "'#toastContainer .toast')).some(e => e.textContent.includes(s))",
        arg=S_RELEASED_FILE, timeout=5000)


def testTheConfirmationNamesFilesThatWouldStopRunning(
        pageDashboard, serverHub):
    fnOpenTheSeededHostWorkflow(pageDashboard, serverHub)
    _fnServe(pageDashboard, {
        "bNeedsOverwriteConfirm": True, "listModifiedFiles": [],
        "listFilesNoLongerDeclared": [S_HANDWRITTEN_FILE],
    })
    _fnGenerateForFirstStep(pageDashboard)
    pageDashboard.wait_for_function(
        "(s) => document.body.innerText.includes(s)",
        arg="will no longer be run", timeout=5000)
    sBody = pageDashboard.inner_text("body")
    assert S_HANDWRITTEN_FILE in sBody
    assert "will be overwritten" not in sBody
