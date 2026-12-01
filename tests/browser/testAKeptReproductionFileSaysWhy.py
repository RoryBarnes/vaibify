"""A reproduction file kept at an earlier version says why it counts.

A project that published its ``reproduce.sh`` and rerun assessor keeps
Level 3 when a later vaibify changes nothing those files run or grade:
an accepted earlier version counts as current. The file on disk then
differs from what today's vaibify writes, and the row says so, in the
server's own words, beside the green mark -- otherwise the ladder
counts a file the researcher can see is not today's, with no word why.
"""

import pytest

from tests.browser.conftest import fnOpenTheSeededHostWorkflow


pytestmark = pytest.mark.browser


_S_NOTE = (
    "Written by an earlier vaibify whose version is recorded as still "
    "sound, so counted as current: reproduce.sh (written before scripts "
    "recorded their generator version; otherwise identical to version 1)"
    ". Generate reproduce.sh keeps them. <b>not markup</b>"
)

_S_RENDER_REPRODUCE_ROW = """(sNote) => {
    return VaibifyWorkflowRequirements.fsRenderProjectBlock({
        dictWorkflowEnvelopeDetail: {
            listLevel3EnvelopePaths: [],
            listBinaries: [],
            dictImageCurrency: {},
            dictLockSatisfaction: {},
            dictNextOrderedStep: null,
            dictArtifacts: {
                manifest: {bPresent: true, bSatisfied: true, sNote: ""},
                dependencyLock: {bPresent: true, bSatisfied: true, sNote: ""},
                environmentSnapshot: {
                    bPresent: true, bSatisfied: true, sNote: ""},
                dockerfile: {bPresent: true, bSatisfied: true, sNote: ""},
                reproduceScript: {
                    bPresent: true, bSatisfied: true, sNote: sNote},
            },
        },
        dictRemoteChecks: {},
        setToggledFileGroups: new Set(),
        bProjectBlockCollapsed: false,
        setExpandedRequirementGroups: new Set(['artifacts']),
        setExpandedRequirementRows: new Set(['reproduceScript']),
    });
}"""


def _fsSelectRow(sHtml, sKey):
    """Return the markup of ONE requirement row, bounded at the next."""
    import re
    sTail = sHtml.split('data-req="' + sKey + '"')[1]
    return re.split(r'data-(?:req|group)="', sTail)[0]


@pytest.mark.falsification
def test_a_kept_reproduction_file_says_why_it_counts(
    pageDashboard, serverHub,
):
    """Kills: the row dropping the server's note, so a file that is not
    today's render shows a green mark with nothing saying why."""
    fnOpenTheSeededHostWorkflow(pageDashboard, serverHub)
    sRow = _fsSelectRow(
        pageDashboard.evaluate(_S_RENDER_REPRODUCE_ROW, _S_NOTE),
        "reproduceScript")
    assert "envelope-artifact-note" in sRow, sRow[:1500]
    assert "recorded as still sound" in sRow
    assert "Generate reproduce.sh keeps them." in sRow
    assert "&lt;b&gt;not markup&lt;/b&gt;" in sRow, (
        "the server's sentence reached the page as markup")
    sQuiet = _fsSelectRow(
        pageDashboard.evaluate(_S_RENDER_REPRODUCE_ROW, ""),
        "reproduceScript")
    assert "envelope-artifact-note" not in sQuiet
