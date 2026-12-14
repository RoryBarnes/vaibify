"""Independent ordered command-plan literals shared with the Rust candidate.

These comparisons do not execute commands or assign a verification state.
Malformed selected JSON shapes have separate typed Rust refusals; they do
not claim Python's coercion/falsy-value behavior is reproduced.
"""

import hashlib
import json
from pathlib import Path

import pytest

from vaibify.gui import workflowManager


_PATH_CORPUS = Path(__file__).parent / "fixtures/testCommandGroups/sharedExpectedOracles.json"
_DICT_CORPUS = json.loads(_PATH_CORPUS.read_text())


@pytest.mark.parametrize("dictCase", _DICT_CORPUS["listCases"],
    ids=[dictCase["sCase"] for dictCase in _DICT_CORPUS["listCases"]])
def testTheOriginalPythonResolverMatchesIndependentOrderedGroupsAndFlatCommands(dictCase):
    assert _DICT_CORPUS["iSchemaVersion"] == 1
    assert hashlib.sha256(Path(workflowManager.__file__).read_bytes()).hexdigest() == (
        _DICT_CORPUS["dictPythonSourceSha256"]["workflowManager"])
    dictActual = workflowManager.fdictResolveTestCommandGroups(dictCase["dictStep"])
    assert [[sGroup, listCommands] for sGroup, listCommands in dictActual.items()] == (
        dictCase["listExpectedGroups"])
    assert workflowManager.flistResolveTestCommands(dictCase["dictStep"]) == (
        dictCase["saExpectedFlat"])
