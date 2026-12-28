"""The existing journal serialization call owns these byte expectations."""

import ast
import json
from pathlib import Path
import struct
import sys

import pytest


PATH_ROOT = Path(__file__).resolve().parents[1]


def fdictReadCanonicalEncodingCases():
    return json.loads((PATH_ROOT / "tests/fixtures/journalJsonEncoding/cases.json").read_text())


def testTheJournalSerializationParametersRemainTheActualReference():
    nodeModule = ast.parse((PATH_ROOT / "vaibify/config/operationJournal.py").read_text())
    nodeStore = next(node for node in ast.walk(nodeModule)
                     if isinstance(node, ast.FunctionDef) and node.name == "_fnStoreJournalPayload")
    listCalls = [node for node in ast.walk(nodeStore) if isinstance(node, ast.Call)]
    listDumpCalls = [node for node in listCalls if isinstance(node.func, ast.Attribute)
                     and isinstance(node.func.value, ast.Name)
                     and node.func.value.id == "json" and node.func.attr == "dumps"]
    assert len(listDumpCalls) == 1
    nodeDump = listDumpCalls[0]
    assert len(nodeDump.args) == 1
    assert {node.arg: ast.literal_eval(node.value) for node in nodeDump.keywords} == {"indent": 2, "sort_keys": True}
    assert any(isinstance(node.func, ast.Attribute) and node.func.attr == "encode"
               and node.func.value is nodeDump and len(node.args) == 1
               and ast.literal_eval(node.args[0]) == "utf-8" for node in listCalls)


def testCanonicalValueBytesMatchTheFixedOriginalPythonCall():
    dictCases = fdictReadCanonicalEncodingCases()
    ffnSetPolicy = getattr(sys, "set_int_max_str_digits", None)
    iPriorLimit = sys.get_int_max_str_digits() if ffnSetPolicy is not None else 0
    try:
        if ffnSetPolicy is not None:
            ffnSetPolicy(0)
        for dictCase in dictCases["listValues"]:
            jsonValue = json.loads(bytes.fromhex(dictCase["sRawValueHex"]).decode("utf-8"))
            baActual = json.dumps(jsonValue, indent=2, sort_keys=True).encode("utf-8")
            assert baActual == bytes.fromhex(dictCase["sExpectedCanonicalHex"]), dictCase["sId"]
            assert not baActual.endswith(b"\n")
    finally:
        if ffnSetPolicy is not None:
            ffnSetPolicy(iPriorLimit)


def testFloatBitOraclesAreIndependentOfTheRustFormatter():
    for sBits, sExpected in fdictReadCanonicalEncodingCases()["listFloatRows"]:
        dValue = struct.unpack(">d", bytes.fromhex(sBits))[0]
        assert json.dumps(dValue, indent=2, sort_keys=True) == sExpected, sBits


def testIntegerEncodingPolicyObservationsIdentifyThePythonVersionBoundary():
    ffnSetPolicy = getattr(sys, "set_int_max_str_digits", None)
    iPriorLimit = sys.get_int_max_str_digits() if ffnSetPolicy is not None else 0
    assert ffnSetPolicy is not None or sys.version_info[:2] < (3, 11)
    try:
        for dictCase in fdictReadCanonicalEncodingCases()["listIntegerPolicies"]:
            if ffnSetPolicy is not None:
                ffnSetPolicy(0)
            iValue = int(dictCase["sCanonicalDecimal"])
            if ffnSetPolicy is not None:
                ffnSetPolicy(dictCase["iIntegerDigitPolicy"])
            if ffnSetPolicy is not None and dictCase["sOutcome"] == "RUNTIME_INTEGER_DIGIT_REFUSAL":
                with pytest.raises(ValueError):
                    json.dumps(iValue, indent=2, sort_keys=True)
            else:
                assert json.dumps(iValue, indent=2, sort_keys=True) == dictCase["sCanonicalDecimal"]
    finally:
        if ffnSetPolicy is not None:
            ffnSetPolicy(iPriorLimit)
