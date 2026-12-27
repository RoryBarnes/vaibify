"""Properties of the verification state machine, over generated inputs.

The level gates and the test-state bookkeeping are asserted elsewhere on
hand-built cases, and hand-built cases test the orderings someone
thought of. The badge demotions fixed in #187 and #188 were SEQUENCE
bugs that a walkthrough found and the suite did not. Here Hypothesis
generates steps and sequences of actions and checks rules that must hold
for all of them (property-based testing: Claessen & Hughes 2000,
QuickCheck, ICFP; MacIver et al. 2019, Hypothesis, JOSS 4(43)).

Each rule's expected answer comes from a second implementation or from
the rule as documented, never from the function under test, and each is
kill-confirmed against the mutation its docstring names. The search is
seeded (``derandomize``), so a run is reproducible and a failure is the
same failure on every machine.
"""

import copy

import pytest
from hypothesis import (
    HealthCheck, find, given, settings, strategies as st,
)

from vaibify.gui import truthDerivation
from vaibify.gui.fileStatusManager import (
    _fnInvalidateDownstreamStep,
    _fnInvalidateStepFiles,
)
from vaibify.gui.routes.testRoutes import _fnRecordCategoryOutcome
from vaibify.gui.testStatusManager import (
    _flistEligibleCategoryStates,
    _fnUpdateAggregateTestState,
)
from vaibify.reproducibility.levelGates import (
    fbStepIsAtLeastLevel1,
    flistLevel1Blockers,
)

SETTINGS_PROPERTY = settings(
    max_examples=400, deadline=None, derandomize=True, database=None,
    suppress_health_check=[HealthCheck.too_slow],
)

LIST_AXIS_VALUES = [
    "passed", "passed-from-marker", "unnecessary", "untested", "failed",
    "error",
]
SET_GREEN_AXIS_VALUES = {"passed", "passed-from-marker", "unnecessary"}
LIST_USER_VALUES = ["passed", "untested", "failed", "stale"]
LIST_AXIS_KEYS = ["sUnitTest", "sIntegrity", "sQualitative", "sQuantitative"]
LIST_CATEGORIES = [
    ("dictIntegrity", "sIntegrity"),
    ("dictQualitative", "sQualitative"),
    ("dictQuantitative", "sQuantitative"),
]
S_REPO_ROOT = "/repo"
S_STEP_DIRECTORY = "stepAlpha"
S_OUTPUT_PATH = f"{S_REPO_ROOT}/{S_STEP_DIRECTORY}/table.csv"


# How a generated step answers a test category. A stated reason is
# drawn twice as often, so a step that answers all three is common
# enough for the search to reach Level 1.
LIST_CATEGORY_ANSWERS = ["reason", "reason", "tests", "empty"]


def _fdictDeclareCategory(sAnswer, sTestsKey):
    """Return one category's declaration for a drawn answer."""
    if sAnswer == "tests":
        return {"saCommands": ["python3 -m pytest tests/" + sTestsKey + ".py"],
                "sFilePath": "tests/" + sTestsKey + ".py"}
    if sAnswer == "reason":
        return {"saCommands": [], "sFilePath": "",
                "sNotApplicableReason": "Nothing of this kind to check."}
    return {"saCommands": [], "sFilePath": ""}


@st.composite
def fdictGenerateStep(draw):
    """Draw one step: any axis values, any sign-off, any freshness flags.

    The step declares a data output, so each of its three test
    categories is drawn too: tests, a stated reason, or neither. A
    generator that drew no answers produced only steps that could never
    hold Level 1, and every property about Level 1 then held of nothing.
    """
    dictVerification = draw(st.dictionaries(
        st.sampled_from(LIST_AXIS_KEYS), st.sampled_from(LIST_AXIS_VALUES)))
    dictVerification["sUser"] = draw(st.sampled_from(LIST_USER_VALUES))
    if draw(st.booleans()):
        dictVerification["bUpstreamModified"] = True
    if draw(st.booleans()):
        dictVerification["listModifiedFiles"] = [
            f"{S_STEP_DIRECTORY}/table.csv"]
    dictTests = {
        sTestsKey: _fdictDeclareCategory(
            draw(st.sampled_from(LIST_CATEGORY_ANSWERS)), sTestsKey)
        for sTestsKey, _sAxisKey in LIST_CATEGORIES}
    dictStep = {
        "sName": "Step Alpha", "sDirectory": S_STEP_DIRECTORY,
        "saOutputDataFiles": ["table.csv"], "saPlotFiles": ["figure.pdf"],
        "dictTests": dictTests,
        "saTestCommands": [
            sCommand for dictCategory in dictTests.values()
            for sCommand in dictCategory["saCommands"]],
        "dictVerification": dictVerification,
    }
    if draw(st.booleans()):
        dictStep["bNoInputData"] = True
    return dictStep


def testTheGeneratorReachesBothSidesOfLevelOne():
    """The search finds a step that holds Level 1 and one that does not.

    A property about Level 1 says nothing when no generated step can
    hold it. That happened when every category became a requirement:
    the steps drawn here declared no tests, none could hold the level,
    and the property below agreed with itself on every example while
    its mutation survived.
    """
    for bWanted in (True, False):
        dictFound = find(
            fdictGenerateStep(),
            lambda dictStep: fbStepIsAtLeastLevel1(dictStep) is bWanted,
            settings=SETTINGS_PROPERTY)
        assert fbStepIsAtLeastLevel1(dictFound) is bWanted


