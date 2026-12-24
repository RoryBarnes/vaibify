"""Independent serialization oracles and real owned reference boundaries.

Native supplies DICT_REFERENCE_CONTEXT from its verified reference manifest.
CI uses its actual checkout. Every reference import occurs in a fresh child;
neither context substitutes implementation behavior. Guard-kill proposals are
kept separately until actual admitted execution confirms their sensitivity.
"""

import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest

from tools import backendAcceptance


DICT_REFERENCE_CONTEXT = None
S_OPERATION_ID = "0000000000000000000000000000000a"
DICT_CONTROLLED_OUTCOME = {
    "sOperationId": S_OPERATION_ID, "sClockIso": "2000-01-01T00:00:00+00:00",
}
S_EXPECTED_PERSISTED = '''{
  "dictOperations": {
    "0000000000000000000000000000000a": {
      "sKind": "helper",
      "sPreparedIso": "2000-01-01T00:00:00+00:00",
      "sState": "PREPARED",
      "sTarget": "owned-effect"
    }
  },
  "iSchemaVersion": 1,
  "sContainerName": "fixture-name"
}'''
S_CHILD_DRIVER = '''
import json
import os
from pathlib import Path
import sys
import types

dictRequest = json.loads(sys.stdin.read())
os.environ["HOME"] = str(Path(dictRequest["sOwnedRoot"]) / "home")
moduleRunner = types.ModuleType("backendAcceptanceChild")
moduleRunner.__file__ = sys.argv[1]
exec(compile(Path(sys.argv[1]).read_bytes(), sys.argv[1], "exec"), moduleRunner.__dict__)
print(json.dumps(moduleRunner.fdictRunAcceptance(**dictRequest), ensure_ascii=True, allow_nan=False))
'''


@pytest.fixture(name="dictReferenceContext")
def fdictCreateReferenceContext():
    if DICT_REFERENCE_CONTEXT is not None:
        return DICT_REFERENCE_CONTEXT
    pathRoot = Path(__file__).resolve().parents[1]
    assert (pathRoot / "vaibify").is_dir(), "flat tests require explicit reference context"
    dictPins = {}
    for pathSource in sorted((pathRoot / "vaibify").rglob("*.py")):
        baSource = pathSource.read_bytes()
        dictPins[pathSource.relative_to(pathRoot).as_posix()] = {
            "iBytes": len(baSource), "sSha256": hashlib.sha256(baSource).hexdigest(),
        }
    return {"sReferenceRoot": str(pathRoot), "dictSourcePins": dictPins}


def _fdictBuildCase(sCaseId, sOperation, dictInput, sDisposition="SUPPORTED_SEMANTICS"):
    dictCase = {
        "sCaseId": sCaseId, "sOperation": sOperation, "dictInput": dictInput,
        "sOracleId": sCaseId, "sDisposition": sDisposition,
        "sDialect": "strict-authority" if sOperation == "authority-decode" else "python-application",
    }
    if sOperation == "journal-persist":
        dictCase["sControlledOutcomeId"] = "fixed-clock-and-id"
    return dictCase


def _fdictBuildOracle(dictExpected, sPhase="decode"):
    return {"listChecks": [
        {"sKey": sKey, "sPhase": sPhase, "jsonExpected": jsonExpected}
        for sKey, jsonExpected in dictExpected.items()
    ]}


def _fdictRunCases(tmp_path, dictReferenceContext, listCases, dictOracles):
    pathOwned = tmp_path / "owned"
    pathOwned.mkdir(mode=0o700)
    (pathOwned / "home").mkdir(mode=0o700)
    dictRequest = {
        "dictCases": {"listCases": listCases},
        "dictOracles": {"dictOracles": dictOracles},
        "dictControlledOutcomes": {"dictOutcomes": {"fixed-clock-and-id": DICT_CONTROLLED_OUTCOME}},
        "sOwnedRoot": str(pathOwned), **dictReferenceContext,
    }
    processResult = subprocess.run(
        [sys.executable, "-B", "-s", "-c", S_CHILD_DRIVER, str(Path(backendAcceptance.__file__).resolve())],
        input=json.dumps(dictRequest), capture_output=True, text=True,
        encoding="utf-8", timeout=120,
    )
    assert processResult.returncode == 0, processResult.stderr
    return json.loads(processResult.stdout)


