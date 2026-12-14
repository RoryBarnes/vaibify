"""Compare fixed Python exit wording within the declared native typed domain."""
import hashlib
import json
from pathlib import Path

import pytest

from vaibify.gui.pipelineUtils import fsExplainExitCode

DICT_CASES = json.loads((Path(__file__).parent / "fixtures" / "stepExitExplanation" /
    "sharedExpectedOracles.json").read_text(encoding="utf-8"))


def _fbAcceptsTypedExitInput(jsonInput):
    if type(jsonInput) is not dict or set(jsonInput) != {"iExitCode", "sCommand", "bHostProject"}:
        return False
    return (type(jsonInput["iExitCode"]) is int
        and -(1 << 63) <= jsonInput["iExitCode"] < (1 << 63)
        and type(jsonInput["sCommand"]) is str
        and all(not 0xD800 <= iCodepoint <= 0xDFFF
            for iCodepoint in map(ord, jsonInput["sCommand"]))
        and type(jsonInput["bHostProject"]) is bool)


def test_exit_explanation_python_reference_remains_fixed():
    pathReference = Path(__file__).resolve().parents[1] / "vaibify" / "gui" / "pipelineUtils.py"
    assert hashlib.sha256(pathReference.read_bytes()).hexdigest() == (
        "2b528be87ff7c6de7f3fa56c5c0cb8fdb2d32188c6e4507cbc490b71e62a0b1e")


@pytest.mark.parametrize("dictCase", DICT_CASES["listAccepted"],
    ids=[dictCase["sName"] for dictCase in DICT_CASES["listAccepted"]])
def test_fixed_python_matches_shared_exit_explanation_literals(dictCase):
    dictInput = dictCase["dictInput"]
    assert _fbAcceptsTypedExitInput(dictInput)
    assert fsExplainExitCode(dictInput["iExitCode"], dictInput["sCommand"],
        dictInput["bHostProject"]) == dictCase["sExpected"]


@pytest.mark.parametrize("dictCase", DICT_CASES["listTypedRefusals"],
    ids=[dictCase["sName"] for dictCase in DICT_CASES["listTypedRefusals"]])
def test_private_exit_comparison_refuses_unrepresented_shapes(dictCase):
    """These are native-domain exclusions, not claimed raw Python refusals."""
    assert not _fbAcceptsTypedExitInput(json.loads(dictCase["sInputJson"]))
