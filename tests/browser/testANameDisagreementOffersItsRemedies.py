"""A tile whose vaibify.yml names it differently offers both remedies.

Drives the real tile, chip and choice modal. The hub's listing is
rewritten in flight to carry the server's ``dictNameDisagreement`` and
``sRenameOutcome``, and the rename and restore routes are answered by
stubs, because a real rename copies volumes on a daemon this lane must
never reach. What is asserted:

- the tile shows a "name differs" chip, and clicking the tile opens the
  remedies instead of sending a start the server would refuse;
- "Rename to …" goes to the server's dry run for the file's name;
- "Put … back" posts the restore and nothing else;
- the rename's outcome sentence is a toast, as the server wrote it,
  shown once and kept until closed in a tab that watched the rename,
  never on the tile, and not repeated by a tab opened afterwards.

WHAT THIS DOES NOT COVER: the refusal, the restore and the commit
themselves, which are ``tests/testEnvironmentNameAgreement.py``,
``tests/testEnvironmentNameRoutes.py`` and
``tests/testEnvironmentRename.py``.
"""

import json

import pytest

from tests.browser.conftest import S_CONTAINER_NAME


pytestmark = pytest.mark.browser

S_FILE_NAME = "envbeta"
S_MESSAGE = (
    f"vaibify.yml names this environment '{S_FILE_NAME}', but this "
    f"computer has it registered as '{S_CONTAINER_NAME}'. Nothing can "
    "start or build until they agree.")
S_OUTCOME = ("Committed the new name as abc1234 in /home/researcher/work. "
             "Push that repository to share the rename; the container's "
             "clone takes it with Pull.")
S_TILE = f'.container-tile[data-name="{S_CONTAINER_NAME}"]'


@pytest.fixture(autouse=True)
def fixtureStopIntercepting(pageDashboard):
    yield
    pageDashboard.unroute_all(behavior="ignoreErrors")


def _fnRewriteTheListing(page, dictExtra):
    _fnRewriteTheListingWith(page, lambda: dictExtra)


def _fnRewriteTheListingWith(page, fdictExtra):
    def fnHandle(routeListing):
        responseListing = routeListing.fetch()
        dictBody = responseListing.json()
        for dictTile in dictBody.get("listContainers", []):
            if dictTile.get("sName") == S_CONTAINER_NAME:
                dictTile.update(fdictExtra())
        routeListing.fulfill(
            response=responseListing, body=json.dumps(dictBody),
            headers={"content-type": "application/json"})
    page.route("**/api/registry", fnHandle)


def _flistRecordPosts(page, sGlob, iStatus, dictAnswer):
    listBodies = []

    def fnAnswer(routeRequest):
        listBodies.append(routeRequest.request.post_data_json)
        routeRequest.fulfill(status=iStatus, content_type="application/json",
                             body=json.dumps(dictAnswer))
    page.route(sGlob, fnAnswer)
    return listBodies


def _fnOpenTheDisagreement(page, serverHub):
    _fnRewriteTheListing(page, {"dictNameDisagreement": {
        "sEnvironmentName": S_CONTAINER_NAME, "sFileName": S_FILE_NAME,
        "sMessage": S_MESSAGE}})
    page.goto(serverHub.fsBootstrapUrl(), wait_until="load")
    page.wait_for_selector(f"{S_TILE} .containment-chip--name-differs",
                           timeout=15000)


@pytest.mark.falsification
def test_clicking_a_tile_whose_names_disagree_opens_the_remedies(
    pageDashboard, serverHub,
):
    """Kills: the tile click going on to a start despite the disagreement."""
    listStarts = _flistRecordPosts(
        pageDashboard, "**/api/containers/*/start", 409,
        {"detail": {"sMessage": "refused"}})
    _fnOpenTheDisagreement(pageDashboard, serverHub)
    assert pageDashboard.get_attribute(S_TILE, "data-name-disagreement") == (
        "true")
    pageDashboard.click(f"{S_TILE} .container-tile-name")
    pageDashboard.wait_for_selector("#modalChoice", timeout=5000)
    sModal = pageDashboard.text_content("#modalChoice")
    assert S_MESSAGE in sModal
    assert f"Rename to '{S_FILE_NAME}'" in sModal
    assert f"Put '{S_CONTAINER_NAME}' back in vaibify.yml" in sModal
    pageDashboard.wait_for_timeout(300)
    assert listStarts == []
    assert pageDashboard.listPageErrors == []


def test_rename_to_match_goes_to_the_servers_dry_run(pageDashboard, serverHub):
    listRenames = _flistRecordPosts(
        pageDashboard, "**/api/registry/*/rename", 200,
        {"listMoves": [{"sKind": "registry entry", "sFrom": S_CONTAINER_NAME,
                        "sTo": S_FILE_NAME}], "sTimeNote": "Copied."})
    _fnOpenTheDisagreement(pageDashboard, serverHub)
    pageDashboard.click(f"{S_TILE} .containment-chip--name-differs")
    pageDashboard.click(f"#modalChoice >> text=Rename to '{S_FILE_NAME}'")
    pageDashboard.wait_for_selector("#modalConfirm", timeout=5000)
    assert listRenames == [{"sNewName": S_FILE_NAME, "bDryRun": True}]
    assert "registry entry" in pageDashboard.text_content("#modalConfirm")
    assert pageDashboard.listPageErrors == []