def _fdictBuildPreparedRecord(**dictFields):
    return {
        "sState": "PREPARED", "sKind": "helper", "sTarget": "target-name",
        "sPreparedIso": "2000-01-01T00:00:00+00:00", **dictFields,
    }


def testAuthorityRejectsNestedDuplicatesAndNonfiniteNumbers():
    assert backendAcceptance.fdictDecodeAuthority(b'{"a":1,"a":2}') == {
        "sReadState": "malformed", "sDetail": "authority JSON contains a duplicate key",
    }
    assert backendAcceptance.fdictDecodeAuthority(b'{"a":{"b":1,"b":2}}')["sReadState"] == "malformed"
    assert backendAcceptance.fdictDecodeAuthority(b'{"a":NaN}')["sReadState"] == "malformed"
    assert backendAcceptance.fdictDecodeAuthority(b'false') == {"sReadState": "valid", "jsonValue": False}


def testComparisonDistinguishesMissingNullBooleanIntegerAndFloat():
    dictCase = _fdictBuildCase("types", "authority-decode", {})
    for jsonActual in (False, 0, 1.0, None):
        dictResult = backendAcceptance.fdictCompareObservation(
            dictCase, _fdictBuildOracle({"jsonValue": 1}), {"jsonValue": jsonActual},
        )
        assert dictResult["sStatus"] == "FAIL"
    dictMissing = backendAcceptance.fdictCompareObservation(
        dictCase, _fdictBuildOracle({"jsonValue": None}), {},
    )
    assert dictMissing["sStatus"] == "FAIL"
    assert dictMissing["listDifferences"][0]["bActualPresent"] is False


def testKnownReferenceExceptionNeverBecomesAgreement():
    dictCase = _fdictBuildCase("known-defect", "sanitize", {}, "REFERENCE_EXCEPTION_PENDING")
    dictExpected = _fdictBuildOracle({"dictCounts": {"vaibify-session-secret": 1}}, "output")
    dictActual = {"dictCounts": {}}
    dictResult = backendAcceptance.fdictCompareObservation(dictCase, dictExpected, dictActual)
    assert dictResult["sStatus"] == "FAIL"
    assert dictResult["dictExpectedCorrect"] == dictExpected
    assert dictResult["dictActualReference"] == dictActual
    assert dictResult["sFirstDivergencePhase"] == "output"


def testUnavailableFacilityAndUnknownObservationCannotPass():
    dictCase = _fdictBuildCase("unavailable", "sanitize", {})
    dictOracle = _fdictBuildOracle({"dictCounts": {}})
    dictResult = backendAcceptance.fdictCompareObservation(
        dictCase, dictOracle, {"sFacilityStatus": "UNAVAILABLE"},
    )
    assert dictResult["sStatus"] == "UNAVAILABLE"
    assert dictResult["bMatchesExpectedCorrect"] is False
    assert backendAcceptance.fdictCompareObservation(dictCase, dictOracle, {})["sStatus"] == "FAIL"


