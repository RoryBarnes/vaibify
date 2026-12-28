"""Independent public-file and lossless-wire contract for the Rust journal.

Literal decision and byte expectations were frozen before implementation.
The semantic cases require the real selected backend, without a Python
semantic fallback. Separate transport-lifetime controls use owned Python
children; they do not establish native semantics or installed identity.
"""

import copy
import fcntl
import hashlib
import json
import os
import pathlib
import selectors
import signal
import struct
import subprocess
import sys
import types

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
            sExpectedMessage = dictExpected["sMessage"]
            if dictCase["sId"] == "unhashable-target-before-note-type":
                with pytest.raises(TypeError) as errorPython:
                    {}.get(dictCase["jsonOperationId"])
                sExpectedMessage = str(errorPython.value)
            with pytest.raises(dictErrors[dictExpected["sError"]]) as errorCaught:
                _fnInvokeDecision(dictCase, jsonNote)
            assert str(errorCaught.value) == sExpectedMessage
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


@pytest.mark.falsification
@pytest.mark.parametrize("jsonNote", [None, False, 0, 0.0, -0.0, "", [], {}])
def testExactBuiltinFalseyNotesPreserveThePriorNote(jsonNote, pathJournalRoot):
    """Kills: overwriting a prior note when the native new note is empty."""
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


@pytest.mark.falsification
def testNativeHolderConflictRefusesBeforeAnyPartialFileUpdate(pathJournalRoot):
    """Kills: removing the native holder-conflict refusal.

    The independently frozen late-conflict case requires exact prior bytes.
    """
    dictCase = next(dictCase for dictCase in DICT_DECISIONS["listCases"]
        if dictCase["sId"] == "amend-late-conflict-no-partial-update")
    testPublicDecisionMatchesIndependentLiteralBytes(dictCase, pathJournalRoot)


@pytest.mark.falsification
def testNativeCancelRefusesAnAlreadyCancelledRecord(pathJournalRoot):
    """Kills: removing only the native cancel IN_FLIGHT requirement."""
    dictCase = next(dictCase for dictCase in DICT_DECISIONS["listCases"]
        if dictCase["sId"] == "cancel-second-refuses")
    testPublicDecisionMatchesIndependentLiteralBytes(dictCase, pathJournalRoot)


@pytest.mark.falsification
def testNativeSettleRefusesThePoisonedRecordWithoutWriting(pathJournalRoot):
    """Kills: removing the native ordinary-settlement poison refusal."""
    dictCase = next(dictCase for dictCase in DICT_DECISIONS["listCases"]
        if dictCase["sId"] == "settle-poison-refuses")
    testPublicDecisionMatchesIndependentLiteralBytes(dictCase, pathJournalRoot)


@pytest.mark.falsification
def testNativeTransportRetainsTheFrozenLoneSurrogateNote(pathJournalRoot):
    """Kills: replacing the transported high surrogate with U+FFFD.

    The frozen direct note ends at codepoint D83D after its 512-item slice.
    """
    dictCase = next(dictCase for dictCase in DICT_DECISIONS["listCases"]
        if dictCase["sId"] == "poison-adjacent-surrogate-prefix")
    testPublicDecisionMatchesIndependentLiteralBytes(dictCase, pathJournalRoot)


@pytest.mark.falsification
def testNativePublicReaderKeepsNewerVersionAheadOfBodyShape(pathJournalRoot):
    """Kills: bypassing the native newer-schema refusal before body checks."""
    pathJournal = pathlib.Path(operationJournal.fsJournalPathFor("container-literal"))
    baBefore = b'{"iSchemaVersion":2,"foreign":true}'
    pathJournal.write_bytes(baBefore)
    assert operationJournal.fdictReadJournalOutcome("container-literal") == {
        "sReadState": "requiresUpgrade", "dictOperations": {},
        "sDetail": "journal schema version 2 is newer than this build "
            "understands (1); upgrade vaibify before reconciling this container",
    }
    assert pathJournal.read_bytes() == baBefore


