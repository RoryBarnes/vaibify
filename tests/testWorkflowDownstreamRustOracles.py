"""Fixed Python downstream membership through the real normalized-workflow path.

Sets are compared as sorted membership only. Legacy one-pass cycle results
are not a fixed-point reachability claim. No input or output provider is stubbed.
"""
import hashlib
import json
from pathlib import Path

import pytest

from vaibify.gui import workflowManager


_PATH_CORPUS = Path(__file__).parent / "fixtures/workflowDependencies/downstreamMembershipCases.json"
_DICT_CORPUS = json.loads(_PATH_CORPUS.read_text())


@pytest.mark.parametrize("dictCase", _DICT_CORPUS["listCases"],
    ids=[dictCase["sCase"] for dictCase in _DICT_CORPUS["listCases"]])
def testTheOriginalPythonDownstreamMembershipMatchesIndependentGraphLiterals(dictCase):
    assert _DICT_CORPUS["iSchemaVersion"] == 1
    assert hashlib.sha256(Path(workflowManager.__file__).read_bytes()).hexdigest() == (
        _DICT_CORPUS["dictPythonSourceSha256"]["workflowManager"])
    workflowManager.fnClearDepGraphCache()
    try:
        dictDirect = workflowManager._fdictComputeDirectDependencies(dictCase["dictWorkflow"])
        listEdges = sorted([iSource, iTarget] for iSource, setTargets in dictDirect.items()
            for iTarget in setTargets)
        assert listEdges == dictCase["listExpectedEdges"]
        dictActual = workflowManager._fdictComputeDownstreamMap(dictCase["dictWorkflow"])
        assert [sorted(dictActual[iIndex]) for iIndex in range(len(dictCase["listChildren"]))] == (
            dictCase["listExpectedDownstream"])
    finally:
        workflowManager.fnClearDepGraphCache()
