"""Fixed Python identity diagnostics paired with independent conflict witnesses.

The native kernel compares witness metadata in a separate ordinary Rust target.
This leaf reference checks finite original diagnostic literals; it is not a native
repr formatter, a production fallback, a record merge or an ownership admission.
"""

import hashlib
import json
from pathlib import Path

import pytest

from vaibify.gui import pipelineUtils


_PATH_CORPUS = Path(__file__).parent / "fixtures/workflowIdentityConflicts/sharedExpectedOracles.json"
_DICT_CORPUS = json.loads(_PATH_CORPUS.read_text())
_S_REFERENCE_SHA256 = "2b528be87ff7c6de7f3fa56c5c0cb8fdb2d32188c6e4507cbc490b71e62a0b1e"


@pytest.mark.parametrize("dictCase", _DICT_CORPUS["listAccepted"],
    ids=[dictCase["sName"] for dictCase in _DICT_CORPUS["listAccepted"]])
def testOriginalIdentityDiagnosticsMatchIndependentLiterals(dictCase):
    assert hashlib.sha256(Path(pipelineUtils.__file__).read_bytes()).hexdigest() == _S_REFERENCE_SHA256
    if dictCase["sOperation"] == "stepId":
        sActual = pipelineUtils.fsDescribeStepIdConflict(
            dictCase["dictWorkflow"], dictCase["bRequirePresent"])
    else:
        assert dictCase["sOperation"] == "remotePath"
        sActual = pipelineUtils.fsDescribeRemoteDataPathConflict(dictCase["dictWorkflow"])
    assert sActual == dictCase["sExpectedOriginalDiagnostic"]
    assert (sActual == "") == (dictCase["jsonExpectedWitness"] is None)
