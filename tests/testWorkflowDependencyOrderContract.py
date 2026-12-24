"""Independent literal graph orders and normalized workflow dependency relations."""

import json
from pathlib import Path

import pytest

from vaibify.gui.workflowManager import _flistReverseTopologicalOrder


PATH_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "workflowDependencies" / "cases.json"
DICT_CASES = json.loads(PATH_FIXTURE.read_text(encoding="utf-8"))
assert DICT_CASES["iSchemaVersion"] == 1 and len(DICT_CASES["listCases"]) == 29


@pytest.mark.parametrize("dictCase", DICT_CASES["listCases"], ids=lambda dictCase: dictCase["sCase"])
def testTheOrderedDependencyGraphMatchesItsLiteralReverseOrder(dictCase):
    listChildren = dictCase["listChildren"]
    dictDirect = {iIndex: listDownstream for iIndex, listDownstream in enumerate(listChildren)}
    listActual = _flistReverseTopologicalOrder(len(listChildren), dictDirect)
    assert listActual == dictCase["listExpectedReverseOrder"]
    assert sorted(listActual) == list(range(len(listChildren)))



PATH_PLANNING_FIXTURE = PATH_FIXTURE.with_name("planningCases.json")
DICT_PLANNING_CASES = json.loads(PATH_PLANNING_FIXTURE.read_text(encoding="utf-8"))


@pytest.mark.parametrize("dictCase", [dictCase for dictCase in DICT_PLANNING_CASES["listCases"]
    if dictCase["bAccepted"]], ids=lambda dictCase: dictCase["sCase"])
def testThePythonDirectRelationMatchesIndependentWorkflowLiterals(dictCase):
    from vaibify.gui.workflowManager import _fdictComputeDirectDependencies

    dictActual = _fdictComputeDirectDependencies(dictCase["jsonWorkflow"])
    listEdges = sorted([iSource, iTarget] for iSource, setTargets in dictActual.items()
        for iTarget in setTargets)
    assert listEdges == dictCase["jsonExpected"]["listEdges"]


def testTheCandidateRefusalsAreNotRelabeledAsPythonParity():
    import posixpath
    from vaibify.gui.workflowManager import fsetExtractUpstreamIndices

    assert fsetExtractUpstreamIndices("{Step0.x}") == {-1}
    assert fsetExtractUpstreamIndices("{Step١.x}") == {0}
    assert fsetExtractUpstreamIndices("{Step999999999999999999999999999999.x}") == {
        999999999999999999999999999998}
    assert fsetExtractUpstreamIndices("{StepExample.x}") == set()
    assert fsetExtractUpstreamIndices("{Step99.x}") == {98}
    assert posixpath.dirname("//") == "//"
