"""Independent public-file and lossless-wire contract for the Rust journal.

Literal decision and byte expectations were frozen before implementation.
The real selected backend is required; no Python semantic fallback or fake
constant backend stands in for the installed helper in these tests.
"""

import copy
import json
import pathlib
import struct
import subprocess
import sys

import pytest

from vaibify.config import journalRustBridge, operationJournal

PATH_FIXTURES = pathlib.Path(__file__).with_name("fixtures")
DICT_DECISIONS = json.loads(
    (PATH_FIXTURES / "journalDecisionContract.json").read_text())


@pytest.fixture
def pathJournalRoot(tmp_path, monkeypatch):
    """Own the real journal files without replacing their implementation."""
    pathRoot = tmp_path / "journal"
    pathRoot.mkdir()
    monkeypatch.setattr(operationJournal, "_S_JOURNAL_DIRECTORY", str(pathRoot))
    return pathRoot


def _fdictIdentityForCase(dictCase):
    if "listIdentityItems" in dictCase:
        return dict(dictCase["listIdentityItems"])
    if "dictIdentityRecipe" in dictCase:
        iBeyondLimit = 1_000_000_000 ** 65_536
        if dictCase["sId"] == "outside-profile-state-and-wide-holder":
            return {"iHolderPid": iBeyondLimit}
        return {"iHolderPid": iBeyondLimit, "sDockerExecId": "exec-different"}
    return dictCase.get("dictIdentityFields", {})


def _fjsonNoteForCase(dictCase):
    dictRecipe = dictCase.get("dictNoteLiteralRecipe")
    if dictRecipe is None:
        return dictCase.get("jsonNote", "")
    if "iCount" in dictRecipe:
        return dictRecipe["sRepeatedCodepoint"] * dictRecipe["iCount"]
    return dictRecipe["sPrefix"] * dictRecipe["iPrefixCodepoints"] + "".join(
        chr(iCodepoint) for iCodepoint in dictRecipe["listTailCodepoints"])


def _fbaInitialJournal(dictCase):
    if "sRawJournalUtf8" in dictCase:
        return dictCase["sRawJournalUtf8"].encode("utf-8")
    if "sFixtureExpectedPayload" in dictCase:
        dictPayload = DICT_DECISIONS["dictExpectedPayloads"][
            dictCase["sFixtureExpectedPayload"]]
    else:
        dictPayload = DICT_DECISIONS["dictFixtures"][dictCase["sFixture"]]
    return (json.dumps(dictPayload, separators=(",", ":")) + "\n").encode()


def _fnInvokeDecision(dictCase, jsonNote):
    sOperationId = dictCase.get("jsonOperationId", dictCase.get(
        "sOperationId", "alpha-operation"))
    sApi = dictCase["sApi"]
    if sApi == "fnAmendInFlightHolderIdentity":
        assert operationJournal.fnAmendInFlightHolderIdentity(
            "container-literal", sOperationId,
            _fdictIdentityForCase(dictCase)) is None
        return
    if sApi == "fnMarkOperationNeedsReconciliation":
        assert operationJournal.fnMarkOperationNeedsReconciliation(
            "container-literal", sOperationId, jsonNote) is None
        return
    if sApi == "fnRequestOperationCancel":
        assert operationJournal.fnRequestOperationCancel(
            "container-literal", sOperationId) is None
        return
    assert operationJournal.fnSettleOperation(
        "container-literal", sOperationId) is None


def _fnRequireDecisionFile(dictCase, pathJournal):
    dictExpected = dictCase["dictExpected"]
    if dictExpected.get("sDisposition") == "remove":
        assert not pathJournal.exists()
        assert list(pathJournal.parent.iterdir()) == []
        return
    if "sPayload" in dictExpected:
        baExpected = DICT_DECISIONS["dictExpectedStoredUtf8Literals"][
            dictExpected["sPayload"]].encode("utf-8")
        assert pathJournal.read_bytes() == baExpected
    else:
        dictExpectedPayload = copy.deepcopy(
            DICT_DECISIONS["dictExpectedPayloads"]["poison-preserve-note"])
        dictExpectedPayload["dictOperations"]["alpha-operation"]["sNote"] = (
            dictExpected["sNoteLiteral"])
        assert pathJournal.read_bytes() == json.dumps(
            dictExpectedPayload, indent=2, sort_keys=True).encode("utf-8")
    assert not pathJournal.read_bytes().endswith(b"\n")
    assert list(pathJournal.parent.iterdir()) == [pathJournal]


