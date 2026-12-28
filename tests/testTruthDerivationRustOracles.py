"""Independent literal cases for the unchanged Python and private Rust kernel.

The runtime Rust test consumes this same corpus. These are ordinary leaf
comparisons, not dashboard routing, native IO or full Python-value parity.
"""

import hashlib
import json
from pathlib import Path

import pytest

from vaibify.gui import truthDerivation


_PATH_CORPUS = Path(__file__).parent / "fixtures/truthDerivation/sharedExpectedOracles.json"
_DICT_CORPUS = json.loads(_PATH_CORPUS.read_text())
_DICT_FUNCTIONS = {
    "fsRunVerdictFromHashes": truthDerivation.fsRunVerdictFromHashes,
    "fdictComputeTestAxes": truthDerivation.fdictComputeTestAxes,
    "fsAggregateUnitTestFromAxes": truthDerivation.fsAggregateUnitTestFromAxes,
    "fsResolveCategoryAxisFromState": truthDerivation.fsResolveCategoryAxisFromState,
    "fsResolveUnitTestFromExitCode": truthDerivation.fsResolveUnitTestFromExitCode,
}
_DICT_ERRORS = {"AttributeError": AttributeError, "TypeError": TypeError,
    "ValueError": ValueError, "OverflowError": OverflowError}


@pytest.mark.parametrize("dictCase", _DICT_CORPUS["listCases"],
    ids=[dictCase["sId"] for dictCase in _DICT_CORPUS["listCases"]])
def testTheFixedPythonLeafMatchesTheIndependentTruthLiteral(dictCase):
    assert _DICT_CORPUS["iSchemaVersion"] == 1
    assert hashlib.sha256(Path(truthDerivation.__file__).read_bytes()).hexdigest() == _DICT_CORPUS["sPythonSourceSha256"]
    assert {dictValue["sFunction"] for dictValue in _DICT_CORPUS["listCases"]} == set(_DICT_FUNCTIONS)
    dictExpected = dictCase["dictExpected"]
    if dictExpected["sOutcome"] == "error":
        with pytest.raises(_DICT_ERRORS[dictExpected["sErrorType"]]):
            _DICT_FUNCTIONS[dictCase["sFunction"]](*dictCase["listArguments"])
    else:
        assert _DICT_FUNCTIONS[dictCase["sFunction"]](*dictCase["listArguments"]) == dictExpected["jsonValue"]