@pytest.mark.falsification
@SETTINGS_PROPERTY
@given(fdictGenerateStep())
def testTheStepPredicateAgreesWithTheBlockerList(dictStep):
    """A step is at Level 1 exactly when the gate finds no blocker for it.

    Two implementations of one rule: the per-step predicate the badges
    and the archive transition ask, and the blocker list the gate and
    the dashboard render. They disagreed once, about the AI declaration
    step, and nothing noticed, because each was tested on its own cases.

    Kills: the per-step predicate forgetting the freshness check.
    """
    bAttained = fbStepIsAtLeastLevel1(copy.deepcopy(dictStep))
    listBlockers = flistLevel1Blockers(
        {"listSteps": [copy.deepcopy(dictStep)]}, {}, S_REPO_ROOT)
    assert bAttained == (listBlockers == []), (
        [dictBlocker["sCriterion"] for dictBlocker in listBlockers])


@pytest.mark.falsification
@SETTINGS_PROPERTY
@given(st.lists(st.sampled_from(LIST_AXIS_VALUES), max_size=5))
def testTheAggregateFoldsTheAxesAsDocumented(listAxisValues):
    """Any failure fails it; it is green exactly when every axis is green.

    The rule is ``fsAggregateUnitTestFromAxes``'s docstring, and the
    order of the axes cannot matter.

    Kills: dropping the rule that a failed axis fails the aggregate.
    """
    sAggregate = truthDerivation.fsAggregateUnitTestFromAxes(listAxisValues)
    if "failed" in listAxisValues:
        assert sAggregate == "failed"
    assert (sAggregate in SET_GREEN_AXIS_VALUES) == all(
        sValue in SET_GREEN_AXIS_VALUES for sValue in listAxisValues)
    assert truthDerivation.fsAggregateUnitTestFromAxes(
        list(reversed(listAxisValues))) == sAggregate


def _fdictStepWithCategories(listHasCommands):
    """Return a signed-off step whose categories have commands as given."""
    dictStep = {
        "sName": "Step Alpha", "sDirectory": S_STEP_DIRECTORY,
        "saOutputDataFiles": ["table.csv"], "bNoInputData": True,
        "dictTests": {
            sCategory: {"saCommands": ["python3 -m pytest tests/"]
                        if bHasCommands else []}
            for (sCategory, _), bHasCommands
            in zip(LIST_CATEGORIES, listHasCommands)},
        "dictVerification": {"sUser": "passed", **{
            sKey: "untested" if bHasCommands else "unnecessary"
            for (_, sKey), bHasCommands
            in zip(LIST_CATEGORIES, listHasCommands)}},
    }
    _fnUpdateAggregateTestState(dictStep)
    return dictStep


def _fnApplyAction(dictStep, listHasCommands, tAction):
    """Apply one generated action through the functions the hub calls."""
    sAction, iCategory, bPassed = tAction
    if sAction == "run":
        if not listHasCommands[iCategory]:
            return
        sCategory, sKey = LIST_CATEGORIES[iCategory]
        _fnRecordCategoryOutcome(
            dictStep, dictStep["dictTests"][sCategory], sKey, bPassed, "")
    elif sAction == "dataChange":
        _fnInvalidateStepFiles(dictStep, [S_OUTPUT_PATH], {}, S_REPO_ROOT)
    else:
        _fnInvalidateDownstreamStep(dictStep)


STRATEGY_ACTION = st.one_of(
    st.tuples(st.just("run"), st.integers(0, 2), st.booleans()),
    st.tuples(st.just("dataChange"), st.just(0), st.just(False)),
    st.tuples(st.just("upstreamChange"), st.just(0), st.just(False)),
)


@pytest.mark.falsification
@SETTINGS_PROPERTY
@given(st.lists(st.booleans(), min_size=3, max_size=3),
       st.lists(STRATEGY_ACTION, max_size=8))
def testTheAggregateFollowsItsAxesThroughAnySequence(
        listHasCommands, listActions):
    """After every action, the step's overall result is the fold of its axes.

    Test runs, data changes and upstream changes each rewrite some of
    the five fields, and the badge shows the aggregate. An aggregate left
    behind by one action reads as a verdict on tests that are no longer
    in that state.

    Kills: a category run that records its axis but not the aggregate.
    """
    dictStep = _fdictStepWithCategories(listHasCommands)
    for tAction in listActions:
        _fnApplyAction(dictStep, listHasCommands, tAction)
        assert dictStep["dictVerification"]["sUnitTest"] == (
            truthDerivation.fsAggregateUnitTestFromAxes(
                _flistEligibleCategoryStates(dictStep))), tAction


@SETTINGS_PROPERTY
@given(st.lists(st.booleans(), min_size=3, max_size=3),
       st.lists(STRATEGY_ACTION, max_size=8),
       st.lists(STRATEGY_ACTION, max_size=8))
def testADataChangeHoldsLevelOneUntilATestRuns(
        listHasCommands, listBefore, listAfter):
    """A changed output keeps the step below Level 1 until a test re-runs."""
    dictStep = _fdictStepWithCategories(listHasCommands)
    for tAction in listBefore:
        _fnApplyAction(dictStep, listHasCommands, tAction)
    _fnApplyAction(dictStep, listHasCommands, ("dataChange", 0, False))
    assert not fbStepIsAtLeastLevel1(dictStep)
    for tAction in listAfter:
        if tAction[0] == "run" and listHasCommands[tAction[1]]:
            break
        _fnApplyAction(dictStep, listHasCommands, tAction)
        assert not fbStepIsAtLeastLevel1(dictStep), tAction