@pytest.mark.parametrize(
    "dictCase", DICT_DECISIONS["listCases"], ids=lambda dictCase: dictCase["sId"])
def testPublicDecisionMatchesIndependentLiteralBytes(dictCase, pathJournalRoot):
    """Drive all frozen branches through actual journal files and backend."""
    pathJournal = pathlib.Path(operationJournal.fsJournalPathFor(
        "container-literal"))
    baBefore = _fbaInitialJournal(dictCase)
    listNotes = dictCase.get("listSeparateNoteInputs", [
        _fjsonNoteForCase(dictCase)])
    for jsonNote in listNotes:
        pathJournal.write_bytes(baBefore)
        dictExpected = dictCase["dictExpected"]
        if "sError" in dictExpected:
            dictErrors = {
                "TypeError": TypeError,
                "OperationJournalRecordError": operationJournal.OperationJournalRecordError,
                "OperationJournalBackendInputError": journalRustBridge.OperationJournalBackendInputError,
            }
            with pytest.raises(dictErrors[dictExpected["sError"]]) as errorCaught:
                _fnInvokeDecision(dictCase, jsonNote)
            assert str(errorCaught.value) == dictExpected["sMessage"]
            assert pathJournal.read_bytes() == baBefore
        else:
            assert _fnInvokeDecision(dictCase, jsonNote) is None
            _fnRequireDecisionFile(dictCase, pathJournal)


@pytest.mark.parametrize("jsonValue,listExpected", [
    (None, [["n"]]),
    (False, [["b", False]]),
    (True, [["b", True]]),
    (0, [["i", False, [0]]]),
    (1, [["i", False, [1]]]),
    (18_446_744_073_709_551_616, [["i", False, [709_551_616, 446_744_073, 18]]]),
    (-18_446_744_073_709_551_617, [["i", True, [709_551_617, 446_744_073, 18]]]),
    (1.0, [["f", "3ff0000000000000"]]),
    (-0.0, [["f", "8000000000000000"]]),
    ("A\ud83d\ude00\U0001f600\udfff", [["s", [65, 55357, 56832, 128512, 57343]]]),
    ({"z": [None, True, 1.0], "a": 2}, [
        ["o", 2], ["s", [122]], ["a", 3], ["n"], ["b", True],
        ["f", "3ff0000000000000"], ["s", [97]], ["i", False, [2]]]),
])
def testEncoderUsesIndependentLosslessTokens(jsonValue, listExpected):
    assert journalRustBridge.flistEncodeValue(jsonValue) == listExpected


@pytest.mark.parametrize("listTokens,sTypeName,jsonExpected", [
    ([["n"]], "NoneType", None),
    ([["b", False]], "bool", False),
    ([["i", False, [0]]], "int", 0),
    ([["b", True]], "bool", True),
    ([["i", False, [1]]], "int", 1),
    ([["s", [55357, 56832, 128512]]], "str", "\ud83d\ude00\U0001f600"),
])
def testDecoderRetainsExactPythonTypes(listTokens, sTypeName, jsonExpected):
    jsonActual = journalRustBridge.fjsonDecodeValue(listTokens)
    assert type(jsonActual).__name__ == sTypeName
    assert jsonActual == jsonExpected


