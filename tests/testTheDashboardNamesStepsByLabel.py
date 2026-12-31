"""Every page message that names a step names it by label.

A researcher pressed Run All Tests on step A11 and was told the tests
for "Step 12" were running: the toast counted the step's position from
1, and an interactive step earlier in the workflow moved the count one
past the label. Seven page messages composed "Step N" from a position
the same way. Steps are spoken by label (``fsComputeStepLabel`` on the
page, ``fsLabelFromStepIndex`` on the hub); a position only finds the
step.

The check is lexical: a string literal ending in "Step " that is
joined to an expression must be joined to one that carries a label
(``sLabel``, ``sStepLabel``, ``fsComputeStepLabel(...)``, and the
like). That is a convention the page's label-bearing names already
share, not a proof, so it catches the composed position, not every
conceivable mistranslation.
"""

import os
import re

import pytest


S_STATIC_DIRECTORY = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "vaibify", "gui", "static",
)

RE_STEP_JOINED_TO = re.compile(
    r"""Step ["']\s*\+\s*([^;]*)""", re.MULTILINE)


def _flistStepMessagesWithoutALabel(sSource):
    """Return the expressions joined to a "Step " literal that carry no label."""
    listOffending = []
    for matchJoin in RE_STEP_JOINED_TO.finditer(sSource):
        sJoined = matchJoin.group(1).strip().split("\n")[0].strip()
        if not sJoined:
            sJoined = matchJoin.group(1).strip()
        sFirstOperand = sJoined.split(" + ")[0]
        if "Label" not in sFirstOperand:
            listOffending.append(sFirstOperand)
    return listOffending


def _flistPageScripts():
    return sorted(
        sName for sName in os.listdir(S_STATIC_DIRECTORY)
        if sName.endswith(".js")
    )


@pytest.mark.falsification
def testEveryStepTheDashboardNamesIsNamedByItsLabel():
    """Kills: the Run All Tests toast naming the step by its position."""
    dictOffending = {}
    for sName in _flistPageScripts():
        with open(os.path.join(S_STATIC_DIRECTORY, sName)) as fileHandle:
            listOffending = _flistStepMessagesWithoutALabel(fileHandle.read())
        if listOffending:
            dictOffending[sName] = listOffending
    assert dictOffending == {}, (
        "a page message names a step by something other than its label: "
        f"{dictOffending}")


def testTheCheckSeesAPositionJoinedOnTheNextLine():
    """The scan reads across the line break the page's toasts are wrapped at."""
    sSource = (
        'VaibifyApp.fnShowToast("Running tests for Step " +\n'
        '    (iStepIndex + 1) + "...", "success");\n'
    )
    assert _flistStepMessagesWithoutALabel(sSource) == ["(iStepIndex"]


def testTheCheckAcceptsALabelJoinedOnTheNextLine():
    sSource = (
        'VaibifyApp.fnShowToast("Running tests for Step " +\n'
        '    VaibifyApp.fsComputeStepLabel(iStepIndex) + "...", "success");\n'
    )
    assert _flistStepMessagesWithoutALabel(sSource) == []