def testJournalRawDialectAndErrorPrecedence(tmp_path, dictReferenceContext):
    listSpecifications = [
        ("minimal", '{"iSchemaVersion":1,"dictOperations":{}}', {"sReadState": "valid", "sDetail": "", "saOperationIds": []}),
        ("empty-object", '{}', {"sReadState": "malformed", "sDetail": "journal has no integer iSchemaVersion"}),
        ("boolean-schema", '{"iSchemaVersion":true,"dictOperations":{}}', {"sReadState": "malformed", "sDetail": "journal has no integer iSchemaVersion"}),
        ("null-schema", '{"iSchemaVersion":null,"dictOperations":{}}', {"sReadState": "malformed", "sDetail": "journal has no integer iSchemaVersion"}),
        ("float-schema", '{"iSchemaVersion":1.0,"dictOperations":{}}', {"sReadState": "malformed", "sDetail": "journal has no integer iSchemaVersion"}),
        ("newer-precedence", '{"iSchemaVersion":2,"unknown":true}', {"sReadState": "requiresUpgrade", "sDetail": "journal schema version 2 is newer than this build understands (1); upgrade vaibify before reconciling this container"}),
        ("older-schema", '{"iSchemaVersion":0}', {"sReadState": "malformed", "sDetail": "journal schema version 0 is unknown"}),
        ("array-top", '[]', {"sReadState": "malformed", "sDetail": "journal top level is not an object"}),
        ("unknown-precedence", '{"iSchemaVersion":1,"unknown":true}', {"sReadState": "malformed", "sDetail": "journal carries non-allowlisted keys"}),
        ("missing-operations", '{"iSchemaVersion":1}', {"sReadState": "malformed", "sDetail": "journal has no dictOperations object"}),
        ("torn-json", '{', {"sReadState": "malformed", "sDetail": "journal is not valid JSON: Expecting property name enclosed in double quotes: line 1 column 2 (char 1)"}),
        ("record-precedence", '{"iSchemaVersion":1,"dictOperations":{"id-distinct":{"foreign":true}}}', {"sReadState": "malformed", "sDetail": "record id-distinct carries non-allowlisted key foreign"}),
        ("malformed-sibling", '{"iSchemaVersion":1,"dictOperations":{"bad":{},"good":{"sState":"PREPARED","sKind":"helper","sTarget":"t","sPreparedIso":"now"}}}', {"sReadState": "malformed", "sDetail": "record bad is missing sState"}),
        ("missing-flight-time", json.dumps({"iSchemaVersion": 1, "dictOperations": {"flight-id": _fdictBuildPreparedRecord(sState="IN_FLIGHT")}}), {"sReadState": "malformed", "sDetail": "record flight-id is in flight without sInFlightIso"}),
        ("boolean-holder", json.dumps({"iSchemaVersion": 1, "dictOperations": {"holder-id": _fdictBuildPreparedRecord(iHolderPid=True)}}), {"sReadState": "malformed", "sDetail": "record holder-id field iHolderPid is not an integer"}),
        ("null-holder", json.dumps({"iSchemaVersion": 1, "dictOperations": {"holder-id": _fdictBuildPreparedRecord(iHolderPid=None)}}), {"sReadState": "malformed", "sDetail": "record holder-id field iHolderPid is not an integer"}),
    ]
    listCases = [_fdictBuildCase(sCaseId, "journal-decode", {"sRawJson": sRaw}) for sCaseId, sRaw, _ in listSpecifications]
    dictOracles = {sCaseId: _fdictBuildOracle(dictExpected) for sCaseId, _, dictExpected in listSpecifications}
    dictResult = _fdictRunCases(tmp_path, dictReferenceContext, listCases, dictOracles)
    assert dictResult["sStatus"] == "PASS", dictResult
    assert dictResult["dictLoadedReferenceSources"]["vaibify.config.operationJournal"]["sRelativePath"] == "vaibify/config/operationJournal.py"
    assert dictResult["dictSourceIdentity"]["bGitProvenanceVerified"] is False


def testJournalKeepsDuplicateValueFirstPositionAndUnboundedIntegers(tmp_path, dictReferenceContext):
    dictFirst = _fdictBuildPreparedRecord(sTarget="first")
    dictLast = _fdictBuildPreparedRecord(sTarget="last", iOwnerGeneration=-(2 ** 128))
    sRaw = '{"iSchemaVersion":0,"dictOperations":{"z":' + json.dumps(dictFirst) + ',"a":' + json.dumps(dictFirst) + ',"z":' + json.dumps(dictLast) + '},"iSchemaVersion":1}'
    dictCase = _fdictBuildCase("duplicate-order", "journal-decode", {"sRawJson": sRaw})
    dictExpected = {
        "sReadState": "valid", "saOperationIds": ["z", "a"],
        "dictOperations": {"z": dictLast, "a": dictFirst},
    }
    dictResult = _fdictRunCases(tmp_path, dictReferenceContext, [dictCase], {"duplicate-order": _fdictBuildOracle(dictExpected)})
    assert dictResult["sStatus"] == "PASS", dictResult