@pytest.mark.parametrize("sBits", [
    "7ff8000000000001", "fff8000000000001", "7ff0000000000000",
    "fff0000000000000", "8000000000000000",
])
def testFloatWireRetainsBinary64PayloadAndSign(sBits):
    fValue = struct.unpack(">d", bytes.fromhex(sBits))[0]
    assert journalRustBridge.flistEncodeValue(fValue) == [["f", sBits]]
    fDecoded = journalRustBridge.fjsonDecodeValue([["f", sBits]])
    assert type(fDecoded) is float
    assert struct.pack(">d", fDecoded).hex() == sBits


@pytest.mark.parametrize("listTokens", [
    [["i", True, [0]]], [["i", False, []]], [["i", False, [0, 0]]],
    [["i", False, [True]]], [["i", False, [1_000_000_000]]],
    [["s", [1_114_112]]], [["s", [True]]], [["a", True]],
    [["a", 1]], [["n"], ["n"]], [["o", 1], ["i", False, [1]], ["n"]],
    [["f", "7FF8000000000001"]], [["f", "nan"]], [["unknown"]],
])
def testMalformedWireCannotBecomeAnAcceptedValue(listTokens):
    with pytest.raises(journalRustBridge.OperationJournalBackendError):
        journalRustBridge.fjsonDecodeValue(listTokens)


def testSharedSemanticReaderAcceptsIgnoredWideValuesWithoutCoercion():
    dictPayload = {
        "iSchemaVersion": 1,
        "sContainerName": {"z": -0.0, "a": [True, 2 ** 100, "\ud800\udc00"]},
        "dictOperations": {},
    }
    sDisposition, listValues = journalRustBridge.ftCallBackend(
        "classify", [dictPayload])
    assert sDisposition == "classify"
    assert listValues == ["valid", {}, ""]


def testSemanticFailureIsNotABackendProtocolFailure():
    sDisposition, listValues = journalRustBridge.ftCallBackend(
        "classify", [{"iSchemaVersion": True, "dictOperations": {}}])
    assert sDisposition == "classify"
    assert listValues == ["malformed", {}, "journal has no integer iSchemaVersion"]


class UnsupportedNoteTrap:
    """The profile check must reject this object without running hooks."""

    def __bool__(self):
        raise AssertionError("the unsupported note truthiness hook ran")

    def __len__(self):
        raise AssertionError("the unsupported note length hook ran")

    def __str__(self):
        raise AssertionError("the unsupported note string hook ran")

    def __repr__(self):
        raise AssertionError("the unsupported note representation hook ran")


class UnsupportedStringNote(str):
    def __bool__(self):
        raise AssertionError("the string subclass truthiness hook ran")

    def __getitem__(self, jsonIndex):
        raise AssertionError("the string subclass slicing hook ran")


class UnsupportedListNote(list):
    def __bool__(self):
        raise AssertionError("the list subclass truthiness hook ran")

    def __len__(self):
        raise AssertionError("the list subclass length hook ran")


@pytest.mark.parametrize("jsonNote", [
    UnsupportedNoteTrap(), UnsupportedStringNote("value"),
    UnsupportedStringNote(""), UnsupportedListNote(),
], ids=["higher-object", "truthy-string-subclass", "empty-string-subclass",
        "empty-list-subclass"])
def testUnsupportedNotesRefuseWithoutInvokingPythonHooks(jsonNote, pathJournalRoot):
    dictCase = {"sFixture": "two-distinct-records"}
    pathJournal = pathlib.Path(operationJournal.fsJournalPathFor("container-literal"))
    baBefore = _fbaInitialJournal(dictCase)
    pathJournal.write_bytes(baBefore)
    with pytest.raises(journalRustBridge.OperationJournalBackendInputError) as errorCaught:
        operationJournal.fnMarkOperationNeedsReconciliation(
            "container-literal", "alpha-operation", jsonNote)
    assert str(errorCaught.value) == (
        "The operation journal input is outside the supported native bridge "
        "domain; this journal step was not committed.")
    assert pathJournal.read_bytes() == baBefore