def test_put_back_posts_the_restore_and_nothing_else(pageDashboard, serverHub):
    listRestores = _flistRecordPosts(
        pageDashboard, "**/api/registry/*/restore-environment-name", 200,
        {"bSuccess": True, "sName": S_CONTAINER_NAME, "bChanged": True})
    listRenames = _flistRecordPosts(
        pageDashboard, "**/api/registry/*/rename", 200, {})
    _fnOpenTheDisagreement(pageDashboard, serverHub)
    pageDashboard.click(f"{S_TILE} .containment-chip--name-differs")
    pageDashboard.click(
        f"#modalChoice >> text=Put '{S_CONTAINER_NAME}' back in vaibify.yml")
    pageDashboard.wait_for_function(
        "() => !document.getElementById('modalChoice')", timeout=5000)
    pageDashboard.wait_for_timeout(300)
    assert len(listRestores) == 1
    assert listRenames == []
    assert pageDashboard.listPageErrors == []


def _fiCountOutcomeToasts(page):
    return page.evaluate(
        """s => Array.from(document.querySelectorAll('#toastContainer .toast'))
            .filter(el => el.textContent.includes(s)).length""", S_OUTCOME)


def _fnRefreshTheHub(page):
    page.evaluate("VaibifyContainerManager.fnRefreshContainerHub()")


def test_a_tab_that_watched_the_rename_announces_its_outcome_until_closed(
    pageDashboard, serverHub,
):
    dictPhase = {"bFinished": False}
    dictPendingRename = {
        "sOldName": S_CONTAINER_NAME, "sNewName": S_FILE_NAME,
        "sStage": "copying", "bLive": True, "listCopySizes": []}
    _fnRewriteTheListingWith(pageDashboard, lambda: (
        {"sName": S_FILE_NAME, "sRenameOutcome": S_OUTCOME}
        if dictPhase["bFinished"] else {"dictPendingRename": dictPendingRename}))
    pageDashboard.goto(serverHub.fsBootstrapUrl(), wait_until="load")
    pageDashboard.wait_for_selector(f'{S_TILE}[data-renaming="true"]',
                                    timeout=15000)
    dictPhase["bFinished"] = True
    _fnRefreshTheHub(pageDashboard)
    sRenamedTile = f'.container-tile[data-name="{S_FILE_NAME}"]'
    pageDashboard.wait_for_selector(sRenamedTile, timeout=5000)
    assert _fiCountOutcomeToasts(pageDashboard) == 1
    assert S_OUTCOME not in pageDashboard.text_content(sRenamedTile)
    pageDashboard.wait_for_timeout(4500)
    _fnRefreshTheHub(pageDashboard)
    assert _fiCountOutcomeToasts(pageDashboard) == 1
    assert pageDashboard.listPageErrors == []


def test_a_tab_opened_after_the_rename_does_not_repeat_its_outcome(
    pageDashboard, serverHub,
):
    _fnRewriteTheListing(pageDashboard, {"sRenameOutcome": S_OUTCOME})
    pageDashboard.goto(serverHub.fsBootstrapUrl(), wait_until="load")
    pageDashboard.wait_for_selector(S_TILE, timeout=15000)
    _fnRefreshTheHub(pageDashboard)
    pageDashboard.wait_for_timeout(300)
    assert _fiCountOutcomeToasts(pageDashboard) == 0
    assert S_OUTCOME not in pageDashboard.text_content(S_TILE)
    assert pageDashboard.listPageErrors == []


def test_the_tab_that_starts_a_rename_announces_it_however_soon_it_ends(
    pageDashboard, serverHub,
):
    listApplied = []

    def fnAnswerTheRename(routeRequest):
        if routeRequest.request.post_data_json.get("bDryRun") is False:
            listApplied.append(True)
        routeRequest.fulfill(status=200, content_type="application/json",
                             body=json.dumps({"listMoves": [], "sTimeNote": ""}))
    pageDashboard.route("**/api/registry/*/rename", fnAnswerTheRename)
    _fnRewriteTheListingWith(pageDashboard, lambda: (
        {"sName": S_FILE_NAME, "sRenameOutcome": S_OUTCOME} if listApplied
        else {"dictNameDisagreement": {
            "sEnvironmentName": S_CONTAINER_NAME, "sFileName": S_FILE_NAME,
            "sMessage": S_MESSAGE}}))
    pageDashboard.goto(serverHub.fsBootstrapUrl(), wait_until="load")
    pageDashboard.click(f"{S_TILE} .containment-chip--name-differs")
    pageDashboard.click(f"#modalChoice >> text=Rename to '{S_FILE_NAME}'")
    pageDashboard.click("#btnConfirmOk")
    pageDashboard.wait_for_selector(
        f'.container-tile[data-name="{S_FILE_NAME}"]', timeout=5000)
    assert listApplied == [True]
    assert _fiCountOutcomeToasts(pageDashboard) == 1
    assert pageDashboard.listPageErrors == []
