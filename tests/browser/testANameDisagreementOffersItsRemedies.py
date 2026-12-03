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
- the rename's outcome sentence is shown as the server wrote it.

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
    def fnHandle(routeListing):
        responseListing = routeListing.fetch()
        dictBody = responseListing.json()
        for dictTile in dictBody.get("listContainers", []):
            if dictTile.get("sName") == S_CONTAINER_NAME:
                dictTile.update(dictExtra)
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


def test_the_renames_outcome_is_shown_as_the_server_wrote_it(
    pageDashboard, serverHub,
):
    _fnRewriteTheListing(pageDashboard, {"sRenameOutcome": S_OUTCOME})
    pageDashboard.goto(serverHub.fsBootstrapUrl(), wait_until="load")
    sNote = f"{S_TILE} .container-tile-note--rename-outcome"
    pageDashboard.wait_for_selector(sNote, timeout=15000)
    assert pageDashboard.text_content(sNote) == S_OUTCOME
    assert pageDashboard.listPageErrors == []