def testMissingTargetStillWinsBeforeUnsupportedNoteProfile(pathJournalRoot):
    pathJournal = pathlib.Path(operationJournal.fsJournalPathFor("container-literal"))
    baBefore = _fbaInitialJournal({"sFixture": "two-distinct-records"})
    pathJournal.write_bytes(baBefore)
    with pytest.raises(operationJournal.OperationJournalRecordError) as errorCaught:
        operationJournal.fnMarkOperationNeedsReconciliation(
            "container-literal", "missing-operation", UnsupportedNoteTrap())
    assert str(errorCaught.value) == (
        "No journal record 'missing-operation' exists for container "
        "'container-literal'")
    assert pathJournal.read_bytes() == baBefore


@pytest.mark.parametrize("jsonNote", [None, False, 0, 0.0, -0.0, "", [], {}])
def testExactBuiltinFalseyNotesPreserveThePriorNote(jsonNote, pathJournalRoot):
    pathJournal = pathlib.Path(operationJournal.fsJournalPathFor("container-literal"))
    pathJournal.write_bytes(_fbaInitialJournal({"sFixture": "two-distinct-records"}))
    operationJournal.fnMarkOperationNeedsReconciliation(
        "container-literal", "alpha-operation", jsonNote)
    assert pathJournal.read_bytes() == DICT_DECISIONS[
        "dictExpectedStoredUtf8Literals"]["poison-preserve-note"].encode()


def testDeepIgnoredDataAndErrorCleanupUseTheActualHelper(tmp_path):
    """Deep reads work; duplicate-key replacement remains Python lexical work."""
    sProgram = r'''
import json, sys
from vaibify.config import journalRustBridge
sys.setrecursionlimit(10000)
sDeep = '[' * 2048 + 'null' + ']' * 2048
sBase = '{"iSchemaVersion":1,"sContainerName":' + sDeep + ',"dictOperations":{}}'
dictPayload = json.loads(sBase)
assert journalRustBridge.ftCallBackend('classify', [dictPayload]) == ('classify', ['valid', {}, ''])
sDuplicate = '{"iSchemaVersion":1,"sContainerName":' + sDeep + ',"sContainerName":"replacement","dictOperations":{}}'
assert journalRustBridge.ftCallBackend('classify', [json.loads(sDuplicate)]) == ('classify', ['valid', {}, ''])
sBad = '{"iSchemaVersion":1,"unknown":' + sDeep + ',"dictOperations":{}}'
assert journalRustBridge.ftCallBackend('classify', [json.loads(sBad)]) == ('classify', ['malformed', {}, 'journal carries non-allowlisted keys'])
print(json.dumps({'iRecursionLimit':sys.getrecursionlimit(),'iDeepContainers':2048,'iCases':3,'bPassed':True},sort_keys=True))
'''
    resultChild = subprocess.run(
        [sys.executable, "-c", sProgram], cwd=tmp_path,
        capture_output=True, text=True, timeout=210, check=False)
    assert resultChild.returncode == 0, resultChild.stderr
    assert json.loads(resultChild.stdout) == {
        "iRecursionLimit": 10000, "iDeepContainers": 2048,
        "iCases": 3, "bPassed": True,
    }


def _flistEncodeIndependentResponseLiteral(jsonValue):
    """Only small explicit response fixtures; no production codec is reused."""
    if jsonValue is None:
        return [["n"]]
    if type(jsonValue) is bool:
        return [["b", jsonValue]]
    if type(jsonValue) is int:
        assert 0 <= jsonValue < 1_000_000_000
        return [["i", False, [jsonValue]]]
    if type(jsonValue) is str:
        return [["s", [ord(sCharacter) for sCharacter in jsonValue]]]
    if type(jsonValue) is list:
        return [["a", len(jsonValue)]] + [listToken for jsonChild in jsonValue
            for listToken in _flistEncodeIndependentResponseLiteral(jsonChild)]
    assert type(jsonValue) is dict
    return [["o", len(jsonValue)]] + [listToken for sKey, jsonChild in jsonValue.items()
        for jsonPart in (sKey, jsonChild)
        for listToken in _flistEncodeIndependentResponseLiteral(jsonPart)]