def _fbaBuildIndependentNativeRequest(sOperation, listWireValues, sClaimedDigest=None):
    """Encode the fixed public wire grammar without the production codec."""
    dictBody = {"iProtocolVersion": 1, "sOperation": sOperation,
        "listValues": listWireValues}
    baBody = (json.dumps(dictBody, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")
    sDigest = hashlib.sha256(baBody).hexdigest()
    dictRequest = dict(dictBody, sRequestSha256=(
        sDigest if sClaimedDigest is None else sClaimedDigest))
    return (json.dumps(dictRequest, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def _ftExerciseNativeDecodedPreservation():
    """Use the actual owned helper with an independent flat-token fixture.

    Raw helper input preserves ignored headers; public journal mutations
    separately normalize that header to their caller's container name.
    """
    dictOperations = DICT_DECISIONS["dictFixtures"]["two-distinct-records"]["dictOperations"]
    listHeader = [["a", 1] for _ in range(2048)] + [
        ["o", 2], ["s", [122]], ["f", "8000000000000000"],
        ["s", [97]], ["a", 3], ["f", "7ff8000000000001"],
        ["i", False, [709_551_616, 446_744_073, 18]],
        ["s", [55357, 56832, 128512, 57343]],
    ]
    listPayload = [["o", 3], ["s", [ord(sCharacter) for sCharacter in "iSchemaVersion"]],
        ["i", False, [1]], ["s", [ord(sCharacter) for sCharacter in "sContainerName"]]]
    listPayload += listHeader + [["s", [ord(sCharacter) for sCharacter in "dictOperations"]]]
    listPayload += _flistEncodeIndependentResponseLiteral(dictOperations)
    listExpected = copy.deepcopy(listPayload)
    listOldState = ["s", [ord(sCharacter) for sCharacter in "IN_FLIGHT"]]
    assert listExpected.count(listOldState) == 1
    listExpected[listExpected.index(listOldState)] = [
        "s", [ord(sCharacter) for sCharacter in "CANCEL_REQUESTED"]]
    baRequest = _fbaBuildIndependentNativeRequest("cancel", [
        listPayload, _flistEncodeIndependentResponseLiteral("alpha-operation")])
    baReply = journalRustBridge._fbaExchangeFrames(
        journalRustBridge.fdictDescribeInstalledBackend(), baRequest)
    dictReply = json.loads(baReply)
    assert set(dictReply) == {"iProtocolVersion", "sRequestSha256", "sDisposition", "listValues"}
    assert type(dictReply["iProtocolVersion"]) is int and dictReply["iProtocolVersion"] == 1
    assert dictReply["sRequestSha256"] == json.loads(baRequest)["sRequestSha256"]
    assert dictReply["sDisposition"] == "write"
    return dictReply["listValues"], [listExpected]


@pytest.mark.falsification
def testNativeDecisionPreservesDeepIgnoredHeaderAndSiblingValues():
    """Kills: replacing the cloned decoded header with null.

    Real helper output must retain the literal bits, wide integer,
    codepoints, depth, sibling fields and every unselected field.
    """
    listActual, listExpected = _ftExerciseNativeDecodedPreservation()
    assert listActual == listExpected


@pytest.mark.falsification
def testNativeDecisionPreservesDecodedObjectFieldOrder():
    """Kills: reversing decoded object entries during the actual clone.

    Exact wire arrays compare order without Python dictionary equality
    or the public file writer's deliberate sorted-key serialization.
    """
    listActual, listExpected = _ftExerciseNativeDecodedPreservation()
    assert listActual == listExpected


@pytest.mark.falsification
def testNativeWireRefusesAnOverBudgetIgnoredString():
    """Kills: omitting the native decoder's aggregate codepoint charge.

    Raw framing intentionally bypasses Python's earlier budget check;
    the installed native receiver must enforce its own fixed profile.
    """
    listPayload = [["o", 3], ["s", [ord(sCharacter) for sCharacter in "iSchemaVersion"]],
        ["i", False, [1]], ["s", [ord(sCharacter) for sCharacter in "sContainerName"]],
        ["s", [0] * 1_048_577],
        ["s", [ord(sCharacter) for sCharacter in "dictOperations"]], ["o", 0]]
    baRequest = _fbaBuildIndependentNativeRequest("classify", [listPayload])
    assert len(baRequest) < 16 * 1024 * 1024
    dictBackend = journalRustBridge.fdictDescribeInstalledBackend()
    with pytest.raises(journalRustBridge.OperationJournalBackendError) as errorCaught:
        journalRustBridge._fbaExchangeFrames(dictBackend, baRequest)
    assert str(errorCaught.value) == (
        "The operation journal backend returned an invalid or incomplete "
        "response; this journal step was not committed.")


@pytest.mark.falsification
def testNativeWireAuthenticatesTheClaimedRequestDigest():
    """Kills: bypassing the native recomputed-body digest comparison."""
    listPayload = _flistEncodeIndependentResponseLiteral({
        "iSchemaVersion": 1, "dictOperations": {}})
    baRequest = _fbaBuildIndependentNativeRequest("classify", [listPayload], "0" * 64)
    dictBackend = journalRustBridge.fdictDescribeInstalledBackend()
    with pytest.raises(journalRustBridge.OperationJournalBackendError) as errorCaught:
        journalRustBridge._fbaExchangeFrames(dictBackend, baRequest)
    assert str(errorCaught.value) == (
        "The operation journal backend returned an invalid or incomplete "
        "response; this journal step was not committed.")


@pytest.mark.falsification
def testDuplicateProtocolKeysAreRejectedByTheActualJsonCallback():
    """Kills: allowing a repeated key through the protocol object-pairs callback.

    Canonical framing also rejects duplicated text. The real JSON callback
    assertion isolates this guard's own refusal rather than borrowing that
    independent protection. This is parser evidence, not native transport I/O.
    """
    baDuplicate = b'{"sOperation":"classify","sOperation":"settle"}'
    with pytest.raises(journalRustBridge.OperationJournalBackendError):
        journalRustBridge._fdictParseFrame(baDuplicate)
    with pytest.raises(ValueError, match="duplicate protocol key"):
        json.loads(baDuplicate, object_pairs_hook=journalRustBridge._fdictRejectDuplicateKeys)
    assert json.loads(b'{"sOperation":"classify","sProtocol":"journal-v1"}',
        object_pairs_hook=journalRustBridge._fdictRejectDuplicateKeys) == {
            "sOperation": "classify", "sProtocol": "journal-v1"}


@pytest.mark.falsification
def testAFrameIsRefusedForItsNestingAndItsNumbersBeforeItIsParsed():
    """Kills: a frame nested deeper than eight levels reaches the parser.

    What stands inside a text counts for nothing. The check is called alone,
    because the parser and the canonical form would refuse some of these too.
    """
    sText = "\\\"[[[[[[[[[" + "1" * 12 + "-1.5e3\\\\"
    for sFrame in ("[" * 8 + "123456789" + "]" * 8, '{"a":"' + sText + '"}', "", "true", '12345"6"78901', '1"e"'):
        journalRustBridge._fnRequireWireBounds(sFrame.encode())
    for sFrame in ("[" * 9 + "]" * 9, "[", "]", "][", "1234567890", "-1", "1.5", "1e3", "1E3", '"a', '"a\\\"', '"a\\'):
        with pytest.raises(journalRustBridge.OperationJournalBackendError):
            journalRustBridge._fnRequireWireBounds(sFrame.encode())


@pytest.fixture(name="dictEofExchange")
def fiterCreateEofExchange(tmp_path, monkeypatch, pathJournalRoot, bReleaseAtEof):
    """Own real pipe/child controls; these are not native semantic fixtures."""
    pathReady = tmp_path / "reply-ready"
    pathRelease = tmp_path / "release-child"
    pathHelper = tmp_path / "eofHelper.py"
    sProgram = r'''
import hashlib
import json
import os
import pathlib
import sys
import time

pathReady = pathlib.Path(__READY_PATH__)
pathRelease = pathlib.Path(__RELEASE_PATH__)
dictProfile = {"iProtocolVersion": 1, "sExecutableKind": "vaibify-journal",
    "sProfile": "lossless-journal-v1"}
sys.stdout.write(json.dumps(dictProfile, sort_keys=True, separators=(",", ":")) + "\n")
sys.stdout.flush()
dictRequest = json.loads(sys.stdin.buffer.read())
sDigest = dictRequest.pop("sRequestSha256")
baBody = (json.dumps(dictRequest, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")
if hashlib.sha256(baBody).hexdigest() != sDigest or dictRequest["sOperation"] != "classify":
    raise RuntimeError("Controlled helper received an invalid associated request")
dictReply = {"iProtocolVersion": 1, "sRequestSha256": sDigest,
    "sDisposition": "classify", "listValues": [
        [["s", [118, 97, 108, 105, 100]]], [["o", 0]], [["s", []]]],
}
sys.stdout.write(json.dumps(dictReply, sort_keys=True, separators=(",", ":")) + "\n")
sys.stdout.flush()
pathReady.write_text("reply-complete\n")
os.close(1)
os.close(2)
fDeadline = time.monotonic() + 20
while not pathRelease.exists():
    if time.monotonic() >= fDeadline:
        os._exit(9)
    time.sleep(0.001)
os._exit(0)
'''
    pathHelper.write_text(sProgram.replace(
        "__READY_PATH__", repr(str(pathReady))).replace(
        "__RELEASE_PATH__", repr(str(pathRelease))))
    pathJournal = pathlib.Path(operationJournal.fsJournalPathFor("container-literal"))
    baBefore = _fbaInitialJournal({"sFixture": "two-distinct-records"})
    pathJournal.write_bytes(baBefore)
    dictControl = {"listChildren": [], "listWaitCalls": [],
        "listEmptySelectCalls": [], "errorObserved": None,
        "pathJournal": pathJournal, "baJournalBefore": baBefore}
    listOwnedChildren = []

    def fprocessLaunch(listArguments, **kwargs):
        processChild = subprocess.Popen([sys.executable, *listArguments], **kwargs)
        fiWait = processChild.wait
        listOwnedChildren.append((processChild, fiWait))
        dictControl["listChildren"].append(processChild)

        def fiObserveWait(*args, **kwargs):
            dictPipeEof = {}
            for sStream in ("stdout", "stderr"):
                filePipe = getattr(processChild, sStream)
                if filePipe.closed:
                    dictPipeEof[sStream] = None
                else:
                    try:
                        dictPipeEof[sStream] = os.read(filePipe.fileno(), 1) == b""
                    except BlockingIOError:
                        dictPipeEof[sStream] = False
            fTimeout = kwargs.get("timeout", args[0] if args else None)
            dictControl["listWaitCalls"].append({"fTimeout": fTimeout,
                "dictPipeEof": dictPipeEof,
                "bInputClosed": processChild.stdin.closed,
                "bReady": pathReady.exists()})
            if (bReleaseAtEof and processChild.stdin.closed and pathReady.exists()
                    and dictPipeEof == {"stdout": True, "stderr": True}):
                pathRelease.touch()
            return fiWait(*args, **kwargs)

        monkeypatch.setattr(processChild, "wait", fiObserveWait)
        return processChild

    def fselectorCreateObservedSelector():
        selectorObserved = selectors.DefaultSelector()
        fflistSelect = selectorObserved.select

        def flistObserveReady(fTimeout=None):
            if not selectorObserved.get_map():
                processChild = dictControl["listChildren"][-1]
                dictControl["listEmptySelectCalls"].append({
                    "bInputClosed": processChild.stdin.closed,
                    "bReady": pathReady.exists()})
                if bReleaseAtEof and processChild.stdin.closed and pathReady.exists():
                    pathRelease.touch()
            return fflistSelect(fTimeout)

        monkeypatch.setattr(selectorObserved, "select", flistObserveReady)
        return selectorObserved

    try:
        processSibling = subprocess.Popen(
            [sys.executable, "-c", "import sys; sys.stdin.buffer.read()"],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, close_fds=True)
        listOwnedChildren.append((processSibling, processSibling.wait))
        dictControl["processSibling"] = processSibling
        monkeypatch.setattr(journalRustBridge, "subprocess", types.SimpleNamespace(
            Popen=fprocessLaunch, PIPE=subprocess.PIPE, TimeoutExpired=subprocess.TimeoutExpired))
        monkeypatch.setattr(journalRustBridge, "selectors", types.SimpleNamespace(
            DefaultSelector=fselectorCreateObservedSelector,
            EVENT_READ=selectors.EVENT_READ, EVENT_WRITE=selectors.EVENT_WRITE))
        monkeypatch.setattr(journalRustBridge, "fdictDescribeInstalledBackend", lambda: {
            "sExecutablePath": str(pathHelper), "sDistributionRoot": str(tmp_path)})
        monkeypatch.setattr(journalRustBridge, "_F_CALL_TIMEOUT_SECONDS", 5.0)
        try:
            if bReleaseAtEof:
                dictControl["tResult"] = journalRustBridge.ftCallBackend(
                    "classify", [{"iSchemaVersion": 1, "dictOperations": {}}])
            else:
                operationJournal.fdictReadJournalOutcome("container-literal")
        except Exception as errorCaught:
            dictControl["errorObserved"] = errorCaught
        if len(dictControl["listChildren"]) != 1 or not pathReady.exists():
            raise RuntimeError("EOF control did not complete its owned helper setup")
        processChild = dictControl["listChildren"][0]
        if (pathReady.read_text() != "reply-complete\n" or processChild.returncode is None
                or not all(filePipe.closed for filePipe in (
                    processChild.stdin, processChild.stdout, processChild.stderr))
                or processSibling.poll() is not None or pathJournal.read_bytes() != baBefore):
            raise RuntimeError("EOF control did not preserve child, pipe, sibling and journal facts")
        if bReleaseAtEof:
            if dictControl["errorObserved"] is not None or dictControl.get("tResult") != ("classify", ["valid", {}, ""]):
                raise RuntimeError("EOF control did not complete normal associated protocol and reap")
        elif (processChild.returncode != -signal.SIGKILL
                or not dictControl["listWaitCalls"]
                or dictControl["listWaitCalls"][0]["dictPipeEof"] != {"stdout": True, "stderr": True}
                or not dictControl["listWaitCalls"][0]["bInputClosed"]):
            raise RuntimeError("Timeout control did not reach the actual post-EOF child wait")
        yield dictControl
    finally:
        pathRelease.touch()
        for processChild, fiWait in listOwnedChildren:
            if processChild.poll() is None:
                processChild.kill()
            for filePipe in (processChild.stdin, processChild.stdout, processChild.stderr):
                if filePipe is not None:
                    filePipe.close()
            fiWait(timeout=5.0)


@pytest.mark.falsification
@pytest.mark.parametrize("bReleaseAtEof", [True], ids=["released"])
def testPostEofChildWaitAvoidsEmptyDescriptorPolling(dictEofExchange, bReleaseAtEof):
    """Kills: leaving the child exit tail on empty descriptor polling.

    The real child closes both outputs and remains alive until an observer
    releases it. Both routes complete normal protocol/reap in fixture setup;
    this call assertion distinguishes the route without a timing budget.
    """
    assert not dictEofExchange["listEmptySelectCalls"]
    assert dictEofExchange["listWaitCalls"]
    dictWait = dictEofExchange["listWaitCalls"][0]
    assert dictWait["dictPipeEof"] == {"stdout": True, "stderr": True}
    assert dictWait["bInputClosed"] and 0 < dictWait["fTimeout"] <= 5.0


@pytest.mark.falsification
@pytest.mark.parametrize("bReleaseAtEof", [False], ids=["held"])
def testPostEofChildTimeoutRetainsTheTypedFailure(dictEofExchange, bReleaseAtEof):
    """Kills: leaking the child wait timeout instead of the backend deadline error.

    Real setup observes EOF, killed/reaped child, closed pipes, unchanged
    journal and live independent sibling. Only the captured error's public
    type/message/cause are judged here; setup failure is never a kill.
    """
    errorObserved = dictEofExchange["errorObserved"]
    assert type(errorObserved) is journalRustBridge.OperationJournalBackendError
    assert str(errorObserved) == (
        "The operation journal backend did not finish within its bounded "
        "deadline; this journal step was not committed.")
    assert isinstance(errorObserved.__cause__, TimeoutError)


@pytest.fixture(name="dictHighDescriptorExchange")
def fiterCreateHighDescriptorExchange(tmp_path, monkeypatch, pathJournalRoot):
    """Drive the actual selected backend with a real parent pipe above1023."""
    pathJournal = pathlib.Path(operationJournal.fsJournalPathFor("high-descriptor"))
    baBefore = b'{"iSchemaVersion":1,"dictOperations":{}}\n'
    pathJournal.write_bytes(baBefore)
    dictControl = {"listChildren": [], "listHighDescriptors": [], "errorObserved": None}
    processSibling = subprocess.Popen(
        [sys.executable, "-c", "import sys; sys.stdin.buffer.read()"],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        close_fds=True)

    def fprocessLaunch(listArguments, **kwargs):
        processChild = subprocess.Popen(listArguments, **kwargs)
        dictControl["listChildren"].append(processChild)
        iHighDescriptor = fcntl.fcntl(processChild.stdout.fileno(), fcntl.F_DUPFD_CLOEXEC, 1024)
        fileOriginalPipe = processChild.stdout
        try:
            processChild.stdout = os.fdopen(iHighDescriptor, "rb", buffering=0)
        except BaseException:
            os.close(iHighDescriptor)
            raise
        fileOriginalPipe.close()
        dictControl["listHighDescriptors"].append(iHighDescriptor)
        return processChild

    try:
        monkeypatch.setattr(journalRustBridge, "subprocess", types.SimpleNamespace(
            Popen=fprocessLaunch, PIPE=subprocess.PIPE, TimeoutExpired=subprocess.TimeoutExpired))
        try:
            dictControl["tResult"] = journalRustBridge.ftCallBackend(
                "classify", [{"iSchemaVersion": 1, "dictOperations": {}}])
        except Exception as errorCaught:
            dictControl["errorObserved"] = errorCaught
        if len(dictControl["listChildren"]) != 1 or not dictControl["listHighDescriptors"]:
            raise RuntimeError("High-descriptor control did not reach its real pipe boundary")
        processChild = dictControl["listChildren"][0]
        if (processChild.returncode is None or not all(filePipe.closed for filePipe in (
                processChild.stdin, processChild.stdout, processChild.stderr))
                or processSibling.poll() is not None or pathJournal.read_bytes() != baBefore):
            raise RuntimeError("High-descriptor control did not preserve cleanup, sibling and journal facts")
        dictControl["iReturnCode"] = processChild.returncode
        yield dictControl
    finally:
        for processChild in [*dictControl["listChildren"], processSibling]:
            if processChild.poll() is None:
                processChild.kill()
            for filePipe in (processChild.stdin, processChild.stdout, processChild.stderr):
                if filePipe is not None:
                    filePipe.close()
            processChild.wait(timeout=5.0)


@pytest.mark.falsification
def testNativeBackendAcceptsHighPipeDescriptor(dictHighDescriptorExchange):
    """Kills: restoring select.select's descriptor ceiling on the real pipe.

    Fixture setup owns the real high FD, child cleanup, independent sibling
    and unchanged journal. Only normal associated backend success is judged
    here. No descriptor limit is raised and a setup failure is not a kill.
    """
    assert dictHighDescriptorExchange["listHighDescriptors"][0] >= 1024
    assert dictHighDescriptorExchange["errorObserved"] is None
    assert dictHighDescriptorExchange["tResult"] == ("classify", ["valid", {}, ""])
    assert dictHighDescriptorExchange["iReturnCode"] == 0
