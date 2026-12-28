"""Fixed-source Python lexical workdir/scratch literals shared with Rust.

These ordinary comparisons do not open, delete, admit, or confine paths.
Typed Rust malformed-shape refusals do not claim Python raw-object parity.
"""
import hashlib
import json
from pathlib import Path

import pytest

from vaibify.gui import workflowManager


_PATH_CORPUS = Path(__file__).parent / "fixtures/workflowScratch/sharedExpectedOracles.json"
_DICT_CORPUS = json.loads(_PATH_CORPUS.read_text())


@pytest.mark.parametrize("dictCase", _DICT_CORPUS["listCases"],
    ids=[dictCase["sCase"] for dictCase in _DICT_CORPUS["listCases"]])
def testTheOriginalPythonWorkdirAndScratchTextMatchesIndependentLiterals(dictCase):
    assert _DICT_CORPUS["iSchemaVersion"] == 1
    assert hashlib.sha256(Path(workflowManager.__file__).read_bytes()).hexdigest() == (
        _DICT_CORPUS["dictPythonSourceSha256"]["workflowManager"])
    if dictCase["sOperation"] == "workdir":
        sActual = workflowManager.fsResolveStepWorkdir(
            dictCase["sStepDirectory"], dictCase["dictVariables"])
        assert sActual == dictCase["sExpected"]
    elif dictCase["sOperation"] == "scratchOne":
        sActual = workflowManager._fsResolveOneScratchDir(
            dictCase["sPath"], dictCase["sStepWorkdir"], dictCase["dictVariables"])
        assert sActual == dictCase["sExpected"]
    else:
        assert dictCase["sOperation"] == "scratchDirs"
        assert workflowManager.flistResolveStepScratchDirs(
            dictCase["dictStep"], dictCase["dictVariables"]) == dictCase["saExpected"]
