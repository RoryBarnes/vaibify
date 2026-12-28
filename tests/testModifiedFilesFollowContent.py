"""A step's modified-file flag follows the bytes, in both directions.

``listModifiedFiles`` used to only grow: once a file was recorded as
modified, nothing but an acknowledge or a test run removed it, and a
step with no plots had no automatic way back at all. A flag that
outlives its evidence is state cached beyond its natural lifetime --
it held one step below Level 1 indefinitely (researcher-reported,
2026-12-14).

The poll now drops an entry once it measures, for that path, the bytes
the step's NEWEST test run recorded, and keeps every entry whose bytes
differ. Both directions are driven through the REAL poll; the oracle is
the file's content against the digest the run recorded.
"""

import pytest

from tests.markerPollHarness import (
    MarkerPollProject, fsBaselineDigest,
)
from tests.snapshotProgramHarness import fdictSteadyHashEntry
from vaibify.gui.routes import pipelineRoutes


@pytest.mark.falsification
def testAnEntryWhoseBytesMatchTheNewestRunLeavesOnThePoll():
    """Kills: a poll that never drops a flag the bytes no longer support.

    Step C's output hashes to exactly the digest its newest run
    recorded, so the leftover entry names a file that has not changed.
    """
    project = MarkerPollProject()
    project.fdictVerificationOf("C")["listModifiedFiles"] = ["StepC/out.dat"]
    project.fdictRunPoll()
    assert "listModifiedFiles" not in project.fdictVerificationOf("C")


@pytest.mark.falsification
def testAnEntryWhoseBytesDifferStaysOnThePoll():
    """Kills: dropping entries without the content evidence for each.

    Step B's output no longer hashes to the digest its run recorded:
    the poll records it as modified, and the drop must leave it.
    """
    project = MarkerPollProject(dictHashOverrides={
        "StepB/out.dat": fdictSteadyHashEntry("f" * 40)})
    project.fdictRunPoll()
    assert project.fdictVerificationOf("B")["listModifiedFiles"] == [
        "StepB/out.dat"]
    assert fsBaselineDigest("B") != "f" * 40


def testThePollShipsEveryStepsStoredList():
    dictWorkflow = {"listSteps": [
        {"dictVerification": {"listModifiedFiles": ["A/out.dat"]}},
        {"dictVerification": {}},
        {},
    ]}
    assert pipelineRoutes._fdictModifiedFilesByStep(dictWorkflow) == {
        "0": ["A/out.dat"], "1": [], "2": []}
