"""Literal dependency-order projection; raw workflow graph construction stays Python."""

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
