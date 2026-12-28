"""Shared independently derived workflow-variable text and mapping literals.

These data-only comparisons do not run a command, open a projected path,
or claim path confinement. Typed Rust refusals are outside malformed
Python coercion semantics; JSON mapping iteration order is not compared.
"""

import hashlib
import json
from pathlib import Path

import pytest

from vaibify.gui import pipelineUtils, workflowManager


_PATH_CORPUS = Path(__file__).parent / "fixtures/workflowVariables/sharedExpectedOracles.json"
_DICT_CORPUS = json.loads(_PATH_CORPUS.read_text())


@pytest.mark.parametrize("dictCase", _DICT_CORPUS["listCases"],
    ids=[dictCase["sCase"] for dictCase in _DICT_CORPUS["listCases"]])
def testTheOriginalPythonVariableContextMatchesIndependentLiterals(dictCase):
    assert _DICT_CORPUS["iSchemaVersion"] == 1
    for moduleSource in (workflowManager, pipelineUtils):
        sName = moduleSource.__name__.rsplit(".", 1)[-1]
        assert hashlib.sha256(Path(moduleSource.__file__).read_bytes()).hexdigest() == (
            _DICT_CORPUS["dictPythonSourceSha256"][sName])
    if dictCase["sOperation"] == "resolve":
        jsonActual = workflowManager.fsResolveVariables(
            dictCase["sTemplate"], dictCase["dictVariables"])
    else:
        assert dictCase["sOperation"] == "stepVariables"
        jsonActual = workflowManager.fdictBuildStepVariables(
            dictCase["dictWorkflow"], dictCase["dictVariables"])
    assert jsonActual == dictCase["jsonExpected"]