@pytest.mark.parametrize("sDisposition,sCorruption", [
    (sDisposition, sCorruption)
    for sDisposition in ("classify", "write")
    for sCorruption in ("integer-record", "list-record", "missing-kind", "extra-record-field", "wrong-string-type", "bool-integer-field")
])
def testMalformedCompleteResponseCannotBecomeAValidOutcomeOrStore(
    sDisposition, sCorruption, pathJournalRoot, monkeypatch,
):
    """Transport injection checks the response boundary, not a native mutant."""
    pathJournal = pathlib.Path(operationJournal.fsJournalPathFor("container-literal"))
    baBefore = _fbaInitialJournal({"sFixture": "two-distinct-records"})
    pathJournal.write_bytes(baBefore)
    dictPayload = json.loads(baBefore)
    if sCorruption == "integer-record":
        dictPayload["dictOperations"]["alpha-operation"] = 17
    elif sCorruption == "list-record":
        dictPayload["dictOperations"]["alpha-operation"] = []
    elif sCorruption == "missing-kind":
        del dictPayload["dictOperations"]["alpha-operation"]["sKind"]
    elif sCorruption == "wrong-string-type":
        dictPayload["dictOperations"]["alpha-operation"]["sTarget"] = 17
    elif sCorruption == "bool-integer-field":
        dictPayload["dictOperations"]["alpha-operation"]["iOwnerGeneration"] = True
    else:
        dictPayload["dictOperations"]["alpha-operation"]["sUnrecognized"] = "forbidden"
    fnExchange = journalRustBridge._fbaExchangeFrames
    listInjected = []

    def fbaInjectResponse(dictBackend, baRequest):
        dictRequest = json.loads(baRequest)
        if dictRequest["sOperation"] == "classify" and sDisposition == "write":
            return fnExchange(dictBackend, baRequest)
        listInjected.append(dictRequest["sOperation"])
        listValues = ["valid", dictPayload["dictOperations"], ""] if sDisposition == "classify" else [dictPayload]
        dictReply = {"iProtocolVersion": 1, "sRequestSha256": dictRequest["sRequestSha256"],
            "sDisposition": sDisposition,
            "listValues": [_flistEncodeIndependentResponseLiteral(jsonValue) for jsonValue in listValues]}
        return (json.dumps(dictReply, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")

    monkeypatch.setattr(journalRustBridge, "_fbaExchangeFrames", fbaInjectResponse)
    with pytest.raises(journalRustBridge.OperationJournalBackendError) as errorCaught:
        operationJournal.fnRequestOperationCancel("container-literal", "alpha-operation")
    assert type(errorCaught.value) is journalRustBridge.OperationJournalBackendError
    assert str(errorCaught.value) == (
        "The operation journal backend returned an invalid or incomplete "
        "response; this journal step was not committed.")
    assert listInjected == (["classify"] if sDisposition == "classify" else ["cancel"])
    assert pathJournal.read_bytes() == baBefore


@pytest.mark.falsification
def testBadClassifyRecordIsRejectedBeforeJournalDecision(pathJournalRoot, monkeypatch):
    """Kills: bypassing the complete classify-response record ABI guard.

    Independent oracle: the closed response contract forbids integer records.
    The injected canonical response has the correct request digest.
    """
    testMalformedCompleteResponseCannotBecomeAValidOutcomeOrStore(
        "classify", "integer-record", pathJournalRoot, monkeypatch)


@pytest.mark.falsification
def testBadWriteRecordIsRejectedBeforePythonStore(pathJournalRoot, monkeypatch):
    """Kills: bypassing the complete write-response record ABI guard.

    Independent oracle: source schema permits only the closed typed fields;
    the real installed classifier still processes the original input.
    """
    testMalformedCompleteResponseCannotBecomeAValidOutcomeOrStore(
        "write", "extra-record-field", pathJournalRoot, monkeypatch)
