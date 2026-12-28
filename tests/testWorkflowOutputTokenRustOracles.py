"""Shared independent ordinary-string output-token and producer literals.

The private Rust test consumes the same ordered entries. These comparisons
do not admit filesystem paths, run commands, or establish raw-object parity.
"""

import hashlib
import json
from pathlib import Path

import pytest

from vaibify.gui import pipelineUtils, workflowManager


_PATH_CORPUS = Path(__file__).parent / "fixtures/workflowOutputTokens/sharedExpectedOracles.json"
_DICT_CORPUS = json.loads(_PATH_CORPUS.read_text())


@pytest.mark.parametrize("dictCase", _DICT_CORPUS["listCases"],
    ids=[dictCase["sCase"] for dictCase in _DICT_CORPUS["listCases"]])
def testTheOriginalPythonOutputBindingMatchesIndependentOrderedEntries(dictCase):
    assert _DICT_CORPUS["iSchemaVersion"] == 1
    for moduleSource in (pipelineUtils, workflowManager):
        sName = moduleSource.__name__.rsplit(".", 1)[-1]
        assert hashlib.sha256(Path(moduleSource.__file__).read_bytes()).hexdigest() == (
            _DICT_CORPUS["dictPythonSourceSha256"][sName])
    if dictCase["sOperation"] == "stems":
        dictActual = pipelineUtils.fdictMapOutputTokenStems(dictCase["saOutputFiles"])
    else:
        assert dictCase["sOperation"] == "registry"
        dictActual = workflowManager.fdictBuildStemRegistry(dictCase["dictWorkflow"])
    assert [list(tEntry) for tEntry in dictActual.items()] == dictCase["listExpectedEntries"]
