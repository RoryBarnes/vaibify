"""The researcher's sign-off is a button that opens a menu of three choices.

A click on the sign-off row once stepped the sign-off through passed,
failed and error. Undoing a sign-off therefore took three saves and
passed through two verdicts nobody meant, the row gave no sign that it
was a control, and its only cue was orange, which on this page means
"needs attention" (researcher's rulings, 2026-12-27). These are claims
about the SCREEN and the requests it sends:

* the badge is a real button with the plain button border, so it works
  from the keyboard and never wears orange;
* opening the menu sends nothing, and the row beside the button is not
  a click target any more;
* the menu offers Sign off, Mark failed and Clear sign-off, with the
  state the step holds marked and not a choice, and no "Error";
* each choice sends exactly one save carrying that choice, so Clear
  sign-off from a signed step reaches untested in one step.

Driven on the AI Declaration step of the seeded project, against the
real hub: it is the step a sign-off can be recorded on without a run,
and its row is drawn by the same function as every other step's.
"""

import os

import pytest

from tests.browser.conftest import (
    S_HOST_DECLARATION_STEP_NAME,
    S_HOST_PROJECT_READY,
    fnOpenTheSeededHostWorkflow,
)
from tests.browser.signOffMenu import (
    S_OPEN_MENU_ITEM,
    fnChooseFromTheSignOffMenu,
    fnOpenTheSignOffMenu,
)


pytestmark = pytest.mark.browser

S_DECLARATION_BODY = (
    f'.step-wrapper:has-text("{S_HOST_DECLARATION_STEP_NAME}")')
S_SIGN_OFF_ROW = (
    S_DECLARATION_BODY + ' .ai-declaration-attestation '
    '.verification-row[data-approver="user"]')
S_SIGN_OFF_BUTTON = S_SIGN_OFF_ROW + " .sign-off-button"
S_STEP_SAVE_MARK = "/api/steps/"


@pytest.fixture
def pageAtTheDeclaration(pageDashboard, serverHub):
    """The seeded workflow, open at the AI Declaration's sign-off row."""
    sDeclaration = os.path.join(
        serverHub.sHome, S_HOST_PROJECT_READY, "AI_USAGE.md")
    with open(sDeclaration, "w") as fileDeclaration:
        fileDeclaration.write("# AI Usage Declaration\n\nNone.\n")
    pageDashboard.listStepSaves = []
    pageDashboard.on("request", lambda request: (
        pageDashboard.listStepSaves.append(request.post_data_json)
        if request.method == "PUT" and S_STEP_SAVE_MARK in request.url
        else None))
    try:
        fnOpenTheSeededHostWorkflow(pageDashboard, serverHub)
        pageDashboard.click(
            f'.step-item:has-text("{S_HOST_DECLARATION_STEP_NAME}")')
        pageDashboard.wait_for_selector(S_SIGN_OFF_BUTTON, timeout=15000)
        yield pageDashboard
    finally:
        if os.path.exists(sDeclaration):
            os.remove(sDeclaration)


def _flistMenuItems(pageDashboard):
    """Return ``[(text, disabled)]`` for the open menu's items."""
    return pageDashboard.locator(S_OPEN_MENU_ITEM).evaluate_all(
        "listItems => listItems.map("
        "el => [el.textContent, el.disabled === true])")


def _fsSignedStateOf(dictSave):
    return (dictSave or {}).get("dictVerification", {}).get("sUser")


@pytest.mark.falsification
def test_the_sign_off_is_a_button_with_the_plain_button_border(
    pageAtTheDeclaration,
):
    """A control that looks like one, and is not orange.

    The border is compared with a plain button's as the browser
    computed both, and with the page's orange.

    Kills: giving the sign-off button the orange border.
    """
    dictLooks = pageAtTheDeclaration.locator(S_SIGN_OFF_BUTTON).first.evaluate(
        """(elButton) => {
            const elPlain = document.createElement("button");
            elPlain.className = "btn";
            const elOrange = document.createElement("span");
            elOrange.style.color = "var(--color-orange)";
            document.body.appendChild(elPlain);
            document.body.appendChild(elOrange);
            const dictStyle = getComputedStyle(elButton);
            const dictResult = {
                sTag: elButton.tagName,
                sType: elButton.getAttribute("type"),
                sPopup: elButton.getAttribute("aria-haspopup"),
                sBorder: dictStyle.borderTopColor,
                sBorderStyle: dictStyle.borderTopStyle,
                sBorderWidth: dictStyle.borderTopWidth,
                sPlainBorder: getComputedStyle(elPlain).borderTopColor,
                sOrange: getComputedStyle(elOrange).color,
            };
            elPlain.remove();
            elOrange.remove();
            return dictResult;
        }""")
    assert dictLooks["sTag"] == "BUTTON"
    assert dictLooks["sType"] == "button"
    assert dictLooks["sPopup"] == "menu"
    assert dictLooks["sBorderStyle"] == "solid"
    assert dictLooks["sBorderWidth"] == "1px"
    assert dictLooks["sBorder"] == dictLooks["sPlainBorder"]
    assert dictLooks["sBorder"] != dictLooks["sOrange"]
    assert pageAtTheDeclaration.listPageErrors == []


