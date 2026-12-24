"""Fixed Python comparison of common lexical directory cases, without filesystem access.

The separate Unicode16 facts are Rust literal tests bound to Python3.14.10;
older Python matrix outcomes are never described as Unicode16 parity.
No version branch or skipped Python comparison hides those distinct scopes.
"""
import hashlib
import json
from pathlib import Path

import pytest

from vaibify.gui.pipelineUtils import fbStepDirectoryConforms, fsSlugFromStepName
from vaibify.gui.workflowManager import flistDirectoryContractWarnings

DICT_CASES = json.loads((Path(__file__).parent / "fixtures" / "workflowDirectoryNames" /
    "sharedExpectedOracles.json").read_text(encoding="utf-8"))


def test_directory_reference_source_remains_fixed():
    pathPackage = Path(__file__).resolve().parents[1] / "vaibify" / "gui"
    assert hashlib.sha256((pathPackage / "pipelineUtils.py").read_bytes()).hexdigest() == (
        "2b528be87ff7c6de7f3fa56c5c0cb8fdb2d32188c6e4507cbc490b71e62a0b1e")
    assert hashlib.sha256((pathPackage / "workflowManager.py").read_bytes()).hexdigest() == (
        "0f0307d970af2a1d636e4bbbdfdf1b05e3aa578adf3e25bd055f75b0fa7afa22")


@pytest.mark.parametrize("dictCase", DICT_CASES["listCommonAccepted"],
    ids=[dictCase["sName"] for dictCase in DICT_CASES["listCommonAccepted"]])
def test_fixed_python_matches_common_directory_literals(dictCase):
    sOperation = dictCase["sOperation"]
    if sOperation == "rawSlug":
        sName = None if dictCase["bNullSource"] else "".join(map(chr, dictCase["iaInput"]))
        assert list(map(ord, fsSlugFromStepName(sName))) == dictCase["iaExpected"]
    elif sOperation == "conformance":
        assert fbStepDirectoryConforms(dictCase["jsonStep"]) is dictCase["bExpected"]
    elif sOperation == "warnings":
        assert flistDirectoryContractWarnings(dictCase["jsonWorkflow"]) == dictCase["saExpected"]
    else:
        raise AssertionError("Unknown fixed directory comparison operation")