def testJournalCodepointAndRecordBounds(tmp_path, dictReferenceContext):
    listCases = []
    dictOracles = {}
    for sCaseId, sTarget, sState in (
        ("empty-string", "", "valid"),
        ("astral-512", "\U0001f680" * 512, "valid"),
        ("astral-513", "\U0001f680" * 513, "malformed"),
        ("combining-512", "e\u0301" * 256, "valid"),
        ("surrogate", "\ud800", "valid"),
    ):
        dictPayload = {"iSchemaVersion": 1, "dictOperations": {"unicode-id": _fdictBuildPreparedRecord(sTarget=sTarget)}}
        listCases.append(_fdictBuildCase(sCaseId, "journal-decode", {"sRawJson": json.dumps(dictPayload)}))
        dictExpected = {"sReadState": sState}
        if sState == "valid":
            dictExpected["dictOperations"] = dictPayload["dictOperations"]
        else:
            dictExpected["sDetail"] = "record unicode-id field sTarget is not a bounded string"
        dictOracles[sCaseId] = _fdictBuildOracle(dictExpected, "type")
    for iRecords in (128, 129):
        sCaseId = "records-" + str(iRecords)
        dictRecords = {"id-" + str(iRecord): _fdictBuildPreparedRecord() for iRecord in range(iRecords)}
        listCases.append(_fdictBuildCase(sCaseId, "journal-decode", {"sRawJson": json.dumps({"iSchemaVersion": 1, "dictOperations": dictRecords})}))
        dictExpected = {"sReadState": "valid"} if iRecords == 128 else {"sReadState": "malformed", "sDetail": "journal exceeds the bounded record count"}
        dictOracles[sCaseId] = _fdictBuildOracle(dictExpected, "type")
    dictCase = _fdictBuildCase("invalid-utf8", "journal-decode", {"sRawHex": "ff"})
    listCases.append(dictCase)
    dictOracles["invalid-utf8"] = _fdictBuildOracle({"sReadState": "malformed"})
    dictResult = _fdictRunCases(tmp_path, dictReferenceContext, listCases, dictOracles)
    assert dictResult["sStatus"] == "PASS", dictResult


def testOwnedFileAbsenceOversizeAndSymlinkRefusal(tmp_path, dictReferenceContext):
    listCases = [
        _fdictBuildCase("absent", "journal-file", {"sFixture": "absent"}),
        _fdictBuildCase("oversize", "journal-file", {"sFixture": "oversize"}),
        _fdictBuildCase("symlink", "journal-file", {"sRawJson": '{"iSchemaVersion":1,"dictOperations":{}}', "bSymlink": True}),
    ]
    dictOracles = {
        "absent": _fdictBuildOracle({"sReadState": "absent", "dictAfterBytes": None}),
        "oversize": _fdictBuildOracle({"sReadState": "malformed", "sDetail": "journal file exceeds the bounded size", "bOriginalBytesPreserved": True}),
        "symlink": _fdictBuildOracle({"sReadState": "malformed", "bOriginalBytesPreserved": True}),
    }
    dictResult = _fdictRunCases(tmp_path, dictReferenceContext, listCases, dictOracles)
    assert dictResult["sStatus"] == "PASS", dictResult
    assert (tmp_path / "owned/symlink/sentinel").read_bytes() == b'{"iSchemaVersion":1,"dictOperations":{}}'
    assert (tmp_path / "owned/symlink/fixture-name.operationJournal").is_symlink()


def testPreparedPersistenceMatchesLiteralBytesBeforeOwnedEffect(tmp_path, dictReferenceContext):
    dictCase = _fdictBuildCase("prepared", "journal-persist", {"sFixture": "absent"})
    baExpected = S_EXPECTED_PERSISTED.encode("ascii")
    dictExpected = {
        "sOperationId": S_OPERATION_ID, "bPreparedBeforeOwnedEffect": True,
        "bEffectExists": True, "iMode": 0o600,
        "saWriteEvents": ["file-fsync", "replace", "directory-fsync"],
        "dictPersistedBytes": {"iBytes": len(baExpected), "sSha256": hashlib.sha256(baExpected).hexdigest(), "sHex": baExpected.hex()},
    }
    dictResult = _fdictRunCases(tmp_path, dictReferenceContext, [dictCase], {"prepared": _fdictBuildOracle(dictExpected, "effect")})
    assert dictResult["sStatus"] == "PASS", dictResult
    assert (tmp_path / "owned/prepared/fixture-name.operationJournal").read_bytes() == baExpected
    assert (tmp_path / "owned/prepared/owned-effect").read_bytes() == b"effect\n"