def _fsFocusedText(pageDashboard):
    return pageDashboard.evaluate(
        "() => (document.activeElement || {textContent: ''}).textContent")


def test_opening_the_menu_sends_nothing_and_the_row_is_no_click_target(
    pageAtTheDeclaration,
):
    """Looking is free: only a choice is a save. The keyboard works it too.

    Escape closes the menu and returns to the button; Enter on the
    button opens it with the first choice focused, and the arrow keys
    move between the choices that can be made, past the marked one.
    """
    pageAtTheDeclaration.click(S_SIGN_OFF_ROW + " .verification-label")
    pageAtTheDeclaration.wait_for_timeout(500)
    assert pageAtTheDeclaration.locator(S_OPEN_MENU_ITEM).count() == 0
    fnOpenTheSignOffMenu(pageAtTheDeclaration, S_SIGN_OFF_ROW)
    assert _flistMenuItems(pageAtTheDeclaration) == [
        ["Sign off", False], ["Mark failed", False],
        ["\u2713 Clear sign-off", True]]
    pageAtTheDeclaration.keyboard.press("Escape")
    pageAtTheDeclaration.wait_for_selector(
        S_OPEN_MENU_ITEM, state="hidden", timeout=10000)
    assert pageAtTheDeclaration.locator(S_SIGN_OFF_BUTTON).first.evaluate(
        "elButton => elButton === document.activeElement")
    pageAtTheDeclaration.keyboard.press("Enter")
    pageAtTheDeclaration.wait_for_selector(S_OPEN_MENU_ITEM, timeout=10000)
    assert _fsFocusedText(pageAtTheDeclaration) == "Sign off"
    pageAtTheDeclaration.keyboard.press("ArrowDown")
    assert _fsFocusedText(pageAtTheDeclaration) == "Mark failed"
    pageAtTheDeclaration.keyboard.press("ArrowDown")
    assert _fsFocusedText(pageAtTheDeclaration) == "Sign off"
    assert pageAtTheDeclaration.listStepSaves == []
    assert pageAtTheDeclaration.listPageErrors == []


@pytest.mark.falsification
def test_the_menu_stays_open_through_a_render_of_the_step_list(
    pageAtTheDeclaration,
):
    """A poll landing while the menu is read does not take it away.

    Every render of the step list rebuilds the button the menu hangs
    from, and on this step the row is filled again only when a fetch
    answers. The menu stays open through both, and the choice made
    after the render is the one that is saved.

    Kills: a render of the step list closing an open sign-off menu.
    """
    fnOpenTheSignOffMenu(pageAtTheDeclaration, S_SIGN_OFF_ROW)
    pageAtTheDeclaration.locator(S_SIGN_OFF_BUTTON).first.evaluate(
        "elButton => { elButton.dataset.beforeRender = 'yes'; }")
    pageAtTheDeclaration.evaluate(
        "() => { VaibifyApp._fnInvalidateAllRenderCaches();"
        " VaibifyApp.fnRenderStepList(); }")
    pageAtTheDeclaration.wait_for_function(
        "() => !document.querySelector('[data-before-render]')",
        timeout=15000)
    pageAtTheDeclaration.wait_for_selector(S_SIGN_OFF_BUTTON, timeout=15000)
    assert pageAtTheDeclaration.locator(S_OPEN_MENU_ITEM).count() == 3
    pageAtTheDeclaration.click(S_OPEN_MENU_ITEM + ':has-text("Sign off")')
    pageAtTheDeclaration.wait_for_selector(
        S_SIGN_OFF_ROW + ' .verification-badge:has-text("Passed")',
        timeout=15000)
    assert [_fsSignedStateOf(dictSave) for dictSave
            in pageAtTheDeclaration.listStepSaves] == ["passed"]
    fnChooseFromTheSignOffMenu(
        pageAtTheDeclaration, S_SIGN_OFF_ROW, "Untested")
    assert pageAtTheDeclaration.listPageErrors == []


