"""Shared journal read values exercise the original lexical and native-domain path."""

import ast
import hashlib
import json
from pathlib import Path
import sys

import pytest

from vaibify.config import operationJournal


PATH_ROOT = Path(__file__).resolve().parents[1]


def fdictReadSnapshotClassificationCases():
    return json.loads((PATH_ROOT / "tests/fixtures/journalSnapshotClassification/cases.json").read_text())


def testSharedCapturedBytesMatchTheOriginalJournalClassifier():
    ffnSetPolicy = getattr(sys, "set_int_max_str_digits", None)
    iPriorPolicy = sys.get_int_max_str_digits() if ffnSetPolicy is not None else 0
    if sys.version_info[:2] < (3, 11):
        sDetailKey = "listDetail39To310"
    elif sys.version_info[:2] < (3, 13):
        sDetailKey = "listDetail311To312"
    else:
        sDetailKey = "listDetail313Plus"
    try:
        for dictCase in fdictReadSnapshotClassificationCases()["listCases"]:
            iPolicy = dictCase["iIntegerDigitPolicy"]
            if ffnSetPolicy is not None:
                ffnSetPolicy(iPolicy)
            dictExpected = dictCase
            if ffnSetPolicy is None and iPolicy:
                assert sys.version_info[:2] < (3, 11)
                dictExpected = dictCase["dictWithoutIntegerPolicy"]
            baRaw = bytes.fromhex(dictCase["sRawHex"])
            dictActual = operationJournal._fdictValidateJournalBytes(baRaw)
            assert dictActual["sReadState"] == dictExpected["sExpectedReadState"], dictCase["sName"]
            assert [ord(sCharacter) for sCharacter in dictActual["sDetail"]] == dictExpected[sDetailKey], dictCase["sName"]
            assert json.dumps(dictActual["dictOperations"], indent=2, sort_keys=True).encode().hex() == dictExpected["sExpectedOperationsCanonicalHex"], dictCase["sName"]
            assert hashlib.sha256(baRaw).hexdigest() == dictCase["sRawSha256"]
    finally:
        if ffnSetPolicy is not None:
            ffnSetPolicy(iPriorPolicy)


def testEqualDecodedJournalsKeepDifferentCapturedByteDigests():
    for dictPair in fdictReadSnapshotClassificationCases()["listRawDigestRelations"]:
        listOutcomes = []
        listDigests = []
        for dictInput in dictPair["listInputs"]:
            baRaw = bytes.fromhex(dictInput["sRawHex"])
            listOutcomes.append(operationJournal._fdictValidateJournalBytes(baRaw))
            listDigests.append(hashlib.sha256(baRaw).hexdigest())
            assert listDigests[-1] == dictInput["sRawSha256"]
        assert listOutcomes[0] == listOutcomes[1]
        assert listOutcomes[0]["sReadState"] == "valid"
        assert listDigests[0] != listDigests[1]


def testOriginalLexicalRuntimeFailuresAreNotMalformedOutcomes(monkeypatch):
    for errorType in (RuntimeError, RecursionError):
        def fjsonRaiseRuntime(sText):
            raise errorType("declared runtime refusal")

        with monkeypatch.context() as recordPatch:
            recordPatch.setattr(operationJournal.json, "loads", fjsonRaiseRuntime)
            with pytest.raises(errorType, match="declared runtime refusal"):
                operationJournal._fdictValidateJournalBytes(b"{}")


def testOriginalSnapshotStillBindsCapturedBytesAfterNormalClassification():
    nodeModule = ast.parse((PATH_ROOT / "vaibify/config/operationJournal.py").read_text())
    nodeRead = next(node for node in nodeModule.body
                    if isinstance(node, ast.FunctionDef) and node.name == "_ftReadJournalSnapshotUnlocked")
    listReturns = [node.value for node in ast.walk(nodeRead)
                   if isinstance(node, ast.Return) and isinstance(node.value, ast.Tuple)]
    assert any(isinstance(node.elts[0], ast.Call)
               and isinstance(node.elts[0].func, ast.Name)
               and node.elts[0].func.id == "_fdictValidateJournalBytes"
               and isinstance(node.elts[1], ast.Call)
               and isinstance(node.elts[1].func, ast.Attribute)
               and node.elts[1].func.attr == "hexdigest"
               and isinstance(node.elts[1].func.value, ast.Call)
               and isinstance(node.elts[1].func.value.func, ast.Attribute)
               and node.elts[1].func.value.func.attr == "sha256"
               and ast.dump(node.elts[0].args[0]) == ast.dump(node.elts[1].func.value.args[0])
               for node in listReturns)