def testRefusedOrdinaryWritesPreserveMalformedAndNewerSource(tmp_path, dictReferenceContext):
    listCases = [
        _fdictBuildCase("malformed-write", "journal-persist", {"sRawJson": "{}"}),
        _fdictBuildCase("newer-write", "journal-persist", {"sRawJson": '{"iSchemaVersion":2}'}),
        _fdictBuildCase("symlink-write", "journal-persist", {"sRawJson": "{}", "bSymlink": True}),
    ]
    dictOracles = {dictCase["sCaseId"]: _fdictBuildOracle({
        "sExceptionType": "OperationJournalUnreadableError", "bOriginalBytesPreserved": True, "bEffectExists": False,
    }, "effect") for dictCase in listCases}
    dictResult = _fdictRunCases(tmp_path, dictReferenceContext, listCases, dictOracles)
    assert dictResult["sStatus"] == "PASS", dictResult
    assert (tmp_path / "owned/newer-write/fixture-name.operationJournal").read_bytes() == b'{"iSchemaVersion":2}'
    assert (tmp_path / "owned/malformed-write/fixture-name.operationJournal").read_bytes() == b'{}'


def testAtomicReplaceChangesInodeAndPreservesDistinctExistingId(tmp_path, dictReferenceContext):
    dictExisting = _fdictBuildPreparedRecord(sTarget="e\u0301\U0001f680\ud800")
    dictPayload = {"iSchemaVersion": 1, "sContainerName": "different-name", "dictOperations": {"existing-id": dictExisting}}
    dictCase = _fdictBuildCase("replace", "journal-persist", {"sRawJson": json.dumps(dictPayload)})
    dictResult = _fdictRunCases(tmp_path, dictReferenceContext, [dictCase], {"replace": _fdictBuildOracle({"bReplacedInode": True, "bPreparedBeforeOwnedEffect": True}, "effect")})
    assert dictResult["sStatus"] == "PASS", dictResult
    dictReopened = json.loads((tmp_path / "owned/replace/fixture-name.operationJournal").read_text(encoding="utf-8"))
    assert dictReopened["dictOperations"]["existing-id"] == dictExisting
    assert set(dictReopened["dictOperations"]) == {"existing-id", S_OPERATION_ID}
    assert dictReopened["sContainerName"] == "fixture-name"
    baPersisted = (tmp_path / "owned/replace/fixture-name.operationJournal").read_bytes()
    assert b"e\\u0301\\ud83d\\ude80\\ud800" in baPersisted
    assert "\U0001f680".encode("utf-8") not in baPersisted


def testRealAtomicReplaceRefusalPreservesDestinationAndCleansTemporaryFile(tmp_path, dictReferenceContext):
    dictCase = _fdictBuildCase("atomic-refusal", "journal-atomic-refusal", {})
    dictResult = _fdictRunCases(tmp_path, dictReferenceContext, [dictCase], {"atomic-refusal": _fdictBuildOracle({
        "sExceptionType": "IsADirectoryError", "bOriginalBytesPreserved": True, "saTemporaryNames": [],
    }, "effect")})
    assert dictResult["sStatus"] == "PASS", dictResult


def testSourcePinMismatchRefusesBeforeAnOwnedEffect(tmp_path, dictReferenceContext):
    dictContext = {**dictReferenceContext, "dictSourcePins": dict(dictReferenceContext["dictSourcePins"])}
    sSource = "vaibify/config/operationJournal.py"
    dictContext["dictSourcePins"][sSource] = {**dictContext["dictSourcePins"][sSource], "sSha256": "0" * 64}
    dictCase = _fdictBuildCase("pin-mismatch", "journal-persist", {"sFixture": "absent"})
    dictResult = _fdictRunCases(tmp_path, dictContext, [dictCase], {"pin-mismatch": _fdictBuildOracle({"bEffectExists": True})})
    assert dictResult["sStatus"] == "REFUSED"
    assert dictResult["sReason"] == "source-pin-mismatch"
    assert not (tmp_path / "owned/pin-mismatch").exists()