_S_REPLACE_THE_STEP_AND_RENDER = """(sName) => {
    const listSteps = VaibifyApp.fdictGetWorkflow().listSteps;
    const iStep = listSteps.findIndex(dictStep => dictStep.sName === sName);
    listSteps[iStep] = Object.assign({}, listSteps[iStep]);
    VaibifyApp._fnInvalidateAllRenderCaches();
    VaibifyApp.fnRenderStepList();
}"""


@pytest.mark.falsification
def test_the_menu_closes_when_its_step_is_replaced(pageAtTheDeclaration):
    """A choice never lands on a step the menu was not opened for.

    The menu's choice is keyed by the step's position. When a reload
    or a reorder puts another step object there, the menu closes
    rather than act on it, and nothing is saved.

    Kills: leaving the menu open over a step that was replaced.
    """
    fnOpenTheSignOffMenu(pageAtTheDeclaration, S_SIGN_OFF_ROW)
    pageAtTheDeclaration.evaluate(
        _S_REPLACE_THE_STEP_AND_RENDER, S_HOST_DECLARATION_STEP_NAME)
    pageAtTheDeclaration.wait_for_selector(
        S_OPEN_MENU_ITEM, state="hidden", timeout=15000)
    assert pageAtTheDeclaration.listStepSaves == []
    assert pageAtTheDeclaration.listPageErrors == []


_S_REPLACE_THE_STEP_AND_CHOOSE = """(sName) => {
    const listSteps = VaibifyApp.fdictGetWorkflow().listSteps;
    const iStep = listSteps.findIndex(dictStep => dictStep.sName === sName);
    listSteps[iStep] = Object.assign({}, listSteps[iStep]);
    document.querySelector(
        "#rowOverflowMenu:not([hidden]) .picklist-item:not(.disabled)"
    ).click();
}"""


@pytest.mark.falsification
def test_a_choice_made_after_the_step_was_replaced_sends_nothing(
    pageAtTheDeclaration,
):
    """The choice is checked as it is made, not only after a render.

    Renders are held while a pointer is down, so a reload landing
    during the press replaces the step and leaves the menu open over
    it. The step is replaced and the item chosen in one task, with no
    render between them: nothing is saved, and the page says why.

    Kills: sending a choice without checking the step the menu was
    opened for.
    """
    fnOpenTheSignOffMenu(pageAtTheDeclaration, S_SIGN_OFF_ROW)
    pageAtTheDeclaration.evaluate(
        _S_REPLACE_THE_STEP_AND_CHOOSE, S_HOST_DECLARATION_STEP_NAME)
    pageAtTheDeclaration.wait_for_selector(
        "text=The project changed while this menu was open",
        timeout=15000)
    pageAtTheDeclaration.wait_for_selector(
        S_OPEN_MENU_ITEM, state="hidden", timeout=15000)
    assert pageAtTheDeclaration.listStepSaves == []
    assert pageAtTheDeclaration.listPageErrors == []


@pytest.mark.falsification
def test_each_choice_sends_one_save_carrying_that_choice(
    pageAtTheDeclaration,
):
    """Signed off, then cleared in one step, then failed, then cleared.

    Clear sign-off from a signed step is the case the old click got
    wrong: it went to failed, then error, then untested.

    Kills: a choice stepping the sign-off to the next state in the old
    cycle instead of setting the state chosen.
    """
    fnChooseFromTheSignOffMenu(
        pageAtTheDeclaration, S_SIGN_OFF_ROW, "Passed")
    assert [_fsSignedStateOf(dictSave) for dictSave
            in pageAtTheDeclaration.listStepSaves] == ["passed"]
    fnOpenTheSignOffMenu(pageAtTheDeclaration, S_SIGN_OFF_ROW)
    assert _flistMenuItems(pageAtTheDeclaration) == [
        ["\u2713 Sign off", True], ["Mark failed", False],
        ["Clear sign-off", False]]
    pageAtTheDeclaration.click(
        S_OPEN_MENU_ITEM + ':has-text("Clear sign-off")')
    pageAtTheDeclaration.wait_for_selector(
        S_SIGN_OFF_ROW + ' .verification-badge:has-text("Untested")',
        timeout=15000)
    fnChooseFromTheSignOffMenu(
        pageAtTheDeclaration, S_SIGN_OFF_ROW, "Failed")
    fnChooseFromTheSignOffMenu(
        pageAtTheDeclaration, S_SIGN_OFF_ROW, "Untested")
    assert [_fsSignedStateOf(dictSave) for dictSave
            in pageAtTheDeclaration.listStepSaves] == [
                "passed", "untested", "failed", "untested"]
    assert pageAtTheDeclaration.listPageErrors == []
