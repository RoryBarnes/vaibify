"""Compare the fixed field-type leaf within the normalized JSON-value domain."""
import hashlib
import json
import math
from pathlib import Path

import pytest

from vaibify.gui.workflowFieldTypes import fsDescribeUntypedField

DICT_CASES = json.loads((Path(__file__).parent / "fixtures" / "workflowFieldTypes" /
    "sharedExpectedOracles.json").read_text(encoding="utf-8"))


def _fbIsRepresentableComparisonValue(jsonValue):
    if jsonValue is None or type(jsonValue) is bool:
        return True
    if type(jsonValue) is int:
        return -(1 << 63) <= jsonValue < (1 << 64)
    if type(jsonValue) is float:
        return math.isfinite(jsonValue)
    if type(jsonValue) is str:
        return all(not 0xD800 <= iCodepoint <= 0xDFFF for iCodepoint in map(ord, jsonValue))
    if type(jsonValue) is list:
        return all(_fbIsRepresentableComparisonValue(jsonItem) for jsonItem in jsonValue)
    if type(jsonValue) is dict:
        return all(type(sKey) is str and _fbIsRepresentableComparisonValue(sKey)
            and _fbIsRepresentableComparisonValue(jsonItem) for sKey, jsonItem in jsonValue.items())
    return False


def _fbIsNormalizedFieldWorkflow(jsonWorkflow):
    if type(jsonWorkflow) is not dict or not _fbIsRepresentableComparisonValue(jsonWorkflow):
        return False
    return ("listSteps" not in jsonWorkflow
        or (type(jsonWorkflow["listSteps"]) is list
            and all(type(jsonStep) is dict for jsonStep in jsonWorkflow["listSteps"])))


def test_workflow_field_type_python_reference_remains_fixed():
    pathReference = Path(__file__).resolve().parents[1] / "vaibify" / "gui" / "workflowFieldTypes.py"
    assert hashlib.sha256(pathReference.read_bytes()).hexdigest() == (
        "17818676bff0f975f9d006dd3fe81eafc56d174154eb13e54b0533ef77d50921")


@pytest.mark.parametrize("dictCase", DICT_CASES["listAccepted"],
    ids=[dictCase["sName"] for dictCase in DICT_CASES["listAccepted"]])
def test_fixed_python_matches_shared_field_diagnostic_literals(dictCase):
    assert _fbIsNormalizedFieldWorkflow(dictCase["dictWorkflow"])
    assert fsDescribeUntypedField(dictCase["dictWorkflow"]) == dictCase["sExpected"]


@pytest.mark.parametrize("dictCase", DICT_CASES["listShapeRefusals"],
    ids=[dictCase["sName"] for dictCase in DICT_CASES["listShapeRefusals"]])
def test_field_comparison_excludes_unsupported_python_shapes(dictCase):
    """These are typed-input exclusions, not claimed original Python refusals."""
    assert not _fbIsNormalizedFieldWorkflow(dictCase["jsonWorkflow"])