def testOwnedChildRejectsStaleClockThenReapsAndDrains(tmp_path, dictReferenceContext):
    dictCase = _fdictBuildCase("owned-child", "host-identity", {})
    dictExpected = {
        "bOwnProcessGroup": True, "bLiveWithCurrentClaim": True,
        "bStaleClaimRefused": True, "bReaped": True, "bStreamsEof": True,
        "bGoneAfterReap": True, "iExitCode": 0,
    }
    dictResult = _fdictRunCases(tmp_path, dictReferenceContext, [dictCase], {"owned-child": _fdictBuildOracle(dictExpected, "settlement")})
    if dictResult["sStatus"] == "UNAVAILABLE":
        assert len(dictResult["listCases"]) == 1
        dictRow = dictResult["listCases"][0]
        dictActual = dictRow["dictActualReference"]
        assert dictRow["sStatus"] == "UNAVAILABLE" and dictRow["bMatchesExpectedCorrect"] is False
        assert dictActual["sFacilityStatus"] == "UNAVAILABLE" and dictActual["sReason"] == "owned-child-clock-unreadable"
        assert set(dictActual) == {"sFacilityStatus", "sReason", "dictOwnedChildElapsedPsDiagnostic",
            "iExitCode", "bReaped", "bStreamsEof", "bGoneAfterReap"}
        assert dictActual["iExitCode"] == 0 and all(dictActual[sKey] is True
            for sKey in ("bReaped", "bStreamsEof", "bGoneAfterReap"))
        assert {dictDifference["sKey"] for dictDifference in dictRow["listDifferences"]} == {
            "bOwnProcessGroup", "bLiveWithCurrentClaim", "bStaleClaimRefused"}
        assert all(dictDifference["bActualPresent"] is False for dictDifference in dictRow["listDifferences"])
    else:
        assert dictResult["sStatus"] == "PASS", dictResult


def testWrappedAndMultilineRedactionRetainIndependentCorrectOracles(tmp_path, dictReferenceContext):
    listCases = [
        _fdictBuildCase("wrapped-serial", "sanitize", {"sFixture": "wrapped-boundary", "sMode": "serial"}),
        _fdictBuildCase("wrapped-parallel", "sanitize", {"sFixture": "wrapped-boundary", "sMode": "parallel"}, "REFERENCE_EXCEPTION_PENDING"),
        _fdictBuildCase("multiline", "sanitize", {"sFixture": "multiline", "sMode": "parallel"}),
    ]
    dictCorrectWrapped = {
        "dictOutputBytes": {"iBytes": 4194321, "sSha256": "bc5cbe4dd5aeac72d446e24b6f0275c7b0ee635c985c98282ee87653c184eceb"},
        "dictCounts": {"vaibify-session-secret": 1},
    }
    baMultiline = b"begin [REDACTED: vaibify-session-secret] end\n"
    dictCorrectMultiline = {
        "dictOutputBytes": {"iBytes": 45, "sSha256": "37e07d7e5722e5efc047de3abcd3da38babf64add3211dd31a841ad5070d869e", "sHex": baMultiline.hex()},
        "dictCounts": {"vaibify-session-secret": 1},
    }
    dictOracles = {
        "wrapped-serial": _fdictBuildOracle(dictCorrectWrapped, "output"),
        "wrapped-parallel": _fdictBuildOracle(dictCorrectWrapped, "output"),
        "multiline": _fdictBuildOracle(dictCorrectMultiline, "output"),
    }
    dictResult = _fdictRunCases(tmp_path, dictReferenceContext, listCases, dictOracles)
    listResults = dictResult["listCases"]
    assert len(listResults) == 3, dictResult
    assert listResults[0]["sStatus"] == "PASS", dictResult
    assert listResults[2]["sStatus"] == "PASS", dictResult
    assert dictResult["bSpawnedWorkerOriginsVerified"] is False
    dictParallel = listResults[1]
    assert dictParallel["dictExpectedCorrect"] == dictOracles["wrapped-parallel"]
    assert dictParallel["sDisposition"] == "REFERENCE_EXCEPTION_PENDING"
    assert dictParallel["sStatus"] == "FAIL"
    assert dictParallel["sFirstDivergencePhase"] == "output"
    dictActualParallel = dictParallel["dictActualReference"]
    assert dictActualParallel["dictOutputBytes"] == {"iBytes": 4194304, "sSha256": "f577a52d54d57e634c3dd0117078e51fbdc21ed61f63589c859cc2414423db4e"}
    assert dictActualParallel["dictCounts"] == {}
    assert dictResult["sStatus"] == "FAIL"
